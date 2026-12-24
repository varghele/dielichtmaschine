"""The real window with a large show: does the output keep its pace while
the window plays, draws and edits, and how long does the window stand still?

    python scripts/benchmark_window.py --universes 3 10 20 [--json FILE]

Opens the real app on a virtual screen in the sandbox of the desk tests
(tests/desk/sandbox.py: no network, a home folder of its own), with a silent
sound file so that the song keeps real time. For each phase it prints

    gap     milliseconds between two packets of one universe on the wire,
            by the time stamps of the kernel, read in another process
    tick    how long a frame took inside the output thread
    stall   the longest the window did not answer
    fps     pictures of the 3D view (OpenGL in SOFTWARE here: a graphics
            card is faster, the work in Python is the same)

The window is held at 1600 x 1000. Left alone (--window free) it grows with
the project: a tab that was opened once raises the smallest size it may have,
to 5104 x 3452 at 20 universes, and painting that costs far more than the rest.

It also prints how long opening, saving, each tab and a change of the groups
take.

With LM_OUTPUT_PROCESS=1 the output runs in its own process: tick is then what
that process reports, "memory" counts both, and the phase
"play, moving a block" says how long a change takes from the block in the
window to the first frame on the wire that has it.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

TABS = ("universes", "fixtures", "stage", "structure", "timeline", "auto",
        "live", "midi")
BENCHMARK = os.path.join(REPO_ROOT, "scripts", "benchmark_universes.py")


def hold_size(window, size: str) -> None:
    """``size``: "1600x1000", or "free" to let the window grow with what its
    tabs ask for."""
    if size == "free":
        window.resize(1600, 1000)
    else:
        window.setFixedSize(*(int(part) for part in size.split("x")))


def proc_name(pid: int) -> str:
    """The folder in /proc of a child of ours. The sandbox counts the
    processes for itself, /proc is the one of the computer."""
    own = os.path.basename(os.path.realpath("/proc/self"))
    for path in glob.glob("/proc/[0-9]*/status"):
        try:
            with open(path) as file:
                fields = dict(line.split(":", 1) for line in file)
        except OSError:
            continue            # it has ended meanwhile
        if fields["PPid"].strip() == own \
                and fields["NSpid"].split()[-1] == str(pid):
            return path.split("/")[2]
    raise ValueError(f"no process {pid}")


def memory_mb(pid=None) -> dict:
    """Of this process or a child: "rss" with everything it shares, "pss"
    with its part of that (Windows: what belongs to it alone)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        *((name, ctypes.c_size_t) for name in (
                            "peak", "rss", "a", "b", "c", "d", "paged",
                            "peak_paged", "private"))]
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.K32GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid or os.getpid())
        found = Counters(cb=ctypes.sizeof(Counters))
        kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(found), found.cb)
        kernel.CloseHandle(handle)
        return {"rss": round(found.rss / 2 ** 20),
                "pss": round(found.private / 2 ** 20)}
    try:
        with open(f"/proc/{proc_name(pid) if pid else 'self'}"
                  "/smaps_rollup") as file:
            kb = {line.split()[0]: int(line.split()[1])
                  for line in file if line[:4] in ("Rss:", "Pss:")}
    except OSError:
        return {"rss": 0, "pss": 0}
    return {kind[:-1].lower(): round(value / 1024)
            for kind, value in kb.items()}


def keep_apart(folder: str) -> None:
    """The settings, backups and log of the user stay as they are, and no
    packet leaves this computer."""
    from PyQt6.QtCore import QSettings
    from utils import app_settings
    from utils.artnet.sender import ArtNetSender
    app_settings._settings_format = QSettings.Format.IniFormat
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      folder)
    os.environ.update(QLC_AUTOSAVE_DIR=folder, QLC_LOG_DIR=folder,
                      LM_ARTNET_LOOPBACK_ONLY="1")
    send = ArtNetSender.send_dmx
    ArtNetSender.send_dmx = lambda self, *args, **named: \
        str(self.target_ip).startswith("127.") and send(self, *args, **named)


