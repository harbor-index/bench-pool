/* Loads exported v2 JSON data once and derives lookups shared across Observatory views. */
import { areaKey, harborGroup, attScore, LEVELS, matchesName } from "./util.js";

const BASE = "./data/v2/";
const once = (name, integrity) => fetch(BASE + name, { cache: "no-cache", integrity }).then((r) => {
  if (!r.ok) throw new Error(`Could not load ${name} (${r.status})`);
  return r.json();
});
const get = (name, integrity) => once(name, integrity).catch(() => new Promise((ok) => setTimeout(ok, 400)).then(() => once(name, integrity)));

export const D = {};
const publishedReviews = new Map();
const levelRank = (level) => LEVELS.includes(level) ? LEVELS.indexOf(level) : LEVELS.length;

export const ROUTE_LABELS = {
  unread: "Awaiting review", unrated: "More evidence needed", defer: "Defer", targeted: "Targeted sampling",
  pending: "Awaiting edition review", duplicate: "Use another edition", undecided: "Edition undecided", ready: "Ready for task review",
  adapt: "Needs adaptation", underway: "Listed or in progress", access: "Awaiting task access",
  grading: "Grading unclear", covered: "Covered by another edition",
};

function routed(entry) {
  if (!entry || entry.series_only) return null;
  let route = entry.next_step || "pending";
  if (!entry.level) route = entry.needs_evidence ? "unrated" : "unread";
  else if (entry.level === "low") route = "defer";
  else if (entry.level === "medium") route = "targeted";
  return { ...entry, route };
}

const isEdition = b => b?.parent && b.next_step;
const evaluations = data => [...data.candidates, ...data.index.filter(isEdition)];
export const isRoutineLevel = level => ["critical", "high"].includes(level);

export function evaluation(id) {
  const b = D.byId.get(id);
  return isEdition(b) ? b : D.cand.get(id);
}

export function selectionRoute(id) {
  return routed(evaluation(id));
}

export function selectionRoutes(data = D) {
  return evaluations(data).map(routed).filter(Boolean);
}

export function suggestions(adapter = D.adapter) {
  return adapter.suggested.concat(adapter.edition_suggestions || [])
    .sort((a, b) => levelRank(a.level) - levelRank(b.level));
}

export async function load(onSummary) {
  const meta = await get("meta.json");
  const file = name => get(name, meta.integrity?.[name]);
  const summary = file("adapter.json").then(adapter => {
    Object.assign(D, { meta, adapter });
    onSummary?.();
  });
  const [candidates, areas, fresh, index] = await Promise.all([
    file("candidates.json"), file("areas.json"), file("new.json"), file("index.json"), summary,
  ]);
  const { adapter } = D;
  detailFiles.clear();
  Object.assign(D, { candidates, areas, fresh, index });

  D.byId = new Map(index.map((b) => [b.id, b]));
  D.cand = new Map(candidates.map((c) => [c.id, c]));
  D.rank = new Map(candidates.map((c, i) => [c.id, i]));
  D.areaName = new Map(areas.map((a) => [areaKey(a.area), a.name]));
  D.areaOf = new Map(areas.map((a) => [areaKey(a.area), a]));
  D.today = meta.today || fresh.today;

  for (const b of index) {
    b.att = { cards: b.model_cards || 0, stars: b.stars || 0, cites: b.citations || 0, boards: b.leaderboards || 0 };
  }
  publishedReviews.clear();
  for (const c of evaluations(D)) {
    if (!("auto_level" in c)) c.auto_level = c.level;
    if (c.manual_review) publishedReviews.set(c.id, c.manual_review);
  }
  for (const c of candidates) {
    const s = c.signals || {};
    c.att = {
      cards: s.model_cards || 0,
      stars: s.stars || 0,
      cites: s.citations || 0,
      boards: (s.leaderboards || []).length,
    };
    c.attVal = attScore(c.att);
    c.hgroup = harborGroup(c.harbor);
    c.tasksPublic = ["public", "partial"].includes((c.release || {}).tasks);
    c.scorePct = c.best && Number.isFinite(c.score_pct) ? c.score_pct : null;
  }

  D.children = new Map();
  for (const b of index) if (b.parent) {
    if (!D.children.has(b.parent)) D.children.set(b.parent, []);
    D.children.get(b.parent).push(b);
  }

  D.queue = new Map();
  for (const b of index) {
    if (b.parent || b.state === "candidate") continue;
    const k = b.area == null ? "none" : String(b.area);
    if (!D.queue.has(k)) D.queue.set(k, []);
    D.queue.get(k).push(b);
  }
  for (const list of D.queue.values()) {
    list.sort((a, b) => attScore(b.att) - attScore(a.att) || String(b.published || "").localeCompare(String(a.published || "")));
  }

  D.currentAdapters = adapter.rows.filter(r => !r.superseded);
  D.adapterRows = new Map();
  for (const row of adapter.rows) {
    if (!row.benchmark) continue;
    if (!D.adapterRows.has(row.benchmark)) D.adapterRows.set(row.benchmark, []);
    const rows = D.adapterRows.get(row.benchmark);
    if (row.superseded) rows.push(row);
    else rows.unshift(row);
  }
  return D;
}

