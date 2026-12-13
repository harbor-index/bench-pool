import { englishProse } from "./locale.js";
/* Definitive Clean Index Explorer for Harbor Prism Finale:
   - Tight, clutter-free left sidebar (Keyword + Domains + Priority + Harbor + Signals — NO messy Headroom radio list!)
   - Supports optional URL lens filters (?lens=open|cards) surfaced cleanly as active removable pills in the header
   - Inline visual Score Progress Bars in Rows view (Artificial Analysis style) + cursor-lit Cards view
   - One-click CSV Export of current filtered slice + Pin-to-Compare buttons + collapsible sidebar + resizable dividers */
import { D, candidatesIn, queueIn } from "./data.js";
import { renderBench } from "./bench.js";
import {
  esc, num, plural, date, areaIcon, LEVELS, LEVEL, levelChip, HARBOR_FILTER, harborGroup, harborChip,
  matchesName, attention, attScore, modeWord, setQuery, parseHash, shortDate, AREA_SHORT, bindSheen,
} from "./util.js";

const LENSES = {
  open: ["Wide headroom (<20%)", (c) => c.scorePct != null && c.scorePct < 20],
  cards: ["On frontier model cards", (c) => (c.att.cards || 0) > 0],
};

const SORTS = {
  level: (a, b) => D.rank.get(a.id) - D.rank.get(b.id),
  name: (a, b) => String(a.name).localeCompare(String(b.name)),
  score: (a, b) => (a.scorePct ?? 999) - (b.scorePct ?? 999) || D.rank.get(a.id) - D.rank.get(b.id),
  att: (a, b) => attScore(b.att) - attScore(a.att),
  harbor: (a, b) => ["not", "going", "in"].indexOf(a.hgroup) - ["not", "going", "in"].indexOf(b.hgroup) || D.rank.get(a.id) - D.rank.get(b.id),
  published: (a, b) => String(b.published || "").localeCompare(String(a.published || "")),
};
const COLS = [
  ["level", "Level", ""], ["name", "Benchmark", ""], ["score", "Best score", "c-sc"], ["att", "Attention", "c-att r"],
  ["harbor", "Harbor", "c-hb"], ["published", "Published", "c-dt r"],
];
const QSTEP = 40;
const CARD_STEP = 120;
const wide = () => matchMedia("(min-width: 1101px)").matches;
const phone = () => matchMedia("(max-width: 760px)").matches;

function readState(q) {
  return {
    sel: q.sel || null,
    layout: q.layout === "cards" ? "cards" : "rows",
    qtext: q.q || "",
    lens: LENSES[q.lens] ? q.lens : "",
    lv: q.lv ? q.lv.split(",").filter((x) => LEVELS.includes(x)) : [],
    h: HARBOR_FILTER.some(([k]) => k === q.h) ? q.h : "not",
    pub: q.pub === "1", nw: q.nw === "1", sub: q.sub || "",
    sort: SORTS[q.sort] ? q.sort : "level", dir: q.dir === "desc" ? "desc" : "asc",
    queue: q.queue === "1", qn: Math.max(QSTEP, +q.qn || QSTEP),
  };
}
function writeState(s) {
  setQuery({
    sel: s.sel, layout: s.layout === "cards" ? "cards" : "", q: s.qtext, lens: s.lens,
    lv: s.lv.join(","), h: s.h === "not" ? "" : s.h,
    pub: s.pub ? "1" : "", nw: s.nw ? "1" : "", sub: s.sub,
    sort: s.sort === "level" ? "" : s.sort, dir: s.dir === "desc" ? "desc" : "",
    queue: s.queue ? "1" : "", qn: s.qn > QSTEP ? s.qn : "",
  });
}