class StackSampler(threading.Thread):
    """Notes every 10 ms where the window's thread is. Works inside the
    sandbox, where py-spy may not look into another process."""

    def __init__(self):
        super().__init__(daemon=True)
        self.counts = collections.Counter()
        self.active = False
        self.watched = threading.get_ident()

    def run(self) -> None:
        while True:
            time.sleep(0.01)
            if not self.active:
                continue
            frame, stack = sys._current_frames().get(self.watched), []
            while frame is not None:
                code = frame.f_code
                # No relpath: on Windows a file can be on another drive.
                name = code.co_filename.removeprefix(REPO_ROOT + os.sep)
                stack.append(f"{code.co_qualname} "
                             f"({name.replace(os.sep, '/')}:{frame.f_lineno})")
                frame = frame.f_back
            self.counts[";".join(reversed(stack))] += 1

    def write(self, path: str) -> None:
        with open(path, "w") as file:
            for stack, count in self.counts.most_common():
                file.write(f"MainThread;{stack} {count}\n")


def inside(project: str, out: str, seconds: float, stacks: str,
           size: str, only, tour: bool = True) -> None:
    """Runs in the sandbox, or for scripts/nuc_check.py on the real screen.
    ``tour``: open every tab first."""
    began = time.perf_counter()
    keep_apart(os.path.dirname(out))
    from PyQt6.QtCore import QPoint, QPointF, Qt, QTimer, QEvent
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    from gui import MainWindow
    from gui.fonts import register_brand_fonts
    from gui.theme_manager import ThemeManager
    from scripts.benchmark_universes import summary
    from utils.artnet.arbiter import OutputArbiter

    result = {"times": {}, "phases": [], "memory mb": {}}
    times = result["times"]

    def memory(name, arbiter=None):
        link = getattr(arbiter, "_link", None)
        for who, pid in (("window", None), ("output", link
                                            and link.process.pid)):
            if who == "window" or pid:
                for kind, mb in memory_mb(pid).items():
                    result["memory mb"][f"{name}, {who} {kind}"] = mb
        result["memory mb"][name] = \
            result["memory mb"][f"{name}, window rss"]

    def timed(name, work):
        start = time.perf_counter()
        work()
        app.processEvents()
        times[name] = round(time.perf_counter() - start, 3)

    app = QApplication([])
    register_brand_fonts()
    ThemeManager().apply(app, "dark")
    window = MainWindow()
    hold_size(window, size)
    window.show()
    app.processEvents()
    times["start"] = round(time.perf_counter() - began, 3)
    memory("empty")

    load, loaded = window._do_load_configuration, []
    def timed_load():
        timed("open project", load)
        loaded.append(True)
    window._do_load_configuration = timed_load
    window.open_project_on_launch(project)
    while not loaded:
        QTest.qWait(50)
    QTest.qWait(300)
    memory("project open")
    for visit in ("first", "again") if tour else ():
        for index, name in enumerate(TABS):
            timed(f"tab {name} {visit}",
                  lambda i=index: window.tabWidget.setCurrentIndex(i))
            QTest.qWait(150)
            if visit == "first":
                memory(f"{name} seen")
    if tour:
        memory("all tabs seen")
    else:
        window._autosave_timer.stop()   # it would hit one phase or another
    timed("groups changed", window.on_groups_changed)
    timed("fingerprint", window._config_fingerprint)
    timed("save", lambda: window.save_configuration(quiet=True))

    # -- what the output thread and the window do meanwhile
    ticks, answers, pictures, delays = [], [], [], []
    tick = OutputArbiter._tick

    def timed_tick(self, *args):
        start = time.perf_counter()
        try:
            return tick(self, *args)
        finally:
            ticks.append(1000 * (time.perf_counter() - start))
    OutputArbiter._tick = timed_tick
    heart = QTimer()
    heart.setInterval(5)
    heart.timeout.connect(lambda: answers.append(time.perf_counter()))
    heart.start()

    shows, live = window.shows_tab, window.live_tab
    engine = shows.embedded_visualizer._engine
    paint = engine.paintGL

    def timed_paint():
        start = time.perf_counter()
        paint()
        pictures.append(1000 * (time.perf_counter() - start))
    engine.paintGL = timed_paint

    sampler = StackSampler()
    if stacks:
        sampler.start()

    def phase(name, meanwhile=None):
        if only and name not in only:
            return
        QTest.qWait(300)
        other = subprocess.Popen(
            [sys.executable, BENCHMARK, "_receive", "6454", str(seconds)],
            stdout=subprocess.PIPE, text=True)
        other.stdout.readline()
        remote = getattr(window._output_arbiter, "frame_ms", None)
        for figures in (ticks, answers, pictures, delays, remote):
            if figures is not None:
                figures.clear()
        restarts = len(getattr(window._output_arbiter, "restarts", ()))
        start, step = time.perf_counter(), 0
        position = shows._get_current_position()
        sampler.active = True
        while time.perf_counter() - start < seconds:
            if meanwhile:
                meanwhile(step)
            step += 1
            QTest.qWait(20)
        sampler.active = False
        took = time.perf_counter() - start
        song = shows._get_current_position() - position
        QTest.qWait(150)
        collect()
        gaps = [1000 * (b - a) for a, b in zip(answers, answers[1:])]
        figures = {"phase": name,
                   "window": f"{window.width()}x{window.height()}",
                   "tick": summary(remote or ticks),
                   "edit": summary(delays), "edits": len(delays),
                   "restarts": len(getattr(
                       window._output_arbiter, "restarts", ())) - restarts,
                   "stall": summary(gaps),
                   "fps": round(len(pictures) / took, 1),
                   "picture": summary(pictures),
                   "song speed": round(song / took, 2)
                   if shows.is_playing else 0.0}
        other.wait(20)
        figures.update(json.loads(other.stdout.read()))
        result["phases"].append(figures)
        print("done:", name, flush=True)

    def to(name):
        window.tabWidget.setCurrentIndex(TABS.index(name))

    def mouse(widget, kind, at, buttons):
        app.sendEvent(widget, QMouseEvent(
            kind, QPointF(at), QPointF(widget.mapToGlobal(at)),
            Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove
            else Qt.MouseButton.LeftButton, buttons,
            Qt.KeyboardModifier.NoModifier))

    def drag(step):
        """An envelope of the first lane is dragged to and fro."""
        widget = shows.lane_widgets[0].light_block_widgets[2]
        at = QPoint(widget.width() // 2, 6)
        if step == 0:
            mouse(widget, QEvent.Type.MouseButtonPress, at,
                  Qt.MouseButton.LeftButton)
        mouse(widget, QEvent.Type.MouseMove,
              at + QPoint(4 if step // 10 % 2 else -4, 0),
              Qt.MouseButton.LeftButton)

    def edit_and_autosave(step):
        """Something changed, and the timer of the autosave comes."""
        if step % 40 == 0:
            window.config.fixtures[0].x += 0.01
            window._autosave_tick()

    def move(step):
        """A block of the first lane is moved; how long until it is sent."""
        from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
        arbiter = window._output_arbiter
        if step % 6:
            return
        lane = shows.lane_widgets[step // 6 % len(shows.lane_widgets)].lane
        block, by = lane.light_blocks[2], 0.01 if step // 6 % 2 else -0.01
        with TIMELINE_EDIT_LOCK.of(lane):
            block.start_time += by
            block.end_time += by
            for parts in (block.dimmer_blocks, block.colour_blocks,
                          block.movement_blocks, block.special_blocks):
                for part in parts:
                    part.start_time += by
                    part.end_time += by
        if hasattr(arbiter, "tell"):
            edited.append(time.monotonic())

    # The timer of the window finds the change and sends it. A mark right
    # behind it says when the first frame with it was out.
    edited, on_the_way = [], []

    def with_marks(link):
        send = link.send

        def sent(kind, *arguments):
            send(kind, *arguments)
            if edited and kind == "all" and any(
                    message[0] == "lanes" for message in arguments[0]):
                on_the_way.append(edited[0])
                send("mark", edited[0])
                edited.clear()
        link.send = sent

    def collect():
        marks = getattr(window._output_arbiter, "marks", {})
        for number in on_the_way:
            if number in marks:
                delays.append(1000 * (marks.pop(number) - number))
        on_the_way.clear()

    def groups(step):
        if step % 40 == 0:
            # Another name counts as a change of the rig.
            window.config.fixtures[0].name += "x"
            window.on_groups_changed()

    to("universes")
    window._toggle_artnet()
    phase("idle")
    # As with a chased time code: the song plays on when its tab is left.
    shows._chase_armed = True
    shows._seek_to(3.5)
    shows._start_playback()
    phase("play, setup tab")
    to("timeline")
    phase("play, timeline and 3D")
    if "play, timeline and faster 3D" in only:
        usual = os.environ.get("LAMP_DRAWING", "")
        os.environ["LAMP_DRAWING"] = "batched"
        shows.embedded_visualizer.rebuild_lamps()
        QTest.qWait(500)
        phase("play, timeline and faster 3D")
        os.environ["LAMP_DRAWING"] = usual
        shows.embedded_visualizer.rebuild_lamps()
    phase("play, dragging a block", drag)
    if not only or "play, dragging a block" in only:
        widget = shows.lane_widgets[0].light_block_widgets[2]
        mouse(widget, QEvent.Type.MouseButtonRelease,
              QPoint(widget.width() // 2, 6), Qt.MouseButton.NoButton)
    if getattr(window._output_arbiter, "_link", None) is not None:
        with_marks(window._output_arbiter._link)
    phase("play, moving a block", move)
    phase("play, autosave", edit_and_autosave)
    shows.embedded_visualizer.hide()
    phase("play, timeline without 3D")
    shows.embedded_visualizer.show()
    to("live")
    live.select_all()
    live.touch("colour", "red_cyan")
    live.touch("look", "wave")
    phase("play and look, live tab")
    live.state.release_all()
    if only and any("output off" in name for name in only):
        # How long the window hangs when nothing calculates light.
        window._toggle_artnet()
        to("timeline")
        phase("play, timeline and 3D, output off")
        shows.embedded_visualizer.hide()
        phase("play, timeline without 3D, output off")
        shows.embedded_visualizer.show()
        window._toggle_artnet()
    phase("play, changing tabs",
          lambda step: step % 20 or window.tabWidget.setCurrentIndex(
              step // 20 % len(TABS)))
    to("fixtures")
    phase("play, groups changed", groups)
    to("timeline")
    memory("at the end", window._output_arbiter)
    from utils import user_warnings
    result["graphics"] = engine.ctx.info["GL_RENDERER"] if engine.ctx else ""
    result["warnings"] = [str(w) for w in user_warnings.get_log().entries()]
    with open(out, "w") as file:
        json.dump(result, file)
    if stacks:
        sampler.write(stacks)
    os._exit(0)             # nothing here is worth a question on closing


def _spent():
    """Seconds since the start: all cores, busy ones, our own processes."""
    with open("/proc/stat") as file:
        numbers = [int(n) for n in file.readline().split()[1:9]]
    ours = os.times()
    ticks = os.sysconf("SC_CLK_TCK")
    return (sum(numbers) / ticks,
            (sum(numbers) - numbers[3] - numbers[4]) / ticks,
            ours.children_user + ours.children_system)


def measure(universes: int, mix: str, seconds: float, only=(),
            stacks=None, switch_ms: float = 5.0,
            offscreen: bool = False, size: str = "1600x1000") -> dict:
    """Runs the app in the sandbox. ``stacks``: a file for the samples of
    the window's thread."""
    from demos.generate_large_rig import SONG, build_large_show
    from tests.desk import sandbox

    with tempfile.TemporaryDirectory() as folder:
        config = build_large_show(universes, mix)
        sound = os.path.join(folder, "silence.wav")
        with wave.open(sound, "wb") as file:
            file.setparams((1, 2, 8000, 0, "NONE", ""))
            file.writeframes(bytes(2 * 8000 * 200))
        config.songs[SONG].timeline_data.audio_file_path = sound
        project = os.path.join(folder, "large.lms")
        config.save(project)
        out = os.path.join(folder, "result.json")
        before = _spent()
        command = [sys.executable, "-W", "ignore",
                   os.path.abspath(__file__), "_inside", project, out,
                   str(seconds), os.path.abspath(stacks) if stacks else "",
                   str(switch_ms), size, *only]
        home = os.path.join(folder, "home")
        if offscreen:
            # No sandbox where there is no bubblewrap: every address in the
            # project is 127.x.
            os.makedirs(home)
            done = subprocess.run(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, timeout=900, cwd=REPO_ROOT, env={
                    **os.environ, "HOME": home, "XDG_CONFIG_HOME": home,
                    "XDG_DATA_HOME": home, "XDG_CACHE_HOME": home,
                    "SDL_AUDIODRIVER": "dummy", "QT_QPA_PLATFORM": "offscreen",
                    "LM_ARTNET_LOOPBACK_ONLY": "1"})
        else:
            done = sandbox.run(
                ["xvfb-run", "-a", "-s",
                 "-screen 0 1600x1000x24 +extension GLX", *command],
                home, timeout=900, QT_QPA_PLATFORM="xcb",
                LIBGL_ALWAYS_SOFTWARE="1",
                LD_LIBRARY_PATH=sandbox.TOOL_LIBRARIES)
        if not os.path.exists(out):
            raise SystemExit(done.stdout[-4000:])
        total, busy, ours = (b - a for a, b in zip(before, _spent()))
        with open(out) as file:
            return {**json.load(file),
                    "others": round(100 * max(0, busy - ours) / total)}


def show(universes: int, result: dict) -> None:
    print(f"\n{universes} universes, load {result['load']} percent, "
          f"by others meanwhile {result['others']}")
    print("  " + "  ".join(f"{k} {v}" for k, v in result["times"].items()))
    print("  memory mb  " + "  ".join(
        f"{k} {v}" for k, v in result["memory mb"].items()))
    head = ("phase", "rate", "gap med", "p95", "p99", "worst", "tick med",
            "p95", "worst", "stall p95", "worst", "fps", "picture", "song",
            "window")
    widths = (38, 5, 7, 6, 6, 6, 8, 6, 6, 9, 6, 5, 7, 5, 9)

    def row(cells):
        print("  ".join(str(c).rjust(w) for c, w in zip(cells, widths)))
    row(head)
    for p in result["phases"]:
        gap, tick, stall = p.get("gap", {}), p["tick"], p["stall"]
        row((p["phase"], p.get("rate", 0),
             *(round(gap.get(k, 0), 1)
               for k in ("median", "p95", "p99", "worst")),
             *(round(tick[k], 1) for k in ("median", "p95", "worst")),
             round(stall["p95"]), round(stall["worst"]), p["fps"],
             round(p["picture"]["median"], 1), p["song speed"],
             p["window"]))
        if p.get("restarts"):
            print("    THE OUTPUT PROCESS WAS RESTARTED", p["restarts"])
        if p.get("edits"):
            print("    edits to the wire:", p["edits"], p["edit"])
    for warning in result["warnings"]:
        print("  warning:", warning)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_quick"]:          # scripts/nuc_check.py
        project, out, seconds, *only = argv[1:]
        inside(project, out, float(seconds), "", "1600x1000", only, False)
        return 0
    if argv[:1] == ["_inside"]:
        sys.setswitchinterval(float(argv[5]) / 1000)
        inside(argv[1], argv[2], float(argv[3]), argv[4], argv[6],
               argv[7:])
        return 0
    from scripts.benchmark_universes import load, machine
    from tests.desk import sandbox
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--universes", type=int, nargs="+",
                        default=[3, 10, 20])
    parser.add_argument("--mix", default="mixed")
    parser.add_argument("--seconds", type=float, default=5.0)
    parser.add_argument("--only", nargs="+", default=[],
                        help="these phases, by name")
    parser.add_argument("--stacks", metavar="FILE",
                        help="write what the window's thread was doing "
                             "during the phases, one line per call stack")
    parser.add_argument("--switch-ms", type=float, default=5.0,
                        help="how long a thread may keep Python to itself "
                             "(sys.setswitchinterval; Python has 5)")
    parser.add_argument("--offscreen", action="store_true",
                        help="without a virtual screen and a sandbox, so "
                             "without a 3D picture (for the cluster)")
    parser.add_argument("--window", default="1600x1000", metavar="SIZE",
                        help="hold the window at this size, or 'free'")
    parser.add_argument("--json")
    args = parser.parse_args(argv)
    reason = None if args.offscreen else sandbox.missing("xvfb-run")
    if reason:
        print(reason)
        return 1
    about, results = machine(), []
    print("  ".join(f"{key} {value}" for key, value in about.items()))
    for universes in args.universes:
        before = load()
        result = measure(universes, args.mix, args.seconds, args.only,
                         args.stacks, args.switch_ms, args.offscreen,
                         args.window)
        result.update(universes=universes, mix=args.mix, load=before)
        results.append(result)
        show(universes, result)
    if args.json:
        with open(args.json, "w") as file:
            json.dump({"machine": about, "what": "window",
                       "results": results}, file, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
