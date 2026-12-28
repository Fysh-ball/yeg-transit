"""The pages at /city/<name>, over HTTP, from a tiny timetable: a timetable-only city never says live, and each page has its
own title and facts."""
import http.client, os, re, tempfile, threading, unittest
from unittest import mock

from test_calgary import FILES, app, build

ROUTES = {**FILES,
          "routes.txt": "route_id,route_short_name,route_long_name\n1,1,Bowness/Forest Lawn\n2,002,Night <Owl>\n",
          "trips.txt": "route_id,service_id,trip_id,trip_headsign\n1,WK,t1,FOREST LAWN\n2,WK,t2,OWL\n2,WK,t3,OWL\n",
          "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\nt1,08:00:00,08:00:00,6451,1\n"
                            "t1,08:10:00,08:10:00,112,2\nt2,09:00:00,09:00:00,112,1\nt3,10:00:00,10:00:00,112,1\n"}


class CityPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = tempfile.TemporaryDirectory()
        cls.addClassCleanup(d.cleanup)
        for p in (mock.patch.object(app, "CITIES", set(app.FEEDS)), mock.patch.object(app, "DB", os.path.join(d.name, "yeg.db")),
                  mock.patch.object(app, "city_db", lambda c: app.DB if c == "yeg" else os.path.join(d.name, "city.db")), mock.patch.object(app, "CITY_PAGES", {})):
            p.start(); cls.addClassCleanup(p.stop)
        z = os.path.join(d.name, "z.zip")
        build(z)
        app.import_gtfs(z, app.DB)
        with mock.patch.dict(FILES, ROUTES):
            build(z)
        app.import_gtfs(z, app.city_db("yyz"))
        srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(srv.server_close); cls.addClassCleanup(srv.shutdown)
        cls.port = srv.server_port

    def get(self, path, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        c.request(method, path)
        r = c.getresponse()
        return r.status, r.read().decode(), r

    def page(self, name):
        status, body, _ = self.get("/city/" + app.city_slug(name))
        self.assertEqual(status, 200, name)
        return body

    def test_a_timetable_only_city_never_says_live(self):
        for f in app.FEEDS.values():
            says = re.findall(r"\b(?:live|real.?time|gps)\b", self.page(f["name"]), re.I)
            self.assertEqual(bool(says), f["live"], f["name"])
        self.assertIn("Timetable only.", self.page("Toronto"))
        self.assertIn("Live times.", self.page("Edmonton"))

    def test_every_page_has_its_own_title_description_and_address(self):
        names = ["Edmonton"] + [f["name"] for f in app.FEEDS.values()]
        pages = [self.page(n) for n in names]
        for pattern in (r"<title>(.*?)</title>", r'name="description" content="(.*?)"', r'rel="canonical" href="(.*?)"', r'href="(/\?city=\w+)"'):
            self.assertEqual(len({re.search(pattern, p)[1] for p in pages}), len(names), pattern)

    def test_facts_come_from_the_citys_own_timetable(self):
        toronto, edmonton = self.page("Toronto"), self.page("Edmonton")
        self.assertIn("TTC: 2 stops and 2 routes.", toronto)
        self.assertIn("Edmonton Transit Service (ETS): 2 stops and 1 route.", edmonton)
        self.assertIn("<li><b>2</b> Night &lt;Owl&gt;</li><li><b>1</b> Bowness/Forest Lawn</li>", toronto)  # most trips first
        self.assertIn("Downtown West Kerby Station (stop 112): 1, 2.", toronto)
        self.assertIn(app.FEEDS["yyz"]["credit"].replace("&", "&amp;"), toronto)

    def test_the_timetables_days_are_told(self):
        facts = {"stops": 1, "routes": 1, "main": [("1", "A")], "first": "20261109", "last": "20261121", "hub": ("Main St", "1", "1")}
        said = lambda today: app.city_html("yrk", app.FEEDS["yrk"], facts, "Credit.", today)
        self.assertIn("starts on 9 November 2026 and runs to 21 November 2026", said("20261108"))
        self.assertIn("runs to 21 November 2026", said("20261121"))
        self.assertIn("ended on 21 November 2026, so the app shows no times for York Region now", said("20261122"))

    def test_unknown_and_unserved_cities_are_not_found(self):
        self.assertEqual(self.get("/city/atlantis")[0], 404)
        self.assertEqual(self.get("/city/")[0], 404)
        with mock.patch.object(app, "CITIES", {"cgy"}):
            self.assertEqual(self.get("/city/toronto")[0], 404)
            self.assertEqual(self.get("/city/calgary")[0], 200)

    def test_head_has_headers_and_no_body(self):
        status, body, r = self.get("/city/calgary", "HEAD")
        self.assertEqual((status, body, r.getheader("Content-Type")), (200, "", "text/html; charset=utf-8"))


if __name__ == "__main__":
    unittest.main()
