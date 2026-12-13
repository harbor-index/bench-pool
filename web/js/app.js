import { reviews } from "./reviews.js";
import { chinese, localizePage, translateTree } from "./locale.js";
/* Harbor Prism Finale — App Router, Inline Search Dropdown (no popup modal!),
   Liquid-Glass Scroll Effect, Per-Page Aurora Mood Morphing, Side-by-Side Compare Tray,
   and Slide-Over Dossier Drawer. */
import { D, applyReviews, load } from "./data.js";
import { bindReviews } from "./review-controls.js";
import { renderFinaleHome } from "./home.js";
import { renderFinaleIndex } from "./index-view.js";
import { renderBench } from "./bench.js";
import { renderAdapters } from "./adapters.js";
import { renderNew } from "./fresh.js";
import { renderAbout } from "./about.js";
import {
  esc, num, taskCount, short, date, parseHash, setQuery, areaIcon, AREA_SHORT, levelChip, harborChip,
  TASKS, ORACLE, TRAJ, VERIFIER, STATE, reduced, plural, modeWord, normalizeName,
} from "./util.js";

const app = document.getElementById("app");
const drawerWrap = document.getElementById("drawer-wrap");
const drawerBody = document.getElementById("drawer-body");
const drawerOpen = document.getElementById("drawer-open");
const drawerCmp = document.getElementById("drawer-cmp");
const cmpTray = document.getElementById("cmp-tray");
const cmpItems = document.getElementById("cmp-items");
const cmpModalWrap = document.getElementById("cmp-modal-wrap");
const cmpBody = document.getElementById("cmp-body");
let first = true;
let drawerId = null;

/* ------------------------------------------------------------------ Liquid Glass scroll state */
const navBar = document.getElementById("bar");
window.addEventListener("scroll", () => {
  navBar.classList.toggle("scrolled", window.scrollY > 14);
}, { passive: true });

/* ------------------------------------------------------------------ Compare Tray */
let pinned = [];
const isCompared = (id) => pinned.includes(id);
function toggleCompare(id) {
  if (!D.cand.has(id)) return;
  if (pinned.includes(id)) pinned = pinned.filter((x) => x !== id);
  else {
    if (pinned.length >= 3) pinned.shift();
    pinned.push(id);
  }
  drawTray();
  syncDrawerCmp();
}
function syncDrawerCmp() {
  if (!drawerId) return;
  drawerCmp.hidden = !D.cand.has(drawerId);
  document.getElementById("drawer-compare-note").hidden = !drawerCmp.hidden;
  const on = isCompared(drawerId);
  drawerCmp.classList.toggle("on", on);
  drawerCmp.textContent = on ? "✓ Pinned" : "+ Compare";
}
function drawTray() {
  if (!pinned.length) { cmpTray.hidden = true; return; }
  cmpTray.hidden = false;
  cmpItems.innerHTML = `<span class="cmp-lbl">Compare (${pinned.length}/3)</span>` + pinned.map((id) => {
    const c = D.cand.get(id) || D.byId.get(id);
    return `<span class="cmp-pill">${esc(c ? c.name : id)}<button type="button" data-rm="${id}" aria-label="Remove">×</button></span>`;
  }).join("");
}
function openCompareModal() {
  const cols = pinned.map((id) => D.cand.get(id)).filter(Boolean);
  if (!cols.length) return;
  const scored = cols.filter((c) => c.scorePct != null);
  const lowestScore = scored.length > 1 ? Math.min(...scored.map((c) => c.scorePct)) : null;
  const maxCards = cols.length > 1 ? Math.max(...cols.map((c) => c.att.cards || 0)) : 0;

  const rows = [
    ["Priority", (c) => levelChip(c.level, "sm")],
    ["Domain", (c) => `<span class="cmp-area">${areaIcon(c.area, 13)}${esc(AREA_SHORT[c.area] || "—")}</span>`],
    ["Best score", (c) => {
      if (c.scorePct == null) return `<span class="muted">${c.saturation === "Hard to Define" ? "Not comparable" : "No score yet"}</span>`;
      const best = lowestScore != null && c.scorePct === lowestScore;
      return `<span class="${best ? "cmp-win" : ""}"><b>${Math.round(c.scorePct)}%</b> (${Math.round(100 - c.scorePct)}% room)${best ? " ★ widest" : ""}</span>`;
    }],
    ["Harbor status", (c) => harborChip(c.harbor, "sm", true)],
    ["Model cards", (c) => {
      const n = c.att.cards || 0;
      const win = maxCards > 0 && n === maxCards;
      return n ? `<span class="${win ? "cmp-win" : ""}"><b>${n}</b> frontier ${n === 1 ? "card" : "cards"}</span>` : `<span class="muted">0</span>`;
    }],
    ["Stars / Cites", (c) => `${c.att.stars ? `★ ${short(c.att.stars)}` : "—"} · ${c.att.cites ? `❝ ${short(c.att.cites)}` : "—"}`],
    ["Tasks", (c) => {
      const t = (c.release || {}).tasks;
      return `<span class="${t === "public" ? "cmp-win" : ""}">${(TASKS[t] || TASKS.not_stated)[0]}${taskCount(c) ? ` · ${taskCount(c)}` : ""}</span>`;
    }],
    ["Verifier", (c) => ((c.release || {}).verifier || []).map((v) => VERIFIER[v] || v).join(", ") || "Not stated"],
    ["Oracle / Traj.", (c) => `${(ORACLE[(c.release || {}).oracle] || ORACLE.not_stated)[0]} / ${(TRAJ[(c.release || {}).trajectories] || TRAJ.not_stated)[0]}`],
    ["Published", (c) => c.published ? date(c.published) : "—"],
    ["Highlight", (c) => esc(c.highlight || c.problem || "—")],
  ];
  cmpBody.innerHTML = `<table class="cmp-tbl">
    <thead><tr><th>Metric</th>${cols.map((c) => `<th><button type="button" class="cmp-head-btn" data-inspect="${c.id}">${esc(c.name)} ↗</button></th>`).join("")}</tr></thead>
    <tbody>${rows.map(([lbl, fn]) => `<tr><td class="cmp-k">${lbl}</td>${cols.map((c) => `<td>${fn(c)}</td>`).join("")}</tr>`).join("")}</tbody>
  </table>`;
  showPanel(cmpModalWrap);
}
function showPanel(panel) {
  if (panel.open) return;
  panel.showModal();
  requestAnimationFrame(() => panel.classList.add("open"));
}
for (const panel of [cmpModalWrap, drawerWrap]) {
  panel.addEventListener("close", () => panel.classList.remove("open"));
  panel.addEventListener("keydown", e => e.stopPropagation());
}
cmpTray.addEventListener("click", (e) => {
  const rm = e.target.closest("[data-rm]");
  if (rm) { toggleCompare(rm.dataset.rm); route(); return; }
  if (e.target.id === "cmp-clear") { pinned = []; drawTray(); syncDrawerCmp(); route(); return; }
  if (e.target.id === "cmp-go") openCompareModal();
});
cmpModalWrap.addEventListener("click", (e) => {
  if (e.target.closest("[data-cmp-close]")) cmpModalWrap.close();
  const ins = e.target.closest("[data-inspect]");
  if (ins) { cmpModalWrap.close(); openDrawer(ins.dataset.inspect); }
});

