# Many universes: measurements and plan

Target set by the user: **20 universes at 44 Hz on a NUC**, a much weaker
computer than the one measured. The console to beat is the ChamSys MagicQ
MQ500M+ Stadium (400 universes).

## Where it stands (2026-12-24)

Built on branch `many-universes` (from `v1.6b-matrix-effects`). The rest of
this document is the way there: measured before the change ("The answer" to
"Findings"), plan, trials, and what was built.

| Step | State |
|---|---|
| Each universe to its own node, counters, broadcast warning (findings 2, 11) | built, always on |
| Packets of a frame leave together (3) | built, always on; the Windows part never ran |
| QLC+ export (8) | built, always on, the same files |
| The rig as one table (4 to 7) | built, **on**; `LM_LIGHT_ENGINE=classic` is the old way, also the fallback after an error |
| Faster 3D view (9) | built, **off**: Settings > "Faster 3D view (trial)" |
| Output in its own process (1) | built, **off**: `LM_OUTPUT_PROCESS=1`; Auto mode and the pre-flight stay in the window |
| Memory (10), ArtSync, searching for nodes (11) | not started |

**What it brings,** measured by the last check. A frame: cluster (Ryzen 9
9900X, load 5 percent), median / 99th percentile in ms, song, look, effects and
movements on all lamps; "song" is the timeline alone.

| Universes | everything, classic | new | song, classic | new |
|---|---|---|---|---|
| 20 | 32 / 57 | **1.0 / 1.4** | 13 / 35 | 0.7 / 0.8 |
| 80 | 272 / 301 | 2.3 / 3.5 | 58 / 91 | 1.2 / 2.5 |
| 160 | 847 / 938 | 3.6 / 41 | 118 / 218 | 1.7 / 41 |
| 400 | not measured | 10 / 123 | 324 / 2462 | 4.3 / 166 |

Up to 80 universes no measured frame was late (worst 5.7 ms). From 160 on single
frames are late: the next blocks do not get ready between two frames (cause as
found when it was built, see "The new calculation").

The real program with a song and the 3D view, 20 universes, OpenGL in software,
Ryzen 7 9800X3D tied to 2 or 4 cores, six runs each while others used 8 to 100
percent of the computer. Packets a second (44 is all), lowest to highest run, and
the worst gap of all runs in ms:

| | 2 cores | 4 cores |
|---|---|---|
| classic, old 3D | 15 to 33, 262 | 17 to 26, 191 |
| classic, new 3D | 13 to 37, 200 | 13 to 42, 161 |
| **new, old 3D (as it is set now)** | **14 to 43, 299** | **16 to 44, 170** |
| new, new 3D | 43 to 44, 65 | 43 to 44, 56 |
| new + process, old 3D | 44, 49 | 44, 48 |
| new + process, new 3D | 44, 78 | 44, 55 |

**So the new calculation alone is not enough while the 3D view is open.** In 5 of
12 runs it sent only 14 to 27 packets a second, among them all three that began
on a quiet computer (8 to 15 percent). The calculation took 2 ms in the
median, but the longest frames lasted as long as a picture, so the output most
likely waits for the picture. The faster 3D view or the process each prevent it. On a graphics chip the
pictures may be short enough anyway, that is what the NUC has to show.

One 3D picture took 140 to 490 ms the old way and 11 to 43 ms the new way (with
the new calculation).
Export with 10 universes (cluster): 83 s before, 24 s now, memory 0.87 to
0.34 GB, the same number of steps. The referee: 219 cases right, in the window
and through the process.

Memory of the window at 20 universes after all tabs were open and a song had
played (`benchmark_window.py`, one run each, OpenGL in software, which keeps the
3D data in this memory too): 2290 MB with the old calculation and old 3D view,
1096 MB with both new, and with the process 1034 MB plus 143 MB for the process.
Which of the two changes saves how much was not separated.

**What is open**

1. **The default:** as it is set now, the output can stutter with the 3D view open
   (table above). The faster 3D view or the process has to become the default.
2. **The NUC:** `python scripts/nuc_check.py`, about five minutes on Linux or
   Windows, sends only to 127.0.0.2 and writes `lichtmaschine-check.txt` to send
   back. Then decide which of the two.
3. **Windows:** nothing of this ran there. What the CI has to show stands under
   "What Windows has to show".
4. A real screen, a graphics chip and real Art-Net nodes.
5. Late single frames from 160 universes on, and Auto mode in the process.

## The answer (before the change)

**What happens with 10 to 20 universes?** The light still moves, but not
smoothly, and the window becomes slow.

- **Up to 5 universes (about 110 lamps) it runs well:** 40 to 44 frames a
  second, the window stays usable.
- **10 universes (about 260 lamps) is the limit:** 37 to 39 frames a second
  with the timeline open, the window hangs for 0.2 s at a time.
- **20 universes (about 510 lamps) is too much:** 21 to 24 frames a second,
  the window hangs for up to 0.8 s.
- **Several Art-Net nodes do not work at any size.** Everything goes to the
  first IP address, the other nodes get nothing. A large rig needs this first.

**What breaks first** is not the network. Sending 20 universes takes 0.1 ms of
the 22.7 ms a frame has. The effects are calculated in Python, and in Python
only one thread works at a time: the output and the window wait for each other.

**What to change:** send each universe to its own node, repair four small
things that cost far too much, and move the output into a process of its own.
For 20 universes on a NUC, the calculation itself also has to change: the whole
rig as one table instead of lamp by lamp (see "How the big consoles do it").

## How it was measured

AMD Ryzen 7 9800X3D (16 threads), 29 GB, Linux, Python 3.13.16. Rigs and shows
from `demos/generate_large_rig.py`: every universe full (512 channels), a
192 s song with a lane for each group and two for all lamps. "Mixed" rotates
moving heads (16 bit), pixel bars and washes. All packets went to 127.x, in a
network of their own.

"Load" is how busy the computer was just before, in percent. Runs that were
disturbed were repeated, unless noted.

```sh
python scripts/benchmark_universes.py ticks          # also: wire, project, 3d, viewer
python scripts/benchmark_window.py --universes 20    # the real window
```

