/* Proportional ribbon flow chart in SVG: curved Sankey-inspired ribbons whose thickness reflects volume,
   paired with softly flowing particles and clickable stage cards. */
import { esc, num } from "./util.js";

export function bindFlowKeys(flow, activate) {
  flow.addEventListener("keydown", e => {
    if ((e.key === "Enter" || e.key === " ") && e.target.closest("[data-node]")) {
      e.preventDefault();
      activate(e);
    }
  });
}

export function flowChart(spine, side = [], opts = {}) {
  const W = opts.width || 1140, nw = opts.nodeW || 164, nh = opts.nodeH || 74;
  const n = spine.length;
  const gap = (W - n * nw) / Math.max(1, n - 1);
  const y0 = 14;
  const pos = new Map();
  spine.forEach((s, i) => pos.set(s.id, { x: i * (nw + gap), y: y0 }));
  const sideY = y0 + nh + 56;
  const bySrc = new Map();
  side.forEach((s) => { const l = bySrc.get(s.from) || []; l.push(s); bySrc.set(s.from, l); });
  for (const [from, sib] of bySrc) {
    const p = pos.get(from);
    const span = sib.length * nw + (sib.length - 1) * 14;
    const x0 = Math.max(0, Math.min(W - span, p.x + (nw - span) / 2));
    sib.forEach((s, k) => pos.set(s.id, { x: x0 + k * (nw + 14), y: sideY, small: true }));
  }
  const H = side.length ? sideY + nh + 6 : y0 + nh + 16;
  const maxC = Math.max(1, ...spine.map((s) => s.count || 0));

  const ribbons = [];
  const streams = [];
  for (let i = 0; i < n - 1; i++) {
    const a = pos.get(spine[i].id), b = pos.get(spine[i + 1].id);
    const x1 = a.x + nw, x2 = b.x, yc = a.y + nh / 2;
    const vol = Math.max(spine[i + 1].count || 0, 1);
    const t = Math.max(6, Math.min(34, 6 + Math.sqrt(vol / maxC) * 28));
    const cx1 = x1 + gap * 0.45, cx2 = x2 - gap * 0.45;
    const ribbonD = `M${x1},${yc - t / 2} C${cx1},${yc - t / 2} ${cx2},${yc - t / 2} ${x2},${yc - t / 2} L${x2},${yc + t / 2} C${cx2},${yc + t / 2} ${cx1},${yc + t / 2} ${x1},${yc + t / 2} Z`;
    const lineD = `M${x1 + 2},${yc} C${cx1},${yc} ${cx2},${yc} ${x2 - 2},${yc}`;
    const cls = spine[i + 1].cls || "";
    ribbons.push(`<path class="fl-ribbon ${cls}" d="${ribbonD}"/>`);
    streams.push(`<path class="fl-base ${cls}" d="${lineD}"/><path class="fl-flow ${cls}" d="${lineD}"/>`);
  }
  side.forEach((s) => {
    const a = pos.get(s.from), b = pos.get(s.id);
    const x1 = a.x + nw / 2, y1 = a.y + nh, x2 = b.x + nw / 2, y2 = b.y, my = (y1 + y2) / 2;
    const d = `M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${y2}`;
    streams.push(`<path class="fl-base side ${s.cls || ""}" d="${d}"/>`);
  });

  const node = (s) => {
    const p = pos.get(s.id), h = p.small ? nh - 12 : nh;
    const sel = opts.sel === s.id ? " sel" : "";
    const barW = s.count ? Math.max(1, Math.round((s.count / maxC) * (nw - 28))) : 0;
    return `<g class="fn ${s.cls || ""}${sel}${p.small ? " small" : ""}" data-node="${esc(s.id)}" tabindex="0" role="button" aria-pressed="${!!sel}" aria-label="${esc(s.label)}: ${s.count == null ? "—" : num(s.count)}">
      <rect class="fn-bg" x="${p.x}" y="${p.y}" width="${nw}" height="${h}" rx="14"/>
      <rect class="fn-bar" x="${p.x + 14}" y="${p.y + h - 8}" width="${barW}" height="3.5" rx="2"/>
      <text class="cnt" x="${p.x + 14}" y="${p.y + (p.small ? 25 : 30)}">${s.count == null ? "—" : num(s.count)}</text>
      <text class="lab" x="${p.x + 14}" y="${p.y + (p.small ? 44 : 52)}">${esc(s.label)}</text>
      ${s.note ? `<text class="note" x="${p.x + nw - 14}" y="${p.y + (p.small ? 25 : 30)}" text-anchor="end">${esc(s.note)}</text>` : ""}
    </g>`;
  };

  return `<svg class="flow" viewBox="-6 0 ${W + 12} ${H}" preserveAspectRatio="xMidYMid meet" role="group" aria-label="${esc(opts.label || "Flow chart")}">
    ${ribbons.join("")}
    ${streams.join("")}
    ${[...spine, ...side].map(node).join("")}
  </svg>
  <ol class="flow-list" aria-label="${esc(opts.label || "Flow chart")}">${spine.map((x) => `<li class="fn-l ${x.cls || ""}${opts.sel === x.id ? " sel" : ""}" data-node="${esc(x.id)}" role="button" aria-pressed="${opts.sel === x.id}" tabindex="0"><b>${x.count == null ? "—" : num(x.count)}</b><span>${esc(x.label)}</span></li>`).join("")}${side.map((x) => `<li class="fn-l side ${x.cls || ""}${opts.sel === x.id ? " sel" : ""}" data-node="${esc(x.id)}" role="button" aria-pressed="${opts.sel === x.id}" tabindex="0"><b>${x.count == null ? "—" : num(x.count)}</b><span>${esc(x.label)}</span></li>`).join("")}</ol>`;
}
