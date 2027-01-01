import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

globalThis.location = { search: "" };
const { D, applyReviews, load, suggestions } = await import("../web/js/data.js");
const { selectionSteps } = await import("../web/js/selection.js");

test("live priority changes agree with the daily export, including restore and snapshot fallback", async (t) => {
  const tmp = mkdtempSync(join(tmpdir(), "bench-pool-priority-"));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const state = join(tmp, "state"), out = join(tmp, "web");
  cpSync(new URL("./fixtures/state/", import.meta.url), state, { recursive: true });
  const profiles = join(state, "profiles.jsonl");
  const rows = readFileSync(profiles, "utf8").trimEnd().split("\n").map(line => JSON.parse(line));
  rows.find(r => r.id === "bp-000017").best_reported = {
    score: 35, scale: 100, metric: "task pass rate", measure: "task_success", unit: "percent",
    direction: "higher_is_better", scope: "overall", primary: true, setting: "standard_agent",
    protocol: "one attempt", agent: "Agent", model: "Model", source: "paper",
    url: "https://example.org/paper", quote: "The agent passed 35% of the tasks.",
  };
  writeFileSync(profiles, rows.map(r => JSON.stringify(r)).join("\n") + "\n");
  const args = ["--state-dir", state, "--today", "2026-12-05"];
  const run = (stage, ...flags) => execFileSync("python3", ["-m", "bp", stage, ...args, ...flags]);
  run("priority", "--out", join(state, "priority.jsonl"));
  const priorities = join(state, "priority.jsonl");
  const automatic = { "bp-000017": "high", "bp-000019": "medium", "bp-000004": "critical" };
  const initial = readFileSync(priorities, "utf8").trimEnd().split("\n").map(line => JSON.parse(line));
  for (const row of initial) row.level = automatic[row.id] ?? null;
  writeFileSync(priorities, initial.map(row => JSON.stringify(row)).join("\n") + "\n");
  const build = () => run("export", "--out-dir", out);
  const read = (name) => JSON.parse(readFileSync(join(out, name), "utf8"));
  t.mock.method(globalThis, "fetch", async (url) => ({ ok: true, json: async () => read(url.split("/").at(-1)) }));

  const manual = (from, to) => ({ mode: "manual", from, to, actor: "reviewer", reason: "Reviewed", at: "2026-12-05T00:00:00Z" });
  const history = {
    "bp-000019": [manual("medium", "critical")],
    "bp-000017": [manual("high", "low")],
    "bp-000004": [manual("critical", "low")],
    "bp-000008": [manual("medium", "critical")],
    "bp-000015": [manual("medium", "critical")], // a child, without an automatic level
  };
  function compare() {
    const candidates = read("candidates.json");
    assert.deepEqual(D.candidates.map((c) => c.id), candidates.map((c) => c.id));
    for (const [i, c] of candidates.entries()) {
      const live = D.cand.get(c.id);
      assert.equal(D.rank.get(c.id), i);
      assert.equal(live.level, c.level);
      assert.equal(live.auto_level, "auto_level" in c ? c.auto_level : c.level);
      assert.deepEqual(live.manual_review, c.manual_review);
      assert.deepEqual(live.reasons, c.reasons);
    }
    for (const b of read("index.json")) {
      assert.equal(D.byId.get(b.id).level, b.level);
      assert.equal(D.byId.get(b.id).auto_level, b.auto_level);
    }
    assert.deepEqual(D.areas, read("areas.json"));
    assert.deepEqual(D.meta.funnel.levels, read("meta.json").funnel.levels);
    assert.equal(D.meta.funnel.unrated, read("meta.json").funnel.unrated);
    assert.equal(D.meta.research_review.unresolved, selectionSteps()[1].groups.find(g => g.key === "unrated").rows.length);
    assert.deepEqual(D.fresh, read("new.json"));
    assert.deepEqual(D.adapter, read("adapter.json"));
    const steps = selectionSteps();
    const ids = rows => rows.map(b => b.id).sort();
    for (const step of steps) {
      assert.deepEqual(ids(step.groups.flatMap(g => g.rows)), ids(step.rows), step.key);
      assert.equal(new Set(ids(step.rows)).size, step.rows.length, step.key);
    }
    const [review, priority, editions, next] = steps;
    assert.deepEqual(ids(review.rows), ids(D.index.filter(b => !b.parent)));
    assert.deepEqual(ids(priority.rows), ids(D.index.filter(b => (b.state === "candidate" && !b.series_only) || (b.parent && b.next_step))));
    assert.deepEqual(ids(review.unassessed), ids(D.index.filter(b => b.parent && !b.next_step)));
    assert.deepEqual(ids(editions.rows), ids(priority.rows.filter(r => ["critical", "high"].includes(r.level))));
    assert.deepEqual(ids(next.rows), ids(editions.groups.find(g => g.key === "selected").rows));
    assert.deepEqual(ids(next.groups.find(g => g.key === "adapt").rows), ids(suggestions()));
  }

  build();
  await load();
  assert.ok(D.meta.snapshot_id);
  assert.equal(D.cand.get("bp-000017").scorePct, 35);
  assert.equal(D.cand.get("bp-000018").scorePct, null);
  assert.equal(applyReviews(history), true);
  assert.equal(D.cand.get("bp-000008").level, null);
  assert.equal(D.cand.get("bp-000008").manual_review, undefined);
  assert.equal(applyReviews(structuredClone(history)), false);
  writeFileSync(join(tmp, "priority-reviews.json"), JSON.stringify(history));
  build();
  compare();
  const suggested = D.adapter.suggested.map((c) => c.id);
  assert.ok(suggested.includes("bp-000019"));       // promoted into Suggested
  assert.ok(!suggested.includes("bp-000017"));      // demoted out of Suggested
  assert.ok(!suggested.includes("bp-000008"));      // already on the team's sheet
  assert.equal(D.byId.get("bp-000015").level, undefined);

  await load(); // This site's published snapshot already includes the reviews.
  const reset = { ...history, "bp-000019": [...history["bp-000019"], { mode: "automatic", from: "critical", to: "low" }] };
  applyReviews(reset);
  assert.equal(D.cand.get("bp-000019").level, "medium"); // latest automatic grade wins
  applyReviews({});
  assert.equal(D.cand.get("bp-000017").level, "high");
  applyReviews(null);
  compare();

  const remaining = readFileSync(priorities, "utf8").trimEnd().split("\n")
    .filter((line) => JSON.parse(line).id !== "bp-000019");
  writeFileSync(priorities, remaining.join("\n") + "\n");
  build();
  await load();
  applyReviews(history);
  assert.equal(D.cand.get("bp-000019").level, null);
  assert.equal(D.cand.get("bp-000019").manual_review, undefined);
});

