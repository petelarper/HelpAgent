#!/usr/bin/env python3
"""Help Agent server: collects reports and shows the admin console. Runs behind an HTTPS proxy.

  hub.py serve
  hub.py commands          print the one-line install commands             (sudo)
  hub.py remove NAME       revoke a computer                               (sudo)
  hub.py new-code          replace the enrollment code in those commands   (sudo)
  hub.py gear NAME LABEL HOST   have that computer ping a router, printer...  (sudo)
  hub.py password          set a new admin password, yours or a random one  (sudo)
  hub.py totp [off]        turn on (or off) a sign-in code from an authenticator app  (sudo)
"""
import base64, binascii, contextlib, fcntl, getpass, hashlib, hmac, json, os, re, secrets, select, shutil, signal, socket, struct
import subprocess, sys
import sqlite3, tempfile, termios, threading, time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import auth
import schedule
from history import History
from sftp import SFTP

ETC = Path(os.environ.get("HELPHUB_ETC", "/etc/helpagent"))        # written only by root
STATE = Path(os.environ.get("HELPHUB_STATE", "/var/lib/helpagent"))  # computers and reports
HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("HELPHUB_PORT", "8767"))
FIRST_TUNNEL_PORT = 22001
MAC_SCREEN = "screencapture -x -t png - | base64"
WINDOWS_SCREEN = ("powershell -NoProfile -NonInteractive -Command "
                  "\"Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
                  "$b=[Windows.Forms.SystemInformation]::VirtualScreen; "
                  "$bmp=New-Object Drawing.Bitmap $b.Width,$b.Height; "
                  "$g=[Drawing.Graphics]::FromImage($bmp); "
                  "$g.CopyFromScreen($b.Location,[Drawing.Point]::Empty,$b.Size); "
                  "$m=New-Object IO.MemoryStream; $bmp.Save($m,[Drawing.Imaging.ImageFormat]::Png); "
                  "[Convert]::ToBase64String($m.ToArray())\"")
RAW = "https://raw.githubusercontent.com/petelarper/HelpAgent/main/"
FIXES = {"install_updates": "Install updates requested", "clean_disk": "Empty Trash and temp files requested",
         "clear_print_jobs": "Clear print jobs requested", "restart_printing": "Restart printing requested",
         "install_blender": "Install Blender requested"}
sessions, lockout = auth.Sessions(), auth.Lockout()
_history = None


def history():
    """Opened on first use, so admin commands run as root never create the database."""
    global _history
    if _history is None:
        _history = History(STATE / "history.db")
    return _history


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def read(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write(path, text, mode):
    tmp = path.with_name(path.name + ".%d" % secrets.randbits(32))
    tmp.write_text(text)
    tmp.chmod(mode)
    if os.geteuid() == 0:
        shutil.chown(tmp, "root" if path.parent == ETC else "helpagent", "helpagent")
    tmp.replace(path)


def devices():
    return read(STATE / "devices.json", {})


def save_devices(d):
    write(STATE / "devices.json", json.dumps(d, indent=1), 0o600)


@contextlib.contextmanager
def locked():
    """One change to the device list at a time, from the web or the command line."""
    fd = os.open(STATE, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def setting(name, default=""):
    try:
        return (ETC / name).read_text().strip()
    except OSError:
        return default


def keys():
    """For sshd: what each computer's tunnel key may do. Lines are rebuilt here, never copied."""
    for v in devices().values():
        if not v.get("shell", True):
            continue
        m = re.match(r"ssh-ed25519 [A-Za-z0-9+/=]+", v.get("public", ""))
        if m:
            print('restrict,port-forwarding,permitlisten="localhost:%d",command="/bin/false" %s'
                  % (int(v["port"]), m.group(0)))


def enroll(wanted):
    """Add a computer and return its secret token. A taken name gets a number."""
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "helpagent", "-f", str(key)], check=True)
        private, public = key.read_text(), (Path(tmp) / "key.pub").read_text().strip()
    token = secrets.token_urlsafe(32)
    base = re.sub(r"[^\w .'-]", "", wanted)[:40].strip() or "Computer"
    with locked():
        d = devices()
        if len(d) >= 20:
            raise ValueError("Too many computers. Remove one first.")
        names, name, n = {v["name"] for v in d.values()}, base, 2
        while name in names:
            name, n = "%s %d" % (base, n), n + 1
        used = {v["port"] for v in d.values()}
        port = next(p for p in range(FIRST_TUNNEL_PORT, 23000) if p not in used)
        d[secrets.token_hex(6)] = {"name": name, "token": digest(token), "port": port,
                                   "key": private, "public": public, "gear": []}
        save_devices(d)
    return token


