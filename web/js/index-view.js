import { queueGroups, stages, statusStrip } from "./reading.js";
import { D, candidatesIn, matchesDomain, queueIn } from "./data.js";
import { renderBench } from "./bench.js";
import {
  esc, num, scoreText, missingScore, plural, date, areaIcon, areaKey, subKey, LEVEL, levelChip, HARBOR_FILTER, harborGroup, harborChip,
  matchesName, attention, attScore, modeWord, setQuery, parseHash, shortDate, AREA_SHORT, bindSheen,
  PRIORITY_FILTERS, priorityKey, levelLabel, editionLabel,
} from "./util.js";

const priorityLabel = (lv, style = "plain") => LEVEL[lv] ? levelChip(lv, style) : levelLabel(lv);

const LENSES = {
  scored: ["Has a full-set result", (c) => c.scorePct != null],
  followup: ["Result to check", (c) => !!c.follow_up],
  cards: ["On frontier model cards", (c) => (c.att.cards || 0) > 0],
};

const SORTS = {
  level: (a, b) => D.rank.get(a.id) - D.rank.get(b.id),
  name: (a, b) => String(a.name).localeCompare(String(b.name)),
  score: (a, b) => a.scorePct - b.scorePct,
  att: (a, b) => attScore(b.att) - attScore(a.att),
  harbor: (a, b) => ["not", "going", "in"].indexOf(a.hgroup) - ["not", "going", "in"].indexOf(b.hgroup) || D.rank.get(a.id) - D.rank.get(b.id),
  published: (a, b) => String(b.published || "").localeCompare(String(a.published || "")),
};
const COLS = [
  ["level", "Priority", ""], ["name", "Benchmark", ""], ["score", "Best full-set result", "c-sc"], ["att", "Attention", "c-att r"],
  ["harbor", "Harbor", "c-hb"], ["published", "Published", "c-dt r"],
];
const QSTEP = 40;
const PAGE_STEP = 120;
const wide = () => matchMedia("(min-width: 1101px)").matches;
const phone = () => matchMedia("(max-width: 760px)").matches;

function readState(q) {
  return {
    sel: q.sel || null,
    layout: q.layout === "cards" ? "cards" : "rows",
    qtext: q.q || "",
    lens: LENSES[q.lens] ? q.lens : "",
    lv: q.lv ? q.lv.split(",").filter((x) => PRIORITY_FILTERS.includes(x)) : [],
    h: HARBOR_FILTER.some(([k]) => k === q.h) ? q.h : "not",
    pub: q.pub === "1", nw: q.nw === "1", sub: q.sub || "",
    sort: SORTS[q.sort] ? q.sort : "level", dir: q.dir === "desc" ? "desc" : "asc",
    queue: q.queue === "1" ? "not_profiled" : stages.find(([k]) => k === q.queue)?.[0] || "candidate", qn: Math.max(QSTEP, +q.qn || QSTEP),
  };
}
function writeState(s) {
  setQuery({
    sel: s.sel, layout: s.layout === "cards" ? "cards" : "", q: s.qtext, lens: s.lens,
    lv: s.lv.join(","), h: s.h === "not" ? "" : s.h,
    pub: s.pub ? "1" : "", nw: s.nw ? "1" : "", sub: s.sub,
    sort: s.sort === "level" ? "" : s.sort, dir: s.dir === "desc" ? "desc" : "",
    queue: s.queue === "candidate" ? "" : s.queue, qn: s.qn > QSTEP ? s.qn : "",
  });
}

function passes(c, s, skip = "") {
  if (skip !== "lv" && s.lv.length && !s.lv.includes(priorityKey(c))) return false;
  if (skip !== "lens" && s.lens && !LENSES[s.lens][1](c)) return false;
  if (skip !== "h" && s.h !== "all" && c.hgroup !== s.h) return false;
  if (skip !== "pub" && s.pub && !c.tasksPublic) return false;
  if (skip !== "nw" && s.nw && !c.new) return false;
  if (skip !== "sub" && s.sub && subKey(c) !== s.sub) return false;
  if (skip !== "q" && s.qtext && c.id !== s.qtext.toLowerCase() && !matchesName(c.name, s.qtext) && !matchesDomain(c, s.qtext)) {
    const f = s.qtext.toLowerCase();
    if (!`${c.edition?.name || ""} ${c.highlight || ""} ${c.problem || ""}`.toLowerCase().includes(f)) return false;
  }
  return true;
}
const filtersOn = (s) => s.lv.length || s.lens || s.h !== "not" || s.pub || s.nw || s.sub || s.qtext;

