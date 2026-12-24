import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("HELPAGENT_DATA", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import collect  # noqa: E402

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               12345.
Pages active:                            500000.
Pages inactive:                          400000.
Pages speculative:                        10000.
Pages wired down:                        200000.
Pages occupied by compressor:            100000.
"""

SOFTWAREUPDATE = """Software Update Tool

Finding available software
Software Update found the following new or updated software:
* Label: Command Line Tools for Xcode-16.2
	Title: Command Line Tools for Xcode, Version: 16.2, Size: 1234K, Recommended: YES,
* Label: macOS Sequoia 15.3.1-24D70
	Title: macOS Sequoia 15.3.1, Version: 15.3.1, Size: 2K, Recommended: YES, Action: restart,
"""

AIRPORT = """Wi-Fi:

      Software Versions:
          CoreWLAN: 16.0 (1651.100.1)
      Interfaces:
        en0:
          Card Type: Wi-Fi
          Current Network Information:
            HomeNet_5G:
              PHY Mode: 802.11ax
              Channel: 36
              Signal / Noise: -52 dBm / -91 dBm
              Transmit Rate: 866
"""

POWER = """Power:

    Battery Information:

      Model Information:
          Serial Number: D123
      Health Information:
          Cycle Count: 412
          Condition: Service Recommended
"""


class MacFreeSpace(unittest.TestCase):
    def test_reads_macos_answer_or_gives_up(self):
        for out, want in (("167000000000", 167000000000), ("", None), ("undefined", None), ("0", None)):
            with mock.patch.object(collect, "run", return_value=out):
                self.assertEqual(collect.mac_free_bytes(), want)


class Tests(unittest.TestCase):
    def setUp(self):
        collect._update_cache = (0, None)
        collect._slow_cache.clear()

    def test_vm_stat_used_memory(self):
        # (active + wired + compressed) pages x 16 KiB, against 16 GiB of RAM: 76%
        self.assertEqual(collect.parse_vm_stat(VM_STAT, "17179869184"), 76)
        self.assertIsNone(collect.parse_vm_stat("", "17179869184"))
        self.assertIsNone(collect.parse_vm_stat(VM_STAT, "not a number"))

    def test_loadavg_is_percent_of_all_cores(self):
        self.assertEqual(collect.parse_loadavg("{ 2.50 2.10 1.90 }", "8"), 31)
        self.assertIsNone(collect.parse_loadavg("{ 2.50 2.10 1.90 }", "0"))
        self.assertIsNone(collect.parse_loadavg("", "8"))

    def test_power_profile(self):
        self.assertEqual(collect.parse_power_profile(POWER),
                         {"battery_cycles": 412, "battery_health": "Service Recommended"})
        self.assertEqual(collect.parse_power_profile("nothing here"), {})

    def test_softwareupdate_count(self):
        self.assertEqual(collect.parse_softwareupdate(SOFTWAREUPDATE), 2)
        self.assertEqual(collect.parse_softwareupdate("No new software available."), 0)
        self.assertIsNone(collect.parse_softwareupdate(""))

    def test_airport_network_and_signal(self):
        self.assertEqual(collect.parse_airport(AIRPORT), {"wifi": "HomeNet_5G", "wifi_signal": -52})
        self.assertEqual(collect.parse_airport("Wi-Fi: off"), {})

    def test_backup_age_in_days(self):
        now = time.mktime((2026, 12, 20, 15, 0, 0, 0, 0, -1))
        path = "/Volumes/Backup/Backups.backupdb/Mac/2026-12-10-093015\n"
        self.assertEqual(collect.parse_backup_days(path, now), 10)
        self.assertEqual(collect.parse_backup_days("2026-12-20-010000", now), 0)
        self.assertIsNone(collect.parse_backup_days("", now))
        self.assertIsNone(collect.parse_backup_days("2026-02-30", now))

    def test_softwareupdate_runs_once_a_day(self):
        calls = []

        def fake_run(args, timeout=20):
            calls.append(args)
            return SOFTWAREUPDATE if args[:2] == ["softwareupdate", "-l"] else ""

        with mock.patch.object(collect, "run", side_effect=fake_run):
            self.assertEqual(collect.mac_updates(), 2)
            self.assertEqual(collect.mac_updates(), 2)
        self.assertEqual(sum(1 for a in calls if a[0] == "softwareupdate"), 1)

    def test_mac_report_fields(self):
        replies = {
            "vm_stat": VM_STAT,
            "sysctl -n hw.memsize": "17179869184",
            "sysctl -n vm.loadavg": "{ 2.50 2.10 1.90 }",
            "sysctl -n hw.ncpu": "8",
            "tmutil latestbackup": "/Volumes/Backup/Backups.backupdb/Mac/2026-12-10-093015",
            "softwareupdate -l": SOFTWAREUPDATE,
            "system_profiler SPAirPortDataType": AIRPORT,
            "system_profiler SPPowerDataType": POWER,
        }

        def fake_run(args, timeout=20):
            return replies.get(" ".join(args), "")

        with mock.patch.object(collect, "run", side_effect=fake_run):
            info = collect.mac()
        self.assertEqual(info["mem_used_pct"], 76)
        self.assertEqual(info["cpu_load"], 31)
        self.assertEqual(info["updates"], 2)
        self.assertEqual(info["wifi"], "HomeNet_5G")
        self.assertEqual(info["wifi_signal"], -52)
        self.assertEqual(info["battery_cycles"], 412)
        self.assertEqual(info["battery_health"], "Service Recommended")
        self.assertIsInstance(info["last_backup_days"], int)

    def test_mac_report_omits_unknown(self):
        with mock.patch.object(collect, "run", return_value=""):
            info = collect.mac()
        for key in ("mem_used_pct", "cpu_load", "last_backup_days", "wifi", "wifi_signal", "battery_health"):
            self.assertNotIn(key, info)

    def test_new_problems(self):
        self.assertEqual(collect.problems({"mem_used_pct": 89, "last_backup_days": 13, "battery_health": 60}), [])
        self.assertIn("Memory is nearly full. Closing some apps may help.",
                      collect.problems({"mem_used_pct": 91}))
        self.assertIn("The last backup was 14 days ago.", collect.problems({"last_backup_days": 14}))
        for bh in ("Replace Soon", "Service Recommended", 55):
            self.assertIn("The battery is worn out and may need replacing.",
                          collect.problems({"battery_health": bh}))
        self.assertNotIn("The battery is worn out and may need replacing.",
                         collect.problems({"battery_health": "Normal"}))

    def test_windows_script_collects_new_fields(self):
        for text in ("netsh wlan show interfaces", "BatteryFullChargedCapacity", "TotalVisibleMemorySize",
                     "LoadPercentage"):
            self.assertIn(text, collect.WINDOWS_SCRIPT)

    def test_windows_ping_replies(self):
        replies = {b"Reply from 192.168.1.1: bytes=32 time=2ms TTL=64": True,
                   b"Reply from fe80::1%4: time<1ms": True,
                   b"Antwort von ::1: Zeit=3 ms": True,
                   b"Reply from 192.168.1.5: Destination host unreachable.": False}
        for out, up in replies.items():
            with mock.patch.object(sys, "platform", "win32"), \
                    mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, out)):
                self.assertEqual(collect.ping("printer.local"), up, out)

    def test_windows_output_is_read_as_utf8(self):
        with mock.patch.object(collect, "run", return_value='{"wifi": "x"}') as ran:
            collect.windows()
        self.assertEqual(ran.call_args.kwargs["encoding"], "utf-8-sig")

    @unittest.skipUnless(sys.platform == "win32", "needs Windows PowerShell")
    def test_powershell_keeps_non_ascii_names(self):
        ending = collect.WINDOWS_SCRIPT[collect.WINDOWS_SCRIPT.index("[Console]::OutputEncoding"):]
        out = collect.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                           '$r = @{ name = "B$([char]0xFC)ro" }\n' + ending], 60, encoding="utf-8-sig")
        self.assertEqual(json.loads(out), {"name": "B\u00fcro"})


if __name__ == "__main__":
    unittest.main()
