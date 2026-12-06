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
        SimpleDateFormat clock = new SimpleDateFormat("h:mm a");
        long now = 1796590800L, h = 3600;
        // Live failed, the saved copy ended 10 h ago: "no buses" would be false.
        check("stale copy", BusWidget.emptyNote(false, false, true, now - 10 * h, now, clock),
            "Live is down; saved times ended 10 h ago. Open the app.");
        // Saved copy still covers 10 h more: really nothing in the next 3 h, saying so is true.
        check("fresh copy, nothing coming", BusWidget.emptyNote(false, false, true, now + 10 * h, now, clock), "No buses in the next 3 hours.");
        // Live answered with nothing: unchanged.
        check("live, nothing", BusWidget.emptyNote(false, true, false, 0, now, clock), "No buses on your routes in the next 3 hours.");
        System.exit(bad == 0 ? 0 : 1);
    }
}
