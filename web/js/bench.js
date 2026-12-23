/* Benchmark dossier: used in the slide-over drawer, the split-view inspector, and full page (#/b/<id>).
   Features an animated semi-circular Headroom Gauge and full Attention KPI row on candidate dossiers. */
import { D, details } from "./data.js";
import { pullRequests } from "./adapters.js";
import { reviewEditor, reviewHistory } from "./review-controls.js";
import {
  esc, safeUrl, scoreText, missingScore, num, taskCount, short, date, plural, areaIcon, areaKey, subKey, levelChip, harborChip, PACKAGED, headroomGauge,
  modeWord, MODE, TASKS, TRAJ, ORACLE, VERIFIER, ORIGIN, PURPOSE, HFORMAT, LINK_KIND, RELATION, RELATION_TAG, glyph,
  statusWord, statusCls, STATE, plainText,
} from "./util.js";

const FG = {
  tasks: '<path d="M4 6.5h16M4 12h16M4 17.5h10"/>',
  subsets: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
  traj: '<path d="M4 18c3-8 6 2 9-6s4-4 7-6"/><circle cx="4" cy="18" r="1.4"/><circle cx="20" cy="6" r="1.4"/>',
  oracle: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  verifier: '<path d="M12 3l7.5 3v5.5c0 4.3-3 7.7-7.5 9-4.5-1.3-7.5-4.7-7.5-9V6z"/><path d="M9 12l2 2 4-4"/>',
  origin: '<path d="M12 21s-6.5-5.7-6.5-11a6.5 6.5 0 0 1 13 0c0 5.3-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
};
const fIcon = (k) => `<svg class="fi" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${FG[k]}</svg>`;

function linkButtons(links) {
  const seen = new Set(), first = [], rest = [];
  for (const l of links || []) {
    if (!l.url || seen.has(l.url)) continue;
    seen.add(l.url);
    (first.some((f) => f.kind === l.kind) ? rest : first).push(l);
  }
  const order = ["paper", "code", "data", "web", "leaderboard"];
  first.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));
  const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (e) { return u; } };
  const btn = (l) => `<a class="lk" href="${esc(safeUrl(l.url))}" target="_blank" rel="noopener" title="${esc(l.url)}">${LINK_KIND[l.kind] || "Link"}<span class="ext" aria-hidden="true">↗</span></a>`;
  if (!first.length) return `<p class="quiet-line">No links known yet.</p>`;
  return `<div class="links">${first.map(btn).join("")}${rest.length ? `<details class="more-links"><summary>+${rest.length} more</summary><ul>${rest.map((l) => `<li><span>${LINK_KIND[l.kind] || "Link"}</span><a href="${esc(safeUrl(l.url))}" target="_blank" rel="noopener">${esc(host(l.url))}</a></li>`).join("")}</ul></details>` : ""}</div>`;
}

const src = (quote, note) => (quote || note) ? `<details class="src"><summary>source</summary>${note ? `<p>${esc(note)}</p>` : ""}${quote ? `<blockquote>“${esc(quote)}”</blockquote>` : ""}</details>` : "";
const fact = (key, label, value, cls, extra = "") => `<div class="fact ${cls}"><span class="fk">${fIcon(key)}${label}</span><span class="fv">${value}</span>${extra}</div>`;

function attentionStrip(att) {
  const a = att || {};
  const cells = [
    a.cards ? `<div class="akpi cards">${glyph("cards")}<b>${a.cards}</b><span>model ${a.cards === 1 ? "card" : "cards"}</span></div>` : "",
    a.boards ? `<div class="akpi boards">${glyph("boards")}<b>${a.boards}</b><span>${a.boards === 1 ? "leaderboard" : "leaderboards"}</span></div>` : "",
    a.stars ? `<div class="akpi stars">${glyph("stars")}<b>${short(a.stars)}</b><span>GitHub stars</span></div>` : "",
    a.cites ? `<div class="akpi cites">${glyph("cites")}<b>${short(a.cites)}</b><span>citations</span></div>` : "",
  ].filter(Boolean);
  return cells.length ? `<div class="akpis">${cells.join("")}</div>` : "";
}

