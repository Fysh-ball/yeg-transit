"""yeg-transit server: ETS GTFS in SQLite, live TripUpdates in memory, small JSON API, static web app."""
import csv, difflib, html, io, json, math, random, re, os, sqlite3, sys, threading, time, urllib.request, zipfile
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, urlencode, unquote
from zoneinfo import ZoneInfo

from google.transit import gtfs_realtime_pb2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))
WEB = os.path.join(ROOT, "web")
DB = os.path.join(DATA, "gtfs.db")
try:  # written by scripts/deploy.sh into the build context, never committed
    SHA = open(os.path.join(ROOT, "server", "VERSION")).read().strip()
except FileNotFoundError:  # only a missing file means a dev run; an unreadable one must fail loudly, not report "dev"
    SHA = "dev"
GTFS_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/GTFS/GTFS.zip"
RT_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb"
VP_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/Vehicle/VehiclePositions.pb"
ALERTS_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/Alert/Alerts.pb"
TZ = ZoneInfo("America/Edmonton")
SKIPPED = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate.SKIPPED
CANCELED = gtfs_realtime_pb2.TripDescriptor.CANCELED


def fetch(url, timeout, headers=None):
    # gtfs.edmonton.ca answers 403 to Python's default User-Agent
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "yeg-transit/0.1", **(headers or {})}),
                                  timeout=timeout)


class Busy(Exception):
    """An outside host we hold back from: cooling down after an error, inside its per-call gap, or at its daily cap."""


class Host:
    """An outside host we must never hammer (a host has temp-banned us before): one call per `gap` s from this box,
    at most `daily` a day (then stop and say so loudly), and after an error a cooldown of 2, 4, 8 ... 300 s (+-20%
    jitter), or the host's own Retry-After if that is longer. A refused call raises Busy and never reaches the host."""

    def __init__(self, name, gap, daily):
        self.name, self.gap, self.daily = name, gap, daily
        self.lock, self.at, self.wait, self.until, self.day, self.count = threading.Lock(), 0.0, 0, 0.0, "", 0
        self.turn = threading.Lock()  # callers queued by take_turn

    def take_turn(self, call, sleep=time.sleep):
        """Queue callers that would all hit this host at once (BC Transit's 35 towns, one host): each waits its turn, then
        for the gap or a cooldown to pass, then calls. Waiting at our own gate is not the host failing: no Busy retries,
        no backoff growing from them (2026-11-15, prod: 33 towns retrying on Busy pushed their backoff to 960 s)."""
        with self.turn:
            sleep(max(0, self.at + self.gap - time.time(), self.until - time.time()) + random.uniform(0, 2))
            return call()

    def get_json(self, url, timeout):
        return self._get(url, timeout, json.load)

    def get_bytes(self, url, timeout):
        return self._get(url, timeout, lambda r: r.read())

    def get_changed(self, url, timeout, seen):
        """(body, validators) if the file changed since `seen` (its ETag / Last-Modified), else (None, seen): a 304 is cheap
        for the host and for us (Metrobus asks for weekly downloads; we ask nightly, conditionally)."""
        h = {k: v for k, v in (("If-None-Match", seen.get("etag")), ("If-Modified-Since", seen.get("modified"))) if v}
        try:
            return self._get(url, timeout, lambda r: (r.read(), {"etag": r.headers.get("ETag"),
                                                                 "modified": r.headers.get("Last-Modified")}), h)
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return None, seen
            raise

    def _get(self, url, timeout, read, headers=None):
        with self.lock:
            now = time.time()
            today = time.strftime("%Y%m%d", time.localtime(now))
            if today != self.day:
                self.day, self.count = today, 0
            if now < self.until:
                raise Busy(f"{self.name} cooling down {int(self.until - now)} s")
            if now - self.at < self.gap:
                raise Busy(f"{self.name}: one call per {self.gap} s")
            if self.count >= self.daily:
                if self.count == self.daily:
                    print(f"DAILY CAP: {self.name} hit {self.daily} calls today; no more until midnight", file=sys.stderr, flush=True)
                    self.count += 1
                raise Busy(f"{self.name} daily cap")
            self.at, self.count = now, self.count + 1
        try:
            with (fetch(url, timeout, headers) if headers else fetch(url, timeout)) as r:
                body = read(r)
        except Exception as e:
            code = getattr(e, "code", 0)
            ra = (e.headers.get("Retry-After") or "") if code and e.headers else ""
            if code not in (304, 400, 404):  # unchanged, or our own bad query: not the host struggling
                with self.lock:
                    self.wait = min(300, max(2, self.wait * 2))
                    self.until = time.time() + max(self.wait * random.uniform(0.8, 1.2), int(ra) if ra.isdigit() else 0)
            raise
        with self.lock:
            self.wait = 0
        return body


# Limits: data.edmonton.ca (Socrata) publishes no number for calls without an app token (unknown), so 2 a second and
# 5,000 a day; Photon's public API is fair-use with no number (unknown), so 1 a second and 5,000 a day; Open-Meteo's
# free tier is 600 a minute and 10,000 a day (open-meteo.com/en/terms), we need at most 1 per 15 min per city (96 a day
# each, only when riders look), capped at 1 per 10 s and 2,000 a day, a fifth of the limit.
SOCRATA, PHOTON_HOST, OPEN_METEO = Host("data.edmonton.ca", 0.5, 5000), Host("photon.komoot.io", 1, 5000), Host("api.open-meteo.com", 10, 2000)


class Unchanged(Exception):
    """ETS answered 304: the feed is the copy we already hold."""


SEEN = {}  # feed url -> Last-Modified of the copy we hold
RAW = {}  # feed url -> the bytes of that copy, as the feed sent them (re-served on /api/gtfsrt/tripupdates)


def feed_of(url):
    """A realtime feed, asked for only if it changed since our copy. We poll every 10 s and ETS publishes every 30 s,
    so two polls in three are a 304 with no body: about 2/3 less download than fetching it whole each time."""
    h = {"User-Agent": "yeg-transit/0.1"}
    if SEEN.get(url):
        h["If-Modified-Since"] = SEEN[url]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=20) as r:
            f = gtfs_realtime_pb2.FeedMessage()
            body = r.read()
            f.ParseFromString(body)
            SEEN[url], RAW[url] = r.headers.get("Last-Modified"), body  # only once parsed, so a bad copy is fetched again
            return f
    except urllib.error.HTTPError as e:
        if e.code == 304:
            raise Unchanged() from None
        ra = (e.headers.get("Retry-After") or "") if e.headers else ""
        e.retry_after = int(ra) if ra.isdigit() else 0  # a 429/503's own wait; Live.done() never asks sooner
        raise


def secs(t):
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def import_gtfs(zpath, dbpath):
    tmp = dbpath + ".new"
    if os.path.exists(tmp):
        os.remove(tmp)
    db = sqlite3.connect(tmp)
    db.executescript("""
      PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;
      CREATE TABLE stops(stop_id TEXT PRIMARY KEY, code TEXT, name TEXT, lat REAL, lon REAL);
      CREATE TABLE routes(route_id TEXT PRIMARY KEY, short TEXT, long TEXT, color TEXT, text_color TEXT);
      CREATE TABLE trips(trip_id TEXT PRIMARY KEY, route_id TEXT, service_id TEXT, headsign TEXT, shape_id TEXT, block_id TEXT);
      CREATE TABLE stop_times(trip_id TEXT, stop_id TEXT, dep INTEGER, headsign TEXT, seq INTEGER);
      CREATE TABLE shapes(shape_id TEXT, seq INTEGER, lat REAL, lon REAL);
      CREATE TABLE service_dates(service_id TEXT, date TEXT);
    """)
    z = zipfile.ZipFile(zpath)
    rows = lambda name: csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig"))
    db.executemany("INSERT INTO stops VALUES(?,?,?,?,?)",
                   ((r["stop_id"], r.get("stop_code") or r["stop_id"], r["stop_name"], float(r["stop_lat"]), float(r["stop_lon"]))
                    for r in rows("stops.txt") if r.get("location_type", "") in ("", "0")))  # optional columns: feeds differ
    db.executemany("INSERT INTO routes VALUES(?,?,?,?,?)",
                   ((r["route_id"], r.get("route_short_name", ""), r.get("route_long_name", ""), r.get("route_color", ""), r.get("route_text_color", ""))
                    for r in rows("routes.txt")))
    db.executemany("INSERT INTO trips VALUES(?,?,?,?,?,?)",
                   ((r["trip_id"], r["route_id"], r["service_id"], r.get("trip_headsign", ""), r.get("shape_id"), r.get("block_id") or None)
                    for r in rows("trips.txt")))
    db.executemany("INSERT INTO stop_times VALUES(?,?,?,?,?)",
                   ((r["trip_id"], r["stop_id"], secs(r["departure_time"] or r["arrival_time"]), r.get("stop_headsign") or None,
                     int(r["stop_sequence"]))
                    for r in rows("stop_times.txt") if r.get("pickup_type") != "1" and (r["departure_time"] or r["arrival_time"])))  # untimed stops: no departure to show
    # ETS ships calendar_dates only; Calgary ships weekly ranges (calendar.txt) plus calendar_dates exceptions (2026-11-10).
    days, sd = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"), set()
    if "calendar.txt" in z.namelist():
        for r in rows("calendar.txt"):
            d, end = datetime.strptime(r["start_date"], "%Y%m%d").date(), datetime.strptime(r["end_date"], "%Y%m%d").date()
            while d <= end:
                if r[days[d.weekday()]] == "1":
                    sd.add((r["service_id"], d.strftime("%Y%m%d")))
                d += timedelta(1)
    for r in rows("calendar_dates.txt") if "calendar_dates.txt" in z.namelist() else ():
        (sd.add if r["exception_type"] == "1" else sd.discard)((r["service_id"], r["date"]))
    db.executemany("INSERT INTO service_dates VALUES(?,?)", sorted(sd))
    db.executemany("INSERT INTO shapes VALUES(?,?,?,?)",
                   ((r["shape_id"], int(r["shape_pt_sequence"]), round(float(r["shape_pt_lat"]), 5), round(float(r["shape_pt_lon"]), 5))
                    for r in rows("shapes.txt")) if "shapes.txt" in z.namelist() else ())
    db.executescript("""
      CREATE INDEX st_stop ON stop_times(stop_id, dep);
      CREATE INDEX st_trip ON stop_times(trip_id, seq);
      CREATE INDEX sh_shape ON shapes(shape_id, seq);
      CREATE INDEX sd_date ON service_dates(date, service_id);
      -- A block is one bus's day: its trips one after another (same service_id).
      CREATE INDEX tr_block ON trips(service_id, block_id);
      -- Routes per stop, so search results can tell the bays of a transit centre apart (about 8 s here).
      CREATE TABLE stop_routes AS SELECT stop_id, group_concat(short) AS routes FROM
        (SELECT DISTINCT st.stop_id, r.short FROM stop_times st JOIN trips USING(trip_id) JOIN routes r USING(route_id)
         ORDER BY st.stop_id, r.short) GROUP BY stop_id;
      CREATE UNIQUE INDEX sr_stop ON stop_routes(stop_id);
      -- No headsign (Grande Prairie, 2026-11-15): the trip's last stop says where it goes.
      UPDATE trips SET headsign=(SELECT s.name FROM stop_times st JOIN stops s USING(stop_id) WHERE st.trip_id=trips.trip_id
                                 ORDER BY st.seq DESC LIMIT 1) WHERE coalesce(headsign, '')='';
    """)
    db.commit()
    db.close()
    os.replace(tmp, dbpath)


def refresh_gtfs():
    zpath = os.path.join(DATA, "GTFS.zip")
    with fetch(GTFS_URL, 120) as r, open(zpath + ".part", "wb") as f:
        f.write(r.read())
    import_gtfs(zpath + ".part", DB)  # first: an error page served as 200 must not replace the last good zip
    os.replace(zpath + ".part", zpath)
    global VOCAB
    VOCAB = None
    WHERE.clear()


# Calgary (unreleased). The portal's limit is unknown (none published), so a conservative
# one call per 5 min and 12 a day; the zip is fetched once a night. Off unless YEG_CITIES contains "cgy".
CGY_DB = os.path.join(DATA, "gtfs-cgy.db")
CALGARY = Host("data.calgary.ca", 300, 12)
CITIES = set(filter(None, os.environ.get("YEG_CITIES", "").split(",")))

# Every city besides Edmonton, from feeds.json (one list, read by Bramble Maps too). A city is served when YEG_CITIES names
# it, it has no "hold" (unconfirmed terms: Medicine Hat, 2026-11-15), and its database is imported. Only Calgary is live.
FEEDS = {c: f for c, f in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "feeds.json"),
                                         encoding="utf-8"))["cities"].items() if not f.get("hold")}


# Built in: its own database, live feeds and routes. FEEDS stays without it, since a code in FEEDS goes to the shared city routes.
EDMONTON = {"name": "Edmonton", "agency": "Edmonton Transit Service (ETS)", "tz": "America/Edmonton", "live": True,
            "credit": "Contains information licensed under the Open Government Licence \u2013 City of Edmonton."}
ALL_CITIES = {"yeg": EDMONTON, **FEEDS}


def city_db(c):
    return DB if c == "yeg" else CGY_DB if c == "cgy" else os.path.join(DATA, f"gtfs-{c}.db")


def credit(c):
    """feeds.json credit; {updated} becomes the date of the timetable in use (the db is replaced whole on import, so its
    mtime). STO and Transcollines require "Dernière mise à jour : AAAA-MM-JJ" in their credit."""
    t = (EDMONTON if c == "yeg" else FEEDS[c])["credit"]
    return t.replace("{updated}", time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(city_db(c))))) if "{updated}" in t else t


def served():
    """The cities a rider can pick now, in feeds.json order."""
    return [c for c in FEEDS if c in CITIES and os.path.exists(city_db(c))]


# A timetable zip host other than Calgary's: none publishes a limit (unknown), so the Calgary rule, one call per 5 min, and
# a daily cap of 3 per feed it serves (12 at least). One Host per hostname: BC Transit serves about 40 towns from one.
FEED_HOSTS = {}


def feed_host(c):
    if c == "cgy":
        return CALGARY
    name = urlparse(FEEDS[c]["gtfs"]).hostname
    if name not in FEED_HOSTS:
        FEED_HOSTS[name] = Host(name, 300, max(12, 3 * sum(urlparse(f["gtfs"]).hostname == name for f in FEEDS.values())))
    return FEED_HOSTS[name]

