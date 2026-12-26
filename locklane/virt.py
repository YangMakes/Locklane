"""Small lifecycle adapter for isolated Virtax workloads. No published ports."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any, TypeVar

import virtax

from .model import Data, Failure, require

T = TypeVar("T")
DEFAULT_IMAGE = "docker.io/library/postgres:17-alpine"
Event = Callable[..., None]


def poll(read: Callable[[], T], success: Callable[[T], bool], limit: float, what: str) -> T:
    until = time.monotonic() + limit
    delay = 0.025
    while True:
        value = read()
        if success(value):
            return value
        if time.monotonic() >= until:
            raise Failure(f"Timed out waiting for {what}")
        time.sleep(delay)
        delay = min(0.35, delay * 1.4)


def ready(resource: virtax.Point | virtax.Disk) -> bool:
    if resource.failed:
        # A private registry error may include a redirect with temporary credentials.
        raise Failure(f"Resource {resource.id} failed. Check it locally with vx.")
    return resource.ready


def architecture(
    workers: Iterable[virtax.Worker], requested: str | None = None
) -> virtax.Architecture:
    """Choose based on the cluster, never the client laptop or OCI default."""
    supported = {
        w.has.architecture
        for w in workers
        if w.membership == "serving"
        and w.health == "alive"
        and w.placement == "included"
        and w.has
        and w.has.architecture in {"arm64", "x86-64"}
    }
    require(supported, "No healthy included Virtax worker with a known architecture.")
    if requested is None:
        require(
            len(supported) == 1, "Multiple worker architectures. Select --arch arm64 or x86-64."
        )
        requested = next(iter(supported))
    require(requested in supported, "No eligible worker for the selected architecture.")
    return "arm64" if requested == "arm64" else "x86-64"


def private_boot(machine: virtax.Placed) -> str:
    devices = machine.shape.devices
    require(
        len(devices) == 1
        and isinstance(devices[0], virtax.BlockDevice)
        and devices[0].name == "boot",
        "Expected one boot disk and no network interfaces",
    )
    boot = devices[0]
    if not isinstance(boot, virtax.BlockDevice):
        raise Failure("The only device must be a boot disk")
    return str(boot.disk)


class Guest:
    def __init__(self, client: virtax.Client, machine: virtax.Placed):
        self.client = client
        self.machine = machine
        self.id = str(machine.id)
        self.disk = private_boot(machine)

    def run(self, script: str, timeout: int = 20) -> str:
        out = bytearray()
        errors = bytearray()
        code = None
        with self.client.inside.exec(
            self.machine,
            ["/bin/sh", "-ec", script],
            user="postgres",
            timeout=timedelta(seconds=timeout),
        ) as cmd:
            cmd.end()
            for item in cmd:
                if isinstance(item, virtax.Output):
                    out.extend(item.bytes)
                elif isinstance(item, virtax.Errors):
                    errors.extend(item.bytes)
                elif isinstance(item, virtax.Exited):
                    code = item.code
                elif isinstance(item, virtax.Signalled):
                    raise Failure("The in-guest command was interrupted")
                require(len(out) + len(errors) <= 256 * 1024, "Oversized command output")
        if code != 0:
            raise Failure(f"Guest command exited {code}. {errors.decode(errors='replace')[:350]}")
        return out.decode().strip()


def scope(run: str) -> dict[str, str]:
    require(re.fullmatch(r"[0-9a-f]{16}", run), "A run ID is 16 lowercase hex characters")
    return {"locklane": run}


class Lab:
    """One experiment. Every new machine, disk and point is tagged at creation."""

    def __init__(self, client: virtax.Client, run: str, event: Event, timeout: float = 100):
        self.client = client
        self.labels = scope(run)
        self.prefix = f"ll-{run}-"
        self.event = event
        self.timeout = timeout

    def meta(self, role: str) -> Data:
        require(re.fullmatch("[a-z0-9-]{1,36}", role), "Invalid resource role")
        return {"labels": dict(self.labels, role=role), "name": self.prefix + role}

    def belongs(self, item: Any) -> bool:
        role = item.labels.get("role", "")
        return bool(
            re.fullmatch("[a-z0-9-]{1,36}", role)
            and item.labels.get("locklane") == self.labels["locklane"]
            and item.name == self.prefix + role
        )

    def inventory(self) -> dict[str, list[str]]:
        grouped: dict[str, list[Any]] = {
            "machines": self.client.machine.list(labels=self.labels),
            "points": self.client.point.list(labels=self.labels),
            "disks": self.client.disk.list(labels=self.labels, frozen=False),
        }
        inventory = {}
        for key, rows in grouped.items():
            require(
                all(self.belongs(row) for row in rows),
                "Run label and name disagree. Refusing cleanup.",
            )
            inventory[key] = sorted(str(row.id) for row in rows)
        return inventory

    def _remove_machine(self, ident: str) -> None:
        current = self.client.machine.get(ident)
        require(self.belongs(current), "Refusing to stop a machine outside the run")
        if current.wanted != "stopped" or current.phase != "stopped":
            self.client.machine.stop(current, force=True)
            poll(
                lambda: self.client.machine.get(ident),
                lambda m: m.phase == "stopped" and m.wanted == "stopped",
                self.timeout,
                "the isolated guest to stop",
            )
        # Always remove disks separately, after rechecking ownership. In particular
        # a caller's unlabelled --base-disk must survive a failed run.
        self.client.machine.remove(ident)

    def _remove_disk(self, ident: str) -> None:
        disk = self.client.disk.get(ident)
        require(self.belongs(disk) and not disk.frozen, "Refusing to remove an external disk")
        self.client.disk.remove(disk)

    def cleanup(self) -> dict[str, int]:
        initial = self.inventory()
        for ident in initial["machines"]:
            self._remove_machine(ident)
        for ident in initial["points"]:
            item = self.client.point.get(ident)
            require(self.belongs(item), "Refusing to remove an external point")
            self.client.point.remove(item)
        # Removing a point disposes of its frozen disk without touching live copies.
        for ident in self.inventory()["disks"]:
            self._remove_disk(ident)
        left = self.inventory()
        require(not any(left.values()), "Resources are still associated with this experiment")
        return {key: len(values) for key, values in initial.items()}

    def _disk(self, disk: virtax.Disk) -> virtax.Disk:
        require(self.belongs(disk), "The disk did not receive its run label")
        return poll(lambda: self.client.disk.get(disk), ready, self.timeout, "the boot disk")

    def _arrive(self, placed: virtax.Placed) -> Guest:
        def running(row: virtax.Placed) -> bool:
            require(
                row.wanted == "running",
                f"Guest startup ended in {row.phase}. Check vx machine get.",
            )
            return row.phase == "running"

        require(self.belongs(placed), "The machine did not receive its run label")
        row = poll(lambda: self.client.machine.get(placed), running, self.timeout, "guest startup")
        return Guest(self.client, row)

    def start(
        self, base_disk: str | None, image: str, credentials: str | None, arch: str | None = None
    ) -> Guest:
        t = time.monotonic()
        workers = [n for n in self.client.cluster.nodes().members if isinstance(n, virtax.Worker)]
        if base_disk:
            require(not credentials, "Registry credentials are only used for new images")
            source = self.client.disk.get(base_disk)
            require(
                source.ready and not source.failed and source.says is not None,
                "The base must be a ready, clean PostgreSQL 17 Alpine OCI disk",
            )
            selected = architecture(workers, str(source.architecture))
            require(not arch or arch == selected, "The selected architecture and base disk differ")
            disk = self._disk(self.client.disk.copy(source, **self.meta("seed")))
            require(str(disk.id) != base_disk, "The seed must boot from its own copy")
        else:
            selected = architecture(workers, arch)
            disk = self._disk(
                self.client.disk.from_image(
                    image, architecture=selected, credentials=credentials, **self.meta("seed")
                )
            )
        require(disk.architecture == selected, "Unexpected architecture on OCI disk")
        guest = self._arrive(
            self.client.machine.create(
                virtax.FromOci(disk=disk.id),
                cpus=1,
                memory=512 * virtax.MiB,
                command=["/bin/sh"],
                args=["-c", "exec sleep 7200"],
                devices=[],
                **self.meta("seed"),
            )
        )
        require(guest.disk == str(disk.id), "Unexpected boot disk")
        self.event(
            "seed",
            machine=guest.id,
            disk=guest.disk,
            source="copy" if base_disk else "oci",
            architecture=selected,
            cpus=guest.machine.shape.cpus,
            memory_mib=guest.machine.shape.memory // virtax.MiB,
            nics=0,
            ms=elapsed(t),
        )
        return guest

    def checkpoint(self, parent: Guest, name: str) -> virtax.Point:
        t = time.monotonic()
        point = self.client.machine.capture(parent.machine, **self.meta(name))
        point = poll(lambda: self.client.point.get(point), ready, self.timeout, "a durable point")
        require(str(point.of) == parent.id and self.belongs(point), "Unexpected point parent")
        require(
            len(point.disks) == 1 and point.disks[0].name == "boot",
            "Unexpected device set in point",
        )
        frozen = self.client.disk.get(point.disks[0].disk)
        require(
            frozen.frozen and str(frozen.id) != parent.disk,
            "The point must contain a frozen boot disk",
        )
        self.event(
            "capture",
            name=name,
            parent=parent.id,
            point=str(point.id),
            frozen=str(frozen.id),
            ms=elapsed(t),
        )
        return point

    @contextmanager
    def fork(self, point: virtax.Point, name: str) -> Iterator[Guest]:
        t = time.monotonic()
        require(self.belongs(point) and point.ready, "Unexpected or unfinished point")
        disk = self._disk(self.client.disk.copy(point.disks[0].disk, **self.meta(name)))
        start = virtax.FromPoint(point=point.id, disk=disk.id)
        initial = self.client.machine.create(start, **self.meta(name))
        child = self._arrive(initial)
        # Placed.from_ is cleared when the first start completes. Verify the
        # control plane response to creation, then the boot disk on the running guest.
        require(
            str(initial.from_) == str(point.id) and child.disk == str(disk.id),
            "Fork lineage changed",
        )
        self.event(
            "fork",
            name=name,
            point=str(point.id),
            machine=child.id,
            disk=child.disk,
            nics=0,
            ms=elapsed(t),
        )
        try:
            yield child
        finally:
            self._remove_machine(child.id)
            self._remove_disk(child.disk)
            self.event("retire", name=name, machine=child.id, disk=child.disk)


def elapsed(t: float) -> int:
    return round(1000 * (time.monotonic() - t))