function passes(c, s, skip = "") {
  if (skip !== "lv" && s.lv.length && !s.lv.includes(c.level)) return false;
  if (skip !== "lens" && s.lens && !LENSES[s.lens][1](c)) return false;
  if (skip !== "h" && s.h !== "all" && c.hgroup !== s.h) return false;
  if (skip !== "pub" && s.pub && !c.tasksPublic) return false;
  if (skip !== "nw" && s.nw && !c.new) return false;
  if (skip !== "sub" && s.sub && c.sub !== s.sub) return false;
  if (skip !== "q" && s.qtext && !matchesName(c.name, s.qtext)) {
    const f = s.qtext.toLowerCase();
    if (!`${c.highlight || ""} ${c.problem || ""} ${englishProse.get(c)?.highlight || ""} ${englishProse.get(c)?.problem || ""}`.toLowerCase().includes(f)) return false;
  }
  return true;
}
const filtersOn = (s) => s.lv.length || s.lens || s.h !== "not" || s.pub || s.nw || s.sub || s.qtext;

function scorePill(c) {
  if (c.scorePct == null) return `<span class="sc-na">${c.saturation === "Hard to Define" ? "Not comparable" : "No score"}</span>`;
  const p = c.scorePct;
  const tone = p > 80 ? "hot" : p > 50 ? "amber" : p > 20 ? "sky" : "mint";
  return `<span class="sc-inline ${tone}" title="Best known score: ${Math.round(p)}% (${Math.round(100 - p)}% headroom)">
    <span class="sc-bar"><i style="width:${p.toFixed(1)}%"></i></span>
    <b>${Math.round(p)}%</b>
  </span>`;
}

