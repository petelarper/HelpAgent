#!/usr/bin/env python3
"""Share a Blender render between this Mac and your other computers over SSH.

The Render page of the console writes this command for you. Run it from the project folder, on your own Mac. It is not
part of the agent and is never sent out as an update.

  share_render.py --on here,desk --frames 0:360 --out frames --sync film/*.py assets -- BLENDER ARGUMENTS

--on      "here" is this Mac. NAME=USER:PORT is a computer in the console, reached through --via LOGIN@SERVER.
          A plain NAME is a host that "ssh NAME" already reaches, such as one on your own network
--frames  from:to, "to" not included. Split into --chunk frames each, or list your own: 0:72,72:120
--sync    files the other computers need, relative to the project folder
In the Blender arguments, {out} {from} {to} {last} are filled in for each chunk ({last} is to - 1).

A quicker computer takes more chunks. A failed chunk goes to another computer. Run the same command to carry on after a stop.
"""
import argparse, atexit, hashlib, os, re, shlex, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

REMOTE = "helpagent-render"  # in the home folder of the other computer
FIND = 'B=/Applications/Blender.app/Contents/MacOS/Blender; [ -x "$B" ] || B=blender; '
SSH = ["ssh"]  # gets "-F file" when the console's computers are used
RUNNING, STOPPING = set(), threading.Event()
DROPPED = 255  # what ssh returns when the connection fails


def chunks(text, size):
    out = []
    parts = text.split(",")
    for part in parts:
        a, b = (int(n) for n in part.split(":"))
        if not 0 <= a < b or size < 1:
            raise ValueError("Frames must look like 0:360, and a chunk needs at least 1 frame.")
        out += [(a, b)] if len(parts) > 1 else [(n, min(n + size, b)) for n in range(a, b, size)]
    if any(nxt[0] < prev[1] for prev, nxt in zip(sorted(out), sorted(out)[1:])):
        raise ValueError("Those frame ranges overlap.")
    return out


def connect(specs, via, key):
    """Write an SSH config for NAME=USER:PORT computers. Returns the names."""
    names, text = [], ""
    for spec in specs:
        name, eq, where = spec.partition("=")
        names.append(name)
        if not eq:
            continue
        user, _, port = where.rpartition(":")
        if not (re.fullmatch(r"[A-Za-z0-9._-]+", name) and re.fullmatch(r"[A-Za-z0-9._ -]+", user) and port.isdigit()):
            raise ValueError("A computer from the console looks like NAME=USER:PORT.")
        if not re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+", via or "") or not re.fullmatch(r"[A-Za-z0-9~/._-]*", key):
            raise ValueError("Those computers need --via LOGIN@SERVER.")
        ident = "-i %s " % key if key else ""
        text += ('Host %s\n  HostName localhost\n  Port %s\n  User "%s"\n  StrictHostKeyChecking accept-new\n%s'
                 "  ProxyCommand ssh %s-W %%h:%%p %s\n" % (name, port, user, "  IdentityFile %s\n" % key if key else "", ident, via))
    if text:
        fd, path = tempfile.mkstemp(prefix="share_render_", dir="/tmp")  # rsync needs a path without spaces
        atexit.register(os.unlink, path)
        with os.fdopen(fd, "w") as f:
            f.write(text + "Match all\n  Include ~/.ssh/config\n")
        SSH[1:] = ["-F", path]
    return names


def stop_all():
    """Stop every render this script started. Each has its own process group, so Blender stops with its shell."""
    STOPPING.set()
    for p in list(RUNNING):
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def shell(host, script):
    """Run a script here or on another computer. -tt makes a dropped connection stop Blender there too."""
    args = ["sh", "-c", script] if host == "here" else [
        *SSH, "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=4", "--", host, "sh -c " + shlex.quote(script)]
    if STOPPING.is_set():
        raise RuntimeError("stopping")
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, errors="replace", start_new_session=True)
    RUNNING.add(p)
    try:
        text = p.communicate()[0]
        return subprocess.CompletedProcess(args, p.returncode, text)
    finally:
        RUNNING.discard(p)


