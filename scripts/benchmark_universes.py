"""How long a frame of light takes, by the size of the rig.

The output has 22.7 ms for each frame (44 Hz). This builds rigs of any size
(demos/generate_large_rig.py), runs the REAL output path on them and prints
what each part of a frame costs, so that two versions can be compared.

    python scripts/benchmark_universes.py ticks          frame by frame
    python scripts/benchmark_universes.py wire           the running loop
    python scripts/benchmark_universes.py project        load, save, export
    python scripts/benchmark_universes.py 3d             the 3D view
    python scripts/benchmark_universes.py viewer         the separate viewer

Options (all of them take lists):
    --universes 1 3 5 10 16 20 32   --mix mixed heads pixels washes
    --scenes timeline look ...      --json FILE    --profile (ticks only)
    --seconds N (wire)              length of each measurement

``ticks`` calls the arbiter for one frame after another, as fast as it can,
and times each part inside it. ``wire`` lets the loop run in real time and
reads, in ANOTHER process, when the packets arrive (time stamps of the
kernel); once alone and once beside a thread that always has something to
do in Python, as a busy window does. The window itself is measured by
scripts/benchmark_window.py.

Everything is sent to 127.x addresses; any other target is refused
(LoopbackSender). Close to nothing else should run meanwhile: ``--quiet 20``
waits before each measurement until the rest of the computer uses less than
20 percent of it (ten minutes at most), and "load" says how much it was. On a
busy computer go by "cpu": the time the thread itself worked, without the
time it waited for a core.
"""
from __future__ import annotations

import argparse
import cProfile
import gc
import json
import os
import platform
import pstats
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

import numpy as np  # noqa: E402

from demos.generate_large_rig import (  # noqa: E402
    MIXES, NODE, SONG, build_large_show,
)
from utils.artnet import arbiter as arbiter_module  # noqa: E402
from utils.artnet.sender import ArtNetSender  # noqa: E402

UNIVERSES = (1, 3, 5, 10, 16, 20, 32)
BUDGET_MS = 1000.0 / arbiter_module.TICK_HZ
START_S = 3.5           # in the song: colour crossfades and ramps follow
TICKS = 110             # every second frame of five seconds of show

#: What is on in each scene: (timeline, looks, intensity FX and shapes,
#: stagger of the shapes in percent, grandmaster).
SCENES = {
    "idle": (False, None, False, 0, 100),
    "timeline": (True, None, False, 0, 100),
    "swatch": (False, "swatch", False, 0, 100),
    "look": (False, "look", False, 0, 100),
    "effects": (False, "swatch", True, 0, 100),
    "effects-stagger": (False, "swatch", True, 50, 100),
    "show+look": (True, "look", False, 0, 80),
    "all": (True, "look", True, 0, 80),
}
PARTS = ("table", "playback", "live", "merge", "references", "yoke", "send",
         "mirror", "3d hook")


class LoopbackSender(ArtNetSender):
    """The real sender, which cannot be pointed at a network."""

    @property
    def target_ip(self):
        return self._target_ip

    @target_ip.setter
    def target_ip(self, ip):
        if not str(ip).startswith("127."):
            raise ValueError(f"only 127.x addresses here, not {ip}")
        self._target_ip = ip


