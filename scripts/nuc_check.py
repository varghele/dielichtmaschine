"""Is this computer fast enough? One command for the NUC, Linux or Windows:

    python scripts/nuc_check.py

It needs a checkout with requirements.txt installed and takes about five
minutes. The program opens and closes nine times with a made-up large rig;
please leave the computer alone meanwhile. Everything stays on this computer
(127.0.0.2), and the settings of the program are not touched.

At the end there is one small text file, lichtmaschine-check.txt, to send
back. It holds the figures of the computer and nothing of your projects.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import wave

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

#: name: what the environment has to say for it.
WAYS = {
    "classic": {"LM_LIGHT_ENGINE": "classic"},
    "new": {},
    "new + process": {"LM_OUTPUT_PROCESS": "1"},
}
PHASES = {"old 3D": "play, timeline and 3D",
          "new 3D": "play, timeline and faster 3D"}


def environment(**more) -> dict:
    ours = ("LM_LIGHT_ENGINE", "LM_OUTPUT_PROCESS", "LAMP_DRAWING")
    return {**{k: v for k, v in os.environ.items() if k not in ours},
            "PYTHONHASHSEED": "0", "PYGAME_HIDE_SUPPORT_PROMPT": "1",
            "LM_ARTNET_LOOPBACK_ONLY": "1", **more}


def run(arguments, env, minutes: float = 5):
    """(what it printed, what went wrong)"""
    try:
        done = subprocess.run(
            [sys.executable, "-W", "ignore", *arguments], cwd=REPO_ROOT,
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
            timeout=60 * minutes)
    except subprocess.TimeoutExpired:
        return "", f"no end after {minutes:g} minutes"
    last = done.stdout.strip().splitlines()[-1:] or [""]
    return done.stdout, "" if not done.returncode \
        else f"ended with {done.returncode}: {last[0][:150]}"


def counting() -> float:
    """Milliseconds for the same sums every time: how fast this computer is,
    and whether something else ran meanwhile."""
    best = []
    for _ in range(5):
        start = time.perf_counter()
        sum(n * n for n in range(300_000))
        best.append(1000 * (time.perf_counter() - start))
    return round(min(best), 1)


def memory_gb() -> float:
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        *((name, ctypes.c_ulonglong) for name in "abcdefg")]
        status = Status(length=ctypes.sizeof(Status))
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return round(status.a / 2 ** 30, 1)
    try:
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
                     / 2 ** 30, 1)
    except (AttributeError, OSError, ValueError):
        return 0.0


def one_frame(universes: int, way: str) -> str:
    """Song, look, effects and movements on every lamp, without a window."""
    engine = "scripts.frame_referee:Today" if way == "classic" \
        else "scripts.frame_referee_table:Program"
    said, wrong = run([os.path.join("scripts", "frame_referee.py"), "_time",
                       engine, str(universes), "mixed", "all"],
                      environment(QT_QPA_PLATFORM="offscreen"))
    if wrong:
        return wrong
    ms = sorted(json.loads(said.splitlines()[-1])["wall"])
    return (f"{ms[len(ms) // 2]:7.1f} {ms[int(len(ms) * 0.99) - 1]:7.1f} "
            f"{ms[-1]:7.1f}")


def make_project(folder: str, universes: int) -> str:
    from demos.generate_large_rig import SONG, build_large_show
    config = build_large_show(universes, "mixed")
    sound = os.path.join(folder, "silence.wav")
    with wave.open(sound, "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", ""))
        file.writeframes(bytes(2 * 8000 * 200))
    config.songs[SONG].timeline_data.audio_file_path = sound
    project = os.path.join(folder, f"large{universes}.lms")
    config.save(project)
    return project


def one_window(project: str, way: str, seconds: float):
    """The real program: (rows of the table, result or None)"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        out = os.path.join(folder, "result.json")
        _said, wrong = run(
            [os.path.join("scripts", "benchmark_window.py"), "_quick",
             project, out, str(seconds), *PHASES.values()],
            environment(**WAYS[way]))
        if not os.path.exists(out):
            return [wrong or "no result"], None
        with open(out) as file:
            result = json.load(file)
    rows = []
    for name, phase in PHASES.items():
        found = next(p for p in result["phases"] if p["phase"] == phase)
        gap, memory = found.get("gap", {}), result["memory mb"]
        rows.append(
            f"{name}  {found.get('rate', 0):6.1f} {gap.get('p99', 0):7.0f} "
            f"{gap.get('worst', 0):7.0f} {found['tick']['median']:7.1f} "
            f"{found['tick']['worst']:7.1f} {found['fps']:7.1f} "
            f"{found['picture']['median']:7.1f} {found['stall']['worst']:7.0f}"
            f" {memory['at the end, window rss']:7}"
            f" {memory.get('at the end, output rss', 0):7}"
            + (f"  RESTARTED {found['restarts']}" if found["restarts"]
               else ""))
    return rows, result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--universes", type=int, nargs="+",
                        default=[5, 10, 20])
    parser.add_argument("--seconds", type=float, default=5.0,
                        help="for each of the 18 measurements in the window")
    parser.add_argument("--out", default="lichtmaschine-check.txt")
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    from scripts.benchmark_universes import machine
    about, began, lines = machine(), time.perf_counter(), []

    def say(line=""):
        print(line, flush=True)
        lines.append(line)
        with open(out, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")

    say(f"Lichtmaschine check, {about['date']}, version {about['commit']}")
    say(f"{platform.system()} {platform.release()}, {about['cpu']}, "
        f"{about['cores']} threads, {memory_gb()} GB, "
        f"Python {about['python']}")
    say(f"load before {about['load']} percent (-1: unknown), "
        f"counting {counting()} ms")
    say()
    say("One frame with everything on, ms (22.7 is the limit)")
    say("universes  way              median    99 %   worst")
    for universes in args.universes:
        for way in ("classic", "new"):
            say(f"{universes:9}  {way:<14} {one_frame(universes, way)}")
    say()
    say("The program with a song playing. rate: packets a second (44 is all),")
    say("gap: ms between two packets, frame: ms, fps/picture: the 3D view,")
    say("hang: the longest the window stood still in ms, memory in MB")
    say("universes  way            view      rate gap 99%   worst   frame   "
        "worst     fps picture    hang  window process")
    graphics, warnings = "", {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for universes in args.universes:
            project = make_project(folder, universes)
            for way in WAYS:
                rows, result = one_window(project, way, args.seconds)
                for row in rows:
                    say(f"{universes:9}  {way:<14} {row}")
                if result:
                    graphics = result["graphics"] or graphics
                    warnings.update(dict.fromkeys(result["warnings"]))
    say()
    say(f"graphics: {graphics or 'NONE, the 3D view did not start'}")
    say(f"counting {counting()} ms at the end, "
        f"{(time.perf_counter() - began) / 60:.1f} minutes")
    for warning in warnings:
        say(f"warning: {warning.replace(REPO_ROOT, '...')[:200]}")
    print(f"\nDone. Please send back this file:\n{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
