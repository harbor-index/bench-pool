/* Adapter List, GitHub activity and candidates for adaptation. */
import { D, evaluation, matchesDomain, suggestions } from "./data.js";
import { bindFlowKeys, flowChart } from "./flow.js";
import {
  esc, num, plural, date, safeUrl, areaIcon, areaKey, subKey, AREA_SHORT, scoreText, levelChip, priorityReasons, STAGES, SIDE, statusWord, statusCls, prChip, setQuery, countUp, bindSheen, matchesName,
} from "./util.js";

const STAGE_KEYS = {
  taken: "To be taken", working: "Working", review: "Under Review", merged: "Merged",
  notadapt: "Not adaptable right now", fmt: "Already harbor format, analysis only", hub: "Add to hub", blank: "", closed: "Closed",
};
const KEY_OF = Object.fromEntries(Object.entries(STAGE_KEYS).map(([k, v]) => [v, k]));
const PRIO = ["Critical / ASAP", "High", "Medium", "Low", ""];
const PRIO_WORD = { "Critical / ASAP": "Critical", High: "High", Medium: "Medium", Low: "Low", "": "" };
const VIEWS = ["list", "suggest", "format"];
const BY = {
  authors: ["Released by the authors", "The benchmark's own team publishes it in Harbor format."],
  third_party: ["Packaged by a third party", "Someone other than the authors or the Harbor team published a Harbor version."],
  unknown: ["Publisher unverified", "Listed on Harbor Hub or in the registry. Check the source for the publisher."],
};
const areaOf = (x) => `<span class="area" title="${esc(subKey(x))}">${areaIcon(x.area, 13)}${esc(AREA_SHORT[x.area] || "No area yet")}</span>`;

function prRef(url, compact = false) {
  const label = url.replace("https://github.com/", "").replace("/pull/", "#");
  return compact ? label.replace("harbor-framework/harbor#", "harbor#")
    .replace("harbor-framework/adapters#", "adapters#").replace("harbor-index/adapters#", "index#") : label;
}

export function pullRequests(prs, compact = false) {
  const [main, ...more] = prs;
  const entry = (pr) => {
    const label = prRef(pr.url);
    const ref = compact ? prRef(pr.url, true) : label;
    const stage = pr.migrated ? "Moved"
      : pr.state === "open" && (pr.draft || pr.wip) ? "WIP" : "";
    const pending = pr.unverified ? "Folder match only, unverified" : "";
    const state = pr.migrated ? "" : pr.state;
    return `<span class="pr-entry">${prChip(state, pr.url)}
      <a href="${esc(safeUrl(pr.url))}" title="${esc(label)}" target="_blank" rel="noopener">${esc(ref)}</a>
      ${[stage, pending, pr.scope].filter(Boolean).map(text => `<small class="muted">${esc(text)}</small>`).join("")}</span>`;
  };
  if (!more.length) return entry(main);
  const caption = compact ? `+${more.length} PR`
    : `${more.length} related PR${more.length === 1 ? "" : "s"}`;
  return `${entry(main)}<details><summary class="muted">${caption}</summary>
    ${more.map(pr => `<div>${entry(pr)}</div>`).join("")}</details>`;
}

export function matchesAdapter(row, query) {
  if (!query) return true;
  const ref = query.trim().toLowerCase().replace("https://github.com/", "").replace("/pull/", "#");
  if (/#\d+$/.test(ref)) {
    const urls = [...(row.pr_states || []).map(p => p.url), ...(row.listed_prs || [])];
    return urls.some(url => ref.startsWith("#") ? prRef(url).endsWith(ref) : [prRef(url), prRef(url, true)].includes(ref));
  }
  const exact = D.byId.get(row.benchmark);
  const root = D.byId.get(row.parent);
  return [row.name, row.domain, exact?.name, root?.name, row.benchmark].some(name => name && matchesName(name, query))
    || matchesDomain(exact, query) || matchesDomain(root, query);
}

