# Locklane

**Try different recoveries on the very same live PostgreSQL lock queue.**

A stock lookup and a reservation stall behind two migrations. Can we let
both customers finish **without closing a long report or canceling the index**?
Locklane captures the stalled VM, runs each intervention on an isolated
Virtax fork and checks the database again after the queue drains.

[Try the 16 forks](https://yangmakes.github.io/Locklane/) · [Watch the 2:12 run replay](https://yangmakes.github.io/Locklane/demo.html) · [Download the trace](examples/all.jsonl) · [Read the experiment design](DESIGN.md)

[![PostgreSQL wait graph for the writer, report, index, column change and two customers](docs/poster.png)](https://yangmakes.github.io/Locklane/demo.html)

## Try it in a minute

From this checkout or an unpacked source release, use Python 3.11 or later.
All three offline commands use only Python's standard library.

```sh
python3 -S -m locklane verify examples/all.jsonl
python3 -S -m locklane options examples/all.jsonl --profile convoy --keep report_b --keep index
python3 -S -m locklane report examples/all.jsonl -o replay.html
```

Open `replay.html` locally. Select **Queue both**, then try the actions below.
The graph shows the observation before draining outstanding work. Expand
**Backend identities, waits and SQLSTATEs** for the raw PostgreSQL view at
resume, measurement or drain.

| Action on this fork | Browse | Reserve | Evidence in the JSONL |
|---|---|---|---|
| Do nothing | waits | waits | 140 |
| Commit Batch A | waits | waits | 148 |
| Withdraw only the column change | done | waits | 204 |
| [Withdraw the column change and commit A](https://yangmakes.github.io/Locklane/#profile=convoy&case=withdraw-follow-release-a) | done | done | 212 |
| Withdraw both migrations | done | done | 236 |

With both constraints in the example, four of the sixteen forks qualify.
Just one of the four serves both customers. The report stays open, the index
finishes, and the column is added on retry. Event 215 checks stock
`[99,101,100,100]`, four distinct ledger receipts, a valid index and the
new column across every row.

`options` searches measured interventions. Repeat `--keep` to keep a job
open (`batch_a`, `report_b`) or forbid withdrawing a migration (`index`,
`column`). Pass `--need browse` or `--need reserve` to change the target.
Exit status 3 means no measured solution under those constraints. Invalid
input and failed checks have distinct nonzero status. Use `--json` with
`verify` or `options` for machine-readable results.

## Run a new rehearsal

Use a **disposable Virtax lab** with capacity for a peak of three 1-vCPU,
512 MiB guests, their writable disk layers and up to four points. See the
[one-server guide](https://docs.virtax.dev/setup/install/one-server)
for Linux, KVM, storage and kernel requirements. Use a trusted PostgreSQL
17 Alpine image. The cluster needs registry access. The database guests
run with one boot disk, **zero NICs** and socket-only PostgreSQL.

1. Configure `VIRTAX_API` and `VIRTAX_API_KEY` in your own shell as documented
   for the [Python SDK](https://docs.virtax.dev/reference/python-sdk).
   Check `vx node list`. The key needs cluster and node reads, the ability
   to manage the lab machines, disks and points, and in-guest exec.
2. Install in an isolated environment. Run from the project root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
locklane run --profile all --holders 2 --readers 1 -o runs/demo.jsonl
locklane verify runs/demo.jsonl
locklane report runs/demo.jsonl -o runs/demo.html
```

Use a fresh output path each time. For a quick smoke test choose
`--profile index --holders 1`. For the largest single matrix choose
`--profile convoy --holders 3 --readers 2`. At least one holder must be
a writer.

| Profile | Changes queued | Trials with two holders |
|---|---|---:|
| `column` | Add a defaulted, non-null text column | 5 |
| `index` | Build a regular index on quantity | 5 |
| `both` (default) | Column and index **separately** from one before point | 10 |
| `convoy` | Index, then column, on independent live backends | 16 |
| `all` | All three scenarios with one control and a guard per scenario | 26 |

The default image reference is `docker.io/library/postgres:17-alpine`.
For a private mirror use `--image REGISTRY/PATH:TAG --credentials ID`
with a registry credential **ID** already on the cluster. Alternatively
pass `--base-disk ID` for a clean, never-booted 17 Alpine OCI disk.
Locklane copies the disk and leaves the original intact. On mixed CPU
clusters choose `--arch arm64` or `--arch x86-64`. The client reads the
worker architectures before requesting the image.

## Why a machine point matters

The first point holds two open transactions. A control fork shows both
customer statements can finish beside them. Separate forks then introduce
the migrations. At each stall, a second-level point preserves the running
database, backend processes, client connections, lock queue and receipts.
The forecast uses the observed wait graph before the first intervention.

Each restored machine gets a private copy of the frozen disk. The harness
compares the restored state with the source **before** sending a command.
It records a result only when each request has a receipt or a wait path to
a deliberately open transaction. The harness then drains the queue, retries
withdrawn work once and checks the final business state. Finally it reads
the untouched parent again.

[Design, assumptions and failure recovery](DESIGN.md) ·
[Reproduction notes, crash tests and timing](REPRODUCE.md)

## Recorded evidence

These are observations from one ARM64 lab on a synthetic workload.

| Recording | Source | Predictions matched | Restores | End states |
|---|---|---:|---:|---:|
| [All three scenarios](examples/all.jsonl) · [stdout](examples/all.log) | clean disk copy | 26 / 26 | 33 | 30 |
| [Two independent changes](examples/mixed.jsonl) | OCI via private mirror | 10 / 10 | 15 | 13 |
| [Two simultaneous changes](examples/convoy.jsonl) | clean disk copy | 16 / 16 | 19 | 18 |
| [One writer and two reports](examples/scale.jsonl) | clean disk copy | 32 / 32 | 35 | 34 |

Verify a trace before relying on it. Verification checks internal
consistency, coverage and the expected state transitions. A coherent
fabricated trace could still pass. The tool has a fixed fixture, no
production connection string and no facility to run arbitrary migrations.
The observed exits depend on this workload and its ordering.

## What was built during the Virtax Holiday Hackathon

The Python orchestration, in-guest SQL and session harness, lock-graph
forecaster, independent relation-lock checks, fork matrix, constraint
query, trace verifier, offline inspector, tests and film renderer were
created for the [December 2026 event](https://virtax.dev/hackathon/).
All included experiments were run during the event. No earlier project
code is included.

OpenAI Codex implemented and tested this project autonomously on behalf
of YangMakes. The silent film is an edited playback of captured console
output and database observations, with scripted selections in the report.
The demonstration uses the same graph renderer as the report.

The original source and recordings are available under the [MIT license](LICENSE).
Virtax, PostgreSQL, Python, the lab tools and optional rendering dependencies
are separate projects under their own licenses.
