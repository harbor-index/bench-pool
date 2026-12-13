/* Harbor Prism Finale — Overview Home
   - Explicit Critical/High/Medium/Low legend + labeled level pills & reasons inside Research Domain cards
   - Rotating light-beam Priority Spotlight card (no scrolling ad-like ticker)
   - Compact Adapter Hand-Off Pulse with 4 distinct stage colors (To be taken / Working / Under review / Merged)
   - Scrubbable 30-day Discovery Wave */
import { D, candidatesIn, levelCounts } from "./data.js";
import {
  esc, num, date, areaIcon, AREA_SHORT, AREA_SCOPE, LEVELS, LEVEL, levelChip, priorityReasons, attention, countUp,
} from "./util.js";

const DOMAIN_HUE = {
  1: "violet", 2: "cyan", 3: "indigo", 4: "emerald", 5: "sky",
  6: "teal", 7: "amber", 8: "rose", 9: "fuchsia", 10: "peach",
};
const weight = (c) => c.critical * 100 + c.high * 10 + c.medium + c.low * 0.1;

// Four distinct, non-confusing colors for the 4 adapter stages
const PULSE_STAGES = [
  ["To be taken", "To be taken", "taken"],
  ["Working", "Working", "working"],
  ["Under Review", "Under review", "review"],
  ["Merged", "Merged", "merged"],
];

function scoreRing(pct) {
  const has = pct != null;
  const r = 21, C = 2 * Math.PI * r;
  const fill = has ? (pct / 100) * C : 0;
  const tone = !has ? "na" : pct > 80 ? "hot" : pct > 50 ? "amber" : pct > 20 ? "sky" : "mint";
  return `<div class="sring ${tone}" title="${has ? `Best score ${Math.round(pct)}% (${Math.round(100 - pct)}% headroom)` : "No comparable overall score"}">
    <svg viewBox="0 0 50 50" width="50" height="50"><circle class="sr-bg" cx="25" cy="25" r="${r}"/>${has ? `<circle class="sr-fg" cx="25" cy="25" r="${r}" stroke-dasharray="${fill.toFixed(1)} ${C.toFixed(1)}"/>` : ""}</svg>
    <span>${has ? `${Math.round(pct)}%` : "—"}</span>
  </div>`;
}

function bindSpotlight(root) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  root.querySelectorAll(".spot-glow").forEach((el) => {
    el.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      el.style.setProperty("--mx", `${e.clientX - r.left}px`);
      el.style.setProperty("--my", `${e.clientY - r.top}px`);
    });
  });
}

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
  const summary = `<b>${num(D.fresh.last_7.length)}</b> in 7d · ${num(D.fresh.last_30.length)} in 30d`;

  el.innerHTML = `<div class="p-h">
      <h2>30-day discovery wave</h2>
      <span class="wave-read" id="wave-read">${summary}</span>
    </div>
    <svg class="wave-svg" id="wave-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">
      <defs>
        <linearGradient id="finWave" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stop-color="#8b5cf6"/><stop offset="55%" stop-color="#06b6d4"/><stop offset="100%" stop-color="#10b981"/>
        </linearGradient>
        <linearGradient id="finFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#8b5cf6" stop-opacity="0.22"/><stop offset="100%" stop-color="#06b6d4" stop-opacity="0.01"/>
        </linearGradient>
      </defs>
      <path d="${area}" fill="url(#finFill)"/>
      <path class="w-line" d="${line}" stroke="url(#finWave)"/>
      <line class="w-guide" id="w-guide" x1="0" y1="${pad.t}" x2="0" y2="${pad.t + ih}" opacity="0"/>
      <circle class="w-dot" id="w-dot" cx="0" cy="0" r="4.5" opacity="0"/>
      <text class="w-ax" x="${pad.l}" y="${H - 4}">${date(pts[0][0], false)}</text>
      <text class="w-ax" x="${W - pad.r}" y="${H - 4}" text-anchor="end">${date(pts[pts.length - 1][0], false)}</text>
    </svg>
    <div class="mod-foot"><span>Hover curve to scrub daily arrivals</span><a href="#/new">Open arrivals digest →</a></div>`;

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

