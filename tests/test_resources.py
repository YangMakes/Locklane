from types import SimpleNamespace as NS

import pytest
import virtax

from locklane.model import Failure
from locklane.virt import Lab, architecture, poll, private_boot, ready, scope

RUN = "0123456789abcdef"


def test_boot_disk_is_the_only_allowed_device():
    disk = virtax.BlockDevice(name="boot", disk="dsk_test")

    def fake(*devices):
        return NS(shape=NS(devices=devices))

    assert private_boot(fake(disk)) == "dsk_test"
    for rejected in [
        fake(),
        fake(disk, disk),
        fake(virtax.NetDevice(name="eth0", network="net_test")),
        fake(virtax.BlockDevice(name="data", disk="dsk_test")),
    ]:
        with pytest.raises(Failure):
            private_boot(rejected)


@pytest.mark.parametrize("bad", ["", "a", "_", "01234567/9abcdef", "b" * 17, "AB" * 8])
def test_reject_overbroad_selector(bad):
    with pytest.raises(Failure):
        scope(bad)


def test_foreign_resource_refuses_cleanup_before_any_mutation():
    bad = NS(id="test", name="not a Locklane machine", labels={"locklane": RUN, "role": "seed"})
    client = NS(
        machine=NS(list=lambda **kw: [bad]),
        point=NS(list=lambda **kw: []),
        disk=NS(list=lambda **kw: []),
    )
    lab = Lab(client, RUN, lambda *a, **kw: None)
    with pytest.raises(Failure, match="Refusing"):
        lab.cleanup()


def test_metadata_rechecked_before_disk_removal():
    gone = []
    disk = NS(
        name="ll-" + RUN + "-seed", labels={"locklane": RUN, "role": "seed"}, id="disk", frozen=True
    )
    lab = Lab(NS(disk=NS(get=lambda d: disk, remove=gone.append)), RUN, lambda: None)
    with pytest.raises(Failure):
        lab._remove_disk(disk.id)
    disk.frozen = False
    disk.labels = {}
    with pytest.raises(Failure):
        lab._remove_disk(disk.id)
    assert gone == []


def test_timeout_and_failure_are_bounded_and_redacted():
    with pytest.raises(Failure, match="Timed out"):
        poll(lambda: None, lambda x: False, 0, "test")
    with pytest.raises(Failure) as exc:
        ready(NS(id="throwaway", failed="private-url"))
    assert "private-url" not in str(exc.value)


def test_cleanup_is_safe_to_repeat_when_run_does_not_exist():
    empty = NS(list=lambda **kw: [])
    lab = Lab(NS(machine=empty, disk=empty, point=empty), RUN, lambda: None)
    assert lab.cleanup() == lab.cleanup() == {"machines": 0, "points": 0, "disks": 0}


def worker(arch="arm64", placement="included", health="alive", membership="serving"):
    return NS(has=NS(architecture=arch), placement=placement, health=health, membership=membership)


def test_worker_is_authoritative_even_if_client_or_image_default_differs():
    assert architecture([worker()]) == "arm64"
    assert architecture([worker("x86-64"), worker(health="unknown")]) == "x86-64"
    assert architecture([worker("x86-64"), worker()], "arm64") == "arm64"
    with pytest.raises(Failure, match="Multiple"):
        architecture([worker("x86-64"), worker()])
    with pytest.raises(Failure, match="No eligible"):
        architecture([worker()], "x86-64")


@pytest.mark.parametrize(
    "nodes",
    [
        [],
        [worker("other")],
        [worker(placement="excluded")],
        [worker(health="down")],
        [worker(membership="joining")],
    ],
)
def test_no_viable_target(nodes):
    with pytest.raises(Failure, match="No healthy"):
        architecture(nodes)
