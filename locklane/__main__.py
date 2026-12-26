"""Record, audit and clean a Locklane run."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import sys
import time
from pathlib import Path
from typing import TextIO

from . import __version__
from .audit import read_trace, verify
from .model import FORMAT, PLANS, PROFILES, TRAFFIC, Data, Failure, require
from .options import choose, explain


class Recorder:
    def __init__(self, sink: TextIO):
        self.sink = sink
        self.start = time.monotonic()
        self.seq = 0

    def __call__(self, event: str, **kw: object) -> None:
        self.seq += 1
        row: Data = {
            "seq": self.seq,
            "t": round((time.monotonic() - self.start) * 1000),
            "event": event,
            **kw,
        }
        self.sink.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
        self.sink.flush()
        line = describe(row)
        if line:
            print(f"{row['t'] / 1000:7.2f}s   {line}", flush=True)


def describe(event: Data) -> str:
    match event["event"]:
        case "run":
            return f"Run {event['run']}   ·   open transactions {event['holders']}   ·   stock reports {event['readers']}"
        case "capture":
            return f"Checkpoint {event['name']} ready in {event['ms']} ms"
        case "forecast":
            lines = [f"{a} waits for {b}" for a, b in event["behind_waiters"]]
            return ", ".join(lines) + f"   ·   {len(event['predictions'])} predictions recorded"
        case "outcome":
            served = ", ".join(event["completed"]) or "none"
            return f"  {event['choice']:<16}  served   {served}"
        case "plan":
            return str(event["sql"])
        case "verdict":
            return (
                f"{event['matched']}/{event['trials']} predictions matched   ·   minimal exits   "
                + " / ".join(event["minimal"])
            )
        case "observe" if event["stage"] == "deferred":
            return "  NOWAIT returned 55P03. Both customer requests completed."
        case "cleanup":
            return "Cleaned up   no labelled machines, points or disks left"
    return ""


def summary(result: Data) -> str:
    lines = [
        f"Verified {result['events']} events   ·   PostgreSQL {result['postgres']}",
        f"{result['captures']} points, {result['restores']} restored guests, {result['checks']} checked end states",
    ]
    for key, plan in result["profiles"].items():
        lines.append(
            f"{key:<9} blocks {', '.join(plan['blocked'])}. Minimal exits   {' / '.join(plan['minimal'])}"
        )
    return "\n".join(lines)


def require_cluster() -> None:
    require(
        os.environ.get("VIRTAX_API") and os.environ.get("VIRTAX_API_KEY"),
        "Set VIRTAX_API and VIRTAX_API_KEY for your own lab cluster.",
    )


def record(args: argparse.Namespace) -> None:
    import virtax

    from .experiment import Rehearsal
    from .virt import DEFAULT_IMAGE, Lab

    require_cluster()
    require(not (args.base_disk and args.credentials), "--credentials cannot accompany --base-disk")
    require(args.timeout >= 10 and args.timeout <= 600, "Timeout must be 10 to 600 seconds")
    require(0 <= args.readers < args.holders, "At least one holder must write stock.")
    profiles = PROFILES[args.profile]
    run = secrets.token_hex(8)
    path = args.output
    path.parent.mkdir(exist_ok=True, parents=True)
    with virtax.Client() as client, path.open("x", encoding="utf-8") as out:
        recorder = Recorder(out)
        lab = Lab(client, run, recorder, args.timeout)
        require(not any(lab.inventory().values()), "Unexpected run label collision")
        recorder(
            "run",
            schema=FORMAT,
            run=run,
            holders=args.holders,
            readers=args.readers,
            profiles=profiles,
            locklane=__version__,
            sdk=virtax.__version__,
            build=client.cluster.version().build,
        )
        try:
            guest = lab.start(
                args.base_disk, args.image or DEFAULT_IMAGE, args.credentials, args.arch
            )
            Rehearsal(lab, args.holders, args.readers).run(guest, profiles)
        finally:
            try:
                removed = lab.cleanup()
                recorder("cleanup", removed=removed, remaining=lab.inventory())
            except BaseException:
                print(f"Check the lab with python -m locklane cleanup {run}", file=sys.stderr)
                raise
        recorder("complete", run=run)
    print(summary(verify(read_trace(path))))


def cleanup(args: argparse.Namespace) -> None:
    import virtax

    from .virt import Lab

    require_cluster()
    with virtax.Client() as c:
        lab = Lab(c, args.run, lambda *a, **k: None)
        print(json.dumps(lab.inventory(), indent=2))
        if args.apply:
            print("Removed", lab.cleanup())
        else:
            print("Preview only. To remove this run's resources, add --apply.")


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fork and replay a live PostgreSQL lock queue on Virtax."
    )
    parser.add_argument("--version", action="version", version=__version__)
    cmd = parser.add_subparsers(dest="cmd", required=True)
    run = cmd.add_parser("run", help="Create isolated test guests and record a fresh JSONL file.")
    run.add_argument("--output", "-o", type=Path, required=True)
    run.add_argument(
        "--profile",
        choices=list(PROFILES),
        default="both",
        help="both runs column and index separately. convoy queues both at once. all runs all three.",
    )
    run.add_argument("--holders", type=int, choices=[1, 2, 3], default=2)
    run.add_argument(
        "--readers",
        type=int,
        choices=[0, 1, 2],
        default=0,
        help="How many holders only read stock. Leave at least one writer.",
    )
    run.add_argument(
        "--timeout",
        type=float,
        default=150,
        help="Resource polling budget in seconds, per operation.",
    )
    run.add_argument(
        "--arch",
        choices=["x86-64", "arm64"],
        help="Target worker architecture. Auto-detected on a homogeneous cluster.",
    )
    boot = run.add_mutually_exclusive_group()
    boot.add_argument(
        "--image",
        help="PostgreSQL 17 Alpine OCI reference. Default docker.io/library/postgres:17-alpine.",
    )
    boot.add_argument(
        "--base-disk", help="Copy a clean PostgreSQL 17 Alpine boot disk instead of pulling."
    )
    run.add_argument(
        "--credentials", help="ID of a stored registry credential for a private mirror."
    )
    check = cmd.add_parser(
        "verify", help="Check saved evidence offline, with the Python standard library."
    )
    check.add_argument("trace", type=Path)
    check.add_argument("--json", action="store_true")
    view = cmd.add_parser(
        "report", help="Verify a run and write a standalone interactive HTML file."
    )
    view.add_argument("trace", type=Path)
    view.add_argument("--output", "-o", type=Path, required=True)
    what = cmd.add_parser(
        "options", help="Find measured ways to restore traffic under constraints."
    )
    what.add_argument("trace", type=Path)
    what.add_argument("--profile", choices=list(PLANS), required=True)
    what.add_argument("--need", choices=["both", *TRAFFIC], default="both")
    what.add_argument(
        "--keep",
        action="append",
        default=[],
        metavar="ACTOR",
        help="Keep a batch/report open or forbid withdrawing index/column. Repeatable.",
    )
    what.add_argument("--json", action="store_true")
    garbage = cmd.add_parser(
        "cleanup", help="List a run's resources after an interrupted experiment."
    )
    garbage.add_argument("run")
    garbage.add_argument(
        "--apply", action="store_true", help="Stop and remove exactly this run's resources."
    )
    return parser.parse_args(argv)


def terminate(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    try:
        if args.cmd == "verify":
            report = verify(read_trace(args.trace))
            print(json.dumps(report, indent=2) if args.json else summary(report))
        elif args.cmd == "report":
            from .report import export

            export(args.trace, args.output)
            print(f"Wrote {args.output}")
        elif args.cmd == "options":
            answer = choose(verify(read_trace(args.trace)), args.profile, args.keep, args.need)
            print(json.dumps(answer, indent=2) if args.json else explain(answer))
            return 0 if answer["options"] else 3
        elif args.cmd == "cleanup":
            cleanup(args)
        elif args.cmd == "run":
            previous = signal.signal(signal.SIGTERM, terminate)
            try:
                record(args)
            finally:
                signal.signal(signal.SIGTERM, previous)
        else:
            return 2
        return 0
    except (Failure, OSError) as exc:
        print(f"Locklane stopped. {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        print("Interrupted. An incomplete trace cannot pass verification.", file=sys.stderr)
        return 130
    except ModuleNotFoundError:
        print(
            "Install the project with python -m pip install . for cluster commands.",
            file=sys.stderr,
        )
    except Exception as exc:
        # SDK errors can include private API addresses and temporary registry URLs.
        if not type(exc).__module__.startswith(("virtax.", "grpc.")):
            raise
        print(
            f"Virtax call failed ({type(exc).__name__}). Inspect the cluster with vx.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