function reportReadings(rows) {
  if (!rows?.length) return "";
  const items = rows.map(r => {
    const page = /^page-(\d+)$/.exec(r.block);
    const url = page ? r.url.split("#")[0] + "#page=" + page[1] : r.url;
    const source = r.asset ? `<a href="${esc(safeUrl(r.asset))}" target="_blank" rel="noopener">Chart ↗</a>` : "";
    return `<li><a href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${esc(r.model)} ↗</a>
      · ${esc(r.label)} · ${esc(r.value)} · ${esc(r.block)} ${source}
      ${r.attribution === "external" ? "<b>Third-party report</b>" : ""}
      <blockquote>${esc(r.quote)}</blockquote>
      <small>${esc(r.reader)} · ${esc(r.checked)}</small></li>`;
  });
  return `<details><summary>Release report excerpts</summary>
    <p>Chart values come from OCR. Only verified results count toward saturation.</p>
    <ul class="reasons">${items.join("")}</ul></details>`;
}

function reportLeads(rows) {
  if (!rows?.length) return "";
  const items = rows.map(r => `<li><a class="fl-a" href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener">${esc(r.header)} ↗</a>
    · ${esc(r.label)} · ${esc(r.value)} · ${esc(r.published)}</li>`);
  return `<details><summary>Release report tables</summary>
    <p>Scores from the model column count only after review of the benchmark version and scoring method.</p>
    <ul class="reasons">${items.join("")}</ul></details>`;
}

function taskScope(scope) {
  if (!scope) return "";
  const link = (url, name) => `<a class="fl-a" href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${esc(name)} ↗</a>`;
  const reports = scope.reports.map(r =>
    `<li>${link(r.url, r.model)} · ${esc(r.protocol_name)} · ${esc(r.published)}</li>`);
  return `<p><b>Task scope</b> · ${link(scope.source, scope.scope)}
    ${scope.protocol_source ? link(scope.protocol_source, "Evaluation protocol") : ""}</p>
    ${reports.length ? `<b>Confirmed release reports</b><ul class="reasons">${reports.join("")}</ul>` : ""}`;
}

function released(c) {
  const r = c.release || {}, q = c.quotes || {};
  const t = TASKS[r.tasks] || TASKS.not_stated;
  const count = taskCount(c);
  const tv = `${t[0]}${count ? ` <span class="fsub">· ${count}</span>` : ""}${r.tasks_url ? ` <a class="fl-a" href="${esc(safeUrl(r.tasks_url))}" target="_blank" rel="noopener">View tasks ↗</a>` : ""}`;
  const tr = TRAJ[r.trajectories] || TRAJ.not_stated;
  const or = ORACLE[r.oracle] || ORACLE.not_stated;
  const ver = (r.verifier || []).map((v) => VERIFIER[v] || v);
  const ori = (r.origin || []).map((v) => ORIGIN[v] || v);
  const reformed = (r.reformed_from || []).length ? ` <span class="fsub">from ${esc(r.reformed_from.join(", "))}</span>` : "";
  const subs = r.subsets || [];
  return `<div class="facts">
    ${fact("tasks", "Tasks", tv, t[1], src(q.tasks))}
    ${fact("traj", "Trajectories", tr[0], tr[1])}
    ${fact("oracle", "Oracle solutions", or[0], or[1], src(q.oracle))}
    ${fact("verifier", "Verifier", ver.length ? esc(ver.join(", ")) : "Not stated", ver.length ? "yes" : "na", src(q.verifier, r.verifier_note))}
    ${fact("origin", "Tasks made from", ori.length ? esc(ori.join(", ")) + reformed : "Not stated", ori.length ? "yes" : "na", src(q.origin, r.origin_note))}
  </div>
  ${subs.length ? `<div class="subsets"><span class="fk">${fIcon("subsets")}Subsets</span><div class="chips">${subs.map((s) => `<span class="sub" title="${esc(s.note || "")}"><b>${esc(s.name)}</b>${PURPOSE[s.purpose] ? `<span>${PURPOSE[s.purpose]}</span>` : ""}${s.size != null ? `<span>${num(s.size)}</span>` : ""}</span>`).join("")}</div></div>` : ""}`;
}

const scoreNotes = {
  "other metric": "Not the main task success measure",
  unreviewed: "Result pending review",
  "incomplete evidence": "Insufficient evidence for comparison",
  variant: "Different benchmark version",
  "edition unclear": "The source does not identify the edition",
  "source unconfirmed": "Source passage unconfirmed",
  direction: "Lower is better or the direction is unknown",
  subset: "Subset result",
  scope: "Overall scope unconfirmed",
  "nonstandard protocol": "Nonstandard protocol",
  "unknown scale": "Unknown scale",
  "conflicting denominator": "Conflicting denominator",
  "unverified denominator": "Unverified denominator",
  "out of range": "Outside the stated scale",
  "unconfirmed by review": "Unconfirmed by review",
  "future date": "Later than this snapshot",
};