# ---- admin commands ----

def find(d, name):
    for i, v in d.items():
        if v["name"] == name:
            return i
    sys.exit("No computer called %r. Known: %s" % (name, ", ".join(v["name"] for v in d.values()) or "none"))


def install_script(path):
    """What /mac and /win serve: the installer from GitHub, with this server's address and code filled in."""
    url, code = setting("url"), setting("enroll")
    if path == "/mac":
        # braces: a half-downloaded script is a syntax error and runs nothing
        return '{ curl -fsSL %sinstall.sh | bash -s -- %s %s "$@"; }\n' % (RAW, url, code)
    return "$env:HELPAGENT_SERVER='%s'; $env:HELPAGENT_CODE='%s'; irm %sinstall.ps1 | iex\n" % (url, code, RAW)


def install_commands():
    url = setting("url")
    windows = "irm %s/win | iex" % url
    return {"mac": "curl -fsSL %s/mac | bash" % url, "windows": windows,
            "cmd": 'powershell -NoProfile -Command "%s"' % windows}  # the quotes keep cmd off the pipe


def commands_():
    c = install_commands()
    print("Mac (Terminal):\n  %s\n\nWindows (PowerShell as administrator):\n  %s"
          "\n\nWindows (Command Prompt as administrator):\n  %s"
          "\n\nTo install Blender too: end the Mac command with  -s -- --blender  and start the Windows one with"
          "  $env:HELPAGENT_BLENDER=1;" % (c["mac"], c["windows"], c["cmd"]))


def new_code():
    write(ETC / "enroll", secrets.token_urlsafe(18), 0o640)
    commands_()


def remove(name):
    with locked():
        d = devices()
        i = find(d, name)
        del d[i]
        save_devices(d)
    (STATE / (i + ".json")).unlink(missing_ok=True)
    (STATE / (i + ".render")).unlink(missing_ok=True)
    (STATE / (i + ".secret")).unlink(missing_ok=True)
    print("Removed. An open shell connection ends when sshd is restarted.")


def gear(name, label, host):
    with locked():
        d = devices()
        v = d[find(d, name)]
        v["gear"] = [g for g in v["gear"] if g["name"] != label] + [{"name": label, "host": host}]
        save_devices(d)


def password():
    new = ""
    if sys.stdin.isatty():
        new = getpass.getpass("New password, 12+ characters (Enter for a random one): ")
        if new and len(new) < 12:
            sys.exit("Too short. Nothing changed.")
        if new and getpass.getpass("Type it again: ") != new:
            sys.exit("Those don't match. Nothing changed.")
    chosen = bool(new)
    new = new or secrets.token_urlsafe(18)
    write(ETC / "admin", digest(new), 0o640)
    print("Password changed." if chosen else "Admin console sign-in password: " + new)


def totp(arg=""):
    if arg == "off":
        (ETC / "totp").unlink(missing_ok=True)
        return print("Sign-in codes are off. Restart the server: sudo systemctl restart helpagent")
    secret = auth.new_secret()
    write(ETC / "totp", secret, 0o640)
    print("Add this to your authenticator app (or type the key by hand):\n  %s\n  key: %s\n"
          "Sign-in now asks for its 6-digit code." % (auth.otpauth_uri(secret), secret))


# ---- web ----

USER = re.compile(r"[A-Za-z0-9._\\ -]{1,64}")


RENDER_STATES = ("running", "finished", "failed", "waiting", "rendering", "retrying")


def clean_render(b):
    """Progress sent by tools/share_render.py. Only known fields are kept, at a sensible size."""
    def number(v):
        return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 11 else None

    def state(v):
        if v not in RENDER_STATES:
            raise ValueError("bad state")
        return v
    return {"name": str(b["name"])[:80], "folder": str(b.get("folder", ""))[:500], "state": state(b["state"]),
            "total": number(b["total"]) or 0, "done": number(b["done"]) or 0, "eta": number(b.get("eta")),
            "computers": [{"name": str(c["name"])[:80], "state": state(c["state"]), "done": number(c["done"]) or 0,
                           "frames": str(c.get("frames", ""))[:40]} for c in b["computers"][:20]],
            "checked": int(time.time())}


