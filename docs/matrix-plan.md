# Matrix effects and pixel mapping (v1.6b)

Status: decided 2026-12-23 (see the end), all six stages built on branch
`v1.6b-matrix-effects` (from `v1.9-midi-control`). Background and console survey: ROADMAP v1.6b.

## What we want

Effects that run over a surface of light: a wave across three trusses, a
ripple from the centre, a roll by columns, rain down the pixel bars. On the
timeline, on the Live tab and on the MIDI board.

## What the code and the demo rigs say

- Every effect knows only "fixture 3 of 8". There is no second direction.
- Colour has no effects at all: a colour block is one colour for the whole
  group. The Live rainbow is a single function of its own.
- **All groups of the five demo rigs are one line** (one truss, one tower).
  A grid of one group would be 1 x N. The surface comes from
  - several trusses together: festival back 12, mid 8, front 8, or
  - cells inside a fixture: the 5x5 blinder, pixel bars, Sunstrips.
- Rows are uneven (12 over 8 over 8), so a strict table of cells would tear
  the picture. A look has to be computed from where a cell is.
- A fixture can be in several groups since v1.5.6. A group "All trusses" over
  the existing groups needs no new concept.
- The QLC+ export samples the same effect functions as the native output
  (`utils/to_xml/unified_sequence.py`). A dimmer effect that learns the grid
  is exported too. For colour the export needs new work.
- The contexts are built in five places, not three as the ROADMAP says: three
  in `utils/artnet/dmx_manager.py`, two in `unified_sequence.py`.
- Cells of a fixture are guessed from its type name (`PIXELBAR`, `BAR`,
  `SUNSTRIP`). A 5x5 blinder counts as a line of 25.

## Design

**The grid belongs to a group.** Each cell has a row, a column and a place
from 0 to 1 across and up. It is derived from the stage plan: columns from X,
rows from the height or the depth, whichever the fixtures spread over more
(the festival trusses hang at 7.0, 7.5 and 7.0 m: by height, back and front
would be one row). Rows can be corrected by hand; gaps are allowed. A group without a grid behaves as
today, byte for byte.

**Fixtures give their cells.** Bars, strips and panels count with every pixel,
with the layout from the definition (GDTF geometry, QXF heads, repeated colour
channels). The type name is not needed. `<Layout>` often counts LEDs that DMX
cannot reach (the flat PAR says 18x12 and is one cell), so it only counts when
it has as many places as there are cells.

**Existing effects get a direction.** Chase, wave, waterfall and the others
stay as they are; they get another "3 of 8": by column, by row, diagonal, from
the centre out. In addition MIRROR (both halves alike) and BLOCKS (so many
neighbours act as one). That turns the existing effects into matrix effects.
A direction works for every lane, whether its group is marked as a matrix or
not: the grid is worked out from the stage plan, and a matrix group only adds
the rows set by hand.

**Looks are pictures in motion.** A look is a function of place and time that
gives brightness and a mix between two colours. First set: roll, wave,
ripple, plasma, rain, sparkle, checker, gradient, rainbow. A look uses the
palette of the song, or the colours chosen on the Live tab.

## Stages

Each stage is usable alone and ships with its tests.

1. **Grid and cells.** Model, automatic layout, pixels from the definition,
   and a drawing of the grid at the group, to check and correct it.
   Done: `MatrixGrid` on `FixtureGroup.matrix`, `utils/matrix_grid.py`,
   `gui/dialogs/matrix_grid_dialog.py` (Fixtures tab, right-click on a group).
   No effect reads it yet. Tests: `tests/unit/test_matrix_grid.py`.
2. **Direction, mirror, blocks** for the dimmer effects: timeline, riffs,
   native output, export.
   Done: `spread`, `spread_mirror`, `spread_blocks` on the dimmer blocks,
   `effects/spread.py` (one `run_dimmer` for native output and export),
   `utils/matrix_grid.lane_grid`. Only the effects that travel have a
   direction. A moving head with several pixels counts as one place here;
   the looks drive its pixels one by one. Measured on the
   festival rig with all 60 fixtures: 1.3 ms a frame, sparkle 3.1 ms. Tests:
   `tests/unit/test_dimmer_spread.py`, and in the real QLC+ 4 and 5
   `tests/desk/test_qlcplus_playback.py`.
