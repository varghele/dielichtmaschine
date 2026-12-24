# Trial F: the QLC+ export

Branch `trial/f-export`, night of 2026-12-23. Finding 8 of
`docs/profiling-plan.md`. Rigs from `demos/generate_large_rig.py`, one song of
192 s, with the Virtual Console (the plan's 134 MB is without it).

## Result

- **The export is three to four times faster, and the file is the same byte
  for byte.** 20 universes: 210 s before, 54 s now. Memory 3.8 GB before,
  0.9 GB now.
- **Size is not the limit.** QLC+ 4.14.3 and 5.3.1 open the 20 universe file
  (202 MB) in about 10 s.
- **Found: with ten or more universes QLC+ 5 showed no show at all.** Our
  export wrote them in the order 1, 10, 2. QLC+ 5 then opened the file without
  the show, QLC+ 4 without the outputs of 2 to 9. Fixed. It may not be
  what the user saw: there the effects were still in the file, here they are
  missing too.
- **QLC+ 4 crashes while playing these rigs, at any file size.** A fault in
  QLC+, see below. QLC+ 5 never did.
- **A smaller file** is possible (`--compact`, off by default) and plays the
  same light. It halves the demo shows and what QLC+ needs in memory for a
  large one.
- **Only effects, no show:** works as a prototype, but saves little more
  than `--compact`.

## Speed

Cluster, load 2 to 10, processor time of the whole command. Before / now ran
in the same job; 3 and 10 universes twice, "now" always twice, within 1 %.

| Universes | Before | Now | Memory before | now |
|---|---|---|---|---|
| 3 | 25 s | 7.4 s | 0.4 GB | 0.1 GB |
| 10 | 97 s | 26 s | 1.5 GB | 0.4 GB |
| 20 | 210 s | 54 s | 3.8 GB | 0.9 GB |

What was calculated again and again:

1. The channels of a lamp, its shutter, its dimmers, for every lamp in every
   step. Now kept for the length of one export (`utils/export_memo.py`).
2. Every dimmer effect twice for bars and lamps with several dimmers.
3. Colours and gobos in every step, though a block has one value. The aim at a
   fixed point, and the key of the pan path, too.
4. Each step was written as text, read again to drop zeros, and read again to
   look for fades.
5. The file was built as text, read into a second tree and written as text
   again. Now written directly (`utils/to_xml/pretty_xml.py`).

The rest is the effects themselves, spread evenly. More would need the table
from trials A to C, or two processes (not tried).

**Same file:** SHA-256 before and after for the 5 demo rigs, the 5 demo shows
and 3 universes; 10 and 20 universes compared byte for byte before the order
of the universes was fixed. That fix changes files from 10 universes on.

## Size

What is in the 202 MB: 134 MB steps, **65 MB chasers of the Virtual Console**.
Those grow with the square of the number of lamps.

| | Today | `--compact` | Effects only, compact |
|---|---|---|---|
| band_midsize | 0.8 MB | 0.5 | 0.4 |
| club_band | 0.3 MB | 0.2 | 0.2 |
| dj_edm | 1.1 MB | 0.5 | 0.4 |
| festival_mainstage | 3.3 MB | 1.6 | 1.5 |
| theatre_static | 0.4 MB | 0.3 | 0.2 |
| 3 universes | 21.8 MB | 19.2 | 18.0 |
| 10 universes | 88 MB | 73 | 68 |
| 20 universes | 202 MB | 155 | 147 |
| 20 universes, a passage played four times | 206 MB | **72** | 61 |

The large rigs hardly repeat a block, on purpose: the worst case. The last row
is closer to a song with a chorus.

Each idea alone, measured on today's files:

| | Demo shows | 20 universes |
|---|---|---|
| Equal sequences once | 21 to 36 % of the file | 0 % |
| Equal steps once | 14 to 32 % | 8 %, QLC+ has no way to say it |
| Values that did not change since the last step | 34 to 77 % of the values | 53 %, QLC+ has no way to say it |

What `--compact` does (`utils/to_xml/compact.py`):

- A step starts from the values of its Scene, so what never changes in a track
  is written there once.
- Equal blocks of a track share one sequence, with 200 ms pause between uses.
  Without a pause QLC+ would ignore the new start.
- Values in ascending order. In our order today QLC+ stores them **twice**.
  This is where the memory goes.
- Channels that no block uses are left out. Today they are sent as 0. This can
  differ from today when two lanes use the same lamps: the lane that does not
  use a channel no longer sets it to 0. The app itself behaves like that too.
- Dark lamps are left out of the chasers of the Virtual Console.

A Scene for every sequence instead of every track would save another 20 % of
the step values (estimated from the 10 universe file), but QLC+ 4 then needs a
track for each.

**Same light:** all 5 demo shows with `--compact` in the real QLC+ 4 and 5,
frame by frame against the app (`tests/desk`). These tests
play in real time and are sensitive to other work: in one run at load 85 five of 24
failed, today's unchanged export among them; the five and their neighbours passed
again when the computer was quieter. The large rigs were not compared frame by
frame. A unit test compares the values of every step.

## What QLC+ can open

This computer, shared with other work (load 16 to 126), one run each. Time
until QLC+ answers, memory after that.

| File | QLC+ 4.14.3 | QLC+ 5.3.1 |
|---|---|---|
| 3 universes, 22 MB | 1.7 s, 0.4 GB | 2.7 s, 0.5 GB |
| compact, 19 MB | 1.4 s, 0.2 GB | 2.1 s, 0.4 GB |
| 10 universes, 88 MB | 4 s, 1.3 GB | 11 s, 0.9 GB |
| compact, 73 MB | 7 s, 0.7 GB | 7 s, 0.7 GB |
| 20 universes, 202 MB | 10 s, 2.5 GB | 10 s, 1.6 GB |
| compact, 155 MB | 5 s, 1.4 GB | 6 s, 1.1 GB |
| four songs, 10 universes, 296 MB | 19 s, 4.6 GB | 20 s, 2.1 GB |
| compact, 263 MB | 15 s, 2.6 GB | 16 s, 1.3 GB |

No upper limit was found. Memory grows with the file, so an evening of 20 songs
at 20 universes (about 3 GB of steps, estimated) will not open in either one.
One file per song would.

**The crash of QLC+ 4:** 36 of 53 runs with the generated rigs ended within 15 s
with a memory error, from 2 universes on and also with a 2 MB file, with and
without `--compact`. The cause is in QLC+ (`GenericFader`): one thread
changes the list of channels while another reads it, seen in the debugger. The
source of 4.14.4 and 5.3.1 has no lock there either, but QLC+ 5 survived all 25
runs. The computer was very busy (load 16 to 213), which makes this more likely.
The demo shows never crashed in QLC+ 4.

## Only the effects, no show

`--effects-only` (`utils/to_xml/effects_only.py`), prototype:

- every different block becomes one sequence that repeats until stopped, one
  round of the effect where it has one,
- every song part becomes a Collection that starts what plays at its beginning.

**Lost:** start times, everything that starts later within a part, fades
between blocks, tempo changes, the show buttons. The Virtual Console has no
buttons for the parts yet.

It is only much smaller than the show if a show repeats itself, and then
`--compact` finds the same repeats and keeps the show. It was opened in both
programs and one effect was started. Its light was not compared.

## Recommendation

1. **Merge the faster export and the order of the universes.** No risk seen.
2. **Offer `--compact` in the export dialog,** first off. On by default after a
   check on a real rig.
3. **No automatic change to effects only.** The show opens at 20 universes, so
   there is nothing to escape from. Keep it as a choice, if the user wants
   effects to busk with in QLC+.
4. **Recommend QLC+ 5 for large rigs** and report the crash to QLC+.
5. Later: fewer steps in the master chasers (65 of 202 MB), one file per song.

## How to run it

```sh
P=~/miniforge3/envs/lichtmaschine/bin/python
$P -m demos.generate_large_rig 20 --out /some/folder/big.lms
$P main.py export big.lms --out big.qxw [--compact] [--effects-only]
$P scripts/export_stats.py big.qxw                    # what is in it
$P scripts/measure_qlcplus.py big.qxw --play 15       # QLC+ 4 and 5
$P -m pytest tests/unit/test_export_memo.py tests/unit/test_export_compact.py \
    tests/unit/test_export_effects_only.py
$P -m pytest tests/desk/test_qlcplus_playback.py -n 2
```

## Missing

- No NUC, no Windows, no real nodes.
- QLC+ was only watched for 5 to 15 s per large file.
- Saving a compact file in QLC+ and opening it again was not tried. By the
  source it stays correct, but grows again.
- The options are only on the command line, not in the dialog.
