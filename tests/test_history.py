import os, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import history  # noqa: E402

DAY = 86400


class HistoryTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.h = history.History(self.path)

    def tearDown(self):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + suffix)
            except OSError:
                pass

    def test_five_minute_rule(self):
        r = {"disk_free_gb": 100, "problems": []}
        self.h.record("d1", r, now=1000)
        self.h.record("d1", r, now=1100)  # too soon, skipped
        self.h.record("d1", r, now=1300)  # 300 s later, stored
        self.assertEqual([s["t"] for s in self.h.series("d1", now=2000)], [1000, 1300])
        self.h.mark_offline("d1", now=1400)  # 100 s after last sample, skipped
        self.h.mark_offline("d1", now=1700)  # stored with online=0
        last = self.h.series("d1", now=2000)[-1]
        self.assertEqual((last["t"], last["online"], last["disk_free_gb"]), (1700, 0, None))

    def test_samples_are_per_device(self):
        self.h.record("a", {"disk_free_gb": 1, "problems": []}, now=1000)
        self.h.record("b", {"disk_free_gb": 2, "problems": []}, now=1000)
        self.assertEqual(len(self.h.series("a", now=1000)), 1)
        self.assertEqual(self.h.series("b", now=1000)[0]["disk_free_gb"], 2)

    def test_event_open_and_clear(self):
        self.h.record("d1", {"problems": ["Disk almost full."]}, now=1000)
        self.h.record("d1", {"problems": ["Disk almost full.", "No antivirus."]}, now=2000)
        self.h.record("d1", {"problems": ["No antivirus."]}, now=3000)
        ev = self.h.events("d1")
        self.assertEqual(
            [(e["text"], e["at"], e["cleared_at"]) for e in ev],
            [
                ("No antivirus.", 2000, None),
                ("Disk almost full.", 1000, 3000),
            ],
        )

    def test_repeated_problem_not_duplicated(self):
        for now in (1000, 2000, 3000):
            self.h.record("d1", {"problems": ["Same."]}, now=now)
        ev = self.h.events("d1")
        self.assertEqual(len(ev), 1)
        self.assertIsNone(ev[0]["cleared_at"])

    def test_events_newest_first_and_limit(self):
        for i, text in enumerate(["one", "two", "three"]):
            self.h.record("d1", {"problems": [text]}, now=1000 + i * 10)
        self.assertEqual([e["text"] for e in self.h.events("d1", limit=2)], ["three", "two"])

    def test_series_order_and_window(self):
        now = 100 * DAY
        self.h.record("d1", {"disk_free_gb": 9, "problems": []}, now=now - 40 * DAY)
        self.h.record("d1", {"disk_free_gb": 2, "problems": []}, now=now - 2 * DAY)
        self.h.record("d1", {"disk_free_gb": 3, "problems": []}, now=now - DAY)
        got = self.h.series("d1", days=30, now=now)
        self.assertEqual([s["disk_free_gb"] for s in got], [2, 3])
        self.assertEqual(set(got[0]), {"t", "disk_free_gb", "battery", "mem_used_pct", "cpu_load", "online"})

    def test_prune(self):
        now = 200 * DAY
        self.h.record("d1", {"disk_free_gb": 1, "problems": ["old, cleared"]}, now=now - 100 * DAY)
        self.h.record("d1", {"disk_free_gb": 1, "problems": []}, now=now - 99 * DAY)  # clears the event
        self.h.record("d1", {"disk_free_gb": 5, "problems": []}, now=now - 10 * DAY)
        self.h.record("d1", {"disk_free_gb": 1, "problems": ["old, still open"]}, now=now - 100 * DAY + 1000)
        self.h.prune(now=now, days=90)
        self.assertEqual([s["disk_free_gb"] for s in self.h.series("d1", days=365, now=now)], [5])
        texts = [e["text"] for e in self.h.events("d1")]
        self.assertEqual(texts, ["old, still open"])

    def test_forget(self):
        self.h.record("d1", {"disk_free_gb": 1, "problems": ["x"]}, now=1000)
        self.h.record("d2", {"disk_free_gb": 2, "problems": ["y"]}, now=1000)
        self.h.forget("d1")
        self.assertEqual(self.h.series("d1", now=1000), [])
        self.assertEqual(self.h.events("d1"), [])
        self.assertEqual(self.h.series("d2", now=1000)[0]["disk_free_gb"], 2)
        self.assertEqual(self.h.events("d2")[0]["text"], "y")

    def test_wal_mode(self):
        import sqlite3
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
