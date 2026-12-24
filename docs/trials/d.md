# Trial D: the output in its own process

Night of 2026-12-23 to 24, branch `trial/d-process`. Today's calculation,
unchanged. Off by default, `LM_OUTPUT_PROCESS=1` switches it on.

> **Corrected 2026-12-24, 04:00.** The first version said 27 Hz become 44 Hz
> and the window still hangs for 0.23 s because of its own painting. Both came
> from the benchmark: its window had grown to 5104 x 3452 pixels, eleven times
> the area. It is now held at 1600 x 1000, and the results were measured again.

## The answer

- **Does the light keep its rate when the window is busy? Yes.** The more the
  window has to do, the larger the gain. The packets are the same as today's.
  - Timeline without the 3D view, quiet fast computer: small, 42.3 to 43.9 Hz
    at 20 universes. Today's program is already close there.
  - While blocks are moved: 38.6 to 43.7 Hz, the worst gap 344 to 50 ms.
  - With the 3D view, loaded computer: about 23 to 41 Hz.
- **Does the window stop hanging? Without the 3D view yes.** The hang (p95)
  goes from 30 to 18 ms, as short as with the output switched off (21 ms).
  Finding 1 of the plan is right. With the 3D view the drawing of the picture
  remains, which the processor does here instead of a graphics card.
- **What stays tight:** one frame still takes 15 ms (p95 21 to 23 ms) on these
  fast computers. On a NUC the process alone would probably not hold 44 Hz.
  It needs the faster calculation as well.

## What was built

- `utils/artnet/output_process.py`: the process. Arbiter, song playback, Live
  layer, pause look, sending and mirror, in one loop with one thread.
- `utils/artnet/output_remote.py`: the window's side. Two classes take the
  place of `OutputArbiter` and `ShowsArtNetController`.
- Small branches in `gui/gui.py`, `gui/tabs/shows_tab.py`, `main.py` and
  `utils/timeline_edit_lock.py`.

How it works:

- **To the process:** messages through a pipe. The project without songs
  (compared once a second, 1 ms), lanes block by block, the Live tab's state,
  transport, the song position with its time stamp.
- **The song's clock** runs on in the process, so the light also goes on while
  the window hangs. Without a sound file it waits after 0.1 s, because the
  window counts the time then.
- **Back to the window:** the newest frame in shared memory. Old ones are
  overwritten, never queued.
- **Edits** are found by comparing the pickled blocks, whoever changed them.
  Only the changed block is sent.
- **Start method "spawn"**, as on Windows. The process is ready after 0.1 to
  0.3 s and does not load the window.
- **The window dies:** one blackout, then the process ends (tested with kill).
  **The process dies:** the window starts another within about a second and
  tells it everything (tested).

## How to run it

```sh
LM_OUTPUT_PROCESS=1 python main.py

# the same light?
python scripts/frame_referee.py check REFERENCE --tolerance 0 \
    --engine scripts.output_process_engine:InProcess
# the real window, without a screen, before and after in turns
OUT=/some/folder scripts/compare_output_process.sh 3 20 10
# with a virtual screen and the 3D view: run with 0 and with 1
LM_OUTPUT_PROCESS=1 python scripts/benchmark_window.py --universes 20
# as the program does it by itself, with a window that grows
OUT=/some/other/folder WINDOW=free scripts/compare_output_process.sh 2 20
# no window, beside a program that never pauses
python scripts/benchmark_output_process.py --universes 10 20
# tests
python -m pytest tests/unit/test_output_process.py tests/unit/test_benchmark_window.py -n 2
```

## Results

**The same light:** 127 of 127 cases to the last bit, all of them calculated
in the other process, none by today's path.

**The real window, undisturbed, 1600 x 1000.** Cluster node (Ryzen 9 9900X,
load 0 to 3 percent), 3 rounds in turns, medians, mixed rig. Qt without a
screen: the timeline is painted, there is **no 3D view**. Times in ms, p95 /
worst.

