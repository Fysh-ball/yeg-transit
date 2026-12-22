"""Phone-size walk for keyboard and weak-signal riders: Tab reaches every control on a card, focus survives the 30 s refresh,
text has 4.5 to 1 contrast in both looks and themes, buttons are 44 px tall, and a slow site opens from the saved copy.
The night wall board is left out: it is dim on purpose.
Run on the test PC, never the laptop: venv/bin/python tests/walk_access.py      the repo's web/ with made-up departures
SITE=https://canadabus.org venv/bin/python tests/walk_access.py                 the live page, same made-up departures
Every colour pair lands in shots/contrast.tsv; exit 1 if a check fails."""
import functools, http.server, json, os, sys, threading, time
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

SITE = os.environ.get("SITE")
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
SLOW = 12  # seconds the site takes to answer in the weak-signal check
os.makedirs("shots", exist_ok=True)
fail, slow = [], threading.Event()


def check(name, ok, got=""):
    print("ok  " if ok else "FAIL", name, "" if ok else got)
    if not ok:
        fail.append(name)


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/"):
            body = json.dumps(answer(self.path)).encode()
        elif slow.is_set() and self.path == "/":
            time.sleep(SLOW)
            body = open(os.path.join(WEB, "index.html"), "rb").read() + b"<!-- newer copy -->"
        else:
            if slow.is_set():
                time.sleep(SLOW)
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", "application/json" if self.path.startswith("/api/") else "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def trip(route, minutes, live=True, **more):
    t = int(time.time()) + minutes * 60
    return {"trip": f"{route}-{minutes}" if live else None, "sched": t, "time": t, "route": route, "headsign": f"Head {route}", "color": "", "text_color": "", "live": live, **more}


STOPS = [
    {"id": "1001", "code": "1001", "name": "First stop", "lat": 53.54, "lon": -113.49, "group": "Home"},
    {"id": "1002", "code": "1002", "name": "Walk stop", "lat": 53.54, "lon": -113.49, "group": "Home", "walk": 3,
     "xfer": {"route": "9", "off": "1", "at": "2", "at_name": "Main St", "to": "7", "headsign": "Downtown", "walk_m": 50}},
    {"id": "cgy:1003", "code": "1003", "name": "Plain stop", "lat": 51.04, "lon": -114.07, "group": "Work",
     "xfer": {"route": "9", "off": "1", "at": "2", "at_name": "Main St", "to": "7", "headsign": "Downtown", "walk_m": 50}},
]
gone = set()  # trips that have left since the page opened
down = False


def answer(path):
    now, p = int(time.time()), urlparse(path).path
    if p.endswith("/departures"):
        sid = p.split("/")[3].replace("%3A", ":")
        stop = next((s for s in STOPS if s["id"] == sid), STOPS[0])
        deps = [trip("8", 5), trip("9", 10), trip("9", 20), trip("9", 30, live=False), trip("4", 25, live=False), trip("5", 40), trip("6", 50), trip("3", 0, at=True)]
        alerts = [{"head": "Stop moved", "text": "Use the stop across the street.", "routes": ["8"], "until": now + 86400, "use": [{"id": "1009", "code": "1009", "name": "Other stop", "lat": 53.5, "lon": -113.4}]}]
        if sid.startswith("cgy"):
            alerts = [{"head": "Detour", "text": "Turn after turn. " * 20, "routes": ["8"], "until": None, "use": []}]
        return {"now": now, "live_age": 5, "departures": [d for d in deps if d["trip"] not in gone], "alerts": alerts, "cancelled": [trip("8", 12), trip("8", 22)], "closed": [],
                "stop": {**stop, "routes": "3,4,5,6,8,9", "where": "north side", "snow": {"event": True, "road": "103 St", "status": "Underway", "cls": "doing", "as_of": now}}}
    if p.endswith("/transfer"):
        status = "on_track" if "1002" in p else "missed"
        return {"now": now, "trips": [{"time": now + 900, "status": status, "slack": 240, "plan": {"headsign": "Downtown"}, "next": {"time": now + 2400}}]}
    if p.endswith("/timetable"):
        return {"to": now + 90000, "rows": [[now + 600, "8", "Head 8", "", ""], [now + 1200, "9", "Head 9", "", ""]]}
    if p.endswith("/weather"):
        days = [{"d": time.strftime("%Y-%m-%d", time.localtime(now + i * 86400)), "icon": "snow", "lo": -12, "hi": -4, "pop": 60} for i in range(3)]
        return {"extra": 1, "why": "snow", "icon": "snow", "temp": -6, "soon": "Snow by 5", "days": days, "hours": [{"t": (now + i * 3600) * 1000, "icon": "snow", "temp": -6 - i, "pop": 40} for i in range(6)]}
    if p.endswith("/cities"):
        return {"cities": ["yeg", "cgy"], "info": {"cgy": {"name": "Calgary", "agency": "Calgary Transit", "box": [50.8, -114.4, 51.3, -113.8], "centre": [51.04, -114.07], "live": True, "credit": "Calgary's licence line."}}}
    if p.endswith("/stops/search"):
        return [{"id": "2001", "code": "2001", "name": "Found stop", "lat": 53.5, "lon": -113.4, "routes": "1,2", "alert": "Stop closed"}, {**STOPS[0], "routes": "8"}]
    if "/places" in p:
        return [{"name": "A place", "sub": "Edmonton", "lat": 53.5, "lon": -113.4}]
    if p.endswith("/connections"):
        return [{"route": "7", "headsign": "Downtown", "at": "2", "off": "1", "at_name": "Main St", "walk_m": 50}]
    return {}


