"""Where the bus is beats a stale ETS prediction. Stops from test_next_stop (a real 201); the stop is 1797, seq 11."""
import io, time, unittest
from unittest import mock

from test_next_stop import app, fixture

AT_1797 = (53.561262, -113.5091)
KM_SOUTH = (53.552252, -113.5091)  # 1 km south, between stops 10 and 11


def run(pos, eta=0, route="201", ets_seq=11, at_seq=13, bearing=0, fed=10, raw=False):
    now = int(time.time())
    sched = [{"trip": "t", "seq": 11, "sched": now + eta, "route": route}]
    vehicles = {"t": (*pos, bearing, now - 10, at_seq, "r", 0)} if pos else {}
    with mock.patch.object(app, "scheduled", lambda *a: [dict(d) for d in sched]), \
            mock.patch.object(app.LIVE, "trips", {"t": ({"1797": now + eta}, 0, {"1797": ets_seq})}), mock.patch.object(app.LIVE, "vehicles", vehicles), mock.patch.object(app.LIVE, "ts", now - fed):
        out = app.departures(fixture(), "1797", 8)
    if raw:
        return out[0]
    return out and {"in": out[0]["time"] - now, "at": out[0].get("at", False)}


class Departures(unittest.TestCase):
    def test_far_bus_is_not_due(self):  # ETS says now; 1 km at 8 m/s is about 2 min
        self.assertTrue(110 <= run(KM_SOUTH)["in"] <= 125)

    def test_bus_at_the_stop_stays_after_its_time(self):
        self.assertEqual(run(AT_1797, eta=-90), {"in": -90, "at": True})

    def test_bus_past_the_stop_is_gone(self):
        self.assertFalse(run((53.565882, -113.520017)))  # at stop 12

    def test_bus_past_the_stop_is_gone_whatever_ets_says(self):  # a loop's return to its first stop, 22 min out
        self.assertFalse(run((53.565882, -113.520017), eta=1320))

    def test_only_a_later_pass_left_means_this_one_has_gone(self):  # 918A at WEM, its GPS already on the next trip
        self.assertFalse(run(None, eta=60, ets_seq=31))
        self.assertEqual(run(None, eta=60), {"in": 60, "at": False})

    def test_driving_in_to_start_counts_the_way_round(self):  # 1 km straight, but it starts 2.7 km back at stop 9
        self.assertTrue(run(KM_SOUTH, at_seq=9, bearing=180)["in"] >= 300)
        self.assertTrue(110 <= run(KM_SOUTH)["in"] <= 125)  # under way, straight across as before

    def test_a_bus_ahead_of_its_prediction_keeps_it(self):
        self.assertEqual(run(KM_SOUTH, eta=600), {"in": 600, "at": False})

    def test_a_bus_driving_away_from_a_stop_ets_says_it_passed_is_dropped(self):  # 560 at Spruce Grove TC, 2026-11-10
        far = (53.534, -113.5091)  # about 3 km south
        now = int(time.time())
        with mock.patch.dict(app.AWAY, {("t", "1797"): (1000, now - 60)}):  # 60 s ago it was 1 km out: now 3 km, ETS 20 min gone
            self.assertFalse(run(far, eta=-1200))
        with mock.patch.dict(app.AWAY, {("t", "1797"): (6000, now - 60)}):  # closing in from 6 km: a late bus, kept
            self.assertTrue(run(far, eta=-1200))
        with mock.patch.dict(app.AWAY, {}, clear=True):  # first look: nothing to compare, kept
            self.assertTrue(run(far, eta=-1200))

    def test_a_bus_far_off_whose_ets_time_is_long_gone_is_dropped_on_one_look(self):  # 051 at 2890, 2026-11-10: looks 15 min apart
        far = (53.429, -113.5091)  # about 8.7 km south, on the way in
        with mock.patch.dict(app.AWAY, {}, clear=True):
            self.assertFalse(run(far, eta=-1380))  # ETS says 23 min gone, bus 8 km off: no growth test needed
            self.assertTrue(run(far, eta=-600))    # 10 min gone could be a late bus: kept

    def test_a_far_bus_is_timed_faster_than_the_city_rate(self):  # a 560 22.5 km out was held 46 min; ETS said 27 and was right
        self.assertEqual(app.bus_eta(2000), 250)
        self.assertEqual(app.bus_eta(22500), 500 + 1233)

    def test_a_held_time_logs_where_the_bus_was_once_per_5_min(self):  # so the next held time can be replayed
        import contextlib
        err = io.StringIO()
        with mock.patch.dict(app.HELD_LOGGED, {}, clear=True), contextlib.redirect_stderr(err):
            run((53.471, -113.5091))  # about 10 km out, ETS says now
            run((53.471, -113.5091))
        lines = [l for l in err.getvalue().splitlines() if l.startswith("held:")]  # Python may print its own warnings here
        self.assertEqual(len(lines), 1)
        self.assertIn("held: stop 1797 trip t route 201", lines[0])
        self.assertIn("bus at 53.47100,-113.50910", lines[0])

    def test_a_stalled_feed_is_not_live(self):  # ETS's last predictions, 10 min old, are not live times
        with mock.patch.object(app.LIVE, "assigned", {"t": "2197"}):
            self.assertTrue(run(None, eta=600, raw=True)["live"])
            self.assertFalse(run(None, eta=600, fed=600, raw=True)["live"])

    def test_a_trip_with_no_bus_and_no_delay_is_only_the_timetable(self):  # 108, 124, 002, 916 on 2026-12-21
        now = int(time.time())
        def first(assigned, delay=0, at=600):
            with mock.patch.object(app, "scheduled", lambda *a: [{"trip": "t", "seq": 11, "sched": now + 600, "route": "201"}]), \
                    mock.patch.object(app.LIVE, "trips", {"t": ({"1797": at and now + at}, delay, {"1797": 11})}), \
                    mock.patch.object(app.LIVE, "assigned", assigned), mock.patch.object(app.LIVE, "vehicles", {}), \
                    mock.patch.object(app.LIVE, "ts", now):
                out = app.departures(fixture(), "1797", 8)
            return out and (out[0]["time"] - now, out[0]["live"])
        self.assertEqual(first({}), (600, False))
        self.assertEqual(first({"t": "2197"}), (600, True))
        self.assertEqual(first({}, delay=120, at=720), (720, True))
        self.assertFalse(first({}, at=None))  # skipped: hidden, bus or no bus

    def test_a_delay_without_a_time_is_not_a_skip(self):  # ETS may send only "2 min late" for a stop
        now = int(time.time())
        with mock.patch.object(app, "scheduled", lambda *a: [{"trip": "t", "seq": 11, "sched": now + 600, "route": "201"}]), \
                mock.patch.object(app.LIVE, "trips", {"t": ({"1797": 0}, 120, {"1797": 11})}), \
                mock.patch.object(app.LIVE, "vehicles", {}), mock.patch.object(app.LIVE, "ts", now):
            out = app.departures(fixture(), "1797", 8)
        self.assertEqual((out[0]["time"] - now, out[0]["live"]), (720, True))

    def test_ets_clock_an_hour_off_its_own_delay_is_put_back(self):  # 2026-11-01: ETS 1 h on, delay and GPS right
        now = int(time.time())
        for ets, want in ((3600 + 120, 120), (-3600 + 120, 120), (2400 + 120, 2520), (120, 120)):
            trips = {"t": ({"1797": now + ets}, 120, {"1797": 11})}
            with mock.patch.object(app, "scheduled", lambda *a: [{"trip": "t", "seq": 11, "sched": now, "route": "201"}]), \
                    mock.patch.object(app.LIVE, "trips", trips), mock.patch.object(app.LIVE, "vehicles", {}), \
                    mock.patch.object(app.LIVE, "ts", now):
                self.assertEqual(app.departures(fixture(), "1797", 8)[0]["time"] - now, want, ets)

    def test_a_trip_not_started_waits_for_its_bus(self):  # 560 at Kingsway, 2026-10-26: ETS's start 19 min gone, bus 12.7 km off
        now = int(time.time())
        def first_stop(pos, eta, seqs={"11095": 9}, delay=2400):
            with mock.patch.object(app, "scheduled", lambda *a: [{"trip": "t", "seq": 9, "sched": now + eta, "route": "560"}]), \
                    mock.patch.object(app.LIVE, "trips", {"t": ({k: now + eta for k in seqs}, delay, seqs)}), \
                    mock.patch.object(app.LIVE, "assigned", {"t": "2989"}), mock.patch.object(app.LIVE, "on_trip", {"2989": "before"}), \
                    mock.patch.object(app.LIVE, "vehicles", {"before": (*pos, 0, now - 10, 38, "r", 0)}), mock.patch.object(app.LIVE, "ts", now):
                out = app.departures(fixture(), "11095", 8)
            return out and out[0]["time"] - now
        self.assertTrue(85 <= first_stop(KM_SOUTH, -1140) <= 95)  # 0.8 km off: shown at 1.5 min, not hidden as gone
        self.assertEqual(first_stop(KM_SOUTH, 600), 600)  # time enough to get here: ETS's time stands
        self.assertFalse(first_stop(KM_SOUTH, -1140, {"1797": 11}, 0))  # ETS past its first stop: under way, no bound

    def test_trains_keep_ets_times(self):
        self.assertEqual(run(KM_SOUTH, route="Capital")["in"], 0)


