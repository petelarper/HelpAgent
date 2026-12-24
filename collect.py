"""Reads this computer's health. Uses only the Python standard library."""
import json, os, platform, re, shutil, socket, subprocess, sys, time

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(args, timeout=20, encoding=None):
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding=encoding, errors="replace", timeout=timeout,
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
    su = mac_updates()
    legacy = run(["defaults", "read", "/Library/Preferences/com.apple.SoftwareUpdate", "LastUpdatesAvailable"])
    if su is None and legacy.isdigit():
        su = int(legacy)
    if su is not None:
        info["updates"] = su
    stats = {"mem_used_pct": parse_vm_stat(run(["vm_stat"]), run(["sysctl", "-n", "hw.memsize"])),
             "cpu_load": parse_loadavg(run(["sysctl", "-n", "vm.loadavg"]), run(["sysctl", "-n", "hw.ncpu"])),
             "last_backup_days": parse_backup_days(run(["tmutil", "latestbackup"]))}
    info.update({k: v for k, v in stats.items() if v is not None})
    info.update(parse_airport(slow(["system_profiler", "SPAirPortDataType"])))
    info.update(parse_power_profile(slow(["system_profiler", "SPPowerDataType"])))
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


def mac_free_bytes():
    """Free space as Finder shows it, counting what macOS clears by itself when needed. None if macOS doesn't say."""
    out = run(["osascript", "-l", "JavaScript", "-e", 'ObjC.import("Foundation"); const v = Ref(); '
               '$.NSURL.fileURLWithPath("/").getResourceValueForKeyError('
               'v, "NSURLVolumeAvailableCapacityForImportantUsageKey", null); ObjC.unwrap(v[0])'])
    return int(out) if out.isdigit() and int(out) else None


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
if ($os.TotalVisibleMemorySize) { $r.mem_used_pct = [int][math]::Floor(100 * (1 - $os.FreePhysicalMemory / $os.TotalVisibleMemorySize)) }
$avg = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
if ($avg -ne $null) { $r.cpu_load = [int]$avg }
$w = (netsh wlan show interfaces) | Out-String
if ($w -match '(?m)^[ \t]*SSID[ \t]*:[ \t]*([^\r\n]+?)[ \t\r]*$') { $r.wifi = $matches[1] }
if ($w -match 'Signal[ \t]*:[ \t]*(\d+)%') { $r.wifi_signal = [int]$matches[1] }
$full = Get-CimInstance -Namespace root/wmi -ClassName BatteryFullChargedCapacity | Select-Object -First 1
$design = Get-CimInstance -Namespace root/wmi -ClassName BatteryStaticData | Select-Object -First 1
if ($full -and $design -and $design.DesignedCapacity) { $r.battery_health = [int][math]::Round(100 * $full.FullChargedCapacity / $design.DesignedCapacity) }
# set last, so netsh above is still read in its own code page
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
$r | ConvertTo-Json -Depth 4 -Compress
"""


def windows():
    out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", WINDOWS_SCRIPT], 90, encoding="utf-8-sig")
    try:
        return json.loads(out)
    except ValueError:
        return {"os": "Windows " + platform.release(), "failed": True}


_update_cache = (0, None)
_slow_cache = {}


def slow(args, every=1800):
    """Output of a slow command such as system_profiler, run at most every half hour."""
    key = tuple(args)
    when, out = _slow_cache.get(key, (0, ""))
    if time.time() - when >= every:
        when, out = time.time(), run(args, 60)
        _slow_cache[key] = (when, out)
    return out


def mac_updates():
    """`softwareupdate -l` is slow, so it runs at most once a day. None if unknown."""
    global _update_cache
    if time.time() - _update_cache[0] >= 86400:
        _update_cache = (time.time(), parse_softwareupdate(run(["softwareupdate", "-l"], 120)))
    return _update_cache[1]


def parse_vm_stat(text, memsize):
    """Output of `vm_stat` and `sysctl -n hw.memsize`. Used memory = active + wired + compressed pages."""
    size = re.search(r"page size of (\d+) bytes", text)
    pages = {k: int(v) for k, v in re.findall(r"Pages (active|wired down|occupied by compressor):\s+(\d+)", text)}
    try:
        total = int(memsize)
    except ValueError:
        return None
    if not size or len(pages) < 3 or total <= 0:
        return None
    used = (pages["active"] + pages["wired down"] + pages["occupied by compressor"]) * int(size.group(1))
    return min(100, int(used * 100 / total))


def parse_loadavg(text, ncpu):
    """Output of `sysctl -n vm.loadavg` ("{ 1.20 1.10 1.05 }") and `sysctl -n hw.ncpu`. 1-minute load as a percent."""
    m = re.search(r"\d+(?:\.\d+)?", text)
    try:
        cores = int(ncpu)
    except ValueError:
        return None
    return int(float(m.group(0)) * 100 / cores) if m and cores > 0 else None


def parse_power_profile(text):
    """Output of `system_profiler SPPowerDataType`: battery cycle count and condition."""
    out = {}
    cycles = re.search(r"Cycle Count:\s*(\d+)", text)
    cond = re.search(r"Condition:\s*(.+)", text)
    if cycles:
        out["battery_cycles"] = int(cycles.group(1))
    if cond:
        out["battery_health"] = cond.group(1).strip()
    return out


def parse_softwareupdate(text):
    """Output of `softwareupdate -l`: how many updates are waiting, or None if unclear."""
    if "No new software available" in text:
        return 0
    n = len(re.findall(r"^\s*\* Label:", text, re.M))
    return n or None


def parse_airport(text):
    """Output of `system_profiler SPAirPortDataType`: current Wi-Fi network name and signal in dBm."""
    out = {}
    name = re.search(r"Current Network Information:\s*\n\s*(.+?):\s*\n", text)
    sig = re.search(r"Signal / Noise:\s*(-?\d+)\s*dBm", text)
    if name:
        out["wifi"] = name.group(1).strip()
    if sig:
        out["wifi_signal"] = int(sig.group(1))
    return out


def parse_backup_days(text, now=None):
    """Output of `tmutil latestbackup`, a path ending in a date like 2026-12-10-093015. Days since that date."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if not m:
        return None
    try:
        day = time.mktime(time.strptime(m.group(0), "%Y-%m-%d"))
    except ValueError:
        return None
    today = time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))
    # round() absorbs the one-hour shift when daylight saving time changes
    return round((time.mktime(time.strptime(today, "%Y-%m-%d")) - day) / 86400)


