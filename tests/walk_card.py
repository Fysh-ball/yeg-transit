"""Phone-size walk of the card's wording: later buses count to the bus, a walk time keeps "scheduled", its pill sits under the number, a departed bus is gone.
Run on the test PC, never the laptop: venv/bin/python tests/walk_card.py        the repo's web/ with made-up departures
venv/bin/python tests/walk_card.py --live <stop id> <version>                  canadabus.org, a 5 min walk
Shots land in shots/card-*.png; exit 1 if a check fails."""
import functools, http.server, json, os, re, sys, threading, time
from playwright.sync_api import sync_playwright

PAGE = "https://canadabus.org"
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
STOP = {"id": "2301", "code": "2301", "name": "Capilano Transit Centre", "lat": 53.5397, "lon": -113.4215}
os.makedirs("shots", exist_ok=True)
now, fail = int(time.time()), []


def bus(seconds, live=False, route="001B", headsign="1B Downtown"):
    return {"trip": f"{route}{seconds}", "sched": now + seconds, "time": now + seconds, "route": route, "headsign": headsign, "color": "", "text_color": "", "live": live}


TWO = [bus(660), bus(1560), bus(2460), bus(720, True, "009", "9 Southgate"), bus(1620, True, "009", "9 Southgate")]
# name: (saved settings, departures, what the card must say, what it must not)
CASES = {
    "walk": ({"walk": 5}, TWO, ["Go in 6 min scheduled", "then 26, 41 min", "then 27 min"], []),
    "walk-by-time": ({"walk": 5, "list": "time"}, TWO, ["Go in 6 min scheduled"], []),
    "walk-now": ({"walk": 11}, TWO, ["Go now scheduled"], []),
    "walk-now-one-digit": ({"walk": 4}, [bus(250)], ["Bus in 4 min Go now scheduled"], []),
    "departed": ({}, [bus(-120), bus(660)], ["no more soon"], ["Due"]),
}


def check(name, ok, got=""):
    print("ok  " if ok else "FAIL", name, "" if ok else got)
    if not ok:
        fail.append(name)


with sync_playwright() as p:
    b = p.chromium.launch()

    def walk(name, stop, answer, says, never):
        for look in ("material", "glass"):
            ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, service_workers="block")
            ctx.add_init_script(f"localStorage.setItem('yeg.stops', {json.dumps(json.dumps([stop]))}); localStorage.setItem('yeg.look', '{look}')")
            if answer:
                ctx.route(PAGE + "/**", answer)
            page = ctx.new_page()
            page.on("pageerror", lambda e: check(f"{name}: no script error", False, str(e)))
            page.goto(PAGE)
            page.wait_for_selector("#stops .deps", timeout=15000)
            page.wait_for_timeout(600)  # the card fades in
            for i in range(page.locator("#stops .grp-head").count()):
                page.screenshot(path=f"shots/card-{name}-{look}.png") if i == 0 else None
                page.locator("#stops .grp-head").nth(i).click()
            page.wait_for_timeout(400)
            page.screenshot(path=f"shots/card-{name}-{look}-open.png")
            text = re.sub(r"\s+", " ", page.locator("#stops").inner_text())
            print(name, look, page.locator("#version").text_content(), "|", text[:400])
            for want in says:
                check(f"{name} {look}: says {want!r}", re.search(want, text), text)
            for bad in never:
                check(f"{name} {look}: never {bad!r}", not re.search(bad, text), text)
            wide = page.evaluate("[...document.querySelectorAll('#stops .dep, #stops .when')].filter(e => e.scrollWidth > e.clientWidth + 1).length + (document.documentElement.scrollWidth > innerWidth)")
            check(f"{name} {look}: nothing runs off the side", not wide, wide)
            if stop.get("walk"):
                spot = page.evaluate("""(() => {
                    const at = (s) => document.querySelector('#stops .lead .when ' + s)?.getBoundingClientRect();
                    const number = at('.u'), pill = at('.here'), said = at('.here + small');
                    return {under: !!pill && pill.top >= number.bottom - 4, beside: !said || (said.left >= pill.right && said.top < pill.bottom && said.bottom > pill.top)};
                })()""")
                check(f"{name} {look}: the pill is under the number, \"scheduled\" beside it", spot["under"] and spot["beside"], spot)
            if stop.get("walk") and not answer:
                check(f"{name} {look}: runs {sys.argv[3]}", page.locator("#version").text_content() == f"Version {sys.argv[3]}")
            ctx.unroute_all(behavior="ignoreErrors")
            ctx.close()

    if "--live" in sys.argv:
        walk("live", {"id": sys.argv[2], "code": sys.argv[2], "name": f"Stop {sys.argv[2]}", "walk": 5}, None, ["(Go (now|in)|Walk at)"], [])
    else:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=WEB))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for name, (settings, departures, says, never) in CASES.items():
            stop = {**STOP, **settings}
            deps = {"now": now, "live_age": 5, "alerts": [], "stop": {**STOP, "routes": "001B,009", "where": "", "snow": {"event": False}}, "departures": sorted(departures, key=lambda d: d["time"])}

            def answer(r):
                path = r.request.url[len(PAGE):]
                if path.startswith("/api/"):
                    r.fulfill(json=deps if "/departures" in path else {"cities": ["yeg"], "info": {}} if "/cities" in path
                              else {"extra": 0, "why": ""} if "/weather" in path else {"rows": [], "to": now})
                else:
                    r.fulfill(response=r.fetch(url=f"http://127.0.0.1:{srv.server_port}{path}"))
            walk(name, stop, answer, says, never)
    b.close()
print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
