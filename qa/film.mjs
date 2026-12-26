// Animated technical walkthrough of one measured run, with captured stdout.
// The inspector selections below are exercised on the real offline HTML.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { once } from "node:events";
import { readFileSync, mkdirSync, writeFileSync, mkdtempSync, rmSync, copyFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createCanvas } from "@napi-rs/canvas";
import { inspect } from "./render.mjs";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const dest = resolve(process.argv[2] || "private");
const shots = process.argv.includes("--stills");
mkdirSync(dest, { recursive: true });
const html = inspect(resolve(root, "docs/index.html"));
const get = html.get;
const { rows, summary: run, jobs } = JSON.parse(get("#data").textContent);
const P = html.window.LocklanePlot;
const ev = (n) => rows[n - 1];
const lines = readFileSync(resolve(root, "examples/all.log"), "utf8").trimEnd().split("\n");
const cli = (options, input, expected = 0) => {
  const run = spawnSync(process.env.PYTHON || "python3", ["-S", "-m", "locklane", ...options], {
    cwd: root,
    encoding: "utf8",
    input,
  });
  assert.equal(run.status, expected, run.stderr);
  return (run.stdout + run.stderr).trimEnd().split("\n");
};
const verdict = cli(["verify", "examples/all.jsonl"]);
const solution = cli([
  "options",
  "examples/all.jsonl",
  "--profile",
  "convoy",
  "--keep",
  "report_b",
  "--keep",
  "index",
]);
const stage = mkdtempSync(resolve(tmpdir(), "locklane-film-"));
let built;
try {
  mkdirSync(resolve(stage, "examples"));
  copyFileSync(resolve(root, "examples/all.jsonl"), resolve(stage, "examples/all.jsonl"));
  const b = spawnSync(
    process.env.PYTHON || "python3",
    ["-S", "-m", "locklane", "report", "examples/all.jsonl", "-o", "replay.html"],
    { cwd: stage, env: { ...process.env, PYTHONPATH: root }, encoding: "utf8" },
  );
  assert.equal(b.status, 0, b.stderr);
  assert.deepEqual(
    readFileSync(resolve(stage, "replay.html")),
    readFileSync(resolve(root, "docs/index.html")),
  );
  built = b.stdout.trimEnd();
} finally {
  rmSync(stage, { recursive: true, force: true });
}
assert.deepEqual(lines.slice(-5), verdict);
assert.deepEqual(
  rows,
  readFileSync(resolve(root, "examples/all.jsonl"), "utf8")
    .trim()
    .split("\n")
    .map((l) => JSON.parse(l)),
);
assert.equal(run.events, 270);
assert.equal(run.restores, 33);
assert.deepEqual(ev(134).state, ev(138).state);
assert.deepEqual(ev(134).state, ev(265).state);
assert.deepEqual(ev(3).state, ev(268).state);
const forks = rows.filter((r) => r.event === "fork");
const mid = (x) => x.slice().sort((a, b) => a - b)[Math.floor(x.length / 2)];
const running = mid(forks.map((f) => f.ms)),
  first = mid(forks.map((f) => f.ms + ev(f.seq + 1).t - f.t));
const queue = ev(134),
  forecast = ev(136);
const acts = ["batch_a", "report_b", "withdraw", "withdraw-follow"];
const actions = ["Commit Batch A", "Commit Report B", "Withdraw index", "Withdraw column"];
const cases = {};
for (const key of [
  "hold",
  "release-a",
  "withdraw-follow",
  "withdraw-follow-release-a",
  "withdraw-both",
  "release-ab",
  "gate",
  "control",
]) {
  get("#reset").click();
  const outcome = run.profiles.convoy.results.find((r) => r.choice === key);
  if (outcome) for (const a of outcome.actions) get('[data-action="' + a + '"]').click();
  else get('[data-case="' + key + '"]').click();
  const entry = JSON.parse(get("#observation-json").textContent);
  const selected = acts.map(
    (a) => get('[data-action="' + a + '"]').getAttribute("aria-pressed") === "true",
  );
  assert.deepEqual(entry, ev(entry.seq));
  if (outcome) assert.equal(get("#trials .chosen button").dataset.choice, key);
  cases[key] = { entry, selected };
}
assert.deepEqual(html.errors, []);
const W = 1600,
  H = 900,
  FPS = 24,
  end = 132;
