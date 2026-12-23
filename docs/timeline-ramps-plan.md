# Timeline ramps and crossfades: milestone plan (v1.7)

ROADMAP v1.7 "Timeline ergonomics": per-block edge ramps, implicit
crossfade on overlap, Shows-tab visualisation, export path, migration.
Branch `v1.7-timeline-ergonomics`, cut from `v1.5.6-housekeeping` at
`60cab6f` on 2026-11-22. This document is the design and the build
plan; the status log at the end records what landed in which commit.

Written 2026-11-22 from a trace of the code at `60cab6f`. The user
confirmed D4, D5, the movement rule (crossfade, no edge ramps, D3) and
the colour fade to black on dimmerless fixtures (D3) on 2026-11-22;
the rest follow from the trace.

## Goals

1. A dimmer or colour block can fade in and fade out at its edges
   (Reaper-style triangles), independent of its neighbours: a block
   faded in with nothing under it fades cleanly from 0.
2. Two blocks in the same lane sublane that overlap crossfade over the
   overlap, without a parameter to set: drag them until they overlap.
3. Native playback and the `.qxw` export produce the same values for
   ramped and crossfaded blocks (the parity harness proves it).
4. Nothing changes for existing shows: no ramps on load, files re-save
   byte-identical, export hashes of the demo rigs and shows identical,
   timeline pixels identical (the win32 goldens do not move).

Non-goals for v1.7: non-linear fade curves, ramps on movement edges and
on special blocks, a per-lane automation curve, MIDI/beat-locked ramp
lengths that follow later tempo edits.

## What the code does today (trace, `60cab6f`)

### Block models

- `config/models.py:316` `DimmerBlock`, `:372` `ColourBlock`, `:458`
  `MovementBlock`, `:570` `SpecialBlock`. Every sublane block carries
  absolute `start_time` / `end_time` in SECONDS (float). No ramp or
  fade field exists. `DimmerBlock.to_dict` already writes optional keys
  only when non-default (`direction`, `chase_scope`, ...,
  `config/models.py:343-351`), `ColourBlock` does the same for
  `palette_role`.
- `MovementBlock.interpolate_from_previous` (`config/models.py:473`,
  default True) is stored, round-tripped, edited in
  `timeline_ui/movement_block_dialog.py:945/998` and copied into riffs,
  but NO playback or export code reads it. It is dead metadata today.
- The dimmer effect `fade` (with `direction` "in"/"out") already exists
  as a whole-block effect; it is not an edge ramp and is not composable
  with other effects.
- `LightBlock` (`config/models.py:1176`) is the envelope. Its
  `start_time` / `end_time` are DERIVED from its sublane blocks
  (`update_envelope_bounds`, `:1210`); playback and export read only
  sublane times. A lane (`LightLane`, `:1294`) holds a list of
  envelopes; a "lane sublane" is one sublane type across ALL envelopes
  of a lane.
