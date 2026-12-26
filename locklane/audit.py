"""Audit saved observations on a machine without Virtax or a database.

Checks consistency and coverage, not who produced a file. All claims about
lock queues are derived again from the reported PostgreSQL rows and receipts.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .model import (
    FORMAT,
    PLANS,
    PROFILES,
    TRAFFIC,
    Data,
    Failure,
    Plan,
    blocking_edges,
    check_queue,
    expected_business,
    fingerprint,
    forecast,
    holders,
    identity,
    interventions,
    minimal_exits,
    open_batches,
    ready,
    require,
    summary_row,
    validate_live,
)

MAX_BYTES = 5_000_000

FIELDS = {
    "run": "schema run holders readers profiles locklane sdk build",
    "seed": "machine disk source architecture cpus memory_mib nics ms",
    "observe": "stage machine state",
    "capture": "name parent point frozen ms",
    "fork": "name point machine disk nics ms",
    "check": "machine profile business",
    "retire": "name machine disk",
    "plan": "profile sql guard",
    "act": "machine profile choice actions",
    "outcome": "machine profile choice actions completed edges restored",
    "verdict": "profile blocked trials minimal matched",
    "forecast": "profile point behind_holders behind_waiters predictions",
    "cleanup": "removed remaining",
    "complete": "run",
}


def strict_map(entries: list[tuple[str, object]]) -> Data:
    result = dict(entries)
    require(len(result) == len(entries), "Repeated JSON key")
    return result


def same(actual: object, expected: object) -> bool:
    # Python booleans also compare equal to 0 and 1. Preserve JSON types.
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False
    )


def read_trace(path: Path) -> list[Data]:
    require(
        path.is_file() and path.stat().st_size <= MAX_BYTES,
        "Select a regular trace of at most 5 MB",
    )
    with path.open("rb") as f:
        content = f.read(MAX_BYTES + 1)
    require(len(content) <= MAX_BYTES, "Trace grew while it was being read")
    lines = content.splitlines()
    require(0 < len(lines) <= 800, "Unexpected number of events")
    rows = []
    for i, line in enumerate(lines, 1):
        try:
            row = json.loads(line, object_pairs_hook=strict_map)
        except (ValueError, RecursionError) as exc:
            raise Failure(f"Invalid JSON on line {i}") from exc
        require(isinstance(row, dict), f"Invalid record on line {i}")
        rows.append(row)
    return rows


class Audit:
    def __init__(self, trace: list[Data]):
        self.trace = trace
        self.index = 0
        self.t = 0
        self.seen: set[str] = set()
        self.roles: dict[str, str] = {}
        self.disks: dict[str, str] = {}
        self.restored = 0
        self.checked = 0
        self.jobs: tuple[str, ...] = ()
        self.stacked = False
        self.seed: Data = {}
        self.result: Data = {}
        self.points: dict[str, str] = {}

    def expect(self, kind: str, **fields: object) -> Data:
        require(self.index < len(self.trace), f"Missing {kind} event")
        row = self.trace[self.index]
        self.index += 1
        require(
            set(row) == {"seq", "event", "t", *FIELDS[kind].split()},
            f"Unexpected fields at event {self.index}",
        )
        require(type(row["seq"]) is int, "Invalid event number")
        require(
            row["event"] == kind and row["seq"] == self.index,
            f"Expected {kind} at line {self.index}",
        )
        require(type(row["t"]) is int and self.t <= row["t"] < 2**53, "Nonmonotonic time")
        interval = row["t"] - self.t
        self.t = row["t"]
        for k, v in fields.items():
            require(same(row[k], v), f"Wrong {k} at line {self.index}")
        if "ms" in row:
            require(
                type(row["ms"]) is int and 0 <= row["ms"] <= interval + 1, "Impossible duration"
            )
        return row

    def new(self, name: str, prefix: str) -> None:
        require(re.fullmatch(prefix + "_[a-z0-9]{8,64}", name), "Bad resource identifier")
        require(name not in self.seen, "A sibling reused a machine, disk or point")
        self.seen.add(name)

    def machine(self, role: str, row: Data) -> None:
        self.new(row["machine"], "mch")
        self.new(row["disk"], "dsk")
        require(role not in self.roles, "Repeated experiment")
        self.roles[role] = row["machine"]
        self.disks[role] = row["disk"]

    def observe(self, role: str, stage: str) -> Data:
        state = self.expect("observe", machine=self.roles[role], stage=stage)["state"]
        validate_live(state, self.jobs, self.stacked)
        if not self.seed:
            self.seed = state
        require(
            identity(state) == identity(self.seed) and state["version"] == self.seed["version"],
            "Different PostgreSQL backends or versions",
        )
        for job in self.jobs:
            if "done_" + job not in state["answers"]:
                row = state["sessions"][job]
                initial = self.seed["sessions"][job]
                require(
                    (row["xid"], row["began"], row["query"])
                    == (initial["xid"], initial["began"], initial["query"]),
                    "A batch transaction changed unexpectedly",
                )
        return state

    def checkpoint(self, role: str, name: str) -> str:
        row = self.expect("capture", name=name, parent=self.roles[role])
        self.new(row["point"], "pnt")
        self.new(row["frozen"], "dsk")
        self.points[name] = row["point"]
        return str(row["point"])

    def fork(self, point: str, name: str, expected: Data) -> None:
        row = self.expect("fork", point=point, name=name, nics=0)
        self.machine(name, row)
        observed = self.observe(name, "resume")
        require(
            fingerprint(observed) == fingerprint(expected), "Restored process/lock state differs"
        )
        self.restored += 1

    def retire(self, name: str) -> None:
        self.expect("retire", name=name, machine=self.roles[name], disk=self.disks[name])

    def finish(self, name: str, profile: str, extras: dict[str, str]) -> None:
        state = self.observe(name, "drained")
        expected = {
            **dict.fromkeys(self.jobs + TRAFFIC, "00000"),
            **{"done_" + j: "00000" for j in self.jobs},
            **extras,
        }
        require(state["answers"] == expected, f"Wrong set of completed statements in {name}")
        require(
            all(
                r["state"] == "idle"
                and r["xid"] is None
                and r["began"] is None
                and r["mode"] is None
                and not r["blockers"]
                for r in state["sessions"].values()
            ),
            "A terminal run left an open transaction",
        )
        row = self.expect("check", machine=self.roles[name], profile=profile)
        require(
            same(row["business"], expected_business(self.jobs, profile)),
            "Business or schema invariant lost",
        )
        self.checked += 1
        self.retire(name)

    def control(self, point: str) -> None:
        self.fork(point, "control", self.seed)
        state = self.observe("control", "baseline")
        require(
            open_batches(state, self.jobs)
            and ready(state) == list(TRAFFIC)
            and state["answers"] == dict.fromkeys(self.jobs + TRAFFIC, "00000")
            and state["sessions"]["change"]["state"] == "idle"
            and not blocking_edges(state),
            "Control traffic did not complete under the same batches",
        )
        self.finish("control", "control", {})

    def gated(self, point: str, plan: Plan) -> None:
        name = plan.key + "-gate"
        self.fork(point, name, self.seed)
        state = self.observe(name, "deferred")
        receipts = {"gate_begin": "00000", "probe": "55P03", "gate_rollback": "00000"}
        require(
            state["answers"] == {**dict.fromkeys(self.jobs + TRAFFIC, "00000"), **receipts}
            and not blocking_edges(state)
            and open_batches(state, self.jobs)
            and state["sessions"]["change"]["state"] == "idle",
            "No proof of an immediate guard refusal and successful traffic",
        )
        for x in (
            "retry_begin",
            "retry_gate",
            *(plan.retry_label(name) for name in plan.requests),
            "retry_commit",
        ):
            receipts[x] = "00000"
        self.finish(name, plan.key, receipts)

    def matrix(self, plan: Plan, base: str) -> None:
        key = plan.key
        name = key + "-queue"
        self.fork(base, name, self.seed)
        asked = self.observe(name, "requested")
        check_queue(asked, PLANS["index"] if plan.stacked else plan, self.jobs, probes=False)
        require(
            all(asked["sessions"][t] == self.seed["sessions"][t] for t in TRAFFIC),
            "Customer arrived before the migration",
        )
        if plan.stacked:
            require(
                asked["sessions"]["follow"] == self.seed["sessions"]["follow"],
                "Second DDL arrived too early",
            )
            stacked = self.observe(name, "stacked")
            check_queue(stacked, plan, self.jobs, probes=False)
            require(
                stacked["sessions"]["change"] == asked["sessions"]["change"],
                "First DDL was restarted",
            )
            require(
                all(stacked["sessions"][t] == self.seed["sessions"][t] for t in TRAFFIC),
                "Customer arrived before the second migration",
            )
            asked = stacked
        queued = self.observe(name, "queued")
        check_queue(queued, plan, self.jobs)
        require(
            all(queued["sessions"][k] == asked["sessions"][k] for k in plan.requests),
            "Migration was restarted",
        )
        point = self.checkpoint(name, key + "-blocked")
        predictions = forecast(queued, self.jobs)
        self.expect("forecast", profile=key, point=point, **predictions)
        results = []
        for choice in interventions(self.jobs, plan.stacked):
            role = key + "-" + choice.key
            self.fork(point, role, queued)
            self.expect(
                "act",
                machine=self.roles[role],
                profile=key,
                choice=choice.key,
                actions=list(choice.actions),
            )
            state = self.observe(role, "outcome")
            for actor in (*plan.requests, *TRAFFIC):
                original = queued["sessions"][actor]
                current = state["sessions"][actor]
                require(current["query"] == original["query"], "Foreground query was restarted")
                if current["state"] == "active":
                    require(current["xid"] == original["xid"], "Waiting transaction changed")
            check_queue(state, plan, self.jobs, choice)
            measured = summary_row(state, choice)
            self.expect("outcome", machine=self.roles[role], profile=key, **measured)
            results.append(measured)
            finish = dict.fromkeys(plan.requests, "00000")
            for actor in choice.cancellations:
                finish[actor] = "57014"
                finish[plan.retry_label(actor)] = "00000"
            self.finish(role, key, finish)
        require(
            fingerprint(self.observe(name, "parent-intact")) == fingerprint(queued),
            "The untreated parent changed",
        )
        verdict = {
            "blocked": list(plan.blocked),
            "trials": len(results),
            "matched": sum(
                r["completed"] == predictions["predictions"][r["choice"]] for r in results
            ),
            "minimal": minimal_exits(results),
        }
        self.expect("verdict", profile=key, **verdict)
        self.result[key] = {**verdict, **predictions, "results": results}
        self.retire(name)

    def verify(self) -> Data:
        head = self.expect("run", schema=FORMAT)
        require(re.fullmatch("[0-9a-f]{16}", head["run"]), "Unexpected run identifier")
        require(
            all(
                re.fullmatch("[A-Za-z0-9._+-]{1,80}", head[k]) for k in ["build", "sdk", "locklane"]
            ),
            "Bad build number",
        )
        self.jobs = holders(head["holders"], head["readers"])
        keys = head["profiles"]
        require(keys in PROFILES.values(), "Invalid profiles")
        self.stacked = "convoy" in keys
        seed = self.expect("seed", nics=0, cpus=1, memory_mib=512)
        require(seed["source"] in {"copy", "oci"}, "Bad source type")
        require(seed["architecture"] in {"x86-64", "arm64"}, "Unexpected worker architecture")
        self.machine("seed", seed)
        first = self.observe("seed", "seed")
        require(
            open_batches(first, self.jobs)
            and not blocking_edges(first)
            and first["answers"] == dict.fromkeys(self.jobs, "00000")
            and all(first["sessions"][k]["state"] == "idle" for k in ("change", *TRAFFIC))
            and len({first["sessions"][j]["xid"] for j in self.jobs}) == len(self.jobs),
            "Invalid starting transaction set",
        )
        base = self.checkpoint("seed", "before")
        self.control(base)
        for key in keys:
            plan = PLANS[key]
            self.expect("plan", profile=key, sql=plan.sql, guard=plan.guard)
            self.gated(base, plan)
            self.matrix(plan, base)
        last = self.observe("seed", "source-intact")
        require(fingerprint(last) == fingerprint(first), "Source changed")
        self.expect(
            "cleanup",
            removed={"machines": 1, "points": len(self.points), "disks": 1},
            remaining={"machines": [], "points": [], "disks": []},
        )
        self.expect("complete", run=head["run"])
        require(self.index == len(self.trace), "Extra events after completion")
        return {
            "run": head["run"],
            "postgres": first["version"],
            "architecture": seed["architecture"],
            "profiles": self.result,
            "batches": len(self.jobs),
            "reports": head.get("readers", 0),
            "captures": len(self.points),
            "restores": self.restored,
            "checks": self.checked,
            "duration_ms": self.t,
            "events": self.index,
        }


def verify(rows: list[Data]) -> Data:
    audit = Audit(rows)
    try:
        return audit.verify()
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError) as exc:
        raise Failure(f"Invalid trace near event {audit.index}") from exc
