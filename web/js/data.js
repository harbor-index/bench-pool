/* Loads exported v2 JSON data once and derives lookups shared across Observatory views. */
import { localizeRecords } from "./locale.js";
import { harborGroup, attScore, LEVELS } from "./util.js";

const BASE = "./data/v2/";
const once = (name) => fetch(BASE + name, { cache: "no-cache" }).then((r) => {
  if (!r.ok) throw new Error(`Could not load ${name} (${r.status})`);
  return r.json().then(localizeRecords);
});
const get = (name) => once(name).catch(() => new Promise((ok) => setTimeout(ok, 400)).then(() => once(name)));

export const D = {};

export async function load() {
  const [candidates, areas, adapter, fresh, index, meta] = await Promise.all(
    ["candidates.json", "areas.json", "adapter.json", "new.json", "index.json", "meta.json"].map(get)
  );
  Object.assign(D, { candidates, areas, adapter, fresh, index, meta });

  D.byId = new Map(index.map((b) => [b.id, b]));
  D.cand = new Map(candidates.map((c) => [c.id, c]));
  D.rank = new Map(candidates.map((c, i) => [c.id, i]));
  D.areaName = new Map(areas.map((a) => [a.area == null ? "none" : String(a.area), a.name]));
  D.areaOf = new Map(areas.map((a) => [a.area == null ? "none" : String(a.area), a]));
  D.today = meta.today || fresh.today;

  for (const b of index) {
    b.att = { cards: b.model_cards || 0, stars: b.stars || 0, cites: b.citations || 0, boards: b.leaderboards || 0 };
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
    c.scorePct = c.best && c.best.score != null && c.best.scale
      ? Math.max(0, Math.min(100, (c.best.score / c.best.scale) * 100))
      : null;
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

  D.rowKey = (sheet, row) => `${sheet}#${row}`;
  D.rows = new Map(adapter.rows.map((r) => [D.rowKey(r.sheet, r.row), r]));
  return D;
}

let detailsP = null;
export function details() {
  if (!detailsP) detailsP = get("details.json").catch((e) => { detailsP = null; throw e; });
  return detailsP;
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
