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
- The referee's cases contain no crossfade of two movements (`_one_effect`
  takes the flag away), and the first random shows had none either. An
  independent check found that such a crossfade stopped the engine: no light
  on the whole rig for as long as the overlap lasted, 88 of 1320 frames of
  `tests/fixtures/ramps_crossfade.lms`. The first version of this page, with
  "198 of 200 right", did not know that. It is repaired. The tests of this
  trial now contain such crossfades, the referee still does not:
  - all 1320 frames of that project are right, and 88 frames of the large show
    with 20 universes and 60 crossfading movements;
  - 100 random shows and 100 shows in which up to three blocks of every kind
    fade over each other, each with and without the Live tab: 394 of 400 right.
- In the six others only the way of a head to the same beam differs: two
  positions of the yoke are equally good and rounding decides. All 25 wrong
  values there also change in today's code when its angles are moved by at
  most 1e-11 degrees, and the 3D view is right in all six. The head may turn
  there another way than today.
- Eight errors planted into the fades: six are found. The two others are in
  the case that a lower block sets a light channel which the one above leaves
  alone. No lamp in the demo shows, the large rig or the test project has such
  a channel, so that case is untested.

## Speed

Cluster node (Ryzen 9 9900X, 3 cores given, load 1 to 2), median / 99th
percentile in ms of one frame. A frame may take 22.7 ms at 44 Hz. Sending is
not included.

| Universes | Scene | Today | Trial A | Ready | Rounds |
|---|---|---|---|---|---|
| 20 | timeline | 12.67 / 33.74 | 0.48 / 3.60 | 0.3 s | 5 |
| 20 | effects-stagger | 32.53 / 36.22 | 0.22 / 0.25 | 0.3 s | 5 |
| 20 | all | 29.27 / 52.54 | 0.84 / 3.96 | 0.3 s | 5 |
| 60 | timeline | 85.63 / 204.47 | 1.19 / 4.27 | 0.7 s | 3 |
| 60 | effects-stagger | 274.46 / 297.13 | 0.46 / 0.49 | 0.7 s | 3 |
| 60 | all | 340.25 / 469.48 | 2.03 / 5.34 | 0.7 s | 3 |
| 100 | timeline | 142.00 / 339.24 | 1.80 / 7.13 | 1.0 s | 1 |
| 100 | effects-stagger | 703.66 / 757.26 | 0.72 / 0.77 | 1.0 s | 1 |
| 100 | all | 655.22 / 876.48 | 3.11 / 8.98 | 1.0 s | 1 |

The desk PC was under a load of about 100 all night. There, 20 universes
(3 rounds, earlier commit) took 0.79 / 23.05, 0.40 / 1.29 and 1.59 / 9.05 ms.
The NUC was not measured.

## Edits (same node, ms, with the next frame, median / worst)

| | 20 universes | 60 universes |
|---|---|---|
| A frame in which a block starts or ends | 0.90 / 1.30 | 2.15 / 3.37 |
| One dimmer block changed | 0.96 / 1.11 | 2.20 / 2.25 |
| One movement of 8 heads | 2.31 / 2.46 | 3.56 / 3.62 |
| One movement of all heads | 8.73 / 21.83 | 28.48 / 56.36 |
| Many movements crossfade at once (20 and 60 lanes) | 0.41 / 1.65 | 0.84 / 4.05 |
| The same, today | 15.52 / 60.30 | 94.42 / 235.17 |
| Another rig | 172.52 / 231.85 | 610.24 / 647.04 |
| The same, today | 55.77 / 76.95 | 303.30 / 311.00 |
| Live tab, all on at once, one try | 41.84 | 290.33 |
| The same, today | 2409 | 21062 |
| Live tab, one more shape | 3.97 / 3.97 | 8.32 / 10.23 |
| The same, today | 74.45 / 77.86 | 512.06 / 514.48 |
| "timeline" beside a busy thread | 2.16 / 10.69 | 4.66 / 15.82 |
| The same, today | 22.68 / 114.64 | 171.96 / 1160 |
| "all" beside a busy thread | 5.12 / 13.47 | 9.86 / 22.07 |
| The same, today | 54.99 / 150.75 | 540.81 / 802.38 |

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
- A new rig is two to three times slower than today and stops the light for
  about 0.2 s at 20 universes. It should be built on the side and swapped in.
- An error in the engine is not caught: the frame is lost and today's code does
  not step in. `fallback_reason` only covers what is known beforehand.
- A big Live change and a movement of all heads can miss a frame or more.
- A gradual tempo change works out the pan tracks again in every frame. Its
  cost was not measured by itself.
