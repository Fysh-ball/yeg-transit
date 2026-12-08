"""Phone-size walk on the LIVE site: a first-time rider standing in a city adds the closest stop and sees its times.
Run on Opportunity, never the laptop: rig run canada-bus walk -- ssh -n user@100.64.0.9 'cd ~/yeg-walk && venv/bin/python tests/walk_city.py ywg 49.8955 -97.1385'
Exit 1 unless the stop list and the saved card belong to that city, the card has a departure, and its credit is under Data sources."""
import os, sys
from playwright.sync_api import sync_playwright

code, lat, lon = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
SITE = os.environ.get("SITE", "https://canadabus.org")
os.makedirs("shots", exist_ok=True)
fail = []

with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, timezone_id="America/Winnipeg",
                      geolocation={"latitude": lat, "longitude": lon}, permissions=["geolocation"])
    page.goto(SITE, wait_until="networkidle")
    info = page.evaluate("fetch('/api/cities').then(r => r.json())")["info"].get(code)
    if not info:
        page.screenshot(path=f"shots/{code}-card.png")
        print(f"FAIL: {code} is not served"); sys.exit(1)
    page.click("#ob-near")  # a first visit: "Near me now"
    add = page.locator("#results [data-add]").first
    add.wait_for(timeout=20000)
    stop = add.get_attribute("data-add")
    page.screenshot(path=f"shots/{code}-near.png")
    if f'"id":"{code}:' not in stop:
        fail.append(f"closest stop is not a {code} stop: {stop}")
    with page.expect_response(lambda r: "/departures" in r.url, timeout=30000) as got:
        add.click()
    deps = got.value.json().get("departures", [])
    done = page.get_by_role("button", name="Show my bus")
    for _ in range(4):  # the setup questions: routes, walk, what the stop is for
        page.wait_for_timeout(1000)
        if done.is_visible():
            done.click()
            break
        page.locator('[data-wiz="1"], [data-wiz-group=""], [data-walk="0"]').first.click()
    page.wait_for_timeout(2500)
    page.screenshot(path=f"shots/{code}-card.png")
    print("stop", stop[:120], "|", len(deps), "departures")
    if not deps:
        fail.append("no departures on the card")
    note = page.locator("#updated").inner_text()
    if code == "ywg" and "publish live times" in note:  # Winnipeg Transit does publish them, in a service we don't read yet
        fail.append(f"wrong claim under the card: {note}")
    sources = page.locator(".sources li").all_text_contents()
    if info["credit"] not in sources:
        fail.append(f"credit line missing under Data sources: {info['credit']}")
    b.close()

print("\n".join("FAIL: " + f for f in fail) or "PASS")
sys.exit(1 if fail else 0)
