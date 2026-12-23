/* Shared labels, icons, formatters, gauges and micro-interaction helpers for Harbor Observatory. */

export const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
export const normalizeName = s => String(s || "").toLowerCase().normalize("NFKD").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
export function matchesName(name, query) {
  const key = normalizeName(query).replaceAll(" ", "");
  return key !== "" && normalizeName(name).replaceAll(" ", "").includes(key);
}
export function taskCount(c) {
  const scope = c.task_scope;
  if (scope?.public != null && scope.total != null) {
    return `${num(scope.public)} public / ${num(scope.total)} total`;
  }
  return c.tasks_count ? `${num(c.tasks_count)} total` : "";
}

export const num = (v) => Number(v).toLocaleString("en-US");
export const short = (v) => (v == null ? "" : v >= 100000 ? Math.round(v / 1000) + "k" : v >= 1000 ? (v / 1000).toFixed(1).replace(/\.0$/, "") + "k" : String(v));
export const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many || one + "s"}`;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function date(d, withYear = true) {
  if (!d) return "";
  const [y, m, day] = String(d).slice(0, 10).split("-");
  if (!m) return y;
  if (!day) return `${MONTHS[+m - 1]} ${y}`;
  return withYear ? `${+day} ${MONTHS[+m - 1]} ${y}` : `${+day} ${MONTHS[+m - 1]}`;
}
export function shortDate(d) {
  if (!d) return "";
  const [y, m, day] = String(d).slice(0, 10).split("-");
  if (!m) return y;
  const now = new Date().getUTCFullYear();
  return +y === now && day ? `${+day} ${MONTHS[+m - 1]}` : `${MONTHS[+m - 1]} ${y}`;
}

/* ------------------------------------------------------------------ areas */
export const AREA_ICON = {
  1: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.6 5l-3.2 14"/>',
  2: '<path d="M17.5 6V4.5h-11l6.2 7.5-6.2 7.5h11V18"/>',
  3: '<path d="M12 6.5C10 5 7 4.5 3.5 4.5v13c3.5 0 6.5.5 8.5 2 2-1.5 5-2 8.5-2v-13C17 4.5 14 5 12 6.5zM12 6.5v13"/>',
  4: '<path d="M9 3h6M10 3v6.2L4.9 18a2 2 0 0 0 1.7 3h10.8a2 2 0 0 0 1.7-3L14 9.2V3M7.6 15h8.8"/>',
  5: '<circle cx="5.5" cy="6" r="2.5"/><circle cx="18.5" cy="6" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M8 6h8M6.8 8.2l3.9 7.6M17.2 8.2l-3.9 7.6"/>',
  6: '<path d="M3.5 20.5h17M7 20.5V13M12 20.5V5M17 20.5V10"/>',
  7: '<path d="M3 7.5h18v12H3zM9 7.5V5.2a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2.3M3 13h18"/>',
  8: '<path d="M12 3l8 3v6c0 4.6-3.2 8-8 9.2C7.2 20 4 16.6 4 12V6l8-3zM9 12l2.2 2.2L15 10.2"/>',
  9: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10" r="1.6"/><path d="M3 16.5l5-4.5 4 3.5 3.5-3 5.5 4.5"/>',
  10: '<path d="M6.5 8h11a4.5 4.5 0 0 1 4.5 4.5A3.5 3.5 0 0 1 15.8 15H8.2A3.5 3.5 0 0 1 2 12.5 4.5 4.5 0 0 1 6.5 8zM7.5 10.3v3M6 11.8h3"/><circle cx="16" cy="10.8" r=".7"/><circle cx="18" cy="12.8" r=".7"/>',
  11: '<path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2zM7 9h10M7 13h6"/>',
  all: '<circle cx="12" cy="12" r="2.6"/><circle cx="12" cy="12" r="6.4"/><circle cx="12" cy="12" r="10"/>',
  none: '<circle cx="12" cy="12" r="8.5" stroke-dasharray="2.5 3"/><path d="M12 8.5v4M12 15.6v.4"/>',
};
export const icon = (paths, size = 16, cls = "ci") => `<svg class="${cls}" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
export const areaIcon = (a, size) => icon(AREA_ICON[a == null ? "none" : a] || AREA_ICON.none, size);
export const AREA_SHORT = { 1: "Software", 2: "Math & reasoning", 3: "Knowledge & long context", 4: "Science", 5: "Agents & tools", 6: "Data & analytics", 7: "Professional", 8: "Safety & security", 9: "Multimodal", 10: "Games & embodied", 11: "Language" };
export const AREA_SCOPE = {
  1: "Code generation, repository issues, testing and review",
  2: "Proofs, competition mathematics, formal and logical reasoning",
  3: "Question answering, retrieval and long documents",
  4: "Research tasks in the sciences, including AI research itself",
  5: "Tool use, computer and browser control, multi-step agent tasks",
  6: "Databases, analysis, tables and data pipelines",
  7: "Finance, law, medicine and other professional work",
  8: "Security tasks, red-teaming, safety and reliability",
  9: "Images, audio, video and documents with text",
  10: "Games, simulation and robots",
  11: "Reading, writing, translation, dialogue and instruction following",
};
export const areaKey = (a) => (a == null ? "none" : String(a));
export const subKey = b => b.sub || "No subdomain yet";