def render_of(i):
    r = read(STATE / (i + ".render"), None)
    if r and r["state"] == "running" and time.time() - r["checked"] > 60:
        r["state"] = "stopped"  # the script reports every few seconds while it runs
    return r


def computers():
    vm = setting("url").split("//")[-1]
    key = setting("key_path")
    identity = "-i %s " % key if re.fullmatch(r"[A-Za-z0-9~/._-]+", key) else ""
    out, plans = [], schedules()
    for i, v in devices().items():
        r = read(STATE / (i + ".json"), {})
        user = str(r.get("user", ""))
        ssh = ""
        if USER.fullmatch(user) and v.get("shell", True):
            ssh = """ssh %s-o ProxyCommand="ssh %s-W %%h:%%p %s@%s" -p %d '%s'@localhost""" % (
                identity, identity, setting("login", "ubuntu"), vm, v["port"], user)
        out.append({"id": i, "name": v["name"], "notes": v.get("notes", ""), "gear": v["gear"],
                    "shell": v.get("shell", True), "screen": v.get("screen", False),
                    "log": v.get("log", []), "ssh": ssh, "port": v["port"], "render": render_of(i), "report": r,
                    "waiting": [c["do"] for c in v.get("pending", [])],
                    "schedules": [p for p in plans if p["device"] == i],
                    "online": time.time() - r.get("checked", 0) < 180})
    return out


def note(v, text):
    v["log"] = ([{"at": int(time.time()), "text": text}] + v.get("log", []))[:20]


def change(body):
    """A button or form in the console."""
    with locked():
        d = devices()
        i = str(body.get("id"))
        v, do = d[i], body.get("do")
        if do == "save":
            name = re.sub(r"[^\w .'-]", "", str(body["name"]))[:40].strip()
            if not name or any(o["name"] == name for k, o in d.items() if k != i):
                raise ValueError("Choose a name that no other computer has.")
            gear_list = [{"name": str(g["name"]).strip()[:40], "host": str(g["host"]).strip()} for g in body["gear"]][:30]
            if not all(g["name"] and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}", g["host"]) for g in gear_list):
                raise ValueError("Each device needs a name and an address such as 192.168.1.1")
            v.update(name=name, notes=str(body.get("notes", ""))[:2000], gear=gear_list, shell=bool(body["shell"]),
                     screen=bool(body.get("screen", False)))
            note(v, "Settings saved")
        elif do in ("message", "restart", "update", "uninstall") or do in FIXES:
            command = {"do": do}
            if do == "message":
                command["text"] = str(body.get("text", "")).strip()[:500]
                if not command["text"]:
                    raise ValueError("Write a message first.")
            if len(v.get("pending", [])) >= 5:
                raise ValueError("Several actions are already waiting for this computer.")
            v.setdefault("pending", []).append(command)
            note(v, dict(FIXES, message="Message: " + command.get("text", ""), restart="Restart requested",
                         update="Update check requested", uninstall="Uninstall requested")[do])
        elif do == "remove":
            del d[i]
            (STATE / (i + ".json")).unlink(missing_ok=True)
            (STATE / ("known_" + i)).unlink(missing_ok=True)
            (STATE / (i + ".render")).unlink(missing_ok=True)
            (STATE / (i + ".secret")).unlink(missing_ok=True)
            history().forget(i)
        else:
            raise ValueError("Unknown action.")
        save_devices(d)
    if do == "remove":
        with locked():
            save_schedules([p for p in schedules() if p["device"] != i])
    if do == "remove" or (do == "save" and not v["shell"]):
        for t in list(terminals.values()):
            if t.device == i:
                t.close()


def schedules():
    return read(STATE / "schedules.json", [])


def save_schedules(plans):
    write(STATE / "schedules.json", json.dumps(plans, indent=1), 0o600)


def change_schedules(body):
    with locked():
        plans = schedules()
        if body.get("do") == "delete":
            plans = [p for p in plans if p["id"] != body.get("id")]
        else:
            if str(body.get("device")) not in devices():
                raise ValueError("That computer is no longer here.")
            plans.append(schedule.validate(body, plans))
        save_schedules(plans)


def queue(i, command, why):
    """Add a button press to a computer's queue. Call inside locked()."""
    d = devices()
    v = d.get(i)
    if not v or len(v.get("pending", [])) >= 5:
        return
    v.setdefault("pending", []).append(command)
    note(v, why)
    save_devices(d)


