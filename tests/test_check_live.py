"""check_live pages a wrong time once per stop and route per 6 h, and a site that doesn't answer as unreachable."""
import io, json, os, sys, tempfile, time, unittest, urllib.error
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
try:
    import check_live
except ModuleNotFoundError as e:  # the server image's test gate has no scripts/: check_live runs on the laptop
    raise unittest.SkipTest(f"scripts/check_live.py not here ({e})")
from google.transit import gtfs_realtime_pb2

NOW = 1_800_000_000


def empty():
    f = gtfs_realtime_pb2.FeedMessage()
    f.header.gtfs_realtime_version = "2.0"
    return f


def ets_feed(at=45, delay=2, bus=""):  # ETS's time at stop 1407 and its delay there, in minutes; the timetable says 43
    f = empty()
    tu = f.entity.add(id="1").trip_update
    tu.trip.trip_id, tu.vehicle.id = "T1", bus
    s = tu.stop_time_update.add(stop_sequence=5, stop_id="1407")
    s.departure.time, s.departure.delay = NOW + at * 60, delay * 60
    return f.SerializeToString()


def gps(metres_north, trip="T1", bus="3135"):  # a bus on `trip`, a fresh fix due north of the stop
    f = empty()
    v = f.entity.add(id="1").vehicle
    v.trip.trip_id, v.vehicle.id, v.timestamp = trip, bus, NOW
    v.position.latitude, v.position.longitude = 53.5 + metres_north / 111000, -113.5
    return f.SerializeToString()


def site(shows, live_age=10):  # the site's answer for stop 1407: route 002 at `shows` minutes, timetable says 43
    return json.dumps({"now": NOW, "live_age": live_age, "stop": {"lat": 53.5, "lon": -113.5}, "departures": [
        {"trip": "T1", "route": "002", "live": True, "time": NOW + shows * 60, "sched": NOW + 43 * 60}]}).encode()


def city_answers(code, buses, age, live_age):
    b = "https://canadabus.org/api/"
    v = json.dumps({"now": NOW, "age": age, "buses": [[51.0, -114.0, 0, "10", "x", "t"]] * buses}).encode()
    d = json.dumps({"now": NOW, "live_age": live_age, "departures": []}).encode()
    # three each: a fault gets a second and a third look
    return {b + f"vehicles?city={code}": [v, v, v], b + f"stops/{check_live.CITIES[code]['stop']}/departures": [d, d, d]}


def calgary(cities=("yeg", "cgy", "yyj"), buses=1, age=20, live_age=30):  # the city list and Calgary's two answers, healthy by default
    return {"https://canadabus.org/api/cities": [json.dumps({"cities": list(cities)}).encode()],
            **city_answers("cgy", buses, age, live_age)}


def bc(buses=1, age=20, live_age=30):
    return city_answers("yyj", buses, age, live_age)


def fake_urlopen(answers):
    """answers: url -> list of bytes or exceptions, one per fetch."""
    def urlopen(req, timeout):
        a = answers[req.full_url.split("?n=")[0]].pop(0)
        if isinstance(a, Exception):
            raise a
        return io.BytesIO(a)
    return urlopen