/* ------------------------------------------------------------------ levels */
export const LEVEL = {
  critical: [4, "Documented tasks and grading, with established adoption or reviewed capability differences"],
  high: [3, "Documented tasks and grading with supporting value evidence"],
  medium: [2, "Keep for review"],
  low: [1, "Tasks explicitly unreleased, revisit at release"],
};
export const LEVELS = Object.keys(LEVEL);
export function levelLabel(lv) {
  const [stars] = LEVEL[lv];
  return `Priority · ${plural(stars, "star")}`;
}
export function levelChip(lv, cls = "") {
  if (!lv) return "";
  const [stars, criteria] = LEVEL[lv];
  return `<span class="lv ${lv} ${cls}" role="img" aria-label="${levelLabel(lv)}" title="Automatic criteria · ${esc(criteria)}">${"★".repeat(stars)}</span>`;
}
export function priorityReasons(c) {
  const review = c.manual_review;
  if (!review) return c.reasons || [];
  return [review.reason || `Reviewed by ${review.actor}`];
}

/* ------------------------------------------------------------------ Harbor */
export const HARBOR = {
  registry: ["In Harbor registry", "in"],
  hub: ["On Harbor Hub", "in"],
  adapter_merged: ["Adapter merged", "in"],
  adapter_review: ["Adapter under review", "going"],
  adapter_working: ["Adapter in progress", "going"],
  listed: ["On the Adapter List", "not"],
  authors_harbor: ["Authors' Harbor format", "in"],
  third_party_harbor: ["Third-party Harbor format", "in"],
  none: ["Not in Harbor", "not"],
};
export const harborGroup = (s) => (HARBOR[s || "none"] || HARBOR.none)[1];
export const HARBOR_FILTER = [
  ["not", "Not in Harbor yet"],
  ["going", "In progress"],
  ["in", "In Harbor or Harbor format"],
  ["all", "All"],
];
const H_GLYPH = { in: "✓", going: "◐", not: "" };
export const shortHarbor = (s) => ({ registry: "In Harbor", hub: "On Hub", adapter_merged: "Merged", adapter_review: "In review", adapter_working: "In progress", listed: "Listed", authors_harbor: "Authors' format", third_party_harbor: "3rd-party format", none: "Not yet" }[s || "none"]);
export function harborChip(s, cls = "", long = false) {
  s = s || "none";
  const [label, g] = HARBOR[s] || HARBOR.none;
  if (s === "none") return `<span class="hb none ${cls}">${long ? "Not in Harbor yet" : "Not yet"}</span>`;
  const ready = s === "authors_harbor" || s === "third_party_harbor";
  return `<span class="hb ${g}${ready ? " ready" : ""}${s === "listed" ? " listed" : ""} ${cls}" title="${esc(label)}">${H_GLYPH[g] ? `<i aria-hidden="true">${H_GLYPH[g]}</i>` : ready ? '<i aria-hidden="true">⬡</i>' : '<i aria-hidden="true">≡</i>'}${esc(long ? label : shortHarbor(s))}</span>`;
}
export const PACKAGED = { authors: "the authors", team: "the Harbor team, through an adapter", third_party: "a third party" };

