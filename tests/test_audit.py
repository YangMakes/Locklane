"""Mutation tests on a genuine two-plan trace, requiring no cluster."""

from __future__ import annotations

import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from locklane.__main__ import describe, summary
from locklane.audit import MAX_BYTES, read_trace, verify
from locklane.model import Failure

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "mixed.jsonl"


@pytest.fixture(scope="module")
def original():
    return read_trace(EXAMPLE)


def test_check_an_entire_real_run(original):
    result = verify(original)
    assert result["captures"] == 3
    assert (result["restores"], result["checks"]) == (15, 13)
    assert result["events"] == len(original) == 125
    assert (result["batches"], result["reports"]) == (2, 1)
    assert result["profiles"]["column"]["minimal"] == ["release-ab", "withdraw"]
    assert result["profiles"]["index"]["minimal"] == ["release-a", "withdraw"]
    for plan in result["profiles"].values():
        assert plan["matched"] == plan["trials"] == 5


def test_verify_works_without_importing_sdk():
    result = subprocess.run(
        [sys.executable, "-S", "-m", "locklane", "verify", str(EXAMPLE), "--json"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(result.stdout)["events"] == 125


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\n",
        b"42",
        b"[]",
        b"null",
        b"...",
        b'{"a":1,"a":2}',
        b'{"ses":{"name":3,"name":4}}',
        b"{}\n" * 801,
        b"\x00\xfe",
        b"[" * 2000 + b"]" * 2000,
    ],
)
def test_read_malformed_input(tmp_path, content):
    path = tmp_path / "broken.jsonl"
    path.write_bytes(content)
    with pytest.raises(Failure):
        read_trace(path)


def test_file_limits(tmp_path):
    p = tmp_path / "large.jsonl"
    with p.open("wb") as f:
        f.truncate(MAX_BYTES + 1)
    for path in (p, tmp_path, tmp_path / "missing"):
        with pytest.raises(Failure):
            read_trace(path)


def test_every_event_is_required_even_after_renumbering(original):
    for index in range(len(original)):
        shortened = [
            dict(r, seq=k + 1) for k, r in enumerate(original[:index] + original[index + 1 :])
        ]
        with pytest.raises(Failure):
            verify(shortened)
    with pytest.raises(Failure):
        verify([*original, original[-1]])