/* ------------------------------------------------------------------ Drawer & Tab Pill */
function openDrawer(id) {
  if (!id) return;
  drawerId = id;
  drawerOpen.setAttribute("href", `#/b/${id}`);
  syncDrawerCmp();
  renderBench(drawerBody, id, false);
  drawerBody.scrollTop = 0;
  showPanel(drawerWrap);
}
drawerCmp.addEventListener("click", () => { if (drawerId) toggleCompare(drawerId); });
drawerWrap.addEventListener("click", (e) => {
  if (e.target.closest("[data-drawer-close]") || e.target.closest('a[href^="#/"]')) drawerWrap.close();
});

function moveTabPill(tab) {
  const nav = document.getElementById("tabs"), pill = document.getElementById("tab-pill");
  const active = nav.querySelector(`[data-tab="${tab}"]`);
  nav.querySelectorAll("[data-tab]").forEach((a) => a.classList.toggle("on", a === active));
  if (!active || !pill) return;
  const nr = nav.getBoundingClientRect(), ar = active.getBoundingClientRect();
  pill.style.width = `${ar.width}px`;
  pill.style.transform = `translateX(${ar.left - nr.left - 3}px)`;
  pill.style.opacity = "1";
}
window.addEventListener("resize", () => { const on = document.querySelector("#tabs a.on"); if (on) moveTabPill(on.dataset.tab); });

