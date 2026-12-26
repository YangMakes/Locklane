/* One renderer for the interactive inspector and the recorded-run film. */
(function (root) {
  "use strict";
  const BG = "#0c2c29",
    HARD = "#ffb877",
    SOFT = "#b9b7ff";
  const SANS = '-apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif';
  const MONO = 'ui-monospace, "SFMono-Regular", Consolas, "Liberation Mono", monospace';
  const tones = {
    open: ["#353b2d", "#917149", "#ffbf82"],
    wait: ["#253b45", "#65768e", "#d3cbff"],
    done: ["#183f35", "#528264", "#c4f293"],
    defer: ["#193e38", "#477d72", "#83e2d2"],
    idle: ["#11312f", "#355552", "#aec4bd"],
  };
  const box = (c, x, y, w, h, r) => {
    c.beginPath();
    c.roundRect(x, y, w, h, r);
  };
  function text(c, s, x, y, font, color, align = "left", limit = 255) {
    c.font = font;
    c.textAlign = align;
    c.textBaseline = "middle";
    c.fillStyle = color;
    c.fillText(String(s), x, y, limit);
  }
  function person(who, profile) {
    if (who === "change") return profile === "column" ? "Add column" : "Build index";
    if (who === "follow") return "Add column";
    if (who === "browse") return "Browse";
    if (who === "reserve") return "Reserve";
    const [kind, id] = who.split("_");
    return (kind === "batch" ? "Batch " : "Report ") + id.toUpperCase();
  }
  function detail(name, state, profile, variant) {
    const r = state.sessions[name],
      a = state.answers;
    const job = name.includes("_");
    const migration = name === "change" || name === "follow";
    const sql = job ? a["done_" + name] : a[name];
    let key, label, bottom;
    if (r.granted) {
      key = "open";
      label = "HOLDING";
      bottom = r.mode.replace(/Lock$/, "");
    } else if (r.granted === false) {
      key = "wait";
      label = "WAITING";
      bottom = r.mode.replace(/Lock$/, "");
    } else if (sql === "57014") {
      key = "defer";
      label = "WITHDRAWN";
      bottom = "SQLSTATE 57014";
    } else if (sql === "00000") {
      key = "done";
      label = job ? "COMMITTED" : "DONE";
      bottom = "SQLSTATE 00000";
    } else if (variant === "gate" && migration) {
      key = "defer";
      label = "DEFERRED";
      bottom = "Gate " + a.probe;
    } else {
      key = "idle";
      label = "IDLE";
      bottom = "No request";
    }
    return { name, title: person(name, profile), key, label, bottom, pid: r.pid, job, migration };
  }
  function graph(state, profile, jobs, variant = "trial") {
    const groups = [
      jobs,
      profile === "convoy" ? ["change", "follow"] : ["change"],
      ["reserve", "browse"],
    ];
    const nodes = groups.flat().map((name) => detail(name, state, profile, variant));
    const edges = [];
    for (const n of nodes) {
      for (const pid of state.sessions[n.name].blockers) {
        const other = nodes.find((k) => k.pid === pid);
        if (!other) throw new Error("Unresolved blocker");
        edges.push({ from: n.name, to: other.name, hard: state.sessions[other.name].granted === true });
      }
    }
    return { groups, nodes, edges };
  }
  function layout(g, portrait) {
    const cols = portrait ? [105, 338, 571] : [148, 480, 812];
    const pos = {};
    g.groups.forEach((group, col) => {
      const n = group.length;
      const centers = portrait
        ? n === 3
          ? [94, 270, 446]
          : n === 2
            ? [137, 403]
            : [270]
        : n === 3
          ? [102, 220, 338]
          : n === 2
            ? [132, 308]
            : [220];
      const w = portrait ? (n === 3 ? 158 : 203) : 232;
      const h = portrait ? 107 : n === 3 ? 96 : 110;
      for (const [index, name] of group.entries()) {
        const p = portrait ? [centers[index], cols[col]] : [cols[col], centers[index]];
        pos[name] = { x: p[0], y: p[1], w, h, col };
      }
    });
    return pos;
  }
  function link(c, points, horizontal, tint, hard, time) {
    const [x0, y0, x1, y1] = points;
    const dir = Math.sign(horizontal ? x1 - x0 : y1 - y0);
    const stops = horizontal
      ? [(x0 + x1) / 2, y0, (x0 + x1) / 2, y1]
      : [x0, (y0 + y1) / 2, x1, (y0 + y1) / 2];
    c.save();
    c.lineWidth = 2.6;
    c.strokeStyle = tint;
    c.lineCap = "round";
    if (!hard) {
      c.setLineDash([5, 6]);
      c.lineDashOffset = -time * 23;
    }
    c.beginPath();
    c.moveTo(x0, y0);
    c.bezierCurveTo(...stops, x1, y1);
    c.stroke();
    c.fillStyle = tint;
    c.translate(x1, y1);
    c.rotate(horizontal ? (dir === 1 ? 0 : Math.PI) : (dir * Math.PI) / 2);
    c.beginPath();
    c.moveTo(1.5, 0);
    c.lineTo(-9, 5.5);
    c.lineTo(-9, -5.5);
    c.fill();
    c.restore();
  }
  function drawEdges(c, g, pos, portrait, time) {
    function port(edges, edge) {
      return (edges.indexOf(edge) - (edges.length - 1) / 2) * 23;
    }
    for (const e of g.edges) {
      const a = pos[e.from],
        b = pos[e.to],
        same = a.col === b.col;
      const horiz = portrait ? same : !same;
      const sibling = (o) => (pos[o.from].col === pos[o.to].col) === same;
      const sorted = (by) => (x, y) =>
        horiz ? pos[x[by]].y - pos[y[by]].y : pos[x[by]].x - pos[y[by]].x;
      const da = port(g.edges.filter((o) => o.from === e.from && sibling(o)).sort(sorted("to")), e);
      const db = port(g.edges.filter((o) => o.to === e.to && sibling(o)).sort(sorted("from")), e);
      const p = horiz
        ? [a.x - a.w / 2 - 2, a.y + da, b.x + b.w / 2 + 5, b.y + db]
        : [a.x + da, a.y - a.h / 2 - 2, b.x + db, b.y + b.h / 2 + 5];
      link(c, p, horiz, e.hard ? HARD : SOFT, e.hard, time);
    }
  }
  function card(c, n, p) {
    const [fill, line, accent] = tones[n.key];
    const small = p.w < 170,
      x = p.x - p.w / 2,
      y = p.y - p.h / 2,
      margin = small ? 12 : 17;
    const cap = p.w - 2 * margin;
    box(c, x, y, p.w, p.h, 14);
    c.fillStyle = fill;
    c.fill();
    c.strokeStyle = line;
    c.lineWidth = 1.4;
    c.stroke();
    const start = x + margin;
    c.beginPath();
    c.arc(start + 4, y + 22, 4, 0, 2 * Math.PI);
    c.fillStyle = accent;
    c.fill();
    text(
      c,
      n.label,
      start + 15,
      y + 23,
      "600 " + (small ? 11 : 14) + "px " + MONO,
      accent,
      "left",
      cap - 65,
    );
    text(
      c,
      "PID " + n.pid,
      x + p.w - margin,
      y + 23,
      (small ? 11 : 13) + "px " + MONO,
      "#c0d5ce",
      "right",
      57,
    );
    text(c, n.title, start, p.y + 3, "600 " + (small ? 20 : 23) + "px " + SANS, "#fafcf4", "left", cap);
    text(c, n.bottom, start, y + p.h - 20, (small ? 13 : 16) + "px " + MONO, "#c5d9d0", "left", cap);
  }
  function draw(c, g, options = {}) {
    const portrait = Boolean(options.portrait),
      time = options.time || 0;
    const [w, h] = portrait ? [540, 690] : [960, 412],
      pos = layout(g, portrait);
    c.save();
    c.fillStyle = BG;
    c.fillRect(0, 0, w, h);
    c.fillStyle = "#1c423b";
    for (let y = 9; y < h; y += 18) for (let x = 12; x < w; x += 18) c.fillRect(x, y, 1.65, 1.65);
    const labels = ["01   OLDER JOBS", "02   MIGRATIONS", "03   CUSTOMERS"];
    labels.forEach((s, i) => {
      const x = portrait ? 18 : [32, 364, 696][i],
        y = portrait ? [24, 257, 490][i] : 25;
      text(
        c,
        portrait ? s.slice(5) : s,
        x,
        y,
        "600 " + (portrait ? 15 : 14) + "px " + MONO,
        "#a2c5b6",
        "left",
        portrait ? 94 : 240,
      );
    });
    drawEdges(c, g, pos, portrait, time);
    for (const n of g.nodes) card(c, n, pos[n.name]);
    c.restore();
  }
  root.LocklanePlot = Object.freeze({ graph, draw, layout, person });
})(globalThis);
