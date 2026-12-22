package site.fysh.bus;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.os.SystemClock;
import android.text.format.DateFormat;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The one "leave now" alarm. Two system alarms: GO at the time to leave, always set to the last time known, so it goes off
 * with no signal; and LOOK, which asks for the live time and moves GO. GO never waits for the network.
 */
public class LeaveAlarm extends BroadcastReceiver {
    private static final String PREFS = "leave", KEY = "alarm", CHANNEL = "leave";
    private static final String GO = "site.fysh.bus.LEAVE", LOOK = "site.fysh.bus.LOOK";
    private static final int NOTE = 1;
    /** One look ends by then: Android gives a sleeping phone's alarm the network for only a few seconds. */
    private static final long LOOK_MS = 20000;

    @Override
    public void onReceive(Context c, Intent i) {
        if (LOOK.equals(i.getAction())) {
            PendingResult done = goAsync();
            new Thread(() -> {
                try {
                    look(c);
                } finally {
                    done.finish();
                }
            }).start();
        } else if (GO.equals(i.getAction())) {
            JSONObject a = read(c);
            if (a != null) step(c, a.optLong("id"), LeaveTime.NO_ANSWER, false, false);
        }
    }

    /** The page's request as an alarm. Only for a stop you saved with a walk time; its name is ours, not the page's. */
    static JSONObject parse(Context c, String request) throws Exception {
        JSONObject r = new JSONObject(request);
        long now = System.currentTimeMillis() / 1000, sched = r.getLong("sched"), bus = r.getLong("time"), walk = r.getLong("walk");
        String trip = r.getString("trip"), line = r.getString("line"), stop = r.getString("stop");
        if (!LeaveTime.ok(trip, line, sched, bus, walk, now)) throw new Exception("not a bus you can set an alarm for");
        JSONArray saved = new JSONArray(c.getSharedPreferences(BusWidget.PREFS, Context.MODE_PRIVATE).getString("stops", "[]"));
        for (int i = 0; i < saved.length(); i++) {
            JSONObject s = saved.getJSONObject(i);
            if (s.optString("id").equals(stop) && s.optLong("walk") > 0)
                return new JSONObject().put("id", System.currentTimeMillis()).put("stop", stop).put("name", s.optString("name"))
                    .put("trip", trip).put("line", line).put("sched", sched).put("bus", bus).put("walk", walk).put("seen", now)
                    .put("live", r.optBoolean("live"));
        }
        throw new Exception("not a saved stop with a walk time");
    }

    /** Starts it and looks at the live time at once. Returns the bus whose alarm it replaced, or "". */
    static synchronized String set(Context c, JSONObject a) {
        JSONObject old = read(c);
        cancel(c);
        write(c, a);
        LeaveTime t = LeaveTime.plan(a.optLong("bus"), LeaveTime.NO_ANSWER, a.optLong("walk"), System.currentTimeMillis() / 1000);
        arm(c, t);
        lookNow(c);
        boolean other = old != null && !old.optBoolean("told")
            && !(old.optString("trip").equals(a.optString("trip")) && old.optLong("sched") == a.optLong("sched") && old.optString("stop").equals(a.optString("stop")));
        return other ? old.optString("line") : "";
    }

    static synchronized void cancel(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        am.cancel(intent(c, GO));
        am.cancel(intent(c, LOOK));
        prefs(c).edit().remove(KEY).apply();
        c.getSystemService(NotificationManager.class).cancel(NOTE);
    }

    /** The alarm that is set, or null. It clears itself here once the bus has gone. */
    static synchronized JSONObject current(Context c) {
        JSONObject a = read(c);
        if (a == null || System.currentTimeMillis() / 1000 <= a.optLong("bus") + 60) return a;
        cancel(c);
        return null;
    }

    /** App opened: look again, which also puts back the system alarms a restart of the phone wiped. */
    static void resume(Context c) {
        JSONObject a = current(c);
        if (a != null && !a.optBoolean("told")) lookNow(c);
    }

    static boolean canNotify(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        NotificationChannel ch = new NotificationChannel(CHANNEL, "Time to leave", NotificationManager.IMPORTANCE_HIGH);
        ch.enableVibration(true);
        nm.createNotificationChannel(ch);
        return nm.areNotificationsEnabled() && nm.getNotificationChannel(CHANNEL).getImportance() != NotificationManager.IMPORTANCE_NONE;
    }

    static boolean canExact(Context c) {
        return Build.VERSION.SDK_INT < 31 || c.getSystemService(AlarmManager.class).canScheduleExactAlarms();
    }

    static String clock(Context c, long t) {
        return DateFormat.getTimeFormat(c).format(new java.util.Date(t * 1000));
    }

    private static void lookNow(Context c) {
        c.sendBroadcast(new Intent(LOOK).setClass(c, LeaveAlarm.class));
    }

