"""The two ways to draw the lamps in 3D: same picture, and how fast?

    python scripts/compare_lamp_drawing.py pictures [--rigs RIG ...] [--out DIR]
    python scripts/compare_lamp_drawing.py speed    [--universes 3 20]

A rig is a demo file (demos/rigs, demos/shows), ``large:UNIVERSES:MIX``,
``each`` (one lamp of every bundled type and mode in a grid), or
``text:bars``, ``text:panels``, ``text:strips`` (a text that runs over upright
LED bars, 5x5 panels or sunstrips, played from the timeline). ``pictures``
renders each rig with several DMX states from several camera positions, with
floor, HDR buffer and tone mapping as the window does, once per way, and
prints the largest and the mean difference per colour channel (0 to 255);
--out keeps the pairs that differ by more than 8.

``speed`` draws in turns with both ways and prints the median milliseconds of
processor time of the drawing thread, which another job on the computer
disturbs less than the time on the clock, and both of them.
Headless (EGL, Linux). GALLIUM_DRIVER=llvmpipe LIBGL_ALWAYS_SOFTWARE=1 draws
with the processor.
"""
from __future__ import annotations

import argparse
import glob
import os
import sys
import threading
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

import numpy as np  # noqa: E402

SIZE = (1280, 720)
#: azimuth, elevation, share of the usual distance
CAMERAS = ((45, 30, 1.0), (225, 12, 0.6), (100, 75, 1.2), (0, 5, 0.35))


class View:
    """Floor, lamps, HDR and tone mapping, without a window."""

    def __init__(self, width, depth, size=SIZE):
        import moderngl
        from visualizer.renderer.camera import OrbitCamera
        from visualizer.renderer.hdr import HDRPipeline
        from visualizer.renderer.stage import StageRenderer
        self.ctx = moderngl.create_context(standalone=True, backend="egl")
        self.size = size
        self.target = self.ctx.framebuffer(
            [self.ctx.texture(size, 4)], self.ctx.depth_renderbuffer(size))
        self.ctx.enable(moderngl.DEPTH_TEST | moderngl.BLEND)
        self.floor = StageRenderer(self.ctx, width, depth)
        self.hdr = HDRPipeline(self.ctx)
        self.hdr.resize(*size)
        self.camera = OrbitCamera()
        self.camera.set_aspect(size[0] / size[1])
        self.camera.set_stage_size(width, depth)
        self.distance = self.camera.distance

    def look(self, azimuth, elevation, share):
        self.camera.azimuth, self.camera.elevation = azimuth, elevation
        self.camera.distance = self.distance * share
        return self.camera.get_view_projection_matrix()

    def picture(self, lamps, mvp) -> np.ndarray:
        self.hdr.bind()
        self.ctx.viewport = (0, 0, *self.size)
        self.hdr.clear(0.05, 0.05, 0.08, 1.0)
        self.floor.render(mvp)
        lamps.render(mvp)
        self.hdr.tonemap_to(self.target)
        return np.frombuffer(self.target.read(components=3), "u1").reshape(
            self.size[1], self.size[0], 3)[::-1].astype(int)


def managers(ctx, payload):
    from visualizer.renderer.batched_fixtures import BatchedFixtureManager
    from visualizer.renderer.fixtures import FixtureManager
    both = FixtureManager(ctx), BatchedFixtureManager(ctx)
    for lamps in both:
        lamps.update_fixtures(payload)
    return both


