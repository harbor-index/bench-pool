import { D, details, isRoutineLevel, ROUTE_LABELS, selectionRoute } from "./data.js";
import { selectedForSampling } from "./selection.js";
import { brand } from "./brands.js";
import { pullRequests } from "./adapters.js";
import { reviewEditor, reviewHistory } from "./review-controls.js";
import {
  esc, safeUrl, scoreText, num, taskCount, short, date, plural, areaIcon, areaKey, subKey, levelChip, harborChip, PACKAGED, LEVEL,
  modeWord, MODE, TASKS, TRAJ, ORACLE, VERIFIER, ORIGIN, PURPOSE, HFORMAT, LINK_KIND, RELATION, RELATION_TAG, glyph,
  statusWord, statusCls, STATE, plainText, evaluationText, editionLabel,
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
    a.stars ? `<div class="akpi stars">${glyph("stars")}<b>${short(a.stars)}</b><span>GitHub ${a.stars === 1 ? "star" : "stars"}</span></div>` : "",
    a.cites ? `<div class="akpi cites">${glyph("cites")}<b>${short(a.cites)}</b><span>${a.cites === 1 ? "citation" : "citations"}</span></div>` : "",
  ].filter(Boolean);
  return cells.length ? `<div class="akpis">${cells.join("")}</div>` : "";
}

