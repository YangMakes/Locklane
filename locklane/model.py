"""The experiment design and its tests, independent of the Virtax SDK."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any

Data = dict[str, Any]
TRAFFIC = ("browse", "reserve")
MIGRATION = "change"
FOLLOW = "follow"
FORMAT = "locklane/3"


class Failure(RuntimeError):
    """One of the experiment's preconditions or invariants did not hold."""


def require(value: object, why: str) -> None:
    if not value:
        raise Failure(why)


@dataclass(frozen=True)
class Request:
    sql: str
    lock: str
    mode: str
    blocked: tuple[str, ...]


INDEX = Request(
    "CREATE INDEX stock_qty ON stock (qty);",
    "SHARE",
    "ShareLock",
    ("reserve",),
)
COLUMN = Request(
    "ALTER TABLE stock ADD COLUMN aisle text NOT NULL DEFAULT 'blue';",
    "ACCESS EXCLUSIVE",
    "AccessExclusiveLock",
    TRAFFIC,
)


@dataclass(frozen=True)
class Plan:
    key: str
    first: Request
    second: Request | None = None

    @property
    def stacked(self) -> bool:
        return self.second is not None

    @property
    def requests(self) -> dict[str, Request]:
        steps = {MIGRATION: self.first}
        if self.second:
            steps[FOLLOW] = self.second
        return steps

    @property
    def sql(self) -> str:
        return " ".join(r.sql for r in self.requests.values())

    @property
    def guard(self) -> str:
        # The two-statement gate obtains the stronger lock before either DDL.
        return f"LOCK TABLE stock IN {(self.second or self.first).lock} MODE NOWAIT;"

    @property
    def blocked(self) -> tuple[str, ...]:
        return tuple(t for t in TRAFFIC if any(t in r.blocked for r in self.requests.values()))

    def retry_label(self, actor: str) -> str:
        return "retry_" + actor if self.stacked else "retry"


PLANS = {
    "column": Plan("column", COLUMN),
    "index": Plan("index", INDEX),
    "convoy": Plan("convoy", INDEX, COLUMN),
}

PROFILES = {"both": ["column", "index"], **{k: [k] for k in PLANS}, "all": list(PLANS)}


def holders(n: int, readers: int = 0) -> tuple[str, ...]:
    require(type(n) is int and 1 <= n <= 3, "Choose one, two or three batch jobs")
    require(type(readers) is int and 0 <= readers < n, "Keep at least one writer in the workload")
    return tuple(("batch_" if i < n - readers else "report_") + c for i, c in enumerate("abc"[:n]))


def actors(jobs: tuple[str, ...], stacked: bool = False) -> tuple[str, ...]:
    return (*jobs, MIGRATION, *((FOLLOW,) if stacked else ()), *TRAFFIC)


@dataclass(frozen=True)
class Intervention:
    commits: tuple[str, ...] = ()
    cancellations: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        pieces = []
        if self.cancellations:
            pieces.append(
                {
                    (MIGRATION,): "withdraw",
                    (FOLLOW,): "withdraw-follow",
                    (MIGRATION, FOLLOW): "withdraw-both",
                }[self.cancellations]
            )
        if self.commits:
            pieces.append("release-" + "".join(n[-1] for n in self.commits))
        return "-".join(pieces) or "hold"

    @property
    def actions(self) -> tuple[str, ...]:
        # All withdrawals happen while the original jobs still hold their locks.
        return (
            tuple("withdraw" if c == MIGRATION else "withdraw-follow" for c in self.cancellations)
            + self.commits
        )


def powerset(names: tuple[str, ...]) -> list[tuple[str, ...]]:
    return [s for n in range(len(names) + 1) for s in itertools.combinations(names, n)]


def interventions(jobs: tuple[str, ...], stacked: bool = False) -> list[Intervention]:
    # A single DDL cancellation restores service on its own. Supersets
    # cannot be minimal. With two DDL actors enumerate the entire lattice.
    if stacked:
        return [
            Intervention(subset, cancelled)
            for cancelled in powerset((MIGRATION, FOLLOW))
            for subset in powerset(jobs)
        ]
    return [Intervention(subset) for subset in powerset(jobs)] + [
        Intervention(cancellations=(MIGRATION,))
    ]


