import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { onRequest } from "../functions/api/[[path]].js";
import { onRequest as cityRequest } from "../functions/city/[[path]].js";
import { onRequest as donateRequest } from "../functions/donate.js";

const BUSES = { yeg: [53.52, -113.68], cgy: [51.01, -114.18], yyj: [48.49, -123.42] };
let asked;

beforeEach(() => {
  asked = [];
  const store = new Map();
  globalThis.caches = { default: { match: async (k) => store.get(k)?.clone(), put: async (k, r) => void store.set(k, r) } };
  globalThis.fetch = async (u) => {
    asked.push(new URL(u).pathname + new URL(u).search);
    const bus = BUSES[new URL(u).searchParams.get("city") ?? "yeg"];
    return bus ? Response.json({ now: 1, buses: [bus] }) : Response.json({ error: "no such city" }, { status: 404 });
  };
});

const get = (query) => onRequest({ request: new Request(`https://canadabus.org/api/vehicles${query}`), waitUntil() {} });
const firstBus = async (query) => (await (await get(query)).json()).buses[0];

test("a BC town's code reaches the origin", async () => {
  assert.deepEqual(await firstBus("?city=yyj"), [48.49, -123.42]);
  assert.deepEqual(asked, ["/api/vehicles?city=yyj"]);
});

test("cities never share a cached copy", async () => {
  for (const round of [1, 2]) {
    assert.deepEqual(await firstBus(""), [53.52, -113.68], `Edmonton, round ${round}`);
    assert.deepEqual(await firstBus("?city=yyj"), [48.49, -123.42], `Victoria, round ${round}`);
    assert.deepEqual(await firstBus("?city=cgy"), [51.01, -114.18], `Calgary, round ${round}`);
  }
  assert.equal(asked.length, 3, "the second round comes from the cache");
});

test("cities asked at the same moment each get their own answer", async () => {
  assert.deepEqual(await Promise.all(["", "?city=yyj", "?city=cgy"].map(firstBus)),
    [[53.52, -113.68], [48.49, -123.42], [51.01, -114.18]]);
});

test("Edmonton by name shares Edmonton's copy, and a cache-buster changes nothing", async () => {
  for (const query of ["", "?city=yeg", "?x=1", "?city=yeg&x=2"]) assert.deepEqual(await firstBus(query), [53.52, -113.68]);
  assert.deepEqual(asked, ["/api/vehicles"]);
});

test("an unknown code gets the origin's refusal, not Edmonton", async () => {
  await firstBus("");
  assert.equal((await get("?city=zzz")).status, 404);
  assert.deepEqual(asked, ["/api/vehicles", "/api/vehicles?city=zzz"]);
});

test("a malformed code is refused without asking the origin", async () => {
  for (const code of ["YYJ", "yy", "yyjx", "y1j", "yyj%0A"]) assert.equal((await get(`?city=${code}`)).status, 404, code);
  assert.deepEqual(asked, []);
});

const cityPage = (path) => cityRequest({ request: new Request(`https://canadabus.org${path}`), waitUntil() {} });
const html = (body, status = 200) => async (u) => (asked.push(new URL(u).pathname + new URL(u).search),
  new Response(body, { status, headers: { "content-type": "text/html; charset=utf-8" } }));

test("a city page comes from the bus server once an hour, whatever the query", async () => {
  globalThis.fetch = html("Calgary");
  for (const path of ["/city/calgary", "/city/calgary?x=1"]) {
    const r = await cityPage(path);
    assert.deepEqual([r.status, await r.text(), r.headers.get("cache-control")], [200, "Calgary", "no-cache"]);
  }
  assert.deepEqual(asked, ["/city/calgary"]);
});

test("a city page past its hour still opens when both bus servers are down", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: 0 });
  globalThis.fetch = html("Calgary");
  await cityPage("/city/calgary");
  t.mock.timers.tick(2 * 3600 * 1000);
  globalThis.fetch = html("down", 502);
  assert.equal(await (await cityPage("/city/calgary")).text(), "Calgary");
  assert.equal((await cityPage("/city/toronto")).status, 503);
});

test("a city that isn't served stays a 404 and is not kept", async () => {
  globalThis.fetch = html("not here", 404);
  assert.equal((await cityPage("/city/atlantis")).status, 404);
  globalThis.fetch = html("now served");
  assert.equal((await cityPage("/city/atlantis")).status, 200);
});

test("/donate forwards at once with the servers down, and hands the click on with what tells a browser from a program", async () => {
  const sent = [];
  globalThis.fetch = async (u, opts) => { sent.push([new URL(u).pathname, opts]); throw new Error("down"); };
  const behind = [];
  const r = donateRequest({ request: new Request("https://canadabus.org/donate?x=1", { headers: { "user-agent": "Phone", "sec-fetch-site": "same-origin" } }),
    waitUntil: (p) => behind.push(p) });
  assert.equal(r.status, 302);
  assert.equal(r.headers.get("location"), "https://ko-fi.com/littlelanternlabs");
  assert.equal(r.headers.get("cache-control"), "no-store");
  await Promise.all(behind);
  assert.equal(sent[0][0], "/donate");
  assert.deepEqual(sent[0][1].headers, { "user-agent": "Phone", "sec-fetch-site": "same-origin" });
  assert.equal(sent[0][1].redirect, "manual", "the server's own forward must not be followed to Ko-fi");
});