function reportReadings(rows) {
  if (!rows?.length) return "";
  const items = rows.map(r => {
    const page = /^page-(\d+)$/.exec(r.block);
    const url = page ? r.url.split("#")[0] + "#page=" + page[1] : r.url;
    const source = r.asset ? `<a href="${esc(safeUrl(r.asset))}" target="_blank" rel="noopener">Chart ↗</a>` : "";
    return `<li><a href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${brand(r.model)}${esc(r.model)} ↗</a>
      · ${esc(r.label)} · ${esc(r.value)} · ${esc(r.block)} ${source}
      ${r.attribution === "external" ? "<b>Third-party report</b>" : ""}
      <blockquote>${esc(r.quote)}</blockquote>
      <small>${esc(r.reader)} · ${esc(r.checked)}</small></li>`;
  });
  return `<details><summary>Release report excerpts</summary>
    <p>Chart values come from optical character recognition. We check the edition, task set and scoring protocol before comparing results.</p>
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
  const reports = (scope.reports || []).map(r =>
    `<li>${brand(r.model)}${link(r.url, r.model)} · ${esc(r.protocol_name)} · ${esc(r.published)}</li>`);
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
  "other population": "Separate evaluation set",
  "other metric": "Published metric with its own scoring rule",
  "secondary metric": "Secondary measure",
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
  "conflicting direction": "Review conflicts with the source’s ranking direction",
  "conflicting edition": "Conflicting edition references",
  "conflicting unit": "Review conflicts with the published unit",
  "conflicting scale": "Review conflicts with the published scale",
  "conflicting denominator": "Conflicting denominator",
  "unverified denominator": "Unverified denominator",
  "out of range": "Outside the stated scale",
  "unconfirmed by review": "Unconfirmed by review",
  "future date": "Result dated after this review",
};

function sourceLink(url, label) {
  return `<a href="${esc(safeUrl(url))}" target="_blank" rel="noopener">${esc(label)} ↗</a>`;
}

function modelCoverage(coverage) {
  if (!coverage) return "";
  const { labels, dated, releases, subsets, unresolved } = coverage;
  if (!labels) {
    const limits = [subsets && plural(subsets, "subset result"), unresolved && plural(unresolved, "result with incomplete evidence", "results with incomplete evidence")];
    return `<p class="quiet-line">${limits.filter(Boolean).join(" · ")}</p>`;
  }
  const rows = releases.map(r => `<li>${sourceLink(r.url, r.model)} · ${esc(date(r.released))}</li>`);
  return `<details class="score-records"><summary>Model coverage · ${num(dated)} of ${plural(labels, "model label")} dated</summary>
    <p class="quiet-line">Includes main-set results in the benchmark’s own units. A model can appear under several labels.</p>
    ${rows.length ? `<p class="quiet-line">Most recent model releases in these sources</p><ul class="reasons">${rows.join("")}</ul>` : ""}
  </details>`;
}

function originalValue(r) {
  if (r.unit === "count" && r.denominator) return `${r.score}/${r.denominator}`;
  return r.unit === "percent" ? scoreText(r.score) : r.score;
}

function scoreRow(r, full, native = false) {
  const source = r.board || r.source;
  const link = r.url ? `<a href="${esc(safeUrl(r.url))}" target="_blank" rel="noopener"><span>${esc(source)}</span> ↗</a>` : `<span>${esc(source)}</span>`;
  const count = r.unit === "count" && r.denominator;
  const scale = full && !count && r.scale && r.unit !== "percent" ? ` <span class="fsub">(<span>Scale</span> ${esc(r.scale)})</span>` : "";
  const number = full || count || native ? originalValue(r) : scoreText(r.pct);
  const version = r.version && r.version !== "unknown" && !r.population_name?.includes(r.version)
    ? `<span>Version</span> ${esc(r.version)}` : "";
  const origin = [esc(r.via), version, esc(r.population_name), esc(r.instrument), esc(r.protocol)].filter(Boolean);
  if (r.reported_at && !r.date) origin.push(`Paper published ${esc(date(r.reported_at))}`);
  if (r.model_released) {
    const label = `Model released ${date(r.model_released)}`;
    origin.push(r.release_source ? sourceLink(r.release_source, label + " (matching label)") : esc(label));
  }
  if (r.run_source && r.run_source !== r.url) {
    const url = safeUrl(r.run_source);
    origin.push(url === "#" ? esc(r.run_source) : `<a href="${esc(url)}" target="_blank" rel="noopener">Run source ↗</a>`);
  }
  if (r.observed) origin.push(`Checked ${esc(date(r.observed))}`);
  if (r.trials) origin.push(plural(r.trials, "trial"));
  if (r.denominator) origin.push(`<span>${num(r.denominator)} tasks</span>`);
  if (full && r.raw_unit) origin.push(`<span>Original unit</span> ${esc(r.raw_unit)}`);
  if (r.context_url && r.context_url !== r.url) {
    origin.push(`<a href="${esc(safeUrl(r.context_url))}" target="_blank" rel="noopener">Evaluation protocol ↗</a>`);
  }
  const system = [r.agent, r.model].filter(name => name && name !== "unknown").map(name => brand(name) + esc(name)).join(" + ");
  const reported = r.date ? `<span>${r.board === "Harbor Hub" ? "Submitted" : "Reported"}</span> ${esc(date(r.date))}` : "Result date unavailable";
  const direction = {lower_is_better:"↓",higher_is_better:"↑"}[r.direction] || "";
  const value = `<b>${esc(number)}</b>${scale} ${esc(r.metric)} ${direction}`;
  if (native) {
    return `<details class="metric-line">
      <summary>${value} <span>${system}</span></summary>
      <p class="quiet-line">${[link, reported, ...origin].filter(Boolean).join(" · ")}</p>
      ${r.reason ? `<p class="quiet-line">${esc(r.reason)}</p>` : ""}
    </details>`;
  }
  return `<div class="score-result">
    <p class="score-meta">${value} · ${[system, link, reported].filter(Boolean).join(" · ")}</p>
    ${origin.length ? `<p class="quiet-line">${origin.join(" · ")}</p>` : ""}
    ${full && r.reason ? `<p class="quiet-line">${esc(r.reason)}</p>` : ""}
    ${full && r.excluded ? `<span class="score-note">${r.excluded === "other metric" ? "" : "Excluded · "}${esc(scoreNotes[r.excluded] || r.excluded)}</span>` : ""}
    ${full && !r.excluded && r.pct != null ? `<span class="score-note comparable">Full set · ${scoreText(r.pct)}</span>` : ""}
    ${full && r.quote ? `<blockquote>${esc(r.quote)}</blockquote>` : ""}
  </div>`;
}

const SCORE_PAGE = 30;
const scoreRows = (records, start) => records.slice(start, start + SCORE_PAGE).map(r => scoreRow(r, true)).join("");

const rankedScores = c => (c.score_evidence || []).slice().sort((a, b) =>
  (b.pct ?? -1) - (a.pct ?? -1) || Number(Boolean(a.via || a.edition_id)) - Number(Boolean(b.via || b.edition_id)));

function resultToCheck(gap, hasBest) {
  if (!Number.isFinite(gap?.pct)) return "";
  const link = gap.url ? `<a href="${esc(safeUrl(gap.url))}" target="_blank" rel="noopener">${scoreText(gap.pct)} ↗</a>` : scoreText(gap.pct);
  const source = [gap.metric, gap.model, gap.agent, gap.source, gap.date && date(gap.date)].filter(Boolean);
  const setup = [gap.version, gap.protocol].filter(t => t && t !== "unknown");
  const label = gap.version === "unknown" ? "Version unconfirmed" : hasBest ? "Higher result to check" : "Result to check";
  return `<aside class="score-gap"><b>${label} · ${link}</b>
    <p>${esc(source.join(" · "))}</p>
    <p>Unconfirmed · ${esc(scoreNotes[gap.reason] || gap.reason || "Evidence missing")}. Excluded from the full-set comparison.</p>
    ${gap.detail || setup.length ? `<details><summary>Why it needs checking</summary>
      ${gap.detail ? `<p>${esc(gap.detail)}</p>` : ""}${setup.length ? `<p>${esc(setup.join(" · "))}</p>` : ""}</details>` : ""}
  </aside>`;
}

function publishedMetrics(results, label, open) {
  if (!results.length) return "";
  const rows = results.map(r => scoreRow(r, false, true)).join("");
  return `<details class="score-records native-results"${open ? " open" : ""}>
    <summary>${label} (${num(results.length)})</summary>
    <p class="quiet-line">Best value for each metric, source and setup. ↑ Higher is better. ↓ Lower is better.</p>
    ${rows}</details>`;
}

// Model release dates and report dates describe different events.
function latestModel(c, best, records) {
  const release = c.coverage?.releases?.[0];
  if (!release) return "";
  const { model, released } = release;
  const same = r => r?.model === model && r.model_released === released;
  const title = `Latest dated model in these sources · ${esc(date(released))}`;
  const row = records.find(r => same(r) && r.population === "main" && (!r.excluded || r.excluded === "other metric"));
  const name = sourceLink(row?.url || release.url, model);
  const line = same(best) ? `${name} also holds the best full-set result.`
    : !row ? name
    : `${name} · <b>${esc(originalValue(row))}</b> ${esc(row.metric)}${row.excluded ? " · Separate metric, outside the full-set comparison" : ""}`;
  return `<div class="latest-model"><h4>${title}</h4><p>${line}</p></div>`;
}

function scores(c, records = rankedScores(c)) {
  const lbs = c.signals?.leaderboards || [];
  const best = c.scorePct != null && c.best && !c.best.excluded ? c.best : null;
  const pending = D.meta?.score_review?.items?.[c.id]?.rows;
  const { latest_result: latest, latest_model: model } = c.recent || {};
  const comparisons = Object.values(c.comparison_results || {});
  const native = c.reported || [];
  const direct = !best && !native.length ? records.filter(r =>
    !r.via && !r.edition_id && r.primary && r.excluded === "incomplete evidence" &&
    r.version && r.version !== "unknown" && r.setting === "unknown" && r.source !== "leaderboard") : [];
  const empty = records.length || native.length ? "No confirmed completion rate" : "No score extracted";
  const more = records.length > SCORE_PAGE ? '<button type="button" class="more" data-more-scores>Show more results</button>' : "";
  return `<section class="isec performance">
    <div class="result-heading"><h3>${best ? "Best full-set result" : "Full-set completion"}</h3>
      <a class="terms-link" href="#/about?step=results">How to read scores ↗</a></div>
    <div class="score-card"><div class="score-info">
      ${best ? scoreRow({ ...best, pct: c.scorePct }, false) : `<p class="score-meta">${empty}</p>`}
      ${best?.unit === "count" ? `<p class="quiet-line">${scoreText(c.scorePct)} of the scored units</p>` : ""}
      ${best?.self_reported ? '<p class="quiet-line">Self-reported result</p>' : ""}
      ${latestModel(c, best, records)}
      ${best?.quote ? `<details><summary>Source excerpt</summary><blockquote>${esc(best.quote)}</blockquote></details>` : ""}
      ${c.verification?.saturation
        ? `<div class="result-reading"><h4>What the results tell us</h4><p>${esc(c.verification.saturation)}</p></div>`
        : best ? `<p class="result-age">${best.date
        ? "This result describes the system and setup tested at the time."
        : "The best full-set result is undated. A recent source check cannot establish how current the run is."}</p>`
        : '<p class="result-age">The available results do not establish how well current models perform on the full set.</p>'}
      ${publishedMetrics(native.filter(r => !r.population || r.population === "main"), "Published metrics on the main set", !best)}
      ${direct.length ? `<details class="score-records" open><summary>Published results with unconfirmed setup</summary>
        ${direct.map(r => scoreRow(r, false, true)).join("")}</details>` : ""}
      ${latest ? `<h4>Latest dated full-set result in these sources</h4>${scoreRow(latest, false)}` : ""}
      ${model ? `<h4>Latest dated model release among comparable results</h4>${scoreRow(model, false)}` : ""}
      ${modelCoverage(c.coverage)}
      ${(c.table_sources || []).map(s => `<p class="quiet-line">${sourceLink(s.url, "Project leaderboard")} · ${plural(s.count, "result file")} reviewed</p>`).join("")}
      ${comparisons.length ? `<details class="score-records"><summary>Other evaluation sets (${comparisons.length})</summary>
        <p class="quiet-line">Each score applies to its own set. We compare full-set completion on the main evaluation.</p>
        ${comparisons.map(item => scoreRow(item, false)).join("")}</details>` : ""}
      ${publishedMetrics(native.filter(r => r.population && r.population !== "main"), "Published metrics on other sets", false)}
      ${pending ? `<p class="quiet-line">${plural(pending, "result")} pending review</p>` : ""}
      ${resultToCheck(c.follow_up, Boolean(best))}
      ${records.length ? `<details class="score-records"><summary><span>Reported results</span> (${num(records.length)})</summary>
          ${scoreRows(records, 0)}${more}</details>` : ""}
      ${lbs.length ? `<p class="quiet-line">Tracked by ${esc(lbs.join(", "))}</p>` : ""}
      ${reportLeads(c.report_leads)}${reportReadings(c.report_readings)}
    </div></div>
    ${evaluationScope(c)}
  </section>`;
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
    return `<div class="sheet-entry"><a href="#/adapters?sheet=${encodeURIComponent(row.sheet || "all")}&amp;find=${encodeURIComponent(id)}">Adapter List ${esc(row.sheet)}, row ${row.row}</a>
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
  const links = related.map(editionLink);
  return `<p class="quiet-line"><span>Other entries sharing a paper, repository or dataset</span> · ${links.join(" · ")}</p>`;
}