# Text colour over everything painted under it, group opacity included. Needs animations off (reduced motion).
PAIRS = """() => {
  const rgba = (c) => { let m = c.match(/^rgba?\\(([^)]+)\\)/); if (m) { const v = m[1].split(/[ ,/]+/).map(Number); return [v[0], v[1], v[2], v[3] ?? 1]; }
    m = c.match(/^color\\(srgb ([^)]+)\\)/); if (m) { const v = m[1].split(/[ /]+/).map(Number); return [v[0] * 255, v[1] * 255, v[2] * 255, v[3] ?? 1]; } throw new Error('colour ' + c); };
  const over = (a, b, k = a[3]) => [0, 1, 2].map((i) => a[i] * k + b[i] * (1 - k)).concat(1);
  const lum = (c) => { const [r, g, b] = c.map((v) => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  const hex = (c) => '#' + c.slice(0, 3).map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
  const out = new Map();
  const add = (el, colour, sample) => {
    const chain = []; for (let e = el; e; e = e.parentElement) chain.unshift(e);
    const paint = (i, back) => {
      const cs = getComputedStyle(chain[i]); let bg = rgba(cs.backgroundColor);
      if (bg[3] === 0 && chain[i].matches('.route')) { const b = getComputedStyle(chain[i], '::before'); if (b.content !== 'none') bg = rgba(b.backgroundColor); } // the cookie shape
      const inner = over(bg, back), [b, f] = i === chain.length - 1 ? [inner, over(colour, inner)] : paint(i + 1, inner), o = +cs.opacity;
      return [over(b, back, o), over(f, back, o)];
    };
    const [b, f] = paint(0, matchMedia('(prefers-color-scheme: dark)').matches ? [0, 0, 0, 1] : [255, 255, 255, 1]);
    const [x, y] = [lum(b), lum(f)].sort((p, q) => q - p), ratio = (x + .05) / (y + .05);
    const name = (e) => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].map((c) => '.' + c).join('');
    const where = `${el.parentElement ? name(el.parentElement) + ' > ' : ''}${name(el)}`, id = [where, hex(f), hex(b)].join('|');
    if (!out.has(id)) out.set(id, { where, fg: hex(f), bg: hex(b), ratio: Math.floor(ratio * 100) / 100, sample: sample.trim().slice(0, 40) });
  };
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || el.closest(':disabled, option, script, style')) continue;
    const text = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join(' ');
    const cs = getComputedStyle(el);
    if (el.tagName === 'SELECT') add(el, rgba(cs.color), el.selectedOptions[0]?.text || '');
    else if (el.tagName === 'INPUT' && !['checkbox', 'range'].includes(el.type)) add(el, rgba(el.value ? cs.color : getComputedStyle(el, '::placeholder').color), el.value || el.placeholder);
    else if (text.trim()) add(el, rgba(el instanceof SVGElement ? cs.fill : cs.color), text);
  }
  return [...out.values()];
}"""
SMALL = """() => [...document.querySelectorAll('button, select, .sms')].filter((e) => e.checkVisibility({ opacityProperty: true }) && e.getClientRects().length)
  .map((e) => ({ what: e.id || e.className || e.textContent.trim().slice(0, 20), h: e.offsetHeight, w: e.offsetWidth })).filter((e) => e.h < 44 || e.w < 44)"""
