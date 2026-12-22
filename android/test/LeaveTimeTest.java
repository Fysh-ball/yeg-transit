package site.fysh.bus;

import java.text.SimpleDateFormat;
import java.util.Locale;
import java.util.TimeZone;

/** Not part of the APK. Run: android/test/run.sh. Every expected time is worked out by hand from the clock beside it. */
public class LeaveTimeTest {
    static int bad = 0;
    static void check(String what, Object got, Object want) {
        boolean ok = String.valueOf(got).equals(String.valueOf(want));
        System.out.println((ok ? "ok   " : "FAIL ") + what + ": " + got);
        if (!ok) { bad++; System.out.println("     wanted: " + want); }
    }
    static void plan(String what, LeaveTime got, LeaveTime.Act act, long bus, long leave) {
        check(what, got.act + " bus " + got.bus + " leave " + got.leave, act + " bus " + bus + " leave " + leave);
    }
    public static void main(String[] a) {
        long now = 1796590800L;  // 9:00 PM UTC
        long bus = 1796592600L;  // 9:30 PM
        long walk = 5;           // so leave at 9:25 PM, 1796592300

        plan("on time", LeaveTime.plan(bus, bus, walk, now), LeaveTime.Act.WAIT, 1796592600L, 1796592300L);
        // Slips to 9:36 PM: leave at 9:31 PM.
        plan("later", LeaveTime.plan(bus, 1796592960L, walk, now), LeaveTime.Act.WAIT, 1796592960L, 1796592660L);
        // Slips to 9:36 PM one minute before the old alarm (9:24 PM): it must not go off at 9:25 PM.
        plan("later, at the last check", LeaveTime.plan(bus, 1796592960L, walk, 1796592240L), LeaveTime.Act.WAIT, 1796592960L, 1796592660L);
        // Slips to 9:20 PM: leave at 9:15 PM.
        plan("earlier", LeaveTime.plan(bus, 1796592000L, walk, now), LeaveTime.Act.WAIT, 1796592000L, 1796591700L);
        // Slips to 9:05 PM: the 5 min walk starts this second.
        plan("earlier, leave this second", LeaveTime.plan(bus, 1796591100L, walk, now), LeaveTime.Act.LEAVE, 1796591100L, 1796590800L);
        // Slips to 9:04 PM: should have left at 8:59 PM, so right now.
        plan("earlier, already late", LeaveTime.plan(bus, 1796591040L, walk, now), LeaveTime.Act.LEAVE, 1796591040L, 1796590740L);
        // Slips to 8:58 PM: it went by.
        check("earlier, gone", LeaveTime.plan(bus, 1796590680L, walk, now).act, "GONE");

        check("cancelled", LeaveTime.plan(bus, LeaveTime.CANCELLED, walk, now).act, "CANCELLED");
        check("cancelled when it was time to leave", LeaveTime.plan(bus, LeaveTime.CANCELLED, walk, 1796592300L).act, "CANCELLED");
        check("stop closed", LeaveTime.plan(bus, LeaveTime.CLOSED, walk, now).act, "CLOSED");
        check("off the list", LeaveTime.plan(bus, LeaveTime.UNLISTED, walk, now).act, "GONE");

        // Signal lost: the last known time stands, before (9:24:59 PM) and at the time to leave (9:25 PM).
        plan("no signal, waiting", LeaveTime.plan(bus, LeaveTime.NO_ANSWER, walk, 1796592299L), LeaveTime.Act.WAIT, 1796592600L, 1796592300L);
        plan("no signal, time to leave", LeaveTime.plan(bus, LeaveTime.NO_ANSWER, walk, 1796592300L), LeaveTime.Act.LEAVE, 1796592600L, 1796592300L);

        // Next look: 15 min apart over an hour out, 5 min apart over 20 min out, then 2 min, the last one a minute before leaving.
        check("look again, 2 h out", LeaveTime.plan(1796598300L, LeaveTime.NO_ANSWER, walk, now).check, 1796591700L);
        check("look again, 25 min out", LeaveTime.plan(bus, bus, walk, now).check, 1796591100L);
        check("look again, 10 min out", LeaveTime.plan(bus, bus, walk, 1796591700L).check, 1796591820L);
        check("look again, 2.5 min out", LeaveTime.plan(bus, bus, walk, 1796592150L).check, 1796592240L);
        check("no more looks, 1 min out", LeaveTime.plan(bus, bus, walk, 1796592240L).check, 0);

        // One answer from the server: (was live, feed age, listed, time, live, cancelled, closed, buses listed, last one's time, time we hold)
        check("answer: listed, later", LeaveTime.answer(true, 20, true, 1796592960L, true, false, false, 12, bus + 3600, bus), 1796592960L);
        check("answer: cancelled", LeaveTime.answer(true, 20, false, 0, false, true, false, 12, bus + 3600, bus), LeaveTime.CANCELLED);
        check("answer: stop closed", LeaveTime.answer(true, 20, false, 0, false, false, true, 12, bus + 3600, bus), LeaveTime.CLOSED);
        check("answer: off a short list", LeaveTime.answer(true, 20, false, 0, false, false, false, 12, bus + 3600, bus), LeaveTime.UNLISTED);
        check("answer: a full list ends before our bus", LeaveTime.answer(true, 20, false, 0, false, false, false, 30, bus - 60, bus), LeaveTime.NO_ANSWER);
        // A busy stop: 30 buses, the last at 9:33 PM. Ours slipped from 9:30 to 9:36, so it is past the end of the list, not gone.
        check("answer: slipped past the end of a full list", LeaveTime.answer(true, 20, false, 0, false, false, false, 30, bus + 180, bus), LeaveTime.NO_ANSWER);
        check("answer: off a full list that runs an hour past it", LeaveTime.answer(true, 20, false, 0, false, false, false, 30, bus + 3600, bus), LeaveTime.UNLISTED);
        // The city's live feed stalls: the server falls back to the timetable (9:20 PM). Our live 9:30 is the last known time.
        check("answer: feed stalled, timetable instead", LeaveTime.answer(true, 200, true, bus - 600, false, false, false, 12, bus + 3600, bus), LeaveTime.NO_ANSWER);
        check("answer: no feed at all", LeaveTime.answer(true, -1, true, bus - 600, false, false, false, 12, bus + 3600, bus), LeaveTime.NO_ANSWER);
        // Timetable time already past, so a stalled server drops the late bus from the list: that is not a cancelled bus.
        check("answer: feed stalled, late bus dropped", LeaveTime.answer(true, 200, false, 0, false, false, false, 12, bus + 3600, bus), LeaveTime.NO_ANSWER);
        check("answer: a 10 min old copy from the edge", LeaveTime.answer(true, 600, true, bus + 60, true, false, false, 12, bus + 3600, bus), LeaveTime.NO_ANSWER);
        // Calgary's feed is often 2 to 3 min old and the server still calls it live.
        check("answer: Calgary, 150 s old", LeaveTime.answer(true, 150, true, bus + 60, true, false, false, 12, bus + 3600, bus), bus + 60);
        check("answer: a city with no live feed", LeaveTime.answer(false, -1, true, bus, false, false, false, 12, bus + 3600, bus), bus);
        check("answer: live feed fine, bus back on the timetable", LeaveTime.answer(true, 20, true, bus - 600, false, false, false, 12, bus + 3600, bus), bus - 600);

        // A failed look, or none for over 5 min, means the time is only the last one known.
        check("last look worked", LeaveTime.lost(false, now - 60, now), false);
        check("last look failed", LeaveTime.lost(true, now - 180, now), true);
        check("no look for 6 min", LeaveTime.lost(false, now - 360, now), true);

        SimpleDateFormat clock = new SimpleDateFormat("h:mm a", Locale.US);
        clock.setTimeZone(TimeZone.getTimeZone("UTC"));
        LeaveTime go = LeaveTime.plan(bus, LeaveTime.NO_ANSWER, walk, 1796592300L);
        check("title", go.title("9 Southgate"), "Leave now for the 9 Southgate");
        check("live", go.text("Capilano", walk, 1796592300L, true, 0, clock), "Bus at 9:30 PM from Capilano.");
        check("scheduled", go.text("Capilano", walk, 1796592300L, false, 0, clock), "Bus at 9:30 PM from Capilano. Scheduled time, not live.");
        check("signal lost at 9:10 PM", go.text("Capilano", walk, 1796592300L, true, 1796591400L, clock),
            "No update since 9:10 PM. Bus at 9:30 PM from Capilano, the last known time.");
        check("signal lost, and less time than the walk", LeaveTime.plan(bus, 1796591040L, walk, now).text("Capilano", walk, now, true, now - 600, clock),
            "No update since 8:50 PM. Bus at 9:04 PM from Capilano, the last known time. That is in 4 min, and your walk is 5 min.");
        LeaveTime early = LeaveTime.plan(bus, 1796591040L, walk, now);
        check("less time than the walk", early.text("Capilano", walk, now, true, 0, clock),
            "Bus at 9:04 PM from Capilano. That is in 4 min, and your walk is 5 min.");
        LeaveTime off = LeaveTime.plan(bus, LeaveTime.CANCELLED, walk, now);
        check("cancelled title", off.title("9 Southgate"), "Cancelled: the 9 Southgate");
        check("cancelled text", off.text("Capilano", walk, now, true, 0, clock), "The 9:30 PM bus from Capilano is not coming. Don't leave for it.");
        LeaveTime shut = LeaveTime.plan(bus, LeaveTime.CLOSED, walk, now);
        check("closed title", shut.title("9 Southgate"), "Stop closed: the 9 Southgate");
        check("closed text", shut.text("Capilano", walk, now, true, 0, clock), "The 9:30 PM bus will not stop at Capilano. Don't leave for it.");
        LeaveTime gone = LeaveTime.plan(bus, LeaveTime.UNLISTED, walk, now);
        check("gone title", gone.title("9 Southgate"), "Check the app: the 9 Southgate");
        check("gone text", gone.text("Capilano", walk, now, true, 0, clock),
            "The 9:30 PM bus from Capilano is no longer listed. It may be cancelled or already gone.");

        // What the page hands over is checked before it is used.
        check("good request", LeaveTime.ok("24180711", "9 Southgate", bus, bus, walk, now), true);
        check("no trip", LeaveTime.ok("", "9 Southgate", bus, bus, walk, now), false);
        check("trip too long", LeaveTime.ok("1".repeat(201), "9 Southgate", bus, bus, walk, now), false);
        check("line break in the name", LeaveTime.ok("24180711", "9\nSouthgate", bus, bus, walk, now), false);
        check("name too long", LeaveTime.ok("24180711", "9".repeat(121), bus, bus, walk, now), false);
        check("bus already gone", LeaveTime.ok("24180711", "9 Southgate", now - 1, now - 1, walk, now), false);
        check("bus tomorrow", LeaveTime.ok("24180711", "9 Southgate", bus + 86400, bus + 86400, walk, now), false);
        check("timetable time from another day", LeaveTime.ok("24180711", "9 Southgate", bus - 86400, bus, walk, now), false);
        check("no walk", LeaveTime.ok("24180711", "9 Southgate", bus, bus, 0, now), false);
        check("walk too long", LeaveTime.ok("24180711", "9 Southgate", bus, bus, 71, now), false);
        System.exit(bad == 0 ? 0 : 1);
    }
}