export function applyReviews(history) {
  let changed = false;
  for (const c of evaluations(D)) {
    const b = D.byId.get(c.id);
    if (!LEVELS.includes(c.auto_level)) continue;
    const last = history == null ? publishedReviews.get(c.id) : history[c.id]?.at(-1);
    const review = last?.mode === "manual" && LEVELS.includes(last.to) ? last : undefined;
    const level = review?.to ?? c.auto_level;
    if (c.level !== level || c.manual_review?.at !== review?.at) changed = true;
    c.level = b.level = level;
    c.manual_review = review;
    if (!c.parent) {
      if (review) b.auto_level = c.auto_level;
      else delete b.auto_level;
    }
  }
  if (!changed) return false;

  // Reapply the saved edition comparison to the final priorities, including manual edits.
  for (const entry of evaluations(D)) {
    const choice = entry.sampling;
    if (!choice?.options) continue;
    choice.sample = choice.options.find(id => isRoutineLevel(D.byId.get(id)?.level)) ?? entry.id;
    entry.next_step = choice.sample === entry.id ? choice.own_step : "duplicate";
    entry.can_suggest = entry.next_step === "adapt";
  }

  D.candidates.sort((a, b) => levelRank(a.level) - levelRank(b.level)
    || (b.published || b.first_seen || "").localeCompare(a.published || a.first_seen || "")
    || a.id.localeCompare(b.id));
  D.rank = new Map(D.candidates.map((c, i) => [c.id, i]));
  D.meta.funnel.levels = levelCounts(D.candidates);
  D.meta.funnel.unrated = D.candidates.filter(c => !c.level && !c.series_only).length;
  for (const area of D.areas) {
    area.levels = levelCounts(D.candidates.filter((c) => c.area === area.area));
  }
  for (const row of [...D.fresh.last_7, ...D.fresh.last_30]) {
    row.level = D.cand.get(row.id)?.level ?? null;
  }

  const { rows, harbor_format } = D.adapter;
  for (const row of rows) row.level = D.byId.get(row.benchmark)?.level ?? null;
  for (const item of harbor_format) item.level = D.byId.get(item.version || item.id)?.level ?? null;
  harbor_format.sort((a, b) => {
    const group = a.by.localeCompare(b.by) || levelRank(a.level) - levelRank(b.level);
    if (group) return group;
    const x = a.name.toLowerCase(), y = b.name.toLowerCase();
    return x < y ? -1 : x > y ? 1 : 0;
  });
  const suggested = c => c.can_suggest && isRoutineLevel(c.level);
  D.adapter.suggested = D.candidates.filter(suggested)
    .map(({ id, name, area, sub, domain_source, level, reasons }) => ({ id, name, area, sub, domain_source, level, reasons }));
  D.adapter.edition_suggestions = D.index.filter(b => isEdition(b) && suggested(b));
  return true;
}

const detailFiles = new Map();
export function details(name = "details.json") {
  if (!detailFiles.has(name)) {
    const request = get(name, D.meta.integrity?.[name]).catch(e => {
      detailFiles.delete(name);
      throw e;
    });
    detailFiles.set(name, request);
  }
  return detailFiles.get(name);
}

export function matchesDomain(b, query) {
  if (b?.area == null) return false;
  const a = D.areaOf.get(areaKey(b.area));
  return [a?.name, b.sub].some(label => label && matchesName(label, query));
}

export function candidatesIn(key) {
  if (key === "all") return D.candidates;
  if (key === "none") return D.candidates.filter((c) => c.area == null);
  return D.candidates.filter((c) => String(c.area) === key);
}
export function queueIn(key) {
  if (key === "all") return [...D.queue.values()].flat().sort((a, b) => attScore(b.att) - attScore(a.att));
  return D.queue.get(key) || [];
}
export const levelCounts = (list) => Object.fromEntries(LEVELS.map((lv) => [lv, list.filter((c) => c.level === lv).length]));
