package site.fysh.bus;

import java.text.SimpleDateFormat;
import java.util.Arrays;
import java.util.Locale;
import java.util.TimeZone;

/** Not part of the APK. Run: android/test/run.sh. A departure time is never cut off, and past an hour it says AM or PM. */
public class WidgetFitTest {
    static int bad = 0;
    static void check(String what, Object got, String want) {
        boolean ok = String.valueOf(got).equals(want);
        System.out.println((ok ? "ok   " : "FAIL ") + what + ": " + got);
        if (!ok) { bad++; System.out.println("     wanted: " + want); }
    }

    static final long NOW = 1798503000L; // 2026-12-28 18:10 at UTC-6
    static SimpleDateFormat clock(String pattern) {
        SimpleDateFormat f = new SimpleDateFormat(pattern, Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("GMT-6"));
        return f;
    }
    static final WidgetRows.Clock H12 = new WidgetRows.Clock(clock("h:mm"), clock("h:mm a"), NOW),
        H24 = new WidgetRows.Clock(clock("H:mm"), clock("H:mm"), NOW);

    /** A trip to leave for this many minutes after 18:10, its time printed with plain spaces. */
    static WidgetRows.Trip trip(int min) {
        return new WidgetRows.Trip(NOW + min * 60, NOW + min * 60, "914", "A", "t" + min, 0);
    }
    static String time(int min, WidgetRows.Clock clock) {
        return WidgetRows.time(trip(min), clock).replace('\u00a0', ' ');
    }

    /** Room for badge and text side by side, a badge and a text this wide: what they take after shrinking, and the text's share. */
    static void fits(String what, double room, double badge, double least, double text, String share) {
        double[] s = WidgetRows.shares(room, badge, least, text);
        double takes = badge * s[0] + text * s[1];
        check(what + ", takes no more than " + room, takes <= room + .01 ? "fits" : "cut, takes " + Math.round(takes * 10) / 10.0, "fits");
        check(what + ", text share", String.format(Locale.US, "%.2f", s[1]), share);
    }

