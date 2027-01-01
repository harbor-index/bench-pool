import test from "node:test";
import assert from "node:assert/strict";
globalThis.location = { search: "" };
const { queueGroups, statusStrip } = await import("../web/js/reading.js");
const { D } = await import("../web/js/data.js");
const { indexCsv } = await import("../web/js/index-view.js");
const { renderCandidate, renderOther } = await import("../web/js/bench.js");
const { matchesAdapter } = await import("../web/js/adapters.js");

test("adapter search accepts the displayed PR and the source link without prefix collisions", () => {
  const url = "https://github.com/harbor-index/adapters/pull/76";
  const row = { pr_states: [{ url }], listed_prs: ["https://github.com/harbor-framework/harbor/pull/834"] };
  for (const q of [url, "#76", "index#76", "harbor-index/adapters#76", "harbor#834"]) {
    assert.ok(matchesAdapter(row, q));
  }
  assert.equal(matchesAdapter(row, "#7"), false);
  assert.equal(matchesAdapter(row, "adapters#76"), false);
});

test("sampling links to the selected edition separately from the cited priority", () => {
  D.areaName = new Map();
  D.children = new Map();
  D.byId = new Map([["b", { name: "Beta" }]]);
  const quote = { quote: "One attempt per task", urls: ["https://example.org/protocol"] };
  const verification = { stars: 3, note: "Useful comparison.", evidence: { results: quote } };
  const sampling = { sample: "b", reason: "Beta fixes two grading errors." };
  const html = renderCandidate({ id: "a", name: "Alpha", level: "high", sampling, verification, reasons: [verification.note] }, true);
  assert.equal(html.split(verification.note).length, 2);
  assert.match(html, /Reported findings.*One attempt per task.*example\.org\/protocol/);
  assert.match(html, /Edition choice.*Use <a href="#\/b\/b">Beta.*Beta fixes two grading errors/s);
  assert.doesNotMatch(html, /<summary>Limitations|undefined/);
  const deferred = renderCandidate({ id: "a", name: "Alpha", level: "medium", sampling, verification, reasons: [] }, true);
  assert.doesNotMatch(deferred, /Edition choice|Representative edition/);
});

test("the best recorded score links to its dated source and keeps all raw results available", () => {
  D.areaName = new Map();
  D.children = new Map();
  const best = { source: "release report", url: "https://example.org/report", date: "2026-04-05",
    version: "v2", agent: "Agent A", model: "Model A", protocol: "one attempt", metric: "success rate",
    score: 0.73, unit: "fraction", pct: 73, quote: "Model A scored 0.73." };
  const rows = [
    { source: "model card", score: 99, unit: "percent", excluded: "nonstandard protocol" },
    { source: "leaderboard", board: "Example Board", score: 61, unit: "percent", raw_unit: "score", pct: 61,
      context_url: "https://example.org/protocol" },
    { source: "external", score: 95, unit: "percent", excluded: "unreviewed" },
    { source: "model card", score: 93, unit: "percent", excluded: "incomplete evidence" },
    best,
  ];
  const html = renderCandidate({ id: "a", name: "Alpha", level: "high", best, scorePct: 73, score_evidence: rows }, true);
  const [summary, results] = html.split("Reported results");
  assert.match(summary, /73%.*Agent A \+ <span class="brand-mark initials" aria-hidden="true">MA<\/span>Model A.*href="https:\/\/example\.org\/report".*release report.*5 Apr 2026/);
  assert.match(summary, /Version<\/span> v2 · one attempt/);
  assert.match(results, /\(5\).*0\.73.*Model A scored 0\.73\..*61%.*Example Board.*99%.*Nonstandard protocol.*95%.*Result pending review/s);
  assert.match(results, /93%.*Insufficient evidence for comparison/s);
  assert.match(results, /Original unit<\/span> score.*https:\/\/example\.org\/protocol.*Evaluation protocol/s);
  assert.equal(rows[0].score, 99);
});