function scoreRow(r, full) {
  const source = r.board || r.source;
  const link = r.url ? `<a href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener"><span>${esc(source)}</span> ↗</a>` : `<span>${esc(source)}</span>`;
  const count = r.unit === "count" && r.denominator;
  const raw = count ? `${r.score}/${r.denominator}` : r.unit === "percent" ? scoreText(r.score) : r.score;
  const scale = full && !count && r.scale && r.unit !== "percent" ? ` <span class="fsub">(<span>Scale</span> ${esc(r.scale)})</span>` : "";
  const number = full || count ? raw : scoreText(r.pct);
  const version = r.version ? `<span>Version</span> ${esc(r.version)}` : "";
  const origin = [esc(r.via), version, esc(r.instrument), esc(r.protocol)].filter(Boolean);
  if (r.observed) origin.push(`Checked ${esc(date(r.observed))}`);
  if (r.trials) origin.push(plural(r.trials, "trial"));
  if (r.denominator) origin.push(`<span>${num(r.denominator)} tasks</span>`);
  if (full && r.raw_unit) origin.push(`<span>Original unit</span> ${esc(r.raw_unit)}`);
  if (full && r.context_url && r.context_url !== r.url) {
    origin.push(`<a href="${esc(safeUrl(r.context_url))}" target="_blank" rel="noopener">Evaluation protocol ↗</a>`);
  }
  const system = [r.agent, r.model].filter(Boolean).map(esc).join(" + ");
  const reported = r.date ? `<span>${r.board === "Harbor Hub" ? "Submitted" : "Reported"}</span> ${esc(date(r.date))}` : "";
  const direction = {lower_is_better:"↓",higher_is_better:"↑"}[r.direction] || "";
  return `<div class="score-result">
    <p class="score-meta"><b>${esc(number)}</b>${scale} ${esc(r.metric)} ${direction} · ${[system, link, reported].filter(Boolean).join(" · ")}</p>
    ${origin.length ? `<p class="quiet-line">${origin.join(" · ")}</p>` : ""}
    ${full && r.reason ? `<p class="quiet-line">${esc(r.reason)}</p>` : ""}
    ${full && r.excluded ? `<span class="score-note">${esc(scoreNotes[r.excluded] || r.excluded)}</span>` : ""}
    ${full && r.quote ? `<blockquote>${esc(r.quote)}</blockquote>` : ""}
  </div>`;
}

const SCORE_PAGE = 30;
const scoreRows = (records, start) => records.slice(start, start + SCORE_PAGE).map(r => scoreRow(r, true)).join("");

const rankedScores = c => (c.score_evidence || []).slice().sort((a, b) => (b.pct ?? -1) - (a.pct ?? -1));

function scores(c, records = rankedScores(c)) {
  const lbs = (c.signals || {}).leaderboards || [];
  let meta = c.scorePct != null && c.best ? scoreRow(c.best, false)
    : `<p class="score-meta">${records.length ? "No comparable overall score" : "No score extracted"}</p>`;
  const pending = D.meta?.score_review?.items[c.id]?.rows;
  if (pending) meta += `<p class="quiet-line">${plural(pending, "result")} pending review</p>`;
  const gap = c.follow_up;
  if (gap) {
    const link = gap.url ? `<a href="${esc(safeUrl(gap.url))}" target="_blank" rel="noopener">${scoreText(gap.pct)} ↗</a>` : scoreText(gap.pct);
    meta += `<p class="score-gap">Higher result to check · ${link}<br>${esc(gap.model)} · ${esc(scoreNotes[gap.reason] || gap.reason)}</p>`;
  }
  if (records.length) {
    const more = records.length > SCORE_PAGE ? '<button type="button" class="more" data-more-scores>Show more results</button>' : "";
    meta += `<details><summary><span>Reported results</span> (${num(records.length)})</summary>${scoreRows(records, 0)}${more}</details>`;
  }
  return `<div class="score-card">${headroomGauge(c.scorePct, missingScore(c))}<div class="score-info">${meta}${lbs.length ? `<p class="quiet-line">Tracked by ${esc(lbs.join(", "))}</p>` : ""}</div></div>`;
}