    private static void look(Context c) {
        JSONObject a = read(c);
        if (a == null || a.optBoolean("told")) return;
        long answer = LeaveTime.NO_ANSWER;
        boolean live = false;
        try {
            JSONObject r = new JSONObject(BusWidget.get(MainActivity.SITE + "api/stops/" + Uri.encode(a.getString("stop"))
                + "/departures?n=30", SystemClock.elapsedRealtime() + LOOK_MS));
            JSONArray all = r.getJSONArray("departures");
            JSONObject d = find(all, a);
            if (d != null) {
                answer = d.getLong("time") + System.currentTimeMillis() / 1000 - r.getLong("now"); // on the phone's clock
                live = d.optBoolean("live") && r.optLong("live_age") <= 120;
            } else if (find(r.optJSONArray("cancelled"), a) != null) answer = LeaveTime.CANCELLED;
            else if (find(r.optJSONArray("closed"), a) != null) answer = LeaveTime.CLOSED;
            // a full list that ends before our bus says nothing about it
            else if (all.length() < 30 || all.getJSONObject(all.length() - 1).getLong("time") > a.getLong("bus")) answer = LeaveTime.UNLISTED;
        } catch (Exception e) {
            android.util.Log.w("yeg", "leave alarm, keeping the last time: " + e);
        }
        step(c, a.optLong("id"), answer, live, true);
    }

    private static JSONObject find(JSONArray buses, JSONObject a) {
        for (int i = 0; buses != null && i < buses.length(); i++) {
            JSONObject d = buses.optJSONObject(i); // a loop bus passes twice on one trip: its timetable time tells them apart
            if (d != null && d.optString("trip").equals(a.optString("trip")) && d.optLong("sched") == a.optLong("sched")) return d;
        }
        return null;
    }

    /** Moves the alarm, or says what happened, once. id: an answer for an alarm since replaced or cancelled is dropped. */
    private static synchronized void step(Context c, long id, long answer, boolean live, boolean looked) {
        JSONObject a = read(c);
        if (a == null || a.optBoolean("told") || a.optLong("id") != id) return;
        long now = System.currentTimeMillis() / 1000, walk = a.optLong("walk");
        LeaveTime t = LeaveTime.plan(a.optLong("bus"), answer, walk, now);
        try {
            if (looked) a.put("failed", answer == LeaveTime.NO_ANSWER);
            if (answer != LeaveTime.NO_ANSWER) a.put("seen", now).put("live", live);
            a.put("bus", t.bus).put("told", t.act != LeaveTime.Act.WAIT);
        } catch (org.json.JSONException e) {
            throw new IllegalStateException(e);
        }
        if (t.act == LeaveTime.Act.WAIT) {
            write(c, a);
            arm(c, t);
            return;
        }
        cancel(c);
        boolean lost = LeaveTime.lost(a.optBoolean("failed"), a.optLong("seen"), now);
        String text = t.text(a.optString("name"), walk, now, a.optBoolean("live"), lost ? a.optLong("seen") : 0, DateFormat.getTimeFormat(c));
        Notification.Builder n = new Notification.Builder(c, CHANNEL).setSmallIcon(R.drawable.ic_leave).setColor(0xFF17694A)
            .setContentTitle(t.title(a.optString("line"))).setContentText(text).setStyle(new Notification.BigTextStyle().bigText(text))
            .setCategory(Notification.CATEGORY_ALARM).setVisibility(Notification.VISIBILITY_PUBLIC)
            .setContentIntent(open(c)).setAutoCancel(true);
        if (t.act == LeaveTime.Act.LEAVE) {
            n.setTimeoutAfter((t.bus - now + 60) * 1000);
            write(c, a); // the page keeps showing it until the bus goes
        }
        c.getSystemService(NotificationManager.class).notify(NOTE, n.build());
    }

    /** setAlarmClock wakes a locked, sleeping phone on time, is never rationed, and puts the time on the lock screen. */
    private static void arm(Context c, LeaveTime t) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        am.setAlarmClock(new AlarmManager.AlarmClockInfo(t.leave * 1000, open(c)), intent(c, GO));
        if (t.check > 0) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, t.check * 1000, intent(c, LOOK));
        else am.cancel(intent(c, LOOK));
    }

    private static PendingIntent intent(Context c, String action) {
        Intent i = new Intent(action).setClass(c, LeaveAlarm.class);
        if (GO.equals(action)) i.addFlags(Intent.FLAG_RECEIVER_FOREGROUND); // ahead of the background queue
        return PendingIntent.getBroadcast(c, 0, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private static PendingIntent open(Context c) {
        return PendingIntent.getActivity(c, 3, new Intent(c, MainActivity.class)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE);
    }

    private static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static void write(Context c, JSONObject a) {
        prefs(c).edit().putString(KEY, a.toString()).apply();
    }

    private static JSONObject read(Context c) {
        String a = prefs(c).getString(KEY, "");
        if (a.isEmpty()) return null;
        try {
            return new JSONObject(a);
        } catch (org.json.JSONException e) {
            android.util.Log.w("yeg", "saved alarm unreadable: " + e);
            return null;
        }
    }
}
