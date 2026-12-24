# Trial B: the song prepared as one table, in NumPy

2026-12-24, branch `trial/b-table-prepared`. Corrected the same night, after an
independent check found three errors (see "Repaired after the check").
Everything the referee asks for is correct, and 20 universes take **0.3 to 0.6 ms** a frame instead of 13 to 34.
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
- **Made up shows** with overlaps, fades, gliding tempo, inverted heads: 600
  before the check (300 songs, each also with the Live tab on top). After the
  repairs: 120 of those again, 155 of the checker's kind with jumps and exact
  block edges, 160 with lamps without a definition. None wrong.
- **260 made up shows with edits while playing** (60 with one lane retargeted,
  200 with ten mixed edits each, new targets included): none wrong.
- 60 and 100 universes: ten frames each compared with today, correct.

## Repaired after the check

The first version of this document claimed more than was true. Each error was
reproduced first, and each has a test that fails on the old code.

1. **New targets while playing:** the old lamps stayed lit, the new ones dark.
   The kept pieces did not know for which lamps they were made. No test had
   ever changed the targets of a lane, so "as from a new engine" was wrong.
2. **A jump to exactly the middle of a fade:** half can round to 0.4999999.
   That state was then kept up to the next edge, and colour wheels stayed on
   the old colour for up to 52 of 60 frames. Now a state is not kept for the
   next frame within a billionth of a second of an edge. The checker's 196
   jumps: 39 wrong before, 0 now.
3. **A lane with only lamps without a definition** raised an error with
   "waterfall" or "random_stroke", and the whole rig got no output. Now those
   lamps stay dark, as today. Tested with all 14 effects.

## Speed

Measured before the repairs. The same job afterwards (load 5 to 21) gave the
same within 10 %: 20 universes 0.33, 0.18 and 0.64 ms.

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
| New targets for one lane: taken over (after the repairs) | 4.0 (worst 5.3) |
| Changed rig: everything anew, first frame | 141 (worst 170), 2.0 |

A 192 s song (96 bars), after the repairs: an edit 3.6 to 10 ms (worst 13), a
changed rig 374 ms, ready with all states 663 ms. **New targets take 27 ms,
longer than a frame**: all blocks of the lane are worked out again.

On this computer at load 114: a touch on the Live tab for all 59 groups at
once 7 to 19 ms, the frame after it up to 7 ms. When every lane starts its
blocks at other times: median 0.4, worst 2.9 ms.

## How edits would work

After a change the timeline calls `lane_changed(lane)`; added, moved and
deleted blocks are found by comparing, and muting or new targets are noticed
too. `take_lanes()` compares all lanes. Both forget the prepared states, so the next frames join theirs when needed.
A changed rig needs a new engine. It can be built beside the running one and
swapped in. That also goes for a changed tempo, a moved mark and changed matrix
rows (read in the code, not tested). Tested: after an edit of blocks, muting or
targets the light is the same as from a new engine.

## Missing

- **Gliding tempo:** 19 ms a frame at 20 universes (load 110; today 105). The
  pan paths depend on the tempo and are built anew in every frame, as today.
  Choosing the path once for each block would solve it, but changes the light
  slightly. A decision for the user.
- Not built: speed limit for pan and tilt, Auto mode, pause look, pre-flight,
  scenes of the Live tab, holding a paused song, sending.
- Not connected to the program: no locks for edits from the window's thread.
- **Wrong patches:** where different lamps share some of their channels, those
  channels can differ from today (58 of 200 shows with random patch errors).
  Not examined further.
- An error while playing is not caught, so another one like number 3 would
  again stop all output. The way back to today's code exists
  but no case needed it, so it is untested.
- Not measured: a NUC, Windows, the real window.

## Found on the way: an error in today's program

Two moving heads on the same address: today's output converts pan and tilt
for the real yoke once for each of them, so twice, and the lamps aim wrong
(`OutputArbiter`, the step that calls `apply_yoke_to_universe`). Example: pan
and tilt 164 and 57 for one head, 127 and 70 with a twin. The new engine
converts once. In 160 shows with twins everything before that step is equal.
Not repaired in the program, that is outside of this trial.
