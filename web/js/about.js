/* About: interactive proportional pipeline with linked highlighting between flow nodes and steps. */
import { D, suggestions } from "./data.js";
import { brand } from "./brands.js";
import { bindFlowKeys, flowChart } from "./flow.js";
import { esc, safeUrl, num, plural, date, LEVELS, LEVEL, levelChip, harborChip, bindSheen } from "./util.js";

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
  ["screen", "Screening", "A model identifies benchmarks in the collected records. The catalogue also includes benchmarks from the Adapter List, leaderboards and Harbor."],
  ["resolve", "One record per benchmark", "Mentions of the same benchmark merge under one permanent ID. Versions, subsets and ports sit under their parent."],
  ["facts", "Source review", "The review uses papers, READMEs and project pages. When the material is insufficient, the benchmark stays outside the candidate pool until more is available."],
  ["priority", "Sampling priority", "Each evaluation gets its own review. A series page groups related editions. Its editions carry the scores and sampling priorities."],
  ["handoff", "Edition choice", "We compare related editions before checking access, grading and existing Harbor work."],
];

function reviewCounts(items, title, description = "") {
  if (!items.length) return "";
  return `<details><summary>${title}</summary>${description ? `<p>${description}</p>` : ""}
    <dl class="defs dates review-list">${items.map(([id, item]) => `<div><dt><a href="#/b/${esc(id)}">${esc(item.name)}</a></dt><dd>${num(item.rows)}</dd></div>`).join("")}</dl>
  </details>`;
}

function reviewQueue(meta) {
  const q = meta.score_review;
  if (!q) return "";
  const entries = Object.entries(q.items).sort((a, b) => b[1].rows - a[1].rows);
  const unresolved = Object.entries(q.unresolved || {});
  const unavailable = Object.entries(q.unavailable_sources || {});
  const reports = meta.report_review.items;
  const editions = meta.edition_review;
  const unconfirmed = Object.entries(q.unconfirmed_editions || {});
  const research = meta.research_review;
  return `<section class="panel sheen"><h2>Review queue</h2>
    ${research ? `<p>${num(research.queued)} research reviews pending · ${num(research.unresolved)} assessments need more evidence. These counts include individual editions.</p>` : ""}
    <p>Pending score reviews · ${num(q.queued)} across ${num(q.benchmarks)} benchmarks and editions. Each review covers the source documents for one benchmark or one external result.</p>
    ${reviewCounts(entries, "Pending results by benchmark")}
    ${reviewCounts(unresolved, `Unconfirmed results (${num(unresolved.reduce((n, [, v]) => n + v.rows, 0))})`,
      "The sources do not confirm these results. We exclude them from full-set comparisons.")}
    ${reviewCounts(unavailable, `Entries with unavailable sources (${num(unavailable.length)})`,
      "Counts show how many supplementary sources could not be refreshed for each entry. Daily retries these lookups separately.")}
    ${reports.length ? `<details><summary>Release reports to read (${num(reports.length)})</summary>
      <dl class="defs dates review-list">${reports.map(r => `<div><dt><a href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener">${esc(r.model)} ↗</a></dt>
        <dd>${esc(date(r.published))}</dd></div>`).join("")}</dl>
    </details>` : ""}
    ${unconfirmed.length ? `<details><summary>Unconfirmed editions (${num(unconfirmed.length)})</summary>
      <p>The source review could not confirm a separate edition. Linked results stay out of the score and the edition stays unrated.</p>
      <dl class="defs dates review-list">${unconfirmed.map(([id, item]) => `<div><dt><a href="#/b/${esc(id)}">${esc(item.name)}</a></dt>
        <dd>${num(item.rows)} linked ${item.rows === 1 ? "result" : "results"}</dd></div>`).join("")}</dl>
    </details>` : ""}
    ${editions.length ? `<details><summary>Editions awaiting review (${num(editions.length)})</summary>
      <dl class="defs dates review-list">${editions.map(b => `<div><dt><a href="#/b/${esc(b.id)}">${esc(b.name)}</a></dt>
        <dd>${esc(b.family)}</dd></div>`).join("")}</dl>
    </details>` : ""}
    <dl class="defs dates">
      <div><dt><a href="#/area/all?h=all&amp;lens=followup">Benchmarks with a result to check</a></dt><dd>${num(q.follow_up)}</dd></div>
    </dl>
    ${q.follow_up ? `<p class="p-s">These results need more evidence about the task set or run conditions.</p>` : ""}
  </section>`;
}

