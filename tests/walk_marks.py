"""Phone-size walk of "+ Add stop": mark several stops on the map, add them with one tap, take it back; one stop adds as before.
Run on the test PC, never the laptop: venv/bin/python tests/walk_marks.py        the repo's web/ with made-up stops
Shots land in shots/marks-*.png; exit 1 if a check fails."""
import concurrent.futures, functools, http.server, json, os, sys, threading, time
from playwright.sync_api import TimeoutError, sync_playwright

PAGE = "https://canadabus.org"
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
HERE = {"lat": 53.5420, "lon": -113.4950}
os.makedirs("shots", exist_ok=True)
now, fail = int(time.time()), []


def stop(n, name, north, east):
    return {"id": f"90{n:02}", "code": f"90{n:02}", "name": name, "routes": "901,902", "lat": HERE["lat"] + north / 110540, "lon": HERE["lon"] + east / 66150}


# 1 and 2 face each other across a street, so their 44 px targets overlap.
NEAR = [stop(1, "Maple Street & 1 Avenue", 45, -30), stop(2, "Maple Street & 1 Avenue", 70, -5), stop(3, "Birch Street & 1 Avenue", -60, 120), stop(4, "Cedar Street & 2 Avenue", 150, 160),
        stop(5, "Willow Street & 2 Avenue", 190, -170), stop(6, "Aspen Street & 3 Avenue", -170, -150), stop(7, "Spruce Street & 3 Avenue", -210, 60), stop(8, "Poplar Street & 3 Avenue", -150, 230)]
FAR = [stop(11, "Lake Road & 9 Avenue", 3000, 3000), stop(12, "Hill Road & 9 Avenue", 3100, 3120)]
SAVED = NEAR[2]
PLACE = {"name": "Lakeside School", "sub": "Lake Road", "lat": FAR[0]["lat"], "lon": FAR[0]["lon"]}


def check(name, ok, got=""):
    print("ok  " if ok else "FAIL", name, "" if ok else got)
    if not ok:
        fail.append(name)


def answer(r):
    path = r.request.url[len(PAGE):]
    if not path.startswith("/api/"):
        return r.fulfill(response=r.fetch(url=f"http://127.0.0.1:{srv.server_port}{path}"))
    if "/stops/near" in path:
        return r.fulfill(json=FAR if f"lat={PLACE['lat']}" in path else NEAR)
    if "/departures" in path:
        me = next(s for s in NEAR + FAR if f"/{s['id']}/" in path)
        return r.fulfill(json={"now": now, "live_age": 5, "alerts": [], "stop": {**me, "where": "", "snow": {"event": False}}, "departures": [
            {"trip": "t1", "sched": now + 540, "time": now + 540, "route": "901", "headsign": "901 Downtown", "color": "", "text_color": "", "live": True}]})
    r.fulfill(json=[PLACE] if "/places/local" in path else NEAR[:1] if "/stops/search" in path else [] if "/places" in path
              else {"cities": ["yeg"], "info": {}} if "/cities" in path else {"extra": 0, "why": ""} if "/weather" in path else {"rows": [], "to": now})


