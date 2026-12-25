#!/usr/bin/env python3
"""Help Agent: reports this computer's health to your server. No window, no local web page."""
import io, json, os, plistlib, shutil, signal, socket, ssl, subprocess, sys, time, zipfile
import urllib.request
from getpass import getuser
from pathlib import Path
from urllib.parse import urlsplit

import collect

FROZEN = getattr(sys, "frozen", False)
HERE = Path(__file__).resolve().parent   # the app itself, or an installed update
DATA = Path(os.environ["HELPAGENT_DATA"]) if os.environ.get("HELPAGENT_DATA") else (
    Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HelpAgent" if sys.platform == "win32"
    else Path.home() / "Library" / "Application Support" / "HelpAgent")
CONFIG = DATA / "config.json"
REPO = "petelarper/HelpAgent"
VERSION_URL = os.environ.get("HELPAGENT_VERSION_URL", "https://raw.githubusercontent.com/%s/main/version.txt" % REPO)
ZIP_URL = os.environ.get("HELPAGENT_ZIP_URL", "https://github.com/%s/archive/refs/heads/main.zip" % REPO)
UPDATE_FILES = ("version.txt", "app.py", "collect.py")
VERSION = (HERE / "version.txt").read_text().strip()

PORT = int(os.environ.get("PORT", "8766"))   # only used so that one copy runs at a time
INTERVAL = int(os.environ.get("HELPAGENT_INTERVAL", "60"))
tunnel = None
BLENDER_APP = Path("/Applications/Blender.app")
blender_job = None


# ---- your server ----

def config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def call(path, body=None):
    """Talk to your server. This computer's token only works for its own records."""
    c = config()
    server = c.get("server", "").rstrip("/")
    u = urlsplit(server)
    if u.scheme != "https" and u.hostname != "127.0.0.1":
        raise ValueError("config.json needs an https:// server address")
    headers = {"Authorization": "Bearer " + c.get("token", ""), "Content-Type": "application/json"}
    data = None if body is None else json.dumps(body).encode()
    context = None
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    req = urllib.request.Request(server + path, data, headers)
    with urllib.request.urlopen(req, timeout=20, context=context) as r:
        return json.loads(r.read(100000))


MESSAGE_PS = ("Add-Type -AssemblyName PresentationFramework; "
              "[System.Windows.MessageBox]::Show($env:HELP_TEXT, 'A message for you') | Out-Null")
# _MEI* folders hold the running app's own files (certificates included), so they stay
CLEAN_PS = ('Clear-RecycleBin -Force -ErrorAction SilentlyContinue; '
            'Get-ChildItem -LiteralPath $env:TEMP -Force | Where-Object { $_.Name -notlike "_MEI*" } | '
            'Remove-Item -Recurse -Force -ErrorAction SilentlyContinue')
CLEAR_JOBS_PS = "Get-Printer | ForEach-Object { Get-PrintJob -PrinterName $_.Name | Remove-PrintJob }"
RESTART_PRINTING_MAC = "lpstat -p | awk '/^printer/{print $2}' | xargs -n1 cupsenable"


# The same pinned downloads as install.sh and install.ps1. A Blender already here is never replaced.
BLENDER_MAC = '''set -e
app=/Applications/Blender.app part=/Applications/.Blender.partial
[ "$(uname -m)" = arm64 ]
[ ! -e "$app" ]
work="$(mktemp -d)"
trap 'hdiutil detach "$work/m" -quiet -force >/dev/null 2>&1 || true; rm -rf "$work" "$part"' EXIT
curl -fsSL https://download.blender.org/release/Blender5.0/blender-5.0.1-macos-arm64.dmg -o "$work/blender.dmg"
[ "$(shasum -a 256 "$work/blender.dmg" | cut -d " " -f 1)" = 102a81ddee5346c96339c6a529069a2d52df05f330eb9bfd431c8dd79fb4afb6 ]
hdiutil attach "$work/blender.dmg" -nobrowse -readonly -quiet -mountpoint "$work/m"
rm -rf "$part"
cp -R "$work/m/Blender.app" "$part"
[ ! -e "$app" ]
mv "$part" "$app"
'''
# The agent is not an administrator, so msiexec /a only unpacks the files, into the user's own folder.
# No double quotes in here: they do not survive the trip to powershell.
BLENDER_PS = r'''$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if ([Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE', 'Machine') -ne 'AMD64') { throw 'Wrong processor' }
$base = Join-Path $env:LOCALAPPDATA 'Programs\Blender Foundation'
$work = Join-Path $env:TEMP ('blender-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force $work, $base | Out-Null
try {
  $msi = Join-Path $work 'blender.msi'
  Invoke-WebRequest -UseBasicParsing 'https://download.blender.org/release/Blender5.0/blender-5.0.1-windows-x64.msi' -OutFile $msi
  if ((Get-FileHash $msi -Algorithm SHA256).Hash -ne '651c29a8b99be806768d6fb949505d280543bd6904b5c4aa1367306b9d9702bc') { throw 'Damaged download' }
  $out = Join-Path $work 'out'
  $q = [char]34
  $unpack = Start-Process msiexec.exe -ArgumentList ('/a ' + $q + $msi + $q + ' /qn TARGETDIR=' + $q + $out + $q) -Wait -PassThru
  $exe = Get-ChildItem $out -Recurse -Filter blender.exe | Select-Object -First 1
  if ($unpack.ExitCode -ne 0 -or -not $exe) { throw 'Could not unpack Blender' }
  $dest = Join-Path $base 'Blender 5.0'
  if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
  Move-Item $exe.DirectoryName $dest
} finally {
  Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
}'''


