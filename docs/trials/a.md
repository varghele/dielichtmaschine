# Trial A: the light with NumPy, group by group

Branch `trial/a-table-groups`. Code: `utils/artnet/group_table/`, tests:
`tests/unit/test_group_table.py`. Nothing in the app uses it yet.

## What was built

The song is cut at every point where a block or a fade starts or ends. For
each stretch between two cuts the engine works out once which block feeds
which channel. A frame then only computes the running effects and shapes, all
lamps with the same effect in one NumPy call, and writes all channels at once.
A stretch is built when it is first needed and then kept. The Live tab goes
through the same code. There is no compiler and no new dependency.

NumPy hands Python to other threads at every larger step and waits 5 ms to
get it back. Beside a busy thread that made a frame of 0.6 ms take 84 ms. The
engine therefore shortens Python's switch interval to 20 us during a frame and
puts it back afterwards. This setting counts for the whole process.

## Running it

    E=utils.artnet.group_table.engine:TableEngine
    python scripts/frame_referee.py check REFERENCE --engine $E --jobs 2
    python scripts/frame_referee.py time --engine $E --rounds 5
    python scripts/benchmark_group_table.py 20
    pytest tests/unit/test_group_table.py -n 2

## Is the light right

- Referee: 127 of 127 cases right, all on the new path, none on today's code.
  76 are the same to the last bit, the others within the allowed 1 step (the
  ones looked at: 16-bit pan, 1 of 65535).
- 100 random shows, each with and without the Live tab: 198 of 200 right. In
  the two others two positions of the yoke with the same beam are equally good
  and rounding decides. Today's code flips there too with a change of 3e-12
  degrees (seed 56), or has both at exactly 180 degrees (seed 50). The head
  would aim at the same place, but may turn there another way.

## Speed

Cluster node (Ryzen 9 9900X, 3 cores given, other jobs on the node), median /
99th percentile in ms of one frame. A frame may take 22.7 ms at 44 Hz.
Sending is not included.

| Universes | Scene | Today | Trial A | Ready | Rounds |
|---|---|---|---|---|---|
| 20 | timeline | 14.65 / 37.92 | 0.51 / 3.88 | 0.3 s | 5 |
| 20 | effects-stagger | 40.08 / 42.33 | 0.23 / 0.27 | 0.3 s | 5 |
| 20 | all | 37.98 / 61.93 | 0.91 / 4.19 | 0.3 s | 5 |
| 60 | timeline | 93.47 / 228.74 | 1.24 / 5.06 | 0.7 s | 3 |
| 60 | effects-stagger | 277.57 / 302.32 | 0.49 / 0.54 | 0.7 s | 3 |
| 60 | all | 364.01 / 501.75 | 2.14 / 6.80 | 0.7 s | 3 |
| 100 | timeline | 161.67 / 381.70 | 1.91 / 10.10 | 1.1 s | 1 |
| 100 | effects-stagger | 731.24 / 801.47 | 0.77 / 0.96 | 1.2 s | 1 |
| 100 | all | 848.98 / 1086.36 | 3.40 / 11.65 | 1.1 s | 1 |

The desk PC was under a load of about 100 all night. There, 20 universes
(3 rounds, earlier commit) took 0.79 / 23.05, 0.40 / 1.29 and 1.59 / 9.05 ms.
The NUC was not measured.

## Edits (same node, ms, with the next frame, median / worst)

| | 20 universes | 60 universes |
|---|---|---|
| A frame in which a block starts or ends | 0.96 / 1.45 | 2.30 / 3.74 |
| One dimmer block changed | 1.03 / 1.31 | 2.34 / 2.39 |
| One movement of 8 heads | 2.44 / 2.86 | 3.84 / 5.08 |
| One movement of all heads | 9.28 / 30.66 | 33.02 / 91.08 |
| Another rig (today at 20: 62.82 / 85.07) | 187.64 / 255.07 | 677 / 725 |
| Live tab, all on at once, one try (today at 20: 2587) | 46.38 | 343 |
| Live tab, one more shape (today at 20: 86.02) | 4.73 / 5.33 | 11.49 / 12.23 |
| "timeline" beside a busy thread (today at 20: 24.49 / 124.59) | 2.34 / 10.99 | 5.46 / 18.74 |
| "all" beside a busy thread (today at 20: 68.91 / 171.26) | 5.20 / 13.84 | 12.12 / 27.56 |

An edit has to be told to the engine: `block_changed(lane, block)`,
`lanes_changed()` (mute, solo, lanes, blocks added), `rig_changed()`. Tests
check that the result is the same as from an engine built new.

## What is missing

- Whole project on today's code: sunstrips with colours, lamps that share
  channels, lamps beyond the end of their universe, and as soon as a scene of
  the Live tab is on. `fallback_reason` says which.
- Not built: `config_override`, the limit for pan/tilt speed, the pause look,
  Auto and the pre-flight as layers.
- Not connected to the app: no lock against the window's thread, and no edit
  calls the engine yet. A forgotten call would leave old light on stage.
- A new rig is three times slower than today and stops the light for about
  0.2 s at 20 universes. It should be built on the side and swapped in.
- A big Live change and a movement of all heads can miss a frame or more.
- One branch for three fades on top of each other on one channel was never
  reached by the 6 random shows it was checked with.
- A gradual tempo change works out the pan tracks again in every frame. Its
  cost was not measured by itself.