def every_type():
    """One lamp of each bundled model and mode, in three mountings."""
    import xml.etree.ElementTree as ET
    from config.models import Configuration, Fixture
    config = Configuration()
    config.stage_width, config.stage_height = 24.0, 16.0
    number = 0
    for path in sorted(glob.glob(os.path.join(REPO_ROOT, "custom_fixtures",
                                              "*.qxf"))):
        root = ET.parse(path).getroot()
        def text(name):
            return root.find(f"{{*}}{name}").text
        for mode in root.findall("{*}Mode"):
            for yaw, pitch, roll in ((0, 90, 0), (30, -90, 0), (-90, 20, 10)):
                config.fixtures.append(Fixture(
                    universe=1 + number // 4, address=1 + 128 * (number % 4),
                    manufacturer=text("Manufacturer"), model=text("Model"),
                    name=f"lamp {number}", current_mode=mode.get("Name"),
                    available_modes=[], groups=[], type="PAR",
                    x=(number % 10) * 2.2 - 10, y=number // 10 * 2.0 - 6,
                    z=1.0 + number % 4, mounting="hanging", yaw=yaw,
                    pitch=pitch, roll=roll, orientation_uses_group_default=False,
                    z_uses_group_default=False))
                number += 1
    return config


def running_text(rig: str):
    """The wall and the song of the test, and the DMX at some moments."""
    from tests.visual import test_text_in_3d as walls
    from timeline.song_structure import SongStructure
    from utils.fixture_library import get_definition
    from utils.render.offline_renderer import OfflineRenderer
    config = {"bars": walls._bars, "panels": walls._panels,
              "strips": walls._wall}[rig.split(":")[1]]()
    song = walls._song("LÖWE 5 ist da")
    player = OfflineRenderer(config, song, {
        f"{f.manufacturer}_{f.model}": get_definition(
            f.manufacturer, f.model).to_legacy_dict()
        for f in config.fixtures}, "Front")
    structure = SongStructure()
    structure.load_from_show_parts(song.parts)
    player._init_dmx(structure)
    moments = []
    for number in range(8):
        player._update_dmx_at_time(number * 0.23, structure)
        moments.append((f"text at {number * 0.23:.2f} s", {
            u: bytes(v) for u, v in player._dmx_manager.dmx_state.items()}))
    return config, moments


def load(rig: str):
    from config.models import Configuration
    from demos.generate_large_rig import build_large_show
    if rig == "each":
        return every_type()
    if rig.startswith("large:"):
        _, universes, mix = rig.split(":")
        return build_large_show(int(universes), mix)
    return Configuration.load(rig)


def states(universes):
    """DMX of each state: a name and {universe: 512 bytes}."""
    yield "no DMX yet", {}
    yield "all 0", {u: bytes(512) for u in universes}
    yield "all 255", {u: b"\xff" * 512 for u in universes}
    rng = np.random.default_rng(7)
    for number in range(3):
        yield f"random {number}", {
            u: rng.integers(0, 256, 512, np.uint8).tobytes()
            for u in universes}
    yield "random, dim", {u: rng.integers(0, 5, 512, np.uint8).tobytes()
                          for u in universes}
    yield "one universe short", {min(universes): b"\x80" * 100}


