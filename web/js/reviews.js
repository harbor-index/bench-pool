/* Shared tier decisions are committed to the repository under the reviewer's GitHub account. */
(function () {
  "use strict";
  const api = "https://api.github.com";
  const repo = "/repos/harbor-index/bench-pool";
  const file = repo + "/contents/data/tier-overrides.json";
  const auth = document.querySelector('meta[name="tier-auth-url"]').content.replace(/\/$/, "");
  const loginKey = "bench-pool.github-login";
  let decisions;
  let token;

  function logout() {
    token = null;
    reviews.user = null;
  }

  async function github(path, options = {}) {
    const headers = { Accept: "application/vnd.github+json" };
    if (token) headers.Authorization = "Bearer " + token;
    if (options.body) headers["Content-Type"] = "application/json";
    const res = await fetch(api + path, { ...options, headers, cache: "no-store" });
    if (res.status === 401 && token) {
      logout();
      throw new Error("Your GitHub session has expired. Sign in again.");
    }
    if (res.status === 409) throw new Error("Another review was saved at the same time. Try saving again.");
    if (!res.ok) {
      const { message } = await res.json();
      throw new Error(message || "GitHub could not complete the request.");
    }
    return res.json();
  }

  function base64(bytes) {
    return btoa(Array.from(bytes, b => String.fromCharCode(b)).join(""));
  }

  function base64url(bytes) {
    return base64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  async function login() {
    const res = await fetch(auth + "/config");
    if (!res.ok) throw new Error("GitHub sign-in is unavailable.");
    const { client_id, redirect_uri } = await res.json();
    const state = crypto.randomUUID();
    const verifier = base64url(crypto.getRandomValues(new Uint8Array(32)));
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    sessionStorage.setItem(loginKey, JSON.stringify({ state, verifier, hash: location.hash }));
    const params = new URLSearchParams({
      client_id, redirect_uri, state, code_challenge: base64url(new Uint8Array(digest)), code_challenge_method: "S256",
    });
    location.assign("https://github.com/login/oauth/authorize?" + params);
  }

  async function finishLogin() {
    const url = new URL(location.href);
    if (!url.searchParams.has("code") && !url.searchParams.has("error")) return;
    const pending = JSON.parse(sessionStorage.getItem(loginKey));
    sessionStorage.removeItem(loginKey);
    const { code, state, error } = Object.fromEntries(url.searchParams);
    for (const key of ["code", "state", "error", "error_description", "error_uri"]) url.searchParams.delete(key);
    const matches = pending && pending.state === state;
    if (matches) url.hash = pending.hash;
    history.replaceState(null, "", url);
    if (!matches || !auth) throw new Error("Sign-in could not be verified. Sign in again.");
    if (error) throw new Error("GitHub sign-in was canceled.");
    const res = await fetch(auth + "/token", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, code_verifier: pending.verifier }),
    });
    if (!res.ok) throw new Error("GitHub sign-in failed. Sign in again.");
    const grant = await res.json();
    token = grant.access_token;
  }

  async function readFile() {
    const entry = await github(file + "?ref=main&t=" + Date.now());
    // The Contents API omits the body of files larger than 1 MiB.
    const { content } = entry.encoding === "none" ? await github(repo + "/git/blobs/" + entry.sha) : entry;
    const bytes = Uint8Array.from(atob(content), c => c.charCodeAt(0));
    return { sha: entry.sha, data: JSON.parse(new TextDecoder().decode(bytes)) };
  }

  async function load() {
    reviews.error = "";
    try {
      await finishLogin();
      if (token) {
        const [user, repository] = await Promise.all([github("/user"), github(repo)]);
        reviews.user = { login: user.login, canWrite: Boolean(repository.permissions?.push) };
      }
    } catch (err) {
      reviews.error = err.message;
    }
    try {
      decisions = (await readFile()).data;
    } catch (err) {
      reviews.error ||= "Could not load shared tiers. Showing the last published tiers.";
    }
  }

  async function save(pid, tier, reason = "") {
    if (!reviews.user?.canWrite) throw new Error("Repository write access is required.");
    if (!decisions) throw new Error("Reload the page to get the latest shared tiers.");
    if (tier !== null && !["recommend", "hold", "no"].includes(tier)) throw new Error("Choose a valid tier.");
    const { sha, data } = await readFile();
    const old = decisions[pid], current = data[pid];
    if (old?.tier !== current?.tier || old?.reason !== current?.reason) {
      throw new Error("Someone has changed this benchmark. Refresh to see their review before saving.");
    }
    if (tier === null) delete data[pid];
    else data[pid] = { tier, reason: reason.trim() };
    const content = base64(new TextEncoder().encode(JSON.stringify(data, null, 2) + "\n"));
    const message = tier ? "Set " + pid + " to " + tier : "Restore automatic tier for " + pid;
    await github(file, { method: "PUT", body: JSON.stringify({ branch: "main", sha, content, message }) });
    decisions = data;
  }

  const reviews = window.BP.reviews = {
    configured: Boolean(auth), user: null, error: "", load, login, logout, save,
    get: pid => decisions ? (decisions[pid] || null) : undefined,
  };
})();
