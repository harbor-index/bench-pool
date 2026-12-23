/* About: interactive proportional pipeline with linked highlighting between flow nodes and steps. */
import { D } from "./data.js";
import { bindFlowKeys, flowChart } from "./flow.js";
import { esc, safeUrl, num, date, LEVELS, LEVEL, levelChip, harborChip, satMeter, bindSheen } from "./util.js";

function directSources(src) {
  const boards = Object.entries(src.direct || {});
  const feeds = Object.entries(src.announcements || {});
  if (!boards.length && !feeds.length) return "";
  return `<details open><summary>Direct sources</summary><dl class="defs dates">
    ${boards.map(([name, item]) => {
      const range = item.latest !== item.oldest ? `${date(item.oldest)} to ${date(item.latest)}` : date(item.latest);
      return `<div><dt>${esc(name)} · ${num(item.boards)} boards</dt><dd>${esc(range || "Awaiting results")}${item.failed ? ` · ${num(item.failed)} unavailable` : ""}</dd></div>`;
    }).join("")}
    ${feeds.map(([name, f]) => `<div><dt>${esc(name)} releases</dt><dd>${esc(date(f.checked))}${f.errors ? ` · ${num(f.errors)} unavailable` : ""}</dd></div>`).join("")}
  </dl><p class="p-s">Board dates show the last successful checks. We revisit boards in rotation and keep earlier results if a source is unavailable.</p></details>`;
}

const STEPS = [
  ["collect", "Collect", "Daily discovery covers papers, datasets, evaluation frameworks and lab feeds, alongside Benchmark Radar, Harbor and the Adapter List."],
  ["screen", "Screening", "A model identifies benchmarks in the collected records. The catalog also includes benchmarks from the Adapter List, leaderboards and Harbor."],
  ["resolve", "One record per benchmark", "Mentions of the same benchmark merge under one permanent id. Versions, subsets and ports sit under their parent."],
  ["facts", "Source review", "A review counts here when it used a paper, README or project page. A source may still lack enough information for a decision."],
  ["priority", "Priority", "One to four stars indicate review and adapter priority. Four stars come first. Saturation is shown for reference only."],
  ["handoff", "Hand-off", "Suggestions start with eligible three- and four-star candidates and skip any project with an adapter, active PR or Adapter List entry for any version."],
];

function reviewQueue(meta) {
  const q = meta.score_review;
  if (!q) return "";
  const entries = Object.entries(q.items).sort((a, b) => b[1].rows - a[1].rows);
  const reports = meta.report_review.items;
  const editions = meta.edition_review;
  return `<section class="panel sheen"><h2>Review queue</h2>
    <p>${num(q.queued)} external scores across ${num(q.benchmarks)} benchmarks and editions await review. Only comparable results count toward saturation.</p>
    ${entries.length ? `<details><summary>Pending results by benchmark</summary>
      <dl class="defs dates review-list">${entries.map(([id, item]) => `<div><dt><a href="#/b/${esc(id)}">${esc(item.name)}</a></dt><dd>${num(item.rows)}</dd></div>`).join("")}</dl>
    </details>` : ""}
    ${reports.length ? `<details><summary>Release reports to read (${num(reports.length)})</summary>
      <dl class="defs dates review-list">${reports.map(r => `<div><dt><a href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener">${esc(r.model)} ↗</a></dt>
        <dd>${esc(date(r.published))}</dd></div>`).join("")}</dl>
    </details>` : ""}
    ${editions.length ? `<details><summary>Editions awaiting review (${num(editions.length)})</summary>
      <dl class="defs dates review-list">${editions.map(b => `<div><dt><a href="#/b/${esc(b.id)}">${esc(b.name)}</a></dt>
        <dd>${esc(b.family)}</dd></div>`).join("")}</dl>
    </details>` : ""}
    <dl class="defs dates">
      <div><dt><a href="#/area/all?h=all&amp;lens=followup">Benchmarks with a higher result to check</a></dt><dd>${num(q.follow_up)}</dd></div>
    </dl>
    ${q.follow_up ? `<p class="p-s">${num(q.reread)} of these benchmarks are due for another look at the original sources. The others need more evidence about the task set or run conditions.</p>` : ""}
  </section>`;
}

