"""Do the live times people see match ETS's own feed? Exits 1 and says which bus when they don't.

Run after every release and every 15 min (docs/SETUP.md). Asks the public site, so it checks what a phone gets.
    .venv/bin/python scripts/check_live.py [--page] [https://canadabus.org]

Exit 1: a wrong time. Exit 3: the site or ETS didn't answer, twice 20 s apart (a laptop switching networks isn't a
wrong time; 2026-10-26 11:16). With --page (the 15-min timer), exit 1 only for a stop and route not already paged in
the last 6 h, and exit 3 at most once an hour; every WRONG line is still printed, and a fault already paged exits 4,
so a timer that keeps failing never reads as green. Without it, every wrong time fails.
A host that doesn't answer (5xx, 429, timeout) pages only once it has failed for a while, and is backed off between
runs (2026-11-12: a one-run 503 paged his phone 4 times in 3 days). Our own site, canadabus.org, pages from its second
failing run (about 15 min), since riders get that error too; ETS's feed, which is outside, after 30 min. Exit 4 while
it waits. Without --page a failure fails at once, though the backoff still holds.

Two ways a time goes wrong, both seen on the 918B loop at WEM on 2026-10-22:
- far off ETS's own time for that bus at that stop (we showed 33 min, ETS said 8);
- far off the timetable plus the bus's current delay (a bus that had left, shown again for its loop's return).
And one ETS agrees with, so only GPS shows it: Due with the bus far away (a 902 at University TC, 1.8 km off
along its route with ETS still holding it at its first stop, 2026-10-23).
The server may push a time later than ETS when the bus can't drive there that fast, so only big gaps count.
"""
import email.utils, json, math, os, random, sys, time, urllib.error, urllib.parse, urllib.request

from google.transit import gtfs_realtime_pb2

RT_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/TripUpdate/TripUpdates.pb"
VP_URL = "https://gtfs.edmonton.ca/TMGTFSRealTimeWebService/Vehicle/VehiclePositions.pb"
RETRY = 20  # seconds before the one retry of a failed fetch
STATE = os.path.expanduser("~/.local/state/yeg-check-paged.json")  # page key -> when it last paged
HELD_AT = os.path.expanduser("~/.local/state/yeg-check-held.json")  # "trip stop" -> the time the site showed, HELD
QUIET = {"wrong": 6 * 3600, "unreachable": 3600, "upstream": 6 * 3600}
STOPS = 25  # per run: every /api call is a Cloudflare Pages Function request, 100k a day on the free plan
OFF = 15 * 60  # seconds apart before a time counts as wrong
# One canary stop per live feed: its live_age is the trip-update feed's age. host: the agency's own, so its staleness
# waits like any outside host. utc: hours; Alberta (2026-11-01) and BC keep one offset all year, so no tzdata needed.
CITIES = {
    "cgy": {"name": "calgary", "stop": "cgy:5251", "host": "data.calgary.ca", "utc": -6},  # City Hall LRT Station (NB Macleod TR @ 7 AV SE), route 10
    "yyj": {"name": "BC", "stop": "yyj:100032", "host": "bct.tmix.se", "utc": -7},  # Victoria, Douglas St at Fort St, 23 routes
}
CITY_STALE = 300  # seconds: past this a city's feed counts as stale (the server itself drops a fix after 180 s)
CITY_LOOKS = 3  # looks at a fault before it counts
CITY_RETRY = 35  # seconds before the next look: past the server's 30 s freshness, so its next poll runs
CITY_HOURS = (6, 23)  # local time: inside these an empty bus list is a fault; at night almost nothing runs
HOSTS = os.path.expanduser("~/.local/state/yeg-check-hosts.json")  # {"hosts": HOST, "down": DOWN}
DOWN_FOR = (30 * 60, 14 * 60)  # seconds failing before a page: an outside host, our own site (its next 15-min run)
HOST = {}  # host -> {since, fails, until}, failing hosts only: the backoff
DOWN = {}  # "unreachable <host> [what]" -> first run it failed in; gone after a run without it: the wait to page
FAR = 1500  # metres, straight line: a bus shown 1 min or less away can't be further (8 m/s for 3 min, for stale GPS)


