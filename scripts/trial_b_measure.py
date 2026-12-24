"""Trial B, what the referee does not measure (docs/trials/b.md):
the frames around a block change, an edit while playing, a changed rig.

    python scripts/trial_b_measure.py [--universes 20 60] [--today]

Milliseconds of the thread itself (thread_time), so other programs disturb
less; the middle one of several runs."""
from __future__ import annotations

import argparse
import dataclasses
import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "..")))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from demos.generate_large_rig import SONG, build_large_show  # noqa: E402
from utils.frame_table.dimmers import SPARKLES  # noqa: E402
from utils.frame_table.engine import PreparedEngine  # noqa: E402

RUNS = 5


def took(action) -> float:
    start = time.thread_time()
    action()
    return 1000 * (time.thread_time() - start)


def middle(numbers) -> str:
    return f"{np.median(numbers):6.1f} (worst {max(numbers):.1f})"


def block_change(make, config) -> tuple:
    """(worst, usual) of the frames from 7.5 to 8.5 s; all lanes start a
    block at 8.0 s."""
    engine = make(config)
    times = [took(lambda: engine.frame(7.5 + n / 44, 1000 + n / 44))
             for n in range(45)][1:]
    engine.close()
    return max(times), float(np.median(times))


def edits(config) -> None:
    """One block changed, second 9 of the song playing."""
    engine = PreparedEngine(config, SONG)
    for n in range(3):
        engine.frame(9 + n / 44, 1000 + n / 44)
    lanes = config.songs[SONG].timeline_data.lanes
    heads = next(lane for lane in lanes
                 if lane.light_blocks[1].movement_blocks)

    def dimmer(run):
        block = heads.light_blocks[1].dimmer_blocks[0]
        block.effect_type = ("wave", "chase")[run % 2]

    def movement(run):
        block = heads.light_blocks[1].movement_blocks[0]
        block.target_plane_name, block.target_point = None, [run, -5.0, 1.0]

    def dragged(run):
        block = heads.light_blocks[1].dimmer_blocks[0]
        block.start_time += 0.05
    old = list(heads.fixture_targets)
    other = next(lane.fixture_targets for lane in lanes
                 if lane is not heads and lane.light_blocks[1].movement_blocks
                 and lane.fixture_targets != old)

    def targets(run):
        heads.fixture_targets = list((other, old)[run % 2])
    for name, change in (("dimmer effect", dimmer), ("aim", movement),
                         ("dragged", dragged), ("new targets", targets)):
        taken, after, usual = [], [], []
        for run in range(RUNS):
            change(run)
            taken.append(took(lambda: engine.lane_changed(heads)))
            after.append(took(lambda: engine.frame(9.2, 1001)))
            usual.append(took(lambda: engine.frame(9.22, 1001.02)))
        fresh = PreparedEngine(config, SONG, prepare=False)
        same = engine.frame(9.3, 1002) == fresh.frame(9.3, 1002)
        print(f"  edit, {name:<14} taken over {middle(taken)}  next frame "
              f"{middle(after)}  then {middle(usual)}  as if new: {same}")


def touches(config) -> None:
    """The Live tab, every group at once: the worst case."""
    everywhere = lambda value: dict.fromkeys(config.groups, value)  # noqa
    for name, state in (
            ("colour", {"colours": everywhere("red_cyan")}),
            ("look", {"looks": everywhere("wave")}),
            ("Pulse", {"intensities": everywhere("intensity/Pulse")}),
            ("shape", {"shapes": everywhere("circle")}),
            ("Sparkle", {"intensities": everywhere("intensity/Sparkle")})):
        SPARKLES.__init__()
        engine = PreparedEngine(config, SONG)
        engine.live(grandmaster=100)
        engine.frame(9.0, 1000)
        taken = took(lambda: engine.live(**state))
        frames = [took(lambda: engine.frame(9 + n / 44, 1000 + n / 44))
                  for n in range(1, 60)]
        print(f"  Live tab, {name:<8} on all groups {taken:6.1f}  next frame "
              f"{frames[0]:.1f}  worst after that {max(frames[1:]):.1f}")


def new_rig(config) -> None:
    whole, first = [], []
    for _run in range(3):
        fixture = config.fixtures[0]
        fixture.x += 0.1
        made = []
        whole.append(took(lambda: made.append(
            PreparedEngine(config, SONG, prepare=False))))
        first.append(took(lambda: made[0].frame(9.0, 1000)))
    print(f"  changed rig: everything anew {middle(whole)}  first frame "
          f"{middle(first)}")
    ready = [took(lambda: PreparedEngine(config, SONG)) for _ in range(3)]
    print(f"  with all states prepared {middle(ready)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universes", type=int, nargs="+", default=[20])
    parser.add_argument("--today", action="store_true")
    parser.add_argument("--bars", type=int, default=16)
    args = parser.parse_args()
    for universes in args.universes:
        config = build_large_show(universes, bars=args.bars)
        print(f"{universes} universes, {args.bars} bars, load "
              f"{os.getloadavg()[0]:.0f}")
        makers = {"prepared": lambda c: PreparedEngine(c, SONG),
                  "not prepared": lambda c: PreparedEngine(
                      dataclasses.replace(c), SONG, prepare=False)}
        if args.today:
            from scripts.frame_referee import Today
            makers["today"] = lambda c: Today(c, SONG)
        for name, make in makers.items():
            runs = [block_change(make, config) for _ in range(3)]
            print(f"  block change at 8.0 s, {name:<13} worst frame "
                  f"{middle([r[0] for r in runs])}  usual "
                  f"{middle([r[1] for r in runs])}")
        edits(config)
        touches(config)
        new_rig(config)


if __name__ == "__main__":
    main()
