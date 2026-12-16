"""Reads this computer's health. Uses only the Python standard library."""
import json, os, platform, re, shutil, socket, subprocess, sys, time

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(args, timeout=20):
    try:
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_battery(text):
    """Output of `pmset -g batt`."""
    m = re.search(r"(\d+)%;\s*([^;]+);", text)
    return (int(m.group(1)), m.group(2).strip()) if m else None


def mac():
    info = {"os": "macOS " + platform.mac_ver()[0]}
    b = parse_battery(run(["pmset", "-g", "batt"]))
    if b:
        info["battery"], info["power"] = b
    boot = re.search(r"sec = (\d+)", run(["sysctl", "-n", "kern.boottime"]))
    if boot:
        info["uptime_days"] = int((time.time() - int(boot.group(1))) // 86400)
    updates = run(["defaults", "read", "/Library/Preferences/com.apple.SoftwareUpdate", "LastUpdatesAvailable"])
    if updates.isdigit():
        info["updates"] = int(updates)
    fw = run(["/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"]).lower()
    if fw:
        info["firewall"] = "disabled" not in fw
    fv = run(["fdesetup", "status"])
    if fv:
        info["encrypted"] = "is On" in fv
    info["printers"] = [{"name": m.group(1), "ok": "disabled" not in line}
                        for line in run(["lpstat", "-p"]).splitlines()
                        for m in [re.match(r"printer (\S+)", line)] if m]
    return info


WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$r = @{}
$os = Get-CimInstance Win32_OperatingSystem
$r.os = $os.Caption
$r.uptime_days = [int][math]::Floor(((Get-Date) - $os.LastBootUpTime).TotalDays)
$b = Get-CimInstance Win32_Battery | Select-Object -First 1
if ($b) { $r.battery = [int]$b.EstimatedChargeRemaining }
$d = Get-MpComputerStatus
if ($d) { $r.antivirus = [bool]$d.RealTimeProtectionEnabled }
$f = Get-NetFirewallProfile
if ($f) { $r.firewall = -not ($f | Where-Object { "$($_.Enabled)" -ne 'True' }) }
try {
  $s = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
  $s.Online = $false
  $r.updates = $s.Search('IsInstalled=0 and IsHidden=0').Updates.Count
} catch {}
$r.restart_needed = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'
$r.printers = @(Get-CimInstance Win32_Printer | Where-Object { $_.Name -notmatch 'Microsoft|OneNote|Fax' } |
  ForEach-Object { @{ name = $_.Name; ok = -not $_.WorkOffline } })
$r | ConvertTo-Json -Depth 4 -Compress
"""


def windows():
    out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SCRIPT], 90)
    try:
        return json.loads(out)
    except ValueError:
        return {"os": "Windows " + platform.release(), "failed": True}


def ping(host):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-:]*", host):
        return False
    flags = ["-n", "1", "-w", "1500"] if sys.platform == "win32" else ["-c", "1"]
    try:
        r = subprocess.run(["ping"] + flags + [host], capture_output=True, timeout=5, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    # Windows can exit 0 for "destination unreachable", so look for a real reply
    return r.returncode == 0 and (sys.platform != "win32" or b"TTL=" in r.stdout.upper())


def problems(info):
    """Plain-English list of things that need attention."""
    found = []
    if info.get("failed"):
        found.append("Some details could not be read.")
    if info.get("disk_total_gb") and info["disk_free_gb"] < max(10, info["disk_total_gb"] * 0.1):
        found.append("The disk is almost full (%d GB free)." % info["disk_free_gb"])
    if info.get("battery", 100) <= 20 and info.get("power") != "charging":
        found.append("The battery is low. Plug it in.")
    if info.get("updates"):
        found.append("%d software update%s waiting." % (info["updates"], " is" if info["updates"] == 1 else "s are"))
    if info.get("restart_needed") or info.get("uptime_days", 0) >= 14:
        found.append("It should be restarted.")
    if info.get("antivirus") is False:
        found.append("Virus protection is turned off.")
    if info.get("firewall") is False:
        found.append("The firewall is turned off.")
    found += ["The printer %s is not ready." % p["name"] for p in info.get("printers", []) if not p["ok"]]
    return found


def report(name=""):
    info = windows() if sys.platform == "win32" else mac() if sys.platform == "darwin" else {"os": platform.system()}
    disk = shutil.disk_usage(os.environ.get("SystemDrive", "") + os.sep)
    info.update(name=name or socket.gethostname().split(".")[0], checked=int(time.time()),
                disk_free_gb=int(disk.free / 1e9), disk_total_gb=int(disk.total / 1e9))
    info["problems"] = problems(info)
    return info
