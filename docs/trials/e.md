# Trial E: a faster 3D view

Branch `trial/e-3d`, measured in the night of 2026-12-23. Finding 9 of
`docs/profiling-plan.md`.

**Result:** 509 lamps (20 universes) need **1.1 ms** of Python for a picture
instead of about 30 ms on the same busy computer (14.5 ms on a quiet one). The
goal was 3 ms. The picture is the same except for a few pixels at edges.

## What was built

- `visualizer/renderer/batched_fixtures.py`: lamps of the same model and mode
  are calculated together with NumPy and drawn together, one draw call for each
  part (body, head, lens, beam, floor spot, cells of a bar). 509 lamps are
  9 types and 32 draw calls.
- New DMX is only stored. It is calculated with the next picture, and only for
  types whose universe changed. Without new DMX a picture costs 0.02 ms, also
  when the camera turns.
- The meshes and the fragment shaders are the existing ones, taken from the
  classes in `chassis.py`, `beams.py` and `shaders.py`, not copied.
- Off by default. `LAMP_DRAWING=batched` switches it on, everywhere
  `FixtureManager` is used (window and separate viewer).

## How to run it

```sh
LAMP_DRAWING=batched python main.py
python scripts/compare_lamp_drawing.py pictures            # same picture?
python scripts/compare_lamp_drawing.py speed --waiting     # both, in turns
LAMP_DRAWING=batched python scripts/benchmark_universes.py 3d --universes 3 20
xvfb-run -a python -m pytest tests/visual/test_batched_fixtures.py
```

## Speed

Median ms for a picture, processor time of the drawing thread, 1280 x 720,
integrated graphics, 5 rounds in turns. **The computer was overloaded** (load
average 108 to 117 on 16 threads), so both columns are too high.

| Universes | Lamps | New DMX + drawing today | together | No new DMX, today | together |
|---|---|---|---|---|---|
| 3 | 80 | 4.2 | 0.72 | 3.8 | 0.01 |
| 20 | 509 | 32.5 | 1.13 | 29.8 | 0.02 |
| 32 | 829 | 53.5 | 1.25 | 48.8 | 0.02 |

`benchmark_universes.py 3d`, 20 universes, three runs each in turns, time on
the clock (it has no processor time), load 100 percent: drawing 43.6 / 42.3 /
40.5 ms today, 1.0 / 1.2 / 1.0 ms together. New DMX 2.7 to 2.8 ms against
0.04 ms. Building the lamps 0.4 to 0.6 s against 0.04 to 0.08 s.

Moving one lamp is a little slower: 4.0 instead of 3.0 ms at 20 universes,
because all lamps of its type are placed again.

## The picture

`compare_lamp_drawing.py pictures`: five demo rigs, one lamp of every bundled
model and mode in three mountings, large rigs with 3 and 20 universes; eight
DMX states (none yet, 0, 255, random, dim, a short universe), four cameras,
with floor and tone mapping.

- **Mean difference:** at most 0.009 of 255 for a rig and state.
- **Largest difference:** 238 of 255, in single pixels. At most 19 of 921,600
  pixels differ by more than 8, at most 46 by more than 1.
- **Why:** rounding. The matrices are multiplied on the card instead of in
  Python, so an edge can fall on the pixel next to it. As a control, today's
  drawing was compared with itself with the camera turned by a millionth of a
  degree. In most rigs that changes more pixels (up to 190 by more than 8)
  than the new drawing does; in `festival_mainstage` and `club_band` it
  changes fewer (1 against 5, 0 against 1). Differences of 1 also come from
  adding the beams in another order in 16 bit numbers.
- The same comparison with the software driver (llvmpipe), three rigs: at most
  22 pixels above 1.
- `tests/visual/test_batched_fixtures.py` does the same with made-up lamps for
  what the bundled ones lack: prism, CMY, HSL, several heads, GDTF bodies with
  texture and yoke, haze, laser.

One wanted difference: when a lamp is moved or patched, today it is dark until
the next DMX arrives. Drawn together it keeps its values.

The existing 3D tests (parity, occlusion, GDTF, conf_v8) pass with the default
and with `LAMP_DRAWING=batched`: 43 passed, 5 skipped (files that are not on
this computer, no Linux golden for the GDTF mesh). No golden was touched.

## Does the 3D view still block the output?

Hardly. moderngl never lets go of Python's lock (its library does not call the
function for it), so each picture blocks for as long as it is drawn: **about
1.1 ms with new DMX, 0.02 ms without**, against about 30 ms on the same busy
computer. Floor, tone mapping and axes add 0.03 ms.

A second Python thread that wakes up 44 times a second, 20 universes, 60
pictures a second wanted, ms too late (median / p95 / worst; busy computer):

| Nothing drawn | Today | Together |
|---|---|---|
| 0.09 / 3.1 / 16 | 3.2 / 30 / 62 | 0.50 / 12 / 36 |

**The real window** (`benchmark_window.py`, 20 universes, song, timeline and
3D, virtual screen where the processor draws), two runs each in turns, load
average between 100 and 180, so only the size of the difference counts:

| | Today, run 1 / 2 | Together, run 1 / 2 |
|---|---|---|
| One picture | 1057 / 1361 ms | 63 / 27 ms |
| Longest hang of the window | 4.0 / 4.6 s | 1.9 / 1.4 s |
| Output | 18.0 / 13.4 Hz | 17.0 / 25.4 Hz |

The picture is much cheaper and the window hangs less. **Whether the output
gets faster is not shown:** without any 3D it was between 8 and 28 Hz in the
same runs. The calculation of the light and the timeline are the limit there.

## What a NUC has to do

Measured here, same for every graphics chip, 20 universes, lamps only:
32 draw calls and 140,000 triangles a picture (today 5,600 draw
calls, counted). Pixels drawn, all lamps at full:

| View | 1280 x 720 | 1920 x 1080 |
|---|---|---|
| whole stage | 1.0 million (0.5 ms here) | 2.1 million (0.9 ms here) |
| camera close | 4.0 million (1.2 ms here) | 9.0 million (2.3 ms here) |

The graphics chip here is small too (2 compute units), and drawing together
saves it work as well: 0.5 instead of 1.7 ms, show scene, 1280 x 720.

**Estimate, not measured:** a NUC's Intel graphics should be between equally
fast and four times slower, so 1 to 4 ms for the whole stage in 720p and up to
about 10 ms close up in 1080p. That fits into 16.7 ms (60 pictures a second).
The Python part, on a processor two to three times slower: 2 to 4 ms with new
DMX.

## Missing

- No quiet run: the computer stayed busy until 01:33, then I stopped waiting.
- Not run on a NUC, on Windows or on an Intel or Nvidia driver.
- Not looked at in the real window on a real screen, only as pictures and on
  the virtual screen.
- No real GDTF file was available; only the synthetic one was compared.
- Lamps without a known definition keep their own renderer (none in the rigs
  tested).
- Gobos do not turn and iris, frost and the zoom of the beam do nothing, as
  today.
- `test_fixture_manager_updates.py` tests the inside of today's class and
  fails with the variable set (it passes a context of `None`).
- Turning it on for good means: make it the default, a Windows run on GitHub,
  a look by the user, later remove the old drawing (`FixtureRenderer.render*`
  and the legacy classes in `fixtures.py`).
