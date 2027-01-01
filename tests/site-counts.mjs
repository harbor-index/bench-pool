import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

globalThis.location = { search: "" };
globalThis.matchMedia = () => ({ matches: true });
const { D, candidatesIn, levelCounts, load, queueIn, suggestions } = await import("../web/js/data.js");
const { renderNew } = await import("../web/js/fresh.js");
const { selectionSteps } = await import("../web/js/selection.js");
const { levelChip, matchesName } = await import("../web/js/util.js");

test("priority stars keep the four existing levels and leave unranked rows blank", () => {
  for (const [key, n] of Object.entries({ critical: 4, high: 3, medium: 2, low: 1 })) {
    const chip = levelChip(key);
    assert.ok(chip.includes(`aria-label="Priority · ${n} star${n === 1 ? "" : "s"}"`));
    assert.ok(chip.includes(`>${"★".repeat(n)}</span>`));
  }
  assert.equal(levelChip(null), "");
});

test("name filters accept the same punctuation and casing variants as search", () => {
  for (const q of ["swesweep", "Swe Sweep", "SWE-sweep", "sWe_sWeEp"]) {
    assert.equal(matchesName("SWE-sweep", q), true);
  }
  assert.equal(matchesName("SWE-sweep", "sweepbench"), false);
  assert.equal(matchesName("SWE-sweep", "-"), false);
});

test("exported totals agree with the Index, review queue and arrival charts", async t => {
  t.mock.method(globalThis, "fetch", async path => ({
    ok: true, json: async () => JSON.parse(readFileSync(new URL("../web/" + path, import.meta.url), "utf8")),
  }));
  let summary;
  await load(() => {
    summary = [D.meta.funnel.included, D.adapter.suggested.length];
  });
  assert.deepEqual(summary, [D.candidates.length, D.candidates.filter(
    c => c.can_suggest && ["critical", "high"].includes(c.level)
  ).length]);
  const picks = suggestions();
  const [, , editions, next] = selectionSteps();
  const ids = rows => rows.map(r => r.id).sort();
  assert.deepEqual(ids(editions.groups.flatMap(g => g.rows)), ids(editions.rows));
  const selected = new Set(ids(next.rows));
  for (const entry of editions.groups.find(g => g.key === "duplicate").rows) {
    assert.ok(selected.has(entry.sampling.sample), `${entry.id} points outside routine sampling`);
  }
  if (!editions.awaiting) {
    assert.deepEqual(ids(next.groups.find(g => g.key === "adapt").rows), ids(picks));
  }
  assert.equal(new Set(picks.map(p => p.id)).size, picks.length);
  for (const pick of picks) {
    const row = D.byId.get(pick.id);
    assert.equal(pick.level, row.level);
    assert.equal(pick.parent, row.parent);
    if (pick.sampling) assert.equal(pick.sampling.sample, pick.id);
  }

  const f = D.meta.funnel;
  const scoreReview = D.meta.score_review;
  if (scoreReview) {
    assert.equal(scoreReview.queued, Object.values(scoreReview.items).reduce((sum, item) => sum + item.rows, 0));
    assert.equal(scoreReview.follow_up, D.candidates.filter(c => c.follow_up).length);
    for (const id of Object.keys(scoreReview.items)) assert.ok(D.byId.has(id));
    for (const item of D.meta.edition_review) {
      const child = D.byId.get(item.id);
      assert.equal(item.name, child.name);
      assert.equal(item.family, D.byId.get(child.parent).name);
    }
    assert.equal(D.meta.report_review.queued, D.meta.report_review.items.length);
  }
  assert.equal(f.included, D.candidates.length);
  assert.equal(f.benchmarks, f.included + f.waiting + f.unreadable + f.excluded);
  assert.equal(D.index.length, f.benchmarks + f.children);
  for (const [state, count] of Object.entries({ candidate: f.included, not_profiled: f.waiting,
    unreadable: f.unreadable, excluded: f.excluded, child: f.children })) {
    assert.equal(D.index.filter(row => row.state === state).length, count);
  }
  assert.deepEqual(f.levels, levelCounts(D.candidates));
  assert.equal(f.unrated ?? 0, D.candidates.filter(c => !c.level && !c.series_only).length);
  assert.equal(f.series ?? 0, D.candidates.filter(c => c.series_only).length);
  assert.equal(f.included, Object.values(f.levels).reduce((sum, n) => sum + n, 0) + (f.unrated ?? 0) + (f.series ?? 0));
  assert.equal(f.included, D.areas.reduce((sum, a) => sum + a.candidates, 0));
  for (const a of D.areas) {
    const rows = candidatesIn(String(a.area ?? "none"));
    assert.equal(a.candidates, rows.length);
    assert.deepEqual(a.levels, levelCounts(rows));
    assert.equal(a.benchmarks, a.sub_counts.reduce((sum, s) => sum + s.benchmarks, 0));
    for (const s of a.sub_counts) {
      assert.equal(s.candidates, rows.filter(r => r.sub === s.sub).length);
    }
  }
  const queue = queueIn("all");
  assert.equal(queue.length, f.waiting + f.unreadable + f.excluded);
  assert.equal(queue.filter(b => b.state === "not_profiled").length, f.waiting);

  assert.equal(D.adapter.counts.rows, D.adapter.rows.length);
  assert.equal(D.adapter.mismatches.length, D.currentAdapters.filter(r => r.mismatch).length);
  assert.equal(D.currentAdapters.length, D.adapter.rows.filter(row => !row.superseded).length);
  for (const row of D.currentAdapters) {
    if (!row.benchmark) continue;
    assert.ok(D.byId.has(row.benchmark));
    if (row.parent) assert.equal(D.byId.get(row.benchmark).parent, row.parent);
    if (row.current !== undefined) assert.equal(D.adapterRows.get(row.benchmark)[0], row);
  }
  assert.equal(new Set(D.adapter.harbor_format.map(r => r.id)).size, D.adapter.harbor_format.length);

  const app = { querySelectorAll: () => [], querySelector: () => ({ addEventListener() {} }) };
  for (const range of ["7", "30"]) {
    renderNew(app, { range });
    const bars = [...app.innerHTML.matchAll(/class="dbar on" data-day="[^"]+" data-n="(\d+)"/g)];
    assert.equal(bars.length, Number(range));
    assert.equal(bars.reduce((sum, m) => sum + Number(m[1]), 0), D.fresh["last_" + range].length);
  }
});
