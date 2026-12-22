package site.fysh.bus;

import java.text.DateFormat;
import java.util.Date;

/** When to say "leave now", and in what words. No Android in here, so the test needs no phone. Times are epoch seconds. */
final class LeaveTime {
    enum Act { WAIT, LEAVE, CANCELLED, CLOSED, GONE }

    /** What a look at the live times can say instead of a bus time. */
    static final long NO_ANSWER = 0, CANCELLED = -1, CLOSED = -2, UNLISTED = -3;

    final Act act;
    final long bus, leave;
    final long check; // when to look again, 0 for not before leaving

    private LeaveTime(Act act, long bus, long leave, long check) {
        this.act = act; this.bus = bus; this.leave = leave; this.check = check;
    }

    /** known: the last bus time we had. answer: the new one, or one of the words above. walk: minutes. */
    static LeaveTime plan(long known, long answer, long walk, long now) {
        long bus = answer > 0 ? answer : known, leave = bus - walk * 60, left = leave - now;
        Act act = answer == CANCELLED ? Act.CANCELLED : answer == CLOSED ? Act.CLOSED
            : answer == UNLISTED || bus < now ? Act.GONE : left <= 0 ? Act.LEAVE : Act.WAIT;
        long step = left > 3600 ? 900 : left > 1200 ? 300 : 120;
        return new LeaveTime(act, bus, leave, left <= 90 ? 0 : Math.min(now + step, leave - 60));
    }

    /** The time is only the last one known: the last look failed, or Android let none run for a while. */
    static boolean lost(boolean failed, long seen, long now) {
        return failed || now - seen > 300;
    }

    /** The page's request, checked: a bus in the next 3 hours or so, a real walk, short plain text. */
    static boolean ok(String trip, String line, long sched, long bus, long walk, long now) {
        return plain(trip, 200) && plain(line, 120) && bus > now && bus < now + 4 * 3600
            && Math.abs(bus - sched) < 4 * 3600 && walk >= 1 && walk <= 70;
    }

    private static boolean plain(String s, int max) {
        return !s.isEmpty() && s.length() <= max && s.chars().noneMatch(Character::isISOControl);
    }

    String title(String line) {
        switch (act) {
            case CANCELLED: return "Cancelled: the " + line;
            case CLOSED: return "Stop closed: the " + line;
            case GONE: return "Check the app: the " + line;
            default: return "Leave now for the " + line;
        }
    }

    /** lostSince: when we last had an answer, 0 when the time is fresh. */
    String text(String stop, long walk, long now, boolean live, long lostSince, DateFormat clock) {
        String at = time(bus, clock);
        switch (act) {
            case CANCELLED: return "The " + at + " bus from " + stop + " is not coming. Don't leave for it.";
            case CLOSED: return "The " + at + " bus will not stop at " + stop + ". Don't leave for it.";
            case GONE: return "The " + at + " bus from " + stop + " is no longer listed. It may be cancelled or already gone.";
            default: return "Bus at " + at + " from " + stop + "."
                + (now - leave >= 60 ? " That is in " + (bus - now) / 60 + " min, and your walk is " + walk + " min." : "")
                + (lostSince > 0 ? " No update since " + time(lostSince, clock) + ", so this is the last known time."
                    : live ? "" : " Scheduled time, not live.");
        }
    }

    private static String time(long t, DateFormat clock) {
        return clock.format(new Date(t * 1000));
    }
}
