import { D, isRoutineLevel, matchesDomain, ROUTE_LABELS, selectionRoutes, suggestions } from "./data.js";
import { editionLabel, esc, LEVEL, LEVELS, levelChip, matchesName, num, parseHash, plural, setQuery, STATE } from "./util.js";

const destinations = ["adapt", "ready", "covered", "underway", "access", "grading"];
export const selectedForSampling = row => destinations.includes(row.route);
const byRoute = (rows, key) => rows.filter(r => r.route === key);
const group = (key, label, rows, level) => ({ key, label, rows, level });
const routeGroup = (rows, key) => group(key, ROUTE_LABELS[key], byRoute(rows, key));

// Each question has its own denominator. A linked version gets its own review.
export function selectionSteps(data = D, entries = selectionRoutes(data)) {
  const main = data.index.filter(b => !b.parent);
  const state = key => main.filter(b => b.state === key);
  const routine = entries.filter(b => isRoutineLevel(b.level));
  const selected = routine.filter(selectedForSampling);
  const pending = routeGroup(routine, "pending");
  const versions = entries.filter(b => b.parent);
  return [
    {
      key: "tracked", title: "Candidate review", label: "Main entries", rows: main,
      linked: data.index.filter(b => b.parent),
      unassessed: data.index.filter(b => b.parent && !b.next_step),
      note: "We look for tasks, data or findings other researchers can use. Each benchmark family counts once here.",
      groups: [
        group("main", "Main evaluations", state("candidate").filter(b => !b.series_only)),
        group("series", "Series pages", state("candidate").filter(b => b.series_only)),
        group("excluded", "Excluded after review", state("excluded")),
        group("unreadable", "Insufficient source material", state("unreadable")),
        group("not_profiled", "Awaiting first review", state("not_profiled")),
      ],
    },
    {
      key: "priority", title: "Sampling priority", label: "Candidates and versions", rows: entries,
      note: "We weigh typical tasks against the strongest relevant results. Three or four stars qualify an evaluation for edition review. Series pages carry no stars.",
      groups: [
        ...LEVELS.map(lv => group(lv, LEVEL[lv][2], entries.filter(b => b.level === lv), lv)),
        group("unrated", "More evidence needed", byRoute(entries, "unrated")),
        group("unread", "Review pending", byRoute(entries, "unread")),
      ],
      versions,
    },
    {
      key: "editions", title: "Edition choice", label: "Entries with 3–4 stars", rows: routine,
      awaiting: pending.rows.length > 0 && pending.rows.length === routine.length,
      note: "We compare entries with three or four stars. Where the tasks overlap, we prefer the edition with clearer grading. Distinct kinds of work can justify keeping both.",
      groups: [
        group("selected", "Selected for routine sampling", selected),
        routeGroup(routine, "duplicate"),
        routeGroup(routine, "undecided"),
        ...(pending.rows.length ? [pending] : []),
      ],
    },
    {
      key: "selected", title: "Next steps", label: "Selected entries", rows: selected,
      note: "We send tasks already in Harbor to quality review. Before suggesting an adapter, we check access, grading and work in progress.",
      groups: destinations.map(key => routeGroup(selected, key)),
    },
  ];
}

function countButton(key, rows, label, kind = "", content = num(rows.length)) {
  const unit = kind === "main" ? "main entries" : kind === "version" ? "versions" : "total";
  return `<button type="button" data-group="${key}" data-kind="${kind}"
    aria-label="${esc(label)} · ${unit} · ${num(rows.length)}" ${rows.length ? "" : "disabled"}>${content}</button>`;
}

function breakdown({ key, label, rows, level }, split, total) {
  const name = level ? `${levelChip(level, "sm")}<span>${label}</span>` : esc(label);
  const description = level ? `${plural(LEVEL[level][0], "star")} · ${label}` : label;
  const parts = split ? countButton(key, rows.filter(r => !r.parent), description, "main")
    + countButton(key, rows.filter(r => r.parent), description, "version") : "";
  const share = total ? rows.length / total * 100 : 0;
  const plan = `<span class="pick-label">${name}</span>
    <span class="pick-meter" aria-hidden="true" style="--share:${share}%" title="${num(rows.length)} of ${num(total)} · ${+share.toFixed(1)}%"></span>`;
  return `<div class="pick-row ${level || key}">
    ${countButton(key, rows, description, "", plan)}${parts}${countButton(key, rows, description)}
  </div>`;
}

