import { D, candidatesIn } from "./data.js";
import {
  areaIcon, areaKey, esc, HARBOR, HARBOR_FILTER, PRIORITY_FILTERS, levelLabel, num,
  parseHash, scoreText, missingScore, priorityKey, setQuery,
} from "./util.js";

const priority = PRIORITY_FILTERS.map(lv => [lv, levelLabel(lv).replace("Priority · ", "")]);
const harbor = HARBOR_FILTER.filter(([key]) => key !== "all");
const lenses = { priority, harbor };

export function mountDomains(host) {
  const { q } = parseHash();
  let lens = q.map === "harbor" ? "harbor" : "priority";
  let filter = lenses[lens].some(([value]) => q.pin === value) ? q.pin : "";
  const rows = D.areas.map(area => {
    const key = areaKey(area.area);
    const list = [...candidatesIn(key)].sort((a, b) => a.id.localeCompare(b.id));
    return { area, key, list };
  }).filter(row => row.list.length);

  host.innerHTML = `<header class="map-head">
      <div><h2>Main candidates by domain</h2>
        <p>Each square opens one candidate. Entries stay in ID order when you switch views.</p></div>
      <div class="seg" role="group" aria-label="Colour squares by">
        <button type="button" data-map="priority">Sampling priority</button>
        <button type="button" data-map="harbor">Harbor status</button>
      </div>
    </header>
    <div class="map-key" aria-label="Highlight candidates"></div>
    <div class="map-rows">${rows.map(({ area, key, list }) => `<div class="map-row" data-domain="${key}">
      <a class="map-name" title="${esc(area.name)}">${areaIcon(area.area, 16)}${esc(area.name)}</a>
      <div class="map-field${list.length <= 4 ? " with-names" : ""}">${list.map((c, i) => `<button type="button" tabindex="${i ? -1 : 0}" data-inspect="${esc(c.id)}"
        aria-label="${esc(c.name)} · ${levelLabel(priorityKey(c))} · ${esc((HARBOR[c.harbor] || HARBOR.none)[0])}">${list.length <= 4 ? esc(c.name) : ""}</button>`).join("")}</div>
      <a class="map-count"></a>
    </div>`).join("")}</div>
    <div class="map-tip" role="tooltip" hidden></div>`;
  const legend = host.querySelector(".map-key");
  const tip = host.querySelector(".map-tip");
  // Let the panel resize freely and reflow the grid once the window settles.
  const grid = host.querySelector(".map-rows");
  let settle;
  new ResizeObserver(([entry]) => {
    const width = entry.contentRect.width + "px";
    clearTimeout(settle);
    if (!grid.style.width) grid.style.width = width;
    else if (grid.style.width !== width) settle = setTimeout(() => { grid.style.width = width; }, 150);
  }).observe(host);
  const fields = Array.from(host.querySelectorAll(".map-row"));
  const value = c => lens === "priority" ? priorityKey(c) : c.hgroup;
  function draw() {
    for (const b of host.querySelectorAll("[data-map]")) b.setAttribute("aria-pressed", b.dataset.map === lens);
    const items = [["", "All"], ...lenses[lens]];
    legend.innerHTML = items.map(([k, label]) => {
      const count = k ? D.candidates.filter(c => value(c) === k).length : D.candidates.length;
      return `<button type="button" data-pin="${k}" aria-pressed="${filter === k}" ${count ? "" : "disabled"}>
        ${k ? `<i data-tone="${k}"></i>` : ""}${label} <b>${num(count)}</b></button>`;
    }).join("");
    const params = new URLSearchParams({ h: lens === "harbor" && filter ? filter : "all" });
    if (lens === "priority" && filter) params.set("lv", filter);
    fields.forEach((field, i) => {
      const { key, list, area } = rows[i];
      const count = filter ? list.filter(c => value(c) === filter).length : list.length;
      const amount = field.querySelector(".map-count");
      amount.textContent = filter ? `${num(count)} / ${num(list.length)}` : num(count);
      amount.setAttribute("aria-label", `Open ${num(count)} candidates in ${area.name}`);
      for (const link of field.querySelectorAll("a")) link.href = `#/area/${key}?${params}`;
      field.querySelectorAll("button").forEach((cell, j) => {
        const tone = value(list[j]);
        if (cell.dataset.tone !== tone) cell.dataset.tone = tone;
        cell.classList.toggle("dim", Boolean(filter && filter !== tone));
      });
    });
  }
  host.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.map) { lens = b.dataset.map; filter = ""; }
    else if (b.hasAttribute("data-pin")) filter = filter === b.dataset.pin ? "" : b.dataset.pin;
    else return;
    setQuery({ map: lens === "harbor" ? lens : "", pin: filter });
    draw();
    if (b.hasAttribute("data-pin")) legend.querySelector(`[data-pin="${b.dataset.pin}"]`).focus({ preventScroll: true });
  });
  function show(e) {
    const c = D.cand.get(e.target.dataset.inspect);
    if (!c) return;
    const rect = e.target.getBoundingClientRect();
    tip.innerHTML = `<b>${esc(c.name)}</b><br>${levelLabel(priorityKey(c))} · ${esc((HARBOR[c.harbor] || HARBOR.none)[0])}
      <br>${esc(c.id)} · ${c.scorePct == null ? missingScore(c) : `Best full-set result ${scoreText(c.scorePct)}`}`;
    tip.hidden = false;
    tip.style.left = Math.max(8, Math.min(innerWidth - tip.offsetWidth - 8, rect.left - 16)) + "px";
    tip.style.top = (rect.top > tip.offsetHeight + 14 ? rect.top - tip.offsetHeight - 9 : rect.bottom + 9) + "px";
  }
  function hide() { tip.hidden = true; }
  host.addEventListener("pointerover", show);
  host.addEventListener("focusin", show);
  for (const event of ["pointerout", "focusout", "click"]) host.addEventListener(event, hide);
  host.addEventListener("keydown", e => {
    const cell = e.target.closest("[data-inspect]");
    if (!cell) return;
    if (e.key === "Escape") return hide();
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    const cells = [...cell.parentElement.children];
    const stride = getComputedStyle(cell.parentElement).gridTemplateColumns.split(" ").length;
    const offset = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -stride, ArrowDown: stride }[e.key];
    const next = cells[cells.indexOf(cell) + offset];
    if (next) { cell.tabIndex = -1; next.tabIndex = 0; next.focus(); }
  });
  draw();
}
