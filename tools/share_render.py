#!/usr/bin/env python3
"""Share a Blender render between this Mac and your other computers, Mac or Windows, over SSH.

The Render page of the console writes this command for you. Run it from the project folder, on your own Mac. It is not
part of the agent and is never sent out as an update.

  share_render.py --on here,desk --frames 0:360 --out frames --sync film/*.py assets -- BLENDER ARGUMENTS

--on      "here" is this Mac. NAME=USER:PORT is a computer in the console, reached through --via LOGIN@SERVER.
          A plain NAME is a host that "ssh NAME" already reaches, such as one on your own network
--frames  from:to, "to" not included. Split into --chunk frames each, or list your own: 0:72,72:120
--sync    files the other computers need, relative to the project folder
In the Blender arguments, {out} {from} {to} {last} are filled in for each chunk ({last} is to - 1).

Each computer first renders 2 frames to time it. Chunks then go where they will be finished soonest, so quicker
computers take more and everyone stops at about the same time. A failed chunk goes to another computer. Run the same command to carry on after a stop.
"""
import argparse, atexit, base64, contextlib, hashlib, io, os, re, shlex, shutil, signal, subprocess, sys, tarfile
import tempfile, threading, time
from pathlib import Path

REMOTE = "helpagent-render"  # in the home folder of the other computer
FIND = 'B=/Applications/Blender.app/Contents/MacOS/Blender; [ -x "$B" ] || B=blender; '
SSH = ["ssh"]  # gets "-F file" when the console's computers are used
RUNNING, STOPPING = set(), threading.Event()
DROPPED = 255  # what ssh returns when the connection fails
SSHD = "sshd*"  # Windows SSH's process for a connection
WINDOWS = set()  # names of the computers that turned out to run Windows
MINE = ""  # this Mac's Blender version, such as "5.0"
SPOT = "<o u t>"  # stands for the output folder on Windows. The spaces make sure its argument gets quoted
NOTE = ".helpagent-sending"  # on a Windows computer: the files of a copy that has not finished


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


def ssh_to(host, *options):
    return [*SSH, *options, "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15",
            "-o", "ServerAliveCountMax=4", "--", host]


def ps(text):
    """A PowerShell string. PowerShell counts curly quotes as quotes too."""
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", text) + "'"


def at_home(path):
    return "(Join-Path $env:USERPROFILE %s)" % ps(path)


def powershell(script):
    """A command line that works whether Windows SSH opens cmd.exe or PowerShell. cmd takes 8191 characters at most."""
    script = ("$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop';"
              'try{' + script + '}catch{[Console]::WriteLine("$_");exit 1}')
    line = ("powershell -NoProfile -NonInteractive -InputFormat None -OutputFormat Text -EncodedCommand " +
            base64.b64encode(script.encode("utf-16-le")).decode())
    if len(line) > 8100:
        raise RuntimeError("The Blender arguments are too long for a Windows computer.")
    return line


def find_blender():
    """PowerShell that sets $B. Versions install side by side, so this Mac's comes first, then the newest."""
    return (r'$f=@(Get-Item "$env:ProgramFiles\Blender Foundation\Blender *\blender.exe",'
            r'"$env:LOCALAPPDATA\Programs\Blender Foundation\Blender *\blender.exe" -ErrorAction SilentlyContinue'
            r"|Sort-Object {[version](($_.Directory.Name -replace '[^\d.]')+'.0')} -Descending);"
            "$B=@($f|Where-Object{$_.Directory.Name -eq %s})+$f|Select-Object -First 1 -ExpandProperty FullName;"
            "if(-not $B){throw 'No Blender found on this computer.'};") % ps("Blender " + MINE)


def shell(host, script):
    """Run a script here or on another computer: sh, or PowerShell on Windows.

    -tt makes a dropped connection stop Blender on a Mac. On Windows it garbles the output, so windows_render sees to that."""
    windows = host in WINDOWS
    if host == "here":
        args = ["sh", "-c", script]
    else:
        args = ssh_to(host, *([] if windows else ["-tt"])) + [powershell(script) if windows else "sh -c " + shlex.quote(script)]
    if STOPPING.is_set():
        raise RuntimeError("stopping")
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         encoding="utf-8", errors="replace", start_new_session=True)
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


def windows_arguments(args, a, b):
    """Blender's arguments as one Windows command line, with SPOT where the output folder goes."""
    filled = []
    for arg in args:
        for name, value in (("{from}", a), ("{to}", b), ("{last}", b - 1), ("{out}", SPOT)):
            arg = arg.replace(name, str(value))
        filled.append(arg)
    return subprocess.list2cmdline(filled)


