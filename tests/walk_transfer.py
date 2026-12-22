"""Phone-size walk of "I change buses": the card asks for the saved destination and names the bus it timed; the setting is only offered in Edmonton.
Run on Opportunity, never the laptop: venv/bin/python tests/walk_transfer.py            the repo's web/ with made-up departures
SITE=https://canadabus.org venv/bin/python tests/walk_transfer.py --live                a 1B from Capilano to the 9 Southgate at stop 1064
Shots land in shots/transfer-*.png; exit 1 if a check fails."""
import functools, http.server, json, os, sys, threading, time
from urllib.parse import parse_qsl, urlparse
from playwright.sync_api import sync_playwright

PAGE = "https://canadabus.org"
SITE = os.environ.get("SITE", PAGE)
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
os.makedirs("shots", exist_ok=True)
now, fail = int(time.time()), []
SAVED = {"route": "001B", "to": "009", "headsign": "9 Southgate", "off": "1064", "at": "1064", "at_name": "101 Street & 103 Avenue", "walk_m": 0}
YEG = {"id": "2301", "code": "2301", "name": "Capilano Transit Centre", "lat": 53.5397, "lon": -113.4215, "only": ["001B"]}
BC = {"id": "yyj:100995", "code": "100995", "name": "Shelbourne St", "lat": 48.46, "lon": -123.33}


def bus(headsign, minutes):
    return {"time": now + minutes * 60, "live": False, "headsign": headsign}


def ride(status, plan):
    return {"now": now, "trips": [{"time": now + 600, "live": False, "arrive": now + 1800, "status": status, "slack": 660, "plan": plan, "next": plan}]}


# name: (stop, saved change, /transfer answer, what the card's line must say, is "I change buses" offered)
CASES = {
    "saved-way": (YEG, SAVED, ride("on_track", bus("9 Southgate", 42)), "change to 9 Southgate at 101 Street & 103 Avenue: on track, 11 min", True),
    "renamed": (YEG, SAVED, ride("on_track", bus("9 Century Park", 42)), "change to 9 Century Park at", True),
    "none-left": (YEG, SAVED, ride(None, None), "change to 9 Southgate at 101 Street & 103 Avenue: none in the next 3 hours.", True),
    "no-destination-saved": (YEG, {k: v for k, v in SAVED.items() if k != "headsign"}, ride("on_track", bus("9 Downtown", 42)), "change to 9 Downtown at", True),
    "outside-edmonton": (BC, None, None, None, False),
}


def check(name, ok, got=""):
    print("ok  " if ok else "FAIL", name, "" if ok else got)
    if not ok:
        fail.append(name)


with sync_playwright() as p:
    b = p.chromium.launch()

    def walk(name, stop, answer, want, offered):
        asked = []
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, service_workers="block")
        ctx.add_init_script(f"localStorage.setItem('yeg.stops', {json.dumps(json.dumps([stop]))})")

        def go(r):
            path = r.request.url[len(PAGE):]
            if "/transfer?" in path:
                asked.append(dict(parse_qsl(urlparse(path).query)))
            if answer:
                answer(r, path)
            else:
                r.fulfill(response=r.fetch(url=SITE + path))
        ctx.route(PAGE + "/**", go)
        page = ctx.new_page()
        page.on("pageerror", lambda e: check(f"{name}: no script error", False, str(e)))
        page.goto(PAGE)
        page.wait_for_selector("#stops .deps, #stops .note", timeout=15000)
        print(page.locator("#version").text_content(), "from", "web/" if answer else SITE)
        line = page.locator("#stops .xfer")
        if want:
            check(f"{name}: the card says {want!r}", line.count() == 1 and want in line.inner_text(), page.locator("#stops").inner_text())
            check(f"{name}: it asks for the saved destination", [q.get("headsign") for q in asked[:1]] == [stop["xfer"].get("headsign")], asked)
        page.wait_for_timeout(600)  # the card fades in
        page.screenshot(path=f"shots/transfer-{name}.png")
        page.locator("#stops [data-settings]").first.click()
        page.wait_for_selector("#stops .settings", timeout=5000)
        check(f"{name}: 'I change buses' {'offered' if offered else 'not offered'}", (page.locator("[data-set=ride]").count() == 1) == offered)
        page.wait_for_timeout(600)  # the card fades in
        page.screenshot(path=f"shots/transfer-{name}-settings.png")
        ctx.unroute_all(behavior="ignoreErrors")
        ctx.close()

    if "--live" in sys.argv:
        walk("live", {**YEG, "xfer": SAVED}, None, "change to 9 Southgate at 101 Street & 103 Avenue", True)
        walk("live-bc", BC, None, None, False)
    else:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=WEB))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for name, (stop, saved, transfer, want, offered) in CASES.items():
            route = "001B" if stop is YEG else "27"
            deps = {"now": now, "live_age": 5, "alerts": [], "stop": {**stop, "routes": route, "where": "", "snow": {"event": False}},
                    "departures": [{"trip": "1", "sched": now + 600, "time": now + 600, "route": route, "headsign": "Somewhere", "color": "", "text_color": "", "live": False}]}

            def answer(r, path):
                if path.startswith("/api/"):
                    r.fulfill(json=transfer if "/transfer?" in path else deps if "/departures" in path else [] if "/connections" in path
                              else {"cities": ["yeg"], "info": {}} if "/cities" in path else {"rows": [], "to": now})
                else:
                    r.fulfill(response=r.fetch(url=f"http://127.0.0.1:{srv.server_port}{path}"))
            walk(name, {**stop, **({"xfer": saved} if saved else {})}, answer, want, offered)
    b.close()
print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