def rsync(*args):
    r = subprocess.run(["rsync", "-a", "-e", " ".join(SSH) + " -o BatchMode=yes -o ConnectTimeout=20", *args],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("copying failed: " + r.stderr.strip()[-500:])


def blender_command(args, a, b):
    """{out} becomes "$OUT", which the script sets on the computer that runs it."""
    out = []
    for arg in args:
        for name, value in (("{from}", a), ("{to}", b), ("{last}", b - 1)):
            arg = arg.replace(name, str(value))
        out.append('"$OUT"'.join(shlex.quote(piece) if piece else "" for piece in arg.split("{out}")) or "''")
    return " ".join(out)


def render(host, folder, args, a, b, part):
    """Render one chunk and put its files in part, which only exists once the chunk is complete."""
    where = str(part) + ".tmp" if host == "here" else "%s/.share/%d-%d" % (folder, a, b)
    base = "" if host == "here" else "cd %s && " % shlex.quote(folder)
    target = shlex.quote(where) if host == "here" else '"$PWD"/' + shlex.quote(".share/%d-%d" % (a, b))
    r = shell(host, base + "OUT=" + target + ' && rm -rf "$OUT" && mkdir -p "$OUT" && ' + "{ " + FIND +
              'C=; command -v caffeinate >/dev/null && C="caffeinate -i"; $C "$B" ' + blender_command(args, a, b) +
              ' > "$OUT.log" 2>&1 || { code=$?; tail -n 15 "$OUT.log"; exit $code; }; tail -n 15 "$OUT.log"; }')
    if r.returncode == DROPPED and host != "here":
        raise ConnectionError(r.stdout.strip()[-500:] or "connection lost")
    if r.returncode:
        raise RuntimeError(r.stdout.strip()[-1500:])
    tmp = Path(str(part) + ".tmp")
    if host != "here":
        shutil.rmtree(tmp, ignore_errors=True)
        rsync("%s:%s/" % (host, where), str(tmp) + "/")
        shell(host, "rm -rf " + shlex.quote(where))
    sizes = [f.stat().st_size for f in tmp.rglob("*") if f.is_file()]
    if len(sizes) < b - a or 0 in sizes:  # Blender can exit normally after a script error
        raise RuntimeError("expected %d frames, got %d files%s. Blender said:\n%s" % (
            b - a, len(sizes), ", some empty" if 0 in sizes else "", r.stdout.strip()[-1500:]))
    tmp.rename(part)


def share(hosts, todo, work, pause=90, tell=lambda host, state, chunk: None):
    """Each computer takes the next chunk until none are left. Returns the chunks nobody could finish."""
    todo, busy, ready = list(todo), [0], threading.Condition()

    def worker(host):
        failures = 0
        while failures < 2:  # twice in a row, and this computer is out
            with ready:
                while not todo and busy[0]:
                    ready.wait()  # a chunk may come back if another computer fails
                if not todo:
                    return
                chunk = todo.pop(0)
                busy[0] += 1
            start, error = time.time(), None
            tell(host, "rendering", chunk)
            try:
                work(host, chunk)
            except Exception as e:
                error = e
            with ready:
                busy[0] -= 1
                if error:
                    todo.insert(0, chunk)
                ready.notify_all()
            if error and STOPPING.is_set():
                return
            if error:
                failures += 1
                tell(host, "retrying" if failures < 2 else "failed", chunk)
                print("%s: frames %d:%d failed: %s" % (host, *chunk, error), file=sys.stderr, flush=True)
                if isinstance(error, ConnectionError) and failures < 2:
                    time.sleep(pause)  # the agent reopens a dropped tunnel within a minute or so
            else:
                failures = 0
                tell(host, "done", chunk)
                print("%s: frames %d:%d done in %.0f s" % (host, *chunk, time.time() - start), flush=True)
        print("%s: failed twice in a row, not using it again" % host, file=sys.stderr, flush=True)

    threads = [threading.Thread(target=worker, args=(h,), daemon=True) for h in hosts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return todo


class Progress:
    """Shows this render in the console, using the Help Agent identity of this Mac. The render never waits for it."""

    def __init__(self, name, folder, hosts, total, finished):
        self.lock, self.start, self.before, self.quiet = threading.Lock(), time.time(), finished, False
        self.data = {"name": name, "folder": folder, "state": "running", "total": total, "done": finished, "eta": None,
                     "computers": [{"name": h, "state": "waiting", "done": 0, "frames": ""} for h in hosts]}
        self.over = threading.Event()
        threading.Thread(target=self.loop, daemon=True).start()

    def tell(self, host, state, chunk):
        with self.lock:
            c = next(c for c in self.data["computers"] if c["name"] == host)
            c.update(state="waiting" if state == "done" else state, frames="" if state == "done" else "%d-%d" % (chunk[0], chunk[1] - 1))
            if state == "done":
                c["done"] += chunk[1] - chunk[0]
                self.data["done"] += chunk[1] - chunk[0]
                rate = (self.data["done"] - self.before) / (time.time() - self.start)
                self.data["eta"] = round(time.time() + (self.data["total"] - self.data["done"]) / rate)

    def send(self):
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            import app
            with self.lock:
                body = dict(self.data, computers=[dict(c) for c in self.data["computers"]])
            app.call("/api/render", body)
        except Exception as e:  # offline, not enrolled, or an older server
            if not self.quiet:
                print("Progress is not showing in the console: %s" % e, file=sys.stderr, flush=True)
            self.quiet = True

    def loop(self):
        while not self.over.is_set():
            self.send()
            self.over.wait(5)

    def finish(self, state):
        self.over.set()
        with self.lock:
            self.data.update(state=state, eta=None)
        self.send()


def fingerprint(args, sync):
    """Changes when the settings or the project files do, so old frames are never mixed with new ones."""
    h = hashlib.sha256(shlex.join(args).encode())
    for s in sorted(set(sync)):
        p = Path(s)
        if not p.exists():
            raise ValueError("%s is not in this folder." % s)
        for f in sorted(p.rglob("*")) if p.is_dir() else [p]:
            if f.is_file() and "__pycache__" not in f.parts:
                h.update(("%s %d %d\n" % (f, f.stat().st_size, f.stat().st_mtime_ns)).encode())
    return h.hexdigest()


def merge(parts, out):
    """Move every chunk's files into out, oldest first. Checks for clashes first, so nothing is overwritten."""
    moves = {}
    for part in parts:
        for f in part.rglob("*"):
            if f.is_file():
                to = out / f.relative_to(part)
                if to in moves or to.exists():
                    raise ValueError("Two chunks both made %s. Split the frames so each file comes from one chunk." % to)
                moves[to] = f
    for to, f in sorted(moves.items(), key=lambda m: m[1].stat().st_mtime_ns):
        to.parent.mkdir(parents=True, exist_ok=True)
        f.rename(to)
    return len(moves)


def version(host):
    r = shell(host, FIND + '"$B" --version')
    line = next((x.strip() for x in r.stdout.splitlines() if x.startswith("Blender ")), None)
    if r.returncode or not line:
        sys.exit("%s: can't run Blender there: %s" % (host, r.stdout.strip()[-500:]))
    return line


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--on", required=True)
    p.add_argument("--via")
    p.add_argument("--key", default="")
    p.add_argument("--frames", required=True)
    p.add_argument("--chunk", type=int, default=24)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--sync", nargs="+", default=[])
    if "--" not in sys.argv:
        p.error("put the Blender arguments after --")
    cut = sys.argv.index("--")
    o, args = p.parse_args(sys.argv[1:cut]), sys.argv[cut + 1:]
    try:
        hosts = list(dict.fromkeys(connect(o.on.split(","), o.via, o.key)))
    except ValueError as e:
        p.error(str(e))
    away = [h for h in hosts if h != "here"]
    if any(not h or h.startswith("-") for h in hosts):
        p.error("--on needs computer names separated by commas")
    try:
        todo = chunks(o.frames, o.chunk)
    except ValueError as e:
        p.error(str(e))
    if not any("{out}" in x for x in args):
        p.error("the Blender arguments need {out}")
    if away and not o.sync:
        p.error("--sync is needed for other computers")
    if any(os.path.isabs(s) or ".." in Path(s).parts for s in o.sync):
        p.error("--sync paths must be inside the project folder")

    out = o.out.resolve()
    if any(out.is_relative_to(Path(s).resolve()) for s in o.sync):
        p.error("--out can't be inside a folder in --sync")
    try:
        now = fingerprint(args, o.sync)
    except ValueError as e:
        sys.exit(str(e))

    found = {h: version(h) for h in hosts}
    if len(set(found.values())) > 1:  # versions can draw the same scene differently
        sys.exit("Blender versions differ: " + ", ".join("%s has %s" % x for x in found.items()))

    state = out / ".share"
    state.mkdir(parents=True, exist_ok=True)
    same = state / "fingerprint"
    if same.exists() and same.read_text() != now:
        sys.exit("The scene or settings changed since %s was started. Choose a new --out folder." % out)
    same.write_text(now)
    parts = {c: state / ("%d-%d" % c) for c in todo}

    folder = "%s/%s" % (REMOTE, re.sub(r"[^\w.-]", "_", Path.cwd().name, flags=re.ASCII))  # rsync splits names at spaces
    for h in away:
        print("%s: copying the project" % h, flush=True)
        r = shell(h, "mkdir -p " + shlex.quote(folder))
        if r.returncode:
            sys.exit("%s: %s" % (h, r.stdout.strip()))
        try:
            rsync("-R", *o.sync, "%s:%s/" % (h, folder))
        except RuntimeError as e:
            sys.exit("%s: %s" % (h, e))
    atexit.register(stop_all)
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, lambda *_: sys.exit("Stopped. Run the same command to carry on."))
    rest, new, clash, merging = [c for c in todo if not parts[c].exists()], [], [], threading.Lock()

    def deliver(done):
        """Files reach out as each chunk finishes. A clash can't be fixed by trying again, so it ends the render."""
        with merging:
            try:
                new.append(merge(done, out))
            except ValueError as e:
                clash.append(str(e))
                stop_all()

    def work(host, c):
        render(host, folder, args, *c, parts[c])
        deliver([parts[c]])

    deliver([parts[c] for c in todo if c not in rest])  # left behind if an earlier run stopped here
    if clash:
        sys.exit(clash[0])
    count = lambda cs: sum(b - a for a, b in cs)
    progress = Progress(Path.cwd().name, str(out), hosts, count(todo), count(todo) - count(rest))
    left = share(hosts, rest, work, tell=progress.tell)
    progress.finish("failed" if left or clash else "finished")
    if clash:
        sys.exit(clash[0])
    if left:
        sys.exit("Not finished: %s. Run the same command to try those again." % ", ".join("%d:%d" % c for c in left))
    print("Finished: %d new files in %s" % (sum(new), out))


if __name__ == "__main__":
    main()
