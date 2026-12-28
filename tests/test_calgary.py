"""Calgary's schedule (weekly ranges in calendar.txt plus calendar_dates exceptions, as in its real GTFS 2026-11-10) and its
own stop ids and routes. A tiny feed stands in for the 10 MB one."""
import io, json, os, sqlite3, tempfile, threading, time, unittest, zipfile
from datetime import datetime
from unittest import mock

from test_next_stop import app

FILES = {
    "stops.txt": "stop_id,stop_code,stop_name,stop_desc,stop_lat,stop_lon,zone_id,stop_url,location_type\n"
                 "6451,6451,Crescent Heights High School,,  51.060931,-114.065158,,,0\n"
                 "112,112,Downtown West Kerby Station,,51.0447,-114.0850,,,0\n",
    "routes.txt": "route_id,route_short_name,route_long_name,route_desc,route_type,route_url,route_color,route_text_color\n"
                  "1-20800,1,Bowness/Forest Lawn,,3,,,\n",
    "trips.txt": "route_id,service_id,trip_id,trip_headsign,direction_id,block_id,shape_id\n1-20800,WK,t1,FOREST LAWN,0,b1,\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type\n"
                      "t1,08:00:00,08:00:00,6451,1,0,0\nt1,08:10:00,08:10:00,112,2,0,0\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    "WK,1,1,1,1,1,0,0,20261109,20261120\n",
    "calendar_dates.txt": "service_id,date,exception_type\nWK,20261111,2\nWK,20261121,1\n",
}

NO_NOTICES = mock.patch("app.city_alerts", lambda c: None)  # test_city_notices.py covers them; here they must not reach the network
setUpModule, tearDownModule = NO_NOTICES.start, NO_NOTICES.stop


def build(path):
    with zipfile.ZipFile(path, "w") as z:
        for n, t in FILES.items():
            z.writestr(n, t)