def run_pictures(args) -> int:
    from utils.tcp.protocol import VisualizerProtocol
    rigs = args.rigs or (
        ["each", "text:bars", "text:panels", "text:strips"] + sorted(glob.glob(os.path.join(REPO_ROOT, "demos", "rigs",
                                                 "*.lms")))
        + sorted(glob.glob(os.path.join(REPO_ROOT, "demos", "rigs", "*.yaml")))
        + [f"large:3:{m}" for m in ("mixed", "heads", "pixels", "washes")]
        + ["large:20:mixed"])
    print(f"{'rig':<26}{'state':<20}{'max':>5}{'mean':>10}{'>1':>8}"
          f"{'>8':>6}{'control: max':>14}{'>1':>6}{'>8':>6}"
          f"  (pixels of {SIZE[0] * SIZE[1]}, worst camera)")
    worst = 0
    for rig in rigs:
        if rig.startswith("text:"):
            config, moments = running_text(rig)
        else:
            config, moments = load(rig), None
        payload = VisualizerProtocol.build_fixtures_payload(config)
        view = View(config.stage_width, config.stage_height)
        old, new = managers(view.ctx, payload)
        assert not new._own and new._batches, [lamp.name for lamp in new._own]
        name = os.path.basename(rig)
        for state, values in moments or states(
                {f["universe"] for f in payload}):
            for universe, data in values.items():
                old.update_dmx(universe, data)
                new.update_dmx(universe, data)
            figures = []
            for number, camera in enumerate(CAMERAS):
                mvp = view.look(*camera)
                a, b = view.picture(old, mvp), view.picture(new, mvp)
                gap = np.abs(a - b)
                pixel = gap.max(axis=2)
                # Today's drawing against itself, the camera turned by a
                # millionth of a degree: what rounding alone can change.
                turned = np.abs(a - view.picture(old, view.look(
                    camera[0] + 1e-6, *camera[1:]))).max(axis=2)
                figures.append((int(gap.max()), float(gap.mean()),
                                int((pixel > 1).sum()),
                                int((pixel > 8).sum()), int(turned.max()),
                                int((turned > 1).sum()),
                                int((turned > 8).sum())))
                if args.out and (gap.max() > 8 or args.keep):
                    from PIL import Image
                    os.makedirs(args.out, exist_ok=True)
                    Image.fromarray(np.vstack([a, b, np.minimum(
                        255, gap * 8)]).astype("u1")).save(os.path.join(
                            args.out, f"{name.replace(':', '-')}-"
                            f"{state.replace(' ', '_')}-{number}.png"))
            most = [max(column) for column in zip(*figures)]
            worst = max(worst, most[0])
            print(f"{name:<26}{state:<20}{most[0]:>5}{most[1]:>10.5f}"
                  f"{most[2]:>8}{most[3]:>6}{most[4]:>14}{most[5]:>6}"
                  f"{most[6]:>6}", flush=True)
        old.release()
        new.release()
        view.ctx.release()
    print("largest difference", worst)
    return 0


def run_speed(args) -> int:
    from scripts.benchmark_universes import START_S, Rig
    from demos.generate_large_rig import build_large_show
    from utils.tcp.protocol import VisualizerProtocol
    for universes in args.universes:
        config = build_large_show(universes, args.mix)
        rig = Rig(config)
        rig.set_scene("show+look")
        moving = []
        for number in range(8):
            rig.position = START_S + number / 2
            moving.append({u: bytes(v) for u, v in rig.arbiter.tick_once(
                1 + number / 2).items()})
        rig.close()
        payload = VisualizerProtocol.build_fixtures_payload(config)
        view = View(config.stage_width, config.stage_height,
                    tuple(args.size))
        mvp = view.look(45, 30, 1.0)
        old, new = managers(view.ctx, payload)
        view.target.use()
        figures = {}
        for turn in range(args.rounds):
            for name, lamps in (("today", old), ("batched", new)):
                for frame in range(40):
                    # The first pictures after a change are not counted.
                    figures.setdefault(name, [])
                    a = time.perf_counter(), time.thread_time()
                    for universe, data in moving[frame % 8].items():
                        lamps.update_dmx(universe, data)
                    b = time.perf_counter(), time.thread_time()
                    view.hdr.bind()
                    view.hdr.clear(0.05, 0.05, 0.08, 1.0)
                    c = time.perf_counter(), time.thread_time()
                    lamps.render(mvp)
                    d = time.perf_counter(), time.thread_time()
                    lamps.render(mvp)       # the camera turns, same DMX
                    e = time.perf_counter(), time.thread_time()
                    view.ctx.finish()
                    f = time.perf_counter(), time.thread_time()
                    if frame > 2:
                        figures[name].append([
                            1000 * (y[k] - x[k]) for k in (1, 0) for x, y in
                            ((a, b), (c, d), (d, e), (e, f))])
        print(f"{universes} universes, {len(payload)} lamps, "
              f"{view.ctx.info['GL_RENDERER'][:60]}, "
              f"load {os.getloadavg()[0]:.0f}")
        print(f"  {'median ms':<10}{'':>6}{'new DMX':>9}{'drawing':>9}"
              f"{'same DMX':>10}{'card':>8}")
        for name, rows in figures.items():
            low = np.median(rows, axis=0)
            for label, part in (("cpu", low[:4]), ("clock", low[4:])):
                print(f"  {name:<10}{label:>6}{part[0]:>9.2f}{part[1]:>9.2f}"
                      f"{part[2]:>10.2f}{part[3]:>8.2f}")
        print(f"  batched: {new.draw_calls} draw calls, "
              f"{len(new._batches)} types")
        for name, lamps in (("today", old), ("batched", new)):
            view.hdr.bind()
            view.ctx.finish()
            spent = []
            for _ in range(20):
                query = view.ctx.query(samples=True, time=True,
                                       primitives=True)
                view.hdr.clear(0.05, 0.05, 0.08, 1.0)
                with query:
                    lamps.render(mvp)
                view.ctx.finish()
                spent.append(query.elapsed / 1e6)
            print(f"  graphics chip, {name}: {np.median(spent):.2f} ms, "
                  f"{query.samples / 1e6:.2f} million pixels drawn at "
                  f"{view.size[0]} x {view.size[1]}, "
                  f"{query.primitives} triangles")
        for name, lamps in (("today", old), ("batched", new)):
            moved = [dict(f, position=dict(f["position"])) for f in payload]
            moved[0]["position"]["x"] += 0.5
            start = time.thread_time()
            lamps.update_fixtures(moved)
            print(f"  one lamp moved, {name}: "
                  f"{1000 * (time.thread_time() - start):.1f} ms cpu")
        if args.waiting:
            for name, lamps in (("nothing", None), ("today", old),
                                ("batched", new)):
                late = waiting(view, lamps, moving, mvp)
                print(f"  another thread waits while drawing, {name}: median "
                      f"{np.median(late):.2f}, p95 "
                      f"{np.percentile(late, 95):.2f}, worst "
                      f"{late.max():.2f} ms")
        old.release()
        new.release()
        view.ctx.release()
    return 0


