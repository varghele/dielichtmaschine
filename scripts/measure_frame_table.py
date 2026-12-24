"""What scripts/frame_referee.py does not measure about utils/frame_table:
the frame of an edit or a touch, the frames after it, a new rig, the work
ahead, the memory.

    python scripts/measure_frame_table.py [--universes 20 80] [--seconds 192]

Milliseconds of the thread itself (thread_time), so other programs disturb
less; the middle one of several runs and the worst."""
from __future__ import annotations

import argparse
import os
import resource
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "..")))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from config.models import PauseLook, SavedLook  # noqa: E402
from demos.generate_large_rig import SONG, build_large_show  # noqa: E402
from scripts.frame_referee_cases import CONTENT  # noqa: E402
from scripts.frame_referee_table import Table  # noqa: E402

RUNS = 5


def took(action) -> float:
    start = time.thread_time()
    action()
    return 1000 * (time.thread_time() - start)


def shown(numbers) -> str:
    return f"{np.median(numbers):6.1f} (worst {max(numbers):.1f})"


class Player:
    """Plays on, frame after frame, with the work ahead in between."""

    def __init__(self, config, ahead=0.004):
        self.engine = Table(config, SONG)
        self.engine.AHEAD_S = ahead
        self.at, self.now, self.steps = 9.0, 1000.0, []

    def frame(self, position=True) -> float:
        self.at += 1 / 44
        self.now += 1 / 44
        self.engine.now = self.now
        cost = took(lambda: self.engine.frame(
            self.at if position else None, self.now))
        self.steps.append(took(self.engine.after))
        return cost

    def around(self, change, runs=RUNS, position=True, after=30):
        """The frame after a change and the worst of those behind it."""
        first, later, taken = [], [], []
        for run in range(runs):
            taken.append(took(lambda: change(run)))
            first.append(self.frame(position))
            later.append(max(self.frame(position) for _ in range(after)))
        return (f"taken over {shown(taken)}  next frame {shown(first)}  "
                f"worst after that {shown(later)}")


def edits(config) -> None:
    player = Player(config)
    engine = player.engine
    for _ in range(88):
        player.frame()
    lanes = config.songs[SONG].timeline_data.lanes
    heads = next(lane for lane in lanes
                 if lane.light_blocks[4].movement_blocks)
    old = list(heads.fixture_targets)
    other = next(lane.fixture_targets for lane in lanes
                 if lane is not heads and lane.light_blocks[4].movement_blocks
                 and lane.fixture_targets != old)

    def dimmer(run):
        for block in heads.light_blocks[4:14]:
            block.dimmer_blocks[0].effect_type = ("wave", "chase")[run % 2]
        engine.edited("blocks", heads)

    def aim(run):
        for envelope in heads.light_blocks[4:14]:
            block = envelope.movement_blocks[0]
            block.target_plane_name = None
            block.target_point = [run, -5.0, 1.0]
        engine.edited("blocks", heads)

    def targets(run):
        heads.fixture_targets = list((other, old)[run % 2])

    def tempo(run):
        config.songs[SONG].parts[0].bpm = 120.0 + run % 2
        engine.edited("tempo")

    def hung(run):
        config.fixtures[run].x += 0.1
        engine.table.stage_changed()
    for name, change in (("dimmer effect", dimmer), ("aim", aim),
                         ("new targets", targets), ("tempo", tempo),
                         ("fixture moved", hung)):
        print(f"  edit, {name:<13} {player.around(change)}")

    def jump(run):
        player.at = 9.0 + 24 * (run % 4 + 1)
    print(f"  jump in the song    {player.around(jump, 4)}")

    def new_rig(_run):
        engine.AHEAD_S = 0.2            # beside the old one
        engine._renew()
        engine.AHEAD_S = 0.004
    print(f"  new rig             {player.around(new_rig, 3)}")
    engine.close()


def touches(config) -> None:
    """The Live tab, every group at once: the worst case."""
    for name, content in CONTENT.items():
        config.look_pool[name] = SavedLook(**content)

    def everywhere(value):
        return dict.fromkeys(config.groups, value)
    for name, state in (
            ("colour", {"colours": everywhere("red_cyan")}),
            ("fader", {"submasters": everywhere(50)}),
            ("flash", {"flash": set(config.groups)}),
            ("rainbow", {"colour_fx": everywhere("rainbow")}),
            ("look", {"looks": everywhere("wave")}),
            ("saved text", {"looks": everywhere("pool:text")}),
            ("aims", {"positions": everywhere("preset:cross")}),
            ("Pulse", {"intensities": everywhere("intensity/Pulse")}),
            ("Sparkle", {"intensities": everywhere("intensity/Sparkle")}),
            ("shape", {"shapes": everywhere("circle")})):
        player = Player(config)
        player.engine.live(colours=everywhere("red"))
        for _ in range(88):
            player.frame()
        print(f"  Live tab, {name:<10}"
              + player.around(lambda _run: player.engine.live(**state), 1))
        player.engine.close()


def rare(config) -> None:
    def times(title, prepare, position=False, frames=88):
        player = Player(config)
        prepare(player.engine)
        cost = [player.frame(position) for _ in range(frames)]
        print(f"  {title:<20}usual {np.median(cost):6.1f}  "
              f"99 % {np.percentile(cost, 99):.1f}  worst {max(cost):.1f}")
        player.engine.close()
    times("pause, warm white", lambda e: e.pause_look(
        PauseLook(mode="warm_white")))
    times("pre-flight", lambda e: e.preflight(
        {"action": "flash_full", "group": next(iter(config.groups))}))
    times("Auto mode", lambda e: e.auto(0.8), frames=440)
    times("pan/tilt limit", lambda e: e.speed_limit(90.0), True)


def ahead(config) -> None:
    """The whole song, prepared in the time between the frames."""
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    player = Player(config)
    lanes = player.engine.table.sources[0].lanes
    end = max(b.end_time for lane in config.songs[SONG].timeline_data.lanes
              for b in lane.light_blocks)
    first, cost, most = player.frame(), [], 0
    while player.at < end:
        cost.append(player.frame())
        most = max(most, lanes.bytes)
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(f"  the song from 9 s to {end:.0f} s: first {first:.0f}  "
          f"usual {np.median(cost):.2f}  "
          f"99 % {np.percentile(cost, 99):.1f}  worst {max(cost):.1f}; work "
          f"ahead {max(player.steps):.1f} at most in one go (asked for 4); "
          f"states {most / 1e6:.0f} MB at most, the process grew by "
          f"{(after - before) / 1024:.0f} MB")
    player.engine.close()


def main() -> None:
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universes", type=int, nargs="+", default=[20])
    parser.add_argument("--seconds", type=int, default=192)
    args = parser.parse_args()
    for universes in args.universes:
        config = build_large_show(universes, bars=args.seconds // 2)
        print(f"{universes} universes, {args.seconds} s, load "
              f"{os.getloadavg()[0]:.0f}", flush=True)
        for part in (ahead, edits, rare, touches):
            part(config)
    del app


if __name__ == "__main__":
    main()