/* ------------------------------------------------------------------ saturation & gauges */
export const scoreText = pct => `${+pct.toFixed(2)}%`;
export function missingScore(c) {
  if (c.saturation !== "Hard to Define") return "No score yet";
  return c.pending_review || c.score_evidence?.some(r => r.excluded === "unreviewed") ? "Pending review" : "Not comparable";
}
export const scoreTone = pct => pct > 80 ? "hot" : pct >= 50 ? "amber" : pct >= 20 ? "sky" : "mint";
export const SAT = {
  "No (<20)": ["Far from solved", 1, "Best known score below 20%"],
  "Somewhat (20-50)": ["Room to grow", 2, "Best known score from 20% to below 50%"],
  "Almost (50-80)": ["Getting close", 3, "Best known score 50–80%"],
  "Yes (>80)": ["Saturated", 4, "Best known score above 80%"],
  "Hard to Define": ["Hard to say", 0, "Scores are not comparable on one scale"],
  Unknown: ["No score yet", 0, "No score found yet"],
};
export function satMeter(s) {
  const [word, n, help] = SAT[s] || SAT.Unknown;
  const cls = n === 4 ? "hot" : n === 0 ? "none" : "";
  const bars = n ? [1, 2, 3, 4].map((i) => `<i class="${i <= n ? "on" : ""}"></i>`).join("") : "";
  return `<span class="sat ${cls}" title="${esc(help)}">${bars ? `<span class="meter" aria-hidden="true">${bars}</span>` : ""}<span>${word}</span></span>`;
}
export const SAT_RANK = (s) => (SAT[s] || SAT.Unknown)[1] || 9;

/** Semi-circular SVG headroom gauge (score 0..100, marks 80% saturation line) */
export function headroomGauge(pct, empty) {
  const has = pct != null && !Number.isNaN(pct);
  const clamped = has ? Math.max(0, Math.min(100, pct)) : 0;
  const r = 42, cx = 56, cy = 54;
  const C = Math.PI * r;
  const dash = has ? (clamped / 100) * C : 0;
  const tone = !has ? "none" : scoreTone(clamped);
  const label = has ? scoreText(clamped) : "—";
  const sub = has ? `${scoreText(100 - clamped)} headroom` : empty;
  // 80% tick on the semi-circle (from left 180deg to right 0deg)
  const ang = Math.PI * (1 - 0.8);
  const tx1 = cx + Math.cos(ang) * (r - 5), ty1 = cy - Math.sin(ang) * (r - 5);
  const tx2 = cx + Math.cos(ang) * (r + 5), ty2 = cy - Math.sin(ang) * (r + 5);
  return `<div class="hgauge ${tone}" aria-label="${has ? `Best score ${label}, ${sub}` : empty}">
    <svg viewBox="0 0 112 66" width="112" height="66" aria-hidden="true">
      <path class="hg-track" d="M${cx - r},${cy} A${r},${r} 0 0,1 ${cx + r},${cy}" />
      ${has ? `<path class="hg-fill" d="M${cx - r},${cy} A${r},${r} 0 0,1 ${cx + r},${cy}" stroke-dasharray="${dash.toFixed(1)} ${C.toFixed(1)}" />` : ""}
      <line class="hg-mark" x1="${tx1.toFixed(1)}" y1="${ty1.toFixed(1)}" x2="${tx2.toFixed(1)}" y2="${ty2.toFixed(1)}" />
    </svg>
    <div class="hg-val"><b>${label}</b><span>${sub}</span></div>
  </div>`;
}

