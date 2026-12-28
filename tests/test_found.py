import json, os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as f:
        return f.read()


class Found(unittest.TestCase):
    """What search engines and AI assistants read must match the cities the site serves."""

    def setUp(self):
        with open(os.path.join(ROOT, "server", "feeds.json"), encoding="utf-8") as f:
            served = [c for c in json.load(f)["cities"].values() if not c.get("hold")]
        self.live = {"Edmonton"} | {c["name"] for c in served if c["live"]}
        self.timetable = {c["name"] for c in served if not c["live"]}

    def test_llms_txt_lists_every_city_under_the_right_heading(self):
        parts = dict(re.findall(r"^## (.+?)\n(.*?)(?=^## |\Z)", read("llms.txt"), re.M | re.S))
        names = lambda heading: set(re.findall(r"^- ([^:\n]+):", parts[heading], re.M))
        self.assertEqual(names("Cities with live times"), self.live)
        self.assertEqual(names("Cities with timetables only"), self.timetable)

    def test_about_page_lists_every_city_under_the_right_heading(self):
        for list_id, want in (("live-cities", self.live), ("timetable-cities", self.timetable)):
            block = re.search(rf'<ul id="{list_id}">(.*?)</ul>', read("about.html"), re.S)[1]
            got = {n.strip() for li in re.findall(r"<li><b>.*?</b>(.*?)</li>", block) for n in li.replace("&amp;", "&").rstrip(".").split(",")}
            self.assertEqual(got, want)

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