| Universes, cores | What runs | Rate before | after | Gap before | after | Hang before | after | Hang, output off |
|---|---|---|---|---|---|---|---|---|
| 20, 4 | song, timeline | 42.3 | **43.9** | 36 / 38 | 26 / 33 | 30 / 45 | 18 / 25 | 21 / 26 |
| 20, 4 | the same, moving blocks | 38.6 | **43.7** | 37 / 344 | 27 / 50 | 37 / 157 | 17 / 242 | |
| 20, 4 | song and look, Live tab | 40.5 | **43.4** | 25 / 340 | 26 / 67 | 27 / 305 | 11 / 198 | |
| 20, 4 | song, Setup tab | 43.5 | 43.3 | 27 / 88 | 26 / 86 | 26 / 88 | 11 / 18 | |
| 20, 2 | song, timeline | 42.3 | **43.7** | 36 / 40 | 30 / 32 | 30 / 41 | 24 / 27 | 21 / 25 |
| 20, 2 | the same, moving blocks | 38.7 | **42.0** | 37 / 224 | 34 / 56 | 37 / 219 | 26 / 160 | |
| 20, 2 | song and look, Live tab | 40.4 | **42.5** | 26 / 301 | 28 / 68 | 27 / 257 | 11 / 111 | |
| 10, 4 | song, timeline | 43.3 | 44.0 | 33 / 37 | 25 / 28 | 25 / 38 | 18 / 23 | 21 / 22 |
| 10, 2 | song, timeline | 43.4 | 44.0 | 32 / 39 | 27 / 29 | 24 / 35 | 21 / 27 | 21 / 25 |

An independent check fixed the size only after the tabs were opened and got
40.1 to 40.4 Hz before and 42.9 to 43.0 Hz after (4 cores, timeline), with
hangs of 45 to 47 and 16 ms.

**The same with a window left to grow** (`WINDOW=free`, same jobs, 2 rounds,
20 universes, song and timeline). This is what the first version reported:

| Cores | Window | Rate before | after | Hang before | after | Hang, output off |
|---|---|---|---|---|---|---|
| 4 | 5104 x 3452 | 27.9 | 43.9 | 406 / 437 | 247 / 254 | 228 / 228 |
| 2 | 5104 x 3452 | 25.6 | 41.4 | 402 / 418 | 369 / 371 | 236 / 246 |

**With the 3D view, 1600 x 1000:** only on the local computer, on a virtual
screen, in turns, medians. It was **loaded by others** in nearly all rounds
(2 to 100 percent just before a run). The processor draws the picture; with a
graphics card the hangs with 3D should be shorter, not measured.

| Cores, rounds | What runs | Rate before | after | Gap before | after | Hang before | after | Hang, output off |
|---|---|---|---|---|---|---|---|---|
| all, 8 | timeline and 3D | 23.2 | **41.2** | 85 / 214 | 31 / 127 | 1249 / 1280 | 329 / 343 | 300 / 306 |
| all, 8 | timeline without 3D | 29.9 | **41.8** | 50 / 85 | 32 / 42 | 158 / 205 | 58 / 92 | |
| 4 (`taskset -c 0-3`), 4 | timeline and 3D | 24.6 | **43.1** | 103 / 183 | 27 / 88 | 934 / 994 | 243 / 245 | 281 / 288 |
| 4 (`taskset -c 0-3`), 4 | timeline without 3D | 32.6 | **43.0** | 46 / 79 | 29 / 47 | 155 / 176 | 49 / 80 | |

With 3D the rate was higher with the process in all 12 rounds. Without 3D it
was lower in 2 of 12: 34.5 against 35.6 Hz, and with 4 cores 18.4 against
37.3 Hz. Other programs were running then; the cause was not examined.

**Beside a program that never pauses** (no window, cluster, 5 rounds, median):