    public static void main(String[] a) throws Exception {
        java.util.function.BiFunction<Integer, Integer, String> size = (w, h) -> w + "x" + h;
        java.util.function.BinaryOperator<String> pair = (land, port) -> land + " / " + port;
        check("4x2 landscape / portrait", BusWidget.orientations(421, 266, 754, 162, size, pair), "754x162 / 421x266");
        check("no sizes", BusWidget.orientations(0, 0, 0, 0, size, pair), "250x110");
        check("one size", BusWidget.orientations(421, 266, 421, 266, size, pair), "421x266");
        check("portrait only", BusWidget.orientations(421, 266, 0, 0, size, pair), "421x266");
        var provider = javax.xml.parsers.DocumentBuilderFactory.newInstance().newDocumentBuilder()
            .parse(new java.io.File("res/xml/widget_info.xml")).getDocumentElement();
        check("5 columns including landscape profiles", provider.hasAttribute("android:maxResizeWidth"), "false");
        check("all launcher rows", provider.hasAttribute("android:maxResizeHeight"), "false");
        check("resize in both directions", provider.getAttribute("android:resizeMode"), "horizontal|vertical");
        check("2 columns", provider.getAttribute("android:minResizeWidth"), "110dp");
        check("1 row", provider.getAttribute("android:minResizeHeight"), "50dp");
        check("initial columns", provider.getAttribute("android:targetCellWidth"), "4");
        check("initial rows", provider.getAttribute("android:targetCellHeight"), "2");
        // Whether the destination fits beside the time, then its fallback space and the header budget. Widths in dp.
        check("2x1 narrow header", WidgetRows.detail(false, 105, 90, 105, 85, 70), "DESTINATION");
        check("2x1 large text", WidgetRows.detail(false, 70, 180, 70, 170, 140), "TIME");
        check("3x1 destination moves above the badge", WidgetRows.detail(false, 180, 90, 180, 85, 70), "DESTINATION");
        check("4x2 street fits without weather", WidgetRows.detail(true, 140, 90, 150, 85, 70), "STREET");
        check("5x1 weather exactly fits", WidgetRows.detail(true, 230, 90, 155, 85, 70), "WEATHER");
        check("5x2 large text", WidgetRows.detail(true, 195, 180, 270, 170, 140), "STREET");
        check("5x4 and full grid", WidgetRows.detail(true, 230, 90, 340, 85, 70), "WEATHER");

        // 6:10 PM, no connection: tomorrow's first bus is 12 h 5 min away.
        check("12 hour, tomorrow's 6:15 bus seen at 6:10 PM", time(725, H12), "6:15 AM");
        check("12 hour, a bus in 5 minutes", time(5, H12), "6:15");
        check("12 hour, in exactly an hour", time(60, H12), "7:10");
        check("12 hour, in 61 minutes", time(61, H12), "7:11 PM");
        check("12 hour, 18 h 35 min on", time(1115, H12), "12:45 PM");
        check("24 hour, tomorrow's first bus", time(725, H24), "6:15");
        check("24 hour, in 61 minutes", time(61, H24), "19:11");
        check("12 hour, then line", WidgetRows.thenText(Arrays.asList(trip(35), trip(65)), 2, H12).replace('\u00a0', ' '), "then 6:45, 7:15 PM");
        // The phone's clock runs 10 minutes ahead of the server's: 55 minutes to go is within the hour, whatever time is printed.
        check("the wait is by the phone's clock", WidgetRows.time(new WidgetRows.Trip(NOW + 3300, NOW + 3900, "914", "A", "x", 0), H12), "7:15");

        // 110x50 has 86 dp for badge and text. Bold Roboto: a digit is .575 em, a colon .29, X .65, " PM" 1.77 (drawn at .6).
        // Pills: 500X 45 dp, 914 36.4, ROCKTON (Hamilton) 74. At 18 sp 18:28 is 46.6 dp and 12:45 PM 65.7.
        fits("110x50, 914 18:28", 86, 36.4, 27, 46.6, "1.00");
        fits("110x50, 500X 18:28", 86, 45, 27, 46.6, "0.88");
        fits("110x50, 500X 12:45 PM", 86, 45, 27, 65.7, "0.80");
        fits("110x50, ROCKTON 18:28", 86, 74, 27, 46.6, "0.80");
        fits("110x50, ROCKTON 12:45 PM", 86, 74, 27, 65.7, "0.80");
        // A tall widget 110 wide has 74 dp, its badge is 44 and at 28 sp 12:45 PM is 102: both at their least, the text takes the rest.
        fits("110x216, 914 12:45 PM", 74, 44, 26, 102, "0.47");

        // "Catch next · 184 Street · then 6:45 PM" on lines of 12 letters, one letter 1 wide; a time never splits from its PM.
        check("two lines", WidgetRows.lines("184 Street then 6:45\u00a0PM", 12, String::length), "2.0");
        check("one line", WidgetRows.lines("then 6:45\u00a0PM", 12, String::length), "1.0");
        check("wider than a line never fits", WidgetRows.lines("Streetcar 6:45\u00a0PM", 8, String::length), "Infinity");

        // Heights. Card: 28 padding, 16 bar, 2, the 56 badge, 22 wave. With text at 1.3 the bar is 21 and the time, 45 sp in two lines, 69.
        check("card 330 high, dp under the next bus", WidgetRows.under(330, false, 1), "206");
        check("card 216 high, text 1.3, dp under the next bus", WidgetRows.under(216, false, 1.3), "74");
        // Ring: 24 padding, 8 over the rows, the three lines 35 + 2 + 20 + 6 + 18.
        check("ring 330 high, dp under the next bus", WidgetRows.under(330, true, 1), "217");
        check("ring 216 high, text 1.3, dp under the next bus", WidgetRows.under(216, true, 1.3), "81");
        // Card 220x330 with a note, 1 to 4 rows: 184 dp hold four rows of 46, not four of 48.
        check("no dp left, 4 rows want 2 more each", WidgetRows.wraps(0, 8), "false");
        check("22 dp left, 4 rows want 2 more each", WidgetRows.wraps(22, 8), "true");
        // Destination 16 sp (21 dp), then 12 sp lines of 14 with 2 around them.
        check("card 80 high, 62 dp: lines under the destination", WidgetRows.linesUnder(62, 2, 1), "2");
        check("card 80 high, text 1.3: lines under the destination", WidgetRows.linesUnder(62, 2, 1.3), "1");
        check("card 50 high, 40 dp: lines under the destination", WidgetRows.linesUnder(40, 1, 1), "1");
        // Text 1.3, 50 high: 21.2 + 15.9 dp of text grow to 48.3 and get 40. Sized to all 40, the phone's rounding cut the time's lower edge.
        check("card 50 high, text 1.3: dp the two lines take", Math.round(48.3 * WidgetRows.lowShare(40, 1.3)) + "", "38");
        check("card 50 high, text 1: the two lines stay full size", WidgetRows.lowShare(40, 1), "1.0");
        check("two lines that would fill it to the edge: one", WidgetRows.linesUnder(62, 2, 1.2), "1");
        // 445x330, two stops, long names: the destination took both lines and "184 Street & 84 Avenue - then 19:59" was gone.
        check("room to spare, stop under it: lines for the destination", WidgetRows.headLines(true, true), "1");
        check("room to spare, no stop under it: lines for the destination", WidgetRows.headLines(false, true), "2");
        check("no room to spare: lines for the destination", WidgetRows.headLines(false, false), "1");
        System.exit(bad == 0 ? 0 : 1);
    }
}
