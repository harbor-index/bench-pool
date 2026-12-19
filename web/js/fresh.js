/* New arrivals: interactive 30-day bar chart (hover tooltip + click a day to filter),
   candidate digest grouped by level with direct drawer inspection, and unread breakdown by area. */
import { D } from "./data.js";
import { esc, num, plural, date, areaIcon, LEVELS, levelChip, priorityReasons, attention, attScore, modeWord, setQuery, harborChip, bindSheen } from "./util.js";

function buildDaySeries() {
  const end = new Date(D.fresh.today || D.today);
  const out = [];
  for (let i = 29; i >= 0; i--) {
    const d = new Date(end); d.setUTCDate(d.getUTCDate() - i);
    const k = d.toISOString().slice(0, 10);
    out.push([k, D.fresh.by_day[k] || 0]);
  }
  return out;
}

export function renderNew(app, q, openDrawer) {
  const range = q.range === "30" ? 30 : 7;
  const series = buildDaySeries();
  const pickDay = series.some(([day]) => day === q.day) ? q.day : "";
  let items = range === 7 && !pickDay ? D.fresh.last_7 : D.fresh.last_30;
  if (pickDay) items = items.filter((x) => String(x.first_seen || "").slice(0, 10) === pickDay);

  const cands = items.filter((x) => x.state === "candidate").map((x) => D.cand.get(x.id)).filter(Boolean);
  const pending = items.filter((x) => x.state === "not_profiled");
  const unreadable = items.filter((x) => x.state === "unreadable").length;
  const excluded = items.filter((x) => x.state === "excluded").length;

  const byArea = new Map();
  for (const x of pending) {
    const k = x.area == null ? "none" : String(x.area);
    if (!byArea.has(k)) byArea.set(k, []);
    byArea.get(k).push(D.byId.get(x.id) || x);
  }
  const areaRows = [...byArea.entries()].sort((a, b) => b[1].length - a[1].length);
  for (const [, l] of areaRows) l.sort((a, b) => attScore(b.att || {}) - attScore(a.att || {}));

  const open = q.open || "";
  const span = pickDay ? `on ${date(pickDay)}` : `in the last ${range} days`;
  const chartCount = pickDay ? `${date(pickDay, false)}: ${num(items.length)}` : `${num(items.length)} / ${range}d`;
  const max = Math.max(1, ...series.map(([, n]) => n));
  const W = 320, H = 136, bw = W / series.length;

  const bars = series.map(([k, n], i) => {
    const h = n ? Math.max(4, (n / max) * (H - 28)) : 2;
    const sel = pickDay === k;
    const recent = pickDay ? sel : i >= series.length - range;
    return `<g class="dbar ${recent ? "on" : ""}${sel ? " sel" : ""}" data-day="${k}" data-n="${n}" tabindex="0" role="button" aria-label="${date(k)}: ${n} arrived">
      <rect class="dbar-hit" x="${i * bw}" y="0" width="${bw}" height="${H - 18}" fill="transparent"/>
      <rect class="dbar-fill" x="${i * bw + 1.4}" y="${H - 18 - h}" width="${bw - 2.8}" height="${h}" rx="3"/>
    </g>`;
  }).join("");

  app.innerHTML = `<div class="page">
    <header class="hero sm">
      <div class="aurora" aria-hidden="true"></div>
      <div class="hero-ctl"><div class="seg" id="range">${[["7", "7 days"], ["30", "30 days"]].map(([k, l]) => `<button type="button" data-range="${k}" aria-pressed="${!pickDay && String(range) === k}">${l}</button>`).join("")}</div></div>
      <h1><span class="h-a">${plural(items.length, "benchmark")} arrived ${span}. ${plural(cands.length, "is a candidate", "are candidates")}.</span>
      <span class="h-b">“Arrived” means first seen by bench-pool. Select a bar to see a single day.</span></h1>
      ${pickDay ? `<div class="fchips" style="margin-top:12px"><button type="button" class="fchip" id="clear-day">Day: ${esc(date(pickDay))}<span>×</span></button></div>` : ""}
    </header>
    <div class="newgrid">
      <div>
        ${cands.length ? LEVELS.map((lv) => {
          const l = cands.filter((c) => c.level === lv);
          return l.length ? `<section class="lvgroup"><h2>${lv ? levelChip(lv) : "Unrated"}<span class="muted">${l.length}</span></h2>
            <ul class="digest">${l.map((c) => `<li class="sheen"><div class="dg-top">
              <button type="button" class="dg-n" data-inspect="${c.id}">${esc(c.name)}</button>
              <span class="area" title="${esc(c.sub || "")}">${areaIcon(c.area, 13)}${esc(D.areaName.get(c.area == null ? "none" : String(c.area)) || "")}</span>
              ${c.scorePct != null ? `<span class="ac-sc">${Math.round(c.scorePct)}%</span>` : ""}
              ${c.hgroup !== "not" ? harborChip(c.harbor, "sm") : ""}</div>
              <p class="dg-h">${esc(c.highlight || "")}</p>
              <p class="dg-r"${c.manual_review ? ' translate="no"' : ""}>${priorityReasons(c).slice(0, 2).map((r) => `<span>${esc(r)}</span>`).join("")}</p></li>`).join("")}</ul></section>` : "";
        }).join("") : `<p class="quiet-line">No candidates yet.</p>`}

        <section class="rest">
          <h2 class="rest-h"><span class="newtag">${num(pending.length)}</span> <span>Waiting to be read</span> · <span>Unreadable</span> ${num(unreadable)} · <span>Excluded</span> ${num(excluded)}</h2>
          <ul class="byarea-new">${areaRows.map(([k, l]) => `<li class="${open === k ? "open" : ""}">
            <button type="button" data-open="${k}" aria-expanded="${open === k}"><span class="chev" aria-hidden="true">›</span>${areaIcon(k === "none" ? null : +k, 15)}<span class="ba-n">${esc(D.areaName.get(k) || "No area yet")}</span><b>${l.length}</b></button>
            ${open === k ? `<ul class="qlist">${l.slice(0, 30).map((b) => `<li><button type="button" class="qbtn" data-inspect="${b.id}">${esc(b.name)}</button><span class="muted">${modeWord(b.mode)}</span>${attention(b.att || {})}${b.harbor ? harborChip(b.harbor, "sm") : ""}</li>`).join("")}</ul>
              ${l.length > 30 ? `<a class="more-l" href="#/area/${k}?queue=1&h=all">All ${l.length} in the area's queue →</a>` : ""}` : ""}
          </li>`).join("")}</ul>
        </section>
      </div>
      <aside class="panel daysp sheen">
        <div class="p-h"><h2>Arrivals per day</h2><span class="p-n" id="day-hover">${chartCount}</span></div>
        <svg class="days" id="days-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Arrivals per day over 30 days">
          ${bars}
          <text x="0" y="${H - 3}">${date(series[0][0], false)}</text>
          <text x="${W}" y="${H - 3}" text-anchor="end">${date(series[series.length - 1][0], false)}</text>
        </svg>
        <p class="p-s">${pickDay ? `Filtering to ${date(pickDay)}. Click the bar again to clear.` : `Last ${range} days. Average ~${Math.round(items.length / range)} benchmarks per day.`}</p>
      </aside>
    </div>
  </div>`;

  const dayHover = app.querySelector("#day-hover");
  const svg = app.querySelector("#days-svg");
  svg.addEventListener("pointermove", (e) => {
    const g = e.target.closest(".dbar");
    dayHover.textContent = g ? `${date(g.dataset.day, false)}: ${g.dataset.n}` : chartCount;
  });
  svg.addEventListener("pointerleave", () => { dayHover.textContent = chartCount; });
  svg.addEventListener("keydown", e => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    e.target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    app.querySelector(`[data-day="${e.target.dataset.day}"]`)?.focus();
  });
  svg.addEventListener("click", (e) => {
    const g = e.target.closest(".dbar"); if (!g) return;
    const nextDay = pickDay === g.dataset.day ? "" : g.dataset.day;
    const q2 = { range: range === 30 ? "30" : "", day: nextDay };
    setQuery(q2);
    renderNew(app, q2, openDrawer);
  });

  const clearBtn = app.querySelector("#clear-day");
  if (clearBtn) clearBtn.addEventListener("click", () => {
    const q2 = { range: range === 30 ? "30" : "" };
    setQuery(q2);
    renderNew(app, q2, openDrawer);
  });

  app.querySelector("#range").addEventListener("click", (e) => {
    const b = e.target.closest("[data-range]"); if (!b) return;
    location.hash = b.dataset.range === "30" ? "#/new?range=30" : "#/new";
  });
  app.querySelector(".byarea-new").addEventListener("click", (e) => {
    const b = e.target.closest("[data-open]"); if (!b) return;
    const k = b.dataset.open;
    const q2 = { range: range === 30 ? "30" : "", day: pickDay, open: open === k ? "" : k };
    setQuery(q2);
    renderNew(app, q2, openDrawer);
  });
  app.querySelector(".newgrid").addEventListener("click", (e) => {
    const ins = e.target.closest("[data-inspect]");
    if (ins) openDrawer(ins.dataset.inspect);
  });
  bindSheen(app);
}