class Rig:
    """The output of the app without its window: arbiter, song playback and
    Live layer, wired as gui/gui.py and the Shows tab do. ``engine``: which
    code makes the light (utils/artnet/light_engine.py). ``remote``: it is
    made in the output process (utils/artnet/output_remote.py)."""

    def __init__(self, config, port=ArtNetSender.ARTNET_PORT, song=SONG,
                 engine=None, remote=False):
        from gui.tabs.live_tab import COLOUR_SWATCHES, LiveState
        from riffs.riff_library import RiffLibrary
        from timeline.song_structure import SongStructure
        from utils.artnet.dmx_manager import DMXManager
        from utils.artnet.live_engine import (
            LiveEngine, LiveGroupEffectsBinder, LiveMovementBinder)
        from utils.artnet.live_layer import LiveBuskLayer
        from utils.artnet.shows_artnet_controller import ShowsArtNetController
        from utils.fixture_utils import load_fixture_definitions_from_qlc

        self.config = config
        song = config.songs[song]
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        definitions = load_fixture_definitions_from_qlc(
            {(f.manufacturer, f.model) for f in config.fixtures})
        self.sender = LoopbackSender(NODE, port)
        self.mirror = LoopbackSender("127.0.0.1", port)
        if remote:
            from utils.artnet.output_remote import RemoteOutputArbiter
            self.arbiter = RemoteOutputArbiter(config, lambda: config)
            self.arbiter._sender.close()
            self.arbiter._sender = self.sender
            self.arbiter.set_target_ip(NODE)
        else:
            self.arbiter = arbiter_module.OutputArbiter(
                config, self.sender, engine=engine)
        self.arbiter.set_broadcast_mirror(True, self.mirror)

        def manager(structure, config_override=None):
            return DMXManager(config_override or config, definitions,
                              structure, emit_safe_idle=False)

        self.state = LiveState()
        self.state.update_from_config(config.groups)    # the submasters
        self.engine = LiveEngine(manager, lazy=self.arbiter.uses_table)
        riffs = self.riffs = RiffLibrary().riffs
        self.swatches = [swatch[0] for swatch in COLOUR_SWATCHES]
        self.binders = (
            LiveGroupEffectsBinder(
                self.state, self.engine, lambda: config, riffs.get,
                category="intensity", state_attr="intensities",
                record_kind="intensity"),
            LiveMovementBinder(self.state, self.engine, lambda: config))
        self.live = LiveBuskLayer(
            self.state, lambda: config, COLOUR_SWATCHES, engine=self.engine,
            shape_groups_provider=self.binders[1].active_groups,
            dimmer_groups_provider=self.binders[0].dimmer_groups)
        self.arbiter.set_live_layer(self.live)
        if remote:
            self.arbiter.attach_live(
                self.state, COLOUR_SWATCHES, riffs.get,
                lambda key: self.live._scene_provider
                and self.live._scene_provider(key))
        self.frames_3d = 0
        self.player = getattr(
            self.arbiter, "player_class", ShowsArtNetController)(
            config, definitions, structure, local_dmx_callback=self._hook,
            arbiter=self.arbiter)
        self.player.set_light_lanes(song.timeline_data.lanes)
        self.position = START_S
        self.player.set_position_callback(lambda: self.position)

    def _hook(self, _universe, _values):
        self.frames_3d += 1

    def sync_live(self) -> None:
        """What the Live tab does after a change. A name nobody knows would
        only stay dark there; here it would falsify a measurement."""
        from effects.content import POOL_PREFIX
        from effects.looks import LOOK_REGISTRY
        from effects.movement_effects import MOVEMENT_REGISTRY
        for names, known in (
                (self.state.colours, self.swatches),
                (self.state.looks, {*LOOK_REGISTRY, *(
                    POOL_PREFIX + name for name in self.config.look_pool)}),
                (self.state.intensities, self.riffs),
                (self.state.shapes, MOVEMENT_REGISTRY)):
            unknown = set(names.values()) - set(known)
            if unknown:
                raise ValueError(f"unknown on the Live tab: {sorted(unknown)}")
        for binder in self.binders:
            binder.sync()

    def set_scene(self, name: str) -> None:
        timeline, light, effects, stagger, grand = SCENES[name]
        state, groups = self.state, list(self.config.groups)
        state.release_all()
        if light:
            state.colours.update(dict.fromkeys(groups, "red_cyan"))
        if light == "look":
            state.looks.update(dict.fromkeys(groups, "wave"))
        if effects:
            state.intensities.update(
                dict.fromkeys(groups, "intensity/Pulse"))
            state.shapes.update(dict.fromkeys(groups, "circle"))
        state.shape_stagger = stagger
        self.sync_live()
        self.arbiter.set_grandmaster(grand)
        self.player.stop_playback()
        if timeline:
            self.player.output_enabled = True
            self.player.start_playback()

    def close(self) -> None:
        self.player.cleanup()
        self.arbiter.shutdown()