export function renderFinaleHome(app, openDrawer, onCompare, isCompared) {
  const f = D.meta.funnel;
  const todo = D.candidates.filter((c) => c.hgroup === "not");
  const lc = levelCounts(todo);
  const inHarbor = D.candidates.filter((c) => c.hgroup === "in").length;
  const wideOpen = todo.filter((c) => c.scorePct != null && c.scorePct < 20).length;
  const onCards = todo.filter((c) => (c.att.cards || 0) > 0).length;
  const pubCount = todo.filter((c) => c.tasksPublic).length;
  const fresh30 = todo.filter((c) => c.new).length;

  const picks = todo.filter((c) => c.level === "critical").slice(0, 8);
  let pickIdx = 0;

  const domains = D.areas.map((a) => {
    const k = a.area == null ? "none" : String(a.area);
    const allA = candidatesIn(k);
    const t = allA.filter((c) => c.hgroup === "not");
    const inC = allA.filter((c) => c.hgroup === "in").length;
    const goC = allA.filter((c) => c.hgroup === "going").length;
    return { a, k, allA, todo: t, counts: levelCounts(t), inC, goC, hue: DOMAIN_HUE[a.area] || "sky" };
  }).sort((x, y) => weight(y.counts) - weight(x.counts));

  const A = D.adapter;
  const stageCounts = PULSE_STAGES.map(([st, label, cls]) => [label, A.rows.filter((r) => (r.status || "") === st).length, cls]);

  const renderPick = (c) => {
    if (!c) return "";
    const cmpOn = isCompared(c.id);
    const quote = (c.quotes || {}).highlight || (c.quotes || {}).tasks || "";
    return `<div class="beam-in">
      <div class="bm-top">
        <span class="bm-k"><i class="live-dot"></i>Priority Spotlight · ${pickIdx + 1} / ${picks.length}</span>
        <div class="bm-nav">
          <button type="button" class="bm-arr" data-step="-1" aria-label="Previous spotlight">←</button>
          <button type="button" class="bm-arr" data-step="1" aria-label="Next spotlight">→</button>
        </div>
      </div>
      <div class="bm-head">
        <div class="bm-id">
          <div class="bm-meta">${levelChip(c.level, "sm")}<span class="bm-area">${areaIcon(c.area, 13)}${esc(AREA_SHORT[c.area] || "")}</span></div>
          <h2 class="bm-name">${esc(c.name)}</h2>
        </div>
        ${scoreRing(c.scorePct)}
      </div>
      <p class="bm-hl">${esc(c.highlight || c.problem || "")}</p>
      <ul class="bm-reasons"${c.manual_review ? ' translate="no"' : ""}>${priorityReasons(c).slice(0, 3).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      ${quote ? `<blockquote class="bm-quote">“${esc(quote.slice(0, 128))}${quote.length > 128 ? "…" : ""}”</blockquote>` : ""}
      <div class="bm-foot">
        ${attention(c.att)}
        <div class="bm-acts">
          <button type="button" class="cmp-btn${cmpOn ? " on" : ""}" data-cmp="${c.id}">${cmpOn ? "✓ Pinned" : "+ Compare"}</button>
          <button type="button" class="bm-cta" data-inspect="${c.id}">Inspect dossier →</button>
        </div>
      </div>
    </div>`;
  };

  app.innerHTML = `<div class="page wide">
    <section class="fin-hero">
      <div class="fh-left">
        <div class="fh-pill"><span class="live-dot"></span>Harbor Index · Sources reviewed for ${num(f.profiled)} of ${num(f.benchmarks)} benchmarks · ${esc(date(D.meta.today))}</div>
        <h1><span class="prism-txt">${num(todo.length)} benchmarks</span> ready for Harbor.</h1>
        <p class="fh-sub">Explore candidates by priority, inspect the available evidence, and check adapter progress.</p>
        <div class="fh-actions">
          <a class="btn-primary" href="#/area/all">Open Index Explorer →</a>
          <a class="btn-glass" href="#/area/all?lv=critical">Critical only (${lc.critical})</a>
          <a class="btn-glass" href="#/adapters?v=suggest">Suggested (${A.suggested.length})</a>
        </div>
        <div class="fh-stats">
          <a class="fstat" href="#/area/all?lv=critical"><b data-count="${lc.critical}">${lc.critical}</b><span>Critical open</span></a>
          <a class="fstat" href="#/area/all?lv=high"><b data-count="${lc.high}">${lc.high}</b><span>High open</span></a>
          <a class="fstat" href="#/area/all?h=in"><b data-count="${inHarbor}">${num(inHarbor)}</b><span>In Harbor</span></a>
          <a class="fstat" href="#/new"><b data-count="${D.fresh.last_7.length}">${num(D.fresh.last_7.length)}</b><span>New in 7 days</span></a>
        </div>
      </div>
      <div class="beam-card" id="beam-card">${renderPick(picks[0])}</div>
    </section>

    <section class="lens-strip" aria-label="Quick Index lenses">
      <span class="lens-lbl">Quick lenses</span>
      <a class="lens-pill" href="#/area/all?lv=critical"><i class="ldot lav"></i>Critical unadapted <b>${lc.critical}</b></a>
      <a class="lens-pill" href="#/area/all?lens=open"><i class="ldot mint"></i>Wide headroom &lt;20% <b>${wideOpen}</b></a>
      <a class="lens-pill" href="#/area/all?lens=cards"><i class="ldot sky"></i>Frontier model cards <b>${onCards}</b></a>
      <a class="lens-pill" href="#/area/all?pub=1"><i class="ldot indigo"></i>Public tasks ready <b>${pubCount}</b></a>
      <a class="lens-pill" href="#/area/all?nw=1" title="Published up to 30 days ago, using first seen if undated"><i class="ldot teal"></i>Age ≤ 30 days <b>${fresh30}</b></a>
    </section>

    <section class="dom-sec">
      <div class="sec-h">
        <div>
          <h2>Research domains <span class="p-n">${domains.length} areas</span></h2>
          <p class="sec-sub">Ordered by Critical &amp; High priority weight. Click any benchmark to inspect its dossier, or open the domain in Index.</p>
        </div>
        <a class="sec-link" href="#/area/all">Explore all in Index →</a>
      </div>
      <div class="dgrid">${domains.map((d, i) => {
        const covPct = Math.round(((d.inC + d.goC) / Math.max(1, d.allA.length)) * 100);
        const feat = i < 2;
        const shown = d.todo.slice(0, feat ? 5 : 3);
        const more = d.todo.length - shown.length;
        return `<article class="dcard spot-glow ${d.hue}${feat ? " feat" : ""}" style="--i:${i}">
          <div class="dc-head">
            <a class="dc-title" href="#/area/${d.k}">
              <span class="dc-ic">${areaIcon(d.a.area, 18)}</span>
              <div><h3>${esc(d.a.name)}</h3><p>${esc(AREA_SCOPE[d.a.area] || "")}</p></div>
            </a>
            <div class="dc-num"><b>${d.todo.length}</b><span>unadapted</span></div>
          </div>
          <div class="dc-bars">
            <div class="dc-lv">${LEVELS.filter((lv) => d.counts[lv]).map((lv) => `<i class="${lv}" style="flex:${d.counts[lv]}" title="${d.counts[lv]} ${LEVEL[lv][0]}"></i>`).join("")}</div>
            <span class="dc-cov">${covPct}% Harbor cov.</span>
          </div>
          <div class="dc-key">${LEVELS.filter((lv) => d.counts[lv]).map((lv) => `<span class="dk ${lv}"><i></i>${d.counts[lv]} ${LEVEL[lv][0].toLowerCase()}</span>`).join("")}</div>
          <ol class="dc-list">${shown.map((c) => `<li>
            <button type="button" class="dc-row" data-inspect="${c.id}">
              ${levelChip(c.level, "sm")}
              <span class="dc-nm">${esc(c.name)}</span>
              ${c.new ? `<span class="newtag">new</span>` : ""}
              ${feat && priorityReasons(c).length ? `<em class="dc-why"${c.manual_review ? ' translate="no"' : ""}>${esc(priorityReasons(c)[0])}</em>` : ""}
              ${c.scorePct != null ? `<span class="dc-sc${c.scorePct > 80 ? " hot" : ""}">${Math.round(c.scorePct)}%</span>` : ""}
            </button>
          </li>`).join("")}</ol>
          <div class="dc-foot">
            <span>${more > 0 ? `and ${more} more · ` : ""}${d.inC} in Harbor</span>
            <a href="#/area/${d.k}">Open in Index →</a>
          </div>
        </article>`;
      }).join("")}</div>
    </section>

    <section class="pulse-row">
      <div class="panel spot-glow pulse-card">
        <div class="p-h">
          <h2>Adapter hand-off</h2>
          <span class="p-n">${num(A.counts.rows)} sheet rows</span>
          <a class="p-more" href="#/adapters">Open Adapters →</a>
        </div>
        <div class="p-bar">${stageCounts.map(([label, n, cls]) => `<a class="p-seg ${cls}" style="flex:${Math.max(n, 14)}" href="#/adapters" title="${label}: ${n}"><span>${n}</span></a>`).join("")}</div>
        <div class="p-legend">${stageCounts.map(([label, n, cls]) => `<span><i class="${cls}"></i>${label} <b>${n}</b></span>`).join("")}</div>
        <div class="p-chips">
          <a class="p-chip lav" href="#/adapters?v=suggest"><b>${A.suggested.length}</b> suggested next</a>
          <a class="p-chip mint" href="#/adapters?v=format"><b>${(A.harbor_format || []).length}</b> in Harbor format</a>
          <a class="p-chip rose" href="#/adapters"><b>${A.mismatches.length}</b> PR mismatches</a>
        </div>
      </div>
      <div class="panel spot-glow wave-card" id="wave-slot"></div>
    </section>
  </div>`;

  mountWave(app.querySelector("#wave-slot"));

  const beamCard = app.querySelector("#beam-card");
  beamCard.addEventListener("click", (e) => {
    const step = e.target.closest("[data-step]");
    if (step && picks.length) {
      pickIdx = (pickIdx + +step.dataset.step + picks.length) % picks.length;
      beamCard.innerHTML = renderPick(picks[pickIdx]);
      return;
    }
    const cmp = e.target.closest("[data-cmp]");
    if (cmp) {
      onCompare(cmp.dataset.cmp);
      beamCard.innerHTML = renderPick(picks[pickIdx]);
      return;
    }
    const ins = e.target.closest("[data-inspect]");
    if (ins) openDrawer(ins.dataset.inspect);
  });

  app.addEventListener("click", (e) => {
    if (e.target.closest("#beam-card")) return;
    const ins = e.target.closest("[data-inspect]");
    if (ins) openDrawer(ins.dataset.inspect);
  });

  bindSpotlight(app);
  countUp(app);
}