Both write JSON with `--json FILE`.

**Limits of these numbers**

- The window ran on a virtual screen, where the processor draws the 3D view.
  Rows with 3D look worse than on a real screen. The rows without 3D do not
  have this problem.
- One computer, and a fast one. A laptop will manage less.
- The show is busy on purpose. A quiet show needs less.
- No real nodes were involved.

## Measurements

> **Correction, 2026-12-23:** the numbers for "Everything", "Live: effects" and
> "effects with stagger" below are **too low**. The benchmark asked for an
> intensity effect by a wrong name, so only the movements ran. The same is true
> for "Tried" in finding 4 and for the figures derived from it. On a busy
> computer (load 80 to 100, so too high) the repeat gave 27.7 ms for effects,
> 41.4 ms with stagger and 54.0 ms for everything at 20 universes. A clean
> repeat on the cluster is under "How the time grows": 32 ms with stagger and
> 32 ms for everything. Timeline, looks, wire, window, export and 3D are not affected.
> Unknown names are now refused.

### One output frame, without a window

Milliseconds, mixed rig, load 2 to 38 except where noted. The budget is
22.7 ms; "late" is the share of frames above it.

| Universes | Lamps | Timeline median / p95 / p99 / worst | late | Timeline + look | late | Everything | late |
|---|---|---|---|---|---|---|---|
| 1 | 18 | 0.6 / 1.5 / 1.7 / 5.1 | 0 % | 0.8 | 0 % | 1.1 | 0 % |
| 3 | 80 | 2.0 / 2.7 / 3.0 / 11.7 | 0 % | 2.7 | 0 % | 3.6 | 0 % |
| 5 | 109 | 3.8 / 5.1 / 5.5 / 19.8 | 0 % | 4.9 | 0 % | 6.0 | 0 % |
| 10 | 258 | 7.3 / 10.0 / 11.1 / 42.5 | 1 % | 15.3 (load 66) | 1 % | 13.5 (load 90) | 7 % |
| 16 | 418 | 10.5 / 16.6 / 17.2 / 58.3 | 1 % | 13.8 | 0 % | 19.4 | 18 % |
| 20 | 509 | 12.6 / 32.9 / 34.5 / 70.2 | 10 % | 16.7 | 10 % | 23.5 to 29.4 | 100 % |
| 32 | 829 | 21.7 / 29.7 / 33.7 / 109.6 | 21 % | 95.5 | 100 % | 113.4 | 100 % |

"Everything" is the timeline, a look and live effects on all groups.

The parts at 20 universes, median in ms:

| Part | ms |
|---|---|
| Timeline playback | 11.4 |
| Live: colours only | 1.9 |
| Live: a look | 3.3 |
| Live: effects | 8.5 to 10.8 |
| Live: effects with stagger | 23.8 to 25.1 |
| Merging the layers, masters | 0.3 to 1.2 |
| Yoke conversion | 0.3 to 0.5 |
| Sending | 0.06 |
| Mirror to 127.0.0.1 | 0.05 |

The kind of lamp matters more than the number of universes (20 universes):

| Rig | Lamps | Timeline median / p95 | late | Look | Timeline + look |
|---|---|---|---|---|---|
| Pixel bars | 220 | 8.8 / 15.1 | 1 % | 2.5 | 11.3 |
| Moving heads | 360 | 13.9 / 24.0 | 10 % | 3.9 | 17.1 |
| Washes | 1020 | 14.2 / 22.3 | 2 % | 19.6 | 47.3 |

### How the time grows

`scripts/frame_referee.py scale`, median (99th percentile) in ms of one frame,
one run each on the cluster (Ryzen 9 9900X, otherwise nearly idle). These are the
corrected effects.

| Universes | Timeline | Effects with stagger | Everything |
|---|---|---|---|
| 1 | 0.6 (3.2) | 0.7 (0.7) | 1.2 (3.3) |
| 5 | 3.7 (12) | 3.8 (3.9) | 6.6 (14) |
| 10 | 7.2 (26) | 12 (12) | 15 (31) |
| 20 | 13 (52) | 32 (38) | 32 (69) |
| 40 | 26 (96) | 127 (136) | 175 (373) |
| 80 | 114 (220) | 448 (495) | 499 (1154) |
| 160 | 240 (580) | 1725 (1803) | 1409 (1759) |
| 400 | **686 (3148)** measured | about 9400, a guess | about 5300, a guess |

- Timeline: grows with n^1.2, with a jump between 40 and 80 universes (cause
  not examined; the grids of finding 5 are likely).
- Effects: n^1.7, close to n^2 at the end. Finding 4 is the cause: every group
  goes through the whole rig.
- The effects at 160 ran with a limit of 64 GB (6 GB were too little); 400
  universes do not fit into 64 GB either.
- Memory: each running effect has a `DMXManager` of its own with the whole rig
  in it (`LiveEngine`, `utils/artnet/live_engine.py:127`), so it grows with
  groups times lamps too.

A faster language for the same method would only move the limit. For 400
universes the time has to grow with n^1.

### On the wire

Packets counted by a second process on 127.0.0.1. "Busy" adds a thread that
calculates in Python without a pause: the worst case for a busy window.

| Universes | Timeline: rate | gap p95 / worst | Busy: rate | gap p95 / worst | One frame takes, busy |
|---|---|---|---|---|---|
| 3 | 43.9 Hz | 23 / 24 ms | 35.6 Hz | 33 / 43 ms | 10 ms |
| 10 | 43.8 Hz | 25 / 28 ms | 10.8 Hz | 116 / 123 ms | 71 ms |
| 20 | 43.2 Hz | 24 / 34 ms | 5.1 Hz | 221 / 228 ms | 152 ms |
| 32 | 42.3 Hz | 29 / 32 ms | 2.8 Hz | 388 / 393 ms | 278 ms |

Undisturbed, 20 universes leave within 0.1 ms.

### The real window

Mixed rig. "Hang" is how long the window did not answer, p95 / worst.

