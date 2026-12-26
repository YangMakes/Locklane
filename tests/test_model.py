from __future__ import annotations

import itertools

import pytest

from locklane.model import (
    PLANS,
    TRAFFIC,
    Failure,
    blocking_edges,
    conflicts,
    expected_business,
    forecast,
    holders,
    interventions,
    minimal_exits,
    settled,
)
from locklane.postgres import Sessions, send_script


def graph():
    """Two business requests wait behind a DDL waiting on a writer and a report."""
    jobs = holders(2, 1)
    sessions = {}

    def add(name, pid, dependencies, mode, held=False):
        sessions[name] = dict(
            pid=pid,
            blockers=dependencies,
            mode=mode,
            granted=held,
            state="idle in transaction" if held else "active",
            xid=str(pid + 10),
            began=pid,
            wait="Client" if held else "Lock",
        )

    add(jobs[0], 1, [], "RowExclusiveLock", True)
    add(jobs[1], 2, [], "AccessShareLock", True)
    add("change", 3, [1, 2], "AccessExclusiveLock")
    add("browse", 4, [3], "AccessShareLock")
    add("reserve", 5, [3], "RowExclusiveLock")
    return jobs, {"sessions": sessions, "answers": dict.fromkeys(jobs, "00000")}


def test_edges_distinguish_granted_from_queue_order():
    jobs, s = graph()
    assert settled(s, jobs)
    result = forecast(s, jobs)
    assert result["behind_holders"] == [["change", "batch_a"], ["change", "report_b"]]
    assert result["behind_waiters"] == [["browse", "change"], ["reserve", "change"]]
    assert result["predictions"] == {
        "hold": [],
        "release-a": [],
        "release-b": [],
        "release-ab": list(TRAFFIC),
        "withdraw": list(TRAFFIC),
    }


def test_prediction_changes_with_observed_graph_alone():
    jobs, s = graph()
    s["sessions"]["change"]["blockers"] = [1]
    assert forecast(s, jobs)["predictions"]["release-a"] == list(TRAFFIC)
    assert not forecast(s, jobs)["predictions"]["release-b"]
    s["sessions"]["browse"].update(
        blockers=[], mode=None, granted=None, state="idle", wait="Client"
    )
    s["answers"]["browse"] = "00000"
    assert forecast(s, jobs)["predictions"]["hold"] == ["browse"]


def test_do_not_measure_a_transient_or_cyclic_wait():
    jobs, s = graph()
    assert not settled(s, (jobs[0],))
    s["sessions"]["change"]["blockers"] = [5]
    assert not settled(s, jobs)
    s["sessions"]["change"].update(blockers=[], state="idle", mode=None)
    assert not settled(s, jobs)


def test_missing_traffic_is_not_a_blocked_request():
    jobs, s = graph()
    s["sessions"]["reserve"]["blockers"] = []
    assert not settled(s, jobs)
    with pytest.raises(Failure):
        forecast(s, jobs)


def test_external_backend_and_pid_alias_are_not_silently_ignored():
    _, s = graph()
    s["sessions"]["change"]["blockers"] = [999]
    with pytest.raises(Failure, match="outside"):
        blocking_edges(s)
    s["sessions"]["change"].update(pid=2, blockers=[])
    with pytest.raises(Failure, match="Repeated"):
        blocking_edges(s)


@pytest.mark.parametrize(("count", "reports"), [(1, 0), (2, 1), (2, 0), (3, 0), (3, 1), (3, 2)])
def test_full_powerset(count, reports):
    jobs = holders(count, reports)
    options = interventions(jobs)
    expected = set(
        itertools.chain.from_iterable(itertools.combinations(jobs, i) for i in range(count + 1))
    )
    assert {o.commits for o in options if not o.cancellations} == expected
    assert len(set(o.key for o in options)) == len(options) == 2**count + 1
    assert len(conflicts(PLANS["index"].first, jobs)) == count - reports
    assert len(conflicts(PLANS["column"].first, jobs)) == count
    assert expected_business(jobs, "column")["stock"] == [99] + [101] * (count - reports) + [
        100
    ] * (reports + 1)


@pytest.mark.parametrize(
    ("count", "reports"), [(0, 0), (2, -1), (2, 2), (4, 0), (True, 0), (2, False)]
)
def test_invalid_matrices(count, reports):
    with pytest.raises(Failure):
        holders(count, reports)


def test_minimal_is_inclusion_not_lowest_cardinality():
    outcomes = [
        {"choice": "ac", "actions": ["a", "c"], "restored": True},
        {"choice": "x", "actions": ["x"], "restored": True},
        {"choice": "a", "actions": ["a"], "restored": False},
        {"choice": "abc", "actions": ["b", "c", "a"], "restored": True},
    ]
    assert minimal_exits(outcomes) == ["ac", "x"]


def test_unexpected_sql_error_aborts_the_measurement():
    jobs, s = graph()
    s["answers"]["browse"] = "23505"
    with pytest.raises(Failure, match="Unexpected"):
        settled(s, jobs)


def test_receipt_failure_surfaces_without_a_timeout():
    class Fake:
        def run(self, script, timeout=0):
            return '{"sessions":{}}\nack.probe 23505'

    session = Sessions(Fake(), holders(1))
    with pytest.raises(Failure, match="23505"):
        session.answers({"probe": "55P03"})


@pytest.mark.parametrize("name", ["", "..", "actor 1", "u/v", "A.", "x\n"])
def test_invalid_receipt_paths(name):
    with pytest.raises(Failure):
        send_script("batch_a", name, "BEGIN;")


def test_literal_quotes_and_percent_signs():
    script = send_script("change", "query", "SELECT '25%';")
    assert "printf %s " in script and "25%" in script and "ack.query" in script