| Universes, cores | Rate before | after | Gap before | after |
|---|---|---|---|---|
| 20, 4 | 4.4 | 43.4 | 239 / 352 | 24 / 86 |
| 20, 2 | 4.7 | 41.8 | 223 / 323 | 25 / 125 |
| 10, 4 | 10.2 | 43.8 | 122 / 179 | 24 / 61 |
| 10, 2 | 10.3 | 43.6 | 110 / 173 | 23 / 84 |

**A moved block, 20 universes,** from the change to the first frame with it,
three rounds in the real window at 1600 x 1000: 37 to 39 ms median with 4 cores
(127 edits, worst 106), 42 to 45 ms with 2 cores (113 edits, worst 248). The
window spends 10 to 14 ms on the first change of a drag, because it looks
through all lanes.

**Memory:** 46 MB more at 10 universes, 54 to 58 MB at 20 (shared pages in
part). The window does not get smaller: it still keeps its own channel maps
for Auto mode.

## What is missing

Size: S small, M several modules, L changes the structure.

| What | State | Size |
|---|---|---|
| Song, Live tab, pause look | in the process | |
| Edits while playing: blocks, lanes, patch, groups, marks | in the process | |
| Auto mode | works, but in the window as before: the loop moves over and back. It gains nothing. The engine with its sound analysis would have to move too. | L |
| Time code | reaches the process through the song position. **Not tested** with a real signal. | S |
| Pause look | built, **no test of its own** | S |
| Fixture library changed while running | the process keeps the old definitions until it restarts | S |
| A process that hangs without ending | is not noticed | S |
| Log of the process | goes to the console only, not to the log file | S |
| Packaged program | `freeze_support()` is in `main.py`, **not built or tried** | S to M |
| Windows | only "spawn" and portable parts were used, **not run there** | M |

With `LM_OUTPUT_PROCESS=1` the unit and e2e tests pass except 7: those look
into the Live engine of the window, which has nothing to do then. (For these
tests the output runs as a thread with the same messages, so that they can see
the packets.) So a Live pattern that keeps its beat through a rig change is
**not** checked in the process.

## Noted for the plan

- **Finding 1 stands.** With the output off a window of normal size hangs for
  21 ms (p95), and with the process for 18. Painting the timeline needs no
  repair of its own because of this.
- **A fault of the program itself: the window grows with the project.** A tab
  that was opened once raises the smallest size of the window. At 20 universes
  it is 5104 x 3452, at 10 universes 2668 x 1915, at 3 it stays as it was. Two
  places have no scroll bar: the list of groups on the Fixtures tab (height,
  `GroupsPanel` in `gui/tabs/fixtures_tab.py`) and the submasters on the Live
  tab (width, `LiveSubmasterBank` in `gui/tabs/live_tab.py`). **Not repaired
  here.** How a real desktop treats such a window was not tried. If it allows
  the size, the large hangs above are what the user gets.
- **The table "The real window" in the plan** was measured by the same script
  without a fixed size, so its rows for 10 and 20 universes most likely show
  the grown window. Measure them again (`benchmark_window.py` of this branch).
- **Finding 3** (sending packet by packet) is no longer needed with this: all
  20 universes leave within 0.2 ms even beside a busy program.
- **It fits the other trials.** The process calls `tick_once`. A faster
  calculation goes in there without touching the way to the window.

## An accident

The first run of the e2e tests with the process switched on (about 23:26 to
23:29) replaced the network only in the window's process, as those tests do.
The new process most likely sent **real Art-Net packets**: broadcast on the
local network and to the made up addresses of the tests (10.x, 2.0.0.1). It
was not recorded, so what left is not known. An Art-Net node that was on in
the house may have shown test values for up to three minutes.

Since then `LM_ARTNET_LOOPBACK_ONLY` is set for every test and measurement:
the process drops whatever is not for 127.x
(`test_measurements_and_tests_stay_off_the_network`).
