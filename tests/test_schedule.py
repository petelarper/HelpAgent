import sys, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import schedule  # noqa: E402


def at(stamp):
    """Local time struct for a 'YYYY-MM-DD HH:MM' string."""
    return time.strptime(stamp, "%Y-%m-%d %H:%M")


def entry(**kw):
    e = {"id": "a1", "device": "mac-1", "do": "restart", "weekday": -1, "hour": 9, "minute": 30, "min_uptime_days": 0}
    e.update(kw)
    return e


class Due(unittest.TestCase):
    def test_fires_at_matching_minute(self):
        now = at("2026-12-21 09:30")
        self.assertEqual(len(schedule.due([entry(weekday=now.tm_wday)], now, {}, {})), 1)

    def test_wrong_minute_or_hour_skipped(self):
        now = at("2026-12-21 09:31")
        self.assertEqual(schedule.due([entry()], now, {}, {}), [])
        self.assertEqual(schedule.due([entry()], at("2026-12-21 10:30"), {}, {}), [])

    def test_weekday_must_match(self):
        now = at("2026-12-21 09:30")  # a Monday
        self.assertEqual(schedule.due([entry(weekday=(now.tm_wday + 1) % 7)], now, {}, {}), [])
        self.assertEqual(len(schedule.due([entry(weekday=-1)], now, {}, {})), 1)

    def test_not_twice_in_same_minute(self):
        now = time.strptime("2026-12-21 09:30:45", "%Y-%m-%d %H:%M:%S")
        now_epoch = int(time.mktime(now))
        self.assertEqual(schedule.due([entry()], now, {"a1": now_epoch - 30}, {}), [])
        self.assertEqual(len(schedule.due([entry()], now, {"a1": now_epoch - 300}, {})), 1)

    def test_uptime_rule(self):
        now = at("2026-12-21 09:30")
        e = entry(min_uptime_days=3)
        self.assertEqual(schedule.due([e], now, {}, {"mac-1": 2.5}), [])
        self.assertEqual(schedule.due([e], now, {}, {}), [])
        self.assertEqual(len(schedule.due([e], now, {}, {"mac-1": 3})), 1)
        self.assertEqual(len(schedule.due([entry()], now, {}, {})), 1)


class Validate(unittest.TestCase):
    def body(self, **kw):
        b = {"action": "restart", "device": "mac-1", "weekday": "-1", "hour": "9", "minute": "5"}
        b.update(kw)
        return b

    def test_clean_entry(self):
        e = schedule.validate(self.body(min_uptime_days="2"))
        self.assertEqual(len(e["id"]), 12)
        self.assertEqual(e["device"], "mac-1")
        self.assertEqual(e["do"], "restart")
        self.assertEqual((e["weekday"], e["hour"], e["minute"], e["min_uptime_days"]), (-1, 9, 5, 2))
        self.assertEqual(e["text"], "")

    def test_message_keeps_text(self):
        e = schedule.validate(self.body(action="message", text="  Please save your work.  "))
        self.assertEqual(e["text"], "Please save your work.")

    def test_message_text_limits(self):
        with self.assertRaises(ValueError):
            schedule.validate(self.body(action="message", text=""))
        with self.assertRaises(ValueError):
            schedule.validate(self.body(action="message", text="x" * 501))
        self.assertEqual(len(schedule.validate(self.body(action="message", text="x" * 500))["text"]), 500)

    def test_unknown_action_refused(self):
        with self.assertRaises(ValueError):
            schedule.validate(self.body(action="rm -rf /"))

    def test_ranges(self):
        with self.assertRaises(ValueError):
            schedule.validate(self.body(hour="24"))
        with self.assertRaises(ValueError):
            schedule.validate(self.body(minute="60"))
        with self.assertRaises(ValueError):
            schedule.validate(self.body(weekday="7"))
        with self.assertRaises(ValueError):
            schedule.validate(self.body(hour="nine"))

    def test_device_required(self):
        with self.assertRaises(ValueError):
            schedule.validate(self.body(device="  "))

    def test_limit_of_twenty(self):
        existing = [{}] * 19
        schedule.validate(self.body(), existing)
        with self.assertRaises(ValueError):
            schedule.validate(self.body(), [{}] * 20)


if __name__ == "__main__":
    unittest.main()
