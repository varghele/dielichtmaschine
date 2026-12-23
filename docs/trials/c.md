# Trial C: the light calculated in Rust

Built: `native/lightcore` (Rust, no other packages) calculates every frame
and can send it by itself; `utils/artnet/rust_core.py` prepares rig, song and
Live tab in Python and hands them over. Nothing in the app uses it yet.

## Result

- Referee: 127 cases, 0 wrong, all 127 the same to the last bit, all on the
  new path, none falls back. 110 random projects (outside the repo) and the
  12 in the tests agree too.
- Times on the cluster (Ryzen 9 9900X, job with 2 cores, node 9 to 18 % busy,
  3 rounds, median cpu ms of a frame, mix "mixed"):

| universes | scene | today | Rust | ready after |
|---|---|---|---|---|
| 20 | timeline | 14.88 | 0.12 | 0.2 s |
| 20 | effects-stagger | 41.44 | 0.07 | 0.2 s |
| 20 | all | 39.80 | 0.22 | 0.2 s |
| 60 | timeline | 88.81 | 0.78 | 0.4 s |
| 60 | effects-stagger | 281.70 | 0.23 | 0.4 s |
| 60 | all | 346.88 | 1.09 | 0.4 s |
| 100 | timeline | 157.06 | 1.32 | 0.6 s |
| 100 | effects-stagger | 731.87 | 0.39 | 0.6 s |
| 100 | all | 696.15 | 1.85 | 0.6 s |

  The rows for 60 and 100 are from before the random numbers were made
  faster. A frame has 22.7 ms.
- Every frame of a song of 192 s with the current library: worst 3.3 ms at
  20 universes, 6.2 ms at 100. The worst is the first frame of the song.

## Changes (cluster, before the faster random numbers)

| | 20 universes | 100 universes |
|---|---|---|
| one changed block (its lane is handed over again) | 1.3 ms | 1.3 ms |
| the same, lane with the most lamps | 0.1 ms | 8.8 ms |
| fader on the Live tab | 0.3 ms | 1.7 ms |
| changed rig | 42 ms | 600 ms |
| changed rig, everything on in the Live tab | 54 ms | 893 ms |

An edit calls `change_lane(number)`; a rig edit builds a second core while
the old one goes on, then takes over its beat clocks. Nearly all of the rig
time is Python (channel search and grids). Not built: a running output thread
does not move to the new core yet.

## 44 Hz while Python is busy (cluster, 20 universes, 127.0.0.2)

| | packets/s | gap p99 | worst gap |
|---|---|---|---|
| today, timeline, quiet | 42.9 | 39.0 ms | 39.4 ms |
| today, timeline, busy thread | 4.3 | 262.6 ms | 262.6 ms |
| Rust, timeline, quiet | 44.0 | 23.0 ms | 23.0 ms |
| Rust, timeline, busy thread | 44.0 | 23.9 ms | 31.6 ms |

At 100 universes it stayed at 44.1 with a busy thread, worst gap 32.9 ms, one
late frame of 441. On the desk PC at 100 % load it dropped to 43.6 once
(scene all, busy, worst gap 69 ms): Rust escapes Python's lock, not a full
processor.

## How to run it

    cd native/lightcore && cargo build --release && cargo test && cd ../..
    python scripts/frame_referee.py check REFERENCE --jobs 2 --engine utils.artnet.rust_core:RustEngine
    python scripts/frame_referee.py time --engine utils.artnet.rust_core:RustEngine --rounds 3
    python scripts/benchmark_rust_core.py wire|frames|changes --universes 20
    python -m pytest tests/unit/test_rust_core.py -n 2

`LIGHTCORE=path` picks another built library.

## Why ctypes

ctypes needs no Python headers and no further packages, lets go of Python's
lock during a call, and one library per system fits every Python version. The
price: the list of numbers handed over has to be read in the same order on
both sides, and only tests notice a mistake.

glibc: built on the desk PC it needs glibc 2.35, so it ran on the cluster
(2.39). A build on ubuntu-22.04 (also 2.35) should run wherever the release
runs today. manylinux matters only for wheels, which this does not need.

## What a release would need (described only, nothing changed)

- `release.yml` and `tests.yml`: `cargo build --release` in `native/lightcore`
  before PyInstaller and before the tests, on both systems. Whether the
  runners bring Rust was not checked; otherwise one setup step.
- `lichtmaschine.spec`: the library in `binaries`, target folder
  `native/lightcore`. Check that UPX leaves it alone and that the path is
  found in the packaged app; the smoke test should load it.
- Everyone who runs from source needs Rust or a downloaded library, or
  today's Python as a fallback.

Windows: cross-built with the GNU target, the DLL's calculation ran under
Wine. 300 frames at 20 universes: 339 of 6.1 million bytes differ, by 1 step
at most (a 16 bit pair counted as one number). Not tried on real Windows, not
with the MSVC target, and not through ctypes there.

## Upkeep

About 2800 lines of Rust code (3100 with comments), 720 of Python, 290 of
tests. Effects, movements, looks and layer rules now exist twice: each new
effect or change of a rule has to be written in both languages as long as the
export and the fallback use Python. The referee finds differences only in
what it covers. For one developer that is the real cost, and it needs
Rust knowledge for faults inside the library. Python's random numbers (md5
and Mersenne Twister) are rebuilt to match to the last bit; dropping that
would save about 200 lines but change the look of sparkle and shuffle.

## Missing

- Not in the app: Auto mode and its pan/tilt limit, SCENES pool, pause look,
  pre-flight, "blackout" when idle, hold of a paused song, colour effects of
  the Live tab beyond what the referee sets, a viewer mapping that differs
  from the nodes.
- Speed "0" is a division by zero today and behaves differently here.
- Not measured on the NUC. The visualizer is not part of this.
