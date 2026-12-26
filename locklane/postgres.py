"""Control persistent psql sessions inside a disposable, socket-only guest."""

from __future__ import annotations

import json
import re
import shlex
import time
from collections.abc import Callable
from typing import Protocol

from .model import Data, Failure, actors, require

HOME = "/tmp/locklane"
PSQL = f"psql --no-psqlrc -qAt -P pager=off -h {HOME} -d postgres"
BOOT = f"""set -eu
umask 077
mkdir -m700 {HOME}
data=/var/lib/postgresql/locklane
initdb -D "$data" -U postgres --locale=C --encoding=UTF8 --auth-local=peer --auth-host=reject >{HOME}/init.log 2>&1
pg_ctl -w -D "$data" -l {HOME}/pg.log -o "-h '' -k {HOME} -c shared_buffers=32MB -c max_connections=24 -c autovacuum=off" start
"""

# No access to stock itself here. Even an observer could block behind the DDL.
# Lock identity, transaction age and backend age come from the database, not the orchestrator.
OBSERVE = """
WITH sessions AS (
    SELECT substr(application_name, 4) AS name, pid,
           (extract(epoch from backend_start)*1000000)::bigint AS born,
           backend_xid::text AS xid,
           (extract(epoch from xact_start)*1000000)::bigint AS began,
           (extract(epoch from query_start)*1000000)::bigint AS query,
           state, wait_event_type AS wait,
           ARRAY(SELECT unnest(pg_blocking_pids(pid)) ORDER BY 1) AS blockers
      FROM pg_stat_activity
     WHERE datname = current_database() AND left(application_name, 3) = 'll_'
), snapshot AS (
    SELECT s.*, l.mode, l.granted
      FROM sessions s LEFT JOIN LATERAL (
        SELECT mode, granted FROM pg_locks
         WHERE locktype='relation' AND pid=s.pid
           AND relation=(SELECT oid FROM pg_class WHERE relname='stock' AND relnamespace='public'::regnamespace)
         ORDER BY granted, mode DESC LIMIT 1
      ) l ON true
)
SELECT json_build_object(
  'postmaster', (extract(epoch from pg_postmaster_start_time())*1000000)::bigint,
  'version', current_setting('server_version'),
  'listen', current_setting('listen_addresses'),
  'sessions', COALESCE((SELECT json_object_agg(name, to_jsonb(snapshot)-'name') FROM snapshot),'{}'::json)
);
"""

BUSINESS = """
SELECT json_build_object(
  'stock', (SELECT array_agg(qty ORDER BY sku) FROM stock),
  'receipts', (SELECT json_object_agg(actor,qty) FROM ledger),
  'column', EXISTS (
      SELECT 1 FROM pg_attribute
       WHERE attrelid='stock'::regclass AND attname='aisle' AND attnotnull
         AND atttypid='text'::regtype AND NOT attisdropped
  ),
  'all_blue', (SELECT bool_and((to_jsonb(s)->>'aisle') IS NOT DISTINCT FROM 'blue') FROM stock s),
  'index', EXISTS (
      SELECT 1 FROM pg_index i JOIN pg_class c ON i.indexrelid=c.oid
       WHERE c.relname='stock_qty' AND i.indrelid='stock'::regclass AND i.indisvalid
         AND i.indisready AND pg_get_indexdef(c.oid,1,true)='qty'
  )
)
"""


def setup_sql(n: int) -> str:
    return f"""
    CREATE TABLE stock(sku integer PRIMARY KEY, qty integer NOT NULL CHECK(qty>=0));
    INSERT INTO stock SELECT k, 100 FROM generate_series(1,{n + 2}) k;
    CREATE TABLE ledger(actor text PRIMARY KEY, qty integer NOT NULL);
    """


def batch_sql(name: str, sku: int) -> str:
    if name.startswith("batch_"):
        return write_sql(name, sku, 1)
    # The report records an observation in the separate ledger. It only reads stock.
    return f"INSERT INTO ledger SELECT '{name}', qty FROM stock WHERE sku={sku};"


def write_sql(actor: str, sku: int, delta: int) -> str:
    # Updating the row and recording the result must commit as a single transaction.
    return f"""WITH changed AS (
        UPDATE stock SET qty=qty+({delta}) WHERE sku={sku} RETURNING qty
    ) INSERT INTO ledger SELECT '{actor}', qty FROM changed;"""


class Runner(Protocol):
    def run(self, script: str, timeout: int = 20) -> str: ...


def actor_script(name: str) -> str:
    # Keep a read/write descriptor across client commands and checkpoint forks.
    # A new writer can connect after a restore, without inheriting a host-side RPC.
    return f"""
    mkfifo {name}.fifo
    ( exec 7<> {name}.fifo
      exec env PGAPPNAME=ll_{name} {PSQL} -v ON_ERROR_STOP=off <&7
    ) </dev/null >{name}.log 2>&1 &
    """


def send_script(name: str, label: str, statement: str) -> str:
    if not all(re.fullmatch(r"[a-z_0-9]+", s) for s in (name, label)):
        raise Failure("Invalid control name")
    # Capture the SQLSTATE of this statement even for expected NOWAIT / cancel errors.
    message = (
        statement.rstrip()
        + "\n"
        + f"\\set rc :SQLSTATE\n\\o {HOME}/ack.{label}\n\\qecho :rc\n\\o\n"
    )
    return f"""
    cd {HOME}
    test -p {name}.fifo
    test ! -e ack.{label}
    printf %s {shlex.quote(message)} > {name}.fifo
    """