function harbor(c) {
  const s = c.harbor || "none";
  const lines = [];
  if (c.packaged_by && c.packaged_by !== c.harbor_format && s !== "none") lines.push(`Packaged by ${PACKAGED[c.packaged_by] || c.packaged_by}.`);
  if (c.harbor_format && c.harbor_format !== "not_stated" && c.harbor_format !== "no") lines.push(`${HFORMAT[c.harbor_format]}.`);
  const q = (c.quotes || {}).harbor;
  return `<div class="hrow">${harborChip(s, "big", true)}</div>
    ${lines.length ? `<p class="line">${lines.map(text => `<span>${esc(text)}</span>`).join(" ")}</p>${src(q)}` : ""}
    ${c.harbor_format_url ? `<a href="${esc(safeUrl(c.harbor_format_url))}" target="_blank" rel="noopener">Harbor package ↗</a>` : ""}
    ${adapterHistory(c.id, c.adapter_prs)}
    ${relatedWork(c)}`;
}

const editionKind = { initial: "Initial release", patch: "Patch", revision: "Revised evaluation", track: "Separate track", subset: "Subset" };

function editionLink(id) {
  return `<a href="#/b/${esc(id)}">${esc(D.byId.get(id)?.name || id)} →</a>`;
}

function routeInfo(id) {
  return D.index && D.candidates ? selectionRoute(id) : null;
}