def ping(host):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-:]*", host):
        return False
    flags = ["-n", "1", "-w", "1500"] if sys.platform == "win32" else ["-c", "1"]
    try:
        r = subprocess.run(["ping"] + flags + [host], capture_output=True, timeout=5, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    # Windows can exit 0 for "destination unreachable", so look for a real reply. IPv6 replies have no TTL, only a time.
    return r.returncode == 0 and (sys.platform != "win32" or bool(re.search(rb"TTL=|[=<]\d+ ?ms", r.stdout, re.I)))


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
    if info.get("mem_used_pct", 0) >= 90:
        found.append("Memory is nearly full. Closing some apps may help.")
    if info.get("last_backup_days", 0) >= 14:
        found.append("The last backup was %d days ago." % info["last_backup_days"])
    bh = info.get("battery_health")
    if bh in ("Service Recommended", "Replace Soon", "Service Battery") or (isinstance(bh, int) and bh < 60):
        found.append("The battery is worn out and may need replacing.")
    found += ["The printer %s is not ready." % p["name"] for p in info.get("printers", []) if not p["ok"]]
    return found


def report(name=""):
    info = windows() if sys.platform == "win32" else mac() if sys.platform == "darwin" else {"os": platform.system()}
    disk = shutil.disk_usage(os.environ.get("SystemDrive", "") + os.sep)
    free = (mac_free_bytes() if sys.platform == "darwin" else None) or disk.free
    info.update(name=name or socket.gethostname().split(".")[0], checked=int(time.time()),
                disk_free_gb=int(free / 1e9), disk_total_gb=int(disk.total / 1e9))
    info["problems"] = problems(info)
    return info


def internet_ok():
    """True if a quick HTTPS request to a well-known server gets an answer."""
    import ssl, urllib.error, urllib.request
    for url in ("https://www.google.com/generate_204", "https://1.1.1.1"):
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=5, context=ssl.create_default_context()):
                return True
        except urllib.error.HTTPError:
            return True   # the server answered, so the internet is there
        except Exception:
            continue
    return False


