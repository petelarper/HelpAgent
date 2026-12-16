import io, os, sys, tempfile, unittest, zipfile
from pathlib import Path

os.environ["HELPAGENT_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app, collect  # noqa: E402


def bundle(version, code="x = 1"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name in app.UPDATE_FILES:
            z.writestr("HelpAgent-main/" + name, version if name == "version.txt" else code)
    return out.getvalue()


class Tests(unittest.TestCase):
    def test_battery(self):
        text = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t57%; discharging; 3:10 remaining"
        self.assertEqual(collect.parse_battery(text), (57, "discharging"))
        self.assertIsNone(collect.parse_battery("Now drawing from 'AC Power'"))

    def test_problems(self):
        self.assertEqual(collect.problems({"disk_free_gb": 200, "disk_total_gb": 500}), [])
        found = collect.problems({"disk_free_gb": 5, "disk_total_gb": 500, "antivirus": False, "updates": 1})
        self.assertEqual(len(found), 3)

    def test_ping_refuses_options(self):
        self.assertFalse(collect.ping("-f"))

    def test_server_must_be_https(self):
        app.CONFIG.write_text('{"server": "http://example.com", "token": "t"}')
        with self.assertRaises(ValueError):
            app.call("/api/report")

    def test_offline_update_check(self):
        app.VERSION_URL = "http://127.0.0.1:1/x"
        self.assertFalse(app.auto_update())

    def test_only_fixed_actions(self):
        self.assertIsNone(app.action_command({"do": "rm -rf /"}))
        text = '"; do shell script "id'
        self.assertEqual(app.action_command({"do": "message", "text": text})[-1], text if sys.platform != "win32" else app.MESSAGE_PS)

    def test_update(self):
        self.assertEqual(app.install_update(bundle("99.0")), "99.0")
        for bad in (bundle("0.1"), bundle("99.1", "def ("), b"not a zip"):
            with self.assertRaises((ValueError, SyntaxError)):
                app.install_update(bad)


if __name__ == "__main__":
    unittest.main()
