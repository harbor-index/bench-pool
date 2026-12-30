const repo = "harbor-index/bench-pool";
export const draftKey = "bench-pool.priority-drafts";
export const drafts = new Map();

export const reviews = {
  preview: Boolean(globalThis.document?.documentElement?.dataset.preview),
  history: undefined,
  async load() {
    if (this.preview) {
      this.history = null;
      return;
    }
    const url = `https://raw.githubusercontent.com/${repo}/main/data/priority-reviews.json?t=${Date.now()}`;
    try {
      const res = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (!res.ok) return false;
      this.history = await res.json();
      return true;
    } catch {
      return false;
    } finally {
      if (this.history === undefined) this.history = null;
    }
  },
};

export const records = id => reviews.history?.[id] || [];
export const target = change => change.to === "auto" ? change.automatic : change.to;

export function hasConflict(change, candidate) {
  return !candidate || change.rev !== records(change.id).length ||
    change.automatic !== candidate.auto_level || change.from !== candidate.level;
}

export function stage(candidate, to) {
  const { id, level: from, auto_level: automatic } = candidate;
  if (to === from || (to === "auto" && !candidate.manual_review)) drafts.delete(id);
  else drafts.set(id, { id, from, to, automatic, rev: records(id).length });
}

export function persist() {
  if (drafts.size) localStorage.setItem(draftKey, JSON.stringify([...drafts.values()]));
  else localStorage.removeItem(draftKey);
}

export function restoreDrafts() {
  const saved = JSON.parse(localStorage.getItem(draftKey) || "[]");
  drafts.clear();
  for (const change of saved) drafts.set(change.id, change);
}

// A prefilled issue might never be submitted. Only shared history confirms the change.
export function clearApplied() {
  for (const change of drafts.values()) {
    const events = records(change.id);
    const last = events.at(-1);
    const mode = change.to === "auto" ? "automatic" : "manual";
    if (events.length > change.rev && last.mode === mode && last.to === target(change)) drafts.delete(change.id);
  }
}

export function issueLinks(changes) {
  const links = [];
  const url = new URL(`https://github.com/${repo}/issues/new`);
  url.searchParams.set("title", "Review benchmark priorities");
  let lines = [];
  for (const { id, from, to, automatic, rev } of changes) {
    const row = `${id} ${from} -> ${to} (auto: ${automatic}, rev: ${rev})`;
    if (url.href.length + encodeURIComponent(row).length > 1900) {
      links.push({ href: url.href, count: lines.length });
      lines = [];
    }
    lines.push(row);
    url.searchParams.set("body", lines.join("\n"));
  }
  if (lines.length) links.push({ href: url.href, count: lines.length });
  return links;
}
