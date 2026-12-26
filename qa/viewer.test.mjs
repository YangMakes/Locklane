import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { inspect } from "./render.mjs";

const source = fileURLToPath(new URL("../docs/index.html", import.meta.url));
const original = readFileSync(new URL("../examples/all.jsonl", import.meta.url), "utf8");
const raw = original
  .trim()
  .split("\n")
  .map((s) => JSON.parse(s));
const active = (selector) => selector + '[aria-pressed="true"]';

for (const narrow of [false, true]) {
  test("all recorded selections, phases, and receipts: " + (narrow ? "narrow" : "wide"), () => {
    const p = inspect(source, narrow);
    const { get } = p;
    try {
      const data = JSON.parse(get("#data").textContent);
      assert.deepEqual(data.rows, raw);
      assert.equal(p.canvas().width, narrow ? 1080 : 1920);
      assert.equal(get(active("#profiles button")).dataset.profile, "convoy");
      for (const [key, profile] of Object.entries(data.summary.profiles)) {
        get('[data-profile="' + key + '"]').click();
        assert.equal(get("#trials tbody").children.length, profile.trials);
        assert.equal(get("#minimal").children.length, profile.minimal.length);
        for (const r of profile.results) {
          get("#reset").click();
          for (const action of r.actions) get('[data-action="' + action + '"]').click();
          assert.equal(get("#trials .chosen button").dataset.choice, r.choice);
          const fork = raw.find((v) => v.event === "fork" && v.name === key + "-" + r.choice);
          assert.equal(get("#fork-id").textContent, fork.machine);
          assert.equal(get(".signals").querySelectorAll(".wait").length, 2 - r.completed.length);
          assert.equal(get("#edgeText").textContent.split(" waits for ").length - 1, r.edges.length);
          for (const stage of ["resume", "drained", "outcome"]) {
            get('[data-phase="' + stage + '"]').click();
            const row = JSON.parse(get("#observation-json").textContent);
            assert.equal(row.machine, fork.machine);
            assert.equal(row.stage, stage);
            assert.deepEqual(row, raw[row.seq - 1]);
            assert.equal(
              get("#backends tbody").children.length,
              Object.keys(row.state.sessions).length,
            );
          }
        }
        for (const name of ["control", "gate"]) {
          get('[data-case="' + name + '"]').click();
          const r = JSON.parse(get("#observation-json").textContent);
          assert.equal(r.stage, name === "gate" ? "deferred" : "baseline");
          if (name === "gate") assert.equal(r.state.answers.probe, "55P03");
          assert.equal(get(".signals").querySelectorAll(".wait").length, 0);
        }
        for (const name of profile.minimal) {
          get('#minimal button[data-choice="' + name + '"]').click();
          assert.equal(get("#trials .chosen button").dataset.choice, name);
          assert.equal(get(".signals").querySelectorAll(".wait").length, 0);
        }
        get('#trials button[data-choice="hold"]').click();
        assert.equal(get("#trials .chosen button").dataset.choice, "hold");
      }
      assert.deepEqual(p.errors, []);
    } finally {
      p.close();
    }
  });
}
test("withdrawals, repeated toggles and preselected views", () => {
  const p = inspect(source, false, "#profile=index&case=release-a");
  try {
    const { get } = p;
    assert.equal(get("#trials .chosen button").dataset.choice, "release-a");
    get('[data-action="withdraw"]').click();
    assert.equal(get("#trials .chosen button").dataset.choice, "withdraw");
    get('[data-action="report_b"]').click();
    assert.equal(get("#trials .chosen button").dataset.choice, "release-b");
    get('[data-action="report_b"]').click();
    assert.equal(get("#trials .chosen button").dataset.choice, "hold");
    get('[data-profile="convoy"]').click();
    get('[data-action="batch_a"]').click();
    get('[data-action="withdraw-follow"]').click();
    assert.equal(get("#trials .chosen button").dataset.choice, "withdraw-follow-release-a");
    assert.deepEqual(p.errors, []);
  } finally {
    p.close();
  }
});
test("trace download round trips line for line", async () => {
  const p = inspect(source, false, "#profile=__proto__&case=unknown");
  try {
    assert.equal(p.get("#trials .chosen button").dataset.choice, "hold");
    p.get("#save").click();
    assert.equal(p.downloads.length, 1);
    const { file, name } = p.downloads[0];
    assert.equal(name, "locklane-" + raw[0].run + ".jsonl");
    const text = await new Promise((resolve, reject) => {
      const reader = new p.window.FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = reject;
      reader.readAsText(file);
    });
    assert.equal(text, original);
    assert.deepEqual(p.errors, []);
  } finally {
    p.close();
  }
});