export function renderAbout(app, q) {
  const f = D.meta.funnel, src = D.meta.sources || {};
  const pick = q.step || "";
  const spine = [
    { id: "screen", label: "All entries", count: f.benchmarks + (f.children || 0) },
    { id: "resolve", label: "Main entries", count: f.benchmarks },
    { id: "facts", label: "Reviewed", count: f.included + f.excluded },
    { id: "priority", label: "Main candidates", count: f.included },
  ].map((x) => ({ ...x, cls: "src" }));
  const side = [{ id: "versions", from: "screen", label: "Linked versions", count: f.children || 0, cls: "quiet" },
    { id: "queue", from: "resolve", label: "First review due", count: f.waiting, cls: "quiet" },
    { id: "unreadable", from: "resolve", label: "Insufficient sources", count: f.unreadable, cls: "quiet" },
    { id: "excluded", from: "facts", label: "Excluded", count: f.excluded, cls: "quiet" }];
  const judges = (D.meta.judges || []).filter((j) => j.task === "profile" && j.model);
  const snaps = Object.entries(src.leaderboard_snapshots || {}).sort((a, b) => String(b[1]).localeCompare(String(a[1])));

  app.innerHTML = `<div class="page">
    <header class="hero sm">
      <div class="aurora" aria-hidden="true"></div>
      <h1><span class="h-a">How bench-pool works</span>
      <span class="h-b">Each day, bench-pool looks for new benchmarks, checks the evidence and suggests candidates for Harbor.</span></h1>
    </header>
    <section class="panel flowp sheen"><div class="flowwrap" id="flow">${flowChart(spine, side, { sel: pick, label: "The daily run", nodeW: 164 })}</div>
      <ol class="steps" id="steps">${STEPS.map(([id, t, d], i) => `<li data-step="${id}" class="${pick === id ? "on" : ""}"><b>${i + 1}. ${t}</b><span>${d}</span></li>`).join("")}</ol>
    </section>
    <div class="about-grid">
      <section class="panel sheen" data-explain="facts"><h2>Candidate selection</h2>
        <blockquote class="pull">“Would someone other than the authors care about this benchmark and want it in the index?”</blockquote>
        <p><a href="#/?stage=candidates">${plural(f.included, "main candidate")}</a> · <a href="#/?stage=linked">${plural(f.children || 0, "linked version")}</a></p>
        <p>The first pass looks for a useful contribution across a range of domains. Missing information and unavailable scores carry no penalty.</p>
        <p>Domains describe the skill being measured. For older records, we infer subdomains from task descriptions and leave unclear cases unassigned.</p>
        <p>For an adapter suggestion we need a selected three- or four-star entry, access to tasks and documented grading. We check existing work on the Adapter List and in Harbor first.</p>
        <p><a href="#/adapters?v=suggest">${plural(suggestions().length, "suggested adapter")}</a> · ${plural(D.adapter.suggested.length, "main entry", "main entries")} and ${plural(D.adapter.edition_suggestions?.length || 0, "version")}</p>
      </section>
      <section class="panel sheen" data-explain="priority"><h2>Sampling priority</h2>
        <p>Imagine drawing tasks before seeing which ones a model passed. Start at three stars if that sample would teach us something about the core work. Move up when strong systems still struggle with an important part of it, or down when useful cases require a special selection. There is no score cutoff or quota.</p>
        <dl class="defs">${LEVELS.map((lv) => `<div><dt><a href="#/?stage=${lv}">${levelChip(lv)}</a></dt><dd><b>${LEVEL[lv][2]}.</b> ${esc(LEVEL[lv][1])}</dd></div>`).join("")}
          <div><dt>Unrated</dt><dd><a href="#/?stage=unread">Review pending</a> or <a href="#/?stage=unrated">more evidence needed</a> to decide what to sample. A missing score alone does not prevent a rating.</dd></div></dl>
        <h2 data-explain="handoff">Edition choice</h2>
        <p>When two releases use the same tasks, we prefer the one with better grading. We keep distinct work from older editions, including different ways of interacting with the task. Each score stays with the edition that earned it. A series page links to its editions and does not enter the sampling pool.</p>
      </section>
      <section class="panel sheen" data-explain="results"><h2>How to read the results</h2>
        <p><b>Whole-task completion.</b> We compare systems on the main set for this edition, under its standard rules. If a system completes 36 of 40 tasks, its completion rate is 90%. We show the strongest comparable result we found.</p>
        <p><b>Published metrics.</b> Some benchmarks award partial credit or report a different measure. A mean of 9 out of 10 points could come from scoring 9 on every task. It tells us nothing on its own about how many tasks earned full credit. ↑ means higher is better and ↓ means lower is better.</p>
        <p><b>Saturation.</b> How much of the intended work can strong systems already do? We consider the metric, setup and date together. We distinguish when a model came out from when a result was reported. A missing result tells us little about difficulty.</p>
        <p><b>Model coverage.</b> We count the model labels in verified main-set results. When a release date comes from another leaderboard, we link to the matching label. Newer models may have no published result for this edition.</p>
        <dl class="defs plain">
          <div><dt>Tasks</dt><dd>Public, partly public, not released, or not stated, with a direct link.</dd></div>
          <div><dt>Verifier</dt><dd>Tests, state check, exact match, model judge, expert rubric, or human.</dd></div>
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
        ${judges.length ? `<p class="p-s">Profiled by ${judges.map((j) => `${brand(j.model)}${esc(j.model)} (${num(j.rows)})`).join(", ")}.</p>` : ""}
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
    if (id === "versions") { location.hash = "#/?stage=linked"; return; }
    if (["queue", "unreadable", "excluded"].includes(id)) {
      location.hash = `#/area/all?queue=${id === "queue" ? "not_profiled" : id}&h=all`;
      return;
    }
    pickStep(id);
  }
  flow.addEventListener("click", selectNode);
  bindFlowKeys(flow, selectNode);
  steps.addEventListener("mouseover", (e) => { const li = e.target.closest("li"); if (li) pickStep(li.dataset.step); });
  const target = [...app.querySelectorAll("[data-explain]")].find(el => el.dataset.explain === pick);
  if (target) requestAnimationFrame(() => {
    target.scrollIntoView({ block: "start" });
    target.classList.add("explain-focus");
  });
  bindSheen(app);
}
