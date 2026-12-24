import io, os, shutil, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest import mock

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

    def test_clean_disk_keeps_the_apps_own_files(self):
        self.assertIn('-notlike "_MEI*"', app.CLEAN_PS)

    @unittest.skipUnless(sys.platform == "win32", "needs Windows PowerShell")
    def test_clean_temp_on_windows(self):
        with tempfile.TemporaryDirectory() as t:
            for name in ("_MEI123", "junk"):
                (Path(t) / name).mkdir()
                (Path(t) / name / "f").write_text("x")
            script = app.CLEAN_PS.split("; ", 1)[1]   # not the real Recycle Bin
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           env=dict(os.environ, TEMP=t), check=True, timeout=60)
            self.assertEqual(os.listdir(t), ["_MEI123"])

    @unittest.skipUnless(sys.platform == "win32" and shutil.which("ssh"), "needs Windows and ssh")
    def test_windows_ssh_accepts_tunnel_options(self):
        # Windows' own ssh if it is there, not the one that comes with Git
        own = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH" / "ssh.exe"
        with tempfile.TemporaryDirectory(prefix="help agent ") as t, mock.patch.object(app, "DATA", Path(t)):
            args = app.tunnel_command({"port": 22001, "host_key": "ssh-ed25519 AAAA"}, "example.com")
            args[0] = str(own) if own.exists() else "ssh"
            r = subprocess.run([args[0], "-G"] + args[1:], capture_output=True, encoding="utf-8",
                               errors="replace", stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("userknownhostsfile " + (Path(t) / "known_hosts").as_posix(), r.stdout)


if __name__ == "__main__":
    unittest.main()