function editionReason(choice) {
  return choice?.options && choice.sample !== choice.options[0]
    ? "The preferred edition is below the threshold for routine sampling."
    : choice?.reason;
}

function seriesChoice(c) {
  const versions = (D.children.get(c.id) || []).map(k => routeInfo(k.id)).filter(Boolean);
  const selected = versions.filter(selectedForSampling);
  const choices = selected.map(v => {
    const overlaps = versions.filter(r => r.route === "duplicate" && r.sampling?.sample === v.id);
    return `<div class="chosen-edition"><h3>${editionLink(v.id)} <span>${esc(ROUTE_LABELS[v.route])}</span></h3>
      ${v.sampling?.reason ? `<p>${esc(editionReason(v.sampling))}</p>` : ""}
      ${overlaps.length ? `<p class="overlap"><b>Overlapping tasks</b> ${overlaps.map(r => editionLink(r.id)).join(", ")}</p>` : ""}
    </div>`;
  });
  const open = versions.filter(r => r.route === "undecided");
  const pending = open.length ? `<p class="quiet-line">Overlap still under review · ${open.map(v => editionLink(v.id)).join(", ")}</p>` : "";
  return `<section class="series-choice" aria-label="Edition choice">
    <h3>${choices.length ? "Where to start" : "No edition selected for routine sampling"}</h3>
    ${choices.join("")}${pending}</section>`;
}