class Calgary(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        zp, self.db_path = os.path.join(d, "z.zip"), os.path.join(d, "c.db")
        build(zp)
        app.import_gtfs(zp, self.db_path)
        self.db = sqlite3.connect(self.db_path)

    def test_weekly_ranges_expand_and_exceptions_apply(self):
        days = {r[0] for r in self.db.execute("SELECT date FROM service_dates WHERE service_id='WK'")}
        self.assertIn("20261109", days)          # a Monday in range
        self.assertNotIn("20261114", days)       # Saturday: not a weekday
        self.assertNotIn("20261111", days)       # exception type 2 removes the day (Remembrance Day)
        self.assertIn("20261121", days)          # exception type 1 adds a Saturday
        self.assertEqual(len(days), 10 - 1 + 1)  # 2 weeks of weekdays, minus one, plus one

    def test_stop_ids_carry_the_city_and_times_are_scheduled(self):
        now = int(datetime(2026, 11, 10, 7, 30, tzinfo=app.TZ).timestamp())
        with mock.patch.object(app.time, "time", lambda: now):
            deps, cache = app.cgy_route(self.db, ["stops", "cgy:6451", "departures"], {})
        self.assertEqual(deps["stop"]["id"], "cgy:6451")
        self.assertEqual([(d["route"], d["headsign"], d["live"]) for d in deps["departures"]], [("1", "FOREST LAWN", False)])
        self.assertEqual(deps["departures"][0]["time"], now + 1800)

    def test_search_and_near_and_unknown_stop(self):
        found, _ = app.cgy_route(self.db, ["stops", "search"], {"q": "crescent heights"})
        self.assertEqual([s["id"] for s in found], ["cgy:6451"])
        near, _ = app.cgy_route(self.db, ["stops", "near"], {"lat": "51.0447", "lon": "-114.0850"})
        self.assertEqual(near[0]["id"], "cgy:112")
        self.assertEqual(app.cgy_route(self.db, ["stops", "cgy:9", "departures"], {})[0], {"error": "no such stop"})

    def test_holiday_has_no_bus(self):
        now = int(datetime(2026, 11, 11, 7, 30, tzinfo=app.TZ).timestamp())
        with mock.patch.object(app.time, "time", lambda: now):
            deps, _ = app.cgy_route(self.db, ["stops", "cgy:6451", "departures"], {})
        self.assertEqual(deps["departures"], [])


def feed(trip, stop, when, ts, skip=False, seq=None, cancelled=False):
    from google.transit import gtfs_realtime_pb2 as g
    f = g.FeedMessage(); f.header.gtfs_realtime_version = "2.0"; f.header.timestamp = ts
    e = f.entity.add(); e.id = "1"; e.trip_update.trip.trip_id = trip
    if cancelled:
        e.trip_update.trip.schedule_relationship = g.TripDescriptor.CANCELED
        if stop is None:  # Calgary names the trip alone; BC also marks every stop skipped
            return f.SerializeToString()
    u = e.trip_update.stop_time_update.add(); u.stop_id = stop; u.departure.time = when
    if seq is not None:
        u.stop_sequence = seq
    if skip:
        u.schedule_relationship = u.SKIPPED
    return f.SerializeToString()


class PollTest(unittest.TestCase):
    def setUp(self):
        self.running = set(threading.enumerate())

    def finish_poll(self):
        """With a copy held, the poll runs on its own thread behind the answer; wait for it to end."""
        for t in set(threading.enumerate()) - self.running:
            t.join(5)
            self.assertFalse(t.is_alive(), "the poll did not end within 5 s")


class CalgaryLive(PollTest):
    """Realtime: one shared poll, asked only on demand, cached 30 s, backed off on errors, never shown stale."""
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, self.db_path = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "c.db")
        build(zp); app.import_gtfs(zp, self.db_path)
        self.db = sqlite3.connect(self.db_path)
        self.now = int(datetime(2026, 11, 10, 7, 55, tzinfo=app.TZ).timestamp())  # a Tuesday; t1 leaves 6451 at 08:00
        self.live, self.host = app.CgyLive(), app.Host("test", 25, 3000)
        for patch in (mock.patch.object(app, "CGYLIVE", self.live), mock.patch.object(app, "CALGARY_RT", self.host),
                      mock.patch.object(app.time, "time", lambda: self.now)):
            patch.start(); self.addCleanup(patch.stop)

    def ask(self):
        return app.cgy_route(self.db, ["stops", "cgy:6451", "departures"], {})[0]

    def test_a_prediction_replaces_the_timetable_and_is_live(self):
        sched = self.now + 300
        with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", "6451", sched + 240, self.now - 10))):
            d = self.ask()
        self.assertEqual([(x["time"], x["live"]) for x in d["departures"]], [(sched + 240, True)])
        self.assertEqual(d["live_age"], 10)

    def test_a_late_bus_stays_until_it_comes(self):
        # Victoria 2026-12-21: buses 15, 17 and 22 min late were still coming and none was listed
        self.now += 27 * 60  # 08:22; t1 was due at 08:00
        with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", "6451", self.now + 180, self.now - 10))):
            d = self.ask()
        self.assertEqual([(x["trip"], x["time"], x["live"]) for x in d["departures"]], [("t1", self.now + 180, True)])

    def test_a_trip_past_its_time_with_no_prediction_is_not_listed(self):
        self.now += 27 * 60
        with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("other", "6451", self.now + 180, self.now - 10))):
            self.assertEqual(self.ask()["departures"], [])

    def test_a_loop_bus_that_left_is_not_listed_again_with_its_next_pass(self):
        # Courtenay 2026-12-21: a 5 that left the exchange 26 min earlier was listed twice at its return time
        self.db.execute("INSERT INTO stop_times (trip_id, stop_id, seq, dep) VALUES ('t1', '6451', 3, ?)", (8 * 3600 + 40 * 60,))
        self.now += 27 * 60  # 08:22; back at 08:40, 4 min late
        back = self.now + 22 * 60
        with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", "6451", back, self.now - 10, seq=3))):
            d = self.ask()
        self.assertEqual([(x["time"], x["live"]) for x in d["departures"]], [(back, True)])

    def test_a_prediction_stamped_a_day_off_is_read_as_today(self):
        # 2026-12-07 17:51 Calgary: the feed dated 1,222 of 1,265 trips exactly a day ahead, buses already on the road
        sched = self.now + 300
        for off in (86400, -86400):
            self.live.__init__()
            with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", "6451", sched + off + 240, self.now - 10))):
                d = self.ask()
            self.assertEqual([(x["time"], x["live"]) for x in d["departures"]], [(sched + 240, True)], off)
            self.host.at = 0

    def test_a_skipped_stop_is_dropped(self):
        with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", "6451", 0, self.now, skip=True))):
            d = self.ask()
        self.assertEqual((d["departures"], d["cancelled"]), ([], []))  # the trip runs, it only passes this stop by

    def test_a_cancelled_trip_is_marked_and_is_not_a_departure(self):
        # 2026-12-21: BC marks the trip and skips every stop (41 trips); Calgary marks the trip and lists no stop (23)
        for stop, skip in (("6451", True), (None, False)):
            with self.subTest(stop=stop):
                self.live.__init__(); self.host.at = 0
                with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", stop, 0, self.now, skip=skip, cancelled=True))):
                    d = self.ask()
                self.assertEqual(d["departures"], [])
                self.assertEqual([(x["trip"], x["route"], x["time"], x["live"], x["cancelled"]) for x in d["cancelled"]],
                                 [("t1", "1", self.now + 300, False, True)])

    def test_a_cancelled_trip_leaves_when_its_timetable_time_passes(self):
        for late, listed in ((300, 1), (301, 0)):  # t1 is due 300 s from now
            with self.subTest(late=late):
                self.live.__init__(); self.host.at = 0
                now = self.now + late
                with mock.patch.object(app.time, "time", lambda: now), \
                        mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed("t1", "6451", 0, now, skip=True, cancelled=True))):
                    self.assertEqual(len(self.ask()["cancelled"]), listed)

    def test_a_rider_never_waits_for_a_slow_poll_when_a_copy_is_held(self):
        # 2026-11-12: Calgary's feed took 5 to 11 s, the edge waits 4 s (Pi) then 6 s, so riders got 503
        sched = self.now + 300
        self.live.trips, self.live.ts, self.live.fetched = {"t1": {"6451": sched + 40}}, self.now - 40, self.now - 40
        gate = threading.Event()
        def fetch(u, t):
            gate.wait(5); return io.BytesIO(feed("t1", "6451", sched + 240, self.now))
        with mock.patch.object(app, "fetch", fetch):
            t0 = time.monotonic(); d = self.ask(); took = time.monotonic() - t0
            self.assertLess(took, 1)
            self.assertEqual([(x["time"], x["live"]) for x in d["departures"]], [(sched + 40, True)])  # the held copy
            gate.set()
            for _ in range(50):
                if self.live.ts == self.now: break
                time.sleep(0.1)
            self.assertEqual(self.live.ts, self.now)  # the poll behind it landed

    def test_a_copy_too_old_to_show_waits_briefly_for_the_poll(self):
        # 2026-11-17: after a quiet spell the held copy is past 180 s; the ask that starts the poll must get its answer
        sched = self.now + 300
        self.live.trips, self.live.ts, self.live.fetched = {"t1": {"6451": sched + 40}}, self.now - 600, self.now - 600
        def fetch(u, t):
            time.sleep(0.3); return io.BytesIO(feed("t1", "6451", sched + 240, self.now - 5))  # slower than building the answer
        with mock.patch.object(app, "fetch", fetch):
            d = self.ask()
        self.assertEqual([(x["time"], x["live"]) for x in d["departures"]], [(sched + 240, True)])
        self.assertEqual(d["live_age"], 5)

    def test_riders_share_one_poll_for_30_s(self):
        asked = []
        def fetch(u, t):
            asked.append(u); return io.BytesIO(feed("t1", "6451", self.now + 400, self.now))
        with mock.patch.object(app, "fetch", fetch):
            for _ in range(5):
                self.ask()
            self.assertEqual(len(asked), 1)
            self.now += 31; self.ask(); self.finish_poll()
        self.assertEqual(len(asked), 2)

    def test_a_429_backs_off_and_the_old_copy_ages_out_to_scheduled(self):
        from test_outside_hosts import http_error
        asked = []
        def fetch(u, t):
            asked.append(self.now)
            if len(asked) == 1:
                return io.BytesIO(feed("t1", "6451", self.now + 400, self.now))
            raise http_error(429, 600)
        with mock.patch.object(app, "fetch", fetch):
            self.ask()
            self.now += 31; d = self.ask(); self.finish_poll()  # the 429: the 31 s old copy is still shown as live
            self.assertTrue(d["departures"][0]["live"])
            for _ in range(8):  # riders keep asking for 4 min; Retry-After 600 keeps the host unasked
                self.now += 31; d = self.ask(); self.finish_poll()
        self.assertEqual(len(asked), 2)
        self.assertFalse(d["departures"][0]["live"])  # copy older than 180 s: scheduled again, never a stale "live"
        self.assertIsNone(d["live_age"])

    def test_one_cut_short_file_does_not_drop_a_copy_the_feed_published_late(self):
        # 1829, home-c check 2026-12-02: Calgary publishes its file up to ~95 s after its own header time, and a cut-short download
        # holds the next poll off 30 s, so the copy crossed the old 120 s limit and the stop fell back to the timetable ("trip-update feed missing").
        asked = []
        def fetch(u, t):
            asked.append(self.now)
            if len(asked) == 1:
                return io.BytesIO(feed("t1", "6451", self.now + 400, self.now - 90))
            return io.BytesIO(feed("t1", "6451", self.now + 400, self.now)[:-5])  # cut short: does not parse
        with mock.patch.object(app, "fetch", fetch):
            self.ask()
            self.now += 31; self.ask(); self.finish_poll()  # the poll this ask starts fails
            d = self.ask()
        self.assertEqual(len(asked), 2)
        self.assertTrue(d["departures"][0]["live"])
        self.assertEqual(d["live_age"], 121)  # still the first copy, by the feed's own time


