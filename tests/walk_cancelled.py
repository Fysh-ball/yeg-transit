"""Phone-size walk of cancelled trips on a stop's card: crossed out, "cancelled", never leading, never using up the card's count, not on the wall board.
Run on Opportunity, never the laptop: venv/bin/python tests/walk_cancelled.py            the repo's web/ with made-up departures
SITE=https://canadabus.org venv/bin/python tests/walk_cancelled.py bcv:100655          a live stop, against what its API sends
Shots land in shots/cancelled-*.png; exit 1 if a check fails."""
import functools, http.server, json, os, sys, threading, time
from playwright.sync_api import sync_playwright

LIVE = "https://canadabus.org"
SITE = os.environ.get("SITE", LIVE)
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
os.makedirs("shots", exist_ok=True)
now, fail = int(time.time()), []


def trip(route, minutes, **more):
    return {"trip": f"{route}-{minutes}", "sched": now + minutes * 60, "time": now + minutes * 60, "route": route, "headsign": f"Head {route}",
            "color": "", "text_color": "", "live": False, **more}


def off(route, minutes):
    return trip(route, minutes, cancelled=True)


# name: (stop settings, departures, cancelled, routes on the card in order with * for cancelled, "more" button)
CASES = {
    "first": ({}, [trip("6", 40), trip("7", 50)], [off("6", 10)], ["6", "*6", "7"], None),
    "same-line": ({}, [trip("6", 10), trip("7", 20), trip("8", 25), trip("9", 30)], [off("6", 60)], ["6", "7", "8", "*6"], "Show 1 more route"),
    "by-time": ({"list": "time", "n": 2}, [trip("6", 40), trip("6", 50), trip("7", 60)], [off("6", 10), off("7", 45), off("7", 90)],
                ["6", "*6", "*7", "6"], "Show 2 more buses"),
    "none-running": ({}, [], [off("6", 10), off("6", 40)], ["*6"], None),
    "passed": ({}, [trip("7", 20)], [off("6", -1)], ["7"], None),
    "other-route": ({"only": ["7"]}, [trip("7", 20)], [off("6", 10)], ["7"], None),
    "old-server": ({}, [trip("7", 20)], None, ["7"], None),
}
ROWS = """() => [...document.querySelectorAll('#stops .deps > .grp')].filter(e => e.offsetParent).map(e => ({
  route: e.querySelector('.route').textContent, off: e.classList.contains('cancelled'), lead: !!e.querySelector('.lead'),
  struck: getComputedStyle(e.querySelector('.when').firstElementChild).textDecorationLine === 'line-through', text: e.innerText}))"""


def check(name, ok, got):
    print("ok  " if ok else "FAIL", name, "" if ok else got)
    if not ok:
        fail.append(name)


def rows_ok(name, rows):
    check(f"{name}: first row leads and runs", not rows or rows[0]["off"] or rows[0]["lead"], rows)
    check(f"{name}: a cancelled row never leads", not any(r["off"] and r["lead"] for r in rows), rows)
    check(f"{name}: cancelled rows are struck and say so", all(r["struck"] and "cancelled" in r["text"] for r in rows if r["off"]), rows)


with sync_playwright() as p:
    b = p.chromium.launch()

    def open_card(stop, name, route):
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, service_workers="block")
        page = ctx.new_page()
        page.on("pageerror", lambda e: check(f"{name}: no script error", False, str(e)))
        ctx.add_init_script(f"localStorage.setItem('yeg.stops', {json.dumps(json.dumps([stop]))})")
        route(ctx)
        page.goto(LIVE)
        page.wait_for_selector("#stops .deps, #stops .note", timeout=15000)
        check(f"{name}: no sideways scroll", not page.evaluate("document.documentElement.scrollWidth > innerWidth"), "")
        page.screenshot(path=f"shots/cancelled-{name}.png")
        return ctx, page

    if len(sys.argv) > 1:
        for sid in sys.argv[1:]:
            sent = {}

            def live(ctx):
                def go(r):
                    resp = r.fetch(url=r.request.url.replace(LIVE, SITE, 1))
                    if "/departures" in r.request.url:
                        sent.update(resp.json())
                    r.fulfill(response=resp)
                ctx.route(LIVE + "/**", go)
            ctx, page = open_card({"id": sid, "name": sid, "n": 6}, sid.replace(":", "-"), live)
            rows = page.evaluate(ROWS)
            print(page.locator("#version").text_content(), "from", SITE, [r["text"].split("\n") for r in rows if r["off"]])
            rows_ok(sid, rows)
            check(f"{sid}: the API sends a cancelled trip and the card shows it", bool(sent.get("cancelled")) and any(r["off"] for r in rows), sent.get("cancelled"))
            ctx.unroute_all(behavior="ignoreErrors")  # a request still open would crash the next stop
            ctx.close()
    else:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=WEB))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for name, (settings, deps, gone, want, more) in CASES.items():
            stop = {"id": "bcv:1", "code": "1", "name": "Test stop", "lat": 48.43, "lon": -123.36}
            answer = {"now": now, "live_age": 5, "departures": deps, "alerts": [], "stop": {**stop, "where": "", "snow": {"event": False}},
                      **({} if gone is None else {"cancelled": gone})}

            def stub(ctx):
                def go(r):
                    path = r.request.url[len(LIVE):]
                    if path.startswith("/api/"):
                        r.fulfill(json=answer if "/departures" in path else {"cities": ["yeg"], "info": {}} if "/cities" in path else {"rows": [], "to": now})
                    else:
                        r.fulfill(response=r.fetch(url=f"http://127.0.0.1:{srv.server_port}{path}"))
                ctx.route(LIVE + "/**", go)
            ctx, page = open_card({**stop, **settings}, name, stub)
            rows = page.evaluate(ROWS)
            check(f"{name}: rows", [("*" if r["off"] else "") + r["route"] for r in rows] == want, rows)
            rows_ok(name, rows)
            btn = page.locator("#stops .more-routes")
            check(f"{name}: more button", (btn.text_content() if btn.count() else None) == more, btn.all_text_contents())
            if more:
                btn.click()
                page.wait_for_function("document.querySelector('.more-routes').getAttribute('aria-expanded') === 'true'")
                check(f"{name}: opened, every trip is there", len(page.evaluate(ROWS)) == len(deps) + len(gone), page.evaluate(ROWS))
            if name in ("first", "none-running"):
                page.evaluate("document.body.classList.add('board')")
                check(f"{name}: not on the wall board", not any(r["off"] for r in page.evaluate(ROWS)), page.evaluate(ROWS))
                if not deps:
                    check(f"{name}: the board still says why it is empty", page.locator("#stops .note").first.is_visible(), "")
            ctx.unroute_all(behavior="ignoreErrors")  # a request still open would crash the next stop
            ctx.close()
    b.close()
print("FAIL" if fail else "PASS")
sys.exit(1 if fail else 0)
