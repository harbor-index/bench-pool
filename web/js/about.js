/* About: interactive proportional pipeline with linked highlighting between flow nodes and steps. */
import { D } from "./data.js";
import { flowChart } from "./flow.js";
import { esc, num, date, LEVELS, LEVEL, levelChip, harborChip, satMeter, bindSheen } from "./util.js";

const STEPS = [
  ["collect", "Collect", "Benchmark Radar, arXiv, Hugging Face, GitHub and lab blogs are read every day, alongside the Adapter List and Harbor registry & Hub."],
  ["resolve", "One record per benchmark", "Mentions of the same benchmark merge under one permanent id. Versions, subsets and ports sit under their parent."],
  ["screen", "First cut", "A model asks one loose question: would someone other than the authors care about this benchmark? Attention never excludes a benchmark."],
  ["facts", "Facts", "A model reads the paper and README and extracts structured facts, each backed by a verbatim quote. Unquoted claims stay not stated."],
  ["priority", "Priority", "Deterministic rules assign Critical / High / Medium / Low with checkable reasons: model cards, leaderboards, attention, headroom, readiness, domain gaps."],
  ["handoff", "Hand-off", "Candidates are matched against the Adapter List and Harbor. Unlisted Critical & High candidates flow into Suggested to adapt."],
];

export function renderAbout(app, q) {
  const f = D.meta.funnel, src = D.meta.sources || {};
  const pick = q.step || "";
  const spine = [
    { id: "collect", label: "Collect", count: f.candidates || 0, note: "items" },
    { id: "resolve", label: "Merged records", count: f.benchmarks + (f.children || 0), note: "" },
    { id: "screen", label: "First cut", count: f.benchmarks, note: "kept" },
    { id: "facts", label: "Facts read", count: f.profiled, note: "read" },
    { id: "priority", label: "Priority", count: f.included, note: "candidates" },
    { id: "handoff", label: "Hand-off", count: D.adapter.suggested.length, note: "suggested" },
  ].map((x) => ({ ...x, cls: "src" }));
  const side = [{ id: "queue", from: "facts", label: "Waiting to be read", count: f.benchmarks - f.profiled, cls: "quiet" }];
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
        <p>The cut looks for a highlight, not flaws, and keeps domains diverse. “Not stated” and “no score yet” are ordinary values and never count against a benchmark.</p>
      </section>
      <section class="panel sheen"><h2>Priority levels</h2>
        <dl class="defs">${LEVELS.map((lv) => `<div><dt>${levelChip(lv)}</dt><dd>${esc(LEVEL[lv][1])}.</dd></div>`).join("")}</dl>
      </section>
      <section class="panel sheen"><h2>Fact dictionary</h2>
        <dl class="defs plain">
          <div><dt>Tasks</dt><dd>Public, partly public, not released, or not stated, with a direct link.</dd></div>
          <div><dt>Verifier</dt><dd>Tests, state check, exact match, model judge, expert rubric, or human.</dd></div>
          <div><dt>Saturation</dt><dd class="keys">${[["No (<20)", "under 20%"], ["Somewhat (20-50)", "20–50%"], ["Almost (50-80)", "50–80%"], ["Yes (>80)", "above 80%"], ["Unknown", "no score yet"]].map(([k, t]) => `<span>${satMeter(k)}<em>${t}</em></span>`).join("")}</dd></div>
          <div><dt>Harbor</dt><dd class="keys">${[["registry", "registry, Hub or merged"], ["adapter_working", "working or under review"], ["authors_harbor", "authors release Harbor format"], ["listed", "on Adapter List, not started"], ["none", "not yet"]].map(([k, t]) => `<span>${harborChip(k)}<em>${t}</em></span>`).join("")}</dd></div>
        </dl>
      </section>
      <section class="panel sheen"><h2>Sources &amp; freshness</h2>
        <dl class="defs dates">
          <div><dt>Model cards &amp; scores</dt><dd>${esc(date(src.model_cards) || "—")}</dd></div>
          <div><dt>Adapter List</dt><dd>${esc(date(src.adapter_list) || "—")}</dd></div>
          <div><dt>Harbor registry &amp; Hub</dt><dd>${esc(date(src.harbor) || "—")}</dd></div>
          <div><dt>Stars &amp; citations</dt><dd>${esc(date(src.signals) || "—")}</dd></div>
          ${snaps.map(([s, d]) => `<div><dt>${esc(s)}</dt><dd>${esc(date(d))}</dd></div>`).join("")}
        </dl>
        ${judges.length ? `<p class="p-s">Profiled by ${judges.map((j) => `${esc(j.model)} (${num(j.rows)})`).join(", ")}.</p>` : ""}
      </section>
    </div>
  </div>`;

  const steps = app.querySelector("#steps"), flow = app.querySelector("#flow");
  const pickStep = (id) => {
    steps.querySelectorAll("li").forEach((li) => li.classList.toggle("on", li.dataset.step === id));
    flow.querySelectorAll("[data-node]").forEach((g) => g.classList.toggle("sel", g.dataset.node === id));
  };
  flow.addEventListener("click", (e) => { const g = e.target.closest("[data-node]"); if (!g) return; if (g.dataset.node === "queue") { location.hash = "#/area/all?queue=1&h=all"; return; } pickStep(g.dataset.node); });
  steps.addEventListener("mouseover", (e) => { const li = e.target.closest("li"); if (li) pickStep(li.dataset.step); });
  bindSheen(app);
}