class LoopTrip(unittest.TestCase):
    def test_a_loop_keeps_its_departure_not_its_return(self):  # 918B leaves WEM, then ends back at WEM
        from google.transit import gtfs_realtime_pb2 as g
        now, feed = int(time.time()), g.FeedMessage()
        feed.header.gtfs_realtime_version, feed.header.timestamp = "2.0", now
        tu = feed.entity.add(id="t").trip_update
        tu.trip.trip_id = "t"
        first = tu.stop_time_update.add(stop_sequence=1, stop_id="5212")
        first.departure.time = now + 480
        last = tu.stop_time_update.add(stop_sequence=34, stop_id="5212")
        last.arrival.time = now + 1980
        live = app.Live()
        with mock.patch.object(app, "feed_of", lambda *a: feed), \
                mock.patch("sys.stderr", io.StringIO()):
            live.poll()
        self.assertEqual(live.trips["t"][0]["5212"], now + 480)

    def test_the_buss_prediction_beats_the_timetable_copy(self):  # ETS sends both, the bus's first, 77-667 s apart
        from google.transit import gtfs_realtime_pb2 as g
        now, feed = int(time.time()), g.FeedMessage()
        feed.header.gtfs_realtime_version, feed.header.timestamp = "2.0", now
        for vehicle, at in (("2197", now + 600), ("", now + 300)):
            tu = feed.entity.add(id="t").trip_update
            tu.trip.trip_id, tu.vehicle.id = "t", vehicle
            tu.stop_time_update.add(stop_sequence=1, stop_id="5212").departure.time = at
        live = app.Live()
        with mock.patch.object(app, "feed_of", lambda *a: feed), \
                mock.patch("sys.stderr", io.StringIO()):
            live.poll()
        self.assertEqual(live.trips["t"][0]["5212"], now + 600)

    def test_a_bus_running_40_min_late_on_a_trip_due_35_min_ago_shows(self):  # audit 2026-11-08: the window was now-30 min
        now, seen = int(time.time()), []
        def sched(db, stop, start, end):
            seen.append(start)
            return [{"trip": "t", "seq": 11, "sched": now - 2100, "route": "201"}] if start <= now - 2100 else []
        with mock.patch.object(app, "scheduled", sched), mock.patch.object(app.LIVE, "trips", {"t": ({}, 2400, {})}), \
                mock.patch.object(app.LIVE, "vehicles", {}), mock.patch.object(app.LIVE, "ts", now):
            out = app.departures(fixture(), "1797", 8)
        self.assertEqual([d["time"] - now for d in out], [300])
