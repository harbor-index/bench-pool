import { evaluation } from "./data.js";
import { clearApplied, draftKey, drafts, hasConflict, issueLinks, persist, records, restoreDrafts, reviews, stage, target } from "./reviews.js";
import { LEVELS, esc, levelChip, levelLabel } from "./util.js";

const time = new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "long", timeZone: "UTC" });

export function reviewHistory(id) {
  if (reviews.preview) return "";
  if (reviews.history === undefined) return `<p class="quiet-line" data-loading-review="${esc(id)}">Loading review history…</p>`;
  const entries = records(id);
  const items = entries.map((event, i) => {
    const action = event.mode === "automatic" ? "Restored automatic priority"
      : entries[i - 1]?.mode === "manual" ? "Updated manual priority" : "Set manual priority";
    const issue = event.issue ? ` · <a href="https://github.com/harbor-index/bench-pool/issues/${esc(event.issue)}" target="_blank" rel="noopener">#${esc(event.issue)} ↗</a>` : "";
    return `<li><div><strong>${action}</strong> · ${levelChip(event.from, "sm")} → ${levelChip(event.to, "sm")}</div>
      <div class="review-meta"><span>${esc(event.actor)}</span> · <time datetime="${esc(event.at)}">${time.format(new Date(event.at))}</time>${issue}</div>
      ${event.reason ? `<p class="review-reason">${esc(event.reason)}</p>` : ""}</li>`;
  }).reverse().join("");
  return `<details class="review-history"><summary><span>Review history</span>${reviews.history ? ` (${entries.length})` : ""}</summary>
    ${items ? `<ol>${items}</ol>` : `<p class="quiet-line">${reviews.history ? "No reviews yet." : "Review history is unavailable."}</p>`}
  </details>`;
}

function transition(change) {
  return `${levelChip(change.from, "sm")} <span aria-hidden="true">→</span> ${levelChip(target(change), "sm")}${change.to === "auto" ? " <span>Automatic</span>" : ""}`;
}

function editorNote(c, change) {
  if (!change) return `<span>Choose a level, then review your changes together.</span>
    ${c.manual_review ? '<button type="button" data-restore>Restore automatic priority</button>' : ""}`;
  const note = hasConflict(change, c) ? "Priority changed. Undo and choose again." : "Pending";
  return `${transition(change)} <span>·</span> <span>${note}</span>
    <button type="button" data-undo="${esc(c.id)}">Undo</button>
    <button type="button" data-review-open>Review changes</button>`;
}

export function reviewEditor(c) {
  if ((!reviews.preview && !reviews.history) || !LEVELS.includes(c.auto_level)) return "";
  const change = drafts.get(c.id);
  const selected = change ? target(change) : c.level;
  const choices = LEVELS.map(level => `<label class="review-choice">
    <input type="radio" name="level" value="${level}" aria-label="${levelLabel(level)}"${level === selected ? " checked" : ""}>
    ${levelChip(level)}</label>`).join("");
  return `<form class="review-editor" data-review-id="${esc(c.id)}">
    <fieldset ${change && hasConflict(change, c) ? "disabled" : ""}>
      <legend>Edit priority</legend>
      <div class="review-choices">${choices}</div>
    </fieldset>
    <div class="review-note" role="status">${editorNote(c, change)}</div>
  </form>`;
}