def minimal_exits(results: list[Data]) -> list[str]:
    """Inclusion-minimal successful action sets within the measured matrix."""
    ok = [r for r in results if r["restored"]]
    return [
        row["choice"]
        for row in ok
        if not any(set(other["actions"]) < set(row["actions"]) for other in ok)
    ]


def blocking_edges(state: Data) -> list[list[str]]:
    """Resolve PostgreSQL's reported PIDs, preserving every wait-for edge."""
    sessions = state["sessions"]
    reverse = {row["pid"]: actor for actor, row in sessions.items()}
    require(len(reverse) == len(sessions), "Repeated backend PID")
    edges = []
    for name, row in sessions.items():
        for pid in row["blockers"]:
            require(pid in reverse, f"Unexpected backend outside the workload blocked {name}")
            other = reverse[pid]
            edges.append([name, other])
    return sorted(edges)


def ready(state: Data) -> list[str]:
    return [a for a in TRAFFIC if state["answers"].get(a) == "00000"]


def conflicts(request: Request, jobs: tuple[str, ...]) -> tuple[str, ...]:
    # A stock report takes AccessShare.
    return tuple(h for h in jobs if request is COLUMN or h.startswith("batch_"))


def settled(
    state: Data,
    remaining: tuple[str, ...],
    include_traffic: bool = True,
    ddl: tuple[str, ...] = (MIGRATION,),
) -> bool:
    """Wait for observed receipts or a lock path anchored at a still-open job.

    No expected answer, SQL plan or poll interval determines the result. A
    temporarily waiting client whose blocker is finishing isn't stable yet.
    """
    if not open_batches(state, remaining):
        return False
    sessions = state["sessions"]
    edges = blocking_edges(state)

    def anchored(name: str, visited: frozenset[str]) -> bool:
        if name in visited:
            return False
        if name in remaining:
            return True
        row = sessions[name]
        if row["wait"] != "Lock" or row["granted"] is not False:
            return False
        next_jobs = [b for a, b in edges if a == name]
        return bool(next_jobs) and all(anchored(target, visited | {name}) for target in next_jobs)

    for name in (*ddl, *TRAFFIC) if include_traffic else ddl:
        if name not in sessions:
            return False
        row = sessions[name]
        if name in state["answers"]:
            code = state["answers"][name]
            require(
                code == "00000" or (name in ddl and code == "57014"),
                "Unexpected response from " + name,
            )
            if row["state"] != "idle" or row["blockers"]:
                return False
        elif not anchored(name, frozenset()):
            return False
    return True


def expected_edges(
    plan: Plan, remaining: tuple[str, ...], cancelled: tuple[str, ...] = (), probes: bool = True
) -> list[list[str]]:
    """Independent oracle for this fixture's PG relation locks.

    Writers hold RowExclusive, reports hold AccessShare. The second DDL
    only occurs after an ordinary index request and needs AccessExclusive.
    A pending incompatible request can be a soft blocker without a grant.
    """
    pending: dict[str, Request] = {}
    edges: list[list[str]] = []
    for name, step in plan.requests.items():
        if name in cancelled:
            continue
        wait_for = list(conflicts(step, remaining))
        if step is COLUMN:
            wait_for.extend(pending)
        if wait_for:
            edges.extend([name, h] for h in wait_for)
            pending[name] = step
    if probes:
        edges.extend([t, ddl] for ddl, step in pending.items() for t in step.blocked)
    return sorted(edges)