function panel(step, index, steps) {
  const { key, title, label, rows, note, groups, versions } = step;
  const split = key !== "tracked";
  const n = (key, list, title) => {
    const text = list.length === 1 ? title.replace("entries", "entry").replace("versions", "version").replace("evaluations", "evaluation") : title;
    return countButton(key, list, text, "", `<b>${num(list.length)}</b> ${text}`);
  };
  const suggested = groups.find(g => g.key === "adapt");
  const main = rows.filter(b => !b.parent);
  const footer = key === "tracked" ? `<span>${n("linked", step.linked, "linked versions")}${step.unassessed.length ? ` · ${n("unassessed", step.unassessed, "without a separate review")}` : ""}</span>
      <a href="#/about?step=facts">How we choose candidates →</a>`
    : key === "priority" ? `<span>${n("editions", steps[2].rows, "for edition review")}</span><a href="#/about?step=priority">How we assign stars →</a>`
    : key === "editions" ? `<span>${n("selected", steps[3].rows, "selected entries")}</span><a href="#/about?step=handoff">How we compare editions →</a>`
    : `<a href="#/adapters?v=suggest">View ${plural(suggested.rows.length, "suggested adapter")} →</a>`;
  const summary = versions
    ? `${n("main", main, "main evaluations")} + ${n("versions", versions, "versions")} = ${n("priority", rows, "entries")}`
    : n(key, rows, label.toLowerCase());
  return `<section class="panel pick-step" data-stage="${key}" aria-labelledby="pick-${key}">
    <header><h2 id="pick-${key}"><span>${index + 1}</span> ${title}</h2>
      <div class="pick-sum">${summary}</div></header>
    <p>${note}</p>
    <div class="pick-table ${split ? "split-counts" : ""}">
      <div class="pick-row pick-columns">
        <span>${["Source review", "Sampling plan", "Version decision", "Harbor status"][index]}<span>Share</span></span>
        ${split ? "<span>Main</span><span>Versions</span>" : ""}<span>Total</span>
      </div>
      ${groups.map(g => breakdown(g, split, rows.length)).join("")}
    </div>
    <footer>${footer}</footer>
  </section>`;
}

function outcomes({ rows, groups }, editions) {
  if (editions.awaiting) return `<section class="pick-outcomes panel" aria-label="Current adapter suggestions">
    <a class="start-adapt" href="#/adapters?v=suggest"><b>${num(suggestions().length)}</b><span>Published adapter suggestions</span></a>
    ${countButton("pending", editions.rows, ROUTE_LABELS.pending, "", `<b>${num(editions.rows.length)}</b><span>${ROUTE_LABELS.pending}</span>`)}
  </section>`;
  const [adapt, ready, ...other] = groups;
  const count = g => `<b>${num(g.rows.length)}</b>`;
  const rest = other.filter(g => g.rows.length).map(g =>
    countButton(g.key, g.rows, g.label, "", `${count(g)} ${esc(g.label)}`));
  const start = `${count(adapt)}<span>${adapt.rows.length === 1 ? "Needs" : "Need"} adaptation</span>`;
  return `<section class="pick-outcomes panel" aria-label="Next steps for ${num(rows.length)} selected entries">
    ${adapt.rows.length ? `<a class="start-adapt" href="#/adapters?v=suggest">${start}</a>` : `<button disabled>${start}</button>`}
    ${countButton(ready.key, ready.rows, ready.label, "", `${count(ready)}<span>Ready for task review</span>`)}
    ${rest.length ? `<div>${rest.join("")}</div>` : ""}
  </section>`;
}

function resultRow(b) {
  const parent = b.parent && D.byId.get(b.parent);
  const type = b.parent ? `Version of ${parent?.name || b.parent}` : b.series_only ? "Series" : editionLabel(b) || "Main entry";
  const other = b.sampling?.sample;
  const action = b.route === "duplicate" && other ? `Use ${D.byId.get(other)?.name || other}`
    : ROUTE_LABELS[b.route] || (b.series_only ? "View versions" : b.parent ? "No separate review" : STATE[b.state]);
  return `<a href="#/b/${esc(b.id)}">
    <span><b>${esc(b.name)}</b><small>${esc(type)} · ${esc(b.id)}</small></span>
    ${levelChip(b.level, "sm") || (b.route ? "<span>Unrated</span>" : "<span></span>")}
    <span>${esc(action)}</span><span aria-hidden="true">›</span></a>`;
}

