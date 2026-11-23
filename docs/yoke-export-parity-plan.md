# Yoke pan/tilt: export parity with native output (plan, 2026-11-22)

Status: all stages approved by the user (2026-11-22). Stages 0 to 4
done, and the centre convention, the tilt-flip alias and the exported
position scenes as the Live POSITION pool's positions (all approved
2026-11-23) too (see the Status log at the end); Stages 3 and 4 and the
tilt flip change native output, and they wait for the desk check under
"Stage 3: desk check" below (Tests E to H). Follows D16 of
`docs/timeline-ramps-plan.md`: after it, pan/tilt of yoke-converted
movers is the one place where the `.qxw` export and the app's own output
still differ. Everything else matches native exactly at every export
sample instant (census: 0 mismatching instants in every demo, the
reference and the fixtures).

## What differs today

Movers whose definition resolves a real yoke chain (`fixture_yoke`
convert = True: Hero Spot 60, MAC Aura and MagicBlade R in the demos)
are aimed in SOLVER convention and converted to the real yoke once.
The two sides do that conversion differently.

**Native** (`DMXManager._write_movement`, then the arbiter's
`_hardware_frame` -> `utils/yoke.apply_yoke_to_universe`):

1. The solver value (a float) is TRUNCATED to an 8-bit byte,
   `int(pan)`, and written to the coarse channel only. The movement
   writes no fine byte. (Correction found in Stage 1: in show playback
   the fine channel is NOT 0. The playback DMXManager runs with
   `emit_safe_idle=True` and claims 127 on every mover's fine channels
   each frame, and the movement leaves that in place, so the arbiter
   decodes `coarse * 256 + 127`. Only the Live engine's private managers
   run without the idle state, and there the fine byte is 0.)
2. The arbiter decodes coarse plus fine as 16 bits,
   `((coarse * 256 + fine) / 65535 - 0.5) * range`. Byte 127 is
   -0.5/255 of the range, not 0.
3. It converts with `solver_to_gdtf_axes` and encodes 16 bits with
   `pan_tilt_to_dmx16` (`round`, then coarse and fine).
4. The node gets the coarse AND fine bytes.

**Export** (`unified_sequence` -> `yoke.convert_solver_dmx`):

1. The solver FLOAT goes in untruncated.
2. It is decoded with the 8-bit convention, `(v - 127) / 127 * half_range`,
   where 127 is exactly 0.
3. It converts with the same `solver_to_gdtf_axes`, then encodes with
   `pan_tilt_to_dmx`, which truncates `int(127 + n * 127)` to 8 bits.
4. The export writes no fine channel, so QLC+ leaves it at 0.

So the same aim goes through two different decodes, two different
encodes, and one side truncates the input while the other does not.

### Measured (2026-11-22)

These figures compare the export with the native WIRE frame (the
arbiter's conversion applied to the native frame) at every export
sample instant of every movement envelope. The scratch scripts were
`yoke_census.py`, `jumps.py` and `probe_big.py`. Stage 0 commits a
version of them (`scripts/yoke_parity_census.py`); its baseline, which
reproduces this table, is under Stage 0 below.

| File | Mover | Pan exact / ±1 / more | Tilt exact / ±1 / more |
|---|---|---|---|
| SBD_touring (no fine channel) | Hero Spot 60 | 9721 / 7109 / 330 | 4548 / 1974 / 10638 |
| festival_mainstage | Hero Spot 60 | 3288 / 4415 / 497 | 77 / 4126 / 3997 |
| festival_mainstage | MAC Aura | 720 / 1634 / 870 | 26 / 1396 / 1802 |
| festival_mainstage | MagicBlade R | 2483 / 4891 / 638 | 2578 / 1050 / 4384 |

`band_midsize`, `club_band` and `dj_edm` look the same. `theatre_static`
has no movers.

- **Tilt is biased.** The export sits 1 to 2 values above native almost
  everywhere. That is 0.7 to 1.5 degrees on the Hero Spot 60 (on a real
  stage, roughly 6 to 13 cm at 5 m), and up to 7.7 degrees on the
  MagicBlade R. This comes from the decode and encode conventions, not
  from the input: feeding the export native's own truncated byte still
  leaves the tilt wrong (exact in 4591 of 17160 SBD samples).
- **Pan is mostly exact or ±1.** It also has full-turn aliases: a 540
  degree yoke reaches most directions at two pan values 360 degrees
  apart, and a sub-step difference near the boundary makes the two
  sides pick different ones. The beam lands in the same place, but
  during a figure the head swings a full turn at a different moment on
  each side (SBD: 330 samples; the demos: 37 to 870 per mover type).
- **Native swings a full turn mid-figure too.** Between consecutive
  steps of one envelope, native's wire pan jumps by 100 or more values
  244 times in SBD, and 5 to 80 times per demo show. The export jumps
  as often, but at other moments. This is a property of the conversion
  (it picks the alias per sample with no memory), not of the export.
  It is a separate question (Stage 3).

## The fix

**Principle (the one every earlier parity fix used):** native is the
reference, and the export calls native's code instead of carrying a
copy.

### Stage 0: measurement script (no behaviour change)

- Commit `scripts/yoke_parity_census.py`. It compares export pan/tilt
  (coarse and fine) with the native wire frame at every export sample
  instant and counts flips per side.
  - It must take the DMXManager of the envelope's OWN song. The scratch
    version first read the first song's player and invented large SBD
    differences.
- Record today's numbers in this doc as the baseline.

**Baseline (2026-11-22, `scripts/yoke_parity_census.py` at the Stage 0
commit, Linux machine, no GDTF files resolved: every mover is its
`custom_fixtures/` .qxf with the synthetic yoke).** Coarse byte, export
minus wire, at every sample instant of every export Sequence with a
movement block (envelope and lane path). "exact16" is coarse and fine
equal; the error is the 16-bit distance in degrees at the map's range.
Swings are pan jumps between consecutive steps of one Sequence: full
turn 270 degrees or more (the other alias of the 540 degree pan), half
turn 120 to 270 degrees (the pan swinging round while the beam passes
near the pan axis, tilt unchanged; measured 150 to 210 degrees), per
side and how many land on the same step on both sides.

| File | Mover | Axis | n | exact / ±1 / more | exact16 | mean / max deg |
|---|---|---|---|---|---|---|
| SBD_touring (no fine) | Hero Spot 60 | pan | 17160 | 9721 / 7109 / 330 | 9721 | 7.73 / 356.49 |
| | | tilt | 17160 | 4548 / 1974 / 10638 | 4548 | 1.01 / 1.48 |
| band_midsize | MAC Aura | pan | 682 | 323 / 274 / 85 | 0 | 5.53 / 181.57 |
| | | tilt | 682 | 154 / 328 / 200 | 144 | 1.14 / 4.27 |
| | Hero Spot 60 | pan | 1588 | 566 / 978 / 44 | 0 | 7.36 / 358.59 |
| | | tilt | 1588 | 94 / 516 / 978 | 90 | 1.14 / 3.16 |
| club_band | Hero Spot 60 | pan | 782 | 320 / 425 / 37 | 0 | 11.10 / 358.59 |
| | | tilt | 782 | 84 / 264 / 434 | 84 | 0.92 / 3.16 |
| dj_edm | MagicBlade R | pan | 4072 | 1342 / 2472 / 258 | 0 | 8.07 / 358.59 |
| | | tilt | 4072 | 1770 / 522 / 1780 | 0 | 3.66 / 7.73 |
| | MAC Aura | pan | 1612 | 721 / 654 / 237 | 0 | 4.74 / 359.51 |
| | | tilt | 1612 | 132 / 982 / 498 | 126 | 1.30 / 4.27 |
| festival_mainstage | MagicBlade R | pan | 8012 | 2483 / 4891 / 638 | 0 | 8.52 / 361.05 |
| | | tilt | 8012 | 2578 / 1050 / 4384 | 0 | 4.29 / 7.73 |
| | MAC Aura | pan | 3224 | 720 / 1634 / 870 | 0 | 5.70 / 358.47 |
| | | tilt | 3224 | 26 / 1396 / 1802 | 0 | 2.14 / 4.27 |
| | Hero Spot 60 | pan | 8200 | 3288 / 4415 / 497 | 719 | 19.34 / 360.70 |
| | | tilt | 8200 | 77 / 4126 / 3997 | 57 | 1.06 / 3.16 |
| legacy_band_midsize | (as band_midsize) | | | | | |
| ramps_crossfade | Hero Spot 60 | pan | 102 | 66 / 36 / 0 | 0 | 1.38 / 2.11 |
| | | tilt | 102 | 54 / 18 / 30 | 54 | 0.31 / 0.94 |

`theatre_static` has no movers.

| File | Mover | Full turns native / export / same step | Half turns native / export / same step |
|---|---|---|---|
| SBD_touring | Hero Spot 60 | 244 / 244 / 0 | 0 / 0 / 0 |
| band_midsize | MAC Aura | 8 / 8 / 8 | 44 / 44 / 28 |
| | Hero Spot 60 | 8 / 10 / 0 | 32 / 32 / 6 |
| club_band | Hero Spot 60 | 5 / 5 / 0 | 16 / 16 / 0 |
| dj_edm | MagicBlade R | 36 / 36 / 0 | 88 / 82 / 62 |
| | MAC Aura | 24 / 24 / 17 | 88 / 88 / 72 |
| festival_mainstage | MagicBlade R | 47 / 42 / 25 | 148 / 148 / 28 |
| | MAC Aura | 3 / 13 / 0 | 36 / 36 / 0 |
| | Hero Spot 60 | 30 / 42 / 12 | 79 / 81 / 5 |
| legacy_band_midsize | (as band_midsize) | | |
| ramps_crossfade | Hero Spot 60 | 2 / 2 / 2 | 0 / 0 / 0 |

Two findings beyond the table above it: `ramps_crossfade.lms` has a
converted mover too (102 samples, not all exact), so Stage 1 is
expected to change its export hash as well, contrary to item 6 below;
and the half turns are a second kind of mid-figure swing next to the
full-turn aliases, for Stage 3 to look at.

### Stage 1: one wire conversion for both sides (export only)

1. Factor the per-mover arithmetic out of `apply_yoke_to_universe`
   into a pure function, for example
   `yoke.wire_pan_tilt(pan_coarse, pan_fine, tilt_coarse, tilt_fine, pan_range, tilt_range, flipped, convert, invert_pan, invert_tilt) -> (pan_c, pan_f, tilt_c, tilt_f)`.
   `apply_yoke_to_universe` reads the buffer, calls it and writes back,
   so native output is byte-identical. Prove it with native frames on a
   grid, before and after.
2. `convert_solver_dmx` becomes: truncate like `_write_movement`
   (`int(pan)`, `int(tilt)`), use fine 0, call `wire_pan_tilt` with the
   ranges native uses (`FixtureChannelMap.pan_range` / `tilt_range`;
   check that they equal `_physical_ranges` for every demo and the
   reference), and return coarse and fine.
3. The step builders (`_fixture_parts` and the blended path in
   `build_blended_step`) write `PositionPanFine` and `PositionTiltFine`
   when the mode has them. Mode-less fixtures and fixtures without a
   yoke chain stay as they are.
4. **QLC+ fades.** A FadeIn step fades coarse and fine as separate
   channels, which glitches whenever the coarse byte changes.
   - Check that `step_fades` never collapses a run in which a fine
     channel changes. The fine byte is not linear, so it should stay
     sampled, but pin it with a test.
   - Movement has no ramps (D3) and converted crossfades stay sampled
     (D11), so this is a guard, not a new path.
5. **Tests.** In `tests/unit/test_export_live_parity.py`:
   - export vs native WIRE, coarse and fine, for every movement shape on
     a GDTF-chain mover, with and without fine channels, inverted pan
     and tilt, and a movement crossfade;
   - a full-turn alias case: a sweep across the boundary flips at the
     same step on both sides;
   - the guard that no FadeIn step carries a fine channel change;
   - the existing movement parity cases keep running (non-converted
     movers unchanged).
6. **Expected impact.**
   - Every show export with a yoke-converted mover changes:
     `band_midsize`, `club_band`, `dj_edm`, `festival_mainstage`,
     `tests/fixtures/legacy_band_midsize.yaml` and
     `demos/reference/SBD_touring.yaml`. `theatre_static` and
     `ramps_crossfade.lms` stay the same, and so do the rig exports
     unless Stage 2 runs.
   - The CHANGELOG names every changed file with its counts, as for D15
     and D16.
   - Target: pan/tilt exact at every sample instant, fine bytes
     included.

### Stage 2: static aims in preset scenes and the Virtual Console (optional)

`export_aim_dmx` (preset scenes, the VC position buttons) aims in
degrees and encodes once, with no detour through an 8-bit solver
byte. It should get the same treatment: aim to the solver byte as
`DMXManager._point_center` does, then `wire_pan_tilt`. That matches
what the Live POSITION pool sends, since the arbiter converts Live
aims on the wire too.

- Before choosing, check which native producer (Live engine or
  DMXManager) feeds each export site.
- This changes the RIG export hashes (`scripts/export_hash_check.py`).
- It is a separate commit, so it is easy to say no to.

### Stage 3: no full-turn swings mid-figure (native change, needs a decision)

The conversion chooses a pan alias per sample. When a figure crosses
the alias boundary, the real head swings 360 degrees mid-figure. Native
does this today (244 times in SBD).

The fix is continuity: within one movement block, keep the alias of
the previous frame while it stays in range. Make the choice
deterministic from the block, not from frame history, so the export
can compute it per step too. For example, choose the alias at the
block's start (or at its centre aim) and hold it for the whole block.

- This changes native output for every converted mover.
- It needs the hardware check on the desk: Hero Spot 60 bench, the
  protocol in `docs/coordinate-frames-and-orientation.md`.
- It belongs with that doc's owner decisions, not in an export fix.
- Separate commit, after Stage 1.

#### Stage 3: desk check (Hero Spot 60 bench)

Stage 3 shipped without hardware; this is the check to run before a
release. It uses the bench setup of
`docs/coordinate-frames-and-orientation.md` section 5 (one Hero Spot 60,
14-channel mode, through the Showtec NET-2, rigged as in the 2026-07-13
session; record whether it stands or hangs and set the mounting to
match). What it verifies: the head never swings a full turn inside a
figure, the beam still lands where the 3D view puts it, and QLC+
playing the export does the same.

**Setup.** Open `demos/shows/festival_mainstage.lms` or a scratch
project with the Hero Spot 60 patched as on the bench. Make a lane with
three blocks, 8 s each, on the Hero Spot 60:

1. A `linear_sweep` with the centre at pan 170, tilt 127, pan amplitude
   25, tilt amplitude 0, speed 1 (the case in
   `tests/unit/test_pan_track.py`: on a 540 degree yoke the converted pan
   crosses the -180/180 boundary four times per cycle).
2. A `circle` aimed at a floor mark about 2 m from the fixture, pan and
   tilt amplitude 30, speed 1/2.
3. A `static` block aimed at the same mark, with crossfade on and 2 s
   of overlap with block 2.

**Test E: no full turn mid-figure.** Play the lane with output to the
rig, the 3D view beside it.

- Block 1: the head sweeps back and forth over the same arc, never
  spinning round. Before Stage 3 it spun a full turn at every crossing
  of the boundary. Record: spins seen inside the block (expected 0).
- Block 2: the beam traces the circle on the floor around the mark,
  with no full turn. Record the same.
- The crossfade into block 3: the beam settles on the mark. A full
  turn here is allowed only if the two blocks' pans are a turn apart
  (the census reports these as "crossfade"); note whether one happens.

**Test F: same beam as before.** Pause in each block at three moments
and compare the rig with the 3D view: the beam lands on the same spot
(the alias changes which pan value carries the beam, never the beam).
Repeat Test D of the coordinate-frames protocol once (Live POSITION
pool on the mark): Live aims keep the old choice, so this must land as
it did on 2026-07-13.

**Test G: QLC+ follows.** Export the project (`.qxw`, QLC+ 5.2.1),
load it in QLC+ on the desk with the same node, and play the same lane's
Sequence: the head moves exactly as in Test E, including where a
crossfade swing happens.

**Test H: the tilt flip (added 2026-11-23).** A fourth block on the same
lane, 8 s, after block 3 with a gap of 2 s (the head parks at the idle
centre in between): a `circle` with the centre at pan 170 and the tilt
at the value whose beam is straight along the pan axis (straight down
for a hanging head, straight up for a standing one: find it in the 3D
view, it is about 213 on a 270 degree tilt, 249 on the Hero Spot 60's
190), pan and tilt amplitude 25, speed 1. The beam passes through the
point under (or over) the head twice per cycle.

- Before the tilt flip the head swung its pan half round at each pass
  (twice per cycle, in one frame). Now it must take the mirrored pose:
  the tilt passes through the axis to the other side and the pan keeps
  going, with no swing anywhere inside the block. Record: swings seen
  inside the block (expected 0) and whether the tilt visibly crosses to
  the other side.
- At the block's start and end the head may turn half round once (from
  or to the idle park): note whether it does; the census and the native
  frame count call these hand-overs.
