"""Phone-size walk on the LIVE page: a saved York stop whose timetable has ended says so, and promises no times.
The departures answer is forced (what the server sends after the last service day), so it runs on any date.
Run on Opportunity, never the laptop: rig run canada-bus walk -- ssh -n user@100.64.0.9 'cd ~/yeg-walk && venv/bin/python tests/walk_ended.py'"""
import json, os, sys, time
from playwright.sync_api import sync_playwright

SITE = os.environ.get("SITE", "https://canadabus.org")
STOP = {"id": "yrk:1", "code": "1", "name": "Walk test stop", "lat": 43.7982, "lon": -79.4203}
ANSWER = {"stop": {**STOP, "where": "", "snow": {"event": False}}, "now": int(time.time()), "live_age": None,
          "departures": [], "alerts": [], "ended": "2026-12-19"}
os.makedirs("shots", exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, service_workers="block")
    ctx.add_init_script(f"localStorage.setItem('yeg.stops', {json.dumps(json.dumps([STOP]))})")
    ctx.route("**/api/stops/yrk*/departures*", lambda r: r.fulfill(json=ANSWER))
    ctx.route("**/api/stops/yrk*/timetable*", lambda r: r.fulfill(json={"stop": STOP, "from": ANSWER["now"], "to": ANSWER["now"] + 108000, "rows": []}))
    page = ctx.new_page()
    page.goto(SITE, wait_until="networkidle")
    page.wait_for_timeout(1500)
    page.screenshot(path="shots/ended.png")
    card = page.locator("#stops section.stop").inner_text()
    under = page.locator("#updated").inner_text()
    b.close()

fail = []
if "ended Dec 19" not in card:
    fail.append(f"card does not say the timetable ended: {card!r}")
if "next 3 hours" in card:
    fail.append("card still promises buses later")
if under:
    fail.append(f"line under the card still talks about times: {under!r}")
print("\n".join("FAIL: " + f for f in fail) or "PASS")
sys.exit(1 if fail else 0)
