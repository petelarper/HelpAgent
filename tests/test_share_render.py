import contextlib, io, os, sys, tempfile, unittest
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


if __name__ == "__main__":
    unittest.main()
