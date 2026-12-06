import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const script = readFileSync(new URL("../web/js/reviews.js", import.meta.url), "utf8");

test("shared reviews merge independent edits and preserve concurrent edits to the same benchmark", async () => {
  let data = {}, sha = "0";
  const file = "/repos/harbor-index/bench-pool/contents/data/tier-overrides.json";

  async function openPage(canWrite) {
    const window = { BP: {} };
    const pending = new Map([["bench-pool.github-login", JSON.stringify({ state: "state", verifier: "pkce", hash: "" })]]);
    vm.runInNewContext(script, {
      window, URL, atob, btoa, TextEncoder, TextDecoder,
      document: { querySelector: () => ({ content: "https://auth.example" }) },
      location: { href: "https://pages.example/?code=code&state=state" }, history: { replaceState() {} },
      sessionStorage: { getItem: k => pending.get(k), removeItem: k => pending.delete(k) },
      fetch: (url, options = {}) => {
        const path = new URL(url).pathname;
        if (path === "/token") return Response.json({ access_token: "reviewer-token" });
        if (path === "/user") return Response.json({ login: "reviewer" });
        if (path === "/repos/harbor-index/bench-pool") return Response.json({ permissions: { push: canWrite } });
        assert.equal(path, file);
        if (options.method !== "PUT") return Response.json({ sha, content: Buffer.from(JSON.stringify(data)).toString("base64") });
        assert.equal(options.headers.Authorization, "Bearer reviewer-token");
        assert.equal(canWrite, true);
        const update = JSON.parse(options.body);
        assert.equal(update.branch, "main");
        assert.equal(update.sha, sha);
        data = JSON.parse(Buffer.from(update.content, "base64").toString());
        sha = String(Number(sha) + 1);
        return Response.json({ content: { sha } });
      },
    });
    await window.BP.reviews.load();
    return window.BP.reviews;
  }

  const first = await openPage(true);
  const second = await openPage(true);
  const stale = await openPage(true);
  await first.save("bp-000001", "recommend", "可复现");
  await second.save("bp-000002", "no");
  assert.equal(data["bp-000001"].reason, "可复现");
  await assert.rejects(stale.save("bp-000001", "hold"), /Refresh/);

  const reader = await openPage(false);
  assert.equal(reader.get("bp-000002").tier, "no");
  await assert.rejects(reader.save("bp-000002", "hold"), /write access/);
  await first.save("bp-000001", null);
  assert.deepEqual(data, { "bp-000002": { tier: "no", reason: "" } });
});
