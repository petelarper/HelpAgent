"""Starts Help Agent, using an installed update if it is newer than this copy.

This file is only replaced by rebuilding the app.
"""
import importlib.util, os, shutil, sys
from pathlib import Path

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def data_dir():
    if os.environ.get("HELPAGENT_DATA"):
        return Path(os.environ["HELPAGENT_DATA"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HelpAgent"
    return Path.home() / "Library" / "Application Support" / "HelpAgent"


DATA = data_dir()
UPDATE = DATA / "update"


def version(folder):
    try:
        return tuple(int(n) for n in (folder / "version.txt").read_text().strip().split("."))
    except (OSError, ValueError):
        return ()


def load(folder):
    for name in ("collect", "app"):
        spec = importlib.util.spec_from_file_location(name, str(folder / (name + ".py")))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules["app"]


def discard():
    """Set a broken update aside so the app's own copy runs."""
    bad = DATA / "update-broken"
    shutil.rmtree(bad, ignore_errors=True)
    UPDATE.rename(bad)


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or (getattr(sys, "frozen", False) and "--selftest" not in sys.argv):
        sys.stdout = sys.stderr = open(DATA / "helpagent.log", "a", buffering=1)
    app = None
    if "--selftest" not in sys.argv and version(UPDATE) > version(BUNDLE):
        try:
            app = load(UPDATE)
        except Exception as e:
            print("The installed update could not start:", e)
            discard()
            sys.modules.pop("app", None)
            sys.modules.pop("collect", None)
    updated = app is not None
    if not updated:
        import collect  # noqa: F401  (named here so the packager includes both)
        import app
    try:
        app.main()
    except Exception:
        if updated:
            discard()
        raise


if __name__ == "__main__":
    main()
