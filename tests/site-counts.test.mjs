import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

globalThis.location = { search: "" };
globalThis.matchMedia = () => ({ matches: true });
const { D, candidatesIn, levelCounts, load, queueIn } = await import("../web/js/data.js");
const { renderNew } = await import("../web/js/fresh.js");
const { matchesName } = await import("../web/js/util.js");

test("name filters accept the same punctuation and casing variants as search", () => {
  for (const q of ["swesweep", "Swe Sweep", "SWE-sweep", "sWe_sWeEp"]) {
    assert.equal(matchesName("SWE-sweep", q), true);
  }
  assert.equal(matchesName("SWE-sweep", "sweepbench"), false);
  assert.equal(matchesName("SWE-sweep", "-"), false);
});

test("published totals agree with the Index, review queue and arrival charts", async t => {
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

  const f = D.meta.funnel;
  assert.equal(f.included, D.candidates.length);
  assert.equal(f.benchmarks, f.included + f.pending + f.unreadable + f.excluded);
  assert.equal(D.index.length, f.benchmarks + f.children);
  for (const [state, count] of Object.entries({ candidate: f.included, not_profiled: f.pending,
    unreadable: f.unreadable, excluded: f.excluded, child: f.children })) {
    assert.equal(D.index.filter(row => row.state === state).length, count);
  }
  assert.deepEqual(f.levels, levelCounts(D.candidates));
  assert.equal(f.included, Object.values(f.levels).reduce((sum, n) => sum + n, 0));
  assert.equal(f.included, D.areas.reduce((sum, a) => sum + a.candidates, 0));
  for (const a of D.areas) {
    const rows = candidatesIn(String(a.area ?? "none"));
    assert.equal(a.candidates, rows.length);
    assert.deepEqual(a.levels, levelCounts(rows));
  }
  const queue = queueIn("all");
  assert.equal(queue.length, f.pending);
  assert.ok(queue.every(b => b.state === "not_profiled"));

  const app = { querySelector: () => ({ addEventListener() {} }) };
  for (const range of ["7", "30"]) {
    renderNew(app, { range });
    const bars = [...app.innerHTML.matchAll(/class="dbar on" data-day="[^"]+" data-n="(\d+)"/g)];
    assert.equal(bars.length, Number(range));
    assert.equal(bars.reduce((sum, m) => sum + Number(m[1]), 0), D.fresh["last_" + range].length);
  }
});
