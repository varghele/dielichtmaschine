#!/usr/bin/env python3
"""Measures the Rust light (utils/artnet/rust_core.py) where the referee
does not look: docs/trials/c.md.

    wire      packets that arrive in a second process on 127.0.0.2, while the
              library calculates and sends by itself; "busy" with a Python
              thread that never pauses. The same receiver, song and busy
              thread as ``benchmark_universes.py wire``.
    frames    every frame of a song of 192 s, one after another: also the
              worst ones, which the referee's five seconds may miss.
    changes   how long it takes until a change is in the library, and how
              long the output has to wait for it.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402

from demos.generate_large_rig import NODE, SONG, build_large_show  # noqa: E402
from scripts import benchmark_universes as today  # noqa: E402
from scripts.frame_referee import SCENES, _live  # noqa: E402
from utils.artnet.rust_core import LANE, RustEngine  # noqa: E402


def wire(config, scene: str, seconds: float, busy: bool) -> dict:
    port = today._free_port()
    engine = RustEngine(config, SONG)
    playing, live = SCENES[scene]
    engine.live(**_live(**live)(config))
    receiver = subprocess.Popen(
        [sys.executable, "-W", "ignore",
         os.path.join(REPO_ROOT, "scripts", "benchmark_universes.py"),
         "_receive", str(port), str(seconds)],
        stdout=subprocess.PIPE, text=True)
    stop = threading.Event()

    def work():
        numbers = list(range(1000))
        while not stop.is_set():
            sum(n * n for n in numbers)

    try:
        assert receiver.stdout.readline().strip() == "ready"
        engine.core.clock(today.START_S if playing else None)
        engine.core.start_output(today.arbiter_module.TICK_HZ, port,
                                 "127.0.0.1",
                                 [NODE] * len(engine.rig.universes))
        if busy:
            threading.Thread(target=work, daemon=True).start()
        line = receiver.stdout.readline()
        counts = engine.core.counts()
    finally:
        stop.set()
        engine.close()
        receiver.wait(10)
    return {"scene": scene, "busy": busy, **json.loads(line),
            "library": counts}


def frames(universes: int, mix: str, scene: str) -> dict:
    config = build_large_show(universes, mix, bars=96)
    engine = RustEngine(config, SONG)
    playing, live = SCENES[scene]
    engine.live(**_live(**live)(config))
    spent = []
    for number in range(192 * 44):
        at = number / 44
        start = time.thread_time()
        engine.core.frame(at if playing else None, 1000.0 + at, engine._node,
                          engine._viewer)
        spent.append(1000 * (time.thread_time() - start))
    engine.close()
    worst = sorted(range(len(spent)), key=spent.__getitem__)[-3:]
    return {"universes": universes, "lamps": len(config.fixtures),
            "mix": mix, "scene": scene, "cpu ms": today.summary(spent),
            "worst at": [round(n / 44, 2) for n in worst]}


def _median(work, rounds: int = 15) -> float:
    spent = []
    for _ in range(rounds):
        start = time.perf_counter()
        work()
        spent.append(1000 * (time.perf_counter() - start))
    return round(float(np.median(spent)), 2)


def changes(universes: int, mix: str) -> dict:
    config = build_large_show(universes, mix, bars=96)
    start = time.perf_counter()
    engine = RustEngine(config, SONG)
    result = {"universes": universes, "lamps": len(config.fixtures),
              "ready": round(1000 * (time.perf_counter() - start), 1)}
    lanes = config.songs[SONG].timeline_data.lanes
    number = max(range(len(lanes)), key=lambda n: len(lanes[n].light_blocks))
    whole = max(range(len(lanes)), key=lambda n: sum(
        len(config.groups[g].fixtures) for g in lanes[n].fixture_targets))

    def block(n):
        part = lanes[n].light_blocks[0].dimmer_blocks[0]
        part.intensity = 200.0 if part.intensity == 230.0 else 230.0
        engine.change_lane(n)

    result["changed block"] = _median(lambda: block(number))
    result["changed block, lane over most of the rig"] = _median(
        lambda: block(whole))
    tape = np.array(engine.rig.lane_tape(lanes[whole]), dtype=float)
    result["of it in the library"] = _median(
        lambda: engine.core.change(LANE, tape, whole))
    result["mute"] = _median(engine.change_audible)
    result["changed rig, song only"] = _median(engine.change_rig, 5)
    live = _live(**SCENES["all"][1])(config)
    start = time.perf_counter()
    engine.live(**live)
    result["everything on in the Live tab"] = round(
        1000 * (time.perf_counter() - start), 1)
    levels = iter(range(1000))
    result["a fader moved"] = _median(
        lambda: engine.live(grandmaster=next(levels) % 100))
    result["changed rig, with Live tab"] = _median(engine.change_rig, 5)
    engine.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("wire", "frames", "changes"))
    parser.add_argument("--universes", nargs="+", type=int, default=[20])
    parser.add_argument("--mix", default="mixed")
    parser.add_argument("--scenes", nargs="+", default=["timeline"],
                        choices=list(SCENES))
    parser.add_argument("--seconds", type=float, default=10)
    args = parser.parse_args()
    for universes in args.universes:
        if args.what == "changes":
            print(json.dumps(changes(universes, args.mix), indent=1))
            continue
        if args.what == "frames":
            for scene in args.scenes:
                print(json.dumps({"load": today.load(), **frames(
                    universes, args.mix, scene)}), flush=True)
            continue
        for scene in args.scenes:
            for busy in (False, True):
                config = build_large_show(universes, args.mix)
                print(json.dumps({
                    "universes": universes, "load": today.load(),
                    **wire(config, scene, args.seconds, busy)}), flush=True)


if __name__ == "__main__":
    main()