export function renderAdapters(app, q, openDrawer) {
  const A = D.adapter;
  const picks = suggestions(A);
  const s = {
    v: VIEWS.includes(q.v) ? q.v : "list",
    sheet: ["all", "v2.0", "v1.0"].includes(q.sheet) ? q.sheet : "", check: q.check === "1",
    stage: Object.hasOwn(STAGE_KEYS, q.stage) ? q.stage : "",
    find: q.find || "", sort: q.sort || "", dir: q.dir || "asc",
    slv: ["critical", "high"].includes(q.slv) ? q.slv : "",
    kind: ["main", "version"].includes(q.kind) ? q.kind : "",
    sarea: D.areaOf.has(q.sarea) ? q.sarea : "all",
    sfind: q.sfind || "", ffind: q.ffind || "",
  };
  const fmt = A.harbor_format || [];
  const asOf = A.as_of ? date(A.as_of) : "an unknown date";
  const tabs = [
    ["list", D.currentAdapters.length, "Adapter List", `${num(A.counts.rows)} sheet rows`],
    ["suggest", picks.length, "Suggested adapters",
      `${plural(A.suggested.length, "main entry", "main entries")} + ${plural(A.edition_suggestions?.length || 0, "version")}`],
    ["format", fmt.length, "Harbor format by main entry", "All priorities · One release per benchmark"],
  ];

  app.innerHTML = `<div class="page wide">
    <header class="hero sm">
      <div class="aurora" aria-hidden="true"></div>
      <h1><span class="h-a">Harbor adapters</span>
      <span class="h-b">Track work in progress, find benchmarks to adapt and browse those already available in Harbor format.</span></h1>
    </header>
    <div class="vtabs" role="tablist">${tabs.map(([k, n, t, d], i) => `<button type="button" role="tab" class="vtab sheen ${k}" data-v="${k}" aria-selected="${s.v === k}" style="--i:${i}">
      <b data-count="${n}">${num(n)}</b><span><strong>${t}</strong><em>${d}</em></span></button>`).join("")}</div>
    <div id="view"></div>
  </div>`;

  const view = app.querySelector("#view");
  const save = () => setQuery({
    v: s.v === "list" ? "" : s.v, sheet: s.sheet, stage: s.stage, find: s.find, sort: s.sort,
    dir: s.sort && s.dir === "desc" ? "desc" : "",
    kind: s.kind, slv: s.slv, sarea: s.sarea === "all" ? "" : s.sarea, sfind: s.sfind, ffind: s.ffind, check: s.check ? 1 : "",
  });

  app.querySelector(".vtabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-v]"); if (!b || b.dataset.v === s.v) return;
    s.v = b.dataset.v;
    app.querySelectorAll(".vtab").forEach((x) => x.setAttribute("aria-selected", x === b));
    draw(); save();
  });

  function draw() {
    view.onclick = null;
    view.className = "vin";
    void view.offsetWidth;
    view.classList.add("go");
    ({ list: drawList, suggest: drawSuggest, format: drawFormat })[s.v]();
    bindSheen(view);
  }

  function drawList() {
    const source = `Updated ${asOf}. Current progress groups duplicate rows by version and uses verified PRs where available. Choose a sheet to see its original labels.`;
    const sheets = [["", "Current"], ["all", "All rows"], ["v2.0", "v2.0"], ["v1.0", "v1.0"]];
    view.innerHTML = `<p class="vnote">${esc(source)}</p>
      <div class="adapter-tools">
        <div class="seg sm" id="sheet">${sheets.map(([k, l]) => `<button type="button" data-sheet="${k}" aria-pressed="${s.sheet === k}">${l}</button>`).join("")}</div>
        <button type="button" class="ofb" id="check" aria-pressed="${s.check}">Needs review</button>
        <label class="search"><input id="tfind" type="search" placeholder="Benchmark, domain or PR…" value="${esc(s.find)}" aria-label="Find a benchmark, domain or PR"></label>
      </div>
      <section class="panel flowp sheen"><div class="flowwrap" id="flow"></div><div class="offflow" id="off"></div></section>
      <div class="adgrid">
        <section class="panel tablep" aria-label="Adapter List rows">
          <div class="p-h"><h2 id="heading"></h2><span class="p-n" id="tcount"></span><div class="fchips" id="tchips"></div></div>
          <div class="tscroll" id="table"></div>
        </section>
        <section class="panel sheen ad-checks">
          <div class="p-h"><h2>Needs review</h2><span class="st-tag amber" id="checks"></span></div>
          <ul class="mms" id="issues"></ul>
        </section>
      </div>`;
    const el = id => view.querySelector("#" + id);
    const stage = r => s.sheet ? r.status || "" : r.current ?? r.status ?? "";
    function drawFlow(rows) {
      const count = st => rows.filter(r => stage(r) === st).length;
      const spine = STAGES.map(([st, label]) => ({ id: KEY_OF[st], label, count: count(st), cls: statusCls(st) }));
      el("flow").innerHTML = flowChart(spine, [], { sel: s.stage, label: "Adapter List stages", width: 920, nodeW: 174 });
      const off = SIDE.map(([st, label]) => ({ id: KEY_OF[st], label, n: count(st), cls: statusCls(st) })).filter(x => x.n);
      el("off").hidden = !off.length;
      el("off").innerHTML = off.map(x => `<button type="button" class="ofb ${x.cls}" data-node="${x.id}" aria-pressed="${s.stage === x.id}"><b>${num(x.n)}</b>${esc(x.label)}</button>`).join("");
    }

    function drawChecks(rows) {
      const issues = rows.filter(r => r.mismatch);
      el("checks").textContent = num(issues.length);
      el("issues").innerHTML = issues.map(r => `<li>
        ${r.benchmark ? `<button class="linkish nm-t" data-inspect="${r.benchmark}">${esc(r.name)}</button>` : esc(r.name)}
        <span class="muted">${r.sheet} · #${r.row}</span><p>${esc(r.mismatch)}</p>
        ${r.wrong_pr ? prChip(null, r.wrong_pr) : ""}</li>`).join("") || `<li>No conflicts in this selection.</li>`;
    }

    function pool(r) {
      if (!r.benchmark) return `<span class="muted">Not linked yet</span>`;
      const badge = r.level ? levelChip(r.level, "sm") : "<span>View</span>";
      return `<button type="button" class="poollink" data-inspect="${r.benchmark}">${badge}</button>`;
    }
    function renderRow(r) {
      const name = r.benchmark ? `<button type="button" class="nm-t linkish" data-inspect="${r.benchmark}">${esc(r.name)}</button>` : `<span class="nm-t">${esc(r.name)}</span>`;
      const sourceLink = r.link ? `<a href="${esc(safeUrl(r.link))}" aria-label="Open source" target="_blank" rel="noopener">↗</a>` : "";
      const note = !s.sheet && stage(r) !== (r.status || "") ? ` · <span>${esc(statusWord(r.status))}</span>` : "";
      const hub = D.byId.get(r.benchmark)?.harbor_url;
      return `<tr>
        <td class="c-nm"><div class="nm">${name}${sourceLink}</div>
          <small class="muted">${r.sheet} · #${r.row}${note}</small>
          ${r.superseded ? '<small class="muted">Earlier entry</small>' : ""}
          ${r.mismatch ? `<span class="warnmark" title="${esc(r.mismatch)}">Needs review</span>` : ""}</td>
        <td class="c-st"><span class="st ${statusCls(stage(r))}">${esc(statusWord(stage(r)))}</span>
          ${hub ? `<a class="hub-link" href="${esc(safeUrl(hub))}" target="_blank" rel="noopener">Harbor Hub ↗</a>` : ""}</td>
        ${s.sheet ? `<td class="c-pr">${PRIO_WORD[r.priority || ""] || "—"}</td><td class="c-sa muted">${esc(r.saturated || "—")}</td>` : ""}
        <td class="c-pl">${r.pr_states?.length ? pullRequests(r.pr_states, true) : prChip(r.pr_state, r.pr) || "—"}</td>
        <td class="c-po">${pool(r)}</td></tr>`;
    }
    function drawTable() {
      const all = s.sheet ? A.rows : D.currentAdapters;
      let rows = all.filter(r => (!s.sheet || s.sheet === "all" || r.sheet === s.sheet)
        && (!s.check || r.mismatch) && matchesAdapter(r, s.find));
      drawFlow(rows);
      if (s.stage) rows = rows.filter(r => stage(r) === STAGE_KEYS[s.stage]);
      const order = [...STAGES, ...SIDE].map(x => x[0]);
      const cmp = {
        name: (a, b) => a.name.localeCompare(b.name),
        status: (a, b) => order.indexOf(stage(a)) - order.indexOf(stage(b)),
        priority: (a, b) => PRIO.indexOf(a.priority || "") - PRIO.indexOf(b.priority || ""),
      }[s.sort];
      if (cmp) rows.sort((a, b) => (s.dir === "desc" ? -1 : 1) * cmp(a, b));
      el("heading").textContent = s.sheet ? "Sheet rows" : "Current progress";
      el("tcount").textContent = num(rows.length);
      el("tchips").innerHTML = s.stage ? `<button type="button" class="fchip" data-x="stage">${esc(statusWord(STAGE_KEYS[s.stage]))}<span>×</span></button>` : "";
      const th = (key, text) => `<th><button type="button" data-sort="${key}">${text}${s.sort === key ? (s.dir === "asc" ? " ↑" : " ↓") : ""}</button></th>`;
      el("table").innerHTML = rows.length ? `<table class="tbl adt"><thead><tr>
        ${th("name", "Benchmark")}${th("status", s.sheet ? "Sheet status" : "Status")}
        ${s.sheet ? th("priority", "Team priority") + "<th>Sheet saturation</th>" : ""}<th>Pull request</th><th>Sampling priority</th>
      </tr></thead><tbody>${rows.map(renderRow).join("")}</tbody></table>` : `<div class="none-here"><p>No rows match.</p></div>`;
      el("table").scrollTop = 0;
      drawChecks(rows);
    }

    function update() { drawTable(); save(); }
    view.onclick = handleList;
    bindFlowKeys(el("flow"), handleList);
    function handleList(e) {
      const btn = e.target.closest("button,[data-node]");
      if (!btn) return;
      const { inspect, node, sheet, sort, x } = btn.dataset;
      if (inspect) return openDrawer(inspect);
      if (node) s.stage = s.stage === node ? "" : node;
      else if (x) s.stage = "";
      else if (sheet != null) {
        s.sheet = sheet;
        s.stage = "";
        if (!sheet && s.sort === "priority") s.sort = "";
        el("sheet").querySelectorAll("button").forEach(b => b.setAttribute("aria-pressed", b === btn));
      } else if (btn.id === "check") {
        s.check = !s.check;
        btn.setAttribute("aria-pressed", s.check);
      } else if (sort) {
        s.dir = s.sort === sort && s.dir === "asc" ? "desc" : "asc";
        s.sort = sort;
      } else return;
      update();
      if (node) el("flow").querySelectorAll(`[data-node="${node}"]`).forEach(b => { if (b.getClientRects().length) b.focus(); });
    }
    el("tfind").addEventListener("input", e => { s.find = e.target.value.trim(); update(); });
    drawTable();
  }

  function drawSuggest() {
    const critN = picks.filter((x) => x.level === "critical").length;
    const highN = picks.length - critN;
    view.innerHTML = `<p class="vnote">These three- and four-star entries have accessible tasks and documented grading.
      <a href="#/?stage=selected">See all selected entries and their next steps →</a></p>
      <div class="sugg-bar panel">
      <div class="pill-group" id="slv">
        <button type="button" data-slv="">All (${picks.length})</button>
        <button type="button" data-slv="critical">${levelChip("critical", "plain")} (${critN})</button>
        <button type="button" data-slv="high">${levelChip("high", "plain")} (${highN})</button>
      </div>
      <select class="sel-area" id="skind" aria-label="Entry type">
        <option value="">All entries</option>
        <option value="main">Main entries (${num(A.suggested.length)})</option>
        <option value="version">Versions (${num(A.edition_suggestions?.length || 0)})</option>
      </select>
      <select class="sel-area" id="sarea" aria-label="Filter suggested by area">
        <option value="all">All areas</option>
        ${D.areas.map((a) => `<option value="${areaKey(a.area)}">${esc(AREA_SHORT[a.area] || a.name)}</option>`).join("")}
      </select>
      <label class="search sm"><input id="sfind" type="search" value="${esc(s.sfind)}" placeholder="Search ${picks.length} suggested…" aria-label="Filter suggested"></label>
      <span class="p-n" id="scount"></span>
    </div>
    <div class="sgrid" id="sgrid"></div>`;

    const grid = view.querySelector("#sgrid"), scount = view.querySelector("#scount");
    view.querySelector("#sarea").value = s.sarea;
    view.querySelector("#skind").value = s.kind;
    function fill() {
      view.querySelectorAll("#slv button").forEach(b => b.setAttribute("aria-pressed", b.dataset.slv === s.slv));
      const list = picks.filter((x) => {
        if (s.slv && x.level !== s.slv) return false;
        if (s.kind && s.kind !== (x.parent ? "version" : "main")) return false;
        if (s.sarea !== "all" && areaKey(x.area) !== s.sarea) return false;
        if (s.sfind && !matchesName(x.name, s.sfind) && !matchesName(x.id, s.sfind) && !matchesDomain(x, s.sfind)) return false;
        return true;
      });
      scount.textContent = `${list.length} shown`;
      grid.innerHTML = list.map((x, i) => {
        const c = evaluation(x.id);
        const pct = c?.scorePct ?? x.score_pct;
        return `<button type="button" class="scard sheen" data-inspect="${x.id}" style="--i:${Math.min(i, 12)}">
          <div class="sc-h">${levelChip(x.level)}<h2>${esc(x.name)}</h2>${pct != null ? `<span class="ac-sc" title="Best full-set result">${scoreText(pct)}</span>` : ""}</div>
          <div class="sc-sub">${areaOf(x)} · ${x.parent ? `Version of ${esc(D.byId.get(x.parent)?.name || x.parent)}` : "Main entry"}</div>
          ${c?.related_adapters?.length ? `<p class="related"><span>Related work</span> · ${esc(c.related_adapters.map(id => D.byId.get(id).name).join(", "))}</p>` : ""}
          <ul>${priorityReasons(c?.manual_review ? c : x).slice(0, 3).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
        </button>`;
      }).join("") || `<div class="none-here"><p>No suggested candidates match those filters.</p></div>`;
      bindSheen(grid);
    }
    view.querySelector("#slv").addEventListener("click", (e) => {
      const b = e.target.closest("[data-slv]"); if (!b) return;
      s.slv = b.dataset.slv;
      fill(); save();
    });
    view.querySelector("#sarea").addEventListener("change", (e) => { s.sarea = e.target.value; fill(); save(); });
    view.querySelector("#skind").addEventListener("change", (e) => { s.kind = e.target.value; fill(); save(); });
    view.querySelector("#sfind").addEventListener("input", (e) => { s.sfind = e.target.value.trim(); fill(); save(); });
    grid.addEventListener("click", (e) => { const b = e.target.closest("[data-inspect]"); if (b) openDrawer(b.dataset.inspect); });
    fill();
  }

  function drawFormat() {
    const where = (x) => {
      const label = { hub: "Harbor Hub", registry: "Harbor registry", repo: "Repository", paper: "Source", source: "Source" }[x.where];
      const ref = x.ref ? ` <span class="muted">${esc(x.ref)}</span>` : "";
      return x.url ? `<a href="${esc(safeUrl(x.url))}" target="_blank" rel="noopener"><span>${label}</span>${ref} ↗</a>` : `<span>${label}</span>${ref}`;
    };
    const name = x => x.version ? D.byId.get(x.version).name : x.name;
    const group = (by, list) => list.length ? `<section class="panel fgroup"><div class="fg-h"><h2>${BY[by][0]}</h2><span class="p-n">${num(list.length)}</span><p>${BY[by][1]}</p></div>
      <div class="tscroll"><table class="tbl fmt"><thead><tr><th scope="col">Benchmark and area</th><th scope="col">Source</th></tr></thead><tbody>${list.map((x) => `<tr>
        <td><button type="button" class="nm-t linkish" data-inspect="${x.version || x.id}">${esc(name(x))}</button>
          ${x.version ? `<small class="muted">Version of ${esc(x.name)}</small>` : ""}${areaOf(x)}</td>
        <td>${where(x)}</td></tr>`).join("")}</tbody></table></div></section>` : "";
    view.innerHTML = `<p class="vnote">We count each main entry once across all priorities, even if several versions have a Harbor release. We exclude releases packaged by the Harbor team.
      <a href="#/?stage=ready">See the individual entries available for routine sampling →</a></p>
      <label class="fsearch"><input id="ffind" value="${esc(s.ffind)}" type="search" placeholder="Search ${plural(fmt.length, "main entry", "main entries")}…" aria-label="Find a benchmark by name or domain"></label>
      <div id="fgroups"></div>`;
    const box = view.querySelector("#fgroups");
    const fill = (f) => {
      const hit = fmt.filter((x) => !f || matchesName(x.name, f) || matchesName(name(x), f) || matchesDomain(x, f) || String(x.ref || "").toLowerCase().includes(f));
      box.innerHTML = ["authors", "third_party", "unknown"].map((by) => group(by, hit.filter((x) => x.by === by))).join("") || `<div class="none-here"><p>Nothing by that name is in Harbor format yet.</p></div>`;
    };
    fill(s.ffind.toLowerCase());
    view.querySelector("#ffind").addEventListener("input", e => {
      s.ffind = e.target.value.trim();
      fill(s.ffind.toLowerCase());
      save();
    });
    box.addEventListener("click", (e) => { const b = e.target.closest("[data-inspect]"); if (b) openDrawer(b.dataset.inspect); });
  }

  draw();
  countUp(app);
}
