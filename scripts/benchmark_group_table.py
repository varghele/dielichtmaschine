"""What trial A costs beside the plain frame (docs/trials/a.md): taking over
an edit, a new rig, the Live tab, and a show where something starts or ends
in every single frame. Times are of the thread itself, in milliseconds. Only
"beside a busy thread" is by the clock: there another thread calculates in
Python without a pause, the worst case for a busy window. That needs two free
cores.

    python scripts/benchmark_group_table.py [universes]
"""
from __future__ import annotations

import os
import sys
import threading
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

import numpy as np  # noqa: E402

from demos.generate_large_rig import SONG, build_large_show  # noqa: E402
from scripts.frame_referee import SCENES, Today, _live  # noqa: E402
from utils.artnet.group_table.engine import TableEngine  # noqa: E402


def spent(work) -> float:
    start = time.thread_time()
    work()
    return 1000 * (time.thread_time() - start)


def tell(what: str, times) -> None:
    print(f"{what:<44} median {np.median(times):7.2f}  "
          f"worst {max(times):7.2f}")


def beside_a_busy_thread(kind, config, scene: str) -> list:
    """Milliseconds by the clock of 110 frames, with pauses between them."""
    engine = kind(config, SONG)
    playing, live = SCENES[scene]
    engine.live(**_live(**live)(config))
    done = threading.Event()

    def work():
        number = 0
        while not done.is_set():
            for _ in range(1000):
                number += 1
    threading.Thread(target=work, daemon=True).start()
    times = []
    for number in range(112):
        start = time.perf_counter()
        engine.frame(3.5 + number / 22 if playing else None,
                     1000.0 + number / 22)
        times.append(1000 * (time.perf_counter() - start))
        time.sleep(0.01)
    done.set()
    engine.close()
    return times[2:]


def crossfade_movements(config) -> int:
    """Pulls every movement half a second over the one before, as dragging
    it there does. How many there are."""
    count = 0
    for lane in config.songs[SONG].timeline_data.lanes:
        blocks = sorted((b for e in lane.light_blocks
                         for b in e.movement_blocks),
                        key=lambda b: b.start_time)
        for before, block in zip(blocks, blocks[1:]):
            block.start_time = before.end_time - 0.5
            block.crossfade = True
            count += 1
    return count


def all_heads_crossfade(universes: int) -> None:
    config = build_large_show(universes, bars=16)
    count = crossfade_movements(config)
    lanes = config.songs[SONG].timeline_data.lanes
    starts = sorted(b.start_time for lane in lanes for e in lane.light_blocks
                    for b in e.movement_blocks if b.crossfade)
    at = max(starts, key=starts.count)
    print(f"{count} movements crossfade, {starts.count(at)} of them "
          f"from {at:.2f} s on")
    for name, kind in (("table", TableEngine), ("today", Today)):
        engine = kind(config, SONG)
        for n in range(3):
            engine.frame(at - 0.6 + n / 44, 999.0 + n / 44)
        for what, start in (("half a second before", at - 0.5),
                            ("while they crossfade", at)):
            tell(f"{name}: {what}", [spent(lambda: engine.frame(
                start + n / 44, 1000.0 + n / 44)) for n in range(22)])
        engine.close()


def main() -> None:
    universes = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    config = build_large_show(universes, bars=16)
    print(f"{universes} universes, {len(config.fixtures)} lamps")
    engines = []

    def build():
        engines.append(TableEngine(config, SONG))
    tell("ready", [spent(build) for _ in range(3)])
    engine = engines[-1]
    now = [1000.0]

    def frame():
        now[0] += 0.01
        engine.frame(3.6 + now[0] % 0.5, now[0])
    for _ in range(60):
        frame()
    tell("a frame", [spent(frame) for _ in range(100)])

    def edges():
        engine.timeline.changed()
        frame()
    tell("a frame in which a block starts or ends",
         [spent(edges) for _ in range(100)])

    lanes = config.songs[SONG].timeline_data.lanes
    heads = next(lane for lane in lanes
                 if lane.light_blocks[0].movement_blocks)

    def edit(lane, kind, field):
        block = getattr(lane.light_blocks[0], kind)[0]

        def work():
            setattr(block, field, getattr(block, field) - 0.01)
            engine.block_changed(lane, block)
            frame()
        return work
    for what, lane, kind, field in (
            ("a dimmer block changed, with the frame", heads,
             "dimmer_blocks", "intensity"),
            ("a dimmer block of all lamps, with the frame", lanes[-1],
             "dimmer_blocks", "intensity"),
            ("a dimmer block moved, with the frame", heads,
             "dimmer_blocks", "end_time"),
            ("a movement of 8 heads, with the frame", heads,
             "movement_blocks", "pan_amplitude"),
            ("a movement of all heads, with the frame", lanes[-2],
             "movement_blocks", "pan_amplitude")):
        tell(what, [spent(edit(lane, kind, field)) for _ in range(30)])

    def rig():
        fixture = config.fixtures[0]
        fixture.x += 0.01
        engine.rig_changed()
        frame()
    tell("another rig, with the frame", [spent(rig) for _ in range(5)])

    today = Today(config, SONG)
    today.frame(3.6, 1000.0)
    normal = [spent(lambda: today.frame(3.6, 1000.1)) for _ in range(5)]
    tell("today: a frame", normal)
    tell("today: another rig, with the frame", [spent(lambda: (
        today.rig.player.update_fixtures(force=True),
        today.frame(3.6, 1000.2))) for _ in range(5)])
    today.close()

    all_heads_crossfade(universes)

    # The Live tab: everything on at once, then one group touched.
    groups = list(config.groups)
    for name, kind in (("table", TableEngine), ("today", Today)):
        engine = kind(config, SONG)
        frame()
        state = _live(**SCENES["all"][1])(config)

        def touch(values):
            engine.live(**values)
            frame()
        tell(f"{name}: Live tab, all on at once",
             [spent(lambda: touch(state))])
        tell(f"{name}: Live tab, another shape on one group", [spent(
            lambda s=shape: touch({"shapes": {**state["shapes"],
                                              groups[0]: s}}))
            for shape in ("square", "fan", "bounce")])
        engine.close()

    for scene in ("timeline", "all"):
        for name, kind in (("table", TableEngine), ("today", Today)):
            tell(f"{name}: {scene}, beside a busy thread",
                 beside_a_busy_thread(kind, config, scene))


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()