| Universes | What runs | Output | gap p95 / worst | Hang |
|---|---|---|---|---|
| 3 | song, timeline and 3D | 42.1 Hz | 28 / 30 ms | 31 / 35 ms |
| 3 | song, timeline without 3D | 43.4 Hz | 26 / 30 ms | 26 / 31 ms |
| 5 | song, timeline and 3D | 41.6 Hz | 31 / 35 ms | 48 / 59 ms |
| 5 | song, timeline without 3D | 43.5 Hz | 28 / 32 ms | 33 / 37 ms |
| 10 | song, timeline and 3D | 38.5 Hz | 41 / 49 ms | 191 / 212 ms |
| 10 | song, timeline without 3D | 40.7 Hz | 34 / 47 ms | 136 / 151 ms |
| 10 | song and look, Live tab | 43.2 Hz | 27 / 104 ms | 24 / 109 ms |
| 20 | song, Setup tab | 43.0 Hz | 26 / 86 ms | 23 / 69 ms |
| 20 | song, timeline and 3D | 22.7 Hz | 156 / 193 ms | 767 / 805 ms |
| 20 | the same, dragging a block | 23.6 Hz | 153 / 200 ms | 655 / 661 ms |
| 20 | the same, with autosave | 21.0 Hz | 161 / 450 ms | 693 / 699 ms |
| 20 | song, timeline without 3D | 28.2 Hz | 51 / 172 ms | 509 / 524 ms |
| 20 | song and look, Live tab | 40.5 Hz | 37 / 41 ms | 48 / 363 ms |

Load 8 to 19, at 20 universes 61. The song itself kept its speed (it follows
the audio).

### The rest of the program

| | 3 | 10 | 20 universes |
|---|---|---|---|
| Start | 0.9 s | 1.1 s | 0.9 s |
| Open the project | 0.2 s | 0.8 s | 1.0 s |
| Fixtures tab, first time | 1.0 s | 0.6 s | 0.5 s |
| Stage tab, first time | 0.8 s | 1.1 s | 1.3 s |
| Timeline tab, first time | 0.3 s | 0.7 s | 1.0 s |
| Auto tab, first time | 0.4 s | 0.7 s | 1.0 s |
| Any tab again, slowest | 0.2 s | 0.3 s | 0.5 s |
| Groups changed | 0.05 s | 0.08 s | 0.2 s |
| Save | 0.08 s | 0.14 s | 0.3 s |
| Fingerprint for the autosave | 2 ms | 4 ms | 9 ms |
| Project file | 0.2 MB | 0.5 MB | 0.9 MB |
| Memory, all tabs opened | 0.9 GB | 1.7 GB | 3.0 GB |
| QLC+ export | 22 s | 76 s | **215 s** |
| Exported file | 20 MB | 69 MB | **134 MB** |
| Steps in it | 28,959 | 101,134 | 191,288 |

The export is for **one** song of 192 s. The window was not opened with 600
and more lamps; the 20 universe rig has 509.

3D view on the integrated graphics chip, 1280 x 720, without a window:

| Universes | Lamps | New DMX values | Drawing | Chip busy after that |
|---|---|---|---|---|
| 3 | 80 | 0.2 ms | 2.2 ms | 0.5 ms |
| 10 | 258 | 0.6 ms | 7.2 ms | 0.2 ms |
| 20 | 509 | 1.3 ms | 14.5 ms | 0.2 ms |
| 32 | 829 | 2.2 ms | 24.0 ms | 0.2 ms |

The graphics chip is idle. The time goes into Python, one lamp after another.

### Correct at that size?

- **Universe numbers above 16: correct.** 32 universes arrive as 0 to 31.
- **Packet loss: none** on one computer. The separate viewer received every
  packet up to 32 universes; at 32 it drew 35 pictures a second and up to 63
  packets were waiting.
- **Several nodes: broken.** Four nodes with 5 universes each: all 20
  universes went to the first one.

## Findings, by what they cost at 20 universes

Size: S is a small, local change, M touches several modules, L changes the
structure. How long that takes is under "How we work on it".
"Tried" means a throwaway patch was measured, not kept.

### 1. Output and window wait for each other

- **Cost:** 44 Hz become 21 to 28 Hz, the window hangs for 0.5 to 0.8 s.
- **Evidence:** song playing, timeline open, no 3D, 20 universes. Output off:
  the longest hang is 16 ms. Output on: 117 ms, while the window itself uses
  only 14 % of a core. In the call stacks 94 % of the window's time is inside
  Qt, waiting for its next turn in Python.
- **Not the cause:** the painting of the timeline.
- **Tried:** shorter turns (`sys.setswitchinterval` 0.5 ms instead of 5 ms).
  It helps in a simple test, but in the real window it was slightly worse
  (20.9 instead of 22.7 Hz with 3D, 21.1 instead of 28.2 without).
- **Fix:** the output runs in a process of its own. The window sends it the
  project, edits, the song position and the state of the Live tab, and gets
  the frames back for the 3D view.
- **Size L, risk high.** Edits during playback, the Live tab, Auto mode, time
  code and the pause look all touch the output thread directly today. A gain:
  the light goes on if the window hangs.

### 2. All nodes get the same address

- **Cost:** with several nodes, only the first one works.
- **Evidence:** `artnet_target_from_config`, `utils/artnet/arbiter.py:65`,
  returns the first IP. Without any IP it falls back to broadcast, which
  Art-Net 4 forbids for DMX data.
- **Fix:** a target for each universe. Broadcast only if the user picks it.
- **Size M, risk low** (small rigs with one node behave as before).

### 3. Each packet gives up the turn

- **Cost:** in the worst case 44 Hz become 5 Hz.
- **Evidence:** `sendto` in `utils/artnet/sender.py:147` lets go of Python for
  every packet, 40 times a frame with the mirror. A busy thread then keeps it
  for up to 5 ms each time. One frame needs 152 ms instead of 0.1 ms.
- **Tried:** sending without letting go: 33 to 36 Hz instead of 5.
- **Fix:** hand over all packets of a frame in one call (`sendmmsg` on Linux;
  Windows needs its own way).
- **Size S to M, risk medium** (system calls on two platforms). Not needed any
  more once finding 1 is done.

### 4. The live effects calculate every universe for every group

