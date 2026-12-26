# Design and evidence

## Question

A relation lock request in a queue can stop later requests even before the
lock is granted. Which interventions let new customers finish, and what
else has to change to get there?

The [session controller](locklane/postgres.py) builds a database entirely
inside a fresh PostgreSQL 17 Alpine guest. Every measurement in this
repository uses synthetic rows. The two jobs and two customers touch
different primary keys. The report and Browse each read stock and insert
an observation into a separate ledger. Batch A updates stock by +1 and
Reserve updates by −1. Both use a data-modifying CTE to insert the new
quantity into that ledger in the same statement. A primary key on the
actor rejects a duplicate.

The fixture retains at least one stock writer. Up to two additional jobs
can write distinct products or report on them. The experiment synchronizes
on PostgreSQL state and SQLSTATE receipts, never on a chosen delay.

## One PostgreSQL start

```text
new machine   initdb, private Unix socket, long-lived psql actors
  │
  ● before point    jobs open, customer sessions idle
  ├── control                         send customers, drain, check
  ├── per profile   NOWAIT gate       refuse, roll back, serve, retry, check
  └── per profile   queue parent      issue DDL in order, then customers
        │
        ● blocked point               forecast before any intervention
        ├── restored fork             no action
        ├── restored fork             withdraw selected DDL, commit selected jobs
        └── …                         each sibling drained and checked separately
        │
        └── observe untreated queue parent again
  │
  └── observe source again, retire run, verify trace
```

A normal logical backup cannot store a running backend waiting behind an
ungranted request. A [Virtax point](https://docs.virtax.dev/concepts/points)
contains the running machine's memory and frozen disks. Each fork pairs
`FromPoint` with a fresh, writable [disk copy](https://docs.virtax.dev/concepts/disks).
The experiment verifies the point parent, frozen disk, requested restore
source, running boot device and distinct resource IDs.

Each actor is a persistent psql client connected over the guest's Unix
socket. A FIFO is held open read/write across commands. A new `inside.exec`
call can write to it after restoration. There is no outstanding client
stream from the controller across capture. The CLI reads a separate
small file for each statement's SQLSTATE, including expected failures.

A new observer connection reads `pg_stat_activity`, `pg_locks` and
[`pg_blocking_pids`](https://www.postgresql.org/docs/17/functions-info.html).
The observer resolves the stock relation through the catalog without
selecting from the very table that might block it. It cross-checks the
postmaster start time, every actor's PID and backend start time, active
transaction and query timestamps, XIDs, relation locks, blockers and
completed receipts against the frozen observation.

## Prediction, experiment, independent checks

1. **Observe a stable wait.** An actor is done once the receipt exists
   and the connection is idle. Otherwise its ungranted lock must have a
   path to a deliberately open transaction. Every dependency must have
   such an anchor. A cycle, a transient wait or a missing command cannot
   win a trial by timing out.
2. **Record a forecast.** In the observed wait-for graph, mark completed
   customers, selected job commits and explicit withdrawals as free. Add
   any waiter whose predecessors are all free. Iterate to a fixed point.
   Record predicted customer completions for the entire matrix. This code
   reads the graph and acknowledgements. It receives no migration profile
   or expected traffic mask.
3. **Restore and intervene.** Compare every fork with the captured state.
   Withdrawals target only the known DDL PID still waiting for a relation
   lock on this test table under the expected application name. Require
   `57014`. Withdraw all selected requests before committing jobs. Wait for
   the observed post-action state. Record it **before** draining other work.
4. **Check the independent model.** The offline auditor knows the fixture
   and the [PostgreSQL conflict rules](https://www.postgresql.org/docs/17/explicit-locking.html).
   It reconstructs expected lock edges and successful statements without
   consulting the forecast. It also recomputes the forecasts, comparison
   count, retry receipts and inclusion-minimal successful action sets.
5. **Check the end.** Finish all open jobs. Wait for retained migrations.
   Retry each withdrawn statement once in original request order. Require
   every client to be idle, then query stock, per-actor ledger values,
   column type/nullability/values and index validity/readiness/key.
   Reread the untouched queue and source between cleanup stages.

The `NOWAIT` arm starts at the **before** point. It requests the needed
relation lock inside a transaction before any DDL. For the two-change arm
it asks for the stronger lock. A busy table yields `55P03` and a rollback.
After both customers finish and the old jobs commit, it rechecks the lock
and runs the changes inside one transaction. This avoids leaving a gap
between a successful lock probe and its DDL.

## Read the graph

In the [complete recording](examples/all.jsonl), event 134 contains seven
edges. An arrow runs from a waiter to its blocker. Orange edges point to
granted stock locks. Dashed edges point to ungranted, earlier requests.

| Waiter | Requested stock lock | Held blockers | Earlier waiting blockers |
|---|---|---|---|
| Index (`change`) | Share | Batch A | None |
| Add column (`follow`) | AccessExclusive | Batch A, Report B | Index |
| Browse | AccessShare | None | Add column |
| Reserve | RowExclusive | None | Index, Add column |

Two migrations and `n` old jobs give `2^(n+2)` action sets, including the
empty set. With one migration, we measure all `2^n` job subsets plus withdrawal
alone. Adding a job commit to an already successful single withdrawal
cannot make a smaller successful set. The reported options are
**inclusion-minimal**. A two-action option can appear alongside a
three-action option if neither is a subset of the other.

## Interpretation limits

- An observer query and receipt scan are separate operations. The harness
  waits for settled states, compares the restored observations and rejects
  inconsistent traces. It does not take a PostgreSQL-wide atomic snapshot
  of the monitoring views.
- Fixed single-statement customers and no subsequent lock upgrades make
  the forecast tractable. The tool makes no claim about arbitrary SQL,
  prepared transactions, parallel workers, deadlocks, client retries,
  concurrent index creation or unrelated tables. The measured outcome is
  **which** customers finish while jobs stay open. Production latency is outside scope.
- Verification checks the contents and chronology of the file. It cannot
  independently attest to the hardware, origin, time or completeness of
  a fabricated run. For stronger evidence, run it on your own cluster.
- Each experiment has its own disposable guest and no database networking.
  Only use trusted images in a trusted private lab. Resource tags help
  prevent accidents. They do not isolate mutually hostile tenants.
