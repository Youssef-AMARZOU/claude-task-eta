// Offline: node --test tests/extension
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const source = (name) => readFileSync(new URL(`../../extension/${name}`, import.meta.url), "utf8");
const TOKEN = "t".repeat(43);
const plain = (value) => JSON.parse(JSON.stringify(value));

const formats = vm.createContext({});
vm.runInContext(source("format.js"), formats);
const T = formats.TaskEta;

const raw = (extra = {}) => ({
  session_id: "s1", title: "Film", status: "running", current_step_index: 0, percent: 47.9, eta_seconds: 110,
  speed_bps: 25165824, elapsed_seconds: 65, detail_text: "x", updated_at: 1000,
  steps: [{ label: "Get", state: "running" }, { label: "Check", state: "pending" }], ...extra,
});

function worker({ config = { port: 8766, token: TOKEN }, status = 200, body, fail = false } = {}) {
  const calls = [];
  let listener;
  const context = vm.createContext({
    AbortSignal, Date,
    chrome: { runtime: { id: "me", getURL: (p) => `chrome-extension://me/${p}`, onMessage: { addListener: (f) => (listener = f) } } },
    fetch: async (url, options) => {
      if (url.startsWith("chrome-extension:")) return { json: async () => config };
      calls.push([url, options]);
      if (fail) throw new TypeError("Failed to fetch");
      return { ok: status === 200, status, json: async () => body ?? { schema_version: 1, generated_at: 1001, sessions: [raw()] } };
    },
  });
  vm.runInContext(source("worker.js"), context);
  const ask = (message = "state", sender = { id: "me", origin: "https://claude.ai" }) =>
    new Promise((resolve) => listener(message, sender, resolve) || resolve("ignored"));
  return { ask, calls };
}

test("worker: reads the state with the token and never passes it on", async () => {
  const { ask, calls } = worker();
  const answer = await ask();
  assert.equal(calls[0][0], "http://127.0.0.1:8766/v1/state");
  assert.equal(calls[0][1].headers.Authorization, `Bearer ${TOKEN}`);
  assert.equal(calls[0][1].redirect, "error");
  assert.equal(answer.ok, true);
  assert.equal(answer.sessions[0].speed, 25165824);
  assert.ok(!JSON.stringify(answer).includes(TOKEN));
});

test("worker: only claude.ai pages with our script are answered", async () => {
  const { ask, calls } = worker();
  for (const sender of [{ id: "other", origin: "https://claude.ai" }, { id: "me", origin: "https://evil.example" }, { id: "me" }])
    assert.equal(await ask("state", sender), "ignored");
  assert.equal(await ask({ url: "http://x" }), "ignored");
  assert.equal(calls.length, 0);
});

test("worker: several tabs share one request", async () => {
  const { ask, calls } = worker();
  await Promise.all([ask(), ask(), ask()]);
  assert.equal(calls.length, 1);
});

test("worker: server off, refused, bad token file or unknown schema", async () => {
  for (const options of [{ fail: true }, { status: 401 }, { config: { port: 8766, token: "short" } },
    { config: { port: 9999, token: TOKEN } }, { config: null }, { body: { schema_version: 2, sessions: [] } },
    { body: { schema_version: 1 } }, { body: null, status: 500 }])
    assert.deepEqual(plain(await worker(options).ask()), { ok: false });
});

test("worker: unexpected values are dropped", async () => {
  const sessions = [raw({ percent: 250, eta_seconds: "5", speed_bps: -1, current_step_index: 9, title: { a: 1 } }),
    raw({ status: "<img>" }), null, 3, raw({ session_id: 4 }), raw({ steps: "x" }), raw({ steps: [null, { label: 1, state: "z" }] })];
  const answer = plain(await worker({ body: { schema_version: 1, generated_at: 1, sessions } }).ask());
  assert.equal(answer.sessions.length, 3);
  const s = answer.sessions[0];
  assert.deepEqual([s.percent, s.eta, s.speed, s.step, s.title], [100, null, null, null, ""]);
  assert.deepEqual(answer.sessions[2].steps, [{ label: "", state: "pending" }, { label: "", state: "pending" }]);
});

