"""Phone-size walk: no wall of text on the main screens, licences one tap away (owner 2026-12-01).
Run on Opportunity, never the laptop: rig run canada-bus walk -- ssh -n user@100.64.0.9 'cd ~/yeg-walk && venv/bin/python tests/walk_text.py <label>'
Serves web/ itself and stubs /api, so it needs no server. Shots land in shots/<label>-*.png; exit 1 if a check fails."""
import http.server, json, os, sys, threading, functools
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
label = sys.argv[1] if len(sys.argv) > 1 else "after"
MAX_HOME, MAX_DOC = 3, 4  # lines a visible paragraph may take at 390 px wide ("a line or two" plus slack for a wrapped word)
feeds = json.load(open(os.path.join(ROOT, "server", "feeds.json"), encoding="utf-8"))["cities"]
cs = [c for c, f in feeds.items() if not f.get("hold")]
CITIES = {"cities": ["yeg"] + cs, "info": {c: {**{k: feeds[c][k] for k in ("name", "agency", "box", "centre", "live")},
          "credit": feeds[c]["credit"].replace("{updated}", "2026-11-30"), "rt": "rt" in feeds[c]} for c in cs}}

class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=os.path.join(ROOT, "web")))
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"

def api(route):
    path = route.request.url.split("/api/")[1].split("?")[0]
    body = CITIES if path == "cities" else {"sha": "walk"} if path == "version" else []
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

# every visible text block's line count: height / line-height
LINES = """() => [...document.querySelectorAll('p, li, summary, .hint')].filter(e => e.offsetParent && !e.closest('[hidden], .links, .sources, #credits'))
  .map(e => { const s = getComputedStyle(e), lh = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.4;
    return {t: e.textContent.trim().slice(0, 50), n: Math.round(e.getBoundingClientRect().height / lh)}; })"""
bad = []
def check(page, name, limit):
    page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")  # the opened text must be short too (licence lines are exempt: mandated verbatim)
    for b in page.evaluate(LINES):
        if b["n"] > limit: bad.append(f"{name}: {b['n']} lines: {b['t']!r}")

with sync_playwright() as p:
    br = p.chromium.launch()
    ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    ctx.route("**/api/**", api)
    pg = ctx.new_page()
    shot = lambda n, full=True: pg.screenshot(path=os.path.join(ROOT, "shots", f"{label}-{n}.png"), full_page=full)
    os.makedirs(os.path.join(ROOT, "shots"), exist_ok=True)

    pg.goto(base + "/"); pg.wait_for_timeout(800)
    shot("home"); check(pg, "home", MAX_HOME)
    # licences one tap away: tap the link, every served city's credit line is then visible and whole
    pg.goto(base + "/"); pg.wait_for_timeout(800)  # check() opened every <details>: start again from closed
    t = pg.locator("footer .sources summary")
    if t.count(): t.click(); pg.wait_for_timeout(300)
    else: bad.append("no 'Data sources' link on home")
    shot("home-sources")
    txt = pg.inner_text("body")
    for c in cs:
        line = CITIES["info"][c]["credit"]
        if line not in " ".join(txt.split()): bad.append(f"licence missing after one tap: {c}")
    if "Open Government Licence" not in txt or "City of Edmonton" not in txt: bad.append("Edmonton licence missing after one tap")

    pg.goto(base + "/"); pg.wait_for_timeout(500)
    pg.click("#prefs-btn"); pg.wait_for_timeout(400)
    shot("settings"); check(pg, "settings", MAX_HOME)
    link = pg.locator("#get-app")  # the app download: visible in Settings, and its file is the one latest.json describes
    if not link.is_visible(): bad.append("no 'Get the Android app' link in settings")
    else:
        import hashlib, urllib.request
        got = urllib.request.urlopen(base + "/" + link.get_attribute("href"), timeout=10).read()
        want = json.load(open(os.path.join(ROOT, "web", "app", "latest.json")))["sha256"]
        if hashlib.sha256(got).hexdigest() != want: bad.append("app download does not match latest.json sha256")
        link.scroll_into_view_if_needed(); shot("settings-app-link")
    for page_ in ("about.html", "guide.html"):  # privacy.html is legal text: left as is, owner to say
        pg.goto(base + "/" + page_); pg.wait_for_timeout(500)
        shot(page_.split(".")[0]); check(pg, page_, MAX_DOC)
    br.close()
print("\n".join(bad) or "walk ok")
sys.exit(1 if bad else 0)