- **Cost:** 8.5 to 25 ms.
- **Evidence:** `LiveEngine._render_lanes`, `utils/artnet/live_engine.py:242`
  to `:246`, clears and scans all universes for each effect and each step of
  the stagger. `_drop_ended_segment_intensities`, `dmx_manager.py:1051`,
  looks at every lamp each time. The rotation of a lamp
  (`utils/orientation.py:125`) is recalculated in every frame.
- **Tried:** only the universes and lamps an effect uses, rotation kept:
  effects 9.7 to 7.2 ms, with stagger 26.3 to 10.6 ms.
- **Size S, risk low.**

### 5. Looks collapse above 64 groups

- **Cost:** none in the mixed rig (59 groups); with washes (80 groups) a look
  costs 19.6 ms. At 32 universes 40.5 ms.
- **Evidence:** `_LANE_GRIDS_KEPT = 64`, `utils/matrix_grid.py:386`. With more
  groups, every grid is thrown away and rebuilt in every frame.
- **Tried:** a larger limit: 40.5 to 7.0 ms at 32 universes, with the timeline
  95.5 to 27.7 ms.
- **Size S, risk very low.** One number, better bound to the project.

### 6. The timeline playback itself

- **Cost:** 11.4 ms median, up to 33 ms where many blocks overlap.
- **Evidence:** 35 % dimmer, 18 % movement, 12 % colour, 10 % finding the
  running blocks. A third of the dimmer part is a new random generator for
  every pixel in `sparkle`, `effects/dimmer_effects.py:341`.
- **Tried:** keeping the random numbers, together with 4: 12.8 to 10.8 ms, p95
  32.7 to 17.4 ms, late frames 10 % to 3 %. The values stay the same.
- **Fix beyond that:** split the lamps over several processes by universe.
  This follows from finding 1 and has not been tried.
- **Size S for `sparkle`, L for the split.**

### 7. A jolt when many blocks start together

- **Cost:** one frame of 70 to 120 ms, a visible hitch on the first beat.
- **Evidence:** at 8.0 s all lanes start a block. Two thirds of the frame go
  into 132 pan paths of the moving heads (`build_pan_track`, `utils/pan_track.py:169`),
  a sixth into the grids.
- **Fix:** prepare both shortly before the block starts.
- **Size M, risk low.**

### 8. QLC+ export

- **Cost:** 215 s and 134 MB for one song.
- **Evidence:** 88 % in `generate_lane_segment_steps`,
  `utils/to_xml/unified_sequence.py`. `get_channels_by_property`
  (`utils/effects_utils.py`) searches the fixture definition again for every
  lamp in every step.
- **Tried:** keeping the result: 29.3 to 12.9 s with 2 universes, same file
  size and number of steps. Whether the file is identical was not checked.
- **Size S, risk low** (check with the export hashes). The file size is a
  separate question. Whether QLC+ opens such a file was not tried.

### 9. The 3D view draws every lamp on its own

- **Cost:** 14.5 ms a picture, all of it time the output cannot use.
- **Evidence:** `FixtureManager.render`, `visualizer/renderer/fixtures.py:3711`
  and `:3715`: 62 % light beams, 36 % bodies. `:3706` also compares every lamp
  with every other.
- **Fix:** draw equal lamps together (instancing). Before that: fewer pictures
  a second while a large rig plays.
- **Size L for instancing, S for fewer pictures. Risk medium** (the picture
  has to stay the same, golden screenshots).
