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
     *  do, to fill a tall widget, but only 3 hours on: the saved timetable runs into tomorrow, and "Leave at 7:10" can't say so. */
    static boolean lists(int left, boolean listed, long time, long now) {
        return left > 0 || listed && time < now + 3 * 3600;
    }

    /** With a walk the time is when to leave, without one when the bus comes. */
    static String label(boolean walking) {
        return walking ? "Leave at" : "Bus at";
    }

    static String time(long t, DateFormat clock) {
        return clock.format(new Date(t * 1000));
    }

    /** "then 14:08, 14:38", at most this many times, "" when there are none. */
    static String thenText(List<Trip> trips, int most, DateFormat clock) {
        StringBuilder s = new StringBuilder();
        for (Trip t : head(trips, most)) s.append(s.length() == 0 ? "then " : ", ").append(time(t.at, clock));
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
}