def windows_render(folder, args, a, b):
    """PowerShell that renders one chunk. When the Mac stops or the connection drops, Windows SSH ends its own process for
    this connection but nothing that it started, and stdin never closes. So this watches that process, and stops Blender."""
    return (
        "$D=%s;$O=Join-Path $D %s;" % (at_home(folder), ps(".share\\%d-%d" % (a, b))) +
        "if(Test-Path -LiteralPath $O){Remove-Item -LiteralPath $O -Recurse -Force};"
        '$null=New-Item -ItemType Directory -Force $O;' + find_blender() +
        "Add-Type -Name P -Namespace W -MemberDefinition '" + "".join('[DllImport("kernel32")]public static extern %s;' % f for f in (
            "uint SetThreadExecutionState(uint f)", "IntPtr CreateJobObject(IntPtr a,IntPtr n)",
            "bool SetInformationJobObject(IntPtr j,int c,byte[] i,int n)", "bool AssignProcessToJobObject(IntPtr j,IntPtr p)")) + "';"
        "$null=[W.P]::SetThreadExecutionState(2147483649);"  # keeps the computer awake, like caffeinate
        "$s=$PID;do{$w=Get-CimInstance Win32_Process -Filter \"ProcessId=$s\";$s=$w.ParentProcessId}"
        "while($w -and $w.Name -notlike '%s');if(-not $w){throw 'Not started by SSH.'};$s=$w.ProcessId;" % SSHD +
        # In a job with KILL_ON_JOB_CLOSE (0x2000, at byte 16), Blender ends when this PowerShell does, however that happens
        "$j=[W.P]::CreateJobObject([IntPtr]::Zero,[IntPtr]::Zero);$i=New-Object byte[] 144;$i[17]=32;"
        "if(-not([W.P]::SetInformationJobObject($j,9,$i,144) -and [W.P]::AssignProcessToJobObject($j,[IntPtr](-1))))"
        "{throw 'Could not tie Blender to this connection.'};"
        "$A=%s.Replace(%s,$O);" % (ps(windows_arguments(args, a, b)), ps(SPOT)) +
        "$p=Start-Process -FilePath $B -ArgumentList $A -WorkingDirectory $D -NoNewWindow -PassThru "
        '-RedirectStandardOutput "$O.log" -RedirectStandardError "$O.err";'
        "$null=$p.Handle;"  # without this, ExitCode stays empty
        "while(-not $p.WaitForExit(500)){if(-not(Get-Process -Id $s -ErrorAction SilentlyContinue)){exit 1}};"
        'Get-Content -LiteralPath "$O.log","$O.err" -Tail 15|ForEach-Object{[Console]::WriteLine($_)};'
        # ssh reads only the last 8 bits, and takes 255 for a lost connection
        "$c=$p.ExitCode;if($c -and (0,255 -contains ($c -band 255))){$c=1};exit $c")


def files(path):
    p = Path(path)
    return [f for f in (sorted(p.rglob("*")) if p.is_dir() else [p]) if f.is_file() and "__pycache__" not in f.parts]


def windows_listing(folder):
    """PowerShell that prints size|time|name for each file in folder, then ?name for each file of an unfinished copy."""
    return (
        "$D=%s;$null=New-Item -ItemType Directory -Force $D;$n=(Get-Item -LiteralPath $D).FullName.Length+1;" % at_home(folder) +
        "$t=@(foreach($f in Get-ChildItem -LiteralPath $D -Recurse -File -Force){'{0}|{1}|{2}' -f $f.Length,"
        "[long][Math]::Floor(($f.LastWriteTimeUtc-[datetime]'1970-01-01').TotalSeconds),$f.FullName.Substring($n)});"
        "$m=Join-Path $D %s;" % ps(NOTE) +
        'if(Test-Path -LiteralPath $m){$t+=@(Get-Content -LiteralPath $m -Encoding UTF8|ForEach-Object{"?$_"})};'
        '$b=[Text.Encoding]::UTF8.GetBytes(($t -join "`n")+"`n");[Console]::OpenStandardOutput().Write($b,0,$b.Length)')


def to_send(sync, listing):
    """The files that are missing or different on a Windows computer, going by its listing."""
    there = {n.replace("\\", "/"): (int(size), int(when))
             for size, when, n in re.findall(r"^(\d+)\|(\d+)\|(.+)$", listing, re.M)}
    here = {f.as_posix(): (st.st_size, int(st.st_mtime)) for s in sync for f in files(s) for st in [f.stat()]}
    # A copy that broke can leave its last file full length but partly zeros. Of the names it set out to send, that is
    # the last one that looks complete. It goes first, so this still holds if this copy breaks too.
    again = [n for n in re.findall(r"^\?(.+)$", listing, re.M) if n in here and there.get(n) == here[n]][-1:]
    return again + [n for n in here if n not in again and there.get(n) != here[n]]


