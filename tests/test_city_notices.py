"""Closed-stop and detour notices in BC and Calgary, from real feed entries saved 2026-12-21 (tests/samples)."""
import os, sqlite3, tempfile, threading, time, unittest
from unittest import mock

from google.transit import gtfs_realtime_pb2 as g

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

    def ask(self, city, stop):
        return app.city_route(city, self.db, ["stops", f"{city}:{stop}", "departures"], {})[0]

    def alerts(self, city, stop):
        return self.ask(city, stop)["alerts"]

    def bus(self, trip, route, stop, minutes):
        """A scheduled bus, minutes after now."""
        tz = app.ZoneInfo("America/Vancouver") if stop == "100995" else app.TZ
        midnight = next(base for day, base in app.service_days(app.datetime.fromtimestamp(self.now, tz), tz) if day == "20261221")
        self.db.execute("INSERT OR IGNORE INTO service_dates VALUES('MON','20261221')")
        self.db.execute("INSERT OR IGNORE INTO routes(route_id, short) VALUES(?,?)", (route, route.split("-")[0]))
        self.db.execute("INSERT INTO trips(trip_id, route_id, service_id, headsign) VALUES(?,?,'MON','')", (trip, route))
        self.db.execute("INSERT INTO stop_times(trip_id, stop_id, dep, seq) VALUES(?,?,?,1)", (trip, stop, self.now + minutes * 60 - midnight))

    def buses(self, city, stop):
        """(trips that run, trips marked closed)"""
        d = self.ask(city, stop)
        self.assertTrue(all(x["closed"] and not x["live"] for x in d["closed"]), d["closed"])
        return [x["trip"] for x in d["departures"]], [x["trip"] for x in d["closed"]]

    def notice(self, effect, *informed, until=0, text="", periods=()):
        """The feed is one made-up notice about (route, stop, trip), any of them None."""
        f = g.FeedMessage(); f.header.gtfs_realtime_version = "2.0"; f.header.timestamp = self.now
        a = f.entity.add(id="1").alert
        a.effect = g.Alert.Effect.Value(effect)
        for start, end in periods or [(0, until)]:
            a.active_period.add(start=start, end=end)
        for route, stop, trip in informed:
            i = a.informed_entity.add()
            if route: i.route_id = route
            if stop: i.stop_id = stop
            if trip: i.trip.trip_id = trip
        if text:
            a.description_text.translation.add(text=text)
        self.answer = lambda url: f.SerializeToString()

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

    def test_a_closed_bc_stop_marks_its_buses_and_leaves_none_to_catch(self):
        self.bus("a", "27-VIC", "100995", 20); self.bus("b", "28-VIC", "100995", 40)
        self.assertEqual(self.buses("yyj", "100995"), ([], ["a", "b"]))

    def test_a_closed_calgary_stop_marks_only_the_routes_named(self):
        self.bus("a", "74-20800", "4127", 20); self.bus("b", "722-20800", "4127", 40)
        self.db.execute("UPDATE routes SET route_id='74' WHERE short='74'")  # today's timetable has no suffix
        self.db.execute("UPDATE trips SET route_id='74' WHERE trip_id='a'")
        self.assertEqual(self.buses("cgy", "4127"), (["b"], ["a"]))

    def test_a_route_goes_with_its_own_stop_in_a_notice_about_several(self):
        self.notice("NO_SERVICE", ("6-VIC", "100995", None), ("7-VIC", "4127", None))
        self.bus("a", "6-VIC", "100995", 20); self.bus("b", "7-VIC", "100995", 40)
        self.assertEqual(self.buses("yyj", "100995"), (["b"], ["a"]))

    def test_a_notice_about_one_trip_marks_that_trip_alone(self):
        self.notice("NO_SERVICE", (None, "100995", "a"), text="CANCELLED")
        self.bus("a", "8-VIC", "100995", 20); self.bus("b", "8-VIC", "100995", 40)
        self.assertEqual(self.buses("yyj", "100995"), (["b"], ["a"]))

    def test_a_notice_that_does_not_close_the_stop_marks_nothing(self):
        self.bus("a", "3-COW", "100995", 20); self.bus("b", "74", "4127", 20)
        for effect in ("DETOUR", "STOP_MOVED", "OTHER_EFFECT", "ACCESSIBILITY_ISSUE"):
            with self.subTest(effect=effect):
                app.BCALERTS.__init__(); app.BCT_ALERTS.at = 0
                self.notice(effect, ("3-COW", "100995", None), text="Detour in effect.")
                self.assertEqual(len(self.alerts("yyj", "100995")), 1)
                self.assertEqual(self.buses("yyj", "100995"), (["a"], []))
        self.notice("UNKNOWN_EFFECT", ("74", "4127", None), text="<p>Snow detour.</p><p>Stops temporarily closed:</p><p>Northbound: #4126</p>"
                                                                "<p>Please use the following stops in lieu:</p><p>- #4127</p>")
        self.assertEqual(len(self.alerts("cgy", "4127")), 1)
        self.assertEqual(self.buses("cgy", "4127"), (["b"], []))

    def test_calgary_closure_for_some_hours_of_the_day_marks_nothing(self):
        # Stop 5941, 2026-12-21: one period to December 31, and only the words say the stop is shut 9 to 3
        self.notice("UNKNOWN_EFFECT", ("5", "4127", None), text="<p>Route 5 will have stop closures.</p><p>Daily closures will occur between 9 a.m. and 3 p.m..</p>"
                                                               "<p>The following stops will be temporarily closed:</p><p>- NB Edmonton TR @ 1 AV NE (#4127)</p>")
        self.bus("a", "5", "4127", 20)
        self.assertEqual(self.buses("cgy", "4127"), (["a"], []))

    def test_a_stop_without_a_notice_marks_nothing(self):
        self.bus("a", "74", "112", 20)
        self.assertEqual(self.buses("cgy", "112"), (["a"], []))

    def test_a_bus_due_after_the_notice_ends_stays_normal(self):
        self.bus("a", "6-VIC", "100995", 20); self.bus("b", "6-VIC", "100995", 40)
        self.notice("NO_SERVICE", ("6-VIC", "100995", None), until=self.now + 1800)
        self.assertEqual(self.buses("yyj", "100995"), (["b"], ["a"]))

    def test_back_to_back_periods_count_as_one_closure(self):
        self.bus("a", "3-COM", "100995", 20); self.bus("b", "3-COM", "100995", 40)
        self.notice("NO_SERVICE", ("3-COM", "100995", None), periods=((0, self.now + 1800), (self.now + 1800, self.now + 9000)))
        self.assertEqual(self.buses("yyj", "100995"), ([], ["a", "b"]))

    def test_a_bus_the_live_feed_skips_at_a_closed_stop_is_marked_not_hidden(self):
        self.bus("a", "27-VIC", "100995", 20); self.bus("b", "74", "112", 20)
        live = app.CgyLive()
        live.refresh = lambda: None
        live.ts, live.trips = self.now, {"a": {"100995": None}, "b": {"112": None}}
        with mock.patch.object(app, "city_live", lambda c: (live, app.NOLIVE)):
            self.assertEqual(self.buses("yyj", "100995"), ([], ["a"]))
            self.assertEqual(self.buses("cgy", "112"), ([], []))  # no notice: the bus only passes this stop by
