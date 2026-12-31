package site.fysh.bus;

import java.text.DateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.ToDoubleFunction;

/** Which buses the widget shows, and its words for them. No Android in here, so the test needs no phone. Times are epoch seconds. */
final class WidgetRows {
    /** A bus you can catch. leave: when to go by the phone's clock, for the order; at: the time to print. id: its trip, "" when unknown. */
    static final class Trip {
        final long leave, at;
        final String line, stop, id;
        final int index;

        Trip(long leave, long at, String line, String stop, String id, int index) {
            this.leave = leave; this.at = at; this.line = line; this.stop = stop; this.id = id; this.index = index;
        }
    }

    final Trip hero;
    private final List<Trip> routes = new ArrayList<>(), later = new ArrayList<>();

    /** One list of the buses at all your stops (at least one), the soonest is the hero. */
    WidgetRows(List<Trip> all) {
        List<Trip> sorted = new ArrayList<>(all);
        sorted.sort((x, y) -> Long.compare(x.leave, y.leave));
        Map<String, Trip> first = new HashMap<>();
        Set<String> ids = new HashSet<>();
        for (Trip t : sorted) {
            Trip lead = first.putIfAbsent(t.line, t);
            boolean again = !t.id.isEmpty() && !ids.add(t.id); // the same bus at your next stop
            if (lead == null) routes.add(t);
            else if (!again && (!t.id.isEmpty() || t.stop.equals(lead.stop))) later.add(t);
        }
        hero = routes.remove(0);
    }

    /** Up to fit other routes, by time. Each stop's next bus is picked first, then the soonest of the rest: ten routes at a
     *  transit centre used to fill the rows and hide your other stop's only bus under a "2 stops" heading (2026-10-24). */
    List<Trip> routes(int fit) {
        Set<String> stops = new HashSet<>();
        stops.add(hero.stop);
        List<Trip> pick = new ArrayList<>(), rest = new ArrayList<>();
        for (Trip t : routes) (stops.add(t.stop) ? pick : rest).add(t);
        pick.addAll(rest);
        pick = head(pick, fit);
        pick.sort((x, y) -> Long.compare(x.leave, y.leave));
        return pick;
    }

    /** Up to fit later trips of the routes already listed, soonest first, for room no other route fills. */
    List<Trip> later(int fit) {
        return head(later, fit);
    }

    /** The hero's later trips that have no row. */
    List<Trip> then(List<Trip> shown) {
        List<Trip> out = new ArrayList<>();
        for (Trip t : later) if (t.line.equals(hero.line) && !shown.contains(t)) out.add(t);
        return out;
    }

    private static List<Trip> head(List<Trip> l, int fit) {
        return new ArrayList<>(l.subList(0, Math.max(0, Math.min(l.size(), fit))));
    }

    /** Does a stop's bus go on the list? left: how much of the stop's "buses to show" is unused. A listed route's later trips always
     *  do, to fill a tall widget, but only 3 hours on: the saved timetable runs into tomorrow, and "Walk at 7:10" can't say so. */
    static boolean lists(int left, boolean listed, long time, long now) {
        return left > 0 || listed && time < now + 3 * 3600;
    }

    /** With a walk the time is when to leave, without one when the bus comes. */
    static String label(boolean walking) {
        return walking ? "Walk at" : "Bus at";
    }

    /** How a time is written: near within the hour, far past it (with AM or PM on a 12-hour phone). now: the phone's clock. */
    static final class Clock {
        final DateFormat near, far;
        final long now;

        Clock(DateFormat near, DateFormat far, long now) {
            this.near = near; this.far = far; this.now = now;
        }
    }

    /** Past an hour "6:15" alone passed tomorrow's first bus off as one in 5 minutes (2026-12-28). It never breaks before its AM or PM. */
    static String time(Trip t, Clock clock) {
        return (t.leave > clock.now + 3600 ? clock.far : clock.near).format(new Date(t.at * 1000)).replace(' ', '\u00a0');
    }

    /** "then 14:08, 14:38", at most this many times, "" when there are none. */
    static String thenText(List<Trip> trips, int most, Clock clock) {
        StringBuilder s = new StringBuilder();
        for (Trip t : head(trips, most)) s.append(s.length() == 0 ? "then " : ", ").append(time(t, clock));
        return s.toString();
    }

    static String join(String... parts) {
        List<String> full = new ArrayList<>();
        for (String p : parts) if (!p.isEmpty()) full.add(p);
        return String.join(" \u00b7 ", full);
    }

    /** The first of these that fits, longest first; the last one when none does. */
    static String fit(double room, ToDoubleFunction<String> width, String... longestFirst) {
        for (String s : longestFirst) if (width.applyAsDouble(s) <= room) return s;
        return longestFirst[longestFirst.length - 1];
    }

    /** What a badge and the text beside it shrink to, as shares of their full widths, so that both fit the room and no digit is cut:
     *  the text down to 80%, then the badge down to its least width, then the text again. */
    static double[] shares(double room, double badge, double least, double text) {
        double most = Math.max(least, Math.min(badge, room - .8 * text));
        return new double[]{most / badge, Math.max(0, Math.min(1, (room - most) / text))};
    }

    enum Detail { TIME, DESTINATION, STREET, WEATHER }

    static Detail detail(boolean fitsMiddle, double fallbackRoom, double destination, double header, double street, double weather) {
        if (!fitsMiddle) return destination <= fallbackRoom ? Detail.DESTINATION : Detail.TIME;
        if (street > header) return Detail.DESTINATION;
        return street + weather <= header ? Detail.WEATHER : Detail.STREET;
    }

    /** How many lines this wide a text takes, broken at its spaces; infinite when one word is wider than a line. */
    static double lines(String text, double room, ToDoubleFunction<String> width) {
        int lines = 1;
        String line = "";
        for (String word : text.split(" ")) {
            if (width.applyAsDouble(word) > room) return Double.POSITIVE_INFINITY;
            String longer = line.isEmpty() ? word : line + " " + word;
            if (width.applyAsDouble(longer) <= room) line = longer;
            else {
                lines++;
                line = word;
            }
        }
        return lines;
    }

    /** How high this many lines of text are, in dp: Roboto's line is 1.172 of its size, and 0.155 more goes over and under the text. */
    static double high(double sp, int lines, double fontScale) {
        return sp * (1.172 * lines + .155) * fontScale;
    }

    /** The dp left under a tall widget's next bus, which grows with the phone's text size. */
    static int under(int h, boolean glass, double fontScale) {
        return h - (int) Math.round(glass ? 32 + Math.max(76, 8 + 73 * fontScale) : 52 + 16 * fontScale + Math.max(56, 53 * fontScale));
    }

    /** May a long destination take a second line? Only when every row can, or the last one's time is cut (2026-12-28). */
    static boolean wraps(int room, int extra) {
        return room >= extra;
    }

    /** The lines a row's destination may take. Its stop and the later times under it need the row's second line (2026-12-28). */
    static int headLines(boolean stop, boolean wrap) {
        return wrap && !stop ? 2 : 1;
    }

    /** How much smaller a low widget draws its destination and the line under it, so both are whole: 2 dp stay free for the phone's rounding. */
    static double lowShare(double high, double fontScale) {
        return Math.min(1, (high - 2) / (high(16, 1, fontScale) + high(12, 1, fontScale)));
    }

    /** How many lines, of at most this many, go under the destination in this height. */
    static int linesUnder(double high, int most, double fontScale) {
        int lines = most;
        while (lines > 1 && high(16, 1, fontScale) + high(12, lines, fontScale) > high - 2) lines--;
        return lines;
    }
}