def visit(b, name, width, look, theme, stops):
    ctx = b.new_context(viewport={"width": width, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, service_workers="block",
                        geolocation={"latitude": HERE["lat"], "longitude": HERE["lon"]}, permissions=["geolocation"])
    seed = json.dumps([{k: s[k] for k in ("id", "code", "name", "lat", "lon", "group") if k in s} for s in stops])
    ctx.add_init_script(f"if (!localStorage.getItem('yeg.stops')) localStorage.setItem('yeg.stops', {json.dumps(seed)}); localStorage.setItem('yeg.look', '{look}'); localStorage.setItem('yeg.theme', '{theme}')")
    ctx.route(PAGE + "/**", answer)
    page = ctx.new_page()
    page.set_default_timeout(15000)
    page.on("pageerror", lambda e: check(f"{name}: no script error", False, str(e)))
    return ctx, page


def walk_tabs(b):
    """Undo after adding several: the tab, its cards and the automatic tab choice are as they were."""
    home, work = {**SAVED, "group": "Home"}, {**NEAR[6], "group": "Work"}

    def start():
        ctx, page = visit(b, "tabs", 390, "material", "light", [home, work])
        page.goto(PAGE)
        page.locator('#groups [data-group="Home"][aria-pressed="true"]').wait_for()  # the closest stop's tab opens by itself
        return ctx, page

    def add_two(page):
        page.locator("#add-btn").tap()
        page.locator("#near").tap()
        for n in (4, 5):
            page.locator("#near-map .pin-tap").nth(n - 1).tap()
        page.locator("#marks-add").tap()
        page.locator("#undo button").wait_for()

    def undo(page):
        page.locator("#undo button").tap()
        page.wait_for_timeout(300)

    def come_back_near_work(page):  # the phone wakes beside the Work stop
        page.evaluate("""([latitude, longitude]) => { navigator.geolocation.getCurrentPosition = (ok) => ok({ coords: { latitude, longitude } });
            document.dispatchEvent(new Event('visibilitychange')); }""", [work["lat"], work["lon"]])
        page.wait_for_timeout(300)

    shown = lambda page: page.evaluate("[document.querySelector('#groups [aria-pressed=\"true\"]').textContent, ...[...document.querySelectorAll('#stops > .stop')].filter(e => !e.hidden).map(e => e.dataset.id)]")

    ctx, page = start()
    page.locator('#groups [data-group="Work"]').tap()
    add_two(page)
    check("tabs: adding several shows them on the All tab", shown(page)[0] == "All" and len(shown(page)) == 5, shown(page))
    undo(page)
    check("tabs: Undo goes back to the tapped tab and its cards", shown(page) == ["Work", work["id"]], shown(page))
    ctx.close()

    ctx, page = start()
    add_two(page)
    undo(page)
    check("tabs: Undo goes back to the tab that opened by itself", shown(page) == ["Home", home["id"]], shown(page))
    come_back_near_work(page)
    check("tabs: after Undo the closest stop's tab opens by itself again", shown(page) == ["Work", work["id"]], shown(page))
    ctx.close()

    ctx, page = start()
    page.locator('#groups [data-group="Home"]').tap()
    add_two(page)
    undo(page)
    come_back_near_work(page)
    check("tabs: a tab tapped before adding still holds after Undo", shown(page) == ["Home", home["id"]], shown(page))
    add_two(page)
    page.locator('#groups [data-group="Work"]').tap()
    undo(page)
    check("tabs: a tab tapped before Undo stays", shown(page) == ["Work", work["id"]], shown(page))
    ctx.close()


def walk(b, name, width, look, theme):
    ctx, page = visit(b, name, width, look, theme, [SAVED])
    taps = 0

    def tap(target):
        nonlocal taps
        taps += 1
        (page.locator(target) if isinstance(target, str) else target).tap()
        page.wait_for_timeout(250)

    def pin(n):  # a thumb on the middle of the pin, whatever lies on top there
        nonlocal taps
        taps += 1
        page.evaluate("scrollTo(0, 0)")
        at = page.locator("#near-map .stop-pin").nth(n - 1).bounding_box()
        page.touchscreen.tap(at["x"] + at["width"] / 2, at["y"] + at["height"] / 2)
        page.wait_for_timeout(250)

    def open_map():
        tap("#add-btn")
        tap("#near")
        page.locator("#near-map .stop-pin").nth(7).wait_for()
        page.wait_for_timeout(1500)  # the base map draws

    saved = lambda: [s["id"] for s in json.loads(page.evaluate("localStorage.getItem('yeg.stops')"))]
    pressed = lambda n: page.locator("#near-map .pin-tap").nth(n - 1).get_attribute("aria-pressed")
    add = page.locator("#marks-add")
    row = lambda n: page.locator("#results li[data-n] button").nth(n - 1)

    page.goto(PAGE)
    page.wait_for_selector("#stops .deps")
    open_map()
    page.screenshot(path=f"shots/marks-{name}-0.png")
    check(f"{name}: no bar before a stop is marked", not add.is_visible())
    for n in (1, 2, 5):
        pin(n)
    page.screenshot(path=f"shots/marks-{name}-3.png")
    try:
        add.wait_for(timeout=3000)
    except TimeoutError:
        check(f"{name}: three marked stops can be added in one go", False, "no add bar after tapping three pins")
        return ctx.close()
    check(f"{name}: the button says its count", add.inner_text() == "Add 3 stops", add.inner_text())
    check(f"{name}: the bar is on screen", add.bounding_box()["y"] + add.bounding_box()["height"] <= 844, add.bounding_box())
    check(f"{name}: marked pins say so to a screen reader", [pressed(n) for n in (1, 2, 4, 5)] == ["true", "true", "false", "true"], [pressed(n) for n in range(1, 9)])
    label = page.locator("#near-map .pin-tap").nth(4).get_attribute("aria-label")
    check(f"{name}: a pin names its stop", "Willow Street" in label and "9005" in label, label)
    check(f"{name}: the count is announced", page.locator("#marks [role=status]").inner_text().startswith("3 marked"), page.locator("#marks").inner_text())
    look_of = lambda n: page.locator("#near-map .stop-pin").nth(n - 1).evaluate("e => [getComputedStyle(e).borderRadius, getComputedStyle(e, '::after').content]")
    check(f"{name}: marked differs by shape and a tick", look_of(1)[0] != look_of(4)[0] and look_of(1)[1] != look_of(4)[1], [look_of(1), look_of(4)])
    check(f"{name}: the list's own words are not read out at every tap", row(1).get_attribute("aria-live") == "off")
    small = page.evaluate("""[...document.querySelectorAll('#near-map .pin-tap, #marks button, #results li[data-n] button')]
        .map(e => [e.className || e.id || e.textContent, e.offsetWidth, e.offsetHeight]).filter(([, w, h]) => w < 44 || h < 44)""")
    check(f"{name}: every target is at least 44 px", not small, small)
    check(f"{name}: nothing runs off the side", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    page.evaluate("document.documentElement.classList.add('native')")  # the Android app floats its Close button in the corner
    page.wait_for_timeout(500)
    page.screenshot(path=f"shots/marks-{name}-app.png")
    check(f"{name}: in the app the bar clears the floating Close button", page.evaluate("document.querySelector('#marks').getBoundingClientRect().bottom <= document.querySelector('#add-btn').getBoundingClientRect().top"))
    page.evaluate("document.documentElement.classList.remove('native')")
    page.evaluate("scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(300)
    clear = page.evaluate("""(() => { const row = [...document.querySelectorAll('#results li[data-n]')].at(-1).getBoundingClientRect(), bar = document.querySelector('#marks').getBoundingClientRect();
        return row.bottom <= bar.top + 1; })()""")
    check(f"{name}: the bar never hides the last row", clear)
    page.evaluate("scrollTo(0, 0)")

    pin(5)
    check(f"{name}: a second tap unmarks", pressed(5) == "false" and add.inner_text() == "Add 2 stops", add.inner_text())
    pin(3)
    check(f"{name}: a saved stop is not marked again", add.inner_text() == "Add 2 stops" and row(3).inner_text() == "Saved" and "on your list" in page.locator("#near-map .pin-tap").nth(2).get_attribute("aria-label"), add.inner_text())
    page.locator("#near-map .pin-tap").nth(4).focus()
    page.keyboard.press("Enter")
    check(f"{name}: the keyboard marks a pin", pressed(5) == "true" and add.inner_text() == "Add 3 stops", add.inner_text())
    tap(row(5))
    check(f"{name}: the list unmarks too", pressed(5) == "false", row(5).inner_text())

    page.fill("#q", "lakeside")
    tap("#results [data-place]")
    page.locator("#near-map .stop-pin").nth(1).wait_for()
    page.wait_for_timeout(800)
    pin(2)
    check(f"{name}: marks stay while looking somewhere else", add.inner_text() == "Add 3 stops", add.inner_text())
    tap(add)
    page.wait_for_timeout(800)
    want = [SAVED["id"], NEAR[0]["id"], NEAR[1]["id"], FAR[1]["id"]]
    check(f"{name}: one tap adds all three, once each", saved() == want, saved())
    check(f"{name}: they are on the board, with no questions first", page.locator("#stops > .stop:visible").count() == 4 and not page.locator(".wiz").count())
    check(f"{name}: a pill says what was added", "Added 3 stops" in page.locator("#undo").inner_text(), page.locator("#undo").inner_text())
    page.screenshot(path=f"shots/marks-{name}-board.png")
    tap("#undo button")
    check(f"{name}: Undo takes all three back", saved() == [SAVED["id"]] and page.locator("#stops > .stop").count() == 1, saved())

    taps = 0
    open_map()
    for n in (1, 4, 5):
        pin(n)
    tap(add)
    page.wait_for_timeout(500)
    check(f"{name}: three stops take 6 taps", taps == 6 and len(saved()) == 4, (taps, saved()))
    page.locator("#undo button").tap()

    open_map()
    pin(1)
    tap(add)
    page.locator(".wiz").wait_for()
    check(f"{name}: one marked stop still asks its questions", page.locator(".wiz").is_visible() and saved()[-1] == NEAR[0]["id"], saved())
    page.evaluate("localStorage.removeItem('yeg.stops')")
    page.goto(PAGE)
    page.wait_for_selector("#stops .deps")
    tap("#add-btn")
    page.fill("#q", "9001")
    taps = 0
    tap("#results button[data-add]")
    page.locator(".wiz").wait_for()
    check(f"{name}: a stop number still adds with one tap", taps == 1 and saved()[-1] == NEAR[0]["id"] and page.locator(".wiz").is_visible(), saved())
    ctx.close()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=WEB))
threading.Thread(target=srv.serve_forever, daemon=True).start()


def run(name, walk_it, *how):
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            walk_it(b, *how)
        except Exception as e:  # say which walk broke and let the others finish
            check(f"{name}: the walk reaches its end", False, e)
        b.close()


with concurrent.futures.ThreadPoolExecutor(2) as pool:  # two browsers at a time: about a minute, and light on the PC
    for look in (("light", 390, "material", "light"), ("dark", 360, "material", "dark"), ("glass", 360, "glass", "light"), ("glass-dark", 390, "glass", "dark")):
        pool.submit(run, look[0], walk, *look)
    pool.submit(run, "tabs", walk_tabs)
print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