def waiting(view, lamps, moving, mvp, seconds=5.0) -> np.ndarray:
    """Draws 60 pictures a second. How much too late does another Python
    thread come back that sleeps until its next frame, as the output does?"""
    from visualizer.renderer.gl_state import _load_gl_lib
    # Called this way it waits for the card without keeping Python, as Qt
    # does when it shows the picture; ctx.finish() would keep it.
    finish = _load_gl_lib().glFinish
    late, stop = [], threading.Event()

    def output():
        due = time.perf_counter()
        while not stop.is_set():
            due += 1 / 44
            time.sleep(max(0.0, due - time.perf_counter()))
            late.append(1000 * (time.perf_counter() - due))
    thread = threading.Thread(target=output)
    thread.start()
    begin = time.perf_counter()
    frame = 0
    while time.perf_counter() - begin < seconds:
        if lamps is not None:
            for universe, data in moving[frame % 8].items():
                lamps.update_dmx(universe, data)
            view.hdr.bind()
            view.hdr.clear(0.05, 0.05, 0.08, 1.0)
            lamps.render(mvp)
            finish()
        frame += 1
        time.sleep(max(0.0, begin + frame / 60 - time.perf_counter()))
    stop.set()
    thread.join()
    return np.array(late)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=("pictures", "speed"))
    parser.add_argument("--rigs", nargs="*")
    parser.add_argument("--out")
    parser.add_argument("--keep", action="store_true",
                        help="keep every pair of pictures")
    parser.add_argument("--universes", nargs="*", type=int, default=[3, 20])
    parser.add_argument("--mix", default="mixed")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--size", nargs=2, type=int, default=SIZE)
    parser.add_argument("--waiting", action="store_true",
                        help="also: how long another Python thread waits")
    args = parser.parse_args(argv)
    return run_pictures(args) if args.what == "pictures" else run_speed(args)


if __name__ == "__main__":
    sys.exit(main())