test("evaluation text shows selected counts without altering version labels", async () => {
  const { evaluationText } = await import("../web/js/util.js");
  const text = "Build n12 scores tasks_count_id n3 items out of collection_count_id n8.";
  assert.equal(evaluationText(text, { tasks_count: 40, collection_count: 120 }),
    "Build n12 scores 40 items out of 120.");
});

test("filtered CSV separates priority from GitHub stars and keeps unknown subdomains empty", () => {
  D.areaName = new Map([["5", "Agents, Tools & Systems"]]);
  const item = { id: "a", area: 5, name: "Alpha", att: { cards: 0, stars: 700, cites: 5 } };
  const [header, candidate, waiting] = indexCsv([
    { ...item, sub: "Browser Use", domain_source: "inferred", level: "high" },
    { ...item, id: "b", state: "not_profiled", sub: null, domain_source: "screen" },
  ]).split("\n");
  assert.match(header, /state,domain_source,priority_stars$/);
  assert.match(candidate, /"Agents, Tools & Systems","Browser Use","high"/);
  assert.match(candidate, /"700","5","","","candidate","inferred","3"$/);
  assert.match(waiting, /"Agents, Tools & Systems","",""/);
  assert.match(waiting, /"not_profiled","screen",""$/);
});

test("a waiting dossier links to the missing subdomain and counts only pending reads", () => {
  const b = {id: "b", area: 5, name: "Alpha", state: "not_profiled", sub: null};
  D.areaName = new Map([["5", "Agents, Tools & Systems"]]);
  D.queue = new Map([["5", [b, {state: "unreadable"}, {state: "excluded"}]]]);
  D.children = new Map();
  D.adapter = {rows: []};
  const html = renderOther(b, {}, true);
  assert.match(html, /One of 1 waiting/);
  assert.match(html, /queue=not_profiled&amp;sub=No%20subdomain%20yet/);
});

test("review queues use the same subdomain and search as candidates", () => {
  D.areaOf = new Map([["11", {name: "Language & Communication"}]]);
  const b = {area: 11, name: "MT-Bench", state: "not_profiled", sub: "Dialogue"};
  const rows = [b, {...b, sub: null}];
  assert.deepEqual(queueGroups(rows, "all", "dialogue").not_profiled, [b]);
  assert.deepEqual(queueGroups(rows, "all", "language", "Dialogue").not_profiled, [b]);
  assert.deepEqual(queueGroups(rows, "all", "", "No subdomain yet").not_profiled, [rows[1]]);
});

test("review groups partition the filtered queue and each counter opens its own group", () => {
  const rows = ["not_profiled", "excluded", "unreadable", "candidate", "child"].map(state => ({state, name: "Alpha"}));
  rows.push({name: "Alpha", state: "not_profiled", harbor: "hub"}, {name: "Beta", state: "excluded"});
  const groups = queueGroups(rows, "not", "ALP");
  for (const [k, v] of Object.entries(groups)) assert.deepEqual(v.map(r => r.state), [k]);
  assert.equal(queueGroups(rows, "all", "").not_profiled.length, 2);
  const html = statusStrip({candidate: 1, not_profiled: 2, unreadable: 3, excluded: 4}, "excluded");
  assert.match(html, /data-stage="excluded" aria-pressed="true"><span>Excluded<\/span><b>4<\/b>/);
});

test("a higher unverified result stays separate from the score and its review queue", () => {
  D.areaName = new Map();
  D.children = new Map();
  D.meta = { score_review: { items: { a: { rows: 2 } } } };
  const best = { source: "leaderboard", board: "Harbor Hub", score: 71, unit: "percent", pct: 71,
    model: "Example", date: "2026-11-01", observed: "2026-12-01", trials: 210, denominator: 70 };
  const follow_up = { model: "Second model", pct: 85, url: "https://example.org/row", reason: "incomplete evidence" };
  const html = renderCandidate({ id: "a", level: "medium", name: "Demo", best, scorePct: 71, follow_up }, true);
  assert.match(html, /71%.*Submitted.*Checked.*210 trials.*70 tasks/s);
  assert.match(html, /2 results pending review.*Higher result to check.*85%.*Second model/s);
  assert.match(html, /Unconfirmed.*Excluded from the full-set comparison/s);
  D.meta = {};
});

