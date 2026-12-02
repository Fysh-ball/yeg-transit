#!/bin/sh
# Bramble M3: nightly planner timetable refresh. Runs INSIDE home-b container A (moved from home-a 2026-12-01), from the CT's own
# systemd timer bramble-motis-refresh (10:40 UTC): no key and no laptop involved. Result in motis/refresh.status and `systemctl --failed`.
# Source of truth: scripts/motis-refresh.sh in the Canada Bus repo; copy it to the CT's motis/refresh.sh after a change.
# Reads the zips yeg-transit already fetched (no outside host). Re-imports only when a zip or the city list changed.
# The city list is yeg-transit's server/feeds.json (one list, Where Bus? owns it): every row without a hold, plus
# Edmonton (built in), limited to the provinces the street map covers (OSM_PROVS; alberta.osm.pbf = AB).
# ponytail: AB only until the street map grows; another province = a bigger osm: in config.yml, OSM_PROVS, and an
# import memory measure (8g cap below).
# DRY=1 prints the city list and the new datasets block, changes nothing.
# Exit 0 ok; 3 = a timetable ends within WARN_DAYS (the laptop wrapper raises it on the board); other = failure.
# ponytail: brief downtime (seconds) during the swap; upgrade path: a second server on another port and a flip.
set -eu
cd /srv/appdata/yeg-transit/motis
WARN_DAYS=${WARN_DAYS:-7}
OSM_PROVS=${OSM_PROVS:-AB}
# The CT is shared with other apps (4 cores, 12 GB): the import is capped below that, niced, and fails cleanly (old data kept) if it needs more.
# ponytail: 7g/3 cpus is a guess from home-a's 6.3 GiB map rebuild; measure the first real import and set IMPORT_MEM from it.
IMPORT_MEM=${IMPORT_MEM:-7g}; IMPORT_CPUS=${IMPORT_CPUS:-3}
MOTIS_UID=3003:999 # who owns the motis files and runs the planner container; this script runs as root in the CT
docker cp yeg-transit:/app/server/feeds.json feeds.json
# one line per city: <local name> <zip in yeg-transit:/data> <live 0|1> <city code>; and config.yml.new
cities=$(python3 -I - feeds.json config.yml "$OSM_PROVS" <<'PY'
import json, sys
feeds, cfg, provs = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
rows = [("edm", "GTFS.zip", True, "yeg")]  # Edmonton is built into yeg-transit, not a feeds.json row
for code, c in json.load(open(feeds))["cities"].items():
    if c.get("hold") or c.get("prov") not in provs:
        continue
    rows.append((code, c.get("zip") or code + ".zip", bool(c.get("live")), code))
block = ["  datasets:"]
for name, _, live, code in rows:
    block += ["    %sgtfs:" % name, "      path: %s.tz.zip" % name]
    if live:
        block += ["      rt:", "        - url: http://yeg-transit:8792/api/gtfsrt/tripupdates?city=" + code]
    block += ["      extend_calendar: false", "      default_bikes_allowed: false", "      default_cars_allowed: false",
              "      default_reservation_not_required: true", "      clasz_reservation_not_required:"]
    block += ["        %s: false" % k for k in ("AIR", "COACH", "NIGHT", "ODM", "RIDESHARING")]
lines = open(cfg).read().split("\n")
i = lines.index("  datasets:")
j = next(k for k in range(i + 1, len(lines)) if not lines[k].startswith("    "))
open(cfg + ".new", "w").write("\n".join(lines[:i] + block + lines[j:]))
for name, z, live, code in rows:
    print(name, z, int(live), code)
PY
)
if [ "${DRY:-0}" = 1 ]; then echo "$cities"; diff config.yml config.yml.new || true; rm config.yml.new; exit 0; fi
changed=0
cmp -s config.yml.new config.yml || { cp config.yml config.yml.prev; mv config.yml.new config.yml; changed=1; echo "new city list"; }
rm -f config.yml.new
echo "$cities" | while read -r name zip live code; do
  g=$name.gtfs.zip t=$name.tz.zip
  docker cp "yeg-transit:/data/$zip" "$g.in"
  python3 -I -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).testzip() is None or sys.exit('bad zip '+sys.argv[1])" "$g.in"
  if cmp -s "$g.in" "$g" && [ -e "$t" ]; then rm "$g.in"; continue; fi
  mv "$g.in" "$g"; echo "new $g"
  # Alberta is on permanent UTC-6 since 2026-11-01 (tzdata 2026f); MOTIS 2.11.4 embeds tzdata 2024a, which still
  # says UTC-7 and put every trip an hour late. America/Regina is UTC-6 all year in every tzdata.
  # ponytail: remove once the MOTIS binary carries tzdata with the Alberta change (strings bin/motis | grep 20..[a-z]).
  python3 -I - "$g" "$t" <<'PY'
import sys, zipfile
src, dst = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst + ".tmp", "w", zipfile.ZIP_DEFLATED) as zo:
    for m in zi.infolist():
        data = zi.read(m)
        if m.filename in ("agency.txt", "stops.txt"):
            data = data.replace(b"America/Edmonton", b"America/Regina")
        zo.writestr(m, data)
PY
  mv "$t.tmp" "$t"
  : > import.wanted
done
[ -e import.wanted ] && changed=1
if [ "$changed" = 1 ]; then
  chown -R "$MOTIS_UID" . # files this run wrote (docker cp, config) are root's; the import runs as the planner's user
  rm -rf data.new && cp -a data data.new
  docker run --rm --name bramble-motis-import --user "$MOTIS_UID" --memory "$IMPORT_MEM" --memory-swap "$IMPORT_MEM" --cpus "$IMPORT_CPUS" \
    -v "$PWD:/w" -w /w debian:bookworm-slim nice -n 19 ./bin/motis import -d data.new > import.log 2>&1 \
    || { echo "import failed, kept old data; see import.log"; rm -rf data.new; rm -f ./*.gtfs.zip
         [ -e config.yml.prev ] && mv config.yml.prev config.yml; exit 1; }  # no zips = retried next night
  docker stop bramble-motis >/dev/null
  rm -rf data.old && mv data data.old && mv data.new data
  docker start bramble-motis >/dev/null
  chown -R "$MOTIS_UID" .
  rm -f import.wanted config.yml.prev
  echo "imported and restarted"
fi
python3 -I - "$WARN_DAYS" <<'PY'
import json, sys, datetime
warn = int(sys.argv[1])
today = datetime.date.today()
m = json.load(open("data/timetable_metrics.json"))
ends = min(datetime.date.fromisoformat(d["lastDay"]) for d in m)
print("timetables end", ends, "(%d days)" % (ends - today).days)
sys.exit(3 if (ends - today).days < warn else 0)
PY
