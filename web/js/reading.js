import { matchesDomain } from "./data.js";
import { harborGroup, matchesName, num, subKey } from "./util.js";

export const stages = [
  ["candidate", "Candidates"],
  ["not_profiled", "Waiting to be read"],
  ["unreadable", "Unreadable"],
  ["excluded", "Excluded"],
];

export function queueGroups(items, h, text, sub) {
  const groups = { not_profiled: [], unreadable: [], excluded: [] };
  for (const b of items) {
    if (h !== "all" && harborGroup(b.harbor) !== h) continue;
    if (sub && subKey(b) !== sub) continue;
    if (text && text.toLowerCase() !== b.id && !matchesName(b.name, text) && !matchesDomain(b, text)) continue;
    groups[b.state]?.push(b);
  }
  return groups;
}

export function statusStrip(counts, active) {
  const total = stages.reduce((n, [key]) => n + counts[key], 0);
  return stages.map(([key, label]) => {
    const body = `<span>${label}</span><b>${num(counts[key])}</b>
      <i aria-hidden="true" style="--share:${total ? 100 * counts[key] / total : 0}%"></i>`;
    return active
      ? `<button type="button" data-stage="${key}" aria-pressed="${key === active}">${body}</button>`
      : `<a data-stage="${key}" href="#/area/all?h=all&queue=${key}">${body}</a>`;
  }).join("");
}