/* ------------------------------------------------------------------ Inline Instant Search Dropdown */
let SEARCH = null;
function searchPool(text, limit = 9) {
  if (!SEARCH) SEARCH = D.index.map(b => {
    const n = normalizeName(b.name);
    return { b, n, c: n.replaceAll(" ", "") };
  });
  const q = normalizeName(text), qc = q.replaceAll(" ", "");
  if (!q) return { total: 0, hits: [] };
  const out = [];
  for (const x of SEARCH) {
    let s = 0;
    if (x.n === q || x.c === qc) s = 100;
    else if (x.c.startsWith(qc)) s = 80;
    else if ((" " + x.n).includes(" " + q)) s = 60;
    else if (x.c.includes(qc)) s = 40;
    if (!s) continue;
    s += x.b.state === "candidate" ? 8 : x.b.state === "child" ? -4 : 0;
    s += Math.min(6, Math.log10(1 + (x.b.att.cards * 100 + x.b.att.stars + x.b.att.cites)));
    out.push([s - x.n.length / 100, x.b]);
  }
  out.sort((a, b) => b[0] - a[0]);
  return { total: out.length, hits: out.slice(0, limit).map((x) => x[1]) };
}
function stateBadge(b) {
  if (b.state === "candidate") return levelChip(b.level, "sm");
  if (b.state === "child") { const p = D.byId.get(b.parent); return `<span class="state child sm">Part of ${esc(p ? p.name : "")}</span>`; }
  return `<span class="state quiet sm">${esc(STATE[b.state] || b.state)}</span>`;
}
function setupInlineSearch() {
  const input = document.getElementById("q");
  const hits = document.getElementById("hits");
  const narrow = matchMedia("(max-width: 520px)");
  const placeholder = input.placeholder;
  const fitSearch = () => { input.placeholder = narrow.matches ? (chinese ? "搜索…" : "Search…") : placeholder; };
  fitSearch();
  narrow.addEventListener("change", fitSearch);
  let cur = 0;
  const close = () => { hits.hidden = true; };
  const draw = () => {
    const val = input.value.trim();
    if (!val) { close(); return; }
    const r = searchPool(val, 8);
    cur = 0;
    hits.innerHTML = r.total
      ? r.hits.map((b, i) => `<button type="button" class="hit${i === 0 ? " on" : ""}" role="option" data-inspect="${b.id}">
          <span class="hit-n">${esc(b.name)}</span>${stateBadge(b)}
          <span class="hit-a">${areaIcon(b.area, 13)}${esc(D.areaName.get(b.area == null ? "none" : String(b.area)) || "No area yet")}</span>
        </button>`).join("") + (r.total > r.hits.length ? `<a class="hit all" href="#/search?q=${encodeURIComponent(val)}">All ${num(r.total)} results →</a>` : "")
      : `<p class="hit none">Nothing named “${esc(val)}” in the ${num(D.index.length)} pool records.</p>`;
    hits.hidden = false;
  };
  input.addEventListener("input", draw);
  input.addEventListener("click", () => { if (input.value.trim()) draw(); });
  input.addEventListener("keydown", (e) => {
    const items = [...hits.querySelectorAll(".hit[data-inspect], a.hit")];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); if (!items.length) return;
      cur = (cur + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((el, i) => el.classList.toggle("on", i === cur));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (items[cur]) items[cur].click();
      else if (input.value.trim()) { location.hash = `#/search?q=${encodeURIComponent(input.value.trim())}`; close(); input.blur(); }
    } else if (e.key === "Escape") { close(); input.blur(); }
  });
  hits.addEventListener("click", (e) => {
    const ins = e.target.closest("[data-inspect]");
    if (ins) { close(); input.focus(); openDrawer(ins.dataset.inspect); return; }
    if (e.target.closest("a.hit")) { close(); input.blur(); }
  });
  document.addEventListener("click", (e) => { if (!e.target.closest("#find")) close(); });
  document.addEventListener("keydown", (e) => {
    if ((e.key === "/" || ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k")) && !(e.target.closest && e.target.closest("input,textarea,select"))) {
      e.preventDefault(); input.focus(); input.select();
    }
  });
}

function renderSearchPage(q) {
  const text = q.q || "";
  const r = text ? searchPool(text, D.index.length) : { total: 0, hits: [] };
  app.innerHTML = `<div class="page">
    <header class="hero sm">
      <h1><span class="h-a">${text ? `${plural(r.total, "benchmark")} matching “${esc(text)}”.` : "Search bench-pool."}</span>
      <span class="h-b">Covers all ${num(D.index.length)} benchmarks, versions and subsets including those not read yet.</span></h1>
    </header>
    <div class="panel results">${r.hits.length ? `<table class="tbl res"><thead><tr><th>Benchmark</th><th>State</th><th class="c-md">Area</th><th class="c-hb">Harbor</th><th class="c-md">Mode</th></tr></thead><tbody>${r.hits.map((b) => `<tr data-inspect="${b.id}">
      <td class="c-nm"><span class="nm-t">${esc(b.name)}</span></td><td>${stateBadge(b)}</td>
      <td class="c-md"><span class="hit-a">${areaIcon(b.area, 13)}${esc(D.areaName.get(b.area == null ? "none" : String(b.area)) || "No area yet")}</span></td>
      <td class="c-hb">${harborChip(b.harbor)}</td><td class="c-md muted">${modeWord(b.mode)}</td></tr>`).join("")}</tbody></table>`
      : `<div class="none-here"><p>No benchmarks matched “${esc(text)}”.</p></div>`}</div>
  </div>`;
  app.querySelector(".results").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-inspect]");
    if (tr) openDrawer(tr.dataset.inspect);
  });
}