function summary(c) {
  return [editionLabel(c), c.highlight || c.problem].filter(Boolean).map(esc).join(" · ");
}

function scorePill(c) {
  if (c.scorePct == null) return `<span class="sc-na">${missingScore(c)}</span>`;
  const p = c.scorePct;
  return `<span class="sc-inline" title="Best full-set result · ${scoreText(p)} ${esc(c.best?.metric)}">
    <span class="sc-bar"><i style="width:${p.toFixed(1)}%"></i></span>
    <b>${scoreText(p)}</b>${c.follow_up ? `<span class="score-flag" title="A higher result needs review" aria-label="A higher result needs review">•</span>` : ""}
  </span>`;
}

export function indexCsv(list) {
  const escCsv = (v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
  const head = ["id", "name", "area", "subdomain", "level", "best_score_pct", "metric", "harbor", "model_cards", "stars", "citations", "published", "highlight",
    "state", "domain_source", "priority_stars"];
  const lines = [head.join(",")];
  for (const c of list) {
    lines.push([
      c.id, c.name, D.areaName.get(areaKey(c.area)) || "", c.sub, c.level,
      c.scorePct ?? "", c.best?.metric || "", c.harbor || "none",
      c.att.cards, c.att.stars, c.att.cites, c.published || "", c.highlight || "",
      c.series_only ? "series" : c.state || "candidate", c.domain_source, LEVEL[c.level]?.[0],
    ].map(escCsv).join(","));
  }
  return lines.join("\n");
}

function downloadCsv(list, title) {
  const blob = new Blob([indexCsv(list)], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `bench-pool-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function renderFinaleIndex(app, key, q, { onCompare, isCompared }) {
  const area = key === "all" ? null : D.areaOf.get(key);
  if (key !== "all" && !area) {
    app.innerHTML = `<div class="page"><div class="empty"><p>There is no area “${esc(key)}”.</p><p><a href="#/">Back to Overview</a></p></div></div>`;
    return;
  }
  const s = readState(q);
  const title = key === "all" ? "All domains" : area.name;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("bp.finale.split")) || {}; } catch (e) { /* ignore */ }

  app.innerHTML = `<div class="split" id="split" style="--sb:${saved.sb || 246}px;--ins:${saved.ins || 440}px">
    <aside class="sb" id="sb" aria-label="Index filters">
      <button type="button" class="tbtn sb-toggle" id="sb-done">View results</button>
      <div class="sb-search">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4 4"/></svg>
        <input id="sb-q" type="search" value="${esc(s.qtext)}" placeholder="Filter by keyword…" aria-label="Filter by keyword">
      </div>
      <div id="sb-groups"></div>
    </aside>
    <div class="dv" data-dv="sb" role="separator" aria-orientation="vertical" aria-label="Resize sidebar"></div>
    <section class="center" aria-label="Benchmark index">
      <div class="ch">
        <div class="ch-t">
          <button type="button" class="tbtn sb-toggle" id="sb-toggle" aria-controls="sb" aria-expanded="false">Filters</button>
          <h1>${key === "all" ? areaIcon("all", 20) : areaIcon(area.area, 20)}<span>${esc(title)}</span></h1>
          <div class="ch-tools">
            <button type="button" class="csv-btn" id="csv-btn" title="Export current filtered list as CSV">Export CSV</button>
            <div class="seg sm" id="layout-seg">
              <button type="button" data-layout="rows" aria-pressed="${s.layout === "rows"}">Rows</button>
              <button type="button" data-layout="cards" aria-pressed="${s.layout === "cards"}">Cards</button>
            </div>
          </div>
        </div>
        <div class="read-strip" id="reading" role="group" aria-label="Review status"></div>
        <p class="ch-s" id="ch-s" aria-live="polite"></p>
        <div class="fchips" id="fchips"></div>
      </div>
      <div class="cb" id="cb"></div>
    </section>
    <div class="dv" data-dv="ins" role="separator" aria-orientation="vertical" aria-label="Resize inspector"></div>
    <aside class="insp" id="insp" aria-label="Benchmark dossier"></aside>
  </div>`;

  const $ = (id) => app.querySelector("#" + id);
  const split = $("split"), sbGroups = $("sb-groups"), cb = $("cb"), insp = $("insp");
  const all = candidatesIn(key);
  const queue = queueIn(key);
  let lastShown = [];
  let pageLimit = PAGE_STEP;

  function sidebar() {
    const reviewing = s.queue !== "candidate";
    const areaRow = (k, full, ico, subs) => {
      const rows = reviewing
        ? queueGroups(queueIn(k), s.h, s.qtext)[s.queue]
        : candidatesIn(k).filter(c => passes(c, s, "sub"));
      const on = k === key;
      const link = `<a class="sr${on ? " on" : ""}${!rows.length && !on ? " zero" : ""}" href="#/area/${k}" title="${esc(full)}">${ico}<span class="sr-l">${esc(AREA_SHORT[k] || full)}</span><span class="sr-n">${num(rows.length)}</span></a>`;
      if (!on || !subs) return link;
      const counts = new Map();
      for (const c of rows) counts.set(subKey(c), (counts.get(subKey(c)) || 0) + 1);
      const visible = [...subs, "No subdomain yet"].filter(sub => counts.has(sub) || s.sub === sub);
      if (!visible.length) return link;
      return link + `<div class="subs">${visible.map(sub => {
        const active = s.sub === sub;
        return `<button type="button" class="sr${active ? " on" : ""}" aria-pressed="${active}" data-sub="${esc(sub)}"><span class="sr-l">${esc(sub)}</span><span class="sr-n">${num(counts.get(sub) || 0)}</span></button>`;
      }).join("")}</div>`;
    };
    const lvCounts = Object.fromEntries(PRIORITY_FILTERS.map((lv) => [lv, all.filter((c) => priorityKey(c) === lv && passes(c, s, "lv")).length]));
    sbGroups.innerHTML = `<nav class="sg" aria-label="Domains"><div class="sg-h">Domains</div>
        ${areaRow("all", "All domains", areaIcon("all", 16), [])}
        ${D.areas.filter((a) => a.area != null).map((a) => areaRow(String(a.area), a.name, areaIcon(a.area, 16), a.subs)).join("")}
        ${D.areaOf.has("none") ? areaRow("none", "No area yet", areaIcon(null, 16)) : ""}
      </nav>
      <div class="sg" ${reviewing ? "hidden" : ""}><div class="sg-h">Priority level</div>
        <div class="lvpick">${PRIORITY_FILTERS.filter(lv => LEVEL[lv] || lvCounts[lv] || s.lv.includes(lv)).map((lv) => `<button type="button" class="lvb ${lv}" data-lv="${lv}" aria-pressed="${s.lv.includes(lv)}" ${!lvCounts[lv] && !s.lv.includes(lv) ? "disabled" : ""}>${priorityLabel(lv)}<b>${num(lvCounts[lv])}</b></button>`).join("")}</div>
      </div>
      <div class="sg"><div class="sg-h">Harbor status</div>
        <div class="radio">${HARBOR_FILTER.map(([k, label]) => `<button type="button" data-h="${k}" aria-pressed="${s.h === k}">${label}<b>${num(reviewing ? queueGroups(queue, k, s.qtext, s.sub)[s.queue].length : all.filter((c) => (k === "all" || c.hgroup === k) && passes(c, s, "h")).length)}</b></button>`).join("")}</div>
      </div>
      <div class="sg" ${reviewing ? "hidden" : ""}><div class="sg-h">Signals</div>
        <label class="tog"><input type="checkbox" data-t="pub" ${s.pub ? "checked" : ""}><span>Some or all tasks public</span><b>${num(all.filter((c) => c.tasksPublic && passes(c, s, "pub")).length)}</b></label>
        <label class="tog" title="Published up to 30 days ago, using first seen if undated"><input type="checkbox" data-t="nw" ${s.nw ? "checked" : ""}><span>Age ≤ 30 days</span><b>${num(all.filter((c) => c.new && passes(c, s, "nw")).length)}</b></label>
      </div>
      ${filtersOn(s) ? `<button type="button" class="clear" data-clear>Reset filters</button>` : ""}`;
  }

  function list(restore = false) {
    const shown = all.filter((c) => passes(c, s));
    const cmp = SORTS[s.sort];
    shown.sort((a, b) => {
      if (s.sort === "score" && (a.scorePct == null || b.scorePct == null)) {
        return Number(a.scorePct == null) - Number(b.scorePct == null);
      }
      return (s.dir === "desc" ? -1 : 1) * cmp(a, b);
    });
    lastShown = shown;
    const groups = queueGroups(queue, s.h, s.qtext, s.sub);
    const qList = groups[s.queue];
    const counts = { candidate: shown.length, ...Object.fromEntries(Object.entries(groups).map(([k, v]) => [k, v.length])) };
    $("reading").innerHTML = statusStrip(counts, s.queue);
    $("layout-seg").hidden = Boolean(qList);
    const hints = {
      not_profiled: "Awaiting review",
      unreadable: "Insufficient source material · Retried automatically",
      excluded: "Reviewed and left out · Select a row for the reason",
    };
    $("ch-s").innerHTML = qList
      ? `<span>${hints[s.queue]}</span> · <span>Ordered by attention</span>`
      : `<span>${s.h === "not" ? "Not in Harbor yet" : s.h === "going" ? "In progress" : s.h === "in" ? "Already in Harbor" : "All Harbor statuses"}</span>`;
    const chips = [];
    if (s.qtext) chips.push(["q", `“${s.qtext}”`]);
    if (!qList && s.lens) chips.push(["lens", LENSES[s.lens][0]]);
    if (!qList) s.lv.forEach((lv) => chips.push([`lv:${lv}`, lv]));
    if (!qList && s.h !== "not" && s.h !== "all") chips.push(["h", HARBOR_FILTER.find(([k]) => k === s.h)[1]]);
    if (!qList && s.pub) chips.push(["pub", "Some or all tasks public"]);
    if (!qList && s.nw) chips.push(["nw", "Published in 30d"]);
    if (s.sub) chips.push(["sub", s.sub]);
    $("fchips").innerHTML = chips.map(([k, l]) => `<button type="button" class="fchip" data-x="${esc(k)}">${k.startsWith("lv:") ? priorityLabel(l) : esc(l)}<span>×</span></button>`).join("");

    if (restore && s.sel && !qList) {
      const position = shown.findIndex(c => c.id === s.sel) + 1;
      pageLimit = Math.max(pageLimit, Math.ceil(position / PAGE_STEP) * PAGE_STEP);
    }
    const page = shown.slice(0, pageLimit);
    let bodyHtml = "";
    if (qList) {
      lastShown = qList;
    } else if (!shown.length) {
      bodyHtml = `<div class="none-here"><p>No candidates match these filters.</p><button type="button" class="tbtn" data-clear>Reset filters</button></div>`;
    } else if (s.layout === "cards") {
      bodyHtml = `<div class="idx-cards">${page.map((c) => {
        const cmpOn = isCompared(c.id);
        return `<article class="icard sheen${c.id === s.sel ? " sel" : ""}" data-id="${c.id}">
          <div class="ic-top">${priorityLabel(priorityKey(c), "sm")}${c.new ? `<span class="newtag">new</span>` : ""}${harborChip(c.harbor, "sm")}
            <button type="button" class="cmp-btn${cmpOn ? " on" : ""}" data-cmp="${c.id}">${cmpOn ? "✓ Pinned" : "+ Compare"}</button></div>
          <h3 class="ic-nm">${esc(c.name)}</h3>
          <p class="ic-hl">${summary(c)}</p>
          <div class="ic-scrow">${scorePill(c)}<span class="ic-dt">${c.published ? shortDate(c.published) : ""}</span></div>
          <div class="ic-foot">${attention(c.att)}<span class="ic-area" title="${esc(c.sub || "")}">${areaIcon(c.area, 12)}${esc(AREA_SHORT[c.area] || "")}</span></div>
        </article>`;
      }).join("")}</div>`;
    } else {
      const th = COLS.map(([k, label, cls]) => `<th class="${cls}"><button type="button" data-sort="${k}" class="${s.sort === k ? "on" : ""}">${label}${s.sort === k ? `<span>${s.dir === "asc" ? "↑" : "↓"}</span>` : ""}</button></th>`).join("") + `<th class="c-cmp" title="Compare"></th>`;
      const rows = page.map((c) => {
        const cmpOn = isCompared(c.id);
        return `<tr data-id="${c.id}" class="${c.id === s.sel ? "sel" : ""}" tabindex="-1">
          <td class="c-lv">${priorityLabel(priorityKey(c), "")}</td>
          <td class="c-nm" title="${esc(c.sub || "")}"><div class="nm"><span class="nm-t">${esc(c.name)}</span>${c.new ? `<span class="newtag">new</span>` : ""}</div><div class="hl">${summary(c)}</div></td>
          <td class="c-sc">${scorePill(c)}</td>
          <td class="c-att r">${attention(c.att)}</td>
          <td class="c-hb">${harborChip(c.harbor)}</td>
          <td class="c-dt r" title="${esc(date(c.published))}">${c.published ? shortDate(c.published) : ""}</td>
          <td class="c-cmp"><button type="button" class="cmp-btn sm${cmpOn ? " on" : ""}" data-cmp="${c.id}" title="${cmpOn ? "Remove from compare" : "Pin to compare"}">${cmpOn ? "✓" : "+"}</button></td></tr>`;
      }).join("");
      bodyHtml = `<table class="tbl cands"><thead><tr>${th}</tr></thead><tbody>${rows}</tbody></table>`;
    }

    if (!qList && shown.length > pageLimit) {
      bodyHtml += `<button type="button" class="more" data-more-candidates>Show ${Math.min(PAGE_STEP, shown.length - pageLimit)} more</button>`;
    }
    const qRows = (qList || []).slice(0, s.qn).map((b) => `<tr data-id="${b.id}" class="q ${b.id === s.sel ? "sel" : ""}" tabindex="-1">
      <td class="c-nm" title="${esc(b.sub || "")}"><div class="nm"><span class="nm-t">${esc(b.name)}</span></div></td>
      <td class="c-md">${modeWord(b.mode)}</td>
      <td class="c-att r">${attention(b.att)}</td>
      <td class="c-hb">${harborChip(b.harbor)}</td>
      <td class="c-dt r">${b.published ? shortDate(b.published) : ""}</td></tr>`).join("");

    cb.innerHTML = !qList ? bodyHtml : !qList.length
      ? `<div class="none-here"><p>No benchmarks in this view.</p></div>`
      : `<table class="tbl qtbl"><thead><tr><th>Benchmark</th><th class="c-md">Mode</th><th class="c-att r">Attention</th><th class="c-hb">Harbor</th><th class="c-dt r">Published</th></tr></thead><tbody>${qRows}</tbody></table>
        ${qList.length > s.qn ? `<button type="button" class="more" data-more>Show ${Math.min(QSTEP, qList.length - s.qn)} more</button>` : ""}`;
    bindSheen(cb);
    return lastShown;
  }

  function inspector(id, quiet) {
    if (!id) {
      insp.innerHTML = `<div class="insp-empty">${areaIcon(key === "all" ? "all" : area.area, 28)}<p>Select a benchmark to see its tasks, results and sources.</p><p class="muted">Use ↑ ↓ or j / k to move between rows.</p></div>`;
      split.classList.remove("has-sel");
      return;
    }
    const compare = D.cand.has(id)
      ? `<button type="button" class="cmp-btn${isCompared(id) ? " on" : ""}" data-insp-cmp="${id}">${isCompared(id) ? "✓ Pinned to Compare" : "+ Compare"}</button>`
      : '<span class="muted">Only reviewed candidates can be compared.</span>';
    const inner = document.createElement("div");
    inner.className = "insp-in";
    insp.innerHTML = `<div class="insp-top-bar">
      ${compare}
      <button type="button" class="ib insp-close" data-close aria-label="Close">×</button>
    </div>`;
    insp.appendChild(inner);
    renderBench(inner, id, false);
    if (!quiet) inner.classList.add("swap");
    split.classList.add("has-sel");
  }

  function select(id, o = {}) {
    s.sel = id;
    if (id && phone() && !o.quiet) {
      writeState(s);
      history.replaceState({ indexScroll: cb.scrollTop }, "");
      const indexHash = location.hash;
      location.hash = `#/b/${id}`;
      history.replaceState({ indexHash }, "");
      return;
    }
    cb.querySelectorAll(".sel").forEach((r) => r.classList.remove("sel"));
    const el = id && cb.querySelector(`[data-id="${id}"]`);
    if (el) { el.classList.add("sel"); if (o.scroll) el.scrollIntoView({ block: "nearest" }); }
    inspector(id, o.quiet);
    if (!o.auto) writeState(s);
  }

  function refresh(initial = false) {
    pageLimit = PAGE_STEP;
    sidebar();
    const shown = list(initial);
    const selected = cb.querySelector(".sel");
    if (selected) {
      if (initial) inspector(s.sel, true);
      if (initial && history.state?.indexScroll != null) cb.scrollTop = history.state.indexScroll;
      else selected.scrollIntoView({ block: "nearest" });
    } else {
      select(wide() && shown.length ? shown[0].id : null, { quiet: true, auto: true });
      cb.scrollTop = 0;
    }
    if (!initial || (q.sel && !selected)) writeState(s);
  }
  $("reading").addEventListener("click", e => {
    const btn = e.target.closest("[data-stage]");
    if (!btn || s.queue === btn.dataset.stage) return;
    s.queue = btn.dataset.stage;
    s.qn = QSTEP;
    refresh();
    $("reading").querySelector('[aria-pressed="true"]').focus({preventScroll:true});
  });

  refresh(true);

  $("csv-btn").addEventListener("click", () => downloadCsv(lastShown, title));
  $("sb-q").addEventListener("input", (e) => { s.qtext = e.target.value.trim(); refresh(); });
  $("layout-seg").addEventListener("click", (e) => {
    const b = e.target.closest("[data-layout]"); if (!b || b.dataset.layout === s.layout) return;
    s.layout = b.dataset.layout;
    $("layout-seg").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b));
    list(); writeState(s);
  });
  sbGroups.addEventListener("click", (e) => {
    const t = e.target.closest("button,a"); if (!t || t.disabled) return;
    if (t.dataset.lv) { const lv = t.dataset.lv; s.lv = s.lv.includes(lv) ? s.lv.filter((x) => x !== lv) : [...s.lv, lv]; refresh(); }
    else if (t.dataset.h) { s.h = t.dataset.h; refresh(); }
    else if (t.dataset.sub !== undefined && t.matches("[data-sub]")) { s.sub = s.sub === t.dataset.sub ? "" : t.dataset.sub; refresh(); }
    else if (t.hasAttribute("data-clear")) { Object.assign(s, { lv: [], lens: "", h: "not", pub: false, nw: false, sub: "", qtext: "" }); $("sb-q").value = ""; refresh(); }
    else if (t.tagName === "A") {
      e.preventDefault();
      const q2 = parseHash().q; delete q2.sel; delete q2.sub; delete q2.qn;
      location.hash = t.getAttribute("href") + (Object.keys(q2).length ? "?" + new URLSearchParams(q2) : "");
    }
  });
  sbGroups.addEventListener("change", (e) => { if (e.target.dataset.t) { s[e.target.dataset.t] = e.target.checked; refresh(); } });
  $("fchips").addEventListener("click", (e) => {
    const t = e.target.closest("[data-x]"); if (!t) return;
    const x = t.dataset.x;
    if (x.startsWith("lv:")) s.lv = s.lv.filter((l) => l !== x.slice(3));
    else if (x === "h") s.h = "not";
    else if (x === "lens") s.lens = "";
    else if (x === "q") { s.qtext = ""; $("sb-q").value = ""; }
    else s[x] = x === "sub" ? "" : false;
    refresh();
  });
  cb.addEventListener("click", (e) => {
    const cmp = e.target.closest("[data-cmp]");
    if (cmp) { e.stopPropagation(); onCompare(cmp.dataset.cmp); list(); if (s.sel === cmp.dataset.cmp) inspector(s.sel, true); return; }
    const sort = e.target.closest("[data-sort]");
    if (sort) {
      const k = sort.dataset.sort;
      s.dir = s.sort === k && s.dir === "asc" ? "desc" : "asc";
      s.sort = k;
      s.sel = null;
      refresh();
      cb.querySelector(`[data-sort="${k}"]`).focus({ preventScroll: true });
      return;
    }
    if (e.target.closest("[data-more-candidates]")) { pageLimit += PAGE_STEP; list(); return; }
    if (e.target.closest("[data-more]")) { s.qn += QSTEP; list(); writeState(s); return; }
    if (e.target.closest("[data-clear]")) { Object.assign(s, { lv: [], lens: "", h: "not", pub: false, nw: false, sub: "", qtext: "" }); $("sb-q").value = ""; refresh(); return; }
    if (e.target.closest("a")) return;
    const item = e.target.closest("[data-id]");
    if (item) select(item.dataset.id);
  });
  insp.addEventListener("click", (e) => {
    const cmp = e.target.closest("[data-insp-cmp]");
    if (cmp) { onCompare(cmp.dataset.inspCmp); list(); inspector(s.sel, true); return; }
    if (e.target.closest("[data-close]")) select(null);
  });
  function filters(open) {
    split.classList.toggle("sb-open", open);
    $("sb-toggle").setAttribute("aria-expanded", String(open));
    $(open ? "sb-done" : "sb-toggle").focus({ preventScroll: true });
  }
  $("sb-toggle").onclick = () => filters(true);
  $("sb-done").onclick = () => filters(false);
  split.addEventListener("click", e => { if (e.target === split) filters(false); });

  const onKey = (e) => {
    if (!document.body.contains(split)) { document.removeEventListener("keydown", onKey); return; }
    if (split.classList.contains("sb-open") && phone()) {
      if (e.key === "Escape") filters(false);
      return;
    }
    if ((e.target.closest && e.target.closest("input,textarea,select")) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "Escape" && s.sel) { select(null); return; }
    if (!["ArrowDown", "ArrowUp", "j", "k"].includes(e.key)) return;
    if (!lastShown.length) return;
    e.preventDefault();
    const i = lastShown.findIndex(r => r.id === s.sel);
    const down = e.key === "ArrowDown" || e.key === "j";
    const next = Math.max(0, Math.min(lastShown.length - 1, i < 0 ? 0 : i + (down ? 1 : -1)));
    if (next >= (s.queue === "candidate" ? pageLimit : s.qn)) {
      cb.querySelector("[data-more-candidates], [data-more]").click();
    }
    select(lastShown[next].id, { scroll: true, quiet: true });
  };
  document.addEventListener("keydown", onKey);

  split.querySelectorAll(".dv").forEach((dv) => {
    dv.addEventListener("pointerdown", (e) => {
      e.preventDefault(); dv.setPointerCapture(e.pointerId); split.classList.add("dragging");
      const which = dv.dataset.dv, x0 = e.clientX;
      const w0 = parseFloat(getComputedStyle(split).getPropertyValue(which === "sb" ? "--sb" : "--ins"));
      const move = (ev) => {
        const dx = ev.clientX - x0;
        const w = which === "sb" ? Math.max(205, Math.min(350, w0 + dx)) : Math.max(360, Math.min(720, w0 - dx));
        split.style.setProperty(which === "sb" ? "--sb" : "--ins", w + "px");
      };
      const up = () => {
        dv.removeEventListener("pointermove", move); dv.removeEventListener("lostpointercapture", up);
        split.classList.remove("dragging");
        try { localStorage.setItem("bp.finale.split", JSON.stringify({ sb: parseFloat(split.style.getPropertyValue("--sb")), ins: parseFloat(split.style.getPropertyValue("--ins")) })); } catch (err) { /* ignore */ }
      };
      dv.addEventListener("pointermove", move); dv.addEventListener("lostpointercapture", up);
    });
  });
}