def whole_seconds(info):
    info.mtime = int(info.mtime)
    return info


def send(host, sync, folder):
    """rsync for Windows, which has none: what is missing or different goes over as one tar stream. Returns the names."""
    r = shell(host, windows_listing(folder))
    if r.returncode:
        raise RuntimeError("copying failed: " + r.stdout.strip()[-500:])
    todo = to_send(sync, r.stdout)
    if not todo:
        return todo
    note, broke = "\n".join(todo).encode(), None
    with tempfile.TemporaryFile() as said:  # not a pipe, so a talkative tar can't stall the copy
        p = subprocess.Popen(ssh_to(host) + ["tar -xf - -C " + folder], stdin=subprocess.PIPE, stdout=said, stderr=said)
        try:
            with tarfile.open(fileobj=p.stdin, mode="w|", dereference=True) as t:
                info = tarfile.TarInfo(NOTE)
                info.size = len(note)
                t.addfile(info, io.BytesIO(note))
                for name in todo:
                    t.add(name, filter=whole_seconds)
        except OSError as e:
            broke = e
        with contextlib.suppress(OSError):
            p.stdin.close()
        if p.wait() or broke:
            said.seek(0)
            why = " ".join(filter(None, [str(broke or ""), said.read().decode(errors="replace").strip()]))
            raise RuntimeError("copying failed: " + (why[-500:] or "connection lost"))
    shell(host, "Remove-Item -Force -LiteralPath (Join-Path %s %s)" % (at_home(folder), ps(NOTE)))
    return todo


def fetch(host, where, tmp):
    """Copy a finished chunk back from Windows. A stream that is cut off raises."""
    broke = None
    with tempfile.TemporaryFile() as said:
        p = subprocess.Popen(ssh_to(host) + ["tar -cf - -C %s ." % where], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=said)
        try:
            with tarfile.open(fileobj=p.stdout, mode="r|") as t:
                t.extractall(tmp, filter="data")
            p.stdout.read()  # the padding at the end, so that tar can finish
        except (tarfile.TarError, OSError) as e:
            broke = e
        p.stdout.close()
        if p.wait() or broke:
            said.seek(0)
            why = " ".join(filter(None, [str(broke or ""), said.read().decode(errors="replace").strip()]))
            raise RuntimeError("copying failed: " + (why[-500:] or "connection lost"))


def render(host, folder, args, a, b, part):
    """Render one chunk and put its files in part, which only exists once the chunk is complete."""
    where = str(part) + ".tmp" if host == "here" else "%s/.share/%d-%d" % (folder, a, b)
    base = "" if host == "here" else "cd %s && " % shlex.quote(folder)
    target = shlex.quote(where) if host == "here" else '"$PWD"/' + shlex.quote(".share/%d-%d" % (a, b))
    if host in WINDOWS:
        script = windows_render(folder, args, a, b)
    else:
        script = (base + "OUT=" + target + ' && rm -rf "$OUT" && mkdir -p "$OUT" && ' + "{ " + FIND +
                  'C=; command -v caffeinate >/dev/null && C="caffeinate -i"; $C "$B" ' + blender_command(args, a, b) +
                  ' > "$OUT.log" 2>&1 || { code=$?; tail -n 15 "$OUT.log"; exit $code; }; tail -n 15 "$OUT.log"; }')
    r = shell(host, script)
    if r.returncode == DROPPED and host != "here":
        raise ConnectionError(r.stdout.strip()[-500:] or "connection lost")
    if r.returncode:
        raise RuntimeError(r.stdout.strip()[-1500:])
    tmp = Path(str(part) + ".tmp")
    if host != "here":
        shutil.rmtree(tmp, ignore_errors=True)
        if host in WINDOWS:
            fetch(host, where, tmp)
            shell(host, "Remove-Item -LiteralPath %s -Recurse -Force" % at_home(where))
        else:
            rsync("%s:%s/" % (host, where), str(tmp) + "/")
            shell(host, "rm -rf " + shlex.quote(where))
    sizes = [f.stat().st_size for f in tmp.rglob("*") if f.is_file()]
    if len(sizes) < b - a or 0 in sizes:  # Blender can exit normally after a script error
        raise RuntimeError("expected %d frames, got %d files%s. Blender said:\n%s" % (
            b - a, len(sizes), ", some empty" if 0 in sizes else "", r.stdout.strip()[-1500:]))
    tmp.rename(part)


