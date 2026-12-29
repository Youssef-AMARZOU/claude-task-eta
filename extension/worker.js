// Reads the local claude-task-eta server for the content script. The token
// stays here: neither the page nor the content script ever receives it.
"use strict";

const URL_STATE = "http://127.0.0.1:8766/v1/state";
const STATUSES = ["running", "slow", "stalled", "stopped", "done"];
const STEP_STATES = ["pending", "running", "done", "failed"];
const REUSE = 800; // ms: several tabs share one request

let token = null;
let last = null; // { at, answer: Promise }

async function readToken() {
  if (token) return token;
  const response = await fetch(chrome.runtime.getURL("token.json"), { cache: "no-store" });
  const config = await response.json();
  if (config.port !== 8766 || !/^[A-Za-z0-9_-]{43}$/.test(config.token)) throw new Error("bad token.json");
  return (token = config.token);
}

const text = (value, length) => (typeof value === "string" ? value.slice(0, length) : "");
const number = (value) => (typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null);

// Only known fields of the expected type go any further.
function checkSession(raw) {
  if (!raw || typeof raw !== "object" || !STATUSES.includes(raw.status) || !text(raw.session_id, 200)) return null;
  const steps = (Array.isArray(raw.steps) ? raw.steps : []).slice(0, 50).map((step) => ({
    label: text(step && step.label, 200),
    state: STEP_STATES.includes(step && step.state) ? step.state : "pending",
  }));
  const index = raw.current_step_index;
  const percent = number(raw.percent);
  return {
    id: text(raw.session_id, 200),
    title: text(raw.title, 200),
    status: raw.status,
    steps,
    step: Number.isInteger(index) && index >= 0 && index < steps.length ? index : null,
    percent: percent === null ? null : Math.min(100, percent),
    eta: number(raw.eta_seconds),
    speed: number(raw.speed_bps),
    elapsed: number(raw.elapsed_seconds) || 0,
    detail: text(raw.detail_text, 300),
    updated: number(raw.updated_at) || 0,
  };
}

async function load() {
  try {
    const response = await fetch(URL_STATE, {
      headers: { Authorization: "Bearer " + (await readToken()) },
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      signal: AbortSignal.timeout(2000),
    });
    if (response.status === 401) token = null; // token.json may have been rewritten
    if (!response.ok) return { ok: false };
    const body = await response.json();
    if (body.schema_version !== 1 || !Array.isArray(body.sessions)) return { ok: false };
    return { ok: true, now: number(body.generated_at) || 0, sessions: body.sessions.slice(0, 50).map(checkSession).filter(Boolean) };
  } catch {
    return { ok: false }; // the server is off, which is normal
  }
}

function state() {
  const now = Date.now();
  if (!last || now - last.at > REUSE || now < last.at) last = { at: now, answer: load() };
  return last.answer;
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.origin !== "https://claude.ai" || message !== "state") return false;
  state().then(reply);
  return true; // the reply comes later
});