class Stopwatch:
    """Times the parts of a frame where they are called."""

    def __init__(self, rig: Rig):
        self.now = dict.fromkeys(PARTS, 0.0)
        self._undo = []
        for part, owner, name in (
                ("table", rig.arbiter, "_table_frames"),
                ("playback", rig.player, "render"),
                ("live", rig.live, "render"),
                ("merge", arbiter_module, "compose"),
                ("references", arbiter_module, "merge_pan_references"),
                ("yoke", rig.arbiter, "_hardware_frame"),
                ("send", rig.sender, "send_dmx"),
                ("mirror", rig.mirror, "send_dmx")):
            self._wrap(part, owner, name)

    def _wrap(self, part, owner, name):
        inner, now, clock = getattr(owner, name), self.now, time.perf_counter
        own = name in vars(owner)

        def timed(*args, **kwargs):
            start = clock()
            try:
                return inner(*args, **kwargs)
            finally:
                now[part] += clock() - start

        setattr(owner, name, timed)
        self._undo.append(lambda: setattr(owner, name, inner) if own
                          else delattr(owner, name))

    def take(self) -> dict:
        taken = dict(self.now)
        self.now.update(dict.fromkeys(self.now, 0.0))
        return taken

    def remove(self) -> None:
        for undo in self._undo:
            undo()


def summary(values) -> dict:
    """Median, 95th and 99th percentile and the worst, as given."""
    values = np.asarray(values, dtype=float)
    if not len(values):
        return dict.fromkeys(("median", "p95", "p99", "worst"), 0.0)
    middle, p95, p99 = np.percentile(values, (50, 95, 99))
    return {"median": round(float(middle), 3), "p95": round(float(p95), 3),
            "p99": round(float(p99), 3), "worst": round(float(values.max()), 3)}


def size_of(config) -> dict:
    lanes = config.songs[SONG].timeline_data.lanes
    return {"universes": len(config.universes),
            "fixtures": len(config.fixtures), "groups": len(config.groups),
            "lanes": len(lanes)}


def measure_ticks(rig: Rig, scene: str, ticks: int = TICKS) -> dict:
    """``ticks`` frames over the same five seconds of the show, however
    long each one takes."""
    rig.set_scene(scene)
    now, step = 1000.0, 5.0 / ticks
    rig.position = START_S
    rig.arbiter.tick_once(now)          # builds what is kept between frames
    watch = Stopwatch(rig)
    totals, cpu, parts = [], [], {part: [] for part in PARTS}
    try:
        for number in range(1, ticks + 1):
            rig.position = START_S + number * step
            start, used = time.perf_counter(), time.thread_time()
            rig.arbiter.tick_once(now + number * step)
            cpu.append((time.thread_time() - used) * 1000)
            totals.append((time.perf_counter() - start) * 1000)
            for part, spent in watch.take().items():
                parts[part].append(spent * 1000)
    finally:
        watch.remove()
    result = {"scene": scene, "ticks": len(totals), **summary(totals),
              "cpu": summary(cpu)}
    result["over budget"] = round(
        sum(t > BUDGET_MS for t in totals) / len(totals), 3)
    result["parts"] = {part: summary(spent)["median"]
                       for part, spent in parts.items() if any(spent)}
    return result


# -- the running loop, seen from outside -------------------------------------

_SO_TIMESTAMPNS = getattr(socket, "SO_TIMESTAMPNS", 35)     # Linux


def receive(port: int, seconds: float) -> None:
    """The other process: every packet that arrives at the node, with the
    time the kernel got it. Prints one JSON line."""
    node = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    stamps = sys.platform.startswith("linux")
    if stamps:
        node.setsockopt(socket.SOL_SOCKET, _SO_TIMESTAMPNS, 1)
    node.bind((NODE, port))
    node.settimeout(0.2)
    print("ready", flush=True)
    arrived = []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if stamps:
                data, extra, _flags, _from = node.recvmsg(1024, 128)
                whole, rest = struct.unpack("qq", extra[0][2][:16])
                at = whole + rest * 1e-9
            else:
                data, at = node.recv(1024), time.perf_counter()
        except socket.timeout:
            continue
        arrived.append((at, struct.unpack("<H", data[14:16])[0], data[12]))
    print(json.dumps(wire_figures(arrived)), flush=True)


