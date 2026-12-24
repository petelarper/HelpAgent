import io, json, os, socket, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))


def masked(op, data):
    """A frame the way a browser sends it."""
    n, mask = len(data), os.urandom(4)
    size = bytes([128 | n]) if n < 126 else bytes([128 | 126]) + n.to_bytes(2, "big")
    return bytes([128 | op]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


@unittest.skipIf(sys.platform == "win32", "the server runs on Linux only")
class Vnc(unittest.TestCase):
    def test_frames(self):
        import hub
        for data in (b"", b"RFB 003.008\n", os.urandom(1000)):
            self.assertEqual(hub.ws_read(io.BytesIO(masked(2, data))), (2, data))
        self.assertEqual(hub.ws_read(io.BytesIO(b"")), (8, b""))
        with self.assertRaises(ValueError):
            hub.ws_read(io.BytesIO(b"\x82\x01x"))  # not masked
        self.assertEqual(hub.ws_frame(2, b"x" * 70000)[:10], b"\x82\x7f" + (70000).to_bytes(8, "big"))

    def start(self, allowed):
        import hub
        here, browser = socket.socketpair()
        browser.settimeout(10)
        echo = "import os\nwhile d := os.read(0, 100): os.write(1, d)"
        pipe = subprocess.Popen([sys.executable, "-c", echo], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        thread = threading.Thread(target=hub.relay, args=(here, here.makefile("rb"), pipe, allowed))
        thread.start()
        self.addCleanup(here.close)
        self.addCleanup(browser.close)
        return browser.makefile("rb"), browser, thread, pipe

    def test_relay_both_ways(self):
        got, browser, thread, pipe = self.start(lambda: True)
        browser.sendall(masked(2, b"hello"))
        self.assertEqual(got.read(7), b"\x82\x05hello")
        browser.sendall(masked(8, b""))
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertIsNotNone(pipe.returncode)
        got.close()

    def test_stops_when_no_longer_allowed(self):
        got, browser, thread, pipe = self.start(lambda: False)
        self.assertEqual(got.read(), b"\x88\x00")
        thread.join(10)
        self.assertFalse(thread.is_alive())
        got.close()

    def test_password_only_after_the_passphrase(self):
        """Listing computers never includes it; only a shell that got past the passphrase does."""
        import hub
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hub, "STATE", Path(d)):
            hub.save_devices({"a1": {"name": "A Mac", "token": "x", "port": 22001, "gear": [], "screen": True}})
            hub.write(hub.STATE / "a1.secret", json.dumps({"mac_password": "hunter2"}), 0o600)
            self.assertNotIn("hunter2", json.dumps(hub.computers()))
            t = hub.Terminal.__new__(hub.Terminal)
            t.device, t.closed, t.screen_cmd, t.socket = "a1", False, hub.MAC_SCREEN, Path(d) / "cm"
            with self.assertRaises(ValueError):  # no control socket: the passphrase was not entered
                t.mac_password()
            t.socket.touch()
            self.assertEqual(t.mac_password(), "hunter2")


if __name__ == "__main__":
    unittest.main()