def loop_feed(ts, *passes):
    """One trip's updates as the agencies send them: (stop, stop_sequence, epoch or None if skipped) for each stop still ahead."""
    from google.transit import gtfs_realtime_pb2 as g
    f = g.FeedMessage(); f.header.gtfs_realtime_version = "2.0"; f.header.timestamp = ts
    e = f.entity.add(); e.id = "1"; e.trip_update.trip.trip_id = "t1"
    for stop, seq, when in passes:
        u = e.trip_update.stop_time_update.add(); u.stop_id, u.stop_sequence = stop, seq
        if when is None:
            u.schedule_relationship = u.SKIPPED
        else:
            u.departure.time = when
    return f.SerializeToString()


class LoopTrip(unittest.TestCase):
    """t1 leaves 6451 at 08:00 (stop 1), calls at 112 at 08:10 (stop 2) and is back at 6451 at 08:40 (stop 3)."""
    def board(self, city, *passes):
        """6451's rows at 07:55 as (local time, live), for passes given as (stop, stop_sequence, (hour, minute) or None)."""
        tz = app.ZoneInfo(app.FEEDS[city]["tz"])
        at = lambda h, m: int(datetime(2026, 11, 10, h, m, tzinfo=tz).timestamp())
        now = at(7, 55)
        raw = loop_feed(now - 10, *[(stop, seq, when and at(*when)) for stop, seq, when in passes])
        with tempfile.TemporaryDirectory() as d:
            zp, path = os.path.join(d, "z.zip"), os.path.join(d, "c.db")
            build(zp); app.import_gtfs(zp, path)
            db = sqlite3.connect(path); self.addCleanup(db.close)
            db.execute("INSERT INTO stop_times (trip_id, stop_id, seq, dep) VALUES ('t1', '6451', 3, ?)", (8 * 3600 + 40 * 60,))
            with mock.patch.object(app, "CGYLIVE", app.CgyLive()), mock.patch.object(app, "BCLIVE", app.BcLive()), \
                    mock.patch.object(app, "CALGARY_RT", app.Host("test", 25, 3000)), \
                    mock.patch.object(app, "BCT_RT", app.Host("test", 30, 3000)), \
                    mock.patch.object(app.time, "time", lambda: now), mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(raw)):
                rows = app.city_route(city, db, ["stops", f"{city}:6451", "departures"], {})[0]["departures"]
        return [(datetime.fromtimestamp(r["time"], tz).strftime("%H:%M"), r["live"]) for r in rows]

    def test_each_pass_shows_its_own_live_time(self):
        for city in ("cgy", "cwv"):
            with self.subTest(city=city):
                self.assertEqual(self.board(city, ("6451", 1, (8, 4)), ("112", 2, (8, 15)), ("6451", 3, (8, 46))),
                                 [("08:04", True), ("08:46", True)])

    def test_a_pass_the_feed_does_not_list_stays_on_the_timetable(self):
        self.assertEqual(self.board("cgy", ("6451", 1, (8, 4)), ("112", 2, (8, 15))), [("08:04", True), ("08:40", False)])

    def test_skipping_one_pass_keeps_the_other(self):
        self.assertEqual(self.board("cgy", ("6451", 1, (8, 4)), ("6451", 3, None)), [("08:04", True)])
        self.assertEqual(self.board("cgy", ("6451", 1, None), ("6451", 3, (8, 46))), [("08:46", True)])


