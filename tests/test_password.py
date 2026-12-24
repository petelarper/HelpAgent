import sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))


@unittest.skipIf(sys.platform == "win32", "the server runs on Linux only")
class Password(unittest.TestCase):
    def run_with(self, *typed):
        import hub
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hub, "ETC", Path(d)), \
                mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch("getpass.getpass", side_effect=typed), mock.patch("builtins.print"), \
                mock.patch.object(hub, "write", lambda p, text, mode: p.write_text(text)):
            try:
                hub.password()
            except SystemExit:
                pass
            f = Path(d) / "admin"
            return f.read_text() if f.exists() else None, hub.digest

    def test_typed(self):
        saved, digest = self.run_with("a long password", "a long password")
        self.assertEqual(saved, digest("a long password"))

    def test_rejected(self):
        self.assertIsNone(self.run_with("short")[0])
        self.assertIsNone(self.run_with("a long password", "a long passwore")[0])

    def test_empty_makes_one(self):
        self.assertIsNotNone(self.run_with("")[0])


if __name__ == "__main__":
    unittest.main()