def tick(now=None):
    """Once a minute: fire due schedules, and mark silent computers offline in the history."""
    now = time.time() if now is None else now
    with locked():
        plans = schedules()
        uptime = {i: read(STATE / (i + ".json"), {}).get("uptime_days") for i in devices()}
        fired = schedule.due(plans, time.localtime(now), {p["id"]: p.get("last_run") for p in plans if p.get("last_run")},
                             {i: u for i, u in uptime.items() if isinstance(u, int)})
        for p in fired:
            command = {"do": p["do"]}
            if p["do"] == "message":
                command["text"] = p["text"]
            queue(p["device"], command, "Scheduled: " + p["do"].replace("_", " "))
            p["last_run"] = int(now)
        if fired:
            save_schedules(plans)
    for i in devices():
        if now - read(STATE / (i + ".json"), {}).get("checked", 0) >= 180:
            history().mark_offline(i, now)


def ticker():
    pruned = 0
    while True:
        time.sleep(60 - time.time() % 60 + 1)  # just after each minute starts
        try:
            tick()
            if time.time() - pruned > 86400:
                history().prune()
                pruned = time.time()
        except Exception as e:  # keep the loop alive; the next minute tries again
            print("tick failed:", e, file=sys.stderr)


def saved_commands():
    return read(STATE / "commands.json", [])


def change_commands(body):
    with locked():
        saved = saved_commands()
        if body.get("do") == "delete":
            saved = [c for c in saved if c["id"] != body.get("id")]
        else:
            name, command = str(body["name"]).strip()[:60], str(body["command"]).strip()[:4000]
            if not name or not command:
                raise ValueError("A saved command needs a name and a command.")
            if len(saved) >= 100:
                raise ValueError("Delete a saved command first.")
            saved.append({"id": secrets.token_hex(6), "name": name, "command": command})
        write(STATE / "commands.json", json.dumps(saved, indent=1), 0o600)


def file_action(body):
    with terminals[body["sid"]].files() as files:
        do, path = body["do"], str(body.get("path") or ".")
        if do == "list":
            path = files.realpath(path)
            return {"path": path, "files": files.listdir(path)}
        if do == "delete":
            files.remove(path)
        elif do == "rmdir":
            files.rmdir(path)
        elif do == "mkdir":
            files.mkdir(path)
        elif do == "rename":
            files.rename(path, str(body["to"]))
        else:
            raise ValueError("Unknown action.")
        return {}


# ---- browser terminal: ssh from this server into a computer ----

terminals = {}