def vehicles(ts, *rows):
    from google.transit import gtfs_realtime_pb2 as g
    f = g.FeedMessage(); f.header.gtfs_realtime_version = "2.0"; f.header.timestamp = ts
    for i, (trip, lat, lon) in enumerate(rows):
        e = f.entity.add(); e.id = str(i); e.vehicle.trip.trip_id = trip
        e.vehicle.position.latitude, e.vehicle.position.longitude, e.vehicle.position.bearing = lat, lon, 90
        e.vehicle.vehicle.id = "B7"
    return f.SerializeToString()


class CalgaryMap(PollTest):
    """The map: buses from the vehicle feed (route joined from trips), a trip's shape, one bus; one shared poll; 429 backs off."""
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, dbp = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "c.db")
        files = dict(FILES, **{"shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\nS1,51.06,-114.06,1\nS1,51.04,-114.08,2\n"})
        files["trips.txt"] = files["trips.txt"].replace("b1,\n", "b1,S1\n")
        with zipfile.ZipFile(zp, "w") as z:
            for n, t in files.items():
                z.writestr(n, t)
        app.import_gtfs(zp, dbp); self.db = sqlite3.connect(dbp)
        self.now = int(datetime(2026, 11, 10, 7, 55, tzinfo=app.TZ).timestamp())
        self.veh, self.host = app.CgyVeh(), app.Host("test", 25, 3000)
        for patch in (mock.patch.object(app, "CGYVEH", self.veh), mock.patch.object(app, "CALGARY_VP", self.host),
                      mock.patch.object(app.time, "time", lambda: self.now)):
            patch.start(); self.addCleanup(patch.stop)

    def ask(self, *path):
        return app.cgy_route(self.db, list(path), {})[0]

    def test_buses_shape_and_one_bus(self):
        feed_ = vehicles(self.now - 5, ("t1", 51.05, -114.07), ("ghost", 51.0, -114.0))
        with mock.patch.object(app, "fetch", lambda u, t: io.BytesIO(feed_)):
            d = self.ask("vehicles")
            self.assertEqual(d["buses"], [[51.05, -114.07, 90, "1", "FOREST LAWN", "t1"]])  # a trip we have no route for is not drawn
            self.assertEqual(d["age"], 5)
            self.assertEqual(self.ask("trips", "t1", "shape"), [(51.06, -114.06), (51.04, -114.08)])
            one = self.ask("trips", "t1")
            self.assertEqual((one["lat"], one["lon"], one["age"]), (51.05, -114.07, 5))
            self.assertEqual(self.ask("vehicles", "t1")["bus"], "B7")
            self.assertEqual(self.ask("trips", "nope"), {"error": "no position for this bus yet"})

    def test_riders_share_one_poll_and_a_429_backs_off(self):
        from test_outside_hosts import http_error
        asked = []
        def fetch(u, t):
            asked.append(self.now)
            if len(asked) == 1:
                return io.BytesIO(vehicles(self.now, ("t1", 51.05, -114.07)))
            raise http_error(429, 600)
        with mock.patch.object(app, "fetch", fetch):
            for _ in range(5):
                self.ask("vehicles")
            self.assertEqual(len(asked), 1)  # five riders, one poll
            for _ in range(8):  # 4 min of riders: the 429 and its Retry-After 600 keep the host unasked
                self.now += 31; d = self.ask("vehicles"); self.finish_poll()
        self.assertEqual(len(asked), 2)
        self.assertEqual(d["buses"], [])  # the copy aged past 180 s: no bus is drawn from stale positions


