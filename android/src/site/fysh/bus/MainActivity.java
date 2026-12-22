package site.fysh.bus;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.webkit.GeolocationPermissions;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONObject;

/** The app is canadabus.org in a WebView; the page hands its saved stops to the widget through YegApp.sync
 *  and sets the leave-now alarm through YegApp.setLeave. */
public class MainActivity extends Activity {
    static final String SITE = "https://canadabus.org/";
    // Our old address, kept for good (a forward, never sold): a page restored from before the move still counts as ours.
    static final String OLD = "https://yegbus.com/";
    private static final int NOTIFY = 2;
    private WebView web;
    private String geoOrigin;
    private GeolocationPermissions.Callback geoCallback;
    private JSONObject wanted; // the leave-now alarm waiting for a permission
    private boolean inSettings; // sent to Android's alarm switch for it
    private volatile boolean ours = true; // the page on screen is ours: only it may write the widget's stops

    static boolean ours(String url) {
        return url != null && (url.startsWith(SITE) || url.startsWith(OLD));
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setStatusBarColor(0xFF17694A);
        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setGeolocationEnabled(true);
        s.setAllowFileAccess(false); // the page never needs the phone's files or other apps' content
        s.setAllowContentAccess(false);
        web.addJavascriptInterface(new Bridge(), "YegApp");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageStarted(WebView v, String url, android.graphics.Bitmap icon) {
                ours = ours(url); // a load shouldOverrideUrlLoading never sees (a POST) can't use the bridge
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (ours(u.getScheme() + "://" + u.getHost() + "/")) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u)); // sms:, OpenStreetMap credits, anything off-site
                } catch (Exception e) {
                    android.util.Log.w("yeg", "no app for " + u + ": " + e.getMessage());
                }
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback cb) {
                if (checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED) {
                    cb.invoke(origin, ours(origin.endsWith("/") ? origin : origin + "/"), false); // only our own page gets the location
                    return;
                }
                geoOrigin = origin;
                geoCallback = cb;
                requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.ACCESS_FINE_LOCATION}, 1);
            }
        });
        setContentView(web);
        if (state == null || web.restoreState(state) == null) web.loadUrl(SITE);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        if (code == NOTIFY) {
            setLeave(true);
            return;
        }
        if (geoCallback == null) return;
        boolean ok = results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED;
        geoCallback.invoke(geoOrigin, ok, false);
        geoCallback = null;
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        // Opening the app is the one time Data saver lets us fetch for the widget with no allow-list: it blocks only
        // background use (developer.android.com/training/basics/network-ops/data-saver), and the app is in front now.
        BusWidget.refresh(this);
        Updater.checkOnOpen(this);
        if (inSettings) {
            inSettings = false;
            if (LeaveAlarm.canExact(this)) setLeave(true);
            else refuseLeave(NO_EXACT);
        } else if (LeaveAlarm.current(this) != null && !LeaveAlarm.canNotify(this)) refuseLeave(NO_NOTES);
        else if (LeaveAlarm.current(this) != null && !LeaveAlarm.canExact(this)) refuseLeave(NO_EXACT);
        else LeaveAlarm.resume(this);
    }

    @Override
    protected void onPause() {
        super.onPause();
        BusWidget.refresh(this); // leaving the app: the widget shows what you just looked at
    }

    private static final String NO_NOTES = "The alarm can't work without notifications, so none is set. "
        + "To use it, turn on notifications for Canada Bus in Android's settings.";
    private static final String NO_EXACT = "The alarm can't work unless Android lets Canada Bus set alarms, so none is set. "
        + "To use it, turn on \"Alarms & reminders\" for Canada Bus in Android's settings.";

    /** Sets the wanted alarm, asking first for whatever Android still withholds. asked: the notification question was just answered. */
    private void setLeave(boolean asked) {
        if (wanted == null) return;
        if (!LeaveAlarm.canNotify(this)) {
            if (!asked && Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFY);
            else refuseLeave(NO_NOTES);
            return;
        }
        if (!LeaveAlarm.canExact(this)) {
            new AlertDialog.Builder(this).setTitle("One more switch")
                .setMessage("To tell you on time with the screen locked, Android needs you to allow alarms for Canada Bus.")
                .setPositiveButton("Open settings", (d, w) -> {
                    inSettings = true;
                    startActivity(new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:" + getPackageName())));
                })
                .setNegativeButton("Not now", (d, w) -> refuseLeave(NO_EXACT))
                .setOnCancelListener(d -> refuseLeave(NO_EXACT)).show();
            return;
        }
        String at = LeaveAlarm.clock(this, wanted.optLong("bus") - wanted.optLong("walk") * 60);
        String old = LeaveAlarm.set(this, wanted);
        wanted = null;
        Toast.makeText(this, "Alarm set: leave at " + at + "." + (old.isEmpty() ? "" : " It replaces the one for the " + old + "."), Toast.LENGTH_LONG).show();
        showLeave();
    }

    /** No alarm is left half working: any old one goes too, as it needs the same permission. */
    private void refuseLeave(String why) {
        wanted = null;
        LeaveAlarm.cancel(this);
        new AlertDialog.Builder(this).setTitle("No alarm set").setMessage(why).setPositiveButton("OK", null).show();
        showLeave();
    }

    private void showLeave() {
        web.evaluateJavascript("window.showLeave?.()", null);
    }

    class Bridge {
        @JavascriptInterface
        public void setLeave(String bus) {
            if (!ours) return;
            runOnUiThread(() -> {
                if (!ours(web.getUrl())) return; // the page may have changed since it asked
                try {
                    wanted = LeaveAlarm.parse(MainActivity.this, bus);
                } catch (Exception e) {
                    android.util.Log.w("yeg", "leave alarm: " + e.getMessage());
                    Toast.makeText(MainActivity.this, "No alarm set: that bus can't have one.", Toast.LENGTH_LONG).show();
                    return;
                }
                MainActivity.this.setLeave(false);
            });
        }

        @JavascriptInterface
        public void cancelLeave() {
            if (ours) LeaveAlarm.cancel(MainActivity.this);
        }

        @JavascriptInterface
        public String leave() { // the alarm that is set, "" for none
            JSONObject a = ours ? LeaveAlarm.current(MainActivity.this) : null;
            return a == null ? "" : a.toString();
        }

        @JavascriptInterface
        public void sync(String stops, String group) {
            if (!ours) return;
            getSharedPreferences(BusWidget.PREFS, MODE_PRIVATE).edit()
                .putString("stops", stops).putString("group", group).apply();
        }

        @JavascriptInterface
        public void look(String look) { // "material-dark", "glass-light"...: the widget dresses like the app
            if (!ours) return;
            getSharedPreferences(BusWidget.PREFS, MODE_PRIVATE).edit().putString("look", look).apply();
        }

        @JavascriptInterface
        public void widget(String style) { // "card" (like the app) or "ring" (clear)
            if (!ours) return;
            getSharedPreferences(BusWidget.PREFS, MODE_PRIVATE).edit().putString("widget", style).apply();
        }

        @JavascriptInterface
        public String stops() {
            if (!ours) return "[]";
            return getSharedPreferences(BusWidget.PREFS, MODE_PRIVATE).getString("stops", "[]");
        }
    }
}
