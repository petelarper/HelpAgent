#!/usr/bin/env python3
"""Help Agent server: collects reports and shows the admin console. Runs behind an HTTPS proxy.

  hub.py serve
  hub.py add NAME          add a computer and print its install commands   (sudo)
  hub.py remove NAME       revoke a computer                               (sudo)
  hub.py gear NAME LABEL HOST   have that computer ping a router, printer...  (sudo)
  hub.py password          set a new admin password                        (sudo)
"""
import base64, hashlib, hmac, json, os, re, secrets, shutil, subprocess, sys, tempfile, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ETC = Path(os.environ.get("HELPHUB_ETC", "/etc/helpagent"))        # written only by root
STATE = Path(os.environ.get("HELPHUB_STATE", "/var/lib/helpagent"))  # reports
HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("HELPHUB_PORT", "8767"))
FIRST_TUNNEL_PORT = 22001
RAW = "https://raw.githubusercontent.com/petelarper/HelpAgent/main/"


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
    if path.parent == ETC and os.geteuid() == 0:
        shutil.chown(tmp, "root", "root" if path.name == "authorized_keys" else "helpagent")
    tmp.replace(path)


def devices():
    return read(ETC / "devices.json", {})


def save_devices(d):
    write(ETC / "devices.json", json.dumps(d, indent=1), 0o640)
    keys = ['restrict,port-forwarding,permitlisten="localhost:%d",command="/bin/false" %s\n'
            % (v["port"], v["public"]) for v in d.values()]
    write(ETC / "authorized_keys", "".join(keys), 0o644)


# ---- admin commands ----

def find(d, name):
    for i, v in d.items():
        if v["name"] == name:
            return i
    sys.exit("No computer called %r. Known: %s" % (name, ", ".join(v["name"] for v in d.values()) or "none"))


def add(name):
    d = devices()
    if any(v["name"] == name for v in d.values()):
        sys.exit("That name is taken.")
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "helpagent", "-f", str(key)], check=True)
        private, public = key.read_text(), (Path(tmp) / "key.pub").read_text().strip()
    token = secrets.token_urlsafe(32)
    used = {v["port"] for v in d.values()}
    port = next(p for p in range(FIRST_TUNNEL_PORT, 23000) if p not in used)
    d[secrets.token_hex(6)] = {"name": name, "token": digest(token), "port": port,
                               "key": private, "public": public, "gear": []}
    save_devices(d)
    url = (ETC / "url").read_text().strip()
    print("\nRun ONE of these on %s. It contains that computer's secret token.\n" % name)
    print("Mac:\n  curl -fsSL %sinstall.sh | bash -s -- %s %s\n" % (RAW, url, token))
    print("Windows (PowerShell):\n  $env:HELPAGENT_SERVER='%s'; $env:HELPAGENT_TOKEN='%s'; irm %sinstall.ps1 | iex\n"
          % (url, token, RAW))


def remove(name):
    d = devices()
    i = find(d, name)
    del d[i]
    save_devices(d)
    (STATE / (i + ".json")).unlink(missing_ok=True)
    print("Removed. An open shell connection ends when sshd is restarted.")


def gear(name, label, host):
    d = devices()
    v = d[find(d, name)]
    v["gear"] = [g for g in v["gear"] if g["name"] != label] + [{"name": label, "host": host}]
    save_devices(d)


def password():
    new = secrets.token_urlsafe(18)
    write(ETC / "admin", digest(new), 0o640)
    print("Admin console sign-in:  user admin   password", new)


# ---- web ----

def computers():
    url = (ETC / "url").read_text().strip() if (ETC / "url").exists() else ""
    vm = url.split("//")[-1]
    out = []
    for i, v in devices().items():
        r = read(STATE / (i + ".json"), {})
        user = r.get("user", "")
        ssh = ""
        if re.fullmatch(r"[A-Za-z0-9._\\ -]{1,64}", user):
            ssh = "ssh -J YOUR_VM_LOGIN@%s -p %d '%s'@localhost" % (vm, v["port"], user)
        out.append(dict(r, name=v["name"], online=time.time() - r.get("checked", 0) < 180, ssh=ssh))
    return out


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

    def admin(self):
        kind, _, value = self.headers.get("Authorization", "").partition(" ")
        try:
            user, _, pw = base64.b64decode(value).decode().partition(":")
            return kind == "Basic" and user == "admin" and hmac.compare_digest(
                digest(pw), (ETC / "admin").read_text().strip())
        except (ValueError, OSError):
            return False

    def do_GET(self):
        if self.path == "/api/tunnel":
            i, v = self.device()
            if not i:
                return self.reply(403, {"error": "forbidden"})
            return self.reply(200, {"port": v["port"], "key": v["key"],
                                    "host_key": (ETC / "host_key").read_text().strip(),
                                    "ssh_port": int(os.environ.get("HELPHUB_SSH_PORT", "22"))})
        if self.path not in ("/", "/api/all"):
            return self.reply(404, {"error": "not found"})
        if not self.admin():
            return self.reply(401, {"error": "sign in"}, extra=[("WWW-Authenticate", 'Basic realm="Help Agent"')])
        if self.path == "/":
            return self.reply(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        self.reply(200, {"computers": computers()})

    def do_POST(self):
        i, v = self.device()
        if not i or self.path != "/api/report":
            return self.reply(403, {"error": "forbidden"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 65536:
                raise ValueError
            r = json.loads(self.rfile.read(length))
            r["checked"] = int(time.time())  # the server's clock, not the computer's
            write(STATE / (i + ".json"), json.dumps(r), 0o600)
        except (ValueError, TypeError):
            return self.reply(400, {"error": "bad report"})
        self.reply(200, {"gear": v["gear"]})

    def log_message(self, *args):
        pass


def main():
    commands = {"add": add, "remove": remove, "gear": gear, "password": password}
    if sys.argv[1:2] == ["serve"]:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    elif len(sys.argv) > 1 and sys.argv[1] in commands:
        commands[sys.argv[1]](*sys.argv[2:])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
