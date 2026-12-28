import json, os, re, unittest

from test_next_stop import app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as f:
        return f.read()


def with_slugs(names):
    return {(n, app.city_slug(n)) for n in names}


class Found(unittest.TestCase):
    """What search engines and AI assistants read must match the cities the site serves."""

    def setUp(self):
        with open(os.path.join(ROOT, "server", "feeds.json"), encoding="utf-8") as f:
            served = [c for c in json.load(f)["cities"].values() if not c.get("hold")]
        self.live = {"Edmonton"} | {c["name"] for c in served if c["live"]}
        self.timetable = {c["name"] for c in served if not c["live"]}

    def test_llms_txt_lists_every_city_under_the_right_heading(self):
        parts = dict(re.findall(r"^## (.+?)\n(.*?)(?=^## |\Z)", read("llms.txt"), re.M | re.S))
        links = lambda heading: set(re.findall(r"^- \[(.+?)\]\(https://canadabus\.org/city/([^)]+)\): ", parts[heading], re.M))
        self.assertEqual(links("Cities with live times"), with_slugs(self.live))
        self.assertEqual(links("Cities with timetables only"), with_slugs(self.timetable))

    def test_about_page_lists_every_city_under_the_right_heading(self):
        for list_id, want in (("live-cities", self.live), ("timetable-cities", self.timetable)):
            block = re.search(rf'<ul id="{list_id}">(.*?)</ul>', read("about.html"), re.S)[1]
            got = {(name.replace("&amp;", "&"), slug) for slug, name in re.findall(r'<a href="city/([^"]+)">(.*?)</a>', block)}
            self.assertEqual(got, with_slugs(want))

    def test_sitemap_has_every_city_page(self):
        got = re.findall(r"<loc>https://canadabus\.org/city/([^<]+)</loc>", read("sitemap.xml"))
        self.assertEqual(sorted(got), sorted(slug for _, slug in with_slugs(self.live | self.timetable)))

    def test_no_ads_tag(self):
        self.assertFalse(os.path.exists(os.path.join(WEB, "ads.txt")))
        self.assertNotIn("adsense", read("index.html"))

    def test_search_readers_are_named_and_kept_off_the_api(self):
        groups = [g for g in read("robots.txt").split("\n\n") if "User-agent:" in g]
        for bot in ("OAI-SearchBot", "ChatGPT-User", "Claude-SearchBot", "Claude-User", "PerplexityBot", "Perplexity-User"):
            group = [g for g in groups if f"User-agent: {bot}\n" in g]
            self.assertEqual(len(group), 1, bot)
            self.assertIn("Allow: /\n", group[0] + "\n")
            self.assertIn("Disallow: /api/", group[0])


if __name__ == "__main__":
    unittest.main()