def forecast(queue: Data, jobs: tuple[str, ...]) -> Data:
    """Predict completions from this queue alone, before creating any trial fork.

    Every admitted request is one autocommit statement. A foreground
    statement can finish once every predecessor has finished. The older
    transactions hold their locks until explicitly released. Cycles,
    follow-on statements and lock upgrades are outside this model.
    """
    edges = blocking_edges(queue)
    stacked = any(node == FOLLOW for node, _ in edges)
    foreground = actors((), stacked)
    waiting_on = {a: {p for name, p in edges if a == name} for a in foreground}
    actual = {name for name in TRAFFIC if queue["answers"].get(name) == "00000"}
    require(
        set(waiting_on[MIGRATION]) <= set(jobs) and waiting_on[MIGRATION], "No active DDL queue"
    )
    require(
        all(traffic in actual or waiting_on[traffic] for traffic in TRAFFIC),
        "No measured outcome for a customer",
    )
    guesses = {}
    for option in interventions(jobs, stacked):
        free = actual | set(option.commits)
        free.update(option.cancellations)
        while True:
            expanded = free | {
                node for node, preds in waiting_on.items() if preds and preds <= free
            }
            if expanded == free:
                break
            free = expanded
        guesses[option.key] = [k for k in TRAFFIC if k in free]
    granted = [pair for pair in edges if queue["sessions"][pair[1]]["granted"] is True]
    queued = [pair for pair in edges if queue["sessions"][pair[1]]["granted"] is False]
    require(len(granted) + len(queued) == len(edges), "A blocker has no observed stock lock")
    return {"behind_holders": granted, "behind_waiters": queued, "predictions": guesses}


def validate_live(state: Data, jobs: tuple[str, ...], stacked: bool = False) -> None:
    sessions = state["sessions"]
    require(
        set(state) == {"postmaster", "version", "listen", "sessions", "answers"},
        "Unrecognized state fields",
    )
    require(
        set(sessions) == set(actors(jobs, stacked)), "Some named PostgreSQL sessions disappeared"
    )
    require(
        type(state["postmaster"]) is int and 0 < state["postmaster"] < 2**53,
        "No database start time",
    )
    require(
        re.fullmatch(r"17\.[0-9]{1,3}", state["version"]),
        "PostgreSQL 17 is required",
    )
    require(state["listen"] == "", "The experiment must only use a Unix socket")
    for name, session in sessions.items():
        require(
            set(session)
            == {
                "pid",
                "born",
                "mode",
                "wait",
                "began",
                "query",
                "state",
                "xid",
                "granted",
                "blockers",
            },
            "Unexpected backend fields",
        )
        require(session["granted"] is None or type(session["granted"]) is bool, "Invalid grant")
        require(
            session["xid"] is None or re.fullmatch(r"[0-9]{1,12}", session["xid"]),
            "Bad transaction ID",
        )
        for key in ("began", "query"):
            require(
                session[key] is None or (type(session[key]) is int and 0 < session[key] < 2**53),
                "Bad session timestamp",
            )
        require(
            type(session["pid"]) is int and 0 < session["pid"] < 2**31, "Bad process identifier"
        )
        require(
            type(session["born"]) is int and state["postmaster"] <= session["born"] < 2**53,
            "Bad session start",
        )
        require(
            session["state"] in {"active", "idle", "idle in transaction"},
            f"Unexpected session state for {name}",
        )
        require(
            isinstance(session["blockers"], list)
            and all(type(pid) is int and pid > 0 for pid in session["blockers"]),
            "Invalid list of waiting PIDs",
        )
        waiting_for = session["blockers"]
        require(waiting_for == sorted(set(waiting_for)), "Ambiguous blocker list")
        # Snapshots are recorded only after the selected actors settle.
        # A receipt found next to an active query is a torn observation.
        if session["state"] == "idle":
            require(
                session["wait"] == "Client"
                and not waiting_for
                and all(session[k] is None for k in ("xid", "began", "mode", "granted")),
                "Idle session shows a live transaction or a stock lock",
            )
            answers = state["answers"]
            completed = name in answers or (name == MIGRATION and "gate_rollback" in answers)
            require((session["query"] is not None) == completed, "Unexpected query receipt")
            if name in jobs:
                require(answers.get("done_" + name) == "00000", "No commit receipt")
        elif session["state"] == "idle in transaction":
            require(
                name in jobs
                and session["wait"] == "Client"
                and session["query"] is not None
                and "done_" + name not in state["answers"]
                and open_batches(state, (name,)),
                "Invalid transaction still holding a stock lock",
            )
        else:
            require(
                name not in jobs
                and name not in state["answers"]
                and session["wait"] == "Lock"
                and waiting_for
                and session["granted"] is False
                and session["mode"] is not None
                and session["began"] is not None
                and session["query"] == session["began"],
                "An active autocommit statement must be waiting on a stock lock",
            )
    for key, code in state["answers"].items():
        require(
            re.fullmatch(r"[a-z_0-9]+", key) and re.fullmatch("[A-Z0-9]{5}", code),
            "Invalid SQL receipt",
        )
    blocking_edges(state)