- Pause at three moments, one of them on the mirrored side: the beam
  lands where the 3D view puts it (the 3D view draws the principal pose,
  a different pose of the same beam, so compare the BEAM spot on the
  floor, not the yoke angle).
- Repeat with the export in QLC+ (as Test G): the same moves.
- If the bench can rig the head on its side like the `festival_mainstage`
  Side Tower heads (mounting `wall_left`, yaw 90), play one of their circles
  too: no full turn inside the block (before: one per cycle).

**Bring back:** mounting (standing or hanging); per block the spins
seen inside it; for the crossfade whether a full turn happened; Test F
landing per moment (on the mark or the error in cm); Test G same or
different from the app; Test H swings inside the block, whether the tilt
crossed over, the hand-over turns at its ends, the landings. If a head
still spins inside block 1 or 2, or a beam lands elsewhere than the 3D
view, Stage 3 is wrong for that mounting: revert to the principal value
(pass no reference) and report. If the head swings inside block 4 or its
beam leaves the floor point the 3D view shows, the tilt flip is wrong for
that mounting: `FLIP_TILT_DEGREES` 0 in `utils/pan_track.py` disables
the in-figure flip (a figure wider than the pan travel may still take the
mirrored pose as a whole), and report.

### Stage 4: 16-bit solver output in native (optional, native change)

Native throws the solver's precision away at step 1: it writes
`int(pan)` to the coarse byte and leaves fine at 0. That is about 2
degrees per pan step on a 540 degree yoke, even though the arbiter
then sends 16 bits. Writing the solver's fine byte as well (DMXManager
already knows the fine channels) gives about 0.008 degree aims on
fixtures that have fine channels.

- This changes every mover frame natively. After Stage 1 the export
  follows automatically (the same function, with the fine byte as
  input).
- Worth doing for real-stage accuracy, but it is its own decision.
- Done 2026-11-22 (Status log). Correction to the premise: in show
  playback the fine byte under a movement was the safe idle 127, not 0
  (found in Stage 1); only the Live engine's managers left it at 0.

## Decisions for the user

1. **Stage 1** (export only, native unchanged): recommended as the fix
   for the reported difference.
2. **Stage 2** (preset scenes and VC aims, rig hashes change): yes or
   no.
3. **Stage 3** (stop full-turn swings, native output changes, desk
   hardware check): yes or no, and whether it goes in v1.7 or later.
4. **Stage 4** (16-bit solver aims natively): yes or no, and when.

## Risks and checks

- QLC+ on the desk: the changed exports of `festival_mainstage` and the
  real project. Check that a spot aim lands where the app's visualizer
  and the rig put it, and that no head swings where the app does not.
- Range sources: native uses the map's ranges (definition physical,
  then the defaults), the export uses `_physical_ranges`. Stage 1 must
  use ONE source.
- Fixtures with fine channels the export never wrote before: an
  older QLC+ workspace imported over a new export keeps the fine
  channels at 0. Nothing to migrate, but say so in the CHANGELOG.

## Status log

- 2026-11-22, Stage 0: `scripts/yoke_parity_census.py` committed, the
  baseline above recorded. It wraps the two step generators of the
  export (`generate_unified_sequence_steps` and
  `generate_lane_segment_steps`), so it covers the lane-sampled path
  too, and renders native with a `DMXManager` per song (the song
  structure the export caller holds), converted by the arbiter's own
  `_hardware_frame`. A FadeIn step is compared where it reaches its
  values (the end of its fade). Design decisions: only movers the
  arbiter rewrites are counted (a resolved yoke chain or an inverted
  pan/tilt); the swing thresholds are 270 degrees (full turn) and 120
  degrees (half turn), chosen from the measured jump sizes (none
  between 30 and 150 degrees in `club_band` and
  `festival_mainstage`); native renders with
  `emit_safe_idle=False`, like the parity tests. Its pan/tilt coarse
  figures match the scratch census exactly. Test:
  `tests/unit/test_yoke_parity_census.py` (runs the census on
  `tests/fixtures/ramps_crossfade.lms`; the oracle case is an
  invert-only mover at two tempos, exact on every sample, which fails
  when the census renders with the first song's manager or samples
  off the step instant). No behaviour change: rig and show export
  hashes unchanged.