class CheckLive(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for p in (mock.patch.object(check_live, "STATE", os.path.join(d.name, "paged.json")),
                  mock.patch.object(check_live, "HELD_AT", os.path.join(d.name, "held.json")),
                  mock.patch.object(check_live, "HOSTS", os.path.join(d.name, "hosts.json")),
                  mock.patch.object(check_live.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def run_check(self, answers, *argv):
        out = io.StringIO()
        with mock.patch.object(check_live.urllib.request, "urlopen", fake_urlopen(answers)), redirect_stdout(out):
            return check_live.main(list(argv)), out.getvalue()

    def answers(self, *site_answers, ets=None, vp=None, cgy=None, yyj=None):
        return {check_live.RT_URL: [ets or ets_feed()], check_live.VP_URL: [vp or empty().SerializeToString()],
                "https://canadabus.org/api/stops/1407/departures": list(site_answers), **(cgy or calgary()), **(yyj or bc())}

    def test_a_right_time_passes(self):
        self.assertEqual(self.run_check(self.answers(site(45)))[0], 0)

    def test_a_wrong_time_fails(self):  # 1407/002 on 2026-10-24: showed 12 min, ETS said 45
        code, out = self.run_check(self.answers(site(12)))
        self.assertEqual(code, 1)
        self.assertIn("WRONG stop 1407 route 002", out)

    def test_a_wrong_time_pages_once_per_6h_and_always_fails_without_page(self):
        self.assertEqual(self.run_check(self.answers(site(12)), "--page")[0], 1)
        code, out = self.run_check(self.answers(site(12)), "--page")
        self.assertEqual(code, 4)  # not paged again, but the timer still fails: a fault that lasts isn't green
        self.assertIn("WRONG stop 1407 route 002", out)  # still in the journal
        self.assertEqual(self.run_check(self.answers(site(12)))[0], 1)  # a release check is never quiet
        later = time.time() + 6 * 3600 + 1
        with mock.patch.object(check_live.time, "time", lambda: later):
            self.assertEqual(self.run_check(self.answers(site(12)), "--page")[0], 1)

    def test_ets_disagreeing_with_itself_allows_either(self):  # 560 at Kingsway: timetable start gone, 40 min late
        ets = ets_feed(at=43, delay=40)
        self.assertEqual(self.run_check(self.answers(site(83), ets=ets))[0], 0)
        self.assertEqual(self.run_check(self.answers(site(60), ets=ets))[0], 0)
        self.assertEqual(self.run_check(self.answers(site(110), ets=ets))[0], 1)

    def test_ets_clock_an_hour_off_its_delay_is_not_the_right_time(self):  # 2026-11-01: ETS 1 h on, every site time too
        ets = ets_feed(at=45 + 60, delay=2)
        self.assertEqual(self.run_check(self.answers(site(45), ets=ets))[0], 0)
        self.assertEqual(self.run_check(self.answers(site(105), ets=ets))[0], 1)

    def test_later_than_ets_is_right_only_where_the_gps_says(self):  # 2890/008: ETS said 11 min ago, the bus 4.3 km off
        ets = ets_feed(at=-11, delay=-54)
        self.assertEqual(self.run_check(self.answers(site(9), ets=ets, vp=gps(4300)))[0], 0)
        self.assertEqual(self.run_check(self.answers(site(30), ets=ets, vp=gps(4300)))[0], 1)
        self.assertEqual(self.run_check(self.answers(site(20), ets=ets, vp=gps(300)))[0], 1)  # 300 m off: due in 1 min, not 20

    def test_a_trip_not_started_waits_for_its_bus(self):  # 3705/055: ETS due now, its bus 9.6 km off on an earlier trip
        ets = ets_feed(at=0, delay=-43, bus="3135")
        code, out = self.run_check(self.answers(site(20), ets=ets, vp=gps(9600, trip="T0")), "--page")
        self.assertEqual(code, 0)  # not paged, but logged with where its bus is, in case ETS put the wrong bus on it
        self.assertIn("HELD stop 1407 route 002 trip T1: shows 20 min, ETS says 0 min, its bus 3135 on trip T0 is 9.6 km", out)
        self.assertIn("0 wrong", out)
        self.assertIn("ETS veh 3135", out)
        self.assertEqual(self.run_check(self.answers(site(20), ets=ets, vp=gps(9600, trip="T0", bus="9999")))[0], 1)

    def test_a_far_bus_is_timed_at_the_servers_speed_not_8_m_s(self):  # 110X trip 34222566 at 6310, hermes 2026-12-02: site 28 min, ETS -85
        # the site drives the first 4 km at 8 m/s and the rest at 15 (bus_eta, 2026-11-10); 21.7 km is 28 min, not 45
        ets = ets_feed(at=-85, delay=-128, bus="3135")
        code, out = self.run_check(self.answers(site(28), ets=ets, vp=gps(21700, trip="T0")), "--page")
        self.assertEqual(code, 0)
        self.assertIn("HELD stop 1407", out)
        self.assertIn("0 wrong", out)

    def test_a_held_bus_gone_long_before_its_time_pages(self):  # ETS had the wrong bus on it: riders told 20 min
        ets = ets_feed(at=0, delay=-43, bus="3135")
        vp = gps(9600, trip="T0")
        self.assertEqual(self.run_check(self.answers(site(20), ets=ets, vp=vp))[0], 0)
        gone = json.dumps({"now": NOW, "live_age": 10, "stop": {"lat": 53.5, "lon": -113.5}, "departures": []}).encode()
        # (an empty board also fails as "nothing to check"; the HELD line is what's tested here)
        self.assertIn("WRONG stop 1407 trip T1: gone 20 min before the time we showed", self.run_check(self.answers(gone, ets=ets, vp=vp))[1])
        self.assertNotIn("gone", self.run_check(self.answers(gone, ets=ets, vp=vp))[1])  # checked once, then forgotten

    def test_a_held_bus_gone_near_its_time_is_right(self):
        ets = ets_feed(at=0, delay=-43, bus="3135")
        self.assertEqual(self.run_check(self.answers(site(20), ets=ets, vp=gps(9600, trip="T0")))[0], 0)
        gone = json.dumps({"now": NOW + 15 * 60, "live_age": 10, "stop": {"lat": 53.5, "lon": -113.5}, "departures": []})
        self.assertNotIn("gone", self.run_check(self.answers(gone.encode(), ets=ets, vp=gps(9600, trip="T0")))[1])

    def test_a_bus_yet_to_start_is_held_not_wrong(self):  # 3053/004: at seq 1 per GPS, 16 km from its first stop
        ets = ets_feed(at=-29, delay=-1, bus="3135")  # timetable plus delay: 42 min
        vp = gtfs_realtime_pb2.FeedMessage.FromString(gps(6800))
        vp.entity[0].vehicle.current_stop_sequence = 1
        code, out = self.run_check(self.answers(site(60), ets=ets, vp=vp.SerializeToString()), "--page")
        self.assertEqual(code, 0)
        self.assertIn("HELD", out)
        vp.entity[0].vehicle.current_stop_sequence = 20  # under way: the straight line holds, 60 min is wrong
        self.assertEqual(self.run_check(self.answers(site(60), ets=ets, vp=vp.SerializeToString()))[0], 1)

    def test_the_edges_old_copy_is_unreachable_not_wrong(self):  # 5212/906 shown at -3 min, both origins down
        code, out = self.run_check(self.answers(site(-3, live_age=400)), "--page")
        self.assertEqual(code, 3)
        self.assertIn("only the edge's copy", out)
        self.assertNotIn("WRONG", out)

    def test_a_timeout_is_retried_once(self):
        self.assertEqual(self.run_check(self.answers(TimeoutError("The read operation timed out"), site(45)))[0], 0)

    def test_a_timeout_twice_is_unreachable_not_wrong(self):  # 2026-10-26 11:16, a laptop switching networks
        code, out = self.run_check(self.answers(TimeoutError("timed out"), urllib.error.URLError("no route")))
        self.assertEqual(code, 3)
        self.assertIn("UNREACHABLE", out)
        self.assertNotIn("WRONG", out)
        self.assertNotIn("<", out)  # the popup reads markup: "<urlopen error" made it fail to show (00:30)

    def at(self, t, answers, *argv):
        with mock.patch.object(check_live.time, "time", return_value=t):
            return self.run_check(answers, *argv)

    def test_a_503_from_our_site_logs_and_pages_only_on_its_second_failing_run(self):  # 2026-11-12 16:02, his phone
        e503 = lambda: urllib.error.HTTPError("https://canadabus.org/api/cities", 503, "Service Unavailable", {}, None)
        cgy = {"https://canadabus.org/api/cities": [e503(), e503()]}
        code, out = self.at(NOW, self.answers(site(45), cgy=cgy), "--page")
        self.assertEqual(code, 4)  # not green, not paged
        self.assertIn("UNREACHABLE calgary: no answer from https://canadabus.org (HTTP Error 503", out)
        self.assertIn("UPSTREAM canadabus.org failing 0 min: pages at 14 min", out)
        self.assertNotIn("WRONG", out)
        cgy = {"https://canadabus.org/api/cities": [e503(), e503()]}  # still failing at the next 15-min run: pages
        self.assertEqual(self.at(NOW + 900, self.answers(site(45), cgy=cgy), "--page")[0], 3)
        # it answers again: forgotten, so a later blip waits again
        self.assertEqual(self.at(NOW + 1800, self.answers(site(45)), "--page")[0], 0)
        self.assertEqual((check_live.HOST, check_live.DOWN), ({}, {}))

    def test_ets_down_waits_30_min_and_is_backed_off_between_runs(self):
        a = self.answers()
        a[check_live.RT_URL] = [OSError("reset"), OSError("reset")]
        self.assertEqual(self.at(NOW, a, "--page")[0], 4)
        h = check_live.HOST["gtfs.edmonton.ca"]
        self.assertTrue(480 <= h["until"] - NOW <= 720, h)  # about 10 min, jittered: the next run asks again
        a = self.answers()
        a[check_live.RT_URL] = [OSError("reset"), OSError("reset")]
        self.assertEqual(self.at(NOW + 900, a, "--page")[0], 4)  # 15 min: still waiting
        self.assertTrue(960 <= check_live.HOST["gtfs.edmonton.ca"]["until"] - (NOW + 900) <= 1440)  # doubled
        a = self.answers()
        code, out = self.at(NOW + 1800, a, "--page")  # 30 min, still in its backoff: pages without asking it
        self.assertEqual(code, 3)
        self.assertIn("not asking gtfs.edmonton.ca", out)
        self.assertEqual(len(a[check_live.RT_URL]), 1)  # never fetched

    def test_a_retry_after_is_honoured_not_retried_sooner(self):
        a = self.answers()
        a[check_live.RT_URL] = [urllib.error.HTTPError(check_live.RT_URL, 429, "Too Many", {"Retry-After": "3600"}, None),
                                AssertionError("retried inside its Retry-After")]
        self.assertEqual(self.at(NOW, a)[0], 3)
        self.assertGreaterEqual(check_live.HOST["gtfs.edmonton.ca"]["until"], NOW + 3600)

    def test_ets_down_is_unreachable(self):
        a = self.answers()
        a[check_live.RT_URL] = [OSError("reset"), OSError("reset")]
        self.assertEqual(self.run_check(a)[0], 3)


    NOON = 1_800_000_000 + 0  # 2027-01-15 ~08:00 UTC, so 02:00 in Calgary (UTC-6): the night window
    DAY = NOON + 9 * 3600  # 11:00 in Calgary

    def cities_run(self, cgy=None, now=None, yyj=None):
        with mock.patch.object(check_live.urllib.request, "urlopen", fake_urlopen({**(cgy or calgary()), **(yyj or bc())})):
            return check_live.check_cities("https://canadabus.org", now or self.DAY)

    def test_a_healthy_calgary_passes(self):
        self.assertEqual(self.cities_run(calgary()), ([], []))
        self.assertEqual(self.run_check(self.answers(site(45)))[0], 0)  # and main() still exits 0 with it

    def test_an_empty_bus_list_by_day_is_wrong_but_not_at_night(self):
        w, k = self.cities_run(calgary(buses=0))
        self.assertIn("empty during the day", w[0])
        self.assertEqual(k, ["upstream data.calgary.ca buses"])
        self.assertEqual(self.cities_run(calgary(buses=0), self.NOON), ([], []))

    def test_the_day_window_is_alberta_utc_minus_6(self):
        # 12:30 UTC is 06:30 on Alberta's permanent UTC-6 (05:30 on the old MST): inside the day window.
        w, k = self.cities_run(calgary(buses=0), self.NOON + 4 * 3600 + 1800)
        self.assertIn("empty during the day", w[0])

    def test_a_stale_bus_feed_is_wrong_at_any_hour(self):
        for now in (self.DAY, self.NOON):
            w, k = self.cities_run(calgary(age=900), now)
            self.assertIn("stale", w[0])
            self.assertEqual(k, ["upstream data.calgary.ca buses"])
        self.assertIn("missing", self.cities_run(calgary(age=None))[0][0])

    def test_stale_trip_updates_are_wrong_by_day_but_an_empty_night_file_is_not(self):
        for la in (None, 900):
            w, k = self.cities_run(calgary(live_age=la), self.DAY)
            self.assertIn("live times are stale", w[0])
            self.assertEqual(k, ["upstream data.calgary.ca times"])
            self.assertEqual(self.cities_run(calgary(live_age=la), self.NOON), ([], []))

    def test_a_dead_calgary_at_night_still_shows_through_the_bus_feed(self):
        w, k = self.cities_run(calgary(age=None, live_age=None), self.NOON)
        self.assertEqual(k, ["upstream data.calgary.ca buses"])

    def test_calgary_not_listed_is_wrong_and_stops_there(self):
        w, k = self.cities_run(calgary(cities=("yeg", "yyj")))
        self.assertIn("isn't listed", w[0])
        self.assertEqual(k, ["wrong calgary cities"])

    def test_a_fault_that_mends_by_the_second_look_passes_after_waiting_past_the_servers_30s(self):
        good, bad = calgary(), calgary(live_age=None)
        mixed = {**good, **{k: [bad[k][0], good[k][0]] for k in good if "cities" not in k}}
        with mock.patch.object(check_live.time, "sleep") as sleep:
            self.assertEqual(self.cities_run(mixed), ([], []))
        sleep.assert_called_once_with(check_live.CITY_RETRY)
        self.assertGreater(check_live.CITY_RETRY, 30)

    def test_a_fault_that_mends_by_the_third_look_passes(self):
        # 1829 (hermes 2026-12-05/06): Calgary's file is published cut short on about 1 poll in 5 (24 failed polls in 18 h), a
        # quiet night has no rider to keep our copy fresh, so both looks of the old check hit a failed poll (11 WRONG in 30 h).
        good, bad = calgary(), calgary(live_age=None)
        mixed = {**good, **{k: [bad[k][0], bad[k][0], good[k][0]] for k in good if "cities" not in k}}
        with mock.patch.object(check_live.time, "sleep") as sleep:
            self.assertEqual(self.cities_run(mixed), ([], []))
        self.assertEqual(sleep.call_count, 2)

    def test_a_healthy_calgary_is_looked_at_once_with_no_wait(self):
        with mock.patch.object(check_live.time, "sleep") as sleep:
            self.cities_run(calgary())
        sleep.assert_not_called()

    def test_a_dead_calgary_pages_through_main_after_30_min(self):
        self.dead_calgary_by_day_pages(900)

    def test_a_missing_trip_update_feed_by_day_pages_through_main(self):  # the 2026-11-11 night alert's text, by day
        self.dead_calgary_by_day_pages(None)

    def dead_calgary_by_day_pages(self, la):
        # Pinned to 11:00 in Calgary: the trip-update check runs in service hours only, and main reads the real clock.
        # Calgary's own feed: logged at once, paged once it has held 30 min (6 one-run pages, week to 2026-11-12).
        for t, want in ((self.DAY, 4), (self.DAY + 900, 4), (self.DAY + 1800, 3)):
            code, out = self.at(t, self.answers(site(45), cgy=calgary(live_age=la)), "--page")
            self.assertEqual(code, want, t - self.DAY)
            self.assertIn("WRONG calgary live times are stale", out)
        self.assertEqual(self.at(self.DAY + 2700, self.answers(site(45)), "--page")[0], 0)  # mended: forgotten
        self.assertEqual(check_live.DOWN, {})
        code, out = self.at(self.DAY + 3600, self.answers(site(45), cgy=calgary(live_age=la)), "--page")
        self.assertEqual(code, 4)  # a new blip waits again
        self.assertIn("UPSTREAM data.calgary.ca failing 0 min: pages at 30 min", out)

    def test_a_stale_bc_feed_is_reported_after_three_looks_not_one(self):
        good, stale = bc(), bc(age=900, live_age=None)
        for bad_looks, want in ((1, []), (2, []), (3, ["upstream bct.tmix.se buses", "upstream bct.tmix.se times"])):
            looks = {k: (stale[k][:bad_looks] + good[k])[:3] for k in good}
            with mock.patch.object(check_live.time, "sleep") as sleep:
                w, k = self.cities_run(yyj=looks)
            self.assertEqual(k, want, bad_looks)
            self.assertEqual(sleep.call_count, min(bad_looks, 2))
        self.assertIn("WRONG BC bus feed is stale", w[0])
        self.assertIn("WRONG BC live times are stale at yyj:100032", w[1])

    def test_an_empty_bc_feed_is_wrong_by_day_but_not_at_night(self):
        empty_feed = lambda: bc(buses=0, live_age=None)
        self.assertEqual(self.cities_run(now=self.DAY, yyj=empty_feed())[1],
                         ["upstream bct.tmix.se buses", "upstream bct.tmix.se times"])
        self.assertEqual(self.cities_run(now=self.NOON, yyj=empty_feed()), ([], []))

    def test_bcs_day_window_is_pacific_utc_minus_7(self):  # 12:30 UTC is 06:30 in Calgary, 05:30 in Victoria
        half_past_noon = self.NOON + 4 * 3600 + 1800
        self.assertEqual(self.cities_run(now=half_past_noon, yyj=bc(buses=0)), ([], []))
        self.assertEqual(self.cities_run(now=half_past_noon + 3600, yyj=bc(buses=0))[1], ["upstream bct.tmix.se buses"])

    def test_bc_and_calgary_down_together_share_the_waits(self):  # the laptop timer stops the check at 180 s
        with mock.patch.object(check_live.time, "sleep") as sleep:
            w, k = self.cities_run(calgary(age=900), yyj=bc(age=900))
        self.assertEqual(k, ["upstream data.calgary.ca buses", "upstream bct.tmix.se buses"])
        self.assertEqual(sleep.call_count, 2)

    def test_a_dead_bc_feed_pages_through_main_after_30_min(self):
        for t, want in ((self.DAY, 4), (self.DAY + 900, 4), (self.DAY + 1800, 3)):
            code, out = self.at(t, self.answers(site(45), yyj=bc(age=9000, live_age=None)), "--page")
            self.assertEqual(code, want, t - self.DAY)
            self.assertIn("WRONG BC bus feed is stale", out)

    def test_our_site_failing_is_reported_for_each_city(self):
        cgy = {**calgary(), "https://canadabus.org/api/vehicles?city=cgy": [OSError("reset"), OSError("reset")]}
        with mock.patch.object(check_live, "HOST", {}):
            w, k = self.cities_run(cgy, yyj=bc(age=900))
        self.assertEqual(k, ["unreachable canadabus.org calgary", "unreachable canadabus.org BC"])

    def test_main_calls_only_our_site_for_the_cities(self):  # never the agency: its host caps live in the server
        seen = []
        orig = check_live.urllib.request.Request
        with mock.patch.object(check_live.urllib.request, "Request", lambda u, **kw: seen.append(u) or orig(u, **kw)):
            self.run_check(self.answers(site(45)))
        self.assertEqual([u for u in seen if any(c["host"] in u for c in check_live.CITIES.values())], [])
        self.assertEqual(len([u for u in seen if "/api/" in u and "stops/1407" not in u]), 5)  # the city list, then 2 per city


if __name__ == "__main__":
    unittest.main()