- **Built 2026-12-24, off by default:** `visualizer/renderer/batched_fixtures.py`,
  switched with Settings > "Faster 3D view (trial)" or `LAMP_DRAWING=batched`
  (`single` for today's way; the variable goes before the setting). A lamp type
  it cannot draw, an error in it or an error of the card gives those lamps
  today's drawing and a line in the log. Check both ways with
  `python scripts/compare_lamp_drawing.py pictures` (or `speed`). Before it
  becomes the default: a look on a real screen, a run on Windows and on the NUC.

### 10. Memory

- **Cost:** 3 GB. The Fixtures, Stage, Timeline, Auto and Live tabs add 0.3 to
  0.6 GB each.
- **Cause:** not examined. Part of it may be the processor drawing the 3D view.
- **Size:** unknown.

### 11. What the Art-Net 4 specification says

| Topic | Today | Matters with 20 universes and several nodes? |
|---|---|---|
| Target | one IP for all | **Yes**, see 2 |
| Sequence number | one counter for all universes, uses 0 | Little. The order stays right, but 0 means "switched off" and losses cannot be counted. Fix it along with 2 (S). |
| ArtSync | not sent | Not at first. Optional; useful if pixel surfaces on several nodes tear. |
| All packets at once | yes | No. 20 universes are about 4 Mbit/s. |
| Unchanged universes | sent every time | No. Sending costs almost nothing. The specification allows once per 0.8 to 1 s. |
| Searching for nodes (ArtPoll) | not done | No, as long as the user types in the addresses. |

## How the big consoles do it

From manuals and product pages, 2026-12-23. How the programs are built inside
is not published; where this is a conclusion, it says so.

1. **The output is separate from the screens.** With Avolites and Hog, extra
   processors in the network take over the calculation (Titan Net Processor:
   16 universes each; DP8000: 16 universes, including fades and effects).
   grandMA3 has processing units for it.
2. **They have limits too.** grandMA3 onPC stops at 4,096 parameters,
   a processing unit M adds 4,096. An Avolites console calculates 16 universes
   by itself (D7 and D9: 32). MagicQ on a PC does up to 64 universes.
3. **They do not insist on 44 Hz.** grandMA3: 30 Hz is the default and
   the maximum. Hog DP8000: 25 Hz is the default. grandMA3 also sends unchanged
   universes less often.
4. **They store effects, not frames.** A grandMA3 phaser is two or more steps
   and a speed. We do that too, but not in the QLC+ export.
5. **The calculation is compiled code working on plain tables of numbers**
   (a conclusion, not published). QLC+ is open and written in C++.

**Python is no obstacle if it only gives the orders.** NumPy does the counting
in compiled code. Tried with an artificial frame: 20 full universes, every
channel with a wave, fades, a colour mix and a second layer on top, plus the
aim of 160 heads. **0.3 ms** median, 1.6 ms worst, against 12 to 25 ms today.
The real effects are more varied, so expect more than that. But a NUC could be
several times slower and still have room.

Python without the shared lock ("free-threaded") would solve finding 1 by
itself, but no PyQt6 or PySide6 for it was found.

Sources:
[grandMA3 parameters](https://help.malighting.com/grandMA3/2.4/HTML/system_parameter_expand.html),
[grandMA3 processing units](https://help.malighting.com/grandMA3/2.3/HTML/key_pu_technical_data.html),
[grandMA3 DMX rate](https://help.malighting.com/grandMA3/2.2/HTML/dmx.html),
[grandMA3 phasers](https://help.malighting.com/grandMA3/2.4/HTML/phaser.html),
[Hog DP8000](https://www.etcconnect.com/webdocs/Controls/HOG/HTML/en/sect-working_w_ob.htm),
[Avolites TNP](https://avolites.com/product/titan-net-processor/),
[MagicQ PC wing](https://www.bhphotovideo.com/c/product/1758223-REG/chamsys_chpcwingcmpct_magicq_pc_wing_compact.html),
[PySide6 6.12](https://qt.io/blog/qt-for-python-release-6.12-is-here).

## Decided by the user (2026-12-23)

1. 20 universes have to work, on a NUC.
2. All of it comes after the matrix effects. For now only planning.
3. Without an IP address the output still broadcasts, with a warning.
4. The 3D view is not slowed down yet. Investigate first.
5. The size of the QLC+ export is investigated, see below.
6. The goal stays 44 Hz, also for large rigs and on the NUC. No drop to 30 Hz.
7. The rig as one table is the way to go.

## Plan

**Stage 0: investigate** (still planning, no change to the program)
1. Run the benchmarks on the NUC. Until then every number for it is a guess.
2. A trial of the table: one dimmer effect, one colour and one movement for
   the 20 universe rig, compared byte by byte with today's output.
3. A trial of the output in its own process, with the real window open.
   Compare it with a core in Rust that calculates and sends without Python's
   lock: it could make the separate process unnecessary, but adds a second
   language and a compiler to every build. The table comes first either way.
4. The 3D view: what instancing brings, and what the NUC's graphics manage.
5. The QLC+ export: how large a file QLC+ 4 and 5 still open, and what is lost
   if a large show is exported as effects only.

**Stage 1: correct and cheap**
1. A target for each universe, a counter for each universe (2, 11), the
   warning for broadcast.
2. The small repairs (4, 5, `sparkle` in 6, 8).
3. Grids and pan paths ready before the block starts (7).

**Stage 2: output in its own process** (high risk)

The window and the output no longer wait for each other (1, 3).

**Stage 3: the whole rig as one table** (size open until the trial, high risk)

Replaces the calculation lamp by lamp (4, 6). Group by group, each step
compared with the old output. If the trial fails: split the lamps over
several processes, which a NUC with few cores can do less well.

**Stage 4: 3D view** (9), depending on stage 0.

**Later:** memory (10), ArtSync.

The benchmarks run again after every stage, on this computer and on the NUC.
Goal: at 20 universes with everything running, 99 % of the frames within half
the time available, on the NUC.

### The QLC+ export

The size is not a fault of QLC+ alone. QLC+ has no fades and effects like ours
in a show, so our export writes the values of every lamp for every step:
191,288 steps for one song. In a forum post, a 70 MB file made QLC+ use more
than 2 GB of memory and took 26 s to open in version 4 and 8 s in version 5
([thread](https://forum.qlcplus.org/viewtopic.php?p=45865), not repeated
here). Ours has 134 MB for a single song.

To investigate:
- Above a limit, export only the effects (scenes, chasers, movements), not the
  show. Smaller, but the timeline is lost.
- Use QLC+'s own functions where they fit (EFX for movement, RGB matrix).
  Smaller, but they look different from our output.
- Write equal blocks only once. Nothing is lost; how much it saves depends on
  the show.

## Results of the trials (night of 2026-12-24)

Each trial sits on its own branch `trial/...` with a report in
`docs/trials/`. Each was built by one agent, checked by a second and repaired
where needed (A, B and D: see their reports); a last one measured all of them again. Nothing is connected to the app,
and **nothing was measured on a NUC**.

### One frame, everything on, median (99th percentile) in ms

Cluster, processor time, 3 rounds of 110 frames; today from "How the time grows".

| Universes | Today | A: NumPy by group | B: NumPy, song prepared | C: Rust |
|---|---|---|---|---|
| 20 | 32 (69) | 0.86 (4.1) | 0.60 (0.8) | 0.21 (0.6) |
| 80 | 499 (1154) | 2.7 (9.4) | 1.4 (2.1) | 0.92 (1.3) |
| 160 | 1409 (1759) | 5.6 (21) | 2.4 (3.8) | 2.1 (2.9) |
| 400 | about 5300, a guess | 14 (49) | **5.8 (10.2)** | **7.0 (11.5)** |
| Growth at the end | n^1.5 | n^1.0 | n^1.0 | n^1.3 |

Only the calculation: sending 400 universes, the window and the 3D view are not
in it. B needs 9 s to get ready at 400 universes, C 2 s.

### Verdict

| Trial | Verdict |
|---|---|
| A | Dropped: slower than B, single frames of 32 to 51 ms within a song at 20 universes. |
| B | **Recommended.** Right in all 127 cases and all random shows. Weak: gliding tempo (11.4 ms a frame at 20 universes), and 122 ms a frame beside a busy Python thread unless the switch interval is short (then about 5 ms with sending). |
| C | Reserve. Best at gliding tempo (0.65 ms), new rigs and edits; sends by itself at 44 Hz whatever the window does. Price: every effect in two languages, Rust in CI and release. |
| D | Keep, last step. With today's calculation too little (about 32 Hz under load with 3D); with B inside 44.0 Hz. |
| E | Keep. 0.6 instead of about 15 ms of Python for a 3D picture with 509 lamps. Needs a look on a real screen and Windows. |
| F | Merge `589a87f` (3.5 to 3.8 times faster, same file) and `f428230` (**bug: with 10 or more universes QLC+ loses 2 to 9**). `--compact` later, `--effects-only` not: duplicate function numbers in some shows. |

### Order

1. F (both commits) and G (a target for each node).
2. Crossfading movements in the referee (it had no such case, and A crashed on
   one); the random shows with edits as a permanent test.
3. E, off by default until seen on a real screen.
4. B behind the output, today's code as a switch and as the fallback on errors.
   Main danger: an edit that is not reported to the engine leaves old light.
5. Measure on the NUC: today, B, B + E, C.
6. D with B inside, if the NUC needs it. C if B misses the goal there.

**Decided by the user (2026-12-24):** build it in this order now, on the finished
matrix effects (branch `many-universes`). The pan path may be chosen once per
block, so that a gliding tempo gets cheap in B, as long as the difference cannot
be seen. The NUC, from memory: an i3, Windows now, probably Linux later, 8 or
16 GB of memory. D is built as well, off by default until the NUC was measured.

**Step 1 is built** (branch `build/small`, 2026-12-24). Export: 3 universes
25.7 to 7.4 s, 10 universes 97.8 to 26 s, memory 1.52 to 0.37 GB, the same file
(cluster, load 4 to 5). Each universe goes to its own node, one without an
address is broadcast and named in the Universes tab. Finding 3 is repaired as
well (`utils/artnet/fast_send.py`): beside a busy Python thread 20 universes
with a song arrive 31 to 33 times a second instead of 5 (cluster, load 0 to 5).
On Windows this has not run yet. The check afterwards (branch
`many-universes`) repaired: a universe added during a song was broadcast
instead of going to its node, E1.31 universes had left the only node, and one
address the system had to look up could stop the light of all. 393 random shows
export the same file as before. ArtSync and searching for nodes stay open.
Both faults below were real and are repaired.

Reported by the trials: the window grows to 5104x3452 at 20
universes (two lists without a scroll bar; this also made older window numbers
too bad), and two moving heads on one address aim wrong.

## The new calculation (stage 3, built 2026-12-24)

`utils/frame_table/` is trial B as a complete engine. The program uses it (see
"In the program" below).

**The same light.** Now 219 referee cases (41,478 frames), with looks, texts and
pictures in blocks, crossfaded movements, saved looks, scenes, pause look,
pre-flight, Auto mode, a held song, the pan/tilt limit and edits. The reference
is `~/.cache/lichtmaschine-desk-tools/reference-2`. All are right within the
tolerance, 121 to the last bit. `scripts/random_shows.py` plays made-up shows
with an edit every half second; a few of them run in the normal tests
(`tests/unit/test_frame_table.py`).

**Time of a frame**, everything on, median (99th percentile) in ms, processor
time. Cluster (Ryzen 9 9900X, shared), 4 ms of work ahead between two frames:

| Universes | Today | Table |
|---|---|---|
| 20 | 32 (59) | 1.0 (3.3) |
| 80 | 274 (311) | 2.2 (3.5) |
| 160 | not measured again | 3.7 (**43**) |
| 400 | not measured again | 10 (**122**) |

From 160 universes on, 4 ms are not enough to prepare the next blocks after a
cold start: single frames take 40 to 400 ms (one of 792 ms at 400 universes).

**Single frames at 20 universes** (cluster, 192 s song): the frame after an edit
of a block or new targets 5 to 7 ms, after a tempo change or a jump 14 to 16, a
new rig 3 (151 ms of work beside the old one), a Live tab change on all groups
at once 1 to 14, only Sparkle on all groups 30. Auto mode 0.3, up to 29 at a bar
line. Prepared states: 109 MB at most (limit 120), the process grew by 161 MB.

**Gliding tempo stays exact.** One path for each block was tried on 120 made-up
shows: the beam differs by 0.011 degrees at most and the large pan jumps inside
blocks drop from 2618 to 2077, but 6 of 13,056 sections of a head got a jump
more than today. That was the condition, so it was dropped. It is not needed:
only the end of a block moves on the curve, so the path is chosen again only when
that reaches the next sample. A frame costs 0.7 ms then (all measured on the
Ryzen 7 at low load). Movements shorter than one round are sampled anew in every
frame: 5.8 ms if all heads do that.

**Checked again with another generator** (2026-12-24): `scripts/random_rigs.py`
makes up the rig as well (all definitions and modes, lamps in several groups,
wrong patches, deleted universes, jumps exactly onto block edges, edits, Live
tab, Auto mode). Four errors, all repaired and each with a test: a moved fixture
without a definition left the grid of its lane as it was; the pan/tilt limit
started again from the new aim after a new patch; a paused look kept the old aim
for up to 0.25 s after a change on the stage; and the first frame of a sparkle
block took 10 to 16 ms, because its random numbers were not drawn before.
Afterwards 3600 shows: 6 differ, all looked into:

- Lamps that share channels (4). Two pixel bars without a dimmer on one address
  follow the pattern of one or the other while a block fades. A channel that is
  the pan of one lamp and the red of another fades like only one of them. Heads
  that share an address with the pan/tilt limit on.
- Two poses of a yoke that are exactly equally near (2): the last bit decides.
  The beam is the same, the head may go the other way round.

Where today's output is wrong and the table is not: while a look fades, today
dims two lamps on one address twice.

The recorded reference is genuine: the code from before the table (`effects/looks.py`
and `utils/pan_track.py` of 8a012aa) gives all 219 cases to the last bit. The pan
paths of 12,000 made-up curves are the same as before c9b19cc. The numbers on one
path for each block were measured again with other shows: 3307 jumps become 2119,
fewer in 110 of 2410 sections of a head, more in 24. The decision stands: heads
would swing less, but it is a visible change of today's light, for another day.

A 240 s song at 20 universes (Ryzen 7, load 23 to 26): the states reach their
limit of 120 MB, the process grew by 170 MB. After the first frame (45 to 78 ms
when nothing was prepared) no frame took more than 2 ms.

### In the program (built 2026-12-24)

`utils/artnet/light_engine.py` puts the table behind the one OutputArbiter.
Playback, Live tab, pause look, Auto mode and pre-flight all go through it. The
arbiter keeps its rules (claims, slot, masters, dark universes, yoke for the
lamps only) and its sending.

- **Switch:** `LM_LIGHT_ENGINE=classic` is the code from before. Default is the
  table.
- **After an error** the same frame is made the classic way, and so are all
  after it until the rig changes or the output starts. Help > Warnings has one
  entry, the log the details.
- **A changed rig** gets a new table in a thread of its own; the old light goes
  on meanwhile. The first table is made by the first frame.
- **Edits:** TIMELINE_EDIT_LOCK itself remembers which lane was edited
  (`with TIMELINE_EDIT_LOCK.of(lane):`), so playback asks and nobody has to
  report. `tests/e2e/edit_watch.py` looks in the editing tests of the real window
  that no edit goes without it. Stage changes: `arbiter.stage_changed()`.
- **Short turns:** the switch interval is 20 us while a frame is made and sent.
- **Live tab:** no DMXManager for each running effect any more.
- **Referee:** `Today` is the classic code, `scripts.frame_referee_table:Program`
  the output of the program. All 219 cases are right.

**The real window at 20 universes** (Ryzen 7, load 8 to 40 of other work, one run
each, `scripts/benchmark_window.py`), milliseconds, median / 95th percentile:

| | classic | table, usual turns | table, short turns |
|---|---|---|---|
| a frame, Live tab in front | 22.5 / 28.0 | 2.2 / 3.7 | 1.4 / 1.9 |
| a frame, timeline without 3D | 17.9 / 24.3 | 1.9 / 25.7 | 1.5 / 11.1 |
| between two packets, timeline without 3D | 22.7 / 27.2 | 22.6 / 48.0 | 22.7 / 28.7 |
| between two packets, timeline and 3D | 24.3 / 166 | 26.1 / 244 | 36.0 / 129 |
| frames a second, timeline and 3D | 16.9 | 17.4 | 18.3 |

**With the 3D view open the light still stutters.** The calculation is no longer
the reason: one picture takes 150 to 220 ms here. Short turns do not help
against that, so most likely single OpenGL calls keep Python to themselves (not
looked into). OpenGL runs in SOFTWARE in this measurement; how it is with a
graphics chip is not measured.

**Checked again in the window** (2026-12-24, by somebody else than the builder).
`tests/e2e/test_same_light.py` makes the same random edits in two real windows,
one with each calculation (mouse, dialogs, stage, patch, Live tab, Auto,
timecode, pre-flight, another project), and compares every packet after each of
them. Errors found and repaired, each with a test:

- A paused song did not keep its light. A new table (a lamp turned, renamed or
  patched) and a change back to the old code calculated it again, with all edits
  made during the pause.
- A head turned in the venue pre-flight kept the old aim for up to some seconds
  at 20 universes: the dialog told nobody.

Not the same, and left so:

- An inverted axis counts one frame later, it needs a new table.
- Two heads on one address of which a lane drives only one: the old code took the
  pose of the yoke from the other one. The table takes the right one. With the
  speed limit of Auto on, they differ for a moment after such a patch.
- An effect speed of 0 (only in a file written by hand): the old code drops the
  whole song, the table goes on.
- A paused Live shape on a head that is turned in the pre-flight: the old code
  holds the old aim until the dialog closes, the table follows at once.
- A rig told again without a change: the old code lights bars without a dimmer
  in full for one frame, because it forgets their brightness. The table does not.
- A deleted dark universe is no longer sent, the old code sent zeros on.

Playback alone does not leak: 600 s at 20 universes stay at 377 MB (classic
345) without 3D. **Changing tabs all the time during a song** at 20 universes is
the one phase in which the table sends less often than the old code: 26 packets
a second against 32 (Ryzen 7, load 4 to 8, two runs each). Not looked into. A later run with the
faster 3D view as well did not show it (one run each, computer busy with other
work): 44 packets a second, 27 with the old calculation and the old view.

Still open: a full run of Python's garbage collector (45 to 100 ms at 20
universes); `gc.freeze()` after loading a project was not tried.

### The output in its own process (built 2026-12-24)

`LM_OUTPUT_PROCESS=1`, off by default. How it is built stands in
`utils/artnet/README.md`, section 5.

- **In the process:** the song, the Live tab with looks and pool, the pause look,
  masters and blackout, timecode, MIDI boards (they work the Live tab), a target
  for each node, the packets for the separate viewer. The 3D view of the window
  gets the newest frame through shared memory.
- **Checked by somebody else** (2026-12-24): the process killed after half of all
  steps of a random search, the window killed at 24 random moments (also while
  the process starts), quick on and off with Auto in between, two programs at
  once. The lamps went dark each time and nothing was left running. Repaired: the
  next process sometimes got the "quit" of the one before (the pipe was closed
  under its writer); a paused song was held at another moment by the next process
  after a jump in the pause; no light when no process can be started; one
  unreadable message ended the process. After a process died, Live effects and
  looks start over, and a paused song takes in the edits made during the pause.
- **In the window:** Auto mode and the pre-flight. They work, but gain nothing.
  Nothing had to be refused.
- **Checked:** all 219 cases of the referee through the process
  (`scripts.frame_referee_table:InProcess`), 150 random searches in two real
  windows (tests/e2e/test_same_light.py), the unit and e2e suites with the switch
  on, the desk tests with the switch on, and a packaged build on Linux (starts,
  sends, ends; `lichtmaschine.spec` needs no change).
- **Found by the random searches and repaired:** after opening a smaller project
  the process went on sending the universes of the old one, dark.

**The real window at 20 universes**, song playing (Ryzen 7 9800X3D, tied to 4 or 2
cores with `taskset`, OpenGL in software, two runs each, other work took 1 to 73
percent of the computer). Packets a second for each universe (44 is all), and the
longest gap between two packets in milliseconds:

| | 4 cores, without | with | 2 cores, without | with |
|---|---|---|---|---|
| timeline and 3D | 26, 26 / 156, 280 | 44, 44 / 27, 30 | 22, 22 / 142, 238 | 44, 44 / 26, 27 |
| the same, faster 3D | 44, 43 / 32, 67 | 44, 44 / 28, 26 | 44, 44 / 37, 42 | 44, 44 / 44, 29 |
| dragging a block, faster 3D | 43, 42 / 48, 63 | 44, 44 / 37, 27 | 44, 42 / 48, 57 | 44, 44 / 31, 28 |
| autosave, faster 3D | 38, 41 / 182, 113 | 44, 44 / 35, 34 | 42, 41 / 89, 150 | 44, 44 / 35, 35 |
| timeline without 3D | 44, 44 / 31, 29 | 44, 44 / 26, 27 | 44, 44 / 57, 45 | 44, 44 / 28, 26 |
| the rig told again every 0.8 s | 40, 41 / 170, 129 | 43, 44 / 74, 52 | 42, 43 / 131, 88 | 44, 43 / 55, 85 |

"Faster 3D" is Settings > Faster 3D view (`LAMP_DRAWING=batched`); the last two
lines are from those runs too. The last line is the one phase in which a frame is still late: a new patch means a new table.

- **The window** hangs as long as before: a picture of the usual 3D view takes
  some 200 ms here. A moved block reaches the lamps after 18 to 29 ms (median,
  faster 3D), after 28 to 342 ms with the usual 3D view, because the window sends it
  only when it has time.
- **Memory** at 20 universes: the process 133 to 147 MB (its own share, 150 to 164
  with shared libraries), the window 904 to 1037 with the faster 3D view and 2241 to
  2371 with the usual one. In a packaged build the process has 57 MB with 3 universes. It
  loads no OpenGL and no window; the packaged one loads QtCore, which
  PyInstaller does before our code.

Not checked: Windows (only CI could), a real node, a graphics chip, the NUC.

### What Windows has to show

The CI (`tests/unit`, `tests/e2e`, then the packaged program) runs these there
for the first time:

- `test_artnet_sender.py` (`TestOnTheWire`): sending through `ws2_32`
  (`fast_send.py`) arrives.
- `test_output_process.py`: starting with "spawn", the named pipe, the shared
  memory, dark lamps after the window died. The test with a hanging process is
  skipped there.
- `test_nuc_check.py`: the real window with the output in its own process, and
  the memory figures.
- `tests/visual`: the win32 goldens with the renderer changes.
- By hand on the NUC: the packaged program with `LM_OUTPUT_PROCESS=1` (no second
  window, no console, nothing in the task manager after closing), the firewall
  dialog, and a frame every 22.7 ms: `time.sleep` is exact enough only from
  Python 3.11 on. The Live effects still count with `time.monotonic`, which moves
  in steps of 16 ms before Python 3.13, as it always did.

## How we work on it

Writing code can run in parallel. Measuring cannot: two measurements on one
computer disturb each other. So correctness is checked in every workspace at
any time, and speed in one queue.

**Round 0: the referee** (one workspace, first). Built:
`scripts/frame_referee.py`, at first 127 cases with 22,555 frames, recorded in
about 20 s. Today's code matches itself to the last bit in a second run.
Tests: `tests/unit/test_frame_referee.py`.

Nothing can be compared before this exists.
1. A recorder: today's output for a set of shows (all demo shows, the large
   rigs, each effect on its own, Live tab, block changes), every channel in
   every frame, as the reference.
2. One command that gives a variant its result: correct or not (with the first
   wrong channel), then the milliseconds.
3. One fixed interface for the calculation: rig, show, time and Live state in,
   universes out. Every variant fits behind it, today's code is the first.
4. A results list in a shared folder: one line per run with commit, correct,
   median, 99th percentile, worst, load.

**Round 1: trials** (parallel, one workspace each, thrown away or kept)

| Workspace | Trial | Collides with |
|---|---|---|
| A | Table in NumPy, one array per group and effect | B, C (same task) |
| B | Table in NumPy, show prepared before playing, one array for the rig | A, C |
| C | The same in Rust, without Python's lock | A, B |
| D | Output in its own process, still with today's calculation | nothing in round 1 |
| E | 3D view: equal lamps drawn together | nothing |
| F | QLC+ export: speed, equal blocks once, limits of QLC+ 4 and 5 | nothing |
| G | Stage 1: targets for each node, small repairs, for real | later D |

A, B and C get the same small task first: one dimmer effect, one colour, one
movement, 20 universes. After that only the best one goes on.

**Rules for a comparison**
- Correct first. A wrong variant is not measured.
- Quick check: one scene at 20 universes, processor time only, some seconds.
  It sorts out the bad ones.
- Full run only for the best: all scenes, then the real window, alone on the
  computer (`measure.lock`), today's code again right before it.
- A difference under 10 % counts as equal. Then the simpler one wins.
- Each trial gets a few attempts. Without progress twice in a row it stops.

**Round 2: put together** (mostly one after another)

G first, then the winner of A to C with all effects (the effects can be split
over workspaces, each has its own reference), then D on top. E and F join at
any time. After each step the full tests, the benchmarks, and the NUC.

**The cluster** (two shared nodes) runs the correctness checks, many variants
at once, and export trials, a few cores per job. For speed it only says which
of two is faster, both in the same job. Window, 3D and the final numbers stay
on this computer and the NUC.

**How much is parallel:** round 1 almost completely, round 2 about half. Four
to five workspaces at once are sensible here (8 cores, and other projects
use them too), tests with `-n 4` instead of `-n auto`.

**Time** (Claude's own working time, a rough estimate): round 0 about an hour,
a trial half an hour to an hour, round 1 therefore one to two hours, round 2
three to six. What takes longer: waiting for a quiet computer, the Windows run
on GitHub, the NUC, and the user's decisions and checks on the real rig.

## Still open for the user

1. Run `python scripts/nuc_check.py` on the NUC and send back the file.
2. Look at the faster 3D view on a real screen, switching to and fro.
3. After that: do the process and the faster 3D view become the default?
4. A rounding difference of 1 of 255 (1 of 65535 for 16 bit pan and tilt) is
   allowed between the old and the new calculation. 121 of 219 cases are the same
   to the last bit. That was a suggestion here and is built this way.
