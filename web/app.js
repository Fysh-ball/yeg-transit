// Saved stops live in localStorage on this phone; each keeps a cached timetable for offline use.
const KEY = "yeg.stops";
const $ = (s) => document.querySelector(s);
let stops = load();
// Android app moved from bus.fysh.site: that domain's storage stays behind, so take the stops back from the widget's copy.
if (!stops.length && window.YegApp && YegApp.stops) {
  try { stops = clean(JSON.parse(YegApp.stops())); } catch (e) { console.warn("widget stops:", e.message); }
}
// Before v76, "Show more routes" saved "Buses to show" as 10 with no way back. Undo that once (a 10 picked in settings goes too).
try {
  if (!localStorage.getItem("yeg.n10")) {
    const hit = stops.filter((s) => s.n === 10);
    hit.forEach((s) => delete s.n);
    if (hit.length) save();
    localStorage.setItem("yeg.n10", "1");
  }
} catch (e) { console.warn("n10:", e.message); }
// Just moved here from yegbus.com (index.html's #move): say so once, with the home-screen hint.
try {
  if (localStorage.getItem("yeg.moved") === "1") {
    $("#moved").hidden = false;
    $("#moved button").onclick = () => { $("#moved").hidden = true; try { localStorage.setItem("yeg.moved", "2"); } catch {} };
  }
} catch (e) { console.warn("moved:", e.message); }

function load() {
  try { return clean(JSON.parse(localStorage.getItem(KEY))); } catch { return []; }
}
// Numbers stay numbers: a stop can arrive from a #move link or the widget, and walk and n are put in the page unescaped.
// A #move link can come from anyone, so cap the list and drop a route filter that isn't a list of names.
function clean(list) {
  return (Array.isArray(list) ? list : []).filter((s) => s && typeof s.id === "string").slice(0, 50)
    .map((s) => ({ ...s, walk: Math.min(Math.max(Number(s.walk) || 0, 0), 60) || undefined, n: Number(s.n) || undefined,
      only: Array.isArray(s.only) && s.only.every((r) => typeof r === "string") ? s.only : undefined }));
}
// Blocked cookies or site data make localStorage throw: say so on screen, or stops vanish without a word.
function storageOk() {
  try { localStorage.setItem("yeg.probe", "1"); localStorage.removeItem("yeg.probe"); return true; } catch (e) { console.warn("storage:", e.message); return false; }
}
function save() {
  try { localStorage.setItem(KEY, JSON.stringify(stops)); $("#nosave").hidden = true; } catch (e) { console.warn("save failed:", e.message); $("#nosave").hidden = false; }
  // Ask the browser not to clear saved stops when space runs low (Chrome grants it quietly; Firefox asks once).
  // ponytail: iPhone Safari still clears a site after 7 days unvisited unless it's on the home screen; the tips say how.
  navigator.storage?.persisted?.().then((p) => p || navigator.storage.persist()).catch((e) => console.warn("persist:", e.message));
  sync();
}
// Android app only: hand the stops (without their timetables) and the open tab to the home-screen widget.
function sync() {
  if (!window.YegApp) return;
  try {
    const slim = stops.map(({ id, code, name, group, lat, lon, only, walk, n }) => ({ id, code, name, group, lat, lon, only, walk, n }));
    window.YegApp.sync(JSON.stringify(slim), group || "");
    // The widget dresses like the app: "material-dark", "glass-light"... (apps before v54's widget lack look())
    const de = document.documentElement, t = de.dataset.theme;
    window.YegApp.look?.(de.dataset.look + (t === "dark" || (!t && matchMedia("(prefers-color-scheme: dark)").matches) ? "-dark" : "-light"));
    window.YegApp.widget?.(localStorage.getItem("yeg.widget") || "card"); // apps before 1.20 lack widget()
  } catch (e) { console.warn("widget sync:", e.message); }
}

async function api(path) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 11000); // the edge tries the Pi 4 s, then home-a 6 s
  try {
    const r = await fetch("/api/" + path, { signal: ctl.signal });
    if (!r.ok) throw new Error(`${r.status} ${(await r.json().catch(() => ({}))).error || ""}`);
    return await r.json();
  } finally { clearTimeout(t); }
}

// ETS answers texts to 31100 for its own 4-digit stops; other agencies' stops have letter-prefixed ids.
const smsOk = (s) => /^\d+$/.test(s.id);
const smsLink = (s) => `sms:31100?&body=${encodeURIComponent(s.code)}`;

function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]); }

function clock(t) { return new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); }
function mins(t, now) {
  const m = Math.round((t - now) / 60);
  return m <= 0 ? `<span class="due">Due</span>` : m < 60 ? `${m}<span class="u"> min</span>` : clock(t);
}

// ETS short names are zero-padded ("005") and headsigns repeat the number ("5 Coliseum").
function routeLabel(r) { return String(r).replace(/(^|\|)0+(?=\w)/g, "$1").replace(/\|/g, "/"); } // YRT's late-night "098|099" reads "98/99"
function headLabel(h, r) {
  const n = routeLabel(r);
  return h.startsWith(n + " ") ? h.slice(n.length + 1) : h;
}

// Android app only: "Tell me when to leave" for a bus at a stop with a walk time. A browser can't wake a phone without a push server.
const leaves = new Map(); // "stop|trip|timetable time" -> what the app's alarm needs, as fresh as the last refresh
function leaveKey(stopId, d, now, walk) {
  if (!window.YegApp?.setLeave || !stopId || !walk || !d.trip) return "";
  const key = `${stopId}|${d.trip}|${d.sched}`, skew = Math.round(Date.now() / 1000) - now;
  leaves.set(key, { stop: stopId, trip: d.trip, sched: d.sched, time: d.time + skew, walk, live: !!d.live,
    line: `${routeLabel(d.route)} ${headLabel(d.headsign, d.route)}`.trim().slice(0, 120) });
  return key;
}
const leaveButton = (key) => (key ? `<button class="dep map-link" type="button" data-alarm="${esc(key)}">Tell me when to leave</button>` : "");
// A live bus opens the map, which has the button. A scheduled one has no map: its line opens onto the button.
function leaveUnder(s, d, now) {
  const key = d.live ? "" : leaveKey(s.id, d, now, walkOf(s));
  return key && `<div class="grp-body"${expanded.has(key) ? "" : " hidden"}>${leaveButton(key)}</div>`;
}
function showLeave() {
  const a = JSON.parse(window.YegApp?.leave?.() || "null");
  $("#leave").hidden = !a;
  if (!a) return;
  const said = a.told ? `Leave now for the ${a.line}. Bus at ${clock(a.bus)}.`
    : `Alarm set: leave at ${clock(a.bus - a.walk * 60)} for the ${a.line}. Bus at ${clock(a.bus)} from ${a.name}.`;
  if ($("#leave span").textContent !== said) $("#leave span").textContent = said;
  $("#leave button").textContent = a.told ? "OK" : "Cancel";
  $("#leave button").onclick = () => { YegApp.cancelLeave(); showLeave(); };
}

// One timer, the bus. With a walk time set, a badge under it says when to leave for it (two timers read as one, 2026-10-23).
function row(d, now, walk = 0, stopId = "") {
  const bg = "var(--accent)"; // one brand green, not ETS route colours, so nobody takes this for the official app
  const fg = "var(--accent-text)";
  const atNow = d.at && d.time - now < 60;
  const early = d.at && !atNow; // here already, waiting to leave: the number is when it pulls out, so say that
  const out = d.time - walk * 60; // when to leave home; buses you can't reach anymore are already off the list
  const leave = walk && !atNow && (out - now < 30 ? `<small class="lbl here go">Go now</small>`
    : `<small class="lbl here">${out - now >= 3570 ? `Walk at ${clock(out)}` : `Go in ${Math.round((out - now) / 60)} min`}</small>`);
  const guess = d.live ? "" : `<small>scheduled</small>`; // said with a walk time too: a timetable time must not pass for a live bus
  const tag = leave ? `<i class="under"></i>${leave}${guess}` : early ? `<small class="lbl here">Bus is here</small>` : guess || `<small class="live">live</small>`;
  // Every countdown says what it counts to; "at" when an hour or more out, where mins() shows a clock time.
  const lbl = (word, t) => `<small class="lbl">${word} ${t - now >= 3570 ? "at" : "in"}</small>${mins(t, now)}`;
  const when = atNow ? `<span class="due">At stop</span>` : d.time - now < 30 ? mins(d.time, now) : lbl(early ? "Leaves" : "Bus", d.time);
  const key = leaveKey(stopId, d, now, walk);
  const map = d.live && d.trip ? ` data-trip="${esc(d.trip)}" data-stop="${esc(stopId)}"${key && ` data-leave="${esc(key)}"`} title="Show this bus on a map"`
    : key && ` data-expand="${esc(key)}" aria-expanded="${expanded.has(key)}"`;
  const tagName = map ? "button" : "div"; // a real button: Tab reaches it, Enter opens it
  return `<${tagName} class="dep${map ? " tap" : ""}"${map}><span class="route" style="background:${esc(bg)};color:${esc(fg)};--len:${routeLabel(d.route).length}">${esc(routeLabel(d.route))}</span>
    <span class="head">${esc(headLabel(d.headsign, d.route))}</span><span class="when">${when}${tag}</span></${tagName}>`;
}