def wire_figures(arrived) -> dict:
    """From (time, universe, sequence) of each packet: how regular one
    universe is, and how long the packets of one frame take."""
    by_universe = {}
    for at, universe, _sequence in arrived:
        by_universe.setdefault(universe, []).append(at)
    if not by_universe:
        return {"packets": 0}
    gaps = [1000 * (b - a) for times in by_universe.values()
            for a, b in zip(times, times[1:])]
    first = min(by_universe)
    bursts, start, last = [], None, None
    for at, universe, _sequence in arrived:
        if universe == first:
            if start is not None:
                bursts.append(1000 * (last - start))
            start = at
        last = at
    span = arrived[-1][0] - arrived[0][0]
    return {"packets": len(arrived), "universes": len(by_universe),
            "rate": round((len(by_universe[first]) - 1) / span, 1)
            if span else 0.0,
            "gap": summary(gaps), "burst": summary(bursts)}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind((NODE, 0))
        return probe.getsockname()[1]


def measure_wire(config, scene: str, seconds: float, busy: bool) -> dict:
    port = _free_port()
    rig = Rig(config, port)
    rig.set_scene(scene)
    began = time.perf_counter()
    rig.player.set_position_callback(
        lambda: START_S + (time.perf_counter() - began) % 60)
    rig.arbiter.tick_once(time.monotonic())
    other = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "_receive", str(port),
         str(seconds)], stdout=subprocess.PIPE, text=True)
    stop = threading.Event()

    def work():
        numbers = list(range(1000))
        while not stop.is_set():
            sum(n * n for n in numbers)

    try:
        assert other.stdout.readline().strip() == "ready"
        rig.arbiter.start("benchmark")
        if busy:
            threading.Thread(target=work, daemon=True).start()
        line = other.stdout.readline()
    finally:
        stop.set()
        rig.close()
        other.wait(10)
    return {"scene": scene, "busy": busy, **json.loads(line)}


# -- the project file ----------------------------------------------------------

def measure_project(universes: int, mix: str, songs: int = 1) -> dict:
    """Seconds for what the app does with the whole project."""
    import pickle
    from config.models import Configuration
    from utils.artnet.arbiter import universe_mapping_from_config
    from utils.artnet.dmx_manager import DMXManager
    from utils.create_workspace import create_qlc_workspace
    from utils.tcp.protocol import VisualizerProtocol

    def timed(work):
        start = time.perf_counter()
        result = work()
        return round(time.perf_counter() - start, 4), result

    config = build_large_show(universes, mix, songs=songs)
    result = {**size_of(config), "songs": songs}
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "large.lms")
        result["save"], _ = timed(lambda: config.save(path))
        result["file mb"] = round(os.path.getsize(path) / 1e6, 2)
        result["load"], config = timed(lambda: Configuration.load(path))
        result["fingerprint"], data = timed(
            lambda: pickle.dumps(config, 5))
        result["snapshot mb"] = round(len(data) / 1e6, 2)
        result["channel maps"], _ = timed(
            lambda: DMXManager.build_fixture_maps(config))
        result["3d payload"], _ = timed(
            lambda: VisualizerProtocol.build_fixtures_payload(config))
        universe_mapping_from_config(config)
        result["garbage"], _ = timed(gc.collect)
        out = os.path.join(folder, "large.qxw")
        result["export"], _ = timed(
            lambda: create_qlc_workspace(config, output_path=out))
        if os.path.exists(out):
            result["export mb"] = round(os.path.getsize(out) / 1e6, 2)
            with open(out, encoding="utf-8") as file:
                text = file.read()
            result["functions"] = text.count("<Function ")
            result["steps"] = text.count("<Step ")
    return result


