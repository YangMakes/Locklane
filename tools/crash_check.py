"""Opt-in live validation on a private test cluster. Interrupt our own child.

Run from the checkout, using the interpreter with the Virtax SDK installed.
Use only a disposable Virtax lab and a separate, clean, unbooted OCI disk.
"""

from __future__ import annotations

import argparse
import json
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import virtax


def require(condition: object, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-disk", required=True)
    cli.add_argument(
        "--abrupt", action="store_true", help="Simulate a hard exit and test explicit recovery"
    )
    args = cli.parse_args()
    prefix = [sys.executable, "-m", "locklane"]
    with tempfile.TemporaryDirectory() as temp, virtax.Client() as cluster:
        base = cluster.disk.get(args.base_disk)
        require(
            base.ready and base.says is not None and not base.frozen, "Expected a ready base image"
        )
        trace = Path(temp) / "interrupted.jsonl"
        command = prefix + [
            "run",
            "--holders",
            "1",
            "--profile",
            "column",
            "--base-disk",
            args.base_disk,
            "-o",
            str(trace),
        ]
        with subprocess.Popen(command) as child:
            try:
                end = time.monotonic() + 180
                while True:
                    require(child.poll() is None, "Child ended before the interruption")
                    require(time.monotonic() < end, "Timed out before the interruption")
                    if trace.exists():
                        data = trace.read_bytes()
                        # The first held fork now has its own writable disk, point
                        # ancestry and a live SQL session set in a real queue.
                        if b'"event":"act"' in data and data.endswith(b"\n"):
                            header = json.loads(data.splitlines()[0])
                            run = header["run"]
                            print("Interrupting", run, flush=True)
                            child.send_signal(signal.SIGKILL if args.abrupt else signal.SIGTERM)
                            break
                    time.sleep(0.01)
                status = child.wait(timeout=120)
            finally:
                if child.poll() is None:
                    child.terminate()
        require(status == (-signal.SIGKILL if args.abrupt else 130), "Unexpected child status")
        invalid = subprocess.run(prefix + ["verify", str(trace)], check=False)
        require(invalid.returncode == 1, "Incomplete trace was accepted")

        def preview():
            proc = subprocess.run(
                prefix + ["cleanup", run], capture_output=True, text=True, check=True
            )
            return json.JSONDecoder().raw_decode(proc.stdout)[0]

        found = preview()
        print("Remaining after interruption", {k: len(v) for k, v in found.items()}, flush=True)
        require(any(found.values()) == args.abrupt, "Unexpected inventory")
        require(str(base.id) not in found["disks"], "Base incorrectly selected")
        if args.abrupt:
            require(preview() == found, "Preview modified inventory")
            subprocess.run(prefix + ["cleanup", run, "--apply"], check=True)
        require(not any(preview().values()), "Labelled objects left after cleanup")
        after = cluster.disk.get(base.id)
        require(after.ready and after.says == base.says and after.id == base.id, "Base image lost")
        print("PASS   incomplete trace rejected, inventory empty, base disk present")


if __name__ == "__main__":
    main()