FOCUS = """() => { const e = document.activeElement, cs = getComputedStyle(e);
  return { on: e === document.body ? null : e.dataset.trip || e.dataset.expand || e.id || e.ariaLabel || e.textContent.trim().slice(0, 40), old: !!e.old, ring: cs.outlineStyle !== 'none' && cs.outlineWidth !== '0px' }; }"""

with sync_playwright() as p:
    b = p.chromium.launch()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=WEB))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    LOCAL = f"http://127.0.0.1:{srv.server_port}"
    HOME = SITE or LOCAL

    def open_page(stops=STOPS, look="material", theme="light", **more):
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, reduced_motion="reduce", color_scheme=theme,
                            **{"service_workers": "block", **more})
        ctx.add_init_script(f"localStorage.getItem('yeg.stops') || localStorage.setItem('yeg.stops', {json.dumps(json.dumps(stops))}); localStorage.setItem('yeg.look', '{look}')")
        ctx.route("**/api/**", lambda r: r.abort() if down and "/departures" in r.request.url else r.fulfill(json=answer(r.request.url)))
        ctx.route("https://cdn*/**", lambda r: r.abort())
        page = ctx.new_page()
        page.on("pageerror", lambda e: check("no script error", False, str(e)))
        page.goto(HOME)
        if stops:
            page.wait_for_function("n => document.querySelectorAll('#stops .stop').length === n && !document.querySelector('.skeleton')", arg=len(stops), timeout=20000)
        return ctx, page

    def close(ctx):
        ctx.unroute_all(behavior="ignoreErrors")
        ctx.close()

    # 1 and 2: the keyboard
    ctx, page = open_page()
    print("page", page.locator("#version").text_content(), "from", HOME)
    page.evaluate("document.querySelectorAll('[data-expand]').forEach((e) => e.click())")
    want = page.evaluate("[...document.querySelectorAll('#stops .dep[data-trip]')].map((e) => e.dataset.trip)")
    seen = []
    for _ in range(120):
        page.keyboard.press("Tab")
        f = page.evaluate(FOCUS)
        if f["on"] is None:
            break
        seen.append(f)
    names = [f["on"] for f in seen]
    check("keyboard: Tab reaches every row that opens the map", want and all(names.count(t) >= want.count(t) for t in want), (sorted(set(want) - set(names)), names))
    check("keyboard: every stop on the way shows a focus ring", seen and all(f["ring"] for f in seen), [f["on"] for f in seen if not f["ring"]])

    def refresh(wait=False):
        page.evaluate("document.querySelectorAll('#stops *, #groups *').forEach((e) => { e.old = true; })")
        if wait:
            page.wait_for_timeout(32000)
        else:
            page.evaluate("renderAll()")
        page.wait_for_function("![...document.querySelectorAll('#stops .stop > *')].some((e) => e.old)", timeout=15000)

    for i, (name, css) in enumerate({
        "map row": '#stops .lead[data-trip], #stops .dep[data-trip="8-5"]', "route line": "[data-expand]", "later bus": '.grp-body .dep[data-trip="9-20"]', "more button": "[data-more]",
        "stop settings": "[data-settings]", "remove": "[data-remove]", "group tab": '[data-group="Home"]', "notice": ".alert summary", "add from a notice": "[data-add]",
    }.items()):
        page.keyboard.press("Tab")  # the last input is a key, so the ring shows
        held = page.locator(css).first.evaluate("(e) => { e.focus(); return e === document.activeElement; }")
        before = page.evaluate(FOCUS)
        refresh(wait=i == 0)
        after = page.evaluate(FOCUS)
        check(f"focus: stays on the {name} after {'the real 30 s' if i == 0 else 'a'} refresh", held and after == {**before, "old": False}, (before, after))
    row = page.locator('#stops .dep[data-trip="8-5"]').first
    row.evaluate("(e) => e.focus()")
    page.keyboard.press("Enter")
    check("keyboard: Enter on a row opens the map", page.locator("#map-sheet").evaluate("(e) => e.open"))
    refresh()
    if page.locator("#map-sheet").evaluate("(e) => e.open"):
        page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    check("focus: closing the map goes back to the row, though the card was redrawn", page.evaluate(FOCUS)["on"] == "8-5", page.evaluate(FOCUS))
    row.evaluate("(e) => e.focus()")
    gone.add("8-5")
    refresh()
    check("focus: the bus left, focus stays in its card, not on Remove", page.evaluate("!!document.activeElement.closest('.stop') && !document.activeElement.dataset.remove"), page.evaluate(FOCUS))
    gone.clear()
    close(ctx)

    # 3: contrast and button size
    lines, low, small = [], {}, {}

    def measure(page, screen):
        page.wait_for_timeout(400)
        for r in page.evaluate(PAIRS):
            lines.append((r["ratio"], look, theme, screen, r["where"], r["fg"], r["bg"], r["sample"]))
            if r["ratio"] < 4.5:
                low.setdefault((look, theme, r["where"], r["fg"], r["bg"]), (r["ratio"], screen, r["sample"]))
        for r in page.evaluate(SMALL):
            small.setdefault((look, r["what"]), (r["w"], r["h"], screen))

    for look in ("material", "glass"):
        for theme in ("light", "dark"):
            down = False
            ctx, page = open_page(look=look, theme=theme)
            page.evaluate("document.querySelectorAll('[data-expand], [data-more], .stop summary').forEach((e) => e.click())")
            measure(page, "cards")
            page.screenshot(path=f"shots/access-{look}-{theme}.png", full_page=True)
            page.evaluate("setWx(true)")
            measure(page, "weather")
            page.evaluate("setWx(false); setAdd(true); suggest('found')")
            page.wait_for_selector("#results .pick")
            measure(page, "search")
            page.evaluate("setAdd(false); setPrefs(true)")
            measure(page, "settings")
            page.evaluate("setPrefs(false); setEdit('1002')")
            page.wait_for_selector(".stop.editing .settings [data-set=xferTo]")
            measure(page, "stop settings")
            page.evaluate("setEdit(null)")
            page.locator("[data-remove]").last.evaluate("(e) => e.click()")
            measure(page, "undo")
            page.evaluate("openMap(document.querySelector('.dep[data-trip]'))")
            measure(page, "map")
            page.evaluate("closeMap()")
            page.locator("[data-add]").first.evaluate("(e) => e.click()")
            page.wait_for_selector(".wiz")
            for step in range(4):
                measure(page, f"new stop {step + 1}")
                if step < 3:
                    page.evaluate("wiz++; rerender(setupStop)")
                    page.wait_for_function("n => document.querySelectorAll('.dots span')[n]?.classList.contains('on')", arg=step + 1)
            close(ctx)
            down = True
            ctx, page = open_page(look=look, theme=theme)
            measure(page, "offline")
            close(ctx)
            ctx, page = open_page([], look, theme)
            measure(page, "first visit")
            close(ctx)
    down = False
    with open("shots/contrast.tsv", "w") as f:
        f.write("ratio\tlook\ttheme\tscreen\twhere\ttext\tunder\tsample\n")
        f.writelines("\t".join(map(str, x)) + "\n" for x in sorted(set(lines)))
    for (look, theme, where, fg, bg), (ratio, screen, sample) in sorted(low.items(), key=lambda x: x[1][0]):
        print(f"  {ratio:5}  {look} {theme}, {screen}: {where} {fg} on {bg}  {sample!r}")
    check(f"contrast: all {len(set(lines))} pairs are 4.5 to 1 or better", not low, f"{len(low)} below")
    for (look, what), (w, h, screen) in small.items():
        print(f"  {w}x{h}  {look}, {screen}: {what}")
    check("buttons: all 44 px or bigger", not small, f"{len(small)} smaller")

    # 4: weak signal. The browser's own service worker against a site that takes 12 s.
    if not SITE:
        ctx, page = open_page(service_workers="allow")
        page.wait_for_function("navigator.serviceWorker.controller")
        page.reload()
        page.wait_for_selector("#stops .deps")
        slow.set()
        t = time.time()
        page.goto(HOME, wait_until="commit", timeout=60000)
        page.wait_for_selector("#stops .deps", timeout=60000)
        took = time.time() - t
        check("weak signal: the card is up within 5 s", took < 5, f"{took:.1f} s")
        print(f"  card up after {took:.1f} s, the site answers after {SLOW} s")
        newer = "caches.match('./').then((r) => r.text()).then((t) => t.includes('newer copy'))"
        end = time.time() + SLOW + 8
        while time.time() < end and not page.evaluate(newer):
            page.wait_for_timeout(500)
        check("weak signal: the new copy is saved behind it", page.evaluate(newer))
        slow.clear()
        close(ctx)
    b.close()
print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