3. **Looks on the Live tab** and as MIDI functions, visible in the 3D view.
   Done: `effects/looks.py` (the nine looks as functions of place and beat,
   no state, so the export can sample them), `utils/artnet/look_writer.py`
   (one plan of channels for a group, every pixel on its own),
   `LiveState.looks`, the section MATRIX in the EFFECTS pool, the MIDI
   functions `look:<id>`. A look runs in the Live tempo and takes the colours
   of the group's swatch, with one colour it runs into dark, without a swatch
   it is white. The song palette is still a placeholder on the Live tab.
   Lamps without colour always show light and dark. An intensity FX on the
   group and its level go on top. Measured on the festival rig (60 fixtures,
   264 pixels): 0.3 ms a frame. Tests: `tests/unit/test_looks.py`,
   `test_live_tab.py`, `test_midi_controller.py`, and with the 3D view in
   `tests/desk/test_real_window.py`.
4. **Looks on the timeline**, with fades and crossfades (v1.7), and exported.
   Done: `look`, `effect_speed`, `second_color`, `second_role` on the colour
   blocks (also of riffs), saved only when set. The block's own colour is the
   first one; without a second one the look runs into dark. The grid is that of
   the lane, with the rows set by hand of the matrix group its fixtures share
   (`utils/matrix_grid.lane_surface`). `LookPlan` in
   `utils/artnet/look_writer.py` samples a look for the Live tab, the timeline
   and the export alike. The dimmer block of the same lane multiplies it, per
   segment on pixel bars; on lamps without a dimmer the level is in the colour.
   Beats count from the start of the block, in the tempo at each moment, as in
   the dimmer effects. Rain and sparkle repeat after 16 beats, so every look
   has a period and the export loops it when the block holds two of them and
   has no fade. Dialog with moving preview (`timeline_ui/look_preview.py`).
   Measured on the festival rig (60 fixtures, 264 pixels) with a dimmer effect
   on top: 0.7 to 1.1 ms a frame in one lane, 1.3 to 2.6 ms in ten; in a fade
   up to 3.4 ms, two looks in a crossfade up to 4.2 ms. Single frames reached
   12 ms on the busy computer. Export of the festival show (24 s): 3669 steps
   and 1.63 MB as it is, 3762 steps and 1.53 MB with a look in every colour
   block. Four minutes on the whole rig, all lanes in blocks of 16 bars: 0.09
   MB in plain colours, 0.2 (checker) to 4.4 MB (plasma) with one look, 11.7 MB
   with mixed looks when every block has a fade in, because a block with a fade
   is written out in full.
   After a review: a lane of lamps without colour (Matrix Panels, Blinders)
   has a colour row for looks when it has more than one lamp or pixel. No step
   of a slow look is longer than 100 ms, 200 ms for gradient and rainbow; 32 s
   on the whole rig at speed 1/8 are 0.21 MB (rainbow) to 0.52 MB (plasma),
   0.05 and 0.13 MB before. The grids of all lanes in use are kept: 80 lanes
   with a look each take 4.3 ms a frame, 23 ms before. A wheel slot without a
   colour is skipped. A morph drops a look that loses to another block whole,
   like other effects with a cycle, and reports a surface that falls apart
   into its groups. Limit: the patchbay offers no colour stream to a group
   without colour, so a look cannot be wired there; and a morph never keeps a
   lane over several groups together.
   Tests: `tests/unit/test_timeline_looks.py`, `test_morph_compile.py`, and in
   the real QLC+ 4 and 5 `tests/desk/test_qlcplus_playback.py`.
5. **Movement over the grid**: phase by column, row or from the centre.
   Done: `spread`, `spread_mirror`, `spread_blocks` on the movement blocks
   (also of riffs), saved only when set. `effects/spread.head_place` turns
   "head 3 of 8" into "column 2 of 4" before the shape, the solver and the pan
   track see it, for native output and the export alike; the shapes, the solver
   and the yoke did not change. `utils/matrix_grid.head_grid` is the grid: only
   heads that move, each one cell whatever pixels it has, and rows without such
   a head are left out, also when rows are set by hand.
   The phase offset keeps its meaning: degrees from one place to the next, a
   place being a fixture, column, row, diagonal or ring. 360 divided by their
   number is one full turn over all. Without a phase offset only the fan has a
   direction, as it spreads the heads by itself. Where a direction leaves only
   one place (one truss by row, two columns mirrored, blocks as wide as the
   rig), all heads of a fan swing out together like its first head; before a
   review they stood still. The Live shapes are untouched.
   A morph reports a movement over several groups that falls apart, as for the
   dimmer effects.
   Measured on the festival rig (28 heads on three trusses): 0.26 ms a frame
   with a direction, 0.24 ms without; 0.41 and 0.37 ms in a crossfade.
   Open: the mirrored half runs in step but does not mirror its pan. That needs
   a decision of its own: pan mirrors about the aim, so it looks right only
   when both halves hang alike and aim at one point, and the pan track of the
   export has to know it. A fan from the centre leans the middle to one side
   and the outside to the other for the same reason.
   Tests: `tests/unit/test_movement_spread.py`, `test_morph_compile.py`, and in
   the real QLC+ 4 and 5 `tests/desk/test_qlcplus_playback.py`.
