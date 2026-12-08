"""Phone-size walk on the LIVE site: a Calgary rider with City Hall saved sees the next route 10 soon, not tomorrow.
Run on Opportunity, never the laptop: rig run canada-bus walk -- ssh -n user@100.64.0.9 'cd ~/yeg-walk && venv/bin/python tests/walk_calgary.py <label>'
Exit 1 if a live bus due within 3 h by the timetable is shown more than 3 h away (or if the check has nothing to judge)."""
import json, os, sys
from playwright.sync_api import sync_playwright

label = sys.argv[1] if len(sys.argv) > 1 else "after"
SITE = os.environ.get("SITE", "https://canadabus.org")
STOP = {"id": "cgy:5251", "code": "5251", "name": "City Hall LRT Station (NB Macleod TR @ 7 AV SE)", "lat": 51.046471, "lon": -114.057949}
os.makedirs("shots", exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, timezone_id="America/Edmonton")
    page.add_init_script(f"localStorage.setItem('yeg.stops', {json.dumps(json.dumps([STOP]))});"
                         "localStorage.setItem('yeg.city','cgy'); localStorage.setItem('yeg.cityset','1'); localStorage.setItem('yeg.tips','1');")
    for look in range(3):  # the server polls Calgary only when asked, so the first look after a quiet spell has no live times
        with page.expect_response(lambda r: "5251/departures" in r.url, timeout=45000) as got:
            page.goto(SITE, wait_until="domcontentloaded")
        d = got.value.json()
        if any(x["live"] for x in d["departures"]):
            break
        page.wait_for_timeout(35000)
    page.wait_for_timeout(2500)
    page.screenshot(path=f"shots/{label}-calgary.png")
    b.close()

live = [x for x in d["departures"] if x["live"]]
late = [x for x in live if x["time"] - x["sched"] > 3 * 3600]
print(f"{len(d['departures'])} departures, {len(live)} live, {len(late)} shown over 3 h later than the timetable")
for x in d["departures"][:8]:
    print(f"  {x['route']} live={x['live']} due in {(x['time'] - d['now']) // 60} min (timetable {(x['sched'] - d['now']) // 60})")
if not live:
    print("FAIL: no live departure to judge"); sys.exit(1)
print("FAIL" if late else "PASS")
sys.exit(1 if late else 0)