test("a family page displays a named edition without inheriting its score", () => {
  D.areaName = new Map();
  D.children = new Map([["parent", [{ id: "first", name: "Unreviewed" }, { id: "trial", name: "Trial 2" }]]]);
  const children = [{ id: "trial", name: "Trial 2", tasks_count: 60, level: "high",
    tasks: "public", edition: { kind: "revision" }, score_pct: 84,
    best: { model: "Test model", agent: "Agent X" }, sampling: { sample: "trial", reason: "New work" } }];
  const parent = { id: "parent", name: "Trial", level: "medium", children };
  D.cand = new Map([["parent", parent]]);
  const html = renderCandidate(parent, true);
  assert.match(html, /href="#\/b\/trial".*Trial 2.*Revised evaluation.*60 scored units.*84%/s);
  assert.match(html, /Test model · Agent X.*Representative edition.*Unreviewed/s);
  assert.match(html, /No score extracted/);
  assert.equal(parent.scorePct, undefined);
});

test("scope separates the scored population from the collection and links the sources", () => {
  const html = renderCandidate({
    id: "sample", name: "Sample", evaluation: "Only the held-out split is scored.",
    tasks_count: 1, collection_count: 30, scope_sources: ["https://example.org/method"],
  }, true);
  assert.match(html, /1 scored unit · 30 in the collection.*href="https:\/\/example.org\/method"/);
  assert.doesNotMatch(html, /1 total/);
});

test("an unconfirmed edition explains its missing assessment", () => {
  D.areaName = new Map();
  D.byId = new Map([["family", { name: "Group" }]]);
  D.children = new Map();
  const html = renderOther({ id: "e", parent: "family", state: "child", name: "Group 2" },
    { unconfirmed: true, evaluation: "A public split." }, true);
  assert.match(html, /could not confirm a separate edition/);
  assert.match(html, /A public split/);
  assert.doesNotMatch(html, /Best full-set result/);
});

test("source checks never date an experiment or promote an unconfirmed result", () => {
  D.areaName = new Map();
  D.children = new Map();
  const best = { source: "paper", model: "Original", score: 29, unit: "count", pct: 80.555555,
    denominator: 36, metric: "tasks completed", observed: "2026-12-01" };
  const rows = [
    best, { ...best, score: 28, pct: 77.77777, model: "Later", date: "2024-11-22" },
    { ...best, score: 35, pct: null, model: "Unverified", date: "2026-11-30", excluded: "incomplete evidence" },
  ];
  const follow_up = { pct: 97.2222, model: "Unverified", reason: "incomplete evidence", detail: "Subset unclear." };
  const recent = { latest_result: rows[1], latest_model: { ...best, model: "New", model_released: "2026-12-20",
    run_source: "https://example.org/runs" } };
  const html = renderCandidate({ id: "a", name: "Alpha", best, scorePct: best.pct, score_evidence: rows, recent, follow_up }, true);
  assert.match(html, /Latest dated model release.*New.*Result date unavailable.*Model released 20 Dec 2026.*Run source/s);
  assert.match(html, /29\/36.*Original.*Result date unavailable.*Checked 1 Dec 2026.*80\.56%/s);
  assert.match(html, /best full-set result is undated.*Latest dated full-set result.*Later.*22 Nov 2024.*Higher result to check.*97\.22%.*Subset unclear/s);
  assert.doesNotMatch(html, /Reported<\/span> 1 Dec 2026|headroom|hgauge|saturation/i);
});

