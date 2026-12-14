import test from "node:test";
import assert from "node:assert/strict";
globalThis.location = { search: "" };
const { queueGroups, statusStrip } = await import("../web/js/reading.js");

test("review groups partition the filtered queue and each counter opens its own group", () => {
  const rows = ["not_profiled", "excluded", "unreadable", "candidate", "child"].map(state => ({state, name: "Alpha"}));
  rows.push({name: "Alpha", state: "not_profiled", harbor: "hub"}, {name: "Beta", state: "excluded"});
  const groups = queueGroups(rows, "not", "ALP");
  for (const [k, v] of Object.entries(groups)) assert.deepEqual(v.map(r => r.state), [k]);
  assert.equal(queueGroups(rows, "all", "").not_profiled.length, 2);
  const html = statusStrip({candidate: 1, not_profiled: 2, unreadable: 3, excluded: 4}, "excluded");
  assert.match(html, /data-stage="excluded" aria-pressed="true"><span>Excluded<\/span><b>4<\/b>/);
});