function renderPage(id) {
  const b = D.byId.get(id);
  const ak = b ? (b.area == null ? "none" : String(b.area)) : "all";
  const back = history.state?.indexHash;
  app.innerHTML = `<div class="page bpage">
    <a class="back" href="${esc(back || `#/area/${ak}`)}">← Back to Index</a>
    <article class="panel bp-in" id="bp"></article></div>`;
  if (back) app.querySelector(".back").addEventListener("click", e => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    history.back();
  });
  renderBench(app.querySelector("#bp"), id, true);
}

/* ------------------------------------------------------------------ Router + Per-Page Aurora Mood */
function route({ refresh = false } = {}) {
  const { parts, q } = parseHash();
  const [p0, p1] = parts;
  const tab = !p0 ? "home" : (p0 === "area" || p0 === "b") ? "index" : p0;
  // Smoothly morph background aurora mood per page!
  document.body.dataset.page = tab;

  const draw = () => {
    if (!p0) renderFinaleHome(app, openDrawer, toggleCompare, isCompared);
    else if (p0 === "area") renderFinaleIndex(app, p1 || "all", q, { onCompare: toggleCompare, isCompared });
    else if (p0 === "b" && p1) renderPage(p1);
    else if (p0 === "adapters") renderAdapters(app, q, openDrawer);
    else if (p0 === "new") renderNew(app, q, openDrawer);
    else if (p0 === "about") renderAbout(app, q);
    else if (p0 === "search") renderSearchPage(q);
    else renderFinaleHome(app, openDrawer, toggleCompare, isCompared);
    if (!first && !refresh) window.scrollTo(0, 0);
    requestAnimationFrame(() => moveTabPill(tab));
  };
  if (!first && !refresh && document.startViewTransition && !reduced()) {
    const transition = document.startViewTransition(draw);
    // A resize or another navigation can skip the animation while draw still completes.
    transition.ready.catch(error => {
      if (!["AbortError", "InvalidStateError"].includes(error.name)) console.error(error);
    });
  } else draw();
  first = false;
}

document.getElementById("theme").addEventListener("click", () => {
  const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("bp.finale.theme", JSON.stringify(t)); } catch (e) { /* ignore */ }
});

async function boot() {
  const language = document.getElementById("language");
  const alternate = new URL(location.href);
  alternate.searchParams.set("lang", chinese ? "en" : "zh");
  const syncLanguageLink = () => { alternate.hash = location.hash; language.href = alternate.href; };
  syncLanguageLink();
  window.addEventListener("hashchange", syncLanguageLink);
  language.addEventListener("click", syncLanguageLink);
  if (chinese) {
    language.textContent = "English";
    language.lang = "en";
    document.documentElement.lang = "zh-CN";
    const labels = { home: "总览", index: "索引", adapters: "适配进度", new: "新增", about: "关于" };
    for (const tab of document.querySelectorAll("[data-tab]")) tab.textContent = labels[tab.dataset.tab];
    document.getElementById("q").placeholder = "查找 benchmark…";
    document.getElementById("q").setAttribute("aria-label", "按名称查找 benchmark");
  }
  const historyReady = reviews.load();
  try {
    await load(() => {
      document.getElementById("pool").innerHTML = `<i class="live-dot"></i><b>${num(D.meta.funnel.included)}</b> ${chinese ? "个候选 benchmark" : "candidates"}`;
      if (parseHash().parts[0] === "about") {
        route();
        if (chinese) translateTree(app);
      }
    });
  } catch (e) {
    app.innerHTML = `<div class="page"><div class="empty"><p>Data could not be loaded.</p></div></div>`;
    return;
  }
  localizePage(D.index);
  setupInlineSearch();
  window.addEventListener("hashchange", route);
  const waiting = reviews.history === undefined;
  const changed = !waiting && applyReviews(reviews.history);
  if (first || changed || parseHash().parts[0] !== "about") route();
  function refreshReviews() {
    const selected = app.querySelector("#insp .insp-in")?.dataset.id;
    if (selected) setQuery({ ...parseHash().q, sel: selected });
    route({ refresh: true });
    if (drawerWrap.open) renderBench(drawerBody, drawerId, false);
    if (cmpModalWrap.open) openCompareModal();
  }
  await historyReady;
  if (waiting && applyReviews(reviews.history)) refreshReviews();
  bindReviews(() => {
    applyReviews(reviews.history);
    refreshReviews();
  });
}
boot();
