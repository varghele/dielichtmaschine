# Yoke pan/tilt: export parity with native output (plan, 2026-11-22)

Status: PLAN, nothing implemented. Follows D16 of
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
   `int(pan)`, and written to the coarse channel only. DMXManager writes
   no fine byte, so the fine channel is 0.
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
version of them.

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