class Terminal:
    def __init__(self, i, cols, rows):
        v = devices()[i]
        user = str(read(STATE / (i + ".json"), {}).get("user", ""))
        key = STATE / "console_key"
        if not v.get("shell", True):
            raise ValueError("Shell access is turned off for this computer.")
        if not key.exists():
            raise ValueError("The console has no SSH key yet. Run server/setup.sh in a terminal.")
        if not USER.fullmatch(user):
            raise ValueError("This computer has not reported in yet.")
        if sum(not t.closed for t in list(terminals.values())) >= 4:
            raise ValueError("Too many terminals are open.")
        os_name = str(read(STATE / (i + ".json"), {}).get("os", ""))
        self.screen_cmd = None
        if v.get("screen", False):
            self.screen_cmd = (WINDOWS_SCREEN if "windows" in os_name.lower() else
                               MAC_SCREEN if "mac" in os_name.lower() else None)
        self.device, self.data, self.closed, self.seen = i, b"", False, time.time()
        self.changed = threading.Condition()
        self.fd, child = os.openpty()
        self.resize(cols, rows)
        self.socket = STATE / ("cm_" + secrets.token_hex(4))
        self.target = ["-p", str(int(v["port"])), "-l", user, "localhost"]
        args = ["setsid", "-c", "ssh", "-o", "ControlMaster=yes", "-o", 'ControlPath="%s"' % self.socket, "-F", "/dev/null", "-i", str(key), "-o", "IdentitiesOnly=yes",
                "-o", 'UserKnownHostsFile="%s"' % (STATE / ("known_" + i)), "-o", "StrictHostKeyChecking=accept-new",
                "-o", "PreferredAuthentications=publickey"] + self.target
        self.proc = subprocess.Popen(args, stdin=child, stdout=child, stderr=child,
                                     env={"TERM": "xterm-256color", "PATH": os.environ.get("PATH", os.defpath)})
        os.close(child)
        threading.Thread(target=self.pump, daemon=True).start()

    def screenshot(self):
        """A single view-only image of the screen, not a remote-control session."""
        if not self.screen_cmd:
            raise ValueError("Turn on screen access for this computer in its settings first.")
        if self.closed or not self.socket.exists():
            raise ValueError("Open a shell and enter your passphrase first.")
        args = ["ssh", "-F", "/dev/null", "-o", 'ControlPath="%s"' % self.socket, "-o", "ControlMaster=no",
                "-o", "BatchMode=yes"] + self.target + [self.screen_cmd]
        r = subprocess.run(args, capture_output=True, timeout=20)
        if r.returncode != 0 or not r.stdout:
            raise ValueError("Could not capture the screen.")
        try:
            return base64.b64decode(r.stdout, validate=False)
        except (binascii.Error, ValueError):
            raise ValueError("The computer sent something that was not an image.")

    def controllable(self):
        """Live control: a Mac, with screen access still on, over a shell that is still open."""
        return (not self.closed and self.socket.exists() and self.screen_cmd == MAC_SCREEN
                and devices().get(self.device, {}).get("screen", False))

    def vnc(self):
        """A pipe to the computer's own Screen Sharing, through this terminal's connection."""
        return subprocess.Popen(["ssh", "-F", "/dev/null", "-o", 'ControlPath="%s"' % self.socket, "-o", "ControlMaster=no",
                                 "-o", "BatchMode=yes", "-W", "localhost:5900"] + self.target,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def mac_password(self):
        """The stored account password, only for a shell whose key passphrase has been entered."""
        if not self.controllable():
            raise ValueError("Open a shell on a Mac with screen view on first.")
        return read(STATE / (self.device + ".secret"), {}).get("mac_password", "")

    def files(self):
        """File access reuses this terminal's connection, so it works only after your passphrase."""
        if self.closed or not self.socket.exists():
            raise ValueError("Open a shell and enter your passphrase first.")
        return SFTP(["ssh", "-F", "/dev/null", "-o", 'ControlPath="%s"' % self.socket, "-o", "ControlMaster=no",
                     "-o", "BatchMode=yes", "-s"] + self.target + ["sftp"])

    def pump(self):
        while True:
            try:
                chunk = os.read(self.fd, 4096)
            except OSError:
                chunk = b""
            with self.changed:
                while len(self.data) > 500000 and not self.closed:
                    self.changed.wait(1)
                self.data += chunk
                self.closed = self.closed or not chunk
                self.changed.notify_all()
            if not chunk:
                return

    def take(self, wait=20):
        with self.changed:
            self.seen = time.time()
            self.changed.wait_for(lambda: self.data or self.closed, wait)
            out, self.data = self.data, b""
            self.seen = time.time()
            self.changed.notify_all()
            return out, self.closed

    def resize(self, cols, rows):
        size = struct.pack("HHHH", max(5, min(int(rows), 200)), max(20, min(int(cols), 500)), 0, 0)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, size)

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify_all()
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.proc.pid, signal.SIGKILL)
        self.socket.unlink(missing_ok=True)


# ---- live screen control: a WebSocket in the browser, piped to the computer's Screen Sharing ----

def ws_frame(op, data):
    n = len(data)
    size = (bytes([n]) if n < 126 else b"\x7e" + n.to_bytes(2, "big") if n < 65536
            else b"\x7f" + n.to_bytes(8, "big"))
    return bytes([128 | op]) + size + data