# -- the 3D view on the graphics card -----------------------------------------

class Picture:
    """The 3D view, 1280 x 720, without a window. Linux only (EGL)."""

    def __init__(self, config):
        import moderngl
        from utils.tcp.protocol import VisualizerProtocol
        from visualizer.renderer.camera import OrbitCamera
        from visualizer.lamp_drawing import create_fixture_manager

        self.ctx = moderngl.create_context(standalone=True, backend="egl")
        size = (1280, 720)
        self.target = self.ctx.framebuffer(
            [self.ctx.texture(size, 4, dtype="f2")],
            self.ctx.depth_renderbuffer(size))
        self.target.use()
        self.ctx.enable(moderngl.DEPTH_TEST | moderngl.BLEND)
        camera = OrbitCamera()
        camera.set_aspect(size[0] / size[1])
        camera.set_stage_size(config.stage_width, config.stage_height)
        self.view = camera.get_view_projection_matrix()
        self.lamps = create_fixture_manager(self.ctx)
        self.lamps.update_fixtures(
            VisualizerProtocol.build_fixtures_payload(config))
        self.ctx.finish()

    def draw(self) -> None:
        self.target.clear(0.05, 0.05, 0.08, 1.0)
        self.lamps.render(self.view)

    def close(self) -> None:
        self.lamps.release()
        self.ctx.release()


def measure_3d(universes: int, mix: str, frames: int = 120) -> dict:
    """Milliseconds for one picture: new DMX for every lamp, then the
    drawing until the card is done."""
    config = build_large_show(universes, mix)
    rig = Rig(config)
    rig.set_scene("show+look")
    moving = []
    for number in range(8):
        rig.position = START_S + number / 2
        moving.append({u: bytes(v) for u, v in
                       rig.arbiter.tick_once(1 + number / 2).items()})
    rig.close()

    start = time.perf_counter()
    picture = Picture(config)
    built = time.perf_counter() - start
    feeding, drawing, waiting = [], [], []
    for number in range(frames):
        a = time.perf_counter()
        for universe, values in moving[number % len(moving)].items():
            picture.lamps.update_dmx(universe, values)
        b = time.perf_counter()
        picture.draw()
        c = time.perf_counter()
        picture.ctx.finish()
        d = time.perf_counter()
        feeding.append(1000 * (b - a))
        drawing.append(1000 * (c - b))
        waiting.append(1000 * (d - c))
    result = {**size_of(config), "card": picture.ctx.info["GL_RENDERER"],
              "build s": round(built, 2), "dmx": summary(feeding),
              "draw calls": summary(drawing), "card busy": summary(waiting)}
    picture.close()
    return result


def feed(port: int, universes: int, seconds: float) -> None:
    """The other process: a desk that sends ``universes`` at 44 Hz."""
    sender = LoopbackSender("127.0.0.1", port)
    values = [bytes((n * 7 + c) % 256 for c in range(512)) for n in range(9)]
    start, sent = time.perf_counter(), 0
    for frame in range(int(seconds * arbiter_module.TICK_HZ)):
        for universe in range(universes):
            sent += sender.send_dmx(universe, values[frame % 9], force=True)
        ahead = start + (frame + 1) / arbiter_module.TICK_HZ \
            - time.perf_counter()
        time.sleep(max(0.0, ahead))
    print(sent, flush=True)