class CitiesRoute(unittest.TestCase):
    """The switch that keeps Edmonton riders unchanged, through the real HTTP Handler."""
    def get(self, path):
        import http.client, threading
        srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
        c.request("GET", path); r = c.getresponse()
        return r.status, json.loads(r.read())

    def test_edmonton_only_unless_calgary_is_enabled_and_imported(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        edm, cgy = os.path.join(tmp.name, "e.db"), os.path.join(tmp.name, "c.db")
        sqlite3.connect(edm).close()
        with mock.patch.object(app, "DB", edm), mock.patch.object(app, "CGY_DB", cgy):
            with mock.patch.object(app, "CITIES", {"cgy"}):
                self.assertEqual(self.get("/api/cities"), (200, {"cities": ["yeg"], "info": {}}))  # enabled, nothing imported yet
                self.assertEqual(self.get("/api/stops/search?q=x&city=cgy")[0], 404)
                sqlite3.connect(cgy).close()
                st, body = self.get("/api/cities")
                self.assertEqual((st, body["cities"], body["info"]["cgy"]["live"]), (200, ["yeg", "cgy"], True))
            with mock.patch.object(app, "CITIES", set()):
                self.assertEqual(self.get("/api/cities"), (200, {"cities": ["yeg"], "info": {}}))  # the default: no change for riders
                self.assertEqual(self.get("/api/stops/cgy:6451/departures")[0], 404)

    def test_unknown_city_is_refused_not_answered_as_edmonton(self):
        for path in ("vehicles", "vehicles/t1", "stops/near?lat=53.5&lon=-113.5"):
            url = f"/api/{path}{'&' if '?' in path else '?'}city="
            self.assertEqual(self.get(url + "zzz"), (404, {"error": "no such city"}))
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        edm = os.path.join(tmp.name, "e.db")
        sqlite3.connect(edm).close()
        with mock.patch.object(app, "DB", edm), mock.patch.object(app, "fleet", lambda db: [[53.5, -113.5]]):
            for url in ("/api/vehicles", "/api/vehicles?city=yeg"):
                st, body = self.get(url)
                self.assertEqual((st, body["buses"]), (200, [[53.5, -113.5]]))


class ScheduledCity(unittest.TestCase):
    """A feeds.json city with no live feed (Red Deer, 2026-11-15): its own prefix, scheduled times only, optional GTFS
    columns missing (Medicine Hat's stops.txt has no location_type), and a city on hold never served."""
    def test_scheduled_only_city(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, dbp = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "r.db")
        with zipfile.ZipFile(zp, "w") as z:
            for n, t in FILES.items():
                if n not in ("stops.txt", "stop_times.txt"):
                    z.writestr(n, t)
            z.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\n6451,Gaetz Ave,52.27,-113.81\n")
            z.writestr("stop_times.txt", "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                       "t1,08:00:00,08:00:00,6451,1\nt1,,,6451,2\n")  # an untimed stop is left out, not a crash
        app.import_gtfs(zp, dbp)
        db = sqlite3.connect(dbp)
        self.addCleanup(db.close)
        now = int(datetime(2026, 11, 10, 7, 30, tzinfo=app.TZ).timestamp())
        with mock.patch.object(app.time, "time", lambda: now):
            deps, _ = app.city_route("yqf", db, ["stops", "yqf:6451", "departures"], {})
            buses, _ = app.city_route("yqf", db, ["vehicles"], {})
        self.assertEqual((deps["stop"]["id"], deps["stop"]["city"], deps["live_age"]), ("yqf:6451", "yqf", None))
        self.assertEqual([(d["route"], d["live"], d["time"]) for d in deps["departures"]], [("1", False, now + 1800)])
        self.assertEqual(buses["buses"], [])
        self.assertNotIn("yxh", app.FEEDS)  # Medicine Hat: on hold until its terms are confirmed


class BcTransitLive(PollTest):
    """BC Transit: one shared keyless feed for every town (2026-11-15), read only for towns flipped live in feeds.json,
    on demand, one call per 30 s, backed off on errors like Calgary's."""
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, dbp = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "v.db")
        build(zp); app.import_gtfs(zp, dbp)
        self.db = sqlite3.connect(dbp); self.addCleanup(self.db.close)
        self.now = int(datetime(2026, 11, 10, 7, 55, tzinfo=app.ZoneInfo("America/Vancouver")).timestamp())
        self.live, self.host, self.asked = app.BcLive(), app.Host("test", 30, 3000), []
        for patch in (mock.patch.object(app, "BCLIVE", self.live), mock.patch.object(app, "BCT_RT", self.host),
                      mock.patch.dict(app.FEEDS["yyj"], live=True), mock.patch.dict(app.FEEDS["ypb"], live=False),
                      mock.patch.object(app.time, "time", lambda: self.now)):
            patch.start(); self.addCleanup(patch.stop)

    def ask(self, c="yyj"):
        return app.city_route(c, self.db, ["stops", f"{c}:6451", "departures"], {})[0]

    def fetch(self, u, t):
        self.asked.append(u)
        return io.BytesIO(feed("t1", "6451", self.now + 540, self.now - 5))

    def test_a_live_town_reads_the_shared_feed(self):
        with mock.patch.object(app, "fetch", self.fetch):
            d = self.ask()
        self.assertEqual([(x["time"], x["live"]) for x in d["departures"]], [(self.now + 540, True)])
        self.assertEqual(self.asked, ["https://bct.tmix.se/gtfs-realtime/tripupdates.pb"])  # every town, one copy

    def test_a_town_not_flipped_live_never_asks(self):
        with mock.patch.object(app, "fetch", self.fetch):
            d = self.ask("ypb")
        self.assertEqual([x["live"] for x in d["departures"]], [False])
        self.assertEqual(self.asked, [])

    def test_a_503_backs_off(self):
        from test_outside_hosts import http_error
        def fetch(u, t):
            self.asked.append(u)
            if len(self.asked) == 1:
                return io.BytesIO(feed("t1", "6451", self.now + 540, self.now))
            raise http_error(503, 600)
        with mock.patch.object(app, "fetch", fetch):
            self.ask()
            for _ in range(8):  # 4 min of riders: the 503 and its Retry-After 600 keep the host unasked
                self.now += 31; d = self.ask(); self.finish_poll()
        self.assertEqual(len(self.asked), 2)
        self.assertFalse(d["departures"][0]["live"])  # older than 180 s: scheduled, never a stale "live"


class ScheduleEnded(unittest.TestCase):
    """A city whose timetable we can no longer refresh (York, 2026-12-07): once its last service day has passed, the
    stop says so instead of "no departures in the next 3 hours"."""
    def ask(self, *when):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, dbp = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "y.db")
        build(zp); app.import_gtfs(zp, dbp)
        db = sqlite3.connect(dbp); self.addCleanup(db.close)
        now = int(datetime(*when, tzinfo=app.ZoneInfo("America/Toronto")).timestamp())
        with mock.patch.object(app.time, "time", lambda: now), mock.patch.object(app, "city_live", lambda c: (app.NOLIVE, app.NOLIVE)):
            return app.city_route("yrk", db, ["stops", "yrk:6451", "departures"], {})[0]

    def test_after_the_last_service_day_it_says_when_it_ended(self):
        d = self.ask(2026, 11, 25, 7, 55)
        self.assertEqual((d["departures"], d.get("ended")), ([], "2026-11-21"))

    def test_a_quiet_hour_inside_the_timetable_is_not_ended(self):
        for when in ((2026, 11, 20, 12, 0), (2026, 11, 21, 12, 0)):  # between buses, and the last day itself
            self.assertNotIn("ended", self.ask(*when))