test("a confirmed edition keeps its own result gap and its own sampling priority", () => {
  D.areaName = new Map();
  D.children = new Map();
  D.byId = new Map([["a", { name: "Alpha", level: "critical", score_pct: 99 }]]);
  const html = renderOther({ id: "b", name: "Beta", parent: "a", state: "child" }, {
    edition: { name: "Second edition", kind: "revision", compared_to: "A", grading: "changed" },
    assessment: { id: "b", level: "medium", score_pct: null,
      follow_up: { pct: 87, model: "Example", reason: "incomplete evidence" },
      sampling: { sample: "a", reason: "Same tasks." } },
  }, true);
  assert.match(html, /Targeted sampling only/);
  assert.match(html, /Result to check.*87%.*Example.*Unconfirmed/s);
  assert.match(html, /Grading · changed/);
  assert.doesNotMatch(html, /99%|Priority · 4 stars|Higher result to check/);
});

test("other full evaluations remain separate from the primary result", () => {
  D.areaName = new Map();
  D.children = new Map();
  const main = { model: "First", pct: 42, unit: "percent", score: 42, population_name: "Main set" };
  const extra = { ...main, model: "Second", pct: 98, score: 98, population_name: "Private <test>" };
  const html = renderCandidate({ id: "a", name: "Alpha", level: "high", best: main, scorePct: 42,
    comparison_results: { private: extra } }, true);
  assert.match(html, /Best full-set result.*42%.*Main set.*Other evaluation sets \(1\).*98%.*Private &lt;test&gt;/s);
});

test("model release evidence stays separate from a dated run", () => {
  D.areaName = new Map();
  D.children = new Map();
  const best = { model: "First", score: 42, unit: "percent", model_released: "2026-03-21",
    release_source: "https://example.org/date" };
  const coverage = { labels: 3, dated: 1, releases: [
    { model: "First", released: best.model_released, url: best.release_source }] };
  const html = renderCandidate({ id: "a", name: "Demo", best, scorePct: 42, coverage }, true);
  assert.match(html, /Result date unavailable.*example\.org\/date.*Model released 21 Mar 2026/s);
  assert.match(html, /Model coverage · 1 of 3 model labels dated.*First ↗/s);
});

test("unconfirmed reports show their source without borrowing a version's score", () => {
  D.areaName = new Map();
  D.children = new Map();
  const report = { source: "model card", url: "https://example.org/card", version: "Initial", primary: true,
    score: 41, unit: "percent", setting: "unknown", excluded: "incomplete evidence", reason: "No attempt limit." };
  const html = renderCandidate({ id: "a", name: "Demo", score_evidence: [report, { ...report, score: 85, edition_id: "b" }],
    follow_up: { pct: 78, version: "unknown" }, table_sources: [{ url: "https://example.org/results", count: 2 }] }, true);
  assert.match(html, /No confirmed completion rate.*Published results with unconfirmed setup.*41%.*No attempt limit/s);
  assert.match(html, /Project leaderboard.*2 result files reviewed.*Version unconfirmed.*78%/s);
  assert.doesNotMatch(html.split("Reported results")[0], /85%|Best full-set result|Higher result/);
});

test("published metrics keep their units and scope without implying whole-task completion", () => {
  D.areaName = new Map();
  D.children = new Map();
  const reported = [{ score: 0.121, direction: "lower_is_better", model: "Model B",
    source: "paper", metric: "Mean loss", url: "https://example.org/loss", population_name: "Held-out sample" }];
  const populations = { main: { name: "Held-out sample", count: 19, protocol: "Average the loss over predictions." } };
  const verification = { stars: 2, saturation: "Mean loss cannot tell us how many predictions were correct." };
  const html = renderCandidate({ id: "a", name: "Alpha", level: "medium", reported, populations,
    verification, evaluation: "Held-out questions" }, true);
  assert.match(html, /No confirmed completion rate.*Mean loss cannot.*Published metrics.*0\.121.*Mean loss ↓.*example\.org\/loss/s);
  assert.match(html, /What earns credit.*Held-out sample.*19 scored units.*Average the loss/s);
  assert.doesNotMatch(html, /0\.121%|12\.1%|NaN|undefined|No score extracted/);
});
