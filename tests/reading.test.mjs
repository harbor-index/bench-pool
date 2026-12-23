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
  assert.match(summary, /73%.*Agent A \+ Model A.*href="https:\/\/example\.org\/report".*release report.*5 Apr 2026/);
  assert.match(summary, /Version<\/span> v2 · one attempt/);
  assert.match(results, /\(5\).*0\.73.*Model A scored 0\.73\..*61%.*Example Board.*99%.*Nonstandard protocol.*95%.*Result pending review/s);
  assert.match(results, /93%.*Insufficient evidence for comparison/s);
  assert.match(results, /Original unit<\/span> score.*https:\/\/example\.org\/protocol.*Evaluation protocol/s);
  assert.equal(rows[0].score, 99);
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
  D.meta = {};
});

test("a family page displays a named edition without inheriting its score", () => {
  D.areaName = new Map();
  D.children = new Map([["parent", [{ id: "trial", name: "Trial 2" }]]]);
  const children = [{ id: "trial", name: "Trial 2", tasks_count: 60, level: "high",
    tasks: "public", edition: { kind: "revision" }, score_pct: 84 }];
  const parent = { id: "parent", name: "Trial", level: "medium", children };
  D.cand = new Map([["parent", parent]]);
  const html = renderCandidate(parent, true);
  assert.match(html, /href="#\/b\/trial".*Trial 2.*Revised evaluation.*60 tasks.*84%/s);
  assert.match(html, /No score extracted/);
  assert.equal(parent.scorePct, undefined);
});