def measure_viewer(universes: int, mix: str, seconds: float) -> dict:
    """The separate viewer: its real listener, its lamps and its drawing 60
    times a second. How many packets get lost, how late the newest is."""
    from PyQt6.QtCore import QCoreApplication, QElapsedTimer, Qt, QTimer
    from visualizer.artnet.listener import ArtNetListener

    app = QCoreApplication.instance() or QCoreApplication([])
    picture = Picture(build_large_show(universes, mix))
    port = _free_port()
    listener = ArtNetListener(port)
    drawn, applied, waiting = [], [0], []

    def apply(universe, values):
        applied[0] += 1
        waiting.append(listener.packets_received - applied[0])
        picture.lamps.update_dmx(universe + 1, values)

    def draw():
        picture.draw()
        picture.ctx.finish()
        drawn.append(time.perf_counter())
    listener.dmx_received.connect(apply, Qt.ConnectionType.QueuedConnection)
    timer = QTimer()
    timer.timeout.connect(draw)
    assert listener.start()
    timer.start(16)
    other = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "_feed", str(port),
         str(universes), str(seconds)], stdout=subprocess.PIPE, text=True)
    while other.poll() is None:
        app.processEvents()
        time.sleep(0.0005)
    clock = QElapsedTimer()
    clock.start()
    while not clock.hasExpired(500):
        app.processEvents()
    sent = int(other.stdout.read())
    timer.stop()
    listener.stop()
    figures = {"universes": universes, "sent": sent,
               "received": listener.packets_received,
               "lost percent": round(
                   100 * (1 - listener.packets_received / sent), 1),
               "waiting": summary(waiting),
               "fps": round((len(drawn) - 1) / (drawn[-1] - drawn[0]), 1)}
    picture.close()
    return figures


def run_viewer(args, results) -> None:
    for mix in args.mix:
        for universes in args.universes:
            before = settle(args.quiet)
            figures = measure_viewer(universes, mix, args.seconds)
            figures.update(mix=mix, load=before)
            results.append(figures)
            print("  ".join(f"{key} {value}"
                            for key, value in figures.items()))


def run_3d(args, results) -> None:
    for mix in args.mix:
        for universes in args.universes:
            before = settle(args.quiet)
            figures = measure_3d(universes, mix)
            figures.update(mix=mix, load=before)
            results.append(figures)
            print("  ".join(
                f"{key} {value['median'] if isinstance(value, dict) else value}"
                for key, value in figures.items()))


# -- the command line ------------------------------------------------------------

def machine() -> dict:
    model = platform.processor()
    try:
        with open("/proc/cpuinfo") as file:
            model = next(line.split(":", 1)[1].strip() for line in file
                         if line.startswith("model name"))
    except (OSError, StopIteration):
        pass
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                            cwd=REPO_ROOT, capture_output=True, text=True)
    return {"cpu": model, "cores": os.cpu_count(),
            "python": platform.python_version(),
            "commit": commit.stdout.strip(),
            "date": time.strftime("%Y-%m-%d %H:%M"), "load": load()}


def load(seconds: float = 0.5) -> float:
    """Percent of all cores in use right now; -1 where Linux is not."""
    def spent():
        with open("/proc/stat") as file:
            numbers = [int(n) for n in file.readline().split()[1:9]]
        return sum(numbers), numbers[3] + numbers[4]
    try:
        total, idle = spent()
        time.sleep(seconds)
        total2, idle2 = spent()
    except OSError:
        return -1.0
    return round(100 * (1 - (idle2 - idle) / max(1, total2 - total)))


def settle(limit, minutes: float = 10) -> float:
    """The load, once it is under ``limit`` percent (None: at once)."""
    end = time.monotonic() + 60 * minutes
    now = load()
    while limit is not None and now > limit and time.monotonic() < end:
        time.sleep(2)
        now = load(1.0)
    return now


def _row(cells, widths):
    print("  ".join(str(cell).rjust(width)
                    for cell, width in zip(cells, widths)))