function adapterHistory(id, prs) {
  const rows = D.adapterRows?.get(id) || [];
  const primary = rows[0];
  const history = primary?.pr_states || prs;
  const source = D.byId?.get(id)?.harbor_url;
  const hub = source ? `<a class="fl-a" href="${esc(safeUrl(source))}" target="_blank" rel="noopener">Harbor Hub ↗</a>` : "";
  const records = rows.map(row => {
    const listed = row.listed_prs || (row.pr && !row.pr_states ? [row.pr] : []);
    const links = listed.map(url => `<a href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${esc(url.replace("https://github.com/", "").replace("/pull/", "#"))}</a>`);
    return `<div class="sheet-entry"><span class="muted">Adapter List ${esc(row.sheet)}, row ${row.row}</span>
      <span class="st ${statusCls(row.status)}">${esc(statusWord(row.status))}</span>
      ${links.join(" · ")}
      ${row.mismatch ? `<p class="mm">${esc(row.mismatch)}</p>` : ""}</div>`;
  }).join("");
  if (!records && !history?.length) return hub;
  return `${hub}<div class="arow">${history?.length ? pullRequests(history) : ""}${records}</div>`;
}

function relatedWork(c) {
  const related = c.related_adapters;
  if (!related?.length) return "";
  const links = related.map(id => `<a href="#/b/${id}">${esc(D.byId.get(id).name)}</a>`);
  return `<p class="quiet-line"><span>Other entries sharing a paper, repository or dataset</span> · ${links.join(" · ")}</p>`;
}

function harbor(c) {
  const s = c.harbor || "none";
  const lines = [];
  if (c.packaged_by && c.packaged_by !== c.harbor_format && s !== "none") lines.push(`Packaged by ${PACKAGED[c.packaged_by] || c.packaged_by}.`);
  if (c.harbor_format && c.harbor_format !== "not_stated" && c.harbor_format !== "no") lines.push(`${HFORMAT[c.harbor_format]}.`);
  const q = (c.quotes || {}).harbor;
  return `<div class="hrow">${harborChip(s, "big", true)}</div>
    ${lines.length ? `<p class="line">${lines.map(text => `<span>${esc(text)}</span>`).join(" ")}${src(q)}</p>` : ""}
    ${adapterHistory(c.id, c.adapter_prs) || (s === "none" && !D.children?.has(c.id) ? `<p class="quiet-line">Not on the Adapter List yet.</p>` : "")}
    ${relatedWork(c)}`;
}

const editionKind = { patch: "Patch", revision: "Revised evaluation", track: "Separate track", subset: "Subset" };

function childrenList(id) {
  const kids = D.children.get(id) || [];
  if (!kids.length) return "";
  const releases = new Map((D.cand.get(id)?.children || []).map(k => [k.id, k]));
  const rows = kids.map(k => {
    const child = releases.get(k.id) || {};
    const kind = editionKind[child.edition?.kind] || RELATION_TAG[child.relation] || "Related";
    const info = [kind, child.tasks_count && plural(child.tasks_count, "task"), TASKS[child.tasks]?.[0]].filter(Boolean);
    const score = child.score_pct == null ? "" : scoreText(child.score_pct);
    return `<li><a href="#/b/${k.id}"><span><b>${esc(k.name)}</b><small>${info.join(" · ")}</small></span>
      <span class="edition-meta">${levelChip(child.level, "sm")}${score ? `<strong>${score}</strong>` : ""}${k.harbor ? harborChip(k.harbor, "sm") : ""} <span aria-hidden="true">›</span></span></a></li>`;
  });
  return `<section class="isec"><h3>Versions and subsets <span class="n">${kids.length}</span></h3>
    <p class="quiet-line">Only editions with their own supporting evidence have separate scores and priorities.</p>
    <ul class="kids">${rows.join("")}</ul></section>`;
}

