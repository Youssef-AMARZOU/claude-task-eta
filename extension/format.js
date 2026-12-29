// Words, figures and choices. No page access here, so Node can test it.
"use strict";

globalThis.TaskEta = (() => {
  const WORDS = {
    en: {
      running: "Running", slow: "Slower than usual", stalled: "Stalled", stopped: "Stopped", done: "Done",
      pending: "to do", stepRunning: "in progress", stepDone: "done", failed: "failed",
      left: (t) => `${t} left`, progress: "Progress", speed: "Speed", elapsed: "Elapsed", remaining: "Time left", unknown: "unknown",
      tasks: "Tasks", hide: "Hide", more: (n) => `+${n}`, strip: "Task progress", unit: ["B", "KB", "MB", "GB"],
    },
    fr: {
      running: "En cours", slow: "Plus lent que d’habitude", stalled: "Bloquée", stopped: "Arrêtée", done: "Terminée",
      pending: "à faire", stepRunning: "en cours", stepDone: "terminée", failed: "échouée",
      left: (t) => `reste ${t}`, progress: "Progression", speed: "Vitesse", elapsed: "Écoulé", remaining: "Temps restant", unknown: "inconnu",
      tasks: "Tâches", hide: "Masquer", more: (n) => `+${n}`, strip: "Progression des tâches", unit: ["o", "Ko", "Mo", "Go"],
    },
  };
  const ACTIVE = ["running", "slow", "stalled"];
  const DONE_SHOWN = 60; // seconds a finished task stays; a stopped one stays as long as the server lists it

  const language = (tag) => (/^fr\b/i.test(tag || "") ? "fr" : "en");
  const active = (s) => ACTIVE.includes(s.status);
  const two = (n) => String(n).padStart(2, "0");

  function percent(value, lang) {
    if (value === null) return "";
    const whole = Math.floor(value); // 99.9 is not finished
    return lang === "fr" ? `${whole}\u202f%` : `${whole}%`;
  }

  // An estimate: rounded, never more precise than it deserves.
  function eta(seconds) {
    if (seconds === null) return "";
    if (seconds < 58) return `${Math.max(5, Math.ceil(seconds / 5) * 5)} s`;
    const minutes = Math.max(1, Math.round(seconds / 60));
    return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${two(minutes % 60)}`;
  }

  function elapsed(seconds) {
    const s = Math.floor(seconds);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return h ? `${h}:${two(m)}:${two(s % 60)}` : `${m}:${two(s % 60)}`;
  }

  function speed(bytes, lang) {
    if (bytes === null) return "";
    const unit = WORDS[lang].unit;
    let i = 0;
    while (bytes >= 999.5 && i < unit.length - 1) {
      bytes /= 1000;
      i += 1;
    }
    const digits = i >= 2 && bytes < 100 ? 1 : 0;
    const figure = bytes.toFixed(digits);
    return `${lang === "fr" ? figure.replace(".", ",") : figure} ${unit[i]}/s`;
  }

  // The sessions worth showing: active, or finished not long ago.
  function visible(sessions, now, hidden) {
    return sessions.filter((s) => !hidden.has(s.id) &&
      (active(s) || s.status === "stopped" || now - s.updated < DONE_SHOWN));
  }

  // The one chosen by hand if it is still there, else an active one.
  function pick(sessions, chosen) {
    return sessions.find((s) => s.id === chosen) || sessions.find(active) || sessions[0] || null;
  }

  // Hiding lasts until that session starts again.
  function unhide(hidden, sessions) {
    for (const s of sessions) {
      if (!hidden.has(s.id)) continue;
      if (active(s) && hidden.get(s.id) === "ended") hidden.delete(s.id);
      else if (!active(s)) hidden.set(s.id, "ended");
    }
  }

  function stepText(s) {
    if (s.step === null || (s.steps.length === 1 && s.steps[0].label === s.title)) return "";
    return s.steps.length > 1 ? `${s.steps[s.step].label} (${s.step + 1}/${s.steps.length})` : s.steps[s.step].label;
  }

  // The figures at the right of the strip, most useful first.
  function figures(s, lang) {
    const w = WORDS[lang];
    const out = [];
    if (s.status !== "running") out.push(w[s.status]);
    if (s.percent !== null && s.status !== "done") out.push(percent(s.percent, lang));
    if (active(s)) {
      if (s.eta !== null) out.push(w.left(eta(s.eta)));
      else if (s.percent === null) out.push(elapsed(s.elapsed));
    }
    return out;
  }

  return { WORDS, language, active, percent, eta, elapsed, speed, visible, pick, unhide, stepText, figures };
})();
