const api = "https://api.github.com";
const repo = "/repos/harbor-index/bench-pool";
const file = repo + "/contents/data/priority-reviews.json";
const index = repo + "/contents/web/data/v2/index.json";
const auth = document.querySelector('meta[name="tier-auth-url"]').content.replace(/\/$/, "");
const pendingKey = "bench-pool.github-login";
let token;

function logout() {
  token = null;
  reviews.user = null;
}

async function github(path, options = {}, accept = "application/vnd.github+json") {
  const headers = { Accept: accept };
  if (token) headers.Authorization = "Bearer " + token;
  if (options.body) headers["Content-Type"] = "application/json";
  const res = await fetch(api + path, { ...options, headers, cache: "no-store" });
  if (res.status === 401 && token) {
    logout();
    throw new Error("Your GitHub session has expired. Sign in again.");
  }
  const data = await res.json();
  if (!res.ok) {
    const error = new Error(data.message || "GitHub could not complete the request.");
    error.status = res.status;
    throw error;
  }
  return data;
}

function base64(bytes) {
  return btoa(Array.from(bytes, b => String.fromCharCode(b)).join(""));
}

function base64url(bytes) {
  return base64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function login(returnHash = location.hash) {
  const res = await fetch(auth + "/config");
  if (!res.ok) throw new Error("GitHub sign-in is unavailable.");
  const { client_id, redirect_uri } = await res.json();
  const state = crypto.randomUUID();
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(32)));
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  sessionStorage.setItem(pendingKey, JSON.stringify({ state, verifier, search: location.search, hash: returnHash }));
  const params = new URLSearchParams({
    client_id, redirect_uri, state, code_challenge: base64url(new Uint8Array(digest)), code_challenge_method: "S256",
  });
  location.assign("https://github.com/login/oauth/authorize?" + params);
}

// Restore the original language and route before the rest of the page starts.
function takeCallback() {
  const url = new URL(location.href);
  if (!url.searchParams.has("code") && !url.searchParams.has("error")) return null;
  const { code, state, error } = Object.fromEntries(url.searchParams);
  const pending = JSON.parse(sessionStorage.getItem(pendingKey));
  sessionStorage.removeItem(pendingKey);
  for (const key of ["code", "state", "error", "error_description", "error_uri"]) url.searchParams.delete(key);
  const matches = pending && pending.state === state;
  if (matches) {
    url.search = pending.search || "";
    url.hash = pending.hash;
  }
  history.replaceState(null, "", url);
  if (!matches || !auth) return { error: "Sign-in could not be verified. Sign in again." };
  if (error) return { error: "GitHub sign-in was canceled." };
  return { code, code_verifier: pending.verifier };
}
let callback = takeCallback();

async function readHistory() {
  const entry = await github(file + "?ref=main&t=" + Date.now());
  // GitHub returns only file metadata above 1 MiB. The blob still contains the text.
  const { content } = entry.encoding === "none" ? await github(repo + "/git/blobs/" + entry.sha) : entry;
  const bytes = Uint8Array.from(atob(content), c => c.charCodeAt(0));
  return { sha: entry.sha, data: JSON.parse(new TextDecoder().decode(bytes)) };
}

async function load() {
  reviews.error = "";
  try {
    if (callback) {
      const grant = callback;
      callback = null;
      if (grant.error) throw new Error(grant.error);
      const res = await fetch(auth + "/token", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(grant),
      });
      if (!res.ok) throw new Error("GitHub sign-in failed. Sign in again.");
      token = (await res.json()).access_token;
    }
    if (token) {
      const [user, repository] = await Promise.all([github("/user"), github(repo)]);
      reviews.user = { login: user.login, canWrite: Boolean(repository.permissions?.push) };
    }
  } catch (error) {
    reviews.error = error.message;
  }
  try {
    reviews.history = (await readHistory()).data;
  } catch (error) {
    reviews.error ||= "Could not load shared reviews. Showing the last published priorities.";
  }
}

async function save(candidate, level, reason = "", expectedRevision) {
  if (!reviews.user?.canWrite) throw new Error("Repository write access is required.");
  if (!reviews.history) throw new Error("Reload the page to get the latest shared reviews.");
  const { D } = await import("./data.js");
  const { LEVELS } = await import("./util.js");
  const id = candidate.id;
  if (!D.cand.has(id)) throw new Error("This benchmark is no longer a candidate.");
  if (level !== null && !LEVELS.includes(level)) throw new Error("Choose a valid priority.");
  const mode = level === null ? "automatic" : "manual";
  const note = reason.trim();
  for (let attempt = 0; attempt < 2; attempt++) {
    const [current, rows] = await Promise.all([
      readHistory(), github(index + "?ref=main&t=" + Date.now(), {}, "application/vnd.github.raw+json"),
    ]);
    const row = rows.find(item => item.id === id && item.state === "candidate");
    const automatic = row?.auto_level ?? row?.level;
    if (!LEVELS.includes(automatic)) throw new Error("This benchmark no longer has an automatic priority.");
    if (automatic !== (candidate.auto_level ?? candidate.level)) {
      throw new Error("The automatic priority has changed. Refresh before saving.");
    }
    const events = current.data[id] || [];
    if (events.length !== expectedRevision) {
      throw new Error("Someone has reviewed this benchmark. Refresh to see their change before saving.");
    }
    const last = events.at(-1);
    const from = last?.mode === "manual" ? last.to : automatic;
    const to = level ?? automatic;
    const newReason = mode === "manual" && note && note !== last?.reason;
    if (from === to && (last?.mode ?? "automatic") === mode && !newReason) {
      reviews.history = current.data;
      return;
    }
    current.data[id] = [...events, {
      actor: reviews.user.login, at: new Date().toISOString(), from, to, mode, automatic, reason: note,
    }];
    const content = base64(new TextEncoder().encode(JSON.stringify(current.data, null, 2) + "\n"));
    const message = `Review ${id}: ${from} -> ${to} (${mode})`;
    try {
      await github(file, { method: "PUT", body: JSON.stringify({ branch: "main", sha: current.sha, message, content }) });
    } catch (error) {
      if (error.status !== 409) throw error;
      if (attempt === 0) continue;
      throw new Error("Another review was saved at the same time. Try saving again.");
    }
    reviews.history = current.data;
    return;
  }
}

export const reviews = { configured: Boolean(auth), user: null, error: "", history: null, load, login, logout, save };