class Unreachable(Exception):
    def __init__(self, host, msg):
        super().__init__(msg)
        self.host = host


def retry_after(e):
    """A 429/503's own wait in seconds, 0 if it gave none."""
    if not isinstance(e, urllib.error.HTTPError) or e.code not in (429, 503):
        return 0
    v = (e.headers.get("Retry-After") if e.headers else None) or ""
    if v.strip().isdigit():
        return min(int(v), 86400)
    try:
        return max(0, min(email.utils.parsedate_to_datetime(v).timestamp() - time.time(), 86400))
    except (TypeError, ValueError):
        return 0


def get(url):
    """One retry, RETRY s plus jitter later, unless the host asked for longer. A host that fails is not asked again
    until its backoff ends: about 10 min, doubling per failed run to 2 h, jittered, never sooner than its Retry-After.
    ponytail: per-run state on disk, so two runs at once could both ask; the 15-min timer never overlaps."""
    host = urllib.parse.urlsplit(url).netloc
    h, now = HOST.get(host), time.time()
    if h and now < h["until"]:
        raise Unreachable(host, f"not asking {host}: failing {round((now - h['since']) / 60)} min, "
                                f"backing off {round((h['until'] - now) / 60)} min more")
    for wait in (RETRY, None):
        try:
            body = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "yeg-transit-check/1"}),
                                          timeout=20).read()
            HOST.pop(host, None)
            return body
        except (OSError, ValueError) as e:  # URLError, HTTPError, timeouts and resets are all OSError
            ra = retry_after(e)
            if wait is None or ra > wait:
                h = HOST.setdefault(host, {"since": time.time(), "fails": 0})
                h["fails"] += 1
                h["until"] = time.time() + max(ra, min(600 * 2 ** (h["fails"] - 1), 7200) * random.uniform(0.8, 1.2))
                # No < or >: the popup reads its text as markup and drops "<urlopen error ...>" whole (2026-10-26 00:30).
                raise Unreachable(host, f"no answer from {url.split('/api/')[0]} ({str(e).strip('<>')})") from None
            time.sleep(wait + random.uniform(0, 5))


def waiting(keys, own):
    """The keys to page now: "unreachable <host> ..." and "upstream <host> ..." only once failing in every run for
    DOWN_FOR. Per key, not per host: our site's Edmonton stops can answer while its Calgary call 503s (2026-11-12)."""
    global DOWN
    now, kept = time.time(), []
    DOWN = {k: DOWN.get(k, now) for k in keys if k.startswith(("unreachable ", "upstream "))}
    for k in keys:
        if k in DOWN:
            host, need = k.split(" ")[1], DOWN_FOR[k.split(" ")[1] == own]
            if now - DOWN[k] < need:
                print(f"UPSTREAM {host} failing {round((now - DOWN[k]) / 60)} min: pages at {need // 60} min, not before")
                continue
        kept.append(k)
    return kept


def due(keys, page):
    """The page keys to page now: all of them without --page, else those not paged within their quiet time."""
    if not page:
        return keys
    try:
        with open(STATE) as f:
            last = json.load(f)
    except (OSError, ValueError):
        last = {}
    now = time.time()
    new = [k for k in keys if now - last.get(k, 0) >= QUIET[k.split(" ")[0]]]
    last = {k: t for k, t in last.items() if now - t < max(QUIET.values())}
    last.update({k: now for k in new})
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w") as f:
            json.dump(last, f)
    except OSError as e:
        print("can't save what was paged, so every wrong time pages:", e)
    return new


def main(argv=sys.argv[1:]):
    global HOST, DOWN
    try:
        with open(HOSTS) as f:
            j = json.load(f)
        HOST, DOWN = j["hosts"], j["down"]
    except (OSError, ValueError, KeyError, TypeError):
        HOST, DOWN = {}, {}
    try:
        return run(argv)
    finally:
        try:
            os.makedirs(os.path.dirname(HOSTS), exist_ok=True)
            with open(HOSTS, "w") as f:
                json.dump({"hosts": HOST, "down": DOWN}, f)
        except OSError as e:
            print("can't save which hosts are failing, so the next run asks them again:", e)


