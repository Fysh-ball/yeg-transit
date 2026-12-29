import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beforeEach, mock, test } from "node:test";
import vm from "node:vm";

const SITE = "https://canadabus.org";
const PAGE = `${SITE}/`, APP = `${SITE}/app.js?v=1`;
let store, answer, onFetch, behind;

const response = (body, status = 200) => ({ body, status, ok: status < 400, clone() { return this; } });
const key = (r) => new URL(typeof r === "string" ? r : r.url, PAGE).href;

beforeEach(() => {
  mock.timers.reset();
  mock.timers.enable({ apis: ["setTimeout"] });
  store = new Map();
  behind = [];
  const cache = { put: async (r, res) => void store.set(key(r), res) };
  const on = {};
  vm.runInNewContext(readFileSync(new URL("../web/sw.js", import.meta.url), "utf8"), {
    self: { addEventListener: (name, f) => { on[name] = f; } }, location: { origin: SITE }, URL, setTimeout, clearTimeout, console,
    Response: { error: () => response("error", 0) },
    fetch: () => new Promise((ok, fail) => { answer = { ok, fail }; }),
    caches: { open: async () => cache, match: async (r) => store.get(key(r)) },
  });
  onFetch = on.fetch;
});

const ask = (url, mode = "navigate") => {
  let sent;
  onFetch({ request: { method: "GET", url, mode }, respondWith: (p) => { sent = p; }, waitUntil: (p) => behind.push(p) });
  return sent;
};
const settle = () => new Promise((ok) => setImmediate(ok));
const state = async (p) => { let now = "waiting"; p.then((r) => { now = r.body; }); await settle(); return now; };

test("a page with no answer opens the saved copy at 3 s, not before", async () => {
  store.set(PAGE, response("saved"));
  const got = ask(PAGE);
  mock.timers.tick(2900);
  assert.equal(await state(got), "waiting");
  mock.timers.tick(200);
  assert.equal(await state(got), "saved");
});

test("the late answer is still saved for the next start", async () => {
  store.set(PAGE, response("saved"));
  const got = ask(PAGE);
  mock.timers.tick(3100);
  assert.equal(await state(got), "saved");
  answer.ok(response("new"));
  assert.equal(behind.length, 1, "the browser is told to keep the worker alive");
  await behind[0];
  assert.equal(store.get(PAGE).body, "new");
});

test("a quick answer wins over the saved copy", async () => {
  store.set(PAGE, response("saved"));
  const got = ask(PAGE);
  mock.timers.tick(1000);
  answer.ok(response("new"));
  assert.equal((await got).body, "new");
});

test("nothing saved: wait for the network however long it takes", async () => {
  const got = ask(`${SITE}/icon.svg`, "no-cors");
  mock.timers.tick(20000);
  assert.equal(await state(got), "waiting");
  answer.ok(response("new"));
  assert.equal((await got).body, "new");
});

test("a saved file with a version in its name opens at once and refreshes behind", async () => {
  store.set(APP, response("saved"));
  const got = ask(APP, "no-cors");
  mock.timers.tick(0);
  assert.equal(await state(got), "saved");
  answer.ok(response("new"));
  await behind[0];
  assert.equal(store.get(APP).body, "new");
});

test("offline and a server error both open the saved copy, and an error is never saved", async () => {
  store.set(PAGE, response("saved"));
  let got = ask(PAGE);
  answer.fail(new Error("offline"));
  assert.equal((await got).body, "saved");
  got = ask(`${PAGE}?utm=1`);
  answer.ok(response("down", 503));
  assert.equal((await got).body, "saved");
  assert.deepEqual([...store.keys()], [PAGE]);
  assert.equal(store.get(PAGE).body, "saved");
});

test("the donate link is left to the browser, so a slow answer never opens the bus app instead", () => {
  store.set(PAGE, response("saved"));
  assert.equal(ask(`${SITE}/donate`), undefined);
});
