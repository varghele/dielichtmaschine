# Trial D: the output in its own process

Night of 2026-12-23 to 24, branch `trial/d-process`. Today's calculation,
unchanged. Off by default, `LM_OUTPUT_PROCESS=1` switches it on.

## The answer

- **Does the light keep its rate when the window is busy? Yes.** Real window,
  20 universes, timeline open: 27 Hz become 44 Hz (4 cores) and 26 Hz become
  42 Hz (2 cores). The packets are the same as today's.
- **Does the window stop hanging? No, only partly.** At 20 universes the hang
  goes from 0.40 to 0.26 s. With the output switched off it is still 0.23 s:
  that rest is the window's own work, not the output. On the Live tab the
  usual hang goes from 28 to 11 ms.
- **What stays tight:** one frame still takes 15 ms (p95 21 to 28 ms) on these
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
# no window, beside a program that never pauses
python scripts/benchmark_output_process.py --universes 10 20
# tests
python -m pytest tests/unit/test_output_process.py -n 2
```

## Results

**The same light:** 127 of 127 cases to the last bit, all of them calculated
in the other process, none by today's path.

**The real window, undisturbed.** Cluster node (Ryzen 9 9900X, load 0 to 3
percent), 3 rounds in turns, medians, mixed rig. Qt without a screen: the
timeline is painted, there is **no 3D view**. Times in ms, p95 / worst.

| Universes, cores | What runs | Rate before | after | Gap before | after | Hang before | after | Hang, output off |
|---|---|---|---|---|---|---|---|---|
| 20, 4 | song, timeline | 27.3 | **43.8** | 51 / 72 | 29 / 31 | 398 / 433 | 257 / 275 | 226 / 228 |
| 20, 4 | the same, moving blocks | 24.5 | **43.6** | 58 / 307 | 29 / 68 | 413 / 447 | 262 / 400 | |
| 20, 4 | song and look, Live tab | 40.3 | **43.6** | 29 / 359 | 26 / 33 | 28 / 342 | 11 / 217 | |
| 20, 4 | song, Setup tab | 43.5 | 43.4 | 27 / 88 | 26 / 85 | 26 / 57 | 11 / 19 | |
| 20, 2 | song, timeline | 26.3 | **41.5** | 59 / 82 | 34 / 41 | 398 / 425 | 371 / 377 | 233 / 247 |
| 20, 2 | the same, moving blocks | 24.1 | **39.9** | 65 / 261 | 34 / 97 | 421 / 446 | 386 / 988 | |
| 20, 2 | song and look, Live tab | 39.9 | **41.9** | 30 / 300 | 31 / 47 | 27 / 285 | 12 / 136 | |
| 10, 4 | song, timeline | 40.2 | **44.0** | 37 / 46 | 25 / 28 | 83 / 90 | 54 / 71 | 53 / 60 |
| 10, 2 | song, timeline | 39.4 | **44.0** | 37 / 49 | 26 / 29 | 81 / 94 | 68 / 75 | 54 / 62 |

**With the 3D view:** only on the local computer, which was never quiet (other
projects used 40 to 98 percent of it). Virtual screen, 20 universes, 6 rounds
in turns, medians:

| What runs | Rate before | after | Gap before | after | Hang before | after |
|---|---|---|---|---|---|---|
| song, timeline and 3D | 21.9 | 40.6 | 152 / 220 | 33 / 44 | 1937 / 1971 | 1068 / 1074 |
| song, timeline without 3D | 15.3 | 35.9 | 140 / 234 | 36 / 107 | 1923 / 1980 | 606 / 664 |

The rate was higher with the process in all 6 rounds. The hangs depend mostly
on the load. Pinned to 4 cores (`taskset -c 0-3`) there is only one pair per
size, disturbed unequally (load 8 before, 100 after). It shows nothing: 24.0
and 26.7 Hz at 20 universes, 38.0 and 35.3 Hz at 10. The table above with 4
and 2 cores answers that question.

**Beside a program that never pauses** (no window, cluster, 5 rounds, median):

| Universes, cores | Rate before | after | Gap before | after |
|---|---|---|---|---|
| 20, 4 | 4.4 | 43.4 | 239 / 352 | 24 / 86 |
| 20, 2 | 4.7 | 41.8 | 223 / 323 | 25 / 125 |
| 10, 4 | 10.2 | 43.8 | 122 / 179 | 24 / 61 |
| 10, 2 | 10.3 | 43.6 | 110 / 173 | 23 / 84 |

**A moved block, 20 universes,** from the change to the first frame with it:
33 ms median in the real window with 4 cores (21 edits, worst 46), 47 to 60 ms
with 2 cores (14 edits, worst 413). The window spends 10 to 14 ms on the first
change of a drag, because it looks through all lanes.

**Memory:** 46 MB more at 10 universes, 54 to 61 MB at 20 (shared pages in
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
| The window's remaining hang | painting the timeline, see below | M |

With `LM_OUTPUT_PROCESS=1` the unit and e2e tests pass except 7: those look
into the Live engine of the window, which has nothing to do then. (For these
tests the output runs as a thread with the same messages, so that they can see
the packets.) So a Live pattern that keeps its beat through a rig change is
**not** checked in the process.

## Noted for the plan

- **Finding 1 is only half right.** It says the window hangs because of the
  output and not because of its painting (16 ms with the output off). Here it
  still hangs for 230 ms at 20 universes with the output off. The samples of
  one run (on a loaded computer) are nearly all in Qt and in the painting of
  the timeline blocks. That needs a repair of its own.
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