def _ipp_attr(tag, name, value):
    """One IPP attribute: tag, name and text value. An empty name adds another value to the one before."""
    n, v = name.encode(), value.encode()
    return bytes([tag]) + len(n).to_bytes(2, "big") + n + len(v).to_bytes(2, "big") + v


def _ipp_value(tag, raw):
    """Turn raw IPP value bytes into a Python value."""
    if tag in (0x21, 0x23) and len(raw) == 4:   # integer, enum
        return int.from_bytes(raw, "big", signed=tag == 0x21)
    if tag == 0x22:   # boolean
        return raw[:1] == b"\x01"
    if tag in (0x35, 0x36, 0x41, 0x42, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49, 0x4A):   # text, names, keywords, uris
        return raw.decode("utf-8", "replace")
    return raw


def parse_ipp(data):
    """Read an IPP response into {attribute name: [values]}. Pure function, no network."""
    found, name, pos = {}, None, 8   # skip version, status code and request id
    while pos + 3 <= len(data):
        tag = data[pos]
        pos += 1
        if tag == 0x03:   # end of attributes
            break
        if tag < 0x10:   # group tag, such as printer attributes
            name = None
            continue
        size = int.from_bytes(data[pos:pos + 2], "big")
        text = data[pos + 2:pos + 2 + size]
        pos += 2 + size
        size = int.from_bytes(data[pos:pos + 2], "big")
        raw = data[pos + 2:pos + 2 + size]
        pos += 2 + size
        if text:
            name = text.decode("utf-8", "replace")
        if name is not None:
            found.setdefault(name, []).append(_ipp_value(tag, raw))
    return found


def ipp_supplies(host):
    """Ink or toner levels, state and reasons from a network printer over IPP. None if it cannot be asked."""
    import urllib.request
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-:]*", host):
        return None
    names = ["marker-names", "marker-levels", "printer-state", "printer-state-reasons"]
    body = b"\x01\x01\x00\x0b\x00\x00\x00\x01\x01"   # IPP 1.1, Get-Printer-Attributes, request 1
    body += _ipp_attr(0x47, "attributes-charset", "utf-8") + _ipp_attr(0x48, "attributes-natural-language", "en")
    body += _ipp_attr(0x45, "printer-uri", "ipp://%s/ipp/print" % host)
    body += _ipp_attr(0x44, "requested-attributes", names[0])
    body += b"".join(_ipp_attr(0x44, "", n) for n in names[1:]) + b"\x03"
    req = urllib.request.Request("http://%s:631/ipp/print" % host, data=body,
                                 headers={"Content-Type": "application/ipp"})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            attrs = parse_ipp(r.read(65536))
    except Exception:
        return None
    if "printer-state" not in attrs and "marker-names" not in attrs:
        return None   # answered, but not with IPP
    levels = attrs.get("marker-levels", [])
    supplies = [{"name": n, "level": l if isinstance(l, int) and 0 <= l <= 100 else None}
                for n, l in zip(attrs.get("marker-names", []), levels + [None] * len(attrs.get("marker-names", [])))]
    states = {3: "idle", 4: "printing", 5: "stopped"}
    state = next((states.get(s) for s in attrs.get("printer-state", []) if states.get(s)), None)
    reasons = [r for r in attrs.get("printer-state-reasons", []) if r != "none"]
    return {"supplies": supplies, "state": state, "reasons": reasons}
