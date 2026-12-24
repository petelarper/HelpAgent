import contextlib, faulthandler, io, os, subprocess, sys, tarfile, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import share_render as S


class ShareRender(unittest.TestCase):
    def test_chunks(self):
        self.assertEqual(S.chunks("0:50", 24), [(0, 24), (24, 48), (48, 50)])
        self.assertEqual(S.chunks("0:72,72:120", 24), [(0, 72), (72, 120)])
        for bad in ("5:5", "0:10,5:20", "9:2"):
            with self.assertRaises(ValueError):
                S.chunks(bad, 24)

    def test_command_is_quoted(self):
        self.assertEqual(S.blender_command(["-o", "{out}/f_####", "-e", "{last}", "a; b"], 0, 24),
                         "-o \"$OUT\"'/f_####' -e 23 'a; b'")

    def test_pick_by_speed(self):
        speed, free = {"fast": 1, "slow": 10}, {"fast": 0, "slow": 0}
        todo = [(0, 24), (24, 96), (96, 120)]
        self.assertEqual(S.pick("fast", todo, speed, free), (24, 96))
        self.assertIsNone(S.pick("slow", todo, speed, free))  # fast does all 120 frames before slow could do 24
        self.assertEqual(S.pick("slow", todo, {"fast": 1, "slow": 1}, free), (24, 96))

    def test_slow_computer_takes_over_when_the_fast_one_fails(self):
        def work(host, chunk):
            if host == "fast":
                raise RuntimeError("broken")

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            left = S.share(["fast", "slow"], [(0, 24), (24, 48)], work, pause=0, speed={"fast": 1, "slow": 100})
        self.assertEqual(left, [])

    def test_failed_chunks_move_to_another_computer(self):
        done = {}

        def work(host, chunk):
            if host == "bad":
                raise ConnectionError("gone")
            done[chunk] = host
        todo = S.chunks("0:100", 10)
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(S.share(["bad", "good"], todo, work, pause=0), [])
            self.assertEqual(sorted(done), todo)
            self.assertEqual(sorted(S.share(["bad"], todo, work, pause=0)), todo)

    def test_merge_never_overwrites(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            for name in ("a", "b"):
                (t / name).mkdir()
                (t / name / "same.png").write_text(name)
            with self.assertRaises(ValueError):
                S.merge([t / "a", t / "b"], t / "out")
            self.assertEqual(S.merge([t / "a"], t / "out"), 1)
            self.assertTrue((t / "b" / "same.png").exists())

    def test_merge_moves_the_newest_file_last(self):
        with tempfile.TemporaryDirectory() as t:
            part, moved = Path(t) / "part", []
            part.mkdir()
            for age, name in enumerate(("z.png", "a.json")):
                (part / name).touch()
                os.utime(part / name, (age + 1, age + 1))
            real = Path.rename
            with mock.patch.object(Path, "rename", lambda f, to: (moved.append(f.name), real(f, to))):
                S.merge([part], Path(t) / "out")
            self.assertEqual(moved, ["z.png", "a.json"])

    def test_changed_files_change_the_fingerprint(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "scene.blend"
            f.write_text("a")
            first = S.fingerprint(["-b"], [t])
            self.assertEqual(first, S.fingerprint(["-b"], [t]))
            self.assertNotEqual(first, S.fingerprint(["-b", "-a"], [t]))
            f.write_text("ab")
            self.assertNotEqual(first, S.fingerprint(["-b"], [t]))

    @unittest.skipIf(sys.platform == "win32", "runs on a Mac")
    def test_console_computers(self):
        self.addCleanup(S.SSH.__setitem__, slice(1, None), [])
        self.assertEqual(S.connect(["here", "desk=sam:22002"], "me@example.com", ""), ["here", "desk"])
        text = Path(S.SSH[2]).read_text()
        self.assertIn("Port 22002", text)
        self.assertIn("ssh -W %h:%p me@example.com", text)
        for bad, via in (("desk=sam:x", "me@example.com"), ("desk=sam:1", None), ("d=a\nProxyCommand x:1", "me@example.com"),
                         ("desk=sam:1", "me@example.com -oProxyCommand=x")):
            with self.assertRaises(ValueError):
                S.connect([bad], via, "")

    @unittest.skipIf(sys.platform == "win32", "the server runs on Linux")
    def test_server_keeps_only_known_progress_fields(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
        import hub
        body = {"name": "x" * 200, "state": "running", "total": 10, "done": -1, "extra": 1,
                "computers": [{"name": "here", "state": "rendering", "done": 2, "frames": "0-4"}]}
        clean = hub.clean_render(body)
        self.assertEqual((len(clean["name"]), clean["done"], "extra" in clean), (80, 0, False))
        with self.assertRaises(ValueError):
            hub.clean_render(dict(body, state="<b>"))


def fake_ssh(case, code):
    """Stand a Python script in for ssh, and forget what was learnt about computers afterwards."""
    case.addCleanup(S.SSH.__setitem__, slice(None), list(S.SSH))
    case.addCleanup(setattr, S, "MINE", S.MINE)
    case.addCleanup(S.WINDOWS.clear)
    S.SSH[:] = [sys.executable, *code]


def temp_folder(case, **kw):
    t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True, **kw)
    case.addCleanup(t.cleanup)
    return Path(os.path.realpath(t.name))  # Windows may hand out a short 8.3 name


class Windows(unittest.TestCase):
    def test_quoting(self):
        args = ["-o", "{out}/f_####", "-e", "{last}", "it's; a b", "{from}:{to}"]
        self.assertEqual(S.windows_arguments(args, 0, 24), '-o "<o u t>/f_####" -e 23 "it\'s; a b" 0:24')
        self.assertEqual(S.ps("Sam's \u2019 $x"), "'Sam''s \u2019\u2019 $x'")
        film = ["-b", "--factory-startup", "--python-exit-code", "1", "-P", "film/edit.py", "--", "{out}", "final", "wet",
                "frames={from}:{to}"]
        S.powershell(S.windows_render("helpagent-render/Blender", film, 0, 360))  # raises if too long for cmd
        with self.assertRaises(RuntimeError):
            S.powershell("x" * 4000)

    def test_only_changed_files_are_sent(self):
        t = temp_folder(self)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(t)
        for name in ("assets/same", "assets/grown", "assets/new", "assets/__pycache__/x"):
            Path(name).parent.mkdir(parents=True, exist_ok=True)
            Path(name).write_text("abc")
            os.utime(name, (1000.9, 1000.9))
        listing = "3|1000|assets\\same\n2|1000|assets\\grown\n3|1000|assets\\extra\n"
        self.assertEqual(sorted(S.to_send(["assets"], listing)), ["assets/grown", "assets/new"])
        # an unfinished copy: the last of its files that looks complete is not trusted, and goes first
        broken = "3|1000|assets\\same\n3|1000|assets\\grown\n?assets/same\n?assets/grown\n?assets/new\n"
        self.assertEqual(S.to_send(["assets"], broken), ["assets/grown", "assets/new"])

    def test_a_cut_off_copy_back_raises(self):
        t = temp_folder(self)
        whole = io.BytesIO()
        with tarfile.open(fileobj=whole, mode="w") as tar:
            info = tarfile.TarInfo("./frame.png")
            info.size = 5000
            tar.addfile(info, io.BytesIO(b"x" * 5000))
        send = "import sys; sys.stdout.buffer.write(open(%r, 'rb').read()); sys.exit(int(%r))"
        for name, data, code, ok in (("whole", whole.getvalue(), 0, True), ("cut", whole.getvalue()[:2000], 0, False),
                                     ("dropped", whole.getvalue(), 255, False), ("empty", b"", 0, False)):
            (t / name).write_bytes(data)
            fake_ssh(self, ["-c", send % (str(t / name), code)])
            if ok:
                S.fetch("pc", "x", t / "out")
                self.assertEqual((t / "out" / "frame.png").stat().st_size, 5000)
            else:
                with self.assertRaises(RuntimeError, msg=name):
                    S.fetch("pc", "x", t / ("out-" + name))

    def test_detection(self):
        answer = ("import sys\nif sys.argv[-1] == 'uname':\n    print(%r)\n    sys.exit(%d)\nprint('Blender 5.0.1')")
        for says, code, windows in (("Darwin", 0, False), ("Linux\r", 0, False), ("MINGW64_NT-10.0", 0, True),
                                    ("'uname' is not recognized", 1, True)):
            fake_ssh(self, ["-c", answer % (says, code)])
            S.WINDOWS.clear()
            self.assertEqual(S.version("pc"), "Blender 5.0.1")
            self.assertEqual("pc" in S.WINDOWS, windows, says)
        fake_ssh(self, ["-c", answer % ("", 255)])
        S.WINDOWS.clear()
        with self.assertRaises(SystemExit):
            S.version("pc")
        self.assertFalse(S.WINDOWS)


# Windows SSH runs "cmd.exe /c COMMAND" in the home folder. This does the same here, with another home folder.
SHIM = r"""
import os, subprocess, sys
env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}  # CI's PowerShell 7 would confuse 5.1
env.update(USERPROFILE=HOME, PATH=os.path.join(env["SYSTEMROOT"], "System32") + os.pathsep + env["PATH"])
command = sys.argv[sys.argv.index("--") + 2]
sys.exit(subprocess.call('cmd.exe /c "%s"' % command, cwd=HOME, env=env, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr))
"""

# Stands in for Blender: fake.py OUT FROM TO WHAT
BLENDER = r"""
import os, sys, time
out, a, b, what = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
print("on stdout", flush=True)
print("on stderr", file=sys.stderr, flush=True)
if what == "fail":
    sys.exit(3)
if what == "wait":
    with open("pid", "w") as f:
        f.write(str(os.getpid()))
    time.sleep(300)
for n in range(a, b):
    open(os.path.join(out, "f%d.png" % n), "w").write("x")
open(os.path.join(out, "what.txt"), "w", encoding="utf-8").write(what)
"""


@unittest.skipUnless(sys.platform == "win32", "needs cmd.exe and PowerShell")
class OnWindows(unittest.TestCase):
    folder = "helpagent-render/p"

    def setUp(self):
        faulthandler.dump_traceback_later(240, exit=True)  # a hang fails the run, never stalls it
        self.addCleanup(faulthandler.cancel_dump_traceback_later)
        self.home = temp_folder(self, prefix="sam's home ")
        self.shim = temp_folder(self) / "shim.py"
        self.shim.write_text("HOME = %r\n%s" % (str(self.home), SHIM))
        fake_ssh(self, [str(self.shim)])
        S.WINDOWS.add("pc")
        sshd = mock.patch.object(S, "SSHD", "python*")  # the shim
        sshd.start()
        self.addCleanup(sshd.stop)
        patch = mock.patch.object(S, "find_blender", lambda: "$B=%s;" % S.ps(sys.executable))
        patch.start()
        self.addCleanup(patch.stop)
        self.project = self.home / self.folder
        self.project.mkdir(parents=True)
        (self.project / "fake.py").write_text(BLENDER)

    def test_render_and_copy_back(self):
        what = "it's \u2019quoted\u2019 $x; a & b"
        part = temp_folder(self) / "0-2"
        S.render("pc", self.folder, ["fake.py", "{out}", "{from}", "{to}", what], 0, 2, part)
        self.assertEqual(sorted(f.name for f in part.iterdir()), ["f0.png", "f1.png", "what.txt"])
        self.assertEqual((part / "what.txt").read_text(encoding="utf-8"), what)
        self.assertFalse((self.project / ".share" / "0-2").exists())

    def test_exit_code_and_log_come_back(self):
        r = S.shell("pc", S.windows_render(self.folder, ["fake.py", "{out}", "0", "2", "fail"], 0, 2))
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("on stdout", r.stdout)
        self.assertIn("on stderr", r.stdout)

    def test_lost_connection_stops_blender(self):
        command = S.powershell(S.windows_render(self.folder, ["fake.py", "{out}", "0", "2", "wait"], 0, 2))
        p = subprocess.Popen([*S.ssh_to("pc"), command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        pid, end = self.project / "pid", time.time() + 90
        while not (pid.exists() and pid.read_text()) and p.poll() is None and time.time() < end:
            time.sleep(.2)
        self.assertIsNone(p.poll(), "it ended with the connection still open")
        number = pid.read_text()
        running = lambda: number in subprocess.run(["tasklist", "/FI", "PID eq " + number, "/NH"], capture_output=True, text=True).stdout
        self.assertTrue(running())
        p.kill()  # like Windows SSH: only this one process ends
        p.wait()
        end = time.time() + 30
        while running() and time.time() < end:
            time.sleep(.2)
        self.assertFalse(running())

    def test_copy_there_and_back(self):
        here = temp_folder(self)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(here)
        for name in ("assets/a b/one.bin", "assets/two.bin", "film/x.py"):
            Path(name).parent.mkdir(parents=True, exist_ok=True)
            Path(name).write_bytes(os.urandom(100000))
        sync = ["assets", "film/x.py"]
        self.assertEqual(sorted(S.send("pc", sync, self.folder)), ["assets/a b/one.bin", "assets/two.bin", "film/x.py"])
        self.assertEqual((self.project / "assets/a b/one.bin").read_bytes(), Path("assets/a b/one.bin").read_bytes())
        self.assertFalse((self.project / S.NOTE).exists())
        self.assertEqual(S.send("pc", sync, self.folder), [])
        Path("film/x.py").write_text("changed")
        self.assertEqual(S.send("pc", sync, self.folder), ["film/x.py"])
        S.fetch("pc", self.folder + "/assets", here / "back")
        self.assertEqual((here / "back/a b/one.bin").read_bytes(), Path("assets/a b/one.bin").read_bytes())


if __name__ == "__main__":
    unittest.main()