6. **Text and pictures** as content. Video becomes a milestone of its own.
   Done: the looks `text` and `picture` of a colour block, on the timeline.
   `look_text`, `look_picture`, `look_fit`, `look_drift` on the colour blocks
   (also of riffs), saved only when set. `effects/content.py` works out the
   letters or the picture in the size of the grid once (`look_content`) and
   keeps it; a frame reads one array. `LookPlan.sample_block` hands it to the
   same `look_picture` as the other looks, for native output and export alike.
   - *Text* in a font of its own (`effects/pixel_font.py`): 7 pixels high, 5 on
     grids of 5 or 6 rows, twice as large from 14 rows on. It moves one pixel of
     its letters six times a beat, one letter in a beat at speed 1, and comes
     round from dark to dark in whole beats. It stands still, centred, when it
     fits. Small letters show as capitals, a sign the font lacks as a question
     mark; joiners, variation selectors and loose accents are left out.
   - *A picture* is stored in the block itself, as a PNG in base64 with at most
     128 pixels a side (66 kB at most), so copies, riffs, morphs and undo need
     nothing new; the same block twice is in the file once. Files up to 30 MB and
     64 megapixels, checked before decoding, with Pillow. It fills the grid
     (edges cut off) or fits into it. Drifting it goes round without an end in
     16 beats. Lamps without colour show it in grey. The export takes 5 steps a
     beat and more for a wide one, one for each column (128 columns: 8 a beat).
     No step is shorter than 40 ms, so above 25 columns a second (more than 200
     columns at 120 BPM and speed 1) it cannot stop on each: with 256 the
     dimmest pixel peaks at 224 of 255.
   - Pillow and its formats load with the program (about 50 ms on a busy
     computer), so the first picture reads no file on the output thread. Only
     the part that is seen is enlarged: a picture of 1x128 pixels filling 1x264
     takes 0.1 ms, before 302 ms.
   - Both lie on the rows and columns of the grid, not on metres: a gap between
     two panels does not cut a letter, and a cell counts as square.
   Measured on the festival rig (60 fixtures, 264 pixels) with a dimmer effect
   on top: 0.8 ms a frame for a text or a drifting picture, as for a wave, up to
   2.4 ms in a fade or crossfade; the first frame, which builds the content,
   took 1.5 ms. Export of 32 s on the whole rig: 3 kB for a plain colour or a
   picture that stands still (one step), 0.27 MB for a drifting one (80 steps),
   0.35 MB for a text of 17 letters (173 steps), all in loops.
   Seen from the audience it reads from left to right: proven on the real grid
   for hanging, standing and wall-mounted strips, and in a picture of the 3D
   view.
   Done after the stage: the pool (the user, 2026-12-24).
   `Configuration.look_pool` keeps texts and pictures by name (`SavedLook`,
   without colours, with speed). They are saved, taken and deleted in the
   colour block dialog, because the EFFECTS pool is grey without a selection.
   On the Live tab and for MIDI boards the look id is `pool:<name>`, its beat
   starts at the touch. A deleted one ends where it runs; blocks on the timeline
   have their own copy. In the default layout of a board they come last, so no
   pad changes its place.

   Done after the stage: the own LED BAR stands (the user, 2026-12-24). One
   line of pixels lies along the longer side of its body
   (`utils/fixture_library.pixel_layout`), for the grid and the 3D view alike,
   first pixel at the bottom (`stands`; the user, from memory: to be checked on
   the real bars, a roll of 180 degrees turns them round). The 3D view draws all lamps of a 5x5 panel.
   Tests: `tests/unit/test_content_looks.py`, `tests/visual/test_text_in_3d.py`,
   and in the real QLC+ 4 and 5 `tests/desk/test_qlcplus_playback.py`.

## Checks

- A project without grids: same output and same export as before (hashes).
- Native output and the QLC+ export agree on each effect (`tests/desk`).
- Speed: a frame has 23 ms at 44 Hz. Measured with the festival rig and all
  pixels, target below 5 ms for the looks.
- Export size: steps and file size of the festival show before and after.

## Decided (2026-12-23)

1. **The grid comes from a saved group** across trusses, not from the
   selection on the Live tab.
2. **Live tab:** a section MATRIX in the EFFECTS pool.
3. **Timeline:** looks are blocks in the colour sublane.
4. **QLC+ export:** looks are baked into the steps, like all other effects.
5. **First set:** roll, wave, ripple, plasma, rain, sparkle, checker,
   gradient, rainbow.
