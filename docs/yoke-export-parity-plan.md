# Yoke pan/tilt: export parity with native output (plan, 2026-11-22)

Status: all stages approved by the user (2026-11-22). Stages 0, 1 and
2 done (see the Status log at the end). Follows D16 of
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
    Live pool's presets; the XY pad's fine byte (fractional X/Y) after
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