def identity(state: Data) -> Data:
    return {
        "postmaster": state["postmaster"],
        "sessions": {k: [v["pid"], v["born"]] for k, v in state["sessions"].items()},
    }


def fingerprint(state: Data) -> Data:
    """Only stable state. Backend/transaction start times are in PostgreSQL microseconds."""
    fields = (
        "pid",
        "born",
        "xid",
        "began",
        "query",
        "state",
        "wait",
        "mode",
        "granted",
        "blockers",
    )
    return {
        "version": state["version"],
        "postmaster": state["postmaster"],
        "listen": state["listen"],
        "sessions": {name: {k: row[k] for k in fields} for name, row in state["sessions"].items()},
        "answers": state["answers"],
    }


def open_batches(state: Data, remaining: tuple[str, ...]) -> bool:
    return all(
        state["answers"].get(h) == "00000"
        and (s := state["sessions"].get(h, {})).get("state") == "idle in transaction"
        and s.get("xid") is not None
        and s.get("began") is not None
        and s.get("mode") == ("RowExclusiveLock" if h.startswith("batch_") else "AccessShareLock")
        and s.get("granted") is True
        and not s["blockers"]
        for h in remaining
    )


def check_queue(
    state: Data,
    plan: Plan,
    jobs: tuple[str, ...],
    choice: Intervention = Intervention(),
    probes: bool = True,
) -> None:
    """Check SQLSTATEs and relation waiters against the independent lock oracle."""
    remaining = tuple(j for j in jobs if j not in choice.commits)
    require(open_batches(state, remaining), "A held transaction silently ended")
    expected = expected_edges(plan, remaining, choice.cancellations, probes)
    require(blocking_edges(state) == expected, "Unexpected blocker set")
    blocked = {a for a, _ in expected}
    receipts = dict.fromkeys(jobs, "00000")
    receipts.update({"done_" + j: "00000" for j in choice.commits})
    modes = {name: step.mode for name, step in plan.requests.items()}
    if probes:
        modes.update({"browse": "AccessShareLock", "reserve": "RowExclusiveLock"})
    for name, mode in modes.items():
        session = state["sessions"][name]
        if name in blocked:
            require(
                session["mode"] == mode
                and session["granted"] is False
                and session["state"] == "active",
                "Wrong lock request",
            )
        else:
            receipts[name] = "57014" if name in choice.cancellations else "00000"
            require(session["state"] == "idle", "Unexpected pending request")
    require(state["answers"] == receipts, "Unexpected SQL receipts")


def expected_business(jobs: tuple[str, ...], key: str) -> Data:
    """Expected results for the synthetic stock and the exactly-once side effects."""
    held = {job: 101 if job.startswith("batch_") else 100 for job in jobs}
    return {
        "stock": [99, *held.values(), 100],
        "receipts": {"reserve": 99, "browse": 100, **held},
        "column": key in {"column", "convoy"},
        "all_blue": key in {"column", "convoy"},
        "index": key in {"index", "convoy"},
    }


def summary_row(state: Data, action: Intervention) -> Data:
    served = ready(state)
    return {
        "choice": action.key,
        "actions": list(action.actions),
        "completed": served,
        "edges": blocking_edges(state),
        "restored": len(served) == len(TRAFFIC),
    }
