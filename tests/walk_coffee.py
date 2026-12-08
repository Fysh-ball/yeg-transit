"""Phone-size walk on the LIVE site: every coffee link (home footer, Settings, About) go to the studio's Ko-fi page.
Run on Opportunity, never the laptop: rig run canada-bus walk -- ssh -n user@100.64.0.9 'cd ~/yeg-walk && venv/bin/python tests/walk_coffee.py'"""
import os, sys
from playwright.sync_api import sync_playwright

SITE = os.environ.get("SITE", "https://canadabus.org")
WANT = "https://ko-fi.com/littlelanternlabs"
os.makedirs("shots", exist_ok=True)
fail = []

with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    for path, name in (("/", "home"), ("/about.html", "about")):
        page.goto(SITE + path, wait_until="networkidle")
        link = page.get_by_role("link", name="coffee")
        link.scroll_into_view_if_needed(timeout=10000)
        href = link.get_attribute("href")
        page.screenshot(path=f"shots/coffee-{name}.png")
        print(name, href)
        if href != WANT:
            fail.append(f"{name}: coffee link is {href}")
        every = page.eval_on_selector_all('a[href*="ko-fi.com"]', "els => els.map(e => e.getAttribute('href'))")
        if any(h != WANT for h in every):
            fail.append(f"{name}: a ko-fi link on the page is old: {every}")
    page.goto(SITE, wait_until="networkidle")
    page.click("#prefs-btn")
    link = page.locator('.links a[href*="ko-fi.com"]')
    link.scroll_into_view_if_needed(timeout=10000)
    page.screenshot(path="shots/coffee-settings.png")
    print("settings", link.get_attribute("href"))
    if link.get_attribute("href") != WANT:
        fail.append("settings: coffee link is old")
    b.close()

print("\n".join("FAIL: " + f for f in fail) or "PASS")
sys.exit(1 if fail else 0)
