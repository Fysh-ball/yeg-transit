"""Transfer warning: route X from A, off at B, walk ~50 m to C for route Y. Run: .venv/bin/python -m unittest discover -s tests"""
import os, sqlite3, sys, unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import app  # noqa: E402

NOON = int(datetime.now(app.TZ).replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
BASE = NOON - 43200  # service-day base: GTFS times count from local noon minus 12 h


def hm(h, m):  # 12:25 -> GTFS seconds into the service day
    return h * 3600 + m * 60


def fixture():
    db = sqlite3.connect(":memory:")
    db.executescript("""
      CREATE TABLE stops(stop_id TEXT PRIMARY KEY, code TEXT, name TEXT, lat REAL, lon REAL);
      CREATE TABLE routes(route_id TEXT PRIMARY KEY, short TEXT, long TEXT, color TEXT, text_color TEXT);
      CREATE TABLE trips(trip_id TEXT PRIMARY KEY, route_id TEXT, service_id TEXT, headsign TEXT, shape_id TEXT);
      CREATE TABLE stop_times(trip_id TEXT, stop_id TEXT, dep INTEGER, headsign TEXT, seq INTEGER);
      CREATE TABLE service_dates(service_id TEXT, date TEXT);
      CREATE TABLE stop_routes(stop_id TEXT, routes TEXT);""")
    db.executemany("INSERT INTO stops VALUES(?,?,?,?,?)", [
        ("A", "A", "Start", 53.49, -113.5), ("B", "B", "Off", 53.5, -113.5), ("C", "C", "Change", 53.50045, -113.5)])
    db.executemany("INSERT INTO routes VALUES(?,?,?,?,?)", [("rx", "X", "", "", ""), ("ry", "Y", "", "", "")])
    db.executemany("INSERT INTO trips VALUES(?,?,?,?,?)", [
        ("t1", "rx", "s", "X North", ""), ("t2", "ry", "s", "Y East", ""), ("t3", "ry", "s", "Y East", "")])
    db.executemany("INSERT INTO stop_times VALUES(?,?,?,?,?)", [
        ("t1", "A", hm(12, 10), "", 1), ("t1", "B", hm(12, 20), "", 2),
        ("t2", "C", hm(12, 25), "", 1), ("t3", "C", hm(12, 45), "", 1)])
    db.execute("INSERT INTO service_dates VALUES('s', ?)", (datetime.fromtimestamp(NOON, app.TZ).strftime("%Y%m%d"),))
    db.executemany("INSERT INTO stop_routes VALUES(?,?)", [("A", "X"), ("B", "X"), ("C", "Y")])
    return db


class Transfer(unittest.TestCase):
    def setUp(self):
        self.db = fixture()
        self.addCleanup(self.db.close)
        p = mock.patch.object(app.time, "time", return_value=NOON)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, app.LIVE, "trips", app.LIVE.trips)
        self.addCleanup(setattr, app.LIVE, "ts", app.LIVE.ts)
        app.LIVE.ts = NOON  # a feed that just came in

    def first(self, live):
        app.LIVE.trips = live
        return app.transfer(self.db, "A", "X", "B", "C", "Y", 50)["trips"][0]

    def test_connections_finds_the_bay_across_the_street(self):
        c = app.connections(self.db, "A", "X")
        self.assertEqual([(x["route"], x["off"], x["at"]) for x in c], [("Y", "B", "C")])
        self.assertTrue(45 <= c[0]["walk_m"] <= 55, c[0]["walk_m"])

    def test_on_schedule_is_on_track(self):
        t = self.first({})
        self.assertEqual((t["status"], t["plan"]["time"]), ("on_track", BASE + hm(12, 25)))

    def test_three_min_late_is_tight(self):
        t = self.first({"t1": ({"B": BASE + hm(12, 23)}, 180, {"B": 2})})
        self.assertEqual(t["status"], "tight")

    def test_five_min_late_is_missed_with_the_next_one(self):
        t = self.first({"t1": ({"B": BASE + hm(12, 25)}, 300, {"B": 2})})
        self.assertEqual((t["status"], t["next"]["time"]), ("missed", BASE + hm(12, 45)))

    def test_late_at_the_start_carries_to_the_change(self):
        t = self.first({"t1": ({"A": BASE + hm(12, 15)}, 300, {"A": 1})})  # no prediction for B yet
        self.assertEqual((t["arrive"], t["status"]), (BASE + hm(12, 25), "missed"))


