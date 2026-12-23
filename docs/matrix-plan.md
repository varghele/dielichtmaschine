# Matrix effects and pixel mapping (v1.6b)

Status: draft 2026-12-23, nothing built. The open decisions at the end are
the user's. Background and console survey: ROADMAP v1.6b.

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
rows from the height, or from the depth where all hang at one height. Rows can
be corrected by hand; gaps are allowed. A group without a grid behaves as
today, byte for byte.

**Fixtures give their cells.** Bars, strips and panels count with every pixel,
with the layout from the definition (GDTF geometry, QXF heads), and the type
name only where the definition says nothing.

**Existing effects get a direction.** Chase, wave, waterfall and the others
stay as they are; they get another "3 of 8": by column, by row, diagonal, from
the centre out. In addition MIRROR (both halves alike) and BLOCKS (2, 3 or 4
fixtures act as one). That turns the existing effects into matrix effects.

**Looks are pictures in motion.** A look is a function of place and time that
gives brightness and a mix between two colours. First set: roll, wave,
ripple, plasma, rain, sparkle, checker, gradient, rainbow. A look uses the
palette of the song, or the colours chosen on the Live tab.

## Stages

Each stage is usable alone and ships with its tests.

1. **Grid and cells.** Model, automatic layout, pixels from the definition,
   and a drawing of the grid at the group, to check and correct it.
2. **Direction, mirror, blocks** for the dimmer effects: timeline, riffs,
   native output, export.
3. **Looks on the Live tab** and as MIDI functions, visible in the 3D view.
4. **Looks on the timeline**, with fades and crossfades (v1.7), and exported.
5. **Movement over the grid**: phase by column, row or from the centre.
6. **Text and pictures** as content. Video becomes a milestone of its own.

## Checks

- A project without grids: same output and same export as before (hashes).
- Native output and the QLC+ export agree on each effect (`tests/desk`).
- Speed: a frame has 23 ms at 44 Hz. Measured with the festival rig and all
  pixels, target below 5 ms for the looks.
- Export size: steps and file size of the festival show before and after.

## To decide

1. **Where the grid comes from.** Proposal: groups across trusses, as above.
   Alternative: the groups selected on the Live tab form a surface on the
   spot. Quicker while busking, but nothing can be corrected or saved.
2. **Place on the Live tab.** Proposal: a section MATRIX in the EFFECTS
   pool. A sixth column does not fit at 1280x720.
3. **Place on the timeline.** Proposal: looks are blocks in the colour
   sublane. Alternative: a sublane of their own, clearer but one more row in
   each lane.
4. **QLC+ export.** Proposal: bake the looks into the steps, as for all other
   effects. Alternative: looks only from the app, export stays small.
5. **First set of looks**: is one missing, is one not needed?