function childrenList(id, releases) {
  const kids = D.children.get(id) || [];
  if (!kids.length) return "";
  const byId = new Map((releases || []).map(k => [k.id, k]));
  const reviewed = k => Boolean(byId.get(k.id)?.edition);
  const rows = [...kids].sort((a, b) => reviewed(b) - reviewed(a)).map(k => {
    const row = routeInfo(k.id);
    const child = byId.get(k.id) || row || {};
    const kind = editionKind[child.edition?.kind] || RELATION_TAG[child.relation] || "Related";
    const info = [kind, child.tasks_count && plural(child.tasks_count, "scored unit"), TASKS[child.tasks]?.[0]].filter(Boolean);
    const best = child.best;
    const score = child.score_pct == null || !best ? "" : scoreText(child.score_pct);
    const run = score && [best.model, best.agent, best.date ? date(best.date) : "Result date unavailable"].filter(Boolean).join(" · ");
    const level = k.level ?? child.level;
    const sample = isRoutineLevel(level) && (row?.sampling || child.sampling);
    const choice = !sample ? "" : sample.sample === k.id ? "Representative edition" : sample.sample
      ? `Use ${D.byId.get(sample.sample)?.name || sample.sample}` : "Edition undecided";
    const outcome = [choice, !["duplicate", "undecided"].includes(row?.route) && ROUTE_LABELS[row?.route]].filter(Boolean);
    return `<li><a href="#/b/${esc(k.id)}"><span><b>${esc(k.name)}</b><small>${esc(info.join(" · "))}</small>
      ${run ? `<small>${esc(run)}</small>` : ""}${outcome.length ? `<small class="sample-choice">${esc(outcome.join(" · "))}</small>` : ""}</span>
      <span class="edition-meta">${levelChip(level, "sm") || "Unrated"}${score ? `<strong title="Best full-set result">${score}</strong>` : ""}${k.harbor ? harborChip(k.harbor, "sm") : ""} <span aria-hidden="true">›</span></span></a></li>`;
  });
  return `<section class="isec"><h3>Versions and subsets <span class="n">${kids.length}</span></h3>
    <p class="quiet-line">Each version keeps its own priority and full-set results. Several versions can represent distinct tasks.</p>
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
    <div class="crumb"><a href="${domain}">${areaIcon(b.area, 15)}<span>${esc(aname)}</span></a>${sub}
      <a class="mono" href="#/b/${esc(b.id)}">${esc(b.id)}</a></div>
    <h2 class="iname">${esc(b.name)}${extra}</h2>
    ${opts.lede ? `<p class="lede">${esc(opts.lede)}</p>` : ""}
    <div class="itags">${opts.tags || ""}<span class="mode" title="${esc((MODE[b.mode] || [""])[1] || "")}">${modeWord(b.mode)}</span>${b.mm ? `<span class="mode">Multimodal</span>` : ""}${harborChip(b.harbor, "sm", true)}</div>
  </header>`;
}

