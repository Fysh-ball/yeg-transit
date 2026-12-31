package site.fysh.bus;

import android.Manifest;
import android.app.AlarmManager;
import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.location.Location;
import android.location.LocationManager;
import android.net.ConnectivityManager;
import android.net.Uri;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.text.format.DateFormat;
import android.util.TypedValue;
import android.view.View;
import android.widget.RemoteViews;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;

/**
 * Home-screen widget: the next buses at the stops in your nearest group, one line per route and direction,
 * same rules as the web page (picked routes, walk time, how many routes).
 * Every time is a clock time, never a countdown: Android redraws it late, and an old "5 min" or "Go now" would send you to a
 * bus that is gone, where an old "Walk at 13:35" is plainly past (2026-12-28). A bus you can no longer catch goes at the next
 * redraw, once a minute while the screen is on (a non-waking alarm: an asleep phone isn't woken for it).
 */
public class BusWidget extends AppWidgetProvider {
    static final String PREFS = "yeg", REFRESH = "site.fysh.bus.REFRESH";
    /** All of one update's fetches end by then: Android kills a background broadcast at 60 s, and the next tick with it. */
    private static final long UPDATE_MS = 45000;
    /** Exact ticks are spread over this long, or every phone would ask the server in the same second. */
    private static final long SPREAD_MS = 4000;
    private static final int SPARE = 3; // request codes: 1 the tick, 3 the one behind it

    static void refresh(Context c) {
        c.sendBroadcast(new Intent(REFRESH).setClass(c, BusWidget.class));
    }

    @Override
    public void onUpdate(Context c, AppWidgetManager m, int[] ids) {
        update(c, goAsync());
    }

    @Override
    public void onAppWidgetOptionsChanged(Context c, AppWidgetManager m, int id, android.os.Bundle opts) {
        update(c, goAsync()); // resized: fit as many lines as the new size holds
    }

