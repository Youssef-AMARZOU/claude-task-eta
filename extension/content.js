// Draws the strip. Everything lives in a closed shadow root and is written
// with textContent, so neither side can read or inject into the other.
"use strict";

(() => {
  const T = globalThis.TaskEta;
  const lang = T.language(navigator.language);
  const W = T.WORDS[lang];
  const FAST = 1000;
  const IDLE = 5000;

  const CSS = `
    :host { all: initial !important; display: block !important; }
    :host([hidden]) { display: none !important; }
    :host([data-place="inline"]) { width: 100% !important; margin: 0 0 8px !important; }
    :host([data-place="fixed"]) { position: fixed !important; left: 50% !important;
      bottom: var(--task-eta-bottom, 12px) !important;
      width: min(640px, calc(100vw - 24px)) !important; transform: translateX(-50%) !important;
      z-index: 2147483647 !important; }
    * { box-sizing: border-box; }
    .strip, .panel { --run: #7db4ff; --slow: #f2be5c; --stalled: #f59a62; --stopped: #ff8a8a; --done: #79d79b;
      --tone: var(--run); color: #e9edf3; background: #1d232d; border: 1px solid #364152;
      font: 13px/1.35 system-ui, -apple-system, "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; }
    [data-status="slow"] { --tone: var(--slow) !important; }
    [data-status="stalled"] { --tone: var(--stalled) !important; }
    [data-status="stopped"] { --tone: var(--stopped) !important; }
    [data-status="done"] { --tone: var(--done) !important; }
    button { font: inherit; color: inherit; cursor: pointer; }
    button:focus-visible { outline: 2px solid var(--tone); outline-offset: 2px; }
    .strip { container-type: inline-size; position: relative; display: block; width: 100%; padding: 0;
      border-radius: 10px; overflow: hidden; text-align: left; }
    .strip:hover { border-color: #52627a; }
    .row { display: flex; align-items: center; gap: 10px; height: 34px; padding: 0 12px 2px; }
    .mark { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--tone); }
    .title { flex: 0 1 auto; min-width: 4em; font-weight: 600; }
    .step { flex: 1 1 0; min-width: 0; color: #a9b5c5; }
    .title, .step { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .figures { flex: none; display: flex; gap: 14px; white-space: nowrap; }
    .figures > :first-child { color: var(--tone); font-weight: 600; }
    .more { flex: none; color: #a9b5c5; }
    .track { position: absolute; inset: auto 0 0; height: 3px; background: #2c3543; }
    .fill { height: 100%; width: 0; background: var(--tone); transition: width .6s linear; }
    @container (max-width: 420px) { .step { display: none; } .title { flex: 1 1 0; } }
    @container (max-width: 300px) { .figures > :nth-child(n+3) { display: none; } }
    .panel { position: fixed; inset: auto; margin: 0; padding: 14px; border-radius: 12px; overflow: auto;
      max-height: 60vh; box-shadow: 0 12px 32px rgb(0 0 0 / .45); }
    .head { display: flex; align-items: start; gap: 12px; }
    .panel h2 { flex: 1; min-width: 0; margin: 0 0 2px; font-size: 14px; line-height: 1.35; overflow-wrap: anywhere; }
    .panel p { margin: 0 0 10px; color: var(--tone); overflow-wrap: anywhere; }
    dl { display: flex; flex-wrap: wrap; gap: 8px 28px; margin: 0 0 12px; }
    dt { color: #a9b5c5; font-size: 12px; }
    dd { margin: 0; font-weight: 600; }
    ol { list-style: none; margin: 0 0 12px; padding: 0; }
    ol li { display: flex; gap: 10px; padding: 3px 0; }
    ol .glyph { flex: none; width: 1.1em; text-align: center; color: #a9b5c5; }
    ol .name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
    ol .note { color: #a9b5c5; }
    li[data-state="running"] .glyph { color: var(--tone); }
    li[data-state="done"] .glyph { color: var(--done); }
    li[data-state="failed"] .glyph, li[data-state="failed"] .note { color: var(--stopped); }
    li[data-state="running"] .name { font-weight: 600; }
    h3 { margin: 0 0 6px; font-size: 12px; font-weight: 400; color: #a9b5c5; }
    .others { display: grid; gap: 4px; margin-bottom: 12px; }
    .others button { display: flex; gap: 10px; align-items: center; padding: 6px 10px; border-radius: 8px;
      border: 1px solid transparent; background: #272f3c; text-align: left; }
    .others button:hover { background: #303a4a; }
    .others button[aria-pressed="true"] { border-color: var(--tone); }
    .others .name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .hide { flex: none; padding: 4px 10px; border-radius: 8px; border: 1px solid #52627a; background: none; }
    .hide:hover { background: #303a4a; }
    [hidden] { display: none !important; }
    @media (prefers-reduced-motion: reduce) { .fill { transition: none; } }
  `;

  // --- the pieces -------------------------------------------------------

  function make(tag, name, ...children) {
    const node = document.createElement(tag);
    if (name) node.className = name;
    node.append(...children);
    return node;
  }

  function write(node, value) {
    if (node.textContent !== value) node.textContent = value;
  }

  // Reuses the children, so keyboard focus survives each refresh.
  function fill(parent, items, create, update) {
    while (parent.children.length > items.length) parent.lastElementChild.remove();
    while (parent.children.length < items.length) parent.append(create());
    items.forEach((item, i) => update(parent.children[i], item));
  }

  const host = document.createElement("div");
  host.hidden = true;
  const root = host.attachShadow({ mode: "closed" });
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(CSS);
  root.adoptedStyleSheets = [sheet];

  const mark = make("span", "mark");
  const title = make("span", "title");
  const step = make("span", "step");
  const figures = make("span", "figures");
  const more = make("span", "more");
  const bar = make("span", "fill");
  bar.style.display = "block";
  const track = make("span", "track", bar);
  const strip = make("button", "strip", make("span", "row", mark, title, step, figures, more), track);
  strip.type = "button";
  strip.setAttribute("aria-expanded", "false");
  strip.setAttribute("aria-haspopup", "dialog");

  const name = make("h2");
  const status = make("p");
  const facts = make("dl");
  const steps = make("ol");
  const othersTitle = make("h3");
  write(othersTitle, W.tasks);
  const others = make("div", "others");
  const hide = make("button", "hide");
  hide.type = "button";
  write(hide, W.hide);
  const panel = make("div", "panel", make("div", "head", name, hide), status, facts, steps, othersTitle, others);
  panel.setAttribute("popover", "manual");
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", W.strip);
  root.append(strip, panel);

  // --- where it goes ----------------------------------------------------

  const started = Date.now();
  let removals = [];
  let anchor = null;

  function composer() {
    let best = null;
    let bottom = -Infinity;
    for (const node of document.querySelectorAll('[contenteditable="true"], textarea')) {
      if (node.closest('[role="dialog"], [aria-hidden="true"]')) continue;
      const box = node.getBoundingClientRect();
      if (box.width < 200 || box.height < 10 || box.bottom <= 0 || box.top >= innerHeight) continue;
      if (box.bottom > bottom) {
        best = node;
        bottom = box.bottom;
      }
    }
    return best;
  }

  // Whether the strip really sits just above the composer, at a usable width.
  function fits(node) {
    const mine = host.getBoundingClientRect();
    const box = node.getBoundingClientRect();
    return mine.width >= Math.max(200, box.width * 0.8) && mine.width <= box.width + 160 && mine.height > 20 && mine.top >= 0 &&
      mine.bottom <= box.top + 1 && box.top - mine.bottom < 120 && box.bottom <= innerHeight + 1;
  }

  // Out of the page's flow: above the composer if there is one, else at the bottom.
  function fixed(frame) {
    anchor = null;
    host.dataset.place = "fixed";
    const top = frame ? frame.getBoundingClientRect().top : 0;
    // A custom property, because `all: initial` above would win over an inline `bottom`.
    host.style.setProperty("--task-eta-bottom", top > 60 ? `${innerHeight - top + 8}px` : "12px");
    if (host.parentNode !== document.documentElement) document.documentElement.append(host);
  }

  function place() {
    if (anchor && anchor.isConnected && host.isConnected && fits(anchor) && composer() === anchor) return;
    if (anchor && !host.isConnected) removals = [...removals.filter((t) => Date.now() - t < 30000), Date.now()];
    // Let the page finish building itself, and do not fight one that keeps removing us.
    const calm = document.readyState === "complete" && Date.now() - started > 2000 && removals.length < 4;
    const editor = composer();
    if (!editor) return fixed();
    // Go outwards from the text field to the first level where the strip gets its own line.
    // The outermost box of about the same width is the composer's frame.
    const width = editor.getBoundingClientRect().width;
    const levels = [];
    for (let node = editor; node && node !== document.body && levels.length < 12; node = node.parentElement) {
      const box = node.getBoundingClientRect();
      if (box.width > width + 160 || box.height > 420) break;
      levels.push(node);
    }
    levels.reverse();
    if (!calm) return fixed(levels[0]);
    host.dataset.place = "inline";
    for (const level of levels) {
      level.before(host);
      if (fits(editor)) {
        anchor = editor;
        return;
      }
    }
    fixed(levels[0]);
  }

  function placePanel() {
    if (!open) return;
    const box = strip.getBoundingClientRect();
    const width = Math.min(Math.max(box.width, 280), 440, innerWidth - 24);
    const above = box.top > innerHeight - box.bottom;
    panel.style.width = `${width}px`;
    panel.style.left = `${Math.max(12, Math.min(box.left, innerWidth - width - 12))}px`;
    panel.style.top = above ? "auto" : `${box.bottom + 8}px`;
    panel.style.bottom = above ? `${innerHeight - box.top + 8}px` : "auto";
    panel.style.maxHeight = `${Math.max(120, Math.min(innerHeight * 0.6, (above ? box.top : innerHeight - box.bottom) - 20))}px`;
  }

  // --- drawing ----------------------------------------------------------

  const hidden = new Map();
  let open = false;
  let chosen = null;
  let shown = [];
  let current = null;

  function toggle(value) {
    if (open === value) return;
    open = value;
    strip.setAttribute("aria-expanded", String(open));
    if (open) {
      drawPanel();
      panel.showPopover();
      placePanel();
    } else if (panel.isConnected && panel.matches(":popover-open")) panel.hidePopover();
  }

  function draw() {
    current = T.pick(shown, chosen);
    if (!current) {
      toggle(false);
      host.hidden = true;
      return;
    }
    host.hidden = false;
    place();
    // Moving a node closes its popover.
    if (open && !panel.matches(":popover-open")) panel.showPopover();
    const s = current;
    strip.dataset.status = panel.dataset.status = s.status;
    write(title, s.title);
    write(step, T.stepText(s));
    const values = T.figures(s, lang);
    fill(figures, values, () => make("span"), write);
    write(more, W.more(shown.length - 1));
    more.hidden = shown.length < 2;
    track.hidden = s.percent === null;
    bar.style.width = `${s.status === "done" ? 100 : s.percent || 0}%`;
    strip.setAttribute("aria-label", [W.strip, s.title, T.stepText(s), ...values].filter(Boolean).join(", "));
    if (open) {
      drawPanel();
      placePanel();
    }
  }

  function drawPanel() {
    const s = current;
    write(name, s.title);
    // The reason of a failure exists only in the server's own sentence.
    write(status, s.status === "stopped" && s.detail ? s.detail : W[s.status]);
    const rows = [];
    if (s.percent !== null) rows.push([W.progress, T.percent(s.percent, lang)]);
    if (T.active(s)) rows.push([W.remaining, T.eta(s.eta) || W.unknown]);
    if (s.speed !== null) rows.push([W.speed, T.speed(s.speed, lang)]);
    rows.push([W.elapsed, T.elapsed(s.elapsed)]);
    fill(facts, rows, () => make("div", "", make("dt"), make("dd")), (node, [label, value]) => {
      write(node.children[0], label);
      write(node.children[1], value);
    });
    const glyph = { pending: "○", running: "●", done: "✓", failed: "✕" };
    const note = { pending: W.pending, running: W.stepRunning, done: W.stepDone, failed: W.failed };
    fill(steps, s.steps, () => make("li", "", make("span", "glyph"), make("span", "name"), make("span", "note")),
      (node, item) => {
        node.dataset.state = item.state;
        write(node.children[0], glyph[item.state]);
        write(node.children[1], item.label);
        write(node.children[2], note[item.state]);
      });
    othersTitle.hidden = others.hidden = shown.length < 2;
    fill(others, shown.length < 2 ? [] : shown, () => {
      const button = make("button", "", make("span", "mark"), make("span", "name"), make("span"));
      button.type = "button";
      return button;
    }, (node, item) => {
      node.dataset.id = item.id;
      node.dataset.status = item.status;
      node.setAttribute("aria-pressed", String(item === s));
      write(node.children[1], item.title);
      write(node.children[2], T.figures(item, lang)[0] || "");
    });
  }

  strip.addEventListener("click", () => toggle(!open));
  hide.addEventListener("click", () => {
    for (const s of shown) hidden.set(s.id, T.active(s) ? "active" : "ended");
    shown = [];
    draw();
  });
  others.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    chosen = button.dataset.id;
    draw();
  });
  // Typing here must not reach the page's own shortcuts.
  for (const type of ["keydown", "keyup", "keypress"]) {
    root.addEventListener(type, (event) => {
      if (type === "keydown" && event.key === "Escape" && open) {
        toggle(false);
        strip.focus();
      }
      event.stopPropagation();
    });
  }
  const outside = (event) => {
    if (open && event.target !== host) toggle(false);
  };
  document.addEventListener("pointerdown", outside, true);
  addEventListener("resize", placePanel);

  // --- reading ----------------------------------------------------------

  let timer = 0;
  let misses = 0;
  let busy = false;

  function stop() {
    clearTimeout(timer);
    document.removeEventListener("pointerdown", outside, true);
    removeEventListener("resize", placePanel);
    document.removeEventListener("visibilitychange", wake);
    host.remove();
  }

  async function tick() {
    clearTimeout(timer);
    if (busy || document.hidden) return;
    busy = true;
    let answer = null;
    try {
      // Without an id, the extension was reloaded or removed and this copy is an orphan.
      if (!chrome.runtime.id) return stop();
      answer = await chrome.runtime.sendMessage("state");
    } catch {
      if (!chrome.runtime.id) return stop();
    } finally {
      busy = false;
    }
    if (answer && answer.ok) {
      misses = 0;
      T.unhide(hidden, answer.sessions);
      shown = T.visible(answer.sessions, answer.now, hidden);
      draw();
    } else if (++misses >= 3 || !shown.length) {
      shown = []; // one lost answer must not make the strip blink
      draw();
    }
    timer = setTimeout(tick, shown.length ? FAST : IDLE);
  }

  function wake() {
    if (!document.hidden) tick();
  }

  document.addEventListener("visibilitychange", wake);
  tick();
})();