class WeatherPerCity(unittest.TestCase):
    """The sky chip follows the city (2026-11-10: Calgary showed Edmonton's temperature): own coordinates, own 15 min cache."""
    def setUp(self):
        for p in (mock.patch.dict(app.WEATHER, clear=True),):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, city, temp):
        seen = []
        def get_json(url, timeout):
            seen.append(url)
            return {"current": {"temperature_2m": temp, "weather_code": 0}, "hourly": {}}
        with mock.patch.object(app.OPEN_METEO, "get_json", get_json):
            return app.walk_weather(city), seen

    def test_each_city_asks_for_its_own_coordinates_and_caches_its_own_answer(self):
        e, seen = self.ask("yeg", -3.4)
        self.assertIn("latitude=53.54", seen[0])
        c, seen = self.ask("cgy", 6.2)
        self.assertIn("latitude=51.0447", seen[0])  # feeds.json centre
        self.assertEqual((e["temp"], c["temp"]), (-3, 6))
        again, seen = self.ask("yeg", 99)  # inside 15 min: no second call, and Calgary's answer didn't overwrite it
        self.assertEqual((again["temp"], seen), (-3, []))

    def test_a_busy_gap_retries_in_15_s_not_5_min(self):  # Edmonton's call just before Calgary's first
        def busy(url, timeout):
            raise app.Busy("api.open-meteo.com: one call per 10 s")
        with mock.patch.object(app.OPEN_METEO, "get_json", busy):
            app.walk_weather("cgy")
        self.assertAlmostEqual(900 - (time.time() - app.WEATHER["cgy"]["at"]), 15, delta=2)

    def test_the_calgary_route_serves_calgarys_weather(self):
        with mock.patch.object(app, "walk_weather", lambda city="yeg": {"temp": city}):
            self.assertEqual(app.cgy_route(None, ["weather"], {}), ({"temp": "cgy"}, 600))