function head(b, opts, extra = "") {
  const ak = areaKey(b.area);
  const aname = D.areaName.get(ak) || "No area yet";
  const query = new URLSearchParams({ h: "all" });
  if (b.state && b.state !== "child") query.set("queue", b.state);
  const domain = `#/area/${ak}?${query}`;
  const source = b.sub_inferred ? "Inferred from the benchmark description" : b.domain_source === "profile" ? "Classified from primary sources" : "";
  const sub = b.area == null ? "" : `<span class="sep">›</span><a href="${domain}&amp;sub=${encodeURIComponent(subKey(b))}"${source ? ` title="${source}"` : ""}>${esc(subKey(b))}</a>`;
  return `<header class="ihead">
    <div class="crumb"><a href="${domain}">${areaIcon(b.area, 15)}<span>${esc(aname)}</span></a>${sub}</div>
    <h2 class="iname">${esc(b.name)}${extra}</h2>
    ${opts.lede ? `<p class="lede">${esc(opts.lede)}</p>` : ""}
    <div class="itags">${opts.tags || ""}<span class="mode" title="${esc((MODE[b.mode] || [""])[1] || "")}">${modeWord(b.mode)}</span>${b.mm ? `<span class="mode">Multimodal</span>` : ""}${harborChip(b.harbor, "sm")}</div>
  </header>`;
}

function foot(b, full) {
  const bits = [];
  if (b.published) bits.push(`Published ${date(b.published)}`);
  if (b.first_seen) bits.push(`first seen ${date(b.first_seen)}`);
  if (b.read_at) bits.push(`reviewed ${date(b.read_at)}`);
  bits.push(`<span class="mono">${esc(b.id)}</span>`);
  return `<footer class="ifoot"><span>${bits.join(" · ")}</span>${full ? "" : `<a class="open" href="#/b/${b.id}">Open full page ↗</a>`}</footer>`;
}

export function renderCandidate(c, full, records = rankedScores(c)) {
  const isNew = c.new ? `<span class="newtag" title="Published up to 30 days ago, using first seen if undated">new</span>` : "";
  const manual = c.manual_review;
  return `${head(c, { lede: c.highlight, tags: levelChip(c.level) }, isNew)}
    ${linkButtons(c.links)}
    ${attentionStrip(c.att)}
    <section class="isec prio ${c.level || "medium"}">
      <div class="prio-top"><h3>${manual ? "Manual priority" : "Priority rationale"}</h3>${levelChip(c.level, "big")}</div>
      ${manual?.reason ? `<p class="review-reason">${esc(manual.reason)}</p>` : ""}
      ${c.done ? `<p class="prio-note">Already in Harbor, kept here for reference.</p>` : ""}
      ${manual ? `<div class="review-auto"><span>Automatic priority</span> ${levelChip(c.auto_level, "sm")}</div>` : ""}
      <ul class="reasons">${(c.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      ${c.verification ? `<details><summary>Evidence review</summary><p>${esc(c.verification.note)}</p><blockquote>${esc(c.verification.quote)}</blockquote><p>${esc(c.verification.checked)}</p></details>` : ""}
      ${taskScope(c.task_scope)}
      ${reportLeads(c.report_leads)}
      ${reportReadings(c.report_readings)}
      ${reviewEditor(c)}
      ${reviewHistory(c.id)}
    </section>
    ${childrenList(c.id)}
    <section class="isec"><h3>Best recorded score &amp; headroom</h3>${scores(c, records)}</section>
    <section class="isec what"><h3>What it measures</h3>
      ${c.problem ? `<p><span class="k">Problem</span>${esc(c.problem)}</p>` : ""}
      ${c.design ? `<p><span class="k">Scoring</span>${esc(c.design)}</p>` : ""}
      ${(c.quotes || {}).highlight ? src(c.quotes.highlight) : ""}
    </section>
    <section class="isec"><h3>What is released</h3>${released(c)}</section>
    <section class="isec"><h3>Harbor status</h3>${harbor(c)}</section>
    ${foot(c, full)}`;
}