test("changing one edition updates sampling and suggestions without changing its family", () => {
  const family = { id: "f", state: "candidate", series_only: true };
  const edition = { id: "v", state: "child", parent: "f", level: "high", auto_level: "high",
    next_step: "adapt", can_suggest: true };
  const peer = { ...edition, id: "v2", level: "low", auto_level: "low" };
  const index = [family, edition, peer];
  Object.assign(D, {
    candidates: [family], index, cand: new Map([["f", family]]), byId: new Map(index.map(b => [b.id, b])),
    areas: [], fresh: { last_7: [], last_30: [] }, meta: { funnel: {} },
    adapter: { rows: [], harbor_format: [], suggested: [], edition_suggestions: [edition] },
  });
  const manual = { mode: "manual", to: "medium", at: "2026-01-01" };
  assert.ok(applyReviews({ v: [manual] }));
  assert.equal(edition.level, "medium");
  assert.equal(edition.manual_review, manual);
  assert.equal(family.level, undefined);
  assert.equal(peer.level, "low");
  assert.equal(selectionSteps()[2].rows.length, 0);
  assert.deepEqual(suggestions(), []);
  assert.ok(applyReviews({ v: [manual, { mode: "automatic" }] }));
  assert.equal(edition.level, "high");
  assert.equal(edition.manual_review, undefined);
  assert.deepEqual(suggestions().map(b => b.id), ["v"]);
});

