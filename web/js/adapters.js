/* Adapter List, GitHub activity and candidates for adaptation. */
import { D, matchesDomain } from "./data.js";
import { flowChart } from "./flow.js";
import { chinese } from "./locale.js";
import {
  esc, num, date, safeUrl, areaIcon, areaKey, subKey, AREA_SHORT, scoreText, levelChip, priorityReasons, STAGES, SIDE, statusWord, statusCls, prChip, setQuery, countUp, bindSheen, matchesName,
} from "./util.js";

const STAGE_KEYS = {
  taken: "To be taken", working: "Working", review: "Under Review", merged: "Merged",
  notadapt: "Not adaptable right now", fmt: "Already harbor format, analysis only", hub: "Add to hub", blank: "",
};
const KEY_OF = Object.fromEntries(Object.entries(STAGE_KEYS).map(([k, v]) => [v, k]));
const PRIO = ["Critical / ASAP", "High", "Medium", "Low", ""];
const PRIO_WORD = { "Critical / ASAP": "Critical", High: "High", Medium: "Medium", Low: "Low", "": "" };
const SATW = { "No (<20)": "No", "Somewhat (20-50)": "Somewhat", "Almost (50-80)": "Almost", "Yes (>80)": "Yes", "Hard to Define": "Hard to say", "": "" };
const VIEWS = ["list", "suggest", "format"];
const BY = {
  authors: ["Released by the authors", "The benchmark's own team publishes it in Harbor format."],
  third_party: ["Packaged by a third party", "Someone other than the authors or the Harbor team published a Harbor version."],
  unknown: ["Publisher unverified", "Listed on Harbor Hub or in the registry. Check the source for the publisher."],
};
const areaOf = (x) => `<span class="area" title="${esc(subKey(x))}">${areaIcon(x.area, 13)}${esc(AREA_SHORT[x.area] || "No area yet")}</span>`;

export function mismatchText(message) {
  if (!chinese) return message;
  const labels = { "Under Review": "待审核", "To be taken": "待认领", "Not adaptable right now": "暂不可适配", Working: "开发中", Merged: "已合并" };
  return message
    .replace(/^The listed pull request (.+) belongs to (.+)\.$/, "表内 PR $1 实际对应 $2。")
    .replace(/^The listed PRs were closed\. Work continues in pull request (.+)\.$/, "表内 PR 已关闭，当前开发见 $1。")
    .replace(/^The sheet says (.+) but pull request /, (_, stage) => `表内为${labels[stage]}，`)
    .replace(/ was closed without merging on (.+)\.$/, " 于 $1 关闭，未合并。")
    .replace(/ was merged on (.+)\.$/, " 已于 $1 合并。")
    .replace(/ is (?:still )?open(?: as a draft)?\.$/, " 仍处于开放状态。");
}

export function pullRequests(prs, compact = false) {
  const [main, ...more] = prs;
  const entry = (pr) => {
    const label = pr.url.replace("https://github.com/", "").replace("/pull/", "#");
    const ref = compact ? label.slice(label.lastIndexOf("#")) : label;
    const stage = pr.migrated ? (chinese ? "已迁移" : "Moved")
      : pr.state === "open" && (pr.draft || pr.wip) ? (chinese ? "开发中" : "WIP") : "";
    const pending = pr.unverified ? (chinese ? "仅目录匹配，待核实" : "Folder match only, unverified") : "";
    return `<span title="${esc(label)}">${prChip(pr.state, pr.url)}
      <small class="muted">${[esc(ref), stage, pending].filter(Boolean).join(" · ")}</small></span>`;
  };
  if (!more.length) return entry(main);
  const caption = compact ? `+${more.length} PR`
    : chinese ? `另有 ${more.length} 个关联 PR` : `${more.length} related PR${more.length === 1 ? "" : "s"}`;
  return `${entry(main)}<details><summary class="muted">${caption}</summary>
    ${more.map(pr => `<div>${entry(pr)}</div>`).join("")}</details>`;
}

