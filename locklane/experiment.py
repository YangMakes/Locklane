"""Replay real active queue prefixes, never start the database twice."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial

import virtax

from .model import (
    MIGRATION,
    PLANS,
    TRAFFIC,
    Data,
    Intervention,
    Plan,
    blocking_edges,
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
    settled,
    summary_row,
    validate_live,
)
from .postgres import Sessions
from .virt import Guest, Lab


class Rehearsal:
    def __init__(self, lab: Lab, batches: int, readers: int = 0):
        self.lab = lab
        self.jobs = holders(batches, readers)
        self.seed: Data = {}
        self.stacked = False
        self.event = lab.event

    def record(self, stage: str, guest: Guest, state: Data) -> Data:
        validate_live(state, self.jobs, self.stacked)
        require(identity(state) == identity(self.seed), "A PostgreSQL backend restarted")
        for name in self.jobs:
            if "done_" + name not in state["answers"]:
                old = self.seed["sessions"][name]
                row = state["sessions"][name]
                require(
                    (old["xid"], old["began"]) == (row["xid"], row["began"]),
                    "Batch transaction changed",
                )
        self.event("observe", stage=stage, machine=guest.id, state=state)
        return state

    @contextmanager
    def restore(
        self, point: virtax.Point, name: str, expected: Data
    ) -> Iterator[tuple[Guest, Sessions]]:
        with self.lab.fork(point, name) as guest:
            session = Sessions(guest, self.jobs, stacked=self.stacked)
            restored = session.observe()
            require(
                fingerprint(restored) == fingerprint(expected),
                f"{name} lost its point's live sessions",
            )
            self.record("resume", guest, restored)
            yield guest, session

    def finish(self, guest: Guest, db: Sessions, plan: Plan | None) -> None:
        done = db.until(
            "all sessions to finish",
            lambda s: (
                all(r["state"] == "idle" for r in s["sessions"].values())
                and len(s["sessions"]) == len(db.names)
            ),
        )
        self.record("drained", guest, done)
        business = db.business()
        profile = plan.key if plan else "control"
        require(
            business == expected_business(self.jobs, profile),
            f"{profile} failed its final data check",
        )
        self.event("check", machine=guest.id, profile=profile, business=business)

    def baseline(self, before: virtax.Point) -> None:
        with self.restore(before, "control", self.seed) as (guest, db):
            db.traffic()
            state = db.answers(dict.fromkeys(TRAFFIC, "00000"))
            require(open_batches(state, self.jobs), "Baseline lost its open transactions")
            self.record("baseline", guest, state)
            db.commit(self.jobs)
            self.finish(guest, db, None)

    def guarded(self, before: virtax.Point, plan: Plan) -> None:
        with self.restore(before, plan.key + "-gate", self.seed) as (guest, db):
            db.send("change", "gate_begin", "BEGIN;")
            db.answers({"gate_begin": "00000"})
            db.send("change", "probe", plan.guard)
            db.answers({"probe": "55P03"})
            db.send("change", "gate_rollback", "ROLLBACK;")
            db.answers({"gate_rollback": "00000"})
            db.traffic()
            state = db.answers(dict.fromkeys(TRAFFIC, "00000"))
            require(
                open_batches(state, self.jobs) and not blocking_edges(state), "NOWAIT left a queue"
            )
            self.record("deferred", guest, state)
            db.commit(self.jobs)
            # Probe and change the table in the *same* new transaction.
            for name, sql in [
                ("retry_begin", "BEGIN;"),
                ("retry_gate", plan.guard),
                *(
                    (plan.retry_label(actor), request.sql)
                    for actor, request in plan.requests.items()
                ),
                ("retry_commit", "COMMIT;"),
            ]:
                db.send(MIGRATION, name, sql)
                db.answers({name: "00000"})
            self.finish(guest, db, plan)

    def replay(self, point: virtax.Point, queue: Data, plan: Plan, choice: Intervention) -> Data:
        role = plan.key + "-" + choice.key
        with self.restore(point, role, queue) as (guest, db):
            self.event(
                "act",
                machine=guest.id,
                profile=plan.key,
                choice=choice.key,
                actions=list(choice.actions),
            )
            remaining = tuple(job for job in self.jobs if job not in choice.commits)
            for name in choice.cancellations:
                db.withdraw(queue, name)
            db.commit(choice.commits)
            state = db.until(
                "all receipts or persistent paths to open transactions",
                lambda s: settled(s, remaining, ddl=tuple(plan.requests)),
            )
            self.record("outcome", guest, state)
            result = summary_row(state, choice)
            self.event("outcome", machine=guest.id, profile=plan.key, **result)
            # First let any surviving DDL finish. Only then retry the
            # withdrawn ones, once each, in the original request order.
            db.commit(remaining)
            db.answers(
                {k: "57014" if k in choice.cancellations else "00000" for k in plan.requests}
            )
            for actor in choice.cancellations:
                label = plan.retry_label(actor)
                db.send(actor, label, plan.requests[actor].sql)
                db.answers({label: "00000"})
            db.answers(dict.fromkeys(TRAFFIC, "00000"))
            self.finish(guest, db, plan)
            return result

    def queued(self, before: virtax.Point, plan: Plan) -> None:
        with self.restore(before, plan.key + "-queue", self.seed) as (guest, db):
            issued: list[str] = []
            for name, request in plan.requests.items():
                db.send(name, name, request.sql)
                issued.append(name)
                current = tuple(issued)
                held_change = db.until(
                    "the migration to reach an open batch",
                    partial(settled, remaining=self.jobs, include_traffic=False, ddl=current),
                )
                require(
                    name not in held_change["answers"], "Migration did not encounter a lock queue"
                )
                self.record("requested" if len(issued) == 1 else "stacked", guest, held_change)
            db.traffic()
            queue = db.until(
                "the measured application queue", lambda s: settled(s, self.jobs, ddl=tuple(issued))
            )
            self.record("queued", guest, queue)
            point = self.lab.checkpoint(guest, plan.key + "-blocked")
            prediction = forecast(queue, self.jobs)
            self.event("forecast", profile=plan.key, point=str(point.id), **prediction)
            results = [
                self.replay(point, queue, plan, choice)
                for choice in interventions(self.jobs, plan.stacked)
            ]
            hits = sum(r["completed"] == prediction["predictions"][r["choice"]] for r in results)
            after = db.observe()
            require(
                fingerprint(after) == fingerprint(queue),
                "An intervention altered the stalled parent",
            )
            self.record("parent-intact", guest, after)
            self.event(
                "verdict",
                profile=plan.key,
                blocked=[t for t in TRAFFIC if t not in ready(queue)],
                trials=len(results),
                matched=hits,
                minimal=minimal_exits(results),
            )
            # The parent is the untreated control and is discarded while
            # still blocked. Every terminal experiment was drained above.

    def run(self, guest: Guest, profiles: list[str]) -> None:
        self.stacked = "convoy" in profiles
        db = Sessions(guest, self.jobs, stacked=self.stacked)
        db.prepare()
        self.seed = db.until("open batches", lambda s: open_batches(s, self.jobs))
        self.record("seed", guest, self.seed)
        before = self.lab.checkpoint(guest, "before")
        self.baseline(before)
        for key in profiles:
            plan = PLANS[key]
            self.event("plan", profile=key, sql=plan.sql, guard=plan.guard)
            self.guarded(before, plan)
            self.queued(before, plan)
        last = db.observe()
        require(
            fingerprint(last) == fingerprint(self.seed), "The original transactions were touched"
        )
        self.record("source-intact", guest, last)