def run(argv):
    page = "--page" in argv
    site = next((a for a in argv if not a.startswith("--")), "https://canadabus.org").rstrip("/")
    own = urllib.parse.urlsplit(site).netloc
    hold = (lambda ks: waiting(ks, own)) if page else (lambda ks: ks)
    try:
        wrong, keys, checked = check(site)
    except Unreachable as e:  # ETS's own feed: nothing to compare with
        print(f"UNREACHABLE {e} ({time.strftime('%H:%M')})")
        return 3 if due(hold([f"unreachable {e.host}"]), page) else 4
    cw, ck = check_cities(site)
    wrong += cw
    keys += ck
    print(f"{site}: {checked} live buses at {STOPS} stops, {sum(not w.startswith('HELD') for w in wrong)} wrong ({time.strftime('%H:%M')})")
    for w in wrong:
        print(w)
    if not checked and not any(k.startswith("unreachable") for k in keys):
        print("WRONG nothing to check: no live buses came back")  # a check that saw nothing must not pass
        keys.append("wrong nothing")
    paging = due(hold(sorted(set(keys))), page)
    if any(k.startswith("wrong") for k in paging):
        return 1
    return 3 if paging else 4 if keys else 0


def check_cities(site, now=None):
    """Calgary (2026-11-10) and BC (2026-12-21) are live, so each gets a canary: the city is listed, its bus feed is fresh
    and not empty in service hours, and its trip-update feed is fresh at one stop. Only asks our own site (5 calls per
    healthy run), never the agency: the server's hosts keep their own gap, daily cap, backoff and Retry-After, so a
    Calgary 429 shows up here as a stale feed, loudly, not as more calls. Returns (lines, page keys)."""
    wrong, keys, found = [], [], {}

    def read(code):
        c = CITIES[code]
        hour = time.gmtime((now or time.time()) + c["utc"] * 3600).tm_hour
        day = CITY_HOURS[0] <= hour < CITY_HOURS[1]
        v = json.loads(get(f"{site}/api/vehicles?city={code}"))
        d = json.loads(get(f"{site}/api/stops/{c['stop']}/departures?n=8"))
        age, la, faults = v.get("age"), d.get("live_age"), []
        if day and not v.get("buses"):
            faults.append(("buses", "bus feed is empty during the day: no buses on the map"))
        elif age is None or age > CITY_STALE:
            faults.append(("buses", f"bus feed is stale: its newest data is {'missing' if age is None else f'{age} s old'}"))
        # Service hours only: after the last trip Calgary's trip-update file is fresh but holds no trips, and the
        # server reports an empty file as live_age None, the same as a dead one (01:45 MST, 2026-11-11, paged his phone).
        # A dead host at night still shows here through the bus feed, which is checked at every hour.
        if day and (la is None or la > CITY_STALE):
            faults.append(("times", f"live times are stale at {c['stop']}: trip-update feed {'missing' if la is None else f'{la} s old'}"))
        return faults

    def down(code, e):  # a host not answering, not a wrong time: pages once it lasts
        wrong.append(f"UNREACHABLE {CITIES[code]['name']}: {e}")
        keys.append(f"unreachable {e.host} {CITIES[code]['name']}")

    try:
        listed = json.loads(get(f"{site}/api/cities")).get("cities", [])
    except Unreachable as e:
        for code in CITIES:
            down(code, e)
        return wrong, keys
    for code, c in CITIES.items():
        if code not in listed:
            wrong.append(f"WRONG {c['name']} isn't listed by /api/cities, so riders can't pick it")
            keys.append(f"wrong {c['name']} cities")

    # Calgary's file comes back cut short now and then (3 of 3 polls on 2026-11-10 23:10 UTC, then fine), and after a
    # restart or a quiet spell our copy is empty until a poll lands: so a fault must hold for a second look, once the
    # server's 30 s freshness window has passed and its next poll could have mended it.
    # Three looks, not two (1829, 2026-12-06): about 1 Calgary poll in 5 comes back cut short, so two looks both failed on ~5% of quiet-hour runs.
    # Cities share the waits: the laptop's timer stops the whole check at 180 s.
    todo = [code for code in CITIES if code in listed]
    for n in range(CITY_LOOKS):
        if n:
            time.sleep(CITY_RETRY)
        for code in todo:
            try:
                found[code] = read(code)
            except Unreachable as e:
                found[code] = []
                down(code, e)
        todo = [code for code in todo if found[code]]
        if not todo:
            break
    # A stale or empty feed is the agency's own host (6 of 27 pages in the week to 2026-11-12, each gone within the
    # hour): it pages through main only once it has held for 30 min, as ETS's feed does.
    for code, faults in found.items():
        for what, line in faults:
            wrong.append(f"WRONG {CITIES[code]['name']} {line}")
            keys.append(f"upstream {CITIES[code]['host']} {what}")
    return wrong, keys


