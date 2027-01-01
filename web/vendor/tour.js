/* Guided tour: a soft veil with a rounded spotlight, a glow around it and a card beside it.
   One animation loop moves the spotlight, glow and card toward their targets every frame, so stepping,
   scrolling and resizing all glide instead of jumping. The card's text fades out, swaps and rises back in.
   No dependencies. Usage:

     const tour = Tour({ steps: [{ sel: "#kpis", title: "Key numbers", body: "…", before?: async () => {} }],
                         labels: { back: "Back", next: "Next", done: "Done", skip: "Exit tour", end: "Exit tour" },
                         storageKey: "tour.overview" });
     tour.start(0);          // ← / → move, Enter = next, Esc ends; tour.end()

   Style hooks (see tour.css): .tour-veil, .tour-ring, .tour-card (+ .in, .swap, .pulse). */
(function (global) {
  // slim-text:begin (one text helper for every template; scripts/sync_text.py copies this block from controls.js)
  // A text field takes "text", [en, zh] or { en, zh } ({ label, zh } and a function returning one work too); a missing
  // half falls back to the other language. SlimText.L(v, t) gives the reader's text: t is the page's (en, zh) => text
  // (Page.t, o.t; plain text goes through t(text) too), else <html lang> decides. SlimText.Lz(v, zh, t) is the same for
  // a field with a sibling zh ({ label, zh }); SlimText.pair(v) is [en, zh] or null; SlimText.for("Name") is L that
  // warns once in the console when a field holds data but no text ({ name: "x" }, [{ en }]) instead of drawing a blank.
  const SlimText = window.SlimText || (window.SlimText = (() => {
    const one = (x) => (typeof x === "string" ? x : typeof x === "number" ? String(x) : ""), seen = new Set();
    const pair = (v, who) => {
      if (typeof v === "function") v = v();
      if (v == null || v === "" || v === false) return null;
      if (typeof v !== "object" || v instanceof Date) return [String(v), null];
      const arr = Array.isArray(v), en = one(arr ? v[0] : v.en ?? v.label), zh = one(arr ? v[1] : v.zh);
      if (en || zh) return [en || zh, zh || en];
      let s = ""; try { s = (JSON.stringify(v) || "").slice(0, 80); } catch (e) { s = String(v); }
      const blank = arr ? v.every((x) => x == null || x === "") : "en" in v || "zh" in v || "label" in v;   // [ "", "" ], { en: "" }: empty on purpose
      if (who && !blank && (arr ? v.length : Object.keys(v).length) && !seen.has(who + s)) { seen.add(who + s);
        console.warn(`${who}: a text field holds ${s} but no text; text fields take "text", [en, zh] or { en, zh }.`); }
      return null;
    };
    const L = (v, t, who) => {
      const p = pair(v, who); if (!p) return "";
      const s = t ? (p[1] == null ? t(p[0]) : t(p[0], p[1])) : p[1] != null && /^zh/i.test(document.documentElement.lang || "") ? p[1] : p[0];
      return s == null || s === "" ? p[0] : String(s);
    };
    return { L, pair: (v) => { const p = pair(v); return p && [p[0], p[1] ?? p[0]]; },
      Lz: (v, zh, t, who) => L(zh == null || typeof v !== "string" ? v : [v, String(zh)], t, who), for: (who, t0) => (v, t) => L(v, t || t0, who) };
  })());
  // slim-text:end
  const TXT = SlimText.for("Tour");
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function Tour(opt) {
    const L = Object.assign({ back: "Back", next: "Next", done: "Done", skip: "Exit tour", end: "Exit tour" }, opt.labels || {});
    const T = { active: false, i: 0, seq: 0, dir: 1, box: null, cp: null, raf: 0, target: null };
    let layer, veil, cut, ring, card;
    const mid = "tour-mask-" + (Tour.n = (Tour.n || 0) + 1), cls = opt.cls ? " " + opt.cls : "";

    function mount() {
      layer = document.createElement("dialog");
      layer.className = "tour-layer";
      layer.setAttribute("role", "dialog");
      layer.setAttribute("aria-labelledby", mid + "-title");
      layer.oncancel = e => { e.preventDefault(); api.end(); };
      veil = document.createElement("div"); veil.className = "tour-veil" + cls;
      veil.innerHTML = `<svg><defs><mask id="${mid}"><rect width="100%" height="100%" fill="#fff"/><rect class="cut" fill="#000"/></mask></defs><rect width="100%" height="100%" fill="var(--veil, rgba(16,38,60,.45))" mask="url(#${mid})"/></svg>`;
      cut = veil.querySelector(".cut");
      ring = document.createElement("div"); ring.className = "tour-ring" + cls;
      card = document.createElement("div"); card.className = "tour-card" + cls; card.setAttribute("aria-live", "polite");
      layer.append(veil, ring, card);
      document.body.append(layer);
      layer.showModal();
      layer.onwheel = layer.ontouchmove = () => { T.userScroll = true; };
      requestAnimationFrame(() => [veil, ring, card].forEach((n) => n.classList.add("in")));
    }

    // where the spotlight should be: the target's box on screen, or null while there is nothing visible to point at
    // (a step that changes page hides the old target for a moment; a hidden element measures 0 × 0 at the top left,
    // and following that made the spotlight jump to the corner before every page change)
    function want() {
      // A live target can switch from an excerpt to the cited line as its file loads.
      const resolve = opt.steps[T.i].el;
      if (T.target && typeof resolve === "function") {
        const el = resolve();
        if (el && el !== T.target) {
          T.target = el;
          T.clip = el.closest("[data-tour-clip]");
          T.sgoal = null;
          if (!T.userScroll) reveal(el);
        }
      }
      const tg = T.target, pad = 8;
      if (!tg) return T.box ? null : { x: innerWidth / 2 - 60, y: innerHeight / 2 - 40, w: 120, h: 80, r: 40 };
      if (!tg.isConnected) return null;
      let r = tg.getBoundingClientRect();
      // a step may light several neighbours at once (s.with): the spotlight takes the box around all of them
      for (const o of T.with || []) { const q = o.isConnected && o.getBoundingClientRect(); if (!q || q.width < 2) continue;
        const x = Math.min(r.left, q.left), y = Math.min(r.top, q.top); r = { left: x, top: y, width: Math.max(r.right, q.right) - x, height: Math.max(r.bottom, q.bottom) - y, right: Math.max(r.right, q.right), bottom: Math.max(r.bottom, q.bottom) }; }
      if (r.width < 2 && r.height < 2) return null;
      if (T.clip) {
        const area = T.clip.getBoundingClientRect();
        const left = Math.max(r.left, area.left), top = Math.max(r.top, area.top);
        const width = Math.min(area.right, r.right) - left, height = Math.min(area.bottom, r.bottom) - top;
        if (width <= 0 || height <= 0) return null;
        r = { left, top, width, height };
      }
      const p = opt.pad ?? pad, rad = Math.min(30, (parseFloat(getComputedStyle(tg).borderTopLeftRadius) || 10) + p);
      return { x: r.left - p, y: r.top - p, w: r.width + p * 2, h: r.height + p * 2, r: rad };
    }
    // Pick the first side with room for the card and its margin.
    function cardWant(b) {
      const cw = card.offsetWidth || 320, ch = card.offsetHeight || 200, m = opt.gap || 16;
      const room = { right: innerWidth - (b.x + b.w), left: b.x, bottom: innerHeight - (b.y + b.h), top: b.y };
      const at = { right: () => [b.x + b.w + m, b.y], left: () => [b.x - cw - m, b.y], bottom: () => [b.x, b.y + b.h + m], top: () => [b.x, b.y - ch - m] };
      const fits = (k) => room[k] >= (k === "left" || k === "right" ? cw : ch) + m * 2;
      const side = (opt.order || ["right", "left", "bottom", "top"]).find(fits);
      let x, y;
      if (side) [x, y] = at[side]();
      // no side has room (a target as big as the window): the corner of the window farthest from the target's centre
      else { const cx = b.x + b.w / 2, cy = b.y + b.h / 2; x = cx > innerWidth / 2 ? 24 : innerWidth - cw - 24; y = cy > innerHeight / 2 ? 24 : innerHeight - ch - 24; }
      return { x: Math.max(12, Math.min(x, innerWidth - cw - 12)), y: Math.max(12, Math.min(y, innerHeight - ch - 12)) };
    }
    // One loop drives three things with the same critically damped spring (period ≈ 560 ms): the page scroll, the
    // spotlight (kept in page coordinates) and the card. Because the view and the spotlight glide on the same
    // curve, a step change reads on screen as one smooth roll toward the new place while the highlight reshapes —
    // no dive off screen, no jump. While the next step's page is being drawn, the spotlight holds still on screen.
    function scrollGoal(to) {     // to: target box in page coordinates
      const vh = innerHeight, max = document.documentElement.scrollHeight - vh, top = to.y, bot = to.y + to.h, cur = scrollY;
      const edge = document.querySelector("[data-tour-fixed]")?.getBoundingClientRect().bottom || 0;
      if (T.target?.closest("[data-tour-fixed]")) return cur;
      if (top >= cur + edge + 8 && bot <= cur + vh - 28) return cur;
      return Math.max(0, Math.min(max, top - Math.max(edge + 8, (vh - to.h) / 2)));
    }
    function loop() {
      if (T.raf) return;
      let prev = performance.now();
      const v = { x: 0, y: 0, w: 0, h: 0, r: 0 }, cv = { x: 0, y: 0 }, sv = { scur: 0 };
      const W = 2 * Math.PI / 560;
      const spring = (o, vel, key, target, dt) => { const d = o[key] - target, a = -W * W * d - 2 * W * vel[key]; vel[key] += a * dt; o[key] += vel[key] * dt; };
      const frame = (now) => {
        if (!T.active) { T.raf = 0; return; }
        const dt = Math.min(34, now - prev); prev = now;
        const to = want();                                    // screen coordinates, or null while nothing is visible
        if (!to) {                                            // hold: keep the spotlight where it is on screen
          if (T.box) T.doc = { ...T.box, x: T.box.x + scrollX, y: T.box.y + scrollY };
          for (const k in v) v[k] = 0; sv.scur = 0; T.sgoal = null;
        } else {
          const tdoc = { ...to, x: to.x + scrollX, y: to.y + scrollY };
          if (!T.doc) T.doc = T.box ? { ...T.box, x: T.box.x + scrollX, y: T.box.y + scrollY } : { ...tdoc, x: tdoc.x + tdoc.w / 2, y: tdoc.y + tdoc.h / 2, w: 0, h: 0 };
          if (T.sgoal == null) { T.sgoal = scrollGoal(tdoc); T.scur = scrollY; }
          if (reduced()) { Object.assign(T.doc, tdoc); T.scur = T.sgoal; }
          else { for (const k of ["x", "y", "w", "h", "r"]) spring(T.doc, v, k, tdoc[k], dt); spring(T, sv, "scur", T.sgoal, dt); }
          if (Math.abs(T.scur - scrollY) > 0.5 && !T.userScroll) window.scrollTo({ top: T.scur, behavior: "instant" });
        }
        const d = T.doc || { x: innerWidth / 2, y: innerHeight / 2 + scrollY, w: 0, h: 0, r: 30 };
        const b = { x: d.x - scrollX, y: d.y - scrollY, w: d.w, h: d.h, r: d.r };
        T.box = b;
        cut.setAttribute("x", b.x); cut.setAttribute("y", b.y); cut.setAttribute("width", Math.max(0, b.w)); cut.setAttribute("height", Math.max(0, b.h)); cut.setAttribute("rx", Math.max(0, b.r));
        Object.assign(ring.style, { transform: `translate(${b.x}px, ${b.y}px)`, width: Math.max(0, b.w) + "px", height: Math.max(0, b.h) + "px", borderRadius: Math.max(0, b.r) + "px", opacity: T.target ? "" : "0" });
        const c = cardWant(to || b), cp = T.cp || { ...c };
        if (reduced()) Object.assign(cp, c); else { spring(cp, cv, "x", c.x, dt); spring(cp, cv, "y", c.y, dt); }
        T.cp = cp;
        card.style.transform = `translate(${cp.x}px, ${cp.y}px)`;
        T.raf = requestAnimationFrame(frame);
      };
      T.raf = requestAnimationFrame(frame);
    }
    function fill(s) {
      ring.classList.remove("pulse"); void ring.offsetWidth; ring.classList.add("pulse");
      const n = opt.steps.length, last = T.i === n - 1;
      card.innerHTML = `<button class="tour-x" data-a="end" aria-label="${esc(L.end)}">${window.Icons ? Icons.get("close", { size: 14 }) : "×"}</button>
        <h4 id="${mid}-title">${esc(TXT(s.title))}</h4><p>${TXT(s.body)}</p>
        <div class="tour-row"><span class="tour-prog"><span>${T.i + 1} / ${n}</span><span class="tour-dots">${opt.steps.map((_, k) => `<i class="${k === T.i ? "on" : ""}"></i>`).join("")}</span></span>
        <span style="flex:1"></span>${!L.skip ? "" : `<button class="tour-btn ghost tour-skip" data-a="end">${esc(L.skip)}</button>`}${T.i ? `<button class="tour-btn ghost" data-a="back">${esc(L.back)}</button>` : ""}<button class="tour-btn primary" data-a="next">${esc(last ? L.done : L.next)}</button></div>`;
      card.onclick = e => {
        const b = e.target.closest("[data-a]");
        if (!b || card.classList.contains("swap")) return;
        if (b.dataset.a === "next") last ? api.end(true) : api.go(1);
        else if (b.dataset.a === "back") api.go(-1);
        else api.end();
      };
      card.querySelector('[data-a="next"]').focus({ preventScroll: true });
    }
    async function show() {
      const s = opt.steps[T.i];
      const seq0 = ++T.seq;
      if (s.before) { T.target = null; await s.before(); if (seq0 !== T.seq) return; }
      const target = typeof s.el === "function" ? s.el() : s.el || (s.sel ? document.querySelector(s.sel) : null);
      T.clip = target?.closest("[data-tour-clip]");
      if ((s.sel || s.el) && (!target?.isConnected || !target.getClientRects().length)) {   // skip steps whose target is missing, in the direction of travel
        const nx = T.i + T.dir; if (nx >= 0 && nx < opt.steps.length) { T.i = nx; return show(); }
        return api.end(true);
      }
      opt.onStep?.(T.i);
      if (opt.storageKey) storeStep(T.i);
      const seq = ++T.seq; T.target = target; T.with = s.with; T.sgoal = null; T.userScroll = false;
      card.classList.add("swap");
      setTimeout(() => { if (seq === T.seq) { fill(s); card.classList.remove("swap"); } }, reduced() ? 0 : 180);
      loop();
    }
    function storeStep(index) {
      try {
        if (index == null) localStorage.removeItem(opt.storageKey);
        else localStorage.setItem(opt.storageKey, String(index));
      } catch { /* Navigation also works without browser storage. */ }
    }
    function onKey(e) {
      if (!T.active || e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === "Enter" && e.target.closest("button, a")) return;
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); api.end(); }   // Esc ends the tour only, not a maximized panel under it
      else if (e.key === "ArrowRight" || e.key === "Enter") { e.preventDefault(); T.i === opt.steps.length - 1 ? api.end(true) : api.go(1); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); api.go(-1); }
      else if (e.key === "Home") { e.preventDefault(); api.start(0); }
    }
    function resize() { T.sgoal = null; }
    const api = {
      get active() { return T.active; },
      start(i) {
        if (!opt.steps.length) return;
        if (i == null && opt.storageKey) {
          try { i = Number(localStorage.getItem(opt.storageKey)); } catch {}
        }
        if (!Number.isInteger(i)) i = 0;
        if (!T.active) { Tour.current?.end(); Tour.current = api; T.active = true; T.box = null; T.doc = null; T.cp = null; mount(); addEventListener("keydown", onKey, true); addEventListener("resize", resize); }
        T.i = Math.max(0, Math.min(opt.steps.length - 1, i)); T.dir = 1; show();
      },
      go(d) { T.dir = d; T.i = Math.max(0, Math.min(opt.steps.length - 1, T.i + d)); show(); },
      end(done) {
        if (!T.active) return;
        Tour.current = null;
        T.active = false; T.seq++; removeEventListener("keydown", onKey, true); removeEventListener("resize", resize);
        const els = [veil, ring, card]; els.forEach((n) => n.classList.remove("in"));
        cancelAnimationFrame(T.raf); T.raf = 0;
        const closing = layer;
        closing.close();
        closing.classList.add("leaving");
        setTimeout(() => closing.remove(), reduced() ? 0 : 260);
        if (done && opt.storageKey) storeStep(null);
        opt.onEnd?.(!!done);
      },
    };
    return api;
  }
  // Nested tables and the review rail scroll independently of the page.
  function reveal(el, positions) {
    for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
      if (a.scrollHeight <= a.clientHeight && a.scrollWidth <= a.clientWidth) continue;
      if (!/(auto|scroll)/.test(getComputedStyle(a).overflow)) continue;
      if (positions && !positions.has(a)) positions.set(a, { left: a.scrollLeft, top: a.scrollTop, behavior: "instant" });
      const r = el.getBoundingClientRect(), box = a.getBoundingClientRect();
      const bar = a.querySelector(":scope > header, :scope > table > thead");
      const inset = bar && !bar.contains(el) && getComputedStyle(bar).position === "sticky" ? bar.offsetHeight : 0;
      const dy = r.top - box.top - inset - 8;
      const dx = r.left - box.left - 8;
      a.scrollBy({ top: dy < 0 ? dy : Math.min(dy, Math.max(0, r.bottom - box.bottom + 8)),
        left: dx < 0 || r.width >= box.width ? dx : Math.min(dx, Math.max(0, r.right - box.right + 8)),
        behavior: reduced() ? "instant" : "smooth" });
    }
  }

  Tour.page = ({ steps, labels, onEnd }) => {
    const url = location.href, top = scrollY;
    const opened = new Set(), positions = new Map();
    const plan = [];
    for (const [target, title, body, present] of steps) {
      const locate = typeof target === "function" ? target : () => document.querySelector(target);
      const initial = locate();
      if (!initial?.getClientRects().length || (!present && getComputedStyle(initial).visibility === "hidden")) continue;
      const anchor = typeof target === "string" ? { sel: target } : { el: target };
      plan.push({ ...anchor, title, body, before() {
        present?.();
        const el = locate();
        if (!el) return;
        const section = el.closest("details");
        if (section && !section.open) {
          section.open = true;
          opened.add(section);
        }
        reveal(el, positions);
      } });
    }
    Tour({ steps: plan, labels, onEnd() {
      for (const el of opened) el.open = false;
      if (location.href !== url) return;
      onEnd?.();
      for (const [el, position] of positions) el.scrollTo(position);
      window.scrollTo({ top, behavior: "instant" });
    } }).start(0);
  };
  global.Tour = Tour;
})(window);
