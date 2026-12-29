package site.fysh.bus;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

/** Not part of the APK. Run: android/test/run.sh. Every expected row and time is written by hand from the timetable beside it. */
public class WidgetRowsTest {
    static int bad = 0;
    static void check(String what, Object got, String want) {
        boolean ok = String.valueOf(got).equals(want);
        System.out.println((ok ? "ok   " : "FAIL ") + what + ": " + got);
        if (!ok) { bad++; System.out.println("     wanted: " + want); }
    }

    static final long NOON = 1798480800L; // 2026-12-28 12:00 at UTC-6
    static SimpleDateFormat clock(String pattern) {
        SimpleDateFormat f = new SimpleDateFormat(pattern, Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("GMT-6"));
        return f;
    }
    static final WidgetRows.Clock H24 = new WidgetRows.Clock(clock("H:mm"), clock("H:mm"), NOON), H12 = new WidgetRows.Clock(clock("h:mm"), clock("h:mm a"), NOON);

    /** A bus to leave for this many minutes after noon. The name says it in the results. */
    static WidgetRows.Trip trip(String route, String stop, String id, int min) {
        return new WidgetRows.Trip(NOON + min * 60, NOON + min * 60, route, stop, id, 0);
    }
    static String show(List<WidgetRows.Trip> l) {
        List<String> out = new ArrayList<>();
        for (WidgetRows.Trip t : l) out.add(t.line + "@" + t.stop + " " + WidgetRows.time(t, H24));
        return String.join(", ", out);
    }

    public static void main(String[] a) {
        // His widget at 13:16: route 914 only, leave at 13:35, 14:08 and 14:38, and a second stop with no bus.
        WidgetRows one = new WidgetRows(Arrays.asList(trip("914", "A", "t3", 158), trip("914", "A", "t1", 95), trip("914", "A", "t2", 128)));
        check("one route: the hero", show(Arrays.asList(one.hero)), "914@A 13:35");
        check("one route: no other route", show(one.routes(5)), "");
        check("one route: room for five", show(one.later(5)), "914@A 14:08, 914@A 14:38");
        check("one route: room for one", show(one.later(1)), "914@A 14:08");
        check("one route: no room", show(one.later(0)), "");
        check("one route: less than no room", show(one.later(-1)), "");
        check("then, no row", show(one.then(one.later(0))), "914@A 14:08, 914@A 14:38");
        check("then, 14:08 has a row", show(one.then(one.later(1))), "914@A 14:38");
        check("then, both have rows", show(one.then(one.later(2))), "");

        // Stop A: 914 at 12:10, 12:40; 54 at 12:15; 8 at 12:20. Stop B: 917 at 12:30, 13:00.
        WidgetRows many = new WidgetRows(Arrays.asList(trip("914", "A", "a1", 10), trip("54", "A", "b1", 15), trip("8", "A", "c1", 20),
            trip("914", "A", "a2", 40), trip("917", "B", "d1", 30), trip("917", "B", "d2", 60)));
        check("several: one row goes to the other stop", show(many.routes(1)), "917@B 12:30");
        check("several: two rows, by time", show(many.routes(2)), "54@A 12:15, 917@B 12:30");
        check("several: every route", show(many.routes(9)), "54@A 12:15, 8@A 12:20, 917@B 12:30");
        check("several: later trips, soonest first", show(many.later(9)), "914@A 12:40, 917@B 13:00");
        check("several: then is the hero's route only", show(many.then(many.later(0))), "914@A 12:40");

        // Trip x1 passes stop A, then stop B 4 minutes on. It is one bus, not two.
        WidgetRows shared = new WidgetRows(Arrays.asList(trip("9", "A", "x1", 10), trip("9", "B", "x1", 14), trip("9", "A", "x2", 40), trip("9", "B", "x2", 44)));
        check("one bus at two stops is one row", show(shared.later(9)), "9@A 12:40");
        // The saved timetable has no trip ids, so only the first stop's own times are sure to be other buses.
        WidgetRows saved = new WidgetRows(Arrays.asList(trip("9", "A", "", 10), trip("9", "B", "", 14), trip("9", "A", "", 40), trip("9", "B", "", 44)));
        check("no trip ids: the first stop's times", show(saved.later(9)), "9@A 12:40");

        // "Buses to show" is 3 and all 3 are used: a listed route's later trips still count, for 3 hours. Noon is now.
        check("within the count, new route", WidgetRows.lists(1, false, NOON + 60, NOON), "true");
        check("count used up, new route", WidgetRows.lists(0, false, NOON + 60, NOON), "false");
        check("count used up, listed route at 14:59", WidgetRows.lists(0, true, NOON + 10740, NOON), "true");
        check("count used up, listed route at 15:01", WidgetRows.lists(0, true, NOON + 10860, NOON), "false");

        check("walk: words", WidgetRows.label(true), "Leave at");
        check("no walk: words", WidgetRows.label(false), "Bus at");
        check("24 hour", WidgetRows.time(trip("914", "A", "t1", 95), H24), "13:35");
        check("12 hour", WidgetRows.time(trip("914", "A", "t1", 35), H12), "12:35");
        check("seconds never round up", WidgetRows.time(new WidgetRows.Trip(0, NOON + 95 * 60 + 59, "914", "A", "t1", 0), H24), "13:35");
        check("then line, 24 hour", WidgetRows.thenText(one.then(one.later(0)), 2, H24), "then 14:08, 14:38");
        check("then line, 12 hour, one time", WidgetRows.thenText(one.then(one.later(0)), 1, H12).replace('\u00a0', ' '), "then 2:08 PM");
        check("then line, nothing later", WidgetRows.thenText(new ArrayList<>(), 2, H24), "");
        check("parts", WidgetRows.join("Catch next", "", "184 Street"), "Catch next \u00b7 184 Street");

        // One letter is 1 wide here.
        check("fit: the whole text", WidgetRows.fit(9, String::length, "123456789", "1234", "1"), "123456789");
        check("fit: the next shorter one", WidgetRows.fit(8, String::length, "123456789", "1234", "1"), "1234");
        check("fit: nothing fits, the shortest", WidgetRows.fit(0, String::length, "123456789", "1234", "1"), "1");
        System.exit(bad == 0 ? 0 : 1);
    }
}