# Calgary live times: a second Host, since the zip's 12 a day cannot carry a feed that changes every 30 s. The portal
# publishes no limit (unknown), so: asked only when a rider's request finds our copy over 30 s old (no riders, no calls),
# one call per 25 s at most, 3,000 a day (a 30 s cadence all day is 2,880), and the Host's backoff and Retry-After.
CGY_RT_URL = FEEDS["cgy"]["rt"]["trip_updates"]
CALGARY_RT = Host("data.calgary.ca (realtime)", 25, 3000)


def first_text(t):
    return t.translation[0].text.strip() if t.translation else ""


def closed_in_words(text):
    """The stop numbers a Calgary notice lists as closed: its feed gives no type, only words. Hours of the day in the words
    ("between 9 a.m. and 3 p.m.") mean part-time, and its period does not say when: none, or buses that do stop get crossed out."""
    if re.search(r"\d\s*[ap]\.?m\b", text, re.I):
        return set()
    out, listing = set(), False
    for line in text.split("\n"):
        if re.search(r"\bstops?\b.*\btemporarily closed\b", line, re.I):
            listing = True
        elif not re.match(r"-|#|[\w ]+:\s*#", line):  # "- NB 1 ST ... (#7315)", "#8515", "Northbound: #4127, #4126"
            listing = False
        if listing:
            out.update(re.findall(r"#(\d+)", line))
    return out


def stop_notices(feed, words):
    """Alerts in force now: stop_id -> [{effect, head, text, routes, until, periods, shut}]. shut: the (route, trip) pairs the
    stop is closed to, "" for any; empty if the notice does not close it. words(alert) gives (head, text), or None to leave it out."""
    now, out = time.time(), {}
    for e in feed.entity:
        a = e.alert
        periods = [(p.start or 0, p.end or float("inf")) for p in a.active_period] or [(0, float("inf"))]
        if not any(lo <= now < hi for lo, hi in periods):
            continue
        said = words(a)
        if not said:
            continue
        item = {"effect": gtfs_realtime_pb2.Alert.Effect.Name(a.effect), "head": said[0], "text": said[1],
                "routes": sorted({i.route_id for i in a.informed_entity if i.route_id}),
                "until": max((hi for lo, hi in periods if lo <= now < hi)), "periods": periods}
        listed = closed_in_words("\n".join(said)) if a.effect == gtfs_realtime_pb2.Alert.UNKNOWN_EFFECT else ()
        shut = {}
        for i in a.informed_entity:
            if i.stop_id:
                pairs = shut.setdefault(i.stop_id, set())
                if a.effect == gtfs_realtime_pb2.Alert.NO_SERVICE or i.stop_id in listed:
                    pairs.add((i.route_id, i.trip.trip_id))
        for stop_id, pairs in shut.items():
            out.setdefault(stop_id, []).append({**item, "shut": pairs})
    return out


def closed_to(db, notices, trip, when):
    """Whether one of the stop's notices closes it to this trip at this time."""
    pairs = {p for a in notices if any(lo <= when < hi for lo, hi in a["periods"]) for p in a["shut"]}
    if not pairs:
        return False
    route = db.execute("SELECT route_id FROM trips WHERE trip_id=?", (trip,)).fetchone()[0]
    # Calgary's notices say "74" where its timetable says "74-20803"
    return any(r in ("", route, route.split("-")[0]) and t in ("", trip) for r, t in pairs)


class CgyLive:
    """Calgary's trip updates: trip_id -> {stop_id: epoch, or None if skipped}. Refreshed on demand, never on a timer."""
    FRESH, STALE = 30, 180  # 180 not 120 (1829, 2026-12-02): Calgary publishes its file up to ~95 s after its header time, and one failed poll holds the next 30 s

    def __init__(self):
        self.trips, self.ts, self.fetched, self.error, self.lock = {}, 0, 0.0, None, threading.Lock()
        self.raw = b""  # the last copy that parsed, as Calgary sent it
        self.seqs = {}  # trip_id -> {stop_id: its place in the trip, 0 if the feed gives none}
        self.passes = {}  # (trip_id, stop_id, place in the trip) -> epoch, or None if skipped: a loop serves a stop twice
        self.cancelled = set()  # trip ids the agency called off; Calgary lists no stops for them, BC skips every one

    def get(self):
        return CALGARY_RT.get_bytes(CGY_RT_URL, 20)

    def load(self, f):
        trips, places, passes, cancelled = {}, {}, {}, set()
        for e in f.entity:
            if not e.HasField("trip_update"):
                continue
            stops, seqs, trip = {}, {}, e.trip_update.trip.trip_id
            for u in e.trip_update.stop_time_update:
                ev = u.departure if u.HasField("departure") else u.arrival
                when = None if u.schedule_relationship == SKIPPED else (ev.time or None)
                passes[trip, u.stop_id, u.stop_sequence] = when
                if u.stop_id not in stops:
                    seqs[u.stop_id], stops[u.stop_id] = u.stop_sequence, when
            trips[trip], places[trip] = stops, seqs
            if e.trip_update.trip.schedule_relationship == CANCELED:
                cancelled.add(trip)
        self.seqs, self.passes, self.cancelled = places, passes, cancelled
        return trips

    def refresh(self):
        if time.time() - self.fetched < self.FRESH:
            return
        if not self.ts:  # nothing to show yet: this rider waits for the first copy
            return self._poll()
        # A copy is held: no rider waits for Calgary's host (its feed takes 5 to 11 s when it is slow, longer than the edge
        # waits for us, 2026-11-12: Pi 4 s, home-a 6 s, so riders got 503). The poll runs behind, the answer uses the held copy.
        if self.lock.acquire(blocking=False):  # else a poll is already running
            self.lock.release()
            t = threading.Thread(target=self._poll, daemon=True)
            t.start()
            # A copy past STALE can't be shown, so this rider gets nothing from not waiting: wait up to 3 s (under the
            # edge's 4 s) for the new one. Without it the first ask after a quiet spell never saw its own poll, and one
            # cut-short Calgary file failed both of the check's looks and paged the phone (2026-11-17 03:15-03:45Z).
            if time.time() - self.ts > self.STALE:
                t.join(3)

    def _poll(self):
        with self.lock:  # one poll at a time; a late second caller finds it fresh and leaves
            if time.time() - self.fetched < self.FRESH:
                return
            self.fetched = time.time()  # on every attempt: a failing host is not asked again for 30 s
            body = b""
            try:
                f = gtfs_realtime_pb2.FeedMessage()
                body = self.get()
                f.ParseFromString(body)
                self.trips, self.ts, self.error = self.load(f), f.header.timestamp, None
                self.raw = body
            except Exception as e:  # Busy included: the old copy ages out by itself
                self.error = f"{type(e).__name__}: {e}"
                # the length shows a cut-short file (Calgary's came back 253,952 / 491,520 / 1,007,616 bytes, 2026-11-10)
                print(f"{type(self).__name__} poll failed:", self.error, f"({len(body)} bytes read)", file=sys.stderr)

    def trip(self, trip_id):
        return self.trips.get(trip_id) if self.ts and time.time() - self.ts <= self.STALE else None


# Calgary's bus positions, same rules as the trip updates (own Host, same unknown limit). Its vehicle timestamps are
# garbage (2007 on 2026-11-10), so the feed's own header time is the age. trip_id -> (lat, lon, bearing, vehicle id).
CGY_VP_URL = FEEDS["cgy"]["rt"]["vehicles"]
CALGARY_VP = Host("data.calgary.ca (vehicles)", 25, 3000)


class CgyVeh(CgyLive):
    def get(self):
        return CALGARY_VP.get_bytes(CGY_VP_URL, 20)

    def load(self, f):
        return {e.vehicle.trip.trip_id: (e.vehicle.position.latitude, e.vehicle.position.longitude, e.vehicle.position.bearing,
                                         e.vehicle.vehicle.id) for e in f.entity if e.HasField("vehicle") and e.vehicle.trip.trip_id}


CGYLIVE, CGYVEH = CgyLive(), CgyVeh()


def redate(raw):
    """Calgary's trip updates for the planner, dated so they land on today's run. Calgary dates evening predictions a day
    off (2026-12-07; real ones are within hours of the feed's own stamp) and names no service date, so the planner takes
    the UTC date: tomorrow's run after 18:00. Each trip near the stamp gets its date from the timetable."""
    f, moved, undated = gtfs_realtime_pb2.FeedMessage(), False, []
    f.ParseFromString(raw)
    for e in f.entity:
        first = None  # (stop, predicted time) of the first one near the stamp
        for u in e.trip_update.stop_time_update:
            for ev in (u.arrival, u.departure):
                if not ev.time:
                    continue
                days = round((ev.time - f.header.timestamp) / 86400)
                if days in (-1, 1):
                    ev.time, moved = ev.time - days * 86400, True
                if not first and abs(ev.time - f.header.timestamp) < 43200:
                    first = (u.stop_id, ev.time)
        if first and not e.trip_update.trip.start_date:
            undated.append((e.trip_update.trip, *first))
    if undated:
        try:
            db = sqlite3.connect(f"file:{city_db('cgy')}?mode=ro", uri=True)
            try:
                for trip, stop, when in undated:
                    row = db.execute("SELECT dep FROM stop_times WHERE trip_id=? AND stop_id=?", (trip.trip_id, stop)).fetchone()
                    if row:  # time minus timetable seconds is the service day's midnight, give or take the delay: noon names it
                        trip.start_date, moved = datetime.fromtimestamp(when - row[0] + 43200, TZ).strftime("%Y%m%d"), True
            finally:
                db.close()
        except sqlite3.Error as e:  # no timetable yet: serve the feed undated rather than nothing
            print("planner feed left undated:", repr(e), file=sys.stderr)
    return f.SerializeToString() if moved else raw


# BC Transit's live feeds, keyless. One copy with no operatorIds holds every BC town (measured 2026-11-15: 109 trips over 7
# towns at midnight, trip ids matching the static feeds), so one shared poll serves them all, asked only when a rider asks.
# BC Transit publishes no rate limit (unknown): one call per 30 s, at most 3000 a day per feed. Used only by towns whose
# feeds.json "live" is true, flipped once daytime trips for that town were seen in the feed.
BC_RT = "https://bct.tmix.se/gtfs-realtime/{}.pb"
BCT_RT = Host("bct.tmix.se (realtime)", 30, 3000)
BCT_VP = Host("bct.tmix.se (vehicles)", 30, 3000)


class BcLive(CgyLive):
    def get(self):
        return BCT_RT.get_bytes(BC_RT.format("tripupdates"), 20)


class BcVeh(CgyVeh):
    def get(self):
        return BCT_VP.get_bytes(BC_RT.format("vehicleupdates"), 20)


BCLIVE, BCVEH = BcLive(), BcVeh()


class NoLive(CgyLive):
    """A city that publishes no live times: never asked, never fresh, so every departure stays scheduled."""
    def refresh(self):
        pass


NOLIVE = NoLive()


def plain(t):
    """Calgary writes its notices in HTML: the words alone, one line per paragraph or list item."""
    t = re.sub(r"\s*<li\b[^>]*>\s*", "\n- ", t)
    t = re.sub(r"</?(?:p|div|ul|ol|br)\b[^>]*>", "\n", t)
    t = html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", t))
    return "\n".join(line for line in (" ".join(x.split()) for x in t.split("\n")) if line)


def city_words(a):
    """The agency's own words. No title (all of Calgary's, some of BC's): the first line is the title, which the widget shows alone.
    BC marks some closed stops "no service" without a word; its live feed skips every bus there, so the card says that much."""
    head, text = plain(first_text(a.header_text)), plain(first_text(a.description_text))
    if not head:
        head, _, text = text.partition("\n")
    if not head and a.effect == gtfs_realtime_pb2.Alert.NO_SERVICE and not any(i.HasField("trip") for i in a.informed_entity):
        head = "No service at this stop"
    return (head, text) if head else None


# Neither agency publishes a limit (unknown): one call per 5 min, only when a rider asks, so 288 a day at most.
CALGARY_ALERTS, BCT_ALERTS = Host("data.calgary.ca (alerts)", 300, 300), Host("bct.tmix.se (alerts)", 300, 300)


class CgyAlerts(CgyLive):
    """Notices by stop, in `trips`. FRESH is just over the Host's 300 s gap, or our own gate would refuse every other poll."""
    FRESH, STALE = 305, 600

    def get(self):
        return CALGARY_ALERTS.get_bytes(FEEDS["cgy"]["rt"]["alerts"], 20)

    def load(self, f):
        return stop_notices(f, city_words)

    def ask(self):
        """Start a poll if one is due. It runs beside the live times, so a slow notice feed adds no wait of its own."""
        if time.time() - self.fetched < self.FRESH:
            return None
        t = threading.Thread(target=self._poll, daemon=True)
        t.start()
        return t

    def at(self, stop_id, asked, by):
        """This stop's notices. With no recent copy, wait for the poll until `by`; if it fails, the held copy still counts."""
        if asked and time.time() - self.ts > self.STALE:
            asked.join(max(0, by - time.monotonic()))
        return self.trips.get(stop_id, [])


class BcAlerts(CgyAlerts):
    def get(self):
        return BCT_ALERTS.get_bytes(BC_RT.format("alerts"), 20)


CGYALERTS, BCALERTS = CgyAlerts(), BcAlerts()


def city_alerts(c):
    if c == "cgy":
        return CGYALERTS
    return BCALERTS if FEEDS[c]["agency"] == "BC Transit" and FEEDS[c]["live"] else None


def city_zip(c):
    return os.path.join(DATA, FEEDS[c].get("zip", f"{c}.zip"))


