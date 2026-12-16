#!/usr/bin/env python3
"""Help Agent: live health summaries of family computers."""
import io, json, os, plistlib, secrets, shutil, socket, ssl, subprocess, sys, threading, time, webbrowser, zipfile
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
UPDATE_FILES = ("version.txt", "app.py", "collect.py", "web/index.html")
VERSION = (HERE / "version.txt").read_text().strip()
PORT = int(os.environ.get("PORT", "8766"))
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))

latest = {}          # this computer and its gear, refreshed in the background
last_seen = {}       # last good report from each remote computer
servers = []
update_lock = threading.Lock()


# ---- settings ----

def config():
    c = {"name": "", "key": "", "gear": [], "devices": []}
    try:
        c.update(json.loads(CONFIG.read_text(encoding="utf-8-sig")))
    except OSError:
        pass
    except ValueError as e:
        print("config.json has a mistake and was ignored:", e)
        return c
    if not c["key"]:
        c["key"] = secrets.token_urlsafe(24)
        DATA.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(c, indent=2), encoding="utf-8")
    return c


# ---- reports ----

def refresh():
    c = config()
    info = collect.report(c["name"])
    info["gear"] = [{"name": g["name"], "online": collect.ping(g["host"])} for g in c["gear"]]
    info["version"] = VERSION
    latest.clear()
    latest.update(info)


def fetch(device):
    """Ask another computer running Help Agent for its report."""
    url = device["url"].rstrip("/")
    try:
        req = urllib.request.Request(url + "/api/status", headers={"X-Help-Key": device["key"]})
        with NO_PROXY.open(req, timeout=5) as r:
            info = json.load(r)
        if "checked" not in info:
            raise ValueError("not ready")
        last_seen[url] = info
        (DATA / "last-seen.json").write_text(json.dumps(last_seen))
        online = True
    except Exception:
        info, online = last_seen.get(url, {}), False
    return dict(info, name=device["name"], online=online, ssh=device.get("ssh", ""))


def everything():
    c = config()
    mine = dict(latest, online=True, this=True) if latest else {"name": "This computer", "online": True, "this": True}
    return {"version": VERSION, "computers": [mine] + [fetch(d) for d in c["devices"]]}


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
    with update_lock:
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
    for s in servers:
        s.server_close()
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    sys.stdout.flush()
    args = command("--background")
    if sys.platform == "win32":
        subprocess.Popen(args, creationflags=subprocess.DETACHED_PROCESS)
        os._exit(0)
    os.execv(sys.executable, args)


def update_and_restart():
    if auto_update() or saved_version("update") > version_of(VERSION):
        time.sleep(1)  # let a waiting request finish
        restart()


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


# ---- web server ----

class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        port = self.server.server_address[1]
        return (self.client_address[0] == "127.0.0.1"
                and self.headers.get("Host") in ("127.0.0.1:%d" % port, "localhost:%d" % port))

    def do_GET(self):
        if self.path == "/api/status":  # for your dashboard, over Tailscale
            if not secrets.compare_digest(self.headers.get("X-Help-Key", "").encode(), config()["key"].encode()):
                return self.reply(403, {"error": "forbidden"})
            return self.reply(200, latest)
        if not self.local():
            return self.reply(403, {"error": "forbidden"})
        if self.path == "/":
            return self.reply(200, (HERE / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/all" and self.headers.get("X-Help") == "1":
            return self.reply(200, everything())
        self.reply(404, {"error": "not found"})

    def do_POST(self):
        # Other websites cannot send this header, so they cannot use this.
        if not self.local() or self.headers.get("X-Help") != "1":
            return self.reply(403, {"error": "forbidden"})
        if self.path != "/api/check":
            return self.reply(404, {"error": "not found"})
        self.reply(200, {})
        threading.Thread(target=update_and_restart, daemon=True).start()

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    # On Windows, reuse would let two copies share one port
    allow_reuse_address = sys.platform != "win32"


def serve(host):
    server = Server((host, PORT), Handler)
    servers.append(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def tailscale_ip():
    for exe in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                r"C:\Program Files\Tailscale\tailscale.exe"):
        out = collect.run([exe, "ip", "-4"], 5)
        if out.startswith("100."):
            return out.split()[0]
    return ""


def background():
    """Keep the report fresh, open to Tailscale once it is up, and look for updates."""
    shared, checked = False, time.time()
    while True:
        try:
            if not shared:
                ip = tailscale_ip()
                if ip:
                    serve(ip)
                    shared = True
            refresh()
        except Exception as e:
            print("Refresh failed:", e)
        if time.time() - checked > 6 * 3600:
            checked = time.time()
            update_and_restart()
        time.sleep(60)


def ask_running_copy():
    """Another copy is already running: have it check for updates."""
    req = urllib.request.Request("http://127.0.0.1:%d/api/check" % PORT, b"", {"X-Help": "1"})
    try:
        NO_PROXY.open(req, timeout=5).close()
    except OSError as e:
        print("Could not reach the running copy:", e)


def running():
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
        return True
    except OSError:
        return False


def open_app(url):
    """Start the background copy if needed, show the page, and exit."""
    if running():
        ask_running_copy()  # so it moves to any newer version
    else:
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        detach = ({"creationflags": subprocess.DETACHED_PROCESS} if sys.platform == "win32"
                  else {"start_new_session": True})
        subprocess.Popen(command("--background"), **detach)
        for _ in range(40):
            if running():
                break
            time.sleep(0.25)
    if not os.environ.get("NO_BROWSER"):
        webbrowser.open(url)


def selftest():
    """Used by the build to check that everything got packaged."""
    import certifi  # noqa: F401
    assert (HERE / "web" / "index.html").is_file()
    assert collect.report()["disk_total_gb"] > 0
    (DATA / "selftest.ok").write_text("ok")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    if "--background" in sys.argv and running():
        return  # the keep-alive task found it already running
    url = "http://127.0.0.1:%d" % PORT
    if auto_update():  # checked on every open, before anything appears
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        sys.stdout.flush()
        args = command(*sys.argv[1:])
        if sys.platform == "win32":
            subprocess.Popen(args, creationflags=subprocess.DETACHED_PROCESS)
            return
        os.execv(sys.executable, args)
    if "--background" not in sys.argv:
        return open_app(url)
    try:
        serve("127.0.0.1")
    except OSError:
        return  # already running
    try:
        last_seen.update(json.loads((DATA / "last-seen.json").read_text()))
    except (OSError, ValueError):
        pass
    config()  # writes the settings file and key on first run
    start_at_login()
    threading.Thread(target=background, daemon=True).start()
    print("Help Agent", VERSION, "running at", url)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
