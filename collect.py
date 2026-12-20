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
