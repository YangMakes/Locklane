(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const { rows, jobs, actions, summary: run } = JSON.parse($("data").textContent);
  const { profiles, restores, checks, captures, postgres } = run;
  const P = globalThis.LocklanePlot;
  const title = { index: "Build index", column: "Add column", convoy: "Queue both" };
  const nice = { index: "index", column: "column change" };
  const buttons = Object.keys(profiles);
  const plans = rows.filter((r) => r.event === "plan");
  const forks = rows.filter((r) => r.event === "fork");
  const points = rows.filter((r) => r.event === "capture");
  const totalTrials = Object.values(profiles).reduce((a, r) => a + r.trials, 0);
  const field = { resume: "Restored", outcome: "Measured", drained: "Drained" };
  const filename = "locklane-" + run.run + ".jsonl";
  const elem = (tag, content, cls) => {
    const e = document.createElement(tag);
    if (content !== undefined) e.textContent = content;
    if (cls) e.className = cls;
    return e;
  };
  const button = (content, click) => {
    const b = elem("button", content);
    b.type = "button";
    b.addEventListener("click", click);
    return b;
  };
  const press = (b, on) => b.setAttribute("aria-pressed", String(on));
  const number = (ms) => (ms >= 1000 ? (ms / 1000).toFixed(2) + " s" : ms + " ms");
  const words = (list) => (list.length ? list.join(" + ") : "neither");
  const sameSet = (a, b) => a.length === b.length && a.every((k) => b.includes(k));
  const short = (s) => (s ? s.slice(0, 4) + "…" + s.slice(-7) : "—");
  const polarity = (present) => (present ? "Done" : "Waiting");
  function makeTable(id, head, body) {
    const table = $(id);
    const row = (fields, tag = "td") => {
      const tr = elem("tr");
      for (const cell of fields) {
        const td = elem(tag);
        if (tag === "th") td.scope = "col";
        td.append(cell instanceof Node ? cell : String(cell ?? "—"));
        tr.append(td);
      }
      return tr;
    };
    const top = elem("thead"),
      data = elem("tbody");
    top.append(row(head, "th"));
    for (const fields of body) data.append(row(fields));
    table.replaceChildren(top, data);
  }
  function setProof(id, heading, value, note) {
    $(id).replaceChildren(elem("h3", heading), elem("div", value, "value"), elem("p", note));
  }
  function startingPlace() {
    const params = new URLSearchParams(location.hash.slice(1));
    const p = params.get("profile"),
      c = params.get("case");
    const key = buttons.includes(p) ? p : buttons.includes("convoy") ? "convoy" : buttons[0];
    const allowed = ["gate", "control", ...profiles[key].results.map((r) => r.choice)];
    return [key, allowed.includes(c) ? c : "hold"];
  }
  let [profile, selection] = startingPlace();
  let phase = "outcome",
    current,
    currentGraph;
  function actionName(id) {
    const item = actions[profile][id];
    return jobs.includes(item) ? "Commit " + P.person(item, profile) : "Withdraw " + nice[item];
  }
  const actionSummary = (row) => row.actions.map(actionName).join(" + ") || "Do nothing";
  const trial = (id) => profiles[profile].results.find((r) => r.choice === id);
  function experiment() {
    const branch = trial(selection);
    const variant = branch ? "trial" : selection;
    const name = variant === "control" ? "control" : profile + "-" + selection;
    const fork = forks.find((r) => r.name === name);
    const point = points.find((r) => r.point === fork.point);
    const local = rows.filter((r) => r.machine === fork.machine);
    const at = (stage) => local.find((r) => r.stage === stage);
    const outcome = at({ control: "baseline", gate: "deferred", trial: "outcome" }[variant]);
    const live = outcome.state;
    const check = local.find((r) => r.event === "check");
    const completed = ["browse", "reserve"].filter((k) => live.answers[k] === "00000");
    return {
      branch,
      variant,
      fork,
      point,
      live,
      completed,
      check,
      phases: { resume: at("resume"), outcome, drained: at("drained") },
    };
  }
  function select(name) {
    selection = name;
    phase = "outcome";
    render();
  }
  function toggle(action) {
    let wanted = [...(current.branch?.actions || [])];
    if (wanted.includes(action)) wanted = wanted.filter((k) => k !== action);
    else {
      if (profile !== "convoy" && (action === "withdraw" || wanted.includes("withdraw"))) wanted = [];
      wanted.push(action);
    }
    const candidate = profiles[profile].results.find((r) => sameSet(r.actions, wanted));
    if (!candidate) throw new Error("No recorded branch contains that action set");
    select(candidate.choice);
  }
  function controls() {
    const info = profiles[profile];
    for (const b of $("profiles").children) press(b, b.dataset.profile === profile);
    $("evidence").textContent = info.matched + " / " + info.trials + " forecasts matched";
    $("scope").textContent =
      profile === "convoy"
        ? "Combine any actions. Each set selects a different measured fork."
        : "Combine commits or withdraw the change on its own.";
    $("actions").replaceChildren();
    for (const [id, k] of Object.entries(actions[profile])) {
      const b = button(actionName(id), () => toggle(id));
      b.dataset.action = id;
      b.append(elem("span", jobs.includes(k) ? k : id === "withdraw" ? "change" : "follow"));
      $("actions").append(b);
    }
    $("minimal").replaceChildren();
    for (const name of info.minimal) {
      const b = button(actionSummary(trial(name)), () => select(name));
      b.dataset.choice = name;
      $("minimal").append(b);
    }
    const plan = plans.find((r) => r.profile === profile);
    const sql = plan.sql.replace("; ALTER", ";\nALTER");
    $("sql-note").textContent =
      profile === "convoy"
        ? "In this arm two independent sessions request these statements in order. The second reaches its lock wait before customers start."
        : "A single session queues this migration before customers arrive.";
    $("ddl").textContent = sql;
    $("guard").textContent = ["BEGIN;", plan.guard, sql, "COMMIT;"].join("\n");
    $("matrix-title").textContent = "All " + info.trials + " interventions and their forecasts";
    makeTable(
      "trials",
      ["Action set", "Browse", "Reserve", "Forecast", "Wait edges"],
      info.results.map((row) => {
        const b = button(actionSummary(row), () => select(row.choice));
        b.dataset.choice = row.choice;
        return [
          b,
          ...["browse", "reserve"].map((k) => polarity(row.completed.includes(k))),
          words(info.predictions[row.choice]),
          row.edges.length,
        ];
      }),
    );
  }
  function draw() {
    const canvas = $("map"),
      width = canvas.getBoundingClientRect().width;
    const portrait = width > 0 && width < 580;
    const [w, h] = portrait ? [540, 690] : [960, 412];
    canvas.classList.toggle("portrait", portrait);
    canvas.width = w * 2;
    canvas.height = h * 2;
    const context = canvas.getContext("2d");
    if (!context) {
      $("edgeText").className = "";
      return;
    }
    context.setTransform(2, 0, 0, 2, 0, 0);
    P.draw(context, currentGraph, { portrait });
  }
  function receipts() {
    const sample = current.phases[phase];
    const state = sample.state;
    const backends = Object.entries(state.sessions).sort((a, b) => a[1].pid - b[1].pid);
    const ids = new Map(backends.map(([k, r]) => [r.pid, k]));
    $("event-number").textContent =
      "Event " +
      sample.seq +
      " · " +
      sample.stage +
      " · " +
      number(sample.t) +
      " from run start · timestamps in µs since the Unix epoch";
    makeTable(
      "backends",
      [
        "Session",
        "PID",
        "XID",
        "State",
        "Stock lock",
        "Granted",
        "Waits for",
        "Wait",
        "Backend start",
        "Transaction start",
        "Query start",
      ],
      backends.map(([k, r]) => [
        k,
        r.pid,
        r.xid,
        r.state,
        r.mode,
        r.granted,
        r.blockers.map((id) => ids.get(id)).join(", ") || "—",
        r.wait,
        r.born,
        r.began,
        r.query,
      ]),
    );
    $("receipts").textContent = Object.entries(state.answers)
      .map(([actor, code]) => actor.padEnd(23) + code)
      .join("\n");
    $("observation-json").textContent = JSON.stringify(sample, null, 2);
    for (const b of $("phases").children) press(b, b.dataset.phase === phase);
  }
  function describe() {
    const { branch, variant, live, completed, phases, fork, point, check } = current;
    const actual = completed.length,
      held = jobs.filter((j) => live.sessions[j].granted);
    const lines = currentGraph.edges.map(
      (e) =>
        P.person(e.from, profile) +
        " waits for " +
        P.person(e.to, profile) +
        (e.hard ? " (granted lock)" : " (queue order)"),
    );
    $("edgeText").textContent = lines.join(". ") || "No lock dependencies at measurement.";
    const heading = branch
      ? actionSummary(branch)
      : variant === "control"
        ? "Control without DDL"
        : "NOWAIT guard";
    $("map").setAttribute("aria-label", heading + ". " + $("edgeText").textContent);
    $("source").textContent = "Event " + phases.outcome.seq + " · " + short(fork.machine);
    let reason;
    if (variant === "control")
      reason = "Both requests finished with all older jobs still open. No migration entered this fork.";
    else if (variant === "gate")
      reason =
        "The guard returned 55P03 and rolled back before traffic arrived. Both requests finished.";
    else if (actual === 2)
      reason = held.length
        ? "Both requests finished while " +
          held.map((k) => P.person(k, profile)).join(" and ") +
          " stayed open."
        : "Both requests finished after the selected actions.";
    else if (actual === 1)
      reason =
        "Browse finished. Reserve is still waiting for " +
        currentGraph.edges
          .filter((e) => e.from === "reserve")
          .map((e) => P.person(e.to, profile))
          .join(" and ") +
        ".";
    else {
      const count = currentGraph.edges.filter((e) => e.hard).length;
      reason =
        "Both requests are still waiting. " +
        count +
        (count === 1 ? " direct lock conflict remains." : " direct lock conflicts remain.");
    }
    const signals = elem("div", undefined, "signals");
    for (const key of ["browse", "reserve"]) {
      const ok = completed.includes(key);
      const item = elem("span", P.person(key, profile), "signal" + (ok ? "" : " wait"));
      item.setAttribute("aria-label", key + " " + polarity(ok));
      signals.append(item);
    }
    $("observation").replaceChildren(signals, elem("p", reason));
    const prediction = branch && profiles[profile].predictions[selection];
    const status = branch
      ? words(prediction)
      : variant === "control"
        ? "No DDL"
        : "Guard refused the lock";
    $("predict").replaceChildren(
      elem("b", branch ? "Forecast · " + status : status),
      elem(
        "span",
        branch ? "Observed · " + words(completed) : "Separate fork from the pre-migration point.",
      ),
    );
    $("fork-id").textContent = fork.machine;
    const resume = phases.resume;
    setProof(
      "lineage",
      "Same backends, separate boot disk",
      "Point   " + point.point + "\nDisk    " + fork.disk,
      "Point captured in " +
        number(point.ms) +
        ". The guest entered the running state in " +
        number(fork.ms) +
        ". Its first SQL observation was recorded " +
        number(fork.ms + resume.t - fork.t) +
        " after the fork operation began.",
    );
    const business = check.business,
      finish = phases.drained.state;
    const details = Object.entries(business.receipts)
      .map(([k, v]) => k + " " + v)
      .join("  ·  ");
    const ddl = [business.index ? "valid index" : "", business.column ? "all aisles blue" : ""].filter(
      Boolean,
    );
    const retried = Object.keys(finish.answers).filter((k) =>
      ["retry", "retry_follow", "retry_change"].includes(k),
    ).length;
    setProof(
      "ledger",
      "After the remaining jobs finished",
      "Stock   " + JSON.stringify(business.stock) + "\n" + details,
      "Event " +
        check.seq +
        " checked one ledger receipt per job and customer. " +
        (retried
          ? retried +
            (retried === 1
              ? " deferred statement ran once on retry. "
              : " deferred statements each ran once on retry. ")
          : "") +
        (ddl.length ? "Schema checked · " + ddl.join(", ") + "." : "Original schema preserved."),
    );
  }
  function render() {
    current = experiment();
    currentGraph = P.graph(current.live, profile, jobs, current.variant);
    for (const b of $("actions").children)
      press(b, current.branch?.actions.includes(b.dataset.action) ?? false);
    for (const b of $("compare").children) press(b, b.dataset.case === selection);
    for (const b of $("minimal").children) press(b, b.dataset.choice === selection);
    for (const b of $("trials").querySelectorAll("button")) {
      const on = b.dataset.choice === selection;
      press(b, on);
      b.closest("tr").classList.toggle("chosen", on);
    }
    describe();
    draw();
    receipts();
  }
  for (const p of buttons) {
    const b = button(title[p], () => {
      profile = p;
      controls();
      select("hold");
    });
    b.dataset.profile = p;
    b.append(elem("small", profiles[p].trials));
    $("profiles").append(b);
  }
  for (const [k, label] of Object.entries(field)) {
    const b = button(label, () => {
      phase = k;
      receipts();
    });
    b.dataset.phase = k;
    $("phases").append(b);
  }
  for (const b of $("compare").children) b.addEventListener("click", () => select(b.dataset.case));
  $("reset").addEventListener("click", () => select("hold"));
  $("save").addEventListener("click", () => {
    const json = rows.map((r) => JSON.stringify(r)).join("\n") + "\n";
    const uri = URL.createObjectURL(new Blob([json], { type: "application/x-ndjson" }));
    const a = elem("a");
    a.href = uri;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(uri), 1000);
  });
  $("run").textContent = " / " + run.run;
  $("deck").textContent =
    "Replay a real PostgreSQL lock queue. Pick an action to see which requests finished before the remaining jobs were released.";
  for (const [value, label] of [
    [captures, "points"],
    [restores, "restores"],
    [checks, "final checks"],
  ]) {
    const s = elem("span", undefined, "stat");
    s.append(elem("b", value), elem("small", label));
    $("stats").append(s);
  }
  $("method-text").textContent =
    "One PostgreSQL " +
    postgres +
    " process tree on " +
    run.architecture +
    ". Virtax restored " +
    restores +
    " isolated guests from " +
    captures +
    " memory and disk points. The verifier checked session identities, lock graphs, " +
    totalTrials +
    " forecasts and " +
    checks +
    " final ledgers across " +
    run.events +
    " events.";
  $("cli").textContent = "python -m locklane verify " + filename;
  $("version").textContent =
    "Locklane " +
    rows[0].locklane +
    "  /  Virtax SDK " +
    rows[0].sdk +
    "  /  " +
    number(run.duration_ms);
  controls();
  render();
  window.addEventListener("resize", draw);
  window.addEventListener("hashchange", () => {
    if (location.hash.startsWith("#profile=")) {
      [profile, selection] = startingPlace();
      controls();
      select(selection);
    }
  });
})();