def check(SITE):
    """Returns (lines to print, page keys, live buses checked)."""
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(get(RT_URL))
    ets, delay, firsts = {}, {}, {}  # (trip, stop) -> first-pass time; trip and (trip, stop) -> delay; stop -> trips starting there
    raw = {}  # trip -> each ETS entry for it, printed with a WRONG line (1407/002, 2026-10-24: site 13 min, delay said 48)
    assigned = {}  # trip -> the bus ETS put on it, which may still be driving an earlier trip
    for e in feed.entity:
        tu = e.trip_update
        assigned.setdefault(tu.trip.trip_id, tu.vehicle.id)
        raw.setdefault(tu.trip.trip_id, []).append(f"veh {tu.vehicle.id or '-'} seq:delay " + " ".join(
            f"{s.stop_sequence}:{(s.departure if s.HasField('departure') else s.arrival).delay // 60:+d}"
            for s in tu.stop_time_update[:8]))
        for i, s in enumerate(tu.stop_time_update):
            ev = s.departure if s.HasField("departure") else s.arrival
            if ev.time:
                ets.setdefault((tu.trip.trip_id, s.stop_id), ev.time)
            # This stop's own delay: a bus that left its first stop early waits at a timing stop, back to delay 0
            # (a 902 at University TC, 18 min early at its start, 2026-10-23).
            delay.setdefault((tu.trip.trip_id, s.stop_id), ev.delay)
            delay.setdefault(tu.trip.trip_id, ev.delay)  # for a stop it has passed, which ETS no longer lists
            if i == 0 and s.stop_sequence == 1:
                firsts.setdefault(s.stop_id, set()).add(tu.trip.trip_id)
    vp = gtfs_realtime_pb2.FeedMessage()
    vp.ParseFromString(get(VP_URL))
    gps = {e.vehicle.trip.trip_id: e.vehicle for e in vp.entity if e.vehicle.trip.trip_id}
    bus_at = {e.vehicle.vehicle.id: e.vehicle for e in vp.entity if e.vehicle.vehicle.id}
    # Where routes start (transit centres, where loops begin and end) first, then the stops most trips pass.
    seen = {}
    for trip, stop in ets:
        seen[stop] = seen.get(stop, 0) + 1
    stops = sorted(seen, key=lambda s: (-len(firsts.get(s, ())), -seen[s]))[:STOPS]
    wrong, keys, checked = [], [], 0
    # A HELD time is checked once its bus has gone: gone well before the time we showed is a bus riders missed.
    try:
        with open(HELD_AT) as f:
            held = json.load(f)
    except (OSError, ValueError):
        held = {}
    for stop in stops:
        try:
            d = json.loads(get(f"{SITE}/api/stops/{stop}/departures?n=30"))
        except Unreachable as e:
            wrong.append(f"UNREACHABLE stop {stop}: {e}")
            keys.append(f"unreachable {e.host}")
            break  # the rest would each wait out the same retry
        if (d.get("live_age") or 0) > 120:  # both origins down: the edge's last copy, aged (5212/906 at -3 min, 2026-10-26)
            wrong.append(f"UNREACHABLE stop {stop}: only the edge's copy answers, live times {d['live_age'] // 60} min old")
            keys.append("unreachable")
            break
        listed = {x["trip"] for x in d["departures"]}
        for k, shown in list(held.items()):
            trip, at = k.split(" ")
            if at != stop or trip in listed:
                continue
            del held[k]
            if d["now"] < shown - OFF:
                wrong.append(f"WRONG stop {stop} trip {trip}: gone {round((shown - d['now']) / 60)} min before the time "
                             f"we showed, HELD on its bus's GPS")
                keys.append(f"wrong {stop} held")
        for x in d["departures"]:
            if not x.get("live") or x["trip"] not in delay:
                continue
            checked += 1
            mine, theirs = x["time"], ets.get((x["trip"], stop))
            expect = x["sched"] + delay.get((x["trip"], stop), delay[x["trip"]])
            bus = f"stop {stop} route {x['route']} trip {x['trip']}: shows {round((mine - d['now']) / 60)} min"
            n = len(wrong)
            # Not started: the bus ETS put on it is still on an earlier trip (3705/055 at Meadows TC, 2026-10-26).
            v = gps.get(x["trip"]) or bus_at.get(assigned.get(x["trip"]) or None)
            m = v and d["now"] - v.timestamp < 120 and math.hypot(v.position.latitude - d["stop"]["lat"], (
                v.position.longitude - d["stop"]["lon"]) * math.cos(math.radians(d["stop"]["lat"]))) * 111000
            # ETS's time and its own delay can disagree: a 560 at Kingsway kept its timetable start, 19 min gone, while
            # 40 min late (2026-10-26). Then anything between them is ETS's word. Later than both is right when the bus's
            # GPS can't get here sooner: 2890/008, ETS said 11 min ago with no delay (2026-10-24; inferred: no GPS was logged).
            said = [t for t in (theirs, expect) if t]
            if theirs and abs(abs(theirs - expect) - 3600) <= 300:  # ETS's clock an hour off its own delay: the delay
                said = [expect]  # and the GPS were right, every site time an hour late (2026-11-01 from ~01:00)
            # Not started, its bus away from its first stop: it drives there first, then the route, further than the
            # straight line here (3053 on 004, 16 km from Lewis Farms: site 60 min, ETS's delay 42, 2026-10-27).
            # ponytail: no stop positions here to add that path up, so it's logged as HELD, not judged; with the
            # trip's stops (data/gtfs.db) it could be checked like the straight line.
            start = m and v.current_stop_sequence == 1 and mine > max(said)  # 0: ETS sent none
            if not min(said) - OFF <= mine <= max(said) + OFF and not start and not (
                    m and mine > max(said) and abs(mine - (v.timestamp + min(m, 4000) / 8 + max(0, m - 4000) / 15)) <= OFF):  # server/app.py bus_eta: 8 m/s, 15 past 4 km
                says = f"ETS says {round((theirs - d['now']) / 60)} min, " if theirs else ""
                wrong.append(f"WRONG {bus}, {says}timetable plus its delay says {round((expect - d['now']) / 60)} min")
            elif mine > max(said) + OFF:  # taken on the GPS alone: logged, not paged, so a wrong bus on the trip shows
                wrong.append(f"HELD {bus}, ETS says {round((max(said) - d['now']) / 60)} min, its bus {v.vehicle.id} on trip "
                             f"{v.trip.trip_id} is {m / 1000:.1f} km away at {v.position.latitude:.5f},{v.position.longitude:.5f} "
                             f"heading {v.position.bearing:.0f}")  # 3705/055 was never checked (2026-10-27); 004 at 2002 had no position to read (10-29)
                held[f"{x['trip']} {stop}"] = mine
            elif mine - d["now"] <= 60 and not x.get("at") and m and m > FAR:
                wrong.append(f"WRONG {bus}, its GPS is {m / 1000:.1f} km away")
            if len(wrong) > n:
                if not wrong[-1].startswith("HELD"):
                    keys.append(f"wrong {stop} {x['route']}")
                wrong[-1] += "".join(f"\n      ETS {r}" for r in raw[x["trip"]])
    now = time.time()
    try:
        os.makedirs(os.path.dirname(HELD_AT), exist_ok=True)
        with open(HELD_AT, "w") as f:
            json.dump({k: t for k, t in held.items() if t > now - OFF}, f)
    except OSError as e:
        wrong.append(f"WRONG can't save HELD times, so none can be checked: {e}")
        keys.append("wrong held-save")
    return wrong, keys, checked


if __name__ == "__main__":
    sys.exit(main())
