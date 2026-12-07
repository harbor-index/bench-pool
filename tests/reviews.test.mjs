import assert from "node:assert/strict";
import test from "node:test";

test("reviews follow the signed-in user, current candidate list and history revision", async (t) => {
  const repo = "/repos/harbor-index/bench-pool";
  const file = repo + "/contents/data/priority-reviews.json";
  const callback = { code: "test-code", state: "test-state" };
  const pending = { state: callback.state, verifier: "test-verifier", search: "?lang=zh", hash: "#/b/bp-1" };
  globalThis.document = { querySelector: () => ({ content: "https://auth.example" }) };
  globalThis.location = new URL("https://example.org/pool/?" + new URLSearchParams(callback));
  globalThis.history = { replaceState: (_, __, url) => { globalThis.location = url; } };
  const session = new Map([["bench-pool.github-login", JSON.stringify(pending)]]);
  globalThis.sessionStorage = { getItem: k => session.get(k), removeItem: k => session.delete(k) };

  let sha = 1, data = {}, writeAccess = true, conflict, useBlob = false, signedIn = true;
  const index = [{ id: "bp-1", state: "candidate", auto_level: "medium", level: "high" }];
  const commits = [];
  t.mock.method(globalThis, "fetch", async (url, options = {}) => {
    const path = new URL(url).pathname;
    if (path === "/token") {
      assert.deepEqual(JSON.parse(options.body), { code: callback.code, code_verifier: pending.verifier });
      return Response.json({ access_token: "test-token" });
    }
    assert.equal(options.headers.Authorization, signedIn ? "Bearer test-token" : undefined);
    if (path === "/user") return Response.json({ login: "reviewer" });
    if (path === repo) return Response.json({ permissions: { push: writeAccess } });
    if (path.endsWith("/web/data/v2/index.json")) {
      assert.equal(options.headers.Accept, "application/vnd.github.raw+json");
      return Response.json(index);
    }
    const blob = Buffer.from(JSON.stringify(data)).toString("base64");
    if (path === repo + "/git/blobs/" + sha) return Response.json({ content: blob });
    assert.equal(path, file);
    if (!options.body) return Response.json({ sha: String(sha), encoding: useBlob ? "none" : "base64", content: useBlob ? "" : blob });
    if (conflict) {
      conflict();
      conflict = null;
      sha++;
      return Response.json({ message: "Conflict" }, { status: 409 });
    }
    const payload = JSON.parse(options.body);
    assert.equal(payload.branch, "main");
    assert.equal(payload.sha, String(sha));
    assert.deepEqual(Object.keys(payload).sort(), ["branch", "content", "message", "sha"]);
    data = JSON.parse(Buffer.from(payload.content, "base64").toString());
    commits.push(payload.message);
    return Response.json({ content: { sha: String(++sha) } });
  });
  const { reviews } = await import("../web/js/reviews.js");
  const { D } = await import("../web/js/data.js");
  const candidate = { id: "bp-1", level: "high", auto_level: "medium" };
  D.cand = new Map([[candidate.id, candidate]]);
  const save = (level, reason, revision) => reviews.save(candidate, level, reason, revision);

  await reviews.load();
  assert.equal(location.search + location.hash, pending.search + pending.hash);
  assert.equal(session.size, 0);
  assert.deepEqual(reviews.user, { login: "reviewer", canWrite: true });
  assert.deepEqual(reviews.history, {});

  conflict = () => { data["bp-2"] = [{ from: "low", to: "high", mode: "manual" }]; };
  await save("high", "证据", 0);
  const first = data["bp-1"][0];
  assert.ok(Number.isFinite(Date.parse(first.at)));
  assert.deepEqual(first, { actor: "reviewer", at: first.at, from: "medium", to: "high", mode: "manual", automatic: "medium", reason: "证据" });
  assert.equal(data["bp-2"].length, 1);
  await save("high", "", 1);
  await save("high", "证据", 1);
  assert.equal(commits.length, 1);
  await save("high", "新证据", 1);
  assert.equal(data["bp-1"][1].reason, "新证据");
  assert.equal(data["bp-1"][0].reason, "证据");

  useBlob = true;
  index[0].auto_level = "critical";
  await assert.rejects(save(null, "", 2), /automatic priority has changed/);
  candidate.auto_level = index[0].auto_level;
  await save(null, "", 2);
  assert.equal(data["bp-1"][2].from, "high");
  assert.equal(data["bp-1"][2].to, "critical");
  assert.equal(data["bp-1"][2].mode, "automatic");
  await save("critical", "", 3);
  assert.equal(data["bp-1"][3].mode, "manual");
  assert.equal(data["bp-1"][3].from, "critical");
  assert.equal(data["bp-1"][3].to, "critical");

  const original = structuredClone(data["bp-1"][3]);
  conflict = () => { data["bp-1"].push({ ...original, to: "low" }, original); };
  await assert.rejects(save("low", "", 4), /Someone has reviewed/);
  assert.equal(data["bp-1"].length, 6);
  index[0].state = "excluded";
  await assert.rejects(save("low", "", 6), /no longer has an automatic priority/);
  writeAccess = false;
  await reviews.load();
  await assert.rejects(save("low", "", 6), /write access/);
  assert.deepEqual(commits, [
    "Review bp-1: medium -> high (manual)",
    "Review bp-1: high -> high (manual)",
    "Review bp-1: high -> critical (automatic)",
    "Review bp-1: critical -> critical (manual)",
  ]);
  reviews.logout();
  signedIn = false;
  await reviews.load();
  assert.equal(reviews.user, null);
  assert.deepEqual(reviews.history, data);
});