/** Mini SVG Harbor coverage donut ring for area cards */
export function coverageRing(inCount, goingCount, todoCount, size = 44) {
  const total = Math.max(1, inCount + goingCount + todoCount);
  const r = 17, cx = 22, cy = 22, C = 2 * Math.PI * r;
  const inLen = (inCount / total) * C;
  const goingLen = (goingCount / total) * C;
  const pct = Math.round(((inCount + goingCount) / total) * 100);
  return `<div class="cring" title="${inCount} in Harbor · ${goingCount} in progress · ${todoCount} not in Harbor yet">
    <svg viewBox="0 0 44 44" width="${size}" height="${size}" aria-hidden="true">
      <circle class="cr-bg" cx="${cx}" cy="${cy}" r="${r}" />
      ${goingLen > 0 ? `<circle class="cr-going" cx="${cx}" cy="${cy}" r="${r}" stroke-dasharray="${goingLen.toFixed(2)} ${C.toFixed(2)}" stroke-dashoffset="${(-inLen).toFixed(2)}" />` : ""}
      ${inLen > 0 ? `<circle class="cr-in" cx="${cx}" cy="${cy}" r="${r}" stroke-dasharray="${inLen.toFixed(2)} ${C.toFixed(2)}" />` : ""}
    </svg>
    <span>${pct}%</span>
  </div>`;
}

/* ------------------------------------------------------------------ attention */
const G = {
  cards: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><rect x="2.5" y="3" width="11" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5 6.5h6M5 9.5h4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>',
  stars: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M8 2.2l1.75 3.6 3.95.55-2.87 2.77.7 3.93L8 11.2l-3.53 1.85.7-3.93L2.3 6.35l3.95-.55z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
  cites: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M3 10.5c0-3 1.2-4.6 3.2-5.3M9 10.5c0-3 1.2-4.6 3.2-5.3" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/><circle cx="4.6" cy="10.6" r="1.7" fill="currentColor"/><circle cx="10.6" cy="10.6" r="1.7" fill="currentColor"/></svg>',
  boards: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M3 13V8M8 13V3M13 13V6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
};
export const glyph = (k) => G[k];
export function attention(a) {
  const parts = [];
  if (a.cards) parts.push(`<span title="${plural(a.cards, "frontier model card")}">${G.cards}${a.cards}</span>`);
  if (a.stars) parts.push(`<span title="${plural(a.stars, "GitHub star")}">${G.stars}${short(a.stars)}</span>`);
  if (a.cites) parts.push(`<span title="${plural(a.cites, "citation")}">${G.cites}${short(a.cites)}</span>`);
  return parts.length ? `<span class="att">${parts.join("")}</span>` : "";
}
export const attScore = (a) => (a.cards || 0) * 1000 + (a.boards || 0) * 300 + (a.stars || 0) / 10 + (a.cites || 0);

/* ------------------------------------------------------------------ modes, states, facts */
export const MODE = {
  agentic: ["Agentic", "Tasks need several steps of interaction with an environment or tools"],
  modified: ["Modified", "Single-pass originally, but an agent setting changes the result"],
  non: ["Non-agentic", "The model answers from the prompt alone"],
};
export const modeWord = (m) => (MODE[m] ? MODE[m][0] : "Mode unknown");
export const STATE = { candidate: "Candidate", not_profiled: "Awaiting review", unreadable: "Unreadable", excluded: "Excluded", child: "Part of" };
export const RELATION = { version: "a version of", subset: "a subset of", port: "a port of" };
export const RELATION_TAG = { version: "Version", subset: "Subset", port: "Port" };

export const TASKS = { public: ["Public", "yes"], partial: ["Partly public", "part"], not_released: ["Not released", "no"], not_stated: ["Not stated", "na"] };
export const TRAJ = { yes: ["Released", "yes"], no: ["Not released", "no"], not_stated: ["Not stated", "na"] };
export const ORACLE = { yes: ["Included", "yes"], partial: ["Some tasks", "part"], no: ["None", "no"], not_stated: ["Not stated", "na"] };
export const VERIFIER = { tests: "Tests", state_check: "State check", exact_match: "Exact match", llm_judge: "Model judge", expert_rubric: "Expert rubric", human: "People", other: "Other" };
export const ORIGIN = { real_artifacts: "Real artifacts", expert_written: "Written by experts", generated: "Generated", reformed: "Reworked from existing", crowd: "Crowd-sourced", other: "Other" };
export const PURPOSE = { domain: "domain", difficulty: "difficulty", verified: "verified", train: "training", dev_test: "split", lite: "lite", language: "language", capability: "capability", other: "" };
export const HFORMAT = { authors: "Released in Harbor format by the authors", third_party: "Packaged in Harbor format by a third party", no: "Not in Harbor format", not_stated: "Not stated" };
export const LINK_KIND = { paper: "Paper", code: "Code", data: "Data", web: "Site", leaderboard: "Leaderboard" };