def refresh_city(c):
    zpath = city_zip(c)
    if not FEEDS[c]["gtfs"].startswith("https://"):  # a timetable fetched in the clear could be swapped on the way
        raise ValueError(f"{c}: feeds.json gtfs url must be https")
    try:
        with open(zpath + ".seen") as f:
            seen = json.load(f) if os.path.exists(city_db(c)) else {}
    except (OSError, ValueError):
        seen = {}
    body, seen = feed_host(c).get_changed(FEEDS[c]["gtfs"], 120, seen)
    if body is None:
        return print(f"{c}: GTFS unchanged (304)", file=sys.stderr)
    # The .part is written only once the whole body is in: a timed-out download leaves none behind (2026-11-15, the Pi kept
    # an empty yqu.zip.part from the old order, open then fetch).
    with open(zpath + ".part", "wb") as f:
        f.write(body)
    try:
        import_gtfs(zpath + ".part", city_db(c))  # first: an error page served as 200 must not replace the last good zip
    except Exception:
        os.remove(zpath + ".part")
        raise
    os.replace(zpath + ".part", zpath)
    with open(zpath + ".seen", "w") as f:
        json.dump(seen, f)


def refresh_cgy():
    refresh_city("cgy")


class Live:
    """Latest TripUpdates: trip_id -> ({stop_id: epoch, or None if skipped}, last delay, {stop_id: ETS stop sequence}).
    Latest VehiclePositions: trip_id -> (lat, lon, bearing, epoch, stop sequence it is at or heading to, route_id, direction).
    Active Alerts (stop closed, moved, detoured): stop_id -> [{effect, head, text, routes, until}], every 5 min."""

    def __init__(self):
        self.trips, self.ts, self.error = {}, 0, None
        self.stop_delay = {}  # (trip_id, stop_id) -> ETS's delay at that stop
        self.vehicles, self.vp_error, self.vp_ts = {}, None, 0
        self.vp_more = {}  # trip_id -> what else ETS says about its bus (fleet number, speed, how full), for a tapped bus
        self.assigned, self.on_trip = {}, {}  # trip_id -> vehicle id ETS has put on it; vehicle id -> trip it is driving now
        self.alerts, self.alerts_at = {}, 0
        self.wait, self.next_at = {}, {}  # feed -> seconds it is backed off, epoch it may be asked again

    def due(self, feed):
        return time.time() >= self.next_at.get(feed, 0)

    def done(self, feed, ok, retry_after=0):
        """Through an ETS outage, ask a failing feed after 10 s, 20, 40 ... up to 5 min (+-20% jitter), or after ETS's own
        Retry-After if longer, not every 10 s. Ok resets. ETS publishes no rate limit (unknown): 1 ask per feed per 10 s."""
        self.wait[feed] = 0 if ok else min(300, max(10, self.wait.get(feed, 0) * 2))
        self.next_at[feed] = time.time() + max(self.wait[feed] * random.uniform(0.8, 1.2), retry_after)

    def trip(self, trip_id):
        """ETS's prediction for a trip, or None if ETS's feed has stalled: its last predictions shown as scheduled
        times would be neither, and shown as live would be a lie."""
        return self.trips.get(trip_id) if self.ts and time.time() - self.ts <= 120 else None

    def poll(self):
        if self.due("rt"):
            self.poll_rt()
        if self.due("vp"):
            self.poll_vp()
        if time.time() - self.alerts_at >= 300:
            self.alerts_at = time.time()  # on every attempt: a failing feed waits 5 min too, not 10 s
            try:
                self.alerts = self.poll_alerts()
            except Unchanged:
                pass
            except Exception as e:
                print("alerts poll failed:", f"{type(e).__name__}: {e}", file=sys.stderr)

    def poll_rt(self):
        try:
            feed = feed_of(RT_URL)
            trips, assigned, stop_delay = {}, {}, {}
            for e in feed.entity:
                tu = e.trip_update
                # ETS lists some trips twice: its prediction for the bus, then the bare timetable (delay 0), up to 11 min apart
                if tu.trip.trip_id in assigned and not tu.vehicle.id:
                    continue
                stops, delay, seqs = {}, 0, {}
                for s in tu.stop_time_update:
                    ev = s.departure if s.HasField("departure") else s.arrival
                    delay = ev.delay or delay
                    # A loop starts and ends at the same stop (918B at WEM): keep the first pass, when it leaves,
                    # not the arrival back 30 min later. Passes ETS has already dropped leave the next one first.
                    if s.stop_id not in stops:
                        stops[s.stop_id] = None if s.schedule_relationship == SKIPPED else ev.time  # 0: a delay but no time
                        seqs[s.stop_id] = s.stop_sequence
                        stop_delay[tu.trip.trip_id, s.stop_id] = ev.delay
                trips[tu.trip.trip_id] = (stops, delay, seqs)
                if tu.vehicle.id:
                    assigned[tu.trip.trip_id] = tu.vehicle.id
            self.trips, self.assigned, self.ts, self.error = trips, assigned, feed.header.timestamp, None
            self.stop_delay = stop_delay
        except Unchanged:
            self.error = None
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            print("live poll failed:", self.error, file=sys.stderr)
            return self.done("rt", False, getattr(e, "retry_after", 0))
        self.done("rt", True)

    def poll_vp(self):
        try:
            feed = feed_of(VP_URL)
            vps = [e.vehicle for e in feed.entity if e.HasField("vehicle") and e.vehicle.trip.trip_id]
            self.vehicles = {v.trip.trip_id: (v.position.latitude, v.position.longitude, v.position.bearing,
                                              v.timestamp or feed.header.timestamp, v.current_stop_sequence,
                                              v.trip.route_id, v.trip.direction_id) for v in vps}
            self.on_trip = {v.vehicle.id: v.trip.trip_id for v in vps if v.vehicle.id}
            self.vp_more = {v.trip.trip_id: {
                "id": v.vehicle.id, "label": v.vehicle.label,
                "speed": v.position.speed if v.position.HasField("speed") else None,  # m/s; about 2 in 3 buses send it
                "odometer": v.position.odometer if v.position.HasField("odometer") else None,
                "occupancy": v.occupancy_status if v.HasField("occupancy_status") else None,  # about half send it
                "occupancy_pct": v.occupancy_percentage if v.HasField("occupancy_percentage") else None,
                "status": gtfs_realtime_pb2.VehiclePosition.VehicleStopStatus.Name(v.current_status)
                if v.HasField("current_status") else None, "stop_id": v.stop_id} for v in vps}
            self.vp_error, self.vp_ts = None, feed.header.timestamp or int(time.time())
        except Unchanged:
            self.vp_error = None
        except Exception as e:
            self.vp_error = f"{type(e).__name__}: {e}"
            print("vehicle poll failed:", self.vp_error, file=sys.stderr)
            return self.done("vp", False, getattr(e, "retry_after", 0))
        self.done("vp", True)

    @staticmethod
    def poll_alerts():
        return stop_notices(feed_of(ALERTS_URL), lambda a: (first_text(a.header_text), first_text(a.description_text)))

    def run(self):
        while True:
            self.poll()
            time.sleep(10)  # ETS publishes every 30 s; 10 s catches each one within 10 s, not 30


LIVE = Live()


def service_days(now, tz=TZ):
    """(yyyymmdd, epoch of that day's local noon minus 12h) for yesterday..tomorrow; GTFS times run past 24:00."""
    out = []
    for off in (-1, 0, 1):
        d = (now + timedelta(days=off)).date()
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=tz)
        out.append((d.strftime("%Y%m%d"), int(noon.timestamp()) - 43200))
    return out


def scheduled(db, stop_id, start, end, tz=TZ):
    """Scheduled departures at stop_id with epoch in [start, end)."""
    out = []
    for date, base in service_days(datetime.fromtimestamp(start, tz), tz):
        lo, hi = start - base, end - base
        if hi < 0 or lo > 30 * 3600:
            continue
        for trip_id, seq, dep, hs, short, color, text_color, ths in db.execute("""
            SELECT st.trip_id, st.seq, st.dep, st.headsign, r.short, r.color, r.text_color, t.headsign
            FROM stop_times st JOIN trips t USING(trip_id) JOIN routes r USING(route_id)
            WHERE st.stop_id=? AND st.dep>=? AND st.dep<?
              AND t.service_id IN (SELECT service_id FROM service_dates WHERE date=?)""",
                (stop_id, lo, hi, date)):
            out.append({"trip": trip_id, "seq": seq, "sched": base + dep, "route": short, "color": color,
                        "text_color": text_color, "headsign": ths or hs or ""})
    out.sort(key=lambda d: d["sched"])
    return out


LATE_MAX = 2 * 3600  # the latest a bus runs that we still show
BUS_SPEED = 8  # m/s, straight line: buses at WEM TC made 6.5 to 13 on 2026-10-22, stops and lights included


def bus_eta(m):
    """Seconds for a bus m straight-line metres away. 8 m/s is the city rate; past 4 km a bus is on an arterial or highway,
    so the rest goes at 15 m/s (a 560 22.5 km out was held 46 min while ETS said 27 and was right: home-c-yeg-check 2026-11-10)."""
    return int(min(m, 4000) / BUS_SPEED + max(0, m - 4000) / 15)
TRAINS = {"Capital", "Metro", "Valley"}


HELD_LOGGED = {}  # (trip, stop) -> epoch of the last held-time log line, one per 5 min
AWAY = {}  # (trip, stop) -> (the bus's straight-line metres to the stop, epoch) at an earlier look, to see it driving away


def departures(db, stop_id, n):
    now = int(time.time())
    here = db.execute("SELECT lat, lon FROM stops WHERE stop_id=?", (stop_id,)).fetchone()
    out = []
    # From 2 h back on the timetable: a bus 40 min late on a trip due 35 min ago is still coming (t >= now - 30 trims).
    for d in scheduled(db, stop_id, now - LATE_MAX, now + 3 * 3600):
        live = LIVE.trip(d["trip"])
        t, seq = d["sched"], d.pop("seq")
        if live:
            stops, delay, seqs = live
            # ETS numbers stops as GTFS does (5,100 of 5,100 on 2026-10-23), plus an end-of-run stop past the last one.
            if seqs.get(stop_id, 0) > seq:  # only a later pass is left: this one has gone (918A ending its loop at WEM)
                continue
            if stop_id in stops and seqs[stop_id] in (0, seq):
                if stops[stop_id] is None:
                    continue
                ets = stops[stop_id]
                # From 2026-11-01 ~01:00 ETS's clock times ran an hour after its own timetable plus delay (37,722 of
                # 38,436 at 03:21), as if it fell back while Alberta stays on -06:00; its delay and the buses' GPS did
                # not (a 2 at 5070: ETS 02:11, timetable 00:58 +14, bus 1 km out at 01:15). An hour off is ETS's clock.
                off = ets - t - LIVE.stop_delay.get((d["trip"], stop_id), delay) if ets else 0
                if abs(abs(off) - 3600) <= 300:
                    ets -= 3600 if off > 0 else -3600
                t = ets or t + delay
            else:
                t += delay
        # ETS also lists trips with no bus on them, at delay 0: that is its timetable, not a prediction (203 of 1,332, 2026-12-21)
        d["time"], d["live"] = t, bool(live and (live[1] or d["trip"] in LIVE.assigned))
        # ETS holds a late bus's prediction at its old time, so "Due" sat on screens with the bus 1 km out (WEM TC,
        # 2026-10-22). Where the bus is beats what ETS predicts: at the stop, gone past it, or no sooner than it can drive here.
        v = LIVE.vehicles.get(d["trip"])
        b = not v and live and LIVE.vehicles.get(LIVE.on_trip.get(LIVE.assigned.get(d["trip"]), ""))
        if b and here and now - b[3] < 120 and d["route"] not in TRAINS and min(seqs.values(), default=0) <= db.execute(
                "SELECT min(seq) FROM stop_times WHERE trip_id=?", (d["trip"],)).fetchone()[0]:
            # Not started: the bus ETS put on it is still driving an earlier trip and must get here first. ETS can hold
            # the start at its timetable time with a 40 min delay, which hid a 560 at Kingsway as gone (2026-10-26).
            m = math.hypot(b[0] - here[0], (b[1] - here[1]) * math.cos(math.radians(here[0]))) * 111000
            d["time"] = t = max(t, b[3] + bus_eta(m))
        if v and v[4] and here and now - v[3] < 120 and d["route"] not in TRAINS:
            nxt = next_stop(db, d["trip"], v)
            mine = db.execute("SELECT min(seq) FROM stop_times WHERE trip_id=? AND stop_id=? AND seq>=?",
                              (d["trip"], stop_id, nxt)).fetchone()[0]
            dist = lambda a, b: math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians(here[0]))) * 111000
            m = dist(v, here)
            if mine is None:  # it has left this stop; a later ETS time is a loop coming back to end its run (918B at WEM)
                continue
            elif m <= 40:
                d["at"] = True  # pulled in, or waiting here for its time
                out.append(d)
                continue
            if nxt < mine and nxt <= db.execute("SELECT min(seq) FROM stop_times WHERE trip_id=?", (d["trip"],)).fetchone()[0]:
                # not left its first stop: it goes there first, then stop by stop to you
                way = db.execute("SELECT s.lat, s.lon FROM stop_times st JOIN stops s USING(stop_id) WHERE trip_id=? "
                                 "AND seq>=? AND seq<=? ORDER BY seq", (d["trip"], nxt, mine)).fetchall()
                # 704 driving in to Southgate TC showed Due 4 stops on, straight across (2026-10-23)
                m = max(m, dist(v, way[0]) + sum(dist(a, b) for a, b in zip(way, way[1:])))
            # ETS says it has gone and the bus is driving away: not coming (a 560 shown 22, 53, 56 min at Spruce Grove TC
            # while it drove back east with ETS at -16 min, then vanished 41 min early: home-c-yeg-check, 2026-11-10).
            # A late bus ETS holds at a past time is still closing in, so only a growing distance drops it.
            prev = AWAY.get((d["trip"], stop_id))
            if not prev or now - prev[1] >= 30:
                if len(AWAY) > 5000:
                    AWAY.clear()
                AWAY[d["trip"], stop_id] = (m, now)
            if prev and 30 <= now - prev[1] <= 900 and m - prev[0] > 1000 and t < now - 300:
                continue
            # ETS has it under way (its own stop count is past the first) and says it left over 15 min ago, yet the bus is
            # over 5 km off: nobody is that late. The looks can be 15 min apart (the checker), so no growth test here
            # (a 051 shown 17 to 33 min with ETS at -23 to -113 min, home-c-yeg-check 2026-11-10).
            if t < now - 900 and m > 5000 and v[4] > db.execute("SELECT min(seq) FROM stop_times WHERE trip_id=?", (d["trip"],)).fetchone()[0]:
                continue
            held = max(t, v[3] + bus_eta(m))
            if held - t > 600 and now - HELD_LOGGED.get((d["trip"], stop_id), 0) >= 300:  # to replay a held time later (2026-11-10)
                if len(HELD_LOGGED) > 5000:
                    HELD_LOGGED.clear()
                HELD_LOGGED[d["trip"], stop_id] = now
                print(f"held: stop {stop_id} trip {d['trip']} route {d['route']} shows {(held - now) // 60} min, ETS {(t - now) // 60} min, "
                      f"bus at {v[0]:.5f},{v[1]:.5f} heading {v[2]:.0f} seq {v[4]} next {nxt} mine {mine} {m / 1000:.1f} km, gps {now - v[3]} s old",
                      file=sys.stderr, flush=True)
            d["time"] = t = held
        if t >= now - 30:
            out.append(d)
    out.sort(key=lambda d: d["time"])
    return out[:n]