- Riffs are beat-native: `RiffDimmerBlock` etc. (`:615`, `:652`,
  `:719`, `:792`) carry `start_beat` / `end_beat`, converted to seconds
  at insertion by `Riff.to_light_block` (`:1008`, field by field,
  through the song's tempo map). `timeline_ui/save_riff_dialog.py`
  converts back field by field.
- Compact serializer (`config/compact_serializer.py`): sublane
  templates are deduplicated on every field except `start_time`,
  `end_time`, `modified` (`SUBLANE_EXCLUDE_FIELDS`, `:18`), and sublane
  timing inside a LightBlock template is stored as FRACTIONAL offsets
  of the envelope (`_normalize_sublane_timing`, `:58`). Any new field in
  `to_dict` becomes part of the template content key.

### Native playback

- The Shows tab drives the clock: `gui/tabs/shows_tab.py:193`
  `playback_timer` advances the playhead and calls
  `artnet_controller.update_position` (`:2194`); the controller also
  gets a position callback (`:2293`) so each arbiter frame pulls a fresh
  audio position.
- The ONE `OutputArbiter` (`utils/artnet/arbiter.py`) pulls the
  exclusive playback slot (`set_playback_layer` `:402`,
  `acquire_playback_slot` `:411`) at 44 Hz in `_tick` (`:517`), bottom
  up: pause look, playback, live busk.
- `ShowsArtNetController.render` (`utils/artnet/shows_artnet_controller.py:290`)
  takes `_render_lock`, then `TIMELINE_EDIT_LOCK` (`:321`) around
  `_process_lane_blocks` + `DMXManager.update_dmx`.
- `_process_lane_blocks` (`:356`) is STATEFUL: per lane and sublane
  type it keeps the set of active block ids; a block whose
  `start_time <= t < end_time` (`:398`) and is not yet in the set gets
  `DMXManager.block_started` (`:403`). `block_ended` is only called when
  NO block of that type is active any more (`:409-415`).
- `DMXManager.active_blocks` (`utils/artnet/dmx_manager.py:273`) holds
  exactly ONE `(fixtures, block, start)` per lane and sublane type;
  `block_started` (`:508`) overwrites it (LTP by start event).
  `update_dmx` (`:538`) clears the buffers, writes the safe idle state,
  and applies each lane's one block per type through
  `_apply_dimmer_block` (`:673`) / `_apply_dimmer_result` (`:750`),
  `_apply_colour_block` (`:803`), `_apply_movement_block` (`:888`),
  `_apply_special_block` (`:1081`). These write straight into the DMX
  buffer through `set_dmx_value` (which also sets the claim mask). On
  colour-segmented pixel bars the dimmer pass leaves
  `fixture_map._segment_intensities` for the colour pass to consume
  (`:764`, `:795`, `:806`), so the two sublanes are coupled.
- A dimmer block on a fixture WITHOUT a dimmer channel writes nothing
  (the regular path only writes `dimmer_channels`, `:798-801`); a
  dimmerless RGB par is dimmed only by its colour values.
- The Live engine (`utils/artnet/live_engine.py:234` `_render_lanes`) is
  a third, STATELESS scheduler over private DMXManagers: per frame it
  picks `max(active, key=start_time)` per envelope and sublane
  (`:246`), documented as "latest start wins, the playback LTP call".

### Export

- `utils/to_xml/shows_to_xml.py:208` loops a lane's envelopes; every
  envelope with sublane content becomes ONE QLC+ Sequence
  (`create_sequence`, `:14`, `SpeedModes` FadeIn/FadeOut/Duration all
  `PerStep`, `:46-49`) placed on the lane-group Track as a ShowFunction
  at the envelope start (`:288`).
- `utils/to_xml/unified_sequence.py:962` `generate_unified_sequence_steps`
  builds a UNIFORM grid (`calculate_unified_step_grid`, `:62`): step
  length from the fastest effect (24 steps/s for moving shapes, per-beat
  divisions for dimmer effects, `MIN_STEP_DURATION_MS = 40`, hard cap
  512 steps, `:192`) and a single BPM (the part at the envelope start).
  A STATIC-only envelope gets ONE step for its whole length (measured:
  two static dimmer blocks [0,4) and [4,8) give `([0], 8000)`), so a
  second static block inside the same envelope is never exported. This
  is a pre-existing export defect; it does not occur in any demo or
  fixture file (measured, 0 envelopes). Fixed 2026-11-22 (status log:
  the one-step grid steps at every inner block edge).
- `build_unified_step` (`:642`) samples each sublane at the step time
  with `sample_dimmer_at_time` (`:309`), `sample_movement_at_time`
  (`:420`), `sample_colour_at_time` (`:569`), `sample_special_at_time`
  (`:608`). Each picks the FIRST block in list order whose interval
  contains the time (`:347`, `:454`, `:587`, `:626`). Every step is
  written `FadeIn=0 Hold=<step ms> FadeOut=0` (`:694`); zero-valued
  channels are dropped (`step_compaction.compact_step_values`, `:952`,
  matching QLC+'s saver) and consecutive identical steps merge
  (`merge_identical_steps`, `:1048`, which keeps the first step's
  FadeIn).

### Parity harness

`tests/unit/test_export_live_parity.py` compares the exporter against
`DMXManager._apply_*` for ONE block at a time, at off-grid instants. It
does not cover scheduling (which block is active), so overlap handling
is unpinned on both sides.

### Timeline widgets

- `timeline_ui/light_block_widget.py`. Header strip
  `HEADER_HEIGHT = STRIP_ZONE_HEIGHT = 16` px
  (`timeline_ui/timeline_widget.py:30`); `RESIZE_HANDLE_WIDTH = 8`
  (`:344`).
- v1.5.5 envelope trim/stretch: the 8 px ends of the HEADER STRIP only
  (`_envelope_edge_at`, `:2006`; none on blocks narrower than 24 px),
  plain drag trims, Alt-drag stretches, through the Qt-free
  `utils/envelope_edit.py` (`EnvelopeState` `:38`, `clamp_edge` `:72`,
  `apply` `:87`); one already-applied `EnvelopeEditCommand`
  (`timeline_ui/undo_commands.py:201`) per drag
  (`_push_envelope_edge_undo`, `:2021`). Stretch scales every sublane
  time around the opposite edge; trim cuts and drops sublane blocks.
- Below the header, sublane blocks: an 8 px full-height resize zone at
  each edge (`_is_on_sublane_block_edge`, `:1410`) and, for dimmer
  blocks, the intensity line with an 8 px vertical tolerance
  (`_is_on_intensity_handle`, `:1365`, `:1392`), which takes priority in
  `mousePressEvent` (`:1474`). At full intensity the line sits on the
  TOP edge of the dimmer band.
- Painting: `_draw_sublane_block` (`:848`), envelope edge marks
  `_draw_resize_handles` (`:1201`).
- Locked songs: `mousePressEvent` returns after selection when
  `_locked()` (`:1463`), so no drag starts.
- Undo today exists for envelope move/resize/trim/stretch only. Sublane
  block drag, sublane edge resize and the intensity drag mutate live
  under `TIMELINE_EDIT_LOCK` and push NO undo command.

### What happens on a same-sublane overlap today

The UI allows them: dimmer and colour blocks can be created over each
other (`_check_overlap` guards only movement and special creation,
`:1744-1752`, `:1844-1848`), sublane drags and resizes never check
(`:1709-1732`), and envelopes move freely over each other
(`timeline_ui/light_lane_widget.py:586` is a no-op). Only riff insertion
removes overlapped envelopes (`light_lane_widget.py:930-1010`) and the
morph compile resolves overlaps per target stream
(`utils/morph/compile.py:301-340`).

Measured with a probe (`A` dimmer 100, `B` dimmer 200, one fixture):

| Case | Native | Export |
|---|---|---|
| Same envelope, A [0,10) contains B [4,8) | A until 4, B from 4, and B KEEPS playing after its end until A ends at 10 (stale holdover: `block_ended` is skipped while A is still active and A is never re-started) | first block in list order: A for the whole span (100 throughout) |
| Two envelopes, A [0,6), B [4,10) | B from 4 (later start event wins) | two Sequences overlap on one Track; QLC+ merges them (HTP on intensity, LTP on the rest) |
| Seek into an overlap | whichever block is last in iteration order wins | first in list order |

So the current behaviour on overlap is ILL-DEFINED: native and export
disagree, native depends on event history (seek vs play-through) and
holds a block past its own end.

### Overlap census

Counted with a scratch script over every project file in the repo
(`demos/shows/*.lms`, `demos/reference/SBD_touring.yaml`,
`tests/fixtures/legacy_band_midsize.yaml`; 1772 sublane blocks):

- same-sublane overlaps inside one envelope: **0**
- same-sublane overlaps across envelopes of one lane: **0**
- overlapping envelopes in one lane: **0**
- touching pairs (one ends exactly where the next starts): **1355**

The user's real project (`shoo_bee_doom/`, desk PC only) was not
available to the census. It was built by autogen plus morph (morph
resolves overlaps) and hand edits (which can create them), so it may
contain a few.

## Decisions

### D1. Units: seconds, stored like `start_time` (riffs: beats)

Ramp lengths are float SECONDS on the sublane block, the same unit as
`start_time` / `end_time`.

- Sublane blocks are already absolute seconds; beats exist only in
  riffs and in the UI grid. A beat-denominated ramp on a block that
  crosses a tempo change needs a tempo-map integral every frame and
  every export step, for no visible gain.
- The v1.5.5 stretch scales sublane times around an anchor; with ramps
  in the same unit the stretch scales them with the same factor and
  stays one multiply. Move keeps them unchanged.
- The export grid is milliseconds; seconds convert exactly like the
  block times already do.
- Milliseconds as integers (the roadmap's `fade_in_ms`) would mix two
  units on one dataclass; the compact serializer rounds floats to 6
  decimals anyway.
- Beat feel in the editor comes from snapping: with SNAP on, a ramp
  drag snaps the ramp END to the beat grid (`find_nearest_beat_time`),
  so a ramp is "2 beats" at the tempo where it was drawn. A later tempo
  edit does not rescale it (same as block edges today).
- Riffs stay beat-native: riff sublane blocks gain `ramp_in_beats` /
  `ramp_out_beats`, converted through the same tempo map as the block
  edges at insertion (ramp-end beat to time, minus the edge time) and
  back in save-as-riff.

Field names: `ramp_in`, `ramp_out` (not `fade_in`): `fade` is already a
dimmer effect type with `direction: in/out`, and `effect_type: fade,
direction: in, fade_in: 0.5` in one dict is a trap. The UI calls them
"Fade in" / "Fade out" (DAW language).

### D2. One unified model: blocks fold over what is underneath

At time `t`, take the blocks of one lane sublane that are active
(`start <= t < end`), ordered by `start_time`, ties broken by lane
iteration order (envelope index, then sublane list index; later wins,
which is what native does for simultaneous starts). Fold them bottom
up: the running result starts EMPTY; each block replaces it with
`blend(under, own_value(t), w(t))`, where `w` is the block's weight:

- `w = 1` inside the block's flat part;
- inside its ramp in: `(t - start) / ramp_in_eff`, inside its ramp
  out: `(end - t) / ramp_out_eff`, the smaller of the two if both apply;
- `ramp_in_eff` is `ramp_in`, except for a CROSSFADE block (D4), where
  it is the overlap length with the block it fades over.

With no ramps and no flags, every `w` is 1, so the topmost
(latest-starting) active block wins outright and the block below
resumes when it ends. That is "latest start wins while active", the rule
the Live engine already documents, the native result for play-through
without the holdover bug, and what QLC+ LTP does for the second of two
overlapping sequences. It becomes the defined legacy overlap rule
(D5, confirmed 2026-11-22).

`blend` is per channel class, the same table on both sides
(`utils/timeline_sampling.py`, stage 1):

| Class | Channels | Blend |
|---|---|---|
| SCALE | dimmer and segment dimmers, the master on colour-segmented bars, R G B W A UV Lime, pixel-bar segment factors | `under * (1 - w) + own * w`, an empty `under` counts as 0 |
| LERP | pan, tilt (coarse+fine as 16 bit), focus, zoom, C M Y | `under * (1 - w) + own * w`; an empty `under` means `own` (a position does not fade from nothing) |
| SNAP | colour wheel, gobo, prism, shutter/strobe, pan/tilt speed | `own` if `w >= 0.5` else `under`; empty `under` means `own` |

Rounding: each block's channel values are computed as today (ints);
the fold blends them as floats and rounds ONCE, half up, at the end. A
single block at `w = 1` returns its int unchanged, which is the
byte-identity argument for existing shows.

### D3. Ramp semantics per block type

- **Dimmer**: SCALE channels the block writes (dimmer channels,
  segment dimmers, the master on colour-segmented bars and, on bars
  with no dimmer channel, the segment factors) fade with `w`. The
  shutter-open write stays SNAP, so a fade does not close the shutter.
  Effects run unchanged underneath: a pulse with a 2 s fade in pulses
  while it fades. Linear only in v1.7 (one more optional key later if
  curves are wanted; QLC+ step fades are linear, see D6). A dimmer ramp
  on a fixture without a dimmer channel does nothing, as a dimmer block
  does today.
- **Colour**: fades from "under", and with nothing under from black:
  the additive emitter channels (R G B W A UV Lime) are SCALE, so a
  lone colour block with a ramp fades its colour in from 0. CMY is LERP
  (scaling CMY to 0 would fade to WHITE), the wheel is SNAP. Alternatives
  rejected: "from the previous colour" only makes sense with an overlap
  and is exactly what the crossfade gives; "own colour at 0 intensity"
  is a dimmer ramp. The colour ramp is what fades dimmerless RGB pars,
  which a dimmer ramp cannot. Authoring note for the UI: on fixtures
  with a dimmer, ramp the dimmer; ramping both multiplies.
- **Movement**: NO edge ramps in v1.7. A position has nothing to fade
  to: "home" differs between native (the safe idle centre) and the
  export (QLC+ keeps the last LTP value once a sequence stops), so an
  edge ramp could not be made to agree. Movement DOES crossfade on
  overlap (D4): pan/tilt are LERP between the two blocks' sampled
  positions in solver space, before the arbiter's GDTF axis
  conversion and before the optional native speed limiter.
  `interpolate_from_previous` was not repurposed (it defaulted True on
  every existing block, so honouring it would have changed every show);
  it is removed (2026-11-22, schema step 2 -> 3, see the status log).
- **Special**: no ramps and no crossfade in v1.7 (gobo and prism are
  discrete; focus/zoom fades are rare). Overlaps follow the legacy rule;
  creation keeps refusing special overlaps.

Clamping: ramps are non-negative; when `ramp_in + ramp_out` exceeds the
duration, the evaluator scales both down proportionally (the file keeps
what was written, so it round-trips); the editor clamps on edit.
Trim (envelope or sublane edge) keeps ramp lengths, clamped to the new
duration (Reaper keeps fade lengths on trim); stretch scales them with
the block; move keeps them.

### D4. Crossfade on overlap: flagged on the later block (confirmed 2026-11-22)

An always-on crossfade (any overlap crossfades) would change the output
of every existing overlap the moment v1.7 loads it. No repo file has
one, but the real project might, and the UI has always allowed them.
So:

- `crossfade: bool = False` on Dimmer/Colour/Movement blocks, written
  only when True. A crossfade block fades OVER the block it overlaps at
  its head: `ramp_in_eff` = overlap length with its predecessor (the
  next block down the fold whose end is after this start). Its own
  `ramp_in` is ignored while it crossfades, and the predecessor's
  `ramp_out` inside the overlap is ignored too (no double dip). The
  predecessor is hidden under the crossfade block from then on, so a
  segue A [0,6), B [4,10) with B flagged gives A, then A to B linearly
  over [4,6), then B.
- Containment (B inside A) is never a crossfade: B's own `ramp_in` /
  `ramp_out` fade it over A and back, by D2. That covers the "insert a
  hit over a wash" pattern without a second mechanism.
- The UI sets the flag so the user never sees a parameter: any edit
  that makes a block overlap an earlier-starting block of the same lane
  sublane (create, drag, edge resize, envelope move, trim/stretch,
  paste) sets `crossfade = True` on the later block, inside the same
  undo step. Dragging blocks apart leaves the flag inert; overlapping
  again crossfades again.
- Legacy overlaps (no flag) keep a hard cut (D5) and are painted
  differently (D7); the block context menu offers "Crossfade" / "Hard
  cut" to convert one either way.
- Touching blocks (1355 pairs in the census) never crossfade: an
  overlap needs positive length.

Trade-off recorded for the user: the alternative "every overlap
crossfades, a schema step marks pre-v1.7 overlaps as hard cuts" matches
the roadmap wording literally, but the marking would have to run on the
raw compact dict (fractional offsets against envelope templates) or as
a version-gated object pass, both fragile, and it bumps the schema
stamp so every re-saved file changes. The flag is additive, invisible
in normal use, and lets an older build open a v1.7 file (it simply
ignores the key).

### D5. The legacy overlap rule is "latest start wins while active" (confirmed 2026-11-22)

Native and export cannot both keep their current overlap behaviour and
agree, and the native one holds a block past its end. v1.7 defines the
unflagged, unramped case by D2: latest start wins, the block below
resumes when it ends. Consequences:

- native: the stale holdover ends (B stops at its own end);
- export, inside one envelope: the later-starting block wins instead of
  the first in list order;
- export, across envelopes: see D6 (segments), instead of QLC+'s HTP
  merge of two sequences.

These change output ONLY for files with same-sublane overlaps: zero in
the repo, so no hash or golden moves. Before stage 2 lands on the desk
PC, run the census script on `shoo_bee_doom/` (stage 1 ships it as
`scripts/overlap_census.py`) and list any hits in the CHANGELOG. Load
also lists legacy overlaps in Help > Warnings (one line per song), so a
user can find and convert them.

### D6. Export: lane-level sampling on a breakpoint grid, then a lossless linear collapse

- **One sampler.** Export and native call the same pure fold
  (`utils/timeline_sampling.py`), so parity is by construction; the
  per-block value code (effect registries, colour mapping, yoke solve)
  is the code that runs today.
- **Segments instead of envelopes.** The exporter partitions each lane
  at every envelope start and end. Each covered interval becomes one
  Sequence that samples the LANE fold (all envelopes' blocks), so at
  any instant exactly one sequence of the lane track runs and QLC+'s
  HTP/LTP merge never decides a crossfade. A lane without overlapping
  envelopes partitions into exactly its envelopes: same sequences, same
  names (`_unified_<start ms>`), same grids, byte-identical.
- **Breakpoint grid only where needed.** `calculate_unified_step_grid`
  stays as is for segments with no ramps and no overlaps (hash
  neutrality). A segment with ramps or crossfades gets the union of its
  uniform base grid, the ramp/overlap region edges, and a ramp sub-grid
  inside each region: `n = clamp(ceil(L / 40 ms), 1, 64)` evenly spaced
  samples for a region of length L (64 levels is under 4 DMX values per
  step at full swing). Holds become per step (`Hold = next - this`),
  which `SpeedModes Duration PerStep` already allows. Growth bound:
  +64 steps per ramp before compaction, a 2048 step cap per segment
  with a Help > Warnings line if hit (instead of the silent 512 clamp).
- **Linear collapse (compact AND faithful).** QLC+ steps support a
  per-step FadeIn that interpolates linearly from the previous step's
  values (`SpeedModes FadeIn PerStep`). A post-pass, after
  `merge_identical_steps` and before zero-skip, replaces a run of
  sampled steps in which EVERY channel is affine in time (within 1 DMX
  value of the line) by one step carrying the run's end values with
  `FadeIn = run duration`. A linear fade over static content collapses
  to 2 steps; animated content (pulse, strobe, shapes) never forms an
  affine run and stays sampled with FadeIn 0, so a strobe is never
  smeared. Using FadeIn alone (no sampling) was rejected: a QLC+ fade
  fades every channel that differs between two steps, and starts from
  the previous step's value, which is not the ramp origin when a
  faded-in block touches a lit predecessor. The collapse checks both
  conditions on the actual sampled values, so it is lossless by
  construction.
- **Zero-skip stays.** An absent channel is 0 in QLC+, so a collapsed
  fade from 0 to 200 whose first step drops the zero is still a fade
  from 0.

### D7. UI

- **Ramp shading**: inside a dimmer or colour sublane block, the faded
  part is a triangle (from the bottom corner at the edge to the top at
  the ramp end), drawn darker with a ramp line on its hypotenuse.
  Painted only when a ramp is non-zero.
- **Overlap tint**: a crossfade region gets the Reaper X (two crossing
  lines) over an accent tint at low alpha; a legacy hard-cut overlap
  gets a diagonal hatch in the destructive token at low alpha, so the
  formerly invisible defect is visible. Painted only when an overlap
  exists. Colours from `gui/theme_tokens.py` through `gui/theme_style`
  (`token_qcolor`); a new token only if no existing one reads in both
  themes, added to dark and light.
- **Handles**: a 7x7 px square on the TOP edge of a dimmer/colour
  sublane block at the ramp end, drawn when the block is selected or
  hovered. It never enters the 8 px full-height edge resize zones: a
  zero or short ramp puts the square just inside the zone
  (`edge + RESIZE_HANDLE_WIDTH`). Hit priority: header strip
  (envelope move and v1.5.5 trim/stretch, untouched, the ramp handles
  are below the header) > sublane edge resize (8 px) > ramp square >
  intensity line > body. The intensity line still owns the rest of the
  top edge at full intensity. Blocks narrower than
  `2 * (8 + 7) + 8` px show no ramp squares (edit through the dialog),
  mirroring the envelope rule. Crossfade blocks show no ramp-in square
  (the overlap is the ramp).
- **Dialogs and inspector**: Fade in / Fade out spin boxes (seconds,
  with the beat length at the block's start tempo as a hint) in the
  dimmer and colour block dialogs; the read-only block inspector shows
  FADE rows only when non-zero (its golden does not move).
- **Undo**: one already-applied command per completed drag (the
  envelope-edit pattern): `SublaneEditCommand` captures interval,
  ramps and the crossfade flag of the touched blocks before and after.
  The same command covers sublane move and edge resize (which have no
  undo today), so the auto-set crossfade flag undoes with the drag that
  set it. Labels "Adjust Fade In", "Adjust Fade Out", "Move Sublane
  Block", "Resize Sublane Block", "Crossfade", "Hard Cut".
- **Locked songs**: the existing `_locked()` early return covers ramp
  drags; the context-menu entries are disabled when locked.
- **Overlap guard**: movement creation may now overlap (it crossfades);
  special keeps the guard.
- All writes under `TIMELINE_EDIT_LOCK`; strings via literal
  `QCoreApplication.translate("LightBlockWidget", ...)` (dialogs: their
  existing contexts) with German entries in
  `translations/lichtmaschine_de.ts` ("Fade" stays English as the
  catalog does).

### D8. Save format and migration: additive keys, no schema step

- `ramp_in`, `ramp_out` written only when > 0, `crossfade` only when
  True; `from_dict` defaults 0.0 / 0.0 / False. Riff blocks:
  `ramp_in_beats`, `ramp_out_beats`, `crossfade`, same rule. An existing
  file therefore re-saves byte-identical (pinned by a test over every
  demo and fixture file), and the compact serializer's template keys
  are unchanged for blocks without ramps.
- No `schema_version` step: nothing in the raw dict needs rewriting,
  and a bump would change the stamp line of every re-saved file. An
  older build opening a v1.7 file loads it and drops the unknown keys
  (`from_dict` uses `.get`), so its next save loses ramps and flags;
  acceptable for a forward-incompatible authoring feature, noted in the
  CHANGELOG.
- Every code path that copies blocks field by field must carry the new
  fields: `Riff.to_light_block`, `save_riff_dialog`, the effect
  clipboard, `utils/config_merge.py`, the morph compile's clipped
  pieces (`compile.py:256`, deepcopy: a cut edge drops its ramp),
  `EnvelopeState` capture/restore. Never through raw YAML.

### D9. Stage 1 refinements (2026-11-22, while building the sampler)

Small points D2-D4 left open, settled in `utils/timeline_sampling.py`
and pinned by `tests/unit/test_timeline_sampling.py`:

- **Fields per type.** `ramp_in` / `ramp_out` exist on Dimmer and Colour
  blocks only; Movement gets just `crossfade` (D3: no movement edge
  ramps), Special neither. The sampler reads ramps with a 0 default, so
  every type goes through the same resolve.
- **Predecessor rule.** The block a crossfade block fades over is the
  topmost block below it in the stack whose end is after its start, and
  only when that block starts strictly earlier and ends strictly inside
  it. A shared start or a containment is no crossfade (the flag is inert
  and the block's own ramps apply).
- **No double dip, whole ramp out.** The predecessor's `ramp_out` is
  disregarded ENTIRELY once a crossfade block covers its tail, not only
  inside the overlap: a ramp out longer than the overlap would otherwise
  dip before the overlap and jump back up at its start.
- **Crossfade plus own ramp out.** The crossfade keeps the full overlap
  as its ramp in; the block's own `ramp_out` is clamped to what is left
  of the block (never the proportional scale-down, which would shorten
  the crossfade and break the segue).
- **A channel only the block beneath writes.** SCALE fades it toward 0
  (the upper block counts as writing 0); LERP and SNAP keep the value
  beneath below the halfway weight and drop the channel from there on
  (there is no endpoint to interpolate to). Unknown channel kinds blend
  as SNAP, so nothing discrete is ever smeared; `iris` is LERP.
- **Overlap kinds.** `find_overlaps` classifies every positive-length
  pair as CONTAINED (the lower block ends at or after the upper one),
  CROSSFADE (flagged head overlap) or HARD_CUT (unflagged head overlap).
  The load warning and the census count CONTAINED and HARD_CUT as the
  overlaps no flag covers (both changed meaning with D5); the warning is
  English like the other config-load entries (`user_warnings` are not
  translated, see the i18n done-note).

### D10. Stage 2 refinements (2026-11-22, while wiring native playback)

Settled in `utils/timeline_sampling.py` (`active_layers`,
`visible_layers`) and `utils/artnet/dmx_manager.py`, pinned by
`tests/unit/test_native_ramps.py` and
`tests/unit/test_timeline_sampling.py::TestActiveLayers`:

- **Occlusion trim.** A renderer applies `visible_layers(resolve(...))`:
  every layer below the topmost FULL-weight layer is dropped. The fold
  over the full stack gives the same values on every channel the top
  layer writes; the only difference is that a SCALE channel written
  only by a hidden layer stays unwritten (unclaimed) instead of being
  written as 0. That makes an unramped, unflagged overlap render
  exactly as the top block alone, claim mask included, which is the
  D5 rule. Stage 3 uses the same function (an absent channel is 0 in
  QLC+ anyway).
- **Fast path without sorting.** `active_layers` scans the lane
  sublane once; exactly one active block with no ramps and no flag is
  returned as `[(block, 1.0)]` without building a `LaneSublanePlan`
  (such a block can neither crossfade nor have a ramp changed by one).
  Anything else goes through the plan. A single full-weight layer is
  installed with `block_started` and rendered by the unchanged
  single-block code, so shows without ramps and overlaps are
  byte-identical (all 23 demo, reference and fixture songs, every
  frame on a 50 ms grid, values and claim masks, hashed before and
  after).
- **Capture and fold.** Blended layers run the existing `_apply_*`
  per fixture with `set_dmx_value` redirected into a dict, fold the
  dicts with `fold_contributions` (one rounding, half up) and write the
  result once. The per-fixture class table is derived from the channel
  lists; where a channel is listed twice the emitter wins over the
  colour wheel (`get_channels_by_property` also files RGB channels of
  group "Colour" under the wheel), and the dimmer wins over everything.
- **Pixel-bar segment factors** fold per layer before the colour pass
  reads them: SCALE on bars without a dimmer channel (the factors are
  the only intensity there), LERP on bars with a master (the master
  already carries the fade; scaling both would square it).
- **Movement crossfade** interpolates the float pan/tilt of each layer
  (solver convention, before the arbiter's GDTF conversion), then runs
  the optional speed limiter and the existing `int()` write. Not the
  half-up rounding: the single-block path truncates, and blending before
  the same truncation lands the crossfade exactly on the single-block
  value at both ends. Stage 3 must sample movement the same way.
- **Stateless scheduling, consequences.** `_process_lane_blocks`
  clears the manager's blocks every frame and reinstalls them through
  `DMXManager.schedule_lane`. Besides the holdover fix (D5) and seek
  equals play-through, a lane muted or removed during playback now goes
  dark on the next frame (it used to freeze on its last blocks until
  stop). `active_block_ids` stays as an always-empty attribute for the
  callers that reset it.
- **Same resolve in Live and in the video render.** The Live engine
  calls `schedule_lane` per synthetic lane, so the pick is now over the
  whole lane (latest start across envelopes) instead of per envelope
  with the last envelope winning; a lane whose envelopes do not overlap
  in time renders exactly as before (at most one envelope has an
  active block). The offline video renderer
  (`utils/render/offline_renderer.py`) had its own copy of the stateful
  scheduler, holdover included; it was not in the stage brief but now
  uses `schedule_lane` too, otherwise rendered videos would ignore
  fades.
- **Performance** (CLAUDE.md PERF RULE): `SBD_touring.yaml` three times
  over on one timeline (201 lanes, 3441 sublane blocks, about 1 MB),
  1000 random frames, best of 5: 8.47 to 8.91 ms per frame before,
  8.53 to 8.62 ms after (two runs each), well within 10%.

### D11. Stage 3 refinements (2026-11-22, while wiring the export)

Settled in `utils/to_xml/unified_sequence.py` (lane-level section) and
`utils/to_xml/step_fades.py`, pinned by
`tests/unit/test_export_live_parity.py` (`TestRampParity`,
`TestCrossfadeParity`, `TestLegacyOverlapParity`),
`tests/unit/test_step_fades.py` and `tests/unit/test_shows_to_xml.py`
(`TestLaneSegmentation`, `TestRampFixture`):

- **Clusters, not boundary segments (changes D6).** D6 split a lane at
  every envelope start and end. The export instead groups the lane's
  envelopes into CLUSTERS of time-overlapping envelopes (positive-length
  overlap; touching envelopes stay apart) and writes one Sequence per
  cluster, sampling the lane fold. Reason: QLC+ fades a starting
  Sequence from whatever is on the wire, so a crossfade that began at a
  Sequence start (exactly where a boundary split puts it) could never
  collapse into a fade step and would always stay sampled; inside one
  Sequence it collapses to one step. It is also one function per
  cluster instead of one per sub-interval. D6's guarantees hold: at any
  instant at most one Sequence of the lane track runs, and a lane
  without overlapping envelopes yields exactly its envelopes, in lane
  list order (clusters are emitted at their first member's list
  position, so function ids do not move).
- **Which envelopes keep the envelope path.** A single-envelope cluster
  takes the unchanged envelope path unless a block has a ramp or two
  blocks of one sublane overlap (`needs_lane_sampling`). With at most
  one block active per sublane, first match IS the sampler's answer, and
  the lane path would sample the whole lane at the envelope's int-ms
  step times, where a touching neighbour from another envelope can
  still be active (1355 touching pairs, not all on whole milliseconds):
  keeping the envelope path is what makes the hashes provably identical.
  Every demo, reference and fixture file stays on it (tested).
- **Grid.** MANDATORY points: the segment start (`int(start * 1000)`,
  the ShowFunction start as before), every block start and end and every
  ramp region edge, each at the first whole millisecond at or after the
  event (a sample there already sees it). OPTIONAL points: the union of
  every member envelope's own uniform grid (so effects keep the
  resolution the envelope path gives them) and a ramp sub-grid of
  `n = clamp(length // 40 ms, 1, 64)` intervals (D6 said
  `ceil(L / 40 ms)`, which puts samples closer than 40 ms; QLC+ runs at
  50 Hz and stretches shorter steps). An optional point within 40 ms of
  a kept point is dropped. Over 2048 points the optional ones thin out
  evenly first (mandatory points survive) and Help > Warnings says so.
  Holds are per step. The sample time is clamped into the segment, and a
  cluster's effects run at the part tempo at its start, like an
  envelope's do.
- **Blended steps.** `build_blended_step` returns `build_unified_step`
  unchanged when every sublane has at most one layer at full weight;
  otherwise it folds per fixture exactly like `DMXManager`: each layer's
  channels from the single-block code (`_fixture_parts`, first write of
  a channel wins as in the parsed envelope output), `fold_contributions`
  with the export side of the class table (`_blend_class_table`, later
  kinds win as natively), pixel-bar segment factors folded before the
  colour layers use them, movement interpolated in solver space and then
  converted to the real yoke once. Special blocks have no ramps, so the
  top layer is the only one.
- **The linear collapse, made precise.** It runs on the sampled steps
  BEFORE `merge_identical_steps` (the sample times are still exact).
  Candidates are whole PIECES only: the stretch between two consecutive
  mandatory points that lies inside a ramp region, with at least three
  samples; consecutive pieces on one line merge. A run `r..j` becomes a
  step at `S_r` with `FadeIn = S_j - S_r`, `Hold = 0` and the values at
  `S_j`; the sample at `S_j` stays and the merge folds it into the
  fade's hold. Every sample of the run must be within 1 DMX value of the
  line from the output before `S_r` (the previous emitted step's values)
  to `S_j`, which also demands continuity at `S_r`. Restricting
  candidates to whole pieces inside ramps is what keeps an animated
  effect (pulse, strobe, sparkle, a moving shape) from being smeared: a
  near-straight stretch of a sine is not a whole piece.
- **Sequence starts.** At a Sequence's first step the output before it
  is unknown to the export, so a run may start there only when the track
  has intensity channels only (no LTP channel: those keep their old
  value in QLC+) and the first sample is dark, the fade from 0 that
  survives zero-skip. Consequence: a fade in at an envelope start on a
  lit colour, or on fixtures with pan/tilt or a wheel, stays SAMPLED.
- **Merge keeps fade time.** `merge_identical_steps` now adds a merged
  step's FadeIn to the hold (a fade to the values already reached is a
  hold); every existing step has FadeIn 0, so its output is unchanged.
- **Movement crossfades on GDTF yokes stay sampled.** The export
  interpolates in solver space like native and converts every step to
  the real yoke; that conversion is not linear, so the converted pan and
  tilt leave the line and the collapse (correctly) declines.
- **Step-count growth, measured** (`tests/fixtures/ramps_crossfade.lms`,
  the club_band rig, pinned in `TestRampFixture`): a 2 s fade in at an
  envelope start on lit RGBW pars, 50 sampled steps (the envelope path
  would give 1); a 1 s fade out inside the same Sequence, 1 step; a
  1.5 s colour fade from black at an envelope start, 37 steps; the 2 s
  segue of two overlapping envelopes, 2 steps for the whole 18 s
  Sequence; a hit with a 1.5 s fade out over a held blinder level, 3
  steps; a 2 s position crossfade on Hero Spot 60 movers, 50 steps. On
  intensity-only fixtures a block with a 1 s fade in and out is 2 steps.

### D12. Stage 4 refinements (2026-11-22, while building the editor)

Settled in `timeline_ui/light_block_widget.py` and the new Qt-free
`utils/sublane_edit.py`, pinned by `tests/unit/test_light_block_ramps_ui.py`
and `tests/visual/test_timeline_ramps_paint.py`:

- **What is drawn is what plays.** Triangles, handles and the X come from
  `sublane_edit.displayed_ramps`, the sampler's effective ramps over the
  blocks of the envelopes that overlap the widget's envelope: a
  proportional clamp shows as clamped, a crossfade's ramp in is the X and
  has no handle, and the ramp out of a block a crossfade covers is
  disregarded (D9), so it has neither triangle nor handle. On a dimmer
  block the triangle rises to the intensity line, the level the fade
  reaches.
- **Overlap marks.** The X over the accent tint only for a crossfade and
  its real predecessor; the destructive hatch for a hard cut, for an
  unramped block inside another (a hard cut in and out) and for an inert
  flag (a shared start); nothing for a faded insert (its triangles show
  it) or for a flagged pair whose X belongs to another predecessor. Each
  mark is painted by the widget that owns the upper block, so an overlap
  across two envelopes is not painted twice.
- **Hit priority changed two old targets.** D7's order (header > edge
  resize > fade handle > intensity line > body) replaces the old
  "intensity line first": the bottom 6 px of the header strip no longer
  grab a full-intensity line just below it, and the top corners of a
  dimmer block resize instead of grabbing the line. Handles are
  hit-tested whether or not they are drawn (the pointer on one IS a
  hover); they draw on the selected or hovered block only, so a still
  screenshot without a selection is unchanged.
- **Which edits flag.** `flag_new_overlaps` sets `crossfade` on the later
  block of every HEAD overlap the edit created: an unflagged head overlap
  whose pair was not a hard cut when the drag started (from nothing, or
  from a containment dragged half out). A hard cut that existed before
  the edit stays one (only the menu converts it), containment and
  touching blocks never flag. Covered: sublane move and resize, envelope
  move, trim and stretch, single and multi paste, + BLOCK at the playhead
  (added by the review, D13), drawing a block. Not
  covered: riff insertion (it removes the envelopes it overlaps) and the
  dialogs (they do not move blocks).
- **Undo snapshots fields, not lists.** `SublaneEditCommand` carries the
  changed blocks' interval, ramps and flag (before and after) and
  re-derives the bounds of envelopes whose blocks moved. It never
  restores list membership, so a block created or deleted in between
  (those edits have no undo) is not rolled back with it. An envelope
  move, trim or paste pushes its own command plus a flag-only
  `SublaneEditCommand` inside one macro (the flag-only entry leaves times
  and bounds to the main command, so nothing shifts twice). Block
  creation sets the flag but still has no undo, as before (closed by
  D14: a drawn block is one undo step with its flags).
- **Dialogs.** Fade in is taken as entered (up to the block length), Fade
  out is clamped to what is left (`set_ramp`). Dialog edits still have no
  undo (closed by D14: an accepted dialog is one undo step). The beat
  hint is the tempo of the part at the block start, shown only when a
  song structure is loaded.
- **Inspector.** One FADE row in its own row widget, hidden (taking no
  space) unless a dimmer, colour or movement block of the effect has a
  fade or a crossfade flag: "DIM IN 2.0S OUT 0.5S · COL XF".
- **The pixel test is relative, not Linux-only.** It compares two renders
  of the same widget in one process (with and without the feature) and
  asserts where they differ, so it runs on every platform without a
  golden; the win32 goldens of a ramped and a crossfaded block stay a
  desk task.

### D13. Review fixes (2026-11-22, after stage 4)

Six reviewer findings on stages 1-4, all verified against `f9af198` and
fixed (two of them were the same morph defect):

- **Export tempo inside a cluster.** A lane-sampled Sequence ran every
  step at the tempo of the part at the cluster's earliest block, so a
  crossfade into a faster part exported the later effect at the old BPM
  (reproduced: 56 of 56 steps after the boundary differed from native;
  before stage 3 the later envelope had its own start tempo).
  `generate_lane_segment_steps` and `segment_step_times` take a
  `tempo_at(time_s) -> (bpm, signature)`: each step samples at the BPM
  native playback reads at that time (`effects.timing.get_bpm`), and each
  member envelope's optional grid uses the tempo at its own start, as the
  envelope path does. The envelope path itself kept its start tempo
  here (hash neutrality; it never took the per-frame tempo). No existing
  file takes the lane path, so no export hash moves. (Later, on the
  user's decision, the envelope path's steps also sample at the tempo of
  their own time; see the status log.)
- **One "needs attention" rule.** `timeline_sampling.needs_attention`
  (not a crossfade and not a faded insert, `is_faded_insert`) drives
  `legacy_overlaps`, the census's new `legacy` key, the load warning
  (`legacy_overlap_count`) and the red hatch. The faded insert of
  `tests/fixtures/ramps_crossfade.lms` no longer gets a Help > Warnings
  entry; the hatch's behaviour is unchanged (it already skipped it).
- **+ BLOCK flags.** `LightLaneWidget.add_light_block` takes the overlap
  kinds before the add and pushes `AddBlockCommand` plus the flag-only
  `SublaneEditCommand` in one macro, like paste. Special blocks never
  crossfade (`CROSSFADE_ATTRS`), so a special block added or pasted over
  another stays a hard cut, as with paste before; the CHANGELOG says so.

- **Morph cut edges (D8).** `_clip_block` now drops `ramp_in` and the
  crossfade flag on a piece whose start is a cut and `ramp_out` on a
  piece whose end is a cut; the piece that owns an original edge keeps
  that edge's ramp as written (the sampler clamps at use, D3).
- **Morph fan-in vs authored overlaps.** `_resolve_fan_in` no longer
  treats an overlap inside ONE contribution as a conflict when it is
  authored v1.7 data (a flagged crossfade or a faded insert, the same
  `needs_attention` rule as above), so a segue survives a second stream
  fanning into the target. A contribution can merge several source
  lanes of one group, so unauthored overlaps inside it (two lanes'
  blocks, duplicated edges) still resolve as before; that is what the
  existing fan-in tests pin.

### D14. Undo for dialogs, drawn blocks and the intensity drag (2026-11-22)

The open item "undo for dialog edits" plus the creation and intensity
gaps the stage 4 reports named, closed with the existing command
classes:

- **Dialog accept is one atomic change.** Each sublane block dialog
  (dimmer, colour, movement, special) builds every value first
  (`pending_values()`, the Fade in / Fade out included via
  `FadeFields.values()` and the Qt-free `sublane_edit.dialog_fades`,
  the same clamp as `set_ramp`), then `sublane_edit.apply_fields`
  assigns them in one pass under `TIMELINE_EDIT_LOCK`; a playback frame
  sees the old block or the new one, never a mix. The fields that
  changed come back as a `SublaneChange` (`dialog.applied_change`);
  `open_sublane_dialog` pushes it as ONE `SublaneEditCommand` labelled
  "Edit <Type> Block". Cancel and an accept that changes nothing push
  nothing. The undo snapshot is taken at accept, not at open: the
  colour dialog's palette editor rewrites tagged blocks of the whole
  song when it is accepted, and that song-level edit has no undo of
  its own, so a dialog undo rolling back only this block's share of it
  would leave the song inconsistent.
- **Untouched fields keep their value.** For "no change, no step" to
  hold on real blocks, a spin box the user left alone writes the stored
  value back (`fade_fields.kept_value`: an int spin box showing
  int(stored), a double one showing it at its decimals). Before, OK on
  an untouched dialog truncated a dragged intensity (173.4 to 173), the
  special block's 127.5 focus and zoom defaults, colour channels and
  fades finer than 0.01 s, and the movement dialog reset `speed` to 0
  (its spin box was never loaded: the slider-to-spin-box link is
  connected after `load_current_values`, which now sets both).
- **Drawn blocks.** Drag-to-create (`_create_sublane_block`) builds the
  block, then appends it, re-derives the envelope bounds and flags the
  overlaps it created in one locked change, and pushes the new
  `AddSublaneBlockCommand`: list membership of the SAME block object,
  the envelope bounds before and after, and the flag-only changes
  (which may sit on a neighbouring envelope) in one step. The other
  creation paths already had one step each with their flags (+ BLOCK,
  paste, riff drop); the Ctrl+V shortcut (`ShowsTab._paste_at_playhead`)
  appended blocks without undo or flags and now goes through the lane
  paste.
- **Intensity drag.** Press snapshots the intensity, release pushes one
  intensity-only `SublaneEditCommand` ("Adjust Intensity") when it
  changed.
- **Undo and redo during playback.** The block commands that change a
  lane list (`AddBlockCommand`, `DeleteBlockCommand`,
  `InsertRiffCommand`) now do it under `TIMELINE_EDIT_LOCK` and build or
  drop widgets outside it, like the field commands; + BLOCK and paste
  append under the lock too. Lane commands are unchanged (they go
  through the Shows tab's widget helpers).
- **Locked songs.** Edit > Undo / Redo (and their shortcuts) are plain
  actions that follow the stack like `createUndoAction` and refuse with
  the usual statusbar message while the Shows tab's current song is
  locked (`MainWindow.timeline_undo_locked`): locking a song after an
  edit left the step on the stack, and undo replayed it into the locked
  song. Every new edit entry point is behind the existing fences
  (`open_sublane_dialog`, `_create_sublane_block`, the press handler).

### D15. One truncation of a fractional level, as native does (2026-11-22)

A strict census (every envelope-path envelope of the demos, the
reference and the fixtures against native at every sample instant,
exact, the documented instant-independent differences left out) found
25337 dimmer values exported exactly 1 below native in all five demo
shows and the legacy fixture; the earlier census had compared only the
envelopes a fix changed. Every demo level is fractional (Auto writes
levels like 208.675), the reference has whole levels.

- **Where.** Native, `DMXManager._apply_dimmer_result`, writes
  `int(block.intensity * factor)` (and `int(block.intensity)` for a pixel
  bar master): ONE truncation of the float product. The export,
  `sample_dimmer_at_time` and `_segmented_dimmer_plan` in
  `utils/to_xml/unified_sequence.py`, computed
  `int(int(block.intensity) * max_intensity / 255)` and then
  `int(base * factor)`: the level lost its fraction before the factor
  (club_band's throb at 208.675: native 183, export 182). Colours had
  the same shape (`sample_colour_at_time` truncated each stored value,
  native mixes white in and scales segments on the floats); no shipped
  file has a fractional colour.
- **Which rounding.** Native's single truncation stays, the export
  follows it. Native is the reference everywhere else in this plan, and
  timeline playback, the Live engine, Render Video and the pre-flight all
  share `DMXManager`, so the export was the one inconsistent site. The
  half-up rule of D9 is the FOLD's rule (blended layers), and both sides
  feed the fold the same per-layer truncated bytes, so it stays
  consistent. Measured alternatives (native frames on a 50 ms grid,
  72716 frames of every demo, reference and fixture song): half-up for
  every per-block value changes 37571 native frames (the reference
  included, as effect factors make fractions from whole levels) and every
  export; truncating the level first in native, like the old export,
  changes 1698 native frames and throws the fraction away. The chosen
  fix changes 0 native frames.
- **Export intensity.** A group export intensity below 255 (export only)
  scales the level before the one truncation, so the export plays
  exactly like native playing the block at `level * max / 255`
  (`unified_sequence._dimmer_dmx`). At 255 the expression is native's.
- **Impact.** Rig hashes, the reference and the ramp fixture unchanged;
  every demo show export changes (CHANGELOG, `[Unreleased]` Fixed, names
  each file and its counts), each changed value exactly +1. Native output
  unchanged.
- **Not covered here (left open).** Pan/tilt of yoke-converted movers
  (native converts on the wire from 16 bits, the export per 8-bit step,
  documented), and the MagicBlade R's "Color Presets Dimmer" channel
  (group Intensity, no preset): native drives it as a dimmer
  (`get_channels_by_property` matches the group), the export writes only
  the preset dimmer, 10392 values in `dj_edm` and `festival_mainstage`.
  Closed by D16.

### D16. The export drives every native dimmer channel (2026-11-22, user decision)

The user's call on the D15 leftover: the export follows the dimmer,
native stays as it is.

- **The list.** `unified_sequence.dimmer_channels` gives the native
  list, `FixtureChannelMap.dimmer_channels`: both dimmer presets and the
  "Intensity" GROUP, in that order (`_ALL_PRESETS` now asks for the
  group). The export used to write only the first dimmer preset present.
  The blend class table and the pixel-bar segment class use the same
  list.
- **Several dimmer channels on a non-segmented fixture.** Native runs
  the effect with one segment per dimmer channel and writes each channel
  its own value (sparkle), the block level past the list.
  `_multi_dimmer_plan` does the same. This also closes the Sunstrip
  Active difference the earlier censuses excluded (SBD: typed as a
  plain fixture, ten dimmer channels, sparkle).
- **Each channel once.** A channel with a dimmer preset AND group
  Intensity was listed twice natively (counted as two segments); both
  sides now list it once. No shipped definition has one (only the test
  mock), so native output does not change.
- **Impact.** `dj_edm`, `festival_mainstage` and `SBD_touring.yaml`
  exports change (CHANGELOG names the counts); everything else is
  byte-identical. Census: 0 mismatching instants in every file, the
  Sunstrip exclusion removed (SBD before: 11577 instants in 59
  envelopes). Yoke pan/tilt is the one difference left: planned in
  `docs/yoke-export-parity-plan.md`.

## Stages

Exactly four, in this order, each its own commit with green gates
(unit, e2e, visual serial, rig and show export hashes vs the baselines)
and its bookkeeping (CHANGELOG `[Unreleased]`, ROADMAP v1.7 done-notes,
this status log).

### Stage 1: model, persistence, migration, pure sampler

Files: `config/models.py` (fields, `to_dict` written only when set,
`from_dict` defaults, riff blocks + `Riff.to_light_block` conversion),
`timeline_ui/save_riff_dialog.py` (copy back to beats),
`utils/envelope_edit.py` (capture/restore ramps; trim clamps, stretch
scales), new `utils/timeline_sampling.py` (Qt-free: `ramp_weight`,
`resolve_lane_sublane(blocks_in_order, t) -> [(block, w)]` bottom-up,
`blend_channels(under, own, w, classes)`, `CHANNEL_CLASSES`,
`round_half_up`, overlap and legacy-overlap detection), new
`scripts/overlap_census.py`, Help > Warnings line for legacy overlaps on
load.

Tests: `tests/unit/test_timeline_ramps_model.py` (round trip, keys
absent when zero, compact serializer round trip incl. template dedupe
with and without ramps, re-save byte-identical for every
`demos/shows/*.lms`, `demos/reference/*.yaml`, `tests/fixtures/*.yaml`,
riff beats/seconds conversion across a tempo change),
`tests/unit/test_timeline_sampling.py` (weights at edges, mid-ramp,
clamped ramps, ramp in + out meeting; legacy rule incl. the holdover
case and tie order; crossfade segue weights; containment with ramps;
three-way overlap; each channel class; single block at w=1 returns the
int unchanged), additions to `tests/unit/test_envelope_edit.py` (trim
keeps, stretch scales, undo restores ramps).

Acceptance: no consumer reads the new fields yet, so export hashes,
goldens and native output are unchanged; the sampler is fully specified
by its tests.

### Stage 2: native playback uses the sampler

Files: `utils/artnet/shows_artnet_controller.py` (`_process_lane_blocks`
becomes stateless per frame, like the Live engine: per lane and sublane
the ordered active blocks with weights from the sampler),
`utils/artnet/dmx_manager.py` (`active_blocks` holds a list of
`(block, w)` per lane and type; FAST PATH: one block at w=1 runs the
existing `_apply_*` straight into the buffer, byte-identical; otherwise
each contribution is applied into a capture dict via a redirected
`set_dmx_value`, then folded with `blend_channels` and written, so claim
masks stay exact; pixel-bar segment factors fold before the colour pass
consumes them; `block_started` / `block_ended` kept as single-block
wrappers for callers and tests), `utils/artnet/live_engine.py` (the same
resolver replaces its `max(start)` pick, so riffs with ramps fade in
Live too). Still under `_render_lock` then `TIMELINE_EDIT_LOCK`, never
the reverse.

Tests: `tests/unit/test_native_ramps.py` (controller frames at instants
for dimmer and colour ramps, crossfade segue, containment, the legacy
holdover regression, seek into an overlap equals play-through, claim
masks during a fade, pixel bar and sunstrip fades, movement crossfade in
solver convention), `tests/unit/test_live_engine.py` additions; a perf
check against a ~1 MB project (CLAUDE.md PERF RULE): render time per
frame within 10% of base for a project without ramps.

Acceptance: all existing native tests pass unchanged (no overlaps, no
ramps means the fast path everywhere); export untouched, hashes
identical.

### Stage 3: export uses the sampler, parity extended

Files: `utils/to_xml/shows_to_xml.py` (lane segmentation at envelope
starts/ends; one sequence per segment), `utils/to_xml/unified_sequence.py`
(lane-fold sampling through `timeline_sampling` replacing first-match;
breakpoint grid only for segments with ramps or overlaps; per-step
holds; the 2048 cap with a warning), new
`utils/to_xml/step_fades.py` (the linear-run collapse, pure function on
step value lists).

Tests: `tests/unit/test_export_live_parity.py` gains lane-level classes
(`TestRampParity`, `TestCrossfadeParity`, `TestLegacyOverlapParity`):
the native controller frame and the exported step values agree exactly
at every sample instant, and for collapsed steps the linear
interpolation QLC+ performs agrees with native within 1 DMX value at
off-grid instants; `tests/unit/test_step_fades.py` (affine runs
collapse, strobe and pulse runs never do, a fade from 0 after zero-skip,
FadeIn preserved by `merge_identical_steps`); `tests/unit/test_shows_to_xml.py`
(segmentation: non-overlapping envelopes give the old sequences
byte for byte, overlapping envelopes give non-overlapping sequences,
step growth bound).

Acceptance: `scripts/export_hash_check.py` and the show hash script
identical to the baselines (demos have no ramps and no overlaps); a
ramped demo copy (built in the test, not committed to demos) exports
with the expected step counts.

### Stage 4: Shows-tab visualisation and editing

Files: `timeline_ui/light_block_widget.py` (ramp shading, overlap tint
and X, ramp squares, hit priority, ramp drag with snap, auto crossfade
flag on overlap-creating edits, context menu Crossfade / Hard cut,
movement overlap allowed), `timeline_ui/undo_commands.py`
(`SublaneEditCommand`), `timeline_ui/dimmer_block_dialog.py` and
`timeline_ui/colour_block_dialog.py` (Fade in / Fade out),
`gui/tabs/shows_tab.py` (inspector FADE rows), `gui/theme_tokens.py`
only if a token is needed, `translations/lichtmaschine_de.ts`,
`tests/visual/test_widget_clipping.py` collectors if a fixed-width
control is added.

Tests: `tests/unit/test_light_block_ramps_ui.py` (hit testing: ramp
square vs 8 px edge zone vs intensity line vs header trim, narrow
blocks; drag sets ramps, snaps, clamps; one undo step per drag restores
ramps and flag; overlap-creating drag sets `crossfade`; locked song
refuses; context menu toggles), dialog tests, i18n coverage and theme
lint (existing suites), a new Linux-only pixel test that a ramped and a
crossfaded block paint their triangle and X (asserted on pixel
regions, no win32 golden needed; a win32 golden for it is regenerated
on the desk later).

Acceptance: existing win32 goldens untouched; a Linux before/after
render of the Shows tab, the timeline lane and the block inspector in
dark and light, from a show without ramps, into the scratch `run4`
directory shows ZERO pixel difference.

## Open items (not v1.7 unless the user decides otherwise)

- Non-linear fade curves (one more optional key; export via the sampled
  path, the collapse simply does not apply).
- A win32 golden for the ramp/crossfade paint (desk regeneration).
- Timeline edits still without undo (none touch fades; found while
  closing the dialog undo, D14): deleting sublane blocks (context menu
  and the marquee), the Ctrl+wheel effect speed, Set Name on an effect,
  and the colour dialog's palette editor (a song-level edit).

## Status log

- 2026-11-22: plan written from the trace at `60cab6f`; decisions D4
  (crossfade flag) and D5 (legacy overlap rule) await the user's
  confirmation.
- 2026-11-22: stage 1 landed (commit `feat(timeline): ...` on
  `v1.7-timeline-ergonomics`, see `git log --grep "ramp fields"`):
  model fields and riff conversion, `envelope_edit` ramps, the sampler
  `utils/timeline_sampling.py`, the load warning and
  `scripts/overlap_census.py`; refinements recorded as D9. D4 and D5
  were built as written, still unconfirmed by the user; stage 1 does not
  depend on them for output (nothing reads the fields yet). Gates:
  unit, e2e, visual (serial) green; rig and show export hashes identical
  to the baselines; every demo and fixture re-saves byte-identical
  (compared against a save from `3023186`: only the random lane ids of
  lanes saved without one differ, as on every load). Stages 2-4 not
  started.
- 2026-11-22: stage 2 landed (commit `feat(playback): ...` on
  `v1.7-timeline-ergonomics`, see `git log --grep "stage 2"`): native
  playback, the Live engine and the offline video renderer schedule
  through `DMXManager.schedule_lane` and `timeline_sampling.active_layers`;
  blended layers are captured and folded per fixture. Refinements
  recorded as D10. Gates: unit, e2e, visual (serial) green; rig and
  show export hashes identical to the baselines (export untouched);
  native frames of every demo, reference and fixture song identical to
  `9271536`; no Shows-tab code touched, so no timeline pixels can move.
  Stages 3-4 not started.
- 2026-11-22: stage 3 landed (commit `feat(export): ...` on
  `v1.7-timeline-ergonomics`, see `git log --grep "stage 3"`): the
  `.qxw` export groups each lane into clusters of overlapping envelopes;
  clean single envelopes keep the envelope path, the rest sample the
  lane through `timeline_sampling` (`generate_lane_segment_steps`,
  `build_blended_step`) on the breakpoint grid, and the new
  `utils/to_xml/step_fades.py` collapses linear pieces into FadeIn
  steps. Refinements recorded as D11 (clusters instead of boundary
  segments, the 40 ms sub-grid, the collapse rules and the measured
  growth). Test fixture `tests/fixtures/ramps_crossfade.lms`. Gates:
  unit, e2e, visual (serial) green; rig and show export hashes identical
  to the baselines; no Shows-tab code touched, and Linux renders of the
  Shows tab, timeline lane and block inspector (dark and light) are
  pixel-identical to stage 2. Stage 4 not started.
- 2026-11-22: stage 4 landed (commit `feat(timeline): ...` on
  `v1.7-timeline-ergonomics`, see `git log --grep "stage 4"`): the Shows
  tab draws fades (triangles), crossfades (X over an accent tint) and
  unflagged overlaps (destructive hatch), edits fades by drag handles and
  in the dimmer and colour dialogs, flags the overlaps an edit creates as
  crossfades, converts overlaps from the context menu, and makes sublane
  move, resize, fade drags and the menu one undo step each
  (`SublaneEditCommand`); movement blocks may overlap; locked songs
  refuse it all. Refinements recorded as D12 (the hit priority change,
  the overlap mark rules, which edits flag, field-only undo snapshots).
  Gates: unit, e2e, visual (serial) green; rig and show export hashes
  identical to the baselines; Linux renders of the Shows tab, timeline
  lane, timeline block and block inspector (dark and light, 14 screens
  each) byte-identical to stage 3. All four stages done; open: the win32
  goldens of a ramped and a crossfaded block (desk), the user's
  confirmation of D4 and D5, and the census of the real project.
- 2026-11-22: review fix 1 of 3 (`fix(export): ...`, D13): each step
  of a lane-sampled export cluster samples at the tempo of its own time
  and each member's grid at its own start tempo. Gates: unit, e2e,
  visual (serial) green; rig and show export hashes identical to the
  baselines (no existing file takes the lane path).
- 2026-11-22: review fix 2 of 3 (`fix(timeline): ...`, D13): one
  `needs_attention` rule for the load warning, the census (new `legacy`
  key) and the hatch, so the faded insert of the ramp fixture is no
  longer a Help > Warnings entry; + BLOCK flags the overlaps it creates
  in its own undo step. Gates as above; Linux renders of the touched
  Shows-tab screens (Shows tab, timeline lane, timeline block, master
  timeline, dark and light, 14 screens each) byte-identical to
  `f9af198`.
- 2026-11-22: review fix 3 of 3 (`fix(morph): ...`, D13): fan-in
  clipping drops the ramps and the crossfade flag of cut edges, and an
  authored crossfade or faded insert inside one stream is no fan-in
  conflict. Gates as above; morphs of files without ramps unchanged.
- 2026-11-22: completeness check of all commits since `60cab6f`
  against this plan and the ROADMAP v1.7 items (`fix(timeline): ...`,
  see `git log --grep "edit lock"`): the dialog Fade in / Fade out
  write now holds `TIMELINE_EDIT_LOCK` (D7 "all writes under the lock";
  it briefly cleared the fade out outside it), pinned by
  `tests/unit/test_fade_dialog_fields.py::test_accept_writes_the_fades_under_the_edit_lock`;
  the ROADMAP edge-ramp note now states that movement blocks carry no
  edge ramps (D3). Everything else promised in stages 1-4 is in the
  tree; dialog undo and the D4/D5 confirmation moved to Open items.
- 2026-11-22: the user confirmed D4 (crossfade flag on the later
  block), D5 (legacy overlaps: latest start wins while active), movement
  without edge ramps and the colour fade to black on dimmerless
  fixtures, all as built.
- 2026-11-22: undo gaps closed (`feat(timeline): ...`, D14): every
  sublane block dialog accept is one atomic locked change and one undo
  step covering all its fields (none on cancel or without a change);
  drawn blocks and the intensity drag are one step each, a drawn
  block's crossfade flags included; Ctrl+V pastes through the lane
  paste (one step with flags); the lane-list commands hold the edit
  lock; Undo / Redo refuse on a locked song. Untouched dialog fields
  keep their exact value, and the movement dialog keeps `speed`. Tests:
  `tests/unit/test_fade_dialog_fields.py` (`TestAtomicAccept`,
  `TestUntouchedFieldsKeepTheirValue`),
  `tests/unit/test_light_block_ramps_ui.py` (`TestDialogUndo`,
  `TestCreateUndo`, `TestIntensityDragUndo`),
  `tests/unit/test_timeline_undo.py::TestLaneListWritesHoldTheEditLock`,
  `tests/e2e/test_full_workflow.py::TestTimelineUndo`
  (`test_locked_song_refuses_undo_and_redo`,
  `test_paste_shortcut_is_one_undo_step`). Gates: unit, e2e, visual
  (serial) green; rig and show export hashes identical to the
  baselines; no paint code touched.
- 2026-11-22: review fixes on the undo-gap commit (`fix(timeline): ...`).
  The lane-list undo commands (`AddBlockCommand`, `DeleteBlockCommand`,
  `InsertRiffCommand`) and `LightLane.remove_light_block` find a block
  by IDENTITY: blocks are dataclasses, so two pastes of one clipboard at
  one playhead were equal and undo removed the wrong object while it
  dropped the other one's widget. The untouched-field claim of D14 now
  also holds for the special dialog's fractional gobo/prism rotation
  (the spin boxes were loaded through the integer slider) and the dimmer
  dialog's direction (repopulating the combo selected index 0, so fade
  "out" and waterfall "up" were reset). Tests:
  `tests/unit/test_light_block_ramps_ui.py::TestUndoByIdentity`,
  `tests/unit/test_fade_dialog_fields.py::TestUntouchedFieldsKeepTheirValue`
  (rotations, directions); the lock spy in
  `tests/unit/test_timeline_undo.py` records `del` too. Gates: unit, e2e,
  visual (serial) green; rig
  and show export hashes identical to the baselines.
- 2026-11-22: the static-envelope export defect fixed (`fix(export): ...`,
  see `git log --grep "static block"`): when the envelope path's uniform
  grid is one step (every block static), `generate_unified_sequence_steps`
  steps at every inner block edge instead (`_block_edge_grid`, the lane
  path's `_event_ms` rule from D11, holds adding up to the old one-step
  length); edges that change nothing merge back into the single step, and
  an edge AT the envelope start is not inner (the first sample before
  an off-millisecond start was a separate item, fixed in a later entry). Envelopes with a multi-step
  grid are untouched. Reproduced first: two static dimmer levels, a gap,
  a colour change, a colour ending early or starting late, an edge off
  the whole millisecond and two static pan/tilt positions all lost their
  later block, native showed it. Tests:
  `tests/unit/test_export_live_parity.py::TestStaticEnvelopeParity`
  (the `STATIC_ENVELOPE_CASES` table, QLC+ hold model vs native at
  off-grid instants; step starts; one step when nothing changes; an
  animated envelope keeps its uniform grid). Census: 0 envelopes in the
  demos, the reference and the fixtures change (all 1082 envelope-path
  envelopes exported with and without the fix, the reference file
  included). Gates: unit, e2e, visual (serial) green; rig and show export
  hashes identical to the baselines. The D13 envelope-tempo item measured
  and recorded in Open items, not fixed.
- 2026-11-22: `MovementBlock.interpolate_from_previous` removed
  (`refactor(config): ...`, the Open item; D4 crossfades give movement
  blending its meaning). Gone from `MovementBlock`, `RiffMovementBlock`,
  `Riff.to_light_block`, Save as Riff and the movement dialog (its
  checkbox and tooltip; the German entries are marked vanished). Saves
  DID write it (`to_dict`, through the compact `block_defs['movement']`
  templates; every demo show, the reference, both test fixtures and the
  bundled riffs carry it), so `config/migrations.py` gained step 1 -> 2
  (`v1_drop_interpolate_from_previous`, CURRENT 2): it drops the key from
  the compact movement templates and from inline movement blocks
  (`movement_blocks` and the legacy single `movement_block`). `from_dict`
  ignores the key silently (block dicts never go through the unknown-key
  report). Riff files have no schema stamp: they keep loading with the
  key, and a re-save from the app drops it (`to_dict` no longer writes
  it; an older build reading such a riff defaults the field, harmless as
  nothing read it); the bundled riff JSONs and the demo files stay as
  written, as old-format load coverage. Verified on one machine with a
  base worktree: every demo, rig, reference and fixture file re-saved by
  base and head code differs only by the dropped key lines (37) and the
  stamp (1 -> 2), apart from the random lane ids of files without
  `lane_id`; the stamped-1 `tests/fixtures/ramps_crossfade.lms` re-saves
  as itself minus its two key lines with the stamp bumped. Tests:
  `tests/unit/test_config_migrations.py::TestV1DropInterpolateFromPrevious`
  (compact and inline blocks, both steps on a version 0 file, idempotent
  on null sections, the version 1 fixture re-save, no re-save writes the
  key, block and riff `from_dict` / `to_dict`, a bundled riff loads and
  re-saves without it). Gates: unit, e2e, visual (serial) green; rig and
  show export hashes identical to the baselines.
- 2026-11-22: completeness check of the commits since `7718b29`
  (undo gaps, static-envelope export, `interpolate_from_previous`)
  against the requested scope: all four sublane dialogs reach
  `open_sublane_dialog` (the only dialog entry point) and push one
  `SublaneEditCommand`; drawn blocks, the intensity drag and Ctrl+V are
  one step each; the lane-list commands hold the edit lock; the
  static-envelope fix has its parity table and the D13 envelope tempo is
  measured in Open items; schema step 1 -> 2 covers compact templates,
  inline blocks and the legacy `shows:` key (step 0 runs first). Only
  bookkeeping changed (`docs(timeline): ...`): D12's "no undo" notes for
  dialogs and block creation now point at D14, and CLAUDE.md "Current
  state" names the Open items section instead of the status log. Gates:
  unit, e2e, visual (serial) green; rig and show export hashes identical
  to the baselines.
- 2026-11-22: the first sample before an off-millisecond envelope start
  fixed (`fix(export): ...`, the Open item; the user decided to fix it,
  native playback is the reference): `generate_unified_sequence_steps`
  samples each step at `max(step time, envelope start)`, the clamp the
  lane path already applies (`generate_lane_segment_steps`), so the first
  step, which starts at `int(start * 1000)`, takes the look at the start
  instead of the dark instant before it. The step times and holds are
  unchanged (no extra 1 ms step, which QLC+ would stretch to a tick and
  so delay the rest of the envelope). Reproduced first: a one-step dimmer,
  a one-step par with colour, a one-step envelope with an inner edge, a
  pulse, a static and a moving pan/tilt, each starting off the whole
  millisecond, all exported their first step dark against native lit.
  Tests: `tests/unit/test_export_live_parity.py::TestOffMillisecondStartParity`
  (native at each step's sample instant; the one-step dimmer under the
  QLC+ hold model between steps; step times unchanged) and
  `TestStaticEnvelopeParity::test_edge_at_the_envelope_start_is_not_inner`
  (its first step is lit now; its overlapping second block, which made
  the envelope lane-sampled in production, is now a following block).
  Measured on every envelope-path envelope of `demos/`, `demos/reference`
  and `tests/fixtures` (exported before and after, native frames at the
  new sample instants): only `demos/reference/SBD_touring.yaml` changes,
  561 of its 846 envelopes: the 286 one-step envelopes that exported
  completely dark now play lit, and 275 multi-step ones get a lit first
  step (524 change only in that step, 30 merge it into the identical
  step after it, 7 split the old merged dark run because the effect's
  next sample is dark; 568 changed steps, 60419 -> 60396 steps in those
  envelopes). Unchanged: 1 off-millisecond multi-step envelope (dark at
  its start) and 27 off-millisecond one-step ones that are dark natively
  too (dimmer-only effects on the RGBW LED bars, which need a colour
  block, as in `test_dimmer_without_colour_block_stays_dark_like_native`).
  Against native at the sample instants of the changed envelopes,
  leaving out the instant-independent documented differences (pan/tilt of
  the Hero Spot 60, which the export converts to the real yoke; shutter
  channels, which native opens under a dimmer block; sparkle on the
  multi-dimmer Sunstrip), mismatching instants fall from 648 to 133, and
  all 133 sit where the tempo differs from the envelope's start tempo
  (the remaining Open item). Gates: unit, e2e, visual (serial) green; rig
  and show export hashes identical to the baselines.
- 2026-11-22: the envelope path's start tempo fixed (`fix(export): ...`,
  the Open item, D13; the user decided to fix it, native playback is the
  reference): `generate_unified_sequence_steps` takes the same
  `tempo_at(time_s) -> (bpm, signature)` lookup as the lane path
  (`shows_to_xml` passes the one it already built), and each step samples
  with the tempo at its own sample time; the step grid keeps the start
  tempo, so an envelope inside one tempo is byte-identical (instant
  parts: `get_bpm` there IS the part BPM). Reproduced first: a pulse
  across a 120 -> 170 BPM boundary (instant and gradual) and a circle
  across 120 -> 90 BPM, the steps after the boundary differed from
  native. Tests: `tests/unit/test_export_live_parity.py::TestEnvelopeTempoParity`
  (native == export at every sample instant for the three cases; the
  steps before the boundary unchanged; an envelope inside one tempo
  byte-identical with and without the lookup) and
  `tests/unit/test_shows_to_xml.py::TestLaneSegmentation::test_envelope_steps_use_the_tempo_at_their_time`
  (the export wires the lookup and keeps the start tempo for the grid).
  Measured as for the off-millisecond fix: only
  `demos/reference/SBD_touring.yaml` changes, 2 of its 846 envelopes,
  506 changed steps (519 -> 514 in those two, some neighbours merge),
  as the 2026-11-22 simulation predicted (a pulse on the LED bars and a
  circle on the movers, `SBD_what_the_funk` at 152.8 s, an envelope that
  starts a hair before the 123 -> 115 BPM boundary); the other envelopes
  reaching a BPM change hold a static look or a sparkle (100 ms per
  speed step, tempo-independent) past it, or end there. Mismatching sample
  instants in the two fall from 132 to 0, and a check of all 846
  envelope-path envelopes of the reference against native at all 77351
  sample instants finds none, apart from the documented
  instant-independent differences listed in the previous entry. Gates:
  unit, e2e, visual (serial) green; rig and show export hashes identical
  to the baselines.
- 2026-11-22: fractional levels export like native (`fix(export): ...`,
  D15). Found by a strict census (all envelope-path envelopes of the
  demos, the reference and the fixtures, every sample instant, exact):
  the earlier fix census compared only changed envelopes, so club_band's
  641 mismatching instants stayed hidden. The export truncated the block
  level before the effect factor; it now truncates the product once,
  like `DMXManager._apply_dimmer_result` (colours the same, the export
  intensity scales the level first). Tests:
  `tests/unit/test_export_live_parity.py` (the dimmer, pixel-bar and
  sunstrip parity cases also at level 208.675 and fractional bar
  colours; `TestFractionalLevelParity`: throb and pulse envelopes, the
  205 vs 204 reproduction, a 0.5 ramp weight folding 102.5 to 103, export
  intensity 200 and 77 against native at the dimmed level, fractional
  colours, white mixed in before the truncation), 90 of which fail on
  the old export. Census, pan/tilt of yoke-converted movers left out:
  mismatching instants 4385 in 172 envelopes before, 1241 in 21 after;
  dimmer values off by one 25337 before, 0 after; the 1241 are all the
  MagicBlade R "Color Presets Dimmer" channel (D15, left open). Native
  frames (50 ms grid, 72716 frames) unchanged. Export hashes: rigs, the
  reference and the ramp fixture unchanged; all five demo shows change
  (old and new hashes in the scratch `run7/new_baselines.txt`). Gates:
  unit, e2e, visual (serial) green.
- 2026-11-22: D16, every dimmer channel follows the dimmer in the
  export (the user's call on the D15 leftover). `dimmer_channels` and
  `_multi_dimmer_plan` in `utils/to_xml/unified_sequence.py`; native
  lists a channel once (`FixtureChannelMap.dimmer_channels`). Tests:
  `TestIntensityGroupChannelParity` in
  `tests/unit/test_export_live_parity.py` (every dimmer case at both
  levels on a master plus an intensity-group channel, per-channel
  sparkle, the envelope and ramp path, a channel listed twice), 52 of
  which fail on the old export. Census, yoke pan/tilt left out and the
  Sunstrip exclusion removed: 0 mismatching instants everywhere (before:
  1241 in the demos, 11577 in SBD). Export hashes: `dj_edm`
  `62698001...`, `festival_mainstage` `ba718cb5...`, SBD `5e9b07fa...`;
  the rest unchanged. Gates: unit 4277 passed, e2e 62.
- 2026-12-23: **v1.5.6 (`f163728`) merged into this branch.** Notes for
  later work:
  - Schema: the ArtNet universe numbers are step 1 -> 2 (v1.5.6 ships
    first), `v2_drop_interpolate_from_previous` is step 2 -> 3, CURRENT is
    3. Older entries above say 1 -> 2 for the latter. A project saved by an
    unreleased v1.7 build is stamped 2 and skips the ArtNet number step:
    check its universe numbers in Setup once.
  - Auto's movement speed limit runs once at the end of
    `DMXManager.update_dmx`, on the 16-bit value, for blended and single
    movements alike.
  - Long repeating blocks export as one looped period, also for movers on
    the real yoke; a loop is not used across a tempo change. Every pass
    matches the wire (`test_export_live_parity.py::TestLoopedYokeParity`).
  - Channel maps are looked up by fixture (`channel_map_of`), pan
    references by the map's key: two fixtures may share a name.
  - The yoke census uses the exporter's exact sample times and is exact on
    every row. Each function that changed in the 5 demo rigs and 5 demo
    shows traces to a change named for v1.5.6 or v1.7.
- 2026-12-23: **the v1.5.6 release (`ff0f635`) merged.** Shutters: both
  step builders write a constant "shutter" part, and a track with such a
  shutter does not fade from 0 on its first step (`_dark_start_ok`),
  because the fade would sweep through the strobe speeds.
