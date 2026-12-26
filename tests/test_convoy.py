"""A hard blocker and a soft blocker can both point at the same waiter."""

import itertools
from copy import deepcopy
from pathlib import Path

import pytest

from locklane.__main__ import main
from locklane.audit import read_trace, verify
from locklane.model import Failure, holders, interventions
from locklane.options import choose

TRACE = Path(__file__).resolve().parents[1] / "examples" / "convoy.jsonl"


@pytest.fixture(scope="module")
def rows():
    return read_trace(TRACE)


@pytest.fixture(scope="module")
def report(rows):
    return verify(rows)


def test_full_factorial_matrix(report):
    assert (report["captures"], report["restores"], report["checks"]) == (2, 19, 18)
    convoy = report["profiles"]["convoy"]
    assert convoy["matched"] == convoy["trials"] == 16
    assert convoy["minimal"] == ["release-ab", "withdraw-follow-release-a", "withdraw-both"]
    assert convoy["behind_holders"] == [
        ["change", "batch_a"],
        ["follow", "batch_a"],
        ["follow", "report_b"],
    ]
    assert convoy["behind_waiters"] == [
        ["browse", "follow"],
        ["follow", "change"],
        ["reserve", "change"],
        ["reserve", "follow"],
    ]
    assert convoy["predictions"]["withdraw-follow"] == ["browse"]
    assert convoy["predictions"]["release-a"] == []


@pytest.mark.parametrize("n,readers", [(1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (3, 2)])
def test_completeness_and_name_lengths(n, readers):
    jobs = holders(n, readers)
    options = interventions(jobs, True)
    buttons = (*jobs, "withdraw", "withdraw-follow")
    assert {frozenset(o.actions) for o in options} == {
        frozenset(combo)
        for n_buttons in range(len(buttons) + 1)
        for combo in itertools.combinations(buttons, n_buttons)
    }
    assert len({o.key for o in options}) == 2 ** (n + 2) == len(options)
    assert all(len("convoy-" + o.key) <= 36 for o in options)


@pytest.mark.parametrize(
    "line,actor,field,value",
    [
        (20, "follow", "query", 1),
        (21, "follow", "mode", "ShareLock"),
        (22, "reserve", "blockers", []),
        (22, "follow", "blockers", []),
        (28, "change", "query", 1),
        (36, "follow", "state", "idle"),
        (92, "browse", "granted", True),
        (100, "report_b", "wait", "Lock"),
    ],
)
def test_queue_corruption(rows, line, actor, field, value):
    changed = list(rows)
    changed[line - 1] = deepcopy(changed[line - 1])
    changed[line - 1]["state"]["sessions"][actor][field] = value
    with pytest.raises(Failure):
        verify(changed)


@pytest.mark.parametrize(
    "line,label",
    [
        (15, "retry_change"),
        (15, "retry_follow"),
        (94, "retry_follow"),
        (126, "retry_change"),
        (126, "retry_follow"),
    ],
)
def test_incomplete_retry_rejected(rows, line, label):
    changed = list(rows)
    changed[line - 1] = deepcopy(changed[line - 1])
    del changed[line - 1]["state"]["answers"][label]
    with pytest.raises(Failure):
        verify(changed)


def test_options_respect_both_keep_constraints(report):
    options = choose(report, "convoy", ["index", "report_b"])
    assert options["admitted"] == 4
    assert options["options"] == [
        {
            "choice": "withdraw-follow-release-a",
            "steps": ["withdraw column", "commit batch_a"],
            "completed": ["browse", "reserve"],
        }
    ]


def test_one_customer_is_not_the_same_as_two(report):
    fixed = ["index", "report_b", "batch_a"]
    assert choose(report, "convoy", fixed, "browse")["options"][0]["choice"] == "withdraw-follow"
    assert choose(report, "convoy", fixed, "reserve")["options"] == []
    assert choose(report, "convoy", fixed)["options"] == []


def test_supersets_are_removed(report):
    options = choose(report, "convoy", ["batch_a", "report_b"])
    assert [r["choice"] for r in options["options"]] == ["withdraw-both"]


@pytest.mark.parametrize(
    "profile,keep,need",
    [
        ("index", [], "both"),
        ("convoy", ["batch_b"], "both"),
        ("convoy", [], "write"),
    ],
)
def test_unknown_constraints_do_not_silently_do_anything(report, profile, keep, need):
    with pytest.raises(Failure):
        choose(report, profile, keep, need)


def test_options_exit_codes(capsys):
    prefix = [
        "options",
        str(TRACE),
        "--profile",
        "convoy",
        "--keep",
        "report_b",
        "--keep",
        "column",
    ]
    assert main(prefix) == 3
    assert "No measured" in capsys.readouterr().out
    assert main(prefix[:-2]) == 0
    assert "withdraw column" in capsys.readouterr().out
    assert main([*prefix, "--keep", "other"]) == 1
    assert "Selectable actors" in capsys.readouterr().err