FLEET = [None, []]  # the LIVE.vehicles dict the list was built from, the list


def fleet(db):
    """Every bus with a fresh position, as [lat, lon, bearing, route, headsign, trip]. Built once per feed poll
    (LIVE.vehicles is a new dict each time), so the live map costs one ETS download per 30 s however many watch it."""
    vehicles = LIVE.vehicles
    if FLEET[0] is not vehicles:
        now, out = int(time.time()), []
        for trip, v in vehicles.items():
            r = now - v[3] < 120 and db.execute("SELECT r.short, t.headsign FROM trips t JOIN routes r USING(route_id) "
                                                "WHERE t.trip_id=?", (trip,)).fetchone()
            if r:
                out.append([round(v[0], 5), round(v[1], 5), round(v[2] or 0), r[0], r[1] or "", trip])
        FLEET[:] = [vehicles, out]
    return FLEET[1]


# GTFS-realtime OccupancyStatus, in riders' words; 7 is ETS's "no data", left out like a bus that sends nothing.
OCCUPANCY = {0: "Empty", 1: "Lots of seats", 2: "A few seats", 3: "Standing room", 4: "Crowded", 5: "Full",
             6: "Not taking riders", 8: "Not taking riders"}


def bus_info(db, trip):
    """A tapped bus on the map: how full, how late, its next stop and fleet number, plus everything ETS sent (nerd stats)."""
    v, more = LIVE.vehicles.get(trip), LIVE.vp_more.get(trip, {})
    if not v:
        return None
    now, out = int(time.time()), {}
    r = db.execute("SELECT r.short, t.headsign, t.block_id FROM trips t JOIN routes r USING(route_id) WHERE t.trip_id=?",
                   (trip,)).fetchone()
    if r:
        out.update(route=r[0], headsign=r[1] or "")
    if more.get("occupancy") in OCCUPANCY:
        out["full"] = OCCUPANCY[more["occupancy"]]
    if more.get("label"):
        out["bus"] = more["label"]
    seq = next_stop(db, trip, v) if v[4] else 0
    nxt = seq and db.execute("SELECT s.stop_id, s.name, s.code FROM stop_times st JOIN stops s USING(stop_id) "
                             "WHERE st.trip_id=? AND st.seq>=? ORDER BY st.seq LIMIT 1", (trip, seq)).fetchone()
    if nxt:
        out["next"] = {"name": nxt[1], "code": nxt[2]}
    if t := LIVE.trip(trip):  # ETS's delay, not its clock time: the clock ran an hour off on 2026-11-01 while the delay held
        out["delay"] = LIVE.stop_delay.get((trip, nxt[0]), t[1]) if nxt else t[1]
    speed = more.get("speed")
    out["nerd"] = {"Fleet id": more.get("id"), "Trip": trip, "Block": r and r[2], "Route id": v[5], "Direction": v[6],
                   "Speed": None if speed is None else f"{speed * 3.6:.0f} km/h", "Heading": f"{v[2]:.0f}\u00b0" if v[2] else None,
                   "Odometer": None if more.get("odometer") is None else f"{more['odometer'] / 1000:.1f} km",
                   "Occupancy": None if more.get("occupancy_pct") is None else f"{more['occupancy_pct']}%",
                   "ETS stop": f"#{more.get('stop_id')} (seq {v[4]})" if more.get("stop_id") else None,
                   "Status": more.get("status"), "Position": f"{v[0]:.5f}, {v[1]:.5f}", "Seen": f"{max(0, now - v[3])} s ago"}
    out["nerd"] = {k: x for k, x in out["nerd"].items() if x not in (None, "")}
    return out


def stop_alerts(db, notices, code=None):
    """A stop's notices, one per message (agencies repeat it per route). With its code (ETS), also the stops ETS says to use instead."""
    merged = {}
    for a in notices:
        if 0 < a["until"] < time.time():  # ended since the last good alerts poll (it keeps them if a poll fails)
            continue
        m = merged.setdefault(a["head"] if code else (a["head"], a["text"]), {**a, "routes": set()})
        m["routes"].update(a["routes"])
    out = []
    for m in merged.values():
        routes = sorted({(db.execute("SELECT short FROM routes WHERE route_id=?", (r,)).fetchone() or [r.lstrip("0")])[0]
                         for r in m["routes"]}, key=lambda r: (len(r), r))  # alerts write "056" for route 56
        codes = dict.fromkeys(c for c in re.findall(r"[#\[](\d{4,5})\b", m["text"]) if code and c != code)  # "Use ... #1457", "[5295]"
        use = [stop_row(r) for c in codes for r in db.execute(f"SELECT * FROM {STOPS} WHERE code=?", (c,))]
        until = m["until"] if m["until"] < time.time() + 366 * 86400 else 0  # "no end" comes as inf or the year 3000
        out.append({"effect": m["effect"], "head": m["head"], "text": m["text"], "routes": routes, "until": int(until), "use": use})
    return out