// Per-stop settings, like the wall board's: only my routes, walk time, how many routes.
// One line per route and direction; tap it to list its buses, tap a live bus for the map.
const expanded = new Set(); // "stop|route|headsign" lines left open across refreshes
const allRoutes = new Set(); // stop ids showing every route for now; "Buses to show" stays as set
// Snow, rain or bitter cold add up to 3 min on top of every walk time you set (from /api/weather).
let wx = { extra: 0, why: "" };
const walkOf = (s) => (s.walk ? s.walk + wx.extra : 0);
// The sky now, top of the page: one line-art symbol (inline, no emoji font) and the temperature. Keys come from walk_weather().
const CLOUD = "M7 18a4 4 0 0 1-.6-7.96A5.5 5.5 0 0 1 17.3 9.6 4.2 4.2 0 0 1 17 18z";
const RAYS = "M12 2.2v2.6M12 19.2v2.6M2.2 12h2.6M19.2 12h2.6M5.1 5.1 7 7M17 17l1.9 1.9M5.1 18.9 7 17M17 7l1.9-1.9";
const cloud = (t = "") => `<path class="f cl" d="${CLOUD}"${t ? ` transform="${t}"` : ""}/>`;
const SMALL = "translate(4.6 4.6) scale(.76)";
const WX_ICON = {
  sun: `<circle class="f sun" cx="12" cy="12" r="4.4"/><path class="s ray" d="${RAYS}"/>`,
  moon: '<path class="f moon" d="M20.5 14.6A8.6 8.6 0 0 1 9.4 3.5a8.6 8.6 0 1 0 11.1 11.1z"/>',
  "partly-day": `<circle class="f sun" cx="8" cy="8" r="3.3"/><path class="s ray" d="M8 1.6v1.4M1.6 8H3M3.2 3.2l1 1M12.8 3.2l-1 1"/>${cloud(SMALL)}`,
  // the moon is drawn bigger than the sun so it still reads as a moon at 24 px
  "partly-night": `<path class="f moon" d="M11.4 2.4A5.2 5.2 0 1 0 11.4 11.6 5.2 5.2 0 0 1 11.4 2.4z" transform="translate(-3.6 -1.8) scale(1.3)"/>${cloud(SMALL)}`,
  cloud: cloud("translate(0 .5)"),
  fog: `${cloud("translate(0 -2.5)")}<path class="s fog" d="M4 17.4h16M7 21h10"/>`,
  rain: `${cloud("translate(0 -3)")}<path class="s drop" d="M8 17.6l-1.1 3.2M12.4 17.6l-1.1 3.2M16.8 17.6l-1.1 3.2"/>`,
  snow: '<path class="s flake" d="M12 12L12.0 2.5M12.0 5.6L10.1 3.9M12.0 5.6L13.9 3.9M12 12L20.2 7.3M17.5 8.8L18.1 6.3M17.5 8.8L20.0 9.6M12 12L20.2 16.8M17.5 15.2L20.0 14.4M17.5 15.2L18.1 17.7M12 12L12.0 21.5M12.0 18.4L13.9 20.1M12.0 18.4L10.1 20.1M12 12L3.8 16.8M6.5 15.2L5.9 17.7M6.5 15.2L4.0 14.4M12 12L3.8 7.2M6.5 8.8L4.0 9.6M6.5 8.8L5.9 6.3"/>',
  thunder: `${cloud("translate(0 -3)")}<path class="f bolt" d="M13.4 13.2 9 18.6h3.2l-1.2 4 5-6h-3.3z"/>`,
  wind: '<path class="s wind" d="M3 8.5h10.5a2.8 2.8 0 1 0-2.8-2.8M3 12.6h15a2.8 2.8 0 1 1-2.8 2.8M3 16.7h7"/>',
};
// What a rider sees or hears (tooltip, aria-label): plain words, never the keys above.
const WX_WORD = { sun: "Clear", moon: "Clear", "partly-day": "Partly cloudy", "partly-night": "Partly cloudy", cloud: "Cloudy", fog: "Fog", rain: "Rain", snow: "Snow", thunder: "Thunderstorm", wind: "Windy" };
function showWeather() {
  const el = $("#wx"), svg = WX_ICON[wx.icon];
  if (!el || !svg) { if (el) el.hidden = true; return; }
  const t = typeof wx.temp === "number" ? `${wx.temp}\u00b0` : "";
  el.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${svg}</svg>${t}`;
  el.title = el.ariaLabel = `${WX_WORD[wx.icon]}${t ? `, ${t}` : ""}. Forecast`;
  el.hidden = false;
  if (!$("#wx-panel").hidden) wxPanel();
}
// Tap the sky chip: the next 24 hours and the week, from the same /api/weather answer (no extra call).
const wxSvg = (k) => (WX_ICON[k] ? `<svg viewBox="0 0 24 24" aria-hidden="true">${WX_ICON[k]}</svg>` : "");
const UMB = '<svg class="umb" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a9 9 0 0 1 9 9H3a9 9 0 0 1 9-9zM12 12v6.5a2 2 0 0 1-4 0"/></svg>';
const wxPop = (p) => (typeof p === "number" ? `<span class="pop">${UMB}${p}%</span>` : "");
const deg = (v) => (typeof v === "number" ? `${v}\u00b0` : "");
const COL = 52; // px per hour column; the temperature line is drawn on the same grid
function tempLine(hours) {
  const t = hours.map((x) => x.temp), ok = t.filter((v) => typeof v === "number");
  if (ok.length < 2) return "";
  const lo = Math.min(...ok), hi = Math.max(...ok), H = 54, top = 18, span = H - top - 6;
  const y = (v) => top + (hi === lo ? span / 2 : ((hi - v) / (hi - lo)) * span);
  const pts = t.map((v, i) => (typeof v === "number" ? [i * COL + COL / 2, y(v)] : null)).filter(Boolean);
  const path = pts.map(([x, yy], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${yy.toFixed(1)}`).join("");
  const dots = t.map((v, i) => (typeof v === "number" ? `<circle cx="${i * COL + COL / 2}" cy="${y(v).toFixed(1)}" r="3"/><text x="${i * COL + COL / 2}" y="${(y(v) - 7).toFixed(1)}">${v}\u00b0</text>` : "")).join("");
  return `<svg class="tline" width="${hours.length * COL}" height="${H}" style="width:${hours.length * COL}px" aria-hidden="true"><path d="${path}"/>${dots}</svg>`;
}
function wxPanel() {
  const hours = wx.hours || [], days = wx.days || [];
  if (!hours.length && !days.length) { $("#wx-panel").innerHTML = '<p class="hint">No forecast right now. Try again in a few minutes.</p>'; return; }
  const today = days[0], tmr = days[1];
  const line = [`${WX_WORD[wx.icon] || ""}${typeof wx.temp === "number" ? `, ${wx.temp}\u00b0` : ""}.`,
    today ? `High ${deg(today.hi)}, low ${deg(today.lo)}.` : "", wx.soon ? `${wx.soon}.` : "",
    tmr ? `Tomorrow: ${(WX_WORD[tmr.icon] || "").toLowerCase()}, high ${deg(tmr.hi)}.` : ""].filter(Boolean).join(" ");
  const cols = hours.map((x, i) => `<div class="wx-h" title="${WX_WORD[x.icon] || ""}">
    <span>${i ? new Date(x.t).toLocaleTimeString([], { hour: "numeric" }) : "Now"}</span>${wxSvg(x.icon)}${wxPop(x.pop)}</div>`).join("");
  const d = days.map((x, i) => `<div class="wx-d"><span>${i ? new Date(`${x.d}T12:00`).toLocaleDateString([], { weekday: "short" }) : "Today"}</span>
    ${wxSvg(x.icon)}<span class="w">${WX_WORD[x.icon] || ""} ${wxPop(x.pop)}</span><span class="lohi">${deg(x.lo)} <b>${deg(x.hi)}</b></span></div>`).join("");
  $("#wx-panel").innerHTML = `<p class="wx-sum">${line}</p>${cols ? `<h3>Next 24 hours</h3><div class="wx-hours"><div class="wx-cols">${cols}</div>${tempLine(hours)}</div>` : ""}${d ? `<h3>This week</h3>${d}` : ""}`;
}
function setWx(open) {
  $("#wx-panel").hidden = !open;
  $("#wx").setAttribute("aria-expanded", String(open));
  if (open) wxPanel();
}
$("#wx").onclick = (e) => { e.stopPropagation(); setWx($("#wx-panel").hidden); };
document.addEventListener("click", (e) => { if (!$("#wx-panel").hidden && !e.target.closest("#wx-panel")) setWx(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#wx-panel").hidden) { setWx(false); $("#wx").focus(); } });
async function loadWeather() {
  try { wx = await api(city === "yeg" ? "weather" : `weather?${cq(city).slice(1)}`); } catch (e) { console.warn("weather:", e.message); }
  showWeather();
}
// Trips the agency called off, or that a notice closes this stop to, crossed out until their time passes. In the grouped list, one row per route and direction.
function offRow(ds) {
  const d = ds[0], also = ds.slice(1).map((x) => `<s>${clock(x.time)}</s>`).join(", ");
  return `<div class="grp cancelled"><div class="dep"><span class="route" style="--len:${routeLabel(d.route).length}">${esc(routeLabel(d.route))}</span>
    <span class="head"><s>${esc(headLabel(d.headsign, d.route))}</s>${also ? `<span class="then">also ${also}</span>` : ""}</span><span class="when"><s>${clock(d.time)}</s><small>${d.closed ? "stop closed" : "cancelled"}</small></span></div></div>`;
}
// Buses that run fill the card's count, and the soonest leads. Crossed-out ones sit among them by time, never first, never counted.
function card(s, run, off, one, many) {
  const pick = (n) => {
    const on = run.slice(0, n), last = run.length > n ? on.at(-1).time : Infinity;
    const gone = off.filter((c) => c.time <= last || (c.key && on.some((u) => u.key === c.key))).slice(0, n);
    return [...on.slice(0, 1), ...[...on.slice(1), ...gone].sort((a, b) => a.time - b.time)];
  };
  const few = pick(s.n || 3), all = allRoutes.has(s.id), more = run.length + off.length - few.length; // say what is left out, or a route just looks like it stopped running
  const html = (all ? pick(Infinity) : few).map((u) => u.html).join("");
  return html && `<div class="deps">${html}</div>` + (more > 0 ? `<button class="more-routes" data-more="${esc(s.id)}" aria-expanded="${all}">${all ? `Show fewer ${many}` : `Show ${more} more ${more > 1 ? many : one}`}</button>` : "");
}
function grouped(s, list, now, crossed = []) {
  const walk = walkOf(s) * 60, groups = new Map();
  // An old copy still lists buses that have left. One standing at the stop past its time has not.
  const left = (d) => (walk ? d.time - walk < now : d.time < now - 30 && !d.at);
  const keep = list.filter((d) => !(s.only && !s.only.includes(d.route)) && !left(d));
  const off = crossed.filter((d) => d.time >= now && !(s.only && !s.only.includes(d.route)));
  const note = keep.length || !off.length ? "" : none(s, list);
  if (s.list === "time") return note + byTime(s, keep.sort((a, b) => a.time - b.time), off, now);
  for (const d of keep) {
    const key = `${s.id}|${d.route}|${d.headsign}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(d);
  }
  const run = [...groups].map(([key, ds], i) => {
    const unit = (html) => ({ key, time: ds[0].time, html: `<div class="grp">${html}</div>` });
    const open = expanded.has(key);
    // The soonest bus leads: the first card on screen shows it big, with a wave that fills as the bus gets closer.
    const lead = (h) => i ? h : h.replace('class="dep', 'class="dep lead').replace(/<\/(div|button)>$/, wave(s, ds[0], now) + "</$1>");
    if (ds.length === 1) { // one bus: nothing to expand, the line itself opens the map
      const note = ds[0].live && ds[0].trip ? "no more soon \u00B7 tap for map" : leaveUnder(s, ds[0], now) ? "no more soon \u00B7 tap for alarm" : "no more soon";
      return unit(lead(row(ds[0], now, walkOf(s), s.id).replace('</span><span class="when">', `<span class="then">${note}</span></span><span class="when">`)) + leaveUnder(s, ds[0], now));
    }
    const then = ds.slice(1, 3).map((d) => Math.max(0, Math.round((d.time - now) / 60))).join(", ");
    const head = row(ds[0], now, walkOf(s)).replace(/^<(?:div|button) class="dep[^>]*>/, `<button class="dep grp-head" data-expand="${esc(key)}" aria-expanded="${open}">`)
      .replace(/<\/(?:div|button)>$/, "</button>")
      .replace('</span><span class="when">', `<span class="then">${then ? `then ${then} min` : "no more soon"}</span></span><span class="when">`);
    const ask = leaveKey(s.id, ds[0], now, walkOf(s));
    return unit(`${lead(head)}<div class="grp-body"${open ? "" : " hidden"}>${ds[0].live && ds[0].trip ? `<button class="dep map-link" data-trip="${esc(ds[0].trip)}" data-stop="${esc(s.id)}"${ask && ` data-leave="${esc(ask)}"`}>Next bus on map \u203A</button>` : ""}${leaveButton(ask)}${ds.slice(1).map((d) => row(d, now, walkOf(s), s.id)
      .replace(/<span class="head">[^<]*<\/span>/, `<span class="head">${d.live && d.trip ? "Show on map \u203A" : leaveUnder(s, d, now) ? "Set an alarm \u203A" : "Scheduled, no map"}</span>`) + leaveUnder(s, d, now)).join("")}</div>`);
  });
  const lines = new Map();
  for (const d of off) {
    const line = `${s.id}|${d.route}|${d.headsign}`, why = `${line}|${!!d.closed}`;
    lines.set(why, { key: line, ds: [...(lines.get(why)?.ds || []), d] });
  }
  return note + card(s, run, [...lines.values()].map(({ key, ds }) => ({ key, time: ds[0].time, html: offRow(ds) })), "route", "routes");
}
// "All by time": one list, soonest first, across the stop's chosen routes; "Buses to show" counts buses here.
function byTime(s, ds, off, now) {
  const run = ds.slice(0, 30).map((d, i) => {
    const r = row(d, now, walkOf(s), s.id);
    return { time: d.time, html: `<div class="grp">${i ? r : r.replace('class="dep', 'class="dep lead').replace(/<\/(div|button)>$/, wave(s, d, now) + "</$1>")}${leaveUnder(s, d, now)}</div>` };
  });
  return card(s, run, off.map((d) => ({ time: d.time, html: offRow([d]) })), "bus", "buses");
}

// Wave under the lead bus: full when it's time to go, filling over the last 15 minutes. Drawn by drawWaves().
// What pulls in when the lead is Due, drawn from the side facing right; w is its width, b how far its wheels reach below 0.
// The ETS Xcelsior has its front door ahead of the front wheel and the rear door between the wheels.
const LRT = (stripe) => `<path d="M32.5-11.5l-4-4h10l-4 4" fill="none" class="pole"/><path class="white" d="M7.5-11.5H57.5Q61.5-11.5 63.5-6L65 5V7H0V5L1.5-6Q3.5-11.5 7.5-11.5Z"/>`
  + `<path class="glass" d="M4.5-8.5H61L62.5 0H2.5Z"/><path d="M14.5-8.5v8.5M50.5-8.5v8.5" class="mullion"/><rect class="door" x="17.5" y="-8.5" width="5" height="15.5"/>`
  + `<rect class="door" x="42.5" y="-8.5" width="5" height="15.5"/><rect class="${stripe}" x="0" y="3" width="65" height="2"/><rect class="sign" x="59" y="-10.4" width="3.6" height="1.3" rx=".3"/>`
  + `<rect class="bogie" x="4.5" y="7" width="13" height="3" rx="1"/><rect class="bogie" x="47.5" y="7" width="13" height="3" rx="1"/><circle class="tyre" cx="7.5" cy="9.5" r="2.4"/>`
  + `<circle class="tyre" cx="14.5" cy="9.5" r="2.4"/><circle class="tyre" cx="50.5" cy="9.5" r="2.4"/><circle class="tyre" cx="57.5" cy="9.5" r="2.4"/>`;
const VEHICLES = {
  bus: { w: 50.5, b: 13, svg: `<path class="blue" d="M3-11H44Q48-11 49-7L50.5 4V7Q50.5 9 48.5 9H2Q0 9 0 7V-8Q0-11 3-11Z"/><path class="white" d="M0 0H50.3L50.5 4V7Q50.5 9 48.5 9H2Q0 9 0 7Z"/>`
    + `<rect class="glass" x="2" y="-8" width="19" height="6.6" rx=".8"/><rect class="glass" x="27" y="-8" width="12" height="6.6" rx=".8"/><path class="glass" d="M45-8H48.2L49.8 2H45Z"/>`
    + `<rect class="door" x="21.5" y="-8" width="5" height="16" rx=".5"/><rect class="door" x="39.5" y="-8" width="5" height="16" rx=".5"/><path d="M24-8v16M42-8v16M8.5-8v6.6M15-8v6.6M33-8v6.6" class="pillar"/>`
    + `<rect class="sign" x="44.6" y="-10.2" width="4.4" height="1.6" rx=".4"/><circle class="lamp" cx="49.7" cy="5.5" r=".9"/>`
    + `<circle class="tyre" cx="10" cy="9" r="4"/><circle class="tyre" cx="34" cy="9" r="4"/><circle class="hub" cx="10" cy="9" r="1.7"/><circle class="hub" cx="34" cy="9" r="1.7"/>` },
  Capital: { w: 65, b: 10.9, svg: LRT("blue") }, // Capital Line cars carry blue, Metro Line red
  Metro: { w: 65, b: 10.9, svg: LRT("red") },
  Valley: { w: 64, b: 9.4, svg: `<path d="M32-11.5l-4-4h10l-4 4" fill="none" class="pole"/><path class="white" d="M5-11.5H58Q63-11.5 64-5V6Q64 8 62 8H2Q0 8 0 6V-5Q1-11.5 5-11.5Z"/>`
    + `<path class="glass" d="M3-8.5H60.5Q62.5-8.5 63-4V1H1.5V-6Z"/><rect class="door" x="11" y="-8.5" width="4.5" height="16"/><rect class="door" x="29.7" y="-8.5" width="4.5" height="16"/>`
    + `<rect class="door" x="48.5" y="-8.5" width="4.5" height="16"/><rect class="green" x="0" y="2.5" width="64" height="1.6"/><rect class="sign" x="57.5" y="-10.6" width="4" height="1.3" rx=".3"/>`
    + `<rect class="tyre" x="3" y="8" width="58" height="2.4" rx="1.2"/>` },
};
function wave(s, d, now) {
  const m = (d.time - walkOf(s) * 60 - now) / 60;
  const f = m < 0.5 ? 1 : Math.min(1, Math.max(0.04, 1 - m / 15)); // "Due" (rounds to 0 min) means full, same as mins()
  const v = VEHICLES[d.route] || VEHICLES.bus;
  return `<svg class="wave" data-stop="${esc(s.id)}" data-f="${f.toFixed(3)}" data-vw="${v.w}" data-vb="${v.b}" viewBox="0 0 330 24" aria-hidden="true"><path class="track"/><path class="fill"/>`
    + `<g class="bus" opacity="0"><g class="bus-body">${v.svg}</g></g></svg>`;
}
// Big waves on the left shrink to flat at the tip, which runs into the track line. On arrival it fills, flattens,
// the route badge bounces once and a bus pulls in to the end of the line. State per stop survives the 30 s re-render so the wave glides, not jumps.
const waves = new Map(), still = matchMedia("(prefers-reduced-motion: reduce)");
function drawWaves() {
  for (const svg of document.querySelectorAll(".stop:not([hidden]) .lead .wave")) {
    if (!svg.getClientRects().length) continue; // hidden by the look or the wall board
    const f = +svg.dataset.f, id = svg.dataset.stop, W = Math.round(svg.clientWidth) || 330;
    if (svg.viewBox.baseVal.width !== W) svg.setAttribute("viewBox", `0 0 ${W} 24`); // real pixels, so the bus keeps its shape
    const w = waves.get(id) || { cur: f, amp: f >= 1 ? 0 : 8, phase: 0, arrived: false, bus: f >= 1 ? 1 : 0 };
    const k = still.matches ? 1 : 0.04;
    w.cur += (f - w.cur) * k;
    w.amp += ((f >= 1 ? 0 : 8) - w.amp) * (still.matches ? 1 : 0.08);
    w.phase += still.matches ? 0 : 0.045;
    w.bus += ((f >= 1 ? 1 : 0) - w.bus) * (still.matches ? 1 : 0.05);
    if (f >= 1 && !w.arrived) { w.arrived = true; svg.closest(".dep").querySelector(".route").classList.add("arrive"); }
    if (f < 1) w.arrived = false;
    waves.set(id, w);
    const end = w.cur * W, pts = [];
    for (let x = 0; x <= end; x += 2.5) pts.push(`${x ? "L" : "M"}${x.toFixed(1)} ${(12 + w.amp * Math.pow(1 - x / end, 0.85) * Math.sin(x * 330 / W / 9 - w.phase)).toFixed(2)}`);
    pts.push(`L${end.toFixed(1)} 12`);
    svg.querySelector(".fill").setAttribute("d", pts.join(""));
    svg.querySelector(".track").setAttribute("d", end < W ? `M${end.toFixed(1)} 12H${W}` : "");
    const bus = svg.querySelector(".bus"), ease = 1 - Math.pow(1 - w.bus, 3);
    bus.setAttribute("opacity", Math.min(1, w.bus * 2).toFixed(2));
    const vw = +svg.dataset.vw, vb = +svg.dataset.vb, sc = vw > 60 ? 1 : 1.1; // wheels rest on top of the line
    bus.setAttribute("transform", `translate(${(W - vw * sc - (1 - ease) * W * 0.4).toFixed(1)} ${(9.5 - vb * sc).toFixed(2)}) scale(${sc})`);
  }
  requestAnimationFrame(drawWaves);
}
requestAnimationFrame(drawWaves);
const editing = new Set();
let setupStop = null, wiz = 0;
function settingsPanel(s) {
  const all = s.allRoutes || [];
  if (s.id === setupStop) return setupStep(s, all);
  const chips = all.map((r) => `<button class="chip" aria-pressed="${!s.only || s.only.includes(r)}" data-route="${esc(r)}">${esc(routeLabel(r))}</button>`).join("");
  const opt = (vals, cur, f) => vals.map((v) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${f(v)}</option>`).join("");
  const shown = stops.filter((x) => !group || x.group === group), at = shown.indexOf(s); // the order on the tab you're on
  return `<div class="settings" data-stop="${esc(s.id)}">
    <div class="prefs-bar"><button class="icon-btn" type="button" data-settings="${esc(s.id)}" aria-label="Back" title="Back"><svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button><h2>${esc(s.name)}<span class="sub">Stop #${esc(s.code)}</span></h2></div>
    ${all.length ? `<p class="label">Pick routes</p><div class="chips">${chips}</div>` : ""}
    <label>Walk to this stop <span><input type="number" data-set="walk" min="0" max="60" step="1" inputmode="numeric" value="${Number(s.walk) || 0}"> min</span></label>
    <label>Group <select data-set="group">${opt(["", ...new Set([...GROUPS, ...groupNames()]), "+"], s.group || "",
      (v) => esc(v === "" ? "None" : v === "+" ? "New group..." : v))}</select></label>
    ${shown.length > 1 ? `<div class="row">Order <span class="order"><button type="button" data-move="-1"${at ? "" : " disabled"}>Up</button> ${at + 1} of ${shown.length}
      <button type="button" data-move="1"${at < shown.length - 1 ? "" : " disabled"}>Down</button></span></div>` : ""}
    <label>Buses to show <select data-set="n">${opt([3, 4, 5, 6, 8, 10], s.n || 3, String)}</select></label>
    <label>List <select data-set="list">${opt(["", "time"], s.list || "", (v) => (v ? "All buses by time" : "Grouped by route"))}</select></label>
    ${all.length && cityOf(s.id) === "yeg" ? `<label>I change buses: ride <select data-set="ride">${opt(["", ...(s.only || all)], s.xfer?.route || "",
      (v) => (v ? esc(routeLabel(v)) : "No"))}</select></label>${s.xfer ? xferPicker(s) : ""}` : ""}
    <button class="primary" data-settings="${esc(s.id)}">Done</button></div>`;
}

// A new stop: one plain question a screen, big buttons (ask 144). Steps: routes, walk, what it's for, done.
function setupStep(s, all) {
  if (wiz === 0 && !all.length) wiz = 1;
  const id = esc(s.id), back = wiz > (all.length ? 0 : 1) ? `data-wiz="-1"` : `data-settings="${id}"`;
  const dots = [0, 1, 2, 3].map((i) => `<span${i === wiz ? ' class="on"' : ""}></span>`).join("");
  const next = `<button class="primary big" type="button" data-wiz="1">Next</button>`;
  const steps = [
    () => `<h2>Which buses do you take?</h2><p class="note">Leave them all ticked if you're not sure.</p>
      <div class="wiz-list">${all.map((r) => `<button class="wiz-row" type="button" aria-pressed="${!s.only || s.only.includes(r)}" data-route="${esc(r)}"><span class="tick"></span>${esc(routeLabel(r))}</button>`).join("")}</div>${next}`,
    () => `<h2>How long is your walk to the stop?</h2>
      <div class="wiz-walk"><button class="icon-btn" type="button" data-walk="-1" aria-label="Less">&minus;</button><b>${Number(s.walk) || 0} min</b><button class="icon-btn" type="button" data-walk="1" aria-label="More">+</button></div>
      <input type="range" data-set="walk" min="0" max="30" step="1" value="${Number(s.walk) || 0}" aria-label="Walk in minutes">
      <p class="note">On snowy or very cold days we add a little extra time for you.</p>${next}
      <button class="big" type="button" data-walk="0">I don't need this</button>`,
    () => `<h2>What's this stop for?</h2><div class="wiz-tiles">${[...GROUPS, "Shopping"].map((g) => `<button type="button" data-wiz-group="${g}">${g}</button>`).join("")}</div>
      <button class="big" type="button" data-wiz-group="+">Something else</button><button class="big" type="button" data-wiz-group="">Skip</button>`,
    () => `<h2>You're all set</h2><p class="note">${esc(s.name)} is saved. Change anything later with the sliders button on its card.</p>
      <button class="primary big" type="button" data-settings="${id}">Show my bus</button><button class="big" type="button" data-wiz-add>Add another stop</button>`,
  ];
  return `<div class="settings wiz" data-stop="${id}">
    <div class="prefs-bar"><button class="icon-btn" type="button" ${back} aria-label="Back" title="Back"><svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button><div class="dots" aria-label="Step ${wiz + 1} of 4">${dots}</div></div>
    ${steps[wiz]()}</div>`;
}

// Saved transfer: ride s.xfer.route from this stop, change to s.xfer.to; the card says if the change still works.
const conns = new Map(); // "stop|route" -> places you can change, from /connections (this page load only)
function xferPicker(s) {
  const key = `${s.id}|${s.xfer.route}`, list = conns.get(key);
  if (!list) {
    conns.set(key, null);
    api(`stops/${encodeURIComponent(s.id)}/connections?route=${encodeURIComponent(s.xfer.route)}`)
      .then((l) => { conns.set(key, l); rerender(s.id); })
      .catch((e) => { conns.delete(key); console.warn("connections:", e.message); });
  }
  if (!list) return `<p class="note">Finding where you can change...</p>`;
  if (!list.length) return `<p class="note">No other routes to change to on this one.</p>`;
  const cur = list.findIndex((c) => c.route === s.xfer.to && c.headsign === s.xfer.headsign && c.at === s.xfer.at);
  return `<label>then change to <select data-set="xferTo"><option value="">Pick a route</option>${list.map((c, i) =>
    `<option value="${i}"${i === cur ? " selected" : ""}>${esc(routeLabel(c.route))} ${esc(headLabel(c.headsign, c.route))}, at ${esc(c.at_name)}${c.walk_m ? ` (${c.walk_m} m walk)` : ""}</option>`).join("")}</select></label>`;
}
function xferLine(s, x, now) {
  const walk = walkOf(s) * 60, t = x.trips.find((t) => t.time - walk >= now - 30);
  if (!t) return "";
  const to = `${esc(routeLabel(s.xfer.to))} ${esc(headLabel(t.plan?.headsign || s.xfer.headsign || "", s.xfer.to))}`;
  const lead = `${clock(t.time)} ${esc(routeLabel(s.xfer.route))}, change to ${to} at ${esc(s.xfer.at_name)}: `;
  const spare = Math.max(0, Math.round(t.slack / 60));
  const text = t.status === "on_track" ? `on track, ${spare} min to spare`
    : t.status === "tight" ? `tight, ${spare ? `${spare} min` : "under a minute"} to spare`
    : t.status === "missed" ? `likely missed. ${t.next ? `Next one at ${clock(t.next.time)}` : "No later one in the next 3 hours"}.`
    : "none in the next 3 hours.";
  return `<p class="xfer ${t.status || "none"}">${lead}${text}</p>`;
}

async function refreshTimetable(s) {
  const tt = await api(`stops/${encodeURIComponent(s.id)}/timetable?hours=30`);
  s.tt = { to: tt.to, rows: tt.rows };
  save();
}

function offlineRows(s, now) {
  if (!s.tt) return null;
  return s.tt.rows.filter((r) => r[0] >= now - 30)
    .map(([time, route, headsign, color, text_color]) => ({ time, route, headsign, color, text_color, live: false }));
}

// The agency's notices for this stop (closed, moved, detoured). ETS's come with one tap to save the stop they say to use instead.
// Outside Edmonton a long one (Calgary lists every turn of a detour) folds under its title, so the buses stay on screen.
function alertBox(s, alerts) {
  return alerts.map((a) => {
    const routes = a.routes.length ? `${a.routes.length > 1 ? "Routes" : "Route"} ${esc(a.routes.map(routeLabel).join(", "))}` : "";
    const until = a.until ? `until ${new Date(a.until * 1000).toLocaleDateString([], { month: "short", day: "numeric" })}` : "";
    const use = a.use.map((u) => {
      const saved = stops.some((x) => x.id === u.id);
      const add = { id: u.id, code: u.code, name: u.name, lat: u.lat, lon: u.lon, ...(s.group ? { group: s.group } : {}) };
      return `<button ${saved ? "disabled" : ""} data-add='${esc(JSON.stringify(add))}'>${saved ? "Saved" : "Add"} #${esc(u.code)} ${esc(u.name)}</button>`;
    }).join("");
    const long = cityOf(s.id) !== "yeg" && a.text.length > 200;
    const text = !a.text ? "" : long ? `<details><summary>Full notice</summary><p class="lines">${esc(a.text)}</p></details>` : `<p class="lines">${esc(a.text)}</p>`;
    return `<div class="alert"><b>${esc(a.head)}</b>${routes || until ? `<span class="sub">${[routes, until].filter(Boolean).join(" &middot; ")}</span>` : ""}
      ${text}${use}</div>`;
  }).join("");
}

function stopHead(s) {
  const walk = s.walk ? `${s.walk} min walk${wx.extra ? ` + ${wx.extra} for ${esc(wx.why)}` : ""}` : "";
  return `<div class="stop-head"><h2>${esc(s.name)}<span class="sub">${[s.code ? `Stop #${esc(s.code)}` : "", s.where ? esc(s.where) : "", walk].filter(Boolean).join(" &middot; ")}</span></h2>
    <button class="icon-btn" data-settings="${esc(s.id)}" aria-label="Settings for ${esc(s.name)}" title="Settings" aria-expanded="${editing.has(s.id)}">
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="16" cy="7" r="2" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="10" cy="17" r="2" fill="none" stroke="currentColor" stroke-width="2"/></svg>
    </button>
    <button class="icon-btn" data-remove="${esc(s.id)}" aria-label="Remove ${esc(s.name)}" title="Remove">
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
    </button></div>`;
}

// Street plowing in a declared snow event. The road line is the City's own words (measured). The stop line is an ESTIMATE
// from the road alone: the City's map has no sidewalk or stop pad data, and stops beside private property are the owner's.
// ponytail: no City target time shown yet (the document says 24 or 48 h); add it once the City confirms which one applies.
const STOP_GUESS = { done: "Street plowed. Stop likely cleared soon after, estimate.", doing: "Street being plowed now. Stop not cleared yet, estimate.", todo: "Street not plowed yet. Stop not cleared yet, estimate." };
function snowLine(sn, name = "") {
  if (!sn?.event) return "";
  const asOf = sn.as_of ? `, as of ${new Date(sn.as_of * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "";
  const what = !sn.road ? "The City's plowing map doesn't cover this street."
    : `${esc(sn.road)}: ${sn.status ? esc(sn.status) : "no update from the City yet"}.`;
  const guess = sn.road ? (STOP_GUESS[sn.cls] || (sn.status ? "" : STOP_GUESS.todo)) : "";
  const first = /transit cent|lrt|station/i.test(name) ? " The City clears transit centres and LRT stations first, estimate." : "";
  return `<p class="note snow">Street plowing (City of Edmonton${asOf}). ${what}${guess ? ` ${guess}` : ""}${first}</p>`;
}

// Why a stop shows nothing: say the walk time hid them when it did, not that no bus is coming.
const none = (s, list) => `<p class="note">${s.walk && list.some((d) => !s.only || s.only.includes(d.route))
  ? "No bus you can still walk to in the next 3 hours." : `No ${s.only ? "buses on your routes" : "departures"} in the next 3 hours.`}</p>`;

const endedNote = (s) => `<p class="note">The ${esc(agency(cityOf(s.id)))} timetable we have ended ${new Date(s.ended + "T12:00").toLocaleDateString("en-CA", { month: "short", day: "numeric" })}. We have no times for this stop.</p>`;

// A redraw replaces every control. Focus goes to the same one in the new copy; if its bus has left, to the line in its place, else the card's Settings.
const controlName = (e) => [e.tagName, e.ariaLabel, JSON.stringify(e.dataset), e.closest(".alert")?.querySelector("b").textContent].join("|");
function redraw(el, html) {
  const at = el.contains(document.activeElement) ? document.activeElement : null, name = at && controlName(at);
  const rows = () => [...el.querySelectorAll(".deps button")], line = rows().indexOf(at);
  el.innerHTML = html;
  if (!at) return;
  const same = [...el.querySelectorAll("a, button, input, select, summary")].find((e) => controlName(e) === name);
  (same || (line >= 0 && rows()[Math.min(line, rows().length - 1)]) || el.querySelector("[data-settings]"))?.focus({ preventScroll: true });
}

async function renderStop(s, el) {
  const now = Math.floor(Date.now() / 1000);
  let body, offline = false;
  try {
    const x = s.xfer?.to && api(`stops/${encodeURIComponent(s.id)}/transfer?` + new URLSearchParams(
      { route: s.xfer.route, off: s.xfer.off, at: s.xfer.at, to: s.xfer.to, headsign: s.xfer.headsign || "", walk_m: s.xfer.walk_m }))
      .catch((e) => ({ error: e.message })); // said on the card: a missing line would read as no transfer to make
    const d = await api(`stops/${encodeURIComponent(s.id)}/departures?n=30`);
    if (d.stop.routes) s.allRoutes = d.stop.routes.split(",");
    if (d.live_age > 120) d.departures.forEach((x) => delete x.at); // too old to say a bus is still at the stop
    Object.assign(s, { lat: d.stop.lat, lon: d.stop.lon, where: d.stop.where, code: d.stop.code, ended: d.ended }); // code: stops saved before it was kept // nearest group; which kerb
    save();
    const xf = await x;
    body = alertBox(s, d.alerts || []) + snowLine(d.stop.snow, s.name) + (xf?.error ? `<p class="note">Can't check your change to ${esc(routeLabel(s.xfer.to))} right now.</p>` : xf ? xferLine(s, xf, d.now) : "") +
      (d.ended ? endedNote(s) : grouped(s, d.departures, d.now, [...(d.cancelled || []), ...(d.closed || [])].sort((a, b) => a.time - b.time)) || none(s, d.departures));
    el.toggleAttribute("data-ended", !!d.ended);
    if (d.live_age == null) delete el.dataset.live; // ETS never answered since the server started: nothing here is live
    else el.dataset.live = d.live_age > 120 ? now - d.live_age : now; // ETS's feed itself stalled: the stale pill says so
    if (!s.tt || s.tt.to - now < 12 * 3600) refreshTimetable(s).catch((e) => console.warn("timetable:", e.message));
  } catch (e) {
    if (e.message.startsWith("404 no such stop")) { // dropped by the agency: old saved times would send people to a dead stop (not any 404: an edge or proxy one is just down)
      body = `<div class="alert"><b>${agency(cityOf(s.id))} no longer lists this stop.</b> It may have closed or been renumbered.
        ${s.lat ? `<button data-near-stop="${esc(s.id)}">Stops near here</button>` : ""}</div>`;
      redraw(el, stopHead(s) + body);
      return;
    }
    offline = true;
    console.warn("live fetch failed:", e.message);
    const rows = offlineRows(s, now);
    body = s.ended ? endedNote(s) : !rows ? `<p class="note">No saved timetable for this stop yet.</p>` : grouped(s, rows, now) ||
      (rows.length ? none(s, rows) : `<p class="note">The saved timetable has run out. It updates next time you're online.</p>`);
    if (!s.ended) body += `<p class="note">Scheduled times only. Buses may be early or late.</p>`;
  }
  if (offline && smsOk(s)) body += `<a class="sms" href="${smsLink(s)}">Text ${esc(s.code)} to 31100 for live times</a>`;
  const was = el.querySelector(".lead .when")?.textContent;
  const title = (d) => d.closest(".alert").querySelector("b").textContent;
  const reading = [...el.querySelectorAll(".alert details[open]")].map(title); // the 30 s refresh must not close a notice being read
  redraw(el, stopHead(s) + (editing.has(s.id) ? settingsPanel(s) : "") + body);
  el.querySelectorAll(".alert details").forEach((d) => { d.open = reading.includes(title(d)); });
  el.classList.toggle("editing", editing.has(s.id));
  const now2 = el.querySelector(".lead .when");
  if (was && now2 && now2.textContent !== was) now2.classList.add("tick"); // the new minute rolls in
  return offline;
}

async function renderAll() {
  const main = $("#stops");
  renderTabs();
  $("#empty").hidden = stops.length > 0;
  $("#intro").hidden = stops.length > 0; // the pitch is for newcomers and search engines; once stops are saved, leave the space open
  if (!stops.length) $("#tips").hidden = true;
  [...main.children].forEach((c) => { if (!stops.some((s) => s.id === c.dataset.id)) c.remove(); });
  const results = await Promise.all(stops.map((s) => {
    let el = main.querySelector(`[data-id="${CSS.escape(s.id)}"]`);
    if (el && editing.has(s.id)) return false; // a 30 s refresh would close an open picker
    if (!el) {
      el = document.createElement("section"); el.className = "stop"; el.dataset.id = s.id;
      el.innerHTML = stopHead(s) + `<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>`;
      main.append(el);
    }
    el.hidden = !!group && s.group !== group;
    el.classList.toggle("walk", !!s.walk); // walk time set: the card says when to leave
    return renderStop(s, el);
  }));
  const off = results.some(Boolean);
  $("#offline").hidden = !off;
  $("#offline").textContent = !off ? "" : navigator.onLine ? "Live times are down right now. Showing saved scheduled times instead." : "No connection. Showing saved scheduled times instead of live times.";
  const at = [...main.children].filter((c) => !c.hidden && c.dataset.live).map((c) => +c.dataset.live); // ETS's own last update, not ours
  $("#updated").textContent = !stops.length || off || [...main.children].every((c) => c.hidden || c.dataset.ended != null) ? "" : at.length ? `Live times, updated ${clock(Math.min(...at))}` : offAir(stops);
  checkStale();
}

// Walk minutes from straight-line metres: streets add about a third, people walk about 80 m a minute,
// plus 2 min to spare (lights, getting out the door): better early than watching the bus pull away.
const walkMin = (m) => Math.round((m * 1.3) / 80) + 2;
// Straight-line metres, good enough to rank stops a few hundred metres away.
function metres(a, b) {
  const k = Math.cos((a.lat * Math.PI) / 180) * 111320;
  return Math.round(Math.hypot((a.lat - b.lat) * 110540, (a.lon - b.lon) * k));
}

let here = null; // last "near me" fix; ranks typed results closest first
// Cities: the server lists the ones it serves (/api/cities). A single city hides the picker, so a box without Calgary
// shows riders no change. Near me picks the city from where you are; the picker is the manual switch.
// Edmonton is built in; every other city comes from the server's feeds.json (/api/cities info: name, agency, box, centre,
// live, credit). live false: the agency publishes no live times, so every time is scheduled and the page says so.
const CITY = { yeg: { name: "Edmonton", agency: "ETS", box: [52.9, -114.2, 54.0, -112.8], centre: [53.5461, -113.4938], live: true } };
const cityOf = (id) => (/^[a-z]{3}:/.test(id || "") ? id.slice(0, 3) : "yeg"); // "cgy:6451", "yqf:123"; Edmonton's ids are bare
function offAir(stops) { // the line under the stops when no time on screen is live
  const cs = [...new Set(stops.map((s) => cityOf(s.id)))];
  if (cs.length === 1 && cs[0] !== "yeg") return CITY[cs[0]]?.live === false ? (CITY[cs[0]].rt ? "Scheduled times only for now." : `Scheduled times only: ${agency(cs[0])} doesn't publish live times.`) : `No live times from ${CITY[cs[0]]?.name || "this city"} right now: scheduled times.`;
  return "No live times from ETS right now: scheduled times.";
}
let cities = ["yeg"], city = "yeg";
try { city = localStorage.getItem("yeg.city") || "yeg"; } catch { /* storage blocked: Edmonton */ }
// The city with the most stops within 650 m, among the boxes holding the point. Boxes overlap (GO's covers the GTA,
// MiWay's holds Brampton), so the nearest busiest-stop centre sent North York to York Region, and the nearest single stop
// sent Union and Finch to GO (a GO stop beside the TTC's); counting won at all 19 GTA points tried (2026-11-17).
// One stops/near (n=60, its cap) per candidate, none when one box holds the point; no stop near falls back to the centre.
const off = (c, p) => (CITY[c].centre[0] - p.lat) ** 2 + ((CITY[c].centre[1] - p.lon) * Math.cos(p.lat * Math.PI / 180)) ** 2;
async function cityAt(p) {
  const cs = cities.filter((c) => p.lat >= CITY[c].box[0] && p.lon >= CITY[c].box[1] && p.lat <= CITY[c].box[2] && p.lon <= CITY[c].box[3]);
  if (cs.length < 2) return cs[0];
  const n = await Promise.all(cs.map((c) => api(`stops/near?lat=${p.lat}&lon=${p.lon}&n=60${cq(c)}`).then((l) => l.length, () => 0)));
  const most = Math.max(...n);
  return most ? cs[n.indexOf(most)] : cs.sort((a, b) => off(a, p) - off(b, p))[0];
}
const cq = (c) => (c === "yeg" ? "" : `&city=${c}`);
const agency = (c) => CITY[c]?.agency || "the transit agency"; // who feeds the map, for the notes under it
function drawCityPick() {
  const el = $("#city-pick");
  el.hidden = cities.length < 2;
  el.innerHTML = `<select id="city-sel" aria-label="City">${[...cities].sort((a, b) => CITY[a].name.localeCompare(CITY[b].name)).map((c) => `<option value="${c}"${c === city ? " selected" : ""}>${CITY[c].name}</option>`).join("")}</select>`;
  $("#q").placeholder = city === "yeg" ? "Address, place or stop #" : "Stop name or number";
  $("#live-map").hidden = CITY[city]?.live === false; // no bus positions to show
  // Each city's exact line from feeds.json (Calgary's: licence v2.1, read 2026-11-10), shown only where that city is served.
  const more = cities.filter((c) => c !== "yeg"), ags = [...new Set(cities.map(agency))]; // BC Transit runs about 35 towns: named once
  if (!more.length) return; // Edmonton only: the page already carries its line
  const lines = ["Contains information licensed under the Open Government Licence \u2013 City of Edmonton.", ...new Set(more.map((c) => CITY[c].credit))];
  for (const el of document.querySelectorAll(".sources")) { // the footer's and Settings': every licence line whole, one per row, behind the "Data sources" tap
    el.querySelector("ul").replaceChildren(...lines.map((t) => Object.assign(document.createElement("li"), { textContent: t })));
    el.querySelector("p").textContent = `Not an official app of ${ags.slice(0, -1).join(", ")} or ${ags.at(-1)}.`;
  }
}
function setCity(c, quiet = false) {
  if (c === city || !cities.includes(c)) return;
  city = c;
  loadWeather().then(() => renderAll()); // the sky chip and walk padding follow the city
  try { localStorage.setItem("yeg.city", c); } catch { /* storage blocked: kept for this visit only */ }
  drawCityPick();
  if (quiet) return;
  $("#results").innerHTML = "";
  if ($("#q").value.trim()) suggest($("#q").value.trim());
}
async function loadCities() {
  try { const d = await api("cities"); Object.assign(CITY, d.info || {}); cities = d.cities.filter((c) => CITY[c]); } catch (e) { console.warn("cities:", e.message); }
  if (stops.some((s) => cityOf(s.id) !== "yeg")) renderAll(); // cards drawn before this answer named the city wrong ("this city")
  if (!cities.includes(city)) { city = "yeg"; loadWeather().then(() => renderAll()); } // a saved city we no longer serve: its weather was asked for
  drawCityPick();
  const asked = new URLSearchParams(location.search).get("city"); // the button on a /city/ page
  if (cities.includes(asked)) {
    history.replaceState(history.state, "", location.pathname + location.hash);
    pickCity(asked);
    setAdd(true, false);
  }
  autoCity();
}
// A pick by hand sticks (yeg.cityset); without one, the city follows where the rider is, but only if location is already
// allowed: no prompt just for this. Off, denied or blocked: the last choice stays (Edmonton on a first visit).
$("#city-pick").onchange = (e) => {
  if (e.target.id === "city-sel") pickCity(e.target.value);
};
function pickCity(c) {
  try { localStorage.setItem("yeg.cityset", "1"); } catch { /* storage blocked: sticks for this visit only */ }
  setCity(c);
}
async function autoCity() {
  try {
    if (cities.length < 2 || localStorage.getItem("yeg.cityset") || !navigator.geolocation) return;
    if ((await navigator.permissions.query({ name: "geolocation" })).state !== "granted") return;
    navigator.geolocation.getCurrentPosition(async (p) => {
      // rounded to about 1 km: no "Near me" tap here, and privacy.html promises only a rounded area leaves the phone then
      // (18 of 19 GTA points still pick right; the miss sits on the Steeles city line)
      const r = (x) => Math.round(x * 100) / 100;
      const c = await cityAt({ lat: r(p.coords.latitude), lon: r(p.coords.longitude) });
      if (c && !localStorage.getItem("yeg.cityset")) setCity(c, true);
    }, () => {}, { timeout: 8000, maximumAge: 600000 });
  } catch (e) { console.warn("auto city:", e.message); }
}

function stopItems(list, from, numbered = false) {
  return list.map((s, i) => {
    const routes = s.routes ? ` &middot; ${s.routes.includes(",") ? "Routes" : "Route"} ${esc(s.routes.split(",").map(routeLabel).join(", "))}` : "";
    const walk = from && walkMin(metres(from, s));
    const sub = `Stop #${esc(s.code)}${routes}${walk ? ` &middot; about ${walk} min walk` : ""}${s.alert ? `<b class="flag">${esc(s.alert)}</b>` : ""}`;
    const saved = stops.some((x) => x.id === s.id);
    const add = { id: s.id, code: s.code, name: s.name, lat: s.lat, lon: s.lon, ...(walk && walk <= 60 ? { walk } : {}) };
    return `<li data-n="${i + 1}">${numbered ? `<span class="num">${i + 1}</span>` : ""}<span class="grow">${esc(s.name)}<span class="sub">${sub}</span></span>
     <button aria-live="off" ${saved ? "disabled" : ""} data-add='${esc(JSON.stringify(add))}'>${saved ? "Saved" : "Add"}</button></li>`;
  }).join("");
}
function showResults(list, from, title) {
  $("#results").innerHTML = (title ? `<li class="group">${esc(title)}</li>` : "") +
    (list.length ? stopItems(list, from) : "<li>No stops found. Check the number on the stop sign.</li>");
  paintMarks();
}
function showMixed(list, places, q = "") {
  const p = places.map((x) => `<li class="pick" data-place='${esc(JSON.stringify(x))}' role="button" tabindex="0">
     <span class="grow">${esc(x.name)}<span class="sub">${esc(x.sub)}</span></span><span class="go" aria-hidden="true">\u203A</span></li>`).join("");
  // A bare number could be a stop or a house: say what else to type instead of looking broken.
  const more = /^\d+[a-z]?$/i.test(q) ? `<li class="note-row">House number? Keep typing the street, like ${esc(q)} 103 St.</li>` : "";
  $("#results").innerHTML = (list.length ? `<li class="group">Stops</li>` + stopItems(list.slice(0, 8), here) : "") +
    (p ? `<li class="group">${more ? "Nearest addresses with this number" : "Places: tap one for stops around it"}</li>` + p : "") + more || "<li>Nothing found yet. Try a street, a place, or the stop number.</li>";
  paintMarks();
}

// Suggestions as you type: stop names and numbers from GTFS, places from OpenStreetMap.
let seq = 0, timer = 0;
async function suggest(q) {
  const n = ++seq;
  const at = here ? `&lat=${here.lat.toFixed(2)}&lon=${here.lon.toFixed(2)}` : ""; // about 1 km: enough to rank, not where you stand
  const stopsP = api(`stops/search?q=${encodeURIComponent(q)}${at}${cq(city)}`);
  // Places twice: our own list of shops, schools and landmarks answers at once; Photon (streets, areas) adds more after.
  const placesP = (path) => q.length < 3 || city !== "yeg" ? Promise.resolve([]) // places and addresses are Edmonton's only
    : api(`${path}?q=${encodeURIComponent(q)}${at}`).catch((e) => { console.warn(path + ":", e.message); return []; });
  const localP = placesP("places/local"), photonP = placesP("places");
  try {
    const [list, local] = await Promise.all([stopsP, localP]);
    if (n !== seq) return;
    showMixed(list, local, q);
    const seen = new Set(local.map((p) => p.name.toLowerCase()));
    const more = (await photonP).filter((p) => !seen.has(p.name.toLowerCase()));
    if (n === seq && more.length) showMixed(list, [...local, ...more].slice(0, 8), q);
  } catch (err) { if (n === seq) $("#results").innerHTML = `<li>Search needs a connection (${esc(err.message)}).</li>`; }
}
// Stops marked to be added together, by id. They stay while you search somewhere else, until they're added or the panel closes.
const marks = new Map();
let pins = []; // [stop, the pin's button] on the map under the search box
function toggleMark(s) {
  const on = !marks.delete(s.id);
  if (on) marks.set(s.id, s);
  paintMarks(`${on ? "" : "Unmarked "}#${s.code} ${s.name}`);
}
function paintMarks(note = "") {
  for (const b of $("#results").querySelectorAll("button[data-add]:not(:disabled)")) {
    const on = marks.has(JSON.parse(b.dataset.add).id);
    b.textContent = on ? "Marked" : marks.size ? "Mark" : "Add"; // with marks waiting, a one-tap Add would drop them
    b.closest("li").classList.toggle("marked", on);
  }
  for (const [s, b] of pins) b.setAttribute("aria-pressed", String(marks.has(s.id)));
  $("#marks").hidden = !marks.size && !note;
  $("#marks b").textContent = marks.size ? `${marks.size} marked` : "None marked";
  $("#marks .sub").textContent = note;
  $("#marks-add").hidden = !marks.size;
  $("#marks-add").textContent = `Add ${marks.size} stop${marks.size === 1 ? "" : "s"}`;
}
function addStops(list) {
  const fresh = list.filter((s) => !stops.some((x) => x.id === s.id));
  if (fresh.length === 1) { setupStop = fresh[0].id; wiz = 0; setEdit(setupStop); } // a stop added alone asks its questions (owner, 2026-11-05)
  stops.push(...fresh); save();
  setAdd(false);
  if (fresh.length > 1) { // several go straight to the board, on the All tab: they have no group yet
    const tab = group, picked = groupPicked, added = Date.now();
    group = null; groupPicked = added;
    showTips();
    showUndo(`Added ${fresh.length} stops`, () => {
      if (groupPicked === added) { group = tab; groupPicked = picked; } // no tab tapped since: back to the one before
      stops = stops.filter((s) => !fresh.some((x) => x.id === s.id)); save(); renderAll();
    });
  }
  renderAll();
  for (const s of fresh) refreshTimetable(s).catch((err) => console.warn("timetable:", err.message));
}
$("#marks-add").onclick = () => addStops([...marks.values()]);

// Stops around you or an address: a map with numbered pins over the same numbered list.
const PINS = 8;
let nearMap = null;
async function nearby(from, title, you = false) {
  let list;
  const c = (await cityAt(from)) || city;
  setCity(c, true);
  try { list = await api(`stops/near?lat=${from.lat}&lon=${from.lon}${cq(c)}`); }
  catch (err) { $("#results").innerHTML = `<li>Needs a connection (${esc(err.message)}).</li>`; return; }
  if (!list.length) return showResults([], from, title);
  list = list.slice(0, PINS);
  $("#results").innerHTML = `<li class="group">${esc(title)}</li><li class="near-map"><div id="near-map"></div><span class="sub">Tap every stop you want, then add them together.</span></li>` + stopItems(list, from, true);
  pins = [];
  paintMarks();
  try { await loadLeaflet(); } catch (e) { $(".near-map").textContent = `Map unavailable: ${e.message}`; return; }
  if (!$("#near-map")) return; // the list changed while the map library loaded
  if (nearMap) nearMap.remove();
  nearMap = L.map("near-map", { zoomControl: false, maxZoom: 19 });
  baseMap(nearMap);
  L.circleMarker([from.lat, from.lon], { radius: 8, color: "#fff", weight: 3, fillColor: you ? "#17694a" : "#d93025", fillOpacity: 1 })
    .bindTooltip(you ? "You" : esc(from.name || "Here")).addTo(nearMap);
  nearMap.fitBounds(L.latLngBounds([[from.lat, from.lon], ...list.map((s) => [s.lat, s.lon])]).pad(0.15), { maxZoom: 18 });
  // Pins sit close together and their 44 px targets overlap, so a tap goes to the pin whose middle is nearest.
  const rows = $("#results").querySelectorAll("li[data-n] button");
  const tapped = (e, s) => {
    if (e.originalEvent.detail) { // 0 is a key press on the pin itself
      const at = nearMap.mouseEventToLatLng(e.originalEvent), far = (x) => metres(x, { lat: at.lat, lon: at.lng });
      s = list.reduce((a, x) => (far(x) < far(a) ? x : a), s);
    }
    if (stops.some((x) => x.id === s.id)) paintMarks(`#${s.code} ${s.name} is already on your list`);
    else toggleMark(JSON.parse(rows[list.indexOf(s)].dataset.add));
  };
  pins = list.map((s, i) => {
    const saved = stops.some((x) => x.id === s.id);
    const pin = L.marker([s.lat, s.lon], { keyboard: false, icon: L.divIcon({ className: "", iconSize: [44, 44], // keyboard: the button inside takes focus
      html: `<button class="pin-tap${saved ? " saved" : ""}" type="button" aria-label="${esc(`${i + 1}. ${s.name}, stop ${s.code}${saved ? ", already on your list" : ""}`)}"><span class="stop-pin">${i + 1}</span></button>` }) })
      .on("click", (e) => tapped(e, s)).on("dblclick", L.DomEvent.stop).addTo(nearMap); // two quick taps on pins don't zoom
    return [s, pin.getElement().firstChild];
  }).filter(([s]) => !stops.some((x) => x.id === s.id));
  paintMarks();
}

function setAdd(open, focus = true) {
  $("#add").hidden = !open;
  $("#add-btn").setAttribute("aria-expanded", String(open));
  $("#add-btn").textContent = open ? "Close" : "+ Add stop";
  if (open) { if (focus) $("#q").focus(); } else { marks.clear(); paintMarks(); $("#results").innerHTML = ""; $("#q").value = ""; $("#q").placeholder = "Address, place or stop #"; $("#q").inputMode = "search"; }
}

$("#add-btn").onclick = () => setAdd($("#add").hidden);
// Settings is its own page: a history entry, so the phone's back button closes it.
function setPrefs(open) {
  if ($("#prefs").hidden === !open) return;
  $("#prefs").hidden = !open;
  $("#prefs-btn").setAttribute("aria-expanded", String(open));
  document.body.classList.toggle("in-prefs", open);
  if (open) { history.pushState({ prefs: 1 }, ""); scrollTo(0, 0); }
}
$("#prefs-btn").onclick = () => setPrefs(true);
$("#prefs-back").onclick = () => (history.state?.prefs ? history.back() : setPrefs(false));
addEventListener("popstate", () => { setPrefs(false); setEdit(null); });
// A stop's settings are a page of their own too, never a form inside its coloured card.
function setEdit(id) {
  const was = [...editing][0];
  if (was === id) return;
  editing.clear();
  if (id) editing.add(id);
  document.body.classList.toggle("in-edit", !!id);
  if (was) { if (was === setupStop) { setupStop = null; showTips(); } rerender(was); }
  if (id) { history.pushState({ edit: id }, ""); scrollTo(0, 0); rerender(id); }
}
$("#results").onkeydown = (e) => { if (e.key === "Enter" && e.target.matches(".pick")) e.target.click(); };

$("#q").oninput = () => {
  clearTimeout(timer);
  const q = $("#q").value.trim();
  if (q.length < 2) { seq++; $("#results").innerHTML = ""; return; }
  timer = setTimeout(() => suggest(q), 300);
};
$("#search-form").onsubmit = (e) => {
  e.preventDefault();
  clearTimeout(timer);
  const q = $("#q").value.trim();
  if (q) suggest(q);
  $("#q").blur(); // drop the keyboard so the results show
};

$("#near").onclick = () => {
  if (!navigator.geolocation) { $("#results").innerHTML = "<li>Type your address or the stop number.</li>"; return $("#q").focus(); }
  $("#results").innerHTML = "<li>Finding you...</li>";
  navigator.geolocation.getCurrentPosition(
    (p) => { here = { lat: p.coords.latitude, lon: p.coords.longitude }; nearby(here, "Closest to you", true); },
    (err) => { // no location: straight to typing a home address or stop number
      $("#results").innerHTML = `<li>Couldn't get your location (${esc(err.message)}). Type your address or the stop number instead.</li>`;
      $("#q").focus();
    },
    { timeout: 10000, maximumAge: 60000 });
};

document.addEventListener("click", (e) => {
  const add = e.target.closest("[data-add]");
  if (add) {
    const s = JSON.parse(add.dataset.add);
    if (marks.size && add.closest("#results")) toggleMark(s);
    else {
      if (add.closest("#map-sheet")) closeMap(); // added from the bus map: show it on the board
      addStops([s]);
    }
  }
  const gone = e.target.closest("[data-near-stop]");
  if (gone) { const s = stops.find((x) => x.id === gone.dataset.nearStop); setAdd(true, false); nearby(s, `Closest to ${s.name}`); }
  const place = e.target.closest("[data-place]");
  if (place) { const x = JSON.parse(place.dataset.place); nearby(x, `Closest to ${x.name}`); }
  const grp = e.target.closest("[data-expand]");
  if (grp) {
    const key = grp.dataset.expand, open = !expanded.has(key);
    open ? expanded.add(key) : expanded.delete(key);
    grp.setAttribute("aria-expanded", String(open));
    grp.nextElementSibling.hidden = !open;
  }
  const dep = e.target.closest(".dep[data-trip]");
  if (dep) openMap(dep);
  const alarm = e.target.closest("[data-alarm]");
  if (alarm) {
    if (alarm.closest("#map-sheet")) closeMap();
    YegApp.setLeave(JSON.stringify(leaves.get(alarm.dataset.alarm)));
  }
  const gear = e.target.closest("[data-settings]");
  if (gear) {
    const id = gear.dataset.settings;
    if (!editing.has(id)) setEdit(id);
    else if (history.state?.edit) history.back(); // popstate closes it, so the phone's back button and ours match
    else setEdit(null);
  }
  const chip = e.target.closest("[data-route]");
  if (chip) {
    const s = stops.find((x) => x.id === chip.closest(".settings").dataset.stop);
    const r = chip.dataset.route, all = s.allRoutes;
    const only = (s.only || all).includes(r) ? (s.only || all).filter((x) => x !== r) : [...s.only, r];
    s.only = only.length && only.length < all.length ? only : null; // none or all picked means show everything
    save(); rerender(s.id);
  }
  const mv = e.target.closest("[data-move]");
  if (mv) { // the top card is the big one: the owner's priority (2026-10-29)
    const s = stops.find((x) => x.id === mv.closest(".settings").dataset.stop);
    const shown = stops.filter((x) => !group || x.group === group), o = shown[shown.indexOf(s) + Number(mv.dataset.move)];
    if (!o) return;
    const i = stops.indexOf(s), j = stops.indexOf(o);
    [stops[i], stops[j]] = [o, s];
    save();
    const main = $("#stops");
    stops.forEach((x) => { const el = main.querySelector(`[data-id="${CSS.escape(x.id)}"]`); if (el) main.append(el); });
    rerender(s.id);
  }
  const rm = e.target.closest("[data-remove]");
  if (rm) {
    const i = stops.findIndex((x) => x.id === rm.dataset.remove), gone = stops[i];
    stops.splice(i, 1); save(); renderAll();
    showUndo(`Removed ${gone.name}`, () => { stops.splice(Math.min(i, stops.length), 0, gone); save(); renderAll();
      const main = $("#stops"), el = main.querySelector(`[data-id="${CSS.escape(gone.id)}"]`); // renderAll adds it last
      main.insertBefore(el, main.children[i]);
    });
  }
  const step = e.target.closest("[data-wiz],[data-walk],[data-wiz-group],[data-wiz-add]");
  if (step) {
    const s = stops.find((x) => x.id === setupStop), d = step.dataset;
    if (!s) return;
    if (d.walk === "0") { s.walk = 0; wiz++; }
    else if (d.walk) s.walk = Math.min(30, Math.max(0, (Number(s.walk) || 0) + Number(d.walk)));
    else if (d.wizGroup != null) {
      let g = d.wizGroup;
      if (g === "+") { g = (prompt("Name it, like Gym or Mom's") || "").trim().slice(0, 20); if (!g) return; }
      s.group = g || undefined; wiz++; showGroup();
    } else if (d.wiz) wiz = Math.max(0, wiz + Number(d.wiz));
    save();
    if (d.wizAdd != null) { // the search box is hidden until the stop's page closes
      if (history.state?.edit) { addEventListener("popstate", () => setAdd(true), { once: true }); history.back(); } else { setEdit(null); setAdd(true); }
      return;
    }
    rerender(s.id); scrollTo(0, 0);
  }
  const more = e.target.closest("[data-more]");
  if (more) { const id = more.dataset.more; allRoutes.has(id) ? allRoutes.delete(id) : allRoutes.add(id); rerender(id); }
});

document.addEventListener("change", (e) => {
  const k = e.target.dataset.set;
  if (!k) return;
  const s = stops.find((x) => x.id === e.target.closest(".settings").dataset.stop);
  if (k === "group") {
    let g = e.target.value;
    if (g === "+") g = (prompt("Name this group, like Gym or Mom's") || "").trim().slice(0, 20) || s.group || "";
    s.group = g || undefined;
    if (group) group = s.group || null; // follow the stop so it doesn't vanish mid-edit
    save(); rerender(s.id); showGroup();
    return;
  }
  if (k === "ride") {
    s.xfer = e.target.value ? { route: e.target.value } : undefined;
    save(); rerender(s.id);
    return;
  }
  if (k === "xferTo") {
    const c = conns.get(`${s.id}|${s.xfer.route}`)?.[e.target.value];
    s.xfer = c ? { route: s.xfer.route, to: c.route, headsign: c.headsign, off: c.off, at: c.at, at_name: c.at_name, walk_m: c.walk_m }
      : { route: s.xfer.route };
    save(); rerender(s.id);
    return;
  }
  if (k === "list") {
    s.list = e.target.value || undefined;
    save(); rerender(s.id);
    return;
  }
  s[k] = k === "walk" ? Math.min(60, Math.max(0, Math.round(Number(e.target.value) || 0))) : Number(e.target.value);
  save(); rerender(s.id);
});
function showUndo(text, back) {
  $("#undo span").textContent = text;
  $("#undo").hidden = false;
  clearTimeout(undoTimer); undoTimer = setTimeout(() => { $("#undo").hidden = true; }, 8000);
  $("#undo button").onclick = () => { $("#undo").hidden = true; back(); };
}
function rerender(id) {
  const s = stops.find((x) => x.id === id), el = $("#stops").querySelector(`[data-id="${CSS.escape(id)}"]`);
  if (s && el) renderStop(s, el);
}

// Groups (Home, School, Work, or your own): tabs over the stops; opens on the group with a stop nearest you.
const GROUPS = ["Home", "School", "Work"];
let group = null, groupPicked = 0; // null shows all; groupPicked is when a tab was last tapped
function groupNames() {
  const rank = (g) => (GROUPS.indexOf(g) + 1) || 99;
  return [...new Set(stops.map((s) => s.group).filter(Boolean))].sort((a, b) => rank(a) - rank(b));
}
function renderTabs() {
  const g = groupNames();
  if (group && !g.includes(group)) group = null;
  $("#groups").hidden = !g.length;
  redraw($("#groups"), [...g, ""].map((x) =>
    `<button class="chip" aria-pressed="${(x || null) === group}" data-group="${esc(x)}">${esc(x || "All")}</button>`).join(""));
}
function showGroup() {
  renderTabs();
  sync();
  for (const el of $("#stops").children) el.hidden = !!group && stops.find((s) => s.id === el.dataset.id)?.group !== group;
}
function nearestGroup() {
  if (!groupNames().length || !navigator.geolocation || Date.now() - groupPicked < 10 * 60000) return;
  navigator.geolocation.getCurrentPosition((p) => {
    const me = { lat: p.coords.latitude, lon: p.coords.longitude };
    const near = stops.filter((s) => s.group && s.lat).sort((a, b) => metres(me, a) - metres(me, b))[0];
    if (near && near.group !== group) { group = near.group; showGroup(); }
  }, (e) => console.warn("location:", e.message), { timeout: 8000, maximumAge: 5 * 60000 });
}
$("#groups").onclick = (e) => {
  const b = e.target.closest("[data-group]");
  if (b) { group = b.dataset.group || null; groupPicked = Date.now(); showGroup(); }
};

// Bus map: tap a live bus. Leaflet loads on first use; the position is checked every 5 s while open (ETS moves it every 30 s).
let mapState = null, mapRow = null; // mapRow: the row that opened it
function loadFile(src, integrity) {
  const css = src.endsWith(".css"), el = document.createElement(css ? "link" : "script");
  if (css) el.rel = "stylesheet";
  el.crossOrigin = "anonymous"; el[css ? "href" : "src"] = src; el.integrity = integrity;
  return new Promise((ok, fail) => { el.onload = ok; el.onerror = () => fail(new Error("map library did not load")); document.head.append(el); });
}
let mapLib = null;
function loadLeaflet() { // Leaflet draws the pins and lines; MapLibre draws OpenFreeMap's plain base map under them
  return mapLib ??= Promise.all([
    loadFile("https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css", "sha512-h9FcoyWjHcOcmEVkxOfTLnmZFWIH0iZhZT1H2TbOq55xssQGEJHEaIm+PgoUaZbRvQTNTluNOEfb1ZRy6D3BOw=="),
    loadFile("https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.css", "sha512-qN/uDg9bS3IAldWq4lswyC+9ZSoShtfyNDp+FaJhdtXJqdgubHA+s4nB8BajW0m90Y0+RBGbqu2anzbxiQYdHA=="),
    loadFile("https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js", "sha512-puJW3E/qXDqYp9IfhAI54BJEaWIfloJ7JWs7OeD5i6ruC9JZL1gERT1wjtwXFlh7CjE7ZJ+/vcRZRkIYIb6p4g=="),
    loadFile("https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js", "sha512-dXgoFR02YHJ9Fa29P3D/1umNaZ0EXS2N0w29Lm3b/1BK8UDLMdLWDFwuujIyJJdU27/PLuk3dmS1V9NO8ABX1A=="),
  ]).then(() => loadFile("https://cdn.jsdelivr.net/npm/@maplibre/maplibre-gl-leaflet@0.0.22/leaflet-maplibre-gl.min.js",
    "sha512-baUs1iJo1j5p13bQBdGKGW+C8z5q0+vAi/8B75SSFjaUgvZV5Tl7LAB9aNHgSX7gzbb9FAggLdbloV9KPYRUmw==")).catch((e) => { mapLib = null; throw e; });
}
// OpenFreeMap's grey Positron (free, no usage limits, unlike OpenStreetMap's own tile servers), with parks and water
// tinted like Google's so the city still reads at a glance.
const TINT = { park: ["fill-color", "#cdebd2"], landcover_wood: ["fill-color", "#d3edd6"], water: ["fill-color", "#aad8ee"], waterway: ["line-color", "#aad8ee"] };
function baseMap(map) {
  const gl = L.maplibreGL({ style: "https://tiles.openfreemap.org/styles/positron",
    attribution: '<a href="https://openfreemap.org">OpenFreeMap</a> &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' });
  gl.once("add", () => gl.getMaplibreMap().on("load", (e) => { // its MapLibre map exists only once Leaflet has a view
    for (const [id, [k, v]] of Object.entries(TINT)) if (e.target.getLayer(id)) e.target.setPaintProperty(id, k, v);
  }));
  gl.addTo(map);
  return gl;
}
async function openMap(dep) {
  mapRow = dep;
  const s = stops.find((x) => x.id === dep.dataset.stop);
  const g = dep.closest(".grp")?.querySelector(".grp-head") || dep; // rows inside a group carry no route or headsign
  const label = g.querySelector(".route"), head = g.querySelector(".head").firstChild.textContent;
  $("#map-title").innerHTML = `Route ${esc(label.textContent)} to ${esc(head)}<span class="sub">${esc(s ? s.name : "")}</span>`;
  $("#map-note").textContent = "Finding the bus...";
  $("#map-leave").hidden = !dep.dataset.leave;
  $("#map-leave").dataset.alarm = dep.dataset.leave || "";
  $("#map-sheet").showModal(); fitMapBox();
  if (!await sheetMap()) return;
  const m = mapState;
  m.trip = dep.dataset.trip; m.stop = s; m.city = cityOf(s?.id); m.style = label.getAttribute("style"); m.fitted = false;
  $("#map-snow").hidden = true; m.label = label.textContent; m.bus = null; m.at = null; m.others = L.layerGroup();
  m.layer.clearLayers(); m.others.addTo(m.layer);
  m.map.invalidateSize();
  if (s && s.lat) m.map.setView([s.lat, s.lon], 15);
  // The route line first, under everything; a missing shape only costs the line.
  m.pts = null; m.color = getComputedStyle(label).backgroundColor; if (m.color === "rgba(0, 0, 0, 0)") m.color = "#17694a"; /* Calgary publishes no route colours: the brand green */ m.line = L.layerGroup().addTo(m.layer);
  api(`trips/${encodeURIComponent(m.trip)}/shape?${cq(m.city).slice(1)}`).then((pts) => {
    if (m.trip !== dep.dataset.trip || !pts.length) return;
    m.pts = pts;
    drawLine();
  }).catch((e) => console.warn("route line:", e.message));
  // A pin the bus's size in a 52 px tap area: the old 16 px dot was hard to hit with a thumb.
  if (s && s.lat) L.marker([s.lat, s.lon], { icon: L.divIcon({ className: "you-pin", iconSize: [52, 52],
    html: `<span><svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M6 2h12v10h-5v10h-2V12H6z"/></svg></span>` }) })
    .bindTooltip("Your stop").addTo(m.layer);
  const trip = m.trip;
  await placeBus();
  if (!$("#map-sheet").open || m.trip !== trip) return; // closed, or another bus opened, while it loaded: no orphan timer
  clearInterval(m.timer);
  m.timer = setInterval(placeBus, 5000);
}
async function sheetMap() {
  try { await loadLeaflet(); } catch (e) { $("#map-note").textContent = `Map unavailable: ${e.message}`; return false; }
  if (!mapState) {
    const map = L.map("map-box", { zoomControl: false, maxZoom: 19 });
    const gl = baseMap(map);
    mapState = { map, gl, layer: L.layerGroup().addTo(map), timer: 0 };
    map.on("click", snowTap);
    map.on("moveend", () => { if (mapState.trip === "all") { drawFleet(); drawStops(); drawSnow(); } });
  }
  clearInterval(mapState.timer);
  return true;
}
// Every bus in the city, live. The server keeps one copy of ETS's positions for everyone, so watching costs ETS nothing.
async function openLiveMap() {
  $("#map-title").innerHTML = `Every bus, live<span class="sub">Tap a bus to see where it's going</span>`;
  $("#map-note").textContent = "Finding buses...";
  $("#map-leave").hidden = true;
  $("#map-sheet").showModal(); fitMapBox();
  if (!await sheetMap()) return;
  const m = mapState, home = stops.find((s) => s.lat && cityOf(s.id) === city);
  m.city = city; m.trip = "all"; m.buses = []; m.busOpen = false; m.layer.clearLayers(); m.fleet = L.layerGroup().addTo(m.layer);
  m.snowNo = 0; m.snowSeq = 0;
  m.stopPins = L.layerGroup().addTo(m.layer); m.stopsAt = null;
  $("#map-snow").hidden = true;
  m.map.invalidateSize();
  m.map.setView(home ? [home.lat, home.lon] : CITY[city].centre, 14); // your first stop in this city, or downtown
  if (city === "yeg") drawSnow(); // the snow map is Edmonton's plow data
  await placeFleet();
  if (!$("#map-sheet").open || m.trip !== "all") return; // closed, or a bus opened, while it loaded: no orphan timer
  clearInterval(m.timer);
  m.timer = setInterval(placeFleet, 5000);
}
async function placeFleet() {
  if (document.hidden) return; // a map left open in a background tab doesn't keep asking
  try {
    const d = await api(`vehicles?${cq(mapState.city).slice(1)}`);
    if (mapState.trip !== "all") return;
    mapState.buses = d.buses; mapState.vpAt = d.age > 90 ? d.now - d.age : 0;
    drawFleet();
  } catch (e) {
    if (mapState.trip !== "all") return;
    $("#map-title").firstChild.textContent = "Every bus, not live";
    $("#map-note").textContent = `Can't get bus positions (${e.message}).`;
  }
}
// Street plowing on the live map, only in a declared snow event (the City updates its table then; outside one the server
// says {event:false} and we stop asking for 5 min). The roads are a MapLibre line layer inserted UNDER the base map's labels,
// so street names stay readable and the buses (Leaflet markers) sit on top. The window is rounded out to 0.01 deg so nearby
// views are one URL; far out the server sends only the main roads. Colour is ours; the popup shows the City's own words.
const SNOW_COLOR = { done: "#2e9e5b", doing: "#e0a100", todo: "#d6453d", other: "#8a8f96" };
const SNOW_WORD = { done: "Done", doing: "Underway", todo: "Not started", other: "Other" };
function snowLayer(m, data) {
  const mb = m.gl?.getMaplibreMap?.();
  let style = null;
  try { style = mb?.getStyle(); } catch { /* not loaded yet */ } // the style, not the tiles: tiles still loading must not hold the roads back
  if (!style?.layers) { mb?.once("styledata", () => drawSnow()); return false; }
  if (mb.getSource("snow")) mb.getSource("snow").setData(data);
  else {
    mb.addSource("snow", { type: "geojson", data });
    const label = mb.getStyle().layers.find((l) => l.type === "symbol")?.id; // under the first label
    mb.addLayer({ id: "snow", type: "line", source: "snow", layout: { "line-cap": "round", "line-join": "round" }, paint: {
      "line-color": ["match", ["get", "c"], "done", SNOW_COLOR.done, "doing", SNOW_COLOR.doing, "todo", SNOW_COLOR.todo, SNOW_COLOR.other],
      "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0.8, 13, 1.6, 15, 3, 17, 5], "line-opacity": 0.72 } }, label);
  }
  return true;
}
async function drawSnow() {
  const m = mapState, z = m.map.getZoom(), seq = ++m.snowSeq, none = { type: "FeatureCollection", features: [] };
  const off = () => { snowLayer(m, none); $("#map-snow").hidden = true; };
  if (z < 10 || Date.now() < m.snowNo) return off();
  const b = m.map.getBounds().pad(0.1), lo = (v) => Math.floor(v * 100) / 100, hi = (v) => Math.ceil(v * 100) / 100;
  let d;
  try { d = await api(`snow/map?s=${lo(b.getSouth())}&w=${lo(b.getWest())}&n=${hi(b.getNorth())}&e=${hi(b.getEast())}&z=${Math.floor(z)}`); }
  catch (e) { console.warn("snow map:", e.message); return; } // the buses matter more: say nothing
  if (seq !== m.snowSeq || m.trip !== "all") return;
  if (!d.event) { m.snowNo = Date.now() + 300000; return off(); }
  const feats = d.segs.map(([c, r, s, lines]) => ({ type: "Feature", properties: { c, r, s },
    geometry: { type: "MultiLineString", coordinates: lines.map((l) => l.map(([la, lo2]) => [lo2, la])) } }));
  if (!snowLayer(m, { type: "FeatureCollection", features: feats })) return;
  const at = d.as_of ? ` ${clock(d.as_of)}` : "";
  $("#map-snow").innerHTML = `<b>Plowing${at}</b>` + ["done", "doing", "todo"].map((k) => `<span><i style="background:${SNOW_COLOR[k]}"></i>${SNOW_WORD[k]}</span>`).join("");
  $("#map-snow").title = "Street plowing, City of Edmonton open data";
  $("#map-snow").hidden = false;
}
function snowTap(e) { // a tap near a drawn road: the City's own words for it
  const m = mapState, mb = m.gl?.getMaplibreMap?.();
  if (m.trip !== "all" || !mb?.getLayer("snow") || m.busOpen) return;
  const { x, y } = e.containerPoint, hit = mb.queryRenderedFeatures([[x - 8, y - 8], [x + 8, y + 8]], { layers: ["snow"] })[0];
  if (hit) L.popup({ closeButton: false }).setLatLng(e.latlng).setContent(`<b>${esc(hit.properties.r)}</b><br>${esc(hit.properties.s)} <small>(City of Edmonton)</small>`).openOn(m.map);
}
// A bus seen from above, nose to its heading, the route number upright on it (owner, 2026-10-29). ETS sends bearing 0
// for "unknown" (about 1 bus in 9): no windshield then, so it claims no direction.
// A feed that sends 0 for every bus (Calgary's) has no heading at all: a plain dot, not a bus facing up.
const busBody = (b, style = "", dot = false) => `<i class="bus-body${b ? "" : " still"}${dot ? " dot" : ""}" style="--b:${Number(b) || 0}deg;${esc(style)}"></i>`;
function drawFleet() { // only the buses in view: a city of pins at once makes a phone crawl
  const m = mapState, view = m.map.getBounds().pad(0.2), far = m.map.getZoom() < 13;
  const seen = m.buses.filter(([lat, lon]) => view.contains([lat, lon])), flat = m.buses.every((b) => !b[2]);
  if (m.busOpen) return; // redrawing would close the bus card being read; the next move or poll after it closes redraws
  m.fleet.clearLayers();
  for (const [lat, lon, bearing, route, head, trip] of seen) L.marker([lat, lon], { icon: L.divIcon({ className: "", iconSize: far ? [18, 18] : [36, 36],
    html: `<span class="bus-pin fleet${far ? " far" : ""}">${busBody(bearing, "", flat)}${far ? "" : `<b>${esc(routeLabel(route))}</b>`}</span>` }) })
    .bindPopup("", { closeButton: false, minWidth: 210 }).addTo(m.fleet) // a function body here would re-run, and re-ask, on every update()
    .on("popupopen", (e) => { m.busOpen = true; e.popup.setContent(busCard(e.target, trip, route, head)); })
    .on("popupclose", () => { m.busOpen = false; });
  $("#map-title").firstChild.textContent = m.vpAt ? "Every bus, not live" : "Every bus, live";
  $("#map-note").textContent = m.vpAt // ETS's position feed stalled: these are where buses were, not are
    ? `Bus positions from ${clock(m.vpAt)}: ${agency(m.city)} isn't sending new ones.` : `${m.buses.length} buses running, ${seen.length} here. ${agency(m.city)} updates every 30 s.`;
}
// Stops under the buses once zoomed in close enough to tell them apart. Asked for again only after the map moves
// 300 m: every ask is a Pages Function call (100k a day free). Dots, not pins, so the buses stay on top.
// ponytail: at 15 a tall phone sees past stops/near's 650 m box; widen that box on the server if the edges look bare.
const STOP_ZOOM = 15, stopDots = () => L.canvas({ tolerance: 12 }); // 12 px of slack: a thumb on a 7 px dot
async function drawStops() {
  const m = mapState, c = m.map.getCenter();
  if (m.map.getZoom() < STOP_ZOOM) { m.stopPins.clearLayers(); m.stopsAt = null; return; }
  if (m.stopsAt && metres(m.stopsAt, { lat: c.lat, lon: c.lng }) < 300) return;
  const at = m.stopsAt = { lat: +c.lat.toFixed(4), lon: +c.lng.toFixed(4) };
  let list;
  try { list = await api(`stops/near?lat=${at.lat}&lon=${at.lon}&n=60${cq(m.city)}`); }
  catch (e) { m.stopsAt = null; console.warn("map stops:", e.message); return; }
  if (m.stopsAt !== at || m.trip !== "all") return; // moved again, or another map opened, while this was asked
  m.renderer = m.renderer || stopDots();
  m.stopPins.clearLayers();
  for (const s of list) L.circleMarker([s.lat, s.lon], { renderer: m.renderer, radius: 7, weight: 2, color: "#fff", fillColor: "#17694a", fillOpacity: 1 })
    .bindPopup(() => stopCard(s), { closeButton: false, minWidth: 210 }).addTo(m.stopPins);
}
// A tapped bus: how full, how late, where next, its fleet number, and the rest of what ETS sends under Nerd stats.
function busCard(pin, trip, route, head) {
  const el = document.createElement("div");
  el.className = "pin-card";
  el.innerHTML = `<b>Route ${esc(routeLabel(route))} to ${esc(headLabel(head, route))}</b><span class="sub">Loading...</span>`;
  api(`vehicles/${encodeURIComponent(trip)}?${cq(mapState.city).slice(1)}`).then((b) => {
    const late = b.delay == null ? "" : Math.abs(b.delay) < 60 ? "On time"
      : `${Math.round(Math.abs(b.delay) / 60)} min ${b.delay > 0 ? "late" : "early"}`;
    const lines = [late, b.full, b.next && `Next: ${esc(b.next.name)}${b.next.code ? ` (#${esc(b.next.code)})` : ""}`,
      b.bus && `Bus ${esc(b.bus)}`].filter(Boolean);
    const nerd = Object.entries(b.nerd || {}).map(([k, x]) => `<tr><th>${esc(k)}</th><td>${esc(String(x))}</td></tr>`).join("");
    el.querySelector(".sub").outerHTML = lines.map((x) => `<span>${x}</span>`).join("")
      + (nerd ? `<details><summary>Nerd stats</summary><table>${nerd}</table></details>` : "");
  }).catch((e) => { el.querySelector(".sub").textContent = `No more on this bus right now (${e.message}).`; })
    .finally(() => pin.getPopup()?.update());
  el.addEventListener("toggle", () => pin.getPopup()?.update(), true); // the open dropdown grows the popup
  return el;
}
// A tapped stop: its name, its next buses, and Add.
function stopCard(s) {
  const el = document.createElement("div"), saved = stops.some((x) => x.id === s.id);
  const routes = s.routes ? ` &middot; ${s.routes.includes(",") ? "Routes" : "Route"} ${esc(s.routes.split(",").map(routeLabel).join(", "))}` : "";
  const add = { id: s.id, code: s.code, name: s.name, lat: s.lat, lon: s.lon };
  el.className = "pin-card";
  el.innerHTML = `<b>${esc(s.name)}</b><span class="sub">Stop #${esc(s.code)}${routes}</span><span class="next sub">Next buses...</span>
    <button ${saved ? "disabled" : ""} data-add='${esc(JSON.stringify(add))}'>${saved ? "Saved" : "Add this stop"}</button>`;
  api(`stops/${encodeURIComponent(s.id)}/departures?n=3`).then((d) => {
    const next = d.departures.map((x) => `${esc(routeLabel(x.route))} ${esc(headLabel(x.headsign, x.route))}: ${mins(x.time, d.now).replace(/<[^>]+>/g, "")}`);
    el.querySelector(".next").innerHTML = next.length ? next.join("<br>") : d.ended ? "Timetable ended: no times." : "No buses in the next 3 hours.";
  }).catch((e) => { el.querySelector(".next").textContent = `Can't get times (${e.message}).`; });
  return el;
}
// Slide the bus to its new spot over 2 s instead of jumping, like the big apps do.
function glide(marker, to) {
  const from = marker.getLatLng(), t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / 2000);
    marker.setLatLng([from.lat + (to[0] - from.lat) * k, from.lng + (to[1] - from.lng) * k]);
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
// The route line: dots where the bus has been, solid where it still goes. Split at the shape point nearest the bus.
// ponytail: nearest point can pick the wrong pass on a route that doubles back on itself; the stop sequence would fix it.
function drawLine() {
  const m = mapState;
  if (!m.pts) return;
  let cut = 0;
  if (m.at && !m.at.before) {
    let best = Infinity;
    m.pts.forEach(([la, lo], i) => { const d = (la - m.at.lat) ** 2 + (lo - m.at.lon) ** 2; if (d < best) { best = d; cut = i; } });
  }
  m.line.clearLayers();
  const style = { color: m.color, weight: 5, opacity: 0.75 };
  if (cut > 0) L.polyline(m.pts.slice(0, cut + 1), { ...style, color: "#9aa0a6", opacity: 0.9, dashArray: "1 10", lineCap: "round" }).addTo(m.line);
  L.polyline(m.pts.slice(cut), style).addTo(m.line);
  m.line.eachLayer((l) => l.bringToBack());
}
async function placeBus() {
  const m = mapState, s = m.stop, trip = m.trip;
  if (document.hidden) return;
  try {
    const v = await api(`trips/${encodeURIComponent(trip)}?${s ? `stop=${encodeURIComponent(s.id)}` : ""}${cq(m.city)}`);
    if (m.trip !== trip) return; // another bus was opened meanwhile
    m.at = v;
    drawLine();
    if (m.bus) { glide(m.bus, [v.lat, v.lon]); const b = m.bus.getElement()?.querySelector(".bus-body"); if (b) b.outerHTML = busBody(v.bearing, m.style, !v.bearing && m.city === "cgy"); }
    else m.bus = L.marker([v.lat, v.lon], { zIndexOffset: 1000, icon: L.divIcon({ className: "", iconSize: [46, 46],
      html: `<span class="bus-pin" style="${esc(m.style)}">${busBody(v.bearing, m.style, !v.bearing && m.city === "cgy")}<b style="${esc(m.style)}">${esc(m.label)}</b></span>` }) }).addTo(m.layer);
    m.others.clearLayers();
    for (const o of v.others) L.marker(o, { interactive: false, icon: L.divIcon({ className: "", iconSize: [30, 30],
      html: `<span class="bus-pin other" style="${esc(m.style)}">${esc(m.label)}</span>` }) }).addTo(m.others);
    if (!m.fitted) { // open zoomed in on the bus; one still on another run is off your route, so show it with your stop
      if ((v.before || v.waiting) && s && s.lat) m.map.fitBounds([[v.lat, v.lon], [s.lat, s.lon]], { padding: [50, 50], maxZoom: 16 });
      else m.map.setView([v.lat, v.lon], 16);
      m.fitted = true;
    }
    const km = s && s.lat ? ` It's ${(metres(v, s) / 1000).toFixed(1)} km from your stop.` : "";
    const away = v.before ? `Finishing its run before yours, then it comes to you.${km} ` : v.waiting ? "Hasn't started its trip yet. " : v.stops_away === undefined ? "" : v.stops_away === null ? "Already past your stop. "
      : v.stops_away === 0 ? "Your stop is next. " : `${v.stops_away} stop${v.stops_away > 1 ? "s" : ""} away. `;
    $("#map-note").textContent = `${away}Position ${v.age < 90 ? `${v.age} s` : `${Math.round(v.age / 60)} min`} old, ${agency(m.city)} updates every 30 s.`;
  } catch (e) {
    if (m.trip !== trip) return;
    $("#map-note").textContent = e.message.startsWith("404") ? "This bus hasn't sent its position yet. It may not have started its trip." : `Can't get the bus position (${e.message}).`;
  }
}
// The map sheet's height: drag its handle, or tap it for full height and back (owner, 2026-11-05: "a small pop up
// that cannot be adjusted"). On wide screens its corner drags width and height together (owner, 2026-11-08: "it
// should be to horizontal / whatever free transform the user wants"). Kept for next time, per device.
let fitMapBox;
(() => {
  const grab = $("#map-grab"), box = $("#map-box"), sheet = $("#map-sheet"), corner = $("#map-corner");
  const wide = () => matchMedia("(min-width: 1000px)").matches; // the centred sheet; phones keep the full-width one
  const setW = (w, keep = true) => {
    w = Math.max(360, Math.min(innerWidth - 32, Math.round(w)));
    sheet.style.width = w + "px";
    mapState?.map?.invalidateSize();
    if (keep) try { localStorage.setItem("yeg.mapW", String(w)); } catch (e) { console.warn("map width:", e.message); }
  };
  const most = () => Math.round(innerHeight * 0.9) - (sheet.offsetHeight - box.offsetHeight); // the sheet tops out at 90dvh
  const set = (h, keep = true) => {
    h = Math.max(160, Math.min(most(), Math.round(h)));
    box.style.height = h + "px";
    mapState?.map?.invalidateSize();
    if (keep) try { localStorage.setItem("yeg.mapH", String(h)); } catch (e) { console.warn("map height:", e.message); }
  };
  let from = null;
  grab.addEventListener("pointerdown", (e) => { from = { y: e.clientY, h: box.offsetHeight, moved: false }; grab.setPointerCapture(e.pointerId); });
  grab.addEventListener("pointermove", (e) => {
    if (!from) return;
    if (Math.abs(e.clientY - from.y) > 4) from.moved = true;
    if (from.moved) set(from.h + from.y - e.clientY, false); // the handle is on top: up is taller
  });
  grab.addEventListener("pointerup", () => {
    if (!from) return;
    const { moved, h } = from; from = null;
    set(moved ? box.offsetHeight : h < most() - 8 ? most() : 0.6 * innerHeight); // a tap: full height, or back
  });
  grab.addEventListener("keydown", (e) => {
    const d = { ArrowUp: 40, ArrowDown: -40 }[e.key];
    if (d) { e.preventDefault(); set(box.offsetHeight + d); }
  });
  // The corner: the sheet is centred, so it grows both ways and the corner stays under the pointer (2x the move).
  let at = null;
  corner.addEventListener("pointerdown", (e) => {
    at = { x: e.clientX, y: e.clientY, w: sheet.offsetWidth, h: box.offsetHeight };
    corner.setPointerCapture(e.pointerId);
  });
  corner.addEventListener("pointermove", (e) => {
    if (!at) return;
    setW(at.w + 2 * (e.clientX - at.x), false);
    set(at.h + 2 * (e.clientY - at.y), false);
  });
  corner.addEventListener("pointerup", () => {
    if (!at) return;
    at = null;
    setW(sheet.offsetWidth);
    set(box.offsetHeight);
  });
  corner.addEventListener("keydown", (e) => {
    const d = { ArrowLeft: [-40, 0], ArrowRight: [40, 0], ArrowUp: [0, -40], ArrowDown: [0, 40] }[e.key];
    if (!d) return;
    e.preventDefault();
    if (d[0]) setW(sheet.offsetWidth + d[0]);
    if (d[1]) set(box.offsetHeight + d[1]);
  });
  fitMapBox = () => { // on open: the size you left it at, fitted to this screen
    let h = 0, w = 0;
    try {
      h = Number(localStorage.getItem("yeg.mapH"));
      w = Number(localStorage.getItem("yeg.mapW"));
    } catch (e) { console.warn("map size:", e.message); }
    if (w && wide()) setW(w, false);
    else sheet.style.width = ""; // a phone, or a window made narrow since: the sheet's own width
    if (h) set(h, false);
  };
})();
function closeMap() { if (mapState) clearInterval(mapState.timer); $("#map-sheet").close(); }
$("#map-close").onclick = closeMap;
$("#live-map").onclick = openLiveMap;
$("#map-sheet").addEventListener("close", () => {
  if (mapState) clearInterval(mapState.timer);
  if (mapRow && !mapRow.isConnected) { // the card was redrawn under the map, so the browser has no row to give focus back to
    const card = $("#stops").querySelector(`[data-id="${CSS.escape(mapRow.dataset.stop)}"]`);
    (card?.querySelector(`.dep[data-trip="${CSS.escape(mapRow.dataset.trip)}"]`) || card?.querySelector("[data-settings]"))?.focus({ preventScroll: true });
  }
  mapRow = null;
});
$("#map-sheet").addEventListener("click", (e) => { if (e.target.id === "map-sheet") closeMap(); }); // tap the backdrop

// Onboarding: the empty screen offers the two ways in; tips show once, after the first stop's settings.
$("#ob-near").onclick = () => { setAdd(true, false); $("#near").click(); };
for (const [b, hint, mode] of [["#ob-addr", "Type an address or place", "search"], ["#ob-code", "Stop number, on the sign", "numeric"]])
  $(b).onclick = () => { $("#q").placeholder = hint; $("#q").inputMode = mode; setAdd(true); };
// In the Android app the page is already installed: point at the widget instead of the browser's install menu.
if (window.YegApp) $("#tip-handy").innerHTML = "<b>Widget:</b> hold your home screen &rarr; <b>Widgets</b> &rarr; <b>Canada Bus</b>.";
if (!storageOk()) $("#nosave").hidden = false;
// iPhone: a home-screen app starts with empty storage, so stops saved in Safari aren't there.
if (navigator.standalone && !stops.length) $("#ios-own").hidden = false;
let installEvt = null;
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installEvt = e; $("#install").hidden = false; });
// The Android app's floating add button slides away while you scroll down and comes back on the way up.
let lastY = 0;
addEventListener("scroll", () => { document.body.classList.toggle("down", scrollY > lastY && scrollY > 80); lastY = scrollY; }, { passive: true });
function showTips() {
  try { if (localStorage.getItem("yeg.tips")) return; } catch { /* storage blocked: show them */ }
  $("#tips").hidden = false;
}
$("#tips-ok").onclick = () => {
  $("#tips").hidden = true;
  try { localStorage.setItem("yeg.tips", "1"); } catch (e) { console.warn("tips:", e.message); }
};
$("#install").onclick = async () => {
  if (!installEvt) return;
  installEvt.prompt();
  await installEvt.userChoice.catch(() => {});
  installEvt = null; $("#tips-ok").click();
};

// Theme: "" follows the phone, otherwise forced light or dark (applied before paint by index.html).
$("#theme").value = document.documentElement.dataset.theme || "";
$("#theme").onchange = (e) => {
  const t = e.target.value;
  if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
  try { t ? localStorage.setItem("yeg.theme", t) : localStorage.removeItem("yeg.theme"); } catch (err) { console.warn("theme:", err.message); }
  sync(); // the widget follows
};
// Look: "" follows the phone (glass on iPhone, Material elsewhere; setLook is in index.html so it applies before paint).
try { $("#look").value = localStorage.getItem("yeg.look") || ""; } catch { /* storage blocked: Match phone */ }
$("#look").onchange = (e) => {
  setLook(e.target.value);
  try { e.target.value ? localStorage.setItem("yeg.look", e.target.value) : localStorage.removeItem("yeg.look"); } catch (err) { console.warn("look:", err.message); }
  sync(); // the widget follows
};
// A computer has no "phone" and isn't turned sideways: say "system", and the wall board is just on or off.
if (!window.YegApp && matchMedia("(hover: hover) and (pointer: fine)").matches && !navigator.maxTouchPoints) {
  for (const o of document.querySelectorAll('#look option[value=""], #theme option[value=""]')) o.textContent = "Match system";
  $('#board-mode option[value="auto"]').hidden = true;
}

// Widget: the app's card, or clear with a ring (sample 9 D). Only apps from 1.20 have the bridge for it.
if (window.YegApp?.widget) $("#widget-row").hidden = false;
try { $("#widget").value = localStorage.getItem("yeg.widget") || "card"; } catch { /* storage blocked: card */ }
$("#widget").onchange = (e) => {
  try { localStorage.setItem("yeg.widget", e.target.value); } catch (err) { console.warn("widget:", err.message); }
  sync();
};

// Wall board: big type, clock, screen kept awake. On with #board, or when a touch device is turned
// sideways (laptops are landscape too, so pointer:coarse keeps them in the normal view).
const sideways = matchMedia("(orientation: landscape) and (pointer: coarse)");
// Side by side on a wide screen, every stop gets the big lead look, not just the first (style.css, "The lead bus").
const wide = matchMedia("(min-width: 1000px)");
const setWide = () => document.body.classList.toggle("wide", wide.matches);
wide.addEventListener("change", setWide); setWide();
let wakeLock = null;
// Wall board setting: "auto" (sideways), "on", "off". Exit turns it off until the phone is upright again.
let boardMode = "auto", boardExited = false;
try { boardMode = localStorage.getItem("yeg.board") || "auto"; } catch { /* storage blocked: default */ }
const isBoard = () => !boardExited && (location.hash === "#board" || boardMode === "on" || (boardMode === "auto" && sideways.matches));
async function wake() {
  if (!isBoard() || !navigator.wakeLock || document.hidden) return;
  try { wakeLock = await navigator.wakeLock.request("screen"); } catch (e) { console.warn("wake lock:", e.message); }
}
// Night: the board goes dark and faint from the hour picked until 6 am. A page can't set the backlight.
let nightFrom = "22";
try { nightFrom = localStorage.getItem("yeg.night") || "22"; } catch { /* storage blocked: default */ }
$("#board-night").value = nightFrom;
$("#board-night").onchange = (e) => {
  nightFrom = e.target.value;
  try { localStorage.setItem("yeg.night", nightFrom); } catch (err) { console.warn("night:", err.message); }
  tick();
};
function tick() {
  const now = new Date(), h = now.getHours();
  $("#clock").textContent = now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  document.body.classList.toggle("night", nightFrom !== "off" && (h >= +nightFrom || h < 6));
  showLeave();
  checkStale();
}
// A tab left open can fall behind (a sleeping laptop, a frozen tab, a stop's settings left open, a new release):
// say so where it shows, the wall board included, instead of passing old times off as live.
let newVersion = false, undoTimer;
function checkStale() {
  const at = [...$("#stops").children].filter((c) => !c.hidden && c.dataset.live).map((c) => +c.dataset.live);
  const old = at.length && $("#offline").hidden && Date.now() / 1000 - Math.min(...at) > 90;
  $("#stale").hidden = !old && !newVersion;
  $("#stale span").textContent = old ? `Times may be out of date (last live ${clock(Math.min(...at))}).` : newVersion ? "New version ready" : "";
}
async function checkVersion() {
  try {
    // This page's own release, from the static site: the API's sha differs between the Pi and home-a, so a
    // failover read as "New version ready" (and a server release changes nothing a reload would fetch).
    const r = await fetch("sw.js", { cache: "no-store" });
    if (!r.ok) throw new Error(`sw.js ${r.status}`);
    const live = (await r.text()).match(/yeg-v(\d+)/)?.[1], mine = new URL($('script[src^="app.js"]').src).searchParams.get("v");
    if (!live || !mine || live === mine) return;
    if (isBoard()) return location.reload(); // nobody is there to tap Refresh on a wall board
    newVersion = true; checkStale();
  } catch (e) { console.warn("version:", e.message); }
}
$("#stale-reload").onclick = () => location.reload();
// The board scales each card's contents to fill its box: no row cut in half on a small screen, no empty half of a TV.
function fitBoard() {
  const on = document.body.classList.contains("board");
  for (const card of document.querySelectorAll("#stops > .stop")) {
    const kids = [...card.children];
    kids.forEach((k) => { k.style.zoom = ""; });
    if (!on || card.hidden) continue;
    const cs = getComputedStyle(card), avail = card.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
    let z = 1;
    for (let i = 0; i < 3; i++) { // zoom changes line wrapping, so let it settle
      const shown = kids.filter((k) => k.getClientRects().length);
      if (!shown.length) break;
      const used = shown.at(-1).getBoundingClientRect().bottom - shown[0].getBoundingClientRect().top;
      // ponytail: below half size text is unreadable, so 4+ stops on a sideways phone still lose their last row; a 2nd page would fix it.
      z = Math.min(3, Math.max(0.5, z * avail / used));
      kids.forEach((k) => { k.style.zoom = z; });
    }
  }
}
let fitQueued = false;
const queueFit = () => { if (!fitQueued) { fitQueued = true; requestAnimationFrame(() => { fitQueued = false; fitBoard(); }); } };
new MutationObserver(queueFit).observe($("#stops"), { childList: true, subtree: true });
addEventListener("resize", queueFit);
function applyBoard() {
  const on = isBoard();
  document.body.classList.toggle("board", on);
  if (on) { setAdd(false); setPrefs(false); setEdit(null); wake(); } else if (wakeLock) { wakeLock.release().catch(() => {}); wakeLock = null; }
  queueFit();
  if (!on && document.fullscreenElement) document.exitFullscreen().catch((e) => console.warn("fullscreen:", e.message));
}
// Browsers only go full screen on a tap, so the board's first tap hides the browser's bars.
document.addEventListener("pointerdown", (e) => {
  if (isBoard() && !document.fullscreenElement && !e.target.closest("#board-exit"))
    document.documentElement.requestFullscreen?.().catch((err) => console.warn("fullscreen:", err.message));
});
tick(); setInterval(tick, 10000);
sideways.addEventListener("change", () => { if (!sideways.matches) boardExited = false; applyBoard(); });
$("#board-exit").onclick = () => {
  boardExited = true;
  if (boardMode === "on") { // "Always" would bring it straight back on reload
    boardMode = "auto"; $("#board-mode").value = "auto";
    try { localStorage.setItem("yeg.board", "auto"); } catch (err) { console.warn("board:", err.message); }
  }
  if (location.hash === "#board") history.replaceState(null, "", location.pathname + location.search);
  applyBoard();
};
$("#board-mode").value = boardMode === "auto" && $('#board-mode option[value="auto"]').hidden ? "off" : boardMode; // a computer: "sideways" is off
$("#board-mode").onchange = (e) => {
  boardMode = e.target.value; boardExited = false;
  try { localStorage.setItem("yeg.board", boardMode); } catch (err) { console.warn("board:", err.message); }
  applyBoard();
};
window.addEventListener("hashchange", applyBoard);
applyBoard();

renderAll();
loadWeather().then(() => wx.extra && renderAll());
loadCities();
nearestGroup();
setInterval(() => { if (!document.hidden) renderAll(); }, 30000);
setInterval(loadWeather, 15 * 60000);
checkVersion(); setInterval(checkVersion, 10 * 60000);
window.addEventListener("pageshow", (e) => e.persisted && renderAll()); // back from the browser's page cache
document.addEventListener("visibilitychange", () => { if (!document.hidden) { renderAll(); wake(); nearestGroup(); } });
// The version this page runs, from its own script tag (bumped with every release), so you can tell an update arrived.
$("#version").textContent = `Version ${(document.querySelector('script[src*="app.js"]')?.src.match(/v=(\d+)/) || [, "?"])[1]}`;
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js?v=147").catch((e) => console.warn("sw:", e.message));