def benchmark(hosts, folder, args, chunk, state):
    """Seconds a frame on each computer, from 2 frames of the job itself, all computers at once."""
    a, b = chunk[0], min(chunk[0] + 2, chunk[1])
    speed = {}

    def one(i, host):
        part, start = state / ("bench-%d" % i), time.time()
        shutil.rmtree(part, ignore_errors=True)
        try:
            render(host, folder, args, a, b, part)
            # From the first file to the last leaves out loading the scene. Jobs that write only once get the whole time
            when = [f.stat().st_mtime for f in part.rglob("*") if f.is_file()]
            span = max(when) - min(when)
            speed[host] = span / (b - a - 1) if b - a > 1 and span >= 1 else (time.time() - start) / (b - a)
            print("%s: %.1f s a frame in the test" % (host, speed[host]), flush=True)
        except Exception as e:
            print("%s: the speed test failed: %s" % (host, e), file=sys.stderr, flush=True)
        shutil.rmtree(part, ignore_errors=True)

    threads = [threading.Thread(target=one, args=x, daemon=True) for x in enumerate(hosts)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for h in hosts:  # one that failed the test counts as the slowest
        speed.setdefault(h, max(speed.values(), default=1))
    return speed


def pick(host, todo, speed, free):
    """The chunk host should take now, or None if the others would finish all of them sooner.

    Plans the longest chunk first, each on the computer that would be done with it earliest. free: when each is free."""
    free = dict(free)
    for c in sorted(todo, key=lambda c: c[0] - c[1]):
        best = min(free, key=lambda h: (free[h] + (c[1] - c[0]) * speed[h], h != host))
        if best == host:
            return c
        free[best] += (c[1] - c[0]) * speed[best]


def share(hosts, todo, work, pause=90, tell=lambda host, state, chunk: None, speed=None):
    """Computers take chunks until none are left, by their speed. Returns the chunks nobody could finish."""
    todo, busy, ready = list(todo), [0], threading.Condition()
    speed = speed or {}
    due = dict.fromkeys(hosts, 0)  # when each computer in use should be free

    def worker(host):
        failures = 0
        while failures < 2:  # twice in a row, and this computer is out
            with ready:
                while True:
                    if not todo and not busy[0]:
                        return
                    now = time.time()
                    chunk = (pick(host, todo, speed, {h: max(t, now) for h, t in due.items()}) if speed
                             else todo[0] if todo else None)
                    if chunk:
                        break
                    ready.wait()  # a chunk may come back if another computer fails
                todo.remove(chunk)
                due[host] = now + (chunk[1] - chunk[0]) * speed.get(host, 0)
                busy[0] += 1
                ready.notify_all()
            start, error = time.time(), None
            tell(host, "rendering", chunk)
            try:
                work(host, chunk)
            except Exception as e:
                error = e
            with ready:
                busy[0] -= 1
                due[host] = 0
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
        with ready:
            del due[host]  # nobody should leave chunks for it
            ready.notify_all()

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
        for f in files(p):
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
    """The computer's Blender version. Also notes whether it runs Windows."""
    global MINE
    cant = "%s: can't run Blender there: %s"
    if host != "here":
        r = subprocess.run(ssh_to(host) + ["uname"], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        if r.returncode == DROPPED:
            sys.exit(cant % (host, r.stderr.strip()[-500:]))
        posix = not r.returncode and re.search("Darwin|Linux", r.stdout)
        (WINDOWS.discard if posix else WINDOWS.add)(host)
    r = shell(host, find_blender() + "& $B --version;exit $LASTEXITCODE" if host in WINDOWS else FIND + '"$B" --version')
    line = next((x.strip() for x in r.stdout.splitlines() if x.startswith("Blender ")), None)
    if r.returncode or not line:
        sys.exit(cant % (host, r.stdout.strip()[-500:]))
    if host == "here":
        MINE = (re.findall(r"\d+\.\d+", line) or [""])[0]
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

    found = {h: version(h) for h in sorted(hosts, key="here".__ne__)}  # this Mac first: Windows looks for its version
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
        try:
            if h in WINDOWS:
                send(h, o.sync, folder)
            else:
                r = shell(h, "mkdir -p " + shlex.quote(folder))
                if r.returncode:
                    sys.exit("%s: %s" % (h, r.stdout.strip()))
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
    speed = None
    if len(hosts) > 1 and rest:
        print("timing each computer on 2 frames", flush=True)
        speed = benchmark(hosts, folder, args, rest[0], state)
    progress = Progress(Path.cwd().name, str(out), hosts, count(todo), count(todo) - count(rest))
    left = share(hosts, rest, work, tell=progress.tell, speed=speed)
    progress.finish("failed" if left or clash else "finished")
    if clash:
        sys.exit(clash[0])
    if left:
        sys.exit("Not finished: %s. Run the same command to try those again." % ", ".join("%d:%d" % c for c in left))
    print("Finished: %d new files in %s" % (sum(new), out))


if __name__ == "__main__":
    main()