def run_ticks(args, results) -> None:
    head = ("univ", "lamps", "scene", "median", "p95", "p99", "worst",
            "over", "cpu", "cpu p95", "load") + PARTS
    widths = (4, 5, 15, 7, 7, 7, 7, 5, 7, 7, 5) + tuple(
        max(6, len(part)) for part in PARTS)
    for mix in args.mix:
        print(f"\nmilliseconds for one frame, mix {mix} "
              f"(budget {BUDGET_MS:.1f})")
        _row(head, widths)
        for universes in args.universes:
            config = build_large_show(universes, mix)
            rig = Rig(config)
            for scene in args.scenes or SCENES:
                before = settle(args.quiet)
                profile = cProfile.Profile() if args.profile else None
                if profile:
                    profile.enable()
                figures = measure_ticks(rig, scene, args.ticks)
                if profile:
                    profile.disable()
                figures.update(size_of(config), mix=mix, load=before)
                results.append(figures)
                _row((universes, figures["fixtures"], scene,
                      *(f"{figures[k]:.2f}" for k in
                        ("median", "p95", "p99", "worst")),
                      f"{100 * figures['over budget']:.0f}%",
                      f"{figures['cpu']['median']:.2f}",
                      f"{figures['cpu']['p95']:.2f}",
                      figures["load"],
                      *(f"{figures['parts'].get(p, 0):.2f}"
                        for p in PARTS)), widths)
                if profile:
                    pstats.Stats(profile).sort_stats("tottime").print_stats(25)
            rig.close()


def run_wire(args, results) -> None:
    widths = (4, 15, 5, 6, 8, 8, 8, 8, 9, 9, 5)
    for mix in args.mix:
        print(f"\nthe running loop on the wire, mix {mix}: packets of one "
              "universe should be 22.7 ms apart")
        _row(("univ", "scene", "busy", "rate", "gap med", "gap p95",
              "gap p99", "worst", "burst med", "burst p99", "load"), widths)
        for universes in args.universes:
            config = build_large_show(universes, mix)
            for scene in args.scenes or ("idle", "timeline", "show+look"):
                for busy in (False, True):
                    before = settle(args.quiet)
                    figures = measure_wire(config, scene, args.seconds, busy)
                    figures.update(size_of(config), mix=mix, load=before)
                    results.append(figures)
                    gap = figures.get("gap", summary(()))
                    burst = figures.get("burst", summary(()))
                    _row((universes, scene, "yes" if busy else "no",
                          figures.get("rate", 0), gap["median"], gap["p95"],
                          gap["p99"], gap["worst"], burst["median"],
                          burst["p99"], figures["load"]), widths)


def run_project(args, results) -> None:
    for mix in args.mix:
        for universes in args.universes:
            before = settle(args.quiet)
            figures = measure_project(universes, mix, args.songs)
            figures.update(mix=mix, load=before)
            results.append(figures)
            print("  ".join(f"{key} {value}"
                            for key, value in figures.items()))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_receive"]:
        receive(int(argv[1]), float(argv[2]))
        return 0
    if argv[:1] == ["_feed"]:
        feed(int(argv[1]), int(argv[2]), float(argv[3]))
        return 0
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n", 1)[0])
    parser.add_argument("what", choices=("ticks", "wire", "project", "3d", "viewer"))
    parser.add_argument("--universes", type=int, nargs="+",
                        default=list(UNIVERSES))
    parser.add_argument("--mix", nargs="+", choices=sorted(MIXES),
                        default=["mixed"])
    parser.add_argument("--scenes", nargs="+", choices=list(SCENES))
    parser.add_argument("--ticks", type=int, default=TICKS)
    parser.add_argument("--seconds", type=float, default=4.0,
                        help="length of each wire measurement")
    parser.add_argument("--switch-ms", type=float,
                        help="how long a thread may keep Python to itself "
                             "(sys.setswitchinterval; Python has 5)")
    parser.add_argument("--songs", type=int, default=1)
    parser.add_argument("--quiet", type=float, metavar="PERCENT",
                        help="wait until the computer is less busy")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--json", help="write the figures to this file")
    args = parser.parse_args(argv)
    if args.switch_ms:
        sys.setswitchinterval(args.switch_ms / 1000)
    about = {**machine(), "switch ms": round(
        1000 * sys.getswitchinterval(), 2)}
    print("  ".join(f"{key} {value}" for key, value in about.items()))
    results = []
    {"ticks": run_ticks, "wire": run_wire,
     "project": run_project, "3d": run_3d,
     "viewer": run_viewer}[args.what](args, results)
    if args.json:
        with open(args.json, "w") as file:
            json.dump({"machine": about, "what": args.what,
                       "results": results}, file, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
