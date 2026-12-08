# yeg-transit roadmap

Free, open-source Edmonton-region arrivals app: pick your stops, see the next buses/LRT live,
and fall back to scheduled times plus "text your stop to 31100" when the phone has no data.
A hobby, hosted on our own box, with no service promise.

Project complete: a rider can install the web app or the Android app, save stops, see live
arrivals, put an Android home-screen widget up, and still get scheduled times offline; it runs
on our box at a public address. (Outreach to Eastside Urbanism, makers of Transit Tracker, was dropped by the owner 2026-11-01; About credits them.)

1. [x] Server: ETS GTFS into SQLite, live TripUpdates every 30 s, stop search/near/departures/timetable API.
2. [x] Web app: saved stops, live board, offline scheduled times, SMS 31100 button, installable PWA.
3. [x] Phone-width check and real-device test.
4. [x] Deploy on our box behind a public hostname (City of Edmonton open data credit in the app).
5. [x] Wall board mode: full-screen, large type, for an old tablet or phone on the wall.
6. [x] Draft the heads-up email to Eastside Urbanism about Transit Tracker (docs/etr-email-draft.md, git-ignored; About credits Transit Tracker, v103). Not sent: owner said don't send (2026-11-01).
7. [x] Saved trips with a transfer: live "on track / tight / likely missed, next one at ..." warning.
8. [x] Stop side and landmark: "northbound, east side of 97 St, next to Dollarama" (direction from GTFS shapes,
   landmark from OpenStreetMap within ~40 m, shown only when found).
9. [x] Android app wrapping the web app, plus a home-screen widget (offline scheduled times since v14; real-bus check on the home screen 2026-10-22 07:30).
10. [x] "All buses by time" list per stop, next to "Buses to show" (grouped by route stays the default), from a parity check with ETR's Transit Tracker (v97).
11. [x] Wall board dims at night (10 or 11 pm to 6 am, or off): dark, low-contrast look; the copy says to turn the tablet's brightness down too, since a page can't (v97).
12. [x] Grandma-easy first-stop setup (ask 144, design sample 6): three big ways in (near me, near an address, stop number), then one question a screen for routes, walk and what the stop is for (v98).
13. [x] Cheap to host as riders grow (v99): ETS feeds asked for only when changed (304, about 2/3 less download per box); departures, bus map and timetables shared per stop at the Cloudflare edge (10 s, 5 s, 10 min), with the last good copy served if the Pi and TrueNAS are both down; the bus map stops asking in a hidden tab.
14. [x] Stops on the live bus map (owner ask 2026-10-29): zoomed in, the stops show under the buses; tap one for its next buses and Add.
15. [x] Street plowing on a stop's card (owner pick 2026-11-10): in a declared snow event, the City's own status for
   the road the stop is on (data.edmonton.ca 8pdx-hfxi, priority roads only, about 83% of stops), as of its last
   hourly update; "not on the City's map" when the street isn't covered; nothing outside an event. Road only: the
   card says sidewalks and the stop itself aren't covered (v113). Android wraps the web app.
16. [x] Calgary (owner ruling 2026-11-10, go-live approved 2026-11-10; was behind the city picker, `YEG_CITIES=cgy` gates it; Calgary's own open data, nothing asked of Mike):
   - [x] Feeds and licence read: static `npk7-z3bj`, realtime `gs4m-mdc2` (30 s), alerts `jhgn-ynqj`, all on data.calgary.ca (no published rate limit: 1 call per 5 min, 12 a day).
   - [x] Server: schedule import with calendar expansion, `cgy:` stop ids, search, near, departures and timetable as scheduled (f069ba5).
   - [x] City picker (from location and a manual switch; hidden when one city), Calgary scheduled times at phone width.
   - [x] Calgary realtime (1d2ff21): on-demand, one shared poll, 30 s cache, own Host (25 s gap, 3,000 a day, limit unknown), backoff test.
   - [x] Calgary map: buses from `am7c-qe3u` (own Host, 25 s gap, 3,000 a day, limit unknown, backoff test), trip shapes, Calgary Transit wording; no snow map for Calgary.
   - [x] Go-live (v120): confirm the licence wording, Calgary attribution in footer and About, SEO copy, `check_live.py` canary stop per city, no SMS for Calgary, then `YEG_CITIES=cgy` on TrueNAS and the Pi and a version bump.
17. [ ] Grow city by city, free, to real riders (owner 2026-12-07: "we should probably not make it paid"). A city ships only
   where its agency's licence allows a free public app. Launch posts are drafts; the owner approves every one.
   - Users, measured 2026-12-07 (Cloudflare Web Analytics, bots removed, 1-in-10 sample, includes our own checks):
     about 200 visits in the 30 days from 2026-11-08 on canadabus.org + yegbus.com (about 7 a day), about 70 of them
     from Canada (about 2 a day). One sampled visit came from Google.
   - [x] Calgary evening times shown a day late (the City feed misdates them): read as today (2f98993).
   - [x] Winnipeg, scheduled times: PDDL file inside the GTFS zip (read 2026-12-07).
   - Vancouver (TransLink): schedule may be redistributed free with its legend shown prominently and none of its marks, but
     using it means indemnifying TransLink; live times need a developer key. Skipped (owner 2026-12-07, relayed by Super Senior: "skip Vancouver").
   - York Region: its timetable now needs a request form; skipped for now (owner 2026-12-07). Our copy ends 2026-12-19,
     after which its stops say the timetable ended (c7b353e).
   - [x] Ottawa, Gatineau, Transcollines, scheduled times: Open Government Licence - City of Ottawa 2.0 (2026-12-07). OC Transpo live times need a developer key.