- 2026-11-22, Stage 1: one wire conversion for both sides.
  `utils/yoke.wire_pan_tilt` is the per-mover arithmetic of the
  arbiter's hardware pass, pure (`WirePanTilt`: pan, pan fine, tilt,
  tilt fine); `apply_yoke_to_universe` reads the buffer, calls it and
  writes back. `convert_solver_dmx` truncates like `_write_movement`
  (clamp, `int`; same bytes as `int` then `set_dmx_value`'s clamp) and
  calls it; the export (`unified_sequence.movement_wire`) passes the
  fine input and the ranges, and `_fixture_parts` writes
  `PositionPanFine` / `PositionTiltFine` where the conversion returns a
  fine byte. `step_fades.collapse_linear_runs` takes `hold_keys` (the
  track's fine pan/tilt channels, `_fine_channel_keys`): a run in which
  one of them changes never becomes a fade. Native unchanged: native
  frames on a 50 ms grid across every song of every demo show and rig,
  the reference and the fixtures (internal and wire, with and without
  the safe idle state), 0 of 1683852 changed. Census after the stage:
  pan and tilt exact16 on every sample of every file (SBD 17134, the
  demos and fixtures likewise), mean and max error 0, and every full and
  half pan swing on the same step on both sides. No exception remains.
  Design decisions:
  - **The fine input is the safe idle 127, not 0** (item 2 said 0).
    Native is the reference, and show playback claims 127 on the fine
    channels under a movement (see the correction under "What differs
    today"); with 0 the census found the coarse pan off by one at
    roughly half the samples of every fine-channel mover. The value is
    one constant, `dmx_manager.SAFE_IDLE_PAN_TILT`, which the safe idle
    state writes and the export reads. A mode without a fine channel
    decodes with 0, like the wire. The census and the new tests render
    native with the idle state on (it rendered with it off at Stage 0,
    which matches the Live engine, not show playback). When Stage 4 lets
    native write the solver's fine byte, the export passes that instead.
  - **ONE range source:** `yoke.definition_ranges(fixture_def)` is the
    rule (Focus PanMax/TiltMax, 540/270 when absent or 0);
    `FixtureChannelMap` takes its ranges through it, and the export's
    movement path (the solver aims at spots, points and planes, and the
    conversion) uses it on the same definition dict native gets.
    `_physical_ranges` (library definition, same defaults) stays for
    callers without a dict (then the one-shot `export_aim_dmx`; since
    Stage 2 the fallback of `export_aim_wire` without a dict).
    Checked: the dict and library ranges agree for every fixture model
    of every demo, the reference and the fixtures.
  - **Which fixtures get fine bytes:** exactly those the arbiter
    rewrites (a resolved yoke chain or an inverted pan/tilt) and whose
    mode has the fine channel. A fixture the arbiter leaves alone
    exports its truncated coarse bytes as before.
  - `convert_solver_dmx` now returns a `WirePanTilt` (four values, a
    fine of None where none is written); `sample_movement_at_time` keeps
    its (pan, tilt) shape for its callers and the new
    `sample_movement_wire` carries the fine bytes.
  - `test_export_movement_yoke.py`: the old "static step within one
    value of the one-shot aim" check now allows 2 (the one-shot aim is
    Stage 2's) and pins the step to the wire exactly; the mixed-frame
    check uses a wide figure, because the narrow one stays where the
    conversion is close to a translation and the exact conversion no
    longer diverges there.
  Export hashes: the rigs unchanged; changed are `band_midsize`,
  `club_band`, `dj_edm`, `festival_mainstage`, `SBD_touring`,
  `legacy_band_midsize` and `ramps_crossfade` (counts in the CHANGELOG);
  only pan, tilt and their fine channels change. Tests:
  `TestYokeWireParity` in `tests/unit/test_export_live_parity.py`
  (every movement shape on a converted mover with and without fine
  channels, plain and inverted, a spot-aimed figure on hanging and
  standing chains, a movement crossfade collapsed and not, the
  full-turn alias on the same step, no fade step moving a fine byte;
  all but the fade guard fail on the Stage 0 code), `TestHoldKeys` in
  `tests/unit/test_step_fades.py`, `tests/unit/test_yoke_parity_census.py`
  (the fixture's converted mover exact16 everywhere).
- 2026-11-22, Stage 1 review follow-up (tests only). Two gaps found in
  review, both closed in `TestYokeWireParity`:
  - `test_no_fade_step_moves_a_fine_byte` never exercised the guard:
    its crossfades kept the fine bytes constant (at 630/265 the
    conversion is an exact 16-bit offset under a coarse sweep), so it
    passed with the `hold_keys` check removed and with `hold_keys`
    dropped from `generate_lane_segment_steps`. It now runs a static
    crossfade at 540/270 (pan 173 to 199, tilt 116 to 157) where the
    wire's fine byte steps by one inside the collapse tolerance, asserts
    the sampled export does move a fine byte, and plays the collapsed
    export back (`playback_values_at`) against the wire's fine bytes at
    every sample instant. Without the guard the crossfade collapses to
    one 2000 ms fade with a frozen fine byte; both mutations now fail
    it. `_WireRig` takes the ranges for this.
  - New `test_spot_aimed_crossfade_matches_the_wire`: a spot-aimed
    static crossfading into a point-aimed circle, sampled and collapsed,
    so the blended path's solver aims (`build_blended_step`,
    `ranges=movement_ranges(fixture_def)`) are pinned; it fails with
    that argument removed.
  Export hashes and native output unchanged (no code change).
- 2026-11-22, Stage 2: static aims (preset scenes, the Virtual
  Console) go through the native path.
  - **Which native producer plays them.** The export has two static
    aim sites: the movement position scenes (`<group> - Center`,
    `Front`, `Up`, `Left`, `Right`, `create_movement_preset_scene`,
    recalled from the VC's position buttons) and the Position presets
    of each group's XY pad (`create_vc_xypad`). Both are a look an
    operator recalls by hand, outside the timeline. Natively that is
    the Live POSITION pool: the busk layer's position claim (and the
    pause-look layer's scene aims, which share it),
    `live_layer.aim_fixture_at_position`. `DMXManager._point_center`
    is the static point aim of a TIMELINE movement block, which the
    sequence path (Stage 1) already exports. The two differ: the Live
    pool writes the 16-bit solver aim (`pan_tilt_to_dmx16`, rounded,
    coarse and fine, fines claimed), `_point_center` the 8-bit one
    (`pan_tilt_to_dmx`, truncated) on the coarse byte only. So the plan's
    "aim to the solver byte as `_point_center` does" would have matched
    the wrong producer; the export matches the Live pool.
  - **The change.** `live_layer.aim_point_dmx16(config, fixture, target,
    pan_range, tilt_range)` is the Live pool's aim, factored out of
    `aim_fixture_at_position` (which calls it, native unchanged).
    `yoke.export_aim_wire` calls it at the definition dict's ranges
    (`definition_ranges`, what `FixtureChannelMap` reads), then
    `wire_pan_tilt` with the arbiter's gates (a yoke chain or an
    inversion, and both pan and tilt channels in the mode). The fine
    input is the Live pool's own fine byte where the mode has the fine
    channel (the pool claims the fines, so the safe idle 127 of Stage 1
    does not apply here), none without. The scenes write pan, tilt and
    the fine channels; the pad writes the coarse bytes. `export_aim_dmx`
    had no caller left and is gone; its tests moved to
    `export_aim_wire`.
  - Design decisions:
    - **Orientation and height from the primary group**, as the Live
      pool (and `_point_center`) read them. The old aims read the
      fixture's own fields; in `SBD_touring` the Hero Spot 60 takes its
      height from its group (3 m) while its own `z` is 0, so the old
      scenes aimed it from the floor (24 to 127 values off).
    - **The targets stay the export's own points**
      (`MOVEMENT_PRESETS_POS`). The Live pool's presets are others
      (centre, fan, cross, ceiling, floor, the stage elements and the
      marks). Making the exported scenes the pool's presets would
      change what the VC offers, a product question, not parity; left
      as an open item. Parity is per point: the test and the census
      hold the group on a mark at the export's point.
    - **XY pad: coarse bytes, format unchanged.** A pad preset stores
      one position for all its fixtures (aimed for the group's first
      fixture, as before) and QLC+ maps it to coarse and fine itself.
      Writing the fine byte as a fraction of X/Y depends on that
      mapping, which cannot be checked on this machine; left for the
      desk (open item). The coarse bytes are the wire's.
    - **Show exports change too**, not only the rigs: every project
      export carries the preset scenes and the VC.
  - Measured with scratch scripts (`static_census.py`,
    `static_diff.py`, `live_frames.py`): every exported position scene
    byte (coarse and fine) and every XY pad preset value equals the
    native wire of the Live pool holding the group on that point, in
    every demo rig and show, the reference and the fixtures (rigs:
    1280 scene bytes and 110 pad values, 0 mismatching; before:
    1123 and 86 mismatching). Native unchanged: the busk layer's frames,
    internal and wire, for every group times every POSITION pool id and
    mark of every demo rig and show, the reference and the fixtures,
    0 of 522 changed; `DMXManager` is not touched. Export hashes: all
    four mover rigs and all four mover demo shows, `SBD_touring`,
    `legacy_band_midsize` and `ramps_crossfade` change (counts in the
    CHANGELOG), only in the position scenes and the XY pad presets
    (every other byte of each export compared identical);
    `theatre_static` unchanged. Tests: `TestStaticAimWireParity` in
    `tests/unit/test_export_live_parity.py` (position scenes against
    the wire for fine and coarse-only modes, hanging and standing
    chains, plain and inverted, orientation from the group or the
    fixture; the XY pad presets; fine channels written only where the
    mode has them; all 19 fail on the Stage 1 code, the
    own-orientation cases included), `TestExportAimWire` in
    `tests/unit/test_yoke.py`, `tests/unit/test_dmx_invert.py`
    (inversion mirrors the 16-bit value).
  - Open items: whether the exported position scenes should become the
    Live pool's presets (closed 2026-11-23: they do, see the position
    scenes entry at the end); the XY pad's fine byte (fractional X/Y) after
    a desk check of QLC+'s pad mapping.
- 2026-11-22, Stage 2 review follow-up (tests only). The single-axis
  gate of `export_aim_wire` (`pan_and_tilt`, the arbiter's "both pan
  and tilt channels" condition) had no test: with it removed every
  test still passed. A mode with only pan or only tilt gets no
  hardware pass natively, so the node receives the Live pool's solver
  aim unconverted, inverted head or not; the export must do the same.
  Closed in `TestStaticAimWireParity`:
  `test_single_axis_mode_exports_the_unconverted_aim` (pan-only and
  tilt-only modes, fine and coarse-only, on converted inverted heads:
  the position scenes equal the wire) and
  `test_single_axis_first_fixture_pad_preset_is_unconverted`. The XY
  pad only exists when some fixture in the group has both axes, so
  its `pan_and_tilt` argument matters only when the group's FIRST
  fixture (the one the pad aims for) is single-axis; the test builds
  that mixed group (`_StaticAimRig(first_axes=...)`, `_yoke_def(axes=...)`)
  and checks the pad's coordinate on that fixture's axis against the
  wire. Mutations checked: the gate removed in `export_aim_wire`
  (6 failures), the scene caller passing `pan_and_tilt=True` (4), the
  pad caller passing `pan_and_tilt=True` (2). Export hashes and native
  output unchanged (no code change; no demo, reference or fixture file
  has a single-axis mover).
- 2026-11-22, Stage 3: no full-turn swings mid-figure (native output
  changes; the desk check above is still to run).
  - **The rule (`utils/pan_track`).** A block's figure is periodic in
    its cycle position `x = progress * total_cycles` (every shape in
    `effects.MOVEMENT_REGISTRY` repeats once per cycle and depends on
    the product only). The block's PAN TRACK samples the figure over one
    cycle (32 samples, bisected where the pan moves more than 30
    degrees, depth 6; a block shorter than a cycle samples the part it
    covers and is not cyclic; a `static` block is one sample), each
    sample converted as the wire does (`yoke.solver_wire_pan`: native's
    truncated byte, the fine byte the frame holds), and unwraps the
    principal pan into one curve. A jump still over 90 degrees after
    refinement is the beam passing the pan axis (a half turn) and its
    direction is free; the track searches those directions (up to 10)
    and the placement among the 360 degree aliases, in this order: the
    curve closes over a cycle (no net turn), the least travel outside
    the yoke, the smallest span, the middle nearest the yoke's centre.
    Every frame then takes the alias nearest the track at its own cycle
    position (`pan_alias`, inside `wire_pan_tilt` via `pan_reference`).
    The beam direction never changes, so a stale or approximate track
    can only cause a swing, never a wrong aim.
  - **Deterministic from the block.** Tracks are cached by content
    (`figure_key`: the figure's fields, the fixture's place and
    orientation from its primary group, the target's position, cycle
    coverage, ranges, posture and fine input), not by identity, so the
    export builds the same track from the same block, equal figures
    share one, and an edit during playback builds a new one.
  - **Native path.** `DMXManager` computes the reference wherever a
    movement block writes a converted mover (`_pan_reference`, through
    the new `_movement_phase` / `_movement_target_at`, a byte-identical
    split of `_movement_target`) and publishes `pan_references` per
    frame. The playback layers (`ShowsArtNetController`, which keeps
    the last frame's references for a paused show, and Auto's
    `AutoDMXController`) offer them through `pan_references()`; the
    arbiter's `merge_pan_references` gives each mover the reference of
    the layer whose claim WINS its pan channel, and `_hardware_frame`
    passes it to `apply_yoke_to_universe`.
  - **Export path.** `unified_sequence.movement_pan_reference` builds
    the track from the export's own solver positions
    (`movement_phase` / `movement_solver_at`, a split of
    `movement_solver_position`) through the same `utils/pan_track` code
    and passes it to `convert_solver_dmx`; `sample_movement_wire` and
    `build_blended_step` use it.
  - Design decisions:
    - **Producers without a block keep today's choice** (no reference,
      principal value): the Live POSITION pool and busk layer, the
      pause look, the preflight, and the export's static aims
      (`export_aim_wire`). A Live claim on top of a playing show clears
      the show's reference for that mover. No clear reason to change
      them: a static aim does not move, so it cannot swing mid-figure.
      Auto mode does get the references: it plays movement blocks
      through the same `DMXManager`, so it had the same swings.
    - **Crossfades** blend the two layers' references exactly like the
      solver pan (`blend_references`, the first layer's weight ignored
      as in D10). When the two blocks' tracks agree (the common case)
      the alias holds through the crossfade
      (`test_a_crossfade_between_agreeing_blocks_does_not_flip`). When
      their own choices are a turn apart along the blend (the
      `ramps_crossfade` fixture: two fixed aims whose blend passes the
      boundary, and the second block's own alias is the principal one)
      a full turn somewhere between the first block alone and the
      second alone is unavoidable while each block's choice comes from
      the block alone; it happens mid-crossfade, where the head is
      moving anyway, and the census reports it as "crossfade".
    - **The placement tie-break** (middle nearest centre) was measured
      against two alternatives on the native 50 ms grid: preferring a
      track whose ends lie in the principal window, and the least time
      outside it. Both put more full turns at block entries and exits
      (59 against 55 over `dj_edm` and `festival_mainstage`), so the
      simplest rule stays.
    - **The 3D visualizer is unchanged and stays truthful.** It reads
      the solver frame (mirror and local callback, never the hardware
      frame) and converts with `solver_to_gdtf_axes`; a pan a full turn
      away is the same pose, so the drawn mesh and beam are right.
      Only the motion between two frames (the swing the rig no longer
      makes) is not drawn, as before. Visual goldens unchanged.
    - **Half turns are not touched.** Where a figure passes near the pan
      axis the pan still swings about 180 degrees with the tilt
      unchanged (counts unchanged: 44, 32, 16, 82, 88, 148, 36, 81 in the
      census). The other way out, the tilt crossing zero with the pan
      turned half round (`pan +- 180`, `-tilt`), is the second alias of
      a yoke; using it is a separate change (open item), and it would
      also let the 24 remaining in-block full turns below fit.
  - **Measured.** Census (`scripts/yoke_parity_census.py`, which now
    also splits full turns by where the step pair lies: inside one
    block, in a crossfade, across a boundary): pan and tilt exact16 on
    every sample of every file as before; full turns inside a block 0
    in every file and mover except `festival_mainstage` Hero Spot 60, 24
    on both sides: the eight wall-mounted Side Tower heads, three circle
    blocks each, whose circle covers about 280 degrees of pan straddling
    the end of the 540 degree travel (both placements leave it, so the
    figure cannot stay in range with pan alone). `ramps_crossfade`
    keeps its 2 crossfade turns (above). Before: 244 in `SBD_touring`,
    8 + 7 in `band_midsize`, 5, 36 + 24, 47 + 0 + 30, 2 (all inside
    Sequences). Native frames on a 50 ms grid over every song of every
    demo show and rig, the reference and the fixtures (show playback,
    safe idle on): the solver frames (the visualizer feed) 0 changed;
    the wire frames 1969 of 416754 (`SBD_touring`), 186 of 476
    (`band_midsize`, `legacy_band_midsize` alike), 133 of 476
    (`club_band`), 413 of 476 (`dj_edm`), 547 of 1428
    (`festival_mainstage`), 14 of 401 (`ramps_crossfade`), the rest 0;
    only pan and pan fine bytes. Full-turn swings on that grid over the
    whole show: `SBD_touring` 249 to 0, `band_midsize` 18 to 0,
    `club_band` 5 to 0, `dj_edm` 60 to 18 (12 where a block ends and
    the head returns to the idle centre, 6 between two blocks),
    `festival_mainstage` 97 to 37 (21 the Side Tower circles, the rest
    at block starts, ends and boundaries), `ramps_crossfade` 2 to 2. A
    swing at a block's start or end is what remains of a figure that
    crosses the boundary once: one of its ends must sit on the
    non-principal alias, and the neighbour (the idle centre, another
    block) is not known from the block. Cost: under 1 ms per track
    (built once per figure), 0.2 ms per frame on `festival_mainstage`.
  - Export hashes: the rigs unchanged; changed `band_midsize`,
    `club_band`, `dj_edm`, `festival_mainstage`, `SBD_touring`,
    `legacy_band_midsize` and `ramps_crossfade` (counts in the
    CHANGELOG), only pan and pan fine values inside Sequences (every
    byte outside the Sequences compared identical; `theatre_static`
    byte-identical).
  - Tests: `tests/unit/test_pan_track.py` (the alias choice, the track
    over the boundary, free half turns closing the cycle, short blocks,
    the cache, the arbiter's merge of references by pan claim, and real
    playback through `ShowsArtNetController` and the arbiter: no full
    turn inside a sweep, the same beam as the principal conversion, the
    mirror untouched, a paused show re-sending its reference, a Live
    claim on top keeping the principal value), `TestPanAliasPerBlock`
    in `tests/unit/test_export_live_parity.py` (export equals the wire
    and neither side turns inside a sweep, five figures on the
    boundary, a crossfade between agreeing blocks; all but the premise
    check fail on the Stage 2 code), and the context split in
    `tests/unit/test_yoke_parity_census.py`. The existing parity rigs
    (`_WireRig.wire`) now pass the playback frame's references, as the
    arbiter does.
  - Open items: the desk check above; the tilt-flip alias for figures
    that cannot fit with pan alone and for the half turns.
- 2026-11-22, Stage 3 review follow-up (tests only). Three gaps found
  by mutation, each now pinned in `tests/unit/test_pan_track.py`:
  `AutoDMXController.pan_references` had no test (stubbed to `{}`,
  Auto movers went back to the principal value and every test still
  passed), now `TestAutoKeepsTheAlias` (an Auto controller on the
  arbiter plays a sweep over the boundary with no full turn; a stopped
  controller hands no reference); the content fields of `figure_key`
  (the cache key that makes an edit during playback build a new
  track) were unpinned, now `TestFigureKey` changes every figure
  field, the spot and plane positions, the fixture's place, its own
  and its primary group's height and orientation, its place in the
  lane, the cycle coverage and the wire parameters one at a time and
  requires a new key; and the first choice criterion of
  `build_pan_track` (a closed curve over a cycle) was masked by the
  others in `test_free_half_turns_close_the_cycle`, now
  `test_a_closed_curve_beats_an_equally_compact_open_one` (a figure
  whose free jump leaves a net turn the short way and closes the
  cycle the long way, both spanning 400 degrees, so only the net turn
  criterion decides). Mutations checked: the controller returning
  `{}` (1 failure), `block.pan` and `block.tilt` dropped from the key
  (2), the spot coordinates dropped (2), `net_turns` forced to 0 (1).
  Export hashes and native output unchanged (no code change).
- 2026-11-22, Stage 4: 16-bit solver output in native (native output
  changes).
  - **The change.** `utils/yoke.solver_dmx16(v)` is the split: the
    solver value clamped to 0..255, `int(v * 256)`, so the coarse byte
    is `int(v)` (what `_write_movement` wrote before) and the fine byte
    the fraction in 1/256 of a step. `DMXManager._write_movement` writes
    both, the fine byte on every fine channel the mode has, after the
    speed limiter (which keeps stepping the float). The export calls the
    same function: `convert_solver_dmx(fixture, pan, tilt, ranges,
    fine_channels=(pan has fine, tilt has fine), pan_reference)` splits
    the float and hands both bytes to `wire_pan_tilt`, and a fixture the
    arbiter does not rewrite returns native's own bytes, fine included.
    `solver_wire_pan` (the pan track's sample) splits the same way, and
    the track's cache key carries the fine-channel flags instead of the
    fine byte.
  - Design decisions:
    - **The split keeps the coarse byte.** `v * 256` (truncated) leaves
      every coarse byte of the internal frame as it was; only fine
      bytes change there (measured: 0 coarse changes in the internal
      frames below). The other candidate, the 16-bit encode of the
      solver's own degrees (`pan_tilt_to_dmx16` of `(v - 127) / 127 *
      half range`, the Live pool's convention), would also move coarse
      bytes and correct a separate, pre-existing difference between the
      8-bit solver convention (127 is the centre) and the 16-bit decode
      the arbiter and the 3D view use (32767.5 is the centre, so byte
      127 reads about one step low). That is a change of convention, not
      of precision, and is left as an open item.
    - **Every mover with fine channels**, converted or not: the node
      gets the fine byte either way, so the export writes it either way
      (it wrote no fine channel for an unconverted mover before; native
      then sent the idle 127 under it). A mode without the fine channel
      is untouched (`SBD_touring`).
    - **The safe idle byte stays** for movers no block moves (and the
      visible state); a movement overwrites both bytes, so
      `emit_safe_idle` no longer changes a movement frame and the Live
      engine's managers write the same bytes as show playback. The
      Live shapes therefore claim the fine channels now (they claimed
      coarse only, so a show underneath leaked its fine byte into
      them); `test_live_engine` follows.
    - **Crossfades on fine-channel modes stay sampled**, unconverted
      movers included: the fine byte now carries the blend's fraction,
      and the `hold_keys` guard of Stage 1 keeps the run from becoming a
      QLC+ fade that could not follow it. The D3 test of a static
      crossfade collapsing to one fade now runs on a coarse-only mode
      (`coarse_mover_rig`), and a new case pins the fine-channel
      behaviour.
  - **Consumers checked.** The 3D view and Render Video decode coarse
    plus fine (`visualizer/renderer/components.py`, `emitters.py`,
    the legacy `fixtures.py`): they now draw the sub-step pose, no code
    change. No visual golden renders a `DMXManager` frame (they build
    their DMX by hand): visual suite unchanged, 32 passed, 63 skipped,
    as before. The Live POSITION pool, the pause look and the
    preflight write their own 16-bit aims and are untouched; Auto mode
    plays through the same `DMXManager` and gets the 16-bit write.
  - **Measured** (scratch `native_frames4.py`, `s4_cmp.py`,
    `s4_chandiff2.py`). Native instants on a 50 ms grid over every song
    of every demo show, the reference and the fixtures, show playback
    (safe idle on) and the Live engine's managers (off), internal frame
    and wire: `SBD_touring` and `theatre_static` 0 changed; show
    playback `band_midsize` and `legacy_band_midsize` 325 of 476,
    `club_band` 325 of 476, `dj_edm` 475 of 476, `festival_mainstage`
    475 of 476, `ramps_crossfade` 320 of 401 (Live managers: 320, 317,
    466, 470 and 34; there the old fine byte was 0, so whole-step
    values are unchanged). Internal frames: fine bytes only. Wire: pan,
    tilt and fine bytes only (coarse changes in 296, 230, 376, 451 and
    136 of those instants). Full-turn swings on that grid (show
    playback): `dj_edm` 18 to 20 and `festival_mainstage` 37 to 39,
    all at a hand-over from one block to the next (the Stage 3
    category whose neighbour the block cannot know; the value at the
    boundary moved by a fraction of a step, tipping which alias the
    end or start sits on), in-block counts unchanged. Census
    (`scripts/yoke_parity_census.py`): pan and tilt exact16 at every
    sample of every file and mover, mean and max error 0; sample
    counts grow slightly (more steps stay sampled), half turns
    unchanged except `dj_edm` MagicBlade R 82 to 88 on both sides, on
    the same steps. Export hashes: the rigs, `SBD_touring` and
    `theatre_static` unchanged; changed `band_midsize`, `club_band`,
    `dj_edm`, `festival_mainstage`, `legacy_band_midsize` and
    `ramps_crossfade`, only pan, tilt and their fine values inside
    Sequences (every byte outside the Sequences identical; counts in
    the CHANGELOG).
  - Tests: `tests/unit/test_movement_16bit.py` (the split; native
    fractional and whole-step aims in show playback and the Live
    engine's managers; an idle mover keeps the idle bytes; a figure
    moves the fine bytes; a coarse-only mode unchanged; the speed
    limiter on the float), `TestSolver16BitParity` in
    `tests/unit/test_export_live_parity.py` (unconverted movers export
    native's fine bytes for every shape and a crossfade, collapsed or
    not; the wire carries the fraction; a converted wire resolves a
    quarter step) and
    `test_movement_crossfade_with_fine_channels_stays_sampled`. Run on
    the Stage 3 code (with only `solver_dmx16` added so the modules
    import), every native and parity case fails except the coarse-only
    and idle guards (20 failures).
    `tests/unit/test_export_movement_yoke.py` and `test_live_engine.py`
    follow the new bytes.
  - Open items: (1) whole-step aims. The solver's own aim at a spot,
    point or plane is truncated to a whole byte upstream
    (`pan_tilt_to_dmx` in `_point_center`, the spot and plane paths,
    and the export's `export_solver_aim_dmx`), so a static target aim
    gets fine 0 and lands up to a step below the solved angle, where the
    idle 127 used to put it near the middle of that step. Carrying the
    aim as a float would give target aims the full precision too, but
    moves coarse bytes of every target-aimed figure (coarse-only modes
    included), so it is its own change. (2) The 8-bit/16-bit centre
    convention above. (3) The desk check of Stage 3 now also covers
    Stage 4 (same bench, same blocks).
- 2026-11-23, Stage 4 review follow-up (native output and export
  change). Two verified findings.
  - **Whole-step target aims (open item 1 above, closed).** The solver
    aim at a spot, point or plane was cut to a whole byte upstream
    (`pan_tilt_to_dmx` in `_point_center`, the spot and plane paths, and
    the export's `export_solver_aim_dmx`), so after Stage 4 every static
    target aim and every plane figure (every Live tab shape included)
    wrote fine 0: the plane figures gained no sub-step precision and lost
    the half-step centring the idle 127 used to give. The CHANGELOG's
    "under 0.01 degree" claim was therefore false for them. Fix:
    `utils/yoke.solver_aim_dmx` returns the aim unrounded on an axis whose
    mode has the fine channel and `pan_tilt_to_dmx`'s whole byte on an
    axis without one; native (`DMXManager._solver_aim`, from the fixture
    map's fine channels) and the export (`export_solver_aim_dmx(...,
    fine_channels=)`, threaded through `movement_solver_at` /
    `movement_solver_position` as `fine`, from `_wire_fine`) call it.
  - Design decisions:
    - **Per axis, only where the fine channel exists.** `int()` of the
      unrounded value is exactly `pan_tilt_to_dmx`'s byte, so a static
      aim and a plane figure keep every coarse byte and only gain the
      fine one; a coarse-only axis keeps the whole byte, so a coarse-only
      mode is byte-identical (`SBD_touring`, 0 native frames and the
      export unchanged). A figure around a spot or point centre on a
      fine-channel mode now runs around the unrounded centre and can
      land on another coarse byte: that is the precision Stage 4 is for,
      measured below. This is not the Stage 4 open item's "carry the aim
      as a float" with coarse-only modes moving, which stays out.
    - **A block's own whole-number pan or tilt keeps fine 0.** That is
      the value the operator set, so it is exact; the idle 127 under it
      was the error.
    - **The centre convention (open item 2) stays open.** Measured on a
      540 degree head over 100000 random angles, error of the wire's
      16-bit decode against the solved angle: idle 127 under a whole byte
      2.16 degrees mean (5.27 max), Stage 4's fine 0 3.16 (6.32), the
      unrounded aim 2.11 (4.22); against the solver's own convention the
      unrounded aim is 0.004 degree mean (0.008 max). What remains is the
      127 versus 32767.5 difference, a change of convention for the user
      to decide.
  - **Per-axis fine flags (test gap).** No rig had a fine channel on one
    axis only, so swapping the order in `_wire_fine` passed every test.
    `test_a_fine_channel_on_one_axis_exports_on_that_axis`
    (`TestSolver16BitParity`; `_yoke_def(fine_axes=)`, `_WireRig(fine_axes=)`)
    plays a pan-fine-only and a tilt-fine-only mode, converted and not, a
    static block and a spot-aimed circle, and requires the export to
    equal the wire; with the order swapped it fails (4 of 4).
  - Measured against the Stage 4 commit (`d4b1423`): native instants on
    the 50 ms grid (show playback and the Live managers alike):
    `band_midsize` and `legacy_band_midsize` 325 of 476, `club_band` 325
    of 476, `dj_edm` 475 of 476, `festival_mainstage` 475 of 476;
    `SBD_touring`, `theatre_static` and `ramps_crossfade` 0 (its movers
    aim at manual values). Internal frames now move coarse bytes too
    (245, 259, 436 and 470 of those instants), only pan and tilt
    channels. Full-turn swings on the grid (show playback): `dj_edm` 20
    to 16 (all hand-overs), `festival_mainstage` 39 to 43 (hand-overs 18
    to 19, the Side Tower circles 21 to 24: the same moments, one more of
    the four heads crossing inside the 50 ms); the census still counts
    24 in-block full turns there on both sides. Census: pan and tilt
    exact16 at every sample of every file and mover; sample counts
    unchanged; half turns unchanged except `dj_edm` MagicBlade R 88 back
    to 82 (its Stage 3 count) on both sides. Export hashes: the rigs,
    `SBD_touring`, `theatre_static` and `ramps_crossfade` unchanged;
    changed `band_midsize` (12 effects, 740 steps, 4271 values: 1057
    pan/tilt plus 3214 fine), `club_band` (7, 393, 1679: 616 plus 1063),
    `dj_edm` (14, 920, 15005: 5488 plus 9517), `festival_mainstage` (42,
    2776, 51384: 16892 plus 34492), `legacy_band_midsize` like
    `band_midsize`; step totals unchanged; every byte outside the
    Sequences identical. The CHANGELOG entry now gives the counts
    against Stage 3 (the net change of Stage 4).
  - Tests: `TestTargetAimPrecision` in
    `tests/unit/test_export_live_parity.py` (a static spot aim keeps the
    8-bit coarse byte and carries the fraction, exported alike; a plane
    figure moves the fine bytes, converted and not, exported alike; a
    coarse-only axis keeps the whole byte). On the Stage 4 code, 3 of
    its 4 cases fail (the coarse-only guard passes).
    `test_live_engine.py::test_busk_position_claim_suppressed_for_covered_groups`
    pinned the fine 0 of a Live plane shape and now requires the
    unrounded aim's fraction.
- 2026-11-23, decisions after the stages (user).
  - **The tilt-flip alias is approved** (the second yoke position: pan
    turned half round, tilt mirrored), as the next step of Stage 3: it
    should remove the in-block full turns of the `festival_mainstage`
    Side Tower circles and the half-turn swings. Native output changes
    again, so it joins the same Hero Spot 60 desk check. Not started.
  - **Centre convention and the exported position scenes:** explained,
    still open. (Both approved later that day: the centre convention
    and the position scenes entries below.)
  - **Movement dialog "Fine Adjustment" fields removed.** They wrote
    `MovementBlock.pan_fine` / `tilt_fine`, which no output path reads.
    The Pan and Tilt fields carry two decimals instead (the fraction
    reaches the fine channel since Stage 4), and the slider no longer
    truncates a typed fraction. The model fields stay so old files
    round-trip. Tests: `tests/unit/test_movement_dialog_position.py`.
- 2026-11-23, centre convention (approved by the user 2026-11-23; native
  output and export change).
  - **The difference.** The solver's aims were encoded with
    `pan_tilt_to_dmx`'s convention, `127 + n * 127` (centre 127, travel
    0..254), and `solver_aim_dmx`'s unrounded version of it, while the
    wire (the arbiter's `_decode16`), the 3D view and the Live POSITION
    pool (`pan_tilt_to_dmx16`) use the standard `(coarse * 256 + fine) /
    65535` over the full travel (centre 32767.5, about 127.998 in 8-bit
    units). A solved aim therefore landed 0 degrees (at DMX 0) to about
    4.2 degrees (at the top end) short on a 540 degree pan.
  - **The fix: one mapping.** `utils/orientation.pan_tilt_fraction`
    turns an angle into a fraction of the travel, `deg / range + 0.5`
    (inverted and clamped as before). Every encoder scales it:
    `pan_tilt_to_dmx16` to 0..65535 (bit-identical arithmetic, so the
    Live pool, the preflight and the export's static aims are
    unchanged), `pan_tilt_to_dmx` to the coarse byte, and
    `utils/yoke.solver_aim_dmx` to solver DMX units. The inverse,
    `orientation.dmx_to_degrees` (`(v * 256 / 65535 - 0.5) * range`), is
    what `movement_migration.solver_dmx_to_degrees` now uses to trace a
    manual block's beam. Native (`DMXManager._solver_aim`) and the export
    (`export_solver_aim_dmx`) both call `solver_aim_dmx`, so they stay
    byte-identical with no forked arithmetic.
  - Design decisions:
    - **Fine axis: the 16-bit encode divided by 256.** `solver_aim_dmx`
      returns `(coarse * 256 + fine) / 256` of `pan_tilt_to_dmx16`, so
      `solver_dmx16` of it writes exactly that encode (division by 256 is
      exact in floating point) and a static target aim on a timeline
      block sends the same bytes as the Live POSITION pool aimed at the
      same point. Rounding (not truncating `fraction * 65535`) halves
      the error, 0.004 instead of 0.008 degree on a 540 degree pan.
    - **Coarse-only axis: the byte the decode puts nearest the angle**,
      `min(255, round(fraction * 65535 / 256))`, centre 128. The other
      candidate, the 8-bit standard `round(fraction * 255)`, assumes a
      decode `coarse / 255`, but every consumer here (the arbiter, the 3D
      view, the wire's 16-bit re-encode) reads a byte without a fine
      channel as `coarse * 256 / 65535`; under that decode the standard
      byte is up to 3.1 degrees off (540 degree pan) against 1.05 for
      the chosen one. It is also the 16-bit encode's nearest coarse step,
      so a head with and without fine channels agrees within half a step.
    - **Raw DMX keeps its meaning.** A manual block's pan and tilt, the
      shape amplitudes (offsets in DMX units), the block limits and
      `solver_dmx16` are untouched: a manual 127 is still coarse 127,
      fine 0, and still reads a whole step below centre (127.998) on the
      wire, as it always did there. New blocks still default to 127.5 (the dialog,
      the lane widgets, the pause show); making 128 the default is a UI
      question, left open.
    - **Parks stay 127.** The safe idle (`SAFE_IDLE_PAN_TILT`, coarse and
      fine) and the arbiter's visible-floor centre are a park position,
      not an aim: 127/127 (coarse/fine) is about 1.06 degree off centre
      on a 540 degree pan, 127 alone (no fine channel) about 2.1.
      Changing them would move every idle frame of every mover; left as
      is.
    - **The top of the travel.** `solver_dmx16` and the block limits
      clamp at 255.0, so the top 255 of 65535 16-bit values (2.1 degrees
      of a 540 degree pan) cannot be reached by a movement block, before
      and after. Opening it would change the meaning of the limits (a
      `pan_max` of 255 would have to mean 65535); left open.
  - **Measured** (scratch `measure.py`, 200000 random angles per range,
    error of the wire's 16-bit decode against the solved angle, below the
    top 1/256 of the travel; full travel in brackets). 540 degree pan,
    fine channel: 2.10 mean / 4.20 max before, 0.0021 / 0.0041 after
    (top step included: 0.0063 / 2.10). Coarse only: 3.15 / 6.30 before,
    0.53 / 1.05 after (the standard `round(f * 255)` would give 1.14 /
    3.13). 270 degree tilt: fine 1.05 / 2.10 before, 0.0010 / 0.0021
    after; coarse 1.58 / 3.14 before, 0.26 / 0.53 after.
  - **Native frames** (`native_frames4.py`, 50 ms grid over every song of
    every demo show, the reference and the fixtures; show playback and
    the Live engine's managers alike, internal and wire alike):
    `band_midsize` and `legacy_band_midsize` 325 of 476 instants,
    `club_band` 325 of 476, `dj_edm` 475 of 476, `festival_mainstage`
    475 of 476, `SBD_touring` 2681 of 69459 (its coarse-only Hero Spot
    60: the whole byte now rounds to the decode); `theatre_static` and
    `ramps_crossfade` 0 (manual values only). Every changed instant moves
    coarse bytes; only pan, tilt and their fine channels change, every
    other channel identical. The 3D view decodes these frames with the
    standard decode, so an aimed beam now lands on its target within
    0.004 degree on a fine-channel mode (it was up to 4.2 degrees off).
    No visual golden renders a `DMXManager` frame: pixels unchanged.
    Full-turn swings on the grid (show playback): `dj_edm` 16 to 16 (all
    hand-overs; the Live managers 4 to 2), `festival_mainstage` 43 to 46
    (inside the Side Tower circles 24 to 24, hand-overs 19 to 22: three
    Back Beam Truss heads at 13.75 s and 18.75 s where one was, and one
    more Side Tower R head at 10 s), `ramps_crossfade` 2 to 2.
  - **Census** (`scripts/yoke_parity_census.py`): identical to the
    baseline taken at the previous commit: pan and tilt exact and
    exact16 at every sample of every file and mover, sample counts
    unchanged, full turns 0 everywhere except the 24 in-block Side Tower
    turns of `festival_mainstage` on both sides, half turns unchanged
    (44, 32, 16, 82, 88, 148, 36, 81), every swing on the same step on
    both sides.
  - Export hashes: the rigs, `theatre_static` and `ramps_crossfade`
    unchanged; changed `band_midsize` (12 of 45 effects, 740 steps, 6576
    values), `club_band` (7, 393, 2250), `dj_edm` (14, 920, 20078),
    `festival_mainstage` (42, 2776, 66191), `SBD_touring` (11 of 846, 11
    steps, 22 values: pan and tilt only), `legacy_band_midsize` like
    `band_midsize`; step totals unchanged; only pan, tilt and their fine
    values inside Sequences; every byte outside the Sequences identical
    (counts per channel in the CHANGELOG).
  - Tests: `TestAimingThroughTheWire` in `tests/unit/test_orientation.py`
    (a static spot aim played through `DMXManager`: the 3D view's
    `MovementComponent` decode of the frame lands the beam on the target
    within 0.01 degree on a fine-channel mode and within half a coarse
    step without; the arbiter's wire for a converted yoke is the solved
    aim on the real yoke's axes within 0.01 degree; the export's solver
    aim converts to the same wire bytes). `TestPanTiltToDmx` (centre 128,
    the ends 0 and 255, every random angle within half a step of the
    decode) and `test_one_mapping_for_8_and_16_bits` in the same file,
    `TestTargetAimPrecision` in `tests/unit/test_export_live_parity.py`
    (the static aim's wire is exactly `pan_tilt_to_dmx16`),
    `test_dmx_degree_decode_matches_the_wire` in
    `tests/unit/test_movement_migration.py`. On the previous code 12
    cases fail (every landing case; the export parity case passes, it is
    a guard). Followed: `test_live_engine.py` (the plane shape's coarse
    bytes come from the 16-bit aim) and the migration tests whose manual
    block sat at 127 (now 128: with the true decode 127 tilts a whole step
    up and the hanging beam at tilt 0 missed the stage).
  - Open items: the Hero Spot 60 desk check of Stage 3 now covers this
    too (Test F: the beam on the mark, as the 3D view draws it); the
    default 127.5 of new blocks and the parks at 127 (above); the unreachable top 1/256 of the travel; the wire's 16-bit
    re-encode for a coarse-only converted head still truncated to the
    coarse byte (fixed by the review entry below).
- 2026-11-23, centre convention review (native output and export change,
  `demos/reference/SBD_touring.yaml` only).
  - **Found.** The wire's conversion (`utils/yoke.wire_pan_tilt`, the
    arbiter's hardware pass and the export alike) re-encoded the
    converted angle as `pan_tilt_to_dmx16`'s coarse byte, a truncation,
    on an axis without a fine channel too. Every resolved mover is
    converted, so the centre convention's coarse-only rule (the byte the
    decode puts nearest the angle) never reached a node: measured on the
    real yoke's axes over random aims (scratch `rev/conv_coarse.py`, 540
    degree pan, 270 degree tilt, tilt inside the travel), 1.25 degree
    mean, 3.16 max, worse at the maximum than the `round(f * 255)` rule
    the convention rejected. The convention's coarse-only figures (0.53 /
    1.05) hold only for a head the arbiter does not convert. Also
    corrected above: a manual 127 reads a whole step (not half a step)
    below the decode's centre, and the 127/127 park sits about 1.06
    degree (not 0.5) off centre on a 540 degree pan.
  - **Fix.** `wire_pan_tilt` encodes an axis whose fine is None with
    `pan_tilt_to_dmx` (the one mapping's nearest whole byte); axes with
    a fine channel keep the 16-bit encode. One shared function, so
    native and the export stay byte-identical. Through the wire: 0.82
    mean, 1.76 max (flipped and not alike); fine-channel modes
    unchanged (0.004 / 0.008 through both quantisations). Inversion is
    untouched (a coarse-only invert stays `255 - c`).
  - **Native frames** (`native_frames4.py`, 50 ms grid, against the
    centre convention commit): only `SBD_touring` changes, only its wire
    frames (internal frames identical), every changed byte a coarse pan
    or tilt one value up: 69459 of 69459 instants of show playback (the
    safe idle's wire bytes move, 169 to 170 pan and 5 to 6 tilt on that
    rig, so every frame) and 18050 of 69459 for the Live managers.
    Every other file 0. Full-turn swings unchanged (`dj_edm` 16,
    `festival_mainstage` 46, `ramps_crossfade` 2).
  - **Census:** pan and tilt exact and exact16 at every sample of every
    file and mover; only the `SBD_touring` Hero Spot 60 sample count
    moves, 17134 to 17165 (its Sequences gained steps); full and half
    turns unchanged everywhere (0 and 0 there).
  - **Export hashes:** the demo rigs, the demo shows,
    `legacy_band_midsize` and `ramps_crossfade` unchanged; changed
    `SBD_touring` (56 of 846 effects, 17165 steps, 29749 values: 17165
    pan, 12584 tilt, each one up; steps 77325 to 77356) plus its 4
    movement position scenes and 4 XY pad presets (pan and tilt one up,
    the Live POSITION pool's wire for the same marks).
  - Tests: `tests/unit/test_yoke.py::TestApplyYokeToUniverse::test_a_coarse_only_axis_gets_the_nearest_byte`
    (500 random coarse bytes through the arbiter's pass: within half a
    step of the converted angle) and
    `TestAimingThroughTheWire::test_a_coarse_only_node_gets_the_nearest_byte`
    in `tests/unit/test_orientation.py` (static spot aims through
    `DMXManager` and the arbiter), both failing on the previous code;
    `test_the_export_aims_like_the_node` now runs coarse-only too (a
    guard, passes on both).
  - Open: the Live POSITION pool and the preflight still write
    `pan_tilt_to_dmx16`'s truncated coarse byte as the SOLVER byte of a
    coarse-only head (the wire then rounds the conversion of it), so a
    pool aim and a timeline aim at the same mark can differ by one solver
    step on such a head; the Hero Spot 60 desk check now also covers the
    moved idle park of the coarse-only mode.
- 2026-11-23, the tilt-flip alias (approved by the user 2026-11-23, the
  Stage 3 open item; native output and export change).
  - **The alias.** A yoke reaches the beam `(pan, tilt)` on the real
    yoke's axes also as `(pan +- 180, -tilt)`: on the hanging chain
    `Rx(180) Rz(p) Rx(t) (-Z)` with `p + 180, -t` is the same vector
    (and the bench-calibrated negation of both keeps it). The principal
    pose (`solver_to_gdtf_axes`) always has the tilt on one side, so a
    figure through the pan axis swung the pan half round there, and a
    figure wider than the pan travel allowed with whole turns could not
    fit.
  - **The change (`utils/pan_track`).** A block's track samples the
    principal POSE (pan and tilt, `yoke.solver_wire_pose`, which
    replaces `solver_wire_pan`) and each free jump (the beam passing the
    axis) has three options: the short way, the long way (both a half
    turn kept), or the tilt flip (the pan carries on, the tilt crosses
    zero). The placement steps by 180 degrees, an odd step being the
    whole curve in the flipped pose. The track stores the flipped
    segments' tilt mirrored (`PanTrack.vs`); a reference is a
    `YokeReference(pan, tilt)`. Every frame (`wire_pan_tilt`, the
    arbiter's pass and the export alike) takes the pose nearest the
    reference over both axes among the whole-turn pans and the flipped
    poses inside the pan travel (`yoke_alias`; a pose outside the tilt
    travel only when none fits; ties to the unflipped pose, then to the
    centre). A bare number reference keeps the old pan-only choice
    (`pan_alias`). Native (`DMXManager._pan_reference` ->
    `pan_references` -> the arbiter's `merge_pan_references` ->
    `apply_yoke_to_universe`) and the export (`movement_pan_reference`
    -> `convert_solver_dmx`) call the same functions, so parity stays
    exact16. Crossfades blend both components of the two references
    (`blend_references`).
  - **Choice order** (`build_pan_track`): a closed cycle (net turn in
    half turns), the least pan travel outside the yoke, the fewest half
    turns kept; then, ranked only for options that use the flipped pose
    (an unflipped option scores 0 there, so a figure that fits unflipped
    keeps its Stage 3 track and a static block never flips): the fewest
    block ends whose pan lies beyond -180..180, the fewest ends in a pose
    other than the principal one, the middle nearest the centre; then
    the least of the cycle flipped, the span, the middle as before. The
    block's ends are its start and where it stops (the end of the
    covered part, or `total_cycles` modulo 1 for a cyclic block), so the
    cache key (`figure_key`) now carries that fraction for whole-cycle
    blocks (it carried only "cycle").
  - **Design decisions.**
    - **A flip only where the tilt crosses zero** (`FLIP_TILT_DEGREES`,
      the two samples' tilts together at most 90 degrees from 0). A
      head with more than 360 degrees of tilt (MagicBlade R, 540) also
      passes the FAR end of the axis (tilt near 180), where the mirrored
      tilt would swing almost a full turn; the continuous pose there is
      the tilt's own full-turn alias (`tilt - 360`), which this change
      does not add. Those passes stay half turns (42 in-block, all
      MagicBlade R): open item.
    - **Hand-overs measured, ordering chosen on them.** Native 50 ms
      grid over every demo show, the reference and the fixtures
      (scratch `nat_swings.py`, show playback; `legacy_band_midsize`
      counted once), swings by context (inside one block / crossfade /
      hand-over to another block or the idle park), before -> after:
      in-block full 24 -> 0, in-block half 527 -> 42, crossfade full 2
      -> 2, hand-over full 38 -> 40, hand-over half 234 -> 253. The
      candidates measured (same files): halves first and then the least
      flipped time (in-block half 42, hand-over full 55 / half 242);
      the ends before the half turns (in-block half 290, hand-over 40 /
      239, so most half turns stay); the end and centring criteria for
      every option, flipped or not (hand-over full 22, half 234 over all
      files, but it re-poses figures that fit unflipped: the reference
      project, which had no swing at all, got 5 full and 17 half
      hand-over turns, and its exports change). The chosen order keeps
      every file that needs no flip byte-identical and removes every
      in-block swing it can; it trades them for 2 more full and 19 more
      half turns at hand-overs. Per file and mover (hand-over full / half
      before -> after): `festival_mainstage` Hero Spot 60 16/59 -> 8/63,
      MAC Aura 0/44 -> 7/49, MagicBlade R 6/71 -> 11/71; `dj_edm` MAC
      Aura 2/5 -> 2/5, MagicBlade R 14/19 -> 12/35; `band_midsize` Hero
      22 -> 18 half, MAC 2 -> 2; `club_band` 10 -> 8 half;
      `ramps_crossfade` unchanged (its 2 crossfade full turns and 2
      hand-over half turns). The new full hand-overs are figures that
      cannot keep the principal pose at their start without a half turn
      inside (a 0.375-cycle circle whose pan with the flip spans 288
      degrees, so it starts on the flipped side): the hand-over is
      paid once per block edge, the in-block swing once or twice per
      cycle. A choice that knows the neighbour (the previous block's
      end pose) could avoid some of them, but the track would then
      depend on the neighbour, which neither side's cache does today:
      open item. Whole-show full turns of `native_frames4.py` (every
      grid instant): `festival_mainstage` 46 -> 26, `dj_edm` 16 -> 14,
      `ramps_crossfade` 2 -> 2.
    - **Producers without a block keep the principal pose** (Live,
      pause look, preflight, the export's static aims); a static block
      never flips (one sample, no free jump; the unflipped option always
      wins).
    - **Pan travel under 360 degrees keeps no reference** (as before).
      The flip could reach pans such a head now clamps, but the 3D
      view's GDTF chassis (`gdtf_mesh_chassis`) clamps the principal
      pose too, so the two would part; left as an open item.
    - **The 3D view stays truthful.** It reads the solver frame (the
      mirror and the local callback), which the alias never touches, and
      draws the principal pose; a flipped pose is the same beam
      (`test_every_alias_is_the_same_beam` checks it through the chain
      formula of `solver_to_gdtf_axes` for 200 random aims,
      `TestPlaybackFlipsTheTilt::test_same_beam_as_the_principal_conversion`
      on real playback frames). The tilt clamp is symmetric, so a clamped
      principal pose and its flipped pose are the same clamped beam.
      Only the yoke angle the 3D view draws differs from the rig's while
      a block holds the flipped pose (the Test H note above). Visual
      goldens unchanged.
    - **Cost.** Up to 3 options per free jump, `MAX_FREE_JUMPS` 7 (was 10
      with 2): measured on the demos 0.7 to 1.0 ms mean, 16 ms max per
      track (built once per figure); a synthetic figure crossing the
      axis 16 times per cycle takes 57 ms, once, at its block's start.
  - **Measured.** Native frames (`native_frames4.py`, against the
    previous commit): `band_midsize`, `club_band`, `dj_edm`,
    `festival_mainstage` and `legacy_band_midsize` 275 of 476 instants
    each on the wire (the figure blocks from 10 s to 23.75 s), show
    playback and the Live managers alike, only pan, tilt and their fine
    bytes; internal frames (the visualizer feed) 0 changed everywhere;
    `SBD_touring`, `theatre_static`, `ramps_crossfade` and the rigs 0.
    Census (`scripts/yoke_parity_census.py`, which now also splits half
    turns by context): pan and tilt exact and exact16 at every sample of
    every file and mover, sample counts unchanged; full turns 0
    everywhere except the 2 `ramps_crossfade` crossfade turns (the 24
    in-block Side Tower turns are gone); half turns in-block 44, 32, 16,
    82, 88, 148, 36, 81 -> 0, 0, 0, 18, 0, 24, 0, 0 (`band_midsize` MAC
    and Hero, `club_band`, `dj_edm` MagicBlade R and MAC,
    `festival_mainstage` MagicBlade R, MAC and Hero), every swing on the
    same step on both sides.
  - **Export hashes:** the rigs, `theatre_static`, `SBD_touring` and
    `ramps_crossfade` unchanged; changed `band_midsize` (10 of 45
    effects, 408 steps, 3264 values), `club_band` (5 of 28, 333, 1332),
    `dj_edm` (10 of 33, 442, 8248), `festival_mainstage` (30 of 61,
    1585, 27090), `legacy_band_midsize` like `band_midsize`; step totals
    unchanged; only pan, tilt and their fine values inside Sequences;
    every byte outside the Sequences identical (per channel in the
    CHANGELOG).
  - **Tests:** `tests/unit/test_pan_track.py`: `TestYokeAlias` (the
    flipped pose nearest the reference, the whole-turn alias kept, the
    distance over both axes, the pan travel, no pose fitting, every
    alias the same beam), the flip cases of `TestBuildPanTrack` (a pass
    through the axis flips the tilt and every sample is a pose of the
    principal one; the unflipped part keeps the principal pose at the
    start; a pass near tilt 180 stays a half turn; a figure too wide for
    whole turns fits flipped; a figure that fits unflipped keeps its
    Stage 3 track), `TestPlaybackFlipsTheTilt` (real playback through
    `ShowsArtNetController` and the arbiter: no half turn inside the
    block, the tilt does flip, the same beam as the principal pose on
    every frame); `TestTiltFlipAlias` in
    `tests/unit/test_export_live_parity.py` (the premise; export equals
    the wire and neither side swings for a circle through the axis, on
    the envelope and lane paths, collapsed, and crossfading from a
    static). On the previous code every new case fails except the
    premise and the two parity guards (collapsed, crossfade); the
    existing track and cache tests follow the pose samples.
    `tests/unit/test_yoke_parity_census.py::test_half_turns_are_split_by_where_they_happen`
    pins the census's new split. Gates: unit 4519 passed, 22 skipped;
    e2e 62; visual (serial) 32 passed, 63 skipped, no golden touched.
  - **Open items:** the desk check (Test H above, with Tests E to G);
    the tilt's own full-turn alias for heads with more than 360 degrees
    of tilt (the 42 remaining MagicBlade R half turns); a hand-over
    aware choice (the neighbour's end pose); the flip for heads with
    under 360 degrees of pan, together with the 3D view's clamp.
- 2026-11-23, review of the tilt-flip alias (no output change).
  - **Finding: the hand-over numbers counted only the pan.** A block that
    ends (or starts) in the flipped pose hands over to a neighbour or the
    idle park in the principal pose, and the head then mirrors its tilt
    back across the pan axis. Where the two beams differ, the pan can
    move less than a half turn while the tilt jumps by 90 degrees or
    more in one frame: a swing the pan counts (native 50 ms grid and
    `scripts/yoke_parity_census.py` alike) could not see. Measured on
    the native 50 ms grid (the same files and contexts as the entry
    above, `legacy_band_midsize` counted once; scratch `nat_both.py`),
    tilt jumps of 90 degrees or more with the pan under 120, before ->
    after: in-block 0 -> 0, crossfade 0 -> 0, hand-over 30 -> 50
    (`band_midsize` Hero 0 -> 3, `club_band` Hero 0 -> 2, `dj_edm`
    MagicBlade R 22 -> 11, `festival_mainstage` Hero 0 -> 5 and MagicBlade
    R 8 -> 29). Every hand-over tilt jump of 90 degrees or more, with or
    without a pan swing: 36 -> 108. So the hand-over cost of the chosen
    order is 302 -> 343 swings in all (pan full and half plus tilt
    only), not 272 -> 293; the in-block gain (551 -> 42) still dominates,
    but the user's decision on the ordering (open item of the entry
    above) should weigh these numbers.
  - **Fix: the census counts tilt swings.** `FlipStats.tilt_by_context`
    counts, per context and side, a tilt jump of `TILT_SWING_DEGREES`
    (90) or more between consecutive steps while the pan stays under a
    half turn (a tilt swing with a pan swing is already counted there).
    On every demo, the reference and the fixtures it finds 0 in every
    context (its step pairs lie inside Sequences; the hand-overs to the
    idle park fall between Sequences, which only the native grid sees).
    Pan and tilt still exact and exact16 everywhere, every other census
    line unchanged. Tests:
    `tests/unit/test_yoke_parity_census.py::test_tilt_swings_without_a_pan_swing_are_counted`
    and `test_tilt_swings_come_from_the_wire_run` (both fail on the
    previous script).
  - **Checked, no defect found:** the flipped pose is the same beam on
    the chain formula (`Rz(180)` of `Rx(-t)(-Z)` equals `Rx(t)(-Z)`); the
    principal tilt is always on one side (`-acos`, -180..0), so the
    mirror is inside the travel exactly when the principal tilt is; every
    caller of the changed reference convention (arbiter, DMXManager,
    Auto, the shows controller, the export's envelope, lane and blended
    paths, the census) passes a `YokeReference`; a static block never
    flips; the export hashes and per-channel counts in the CHANGELOG
    match a re-export (sequence diff against the previous commit's
    exports); the census matches the implementer's run line for line.
  - **Open item added:** a hand-over aware choice (already open) should
    count the tilt swings as well as the pan turns.
- 2026-11-23, the exported position scenes are the Live POSITION pool's
  positions (approved by the user 2026-11-23, the Stage 2 open item;
  export only, native output unchanged).
  - **The change.** `generate_all_preset_functions` no longer exports
    five scenes per mover group at fixed points (`MOVEMENT_PRESETS_POS`:
    Center, Front, Up, Left, Right, whatever the stage size; removed).
    It exports one scene per position of the Live POSITION pool:
    `utils/position_presets.pool_positions(config)` (new) is the pool's
    list, (id, label) in the pool's order: the six geometry presets
    (`compute_presets`: Centre, Audience, Cross, Fan Out, Floor,
    Ceiling), the stage element presets (drum riser, keys, FOH, mic
    stand), then the spike marks (`config.spots` order, the spot name).
    `create_movement_preset_scene` takes the pool's position id and aims
    each fixture at `resolve_position_target(config, presets, id,
    fixture)`, the busk layer's own resolver, so a pattern (Cross, Fan
    Out, Floor, Ceiling) gives each head its own point; then
    `export_aim_wire` as before (`live_layer.aim_point_dmx16`, then
    `wire_pan_tilt`). The XY pad's Position presets carry the pool's id
    and aim the same way for the group's first fixture.
  - Design decisions:
    - **Names.** `preset_scenes_to_xml.export_positions(config)` turns
      the pool's displayed labels into scene labels: control characters
      become spaces (XML 1.0 forbids most of them; a line break breaks
      the QLC+ lists), whitespace collapses, an empty mark name becomes
      "Mark"; a mark whose name another position already carries
      (case-insensitive, e.g. a mark "Centre") gets " (Mark)", then a
      number while it still clashes. The labels are English: the pool's
      preset labels are untranslated constants, and these are QLC+
      strings. The scene is "<group> - <label>" as before; the VC reads
      the same list to map a scene back to its pool id, so the two
      builders cannot disagree.
    - **No fallback for an empty pool.** The pool cannot be empty for a
      group: `compute_presets` always returns the six geometry presets
      (stage dimensions have defaults), so every mover group gets at
      least six scenes. The old five fixed points are not kept: they
      were not something the app could recall, so keeping them would
      reintroduce export-only looks.
    - **Which groups.** The export keeps its own gate
      (`capabilities.has_movement`, pan/tilt channels in the definition).
      The pool's `group_has_movers` adds a fixture-type fallback for
      configs whose capabilities were never scanned; a group without
      pan/tilt channels has nothing to aim, so the export has no scene to
      write for it either.
    - **XY pad.** Format unchanged: a Position preset stores one 8-bit
      position for all the pad's fixtures, aimed for the group's first
      fixture (as before). For a pattern the other heads therefore get
      the first head's bytes from the pad, not their own; the scenes
      carry the per-fixture aims. Correction to the Stage 2 entry: the
      scenes have no VC buttons ("recalled from the VC's position
      buttons" was wrong). `generate_group_controls` collects the
      position buttons only to size the pad, so the pad presets are the
      VC's only way to the positions. Recalling the per-fixture scenes
      from the VC (Scene-type pad presets or a Positions button frame)
      needs QLC+'s pad semantics checked at a desk: open item.
    - **VC geometry.** The pad keeps its rule, 200 pixels plus 25 per
      Position preset (one row per preset: an upper bound for QLC+'s
      preset flow, so the presets never crowd the pad), and the group
      frame and the packing follow. New
      `tests/unit/test_vc_layout.py::test_many_positions_lay_out_without_overlaps`
      (festival rig, two element presets and 20 marks: 28 positions):
      no sibling widgets overlap, no group frame enters the right
      column, every pad lists the positions in the pool's order and is
      tall enough for them.
    - **Function IDs move.** The number of position scenes changes, so
      every function created after them is renumbered; no other
      function changes content.
  - Measured (scratch `yoke2/pool/pool_census.py`, `qxw_cmp.py`): every
    position scene byte and XY pad value, read from the exported `.qxw`,
    equals the native wire of the Live pool holding the group on that
    position (busk layer, then the arbiter's `_hardware_frame`) in every
    demo rig and show, the reference and the fixtures: 185 scenes, 3854
    scene bytes and 370 pad values, 0 mismatching. Comparing the
    exports with the previous commit's modulo function renumbering:
    only the position scenes (removed and added), the pad presets, the
    pad, frame and canvas sizes and positions differ; every other
    function is identical. Counts per file in the CHANGELOG (rigs: 5,
    10, 10, 30 scenes become 6, 12, 12, 36; shows with two marks: 5,
    10, 10, 30 become 8, 16, 16, 48; `SBD_touring` 5 to 7);
    `theatre_static` (rig and show) unchanged. Census
    (`scripts/yoke_parity_census.py`) identical to the previous commit,
    line for line: pan and tilt exact and exact16 at every sample of
    every file and mover; full turns 2 native, 2 export (2 on the same
    step, `ramps_crossfade`), half turns 42 and 42 (42 same step), all
    unchanged. Native: no native code path changed (`pool_positions` is
    new and only the export and the tests call it).
  - Tests: `TestStaticAimWireParity` in
    `tests/unit/test_export_live_parity.py` now runs every pool
    position (the rig carries a drum riser and two marks, one of them
    "Centre") for the scenes and the pad presets, plus
    `test_position_scenes_are_the_pool_positions` (names and order,
    old five gone), `test_pattern_positions_aim_each_head_at_its_own_point`,
    `test_scene_names_are_unique_and_qlc_safe` and
    `test_a_placed_mark_appears_in_the_export` (club_band rig: a mark
    placed on the config becomes a scene and a pad preset);
    `TestPositionPool` in `tests/unit/test_live_tab.py` pins that the
    Live tab's cells are `pool_positions` (ids, labels, order, with an
    element preset). On the previous code every new or changed case
    fails except the naming test (it tests the new helper alone); with
    the scene aiming every head at the first fixture's target, 21 of
    the 29 static-aim cases fail. Gates: unit 4527 passed, 22 skipped;
    e2e 62; visual (serial) 32 passed, 63 skipped, no golden touched.
  - Open items: recalling the per-fixture scenes from the Virtual
    Console (above, QLC+ desk check); the XY pad's fine byte (already
    open).
- 2026-11-23, review of the position scenes entry (export only, no
  hash change).
  - **Verified:** every rig and show hash, the census (line for line)
    and the pool parity census (185 scenes, 3854 scene bytes, 370 pad
    values, 0 mismatching) reproduce the entry's numbers on this tree.
  - **Defect fixed:** the scene names were unique among the positions
    only. A mark named like one of the group's other exported functions
    (a colour scene "Red" or "Blackout", an intensity scene "100%", a
    movement EFX "Circle") exported a second function of the same name
    ("Movers - Red" twice in QLC+'s Function Manager, one a colour, one
    a position). `export_positions` now reserves the colour, intensity
    and movement EFX preset names (`COLOR_PRESETS_RGB`,
    `INTENSITY_PRESETS`, the new `MOVEMENT_EFX_PATTERNS`, which the EFX
    loop now reads too), case-insensitively, so such a mark gets
    " (Mark)". No demo, reference or fixture file has such a mark: rig
    and show hashes and the census unchanged. Test:
    `TestStaticAimWireParity::test_mark_names_never_repeat_another_group_function`
    (fails on the previous commit). Gates: unit 4528 passed, 22
    skipped; e2e 62; visual (serial) 32 passed, 63 skipped.
  - Checked and left as is: the pad presets of Cross, Fan Out, Floor
    and Ceiling carry the first fixture's aim for every head (already
    the entry's open item); the export's `has_movement` gate versus the
    pool's `group_has_movers` (documented above).