if __name__ == "__main__":
    unittest.main()


class RawTripUpdates(unittest.TestCase):
    """/api/gtfsrt/tripupdates: the city's own bytes unless a date is wrong or missing, for the trip planner. private network only, never stale."""
    def get(self, headers=None, city="cgy"):
        import http.client, threading
        srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
        c.request("GET", f"/api/gtfsrt/tripupdates?city={city}", headers=headers or {}); r = c.getresponse()
        return r.status, r.read(), r

    def held(self, age):
        raw = feed("t1", "6451", 1000, int(time.time()) - age)
        live = app.CgyLive(); live.raw, live.ts, live.trips, live.fetched = raw, int(time.time()) - age, {"t1": {}}, time.time()
        return raw, live

    def test_serves_the_exact_bytes_with_the_feed_time(self):
        raw, live = self.held(10)
        with mock.patch.object(app, "CITIES", {"cgy"}), mock.patch.object(app, "CGYLIVE", live):
            st, body, r = self.get()
        self.assertEqual((st, body), (200, raw))
        self.assertEqual(r.getheader("X-Feed-Timestamp"), str(live.ts))

    def test_a_time_stamped_a_day_off_reaches_the_planner_dated_today(self):
        from google.transit import gtfs_realtime_pb2 as g
        ts = int(time.time()) - 10
        for off in (86400, -86400):
            _, live = self.held(10)
            live.raw = feed("t1", "6451", ts + off + 240, ts)
            with mock.patch.object(app, "CITIES", {"cgy"}), mock.patch.object(app, "CGYLIVE", live), \
                    mock.patch.object(app.CgyLive, "refresh", lambda self: None):
                st, body, _ = self.get()
            f = g.FeedMessage(); f.ParseFromString(body)
            u = f.entity[0].trip_update.stop_time_update[0]
            self.assertEqual((st, u.departure.time, u.HasField("arrival")), (200, ts + 240, False))

    def test_each_trip_reaches_the_planner_with_its_service_date(self):
        # no start_date: the planner takes the UTC date, tomorrow's run after 18:00 in Calgary (2026-12-07)
        from google.transit import gtfs_realtime_pb2 as g
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        zp, path = os.path.join(tmp.name, "z.zip"), os.path.join(tmp.name, "c.db")
        build(zp); app.import_gtfs(zp, path)
        db = sqlite3.connect(path)
        db.execute("INSERT INTO stop_times VALUES('night','6451',?,NULL,1)", (24 * 3600 + 1800,)); db.commit(); db.close()
        for trip, when in (("t1", datetime(2026, 11, 10, 8, 2)), ("night", datetime(2026, 11, 11, 0, 33))):  # 00:33 still belongs to the 10th
            when = int(when.replace(tzinfo=app.TZ).timestamp())
            _, live = self.held(10)
            live.raw = feed(trip, "6451", when, when - 300)
            with mock.patch.object(app, "CITIES", {"cgy"}), mock.patch.object(app, "CGYLIVE", live), \
                    mock.patch.object(app, "CGY_DB", path), mock.patch.object(app.CgyLive, "refresh", lambda self: None):
                st, body, _ = self.get()
            f = g.FeedMessage(); f.ParseFromString(body)
            self.assertEqual((st, f.entity[0].trip_update.trip.start_date), (200, "20261110"), (trip, when))

    def test_503_when_stale_or_empty_and_400_for_an_unknown_city(self):
        _, live = self.held(200)
        with mock.patch.object(app, "CITIES", {"cgy"}), mock.patch.object(app, "CGYLIVE", live), \
                mock.patch.object(app.CgyLive, "refresh", lambda self: None):
            self.assertEqual(self.get()[0], 503)
            live.ts, live.trips = int(time.time()), {}
            self.assertEqual(self.get()[0], 503)
            self.assertEqual(self.get(city="xx")[0], 400)

    def test_a_request_through_cloudflare_is_refused(self):
        raw, live = self.held(10)
        with mock.patch.object(app, "CITIES", {"cgy"}), mock.patch.object(app, "CGYLIVE", live):
            for h in ({"Cf-Connecting-Ip": "1.2.3.4"}, {"CF-Ray": "x"}, {"X-Forwarded-For": "1.2.3.4"}):
                self.assertEqual(self.get(h)[0], 404, h)
            self.assertEqual(self.get()[0], 200)  # the same request with no proxy header is served

    def test_edmonton_serves_the_copy_it_polled(self):
        raw = feed("e1", "1", 5, int(time.time()))
        with mock.patch.dict(app.RAW, {app.RT_URL: raw}), mock.patch.object(app.LIVE, "ts", int(time.time())), \
                mock.patch.object(app.LIVE, "trips", {"e1": ({}, 0, {})}):
            st, body, _ = self.get(city="yeg")
        self.assertEqual((st, body), (200, raw))