export const STAGES = [["To be taken", "To be taken"], ["Working", "Working"], ["Under Review", "Under review"], ["Merged", "Merged"]];
export const SIDE = [["Closed", "PR closed"], ["Not adaptable right now", "Not adaptable right now"], ["Already harbor format, analysis only", "In Harbor format"], ["Add to hub", "Add to Hub"], ["", "No status"]];
export const statusWord = (s) => ([...STAGES, ...SIDE].find((x) => x[0] === (s || "")) || [s, s || "No status"])[1];
export const statusCls = (s) => ({ Closed: "off", Merged: "in", Working: "going", "Under Review": "going", "To be taken": "todo", "Not adaptable right now": "off" }[s] || "quiet");
export const PR = { open: ["Open", "going"], merged: ["Merged", "in"], closed: ["Closed", "off"] };
const prGlyph = '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><circle cx="4.5" cy="3.8" r="1.6" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="4.5" cy="12.2" r="1.6" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="11.5" cy="12.2" r="1.6" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M4.5 5.4v5.2M11.5 10.6V7a2.5 2.5 0 0 0-2.5-2.5H7" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>';
export const prChip = (st, url) => st ? `<a class="pr ${PR[st][1]}" href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${prGlyph}${PR[st][0]}</a>` : url ? `<a class="pr quiet" href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${prGlyph}Link</a>` : "";

/* ------------------------------------------------------------------ routing & motion */
export function parseHash() {
  const h = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = h.split("?");
  const q = Object.fromEntries(new URLSearchParams(qs || ""));
  return { parts: path.split("/").filter(Boolean).map(decodeURIComponent), q };
}
export function hashFor(parts, q) {
  const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v != null && v !== "" && v !== false)).toString();
  return "#/" + parts.map(encodeURIComponent).join("/") + (qs ? "?" + qs : "");
}
export function setQuery(q) {
  const { parts } = parseHash();
  history.replaceState(null, "", hashFor(parts, q));
}
export const plainText = (t) => String(t || "").replace(/\\[a-zA-Z]+\*?\{([^{}]*)\}?/g, "$1").replace(/\\[a-zA-Z]+\{?/g, "").replace(/[{}]/g, "").replace(/\s+/g, " ").trim();
export const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

export function countUp(root) {
  root.querySelectorAll("[data-count]").forEach((el) => {
    const to = +el.dataset.count;
    if (reduced() || to < 10) { el.textContent = num(to); return; }
    const t0 = performance.now(), dur = 380;
    const step = (t) => {
      const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = num(Math.round(to * e));
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

export function fillList(list, items, render, step) {
  const more = document.createElement("button");
  more.type = "button";
  more.className = "more";
  let count = 0;
  function append() {
    list.insertAdjacentHTML("beforeend", items.slice(count, count + step).map(render).join(""));
    count += step;
    if (count < items.length) more.textContent = `Show ${Math.min(step, items.length - count)} more`;
    else more.remove();
  }
  if (items.length > step) {
    (list.closest("table") || list).after(more);
    more.onclick = append;
  }
  append();
}

/** Subtle cursor-tracking sheen on cards with .sheen */
export function bindSheen(root) {
  if (reduced()) return;
  root.querySelectorAll(".sheen").forEach((el) => {
    el.addEventListener("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      el.style.setProperty("--mx", `${((e.clientX - r.left) / r.width) * 100}%`);
      el.style.setProperty("--my", `${((e.clientY - r.top) / r.height) * 100}%`);
    });
  });
}
