import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { clearApplied, drafts, hasConflict, issueLinks, persist, restoreDrafts, reviews, stage } from "../web/js/reviews.js";

const a = { id: "bp-000123", level: "high", auto_level: "high" };
const b = { id: "bp-000222", level: "low", auto_level: "medium", manual_review: true };

test.beforeEach(() => {
  drafts.clear();
  reviews.history = { [b.id]: [{ mode: "manual", to: b.level }] };
  const data = new Map();
  globalThis.localStorage = {
    getItem: k => data.get(k), setItem: (k, v) => data.set(k, v), removeItem: k => data.delete(k),
  };
});

test("selections are drafts, retained across reloads, replaced per id and removed on undo", () => {
  stage(a, "critical");
  stage(a, "medium");
  stage(b, "auto");
  assert.equal(a.level, "high");
  persist();
  drafts.clear();
  restoreDrafts();
  assert.equal(drafts.size, 2);
  assert.equal(drafts.get(a.id).to, "medium");
  assert.equal(drafts.get(b.id).rev, 1);
  stage(a, a.level);
  stage(b, b.level);
  persist();
  restoreDrafts();
  assert.equal(drafts.size, 0);
});

test("the prefilled form round-trips through the actual issue handler", () => {
  stage(a, "medium");
  stage(b, "auto");
  const [link] = issueLinks(drafts.values());
  const url = new URL(link.href);
  assert.equal(url.origin + url.pathname, "https://github.com/harbor-index/bench-pool/issues/new");
  assert.equal(url.searchParams.get("title"), "Review benchmark priorities");
  assert.equal(link.count, 2);
  const issue = { ...Object.fromEntries(url.searchParams), number: 3, user: { login: "reviewer" } };
  const index = [a, b].map(row => ({ ...row, state: "candidate" }));
  const code = `
import json, sys
from scripts.priority_reviews import apply
issue, index, history = json.load(sys.stdin)
apply(issue, index, history)
print(json.dumps(history))
`;
  const result = execFileSync("python3", ["-c", code], { input: JSON.stringify([issue, index, reviews.history]) });
  clearApplied();
  assert.equal(drafts.size, 2);
  reviews.history = JSON.parse(result);
  assert.equal(reviews.history[a.id][0].to, "medium");
  assert.equal(reviews.history[b.id][1].mode, "automatic");
  clearApplied();
  assert.equal(drafts.size, 0);
});

test("a concurrent review or new automatic priority never silently rebases a draft", () => {
  stage(a, "critical");
  const change = drafts.get(a.id);
  assert.ok(!hasConflict(change, a));
  assert.ok(hasConflict(change, { ...a, auto_level: "medium" }));
  assert.ok(hasConflict(change, undefined));
  reviews.history[a.id] = [{ mode: "manual", to: "low" }, { mode: "automatic", to: "high" }];
  clearApplied();
  assert.ok(hasConflict(drafts.get(a.id), a));
});

test("large batches keep all changes in order across short links", () => {
  for (let i = 100000; i < 100100; i++) stage({ ...a, id: "bp-" + i }, "critical");
  const links = issueLinks(drafts.values());
  assert.ok(links.length > 1);
  const ids = links.flatMap(({ href, count }) => {
    assert.ok(href.length < 2000);
    const rows = new URL(href).searchParams.get("body").split("\n");
    assert.equal(rows.length, count);
    return rows.map(row => row.split(" ")[0]);
  });
  assert.deepEqual(ids, [...drafts.keys()]);
});
