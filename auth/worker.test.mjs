import assert from "node:assert/strict";
import test from "node:test";
import worker from "./worker.mjs";

const env = { SITE_URL: "https://pages.example/pool/", GITHUB_CLIENT_ID: "example-id", GITHUB_CLIENT_SECRET: "example-secret" };
const origin = new URL(env.SITE_URL).origin;
const verifier = "x".repeat(43);

function request(path, method = "GET", body) {
  return new Request("https://auth.example" + path, {
    method, headers: { Origin: origin, "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
}

test("the reader gets the GitHub client ID and a fixed callback", async () => {
  const res = await worker.fetch(request("/config"), env);
  assert.equal(res.headers.get("Access-Control-Allow-Origin"), origin);
  assert.deepEqual(await res.json(), { client_id: env.GITHUB_CLIENT_ID, redirect_uri: env.SITE_URL });
  assert.equal((await worker.fetch(new Request("https://auth.example/config"), env)).status, 403);
  const preflight = await worker.fetch(request("/token", "OPTIONS"), env);
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get("Access-Control-Allow-Methods"), "POST");
});

test("exchanges a PKCE-bound code without forwarding the refresh token", async (t) => {
  const github = t.mock.method(globalThis, "fetch", async (url, opts) => {
    assert.equal(url, "https://github.com/login/oauth/access_token");
    assert.equal(opts.method, "POST");
    assert.deepEqual(Object.fromEntries(opts.body), {
      client_id: env.GITHUB_CLIENT_ID, client_secret: env.GITHUB_CLIENT_SECRET,
      redirect_uri: env.SITE_URL, code: "one-time-code", code_verifier: verifier,
    });
    return Response.json({ access_token: "user-token", expires_in: 28800, refresh_token: "unused" });
  });
  const missing = await worker.fetch(request("/token", "POST", { code: "one-time-code" }), env);
  assert.equal(missing.status, 400);
  assert.equal(github.mock.callCount(), 0);
  const res = await worker.fetch(request("/token", "POST", { code: "one-time-code", code_verifier: verifier }), env);
  assert.equal(res.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(await res.json(), { access_token: "user-token", expires_in: 28800 });
});

test("a rejected GitHub exchange leaves the user signed out", async (t) => {
  t.mock.method(globalThis, "fetch", async () => Response.json({ error: "bad_verification_code" }));
  const res = await worker.fetch(request("/token", "POST", { code: "expired", code_verifier: verifier }), env);
  assert.equal(res.status, 401);
  assert.equal((await res.json()).access_token, undefined);
});