class DatedCredit(unittest.TestCase):
    """STO and Transcollines require the date of the timetable in use in their credit."""

    def test_updated_is_the_import_date(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "gtfs-ynd.db")
            open(db, "w").close()
            when = time.mktime((2026, 11, 3, 12, 0, 0, 0, 0, -1))
            os.utime(db, (when, when))
            dated = {"credit": "Données de la STO. Dernière mise à jour : {updated}."}  # ynd's form; held, so not in FEEDS
            with mock.patch.object(app, "city_db", lambda c: db), mock.patch.dict(app.FEEDS, ynd=dated):
                self.assertEqual(app.credit("ynd"), "Données de la STO. Dernière mise à jour : 2026-11-03.")
                self.assertNotIn("{", app.credit("yyj"))  # a credit without the placeholder is left alone


class TimeZones(unittest.TestCase):
    def test_every_city_uses_a_zone_name_the_server_image_has(self):
        # 2026-12-07: Ottawa's "Canada/Eastern" works on a laptop and is missing in the image, so every request got 400
        with open(os.path.join(os.path.dirname(__file__), "..", "server", "feeds.json"), encoding="utf-8") as f:
            feeds = json.load(f)["cities"]
        self.assertEqual({c: v["tz"] for c, v in feeds.items() if not v["tz"].startswith("America/")}, {})
