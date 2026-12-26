# Reproduce and review

## Recorded lab

The four published transcripts use PostgreSQL 17.12 on an ARM64
single-worker Virtax lab. The worker ran inside a local 4-vCPU, 6 GiB
Ubuntu 26.04.1 VM with KVM and Linux 7.0.0-48-generic. The control plane,
worker and ingress shared this lab. The Virtax pool was a 12 GiB sparse
file. Each experiment uses up to three concurrent database machines.
The profiler uses the controller's monotonic clock in milliseconds.
The recorded Python SDK is 0.1.21 and the cluster reports build
`8c7846ee18fee6db`.

The official `postgres:17-alpine` image used here was copied into a
private registry reachable inside the lab. These are the source references
recorded when provisioning. The tag can move over time.

- Multi-platform digest `sha256:84962f84a57fd2e6333de040999ad81cb6497e10bbf428579955fec06c5db325`
- ARM64 manifest `sha256:9124959a4a853dcfc415b43f7f57ba1b40cb44358498014d61bcc5dfc44e0767`

The full run used a copy of a clean, never-booted disk made from that
image. `examples/mixed.jsonl` exercised a fresh OCI start via the private
registry. A direct Docker Hub pull was not exercised end to end from
this lab. The public command defaults to Docker Hub. Substitute a trusted
mirror if the worker needs one.

For a reproducible setup, follow the official [installation guide](https://docs.virtax.dev/setup/install/one-server)
on a Linux server with working KVM. Nested virtualization is optional.
On the development machine the outer VM exposed KVM but the first nested
ARM boot stalled. The [foldyard nested-virtualization write-up](https://twistco.github.io/foldyard/nested-virt/)
helped diagnose interrupt delivery. The test VM's Linux boot parameters
enabled the GICv3 group 0, group 1 and common traps. This was specific to
that outer VM. Locklane makes no kernel or host configuration changes.

One other diagnostic was useful. The cluster's default image architecture
could differ from its sole eligible worker. A newly created image disk
reported x86-64 on an ARM64-only lab, followed by a placement error about
room for the guest. The client now inspects eligible workers, requests
the architecture explicitly and checks the disk before boot.

## Follow one run

The commands below assume an installed CLI, `VIRTAX_API` and
`VIRTAX_API_KEY` in the environment, and `PG17` set to the ID of a trusted
clean OCI disk. Omit `--base-disk "$PG17"` to try the default image.
Use an empty output path for each new run.

```sh
locklane run --base-disk "$PG17" --holders 2 --readers 1 --profile all -o runs/all.jsonl
locklane verify runs/all.jsonl --json
locklane report runs/all.jsonl -o runs/replay.html
locklane run --base-disk "$PG17" --holders 3 --readers 2 --profile convoy -o runs/scale.jsonl
```

In the published `all.jsonl` run, the **before** point is event 4.
The index-only and column-only trials share this ancestor. The two-DDL
queue is event 134. Event 135 captures it, 136 predicts every intervention,
137 starts the first child, and 138 reads that child's restored state.
Look for the first `act` only after those comparisons. The parent check
is 265. The source check is 268. The last two events record cleanup and
completion.

The project counts the three queue parents among the 33 restored guests.
Only the 30 terminal experiments are drained. The parents stay blocked
until discarded. For these 33 restores the observed median to the
control plane's running phase was 32 ms. The median to the first SQL
observation was 1,618 ms. The latter includes a new exec call and the
observer's work. These are local observations from a single run.

```sh
python3 -S - <<'PY'
from pathlib import Path
from statistics import median
from locklane.audit import read_trace, verify

rows = read_trace(Path("examples/all.jsonl"))
result = verify(rows)
forks = [r for r in rows if r["event"] == "fork"]
# seq starts at 1. The next event is at zero-based index seq.
assert all(rows[r["seq"]]["stage"] == "resume" for r in forks)
print(result["duration_ms"], len(forks))
print(median(r["ms"] for r in forks))
print(median(r["ms"] + rows[r["seq"]]["t"] - r["t"] for r in forks))
PY
```

## Interrupted experiments

Every managed object gets a random 16-hex run ID, role and corresponding
name. A fork normally retires its own machine and writable disk. The
outer cleanup removes remaining machines, points and writable disks.
Virtax handles the frozen layers owned by the deleted points.

If interruption or a control plane error prevents cleanup, read the
run ID from the first JSONL line, confirm the process has stopped and
preview its inventory. Replace `RUN_ID` with that exact ID.

```sh
locklane cleanup RUN_ID
locklane cleanup RUN_ID --apply
locklane cleanup RUN_ID
```

The client checks both labels and names before mutation. A crash inside
an in-flight control call can require a second inspection after the
cluster settles. A trace missing its terminal verification sequence is
invalid. A rejected preview, a timeout or a failed call warrants local
inspection with `vx machine list`, `vx point list` and `vx disk list`.

Two opt-in live checks launch their own child runner. On the first trial
they stop **that child process only**. Run them in a disposable lab,
with no other users sharing the run, from the project root.

```sh
python tools/crash_check.py --base-disk "$PG17"
python tools/crash_check.py --base-disk "$PG17" --abrupt
```

The SIGTERM check observed zero remaining run objects. After SIGKILL
the explicit recovery check found 3 machines, 2 points and 3 writable
disks. Two previews agreed. Applying cleanup left an empty scoped
inventory. The base disk was still ready with its original identity and
image metadata in both checks.

## Offline quality checks

```sh
python -m pip install '.[dev]'
python -m pytest
ruff check locklane tests tools
ruff format --check locklane tests tools
mypy locklane tools
```

The mutation tests remove every line of a real two-profile trace in
turn, renumber the remainder, and require rejection. They also alter
lineage, session identities, receipts, blockers, outcomes, schema checks
and cleanup fields. Validation rejects extra fields, duplicate JSON
keys, boolean substitutes for integers and traces larger than 5 MB.
The public replay must exactly equal a fresh export of `examples/all.jsonl`.

Optional inspector checks use Node 22.12+ or 24+ with a supported native
canvas build. They exercise the generated DOM and canvas, including
narrow layouts, raw records and the JSONL download. They evaluate only
the project's own HTML. Do not point this test harness at untrusted pages.

```sh
npm ci --prefix qa --ignore-scripts
npm test --prefix qa
mkdir -p runs
node qa/render.mjs docs/index.html runs/preview
```

The technical film
uses the captured transcript, verified data, actual report actions and
fresh CLI output. FFmpeg with libx264 and a local Python 3.11+ are needed
to render the MP4. Fonts and the output bitstream may differ across systems.

```sh
node qa/film.mjs runs/frames --stills
node qa/film.mjs runs/film
```