export function renderAdapters(app, q, openDrawer) {
  const A = D.adapter;
  const s = {
    v: VIEWS.includes(q.v) ? q.v : "list",
    sheet: ["v2.0", "v1.0"].includes(q.sheet) ? q.sheet : "",
    stage: STAGE_KEYS[q.stage] !== undefined ? q.stage : "",
    find: q.find || "", sort: q.sort || "", dir: q.dir || "asc",
    slv: ["critical", "high"].includes(q.slv) ? q.slv : "",
    sarea: D.areaOf.has(q.sarea) ? q.sarea : "all",
    sfind: q.sfind || "", ffind: q.ffind || "",
  };
  const fmt = A.harbor_format || [];
  const asOf = A.as_of ? date(A.as_of) : "an unknown date";
  const tabs = [
    ["list", A.counts.rows, "Adapter List", "The team's sheet, synced with GitHub PRs"],
    ["suggest", A.suggested.length, "Suggested to adapt", "Unlisted candidates with three or four priority stars"],
    ["format", fmt.length, "Already in Harbor format", "Released that way; ready without an adapter"],
  ];

  app.innerHTML = `<div class="page wide">
    <header class="hero sm">
      <div class="aurora" aria-hidden="true"></div>
      <h1><span class="h-a">Adapters &amp; hand-off.</span>
      <span class="h-b">What the team is adapting, what the pool suggests next, and what already speaks Harbor format.</span></h1>
    </header>
    <div class="vtabs" role="tablist">${tabs.map(([k, n, t, d], i) => `<button type="button" role="tab" class="vtab sheen ${k}" data-v="${k}" aria-selected="${s.v === k}" style="--i:${i}">
      <b data-count="${n}">${num(n)}</b><span><strong>${t}</strong><em>${d}</em></span></button>`).join("")}</div>
    <div id="view"></div>
  </div>`;

  const view = app.querySelector("#view");
  const save = () => setQuery({
    v: s.v === "list" ? "" : s.v, sheet: s.sheet, stage: s.stage, find: s.find, sort: s.sort,
    dir: s.sort && s.dir === "desc" ? "desc" : "",
    slv: s.slv, sarea: s.sarea === "all" ? "" : s.sarea, sfind: s.sfind, ffind: s.ffind, check: s.check ? 1 : "",
  });

  app.querySelector(".vtabs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-v]"); if (!b || b.dataset.v === s.v) return;
    s.v = b.dataset.v;
    app.querySelectorAll(".vtab").forEach((x) => x.setAttribute("aria-selected", x === b));
    draw(); save();
  });

  function draw() {
    view.className = "vin";
    void view.offsetWidth;
    view.classList.add("go");
    ({ list: drawList, suggest: drawSuggest, format: drawFormat })[s.v]();
    bindSheen(view);
  }

  function drawList() {
    const source = chinese
      ? `清单来自团队表格（${asOf}）。点击流程图筛选行，展开关联 PR 查看迁移和并行开发记录。`
      : `Team sheet from ${asOf}. Select a stage to filter rows. Expand related PRs to see previous and parallel work.`;
    view.innerHTML = `<p class="vnote">${esc(source)}</p>
      <section class="panel flowp sheen"><div class="flowwrap" id="flow"></div><div class="offflow" id="off"></div></section>
      <div class="adgrid">
        <section class="panel tablep" aria-label="Adapter List rows">
          <div class="p-h"><h2>Rows</h2><span class="p-n" id="tcount"></span>
            <div class="p-ctl">
              <div class="seg sm" id="sheet">${[["", "Both"], ["v2.0", "v2.0"], ["v1.0", "v1.0"]].map(([k, l]) => `<button type="button" data-sheet="${k}" aria-pressed="${s.sheet === k}">${l}</button>`).join("")}</div>
              <label class="search sm"><input id="tfind" type="search" placeholder="Benchmark or domain…" value="${esc(s.find)}" aria-label="Find a benchmark by name or domain"></label>
            </div>
          </div>
          <div class="fchips" id="tchips"></div>
          <div class="tscroll" id="table"></div>
        </section>
        <div class="sidecol">
          <section class="panel sheen" aria-label="Sheet and GitHub disagree">
            <div class="p-h"><h2>Sheet &amp; GitHub disagree</h2><span class="st-tag amber">${A.mismatches.length}</span></div>
            <p class="p-s">Rows whose status on the sheet differs from their pull request.</p>
            <ul class="mms">${A.mismatches.map((m) => `<li><b>${esc(m.name)}</b><span class="muted"> · ${esc(m.sheet)} row ${m.row}</span><p>${esc(mismatchText(m.mismatch))}</p></li>`).join("") || `<li class="none">The sheet and GitHub agree on every row.</li>`}</ul>
          </section>
        </div>
      </div>`;
    const flowEl = view.querySelector("#flow"), offEl = view.querySelector("#off"), tableEl = view.querySelector("#table");
    const rowsFor = (sheet) => A.rows.filter((r) => !sheet || r.sheet === sheet);
    const count = (rows, status) => rows.filter((r) => (r.status || "") === status).length;

    function drawFlow() {
      const rows = rowsFor(s.sheet);
      const spine = STAGES.map(([st, label]) => ({ id: KEY_OF[st], label, count: count(rows, st), cls: statusCls(st) }));
      flowEl.innerHTML = flowChart(spine, [], { sel: s.stage, label: "Adapter List stages", width: 920, nodeW: 174 });
      const off = SIDE.map(([st, label]) => ({ id: KEY_OF[st], label, n: count(rows, st), cls: st === "Not adaptable right now" ? "off" : "quiet" })).filter((x) => x.n);
      offEl.innerHTML = off.length ? `<span class="of-l">Other statuses on the sheet:</span>${off.map((x) => `<button type="button" class="ofb ${x.cls}" data-node="${x.id}" aria-pressed="${s.stage === x.id}"><b>${num(x.n)}</b>${esc(x.label)}</button>`).join("")}` : "";
    }

    function drawTable() {
      let rows = rowsFor(s.sheet);
      if (s.stage) rows = rows.filter((r) => (r.status || "") === STAGE_KEYS[s.stage]);
      if (s.find) rows = rows.filter(r => matchesName(r.name, s.find) || matchesDomain(D.byId.get(r.benchmark), s.find));
      const order = [...STAGES, ...SIDE].map((x) => x[0]);
      const cmp = {
        name: (a, b) => String(a.name).localeCompare(String(b.name)),
        status: (a, b) => order.indexOf(a.status || "") - order.indexOf(b.status || ""),
        priority: (a, b) => PRIO.indexOf(a.priority || "") - PRIO.indexOf(b.priority || ""),
      }[s.sort];
      if (cmp) rows = [...rows].sort((a, b) => (s.dir === "desc" ? -1 : 1) * cmp(a, b));
      view.querySelector("#tcount").textContent = num(rows.length);
      view.querySelector("#tchips").innerHTML = s.stage ? `<button type="button" class="fchip" data-x="stage">${esc(statusWord(STAGE_KEYS[s.stage]))}<span>×</span></button>` : "";
      const th = (k, l, cls = "") => k ? `<th class="${cls}"><button type="button" data-sort="${k}" class="${s.sort === k ? "on" : ""}">${l}${s.sort === k ? `<span>${s.dir === "asc" ? "↑" : "↓"}</span>` : ""}</button></th>` : `<th class="${cls}">${l}</th>`;
      const pool = (id) => {
        if (!id) return `<span class="faint">—</span>`;
        const c = D.cand.get(id);
        return `<button type="button" class="poollink" data-inspect="${id}">${c ? levelChip(c.level, "sm") : `<span class="faint">view</span>`}</button>`;
      };
      tableEl.innerHTML = rows.length ? `<table class="tbl adt"><thead><tr>${th("", "Sheet", "c-sh")}${th("name", "Benchmark")}${th("status", "Status")}${th("priority", "Team priority", "c-pr")}${th("", "Saturated", "c-sa")}${th("", "Pull request", "c-pl")}${th("", "Pool level", "c-po")}</tr></thead>
        <tbody>${rows.map((r) => `<tr>
          <td class="c-sh muted">${esc(r.sheet)}</td>
          <td class="c-nm"><div class="nm">${r.link ? `<a class="nm-t" href="${esc(safeUrl(r.link))}" target="_blank" rel="noopener">${esc(r.name)}</a>` : `<span class="nm-t">${esc(r.name)}</span>`}${r.mismatch ? `<span class="warnmark" title="${esc(mismatchText(r.mismatch))}">≠ disagree</span>` : ""}</div></td>
          <td><span class="st ${statusCls(r.status)}">${esc(statusWord(r.status))}</span></td>
          <td class="c-pr">${PRIO_WORD[r.priority || ""] ? `<span class="prio-w">${PRIO_WORD[r.priority]}</span>` : ""}</td>
          <td class="c-sa muted">${esc(SATW[r.saturated || ""] ?? r.saturated)}</td>
          <td class="c-pl">${r.pr_states ? pullRequests(r.pr_states, true) : prChip(r.pr_state, r.pr)}</td>
          <td class="c-po">${pool(r.benchmark)}</td></tr>`).join("")}</tbody></table>` : `<div class="none-here"><p>No rows match.</p></div>`;
    }

    drawFlow(); drawTable();
    const pick = (e) => {
      const g = e.target.closest("[data-node]"); if (!g) return;
      s.stage = s.stage === g.dataset.node ? "" : g.dataset.node;
      drawFlow(); drawTable(); save();
    };
    flowEl.addEventListener("click", pick);
    offEl.addEventListener("click", pick);
    view.querySelector("#sheet").addEventListener("click", (e) => { const b = e.target.closest("[data-sheet]"); if (!b) return; s.sheet = b.dataset.sheet; view.querySelectorAll("#sheet button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawFlow(); drawTable(); save(); });
    view.querySelector("#tfind").addEventListener("input", (e) => { s.find = e.target.value.trim(); drawTable(); save(); });
    view.querySelector("#tchips").addEventListener("click", (e) => { if (e.target.closest("[data-x]")) { s.stage = ""; drawFlow(); drawTable(); save(); } });
    tableEl.addEventListener("click", (e) => {
      const ins = e.target.closest("[data-inspect]");
      if (ins) { openDrawer(ins.dataset.inspect); return; }
      const b = e.target.closest("[data-sort]"); if (!b) return;
      const k = b.dataset.sort;
      if (s.sort === k) s.dir = s.dir === "asc" ? "desc" : "asc"; else { s.sort = k; s.dir = "asc"; }
      drawTable(); save();
    });
  }

  function drawSuggest() {
    const critN = A.suggested.filter((x) => x.level === "critical").length;
    const highN = A.suggested.filter((x) => x.level === "high").length;
    view.innerHTML = `<div class="sugg-bar panel">
      <div class="pill-group" id="slv">
        <button type="button" data-slv="">All (${A.suggested.length})</button>
        <button type="button" data-slv="critical">${levelChip("critical", "plain")} (${critN})</button>
        <button type="button" data-slv="high">${levelChip("high", "plain")} (${highN})</button>
      </div>
      <select class="sel-area" id="sarea" aria-label="Filter suggested by area">
        <option value="all">All areas</option>
        ${D.areas.map((a) => `<option value="${areaKey(a.area)}">${esc(AREA_SHORT[a.area] || a.name)}</option>`).join("")}
      </select>
      <label class="search sm"><input id="sfind" type="search" value="${esc(s.sfind)}" placeholder="Search ${A.suggested.length} suggested…" aria-label="Filter suggested"></label>
      <span class="p-n" id="scount"></span>
    </div>
    <div class="sgrid" id="sgrid"></div>`;

    const grid = view.querySelector("#sgrid"), scount = view.querySelector("#scount");
    view.querySelector("#sarea").value = s.sarea;
    function fill() {
      view.querySelectorAll("#slv button").forEach(b => b.setAttribute("aria-pressed", b.dataset.slv === s.slv));
      const list = A.suggested.filter((x) => {
        if (s.slv && x.level !== s.slv) return false;
        if (s.sarea !== "all" && areaKey(x.area) !== s.sarea) return false;
        if (s.sfind && !matchesName(x.name, s.sfind) && !matchesDomain(x, s.sfind)) return false;
        return true;
      });
      scount.textContent = `${list.length} shown`;
      grid.innerHTML = list.map((x, i) => {
        const c = D.cand.get(x.id);
        return `<button type="button" class="scard sheen" data-inspect="${x.id}" style="--i:${Math.min(i, 12)}">
          <div class="sc-h">${levelChip(x.level)}<h2>${esc(x.name)}</h2>${c && c.scorePct != null ? `<span class="ac-sc">${scoreText(c.scorePct)}</span>` : ""}</div>
          <div class="sc-sub">${areaOf(x)}</div>
          ${c?.related_adapters?.length ? `<p class="related"><span>Related work</span> · ${esc(c.related_adapters.map(id => D.byId.get(id).name).join(", "))}</p>` : ""}
          <ul>${priorityReasons(c || x).slice(0, 3).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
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
      <div class="tscroll"><table class="tbl fmt"><thead><tr><th>Benchmark</th><th>Area</th><th>Where</th></tr></thead><tbody>${list.map((x) => `<tr>
        <td class="c-nm"><button type="button" class="nm-t linkish" data-inspect="${x.version || x.id}">${esc(name(x))}</button></td><td>${areaOf(x)}</td><td>${where(x)}</td></tr>`).join("")}</tbody></table></div></section>` : "";
    view.innerHTML = `<p class="vnote">Check the linked version and its source before starting a new adapter.</p>
      <label class="fsearch"><input id="ffind" value="${esc(s.ffind)}" type="search" placeholder="Search ${num(fmt.length)} benchmarks in Harbor format…" aria-label="Find a benchmark by name or domain"></label>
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
