package site.fysh.bus;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInstaller;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/**
 * In-app update, the shape of the Prometheus app's: canadabus.org/app/latest.json says {versionCode, versionName, apk, sha256},
 * a newer versionCode is offered, the APK is downloaded, its sha256 checked, and Android's own installer asks the user.
 * Outside-host rules: our own site; 10 s connect / 30 s read; one request per check, at most one check a day (a failed
 * check counts too, so there is no retry loop); the manifest can only move the app up, never down.
 */
final class Updater {
    static final String BASE = "https://canadabus.org/app/";
    static final long DAY_MS = 24L * 60 * 60 * 1000;
    private static final String PREFS = "update";

    /** A parsed latest.json. */
    static final class Info {
        int code; String name, apk, sha;
    }

    /** Called when the app is in front. Does nothing if a check ran in the last day. */
    static void checkOnOpen(Activity a) {
        SharedPreferences p = a.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        long now = System.currentTimeMillis();
        long last = p.getLong("last", 0);
        if (now - last < DAY_MS && now >= last) return;
        p.edit().putLong("last", now).apply(); // written first: a crash or a failure still waits a day
        new Thread(() -> {
            try {
                Info i = parse(read(BASE + "latest.json"));
                if (i.code > a.getPackageManager().getPackageInfo(a.getPackageName(), 0).versionCode)
                    a.runOnUiThread(() -> offer(a, i));
            } catch (Exception e) {
                android.util.Log.w("yeg", "update check: " + e.getMessage());
            }
        }, "yeg-update-check").start();
    }

    static Info parse(String body) throws Exception {
        JSONObject j = new JSONObject(body);
        Info i = new Info();
        i.code = j.getInt("versionCode"); i.name = j.getString("versionName");
        i.apk = j.getString("apk"); i.sha = j.getString("sha256");
        if (i.apk.contains("/") || i.apk.contains("..")) throw new Exception("bad apk name"); // stays beside latest.json
        return i;
    }

    private static void offer(Activity a, Info i) {
        if (a.isFinishing() || a.isDestroyed()) return;
        new AlertDialog.Builder(a).setTitle("Update available")
            .setMessage("Canada Bus " + i.name + " is ready. Android will ask you to confirm the install.")
            .setPositiveButton("Update", (d, w) -> install(a, i))
            .setNegativeButton("Later", null).show();
    }

    private static HttpURLConnection open(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(10000); c.setReadTimeout(30000);
        if (c.getResponseCode() != 200) throw new Exception("update server " + c.getResponseCode());
        return c;
    }

    private static String read(String url) throws Exception {
        HttpURLConnection c = open(url);
        try (InputStream in = c.getInputStream()) {
            java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            for (int n; (n = in.read(buf)) >= 0; ) b.write(buf, 0, n);
            return b.toString("UTF-8");
        } finally { c.disconnect(); }
    }

    /** Streams the APK into an installer session, checking its sha256 on the way; a mismatch abandons the session. */
    private static void install(Activity a, Info i) {
        Toast.makeText(a, "Downloading the update...", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            PackageInstaller pi = a.getPackageManager().getPackageInstaller();
            PackageInstaller.Session s = null;
            try {
                s = pi.openSession(pi.createSession(new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)));
                MessageDigest md = MessageDigest.getInstance("SHA-256");
                HttpURLConnection c = open(BASE + i.apk);
                try (InputStream in = c.getInputStream(); OutputStream out = s.openWrite("update", 0, -1)) {
                    byte[] buf = new byte[64 * 1024];
                    for (int n; (n = in.read(buf)) >= 0; ) { md.update(buf, 0, n); out.write(buf, 0, n); }
                    s.fsync(out);
                } finally { c.disconnect(); }
                StringBuilder got = new StringBuilder();
                for (byte b : md.digest()) got.append(String.format("%02x", b));
                if (!got.toString().equalsIgnoreCase(i.sha)) throw new Exception("sha256 mismatch");
                Intent done = new Intent(a, Result.class).setPackage(a.getPackageName());
                s.commit(PendingIntent.getBroadcast(a, 0, done, PendingIntent.FLAG_MUTABLE | PendingIntent.FLAG_UPDATE_CURRENT).getIntentSender());
                s = null;
            } catch (Exception e) {
                android.util.Log.w("yeg", "update install: " + e.getMessage());
                if (s != null) s.abandon();
                a.runOnUiThread(() -> Toast.makeText(a, "Update failed: " + e.getMessage(), Toast.LENGTH_LONG).show());
            }
        }, "yeg-update-install").start();
    }

    /** The installer's answer: show Android's confirm screen, or say why it stopped. */
    public static final class Result extends BroadcastReceiver {
        @Override
        public void onReceive(Context c, Intent in) {
            int st = in.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (st == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent ask = in.getParcelableExtra(Intent.EXTRA_INTENT);
                if (ask != null) c.startActivity(ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } else if (st != PackageInstaller.STATUS_SUCCESS) {
                Toast.makeText(c, "Update not installed: " + in.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE), Toast.LENGTH_LONG).show();
            }
        }
    }
}