test("manual ratings never hide eligible editions behind a deferred one", () => {
  const preferred = { id: "p", parent: "f", level: "critical", auto_level: "critical", next_step: "ready" };
  const duplicate = id => ({ id, parent: "f", level: "high", auto_level: "high", next_step: "duplicate",
    sampling: { sample: "p", options: ["p", "a", "b"], own_step: "adapt" } });
  const index = [preferred, duplicate("a"), duplicate("b")];
  Object.assign(D, {
    candidates: [], index, cand: new Map(), byId: new Map(index.map(b => [b.id, b])),
    areas: [], fresh: { last_7: [], last_30: [] }, meta: { funnel: {} },
    adapter: { rows: [], harbor_format: [], suggested: [], edition_suggestions: [] },
  });
  const demote = [{ mode: "manual", to: "medium", at: "2026-01-01" }];
  applyReviews({ p: demote });
  assert.deepEqual(suggestions().map(v => v.id), ["a"]);
  assert.equal(index[2].sampling.sample, "a");
  applyReviews({ p: demote, a: demote });
  assert.deepEqual(suggestions().map(v => v.id), ["b"]);
  applyReviews({});
  assert.deepEqual(selectionSteps()[3].rows.map(v => v.id), ["p"]);
  assert.deepEqual(suggestions(), []);
});

test("entries without an edition decision remain pending, separate from published suggestions", () => {
  const candidates = [{ id: "a", level: "critical" }, { id: "b", level: "high" }, { id: "c", level: "low" }];
  const data = { candidates, index: candidates.map(c => ({ ...c, state: "candidate" })) };
  const [, , editions] = selectionSteps(data);
  assert.ok(editions.awaiting);
  assert.deepEqual(editions.groups.find(g => g.key === "pending").rows.map(b => b.id), ["a", "b"]);
  candidates[0].next_step = "ready";
  const [, , mixed, next] = selectionSteps(data);
  assert.equal(mixed.awaiting, false);
  assert.deepEqual(next.rows.map(b => b.id), ["a"]);
  assert.deepEqual(mixed.groups.find(g => g.key === "pending").rows.map(b => b.id), ["b"]);
});

test("a version can represent a main candidate, while access and grading remain separate decisions", () => {
  const main = [
    { id: "a", state: "candidate", level: "high", route: "duplicate", sampling: { sample: "a2" } },
    { id: "b", state: "candidate", level: "critical", route: "access" },
    { id: "c", state: "candidate", level: "high", route: "adapt" },
    { id: "d", state: "candidate", level: null, route: "unrated" },
    { id: "e", state: "candidate", level: "critical", route: "undecided" },
    { id: "f", state: "candidate", level: "high", route: "covered" },
    { id: "series", state: "candidate", series_only: true },
  ];
  const versions = [
    { id: "a2", parent: "a", level: "high", route: "adapt", sampling: { sample: "a2" } },
    { id: "a3", parent: "a", level: "critical", route: "grading" },
    { id: "b2", parent: "b", level: "medium", route: "targeted" },
    { id: "c2", parent: "series", level: "low", route: "defer" },
    { id: "c3", parent: "c", route: "unread" },
  ];
  const raw = ({ route, ...b }) => ({ ...b, next_step: route, needs_evidence: route === "unrated" });
  const data = {
    candidates: main.map(raw),
    index: [...main.map(raw), ...versions.map(raw), { id: "g", state: "excluded" }, { id: "g2", parent: "g" }],
  };
  const steps = selectionSteps(data);
  const group = key => steps.flatMap(s => s.groups).find(g => g.key === key).rows.map(b => b.id);
  assert.deepEqual(steps.map(s => s.rows.length), [8, 11, 7, 5]);
  assert.equal(steps[0].linked.length, 6);
  assert.deepEqual(steps[0].unassessed.map(b => b.id), ["g2"]);
  assert.deepEqual(group("main"), ["a", "b", "c", "d", "e", "f"]);
  assert.deepEqual(group("series"), ["series"]);
  assert.deepEqual(group("unrated"), ["d"]);
  assert.deepEqual(group("unread"), ["c3"]);
  assert.deepEqual(group("adapt"), ["c", "a2"]);
  assert.deepEqual(group("selected"), ["b", "c", "f", "a2", "a3"]);
  for (const step of steps) {
    const ids = rows => rows.map(b => b.id).sort();
    assert.deepEqual(ids(step.groups.flatMap(g => g.rows)), ids(step.rows), step.key);
  }
});
