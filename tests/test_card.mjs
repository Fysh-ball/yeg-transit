import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { beforeEach, test } from "node:test";
import vm from "node:vm";

const NOW = 1797900000;
const SOURCE = readFileSync(new URL("../web/app.js", import.meta.url), "utf8");
let page, answer;

// A page that accepts whatever the script does to it; only the card's own HTML is looked at.
function anything() {
  const node = new Proxy(function () {}, {
    get: (_, k) => (k === Symbol.toPrimitive ? () => "" : k === Symbol.iterator ? [][Symbol.iterator].bind([]) : k === "then" ? undefined : node),
    set: () => true,
    apply: () => node,
    construct: () => node,
  });
  return node;
}

beforeEach(() => {
  const any = anything();
  class FixedDate extends Date {
    constructor(...a) { super(...(a.length ? a : [NOW * 1000])); }
    static now() { return NOW * 1000; }
  }
  page = vm.createContext({
    document: any, navigator: {}, location: new URL("https://canadabus.org/"), history: any, matchMedia: () => any,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, Date: FixedDate, URL, URLSearchParams, AbortController, console: { ...console, warn() {} },
    fetch: async (path) => (path.includes("/departures") ? Response.json(answer) : new Response("", { status: 503 })), requestAnimationFrame() {}, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
    addEventListener() {}, MutationObserver: any, CSS: { escape: String }, innerWidth: 390, innerHeight: 844, scrollTo() {},
  });
  page.window = page;
  vm.runInContext(SOURCE, page);
});

const bus = (seconds, more = {}) => ({ time: NOW + seconds, route: "009", headsign: "9 Southgate", live: true, ...more });
const text = (html) => html.replace(/<svg.*?<\/svg>/gs, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").replace(/ ,/g, ",").trim();
const card = (stop, buses) => text(page.grouped({ id: "1", ...stop }, buses, NOW));

async function liveCard(departures, live_age) {
  answer = { now: NOW, live_age, alerts: [], stop: { lat: 53.5, lon: -113.5, where: "", code: "1", routes: "009" }, departures };
  const el = { dataset: {}, classList: { toggle() {} }, toggleAttribute() {}, contains: () => false, querySelector: () => null, querySelectorAll: () => [], innerHTML: "" };
  await page.renderStop({ id: "1", name: "Stop", tt: { to: NOW + 99 * 3600, rows: [] } }, el);
  return text(el.innerHTML);
}

test("later buses count to the bus, like the main number, with or without a walk", () => {
  const buses = [bus(12 * 60), bus(27 * 60), bus(42 * 60)];
  assert.match(card({ walk: 5 }, buses), /then 27, 42 min.*Bus in 12 min/);
  assert.match(card({}, buses), /then 27, 42 min.*Bus in 12 min/);
});

test("a walk time keeps the word scheduled", () => {
  assert.match(card({ walk: 5 }, [bus(11 * 60, { live: false })]), /Go in 6 min scheduled/);
  assert.match(card({ walk: 5 }, [bus(5 * 60 + 10, { live: false })]), /Go now scheduled/);
  assert.match(card({ walk: 5, list: "time" }, [bus(11 * 60, { live: false })]), /Go in 6 min scheduled/);
  assert.match(card({ walk: 5 }, [bus(70 * 60, { live: false })]), /Walk at \d+:\d\d.* scheduled/);
});

test("a live bus is never called scheduled", () => {
  assert.match(card({ walk: 5 }, [bus(11 * 60)]), /Go in 6 min/);
  assert.doesNotMatch(card({ walk: 5 }, [bus(11 * 60)]), /scheduled/i);
});

test("with no walk set, a bus more than 30 s past is dropped", () => {
  assert.match(card({}, [bus(-31), bus(9 * 60)]), /no more soon Bus in 9 min/);
  assert.doesNotMatch(card({}, [bus(-31), bus(9 * 60)]), /Due/);
  assert.match(card({}, [bus(-30), bus(9 * 60)]), /then 9 min Due/);
  assert.equal(card({}, [bus(-31)]), "");
  assert.doesNotMatch(card({ list: "time" }, [bus(-31), bus(9 * 60)]), /Due/);
});

test("a late bus standing at the stop stays, until the copy is too old to know", async () => {
  const buses = [bus(-90, { at: true }), bus(9 * 60)];
  assert.match(await liveCard(buses, 20), /At stop/);
  const old = await liveCard(buses, 121);
  assert.doesNotMatch(old, /At stop|Due/);
  assert.match(old, /Bus in 9 min/);
});

test("only the Android app offers the leave alarm, and only with a walk time and a known bus", () => {
  const buses = [bus(12 * 60, { trip: "t1", sched: NOW + 660 }), bus(27 * 60, { trip: "t2", sched: NOW + 1620, live: false })];
  const html = (stop, list) => page.grouped({ id: "1", ...stop }, list, NOW);
  assert.doesNotMatch(html({ walk: 5 }, buses), /Tell me when to leave|data-leave|data-alarm|alarm/);
  page.YegApp = { setLeave() {}, leave: () => "" };
  assert.match(html({ walk: 5 }, buses), /data-alarm="1\|t1\|1797900660">Tell me when to leave.*data-alarm="1\|t2\|1797901620">Tell me when to leave/s);
  assert.match(html({ walk: 5 }, buses.slice(1)), /tap for alarm.*data-alarm="1\|t2\|/s);
  assert.match(html({ walk: 5, list: "time" }, buses), /data-leave="1\|t1\|.*data-alarm="1\|t2\|/s);
  assert.doesNotMatch(html({}, buses), /alarm|data-leave/);
  assert.doesNotMatch(html({ walk: 5 }, [bus(12 * 60, { live: false })]), /alarm/);
  page.YegApp = { sync() {} };
  assert.doesNotMatch(html({ walk: 5 }, buses), /alarm|data-leave/);
});

test("three stops marked on the map are added in one go, a saved one is not added twice", () => {
  const stop = (id) => ({ id, code: id, name: `Stop ${id}` });
  const saved = () => vm.runInContext("stops.map((s) => s.id).join()", page);
  vm.runInContext('stops = [{ id: "3", name: "Stop 3" }]; group = "Home"', page);
  for (const id of ["1", "2", "3", "4", "5"]) page.toggleMark(stop(id));
  page.toggleMark(stop("5"));
  vm.runInContext("addStops([...marks.values()])", page);
  assert.equal(saved(), "3,1,2,4");
  assert.equal(vm.runInContext("marks.size + String(setupStop) + String(group)", page), "0nullnull");
  page.addStops([stop("6")]);
  assert.equal(vm.runInContext("setupStop", page), "6");
});
