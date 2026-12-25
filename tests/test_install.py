import sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))


@unittest.skipIf(sys.platform == "win32", "the server runs on Linux only")
class Install(unittest.TestCase):
    def test_short_commands_and_the_scripts_they_fetch(self):
        import hub
        with tempfile.TemporaryDirectory() as d, mock.patch.object(hub, "ETC", Path(d)):
            (Path(d) / "url").write_text("https://help.example\n")
            (Path(d) / "enroll").write_text("CODE-1_x\n")
            commands = hub.install_commands()
            self.assertEqual(commands["mac"], "curl -fsSL https://help.example/mac | bash")
            self.assertNotIn("CODE-1_x", "".join(commands.values()))
            self.assertIn('install.sh | bash -s -- https://help.example CODE-1_x "$@"', hub.install_script("/mac"))
            self.assertIn("$env:HELPAGENT_CODE='CODE-1_x'", hub.install_script("/win"))


if __name__ == "__main__":
    unittest.main()
