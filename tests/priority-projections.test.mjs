import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

globalThis.location = { search: "" };
const { D, applyReviews, load } = await import("../web/js/data.js");

test("live priority changes agree with the daily export, including restore and snapshot fallback", async (t) => {
  const tmp = mkdtempSync(join(tmpdir(), "bench-pool-priority-"));
  t.after(() => rmSync(tmp, { recursive: true, force: true }));
  const state = join(tmp, "state"), out = join(tmp, "web");
  cpSync(new URL("./fixtures/state/", import.meta.url), state, { recursive: true });
  // Keep the manual demotion case: give the fixture documented execution traces.
  const profiles = join(state, "profiles.jsonl");
  const rows = readFileSync(profiles, "utf8").trimEnd().split("\n").map(line => JSON.parse(line));
  rows.find(r => r.id === "bp-000017").best_reported = {
    score: 35, scale: 100, metric: "task pass rate", measure: "task_success", unit: "percent",
    direction: "higher_is_better", scope: "overall", primary: true, setting: "standard_agent",
    protocol: "one attempt", agent: "Agent", model: "Model", source: "paper",
    url: "https://example.org/paper", quote: "The agent passed 35% of the tasks.",
  };
  const sweep = rows.find(r => r.id === "bp-000017");
  sweep.release.trajectories = "yes";
  sweep.quotes.trajectories = "traces published";
  writeFileSync(profiles, rows.map(r => JSON.stringify(r)).join("\n") + "\n");
  const args = ["--state-dir", state, "--today", "2026-12-05"];
  const run = (stage, ...flags) => execFileSync("python3", ["-m", "bp", stage, ...args, ...flags]);
  run("priority", "--out", join(state, "priority.jsonl"));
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
      assert.equal(live.auto_level, c.auto_level ?? c.level);
      assert.deepEqual(live.manual_review, c.manual_review);
      assert.deepEqual(live.reasons, c.reasons);
    }
    for (const b of read("index.json")) {
      assert.equal(D.byId.get(b.id).level, b.level);
      assert.equal(D.byId.get(b.id).auto_level, b.auto_level);
    }
    assert.deepEqual(D.areas, read("areas.json"));
    assert.deepEqual(D.meta.funnel.levels, read("meta.json").funnel.levels);
    assert.deepEqual(D.fresh, read("new.json"));
    assert.deepEqual(D.adapter, read("adapter.json"));
  }

  build();
  await load();
  assert.ok(D.meta.snapshot_id);
  assert.equal(D.cand.get("bp-000017").scorePct, 35);
  assert.equal(D.cand.get("bp-000018").scorePct, null);
  assert.equal(applyReviews(history), true);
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

  const priorities = join(state, "priority.jsonl");
  const remaining = readFileSync(priorities, "utf8").trimEnd().split("\n")
    .filter((line) => JSON.parse(line).id !== "bp-000019");
  writeFileSync(priorities, remaining.join("\n") + "\n");
  build();
  await load();
  applyReviews(history);
  assert.equal(D.cand.get("bp-000019").level, null);
  assert.equal(D.cand.get("bp-000019").manual_review, undefined);
});