def ws_read(f):
    """One message from the browser as (opcode, data). A dropped connection reads as a close."""
    head = f.read(2)
    if len(head) < 2:
        return 8, b""
    n = head[1] & 127
    if n >= 126:
        n = int.from_bytes(f.read(2 if n == 126 else 8), "big")
    if not head[1] & 128 or n > 1 << 20:
        raise ValueError("bad frame")
    mask, data = f.read(4), f.read(n)
    if len(mask) < 4 or len(data) < n:
        return 8, b""
    key = (mask * (n // 4 + 1))[:n]
    return head[0] & 15, (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(n, "big")


def relay(conn, rfile, pipe, allowed):
    """Copy both ways until either end closes, or allowed() says to stop."""
    lock = threading.Lock()

    def send(op, data):
        with lock:
            conn.sendall(ws_frame(op, data))

    def outward():
        checked = 0
        with contextlib.suppress(OSError):
            while True:
                if time.time() - checked >= 2:
                    if not allowed():
                        break
                    checked = time.time()
                if select.select([pipe.stdout], [], [], 2)[0]:
                    data = os.read(pipe.stdout.fileno(), 65536)
                    if not data:
                        break
                    send(2, data)
            send(8, b"")
        with contextlib.suppress(OSError):
            conn.shutdown(socket.SHUT_RDWR)  # ends the read below

    thread = threading.Thread(target=outward, daemon=True)
    thread.start()
    try:
        while True:
            op, data = ws_read(rfile)
            if op == 8:
                break
            if op == 9:
                send(10, data)
            elif op in (0, 1, 2):
                pipe.stdin.write(data)
                pipe.stdin.flush()
    except (OSError, ValueError):
        pass
    finally:
        pipe.kill()
        thread.join()
        with contextlib.suppress(OSError):
            pipe.stdin.close()
        pipe.stdout.close()
        pipe.wait()


def sweep_orphans():
    """Kill any browser-terminal SSH processes a past restart of this service left running."""
    for f in STATE.glob("cm_*"):
        subprocess.run(["fuser", "-k", "-TERM", str(f)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        f.unlink(missing_ok=True)


def reap():
    """End terminals whose browser tab has gone away."""
    while True:
        time.sleep(10)
        for sid, t in list(terminals.items()):
            if time.time() - t.seen > 60:
                t.close()
                t.proc.wait()
                os.close(t.fd)
                terminals.pop(sid, None)


STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/xterm.js": ("xterm.js", "text/javascript"),
          "/addon-fit.js": ("addon-fit.js", "text/javascript"),
          "/xterm.css": ("xterm.css", "text/css")}
PUBLIC = {"/login": ("login.html", "text/html; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/login.js": ("login.js", "text/javascript; charset=utf-8")}
CSP = "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def reply(self, code, body, kind="application/json", extra=()):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        with contextlib.suppress(ConnectionError):  # the browser tab went away
            self.wfile.write(data)

    def device(self):
        """Which computer is calling. It can only ever reach its own record."""
        kind, _, token = self.headers.get("Authorization", "").partition(" ")
        if kind == "Bearer":
            h = digest(token)
            for i, v in devices().items():
                if hmac.compare_digest(h, v["token"]):
                    return i, v
        return None, None

    def token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:  # a malformed cookie header
            return ""
        return cookie["ha_session"].value if "ha_session" in cookie else ""

    def admin(self):
        """Signed in through /login: a session cookie, never a password on every request."""
        token = self.token()
        return bool(token) and sessions.check(token)

    def client(self):
        """The visitor's address, as the HTTPS proxy in front of this server saw it."""
        real = self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For", "").split(",")[-1]
        return real.strip() or self.client_address[0]

    def login(self):
        ip = self.client()
        if self.headers.get("X-Help") != "1":
            return self.reply(403, {"error": "forbidden"})
        if lockout.blocked(ip):
            return self.reply(429, {"error": "Too many tries. Wait 15 minutes and try again."})
        try:
            body = self.body()
            pw, code = str(body.get("password", "")), str(body.get("code", "")).replace(" ", "")
            ok = hmac.compare_digest(digest(pw), (ETC / "admin").read_text().strip())
            secret = setting("totp")
            ok = ok and (not secret or auth.totp_ok(secret, code))
        except (ValueError, OSError, AttributeError):
            ok = False
        if not ok:
            lockout.failed(ip)
            return self.reply(401, {"error": "That password or code is not right."})
        lockout.succeeded(ip)
        self.reply(200, {}, extra=[("Set-Cookie", "ha_session=%s; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=43200"
                                    % sessions.create())])

    def vnc(self, sid):
        t, token = terminals.get(sid), self.token()
        key = self.headers.get("Sec-WebSocket-Key", "")
        # any website can open a WebSocket, sometimes with your cookie, so check which page is asking
        if not key or self.headers.get("Origin") != setting("url"):
            return self.reply(403, {"error": "forbidden"})
        if not t or not t.controllable():
            return self.reply(409, {"error": "Open a shell on a Mac with screen view on first."})
        pipe = t.vnc()
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        self.protocol_version, self.close_connection = "HTTP/1.1", True
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept.decode())
        self.end_headers()
        self.connection.settimeout(None)  # a still screen sends nothing for a long time
        relay(self.connection, self.rfile, pipe, lambda: t.controllable() and sessions.check(token))

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in ("/api/tunnel", "/api/keys"):
            i, v = self.device()
            if not i:
                return self.reply(403, {"error": "forbidden"})
            if url.path == "/api/keys":
                return self.reply(200, {"admin_keys": setting("admin_keys")})
            if not v.get("shell", True):
                return self.reply(409, {"error": "shell access is off"})
            return self.reply(200, {"port": v["port"], "key": v["key"], "host_key": setting("host_key"),
                                    "ssh_port": int(os.environ.get("HELPHUB_SSH_PORT", "22"))})
        if url.path in ("/mac", "/win"):  # no sign-in: a new computer has nothing to sign in with
            return self.reply(200, install_script(url.path).encode(), "text/plain; charset=utf-8")
        if url.path in PUBLIC:
            name, kind = PUBLIC[url.path]
            return self.reply(200, (HERE / name).read_bytes(), kind, [("Content-Security-Policy", CSP)])
        if not self.admin():
            if url.path == "/":
                return self.reply(302, b"", "text/plain", [("Location", "/login")])
            return self.reply(401, {"error": "Sign in again."})
        if url.path in STATIC:
            name, kind = STATIC[url.path]
            return self.reply(200, (HERE / name).read_bytes(), kind, [("Content-Security-Policy", CSP)])
        if url.path.startswith("/novnc/"):  # the VNC viewer library, unpacked by setup.sh
            f = (HERE / url.path[1:]).resolve()
            if f.suffix == ".js" and (HERE / "novnc").resolve() in f.parents and f.is_file():
                return self.reply(200, f.read_bytes(), "text/javascript", [("Content-Security-Policy", CSP)])
        if url.path == "/api/vnc":
            return self.vnc(parse_qs(url.query).get("sid", [""])[0])
        if url.path == "/api/all":
            return self.reply(200, {"computers": computers(), "install": install_commands(),
                                    "commands": saved_commands(), "key": setting("key_path"),
                                    "via": "%s@%s" % (setting("login", "ubuntu"), setting("url").split("//")[-1])})
        if url.path == "/api/history" and self.headers.get("X-Help") == "1":
            i = parse_qs(url.query).get("id", [""])[0]
            if i not in devices():
                return self.reply(404, {"error": "not found"})
            return self.reply(200, {"series": history().series(i), "events": history().events(i)})
        if url.path == "/api/screen" and self.headers.get("X-Help") == "1":
            t = terminals.get(parse_qs(url.query).get("sid", [""])[0])
            if not t:
                return self.reply(409, {"error": "Open a shell and enter your passphrase first."})
            try:
                return self.reply(200, t.screenshot(), "image/png")
            except ValueError as e:
                return self.reply(409, {"error": str(e)})
        if url.path == "/api/vnc-password" and self.headers.get("X-Help") == "1":
            t = terminals.get(parse_qs(url.query).get("sid", [""])[0])
            try:
                return self.reply(200, {"password": t.mac_password() if t else ""})
            except ValueError as e:
                return self.reply(409, {"error": str(e)})
        if url.path == "/api/term/read" and self.headers.get("X-Help") == "1":
            t = terminals.get(parse_qs(url.query).get("sid", [""])[0])
            if not t:
                return self.reply(200, {"data": "", "closed": True})
            data, closed = t.take()
            return self.reply(200, {"data": base64.b64encode(data).decode(), "closed": closed})
        self.reply(404, {"error": "not found"})

    def console_post(self, path):
        # other websites cannot send this header, so they cannot press buttons with your sign-in
        if not self.admin() or self.headers.get("X-Help") != "1":
            return self.reply(403, {"error": "forbidden"})
        try:
            if urlsplit(path).path == "/api/files/upload":
                return self.upload(parse_qs(urlsplit(path).query))
            body = self.body()
            if path == "/api/commands":
                change_commands(body)
                return self.reply(200, {})
            if path == "/api/schedule":
                change_schedules(body)
                return self.reply(200, {})
            if path == "/api/logout":
                sessions.drop(self.token())
                return self.reply(200, {}, extra=[("Set-Cookie", "ha_session=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0")])
            if path == "/api/files":
                return self.reply(200, file_action(body))
            if path == "/api/files/download":
                return self.download(body)
            if path == "/api/device":
                change(body)
                return self.reply(200, {})
            if path == "/api/term/open":
                sid = secrets.token_urlsafe(18)
                terminals[sid] = Terminal(str(body["id"]), body["cols"], body["rows"])
                return self.reply(200, {"sid": sid})
            t = terminals[body["sid"]]
            if path == "/api/term/write":
                os.write(t.fd, str(body["data"]).encode())
            elif path == "/api/term/resize":
                t.resize(body["cols"], body["rows"])
            elif path == "/api/term/close":
                t.close()
            else:
                return self.reply(404, {"error": "not found"})
            self.reply(200, {})
        except (KeyError, ValueError, TypeError, AttributeError, OSError) as e:
            message = str(e) if isinstance(e, ValueError) else "That did not work. Reload the page."
            self.reply(400, {"error": message})

    def upload(self, query):
        length = int(self.headers.get("Content-Length", -1))
        if not 0 <= length <= 200 * 1024 * 1024:
            raise ValueError("Files up to 200 MB can be uploaded.")
        with terminals[query["sid"][0]].files() as files:
            files.write(query["path"][0], self.rfile, length)
        self.reply(200, {})

    def download(self, body):
        with terminals[body["sid"]].files() as files:
            chunks = files.read(str(body["path"]))
            first = next(chunks, b"")  # errors such as "permission denied" show up here
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", "attachment")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            with contextlib.suppress(ConnectionError, ValueError):
                self.wfile.write(first)
                for chunk in chunks:
                    self.wfile.write(chunk)

    def body(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 65536:
            raise ValueError("bad length")
        return json.loads(self.rfile.read(length))

    def do_POST(self):
        if self.path == "/api/enroll":
            kind, _, code = self.headers.get("Authorization", "").partition(" ")
            want = setting("enroll")
            if kind != "Bearer" or not want or not hmac.compare_digest(code.encode(), want.encode()):
                return self.reply(403, {"error": "forbidden"})
            try:
                token = enroll(str(self.body().get("name", "")))
            except (ValueError, AttributeError, TypeError):
                return self.reply(400, {"error": "could not add this computer"})
            return self.reply(200, {"token": token, "admin_keys": setting("admin_keys")})
        if self.path == "/api/login":
            return self.login()
        if self.path.startswith(("/api/device", "/api/term/", "/api/files", "/api/commands", "/api/schedule", "/api/logout")):
            return self.console_post(self.path)
        i, v = self.device()
        if i and self.path == "/api/uninstalled":
            change({"id": i, "do": "remove"})  # its token only reaches its own record
            return self.reply(200, {})
        if i and self.path == "/api/render":
            try:
                write(STATE / (i + ".render"), json.dumps(clean_render(self.body())), 0o600)
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, {"error": "bad progress"})
            return self.reply(200, {})
        if i and self.path == "/api/secret":
            # Sent once by install.sh: the account password, so Control screen can sign in on its own.
            try:
                write(STATE / (i + ".secret"), json.dumps({"mac_password": str(self.body()["password"])[:200]}), 0o600)
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, {"error": "bad secret"})
            return self.reply(200, {})
        if not i or self.path != "/api/report":
            return self.reply(403, {"error": "forbidden"})
        try:
            r = self.body()
            r["checked"] = int(time.time())  # the server's clock, not the computer's
            write(STATE / (i + ".json"), json.dumps(r), 0o600)
            try:
                history().record(i, r)
            except sqlite3.Error as e:  # the report itself is saved; only the history missed it
                print("history failed:", e, file=sys.stderr)
        except (ValueError, TypeError, AttributeError):
            return self.reply(400, {"error": "bad report"})
        with locked():
            d = devices()
            v = d.get(i)
            if not v:
                return self.reply(403, {"error": "forbidden"})
            waiting = v.pop("pending", [])
            if waiting:
                note(v, "Sent to the computer: " + ", ".join(c["do"] for c in waiting))
                save_devices(d)
        self.reply(200, {"gear": v["gear"], "shell": v.get("shell", True), "commands": waiting})

    def log_message(self, *args):
        pass


def main():
    commands = {"commands": commands_, "new-code": new_code, "remove": remove, "gear": gear,
                "password": password, "keys": keys, "totp": totp}
    if sys.argv[1:2] == ["serve"]:
        sweep_orphans()
        threading.Thread(target=reap, daemon=True).start()
        threading.Thread(target=ticker, daemon=True).start()
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    elif len(sys.argv) > 1 and sys.argv[1] in commands:
        commands[sys.argv[1]](*sys.argv[2:])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
