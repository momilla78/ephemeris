#!/usr/bin/env python3
"""Installs, checks or removes the launchd agent that runs Ephemeris daily.

    python3 scripts/install_schedule.py            install and load
    python3 scripts/install_schedule.py --check    report only, writes nothing
    python3 scripts/install_schedule.py --uninstall

Direction of truth: the repo is the author and launchd is the consumer, so the
arrow is repo -> local. The installed file is a real file, never a symlink into
the repo: launchd reads it at login, possibly before a synced folder has
mounted, and a dangling agent fails in a way nobody sees.
"""

import argparse
import os
import plistlib
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABEL = "com.example.ephemeris"
TEMPLATE = os.path.join(REPO, "scripts", "{}.plist".format(LABEL))
LIVE_DIR = os.path.expanduser("~/Library/LaunchAgents")
LIVE = os.path.join(LIVE_DIR, "{}.plist".format(LABEL))


LOG_DIR = os.path.expanduser("~/Library/Logs/Ephemeris")
STATE_DIR = os.path.expanduser("~/Library/Application Support/Ephemeris")


def _render() -> bytes:
    with open(TEMPLATE, "rb") as fh:
        return (fh.read()
                .replace(b"__REPO__", REPO.encode("utf-8"))
                .replace(b"__HOME__", os.path.expanduser("~").encode("utf-8")))


def _launchctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _loaded() -> bool:
    out = _launchctl("list").stdout
    return any(line.endswith(LABEL) or LABEL in line.split() for line in out.splitlines())


def check() -> int:
    problems = []

    if not os.path.isfile(LIVE):
        problems.append("agent not installed: {} does not exist".format(LIVE))
    else:
        if os.path.islink(LIVE):
            problems.append("{} is a symlink: it must be a real file".format(LIVE))
        if open(LIVE, "rb").read() != _render():
            problems.append("the installed plist differs from the one in the repo")
        try:
            with open(LIVE, "rb") as fh:
                plistlib.load(fh)
        except Exception as exc:  # noqa: BLE001
            problems.append("the installed plist is not valid: {}".format(exc))

    if not _loaded():
        problems.append("agent not loaded in launchd")

    script = os.path.join(REPO, "scripts", "scheduled_run.sh")
    if not os.access(script, os.X_OK):
        problems.append("scheduled_run.sh not executable: chmod +x")

    if not os.path.isfile(os.path.join(REPO, ".env")):
        problems.append(".env missing: the scheduled run would not read AWS costs")

    if not os.access(os.path.join(REPO, ".venv", "bin", "python"), os.X_OK):
        problems.append("venv missing")

    if problems:
        for p in problems:
            print("  x {}".format(p))
        return 1

    print("  ok agent installed, loaded and in line with the repo")
    print("  ok next run: every day at 08:30 local time")
    return 0


def install() -> int:
    if not os.path.isfile(TEMPLATE):
        print("template missing: {}".format(TEMPLATE), file=sys.stderr)
        return 1

    rendered = _render()
    try:
        plistlib.loads(rendered)
    except Exception as exc:  # noqa: BLE001
        print("the generated plist is not valid: {}".format(exc), file=sys.stderr)
        return 1

    # launchd refuses to start a job whose StandardOutPath directory does not
    # exist, and reports it nowhere the user would look.
    os.makedirs(LIVE_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    os.makedirs(STATE_DIR, exist_ok=True)

    # Replacing a loaded agent without unloading it leaves launchd holding the
    # old definition until the next login.
    if _loaded():
        _launchctl("bootout", "gui/{}/{}".format(os.getuid(), LABEL))

    if os.path.islink(LIVE):
        os.unlink(LIVE)
    with open(LIVE, "wb") as fh:
        fh.write(rendered)
    print("wrote {}".format(LIVE))

    os.chmod(os.path.join(REPO, "scripts", "scheduled_run.sh"), 0o755)

    res = _launchctl("bootstrap", "gui/{}".format(os.getuid()), LIVE)
    if res.returncode != 0:
        # bootstrap is the modern verb; fall back for older macOS.
        res = _launchctl("load", "-w", LIVE)
    if res.returncode != 0:
        print("launchctl refused to load it: {}".format(
            (res.stderr or res.stdout).strip()), file=sys.stderr)
        return 1

    print("agent loaded")
    return check()


def uninstall() -> int:
    if _loaded():
        _launchctl("bootout", "gui/{}/{}".format(os.getuid(), LABEL))
        print("agent unloaded")
    if os.path.isfile(LIVE):
        os.unlink(LIVE)
        print("removed {}".format(LIVE))
    else:
        print("nothing to remove")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="report only, writes nothing")
    ap.add_argument("--uninstall", action="store_true")
    args = ap.parse_args()

    if not shutil.which("launchctl"):
        print("launchctl not available: this script is for macOS only",
              file=sys.stderr)
        return 1

    if args.uninstall:
        return uninstall()
    if args.check:
        return check()
    return install()


if __name__ == "__main__":
    sys.exit(main())
