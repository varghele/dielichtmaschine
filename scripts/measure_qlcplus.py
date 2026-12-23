"""How QLC+ 4 and 5 cope with a large workspace: time and memory to open it,
then playing it. In the sandbox of the desk tests (tests/README.md), nothing
leaves this computer. Stops a run above 8 GB.

    python scripts/measure_qlcplus.py FILE.qxw [...] [--versions 4 5]
                                      [--play SECONDS] [--json FILE]
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

from tests.desk import sandbox  # noqa: E402


def measure(workspace, version, play):
    with open(workspace, encoding="utf-8") as f:
        text = f.read()
    found = (re.search(r'<Function ID="(\d+)" Type="Show"', text)
             or re.search(r'<Function ID="(\d+)" Type="Sequence"', text))
    del text
    home = tempfile.mkdtemp(prefix="qlc-")
    try:
        shutil.copytree(os.path.join(REPO_ROOT, "custom_fixtures"),
                        os.path.join(home, ".qlcplus", "fixtures"))
        target = os.path.join(home, "result.json")
        screen, program, platform = [], ["qlcplus"], "offscreen"
        if version == 5:
            screen = ["xvfb-run", "-a", "-s",
                      "-screen 0 1600x1000x24 +extension GLX"]
            program, platform = [sandbox.QLC5], "xcb"
        done = sandbox.run(
            [*screen, "/usr/bin/python3",
             os.path.join(REPO_ROOT, "tests", "desk", "qlc_loader.py"),
             os.path.abspath(workspace), found.group(1), play, target,
             *program], home, qlc=True, own_proc=True, timeout=1200,
            QT_QPA_PLATFORM=platform, LIBGL_ALWAYS_SOFTWARE="1",
            PYTHONPATH="", LD_LIBRARY_PATH="")
        if not os.path.exists(target):
            return {"error": done.stdout[-500:]}
        with open(target) as f:
            return json.load(f)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--versions", nargs="+", type=int, default=[4, 5])
    parser.add_argument("--play", type=float, default=0)
    parser.add_argument("--json")
    args = parser.parse_args()
    reason = sandbox.missing()
    if reason:
        sys.exit(reason)
    for path in args.files:
        for version in args.versions:
            line = {"file": path, "mb": round(os.path.getsize(path) / 1e6, 1),
                    "version": version, "load": round(os.getloadavg()[0]),
                    **measure(path, version, args.play)}
            print(json.dumps(line), flush=True)
            if args.json:
                with open(args.json, "a") as f:
                    f.write(json.dumps(line) + "\n")


if __name__ == "__main__":
    main()