def ets_1064():
    """ETS's own ids and times for Tuesday 2026-12-22: a 1B from Capilano reaches stop 1064, where the 9 runs to two places."""
    db, svc = fixture(), "DX-009-Weekday-2-26-12-1111100"
    db.executemany("INSERT INTO stops VALUES(?,?,?,?,?)", [
        ("2301", "2301", "Capilano Transit Centre", 53.5397, -113.4215), ("1064", "1064", "101 Street & 103 Avenue", 53.54481, -113.493869)])
    db.executemany("INSERT INTO routes VALUES(?,?,?,?,?)", [("001B", "001B", "", "", ""), ("009", "009", "", "", "")])
    db.executemany("INSERT INTO trips VALUES(?,?,?,?,?)", [
        ("33767371", "001B", svc, "1B Downtown Via 101 Ave", ""), ("33642647", "009", svc, "9 Downtown", ""),
        ("33642648", "009", svc, "9 Southgate", ""), ("33642649", "009", svc, "9 Downtown", ""), ("33642650", "009", svc, "9 Southgate", "")])
    db.executemany("INSERT INTO stop_times VALUES(?,?,?,?,?)", [
        ("33767371", "2301", hm(14, 43), "1B Downtown Via 101 Ave", 1), ("33767371", "1064", hm(15, 3), "1B Downtown Via 101 Ave", 22),
        ("33642647", "1064", hm(15, 6), "9 Downtown", 24), ("33642648", "1064", hm(15, 15), "9 Southgate", 24),
        ("33642649", "1064", hm(15, 23), "9 Downtown", 24), ("33642650", "1064", hm(15, 31), "9 Southgate", 24)])
    db.execute("INSERT INTO service_dates VALUES(?, ?)", (svc, datetime.fromtimestamp(NOON, app.TZ).strftime("%Y%m%d")))
    return db


class TransferDirection(unittest.TestCase):
    def setUp(self):
        self.db = ets_1064()
        self.addCleanup(self.db.close)
        p = mock.patch.object(app.time, "time", return_value=BASE + hm(14, 30))
        p.start()
        self.addCleanup(p.stop)
        for k, v in (("trips", {}), ("ts", BASE + hm(14, 30))):
            p = mock.patch.object(app.LIVE, k, v)
            p.start()
            self.addCleanup(p.stop)

    def nine(self, *headsign):
        t = app.transfer(self.db, "2301", "001B", "1064", "1064", "009", 0, *headsign)["trips"][0]
        return t["status"], t["plan"] and (t["plan"]["headsign"], t["plan"]["time"] - BASE)

    def test_the_wrong_way_leaving_sooner_is_not_the_connection(self):
        self.assertEqual(self.nine("9 Southgate"), ("on_track", ("9 Southgate", hm(15, 15))))
        self.assertEqual(self.nine("9 Downtown"), ("tight", ("9 Downtown", hm(15, 6))))

    def test_a_late_ride_catches_the_next_one_the_right_way(self):
        app.LIVE.trips = {"33767371": ({"1064": BASE + hm(15, 16)}, 780, {"1064": 22})}
        t = app.transfer(self.db, "2301", "001B", "1064", "1064", "009", 0, "9 Southgate")["trips"][0]
        self.assertEqual((t["status"], t["next"]["headsign"], t["next"]["time"]), ("missed", "9 Southgate", BASE + hm(15, 31)))

    def test_no_destination_or_a_renamed_one_goes_by_the_route(self):
        for headsign in ((), ("",), ("9 Century Park",)):
            self.assertEqual(self.nine(*headsign), ("tight", ("9 Downtown", hm(15, 6))), headsign)

    def test_a_destination_done_for_the_day_is_not_swapped_for_the_other_way(self):
        self.db.execute("UPDATE stop_times SET dep=dep-7200 WHERE trip_id IN ('33642648', '33642650')")
        self.assertEqual(self.nine("9 Southgate"), (None, None))

    def test_a_name_only_past_days_used_goes_by_the_route(self):
        self.db.execute("INSERT INTO trips VALUES('old', '009', 'past', '9 Century Park', '')")
        self.db.execute("INSERT INTO stop_times VALUES('old', '1064', ?, '', 24)", (hm(15, 10),))
        self.db.execute("INSERT INTO service_dates VALUES('past', '20261126')")
        self.assertEqual(self.nine("9 Century Park"), ("tight", ("9 Downtown", hm(15, 6))))


if __name__ == "__main__":
    unittest.main()
