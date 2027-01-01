import { mountDomains } from "./domains.js";
import { mountSelection } from "./selection.js";
import { D, suggestions } from "./data.js";
import { esc, num, date } from "./util.js";

const PULSE_STAGES = [
  ["To be taken", "To be taken", "taken"],
  ["Working", "Working", "working"],
  ["Under Review", "Under review", "review"],
  ["Merged", "Merged", "merged"],
];

function mountWave(el) {
  const end = new Date(D.fresh.today || D.today);
  const pts = [];
  for (let i = 29; i >= 0; i--) {
    const d = new Date(end); d.setUTCDate(d.getUTCDate() - i);
    const k = d.toISOString().slice(0, 10);
    pts.push([k, D.fresh.by_day[k] || 0]);
  }
  const W = 520, H = 110, pad = { t: 12, r: 10, b: 20, l: 10 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const max = Math.max(1, ...pts.map(([, n]) => n));
  const xy = pts.map(([k, n], i) => [pad.l + (i / (pts.length - 1)) * iw, pad.t + ih - (n / max) * ih, k, n]);
  let line = `M${xy[0][0].toFixed(1)},${xy[0][1].toFixed(1)}`;
  for (let i = 0; i < xy.length - 1; i++) {
    const [x0, y0] = xy[i], [x1, y1] = xy[i + 1], mx = (x0 + x1) / 2;
    line += ` C${mx.toFixed(1)},${y0.toFixed(1)} ${mx.toFixed(1)},${y1.toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`;
  }
  const area = `${line} L${xy[xy.length - 1][0].toFixed(1)},${pad.t + ih} L${xy[0][0].toFixed(1)},${pad.t + ih} Z`;
  const summary = `<a href="#/new">${num(D.fresh.last_7.length)} in 7 days</a> · <a href="#/new?range=30">${num(D.fresh.last_30.length)} in 30 days</a>`;

  el.innerHTML = `<div class="p-h">
      <h2>New benchmarks</h2>
      <span class="wave-read" id="wave-read">${summary}</span>
    </div>
    <svg class="wave-svg" id="wave-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      <defs>
        <linearGradient id="finWave" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stop-color="var(--lav)"/><stop offset="55%" stop-color="var(--sky)"/><stop offset="100%" stop-color="var(--mint)"/>
        </linearGradient>
        <linearGradient id="finFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="var(--lav)" stop-opacity="0.22"/><stop offset="100%" stop-color="var(--sky)" stop-opacity="0.01"/>
        </linearGradient>
      </defs>
      <path d="${area}" fill="url(#finFill)"/>
      <path class="w-line" d="${line}" stroke="url(#finWave)"/>
      <line class="w-guide" id="w-guide" x1="0" y1="${pad.t}" x2="0" y2="${pad.t + ih}" opacity="0"/>
      <circle class="w-dot" id="w-dot" cx="0" cy="0" r="4.5" opacity="0"/>
      <text class="w-ax" x="${pad.l}" y="${H - 4}">${date(pts[0][0], false)}</text>
      <text class="w-ax" x="${W - pad.r}" y="${H - 4}" text-anchor="end">${date(pts[pts.length - 1][0], false)}</text>
    </svg>
    <div class="mod-foot"><span>Last 30 days</span><a href="#/new?range=30">View new benchmarks →</a></div>`;

  const svg = el.querySelector("#wave-svg"), dot = el.querySelector("#w-dot"), guide = el.querySelector("#w-guide"), read = el.querySelector("#wave-read");
  svg.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect();
    const idx = Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (xy.length - 1));
    const [x, y, k, n] = xy[idx];
    dot.setAttribute("cx", x); dot.setAttribute("cy", y); dot.setAttribute("opacity", "1");
    guide.setAttribute("x1", x); guide.setAttribute("x2", x); guide.setAttribute("opacity", "1");
    read.innerHTML = `<b>${n}</b> arrived on ${date(k, false)}`;
  });
  svg.addEventListener("pointerleave", () => {
    dot.setAttribute("opacity", "0"); guide.setAttribute("opacity", "0");
    read.innerHTML = summary;
  });
}