class Sessions:
    def __init__(
        self, machine: Runner, jobs: tuple[str, ...], patience: float = 15, *, stacked: bool = False
    ):
        self.machine = machine
        self.jobs = jobs
        self.names = actors(jobs, stacked)
        self.patience = patience

    def query(self, statement: str) -> str:
        return self.machine.run(f"{PSQL} -v ON_ERROR_STOP=on -c {shlex.quote(statement)}")

    def observe(self) -> Data:
        script = f"""
        set -e
        cd {HOME}
        {PSQL} -v ON_ERROR_STOP=on -c {shlex.quote(OBSERVE)}
        for f in ack.*; do
          test -s "$f" || continue
          printf '%s ' "$f"
          cat "$f"
        done
        """
        lines = self.machine.run(script).splitlines()
        state = json.loads(lines[0])
        answers = {}
        for line in lines[1:]:
            tag, code = line.removeprefix("ack.").split()
            require(tag not in answers, "Repeated receipt")
            answers[tag] = code
        state["answers"] = answers
        return state

    def until(self, description: str, predicate: Callable[[Data], bool]) -> Data:
        end = time.monotonic() + self.patience
        while True:
            data = self.observe()
            if predicate(data):
                return data
            if time.monotonic() >= end:
                compact = {
                    a: [s["state"], s["wait"], s["mode"], s["blockers"]]
                    for a, s in data["sessions"].items()
                }
                raise Failure(
                    f"Timed out waiting for {description}. Sessions {compact}. Receipts {data['answers']}"
                )
            time.sleep(0.04)

    def send(self, actor: str, label: str, sql: str) -> None:
        require(actor in self.names, "Unknown session")
        self.machine.run("set -e\n" + send_script(actor, label, sql), timeout=5)

    def send_all(self, requests: list[tuple[str, str, str]]) -> None:
        if not requests:
            return
        require(all(actor in self.names for actor, _, _ in requests), "Unknown session")
        self.machine.run("set -e\n" + "\n".join(send_script(*req) for req in requests), timeout=6)

    def answers(self, expected: dict[str, str]) -> Data:
        def done(snapshot: Data) -> bool:
            statuses = snapshot["answers"]
            for name, want in expected.items():
                if name in statuses:
                    require(
                        statuses[name] == want,
                        f"{name} returned SQLSTATE {statuses[name]} instead of {want}",
                    )
            # The activity sample precedes the receipt reads. If a command
            # just finished, take a fresh sample before recording its state.
            return expected.keys() <= statuses.keys() and all(
                s["wait"] == "Client" or s["wait"] == "Lock" for s in snapshot["sessions"].values()
            )

        return self.until("SQL receipts " + ", ".join(expected), done)

    def prepare(self) -> None:
        self.machine.run(BOOT, timeout=90)
        self.query(setup_sql(len(self.jobs)))
        self.machine.run(
            "set -e\ncd " + HOME + "\n" + "\n".join(actor_script(n) for n in self.names)
        )
        self.until("all actor connections", lambda s: set(s["sessions"]) == set(self.names))
        self.send_all(
            [(name, name, "BEGIN;\n" + batch_sql(name, i + 2)) for i, name in enumerate(self.jobs)]
        )
        self.answers(dict.fromkeys(self.jobs, "00000"))

    def traffic(self) -> None:
        self.send_all(
            [
                (
                    "browse",
                    "browse",
                    f"INSERT INTO ledger SELECT 'browse',qty FROM stock WHERE sku={len(self.jobs) + 2};",
                ),
                ("reserve", "reserve", write_sql("reserve", 1, -1)),
            ]
        )

    def commit(self, jobs: tuple[str, ...]) -> None:
        require(set(jobs) <= set(self.jobs), "Only the open batches can be committed")
        if jobs:
            self.send_all([(h, "done_" + h, "COMMIT;") for h in jobs])
            self.answers({"done_" + h: "00000" for h in jobs})

    def withdraw(self, at: Data, actor: str) -> None:
        require(
            actor in ("change", "follow") and actor in self.names, "Only cancel an experiment DDL"
        )
        pid = at["sessions"][actor]["pid"]
        require(type(pid) is int and pid > 0, "Invalid change PID")
        # Never target an arbitrary PID. This connection belongs to the test
        # database and must still be waiting on the same relation in this copy.
        answer = self.query(f"""
            SELECT pg_cancel_backend(pid)
              FROM pg_stat_activity a
             WHERE pid={pid} AND application_name='ll_{actor}'
               AND datname=current_database() AND wait_event_type='Lock'
               AND EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid=a.pid
                   AND l.locktype='relation' AND NOT l.granted
                   AND l.relation=(SELECT oid FROM pg_class WHERE relname='stock'
                       AND relnamespace='public'::regnamespace))
        """)
        require(answer == "t", "The waiting migration could not be withdrawn")
        self.answers({actor: "57014"})

    def business(self) -> Data:
        return json.loads(self.query("SET statement_timeout='4s'; " + BUSINESS))