export function renderAbout(app, q) {
  const f = D.meta.funnel, src = D.meta.sources || {};
  const pick = q.step || "";
  const spine = [
    ...(f.candidates == null ? [] : [{ id: "collect", label: "Collected records", count: f.candidates, note: "" }]),
    { id: "screen", label: "Including versions", count: f.benchmarks + (f.children || 0), note: "" },
    { id: "resolve", label: "Benchmarks", count: f.benchmarks, note: "kept" },
    { id: "facts", label: "Reviewed", count: f.included + f.excluded, note: "read" },
    { id: "priority", label: "Candidates", count: f.included, note: "candidates" },
    { id: "handoff", label: "Suggested adapters", count: D.adapter.suggested.length, note: "suggested" },
  ].map((x) => ({ ...x, cls: "src" }));
  const side = [{ id: "queue", from: "facts", label: "First review due", count: f.waiting, cls: "quiet" },
    { id: "unreadable", from: "facts", label: "Unreadable", count: f.unreadable, cls: "quiet" }];
  const judges = (D.meta.judges || []).filter((j) => j.task === "profile" && j.model);
  const snaps = Object.entries(src.leaderboard_snapshots || {}).sort((a, b) => String(b[1]).localeCompare(String(a[1])));

  app.innerHTML = `<div class="page">
    <header class="hero sm">
      <div class="aurora" aria-hidden="true"></div>
      <h1><span class="h-a">How bench-pool works.</span>
      <span class="h-b">An automated daily pipeline that discovers AI benchmarks, extracts quote-grounded facts, and hands prioritized candidates to Harbor.</span></h1>
    </header>
    <section class="panel flowp sheen"><div class="flowwrap" id="flow">${flowChart(spine, side, { sel: pick, label: "The daily run", nodeW: 164 })}</div>
      <ol class="steps" id="steps">${STEPS.map(([id, t, d], i) => `<li data-step="${id}" class="${pick === id ? "on" : ""}"><b>${i + 1}. ${t}</b><span>${d}</span></li>`).join("")}</ol>
    </section>
    <div class="about-grid">
      <section class="panel sheen"><h2>The first cut</h2>
        <blockquote class="pull">“Would someone other than the authors care about this benchmark and want it in the index?”</blockquote>
        <p>${num(f.included)} candidates · ${num(f.excluded)} excluded · ${num(f.unreadable)} unreadable · ${num(f.waiting)} awaiting a first benchmark review</p>
        <p>The first pass looks for a useful contribution across a range of domains. Missing information and unavailable scores carry no penalty.</p>
        <p>Domains describe the skill being measured. For older records, we infer subdomains from task descriptions and leave unclear cases unassigned.</p>
      </section>
      <section class="panel sheen"><h2>Priority levels</h2>
        <dl class="defs">${LEVELS.map((lv) => `<div><dt>${levelChip(lv)}</dt><dd>${esc(LEVEL[lv][1])}.</dd></div>`).join("")}</dl>
      </section>
      <section class="panel sheen"><h2>Fact dictionary</h2>
        <p>Saturation uses the highest verified task success rate on the full set for the same benchmark version. All sources count equally. One result from a standard agent and model pair is enough. Model-only benchmarks can use a standalone model. Older scores may understate what newer models can do.</p>
        <dl class="defs plain">
          <div><dt>Tasks</dt><dd>Public, partly public, not released, or not stated, with a direct link.</dd></div>
          <div><dt>Verifier</dt><dd>Tests, state check, exact match, model judge, expert rubric, or human.</dd></div>
          <div><dt>Saturation</dt><dd class="keys">${[["No (<20)", "under 20%"], ["Somewhat (20-50)", "20% to <50%"], ["Almost (50-80)", "50–80%"], ["Yes (>80)", "above 80%"], ["Hard to Define", "not comparable"], ["Unknown", "no result reported"]].map(([k, t]) => `<span>${satMeter(k)}<em>${t}</em></span>`).join("")}</dd></div>
          <div><dt>Harbor</dt><dd class="keys">${[["registry", "registry, Hub or merged"], ["adapter_working", "working or under review"], ["authors_harbor", "authors release Harbor format"], ["listed", "listed without an active adapter PR"], ["none", "not yet"]].map(([k, t]) => `<span>${harborChip(k)}<em>${t}</em></span>`).join("")}</dd></div>
        </dl>
      </section>
      ${reviewQueue(D.meta)}
      <section class="panel sheen"><h2>Sources &amp; freshness</h2>
        <p>Updated ${esc(date(D.meta.generated_at))}</p>
        ${directSources(src)}
        <p><span>Last completed run</span> ${esc(D.meta.last_run?.ended || "—")}</p>
        ${D.meta.report_review ? `<details><summary>Release report coverage</summary>
          <dl class="defs dates">
          <div><dt>Registered reports</dt><dd>${num(D.meta.report_review.reports)}</dd></div>
          <div><dt>Reports with matched table cells</dt><dd>${num(D.meta.report_review.tables)}</dd></div>
          <div><dt>AI readings on candidate pages</dt><dd>${num(D.meta.report_review.readings)}</dd></div>
          <div><dt>Awaiting a candidate page</dt><dd>${num(D.meta.report_review.pending)}</dd></div>
          </dl></details>` : ""}
        <details><summary>Discovery sources</summary><dl class="defs dates">
          ${Object.entries(D.meta.last_run?.connectors || {}).map(([k,v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v.state)} · ${esc(v.written ?? "—")} new${v.deferred ? " · "+esc(v.deferred)+" deferred" : ""}${v.pending ? " · "+esc(v.pending)+" volumes pending" : ""}</dd></div>`).join("")}
        </dl></details>
        <dl class="defs dates">
          <div><dt>Radar model cards &amp; scores</dt><dd>${esc(date(src.model_cards) || "—")}</dd></div>
          <div><dt>Adapter List</dt><dd>${esc(date(src.adapter_list) || "—")}</dd></div>
          <div><dt>Harbor registry &amp; Hub</dt><dd>${esc(date(src.harbor) || "—")}</dd></div>
          <div><dt>Stars &amp; citations</dt><dd>${esc(date(src.signals) || "—")}</dd></div>
          ${snaps.map(([s, d]) => `<div><dt>${esc(s)} snapshot</dt><dd>${esc(date(d))}</dd></div>`).join("")}
        </dl>
        ${judges.length ? `<p class="p-s">Profiled by ${judges.map((j) => `${esc(j.model)} (${num(j.rows)})`).join(", ")}.</p>` : ""}
      </section>
    </div>
  </div>`;

  const steps = app.querySelector("#steps"), flow = app.querySelector("#flow");
  const pickStep = (id) => {
    steps.querySelectorAll("li").forEach((li) => li.classList.toggle("on", li.dataset.step === id));
    flow.querySelectorAll("[data-node]").forEach(g => {
      const selected = g.classList.toggle("sel", g.dataset.node === id);
      g.setAttribute("aria-pressed", String(selected));
    });
  };
  function selectNode(e) {
    const id = e.target.closest("[data-node]")?.dataset.node;
    if (!id) return;
    if (id === "queue" || id === "unreadable") {
      location.hash = `#/area/all?queue=${id === "queue" ? "not_profiled" : id}&h=all`;
      return;
    }
    pickStep(id);
  }
  flow.addEventListener("click", selectNode);
  bindFlowKeys(flow, selectNode);
  steps.addEventListener("mouseover", (e) => { const li = e.target.closest("li"); if (li) pickStep(li.dataset.step); });
  bindSheen(app);
}