const canvas = createCanvas(W, H),
  c = canvas.getContext("2d");
const sans = '"Helvetica Neue", "Segoe UI", "Liberation Sans", Arial, sans-serif';
const mono = 'Menlo, Consolas, "Liberation Mono", monospace';
const paper = "#f6f5ee",
  ink = "#112f2b",
  dim = "#536963",
  line = "#d0dacf",
  forest = "#0c2c29",
  teal = "#12624e",
  mint = "#c4f293",
  apricot = "#ffbd86",
  lavender = "#c6c4ff",
  white = "#fffefa",
  fog = "#bbd2c8";
const stamp = (r) => (r.t / 1000).toFixed(2) + "s   •   #" + r.seq;
const times = [0, 8, 18, 25, 31, 37, 47, 58, 65, 72, 82, 94, 103, 112, 122, end];
const part = [
  "Incident",
  "Capture",
  "Control",
  "Column",
  "Index",
  "Convoy",
  "Fork",
  "Trial 02",
  "Trial 09",
  "Trial 10",
  "Results",
  "Prevention",
  "Integrity",
  "Constraints",
  "Verification",
];
function rect(x, y, w, h, r, fill, stroke = null, lw = 1.5) {
  c.beginPath();
  c.roundRect(x, y, w, h, r);
  c.fillStyle = fill;
  c.fill();
  if (stroke) {
    c.lineWidth = lw;
    c.strokeStyle = stroke;
    c.stroke();
  }
}
function txt(s, x, y, px, color = ink, weight = 500, family = sans, align = "left", max = 1470) {
  c.font = weight + " " + px + "px " + family;
  c.textAlign = align;
  c.textBaseline = "middle";
  c.fillStyle = color;
  const width = c.measureText(String(s)).width;
  if (width > max * 1.16) throw Error("Line too long " + s + " (" + width + " vs " + max + ")");
  c.fillText(String(s), x, y, max);
}
function label(s, x, y, clr = dim, max = 620, px = 17) {
  txt(s, x, y, px, clr, 600, mono, "left", max);
}
function rule(x1, y1, x2, y2, col = line, w = 1.5) {
  c.beginPath();
  c.lineWidth = w;
  c.strokeStyle = col;
  c.moveTo(x1, y1);
  c.lineTo(x2, y2);
  c.stroke();
}
function badge(s, x, y, w, bg, fg, sz = 17) {
  rect(x, y, w, 36, 10, bg);
  txt(s, x + w / 2, y + 18, sz, fg, 600, mono, "center", w - 17);
}
function top(t, i, heading) {
  c.fillStyle = paper;
  c.fillRect(0, 0, W, H);
  rect(60, 35, 45, 45, 12, forest);
  c.save();
  c.translate(61, 37);
  c.strokeStyle = mint;
  c.lineWidth = 3.7;
  c.lineCap = "round";
  c.beginPath();
  c.moveTo(10, 30);
  c.lineTo(16, 30);
  c.quadraticCurveTo(21, 30, 21, 25);
  c.lineTo(21, 17);
  c.quadraticCurveTo(21, 12, 26, 12);
  c.lineTo(32, 12);
  c.moveTo(10, 12);
  c.quadraticCurveTo(15, 12, 15, 17);
  c.lineTo(15, 21);
  c.moveTo(27, 21);
  c.lineTo(27, 25);
  c.quadraticCurveTo(27, 30, 32, 30);
  c.stroke();
  c.restore();
  txt("Locklane", 119, 57, 32, ink, 700);
  rule(286, 40, 286, 75);
  txt("PostgreSQL on Virtax", 311, 57, 23, dim);
  label("RUN REPLAY   /   " + run.run, 915, 57, dim, 420, 17);
  badge(part[i].toUpperCase(), 1347, 39, 193, forest, mint, 17);
  txt(heading, 58, 147, 53, ink, 680, sans, "left", 1480);
  rule(61, 835, 1539, 835, line, 4);
  const pos = 61 + (1478 * t) / end;
  rule(61, 835, pos, 835, teal, 5);
  rect(pos - 5, 830, 10, 10, 5, teal);
  label(
    "RECORDED DATA   /   PG " +
      run.postgres +
      "   /   " +
      run.architecture +
      "   /   VIRTAX SDK " +
      rows[0].sdk,
    61,
    866,
    dim,
    940,
    16,
  );
  txt(
    "Edited for time    ·    " +
      String(Math.floor(t / 60)).padStart(2, "0") +
      ":" +
      String(Math.floor(t % 60)).padStart(2, "0") +
      "  /  02:12",
    1539,
    866,
    16,
    dim,
    500,
    mono,
    "right",
    505,
  );
}
function foot(first, second) {
  txt(first, 63, 754, 30, ink, 600, sans, "left", 1474);
  txt(second, 63, 798, 23, dim, 450, sans, "left", 1474);
}
function graph(entry, t, profile = "convoy", variant = "trial") {
  const g = P.graph(entry.state, profile, jobs, variant);
  rect(60, 206, 1000, 504, 24, forest);
  c.save();
  c.translate(80, 242);
  P.draw(c, g, { time: t });
  c.restore();
  c.save();
  c.setLineDash([6, 6]);
  rule(403, 677, 440, 677, lavender, 3);
  c.restore();
  rule(110, 677, 147, 677, apricot, 3);
  txt("Held lock", 162, 677, 19, fog);
  txt("Earlier request", 455, 677, 19, fog);
  txt(stamp(entry), 1018, 677, 18, mint, 600, mono, "right", 330);
}
function card(title) {
  rect(1081, 206, 459, 504, 24, white, line);
  label(title, 1113, 245, teal, 403);
  rule(1113, 272, 1507, 272);
}
function pair(i, k, v, detail = false) {
  const y = 312 + i * 96;
  txt(k, 1113, y, 20, dim);
  txt(v, 1113, y + 36, detail ? 21 : 27, ink, 640, detail ? mono : sans, "left", 391);
}
function side(t, entry, profile, title) {
  card(title);
  const names =
    profile === "convoy" ? ["change", "follow", "reserve", "browse"] : ["change", "reserve", "browse"];
  names.forEach((name, i) => {
    const row = entry.state.sessions[name];
    const result = row.blockers.length
      ? "waits for " + row.blockers.join(", ")
      : entry.state.answers[name]
        ? "done"
        : "idle";
    pair(i, P.person(name, profile) + "   ·   PID " + row.pid, result, true);
  });
}
function trial(t, which, u) {
  const pre = u < 1.4;
  const shown = pre ? "hold" : which;
  const { entry, selected } = cases[shown];
  graph(entry, t);
  card((pre ? "NO ACTION" : "INSPECTOR") + "    /    EVENT " + entry.seq);
  actions.forEach((a, k) => {
    const on = selected[k],
      y = 292 + k * 65;
    if (cases[which].selected[k] && u < 2.25) {
      const delta = 4 + 2 * Math.sin(5 * u);
      rect(1107 - delta, y - delta, 407 + delta * 2, 53 + delta * 2, 15, "#d9efdd", teal);
    }
    rect(1107, y, 407, 53, 12, on ? "#e4f5d8" : white, on ? "#61966f" : line);
    rect(1126, y + 15, 23, 23, 6, on ? teal : white, on ? teal : "#afc0b1");
    if (on) {
      rule(1131, y + 26, 1136, y + 31, white, 2.7);
      rule(1136, y + 31, 1145, y + 21, white, 2.7);
    }
    txt(a, 1167, y + 27, 22, on ? teal : ink, 580);
  });
  const outcomes = ["browse", "reserve"].filter((a) => entry.state.answers[a] === "00000");
  txt("Forecast", 1110, 589, 19, dim);
  txt(
    forecast.predictions[shown].join(" + ") || "neither",
    1505,
    589,
    19,
    ink,
    600,
    mono,
    "right",
    280,
  );
  rule(1113, 618, 1507, 618);
  txt("Measured", 1110, 660, 19, dim);
  txt(outcomes.join(" + ") || "neither", 1505, 660, 19, teal, 600, mono, "right", 280);
}
function terminal(title, records, progress = 10) {
  rect(60, 206, 1480, 504, 25, forest);
  label(title, 99, 248, mint, 1360);
  rule(99, 280, 1497, 280, "#335a51");
  for (const [i, line] of records.entries()) {
    if (progress < i) break;
    const [s, clr, size = 22] = typeof line === "string" ? [line, "#e7f1eb", 22] : line;
    txt(s, 99, 323 + 43 * i, size, clr, 500, mono, "left", 1395);
  }
}
function ancestry(t) {
  const a = ev(135),
    b = ev(137),
    r = ev(138);
  const parts = [
    ["01   CAPTURE", "machine.capture", a.point, "Memory + boot disk", a.ms + " ms"],
    ["02   BRANCH", "disk.copy", b.disk, "Fresh writable layer", "copy-on-write"],
    ["03   RESTORE", "FromPoint", b.machine, "First SQL observation", String(b.ms + r.t - b.t) + " ms"],
  ];
  for (const [i, [title, op, resource, note, value]] of parts.entries()) {
    const x = 60 + i * 503;
    const live = t > i * 1.15;
    rect(x, 206, 474, 267, 22, live ? forest : white, live ? forest : line);
    label(title, x + 27, 247, live ? mint : dim);
    txt(op, x + 27, 303, 30, live ? white : ink, 620, mono);
    txt(resource, x + 27, 351, 20, live ? fog : dim, 500, mono);
    rule(x + 27, 387, x + 447, 387, live ? "#366458" : line);
    txt(note, x + 27, 429, 19, live ? fog : dim);
    txt(value, x + 447, 429, 18, live ? mint : teal, 600, mono, "right", 163);
  }
  rect(60, 493, 1480, 216, 22, white, line);
  label("VERIFY THE FIRST RESUME AGAINST EVENT 134", 94, 536, teal);
  const actors = ["batch_a", "report_b", "change", "follow", "browse", "reserve"];
  for (const [k, item] of ["PIDs", "Transaction IDs", "Blocker PIDs"].entries()) {
    const x = 96 + k * 483;
    txt(item, x, 587, 22, dim);
    const lines = actors.map((a) => {
      const s = ev(138).state.sessions[a];
      return k === 0 ? s.pid : k === 1 ? s.xid || "–" : s.blockers.length ? s.blockers.join(",") : "–";
    });
    txt(lines.join("  "), x, 634, 21, ink, 600, mono, "left", 438);
    txt("MATCH", x, 675, 16, teal, 650, mono);
  }
}
function matrix(u) {
  const reps = run.profiles.convoy.results;
  const head = ["None", "Commit A", "Commit B", "Commit A + B"];
  const cancel = ["Withdraw none", "Withdraw index", "Withdraw column", "Withdraw both"];
  const active = Math.min(16, Math.floor(1 + u * 2.15)),
    x0 = 369,
    w = 279,
    y0 = 282,
    h = 94;
  const good = run.profiles.convoy.minimal;
  rect(60, 206, 1480, 504, 24, white, line);
  label("16 FORKS", 92, 247, teal);
  head.forEach((v, k) => txt(v, x0 + k * w + (w - 11) / 2, 247, 23, ink, 620, sans, "center"));
  cancel.forEach((v, k) => txt(v, 92, y0 + k * h + 41, 23, ink, 560));
  reps.forEach((r, i) => {
    const x = x0 + w * (i % 4),
      y = y0 + h * Math.floor(i / 4);
    const minimal = good.includes(r.choice),
      full = r.completed.length === 2;
    const bg =
      i >= active
        ? "#edf0e9"
        : minimal
          ? forest
          : full
            ? "#e4f1da"
            : r.completed.length
              ? "#f9edcf"
              : "#f2eee9";
    rect(x, y, w - 11, h - 11, 12, bg);
    if (i < active) {
      txt(
        r.completed.join(" + ") || "neither",
        x + 15,
        y + 28,
        19,
        minimal ? white : ink,
        600,
        mono,
        "left",
        240,
      );
      const ok = forecast.predictions[r.choice].join("/") === r.completed.join("/");
      label(minimal ? "MINIMAL" : ok ? "MATCH" : "MISS", x + 15, y + 58, minimal ? mint : dim, 180, 14);
      txt("#" + (141 + i * 8), x + w - 26, y + 58, 15, minimal ? fog : dim, 500, mono, "right");
    }
  });
  txt("Cells show completed customers before the remaining jobs were released.", 92, 681, 18, dim);
  txt(active + " / 16", 1505, 681, 20, teal, 640, mono, "right");
}
function integrity(u) {
  const proof = ev(215).business;
  card("SEPARATE CHECKS");
  pair(0, "Queue parent unchanged", "#134 = #265", true);
  pair(1, "Original jobs unchanged", "#003 = #268", true);
  pair(2, "Drained states checked", String(run.checks));
  pair(3, "Resources left in this run", String(Object.values(ev(269).remaining).flat().length));
  rect(60, 206, 1000, 504, 24, forest);
  label("EVENT 215   /   STOCK QUANTITIES AFTER DRAIN", 94, 252, mint);
  const names = ["Reserve", "Batch A", "Report B", "Browse"];
  proof.stock.forEach((v, i) => {
    const x = 94 + i * 240;
    const amount = u > 0.8 ? v : "–";
    rect(x, 301, 213, 154, 15, "#193f38");
    txt(names[i], x + 23, 342, 21, fog);
    txt(amount, x + 23, 403, 50, white, 650, sans);
    const diff = v - 100;
    txt(diff > 0 ? "+" + diff : String(diff), x + 188, 404, 22, diff ? mint : fog, 580, mono, "right");
  });
  rule(96, 504, 1020, 504, "#355e53");
  const list = [
    Object.keys(proof.receipts).length + " unique ledger receipts",
    proof.all_blue ? "All aisle values are blue" : "Column missing",
    proof.index ? "stock_qty index is valid and ready" : "Index missing",
  ];
  list.forEach((s, i) => {
    if (u > 1.3 + i * 0.5) {
      badge("OK", 96, 534 + i * 52, 61, mint, forest, 16);
      txt(s, 181, 551 + i * 52, 24, white);
    }
  });
}
function paint(t) {
  const i = times.findLastIndex((v) => t >= v),
    u = t - times[i];
  switch (i) {
    case 0:
      top(t, i, "Which action gets orders moving again?");
      graph(queue, t);
      side(t, queue, "convoy", "POSTGRES   /   BLOCKER PIDS");
      foot(
        "Two migrations are waiting. Even a simple stock lookup stalls.",
        "Replay one real queue on sixteen Virtax forks. Each fork starts with the same unfinished work.",
      );
      break;
    case 1:
      top(t, i, "Start PostgreSQL once. Keep six sessions alive.");
      terminal(
        "RUN COMMAND    /    BASE DISK ID OMITTED    •    CAPTURED STDOUT",
        [
          ['% python -m locklane run --base-disk "$PG17" --holders 2 --readers 1 \\', mint],
          ["    --profile all --output examples/all.jsonl", mint],
          lines[0],
          lines[1],
          lines[2],
          lines[3],
          lines[4],
          lines[5],
        ],
        u * 1.2 + 0.85,
      );
      foot(
        "A writer updates one SKU. A report reads another. Both keep their transactions open.",
        "Guest-local psql clients read from FIFOs and connect over Unix sockets. The workload uses synthetic stock.",
      );
      break;
    case 2:
      top(t, i, "First, test the traffic without a migration.");
      graph(ev(7), t, "convoy", "control");
      card("CONTROL   /   BEFORE POINT");
      pair(0, "Open stock writer", "Batch A");
      pair(1, "Open stock reader", "Report B");
      pair(2, "Browse receipt", ev(7).state.answers.browse, true);
      pair(3, "Reserve receipt", ev(7).state.answers.reserve, true);
      foot(
        "The two older jobs alone block neither customer.",
        "Browse reads a different SKU. Reserve decrements one unit. Each records its result in a separate ledger.",
      );
      break;
    case 3:
      top(t, i, "A waiting ALTER TABLE stops both requests.");
      graph(ev(21), t, "column");
      side(t, ev(21), "column", "ACCESS EXCLUSIVE");
      foot(
        "An ungranted request can still block later arrivals.",
        "Solid arrows point to granted locks. Dashed arrows point to conflicting earlier requests in the queue.",
      );
      break;
    case 4:
      top(t, i, "An ordinary CREATE INDEX lets Browse pass.");
      graph(ev(77), t, "index");
      side(t, ev(77), "index", "SHARE");
      foot(
        "Same starting transactions. A different wait graph.",
        "The index waits for the writer. Reserve waits behind the index, while Browse already has a success receipt.",
      );
      break;
    case 5: {
      top(t, i, "Now queue the index, then the column change.");
      const v = ev(u < 2.2 ? 132 : u < 4.3 ? 133 : 134);
      graph(v, t);
      side(t, v, "convoy", "pg_blocking_pids()");
      foot(
        "Record the dependencies before creating a single intervention fork.",
        "Start with released jobs and withdrawn requests. Predict which statements can finish as their blockers disappear.",
      );
      break;
    }
    case 6:
      top(t, i, "Fork the live wait, including memory and disk.");
      ancestry(u);
      foot(
        "Compare every recorded backend, transaction, receipt and lock before acting.",
        "Across all 33 restores, median time to running was " +
          running +
          " ms. Median time to the first SQL observation was " +
          first +
          " ms.",
      );
      break;
    case 7:
      top(t, i, "Try committing the writer.");
      trial(t, "release-a", u);
      foot(
        "The index finishes. Neither customer does.",
        "The report is still holding a lock. Both customers wait behind the column change.",
      );
      break;
    case 8:
      top(t, i, "Rewind. Withdraw only the column change.");
      trial(t, "withdraw-follow", u);
      foot(
        "Browse recovers. Reserve still waits behind the index.",
        "Only the experiment’s own waiting DDL is canceled. SQLSTATE 57014 confirms cancellation.",
      );
      break;
    case 9:
      top(t, i, "Keep the report open and the index intact.");
      trial(t, "withdraw-follow-release-a", u);
      foot(
        "Withdraw the column change and commit the writer. Both customers finish.",
        "This fork is measured before the remaining job commits. The withdrawn change is retried afterward.",
      );
      break;
    case 10:
      top(t, i, "Measure every combination of four actions.");
      matrix(u);
      foot(
        "Three action sets restore both customers with no removable step.",
        "All sixteen convoy results matched forecasts recorded at event 136. These results apply to this workload.",
      );
      break;
    case 11:
      top(t, i, "Could the queue have been avoided?");
      graph(cases.gate.entry, t, "convoy", "gate");
      card("EARLIER POINT   /   EVENT 126");
      pair(0, "Before requesting either DDL", "BEGIN", true);
      pair(1, "LOCK TABLE stock IN", "ACCESS EXCLUSIVE", true);
      pair(2, "MODE NOWAIT", ev(126).state.answers.probe + "  •  lock busy", true);
      pair(3, "ROLLBACK", "Both served");
      foot(
        "The NOWAIT probe returns 55P03. The client rolls back.",
        "After both jobs finish, retry the lock and both migrations together inside one transaction.",
      );
      break;
    case 12:
      top(t, i, "Check the data even when service looks healthy.");
      integrity(u);
      foot(
        "The order deducted one unit. The report and the other customer saw 100.",
        "Every terminal fork was drained and checked. The original queue and source were re-read before cleanup.",
      );
      break;
    case 13:
      top(t, i, "Ask the trace about a constraint.");
      terminal(
        "LOCAL QUERY   /   ACTUAL CLI OUTPUT",
        [
          ["% python -m locklane options examples/all.jsonl --profile convoy \\", mint],
          ["    --keep report_b --keep index", mint],
          ...solution,
          "",
          ["% python -m locklane report examples/all.jsonl -o replay.html", mint],
          [built, fog],
        ],
        u * 1.14 + 1,
      );
      foot(
        "Keep a job open, protect a migration or ask for just one customer.",
        "The offline inspector selects recorded forks. It cannot issue SQL or contact a cluster.",
      );
      break;
    case 14:
      top(t, i, "Recheck the run with standard Python.");
      terminal(
        "LOCAL VERIFICATION   /   ACTUAL CLI OUTPUT",
        [
          ["% python -S -m locklane verify examples/all.jsonl", mint],
          ...verdict.map((s) => [s, "#e9f5e7", 20]),
          "",
          [lines[43], fog],
        ],
        u * 1.5 + 0.9,
      );
      foot(
        "Locklane   /   github.com/YangMakes/Locklane",
        "Built for the Virtax Holiday Hackathon. Source, tests, JSONL and a self-contained replay are public.",
      );
      break;
  }
}