function showList(dialog, group, { kind = "", filter = "", page } = {}) {
  const { key, label, rows, level } = group;
  const { map, pin } = parseHash().q;
  const size = 10;
  let matches, start = (Math.max(1, parseInt(page, 10) || 1) - 1) * size;
  dialog.innerHTML = `<div class="pick-content">
    <header><h2 id="pick-title">${levelChip(level)} ${esc(label)}</h2>
      <button type="button" class="ib" aria-label="Close list">×</button></header>
    ${level ? `<p>${esc(LEVEL[level][1])}</p>` : ""}
    <div class="pick-filters">
      <input type="search" aria-label="Search this group" placeholder="Name, ID or domain" value="${esc(filter)}">
      <select aria-label="Entry type"><option value="">All entries</option><option value="main">Main entries</option><option value="version">Versions</option></select>
    </div>
    <div class="pick-results"></div>
    <div class="pick-pages"><span role="status"></span><button type="button" aria-label="Previous results">←</button>
    <button type="button" aria-label="Next results">→</button></div>
  </div>`;
  const input = dialog.querySelector("input"), select = dialog.querySelector("select");
  const results = dialog.querySelector(".pick-results");
  const [prev, next] = dialog.querySelectorAll(".pick-pages button");
  select.hidden = !rows.some(r => r.parent) || !rows.some(r => !r.parent);
  select.value = !select.hidden && ["main", "version"].includes(kind) ? kind : "";
  function draw() {
    const end = Math.min(start + size, matches.length);
    results.innerHTML = matches.slice(start, end).map(resultRow).join("") || '<p class="muted">No matching entries.</p>';
    results.scrollTop = 0;
    dialog.querySelector('[role="status"]').textContent = end ? `${num(start + 1)}–${num(end)} of ${num(matches.length)}` : "0 matches";
    prev.disabled = !start;
    next.disabled = end === matches.length;
    setQuery({ map, pin, stage: key, kind: select.value, filter: input.value, page: start ? start / size + 1 : "" });
  }
  function search() {
    const q = input.value.trim();
    matches = rows.filter(b =>
      (!select.value || (b.parent ? "version" : "main") === select.value)
      && (!q || matchesName(b.name, q) || matchesName(b.edition?.name, q) || matchesName(b.id, q) || matchesDomain(b, q)));
    if (start >= matches.length) start = 0;
    draw();
  }
  select.onchange = input.oninput = () => { start = 0; search(); };
  prev.onclick = () => { start -= size; draw(); };
  next.onclick = () => { start += size; draw(); };
  dialog.querySelector(".ib").onclick = () => dialog.close();
  dialog.onclick = e => {
    if (e.target === dialog) dialog.close();
    const link = e.target.closest(".pick-results a");
    if (!link || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    const selectionHash = location.hash;
    location.hash = link.hash;
    history.replaceState({ selectionHash }, "");
  };
  dialog.onclose = () => { if (dialog.isConnected) setQuery({ map, pin }); };
  search();
  dialog.showModal();
}

export function mountSelection(host) {
  const entries = selectionRoutes();
  const steps = selectionSteps(D, entries);
  const groups = new Map();
  const byId = new Map(entries.map(b => [b.id, b]));
  for (const step of steps) {
    for (const g of [step, ...step.groups]) groups.set(g.key, g);
  }
  groups.set("candidates", group("candidates", "Main candidates", D.candidates));
  groups.set("versions", group("versions", "Linked versions", steps[1].versions));
  groups.set("unassessed", group("unassessed", "Versions without a separate assessment", steps[0].unassessed));
  groups.set("linked", group("linked", "All linked versions", steps[0].linked));
  groups.set("reviewed", group("reviewed", "Reviewed main entries", steps[0].rows.filter(b => b.state === "candidate" || b.state === "excluded")));
  const awaiting = steps[2].awaiting;
  const path = [
    ["priority", "entries considered"],
    ["editions", "with 3–4 stars"],
    ...(awaiting ? [] : [["selected", "after edition review"]]),
  ].map(([key, label]) => {
    const { rows } = groups.get(key);
    return countButton(key, rows, label, "", `<b>${num(rows.length)}</b> ${label}`);
  });
  const panels = awaiting ? steps.slice(0, 2) : steps;
  host.innerHTML = outcomes(steps[3], steps[2]) + `<nav class="pick-path" aria-label="Sampling decisions">${path.join('<span aria-hidden="true">→</span>')}</nav>`
    + panels.map((step, index) => panel(step, index, steps)).join("") + '<dialog class="pick-list" aria-labelledby="pick-title"></dialog>';
  const dialog = host.querySelector("dialog");
  function open(q) {
    const g = groups.get(q.stage === "suggested" ? "adapt" : q.stage);
    if (g) showList(dialog, { ...g, rows: g.rows.map(b => byId.get(b.id) || b) }, q);
  }
  host.addEventListener("click", e => {
    const button = e.target.closest("[data-group]");
    if (button) open({ stage: button.dataset.group, kind: button.dataset.kind });
  });
  open(parseHash().q);
}