test("figures in both languages", () => {
  assert.deepEqual([0, 12, 57, 58, 110, 3590, 3900].map((s) => T.eta(s)),
    ["5 s", "15 s", "60 s", "1 min", "2 min", "1 h 00", "1 h 05"]);
  assert.equal(T.eta(null), "");
  assert.deepEqual([5, 65, 3725].map(T.elapsed), ["0:05", "1:05", "1:02:05"]);
  assert.deepEqual([[999, "en"], [25165824, "en"], [25165824, "fr"], [999999, "en"], [2.5e9, "fr"]].map((a) => T.speed(...a)),
    ["999 B/s", "25.2 MB/s", "25,2 Mo/s", "1.0 MB/s", "2,5 Go/s"]);
  assert.deepEqual([T.percent(99.9, "en"), T.percent(47, "fr"), T.percent(null, "en")], ["99%", "47\u202f%", ""]);
  assert.deepEqual(["fr-FR", "fr", "en-US", "de", undefined].map(T.language), ["fr", "fr", "en", "en", "en"]);
  assert.deepEqual(Object.keys(T.WORDS.fr), Object.keys(T.WORDS.en));
});

const session = (extra) => ({ id: "a", title: "Film", status: "running", steps: [], step: null, percent: 40, eta: 110,
  speed: null, elapsed: 9, detail: "", updated: 1000, ...extra });

test("what the strip says", () => {
  assert.deepEqual(plain(T.figures(session(), "en")), ["40%", "2 min left"]);
  assert.deepEqual(plain(T.figures(session({ percent: null, eta: null }), "en")), ["0:09"]);
  assert.deepEqual(plain(T.figures(session({ status: "stalled", eta: null }), "fr")), ["Bloquée", "40\u202f%"]);
  assert.deepEqual(plain(T.figures(session({ status: "done", percent: 100 }), "en")), ["Done"]);
  const steps = [{ label: "Get" }, { label: "Check" }];
  assert.equal(T.stepText(session({ steps, step: 1 })), "Check (2/2)");
  assert.equal(T.stepText(session({ steps: [{ label: "Film" }], step: 0 })), "");
});

test("which sessions show, and how long", () => {
  const all = [session({ id: "done", status: "done" }), session({ id: "stopped", status: "stopped" }), session({ id: "run" })];
  const ids = (now, hidden = new Map()) => plain(T.visible(all, now, hidden).map((s) => s.id));
  assert.deepEqual(ids(1010), ["done", "stopped", "run"]);
  assert.deepEqual(ids(1061), ["stopped", "run"]);
  assert.deepEqual(ids(1010, new Map([["run", "active"]])), ["done", "stopped"]);
  assert.equal(T.pick(all, null).id, "run");
  assert.equal(T.pick(all, "done").id, "done");
  assert.equal(T.pick(all, "gone").id, "run");
  assert.equal(T.pick([], null), null);
});

test("hidden until it starts again", () => {
  const hidden = new Map([["a", "active"]]);
  T.unhide(hidden, [session()]);
  assert.ok(hidden.has("a"));
  T.unhide(hidden, [session({ status: "done" })]);
  assert.ok(hidden.has("a"));
  T.unhide(hidden, [session()]);
  assert.ok(!hidden.has("a"));
});

test("content script: text only, closed root, no secrets, no network", () => {
  const code = source("content.js");
  for (const bad of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "fetch(", "XMLHttpRequest",
    "token", "localStorage", "sessionStorage"]) assert.ok(!code.includes(bad), bad);
  assert.match(code, /attachShadow\(\{ mode: "closed" \}\)/);
});