export function renderOther(b, det, full) {
  const d = det || {};
  const ak = areaKey(b.area);
  const aname = D.areaName.get(ak) || "No area yet";
  let stateTag = `<span class="state quiet">${esc(STATE[b.state] || b.state)}</span>`, note = "";
  if (b.state === "child") {
    const p = D.byId.get(b.parent);
    stateTag = `<span class="state child">${RELATION_TAG[d.relation] || "Part"}</span>${levelChip(d.assessment?.level)}`;
    note = `<p class="state-note">This is ${RELATION[d.relation] || "part of"} <a href="#/b/${b.parent}">${esc(p ? p.name : b.parent)}</a>. ${d.assessment ? "Scores and priority apply to this edition only." : "No separate assessment yet."}</p>`;
  } else if (b.state === "not_profiled") {
    const q = D.queue.get(ak).filter(row => row.state === "not_profiled").length;
    stateTag = `<span class="state wait">${STATE[b.state]}</span>`;
    note = `<p class="state-note">A paper, README or project page still needs review. One of ${num(q)} waiting in ${esc(aname)}.</p>`;
  } else if (b.state === "unreadable") {
    note = `<p class="state-note">${esc(d.why_not || "The available material was insufficient for review.")}</p>`;
  } else if (b.state === "excluded") {
    note = `<p class="state-note"><span>Left out at the first read</span>${d.read_at ? ` (<span>${date(d.read_at)}</span>)` : ""} · <span>${esc(d.why_not || "no reason recorded")}</span></p>`;
  }
  const hs = b.harbor || "none";
  return `${head(b, { tags: stateTag })}
    ${note}
    ${reviewHistory(b.id)}
    ${det === undefined ? `<p class="quiet-line">Loading what is known…</p>` : linkButtons(d.links)}
    ${attentionStrip(b.att)}
    ${d.assessment ? `<section class="isec what">
      <h3>${esc(editionKind[d.edition.kind])} · ${esc(d.edition.name)}</h3>
      <p>${esc(d.edition.change)} <a href="${esc(safeUrl(d.edition.url))}" target="_blank" rel="noopener">Source ↗</a></p>
      <p>${esc(d.design)}</p></section>
      <section class="isec"><h3>Best recorded score &amp; headroom</h3>${scores({ ...d.assessment, scorePct: d.assessment.score_pct })}</section>
      <section class="isec"><h3>What is released</h3>${released(d)}</section>
      <section class="isec"><h3>Priority rationale</h3><ul class="reasons">${d.assessment.reasons.map(r => `<li>${esc(r)}</li>`).join("")}</ul></section>` : ""}
    ${!d.assessment && d.summary ? `<section class="isec"><h3>From the source</h3><p class="summary">${esc(plainText(d.summary))}</p>${d.sources?.length ? `<p class="quiet-line">Found in ${esc(d.sources.join(", "))}</p>` : ""}</section>` : ""}
    <section class="isec"><h3>Harbor status</h3>
      <div class="hrow">${harborChip(hs, "big", true)}</div>
      ${d.packaged_by && hs !== "none" ? `<p class="line">Packaged by ${esc(PACKAGED[d.packaged_by] || d.packaged_by)}.</p>` : ""}
      ${adapterHistory(b.id, d.adapter_prs)}
    </section>
    ${childrenList(b.id)}
    ${foot(b, full)}`;
}

function bindScorePages(el, ranked) {
  const more = el.querySelector("[data-more-scores]");
  if (!more) return;
  let start = SCORE_PAGE;
  more.onclick = () => {
    more.insertAdjacentHTML("beforebegin", scoreRows(ranked, start));
    start += SCORE_PAGE;
    if (start >= ranked.length) more.remove();
  };
}

export function renderBench(el, id, full) {
  el.dataset.id = id;
  const c = D.cand.get(id);
  if (c) {
    const show = () => {
      const ranked = rankedScores(c);
      el.innerHTML = renderCandidate(c, full, ranked);
      bindScorePages(el, ranked);
    };
    if (!c.detail_file || c.score_evidence) show();
    else {
      el.innerHTML = `${head(c, { lede: c.highlight, tags: levelChip(c.level) })}<p class="muted" role="status">Loading evidence…</p>`;
      details(c.detail_file).then(all => {
        Object.assign(c, all[id]);
        if (el.dataset.id === id) show();
      }, () => {
        if (el.dataset.id !== id) return;
        el.querySelector('[role="status"]').innerHTML = '<span>Could not load the evidence.</span> <button type="button" class="more">Try again</button>';
        el.querySelector("button.more").onclick = () => renderBench(el, id, full);
      });
    }
    return true;
  }
  const b = D.byId.get(id);
  if (!b) { el.innerHTML = `<div class="empty"><p>No benchmark with the id <span class="mono">${esc(id)}</span>.</p><p><a href="#/">Back to Observatory</a></p></div>`; return false; }
  el.innerHTML = renderOther(b, undefined, full);
  details().then((all) => {
    if (el.dataset.id !== id) return;
    const detail = all[id] || {};
    el.innerHTML = renderOther(b, detail, full);
    if (detail.assessment) bindScorePages(el, rankedScores(detail.assessment));
  }).catch(() => {
    if (el.dataset.id === id) el.innerHTML = renderOther(b, {}, full);
  });
  return true;
}
