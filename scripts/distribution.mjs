import { readFileSync } from "node:fs";
import { join } from "node:path";
import { selectionSteps } from "../web/js/selection.js";
import { LEVEL } from "../web/js/util.js";

const read = name => JSON.parse(readFileSync(join(process.argv[2] || "web/data/v2", name + ".json"), "utf8"));
const steps = selectionSteps({ index: read("index"), candidates: read("candidates") });
const [catalogue, priority, editions, selected] = steps;
const share = (count, total) => total ? (100 * count / total).toFixed(1) + "%" : "—";

const { today, score_review: scores } = read("meta");
console.log("# Benchmark distribution · " + today);
console.log("\n" + catalogue.rows.length + " main entries and " + catalogue.linked.length + " linked versions. " +
  priority.versions.length + " versions have separate reviews. Series pages have no stars.");
if (scores?.unavailable_sources) {
  const unconfirmed = Object.values(scores.unresolved).reduce((n, item) => n + item.rows, 0);
  console.log(`\nPending score reviews: ${scores.queued}. Unconfirmed results: ${unconfirmed}. ` +
    `Entries with unavailable supplementary sources: ${Object.keys(scores.unavailable_sources).length}.`);
}
for (const step of steps) {
  if (step === selected && editions.awaiting) break;
  console.log("\n## " + step.title + " · " + step.rows.length + "\n");
  console.log("| Group | Main | Versions | Total | Share of stage |\n|---|---:|---:|---:|---:|");
  for (const { label, level, rows } of step.groups) {
    const versions = rows.filter(b => b.parent).length;
    const name = level ? "★".repeat(LEVEL[level][0]) + " " + label : label;
    console.log("|", name, "|", rows.length - versions, "|", versions, "|", rows.length, "|", share(rows.length, step.rows.length), "|");
  }
}

console.log("\n## Sampling priority by domain\n");
console.log("| Domain | ★★★★ | ★★★ | ★★ | ★ | Unrated | Total | 3–4 stars |\n|---|---:|---:|---:|---:|---:|---:|---:|");
for (const { area, name } of read("areas")) {
  const count = rows => rows.filter(b => b.area === area).length;
  const total = count(priority.rows);
  if (!total) continue;
  const stars = priority.groups.filter(g => g.level).map(g => count(g.rows));
  const unrated = count(priority.rows.filter(b => !b.level));
  console.log("|", name, "|", stars.join(" | "), "|", unrated, "|", total, "|", share(count(editions.rows), total), "|");
}
