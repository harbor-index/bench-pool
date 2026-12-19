import test from "node:test";
import assert from "node:assert/strict";
globalThis.location = { search: "" };
const { queueGroups, statusStrip } = await import("../web/js/reading.js");
const { D } = await import("../web/js/data.js");
const { indexCsv } = await import("../web/js/index-view.js");
const { renderCandidate, renderOther } = await import("../web/js/bench.js");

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

test("review queues use the same subdomain and bilingual search as candidates", () => {
  D.areaOf = new Map([["11", {name: "Language & Communication", name_zh: "语言与沟通", subs_zh: {Dialogue: "对话"}}]]);
  const b = {area: 11, name: "MT-Bench", state: "not_profiled", sub: "Dialogue"};
  const rows = [b, {...b, sub: null}];
  assert.deepEqual(queueGroups(rows, "all", "对话").not_profiled, [b]);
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