if (shots) {
  const sheet = createCanvas(1200, 5 * 225);
  const context = sheet.getContext("2d");
  for (let i = 0; i < times.length - 1; i++) {
    const t = times[i + 1] - 0.14;
    paint(t);
    context.drawImage(canvas, 400 * (i % 3), 225 * Math.floor(i / 3), 400, 225);
    writeFileSync(resolve(dest, "shot" + i + ".png"), canvas.toBuffer("image/png"));
  }
  writeFileSync(resolve(dest, "sheet.png"), sheet.toBuffer("image/png"));
} else {
  const tempFile = resolve(dest, ".encode-" + process.pid + ".mp4");
  const args = [
    "-hide_banner",
    "-loglevel",
    "error",
    "-y",
    "-f",
    "rawvideo",
    "-pix_fmt",
    "rgba",
    "-s",
    W + "x" + H,
    "-framerate",
    String(FPS),
    "-i",
    "pipe:0",
    "-an",
    "-vf",
    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
    "-c:v",
    "libx264",
    "-threads",
    "4",
    "-preset",
    "medium",
    "-crf",
    "17",
    "-pix_fmt",
    "yuv420p",
    "-color_range",
    "tv",
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
    "-map_metadata",
    "-1",
    "-fflags",
    "+bitexact",
    "-flags:v",
    "+bitexact",
    "-metadata:s:v:0",
    "encoder=",
    "-movflags",
    "+faststart",
    tempFile,
  ];
  const encoder = spawn("ffmpeg", args, { stdio: ["pipe", "ignore", "inherit"] });
  const finished = once(encoder, "close");
  for (let frame = 0; frame < FPS * end; frame++) {
    paint(frame / FPS);
    if (frame % (24 * 12) === 0) console.log("Rendered", frame / FPS, "seconds");
    if (!encoder.stdin.write(Buffer.from(canvas.data()))) await once(encoder.stdin, "drain");
  }
  encoder.stdin.end();
  const [code] = await finished;
  assert.equal(code, 0);
  const mux = spawnSync(
    "ffmpeg",
    [
      "-loglevel",
      "error",
      "-y",
      "-i",
      tempFile,
      "-map",
      "0:v:0",
      "-map_metadata",
      "-1",
      "-map_metadata:s:v",
      "-1",
      "-fflags",
      "+bitexact",
      "-metadata:s:v:0",
      "encoder=",
      "-movflags",
      "+faststart",
      "-c",
      "copy",
      resolve(dest, "locklane.mp4"),
    ],
    { encoding: "utf8" },
  );
  assert.equal(mux.status, 0, mux.stderr);
  rmSync(tempFile);
}
html.close();
