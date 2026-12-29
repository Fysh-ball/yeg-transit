"""/donate forwards everyone to Ko-fi and adds one to the day's total for each browser click, keeping only the total."""
import http.client, os, sqlite3, tempfile, threading, unittest
from unittest import mock

from test_next_stop import app

PHONE = {"User-Agent": "Mozilla/5.0 (Android 14) Mobile Safari", "Sec-Fetch-Site": "same-origin"}


class Donate(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.data = d.name
        p = mock.patch.object(app, "DATA", d.name)
        p.start(); self.addCleanup(p.stop)
        srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        self.port = srv.server_port

    def click(self, headers, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        c.request(method, "/donate", headers=headers)
        r = c.getresponse()
        r.read()
        self.assertEqual((r.status, r.headers["Location"]), (302, "https://ko-fi.com/littlelanternlabs"))
        self.assertIsNone(r.headers["Set-Cookie"])

    def rows(self):
        db = sqlite3.connect(os.path.join(self.data, "clicks.db"))
        self.addCleanup(db.close)
        return db.execute("SELECT * FROM donate_days").fetchall()

    def test_each_browser_click_adds_one_and_only_the_total_is_kept(self):
        self.click(PHONE)
        self.assertEqual([n for _, n in self.rows()], [1])
        self.click(PHONE)
        rows = self.rows()
        self.assertEqual([n for _, n in rows], [2])
        self.assertRegex(rows[0][0], r"^\d{4}-\d\d-\d\d$")

    def test_programs_are_forwarded_but_not_counted(self):
        self.click(PHONE)
        self.click({"User-Agent": "curl/8.0"})
        self.click({**PHONE, "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1)"})
        self.click(PHONE, "HEAD")
        self.assertEqual([n for _, n in self.rows()], [1])

    def test_clicks_at_the_same_moment_are_all_counted(self):
        ts = [threading.Thread(target=self.click, args=(PHONE,)) for _ in range(12)]
        for t in ts: t.start()
        for t in ts: t.join()
        self.assertEqual([n for _, n in self.rows()], [12])

    def test_a_count_that_cannot_be_saved_still_forwards(self):
        with mock.patch.object(app, "DATA", os.path.join(self.data, "missing")), mock.patch("sys.stderr"):
            self.click(PHONE)


if __name__ == "__main__":
    unittest.main()