# Line numbers refer to the committed 125-event recording, starting at 1.
@pytest.mark.parametrize(
    ("line", "address", "value"),
    [
        (1, "schema", "locklane/1"),
        (1, "build", "</script>"),
        (1, "run", "abc"),
        (1, "seq", True),
        (1, "holders", True),
        (1, "readers", True),
        (1, "profiles", ["index", "column"]),
        (1, "debug", True),
        (2, "nics", 1),
        (2, "cpus", True),
        (2, "memory_mib", 1024),
        (2, "source", "custom"),
        (2, "ms", -1),
        (3, "t", 0),
        (3, "state.postmaster", True),
        (3, "state.listen", "*"),
        (3, "state.version", "17.2x"),
        (3, "state.answers.change", "00000"),
        (3, "state.sessions.report_b.granted", 1),
        (3, "state.sessions.reserve.mode", "RowShareLock"),
        (4, "point", "mch_12345678"),
        (4, "ms", 9999),
        (4, "parent", "mch_12345678"),
        (5, "disk", "changed"),
        (5, "point", "pnt_12345678"),
        (6, "state.sessions.change.born", 2_000_000_000_000_000),
        (6, "state.sessions.browse.pid", 9123),
        (6, "state.sessions.batch_a.xid", "90000"),
        (7, "state.answers.reserve", "57014"),
        (7, "state.answers.irrelevant", "00000"),
        (8, "state.sessions.change.wait", "Lock"),
        (9, "business.column", True),
        (9, "business.stock.0", 98),
        (9, "business.receipts.browse", 99),
        (11, "guard", "LOCK TABLE stock NOWAIT;"),
        (14, "state.answers.probe", "00000"),
        (14, "state.answers.gate_rollback", "57014"),
        (15, "state.answers.retry_gate", "55P03"),
        (16, "business.all_blue", False),
        (20, "state.sessions.change.wait", "Client"),
        (20, "state.sessions.change.mode", "ShareLock"),
        (21, "state.sessions.reserve.blockers", []),
        (21, "state.sessions.change.blockers", [99999]),
        (21, "state.sessions.browse.granted", True),
        (21, "state.answers.early", "00000"),
        (23, "predictions.hold", ["browse"]),
        (23, "behind_waiters", []),
        (25, "state.sessions.change.blockers", []),
        (26, "actions", ["withdraw"]),
        (27, "state.sessions.report_b.xid", None),
        (27, "state.sessions.change.xid", "9988"),
        (28, "completed", ["browse", "reserve"]),
        (28, "restored", 0),
        (29, "state.answers.change", "57014"),
        (30, "business.column", 1),
        (31, "machine", "mch_12345678"),
        (35, "state.answers.done_batch_a", "23505"),
        (35, "state.sessions.report_b.query", 1),
        (35, "state.sessions.batch_a.state", "active"),
        (51, "state.sessions.browse.query", 1),
        (59, "state.answers.change", "00000"),
        (61, "state.answers.retry", "57014"),
        (63, "name", "column-hold"),
        (64, "state.sessions.report_b.began", 1),
        (65, "minimal", ["withdraw"]),
        (65, "matched", 4),
        (66, "name", "index-queue"),
        (70, "state.answers.probe", "57014"),
        (77, "state.sessions.browse.mode", "AccessShareLock"),
        (77, "state.answers.browse", "55P03"),
        (79, "predictions.release-a", ["browse"]),
        (91, "state.answers.change", "23505"),
        (92, "restored", False),
        (94, "business.index", False),
        (94, "business.receipts.reserve", 98),
        (121, "minimal", ["release-ab", "withdraw"]),
        (123, "state.sessions.change.state", "active"),
        (124, "remaining.disks", ["dsk_12345678"]),
        (124, "removed.points", True),
        (125, "run", "ffffffffffffffff"),
    ],
)
def test_reject_damage(original, line, address, value):
    rows = list(original)
    row = rows[line - 1] = deepcopy(rows[line - 1])
    keys = address.split(".")
    for part in keys[:-1]:
        row = row[int(part) if part.isdigit() else part]
    key = int(keys[-1]) if keys[-1].isdigit() else keys[-1]
    if isinstance(row, list) or key in row:
        assert json.dumps(row[key]) != json.dumps(value)
    row[key] = value
    with pytest.raises(Failure):
        verify(rows)


@pytest.mark.parametrize(
    ("new", "old", "key"),
    [
        (32, 24, "disk"),
        (32, 24, "machine"),
        (78, 22, "frozen"),
        (78, 22, "point"),
        (80, 24, "point"),
    ],
)
def test_do_not_reuse_lineage(original, new, old, key):
    rows = list(original)
    rows[new - 1] = dict(rows[new - 1], **{key: rows[old - 1][key]})
    with pytest.raises(Failure):
        verify(rows)


def test_transcript_matches_measured_sequence_and_final_verifier():
    events = read_trace(ROOT / "examples" / "all.jsonl")
    run = verify(events)
    assert (run["events"], run["captures"], run["restores"], run["checks"]) == (270, 4, 33, 30)
    assert sum(v["matched"] for v in run["profiles"].values()) == 26
    transcript = [
        f"{r['t'] / 1000:7.2f}s   {describe(r)}" for r in events if describe(r)
    ] + summary(run).splitlines()
    assert transcript == (ROOT / "examples" / "all.log").read_text(encoding="utf-8").splitlines()


def test_largest_matrix_preserves_two_reports():
    events = read_trace(ROOT / "examples" / "scale.jsonl")
    run = verify(events)
    assert run["reports"] == 2
    assert (run["restores"], run["checks"]) == (35, 34)
    profile = run["profiles"]["convoy"]
    assert profile["matched"] == profile["trials"] == 32
    assert profile["minimal"] == ["release-abc", "withdraw-follow-release-a", "withdraw-both"]


@pytest.mark.parametrize(
    "field,replacement", [("architecture", "none"), ("nics", False), ("cpus", 1.0)]
)
def test_bad_boot_inventory(original, field, replacement):
    events = list(original)
    events[1] = dict(events[1], **{field: replacement})
    with pytest.raises(Failure):
        verify(events)