function foot(b, full) {
  const bits = [];
  if (b.published) bits.push(`Published ${date(b.published)}`);
  if (b.first_seen) bits.push(`first seen ${date(b.first_seen)}`);
  if (b.read_at) bits.push(`reviewed ${date(b.read_at)}`);
  return `<footer class="ifoot"><span>${bits.join(" · ")}</span>${full ? "" : `<a class="open" href="#/b/${b.id}">Open full page ↗</a>`}</footer>`;
}

function evidenceLinks(urls = []) {
  return urls.map((url, i) =>
    `<a class="fl-a" href="${esc(safeUrl(url))}" target="_blank" rel="noopener">Source${urls.length > 1 ? ` ${i + 1}` : ""} ↗</a>`).join(" · ");
}

function reviewEvidence(review) {
  if (!review?.evidence) return "";
  const { evidence } = review;
  function excerpt(item) {
    return `<blockquote>${esc(item.quote)}<footer>${evidenceLinks(item.urls)}</footer></blockquote>`;
  }
  const labels = { design: "Task design", results: "Reported findings", limitation: "Limitations" };
  const groups = Object.entries(evidence).map(([key, item]) =>
    `<details><summary>${esc(labels[key] || key)}</summary>${excerpt(item)}</details>`);
  return `<div class="review-path">${groups.join("")}</div>`;
}

function sampling(c) {
  if (!c.sampling || !isRoutineLevel(c.level)) return "";
  const { sample } = c.sampling;
  const reason = editionReason(c.sampling);
  const choice = sample === c.id ? "This entry represents the tasks" : sample
    ? `Use ${editionLink(sample)}` : "No edition selected";
  return `<section class="isec edition-choice"><h3>Edition choice</h3><strong>${choice}</strong>
    <p>${esc(reason || "No reason recorded.")}</p></section>`;
}

function priorityReview(c) {
  const manual = c.manual_review;
  const v = c.verification;
  const star = level => levelChip(level, "big") || '<span class="muted">Unrated</span>';
  const assessment = [v?.note, v?.gap].filter(Boolean);
  const background = (c.reasons || []).filter(reason => !assessment.includes(reason));
  const byline = [v?.model, v?.checked && date(v.checked)].filter(Boolean);
  return `<div class="prio-top"><h3>Sampling priority</h3>${star(c.level)}</div>
    <p class="priority-action">${LEVEL[c.level]?.[2] || (v?.gap || c.needs_evidence ? "More evidence needed" : "Review pending")}</p>
    ${nextAction(c)}
    ${manual ? `<p class="review-reason">${esc(manual.reason || `Reviewed by ${manual.actor}`)}</p>
      <div class="review-auto"><span>Automatic priority</span> ${star(c.auto_level)}</div>` : ""}
    ${assessment.map(text => `<p>${esc(text)}</p>`).join("")}
    ${!assessment.length && !background.length && !manual ? '<p>No priority assessment available.</p>' : ""}
    ${byline.length ? `<p class="quiet-line">Research review · ${brand(v?.model)}${esc(byline.join(" · "))}</p>` : ""}
    ${reviewEvidence(v)}
    ${background.length ? `<details class="review-evidence" ${v?.note ? "" : "open"}>
      <summary>Benchmark context</summary><ul class="reasons">${background.map(r => `<li>${esc(r)}</li>`).join("")}</ul></details>` : ""}`;
}

