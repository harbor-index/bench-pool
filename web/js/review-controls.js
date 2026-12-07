import { D } from "./data.js";
import { reviews } from "./reviews.js";
import { chinese } from "./locale.js";
import { LEVEL, LEVELS, esc } from "./util.js";

const records = (id) => reviews.history?.[id] || [];
const time = new Intl.DateTimeFormat(chinese ? "zh-CN" : "en-GB", { dateStyle: "medium", timeStyle: "long", timeZone: "UTC" });

export function reviewHistory(id) {
  const entries = records(id);
  const items = entries.map((event, i) => {
    const action = event.mode === "automatic" ? "Restored automatic priority"
      : entries[i - 1]?.mode === "manual" ? "Updated manual priority" : "Set manual priority";
    return `<li><div><strong>${action}</strong> · <span>${LEVEL[event.from][0]}</span> → <span>${LEVEL[event.to][0]}</span></div>
      <div class="review-meta"><span translate="no">${esc(event.actor)}</span> · <time datetime="${esc(event.at)}">${time.format(new Date(event.at))}</time></div>
      ${event.reason ? `<p class="review-reason" translate="no">${esc(event.reason)}</p>` : ""}</li>`;
  }).reverse().join("");
  return `<details class="review-history"><summary><span>Review history</span>${reviews.history ? ` (${entries.length})` : ""}</summary>
    ${items ? `<ol>${items}</ol>` : `<p class="quiet-line">${reviews.history ? "No reviews yet." : "Review history is unavailable."}</p>`}
  </details>`;
}

export function reviewEditor(candidate) {
  const automatic = candidate.auto_level ?? candidate.level;
  if (!LEVELS.includes(automatic)) return "";
  let body;
  if (!reviews.configured) body = '<p class="quiet-line">GitHub sign-in is not configured.</p>';
  else if (!reviews.user) body = '<button type="button" class="tbtn" data-review-login>Sign in with GitHub</button>';
  else {
    const { login, canWrite } = reviews.user;
    body = `<div class="review-account"><span translate="no">${esc(login)}</span><button type="button" class="tbtn" data-review-logout>Sign out</button></div>`;
    if (!canWrite) body += '<p class="quiet-line">Repository write access required.</p>';
    else if (reviews.history === null) body += '<p class="quiet-line">Refresh the page to load shared reviews before saving.</p>';
    else {
      const choices = LEVELS.map((level) => `<label class="review-choice"><input type="radio" name="level" value="${level}"${level === candidate.level ? " checked" : ""}>
        <span class="lv ${level}"><i aria-hidden="true"></i>${LEVEL[level][0]}</span></label>`).join("");
      body += `<form data-review-id="${esc(candidate.id)}" data-revision="${records(candidate.id).length}"><fieldset>
        <legend>Priority level</legend>
        <div class="review-choices">${choices}</div>
        <label class="review-note">Reason (optional)<textarea name="reason" rows="2"></textarea></label>
        <div class="review-actions"><button type="submit" class="tbtn" value="manual">Save</button>
        ${candidate.manual_review ? '<button type="submit" class="tbtn" value="automatic">Restore automatic priority</button>' : ""}</div>
      </fieldset></form>`;
    }
  }
  return `<details class="review-editor"><summary>Edit priority</summary>${body}<p class="quiet-line" role="status"></p></details>`;
}

export function bindReviews(refresh) {
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("[data-review-login], [data-review-logout]");
    if (!button) return;
    if (button.hasAttribute("data-review-logout")) { reviews.logout(); refresh(); return; }
    button.disabled = true;
    const drawer = button.closest("#drawer-body");
    try { await reviews.login(drawer ? "#/b/" + encodeURIComponent(drawer.dataset.id) : location.hash); }
    catch (error) {
      button.closest(".review-editor").querySelector('[role="status"]').textContent = error.message;
      button.disabled = false;
    }
  });
  document.addEventListener("submit", async (e) => {
    const form = e.target.closest("form[data-review-id]");
    if (!form) return;
    e.preventDefault();
    const candidate = D.cand.get(form.dataset.reviewId);
    const level = e.submitter?.value === "automatic" ? null : form.elements.level.value;
    const controls = form.querySelector("fieldset");
    const status = form.closest(".review-editor").querySelector('[role="status"]');
    controls.disabled = true;
    status.textContent = "Saving…";
    try {
      await reviews.save(candidate, level, form.elements.reason.value.trim(), Number(form.dataset.revision));
      const host = form.closest("#app, #drawer-body");
      refresh();
      const editor = host?.querySelector(`form[data-review-id="${CSS.escape(candidate.id)}"]`)?.closest(".review-editor");
      if (editor) {
        editor.open = true;
        editor.querySelector('[role="status"]').textContent = "Priority saved.";
      }
    } catch (error) {
      controls.disabled = false;
      status.textContent = error.message;
    }
  });
}