def blender_state():
    '''For the console: installed, installing, failed, missing, or other (a different version on a Mac).'''
    if blender_job and blender_job.poll() is None:
        return "installing"
    if sys.platform == "win32":
        roots = [os.environ.get("ProgramFiles"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")]
        if any(r and (Path(r) / "Blender Foundation" / "Blender 5.0" / "blender.exe").exists() for r in roots):
            return "installed"
    elif BLENDER_APP.exists():
        try:
            found = plistlib.loads((BLENDER_APP / "Contents" / "Info.plist").read_bytes())
        except (OSError, ValueError):
            found = {}
        return "installed" if found.get("CFBundleShortVersionString") == "5.0.1" else "other"
    return "failed" if blender_job else "missing"


def action_command(action):
    """The program to run for a console button. Only these fixed actions exist."""
    do, win = action.get("do"), sys.platform == "win32"
    if do == "message":
        if win:
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", MESSAGE_PS]
        return ["osascript", "-e", "on run argv", "-e",
                'display dialog (item 1 of argv) with title "A message for you" buttons {"OK"} default button 1',
                "-e", "end run", str(action.get("text", ""))[:500]]
    if do == "restart":
        if win:
            return ["shutdown", "/r", "/t", "300", "/c",
                    "Your helper is restarting this computer in 5 minutes. Please save your work."]
        # the normal macOS restart box, with a countdown she can cancel
        return ["osascript", "-e", 'tell application "loginwindow" to \u00abevent aevtrrst\u00bb']
    if do == "install_updates":
        if win:
            return ["usoclient", "StartInteractiveScan"]
        # installing is root-only, so open the Software Update page for her instead
        return ["open", "x-apple.systempreferences:com.apple.Software-Update-Settings.extension"]
    if do == "clean_disk":
        if win:
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", CLEAN_PS]
        return ["osascript", "-e", 'tell application "Finder" to empty trash']
    if do == "clear_print_jobs":
        if win:
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", CLEAR_JOBS_PS]
        return ["cancel", "-a", "-"]
    if do == "restart_printing":
        if win:
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", "Restart-Service Spooler -Force"]
        return ["sh", "-c", RESTART_PRINTING_MAC]  # fixed string, best effort
    if do == "install_blender":
        if win:
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", BLENDER_PS]
        return ["sh", "-c", BLENDER_MAC]
    return None


# Arguments: the login item, the data folder, the app. Remote Login and Screen Sharing stay on:
# turning them off needs an administrator password.
UNINSTALL_MAC = 'launchctl bootout "gui/$(id -u)/local.helpagent"; rm -rf "$1" "$2" "$3"'


def uninstall():
    '''Remove Help Agent from this Mac and from the console. Blender stays.'''
    bundle = Path(sys.executable).parents[2]
    if sys.platform != "darwin" or not FROZEN or bundle.name != "HelpAgent.app":
        return
    keys = set(call("/api/keys")["admin_keys"].splitlines()) - {""}
    call("/api/uninstalled", {})  # first: if the server can't be reached, nothing is removed
    authorized = Path.home() / ".ssh" / "authorized_keys"
    try:
        kept = [line for line in authorized.read_text().splitlines() if line not in keys]
        authorized.write_text("".join(line + "\n" for line in kept))
    except OSError as e:
        print("Could not remove the helper's SSH keys:", e)
    plist = Path.home() / "Library" / "LaunchAgents" / "local.helpagent.plist"
    # its own session, so it outlives this process being stopped
    subprocess.Popen(["sh", "-c", UNINSTALL_MAC, "sh", str(plist), str(DATA), str(bundle)],
                     stdin=subprocess.DEVNULL, start_new_session=True)
    sys.exit(0)  # a clean exit is not restarted


def act(action):
    global blender_job
    if action.get("do") == "uninstall":
        return uninstall()
    if action.get("do") == "update":
        auto_update()  # the main loop restarts onto it
        return
    args = action_command(action)
    blender = action.get("do") == "install_blender"
    if blender and blender_state() in ("installing", "installed"):
        return  # a second press
    if args:
        env = dict(os.environ, HELP_TEXT=str(action.get("text", ""))[:500])
        job = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, creationflags=collect.NO_WINDOW)
        if blender:
            blender_job = job


def gear_problems(info):
    """Plain-English problems from the internet check and printer ink levels."""
    found = [] if info.get("internet", True) else ["The internet is not working."]
    for g in info.get("gear", []):
        for supply in g.get("supplies", []):
            if isinstance(supply.get("level"), int) and supply["level"] <= 10:
                found.append("%s is low on %s." % (g["name"], supply["name"]))
    return found


GEAR_CACHE = {}   # host -> (time asked, printer details), so printers are asked at most once an hour


def report(gear):
    """Send one report. The reply has the gear to ping, any button presses, and whether shell is allowed."""
    info = collect.report()
    items = []
    for g in gear:
        item = {"name": g["name"], "online": collect.ping(g["host"])}
        if item["online"]:
            now = time.time()
            when, found = GEAR_CACHE.get(g["host"], (0, None))
            if now - when >= 3600:
                when, found = now, collect.ipp_supplies(g["host"])
                GEAR_CACHE[g["host"]] = (when, found)
            item.update({k: v for k, v in (found or {}).items() if k in ("supplies", "state") and v is not None})
        items.append(item)
    info.update(version=VERSION, user=getuser(), gear=items, internet=collect.internet_ok(),
                blender=blender_state(),
                uninstall=FROZEN and sys.platform == "darwin")
    info["problems"] = info.get("problems", []) + gear_problems(info)
    return call("/api/report", info)


# ---- shell access: an outgoing SSH connection to your server ----

def tunnel_command(t, host):
    known = DATA / "known_hosts"
    known.write_text("%s %s\n" % (host, t["host_key"]))
    port = int(t["port"])
    return ["ssh", "-N", "-T", "-F", os.devnull, "-i", str(DATA / "tunnel_key"),
            "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", 'UserKnownHostsFile="%s"' % known.as_posix(),
            "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
            "-p", str(int(t.get("ssh_port", 22))), "-R", "localhost:%d:localhost:22" % port, "hatunnel@" + host]


def keep_tunnel():
    global tunnel
    if tunnel and tunnel.poll() is None:
        return
    t = call("/api/tunnel")
    key = DATA / "tunnel_key"
    key.touch(mode=0o600)
    key.write_bytes(t["key"].encode())
    tunnel = subprocess.Popen(tunnel_command(t, urlsplit(config()["server"]).hostname), stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=sys.stderr, creationflags=collect.NO_WINDOW)


def stop_tunnel():
    if tunnel and tunnel.poll() is None:
        tunnel.terminate()


# ---- updates ----

def version_of(text):
    return tuple(int(n) for n in text.strip().split("."))


def install_update(data):
    """Unpack a repository zip. Only the known files are read, to fixed locations."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            tops = [n[:-len("version.txt")] for n in z.namelist()
                    if n.endswith("/version.txt") and n.count("/") == 1]
            if len(tops) != 1:
                raise KeyError("version.txt")
            files = {}
            for name in UPDATE_FILES:
                info = z.getinfo(tops[0] + name)
                if info.file_size > 2000000:
                    raise ValueError("That file is too large to be a Help Agent update")
                files[name] = z.read(info)
    except (zipfile.BadZipFile, KeyError):
        raise ValueError("That is not a Help Agent update zip")
    new = files["version.txt"].decode().strip()
    if version_of(new) <= version_of(VERSION):
        raise ValueError("That zip is version %s. You already have %s." % (new, VERSION))
    for name in ("app.py", "collect.py"):
        compile(files[name], name, "exec")  # refuse a damaged download
    staging, target = DATA / "update.new", DATA / "update"
    shutil.rmtree(staging, ignore_errors=True)
    for name, content in files.items():
        path = staging / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    return new


def download(url, limit=5000000, timeout=20):
    context = None
    try:
        import certifi  # the packaged app has no system certificates of its own
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    with urllib.request.urlopen(url, timeout=timeout, context=context) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The download is too large to be a Help Agent update")
    return data


def saved_version(folder):
    try:
        return version_of((DATA / folder / "version.txt").read_text())
    except (OSError, ValueError):
        return ()


def auto_update():
    """Install a newer version from GitHub, if there is one. Returns True if it did."""
    try:
        newest = version_of(download(VERSION_URL, 100, timeout=4).decode())
        # skip versions already installed, and ones that failed to start
        if newest <= max(version_of(VERSION), saved_version("update"), saved_version("update-broken")):
            return False
        install_update(download(ZIP_URL))
        return True
    except Exception as e:  # offline, or a bad upload
        print("Update check failed:", e)
        return False


def command(*extra):
    launcher = [] if FROZEN else [str(Path(sys.modules["__main__"].__file__).resolve())]
    return [sys.executable] + launcher + list(extra)


def restart():
    """Start again, so the launcher loads the new version."""
    stop_tunnel()
    if lock:
        lock.close()
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    sys.stdout.flush()
    args = command("--background")
    if sys.platform == "win32":
        subprocess.Popen(args, creationflags=subprocess.DETACHED_PROCESS)
        os._exit(0)
    os.execv(sys.executable, args)


# ---- start with the computer ----

def start_at_login():
    if not FROZEN or str(sys.executable).startswith("/Volumes/"):
        return  # not installed yet (still inside the DMG)
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, "HelpAgent", 0, winreg.REG_SZ, '"%s" --background' % sys.executable)
        elif sys.platform == "darwin":
            plist = Path.home() / "Library" / "LaunchAgents" / "local.helpagent.plist"
            plist.parent.mkdir(parents=True, exist_ok=True)
            plist.write_bytes(plistlib.dumps({"Label": "local.helpagent", "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
                                              "ProgramArguments": [sys.executable, "--background"]}))
    except OSError as e:
        print("Could not set Help Agent to start at login:", e)


# ---- running ----

lock = None


def running():
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return True
    except OSError:
        return False


def background():
    gear, shell, checked = [], True, time.time()
    while True:
        for step in ("report", "tunnel"):
            try:
                if step == "report":
                    reply = report(gear)
                    gear, shell = reply.get("gear", []), reply.get("shell", True)
                    for action in reply.get("commands", []):
                        act(action)
                elif shell:
                    keep_tunnel()
                else:
                    stop_tunnel()
            except Exception as e:  # offline, or the server is down: try again later
                print(step, "failed:", e)
        time.sleep(INTERVAL)
        if time.time() - checked > 6 * 3600:
            checked = time.time()
            auto_update()
        if saved_version("update") > version_of(VERSION):  # also when another copy installed it
            restart()


def selftest():
    """Used by the build to check that everything got packaged."""
    import certifi  # noqa: F401
    assert collect.report()["disk_total_gb"] > 0
    (DATA / "selftest.ok").write_text("ok")


def main():
    global lock
    if "--selftest" in sys.argv:
        return selftest()
    if "--background" in sys.argv and running():
        return  # the keep-alive task found it already running
    if auto_update():  # checked on every open
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        sys.stdout.flush()
        args = command(*sys.argv[1:])
        if sys.platform == "win32":
            subprocess.Popen(args, creationflags=subprocess.DETACHED_PROCESS)
            return
        os.execv(sys.executable, args)
    if "--background" not in sys.argv:  # opened by hand: make sure it is running, then exit
        if not running():
            os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            detach = ({"creationflags": subprocess.DETACHED_PROCESS} if sys.platform == "win32"
                      else {"start_new_session": True})
            subprocess.Popen(command("--background"), **detach)
        return
    lock = socket.socket()
    if sys.platform != "win32":
        lock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        lock.bind(("127.0.0.1", PORT))
        lock.listen(50)
    except OSError:
        return  # already running
    start_at_login()
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))  # so the SSH child is stopped too
    print("Help Agent", VERSION, "running in the background")
    try:
        background()
    finally:
        stop_tunnel()


if __name__ == "__main__":
    main()