function evaluationScope(c) {
  if (!c.evaluation) return "";
  const counts = [
    c.tasks_count && plural(c.tasks_count, "scored unit"),
    c.collection_count && `${num(c.collection_count)} in the collection`,
    c.scope_sources?.length && evidenceLinks(c.scope_sources),
  ].filter(Boolean);
  const sets = Object.entries(c.populations || {}).map(([key, group]) =>
    `<div><b>${key === "main" ? "Main evaluation" : "Other set"} · ${esc(group.name)}</b>
      ${group.count ? `<span class="set-count">${plural(group.count, "scored unit")}</span>` : ""}
      <p>${esc(group.protocol)}</p></div>`);
  return `<div class="what"><p><span class="k">Evaluation scope</span>${esc(evaluationText(c.evaluation, c))}</p>
    ${counts.length ? `<p><span class="muted">${counts.join(" · ")}</span></p>` : ""}
    ${sets.length ? `<details class="set-protocol"><summary>What earns credit</summary>${sets.join("")}</details>` : ""}
  </div>`;
}

function editionChanges(edition) {
  if (!edition) return "";
  const fields = [["tasks", "Tasks"], ["environment", "Environment"], ["grading", "Grading"]];
  const changes = fields.filter(([key]) => edition[key]).map(([key, label]) =>
    `<span>${label} · ${esc(edition[key])}</span>`);
  return `<div class="edition-change">
    <h4>${esc(editionKind[edition.kind] || "Edition")}${edition.name ? ` · ${esc(edition.name)}` : ""}</h4>
    <p>${esc(edition.change)} ${edition.url ? `<a href="${esc(safeUrl(edition.url))}" target="_blank" rel="noopener">Source ↗</a>` : ""}</p>
    ${edition.compared_to && changes.length ? `<p class="edition-diff">Compared with ${esc(edition.compared_to)} ${changes.join("")}</p>` : ""}
    ${src(edition.quote)}
  </div>`;
}

function nextAction(c) {
  const row = routeInfo(c.id);
  const key = row?.route;
  if (!ROUTE_LABELS[key]) return "";
  const url = key === "adapt" ? `#/adapters?v=suggest&amp;sfind=${encodeURIComponent(c.id)}`
    : key === "targeted" ? "#/?stage=medium" : key === "defer" ? "#/?stage=low" : `#/?stage=${key}`;
  const next = key === "duplicate" && c.sampling?.sample
    ? `The review selected ${editionLink(c.sampling.sample)}`
    : key === "covered" && row.covered_by ? `The same tasks are covered by ${editionLink(row.covered_by)}`
    : key === "adapt" ? "Tasks are accessible and the grading method is documented."
    : key === "access" ? "Confirm access to the tasks before starting an adapter."
    : key === "grading" ? "Check how to grade submissions before starting an adapter."
    : "";
  return `<div class="next-action ${key}"><a href="${url}">${esc(ROUTE_LABELS[key])} →</a>
    ${next ? `<p>${next}</p>` : ""}</div>`;
}

function assessment(c, records) {
  const tasks = c.problem || c.design || c.edition ? `<section class="isec what task-design"><h3>What the tasks measure</h3>
      ${c.problem ? `<p>${esc(c.problem)}</p>` : ""}
      ${c.design ? `<p>${esc(c.design)}</p>` : ""}
      ${src(c.quotes?.highlight)}
      ${editionChanges(c.edition)}
    </section>` : "";
  return `<div class="assessment">
    <div>
      <section class="isec prio">
        ${priorityReview(c)}
        ${reviewEditor(c)}
        ${reviewHistory(c.id)}
      </section>
      ${tasks}
      <section class="isec release"><h3>Task access and grading</h3>${released(c)}${taskScope(c.task_scope)}</section>
    </div>
    <div>
      ${scores(c, records)}
      ${sampling(c)}
      <section class="isec disposition"><h3>Harbor status</h3>
        ${harbor(c)}
      </section>
      ${childrenList(c.id, c.children)}
    </div>
  </div>`;
}