export function renderHome(app, openDrawer) {
  const todo = D.candidates.filter((c) => c.hgroup === "not");
  const scored = todo.filter(c => c.scorePct != null).length;
  const follow = todo.filter(c => c.follow_up).length;
  const onCards = todo.filter((c) => (c.att.cards || 0) > 0).length;
  const pubCount = todo.filter((c) => c.tasksPublic).length;
  const fresh30 = todo.filter((c) => c.new).length;

  const A = D.adapter;
  const picks = suggestions(A).length;
  const releases = A.harbor_format?.length || 0;
  const stageCounts = PULSE_STAGES.map(([st, label, cls]) => [label, D.currentAdapters.filter(r => (r.current ?? r.status) === st).length, cls]);

  const otherStages = D.currentAdapters.length - stageCounts.reduce((sum, [, count]) => sum + count, 0);

  app.innerHTML = `<div class="page wide">
    <header class="selection-head">
      <div>
        <h1>Research selection</h1>
        <p>Open a list to plan the work, or select a count to see the benchmarks at each stage.</p>
      </div>
      <time datetime="${esc(D.meta.today)}">Updated ${esc(date(D.meta.today))}</time>
      <a href="#/area/all?h=all">Explore Index →</a>
    </header>
    <section id="selection" aria-label="Research selection"></section>
    <section class="panel domain-map" aria-label="Main candidates by domain"></section>

    <section class="lens-strip" aria-label="Quick Index filters">
      <span class="lens-lbl">Main candidates outside Harbor</span>
      <a class="lens-pill" href="#/area/all?lens=scored">Full-set result <b>${num(scored)}</b></a>
      <a class="lens-pill" href="#/area/all?lens=followup">Result to check <b>${num(follow)}</b></a>
      <a class="lens-pill" href="#/area/all?lens=cards">Frontier model cards <b>${num(onCards)}</b></a>
      <a class="lens-pill" href="#/area/all?pub=1">Some or all tasks public <b>${num(pubCount)}</b></a>
      <a class="lens-pill" href="#/area/all?nw=1" title="Published up to 30 days ago, using first seen if undated">Age ≤ 30 days <b>${num(fresh30)}</b></a>
    </section>

    <section class="pulse-row">
      <div class="panel pulse-card">
        <div class="p-h">
          <h2>Adapter List</h2>
          <span class="p-n">${num(D.currentAdapters.length)} entries · ${num(A.counts.rows)} sheet rows</span>
          <a class="p-more" href="#/adapters">Open Adapters →</a>
        </div>
        <div class="p-bar">${stageCounts.filter(([, n]) => n).map(([label, n, cls]) => `<a class="p-seg ${cls}" style="flex:${n}" href="#/adapters?stage=${cls}" title="${label}: ${n}"><span>${n}</span></a>`).join("")}</div>
        <div class="p-legend">${stageCounts.map(([label, n, cls]) => `<span><i class="${cls}"></i>${label} <b>${n}</b></span>`).join("")}
          ${otherStages ? `<span>Other statuses <b>${num(otherStages)}</b></span>` : ""}</div>
        <div class="p-chips">
          <a class="p-chip lav" href="#/adapters?v=suggest"><b>${num(picks)}</b> suggested adapters</a>
          <a class="p-chip mint" href="#/adapters?v=format"><b>${num(releases)}</b> main ${releases === 1 ? "entry" : "entries"} with a Harbor release</a>
          <a class="p-chip rose" href="#/adapters?check=1"><b>${A.mismatches.length}</b> to check</a>
        </div>
      </div>
      <div class="panel wave-card" id="wave-slot"></div>
    </section>
  </div>`;

  mountWave(app.querySelector("#wave-slot"));

  mountSelection(app.querySelector("#selection"));
  app.querySelector(".page").addEventListener("click", e => {
    const btn = e.target.closest("[data-inspect]");
    if (btn) openDrawer(btn.dataset.inspect);
  });
  mountDomains(app.querySelector(".domain-map"));
}
