import base64, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import auth  # noqa: E402

# RFC 6238 test secret: ASCII "12345678901234567890"
SECRET = base64.b32encode(b"12345678901234567890").decode()


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class Tests(unittest.TestCase):
    def test_rfc6238_vectors(self):
        self.assertEqual(auth.totp_now(SECRET, t=59, digits=8), "94287082")
        self.assertEqual(auth.totp_now(SECRET, t=1111111109, digits=8), "07081804")
        self.assertEqual(auth.totp_now(SECRET, t=1234567890, digits=8), "89005924")

    def test_six_digit_code_and_spaces_in_secret(self):
        code = auth.totp_now(SECRET, t=59)
        self.assertEqual(len(code), 6)
        spaced = " ".join(SECRET[i:i + 4] for i in range(0, len(SECRET), 4)).lower()
        self.assertEqual(auth.totp_now(spaced, t=59), code)

    def test_window_accepts_one_step_either_side(self):
        t = 1000.0
        self.assertTrue(auth.totp_ok(SECRET, auth.totp_now(SECRET, t=t), t=t))
        self.assertTrue(auth.totp_ok(SECRET, auth.totp_now(SECRET, t=t - 30), t=t))
        self.assertTrue(auth.totp_ok(SECRET, auth.totp_now(SECRET, t=t + 30), t=t))
        self.assertFalse(auth.totp_ok(SECRET, auth.totp_now(SECRET, t=t - 60), t=t))
        self.assertFalse(auth.totp_ok(SECRET, auth.totp_now(SECRET, t=t + 60), t=t))

    def test_bad_codes_refused(self):
        t = 1000.0
        self.assertFalse(auth.totp_ok(SECRET, "", t=t))
        self.assertFalse(auth.totp_ok(SECRET, "12345", t=t))
        self.assertFalse(auth.totp_ok(SECRET, "abcdef", t=t))
        self.assertFalse(auth.totp_ok(SECRET, None, t=t))

    def test_new_secret_and_uri(self):
        s = auth.new_secret()
        self.assertEqual(len(base64.b32decode(s)), 20)
        self.assertNotEqual(s, auth.new_secret())
        uri = auth.otpauth_uri(s)
        self.assertTrue(uri.startswith("otpauth://totp/Help%20Agent?secret=" + s))
        self.assertIn("issuer=Help%20Agent", uri)

    def test_sessions_create_check_drop(self):
        clock = Clock()
        sessions = auth.Sessions(ttl=100, clock=clock)
        token = sessions.create()
        self.assertTrue(sessions.check(token))
        self.assertFalse(sessions.check("not-a-token"))
        self.assertFalse(sessions.check(""))
        sessions.drop(token)
        self.assertFalse(sessions.check(token))

    def test_sessions_expire_and_slide(self):
        clock = Clock()
        sessions = auth.Sessions(ttl=100, clock=clock)
        token = sessions.create()
        clock.now += 90
        self.assertTrue(sessions.check(token))  # slides the expiry to +100
        clock.now += 90
        self.assertTrue(sessions.check(token))
        clock.now += 101
        self.assertFalse(sessions.check(token))

    def test_sessions_store_only_hashes(self):
        sessions = auth.Sessions()
        token = sessions.create()
        self.assertNotIn(token, sessions.items)
        self.assertIn(auth._hash(token), sessions.items)

    def test_lockout_after_five_failures(self):
        clock = Clock()
        lock = auth.Lockout(clock=clock)
        for _ in range(4):
            lock.failed("10.0.0.5")
        self.assertFalse(lock.blocked("10.0.0.5"))
        lock.failed("10.0.0.5")
        self.assertTrue(lock.blocked("10.0.0.5"))
        self.assertFalse(lock.blocked("10.0.0.6"))
        clock.now += 14 * 60
        self.assertTrue(lock.blocked("10.0.0.5"))
        clock.now += 2 * 60
        self.assertFalse(lock.blocked("10.0.0.5"))

    def test_slow_failures_do_not_lock(self):
        clock = Clock()
        lock = auth.Lockout(clock=clock)
        for _ in range(4):
            lock.failed("10.0.0.5")
            clock.now += 4 * 60  # one failure every 4 minutes: never 5 inside 15 minutes
        lock.failed("10.0.0.5")
        self.assertFalse(lock.blocked("10.0.0.5"))

    def test_success_clears_failures(self):
        clock = Clock()
        lock = auth.Lockout(clock=clock)
        for _ in range(4):
            lock.failed("10.0.0.5")
        lock.succeeded("10.0.0.5")
        lock.failed("10.0.0.5")
        self.assertFalse(lock.blocked("10.0.0.5"))


if __name__ == "__main__":
    unittest.main()
