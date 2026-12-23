# Trial B: the song prepared as one table, in NumPy

2026-12-24, branch `trial/b-table-prepared`. Everything the referee asks for is
correct, and 20 universes take **0.3 to 0.6 ms** a frame instead of 13 to 34.
It runs in one thread, so the number of cores does not matter for it.

## What was built

`utils/frame_table/`, new files only; the program itself is unchanged.

1. **Pieces.** Each block is worked out once: which levels to calculate, and
   for each channel a factor and the level it follows. Aims, pan paths, grids
   and random numbers are done here.
2. **States.** Which blocks run stays the same for many frames. For each such
   state the pieces are joined over the whole rig, and only the lane that wins
   a channel is kept. States are prepared before the song starts, up to 200 MB
   (0.37 MB each at 20 universes). The rest is joined when needed.
3. **A frame** is one step for each kind of effect, then a few steps for all
   channels, the Live tab, the masters and the yokes.

The binders of the Live tab still decide what runs where; only the
calculation behind them is new.

## Check and measure

```sh
E=utils.frame_table.engine:PreparedEngine
R=~/.cache/lichtmaschine-desk-tools/reference
python -W ignore scripts/frame_referee.py check $R --engine $E --jobs 2
python -W ignore scripts/frame_referee.py time --engine $E --rounds 3
python -W ignore scripts/trial_b_measure.py --today     # jolts, edits, new rig
python scripts/trial_b_fuzz.py 0 100                    # made up shows
python -m pytest tests/unit/test_frame_table.py -n 2
```

## Correct

- **127 of 127 cases on the new path**, 76 to the last bit, the others within
  1. No case falls back (`fallback_reason` is None).
- **600 made up shows** (300 songs, each also with the Live tab on top), with
  overlaps, fades, gliding tempo, inverted heads: all correct. An earlier run
  found one error in the pan path of "random", which is repaired.
- 60 and 100 universes: ten frames each compared with today, correct.

## Speed

Cluster, Ryzen 9 9900X, idle (load 0 to 5), one thread, 3 rounds, processor
time in ms, median. Before is today's code in the same job.

| Universes | Timeline | Effects, stagger | All | Ready after |
|---|---|---|---|---|
| 20 | 13.2 to **0.32** | 34.2 to **0.18** | 30.5 to **0.62** | 0.6 s |
| 60 | 90 to **0.51** | 292 to **0.31** | 360 to **1.16** | 1.4 s |
| 100 | 151 to **0.70** | 748 to **0.44** | 700 to **1.67** | 2.4 s |

99th percentile at 20 universes: 0.56, 0.21 and 0.85 ms. On this computer at
load 99: 0.55, 0.31 and 1.13 ms.

| 20 universes, 16 bars, cluster | ms |
|---|---|
| Worst frame around 8.0 s, today | 65 |
| the same, states prepared | 0.6 |
| the same, nothing prepared | 2.6 |
| Changed dimmer effect or dragged block: taken over | 0.4 (worst 1.4) |
| Changed aim of 8 heads: taken over | 6.3 (worst 8.3) |
| First frame after an edit | 1.6 to 1.7 (worst 2.0) |
| Changed rig: everything anew, first frame | 141 (worst 170), 2.0 |

A 192 s song (96 bars): an edit 2.4 to 8.2 ms (worst 11.6), a changed rig
386 ms, ready with all states 720 ms.

On this computer at load 114: a touch on the Live tab for all 59 groups at
once 7 to 19 ms, the frame after it up to 7 ms. When every lane starts its
blocks at other times: median 0.4, worst 2.9 ms.

## How edits would work

After a change the timeline calls `lane_changed(lane)`; added, moved and
deleted blocks are found by comparing. Muting or new targets: `take_lanes()`.
Both forget the prepared states, so the next frames join theirs when needed.
A changed rig needs a new engine. It can be built beside the running one and
swapped in. Tested: after an edit the light is the same as from a new engine.

## Missing

- **Gliding tempo:** 19 ms a frame at 20 universes (load 110; today 105). The
  pan paths depend on the tempo and are built anew in every frame, as today.
  Choosing the path once for each block would solve it, but changes the light
  slightly. A decision for the user.
- Not built: speed limit for pan and tilt, Auto mode, pause look, pre-flight,
  scenes of the Live tab, holding a paused song, sending.
- Not connected to the program: no locks for edits from the window's thread.
- An error while playing is not caught. The way back to today's code exists
  but no case needed it, so it is untested.
- Not measured: a NUC, Windows, the real window.
