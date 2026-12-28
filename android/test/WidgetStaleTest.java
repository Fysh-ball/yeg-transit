package site.fysh.bus;

import java.text.SimpleDateFormat;

/** Not part of the APK. Run: android/test/run.sh (compiles BusWidget against android.jar, no device). */
public class WidgetStaleTest {
    static int bad = 0;
    static void check(String what, String got, String want) {
        boolean ok = got.equals(want);
        System.out.println((ok ? "ok   " : "FAIL ") + what + ": " + got);
        if (!ok) { bad++; System.out.println("     wanted: " + want); }
    }
    public static void main(String[] a) {
        SimpleDateFormat clock = new SimpleDateFormat("h:mm a", java.util.Locale.US);
        long now = 1796590800L, h = 3600;
        // Live failed, the saved copy ended 10 h ago: "no buses" would be false.
        check("stale copy", BusWidget.emptyNote("", 1, false, false, true, now - 10 * h, now, clock),
            "Live is down; saved times ended 10 h ago. Open the app.");
        // Under an hour ago it said "ended 20 min ago", wrong a minute later. now is 9:00 PM UTC, so 20 min before is 8:40 PM.
        clock.setTimeZone(java.util.TimeZone.getTimeZone("UTC"));
        check("copy ended 20 min ago", BusWidget.emptyNote("", 1, false, false, true, now - 1200, now, clock),
            "Live is down; saved times ended at 8:40 PM. Open the app.");
        SimpleDateFormat canada = new SimpleDateFormat("h:mm a", java.util.Locale.CANADA);
        canada.setTimeZone(clock.getTimeZone());
        check("p.m. ends the sentence once", BusWidget.emptyNote("", 1, false, false, true, now - 1200, now, canada).replace('\u202f', ' '),
            "Live is down; saved times ended at 8:40 p.m. Open the app.");
        // Saved copy still covers 10 h more: really nothing in the next 3 h, saying so is true.
        check("fresh copy, nothing coming", BusWidget.emptyNote("", 1, false, false, true, now + 10 * h, now, clock), "No buses in the next 3 hours.");
        // Live answered with nothing: unchanged.
        check("live, nothing", BusWidget.emptyNote("", 1, false, true, false, 0, now, clock), "No buses on your routes in the next 3 hours.");
        // The server says the timetable ran out: "no buses" would be false, live or offline.
        String ended = BusWidget.ended("2026-12-19");
        check("ended, one stop", BusWidget.emptyNote(ended, 1, true, true, false, 0, now, clock), "Timetable ended Dec 19. No times for this stop.");
        check("ended, two stops, offline", BusWidget.emptyNote(ended, 2, false, false, true, now + 10 * h, now, clock), "Timetable ended Dec 19. No times for these stops.");
        check("not ended", BusWidget.ended(""), "");
        // Weather is asked for where the stop is, not always Edmonton.
        check("Victoria weather", BusWidget.weather("yyj:100"), "api/weather?city=yyj");
        check("Edmonton weather", BusWidget.weather("1457"), "api/weather");
        // The next redraw: 9:00:00 PM is a whole minute, so from there and from 9:00:59 it is 9:01:00, plus the spread.
        check("tick from the minute", "" + BusWidget.nextTick(1796590800000L, 0), "1796590860000");
        check("tick from 59 s past, 3 s spread", "" + BusWidget.nextTick(1796590859000L, 3000), "1796590863000");
        // Weather is kept 10 minutes, never when the phone's clock went back.
        check("weather 9 min old", "" + BusWidget.young(now - 540, now, 600), "true");
        check("weather 10 min old", "" + BusWidget.young(now - 600, now, 600), "false");
        check("weather from the future", "" + BusWidget.young(now + 60, now, 600), "false");
        // One read may take 11 s (the edge tries 4 s, then 6 s), but never past the update's own end.
        check("read, plenty of time", "" + BusWidget.readFor(40000), "11000");
        check("read, 3 s left", "" + BusWidget.readFor(3000), "3000");
        // No walk set: a bus over 30 s past has left, unless it is standing at the stop.
        check("no walk, 31 s past", "" + BusWidget.left(now - 31, 0, now, false), "true");
        check("no walk, 30 s past", "" + BusWidget.left(now - 30, 0, now, false), "false");
        check("no walk, 90 s past but at the stop", "" + BusWidget.left(now - 90, 0, now, true), "false");
        check("5 min walk, bus in 4 min", "" + BusWidget.left(now + 240, 300, now, false), "true");
        check("5 min walk, bus in 6 min", "" + BusWidget.left(now + 360, 300, now, false), "false");
        System.exit(bad == 0 ? 0 : 1);
    }
}
