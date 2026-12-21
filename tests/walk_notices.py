"""Phone-size walk on the LIVE page: one stop named in today's BC and Calgary notice feeds shows the agency's own words, beside the feed's text.
Run on the test PC, never the laptop: venv/bin/python tests/walk_notices.py <city:stop> ...
SITE=http://... walks another copy, under the public address (bus.fysh.site sends browsers there). Shots land in shots/notice-<city>-<stop>.png; exit 1 if a card misses the notice the API sent."""
import json, os, sys
from playwright.sync_api import sync_playwright

LIVE = "https://canadabus.org"
SITE = os.environ.get("SITE", LIVE)
os.makedirs("shots", exist_ok=True)
fail = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for sid in sys.argv[1:]:
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, service_workers="block")
        page = ctx.new_page()
        d = page.request.get(f"{SITE}/api/stops/{sid}/departures?n=30").json()
        stop = {k: d["stop"][k] for k in ("id", "code", "name", "lat", "lon")}
        ctx.add_init_script(f"localStorage.setItem('yeg.stops', {json.dumps(json.dumps([stop]))})")
        if SITE != LIVE:
            ctx.route(LIVE + "/**", lambda r: r.fulfill(response=r.fetch(url=r.request.url.replace(LIVE, SITE, 1))))
        page.goto(LIVE, wait_until="networkidle")
        page.wait_for_selector("#stops .alert, #stops .lead, #stops .note", timeout=15000)
        shot = "shots/notice-" + sid.replace(":", "-")
        print(sid, page.locator("#version").text_content(), "from", SITE)
        page.screenshot(path=shot + ".png")
        if not d["alerts"]:
            fail.append(f"{sid}: the API has no notice")
        for s in page.locator("#stops .alert summary").all():
            s.click()
        page.evaluate("renderAll()")
        page.wait_for_timeout(1500)
        page.screenshot(path=shot + "-open.png", full_page=True)
        card = " ".join(page.locator("#stops section.stop").inner_text().split())
        for a in d["alerts"]:
            for words in (a["head"], a["text"]):
                if " ".join(words.split()) not in card:
                    fail.append(f"{sid}: card lacks {words[:60]!r}")
        if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
            fail.append(f"{sid}: page scrolls sideways")
    b.close()
print("\n".join("FAIL: " + f for f in fail) or "PASS")
sys.exit(1 if fail else 0)
