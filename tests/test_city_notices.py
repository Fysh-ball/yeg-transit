"""Closed-stop and detour notices in BC and Calgary, from real feed entries saved 2026-12-21 (tests/samples)."""
import os, sqlite3, tempfile, threading, time, unittest
from unittest import mock

from test_calgary import build
from test_next_stop import app

SAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")
NOW = 1797892800  # 2026-12-21 16:40 in Calgary, a minute after the samples were fetched


def sample(agency):
    with open(os.path.join(SAMPLES, f"alerts-{agency}-2026-12-21.pb"), "rb") as f:
        return f.read()


class CityNotices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, db = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "c.db")
        build(zp)
        app.import_gtfs(zp, db)
        self.db = sqlite3.connect(db)
        self.addCleanup(self.db.close)
        for sid in ("4127", "109983", "100995", "111364"):
            self.db.execute("INSERT INTO stops(stop_id, code, name, lat, lon) VALUES(?,?,?,51,-114)", (sid, sid, sid))
        self.db.execute("INSERT INTO routes(route_id, short) VALUES('30-NAN', '30')")
        self.now, self.asked = NOW, []
        self.answer = lambda url: sample("cgy" if "calgary" in url else "bct")
        for p in (mock.patch.object(app.time, "time", lambda: self.now),
                  mock.patch.object(app, "city_live", lambda c: (app.NOLIVE, app.NOLIVE)),
                  mock.patch.object(app, "CGYALERTS", app.CgyAlerts()), mock.patch.object(app, "BCALERTS", app.BcAlerts()),
                  mock.patch.object(app, "CALGARY_ALERTS", app.Host("cgy", 300, 300)),
                  mock.patch.object(app, "BCT_ALERTS", app.Host("bct", 300, 300)),
                  mock.patch.object(app.Host, "get_bytes", lambda host, url, t: host._get(url, t, lambda r: r)),
                  mock.patch.object(app, "fetch", self.fetch)):
            p.start(); self.addCleanup(p.stop)

    def fetch(self, url, timeout, headers=None):
        self.asked.append(url)
        return mock.MagicMock(__enter__=lambda s: self.answer(url), __exit__=lambda *a: False)

    def alerts(self, city, stop):
        return app.city_route(city, self.db, ["stops", f"{city}:{stop}", "departures"], {})[0]["alerts"]

    def test_bc_named_stop_shows_the_agencys_words(self):
        [a] = self.alerts("ycd", "109983")
        self.assertEqual(a["head"], "STOP CLOSURE")
        self.assertEqual(a["text"], "The bus stop located at Hospital Commons on Dufferin Crescent will be closed due to construction. "
                                    "Please use temporary bus stop on Boundary Avenue by the Rehabilitation parking lot.")
        self.assertEqual((a["routes"], a["until"], a["use"]), (["30"], 0, []))

    def test_calgary_text_is_plain_and_its_first_line_is_the_title(self):
        [a] = self.alerts("cgy", "4127")
        self.assertEqual(a["head"], "Due to current weather conditions, we are unable to serve Tuscany Ravine Road N.W.")
        self.assertTrue(a["text"].startswith("Stops temporarily closed:\nNorthbound: #4127, #4126 and #4125\n"), a["text"])
        self.assertIn("\n- West on Tuscany Drive N.W.\n", a["text"])
        self.assertNotIn("<", a["text"])
        self.assertEqual((a["routes"], a["until"], a["use"]), (["74"], 1798091940, []))

    def test_bc_no_service_mark_without_words(self):
        self.assertEqual([(a["head"], a["text"]) for a in self.alerts("yyj", "100995")], [("No service at this stop", "")])

    def test_other_stops_and_other_cities_show_nothing(self):
        self.assertEqual(self.alerts("cgy", "112"), [])
        self.assertEqual(self.alerts("ycd", "6451"), [])
        self.asked.clear()
        self.assertEqual(self.alerts("yqf", "109983"), [])
        self.assertEqual(self.asked, [])

    def test_not_started_and_ended_notices_stay_hidden(self):
        self.assertEqual(self.alerts("ycd", "111364"), [])  # January 5th only
        self.now = 1798091940 + 1
        self.assertEqual(self.alerts("cgy", "4127"), [])

    def test_a_notice_that_ends_while_held_goes_even_if_the_feed_is_down(self):
        self.assertEqual(len(self.alerts("cgy", "4127")), 1)
        def down(url): raise OSError("down")
        self.answer, self.now = down, 1798091940 + 1
        self.assertEqual(self.alerts("cgy", "4127"), [])

    def test_a_notice_outlives_a_failed_poll(self):
        self.assertEqual(len(self.alerts("cgy", "4127")), 1)
        def down(url): raise OSError("down")
        self.answer, self.now = down, NOW + 3600
        self.assertEqual(len(self.alerts("cgy", "4127")), 1)

    def test_one_ask_per_five_minutes_shared_by_all_bc_towns(self):
        for self.now in range(NOW, NOW + 300, 50):
            self.alerts("ycd", "109983"); self.alerts("yyj", "100995")
        self.assertEqual(self.asked, ["https://bct.tmix.se/gtfs-realtime/alerts.pb"])
        self.now = NOW + 1000
        self.alerts("ycd", "109983")
        self.assertEqual(len(self.asked), 2)

    def test_a_hanging_feed_does_not_hold_the_times_past_the_edges_four_seconds(self):
        go = threading.Event(); self.addCleanup(go.set)
        self.answer = lambda url: go.wait(10) and sample("bct")
        t = time.monotonic()
        self.assertEqual(self.alerts("ycd", "109983"), [])
        self.assertLess(time.monotonic() - t, 3.5)