def near_stops(db, lat, lon, metres):
    """[(metres, stop row with routes)] within metres of a point."""
    k = math.cos(math.radians(lat))
    dlat = metres / 111000
    rows = db.execute(f"SELECT * FROM {STOPS} WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                      (lat - dlat, lat + dlat, lon - dlat / k, lon + dlat / k)).fetchall()
    out = [(math.hypot(r[3] - lat, (r[4] - lon) * k) * 111000, r) for r in rows]
    return sorted(x for x in out if x[0] <= metres)


def connections(db, stop_id, route):
    """Where you can change from route at stop_id: the first place down the line each other route and
    direction stops, at the same stop or one within 150 m (a transit centre's other bays, the far side of
    the street). From the route's next trip; routes you could board at stop_id itself are left out."""
    now = int(time.time())
    trip = next((d["trip"] for d in scheduled(db, stop_id, now, now + 30 * 3600) if d["route"] == route), None)
    if not trip:
        return []
    down = db.execute(f"""SELECT s.* FROM stop_times st JOIN {STOPS} s USING(stop_id)
        WHERE st.trip_id=? AND st.seq > (SELECT min(seq) FROM stop_times WHERE trip_id=? AND stop_id=?)
        ORDER BY st.seq""", (trip, trip, stop_id)).fetchall()
    here = set((db.execute("SELECT routes FROM stop_routes WHERE stop_id=?", (stop_id,)).fetchone() or [""])[0].split(","))
    seen, out = set(), []
    for off in down:
        for m, at in near_stops(db, off[3], off[4], 150):
            for r, head in db.execute("""SELECT DISTINCT r.short, t.headsign FROM stop_times st JOIN trips t USING(trip_id)
                    JOIN routes r USING(route_id) WHERE st.stop_id=?""", (at[0],)):
                if r not in here and (r, head) not in seen:
                    seen.add((r, head))
                    out.append({"route": r, "headsign": head or "", "off": off[0], "off_name": off[2], "at": at[0],
                                "at_name": at[2], "walk_m": round(m)})
    return out


def transfer(db, stop_id, route, off, at, to, walk_m, headsign=""):
    """For route's next buses at stop_id: live arrival at off, and whether the 'to' bus at 'at' you'd plan
    on still connects. Change time: 1 min, plus the walk at about 1 m/s. Only buses to headsign count; a name the
    timetable no longer has at that stop (renamed since it was saved) goes by the route alone."""
    now = int(time.time())
    change = 60 + walk_m
    ride = [d for d in departures(db, stop_id, 500) if d["route"] == route][:4]
    nexts = [d for d in departures(db, at, 500) if d["route"] == to]
    same_way = [d for d in nexts if d["headsign"] == headsign]
    if same_way or db.execute("""SELECT 1 FROM stop_times st JOIN trips t USING(trip_id) JOIN routes r USING(route_id)
            WHERE st.stop_id=? AND r.short=? AND t.headsign=?
              AND t.service_id IN (SELECT service_id FROM service_dates WHERE date>=?) LIMIT 1""",
                              (at, to, headsign, datetime.fromtimestamp(now, TZ).strftime("%Y%m%d"))).fetchone():
        nexts = same_way
    out = []
    for d in ride:
        hop = db.execute("""SELECT b.dep - a.dep FROM stop_times a JOIN stop_times b USING(trip_id)
            WHERE a.trip_id=? AND a.stop_id=? AND b.stop_id=? AND b.seq > a.seq ORDER BY b.seq LIMIT 1""",
                         (d["trip"], stop_id, off)).fetchone()
        if not hop:
            continue
        sched_arr = d["sched"] + hop[0]
        live = LIVE.trip(d["trip"])
        arr = sched_arr + (d["time"] - d["sched"])  # running late or early here: assume the same there
        if live and (live[0].get(off) or 0) > d["time"]:  # not a loop's first pass, before you even board
            arr = live[0][off]
        plan = next((n for n in nexts if n["sched"] >= sched_arr + change), None)
        catch = next((n for n in nexts if n["time"] >= arr + change), None)
        slack = plan["time"] - arr - change if plan else None
        status = None if slack is None else "on_track" if slack >= 180 else "tight" if slack >= 0 else "missed"
        out.append({"time": d["time"], "live": d["live"], "arrive": arr, "status": status, "slack": slack,
                    "plan": plan and {k: plan[k] for k in ("time", "live", "headsign")},
                    "next": catch and {k: catch[k] for k in ("time", "live", "headsign")}})
    return {"now": now, "trips": out}


# Local short names neither ETS stop names nor OpenStreetMap know: typed text -> (stop search, place search).
ALIASES = {"wem": ("west edmonton mall", "West Edmonton Mall"), "u of a": ("university", "University of Alberta"),
           "uofa": ("university", "University of Alberta"), "rah": (None, "Royal Alexandra Hospital"),
           "grant mac": ("macewan", "MacEwan University")}
# City of Edmonton parcel addresses (open data, all ~300k buildings): exact where Photon guesses.
ADDRESSES = "https://data.edmonton.ca/resource/ut27-nrpn.json"
STREET_TYPES = {"st": "street", "str": "street", "ave": "avenue", "av": "avenue", "rd": "road", "dr": "drive",
                "cres": "crescent", "cr": "crescent", "blvd": "boulevard", "ct": "court", "cl": "close", "pl": "place",
                "wy": "way", "trl": "trail", "tr": "trail", "ln": "lane", "cir": "circle", "terr": "terrace",
                "pt": "point", "pk": "park", "gr": "grove", "hts": "heights", "lk": "link", "sq": "square"}


ADDR_CACHE, ADDR_LOCK = {}, threading.Lock()  # Socrata URL -> rows (process lifetime, newest 500)


def city_addresses(text, near=None):
    """'10220 103 St' -> [{name, sub, lat, lon}] from the city's address list; [] when it isn't a house address.
    Half-typed streets match too ('10220 10' -> 101 Ave, 102 St...), nearest first when we know where you are.
    A bare house number ('10220') gives the nearest buildings with that number, so only when we know where you are."""
    m = re.match(r"^\s*(\d+[a-z]?)(?:\s+(.*))?$", text.lower())
    if not m or (not m[2] and not near):
        return []
    words = [re.sub(r"^(\d+)(st|nd|rd|th)$", r"\1", w) for w in re.split(r"[^a-z0-9]+", m[2] or "") if w]
    words = [w for w in words if w not in ("nw", "sw", "ne", "se")]
    if words and re.fullmatch(r"\d+(st|ave?)", words[0]):  # "103st" typed as one word
        n, t = re.fullmatch(r"(\d+)(\D+)", words[0]).groups()
        words[0:1] = [n, t]
    street = " ".join(STREET_TYPES.get(w, w) if i else w for i, w in enumerate(words)).upper()
    where = f"house_number='{m[1].upper()}'" + (f" AND starts_with(street_name,'{street.replace(chr(39), chr(39) * 2)}')" if words else "")
    url = ADDRESSES + "?" + urlencode({"$select": "house_number,street_name,neighbourhood_name,avg(latitude) as lat,avg(longitude) as lon",
                                       "$where": where, "$group": "house_number,street_name,neighbourhood_name",
                                       "$order": "street_name", "$limit": 40 if words else 300})
    with ADDR_LOCK:
        rows = ADDR_CACHE.get(url)
    if rows is None:
        rows = SOCRATA.get_json(url, 4)
        with ADDR_LOCK:  # addresses don't move: a day's cache, newest 500
            ADDR_CACHE[url] = rows
            if len(ADDR_CACHE) > 500:
                del ADDR_CACHE[next(iter(ADDR_CACHE))]
    if near:
        k = math.cos(math.radians(near[0]))
        rows.sort(key=lambda r: (float(r["lat"]) - near[0]) ** 2 + ((float(r["lon"]) - near[1]) * k) ** 2)
    return [{"name": f"{r['house_number']} {r['street_name'].title().replace(' Nw', ' NW').replace(' Sw', ' SW')}",
             "sub": ", ".join(x for x in ((r.get("neighbourhood_name") or "").title(), "Edmonton") if x),
             "lat": float(r["lat"]), "lon": float(r["lon"])} for r in rows[:6]]


# Named non-residential places (OpenStreetMap: shops, schools, parks, hospitals...) so searches answer at once
# instead of waiting 2-8 s on Photon. Each row: [name, street or kind, lat, lon, kind].
# ponytail: a snapshot from one Overpass fetch on 2026-10-22; rerun scripts/places.sh when places go stale.
with open(os.path.join(ROOT, "server", "places.json")) as f:
    PLACES = [(p, re.split(r"[^a-z0-9]+", p[0].lower())) for p in json.load(f)]
BIG = {"mall", "university", "college", "hospital", "stadium", "music_venue", "theatre", "arts_centre", "attraction",
       "museum", "zoo", "library", "sports_centre", "community_centre", "conference_centre", "events_venue", "supermarket"}


def local_places(text, near=None):
    """Typed text -> up to 5 matching places: big destinations first, then names that start with it, then closest."""
    words = [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]
    if not words:
        return []
    hits = [p for p, nw in PLACES if all(any(n.startswith(w) for n in nw) for w in words)]
    k = math.cos(math.radians(near[0])) if near else 0
    hits.sort(key=lambda p: (p[4] not in BIG, not p[0].lower().startswith(words[0]),
                             (p[2] - near[0]) ** 2 + ((p[3] - near[1]) * k) ** 2 if near else len(p[0])))
    return [{"name": p[0], "sub": p[1], "lat": p[2], "lon": p[3]} for p in hits[:5]]


# "Northbound, east side of 97 Street, by Dollarama": the way buses leave the stop (from the busiest GTFS shape),
# the kerb that puts them on (traffic keeps right) and the nearest named place within 40 m. Empty when unknown.
WHERE = {}  # stop_id -> text, cleared when a new GTFS lands


def stop_where(db, stop):
    sid, name, lat, lon = stop[0], stop[2], stop[3], stop[4]
    if sid in WHERE:
        return WHERE[sid]
    k, m = math.cos(math.radians(lat)), 111320
    out = ""
    shape = db.execute("SELECT t.shape_id FROM stop_times st JOIN trips t USING(trip_id) WHERE st.stop_id=? AND t.shape_id<>'' "
                       "GROUP BY t.shape_id ORDER BY count(*) DESC LIMIT 1", (sid,)).fetchone()
    pts = shape and db.execute("SELECT lat, lon FROM shapes WHERE shape_id=? ORDER BY seq", shape).fetchall()
    if pts and len(pts) > 1:
        i = min(range(len(pts)), key=lambda j: (pts[j][0] - lat) ** 2 + ((pts[j][1] - lon) * k) ** 2)
        a = pts[i] if i < len(pts) - 1 else pts[i - 1]
        b = next((p for p in pts[i + 1:] if math.hypot(p[0] - a[0], (p[1] - a[1]) * k) * m > 30), pts[-1])
        d = int((math.degrees(math.atan2((b[1] - a[1]) * k, b[0] - a[0])) + 45) % 360 // 90)  # 0 N, 1 E, 2 S, 3 W
        out = ("Northbound", "Eastbound", "Southbound", "Westbound")[d]
        parts = re.split(r" & | at ", name)
        kind = lambda s: (re.sub(r"\s+(NW|SW|NE|SE)$", "", s).split() or [""])[-1]
        along, across = (("Street", "St"), ("Avenue", "Ave")) if d % 2 == 0 else (("Avenue", "Ave"), ("Street", "St"))
        street = next((p for p in parts if kind(p) in along), None)
        if not street and len(parts) == 2 and kind(parts[1]) in across and " at " not in name:
            street = parts[0]
        elif not street and len(parts) == 2 and kind(parts[0]) in across:
            street = parts[1]
        if street:
            out += f", {('east', 'south', 'west', 'north')[d]} side of {street}"
    near = min(((math.hypot(p[2] - lat, (p[3] - lon) * k) * m, p[0]) for p, _ in PLACES), default=(99, ""))
    if near[0] <= 40 and near[1].lower() not in name.lower():
        out += (", by " if out else "By ") + near[1]
    WHERE[sid] = out
    return out


NO_WEATHER = {"extra": 0, "why": "", "soon": "", "temp": None}
WEATHER = {}  # city -> {"at", "good", "value"}: one answer per city, each cached 15 min
CITY_XY = {"yeg": (53.54, -113.49), **{c: tuple(f["centre"]) for c, f in FEEDS.items()}}
PHOTON, PHOTON_LOCK = {"cache": {}}, threading.Lock()  # cache: Photon URL -> answer, newest 500


def weather_icon(code, wind, gusts, is_day):
    """One symbol key for the weather now, from Open-Meteo's WMO code. Wind only wins on an otherwise dry,
    clear-ish sky (40 km/h steady or 60 gusts): rain, snow, fog and thunder say more."""
    if code in (95, 96, 99):
        return "thunder"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    if code in (45, 48):
        return "fog"
    if (wind or 0) >= 40 or (gusts or 0) >= 60:
        return "wind"
    if code == 3:
        return "cloud"
    if code == 2:
        return "partly-day" if is_day else "partly-night"
    return "sun" if is_day else "moon"  # 0 and 1, and a code we don't know: a plain sky


def walk_weather(city="yeg"):
    """Extra walking minutes for a city's weather right now (0 to 3), from Open-Meteo; cached 15 min.
    The page adds it on top of the walk time you set."""
    w = WEATHER.setdefault(city, {"at": 0, "good": 0, "value": dict(NO_WEATHER)})
    if time.time() - w["at"] < 900:
        return w["value"]
    url = "https://api.open-meteo.com/v1/forecast?" + urlencode({"latitude": CITY_XY[city][0], "longitude": CITY_XY[city][1], "current":
          "temperature_2m,apparent_temperature,rain,showers,snowfall,snow_depth,weather_code,wind_speed_10m,wind_gusts_10m,is_day",
          "hourly": "precipitation_probability,snowfall,temperature_2m,weather_code,wind_speed_10m,wind_gusts_10m,is_day",
          # the same one call feeds the forecast drop-down (24 h and 7 days): no extra Open-Meteo traffic
          "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max,wind_gusts_10m_max",
          "forecast_hours": 24, "forecast_days": 7, "timezone": FEEDS[city]["tz"] if city in FEEDS else "America/Edmonton"})
    try:
        r = OPEN_METEO.get_json(url, 5)
        c, hr = r["current"], r.get("hourly") or {}
    except Exception as e:
        print("weather lookup failed:", repr(e), file=sys.stderr)
        # retry in 5 min, keep the last answer meanwhile; our own 10 s gap (Busy) is no host trouble: 15 s
        w["at"] = time.time() - (885 if isinstance(e, Busy) else 600)
        if time.time() - w["good"] > 7200:  # but not for hours: "+2 for snow" and 1° must be today's weather
            w["value"] = dict(NO_WEATHER)
        return w["value"]
    extra, why = 0, []
    if (c.get("snowfall") or 0) > 0:
        extra, why = extra + 2, why + ["snow"]
    elif (c.get("snow_depth") or 0) >= 0.02:
        extra, why = extra + 1, why + ["snowy sidewalks"]
    if (c.get("rain") or 0) + (c.get("showers") or 0) > 0:
        extra, why = extra + 1, why + ["rain"]
    if (c.get("apparent_temperature") or 0) <= -20:
        extra, why = extra + 1, why + ["extreme cold"]
    # The next 12 hours, for the widget's word by the clock: "Rain soon" (within 3 h) or "Rain later", at 50% or more.
    soon, chance = "", [p or 0 for p in hr.get("precipitation_probability") or []]
    wet = [i for i, p in enumerate(chance[:12]) if p >= 50]
    if wet:
        soon = ("Snow" if any((x or 0) > 0 for x in (hr.get("snowfall") or [])[:12]) else "Rain") + (" soon" if wet[0] < 3 else " later")
    col = lambda d, k, i: ((d.get(k) or []) + [None] * (i + 1))[i]  # a missing or short column reads as None, never an IndexError
    rnd = lambda v: None if v is None else round(v)
    hours = [{"t": t, "temp": rnd(col(hr, "temperature_2m", i)), "pop": col(hr, "precipitation_probability", i),
              "icon": weather_icon(col(hr, "weather_code", i), col(hr, "wind_speed_10m", i), col(hr, "wind_gusts_10m", i),
                                   col(hr, "is_day", i) if col(hr, "is_day", i) is not None else 1)}
             for i, t in enumerate(hr.get("time") or [])]
    dl = r.get("daily") or {}
    days = [{"d": d, "hi": rnd(col(dl, "temperature_2m_max", i)), "lo": rnd(col(dl, "temperature_2m_min", i)),
             "pop": col(dl, "precipitation_probability_max", i),
             "icon": weather_icon(col(dl, "weather_code", i), col(dl, "wind_speed_10m_max", i), col(dl, "wind_gusts_10m_max", i), 1)}
            for i, d in enumerate(dl.get("time") or [])]
    temp = c.get("temperature_2m")
    w.update(at=time.time(), good=time.time(), value={"extra": min(extra, 3), "why": " and ".join(why), "soon": soon,
                                          "temp": None if temp is None else round(temp),
                                          "icon": weather_icon(c.get("weather_code"), c.get("wind_speed_10m"), c.get("wind_gusts_10m"), c.get("is_day", 1)),
                                          "hours": hours, "days": days})
    return w["value"]


# Street plowing from the City's "Snow and Ice Clearing Route Status" (data.edmonton.ca 8pdx-hfxi, updated hourly,
# about 2,240 priority-road segments). It covers the road, never the sidewalk or the stop pad, and the City only
# updates it in a declared snow event, so the page says "street plowing", shows the City's own words, and says
# nothing at all outside an event. Shapes (9 MB) are fetched once a day, statuses (200 KB) every 15 min; visitors
# never cause a call. Socrata limits: see SOCRATA above.
SNOW_URL = "https://data.edmonton.ca/resource/8pdx-hfxi.json"
SNOW = {"segs": [], "grid": {}, "shapes_at": 0, "stat": {}, "event": False, "as_of": None, "near": {}}
SNOW_NEAR_M = 25  # measured 2026-11-10: 5,499 of 6,645 stops have a segment this close (5,445 within 15 m)


def snow_cell(lat, lon):
    return int(lat * 1000), int(lon * 1000 * 0.594)  # cos(53.5 deg): cells about 110 m square


def snow_shapes(rows):
    segs, grid = [], {}
    for r in rows:
        lines = (r.get("geometry_line") or {}).get("coordinates") or []
        if not r.get("route_id") or not lines:
            continue
        i = len(segs)
        segs.append((r["route_id"], r.get("road_on") or "", [[(p[1], p[0]) for p in line] for line in lines],
                     int(r["priority"]) if str(r.get("priority") or "").isdigit() else 2))
        for line in segs[-1][2]:
            for lat, lon in line:
                grid.setdefault(snow_cell(lat, lon), set()).add(i)
    return segs, grid


def snow_segment(lat, lon):
    """Index of the nearest plow-route segment within SNOW_NEAR_M of a point, or None.
    ponytail: nearest centreline wins; at a corner that is nearly always the stop's own street, since stops sit back
    from the corner. If riders see the cross street, prefer a road whose name is in the stop's name."""
    k, m, c = math.cos(math.radians(lat)), 111320, snow_cell(lat, lon)
    best = (SNOW_NEAR_M, None)
    for i in {i for a in (-1, 0, 1) for b in (-1, 0, 1) for i in SNOW["grid"].get((c[0] + a, c[1] + b), ())}:
        for line in SNOW["segs"][i][2]:
            for (alat, alon), (blat, blon) in zip(line, line[1:]):
                ax, ay, bx, by = (alon - lon) * k * m, (alat - lat) * m, (blon - lon) * k * m, (blat - lat) * m
                dx, dy = bx - ax, by - ay
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
                d = math.hypot(ax + t * dx, ay + t * dy)
                if d <= best[0]:
                    best = (d, i)
    return best[1]


def snow_refresh():
    """One pass: shapes if a day old (from the disk copy when it is fresh), then statuses. Raises on a failed fetch."""
    path = os.path.join(DATA, "snow_segments.json")
    if time.time() - SNOW["shapes_at"] > 86400:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < 86400:
            with open(path) as f:
                rows = json.load(f)
        else:
            rows = SOCRATA.get_json(SNOW_URL + "?$limit=5000", 60)
            with open(path + ".new", "w") as f:
                json.dump(rows, f)
            os.replace(path + ".new", path)
        SNOW["segs"], SNOW["grid"] = snow_shapes(rows)
        SNOW["near"], SNOW["shapes_at"] = {}, time.time()
        time.sleep(SOCRATA.gap + 0.5)  # the host's per-call gap, or the next call is refused as Busy
    rows = SOCRATA.get_json(SNOW_URL + "?" + urlencode({"$limit": 5000, "$select": "route_id,seg_stat"}), 20)
    stat = {r["route_id"]: (r.get("seg_stat") or "").strip() for r in rows if r.get("route_id")}
    time.sleep(SOCRATA.gap + 0.5)
    meta = SOCRATA.get_json("https://data.edmonton.ca/api/views/8pdx-hfxi.json", 20)
    SNOW.update(stat=stat, as_of=meta.get("rowsUpdatedAt"),
                event=any(s and s.upper() not in ("NA", "N/A") for s in stat.values()))


def snow_loop():
    wait = 0
    while True:
        try:
            snow_refresh()
            wait = 0
        except Exception as e:
            wait = min(3600, max(120, wait * 2))
            print(f"snow lookup failed, again in about {wait} s:", repr(e), file=sys.stderr, flush=True)
        time.sleep((wait or 900) * random.uniform(0.8, 1.2))


def snow_class(status):
    """The City's status words as one of done / doing / todo / other, or None for NA (not in this event).
    ponytail: the words are guessed from the data set's description; the first declared event shows the real ones."""
    u = (status or "").strip().lower()
    if u in ("", "na", "n/a"):
        return None
    if any(w in u for w in ("not", "pending", "schedul", "wait", "queue")):
        return "todo"
    if any(w in u for w in ("complet", "done", "finish", "clear")):
        return "done"
    if any(w in u for w in ("progress", "active", "plow", "under")):
        return "doing"
    return "other"


def simplify(pts, tol):
    """Douglas-Peucker on (lat, lon) in degrees; tol in degrees. Keeps the ends."""
    if len(pts) < 3:
        return pts
    keep, todo = {0, len(pts) - 1}, [(0, len(pts) - 1)]
    while todo:
        a, b = todo.pop()
        (ay, ax), (by, bx) = pts[a], pts[b]
        dx, dy = bx - ax, by - ay
        far, at = 0.0, None
        for i in range(a + 1, b):
            y, x = pts[i]
            d = abs(dy * (x - ax) - dx * (y - ay)) / (math.hypot(dx, dy) or 1) if dx or dy else math.hypot(x - ax, y - ay)
            if d > far:
                far, at = d, i
        if at is not None and far > tol:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [pts[i] for i in sorted(keep)]


def snow_map(south, west, north, east, zoom):
    """The plow-route segments in a map window, coloured by the City's status, lines thinned to what a pixel can show.
    Nothing outside a declared event. A phone gets only what is in view, never the 9 MB of shapes.
    ponytail: scans all ~2,240 segments per ask (about 70k points); a visitor cache at the edge, or the grid, if that shows."""
    if not SNOW["event"]:
        return {"event": False}
    if not (north - south <= 0.6 and east - west <= 1.0):
        raise ValueError("window too large")
    tol = 156543 * 0.595 / 2 ** max(8, min(zoom, 19)) * 1.2 / 111320  # 1.2 px, in degrees of latitude
    out = []
    top = 1 if zoom < 13 else 2 if zoom < 15 else 9  # far out: the City's priority-1 roads only; closer, more
    for rid, road, lines, prio in SNOW["segs"]:
        cls = snow_class(SNOW["stat"].get(rid))
        if not cls or prio > top:
            continue
        keep = []
        for line in lines:
            if any(south <= la <= north and west <= lo <= east for la, lo in line):
                keep.append([[round(la, 5), round(lo, 5)] for la, lo in simplify(line, tol)])
        if keep:
            out.append([cls, road, SNOW["stat"][rid], keep])
        if len(out) >= 1500:
            break
    return {"event": True, "as_of": SNOW["as_of"], "segs": out}


def stop_snow(stop):
    """{"event": False} outside a snow event; in one, the stop's road and the City's words for it, or road None
    when the City's map doesn't cover this stop's street."""
    if not SNOW["event"]:
        return {"event": False}
    sid = stop[0]
    if sid not in SNOW["near"]:
        SNOW["near"][sid] = snow_segment(stop[3], stop[4])
    i = SNOW["near"][sid]
    if i is None or i >= len(SNOW["segs"]):
        return {"event": True, "road": None, "as_of": SNOW["as_of"]}
    rid, road = SNOW["segs"][i][:2]
    st = SNOW["stat"].get(rid) or None
    return {"event": True, "road": road, "status": st, "cls": snow_class(st), "as_of": SNOW["as_of"]}


FILLER = {"and", "at", "the", "of", "nw", "sw", "ne", "se"}
VOCAB = None  # every word in a stop name, and each two neighbours run together, for typo correction; reset by refresh_gtfs


def search_words(db, text):
    """Typed text -> words to match: drop filler, 97th/97st -> 97, swap a misspelt word for the closest stop-name word."""
    global VOCAB
    if (got := VOCAB) is None:  # read once: the nightly refresh sets it to None mid-search
        names = [[w for w in re.split(r"[^a-z0-9]+", n.lower()) if w] for (n,) in db.execute("SELECT DISTINCT name FROM stops")]
        vocab = {w for n in names for w in n}
        pairs = {a + b: [a, b] for n in names for a, b in zip(n, n[1:])}  # "millwods" is closest to "millwoods": "Mill Woods"
        got = VOCAB = (vocab, pairs, vocab | pairs.keys())
    vocab, pairs, near = got
    words = [re.sub(r"^(\d+)(st|nd|rd|th|ave?|street|avenue)$", r"\1", w) for w in re.split(r"[^a-z0-9']+", text.lower())]
    out = []
    for w in [w for w in words if w and w not in FILLER][:5]:
        if not w.isdigit() and len(w) >= 4 and not any(w in v for v in vocab):
            split = [[w[:i], w[i:]] for i in range(2, len(w) - 1) if w[:i] in vocab and w[i:] in vocab]  # millwoods
            if not split:
                m = (difflib.get_close_matches(w, near, 1, 0.75) or [w])[0]
                split = [pairs.get(m, [m])]
            out += split[0]
            continue
        out.append(w)
    return out


STOPS = "(SELECT stops.*, routes FROM stops LEFT JOIN stop_routes USING(stop_id))"


def next_stop(db, trip, v):
    """The bus's next stop sequence. ETS sends its next timepoint instead (a 201 at 107 Ave said 13 with stops 11 and 12
    still ahead, 2026-10-22), so put the bus on the leg between two stops, up to that timepoint, that it is least off.
    ETS can also keep a bus at its first stop long after it left (a 902 1.2 km west of University TC, still at seq 1,
    2026-10-23): then a bus on the route, past its second stop and heading along it, is where it is."""
    rows = db.execute("SELECT st.seq, s.lat, s.lon FROM stop_times st JOIN stops s USING(stop_id) WHERE trip_id=? "
                      "ORDER BY seq", (trip,)).fetchall()
    start = bool(rows) and v[4] <= rows[0][0]
    if not start:
        rows = [r for r in rows if r[0] <= v[4]]
    if len(rows) < 2:
        return v[4]
    k = math.cos(math.radians(v[0]))
    d = lambda a, b: math.hypot(a[0] - b[0], (a[1] - b[1]) * k)
    bus = (v[0], v[1])
    off = lambda ab: d(ab[0][1:], bus) + d(bus, ab[1][1:]) - d(ab[0][1:], ab[1][1:])
    if start:
        # A loop's last legs lead back into its first stop, where a bus may be driving in to start: a loop (ending within
        # 1 km of its start; 42 of 570 stop patterns) looks at its first half only. A one-way trip looks up to its stop
        # farthest from the start: half its stops held a 004 past University TC (seq 37 of 71) at Lewis Farms (2026-10-29).
        # 150 m slack, as stops are straight lines and roads are not (87 Ave runs on past 120 St before Groat Rd).
        heading = lambda a, b: math.degrees(math.atan2((b[2] - a[2]) * k, b[1] - a[1]))
        early = rows[:len(rows) // 2 + 1] if d(rows[0][1:], rows[-1][1:]) * 111000 < 1000 else \
            rows[:max(range(len(rows)), key=lambda i: d(rows[0][1:], rows[i][1:])) + 1]
        legs = [ab for ab in zip(early[1:], early[2:]) if v[2] and abs((heading(*ab) - v[2] + 180) % 360 - 180) < 60]
        if not legs or min(map(off, legs)) * 111000 >= 150:  # bearing 0 is ETS for "unknown"
            return v[4]  # at layover, or driving in to start: it hasn't left yet
        a, b = min(legs, key=off)
    else:
        a, b = min(zip(rows, rows[1:]), key=off)
    return a[0] if d(bus, b[1:]) > d(a[1:], b[1:]) else b[0]  # not at the leg's first stop yet


def stop_row(r):
    return {"id": r[0], "code": r[1], "name": r[2], "lat": r[3], "lon": r[4], "routes": (r[5] or "") if len(r) > 5 else "",
            "alert": next((a["head"] for a in LIVE.alerts.get(r[0], []) if not 0 < a["until"] < time.time()), "")}  # "Closure of stop 1321..." in search results


def city_stop(c, r):
    return {"id": f"{c}:" + r[0], "code": r[1], "name": r[2], "lat": r[3], "lon": r[4], "routes": (r[5] or "") if len(r) > 5 else "",
            "alert": "", "city": c}


def cgy_stop(r):
    return city_stop("cgy", r)


def cgy_route(db, parts, q):
    return city_route("cgy", db, parts, q)


def city_live(c):
    """The live feeds a city's departures and map read: Calgary's own, BC Transit's shared ones, or none (scheduled)."""
    if c == "cgy":
        return CGYLIVE, CGYVEH
    if FEEDS[c]["agency"] == "BC Transit" and FEEDS[c]["live"]:
        return BCLIVE, BCVEH
    return NOLIVE, NOLIVE


def city_route(c, db, parts, q):
    """(json, cache seconds) for a feeds.json city's few routes: search, near, a stop's departures and timetable."""
    live, veh = city_live(c)
    tz = ZoneInfo(FEEDS[c]["tz"])
    if parts == ["weather"]:
        return walk_weather(c), 600
    if parts == ["stops", "search"]:
        text = q["q"].strip()
        words = [w for w in re.split(r"\W+", text.lower()) if w and w not in FILLER]
        name_sql = " AND ".join(["lower(name) LIKE ?"] * len(words)) or "0"
        rows = db.execute(f"SELECT * FROM {STOPS} WHERE code=? OR stop_id=? UNION ALL "
                          f"SELECT * FROM (SELECT * FROM {STOPS} WHERE {name_sql} AND code<>? LIMIT 300)",
                          (text, text, *[f"%{w}%" for w in words], text)).fetchall()
        if "lat" in q:
            lat, lon = float(q["lat"]), float(q["lon"])
            k = math.cos(math.radians(lat))
            rows.sort(key=lambda r: (text not in (r[0], r[1]), (r[3] - lat) ** 2 + ((r[4] - lon) * k) ** 2))
        elif words:
            hub = ("transit centre", "station")
            rows.sort(key=lambda r: (text not in (r[0], r[1]), not r[2].lower().startswith(words[0]),
                                     not any(h in r[2].lower() for h in hub), len(r[2])))
        return [city_stop(c, r) for r in rows[:30]], 300
    if parts == ["stops", "near"]:
        lat, lon = float(q["lat"]), float(q["lon"])
        dlat, dlon = 0.006, 0.006 / math.cos(math.radians(lat))
        rows = db.execute(f"SELECT * FROM {STOPS} WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                          (lat - dlat, lat + dlat, lon - dlon, lon + dlon)).fetchall()
        rows.sort(key=lambda r: (r[3] - lat) ** 2 + ((r[4] - lon) * math.cos(math.radians(lat))) ** 2)
        return [city_stop(c, r) for r in rows[:min(int(q.get("n", 20)), 60)]], 0
    if parts and parts[0] in ("vehicles", "trips"):  # the map: every bus, one bus, a trip's route line
        if parts == ["vehicles"]:
            veh.refresh()
            ok = veh.ts and time.time() - veh.ts <= CgyLive.STALE
            buses = []
            for trip, v in (veh.trips.items() if ok else ()):
                r = db.execute("SELECT r.short, t.headsign FROM trips t JOIN routes r USING(route_id) WHERE t.trip_id=?", (trip,)).fetchone()
                if r:
                    buses.append([round(v[0], 5), round(v[1], 5), round(v[2] or 0), r[0], r[1] or "", trip])
            return {"now": int(time.time()), "age": int(time.time()) - veh.ts if veh.ts else None, "buses": buses}, 5
        if len(parts) == 3 and parts[0] == "trips" and parts[2] == "shape":
            return db.execute("SELECT lat, lon FROM shapes WHERE shape_id=(SELECT shape_id FROM trips WHERE trip_id=?) "
                              "ORDER BY seq", (parts[1],)).fetchall(), 86400
        if len(parts) == 2 and parts[0] == "trips":
            veh.refresh()
            v = veh.trip(parts[1])
            if not v:
                return {"error": "no position for this bus yet"}, 0
            same = {t for (t,) in db.execute("SELECT trip_id FROM trips WHERE route_id=(SELECT route_id FROM trips WHERE trip_id=?)", (parts[1],))}
            return {"lat": round(v[0], 5), "lon": round(v[1], 5), "bearing": round(v[2] or 0), "age": max(0, int(time.time()) - veh.ts),
                    "others": [[round(o[0], 5), round(o[1], 5)] for t, o in veh.trips.items() if t != parts[1] and t in same][:40]}, 5
        if len(parts) == 2 and parts[0] == "vehicles":
            veh.refresh()
            v = veh.trip(parts[1])
            r = db.execute("SELECT r.short, t.headsign FROM trips t JOIN routes r USING(route_id) WHERE t.trip_id=?", (parts[1],)).fetchone()
            if not v or not r:
                return {"error": "no position for this bus now"}, 0
            return {"route": r[0], "headsign": r[1] or "", "bus": v[3] or None,
                    "nerd": {"Trip": parts[1], "Position": f"{v[0]:.5f}, {v[1]:.5f}", "Seen": f"{max(0, int(time.time()) - veh.ts)} s ago"}}, 5
    if len(parts) == 3 and parts[0] == "stops" and parts[1].startswith(c + ":"):
        stop = db.execute(f"SELECT * FROM {STOPS} WHERE stop_id=?", (parts[1][len(c) + 1:],)).fetchone()
        if not stop:
            return {"error": "no such stop"}, 0
        now = int(time.time())
        if parts[2] == "departures":
            notices, by = city_alerts(c), time.monotonic() + 3  # 3 s, under the edge's 4
            asked = notices and notices.ask()
            live.refresh()
            told = notices.at(stop[0], asked, by) if notices else []
            deps, cancelled, closed = [], [], []
            for d in scheduled(db, stop[0], now - LATE_MAX, now + 3 * 3600, tz):
                seq = d.pop("seq")
                st = live.trip(d["trip"])
                if st is not None and d["trip"] in live.cancelled:
                    if d["sched"] >= now:
                        cancelled.append({**d, "time": d["sched"], "live": False, "cancelled": True})
                    continue
                first = live.seqs.get(d["trip"], {}).get(stop[0], 0)
                if st and first > seq:  # only a later pass of a loop is left: this one has gone
                    continue
                if st and first not in (0, seq):  # a later pass has its own time, or stays scheduled if the feed lists none
                    this = d["trip"], stop[0], seq
                    st = {stop[0]: live.passes[this]} if this in live.passes else None
                t = st.get(stop[0], d["sched"]) if st else d["sched"]  # a stop the feed does not list stays scheduled
                skipped = st and stop[0] in st and t is None
                # Calgary dates evening predictions a day off (2026-12-07); no bus is 12 h late, so take the nearest day.
                # ponytail: an hour out on the two clock-change nights if the feed is also a day off then.
                if t:
                    t -= round((t - d["sched"]) / 86400) * 86400
                d["time"], d["live"] = t or d["sched"], bool(st and st.get(stop[0]))
                if closed_to(db, told, d["trip"], d["time"]):  # BC's live feed also skips a closed stop
                    if d["time"] >= now:
                        closed.append({**d, "live": False, "closed": True})
                elif d["time"] >= now - 30 and not skipped:
                    deps.append(d)
            deps.sort(key=lambda d: d["time"])
            age = now - live.ts if live.ts and live.trips else None
            # Past the timetable's last service day (a feed we can't refresh, York 2026-12-07): say so, not "no buses".
            last = None if deps else db.execute("SELECT max(date) FROM service_dates").fetchone()[0]
            ended = {"ended": f"{last[:4]}-{last[4:6]}-{last[6:]}"} if last and last < datetime.fromtimestamp(now, tz).strftime("%Y%m%d") else {}
            return {**ended, "stop": {**city_stop(c, stop), "where": "", "snow": {"event": False}}, "now": now,
                    "live_age": age if age is not None and age <= CgyLive.STALE else None,
                    "departures": deps[:min(int(q.get("n", 8)), 30)],
                    # Their own lists: the Android widget and older saved pages would show these as buses to catch.
                    "cancelled": cancelled[:30], "closed": sorted(closed, key=lambda d: d["time"])[:30],
                    "alerts": stop_alerts(db, told)}, 0
        if parts[2] == "timetable":
            hours = min(int(q.get("hours", 30)), 48)
            rows = [[d["sched"], d["route"], d["headsign"], d["color"], d["text_color"]]
                    for d in scheduled(db, stop[0], now, now + hours * 3600, tz)]
            return {"stop": city_stop(c, stop), "from": now, "to": now + hours * 3600, "rows": rows}, 0
    return {"error": "not found"}, 0


# The pages at /city/<name> for search engines and AI assistants (2026-12-28). The facts come from the timetable in use, so they
# follow each nightly import.
WEB_VERSION = re.search(r"yeg-v(\d+)", open(os.path.join(WEB, "sw.js"), encoding="utf-8").read())[1]
CITY_PAGES = {}  # city -> ((the timetable's file time, the day), page)
MAIN_ROUTES = 8


def city_slug(name):
    """'Fraser Valley (Chilliwack)' -> 'fraser-valley-chilliwack', "St. John's" -> 'st-johns'."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("'", "")).strip("-")


CITY_SLUGS = {city_slug(f["name"]): c for c, f in ALL_CITIES.items()}


def route_label(short):
    return re.sub(r"(^|\|)0+(?=\w)", r"\1", short).replace("|", "/")  # as routeLabel in app.js


def city_facts(db, today):
    """Stops and routes with departures, the days the timetable covers, the routes with the most trips from today on (or in
    the whole timetable once it has ended), and the stop with the most routes."""
    first, last = db.execute("SELECT min(date), max(date) FROM service_dates").fetchone()
    routes = db.execute("""
        WITH days AS (SELECT service_id, count(*) AS n FROM service_dates WHERE date>=? GROUP BY service_id),
             runs AS (SELECT route_id, service_id, count(*) AS n FROM trips GROUP BY route_id, service_id)
        SELECT r.short, max(r.long) FROM runs JOIN days USING(service_id) JOIN routes r USING(route_id)
        GROUP BY CASE r.short WHEN '' THEN r.long ELSE r.short END ORDER BY sum(runs.n * days.n) DESC, r.short""",
                        (today if last >= today else first,)).fetchall()
    hub = db.execute("""SELECT s.name, s.code, sr.routes FROM stop_routes sr JOIN stops s USING(stop_id)
        ORDER BY length(sr.routes) - length(replace(sr.routes, ',', '')) DESC, s.name LIMIT 1""").fetchone()
    return {"stops": db.execute("SELECT count(*) FROM stop_routes").fetchone()[0], "routes": len(routes),
            "main": routes[:MAIN_ROUTES], "first": first, "last": last, "hub": hub}


def long_date(ymd):
    d = datetime.strptime(ymd, "%Y%m%d")
    return f"{d.day} {d:%B %Y}"


def count_of(n, word):
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def route_item(short, long):
    label = route_label(short)
    if not label or not long or long.lower() in (label.lower(), f"route {label}".lower()):
        return f"<li><b>{html.escape(label or long)}</b></li>"
    if not label[0].isdigit() and long.lower().startswith(label.lower() + " "):  # "Capital", "Capital Line"
        return f"<li><b>{html.escape(long)}</b></li>"
    return f"<li><b>{html.escape(label)}</b> {html.escape(long)}</li>"


def city_html(code, city, facts, credit_line, today):
    e = html.escape
    name, agency, live = city["name"], city["agency"], city["live"]
    size = f"{count_of(facts['stops'], 'stop')} and {count_of(facts['routes'], 'route')}"
    title = f"{name} {'live bus times' if live else 'bus timetable'}: {agency} stops and routes"
    about = f"{'Live bus times' if live else 'Bus timetable'} for {name}: {size} of {agency}. Free, no ads, no account."
    if live:
        times = "<b>Live times.</b> The minutes to your next departure come from the agency's live feed. When it has nothing for a trip, you see the scheduled time."
    else:
        times = "<b>Timetable only.</b> You see the scheduled times here. Delays and cancelled trips don't show."
    if facts["last"] < today:
        span = f"The timetable here ended on {long_date(facts['last'])}, so the app shows no times for {e(name)} now."
    elif facts["first"] > today:
        span = f"The timetable here starts on {long_date(facts['first'])} and runs to {long_date(facts['last'])}."
    else:
        span = f"The timetable here runs to {long_date(facts['last'])}."
    stop, number, at_hub = facts["hub"]
    by_number = lambda r: (int(re.match(r"\d*", r)[0] or 1e9), r)
    served_by = ", ".join(sorted(map(route_label, at_hub.split(",")), key=by_number))
    hub = (f"<p>The stop with the most routes is {e(stop)}{'' if number == stop else f' (stop {e(number)})'}: {e(served_by)}.</p>"
           if "," in at_hub else "")
    typed = "its number, a street, an address or a place" if code == "yeg" else "its number or its name"
    heading, main = "Routes", ""
    if facts["routes"] > MAIN_ROUTES:
        heading, main = "Main routes", f"<p>The {MAIN_ROUTES} with the most trips, out of {facts['routes']}:</p>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{e(title)}</title>
<meta name="description" content="{e(about)}">
<link rel="canonical" href="https://canadabus.org/city/{city_slug(name)}">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<script>try {{ const t = localStorage.getItem("yeg.theme"); if (t) document.documentElement.dataset.theme = t; }} catch {{}}</script>
<link rel="stylesheet" href="/style.css?v={WEB_VERSION}">
</head>
<body>
<header>
  <a class="brand" href="/"><img src="/icon.svg" alt=""><b>Canada Bus</b></a>
</header>
<main class="policy">
  <h1>{e(name)} bus times</h1>
  <p>{e(agency)}: {size}.</p>
  <p>{times}</p>
  <p>{span}</p>
  <p><a class="open-app" href="/?city={code}">Open {e(name)} in the app</a></p>

  <h2>Find your stop</h2>
  <ul>
    <li>Type {typed}. The number is usually on the stop sign.</li>
    <li>Or tap <b>Near me</b> for the stops around you.</li>
    <li>Tap <b>Add</b>, and the stop is there each time you open the app.</li>
  </ul>
  {hub}

  <h2>{heading}</h2>
  {main}
  <ul>{"".join(route_item(*r) for r in facts["main"])}</ul>

  <h2>Where the times come from</h2>
  <p>{e(credit_line)}</p>
  <p>Canada Bus is independent. It isn't an official app of {e(agency)}.</p>

  <p><a href="/about.html#cities">All cities</a> &middot; <a href="/guide.html">How to use it</a> &middot; <a href="/privacy.html">Privacy</a></p>
</main>
</body>
</html>
"""


def city_page(slug):
    """The page for a served city, or None. Built once a day and after each import."""
    code = CITY_SLUGS.get(slug)
    if (code != "yeg" and code not in CITIES) or not os.path.exists(city_db(code)):
        return None
    city, path = ALL_CITIES[code], city_db(code)
    today = datetime.now(ZoneInfo(city["tz"])).strftime("%Y%m%d")
    key = os.path.getmtime(path), today
    if CITY_PAGES.get(code, (None,))[0] != key:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            page = city_html(code, city, city_facts(db, today), credit(code), today)
        finally:
            db.close()
        CITY_PAGES[code] = key, page
    return CITY_PAGES[code][1]


DONATE_URL = "https://ko-fi.com/littlelanternlabs"
NOT_PEOPLE = re.compile("bot|crawl|spider|slurp|headless|preview|monitor", re.I)


def is_click(headers):
    """Browsers send Sec-Fetch-Site; curl, uptime checks and most scrapers do not."""
    agent = headers.get("User-Agent", "")
    return bool(headers.get("Sec-Fetch-Site") and agent and not NOT_PEOPLE.search(agent))


def count_donate_click():
    """One more in the UTC day's total, which is all that is kept."""
    db = sqlite3.connect(os.path.join(DATA, "clicks.db"), timeout=3)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS donate_days(day TEXT PRIMARY KEY, clicks INTEGER NOT NULL)")
            db.execute("INSERT INTO donate_days VALUES(date('now'), 1) ON CONFLICT(day) DO UPDATE SET clicks = clicks + 1")
    finally:
        db.close()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WEB, **kw)

    def json(self, obj, status=200, cache=0, headers=None):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Cache-Control", f"max-age={cache}" if cache else "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        # App files: make Cloudflare and the browser revalidate, or a deploy hides behind a 4 h edge cache.
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        # ponytail: no full Content-Security-Policy yet; the map loads scripts and tiles from cdnjs, jsdelivr and openfreemap, and index.html has inline scripts; a policy must list each. Every page string goes through esc().
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        super().end_headers()

    def send_error(self, code, message=None, explain=None):
        # A missing page gets our own 404 (with links back in) instead of Python's bare error page.
        if code != 404 or self.path.startswith("/api/"):
            return super().send_error(code, message, explain)
        try:
            with open(os.path.join(WEB, "404.html"), "rb") as f:
                body = f.read()
        except OSError as e:
            print("404 page:", e, file=sys.stderr)
            return super().send_error(code, message, explain)
        self.send_response(404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if not u.path.startswith("/api/"):
            return super().do_GET()
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if "q" in q:  # typed search text: no stop, street or place name is longer, and fuzzy matching costs per word
            q["q"] = q["q"][:80]
        parts = u.path.split("/")[2:]
        if parts[:2] == ["gtfsrt", "tripupdates"]:
            return self.gtfsrt(q)
        if q.get("city", "yeg") not in ("yeg", *FEEDS):
            return self.json({"error": "no such city"}, 404)
        c = q.get("city") if q.get("city") in FEEDS else next(
            (x for x in FEEDS if len(parts) > 1 and unquote(parts[1]).startswith(x + ":")), None)
        if c:
            return self.city(c, parts, q)
        try:
            db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
            try:
                return self.route(db, parts, q)
            finally:
                db.close()
        except (ValueError, KeyError) as e:
            self.json({"error": f"bad request: {e}"}, 400)
        except Exception as e:
            print("api error:", repr(e), file=sys.stderr)
            self.json({"error": "server error"}, 500)

    def send_head(self):  # GET and HEAD of everything outside /api/
        path = urlparse(self.path).path
        if path == "/donate":
            return self.donate()
        if not path.startswith("/city/"):
            return super().send_head()
        try:
            page = city_page(path.removeprefix("/city/").rstrip("/"))
        except Exception as e:
            print("city page error:", path, repr(e), file=sys.stderr)
            return self.send_error(500)
        if not page:
            return self.send_error(404)
        body = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return io.BytesIO(body)

    def donate(self):
        if self.command == "GET" and is_click(self.headers):
            try:
                count_donate_click()
            except (sqlite3.Error, OSError) as e:
                print("donate click not counted:", repr(e), file=sys.stderr)
        self.send_response(302)
        self.send_header("Location", DONATE_URL)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def gtfsrt(self, q):
        """The trip updates as the city sent them (Calgary's re-dated), for our own trip planner (Bramble). private network only: the public host and the
        Cloudflare tunnel add cf-* or x-forwarded-for headers to every request, so any request carrying one is refused.
        503 when the copy is older than 120 s or empty: the planner must never plan on a stale or cut-short feed."""
        if any(k.lower().startswith("cf-") or k.lower() == "x-forwarded-for" for k in self.headers.keys()):
            return self.json({"error": "not found"}, 404)  # ponytail: a header test, not a firewall; a bind to the private network address is the upgrade
        city = q.get("city")
        if city == "yeg":
            raw, ts, n = RAW.get(RT_URL), LIVE.ts, len(LIVE.trips)
        elif city == "cgy" and "cgy" in CITIES:
            CGYLIVE.refresh()
            raw, ts, n = CGYLIVE.raw, CGYLIVE.ts, len(CGYLIVE.trips)
            raw = raw and redate(raw)
        else:
            return self.json({"error": "city must be yeg or cgy"}, 400)
        if not raw or not n or time.time() - ts > 120:
            return self.json({"error": "no fresh trip updates"}, 503, headers={"Retry-After": "15", "X-No-Failover": "1"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.send_header("X-Feed-Timestamp", str(ts))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def city(self, c, parts, q):
        """A feeds.json city: its own database and ids ("cgy:<stop_id>"), scheduled plus, for Calgary, on-demand realtime,
        none of Edmonton's live, snow, places or alert code. Edmonton's routes never see this."""
        if c not in served():
            return self.json({"error": "not available"}, 404)
        try:
            db = sqlite3.connect(f"file:{city_db(c)}?mode=ro", uri=True)
            try:
                return self.json_or_404(*city_route(c, db, [unquote(x) for x in parts], q))
            finally:
                db.close()
        except (ValueError, KeyError) as e:
            self.json({"error": f"bad request: {e}"}, 400)
        except Exception as e:
            print(f"api error ({c}):", repr(e), file=sys.stderr)
            self.json({"error": "server error"}, 500)

    def json_or_404(self, obj, cache=0):
        self.json(obj, 404 if str(obj.get("error", "")).startswith(("no such stop", "not found", "no position")) else 200, cache=cache) \
            if isinstance(obj, dict) else self.json(obj, cache=cache)

    def route(self, db, parts, q):
        if parts == ["health"]:
            # 503 when what riders see is stale: live times over 5 min old, or a timetable the nightly refresh hasn't renewed in 3 days
            live_age = int(time.time()) - LIVE.ts if LIVE.ts else None
            gtfs_age = int(time.time() - os.path.getmtime(DB)) if os.path.exists(DB) else None
            ok = live_age is not None and live_age <= 300 and gtfs_age is not None and gtfs_age <= 3 * 86400
            return self.json({"ok": ok, "live_ts": LIVE.ts, "live_age": live_age, "gtfs_age": gtfs_age,
                              "live_trips": len(LIVE.trips), "live_error": LIVE.error,
                              "vehicles": len(LIVE.vehicles), "vehicle_error": LIVE.vp_error}, 200 if ok else 503)
        if parts == ["version"]:
            return self.json({"sha": SHA})
        if parts == ["cities"]:  # the cities this box serves; the page shows a picker only when there is more than one
            # info: what the page needs to draw each city (feeds.json); live false means scheduled times only, labelled so.
            # rt: the agency publishes a live feed (we may not read it yet), so the page can't say it publishes none.
            cs = served()
            return self.json({"cities": ["yeg"] + cs, "info": {c: {**{k: FEEDS[c][k] for k in ("name", "agency", "box", "centre", "live")},
                                                               "credit": credit(c), "rt": "rt" in FEEDS[c]}
                                                               for c in cs}}, cache=60)
        if parts == ["vehicles"]:
            # age: how old the positions are; a failing ETS feed leaves the last ones in place, so the map must say so
            return self.json({"now": int(time.time()), "age": int(time.time()) - LIVE.vp_ts if LIVE.vp_ts else None,
                              "buses": fleet(db)}, cache=5)
        if len(parts) == 2 and parts[0] == "vehicles":
            info = bus_info(db, parts[1])
            return self.json(info, cache=5) if info else self.json({"error": "no position for this bus now"}, 404)
        if parts == ["weather"]:
            return self.json(walk_weather(), cache=600)
        if len(parts) == 3 and parts[0] == "trips" and parts[2] == "shape":
            pts = db.execute("SELECT lat, lon FROM shapes WHERE shape_id=(SELECT shape_id FROM trips WHERE trip_id=?) "
                             "ORDER BY seq", (parts[1],)).fetchall()
            return self.json(pts, cache=86400)
        if len(parts) == 2 and parts[0] == "trips":
            v, before = LIVE.vehicles.get(parts[1]), False
            if not v:  # not started yet: ETS names the bus it assigned, which is still driving an earlier trip
                v = LIVE.vehicles.get(LIVE.on_trip.get(LIVE.assigned.get(parts[1]), ""))
                before = bool(v)
            if not v:  # no assignment given: the bus is usually still on the trip before it in its block
                try:
                    prev = db.execute("""SELECT o.trip_id FROM trips t JOIN trips o ON o.service_id=t.service_id AND o.block_id=t.block_id
                        WHERE t.trip_id=? AND o.trip_id<>t.trip_id
                          AND (SELECT min(dep) FROM stop_times WHERE trip_id=o.trip_id) < (SELECT min(dep) FROM stop_times WHERE trip_id=t.trip_id)
                        ORDER BY (SELECT min(dep) FROM stop_times WHERE trip_id=o.trip_id) DESC LIMIT 1""", (parts[1],)).fetchone()
                except sqlite3.OperationalError:  # the old schema while an upgrade imports
                    prev = None
                v, before = prev and LIVE.vehicles.get(prev[0]), True
            if not v:
                return self.json({"error": "no position for this bus yet"}, 404)
            now = int(time.time())
            out = {"lat": v[0], "lon": v[1], "bearing": v[2], "age": max(0, now - v[3]),
                   # the rest of the route's buses going the same way, for context on the map
                   "others": [[o[0], o[1]] for t, o in LIVE.vehicles.items()
                              if t != parts[1] and o[5] == v[5] and o[6] == v[6] and now - o[3] < 300]}
            if before:
                out["before"] = True  # finishing an earlier trip; counting stops to yours means nothing yet
            elif v[4] and next_stop(db, parts[1], v) <= (db.execute("SELECT min(seq) FROM stop_times WHERE trip_id=?", (parts[1],)).fetchone()[0] or 0):
                out["waiting"] = True  # ETS seq 1: at layover or driving to the start, so a stop count means nothing yet
            elif "stop" in q and v[4]:
                mine = db.execute("SELECT seq FROM stop_times WHERE trip_id=? AND stop_id=? ORDER BY seq<? , seq",  # a loop route passes twice
                                  (parts[1], q["stop"], v[4])).fetchone()
                if mine:  # stops still to serve before yours; 0 = yours is next, None = it has gone past
                    nxt = next_stop(db, parts[1], v)
                    left = db.execute("SELECT count(*) FROM stop_times WHERE trip_id=? AND seq>=? AND seq<?",
                                      (parts[1], nxt, mine[0])).fetchone()[0]
                    out["stops_away"] = left if mine[0] >= nxt else None
            return self.json(out)
        if parts == ["snow", "map"]:
            return self.json(snow_map(float(q["s"]), float(q["w"]), float(q["n"]), float(q["e"]), int(q.get("z", 14))), cache=60)
        if parts == ["stops", "search"]:
            text = q["q"].strip()
            text = (ALIASES.get(text.lower(), (None,))[0]) or text
            words = search_words(db, text)
            name_sql = " AND ".join(["name LIKE ?"] * len(words)) or "0"
            rows = db.execute(f"SELECT * FROM {STOPS} WHERE code=? OR stop_id=? UNION ALL "
                              f"SELECT * FROM (SELECT * FROM {STOPS} WHERE {name_sql} AND code<>? LIMIT 300)",
                              (text, text, *[f"%{w}%" for w in words], text)).fetchall()
            if "lat" in q:  # closest first when the phone shared where it is
                lat, lon = float(q["lat"]), float(q["lon"])
                k = math.cos(math.radians(lat))
                rows.sort(key=lambda r: (text not in (r[0], r[1]), (r[3] - lat) ** 2 + ((r[4] - lon) * k) ** 2))
            elif words:  # no location: names that start with the first word, then transit centres and stations, then short names
                hub = ("transit centre", "station")
                rows.sort(key=lambda r: (text not in (r[0], r[1]), not r[2].lower().startswith(words[0]),
                                         not any(h in r[2].lower() for h in hub), len(r[2])))
            return self.json([stop_row(r) for r in rows[:30]], cache=300)  # alert heads ride along
        if parts == ["places", "local"]:
            near = (float(q["lat"]), float(q["lon"])) if "lat" in q else None
            return self.json(local_places(ALIASES.get(q["q"].strip().lower(), (0, 0))[1] or q["q"], near), cache=86400)
        if parts == ["places"]:
            try:
                homes = city_addresses(q["q"], (float(q["lat"]), float(q["lon"])) if "lat" in q else None)
            except Exception as e:
                homes = None
                print(f"city address lookup failed, using Photon: {e!r}", flush=True)
            if q["q"].strip().isdigit():  # a bare number means nothing to Photon
                if homes is None:  # the city's list failed: say so, never a day-cached "no such address"
                    return self.json({"error": "address search is down"}, 502, headers={"X-No-Failover": "1"})
                return self.json(homes, cache=86400)
            if homes:
                return self.json(homes, cache=86400)
            # Photon is fair-use: at most 2 calls a second from this server, whoever asks; the page shows our own places meanwhile.
            # A flood starves Photon search for everyone (our own places still answer); repeats come from the cache.
            # ponytail: one global cap, not per client; per-IP needs CF-Connecting-IP, or self-host Photon with the Alberta extract.
            url = "https://photon.komoot.io/api/?" + urlencode(
                {"q": (ALIASES.get(q["q"].strip().lower(), (0, 0))[1] or q["q"])[:80], "limit": 8, "lat": round(float(q.get("lat", 53.54)), 2), "lon": round(float(q.get("lon", -113.49)), 2), "bbox": "-113.9,53.35,-113.15,53.75",
                 **({"zoom": 14, "location_bias_scale": 0.1} if "lat" in q else {})})
            with PHOTON_LOCK:
                if url in PHOTON["cache"]:
                    return self.json(PHOTON["cache"][url], cache=86400)
            try:
                feats = PHOTON_HOST.get_json(url, 6)["features"]
            except Busy as e:  # ours, not an outage: the edge must not ask the other box's Photon instead
                return self.json({"error": f"busy, try again ({e})"}, 429, headers={"Retry-After": "2", "X-No-Failover": "1"})
            except Exception as e:
                print("photon:", repr(e), file=sys.stderr)
                return self.json({"error": "place search failed"}, 502, headers={"X-No-Failover": "1"})
            out = []
            for f in feats:
                pr = f["properties"]
                if pr.get("osm_value") in ("stop", "platform", "bus_stop", "station"):
                    continue  # transit stops already come from the GTFS search
                street = " ".join(x for x in (pr.get("housenumber"), pr.get("street")) if x)
                sub = ", ".join(dict.fromkeys(x for x in (street, pr.get("district"), pr.get("city")) if x))
                lon, lat = f["geometry"]["coordinates"]
                out.append({"name": pr.get("name") or street or sub, "sub": sub if pr.get("name") else pr.get("city", ""),
                            "lat": lat, "lon": lon})
            with PHOTON_LOCK:
                PHOTON["cache"][url] = out[:5]
                if len(PHOTON["cache"]) > 500:
                    del PHOTON["cache"][next(iter(PHOTON["cache"]))]
            return self.json(out[:5], cache=86400)
        if parts == ["stops", "near"]:
            lat, lon = float(q["lat"]), float(q["lon"])
            dlat, dlon = 0.006, 0.006 / math.cos(math.radians(lat))  # about 650 m
            rows = db.execute(f"SELECT * FROM {STOPS} WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
                              (lat - dlat, lat + dlat, lon - dlon, lon + dlon)).fetchall()
            rows.sort(key=lambda r: (r[3] - lat) ** 2 + ((r[4] - lon) * math.cos(math.radians(lat))) ** 2)
            return self.json([stop_row(r) for r in rows[:min(int(q.get("n", 20)), 60)]])  # 60: the bus map zoomed in
        if len(parts) == 3 and parts[0] == "stops":
            stop = db.execute(f"SELECT * FROM {STOPS} WHERE stop_id=?", (parts[1],)).fetchone()
            if not stop:
                return self.json({"error": "no such stop"}, 404)
            if parts[2] == "departures":
                return self.json({"stop": {**stop_row(stop), "where": stop_where(db, stop), "snow": stop_snow(stop)}, "now": int(time.time()), "live_age":
                                  int(time.time()) - LIVE.ts if LIVE.ts else None,
                                  "departures": departures(db, stop[0], min(int(q.get("n", 8)), 30)),
                                  "alerts": stop_alerts(db, LIVE.alerts.get(stop[0], []), stop[1])})
            if parts[2] == "connections":
                return self.json(connections(db, stop[0], q["route"]), cache=3600)
            if parts[2] == "transfer":
                return self.json(transfer(db, stop[0], q["route"], q["off"], q["at"], q["to"], int(q.get("walk_m", 0)),
                                          q.get("headsign", "")))
            if parts[2] == "timetable":
                now = int(time.time())
                hours = min(int(q.get("hours", 30)), 48)
                rows = [[d["sched"], d["route"], d["headsign"], d["color"], d["text_color"]]
                        for d in scheduled(db, stop[0], now, now + hours * 3600)]
                return self.json({"stop": stop_row(stop), "from": now, "to": now + hours * 3600, "rows": rows})
        self.json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        pass


def first_import(load, sleep=time.sleep, name="ETS"):
    """No database yet: nothing to serve until an import works. Retry here, not by exiting: a crash loop re-downloads
    ETS's 18 MB zip every restart. 1 min, 2, 4 ... up to 1 h (+-20% jitter). ETS publishes no limit for it (unknown)."""
    wait = 60
    while True:
        try:
            return load()
        except Exception as e:
            print(f"{name}: first GTFS import failed, retrying in about {wait} s:", repr(e), file=sys.stderr, flush=True)
            sleep(wait * random.uniform(0.8, 1.2))
            wait = min(3600, wait * 2)


def main():
    os.makedirs(DATA, exist_ok=True)
    if not os.path.exists(DB) or not sqlite3.connect(DB).execute(
            "SELECT 1 FROM sqlite_master WHERE name='tr_block'").fetchone():  # newest table or index the import makes
        print("importing GTFS...", file=sys.stderr)
        zpath = os.path.join(DATA, "GTFS.zip")
        load = lambda: import_gtfs(zpath, DB) if os.path.exists(zpath) else refresh_gtfs()
        # a new schema: keep serving the old database (older features degrade) while the import runs
        threading.Thread(target=load, daemon=True).start() if os.path.exists(DB) else first_import(load)

    def until_due(db, fails):
        """Seconds until the next schedule fetch: a day after the database was last written, so a restart no longer
        resets the clock (it did, and the schedule sat 12 days stale behind restarts, 2026-11-21). After a failure,
        10 min doubling to a day, jittered. gtfs.edmonton.ca's limit is unknown: this stays at one zip a day."""
        if fails:
            return min(24 * 3600, 600 * 2 ** (fails - 1)) * random.uniform(0.8, 1.2)
        age = time.time() - os.path.getmtime(db) if os.path.exists(db) else 24 * 3600
        return max(60, 24 * 3600 - age)

    def nightly():
        fails = 0
        while True:
            time.sleep(until_due(DB, fails))
            try:
                refresh_gtfs()
                os.utime(DB)  # the clock above reads this, so a refresh that leaves it untouched must not loop
                fails = 0
            except Exception as e:
                fails += 1
                print("GTFS refresh failed:", repr(e), file=sys.stderr)

    def city_loop(c):  # one thread per city: a city down or slow never touches Edmonton or the others
        if not os.path.exists(city_db(c)):
            first_import(lambda: import_gtfs(city_zip(c), city_db(c)) if os.path.exists(city_zip(c))
                         else feed_host(c).take_turn(lambda: refresh_city(c)), name=c)
        fails = 0
        while True:
            time.sleep(until_due(city_db(c), fails))
            try:  # a host serving many feeds takes one call per 5 min: wait in its queue, not a day
                feed_host(c).take_turn(lambda: refresh_city(c))
                if os.path.exists(city_db(c)):
                    os.utime(city_db(c))
                fails = 0
            except Exception as e:
                fails += 1
                print(f"{c}: GTFS refresh failed:", repr(e), file=sys.stderr)

    for c in FEEDS:
        if c in CITIES:
            threading.Thread(target=city_loop, args=(c,), daemon=True).start()
    threading.Thread(target=LIVE.run, daemon=True).start()
    threading.Thread(target=nightly, daemon=True).start()
    threading.Thread(target=snow_loop, daemon=True).start()
    port = int(os.environ.get("PORT", 8787))
    print(f"listening on :{port}", file=sys.stderr)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
