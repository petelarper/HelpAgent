import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

os.environ["HELPAGENT_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402

# expected first program for each fix, per platform
MAC = {"install_updates": "open", "clean_disk": "osascript", "clear_print_jobs": "cancel", "restart_printing": "sh", "install_blender": "sh"}
WIN = {"install_updates": "usoclient", "clean_disk": "powershell", "clear_print_jobs": "powershell",
       "restart_printing": "powershell", "install_blender": "powershell"}


class FixTests(unittest.TestCase):
    def test_mac_fixes_start_expected_program(self):
        with mock.patch.object(sys, "platform", "darwin"):
            for do, program in MAC.items():
                args = app.action_command({"do": do})
                self.assertIsInstance(args, list, do)
                self.assertEqual(args[0], program, do)

    def test_windows_fixes_start_expected_program(self):
        with mock.patch.object(sys, "platform", "win32"):
            for do, program in WIN.items():
                args = app.action_command({"do": do})
                self.assertIsInstance(args, list, do)
                self.assertEqual(args[0], program, do)

    def test_linux_is_treated_as_mac(self):
        # tests run on Linux, which the existing code treats like a Mac
        with mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(app.action_command({"do": "install_updates"})[0], "open")

    def test_install_updates_opens_settings_on_mac(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertIn("Software-Update-Settings", app.action_command({"do": "install_updates"})[-1])

    def test_fixes_ignore_text_from_server(self):
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertEqual(app.action_command({"do": "clean_disk", "text": "rm -rf /"})[0], "osascript")

    def test_blender_is_not_installed_twice(self):
        with mock.patch.object(app, "blender_state", return_value="installing"), \
                mock.patch.object(app.subprocess, "Popen") as popen:
            app.act({"do": "install_blender"})
        popen.assert_not_called()

    def test_blender_scripts_survive_quoting(self):
        self.assertNotIn('"', app.BLENDER_PS)

    @unittest.skipIf(sys.platform == "win32", "runs sh")
    def test_uninstall_removes_only_help_agent(self):
        home = Path(tempfile.mkdtemp())
        bundle = home / "Applications" / "HelpAgent.app"
        data, plist = home / "data", home / "Library" / "LaunchAgents" / "local.helpagent.plist"
        keys = home / ".ssh" / "authorized_keys"
        for folder in (bundle / "Contents" / "MacOS", data, plist.parent, keys.parent, home / "bin"):
            folder.mkdir(parents=True)
        plist.write_text("x")
        keys.write_text("ssh-ed25519 MINE\nssh-ed25519 HELPER\n")
        for name in ("launchctl",):  # a stand-in: nothing real is stopped
            (home / "bin" / name).write_text("#!/bin/sh\n")
            (home / "bin" / name).chmod(0o755)
        jobs, popen = [], app.subprocess.Popen
        server = mock.Mock(return_value={"admin_keys": "ssh-ed25519 HELPER"})
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(app, "FROZEN", True), \
                mock.patch.object(app, "DATA", data), mock.patch.object(app, "call", server), \
                mock.patch.object(app.Path, "home", return_value=home), \
                mock.patch.object(sys, "executable", str(bundle / "Contents" / "MacOS" / "HelpAgent")), \
                mock.patch.dict(os.environ, PATH=str(home / "bin") + os.pathsep + os.environ["PATH"]), \
                mock.patch.object(app.subprocess, "Popen", lambda *a, **k: jobs.append(popen(*a, **k))):
            with self.assertRaises(SystemExit):
                app.act({"do": "uninstall"})
            jobs[0].wait(10)
        self.assertEqual(keys.read_text(), "ssh-ed25519 MINE\n")
        self.assertFalse(bundle.exists() or data.exists() or plist.exists())
        self.assertTrue(bundle.parent.exists())
        server.assert_any_call("/api/uninstalled", {})

    def test_garbage_returns_none(self):
        for platform in ("darwin", "win32"):
            with mock.patch.object(sys, "platform", platform):
                self.assertIsNone(app.action_command({"do": "format_disk"}))
                self.assertIsNone(app.action_command({"do": ""}))
                self.assertIsNone(app.action_command({}))


if __name__ == "__main__":
    unittest.main()