function drawBatch() {
  const ready = [];
  const rows = [...drafts.values()].map(change => {
    const c = evaluation(change.id);
    const conflict = hasConflict(change, c);
    if (!conflict) ready.push(change);
    return `<div class="review-row">
      <strong>${esc(c?.name ?? change.id)}</strong>
      <div class="review-transition">${transition(change)}</div>
      <button type="button" class="cmp-clear" data-undo="${esc(change.id)}">Undo</button>
      ${conflict ? '<span class="review-conflict">Skipped. The published priority or its history changed.</span>' : ""}
    </div>`;
  });
  document.getElementById("review-rows").innerHTML = rows.join("");
  const links = reviews.history ? issueLinks(ready) : [];
  let start = 1;
  document.getElementById("review-links").innerHTML = links.map(({ href, count }) => {
    const label = links.length === 1 ? "Submit changes" : `${start}–${start + count - 1}`;
    start += count;
    return `<a class="cmp-go" href="${esc(href)}" rel="noopener" target="_blank"><span>${label}</span> ↗</a>`;
  }).join("");
  const help = document.getElementById("review-help");
  help.textContent = reviews.preview ? "Local preview. Reload to discard these changes."
    : !reviews.history ? "Reload the page to get the latest shared reviews."
    : !links.length ? "Undo the outdated changes and choose again."
    : links.length > 1 ? "Open each batch and click Create issue on GitHub. Refresh after processing."
    : "In the new GitHub tab, click Create issue. Refresh here once the issue closes.";
}

export function bindReviews(refresh) {
  const dialog = document.getElementById("review-dialog");
  const trigger = document.getElementById("review-open");
  const notice = document.getElementById("review-notice");
  function warn(message) {
    notice.hidden = false;
    notice.textContent = message;
  }

  function sync() {
    trigger.hidden = !drafts.size;
    document.getElementById("review-count").textContent = drafts.size;
    for (const form of document.querySelectorAll(".review-editor")) {
      const c = evaluation(form.dataset.reviewId);
      const change = drafts.get(c.id);
      form.elements.level.value = change ? target(change) : c.level;
      form.querySelector("fieldset").disabled = Boolean(change && hasConflict(change, c));
      form.querySelector(".review-note").innerHTML = editorNote(c, change);
    }
    if (!drafts.size) dialog.close();
    else if (dialog.open) drawBatch();
  }

  function saveDrafts() {
    if (reviews.preview) return sync();
    try { persist(); }
    catch { warn("Changes are only available in this tab. Keep it open until submitted."); }
    sync();
  }

  function readDrafts() {
    try { restoreDrafts(); }
    catch { warn("Changes are only available in this tab. Keep it open until submitted."); }
    const size = drafts.size;
    clearApplied();
    if (drafts.size !== size) saveDrafts();
    else sync();
  }
  if (!reviews.preview) {
    if (!reviews.history) warn("Could not load shared reviews. Showing the last published priorities.");
    readDrafts();
    window.addEventListener("storage", e => { if (e.key === draftKey) readDrafts(); });
  }
  for (const placeholder of document.querySelectorAll("[data-loading-review]")) {
    const id = placeholder.dataset.loadingReview;
    const c = evaluation(id);
    placeholder.outerHTML = (c ? reviewEditor(c) : "") + reviewHistory(id);
  }
  dialog.addEventListener("keydown", e => e.stopPropagation());
  document.addEventListener("change", e => {
    const form = e.target.closest(".review-editor");
    if (!form) return;
    stage(evaluation(form.dataset.reviewId), e.target.value);
    saveDrafts();
  });
  document.addEventListener("click", e => {
    const el = e.target.closest("button, a, dialog");
    if (!el) return;
    if (el.hasAttribute("data-review-open")) {
      drawBatch();
      dialog.showModal();
    } else if (e.target === dialog || el.hasAttribute("data-review-close")) {
      dialog.close();
    } else if (el.hasAttribute("data-restore")) {
      stage(evaluation(el.closest("form").dataset.reviewId), "auto");
      saveDrafts();
    } else if (el.dataset.undo) {
      drafts.delete(el.dataset.undo);
      saveDrafts();
    } else if (el.hasAttribute("data-discard")) {
      drafts.clear();
      saveDrafts();
    } else if (el.matches("#review-links a")) {
      window.addEventListener("focus", async () => {
        if (await reviews.load()) {
          clearApplied();
          refresh();
          saveDrafts();
        }
      }, { once: true });
    }
  });
}