    @Override
    public void onDisabled(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class); // last widget removed
        am.cancel(tick(c, 1));
        am.cancel(tick(c, SPARE));
    }

    /** The next redraw, while the phone is awake: RTC never wakes it, and a tick missed asleep comes when it wakes. On the minute
     *  if the rider lets the app set exact alarms; else up to 45 s later. Taking that permission back deletes the exact alarm, so
     *  a plain one stands behind it: without it the widget would freeze looking current. */
    private static void arm(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        long now = System.currentTimeMillis();
        if (LeaveAlarm.canExact(c)) {
            am.set(AlarmManager.RTC, nextTick(now, 0) + 60000, tick(c, SPARE));
            am.setExact(AlarmManager.RTC, nextTick(now, (long) (Math.random() * SPREAD_MS)), tick(c, 1));
        } else am.set(AlarmManager.RTC, nextTick(now, 0), tick(c, 1));
    }

    /** The start of the next minute, plus this phone's share of the spread. */
    static long nextTick(long now, long spread) {
        return (now / 60000 + 1) * 60000 + spread;
    }

    private static PendingIntent tick(Context c, int request) {
        return PendingIntent.getBroadcast(c, request, new Intent(REFRESH).setClass(c, BusWidget.class), PendingIntent.FLAG_IMMUTABLE);
    }

    @Override
    public void onReceive(Context c, Intent i) {
        if (REFRESH.equals(i.getAction())) update(c, goAsync());
        else super.onReceive(c, i);
    }

    private static void update(Context c, PendingResult done) {
        new Thread(() -> {
            long by = SystemClock.elapsedRealtime() + UPDATE_MS;
            try {
                AppWidgetManager m = AppWidgetManager.getInstance(c);
                int[] ids = m.getAppWidgetIds(new ComponentName(c, BusWidget.class));
                for (int id : ids) {
                    android.os.Bundle o = m.getAppWidgetOptions(id);
                    Board board = new Board(c, by);
                    m.updateAppWidget(id, orientations(o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH),
                        o.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT), o.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_WIDTH),
                        o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT), (w, h) -> build(c, board, w, h), RemoteViews::new));
                }
            } catch (Exception e) {
                android.util.Log.w("yeg", "widget update failed: " + e);
            } finally {
                try { // re-armed whatever failed above: a missed tick freezes the widget looking current
                    if (AppWidgetManager.getInstance(c).getAppWidgetIds(new ComponentName(c, BusWidget.class)).length > 0)
                        arm(c);
                } catch (Exception e) {
                    android.util.Log.w("yeg", "widget alarm: " + e);
                }
                done.finish();
            }
        }).start();
    }

    static <T> T orientations(int minWidth, int maxHeight, int maxWidth, int minHeight,
                              java.util.function.BiFunction<Integer, Integer, T> draw, java.util.function.BinaryOperator<T> pair) {
        int w = minWidth > 0 ? minWidth : 250, h = maxHeight > 0 ? maxHeight : 110;
        T portrait = draw.apply(w, h);
        if (maxWidth <= 0 || minHeight <= 0 || (maxWidth == w && minHeight == h)) return portrait;
        return pair.apply(draw.apply(maxWidth, minHeight), portrait);
    }

    /** Both orientations use the same clock and departures. Only load other groups if a layout has room. */
    private static final class Board {
        final long by;
        final WidgetRows.Clock times;
        final String clockText, blocked;
        final List<JSONObject> stops = new ArrayList<>(), deps = new ArrayList<>();
        final List<WidgetRows.Trip> trips = new ArrayList<>();
        final List<String> errors = new ArrayList<>();
        final java.util.Set<String> alerts = new java.util.LinkedHashSet<>();
        final java.util.Map<String, Group> others = new java.util.HashMap<>();
        String group, word, ended = "";
        int extra, here;
        boolean offline, walking, picked;

        Board(Context c, long by) {
            this.by = by;
            SharedPreferences p = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            long now = System.currentTimeMillis();
            java.text.DateFormat clock = new java.text.SimpleDateFormat(DateFormat.is24HourFormat(c) ? "H:mm" : "h:mm", java.util.Locale.getDefault());
            clockText = clock.format(new java.util.Date(now));
            times = new WidgetRows.Clock(clock, DateFormat.is24HourFormat(c) ? clock : DateFormat.getTimeFormat(c), now / 1000);
            blocked = blocked(c);
            try {
                JSONArray a = new JSONArray(p.getString("stops", "[]"));
                for (int i = 0; i < a.length(); i++) stops.add(a.getJSONObject(i));
            } catch (Exception e) {
                android.util.Log.w("yeg", "saved stops unreadable: " + e);
            }
            if (stops.isEmpty()) return;
            group = nearestGroup(c, stops, p.getString("group", ""));
            JSONObject wx = new JSONObject(); // extra: weather minutes on top of each walk time, as on the page
            try {
                String shown = "";
                for (JSONObject s : stops) if (shown.isEmpty() && (group.isEmpty() || group.equals(s.optString("group")))) shown = s.optString("id");
                wx = weatherNow(p, weather(shown), by);
            } catch (Exception e) {
                android.util.Log.w("yeg", "weather: " + e);
            }
            extra = wx.optInt("extra");
            // By the clock: the temperature, plus a word when the weather matters: now ("Snowy sidewalks"), else "Rain later".
            String why = wx.optString("why");
            word = why.isEmpty() ? wx.optString("soon") : why.substring(0, 1).toUpperCase() + why.substring(1);
            if (!wx.isNull("temp") && wx.has("temp")) word = wx.optInt("temp") + "\u00b0" + (word.isEmpty() ? "" : " \u00b7 " + word);
            List<JSONObject> ended = new ArrayList<>(); // stops whose timetable ran out
            for (JSONObject s : stops) {
                if (!group.isEmpty() && !group.equals(s.optString("group"))) continue;
                here++;
                walking |= s.optLong("walk", 0) > 0;
                picked |= s.has("only");
                try {
                    offline |= departures(c, p, s, extra, deps, trips, alerts, 0, by);
                    if (!s.optString("ended").isEmpty()) ended.add(s);
                } catch (Exception e) {
                    android.util.Log.w("yeg", s.optString("name") + ": " + e);
                    if (!blocked.isEmpty()) { offline = true; continue; } // said once below, not per stop
                    errors.add(s.optString("name") + (dropped(e) ? ": ETS no longer lists this stop."
                        : ": can't load, and no saved timetable yet."));
                }
            }
            boolean allEnded = !ended.isEmpty() && ended.size() == here; // then it's the whole message, below
            if (allEnded) this.ended = ended.get(0).optString("ended");
            else for (JSONObject s : ended) alerts.add(s.optString("name") + ": " + s.optString("ended").replaceFirst("^T", "t") + ".");
        }
    }

    private static final class Group {
        final List<JSONObject> deps = new ArrayList<>();
        final List<WidgetRows.Trip> trips = new ArrayList<>();
        int count;

        Group(Context c, Board board, String g) {
            SharedPreferences p = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            for (JSONObject s : board.stops) {
                if (!g.equals(s.optString("group"))) continue;
                count++;
                try {
                    departures(c, p, s, board.extra, deps, trips, new java.util.HashSet<>(), 300, board.by);
                } catch (Exception e) {
                    android.util.Log.w("yeg", g + " " + s.optString("name") + ": " + e);
                }
            }
        }
    }

    private static RemoteViews build(Context c, Board board, int w, int h) {
        SharedPreferences p = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        // Settings > Widget. Card: the app's lead card, cream on green in dark, colours as the app's Look and Colours.
        // Ring (glass): see-through with shadowed white text and the badge in a ring, as Android can't blur the wallpaper.
        String look = p.getString("look", "");
        boolean night = (c.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        boolean glass = p.getString("widget", "card").equals("ring"), dark = look.isEmpty() ? night : look.endsWith("dark");
        int fg = glass ? 0xFFFFFFFF : dark ? 0xFFF3EEE2 : 0xFF002114; // dark: cream on green, softer than white
        int chip = glass ? 0xFFF2F2F2 : dark ? 0xFF9FF5C6 : fg, chipText = glass ? 0xFF17694A : dark ? 0xFF00391F : 0xFF9FF5C6;
        RemoteViews v = new RemoteViews(c.getPackageName(), glass ? R.layout.widget_glass : R.layout.widget);
        if (!glass) v.setInt(R.id.root, "setBackgroundResource", dark ? R.drawable.widget_bg_dark : R.drawable.widget_bg_light);
        for (int id : new int[]{R.id.stop, R.id.clock, R.id.big, R.id.dest, R.id.then}) v.setTextColor(id, fg);
        WidgetRows.Clock times = board.times;
        v.setTextViewText(R.id.clock, board.clockText);
        v.removeAllViews(R.id.rows);
        v.setOnClickPendingIntent(R.id.root, PendingIntent.getActivity(c, 0,
            new Intent(c, MainActivity.class), PendingIntent.FLAG_IMMUTABLE));
        // Small (2x1): badge and time. Medium (4x1): plus where it goes. Tall: stop, clock, wave and rows to fill it,
        // from the top (stretched, the rest used to float in the middle), then your other groups if there's room.
        boolean tall = h >= 100, wide = w >= 200;
        float fs = c.getResources().getConfiguration().fontScale;
        int room = tall ? WidgetRows.under(h, glass, fs) : 0; // dp under the hero
        int noteH = 4 + Math.round(18 * fs), oneLine = 13 + Math.max(26, Math.round(20 * fs)), twoLines = 13 + Math.max(26, Math.round((glass ? 34 : 33) * fs));
        int wrapped = 13 + Math.max(26, (int) Math.ceil(WidgetRows.high(glass ? 15 : 14, 2, fs))), more = 0; // a row whose destination takes two lines
        v.setInt(R.id.root, "setGravity", tall ? android.view.Gravity.TOP : android.view.Gravity.CENTER_VERTICAL);
        v.setViewVisibility(R.id.bar, View.GONE); // until there's a bus
        v.setViewVisibility(R.id.hero, View.GONE);
        if (!glass) v.setViewVisibility(R.id.wave, View.GONE); // the ring widget has no wave
        v.setViewVisibility(R.id.dest, wide || tall ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.then, wide || tall ? View.VISIBLE : View.GONE);

        List<JSONObject> stops = board.stops;
        if (stops.isEmpty()) {
            v.addView(R.id.rows, alone(c, v, "Open the app and save a stop to see it here.", fg, w, h));
            return v;
        }

        String group = board.group, word = board.word;
        v.setTextViewText(R.id.wx, word);
        v.setTextColor(R.id.wx, fg);
        v.setViewVisibility(R.id.wx, word.isEmpty() ? View.GONE : View.VISIBLE);
        List<WidgetRows.Trip> trips = board.trips;
        List<JSONObject> deps = board.deps;
        int here = board.here;
        String blocked = board.blocked;
        boolean offline = board.offline;
        for (String error : board.errors) {
            v.addView(R.id.rows, note(c, error, fg));
            room -= noteH;
        }
        int alertH = wide ? noteH : 2 * noteH; // a narrow widget needs two lines for it
        for (String a : board.alerts) {
            if (room < alertH) break;
            RemoteViews n = note(c, a, fg);
            n.setTextColor(R.id.text, glass || dark ? 0xFFF1D892 : 0xFF6B4F00); // the page's warning yellow
            if (!wide) {
                n.setBoolean(R.id.text, "setSingleLine", false);
                n.setInt(R.id.text, "setMaxLines", 2);
            }
            v.addView(R.id.rows, n);
            room -= alertH;
        }
        if (offline && !blocked.isEmpty()) { // say it even when there's no room: it's why the times are wrong
            RemoteViews n = note(c, blocked + " Tap to allow it.", fg);
            n.setInt(R.id.text, "setMaxLines", 2);
            n.setBoolean(R.id.text, "setSingleLine", false);
            n.setOnClickPendingIntent(R.id.text, PendingIntent.getActivity(c, 2, new Intent(dataSaver(c)
                ? Settings.ACTION_IGNORE_BACKGROUND_DATA_RESTRICTIONS_SETTINGS : Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.parse("package:" + c.getPackageName())), PendingIntent.FLAG_IMMUTABLE));
            v.addView(R.id.rows, n);
            room -= 2 * noteH;
        } else if (offline && room >= noteH) {
            v.addView(R.id.rows, note(c, online(c) ? "Live times are down right now: scheduled times." : "No connection: scheduled times.", fg));
            room -= noteH;
        }
        if (trips.isEmpty()) { // the same words as the page, plus the walk: a bus you can't reach isn't shown
            if (board.errors.isEmpty() && !(offline && !blocked.isEmpty())) v.addView(R.id.rows, alone(c, v,
                emptyNote(board.ended, here, board.walking, board.picked, offline, savedTo(p, stops, group), times.now, DateFormat.getTimeFormat(c)), fg, w, h));
            return v;
        }
        WidgetRows plan = new WidgetRows(trips);
        int rowH = here > 1 || !wide ? twoLines : oneLine;
        List<WidgetRows.Trip> rows = plan.routes(room / rowH);
        room -= rows.size() * rowH;
        // Room left: your other groups (Home, Work...), each under its name, the same way.
        List<java.util.function.Function<Boolean, RemoteViews>> below = new ArrayList<>();
        java.util.Set<String> others = new java.util.LinkedHashSet<>();
        for (JSONObject s : stops) if (!s.optString("group").isEmpty() && !s.optString("group").equals(group)) others.add(s.optString("group"));
        for (String g : others) {
            if (group.isEmpty() || room < noteH + oneLine) break;
            Group other = board.others.computeIfAbsent(g, name -> new Group(c, board, name));
            boolean several = other.count > 1;
            int gh = several || !wide ? twoLines : oneLine;
            if (other.trips.isEmpty() || room < noteH + gh) continue;
            below.add(wrap -> note(c, g, fg));
            room -= noteH;
            WidgetRows gp = new WidgetRows(other.trips);
            List<WidgetRows.Trip> list = new ArrayList<>(gp.routes(room / gh - 1));
            list.add(0, gp.hero);
            for (WidgetRows.Trip t : list) below.add(wrap -> row(c, other.deps.get(t.index), t, "", several, wrap, w, glass, dark, fg, chip, chipText, times));
            room -= list.size() * gh;
            more += list.size() * Math.max(0, wrapped - gh);
        }
        // Still room: later trips get rows of their own. One route at two stops left 40% of the card empty (2026-12-28).
        List<WidgetRows.Trip> later = plan.later(room / rowH), then = plan.then(later);
        rows.addAll(later);
        boolean wrap = WidgetRows.wraps(room - later.size() * rowH, more + rows.size() * Math.max(0, wrapped - rowH));
        rows.sort((x, y) -> Long.compare(x.leave, y.leave));
        WidgetRows.Trip last = null; // the hero route's last row says what comes after it, so the times read in order
        for (WidgetRows.Trip t : later) if (t.line.equals(plan.hero.line)) last = t;

        hero(c, v, deps.get(plan.hero.index), plan.hero, last == null ? then : new ArrayList<>(), here, group, word, w, h, glass, fg, chip, chipText, times);
        for (WidgetRows.Trip t : rows)
            v.addView(R.id.rows, row(c, deps.get(t.index), t, t == last ? WidgetRows.thenText(then, 2, times) : "", here > 1, wrap, w, glass, dark, fg, chip, chipText, times));
        for (java.util.function.Function<Boolean, RemoteViews> b : below) v.addView(R.id.rows, b.apply(wrap));
        return v;
    }

    /** The next bus, big, with the wave that fills over its last 15 minutes (a still picture: widgets can't animate). */
    private static void hero(Context c, RemoteViews v, JSONObject d, WidgetRows.Trip t, List<WidgetRows.Trip> then, int here, String group, String word,
                             int w, int h, boolean glass, int fg, int chip, int chipText, WidgetRows.Clock clock) {
        boolean tall = h >= 100, wide = w >= 200, tiny = !tall && w < 150, low = h < 66, full = tall && wide;
        float dp = c.getResources().getDisplayMetrics().density;
        int padX = tall ? (glass ? 12 : 14) : tiny ? 8 : 12, padY = tall ? padX : low ? 4 : 8;
        v.setViewPadding(R.id.root, Math.round(padX * dp), Math.round(padY * dp), Math.round(padX * dp), Math.round(padY * dp));
        v.setViewVisibility(R.id.hero, View.VISIBLE);
        v.setViewVisibility(R.id.bar, tall && (wide || !glass) ? View.VISIBLE : View.GONE);
        float fill = Math.min(1f, Math.max(0.04f, 1 - (t.leave - clock.now) / 900f));
        double badge = tiny ? pill(route(d)) : glass ? (full ? 76 : Math.min(52, h - 2 * padY)) : full ? 56 : Math.min(44, h - 2 * padY);
        v.setContentDescription(R.id.cookie, "Route " + route(d));
        if (!glass) {
            v.setViewVisibility(R.id.wave, tall ? View.VISIBLE : View.GONE);
            if (tall) v.setImageViewBitmap(R.id.wave, wave(c, w - 2 * padX, fill, chip));
            v.setViewVisibility(R.id.mid, wide ? View.VISIBLE : View.GONE);
        } else v.setViewPadding(R.id.mid, Math.round((wide ? 16 : 8) * dp), 0, 0, 0);

        // The label sits over the time where the width is short, beside it on the wide ring.
        boolean beside = glass && wide, live = d.optBoolean("live");
        double timeSp = tiny ? 18 : low ? 20 : full ? (glass ? 30 : 32) : 28, labelSp = beside && !low ? 15 : tiny || low ? 10 : 13;
        String label = WidgetRows.label(d.optBoolean("walking")), time = WidgetRows.time(t, clock);
        // The time is always whole: where it, its badge or its height don't fit, the text and the badge get smaller.
        double fs = c.getResources().getConfiguration().fontScale, gap = glass && wide ? 16 : 8;
        double[] share = WidgetRows.shares(w - 2 * padX - gap, badge, tiny ? PILL_LEAST : .6 * badge, beside
            ? width(c, label + " ", labelSp, true) + timeWidth(c, time, timeSp, true) : Math.max(width(c, label, labelSp, true), timeWidth(c, time, timeSp, true)));
        double high = h - 2 * padY - (glass ? 0 : tall ? 2 + 16 * fs : 2), text = Math.min(share[1], high / ((beside ? timeSp : timeSp + labelSp) * 1.17 * fs));
        badge *= share[0];
        timeSp *= text;
        labelSp *= text;
        v.setImageViewBitmap(R.id.cookie, tiny ? pill(c, route(d), badge, chip, chipText)
            : glass ? ring(c, route(d), badge, fill, fg) : cookie(c, route(d), badge, chip, chipText));
        String one = WidgetRows.thenText(then, 1, clock), two = WidgetRows.thenText(then, 2, clock);
        String stop = d.optString("stop"), where = here > 1 || !tall ? stop : "", why = here > 1 && !tall ? "Catch next" : "";
        double room = w - 2 * padX - badge, small = labelSp;
        String tail = "";
        if (beside) {
            double left = room - 16 - width(c, label + " ", labelSp, true) - timeWidth(c, time, timeSp, true);
            tail = WidgetRows.fit(left, x -> width(c, " \u00b7 " + x, small, true), two, one, "");
        }
        v.setTextViewText(R.id.big, timeText(label, time, tail, (float) (labelSp / timeSp), !beside));
        v.setInt(R.id.big, "setMaxLines", beside ? 1 : 2);
        v.setTextViewTextSize(R.id.big, TypedValue.COMPLEX_UNIT_SP, (float) timeSp);
        if (!live) v.setTextColor(R.id.big, fg & 0xB3FFFFFF); // faded = scheduled, not live, as on the rows

        String head = head(d);
        v.setTextViewText(R.id.dest, head);
        double middle = glass ? room - (wide ? 16 : 8)
            : room - 20 - Math.max(timeWidth(c, time, timeSp, true), width(c, label, labelSp, true));
        double destinationSp;
        if (glass) {
            int sp = !wide || low ? 12 : 15;
            destinationSp = sp;
            v.setTextViewTextSize(R.id.dest, TypedValue.COMPLEX_UNIT_SP, sp);
            v.setTextViewTextSize(R.id.then, TypedValue.COMPLEX_UNIT_SP, sp);
            String more = WidgetRows.fit(middle - width(c, head, sp, false) - 4, x -> width(c, "\u00b7 " + x, sp, false), WidgetRows.join(why, where), where, "");
            v.setTextViewText(R.id.then, more.isEmpty() ? "" : "\u00b7 " + more);
        } else {
            int lines = WidgetRows.linesUnder(high, h >= 70 ? 2 : 1, fs);
            double less = WidgetRows.lowShare(high, fs);
            destinationSp = 16 * less;
            v.setTextViewTextSize(R.id.dest, TypedValue.COMPLEX_UNIT_SP, (float) destinationSp);
            v.setTextViewTextSize(R.id.then, TypedValue.COMPLEX_UNIT_SP, (float) (12 * less));
            v.setInt(R.id.then, "setMaxLines", lines);
            v.setTextViewText(R.id.then, WidgetRows.fit(lines, x -> WidgetRows.lines(x, middle, y -> width(c, y, 12 * less, false)), WidgetRows.join(why, where, two),
                WidgetRows.join(why, where, one), WidgetRows.join(where, one), where, ""));
        }
        // Across stops the lead is the bus to leave for first, not the app's first card: say why it's on top (2026-10-27).
        String from = group.isEmpty() ? here + " stops" : group;
        int headerSp = glass ? 13 : 12;
        double header = glass ? room - 16 : w - 2 * padX - width(c, "00:00", 12, true) - 8;
        String street = here == 1 ? stop : from;
        double weather = word.isEmpty() ? 0 : width(c, word, headerSp, false) + 8;
        double destination = width(c, head, destinationSp, !glass);
        // A narrow Card uses its 12 sp header for the destination. Ring keeps it under the time.
        boolean fitsMiddle = wide && destination <= middle;
        double fallback = !glass && tall ? header : middle;
        double fallbackWidth = !glass && tall ? width(c, head, headerSp, true) : destination;
        WidgetRows.Detail detail = WidgetRows.detail(fitsMiddle, fallback, fallbackWidth,
            header, width(c, street, headerSp, !glass), weather);
        boolean showStreet = detail == WidgetRows.Detail.STREET || detail == WidgetRows.Detail.WEATHER;
        if (detail != WidgetRows.Detail.WEATHER) {
            v.setViewVisibility(R.id.wx, View.GONE);
            weather = 0;
        }
        if (!showStreet) {
            v.setViewVisibility(R.id.then, View.GONE);
            if (!glass && tall) v.setViewVisibility(R.id.mid, View.GONE);
            if (glass || detail == WidgetRows.Detail.TIME) v.setViewVisibility(R.id.bar, View.GONE);
            if (detail == WidgetRows.Detail.TIME) v.setViewVisibility(R.id.dest, View.GONE);
        }
        v.setTextViewText(R.id.stop, !showStreet ? head : here == 1 ? stop
            : WidgetRows.fit(header - weather, x -> width(c, x, headerSp, !glass), "Catch next \u00b7 " + from, from));
        v.setViewPadding(R.id.rows, 0, tall && glass ? Math.round(8 * dp) : 0, 0, 0); // a short widget needs its whole height
    }

    /** The saved timetable's end for this group's stops (the earliest, 0 when one has none): it covers 30 h from when it was saved. */
    private static long savedTo(SharedPreferences p, List<JSONObject> stops, String group) {
        long to = Long.MAX_VALUE;
        for (JSONObject s : stops) {
            if (!group.isEmpty() && !group.equals(s.optString("group"))) continue;
            try {
                to = Math.min(to, new JSONObject(p.getString("tt:" + s.optString("id"), "{}")).optLong("to"));
            } catch (Exception e) {
                to = 0;
            }
        }
        return to == Long.MAX_VALUE ? 0 : to;
    }

    /** Why the list is empty. Said from a saved timetable that no longer reaches 3 h ahead, "no buses" is false (it only ran out). */
    static String emptyNote(String ended, int stops, boolean walking, boolean picked, boolean offline, long to, long now, java.text.DateFormat clock) {
        if (!ended.isEmpty()) return ended + ". No times for " + (stops == 1 ? "this stop." : "these stops.");
        if (offline && to < now + 3 * 3600) { // to == 0: a copy that says nothing about its end is as bad as an ended one
            long ago = now - to;
            String end = to > now ? "only run to " + clock.format(new java.util.Date(to * 1000))
                : ago < 3600 ? "ended at " + clock.format(new java.util.Date(to * 1000))
                : "ended " + (ago >= 48 * 3600 ? ago / 86400 + " days" : ago / 3600 + " h") + " ago";
            return "Live is down; saved times " + end + (end.endsWith(".") ? "" : ".") + " Open the app."; // Canadian clocks end in "p.m."
        }
        return walking ? "No bus you can still walk to in the next 3 hours." : picked ? "No buses on your routes in the next 3 hours."
            : "No buses in the next 3 hours.";
    }

    /** "Timetable ended Dec 19" from the server's date, "" when it sent none. */
    static String ended(String date) {
        return date.isEmpty() ? "" : "Timetable ended " + java.time.LocalDate.parse(date)
            .format(java.time.format.DateTimeFormatter.ofPattern("MMM d", java.util.Locale.US));
    }

    /** The weather, asked for once in 10 minutes: no edge copy stands before it, so each ask reaches our server. */
    private static JSONObject weatherNow(SharedPreferences p, String path, long by) throws Exception {
        long now = System.currentTimeMillis() / 1000;
        JSONObject kept = new JSONObject(p.getString("wx", "{}"));
        if (path.equals(kept.optString("path")) && young(kept.optLong("phone"), now, 600)) return kept.getJSONObject("wx");
        JSONObject wx = new JSONObject(get(MainActivity.SITE + path, by));
        p.edit().putString("wx", new JSONObject().put("path", path).put("phone", now).put("wx", wx).toString()).apply();
        return wx;
    }

    /** Saved at most this long ago; not when the phone's clock was set back since. */
    static boolean young(long saved, long now, long most) {
        return now >= saved && now - saved < most;
    }

    /** The weather where this stop is: "yyj:100" is Victoria, a bare id Edmonton (cityOf in web/app.js). */
    static String weather(String stopId) {
        return "api/weather" + (stopId.matches("[a-z]{3}:.*") ? "?city=" + stopId.substring(0, 3) : "");
    }

    /** One bus under the hero; with its stop's name small underneath when the group has several stops. A narrow widget has the
     *  time over where it goes. then: the later times that have no row. wrap: a long destination may take two lines. */
    private static RemoteViews row(Context c, JSONObject r, WidgetRows.Trip t, String then, boolean stop, boolean wrap, int w, boolean glass, boolean dark,
                                   int fg, int chip, int chipText, WidgetRows.Clock clock) {
        RemoteViews row = new RemoteViews(c.getPackageName(), glass ? R.layout.widget_row : R.layout.widget_row_m);
        if (!glass) row.setInt(R.id.row, "setBackgroundResource", dark ? R.drawable.widget_row_dark : R.drawable.widget_row_light);
        row.setContentDescription(R.id.badge, "Route " + route(r)); // the badge is a picture: TalkBack read nothing
        String head = head(r), label = WidgetRows.label(r.optBoolean("walking")), time = WidgetRows.time(t, clock);
        int faded = fg & 0xB3FFFFFF, timeColor = r.optBoolean("live") ? fg : faded; // faded = scheduled, not live
        row.setTextColor(R.id.head, fg);
        row.setTextColor(R.id.times, timeColor);
        double pill = pill(route(r)), inner = w - (glass ? 24 : 40) - 8; // what the badge and the texts share
        if (w < 200) {
            double[] share = WidgetRows.shares(inner, pill, PILL_LEAST, width(c, label + " ", 13, false) + timeWidth(c, time, 13, false));
            boolean over = share[1] < .75; // too small to read: the time goes under its words, where the bus goes is left out
            if (over) share = WidgetRows.shares(inner, pill, PILL_LEAST, Math.max(width(c, label, 13, false), timeWidth(c, time, 13, false)));
            row.setImageViewBitmap(R.id.badge, pill(c, route(r), pill * share[0], chip, chipText));
            row.setTextViewText(R.id.head, over ? timeText(label, time, "", 1, true)
                : android.text.TextUtils.concat(timeText(label, time, "", 1, false), small(head, fg)));
            row.setTextViewTextSize(R.id.head, TypedValue.COMPLEX_UNIT_SP, (float) (13 * share[1]));
            row.setTextColor(R.id.head, timeColor);
            row.setViewVisibility(R.id.times, View.GONE);
            return row;
        }
        double times = stop ? Math.max(width(c, label, 11.2, true), timeWidth(c, time, 16, true)) : width(c, label + " ", 16, true) + timeWidth(c, time, 16, true);
        double[] share = WidgetRows.shares(inner - 8, pill, PILL_LEAST, times);
        double room = inner - 8 - pill * share[0] - times * share[1];
        row.setImageViewBitmap(R.id.badge, pill(c, route(r), pill * share[0], chip, chipText));
        if (share[1] < 1) row.setTextViewTextSize(R.id.times, TypedValue.COMPLEX_UNIT_SP, (float) (16 * share[1]));
        int lines = WidgetRows.headLines(stop, wrap);
        row.setInt(R.id.head, "setMaxLines", stop ? lines + 1 : lines);
        if (stop) {
            String name = r.optString("stop");
            String street = WidgetRows.fit(room, x -> width(c, x, 12, false), WidgetRows.join(name, then), name, "");
            if (street.isEmpty() || width(c, head, glass ? 15 : 14, false) > room)
                row.setTextViewText(R.id.head, head);
            else row.setTextViewText(R.id.head, android.text.TextUtils.concat(head, small(street, faded)));
        } else row.setTextViewText(R.id.head, WidgetRows.fit(room, x -> width(c, x, 15, false), WidgetRows.join(head, then), head));
        row.setTextViewText(R.id.times, timeText(label, time, "", stop ? .7f : 1, stop));
        return row;
    }

    /** The smaller line under a row's first one. */
    private static CharSequence small(String under, int color) {
        android.text.SpannableString s = new android.text.SpannableString("\n" + under);
        s.setSpan(new android.text.style.RelativeSizeSpan(.8f), 1, s.length(), 0);
        s.setSpan(new android.text.style.ForegroundColorSpan(color), 1, s.length(), 0);
        return s;
    }

    /** "Walk at 13:35", the words smaller than the time and over or beside it, then the tail in the words' size. AM or PM is small. */
    private static CharSequence timeText(String label, String time, String tail, float labelSize, boolean over) {
        String end = tail.isEmpty() ? "" : " \u00b7 " + tail;
        android.text.SpannableString s = new android.text.SpannableString(label + (over ? "\n" : " ") + time + end);
        int start = label.length() + 1, at = start + time.length(), from = start + digits(time)[0], to = start + digits(time)[1];
        if (from > start) s.setSpan(new android.text.style.RelativeSizeSpan(MARK), start, from, 0);
        if (to < at) s.setSpan(new android.text.style.RelativeSizeSpan(MARK), to, at, 0);
        s.setSpan(new android.text.style.RelativeSizeSpan(labelSize), 0, start, 0);
        s.setSpan(new android.text.style.RelativeSizeSpan(labelSize), at, s.length(), 0);
        return s;
    }

    /** How wide a text is, in dp, with 6% to spare for a phone's own font. */
    private static double width(Context c, String text, double sp, boolean bold) {
        return ems(text, bold) * sp * c.getResources().getConfiguration().fontScale * 1.06;
    }

    /** The width of a time as timeText draws it. */
    private static double timeWidth(Context c, String time, double sp, boolean bold) {
        int[] d = digits(time);
        return width(c, time.substring(d[0], d[1]), sp, bold) + width(c, time.substring(0, d[0]), sp * MARK, bold) + width(c, time.substring(d[1]), sp * MARK, bold);
    }

    private static final float MARK = .6f; // the size of AM or PM beside its time

    /** Where "6:15" starts and ends in "6:15 PM"; some languages write the PM first. */
    private static int[] digits(String time) {
        int from = 0, to = time.length();
        while (from < to && !Character.isDigit(time.charAt(from))) from++;
        while (to > from && !Character.isDigit(time.charAt(to - 1))) to--;
        return new int[]{from, to};
    }

    private static double ems(String text, boolean bold) {
        Paint p = new Paint();
        p.setTypeface(Typeface.create("sans-serif", bold ? Typeface.BOLD : Typeface.NORMAL));
        p.setTextSize(100);
        return p.measureText(text) / 100;
    }

    private static String route(JSONObject d) {
        return d.optString("route").replaceFirst("^0+(?=\\w)", "");
    }

    private static String head(JSONObject d) {
        String route = route(d), head = d.optString("headsign");
        return head.startsWith(route + " ") ? head.substring(route.length() + 1) : head;
    }

    private static final double PILL_LEAST = 27;

    /** A row pill's full width, in dp. */
    private static double pill(String text) {
        return Math.max(26 * 1.4, ems(text, true) * 13 + 14);
    }

    /** A route pill as a picture, 26 dp high; narrower than its full width, the name gets smaller. */
    private static Bitmap pill(Context c, String text, double wDp, int bg, int fg) {
        float dp = c.getResources().getDisplayMetrics().density;
        int W = Math.round((float) wDp * dp), H = Math.round(26 * dp);
        Bitmap b = Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888);
        Canvas k = new Canvas(b);
        Paint f = new Paint(Paint.ANTI_ALIAS_FLAG);
        f.setColor(bg);
        k.drawRoundRect(0, 0, W, H, H * .32f, H * .32f, f);
        name(k, text, 13 * dp, W - 6 * dp, fg, 0);
        return b;
    }

    /** The big route badge as a picture: a circle with nine soft bumps, like the app's cookie.svg. */
    private static Bitmap cookie(Context c, String text, double sizeDp, int bg, int fg) {
        int S = Math.round((float) sizeDp * c.getResources().getDisplayMetrics().density);
        Bitmap b = Bitmap.createBitmap(S, S, Bitmap.Config.ARGB_8888);
        Canvas k = new Canvas(b);
        Paint f = new Paint(Paint.ANTI_ALIAS_FLAG);
        f.setColor(bg);
        Path path = new Path();
        float r = S / 2f;
        for (int i = 0; i <= 180; i++) {
            double a = i * Math.PI / 90, rr = r * (.9 + .1 * Math.cos(9 * a));
            if (i == 0) path.moveTo((float) (r + rr), r); else path.lineTo((float) (r + rr * Math.cos(a)), (float) (r + rr * Math.sin(a)));
        }
        k.drawPath(path, f);
        name(k, text, S * (text.length() > 3 ? .3f : .36f), S * .8f, fg, 0);
        return b;
    }

    /** The route's name in the middle of a badge, smaller when it is wider than most; shadow: its blur, 0 for none. */
    private static void name(Canvas k, String text, float size, float most, int color, float shadow) {
        Paint t = new Paint(Paint.ANTI_ALIAS_FLAG);
        t.setTypeface(Typeface.create("sans-serif", Typeface.BOLD)); // DEFAULT_BOLD drew thin with Samsung's font
        t.setColor(color);
        t.setTextAlign(Paint.Align.CENTER);
        t.setTextSize(size);
        t.setTextSize(size * Math.min(1, most / Math.max(1, t.measureText(text))));
        if (shadow > 0) t.setShadowLayer(shadow, 0, shadow / 4, 0xCC000000);
        k.drawText(text, k.getWidth() / 2f, k.getHeight() / 2f - (t.descent() + t.ascent()) / 2, t);
    }

    /** The ring widget's badge: the route inside a ring filled to f, like the wave. */
    private static Bitmap ring(Context c, String text, double sizeDp, float f, int fg) {
        float dp = c.getResources().getDisplayMetrics().density, S = (float) sizeDp * dp, sw = (sizeDp > 60 ? 6 : 5) * dp;
        Bitmap b = Bitmap.createBitmap(Math.round(S), Math.round(S), Bitmap.Config.ARGB_8888);
        Canvas k = new Canvas(b);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeWidth(sw);
        p.setStrokeCap(Paint.Cap.ROUND);
        android.graphics.RectF o = new android.graphics.RectF(sw / 2, sw / 2, S - sw / 2, S - sw / 2);
        p.setColor(0x2EFFFFFF);
        k.drawOval(o, p);
        p.setColor(0xFF9FF5C6); // the app's mint
        k.drawArc(o, -90, 360 * f, false, p);
        name(k, text, S * (text.length() > 3 ? .24f : .32f), S * .76f, fg, 4 * dp);
        return b;
    }

    /** The app's wave as a picture: filled to f with waves that flatten toward the tip, then the track line. */
    private static Bitmap wave(Context c, int wDp, float f, int color) {
        float dp = c.getResources().getDisplayMetrics().density;
        int W = Math.max(1, Math.round(wDp * dp)), H = Math.round(14 * dp);
        Bitmap b = Bitmap.createBitmap(W, H, Bitmap.Config.ARGB_8888);
        Canvas k = new Canvas(b);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setStyle(Paint.Style.STROKE);
        p.setStrokeCap(Paint.Cap.ROUND);
        float mid = H / 2f, x0 = 3 * dp, end = x0 + f * (W - 6 * dp), amp = f >= 1 ? 0 : 4 * dp;
        p.setStrokeWidth(3.5f * dp);
        p.setColor(color & 0x40FFFFFF);
        if (end < W - x0) k.drawLine(end, mid, W - x0, mid, p);
        p.setStrokeWidth(4.5f * dp);
        p.setColor(color);
        Path path = new Path();
        path.moveTo(x0, mid);
        for (float x = x0; x <= end; x += dp)
            path.lineTo(x, mid + amp * (float) (Math.pow(1 - (x - x0) / (end - x0 + 1), .85) * Math.sin((x - x0) / (5 * dp))));
        k.drawPath(path, p);
        return b;
    }

    /** The group of the saved stop nearest the phone; the app's current tab when the phone can't say where it is. */
    private static String nearestGroup(Context c, List<JSONObject> stops, String fallback) {
        Location me = null;
        if (c.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED) {
            LocationManager lm = c.getSystemService(LocationManager.class);
            for (String provider : lm.getProviders(true)) {
                Location l;
                try {
                    l = lm.getLastKnownLocation(provider); // "gps" with coarse-only permission throws on some versions
                } catch (SecurityException e) {
                    continue;
                }
                if (l != null && (me == null || l.getTime() > me.getTime())) me = l;
            }
        }
        // ponytail: last known fix only, often null in the background without background-location permission;
        // a live fix would need that permission plus a foreground service.
        if (me == null) return fallback;
        String best = fallback;
        float bestM = Float.MAX_VALUE;
        float[] d = new float[1];
        for (JSONObject s : stops) {
            if (s.optString("group").isEmpty() || !s.has("lat")) continue;
            Location.distanceBetween(me.getLatitude(), me.getLongitude(), s.optDouble("lat"), s.optDouble("lon"), d);
            if (d[0] < bestM) { bestM = d[0]; best = s.optString("group"); }
        }
        return best;
    }

    /**
     * One stop's buses, filtered like the page (my routes, walk time, how many), added as trips.
     * Offline it falls back to the stop's saved 30 h timetable, as the page does, and returns true.
     */
    private static boolean departures(Context c, SharedPreferences p, JSONObject s, int extra, List<JSONObject> deps, List<WidgetRows.Trip> trips,
                                      java.util.Set<String> alerts, int maxAge, long by) throws Exception {
        String id = Uri.encode(s.optString("id")), key = "tt:" + s.optString("id");
        JSONObject tt;
        try {
            tt = new JSONObject(p.getString(key, "{}"));
        } catch (Exception e) { // a bad saved copy must not break the stop for good: drop it, the top-up below refills it
            p.edit().remove(key).apply();
            tt = new JSONObject();
        }
        JSONArray all;
        long now;
        boolean offline = false;
        try {
            // maxAge > 0 (your other groups): reuse the last answer that young, so they cost a call per 5 min, not per minute
            JSONObject r = new JSONObject(p.getString("live:" + s.optString("id"), "{\"phone\":0}"));
            if (maxAge <= 0 || System.currentTimeMillis() / 1000 - r.getLong("phone") > maxAge) {
                r = new JSONObject(get(MainActivity.SITE + "api/stops/" + id + "/departures?n=30", by));
                r.put("phone", System.currentTimeMillis() / 1000); // when it came, for the clock skew below
                if (maxAge > 0) p.edit().putString("live:" + s.optString("id"), r.toString()).apply();
            }
            // a reused answer: the server's "now" moved on by as long as the phone's has since it came
            now = r.getLong("now") + System.currentTimeMillis() / 1000 - r.getLong("phone");
            all = r.getJSONArray("departures");
            long la = r.optLong("live_age") + System.currentTimeMillis() / 1000 - r.getLong("phone"); // a reused answer ages too
            if (la > 120) { // ETS's feed stalled: its last predictions aren't live any more, as the page says
                alerts.add("Times may be out of date (last live " + DateFormat.getTimeFormat(c)
                    .format(new java.util.Date((now - la) * 1000)) + ").");
                for (int i = 0; i < all.length(); i++) all.getJSONObject(i).put("live", false).put("at", false);
            }
            s.put("ended", ended(r.optString("ended")));
            JSONArray al = r.optJSONArray("alerts");
            for (int i = 0; al != null && i < al.length(); i++) {
                JSONObject a = al.getJSONObject(i);
                JSONArray use = a.optJSONArray("use");
                // one line on the widget, so "use #1457" goes first where the end may be cut off
                alerts.add((use != null && use.length() > 0 ? "Use #" + use.getJSONObject(0).optString("code") + ": " : "") + a.optString("head"));
            }
            if (tt.optLong("to") - now < 12 * 3600) try { // same 12 h top-up rule as the page
                String body = get(MainActivity.SITE + "api/stops/" + id + "/timetable?hours=30", by);
                JSONObject fresh = new JSONObject(body);
                fresh.getJSONArray("rows"); // only a real timetable replaces the saved one
                p.edit().putString(key, fresh.put("ended", r.optString("ended")).toString()).apply(); // kept for offline: "ended", not "no buses"
            } catch (Exception e) {
                android.util.Log.w("yeg", "timetable: " + e);
            }
        } catch (Exception e) {
            android.util.Log.w("yeg", "stop " + id + ", using the saved timetable: " + e);
            JSONArray rows = tt.optJSONArray("rows");
            if (rows == null || dropped(e)) throw e; // a stop ETS dropped: its saved times would send you to a dead stop
            offline = true;
            s.put("ended", ended(tt.optString("ended")));
            now = System.currentTimeMillis() / 1000;
            all = new JSONArray();
            for (int i = 0; i < rows.length(); i++) {
                JSONArray t = rows.getJSONArray(i); // [time, route, headsign, color, text_color]
                if (t.getLong(0) < now - 30) continue;
                all.put(new JSONObject().put("time", t.getLong(0)).put("route", t.getString(1)).put("headsign", t.getString(2))
                    .put("color", t.optString(3)).put("text_color", t.optString(4)).put("live", false));
            }
        }
        long walk = s.optLong("walk", 0) > 0 ? (s.optLong("walk") + extra) * 60 : 0;
        // the server's clock, not the phone's, decides what has left; shift so the phone's "now" lines up
        long skew = System.currentTimeMillis() / 1000 - now;
        JSONArray only = s.optJSONArray("only");
        int room = s.optInt("n", 3);
        java.util.Set<String> lines = new java.util.HashSet<>();
        for (int i = 0; i < all.length(); i++) {
            JSONObject d = all.getJSONObject(i);
            if (only != null && !only.toString().contains("\"" + d.optString("route") + "\"")) continue;
            if (left(d.getLong("time"), walk, now, d.optBoolean("at"))) continue;
            String line = d.optString("route") + "|" + d.optString("headsign");
            if (!WidgetRows.lists(room, lines.contains(line), d.getLong("time"), now)) continue;
            lines.add(line);
            d.put("walking", walk > 0).put("stop", s.optString("name"));
            long leave = d.getLong("time") - walk;
            trips.add(new WidgetRows.Trip(leave + skew, leave, line, s.optString("id"), d.optString("trip"), deps.size()));
            deps.add(d);
            room--;
        }
        return offline;
    }

    /** Gone, or too soon to walk to. A bus standing at the stop past its time has not left. */
    static boolean left(long time, long walk, long now, boolean at) {
        return walk > 0 ? time - walk < now : time < now - 30 && !at;
    }

    /** Why Android won't let the widget fetch while the app is closed, or "" when it would: then it's really offline. */
    private static String blocked(Context c) {
        PowerManager pm = c.getSystemService(PowerManager.class);
        if (pm.isPowerSaveMode() && !pm.isIgnoringBatteryOptimizations(c.getPackageName()))
            return "Battery saver stops live times here.";
        // Not only on metered networks: on the S24 (2026-12-06) Data saver blocked the widget's DNS on home Wi-Fi under a VPN
        // (netpolicy: blocked=APP_BACKGROUND|DATA_SAVER) while isActiveNetworkMetered() was false, so this said "live down".
        if (dataSaver(c)) return "Data saver stops live times here.";
        return "";
    }

    private static boolean dataSaver(Context c) {
        return c.getSystemService(ConnectivityManager.class).getRestrictBackgroundStatus() == ConnectivityManager.RESTRICT_BACKGROUND_STATUS_ENABLED;
    }

    /** The phone has a working internet connection, so a failed fetch is our end. */
    private static boolean online(Context c) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        android.net.NetworkCapabilities nc = cm.getNetworkCapabilities(cm.getActiveNetwork());
        return nc != null && nc.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_VALIDATED);
    }

    /** Wrap a lone message before reducing its size, even at the largest system font. */
    private static RemoteViews alone(Context c, RemoteViews v, String message, int fg, int w, int h) {
        RemoteViews note = note(c, message, fg);
        v.setInt(R.id.root, "setGravity", android.view.Gravity.CENTER);
        double scale = c.getResources().getConfiguration().fontScale;
        float sp = 13;
        int lines;
        while (true) {
            float size = sp;
            lines = (int) WidgetRows.lines(message, w - 32, x -> width(c, x, size, true));
            if (WidgetRows.high(sp, lines, scale) <= h - 34 || sp <= 8) break;
            sp -= .5f;
        }
        note.setInt(R.id.text, "setGravity", android.view.Gravity.CENTER);
        note.setBoolean(R.id.text, "setSingleLine", false);
        note.setInt(R.id.text, "setMaxLines", lines);
        note.setTextViewTextSize(R.id.text, TypedValue.COMPLEX_UNIT_SP, sp);
        return note;
    }

    private static RemoteViews note(Context c, String text, int color) {
        RemoteViews t = new RemoteViews(c.getPackageName(), R.layout.widget_stop);
        t.setTextViewText(R.id.text, text);
        t.setTextColor(R.id.text, color);
        return t;
    }

    /** The server's own answer that ETS no longer lists this stop (not any 404: an edge or proxy 404 is just "down"). */
    private static boolean dropped(Exception e) {
        String m = String.valueOf(e.getMessage());
        return m.startsWith("HTTP 404") && m.contains("no such stop");
    }

    /** The edge waits 4 s for one server, then 6 s for the other: 11 s hears the second answer. */
    static int readFor(long left) {
        return (int) Math.min(11000, left);
    }

    static String get(String url, long by) throws Exception {
        long left = by - SystemClock.elapsedRealtime();
        if (left < 1000) throw new java.net.SocketTimeoutException("no time left in this update"); // and 0 would mean no limit
        HttpURLConnection h = (HttpURLConnection) new URL(url).openConnection();
        h.setConnectTimeout((int) Math.min(4000, left));
        h.setReadTimeout(readFor(left));
        h.setRequestProperty("User-Agent", "YEGBus-Android/1"); // Cloudflare turns away blank and library agents
        try {
            if (h.getResponseCode() != 200) { // the body says why: {"error": "no such stop"} is the stop gone, not us offline
                String why = "";
                try (InputStream er = h.getErrorStream()) {
                    if (er != null) why = new String(er.readNBytes(200), "UTF-8");
                } catch (Exception e) {
                    why = e.toString();
                }
                throw new Exception("HTTP " + h.getResponseCode() + " " + why);
            }
            try (InputStream in = h.getInputStream()) {
                return new String(in.readAllBytes(), "UTF-8");
            }
        } finally {
            h.disconnect();
        }
    }
}