function downloadCsv(list, title) {
  const escCsv = (v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`;
  const head = ["id", "name", "area", "level", "best_score_pct", "saturation", "harbor", "model_cards", "stars", "citations", "published", "highlight"];
  const lines = [head.join(",")];
  for (const c of list) {
    lines.push([
      c.id, c.name, D.areaName.get(c.area == null ? "none" : String(c.area)) || "", c.level,
      c.scorePct ?? "", c.saturation || "", c.harbor || "none",
      c.att.cards, c.att.stars, c.att.cites, c.published || "", c.highlight || "",
    ].map(escCsv).join(","));
  }
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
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
          <button type="button" class="tbtn sb-toggle" id="sb-toggle" aria-controls="sb">Filters</button>
          <h1>${key === "all" ? areaIcon("all", 20) : areaIcon(area.area, 20)}<span>${esc(title)}</span></h1>
          <div class="ch-tools">
            <button type="button" class="csv-btn" id="csv-btn" title="Export current filtered list as CSV">Export CSV</button>
            <div class="seg sm" id="layout-seg">
              <button type="button" data-layout="rows" aria-pressed="${s.layout === "rows"}">Rows</button>
              <button type="button" data-layout="cards" aria-pressed="${s.layout === "cards"}">Cards</button>
            </div>
          </div>
        </div>
        <p class="ch-s" id="ch-s"></p>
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
  let cardLimit = CARD_STEP;

  function sidebar() {
    const areaRow = (k, full, ico, subs) => {
      const name = AREA_SHORT[k] || full;
      const n = candidatesIn(k).filter((c) => passes(c, s, "sub")).length;
      const on = k === key;
      return `<a class="sr${on ? " on" : ""}${!n && !on ? " zero" : ""}" href="#/area/${k}" title="${esc(full)}">${ico}<span class="sr-l">${esc(name)}</span><span class="sr-n">${n || "0"}</span></a>
        ${on && subs && subs.length ? `<div class="subs">${subs.map((sub) => {
          const m = all.filter((c) => c.sub === sub && passes(c, s, "sub")).length;
          return `<button type="button" class="sr${s.sub === sub ? " on" : ""}" data-sub="${esc(sub)}"><span class="sr-l">${esc(sub)}</span><span class="sr-n">${m || ""}</span></button>`;
        }).join("")}</div>` : ""}`;
    };
    const lvCounts = Object.fromEntries(LEVELS.map((lv) => [lv, all.filter((c) => c.level === lv && passes(c, s, "lv")).length]));
    sbGroups.innerHTML = `<nav class="sg" aria-label="Domains"><div class="sg-h">Domains</div>
        ${areaRow("all", "All domains", areaIcon("all", 16))}
        ${D.areas.filter((a) => a.area != null).map((a) => areaRow(String(a.area), a.name, areaIcon(a.area, 16), a.subs)).join("")}
        ${D.areaOf.has("none") ? areaRow("none", "No area yet", areaIcon(null, 16)) : ""}
      </nav>
      <div class="sg"><div class="sg-h">Priority level</div>
        <div class="lvpick">${LEVELS.map((lv) => `<button type="button" class="lvb ${lv}" data-lv="${lv}" aria-pressed="${s.lv.includes(lv)}" ${!lvCounts[lv] && !s.lv.includes(lv) ? "disabled" : ""}><i></i>${LEVEL[lv][0]}<b>${lvCounts[lv]}</b></button>`).join("")}</div>
      </div>
      <div class="sg"><div class="sg-h">Harbor status</div>
        <div class="radio">${HARBOR_FILTER.map(([k, label]) => `<button type="button" data-h="${k}" aria-pressed="${s.h === k}">${label}<b>${all.filter((c) => (k === "all" || c.hgroup === k) && passes(c, s, "h")).length}</b></button>`).join("")}</div>
      </div>
      <div class="sg"><div class="sg-h">Signals</div>
        <label class="tog"><input type="checkbox" data-t="pub" ${s.pub ? "checked" : ""}><span>Tasks public</span><b>${all.filter((c) => c.tasksPublic && passes(c, s, "pub")).length}</b></label>
        <label class="tog" title="Published up to 30 days ago, using first seen if undated"><input type="checkbox" data-t="nw" ${s.nw ? "checked" : ""}><span>Age ≤ 30 days</span><b>${all.filter((c) => c.new && passes(c, s, "nw")).length}</b></label>
      </div>
      ${filtersOn(s) ? `<button type="button" class="clear" data-clear>Reset filters</button>` : ""}`;
  }

  function list() {
    const shown = all.filter((c) => passes(c, s));
    const cmp = SORTS[s.sort];
    shown.sort((a, b) => (s.dir === "desc" ? -1 : 1) * cmp(a, b));
    lastShown = shown;
    const hidden = all.length - shown.length;
    const qList = queue.filter((b) => (s.h === "all" || harborGroup(b.harbor) === s.h) && (!s.qtext || matchesName(b.name, s.qtext)));
    const waiting = qList.length;

    $("ch-s").innerHTML = `<b>${plural(shown.length, "candidate")}</b> ${s.h === "not" ? "not in Harbor yet" : s.h === "going" ? "in progress" : s.h === "in" ? "already in Harbor" : ""}${hidden ? `<span class="muted"> · ${num(hidden)} filtered out</span>` : ""}<span class="muted"> · ${num(waiting)} awaiting review</span>`;

    const chips = [];
    if (s.qtext) chips.push(["q", `“${s.qtext}”`]);
    if (s.lens) chips.push(["lens", LENSES[s.lens][0]]);
    s.lv.forEach((lv) => chips.push([`lv:${lv}`, LEVEL[lv][0]]));
    if (s.h !== "not") chips.push(["h", HARBOR_FILTER.find(([k]) => k === s.h)[1]]);
    if (s.pub) chips.push(["pub", "Tasks public"]);
    if (s.nw) chips.push(["nw", "Age ≤ 30 days"]);
    if (s.sub) chips.push(["sub", s.sub]);
    $("fchips").innerHTML = chips.map(([k, l]) => `<button type="button" class="fchip" data-x="${esc(k)}">${esc(l)}<span>×</span></button>`).join("");

    let bodyHtml = "";
    if (!shown.length) {
      bodyHtml = `<div class="none-here"><p>No candidates match these filters.</p><button type="button" class="tbtn" data-clear>Reset filters</button></div>`;
    } else if (s.layout === "cards") {
      if (s.sel) {
        const position = shown.findIndex(c => c.id === s.sel) + 1;
        cardLimit = Math.max(cardLimit, Math.ceil(position / CARD_STEP) * CARD_STEP);
      }
      bodyHtml = `<div class="idx-cards">${shown.slice(0, cardLimit).map((c) => {
        const cmpOn = isCompared(c.id);
        return `<article class="icard sheen${c.id === s.sel ? " sel" : ""}" data-id="${c.id}">
          <div class="ic-top">${levelChip(c.level, "sm")}${c.new ? `<span class="newtag">new</span>` : ""}${harborChip(c.harbor, "sm")}
            <button type="button" class="cmp-btn${cmpOn ? " on" : ""}" data-cmp="${c.id}">${cmpOn ? "✓ Pinned" : "+ Compare"}</button></div>
          <h3 class="ic-nm">${esc(c.name)}</h3>
          <p class="ic-hl">${esc(c.highlight || c.problem || "")}</p>
          <div class="ic-scrow">${scorePill(c)}<span class="ic-dt">${c.published ? shortDate(c.published) : ""}</span></div>
          <div class="ic-foot">${attention(c.att)}<span class="ic-area">${areaIcon(c.area, 12)}${esc(AREA_SHORT[c.area] || "")}</span></div>
        </article>`;
      }).join("")}</div>`;
      if (shown.length > cardLimit) bodyHtml += `<button type="button" class="more" data-more-cards>Show ${Math.min(CARD_STEP, shown.length - cardLimit)} more</button>`;
    } else {
      const th = COLS.map(([k, label, cls]) => `<th class="${cls}"><button type="button" data-sort="${k}" class="${s.sort === k ? "on" : ""}">${label}${s.sort === k ? `<span>${s.dir === "asc" ? "↑" : "↓"}</span>` : ""}</button></th>`).join("") + `<th class="c-cmp" title="Compare"></th>`;
      const rows = shown.map((c) => {
        const cmpOn = isCompared(c.id);
        return `<tr data-id="${c.id}" class="${c.id === s.sel ? "sel" : ""}" tabindex="-1">
          <td class="c-lv">${levelChip(c.level)}</td>
          <td class="c-nm"><div class="nm"><span class="nm-t">${esc(c.name)}</span>${c.new ? `<span class="newtag">new</span>` : ""}</div><div class="hl">${esc(c.highlight || "")}</div></td>
          <td class="c-sc">${scorePill(c)}</td>
          <td class="c-att r">${attention(c.att)}</td>
          <td class="c-hb">${harborChip(c.harbor)}</td>
          <td class="c-dt r" title="${esc(date(c.published))}">${c.published ? shortDate(c.published) : ""}</td>
          <td class="c-cmp"><button type="button" class="cmp-btn sm${cmpOn ? " on" : ""}" data-cmp="${c.id}" title="${cmpOn ? "Remove from compare" : "Pin to compare"}">${cmpOn ? "✓" : "+"}</button></td></tr>`;
      }).join("");
      bodyHtml = `<table class="tbl cands"><thead><tr>${th}</tr></thead><tbody>${rows}</tbody></table>`;
    }

    const qRows = qList.slice(0, s.qn).map((b) => `<tr data-id="${b.id}" class="q ${b.id === s.sel ? "sel" : ""}" tabindex="-1">
      <td class="c-nm"><div class="nm"><span class="nm-t">${esc(b.name)}</span></div></td>
      <td class="c-md">${modeWord(b.mode)}</td>
      <td class="c-att r">${attention(b.att)}</td>
      <td class="c-hb">${harborChip(b.harbor)}</td>
      <td class="c-dt r">${b.published ? shortDate(b.published) : ""}</td></tr>`).join("");

    cb.innerHTML = `${bodyHtml}
      <section class="queue${s.queue ? " open" : ""}">
        <button type="button" class="q-h" data-queue aria-expanded="${s.queue}">
          <span class="chev">›</span>
          <span class="q-t">Awaiting review <b>${num(waiting)}</b></span>
          <span class="q-s">Ordered by attention</span>
        </button>
        ${s.queue ? `<table class="tbl qtbl"><thead><tr><th>Benchmark</th><th class="c-md">Mode</th><th class="c-att r">Attention</th><th class="c-hb">Harbor</th><th class="c-dt r">Published</th></tr></thead><tbody>${qRows}</tbody></table>
          ${qList.length > s.qn ? `<button type="button" class="more" data-more>Show ${Math.min(QSTEP, qList.length - s.qn)} more</button>` : ""}` : ""}
      </section>`;
    bindSheen(cb);
    return shown;
  }

  function inspector(id, quiet) {
    if (!id) {
      insp.innerHTML = `<div class="insp-empty">${areaIcon(key === "all" ? "all" : area.area, 28)}<p>Select any benchmark to inspect its headroom gauge, quotes and links.</p><p class="muted">↑ ↓ or j / k glide through rows.</p></div>`;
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
    cardLimit = CARD_STEP;
    sidebar();
    const shown = list();
    const selected = cb.querySelector(".sel");
    if (selected) {
      if (initial) inspector(s.sel, true);
      if (initial && history.state?.indexScroll != null) cb.scrollTop = history.state.indexScroll;
      else selected.scrollIntoView({ block: "nearest" });
    } else if (initial && s.queue) {
      select(null, { auto: true });
      cb.querySelector(".queue").scrollIntoView({ block: "start" });
    } else {
      select(wide() && shown.length ? shown[0].id : null, { quiet: true, auto: true });
      cb.scrollTop = 0;
    }
    if (!initial || (q.sel && !selected)) writeState(s);
  }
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
    if (sort) { const k = sort.dataset.sort; if (s.sort === k) s.dir = s.dir === "asc" ? "desc" : "asc"; else { s.sort = k; s.dir = "asc"; } list(); writeState(s); return; }
    if (e.target.closest("[data-queue]")) {
      if (cb.querySelector(".q.sel")) select(null, { auto: true });
      s.queue = !s.queue; list(); writeState(s); return;
    }
    if (e.target.closest("[data-more-cards]")) { cardLimit += CARD_STEP; list(); return; }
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
  $("sb-toggle").addEventListener("click", () => split.classList.toggle("sb-open"));

  const onKey = (e) => {
    if (!document.body.contains(split)) { document.removeEventListener("keydown", onKey); return; }
    if ((e.target.closest && e.target.closest("input,textarea,select")) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "Escape" && s.sel) { select(null); return; }
    if (!["ArrowDown", "ArrowUp", "j", "k"].includes(e.key)) return;
    const rows = [...cb.querySelectorAll("[data-id]")];
    if (!rows.length) return;
    e.preventDefault();
    const i = rows.findIndex((r) => r.dataset.id === s.sel);
    const down = e.key === "ArrowDown" || e.key === "j";
    const next = rows[Math.max(0, Math.min(rows.length - 1, i < 0 ? 0 : i + (down ? 1 : -1)))];
    select(next.dataset.id, { scroll: true, quiet: true });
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
        dv.removeEventListener("pointermove", move); dv.removeEventListener("pointerup", up);
        split.classList.remove("dragging");
        try { localStorage.setItem("bp.finale.split", JSON.stringify({ sb: parseFloat(split.style.getPropertyValue("--sb")), ins: parseFloat(split.style.getPropertyValue("--ins")) })); } catch (err) { /* ignore */ }
      };
      dv.addEventListener("pointermove", move); dv.addEventListener("pointerup", up);
    });
  });
}
