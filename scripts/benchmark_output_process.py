"""The output beside a busy program, in one process and in two (trial D,
docs/trials/d.md). No window and no screen: also runs on the cluster.

    python scripts/benchmark_output_process.py --universes 10 20

The program counts in Python without a pause, as the worst window would, and
notes when it was kept from it ("hang"). Meanwhile another process times the
packets. Afterwards blocks of the song are moved, and the time is taken from
the change to the first frame on the wire that has it.
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)
os.environ["LM_ARTNET_LOOPBACK_ONLY"] = "1"
os.environ["LM_OUTPUT_PROCESS"] = "1"       # the counting lock

from demos.generate_large_rig import NODE, SONG, build_large_show  # noqa: E402
from scripts.benchmark_universes import (  # noqa: E402
    BUDGET_MS, START_S, Rig, _free_port, load, summary)
from timeline.song_structure import SongStructure  # noqa: E402
from utils.artnet.output_remote import (  # noqa: E402
    PUMP_MS, RemoteOutputArbiter, RemoteShowsController)
from utils.fixture_utils import (  # noqa: E402
    load_fixture_definitions_from_qlc)
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK  # noqa: E402

BENCHMARK = os.path.join(REPO_ROOT, "scripts", "benchmark_universes.py")


class Remote:
    """As ``Rig``, with the output in its own process."""

    def __init__(self, config, port):
        began = time.perf_counter()
        song = config.songs[SONG]
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        self.arbiter = RemoteOutputArbiter(config, NODE, lambda: config, port)
        self.player = RemoteShowsController(
            config, load_fixture_definitions_from_qlc(
                {(f.manufacturer, f.model) for f in config.fixtures}),
            structure, arbiter=self.arbiter)
        self.lanes = song.timeline_data.lanes
        self.player.set_light_lanes(self.lanes)
        self.arbiter.set_broadcast_mirror(True)
        assert self.arbiter._settle(60)
        self.ready_s = time.perf_counter() - began

    def close(self):
        self.player.cleanup()
        self.arbiter.shutdown()


def busy(seconds, now_and_then=lambda: None):
    """Count, and see how long nothing could be counted."""
    numbers, gaps, last = list(range(300)), [], time.perf_counter()
    end, due = last + seconds, last
    while last < end:
        sum(n * n for n in numbers)
        if last >= due:
            now_and_then()
            due = last + PUMP_MS / 1000
        now = time.perf_counter()
        gaps.append(1000 * (now - last))
        last = now
    # Counting once takes some microseconds; only what stopped it counts.
    return summary([gap for gap in gaps if gap > 1.0]), \
        round(sum(gap for gap in gaps if gap > 1.0) / (10 * seconds))


def measure(universes, mix, apart, seconds) -> dict:
    config, port = build_large_show(universes, mix), _free_port()
    result = {"universes": universes, "apart": apart, "load": load()}
    if apart:
        rig = Remote(config, port)
        result["ready s"] = round(rig.ready_s, 2)
        began = time.monotonic()

        def turn():
            rig.player.update_position(START_S + time.monotonic() - began)
            rig.arbiter.pump()
        rig.player.join_playback(START_S)
    else:
        rig = Rig(config, port)
        rig.set_scene("timeline")
        began = time.monotonic()
        rig.player.set_position_callback(
            lambda: START_S + time.monotonic() - began)
        rig.arbiter.start("benchmark")

        def turn():
            pass
    until = time.monotonic() + 1
    while time.monotonic() < until:
        turn()
        time.sleep(0.02)
    other = subprocess.Popen(
        [sys.executable, "-W", "ignore", BENCHMARK, "_receive", str(port),
         str(seconds)], stdout=subprocess.PIPE, text=True)
    other.stdout.readline()
    result["hang"], result["kept waiting percent"] = busy(seconds + 0.3, turn)
    result.update(json.loads(other.stdout.readline()))
    other.wait(10)
    if apart:
        result["tick"] = summary(rig.arbiter.tick_ms)
        result["edit"], result["edit cost"] = edits(rig, turn)
        rig.arbiter.tell("memory")
        pss, _rss = rig.arbiter._link.wait_for("memory")
        result["output pss mb"] = round(pss / 1024)
    rig.close()
    return result


def edits(rig, turn, count=40):
    """Milliseconds from a moved block to the frame with it, and what the
    window's thread spends on finding and sending it."""
    delays, costs = [], []
    for number in range(count):
        lane = rig.lanes[number % len(rig.lanes)]
        block = lane.light_blocks[number % len(lane.light_blocks)]
        time.sleep(0.007 * (number % 4))
        at = time.monotonic()
        with TIMELINE_EDIT_LOCK:
            block.start_time += 0.01
            for part in block.dimmer_blocks:
                part.start_time += 0.01
        time.sleep(PUMP_MS / 2000)      # the timer comes half a turn later
        began = time.perf_counter()
        turn()
        costs.append(1000 * (time.perf_counter() - began))
        rig.arbiter.tell("mark", number)
        while number not in rig.arbiter._marks:
            rig.arbiter._link.wait(1)
            for message in rig.arbiter._link.received():
                rig.arbiter._answer(*message)
        delays.append(1000 * (rig.arbiter._marks.pop(number) - at))
    return summary(delays), summary(costs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--universes", type=int, nargs="+", default=[10, 20])
    parser.add_argument("--mix", default="mixed")
    parser.add_argument("--seconds", type=float, default=6.0)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    print(f"budget {BUDGET_MS:.1f} ms, cores {os.cpu_count()}, "
          f"usable {len(os.sched_getaffinity(0))}")
    for universes in args.universes:
        runs = {False: [], True: []}
        for number in range(args.rounds):
            for apart in ((False, True), (True, False))[number % 2]:
                runs[apart].append(measure(universes, args.mix, apart,
                                           args.seconds))
                print(json.dumps(runs[apart][-1]), flush=True)
        for apart, results in runs.items():
            def middle(*path):
                values = []
                for value in results:
                    for name in path:
                        value = value[name]
                    values.append(value)
                return round(statistics.median(values), 1)
            print(f"{universes} universes, "
                  f"{'two processes' if apart else 'one process  '}: "
                  f"{middle('rate')} Hz, gap p95 {middle('gap', 'p95')} worst "
                  f"{middle('gap', 'worst')}, hang p95 {middle('hang', 'p95')}"
                  f" worst {middle('hang', 'worst')}, kept waiting "
                  f"{middle('kept waiting percent')} %")
    return 0


if __name__ == "__main__":
    sys.exit(main())