export function renderCandidate(c, full, records = rankedScores(c)) {
  const isNew = c.new ? '<span class="newtag" title="Published up to 30 days ago, using first seen if undated">new</span>' : "";
  if (c.series_only) {
    return `${head(c, { tags: '<span class="mode">Series</span>' }, isNew)}
      ${seriesChoice(c)}
      ${childrenList(c.id, c.children)}
      ${linkButtons(c.links)}
      ${foot(c, full)}`;
  }
  const tag = esc(editionLabel(c) || "Main candidate");
  return `${head(c, { lede: c.highlight, tags: `<span class="mode">${tag}</span>` }, isNew)}
    ${linkButtons(c.links)}
    ${assessment(c, records)}
    ${attentionStrip(c.att)}
    ${foot(c, full)}`;
}

export function renderOther(b, det, full) {
  const d = det || {};
  const ak = areaKey(b.area);
  const aname = D.areaName.get(ak) || "No area yet";
  let stateTag = `<span class="state quiet">${esc(STATE[b.state] || b.state)}</span>`, note = "";
  if (b.state === "child") {
    const p = D.byId.get(b.parent);
    stateTag = `<span class="state child">${RELATION_TAG[d.relation] || "Linked version"}</span>`;
    const status = d.unconfirmed ? "The review could not confirm a separate edition. Its score and priority are unset."
      : d.assessment ? "Scores and priority apply to this edition only." : det === undefined ? "" : "No separate assessment yet.";
    note = `<p class="state-note">This is ${RELATION[d.relation] || "part of"} <a href="#/b/${b.parent}">${esc(p ? p.name : b.parent)}</a>. ${status}</p>`;
  } else if (b.state === "not_profiled") {
    const q = D.queue.get(ak).filter(row => row.state === "not_profiled").length;
    stateTag = `<span class="state wait">${STATE[b.state]}</span>`;
    note = `<p class="state-note">A paper, README or project page still needs review. One of ${num(q)} waiting in ${esc(aname)}.</p>`;
  } else if (b.state === "unreadable") {
    note = `<p class="state-note">${esc(d.why_not || "The available material was insufficient for review.")}</p>`;
  } else if (b.state === "excluded") {
    note = `<p class="state-note"><span>Excluded after review</span>${d.read_at ? ` (<span>${date(d.read_at)}</span>)` : ""} · <span>${esc(d.why_not || "no reason recorded")}</span></p>`;
  }
  const header = head(b, { tags: stateTag });
  if (det === undefined) return `${header}<p class="quiet-line" role="status">Loading evidence…</p>`;
  const item = { ...d, ...d.assessment, ...b, scorePct: d.assessment?.score_pct };
  return `${header}${note}
    ${linkButtons(d.links)}
    ${d.assessment ? assessment(item) : `
      ${d.identity_note ? `<p class="quiet-line">${esc(d.identity_note)}</p>` : ""}
      ${d.unconfirmed ? evaluationScope(d) : ""}
      ${d.summary ? `<section class="isec"><h3>From the source</h3><p class="summary">${esc(plainText(d.summary))}</p>
        ${d.sources?.length ? `<p class="quiet-line">Found in ${esc(d.sources.join(", "))}</p>` : ""}</section>` : ""}
      <section class="isec"><h3>Harbor status</h3>${harbor(item)}</section>
      ${childrenList(b.id, d.children)}
      ${reviewHistory(b.id)}`}
    ${attentionStrip(b.att)}
    ${foot(item, full)}`;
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
  if (!b) { el.innerHTML = `<div class="empty"><p>No benchmark with the id <span class="mono">${esc(id)}</span>.</p><p><a href="#/">Back to Overview</a></p></div>`; return false; }
  el.innerHTML = renderOther(b, undefined, full);
  details(b.detail_file).then((all) => {
    if (el.dataset.id !== id) return;
    const detail = all[id] || {};
    el.innerHTML = renderOther(b, detail, full);
    if (detail.assessment) bindScorePages(el, rankedScores(detail.assessment));
  }, () => {
    if (el.dataset.id !== id) return;
    el.querySelector('[role="status"]').innerHTML = '<span>Could not load the evidence.</span> <button type="button" class="more">Try again</button>';
    el.querySelector("button.more").onclick = () => renderBench(el, id, full);
  });
  return true;
}
