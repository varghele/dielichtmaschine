# Changelog

All notable changes to Die Lichtmaschine (formerly QLC+ Show Creator) are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
this project aims to follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

While working, add entries under **[Unreleased]**. At release time that heading
becomes the new version section - and the release workflow uses that section
verbatim as the GitHub Release notes (see [docs/releasing.md](docs/releasing.md)).

## [Unreleased]

### Added

- **The app asks before unsaved work is lost.** Closing the app, opening
  another project (menu, recent list), starting from a template and importing
  a workspace now ask Save / Don't Save / Cancel when the open project has
  changes that are not saved. Cancel leaves everything running, and a save
  that is cancelled or fails keeps the project open. After Don't Save the
  changes are not offered for recovery at the next start either.

- **German in the release builds, picked in View > Language.** The release
  workflow compiles the translations into the app; the choice takes effect at
  the next start. A source checkout offers the languages whose catalog was
  compiled (`docs/releasing.md`). `scripts/review_translations.py` writes a
  translation to a spreadsheet and reads corrections back. The German keeps
  the lighting jargon (Flash, Beam, Truss, Release, Layer) and is about a
  fifth shorter where it was long-winded.

- **A few tooltips told an old story.** On the Live tab, the playback list and
  PAUSE no longer say that the output is still to come (both work), and
  unfinished cells say "comes in a later version". The wall mountings now say
  left and right as seen from the audience; the tooltips had called the left
  wall "stage-left". No behaviour change.

- **Yoke parity census for developers.** `scripts/yoke_parity_census.py`
  compares the exported pan/tilt of every mover with a real yoke (coarse and
  fine) with what native show playback puts on the wire, at every export sample
  instant, and counts the full-turn and half-turn pan swings on each side
  (`docs/yoke-export-parity-plan.md`, Stage 0, which records the baseline).
  Run it as `python scripts/yoke_parity_census.py [FILES...]`; without
  files it covers the demo shows, the reference project and the test
  fixtures. Nothing in the app or the export changes.

- **Project files carry a schema version.** Every save (`.lms`, YAML and the
  crash-recovery autosave) now writes one extra top-level line,
  `schema_version`; apart from the dropped movement key below (see
  Removed), nothing else in the saved file changes. On load,
  `config/migrations.py` runs its ordered upgrade steps from the file's
  version up to the current one. Files without the line (everything written
  before this release) are version 0 and get the same legacy upgrades as
  before (`shows:` to `songs`, a fixture's single `group:` to `groups`, the
  old `direction` / `rotation` keys dropped), so every existing project loads
  exactly as it did. A file written by a newer version still loads as far as
  this build understands it and adds a Help > Warnings entry; an unreadable
  version value is treated as 0 and warned about. Export output is unchanged.

- **German covers the whole interface, not just the shell.** Every screen,
  dialog, menu, tooltip and message of the main app now goes through the
  translation catalog: `translations/lichtmaschine_de.ts` grew from 40 to
  1733 strings in 53 contexts (one per module), all translated, with one
  glossary across the app (lighting terms such as Fixture, Show, Timeline,
  Riff, Dimmer stay English, Stage is Bühne, Universe is Universum, neutral
  imperative style). English stays the default and reads exactly as before,
  apart from two messages in the import-shows dialog that lose an em-dash
  ("That is the currently open config: nothing to import." and the
  "name · N part(s)" list entry). Three screens that read their own label
  text back as a value now use stored data instead (the auto-generate key
  picker, the Structure tab's audio readout, the Shows tab's generate
  button), and the Structure tab's Play and Stop buttons widen for a longer
  translation instead of clipping it. Names that are data stay as written:
  effect, movement and dimmer types, musical keys, presets, roles, groups,
  songs, riff categories, protocol names, the default names written into
  projects, the timeline block-face codes, the stage plot PDF (a rider for
  venue crews), log messages and Help > Warnings entries (those two stay
  English so every log and bug report reads the same; the coverage test
  rejects a translated string handed to either). A message whose wording
  depends on a count is a whole sentence per form, so the German verb
  agrees too ("ist noch 1 Fixture gepatcht" / "sind noch 2 Fixtures").
  `scripts/update_translations.py` now scans the `gui`, `timeline_ui` and
  `visualizer` packages whole and keeps the catalog's layout stable on any
  OS, and `tests/unit/test_i18n_coverage.py` fails on any UI string without
  a German entry. Pick it in View > Language
  (see below). Export output
  is unchanged.

- **Timeline blocks can store fade lengths and a crossfade flag (v1.7,
  groundwork).** Dimmer and colour blocks carry `ramp_in` / `ramp_out` in
  seconds, and dimmer, colour and movement blocks a `crossfade` flag; riff
  blocks store the fades in beats (`ramp_in_beats` / `ramp_out_beats`) and
  convert them through the song's tempo map on insertion, and Save as Riff
  converts back. Timeline playback plays them since stage 2 and the export
  since stage 3 (see Changed), and the Shows tab draws and edits them since
  stage 4 (next entry): they are the data model for the fades and
  crossfades of `docs/timeline-ramps-plan.md`. The keys are written only
  when set, so every existing project saves byte for byte as before, with no
  schema step; an older build opening a file that has fades drops them on
  its next save. Envelope trim keeps a block's fade lengths (shortened to fit
  a shorter block) and stretch scales them; undo restores them. A new
  `utils/timeline_sampling.py` holds the one rule both playback and the
  export will use: blocks of one lane sub-lane stack by start time and each
  fades over what is beneath it. Loading a project now adds one Help >
  Warnings line per song that has blocks overlapping in one sub-lane without
  a crossfade (none of the demos do); a block with a fade lying inside a
  longer one is a deliberate insert and is not listed, matching the
  timeline, which does not hatch it. `scripts/overlap_census.py` counts
  such overlaps in any project file (its new `legacy` column is the count
  the warning uses). Export output is unchanged.

- **Fades and crossfades on the Shows-tab timeline (v1.7, stage 4).** A
  dimmer or colour block with a fade draws it as a shaded triangle at its
  edge with a ramp line on the long side (on a dimmer block the line rises
  to the block's intensity). A selected or hovered block shows two small
  square handles on its top edge at the fade ends: drag one to set the fade
  in or fade out, snapped to the beat grid while SNAP is on and kept inside
  the block; the handles stay clear of the 8 px edge-resize zones and the
  header strip, and blocks too narrow for them (under 38 px) are edited
  through the block dialog, which now has Fade in and Fade out fields in
  seconds with the beat length at the block's tempo as a hint. Dragging a
  block so it overlaps an earlier one of the same sub-lane (moving or
  resizing a block, moving, trimming or stretching an effect, pasting an
  effect, drawing a new block over one, or adding an effect at the
  playhead with + BLOCK) marks the later block as a crossfade, drawn as an
  X over a light accent tint, in the same undo step as the edit; an
  overlap without the mark (only possible in files made before this
  version, apart from special blocks, which never crossfade) is hatched in
  red, and a block's right
  click menu converts between Crossfade and Hard Cut. Movement blocks may
  now be drawn over each other (they crossfade); special blocks still
  refuse to overlap. Moving and resizing a block inside an effect, a fade
  drag and the Crossfade / Hard Cut menu are each one undo step, which also
  takes back a crossfade mark the edit set (moving and resizing blocks
  inside an effect had no undo before). The block inspector shows a FADE
  row ("DIM IN 2.0S OUT 0.5S · COL XF") only for blocks that have a fade or
  a crossfade. Locked songs refuse all of it. Timelines without fades or
  overlaps look exactly as before (Linux renders of the Shows tab, the
  timeline lane and the inspector are pixel-identical in both themes), and
  the export is unchanged. Two click targets moved: the bottom few pixels
  of an effect's header strip used to grab a full-intensity dimmer line
  just below it, and the top corners of a dimmer block grabbed the line
  instead of the block edge; now the header strip always moves or trims
  the effect, the 8 px block edges always resize, and the intensity line
  takes the rest of its height.

- **Undo covers block dialogs, drawn blocks and intensity drags (v1.7).**
  OK in the dimmer, colour, movement or special block dialog is now one
  undo step that takes back every field the dialog changed, Fade in and
  Fade out included; Cancel, or OK without a change, adds no step. The
  dialog also writes all its fields as one change, so playback never
  shows a block with only some of the new values. Drawing a block into an
  effect and dragging a dimmer block's intensity line are one undo step
  each, and undoing a drawn block also takes back the crossfade mark it
  set and the effect's grown length. Ctrl+V (paste at the playhead) is
  one undo step and marks the crossfades it creates, like pasting from
  the timeline's menu (it had neither before). Undo and Redo during
  playback change the timeline as one step for the output, and while the
  current song is locked they refuse, like every other edit (locking a
  song after an edit used to leave that edit undoable into the locked
  song). Still without undo: deleting blocks inside an effect, the
  Ctrl+wheel speed, Set Name and the palette editor. Export output is
  unchanged.

### Changed

- **The rig stays dark between songs while following timecode.** With the
  chase armed, SETUP and SHOW no longer light the whole rig full white before
  the first song and while the next one loads; the pause look of the setlist
  still shows. Disarming brings the authoring light back.

- **Questions about a loss default to No.** Deleting a song, part, mark or
  layer, overwriting a song, and a morph that destroys hand edits had Yes as
  the button Enter presses. After generating lanes, Enter now appends them
  instead of replacing the existing ones.

- **Live: FLASH has the size of TAP** (at least 64 x 36 px), **and the newest
  playback is at the top** of ACTIVE PLAYBACKS.

- **The standalone 3D viewer follows the language of the app.**

- **The movement block editor drops its "Fine Adjustment" fields.**
  Pan Fine and Tilt Fine were stored but never reached the output. Since
  a movement writes its pan and tilt at 16 bits where the mode has fine
  channels, the fraction of the Pan and Tilt fields is the fine
  adjustment: they now carry two decimals, and moving the slider no
  longer cuts a typed fraction back to the whole byte. Old files keep
  their stored values. Tests: `tests/unit/test_movement_dialog_position.py`.
- **Moving heads with fine channels aim at full 16-bit precision.** A
  movement block used to write only the coarse pan and tilt bytes, a
  whole step of about 2 degrees of pan on a 540 degree head; the fine
  channels kept whatever sat under them (127 in show playback, nothing
  in the Live tab's shapes). The block now writes its value at 16 bits
  (`utils/yoke.solver_dmx16`): the coarse byte as before, the fraction on
  the fine channel, on every fixture whose mode has fine channels,
  whether its yoke is converted on the wire or not. An aim at a spot,
  point or stage plane (every plane figure, the Live tab's shapes
  included) is carried unrounded on an axis with a fine channel
  (`utils/yoke.solver_aim_dmx`) instead of being cut to a whole step
  first, so a static target aim keeps its coarse byte and gains the
  fraction, and a figure around a spot or point can land on a
  different coarse byte. In the app's own pan/tilt convention the
  movement now resolves under 0.01 degree; the wire and the 3D view
  decode 16 bits with a slightly different centre and scale (the app
  puts the centre at 127 and the end of the travel at 254, the 16-bit
  decode at 32767.5 and 65535 of 65535: a separate, pre-existing
  difference of about 2 steps at the ends), so the measured error against the
  solved angle on a 540 degree head drops only from 2.16 to 2.11 degrees
  mean (5.3 to 4.2 maximum). A block's own manual pan or tilt that is a
  whole number now sends fine 0 where show playback used to send the
  idle 127. The Live tab's shapes now claim the fine channels too, so a
  show playing underneath no longer leaks its fine bytes into them.
  Fixtures without fine channels (the reference project's Hero Spot 60
  mode) are unchanged, and so are movers no block moves, the Live
  POSITION pool and the preflight. The app's own output: on a 50 ms
  grid over every song of the demos, the reference and the fixtures,
  show playback changes 325 of 476 instants of `band_midsize` and
  `legacy_band_midsize`, 325 of 476 of `club_band`, 475 of 476 of
  `dj_edm` and of `festival_mainstage`, and 320 of 401 of
  `ramps_crossfade`; `SBD_touring` and `theatre_static` none. Full-turn
  swings on that grid: 18 become 16 in `dj_edm`, all where one block
  hands over to the next, and 37 become 43 in `festival_mainstage` (16
  to 19 at a hand-over, 21 to 24 inside the wall-mounted Side Tower
  circles whose figure cannot fit the travel, the same moments with
  one more of the four heads crossing inside the 50 ms; the export's
  own steps count 24 there before and after). The QLC+ export follows
  exactly (`scripts/yoke_parity_census.py`: every sample equal) and now
  also writes the fine bytes of movers whose yoke is not converted; a
  crossfade on a mode with fine channels stays sampled, because a QLC+
  fade cannot follow the fraction. Only pan, tilt and their fine values
  in Sequences change: `demos/shows/band_midsize.lms` 12 of 45 effects,
  740 steps (2338 become 2340), 1569 pan/tilt values and 4306 fine
  values; `club_band.lms` 7 of 28 effects, 393 steps (1286 become 1288),
  526 plus 1478; `dj_edm.lms` 14 of 33 effects, 920 steps (1691 become
  1709), 7203 plus 11348; `festival_mainstage.lms` 42 of 61 effects,
  2776 steps (3632 become 3668), 21691 plus 39100;
  `tests/fixtures/ramps_crossfade.lms` 1 of 5 effects, 51 steps (146
  stay 146), 40 plus 152; `tests/fixtures/legacy_band_midsize.yaml` like
  `band_midsize`. `demos/reference/SBD_touring.yaml`, `theatre_static.lms`
  and the demo rigs export byte-identically
  (`docs/yoke-export-parity-plan.md`, Stage 4 and its review follow-up).
- **Aimed moving heads land exactly on their target.** The app encoded a
  solved aim with its own convention (centre at 127, end of travel at 254),
  while the wire, the 3D view, real 16-bit heads and the Live POSITION pool
  decode the standard way (centre at 32767.5 of 65535, the ends at 0 and
  65535). A movement block aimed at a spot, point or stage plane therefore
  landed up to 4.2 degrees short on a 540 degree pan. Now there is one
  mapping, angle to fraction of travel (`utils/orientation.pan_tilt_fraction`):
  an axis with a fine channel gets the 16-bit encode, the same bytes the
  Live POSITION pool sends for that point, and an axis without one gets
  the whole byte the decode puts nearest the angle (centre 128). Measured
  over 200000 random angles on a 540 degree pan, the decoded error against
  the solved angle drops from 2.10 degrees mean (4.20 maximum) to 0.002
  (0.004) with a fine channel, and from 3.15 (6.30) to 0.53 (1.05)
  without; the 3D view draws the beam on the target. Raw DMX values keep
  their meaning: a manual pan or tilt, the figure amplitudes and the
  block limits are unchanged, and so are the Live POSITION pool, the
  preflight and the idle park position. The Convert Movement to World
  Targets tool traces a manual block's beam with the same decode, so a
  block left at 127 now reads a whole step below centre (127.998), where
  the rig actually puts it. The app's own output: on a 50 ms grid, 325 of 476
  instants of `band_midsize` and `legacy_band_midsize`, 325 of 476 of
  `club_band`, 475 of 476 of `dj_edm` and of `festival_mainstage`, 2681
  of 69459 of `SBD_touring`, none of `theatre_static` and
  `ramps_crossfade`; only pan, tilt and their fine channels. Full-turn
  swings on that grid: `dj_edm` 16 stay 16, `festival_mainstage` 43
  become 46 (three more where one block hands over to the next). The
  QLC+ export follows exactly (`scripts/yoke_parity_census.py`: every
  sample equal, swings on the same steps). Only pan, tilt and their fine
  values in Sequences change, step totals unchanged:
  `demos/shows/band_midsize.lms` 12 of 45 effects, 740 steps, 6576 values
  (1610 pan, 1630 tilt, 1688 pan fine, 1648 tilt fine); `club_band.lms`
  7 of 28 effects, 393 steps, 2250 values (548, 584, 518, 600);
  `dj_edm.lms` 14 of 33 effects, 920 steps, 20078 values (4354, 5510,
  4680, 5534); `festival_mainstage.lms` 42 of 61 effects, 2776 steps,
  66191 values (15359, 16321, 17962, 16549);
  `demos/reference/SBD_touring.yaml` 11 of 846 effects, 11 steps, 22
  values (11 pan, 11 tilt); `tests/fixtures/legacy_band_midsize.yaml`
  like `band_midsize`. `theatre_static.lms`,
  `tests/fixtures/ramps_crossfade.lms` and the demo rigs export
  byte-identically (`docs/yoke-export-parity-plan.md`, centre convention).
- **A moving head without fine channels gets the nearest pan and tilt
  byte on the wire.** The output's yoke conversion re-encoded the
  converted angle with the 16-bit encode's coarse byte, which truncates,
  so a converted head without fine channels (every resolved mover is
  converted) still landed up to a whole step low, and the centre
  convention's coarse-only gain never reached the node: over random aims
  on a 540 degree pan the beam on the real yoke's axes was 1.25 degrees
  off on average, 3.16 at most. The conversion now writes the byte the
  decode puts nearest the converted angle (`utils/yoke.wire_pan_tilt`, the
  one mapping's `pan_tilt_to_dmx`), 0.82 average and 1.76 at most; heads
  with fine channels are unchanged. Native output: only
  `demos/reference/SBD_touring.yaml` (its Hero Spot 60 runs without fine
  channels) changes, every changed byte a coarse pan or tilt one value
  up: all 69459 instants of show playback (the idle park's wire bytes
  move too, 169 to 170 and 5 to 6 on that rig) and 18050 of 69459 for
  the Live managers. The export follows exactly (census exact): in
  `demos/reference/SBD_touring.yaml` 56 of 846 effects, 17165 steps,
  29749 values (17165 pan, 12584 tilt), steps 77325 to 77356, plus the
  4 movement position scenes and the 4 XY pad presets (pan and tilt one
  up each). The demo shows, the demo rigs,
  `tests/fixtures/legacy_band_midsize.yaml` and
  `tests/fixtures/ramps_crossfade.lms` export byte-identically
  (`docs/yoke-export-parity-plan.md`, centre convention review).

- **Timeline playback plays fades and crossfades, and overlapping blocks
  follow one rule (v1.7, stage 2).** Native ArtNet playback, the Live tab
  and Render Video now pick the blocks of a lane through the shared
  `utils/timeline_sampling.py`: a block with a fade in or out ramps linearly
  at its edges, a crossfade block fades over the block it overlaps, and
  where blocks of one sub-lane overlap without fades the block that started
  last wins while it runs and the one beneath resumes when it ends. Dimmers
  and colour emitters fade, pan, tilt and CMY interpolate, colour wheel,
  gobo and shutter switch at the halfway point; a fading pixel bar fades its
  master (or, without one, its cells). Every frame is worked out from the
  current time alone, so three things change: a block lying inside a longer
  one now stops at its own end (it used to keep playing until the longer
  block ended), a seek into an overlap shows what playing through would
  show, and a lane muted during playback goes dark on the next frame (it
  used to freeze on its last blocks until stop). The Live tab picks the
  latest start across a riff lane's envelopes instead of the last envelope's
  block. Apart from muting during playback, projects without overlapping
  blocks play exactly as before: every frame of every demo, reference and
  fixture song is byte-identical, claim masks included. The `.qxw` export is
  unchanged and does not include the fades yet (stage 3).
- **The `.qxw` export plays fades and crossfades like the app (v1.7, stage
  3).** The QLC+ export now picks a lane's blocks through the same
  `utils/timeline_sampling.py` resolve as native playback, so fades,
  crossfades and overlapping blocks export with the values the app puts on
  the wire. Envelopes that overlap in time become one Sequence (they used to
  be two Sequences running at once on one track, which QLC+ merged by
  highest value on intensities and latest value on the rest), and inside an
  envelope the block that started last wins where blocks of one sub-lane
  overlap (the export used to take the first block in list order). A fade is
  sampled on a finer step grid (at most 64 extra steps per fade, never
  closer than 40 ms, at most 2048 steps per Sequence with a Help > Warnings
  line when that is hit), and wherever every channel moves on a straight
  line the steps collapse back into one QLC+ step with a fade-in time
  (`utils/to_xml/step_fades.py`): a fade or crossfade inside a Sequence
  becomes a single step. A fade at the very start of a Sequence stays
  sampled unless the track has only intensity channels and starts dark,
  because QLC+ fades every channel of a starting Sequence from whatever was
  on the wire before. Lanes without fades, overlapping blocks or overlapping
  envelopes (every demo, reference and fixture file) export exactly as
  before: the demo rig and show export hashes are unchanged. A Sequence
  that spans a part boundary with a tempo change samples each step at the
  tempo playing at that moment, as native playback does, so a crossfade
  into a faster part runs the later effect at its own part's BPM.
- **Morphing keeps fades and crossfades where they belong (v1.7).** When
  the morph compile cuts a block around a higher-priority stream, only
  the piece that still owns the block's original start keeps its fade in
  and crossfade mark, and only the piece that owns the original end keeps
  its fade out, so a faded wash no longer fades to black just before the
  winning block and back up after it. A crossfade or faded insert authored
  inside one source stream is no longer treated as a conflict when a
  second stream fans into the same group: it reaches the morphed show as
  authored (an unmarked overlap still resolves as before). Morphs of
  projects without fades or crossfades are unchanged.
- **UI colours come from the theme tokens.** The hard-coded chrome colours
  left in the UI code (about 90 hex values and 16 colour names in widget
  stylesheets and custom painters: the render and progress dialogs, the
  workspace export options, the morph screen and patchbay, the Auto riff
  badges and colour wheel, the Structure inspector's colour button and
  time-signature separator, the Stage tab's TCP status, the universe
  meters, the orientation dialog's +90 buttons, the playhead, the
  screensaver palette) are now named tokens in `gui/theme_tokens.py`.
  Widget stylesheets that mix a data colour with chrome are rebuilt from
  the tokens on every theme switch (`gui/theme_style.py`), and the TCP
  status and the separator are styled by the theme template. A new lint
  test rejects colour literals outside the token file; data colours (group
  and song palettes, light colours) are its documented allowlist, keyed by
  where each one sits (file, enclosing function or constant, count) rather
  than by value, so a chrome colour that happens to equal a data colour
  (the old white separator, the accent) is still caught. The lint also
  covers colours written as numbers (`QColor(r, g, b)` and Qt's named
  colours) in the custom painters: 93 of them (stage plan marks, mounting
  and axis colours, timeline grid and selection, waveform, the movement
  editor's pan/tilt canvas, the colour wheel marker, the stage plot page,
  the generation inspector and Auto metrics chrome) are now tokens, and
  the 46 left are data colours on the same allowlist (analysis plot
  series, the pixel-bar icon's RGB cue, group defaults). The active theme
  is read in one place, `gui/theme_style.active_tokens`: the eleven
  per-module copies of that stylesheet check (Structure, Stage, Live, Auto
  and Fixtures tabs, the About, Autogen, colour and movement dialogs, the
  riff browser, the timeline painters) are gone, and the lint rejects a
  new one. Nothing looks different: every screen renders pixel-identical
  in both themes.
- **The Render Video and progress dialogs match the rest of the app.** In
  the dark theme they kept the pre-rebrand look: a mid-grey `#3d3d3d`
  frame, `#2d2d2d` fields, `#555555` borders, white labels and a grey log.
  They now use the same window, field, border and text colours as every
  other dialog (the log text in the secondary text colour, the disabled
  Render button in the border colour), and so does the status-bar
  progress meter. Their corners are square now too, like the rest of the
  app (frames, fields, progress bars, the log and the Render and Cancel
  buttons used to round by 2 to 4 px). The Windows screenshot goldens are
  unaffected: no visual test shows these dialogs or the meter.
- **The core packages import without Qt.** The Auto Mode widgets moved from
  `auto/widgets/` to `gui/widgets/auto/`, the waveform widget from `audio/` to
  `timeline_ui/audio_waveform_widget.py` (next to the audio lane that uses
  it), and the live spectral feature bridge to `gui/live_feature_bridge.py`.
  The LTC input was split: the device, reader thread, decoder and chase stay
  in `audio/ltc_input.py` (`LTCInputCore`, Qt-free), and
  `gui/ltc_input_service.py` (`LTCInputService`) only turns its two display
  hooks into the same Qt signals as before. `audio`, `auto`, `timeline`,
  `autogen`, `config`, `effects`, `riffs`, `rudiments` and `scenes` now import
  with PyQt6 unavailable, which the headless `export` and `morph` commands rely
  on; `tests/unit/test_core_imports_without_qt.py` pins it (one known
  exception, `auto/dmx_output.py`, reaches Qt through `utils/artnet`). The
  `audio` package no longer exports `AudioWaveformWidget`,
  `AudioLoaderThread` or `LiveFeatureBridge`. No behaviour change.
- **CI compares the Windows screenshot goldens.** A new constraints file,
  `constraints/qt-gl.txt`, pins the exact Qt and GL versions the win32
  goldens were rendered with (PyQt6 6.11.0, PyQt6-Qt6 6.11.2, PyQt6-sip
  13.13.0, moderngl 5.12.0, glcontext 3.0.0, PyGLM 2.8.3). Both CI jobs and
  the release build install with `pip install -r requirements.txt -c
  constraints/qt-gl.txt`, so the shipped binaries use that stack too, and the
  Windows CI job now runs the visual tier. Bumping a pin means regenerating
  the win32 goldens in the same commit (`tests/README.md`).
- **Console messages go to the log file.** About 270 `print()` calls in the
  app now write through per-module loggers into the daily log (Help >
  Diagnostics shows where it lives) at info, warning or error level, and
  failures carry their traceback. Debug-level messages are not written by
  default; start the app with the environment variable `QLC_LOG_LEVEL=DEBUG`
  to include them. Failures on paint, render and per-update paths (timeline
  grid and song structure, mover beam and floor projection in the
  visualizer, the Auto spectral callback, the visualizer feed's updates) log
  their first occurrence as a warning with the traceback and repeats at
  debug, so a per-frame error cannot flood the log. The windowed build has
  no console, so these messages used to vanish. The standalone visualizer now sets up
  logging too and writes `lichtmaschine-visualizer.log` next to the app's
  log. The headless `export` and `morph` commands, `--version` and the
  `--profile` report still print to the terminal. A unit test
  (`tests/unit/test_no_print.py`) keeps new `print()` calls out.
- **Silent error handlers now leave a trace.** An audit of the 233 broad
  `except` blocks added a log entry with the traceback to 32 that swallowed
  errors without a word. Two log as warnings (the pre-flight export guard and
  the morph preview render); the other 30 (among them the GDTF auto-pull, the
  waveform cache and keyring access) log at debug, so they appear only with
  `QLC_LOG_LEVEL=DEBUG`. The
  four bare `except:` blocks catch `Exception` now, so Ctrl+C and exit
  requests are no longer swallowed there. Behaviour is otherwise unchanged:
  every fallback stays as it was.

### Fixed

- **The time display of the Timeline is wide enough on Windows.** Its width is
  measured from the text now; in German it cut off 8 px of a late position.

- **Moving heads aim in the QLC+ export exactly where the app aims them.**
  A mover with a real yoke (every mover whose definition resolves: the
  Hero Spot 60, MAC Aura and MagicBlade R in the demos) is aimed in the
  app's own convention and converted to the real yoke on its way to the
  node. The export did that conversion with its own arithmetic: it read
  the aim with another centre, encoded 8 bits only and never wrote the
  fine channels, so the exported tilt sat 1 to 2 values above the app's
  output almost everywhere (0.7 to 1.5 degrees on the Hero Spot 60, up to
  7.7 degrees on the MagicBlade R), the pan was often one value off, and
  during a figure the head swung its full turn at other moments than in
  the app. The export now converts each step with the very function the
  app's output uses (`utils/yoke.wire_pan_tilt`), from the same byte the
  app writes, and writes pan fine and tilt fine wherever the fixture mode
  has them; a step that fades never moves a fine channel. Pan and tilt
  now match the app's output exactly, coarse and fine, at every step
  (`scripts/yoke_parity_census.py`). This changes the exported `.qxw` of
  every project with such movers; pan, tilt and their fine channels are
  the only values that change: `demos/shows/band_midsize.lms` 12 of 45
  effects, 738 steps (2338 stay 2338), 3257 pan/tilt values plus 4306
  fine values; `club_band.lms` 7 of 28 effects, 391 steps (1286 stay
  1286), 1096 plus 1480; `dj_edm.lms` 14 of 33 effects, 902 steps (1701
  become 1691), 8228 plus 11082; `festival_mainstage.lms` 42 of 61
  effects, 2740 steps (3624 become 3632), 26303 plus 38863;
  `demos/reference/SBD_touring.yaml` (no fine channels) 56 of 846
  effects, 14738 steps (77351 become 77325), 19853 values;
  `tests/fixtures/ramps_crossfade.lms` 1 of 5 effects, 51 steps (146 stay
  146), 112 plus 152; and `tests/fixtures/legacy_band_midsize.yaml` like
  `band_midsize`. `theatre_static.lms` (no movers) and the demo rigs
  export byte-identically: preset scenes and Virtual Console aims are not
  part of this fix. The app's own output (playback, Live, Render Video)
  is unchanged. An older QLC+ workspace imported over a new export keeps
  its fine channels at 0; there is nothing to migrate.

- **Exported position presets aim exactly where the app's Live
  POSITION pool aims.** The QLC+ export's movement position scenes (the
  per-group "Center", "Front", "Up", "Left" and "Right" scenes behind the
  Virtual Console's position buttons) and the Position presets of each
  group's XY pad aimed with their own arithmetic: one 8-bit encode with
  its own centre, no fine channels, and the fixture's own height and
  mounting even where the fixture takes them from its group (the
  reference project's Hero Spot 60 hangs at its group's 3 m, the export
  aimed it from the floor). They now aim with the Live POSITION pool's
  own 16-bit aim (`utils/artnet/live_layer.aim_point_dmx16`) and the app
  output's own conversion (`utils/yoke.wire_pan_tilt`), and the scenes
  write pan fine and tilt fine wherever the fixture mode has them, so
  every exported pan/tilt byte equals what the app sends the node when
  the Live tab holds the group on that point. Only those scenes and XY
  pad presets change; every other byte of the export stays the same,
  and so does the app's own output. Changed `.qxw` exports: the demo
  rigs `club_band` 5 of 139 scenes (13 pan/tilt values, 20 fine values
  added) and 5 XY pad presets (7 values), `band_midsize` 10 of 224 (44
  plus 60) and 10 (14), `dj_edm` 10 of 199 (90 plus 120) and 10 (18),
  `festival_mainstage` 30 of 459 (336 plus 440) and 30 (47); the demo
  shows `band_midsize.lms`, `club_band.lms`, `dj_edm.lms` and
  `festival_mainstage.lms` by the same counts (their scene totals are
  231, 143, 204 and 468); `demos/reference/SBD_touring.yaml` (no fine
  channels) 5 of 211 scenes (7 values) and 5 XY pad presets (7 values);
  `tests/fixtures/legacy_band_midsize.yaml` like `band_midsize`;
  `tests/fixtures/ramps_crossfade.lms` like `club_band` (5 of 143
  scenes). Most values move by 1 or 2; the larger ones are the reference
  project's height correction (24 to 127 values) and two full-turn pan
  aliases in `festival_mainstage` (171 values, the same beam direction).
  `theatre_static` (no movers) exports byte-identically.

- **Moving heads no longer swing a full turn in the middle of a figure.**
  A yoke with more than 360 degrees of pan (540 on the Hero Spot 60)
  reaches most beam directions at two pan values a full turn apart, and
  the conversion to the real yoke picked one per frame on its own: a
  figure crossing the boundary between the two sent the head round a
  full turn mid-figure, on the rig and in the QLC+ export alike (244
  times in the reference project). Each movement block now keeps one
  continuous pan for its whole figure (`utils/pan_track`: the block's
  figure sampled over one cycle, placed inside the yoke's travel, chosen
  from the block alone so the export reproduces it step by step), and
  a crossfade blends the two blocks' choices like the pan it blends.
  The beam lands exactly where it did before; only which of the two
  equal pan values carries it changes. Live tab aims, the pause look
  and the preflight keep the old choice, and so does the 3D view (a
  full turn draws the same pose). This changes the app's own output to
  the node: on a 50 ms grid over every song of the demos, the reference
  and the fixtures, 1969 of 416754 frames of `SBD_touring`, 186 of 476
  of `band_midsize`, 133 of 476 of `club_band`, 413 of 476 of `dj_edm`,
  547 of 1428 of `festival_mainstage` and 14 of 401 of
  `ramps_crossfade` (the visualizer feed: none). Full-turn swings on
  that grid drop from 249 to 0 (`SBD_touring`), 18 to 0
  (`band_midsize`), 5 to 0 (`club_band`), 60 to 18 (`dj_edm`) and 97
  to 37 (`festival_mainstage`); the ones left sit at a block's start or
  end, in a crossfade between two fixed aims a turn apart, or (21) in
  the wall-mounted Hero Spot 60 circles of `festival_mainstage`, whose
  figure cannot fit the 540 degree travel. The QLC+ export follows the
  app exactly (`scripts/yoke_parity_census.py`: every sample equal);
  only pan and pan fine values in Sequences change:
  `demos/shows/band_midsize.lms` 10 of 45 effects, 322 steps (2338 stay
  2338), 648 values; `club_band.lms` 5 of 28 effects, 160 steps (1286
  stay 1286), 320 values; `dj_edm.lms` 14 of 33 effects, 564 steps
  (1691 stay 1691), 2372 values; `festival_mainstage.lms` 24 of 61
  effects, 633 steps (3632 stay 3632), 3328 values;
  `demos/reference/SBD_touring.yaml` (no fine channels) 44 of 846
  effects, 2037 steps (77325 stay 77325), 2037 values;
  `tests/fixtures/ramps_crossfade.lms` 1 of 5 effects, 16 steps (146
  stay 146), 64 values; `tests/fixtures/legacy_band_midsize.yaml` like
  `band_midsize`. `theatre_static.lms` and the demo rigs export
  byte-identically. Needs the desk check on real hardware before a
  release (`docs/yoke-export-parity-plan.md`, Stage 3).

- **Moving heads no longer swing half round where a figure passes over
  the pan axis.** A yoke reaches every beam a second way: pan turned half
  round with the tilt mirrored. A figure whose beam crossed the pan axis
  (the straight-up or straight-down point of the yoke) swung the pan
  about 180 degrees there in one frame; each movement block now chooses,
  from the block alone, where its figure takes that mirrored pose, so the
  tilt passes through zero and the pan carries on. The same choice lets a
  figure too wide for the pan travel with whole turns alone fit: the
  `festival_mainstage` wall-mounted Hero Spot 60 circles no longer swing a
  full turn inside the block. A figure that fits without the mirrored
  pose keeps its previous pose, and Live aims keep theirs. Measured on
  native playback (every 50 ms of every demo show, the reference project
  and the fixtures): in-block half turns 527 to 42 (the rest are Ayrton
  MagicBlade R figures passing the far end of the axis, which this does
  not cover), in-block full turns 24 to 0; at block hand-overs full turns
  38 to 40, half turns 234 to 253 and tilt swings without a pan swing (90
  degrees or more in one frame, the tilt mirrored back across the pan
  axis) 30 to 50, in crossfades unchanged (2). The
  beam is the same at every instant (the 3D view is unchanged). The export
  follows exactly (`scripts/yoke_parity_census.py`: every sample equal);
  only pan, tilt and their fine values in Sequences change, step totals
  unchanged: `demos/shows/band_midsize.lms` 10 of 45 effects, 408 steps,
  3264 values (816 each of pan, tilt, pan fine and tilt fine);
  `club_band.lms` 5 of 28 effects, 333 steps, 1332 values (333 each);
  `dj_edm.lms` 10 of 33 effects, 442 steps, 8248 values (2281 pan and pan
  fine, 1843 tilt and tilt fine); `festival_mainstage.lms` 30 of 61
  effects, 1585 steps, 27090 values (7018 pan and pan fine, 6528 tilt,
  6526 tilt fine); `tests/fixtures/legacy_band_midsize.yaml` like
  `band_midsize`. `theatre_static.lms`, the demo rigs,
  `demos/reference/SBD_touring.yaml` and `tests/fixtures/ramps_crossfade.lms`
  export byte-identically. Joins the Stage 3 desk check on real hardware
  before a release (`docs/yoke-export-parity-plan.md`, tilt-flip alias).

- **The QLC+ export's position scenes are the Live POSITION pool's
  positions.** The export used to give every mover group five scenes at
  fixed points ("Center", "Front", "Up", "Left" and "Right", the same
  points whatever the stage size), plus the same five as Position
  presets on the group's XY pad. It now offers what the Live tab's
  POSITION pool offers that project: Centre, Audience, Cross, Fan Out,
  Floor and Ceiling, one preset per placed drum riser, keys, FOH or mic
  stand, and every spike mark placed on the Stage tab, in the pool's
  order and under the pool's names ("<group> - Centre", "<group> -
  Crowd"). Each scene aims every fixture where the pool aims it (Cross,
  Fan Out, Floor and Ceiling give each head its own point) with the same
  aim and conversion, so every pan, tilt and fine byte equals what the
  app sends the node while the Live tab holds the group on that
  position; a mark whose name another position or another of the
  group's exported functions already carries (a mark "Centre", "Red",
  "100%" or "Circle") gets " (Mark)" appended, so no two functions of
  the export share a name. The XY pad lists the same positions (aimed for the
  group's first fixture, as before) and grows 25 pixels per position.
  The old five scenes are gone. Changed `.qxw` exports (position scenes
  before and after, total scenes, other functions renumbered because the
  scene count moved; no other function changes content, the Virtual
  Console changes only in its pad presets and the sizes and positions
  that follow from the taller pads): the demo rigs `club_band` 5 to 6
  scenes (139 to 140), 102 of 132 functions renumbered, XY pad 5 to 6
  presets (325 to 350 pixels high); `band_midsize` 10 to 12 (224 to 226),
  177 of 217, 2 pads 10 to 12; `dj_edm` 10 to 12 (199 to 201), 182 of
  192, 2 pads 10 to 12; `festival_mainstage` 30 to 36 (459 to 465), 442
  of 452, 6 pads 30 to 36. The demo shows carry two marks (Crowd and
  Stage): `band_midsize.lms` 10 to 16 scenes (231 to 237), 177 of 270
  functions renumbered, 2 pads 10 to 16 presets (325 to 400 pixels);
  `club_band.lms` 5 to 8 (143 to 146), 102 of 165, pad 5 to 8, the VC
  canvas 970 to 1005 pixels high; `dj_edm.lms` 10 to 16 (204 to 210), 182
  of 231, 2 pads 10 to 16; `festival_mainstage.lms` 30 to 48 (468 to
  486), 442 of 523, 6 pads 30 to 48; `demos/reference/SBD_touring.yaml`
  (one mark, Spot1) 5 to 7 (211 to 213), 127 of 1067, pad 5 to 7 (325 to
  375 pixels), the VC canvas 970 to 980; `tests/fixtures/legacy_band_midsize.yaml`
  like `band_midsize.lms`; `tests/fixtures/ramps_crossfade.lms` 5 to 8
  (143 to 146), 102 of 142, pad 5 to 8, the VC canvas 970 to 1005.
  `theatre_static` (rig and show, no pan/tilt) exports byte-identically;
  Sequences and show timing are unchanged. The app's own output is
  unchanged (`docs/yoke-export-parity-plan.md`, 2026-11-23).

- **A dimmer level with a fraction exports at the value the app plays.**
  The app turns a block's level times the effect's momentary factor into a
  DMX value once, dropping the fraction (a throb at level 208.675 plays
  183 where the product is 183.4). The QLC+ export dropped the level's
  fraction first (208) and then applied the factor, so wherever an effect
  sat below full (throb, pulse, fade, cascade, sparkle, stroke and the
  rest) the export ran one value below the app's own output. Every demo
  show uses fractional levels (generated by Auto), so their exports
  change, each changed value exactly 1 higher: `demos/shows/band_midsize.lms`
  33 of 45 effects, 657 changed steps (1798 steps become 1797), 2969
  values; `club_band.lms` 23 of 28 effects, 515 steps (1264 become
  1266), 1456 values; `dj_edm.lms` 28 of 33 effects, 417 steps (1493
  become 1495), 4318 values; `festival_mainstage.lms` 44 of 61 effects,
  1075 steps (2720 stay 2720), 12643 values; `theatre_static.lms` 19 of
  24 effects, 590 steps (1158 become 1162), 1366 values; and the test
  fixture `tests/fixtures/legacy_band_midsize.yaml` like `band_midsize`.
  The demo rigs, `demos/reference/SBD_touring.yaml` (whole levels) and
  `tests/fixtures/ramps_crossfade.lms` export byte-identically. Colour
  values with a fraction (none in the shipped files) are likewise taken
  as stored, white mixed into red, green and blue before the one
  truncation. A group export intensity below 255 now scales the level
  before that truncation, so the export plays exactly like the block
  dimmed to that share. The app's own output (playback, Live, Render
  Video) is unchanged.

- **Every dimmer channel of a fixture follows the dimmer in the QLC+
  export, like in the app.** The app drives all of a fixture's intensity
  channels as dimmers: both dimmer presets, and a channel of the
  Intensity group without a preset (the MagicBlade R's "Color Presets
  Dimmer"). The export wrote only the first dimmer preset, so that
  channel stayed dark in QLC+. A fixture with several dimmer channels
  also runs its effect with one value per channel, as in the app, so a
  sparkle twinkles each channel on its own (the export wrote the first
  value to all of them). This changes the exported `.qxw` of
  `demos/shows/dj_edm.lms` (7 of 33 effects, 453 steps, 3190 values) and
  `festival_mainstage.lms` (14 of 61 effects, 788 steps, 7218 values),
  both for the MagicBlade R, and of `demos/reference/SBD_touring.yaml`
  (59 of 846 effects, 11577 steps, 206751 values: the Sunstrip Active's
  sparkle); step counts and timing are unchanged. The other demo shows,
  the demo rigs, `tests/fixtures/legacy_band_midsize.yaml` and
  `tests/fixtures/ramps_crossfade.lms` export byte-identically. The app
  now counts a channel listed under a dimmer preset and the Intensity
  group once, not as two dimmer channels; no shipped definition has
  such a channel, so its output is unchanged.

- **An effect that plays past a tempo change keeps the new tempo in the
  QLC+ export.** An effect without fades ran in the export at the tempo of
  the song part it starts in, while the app's own output reads the tempo
  as it plays, so a pulse, chase or movement shape running on into a part
  with another BPM (or through a part with a gradual tempo change)
  exported its later part at the old tempo. Each step of the export now
  takes the tempo of its own time, as crossfaded effects already did.
  This changes the exported `.qxw` of `demos/reference/SBD_touring.yaml`
  (and of any project with such effects): 2 of its effects export
  differently (a pulse and a movement circle), 506 of their steps (519
  steps become 514); its other effects that reach a tempo change hold a
  static look or a sparkle (which does not follow the tempo) past it, or
  end there, so they are unchanged. The demo rigs, demo shows and test fixtures have no
  effect across a tempo change, so their exports are byte-identical.

- **An effect that starts between two milliseconds is no longer dark at
  its start in the QLC+ export.** A QLC+ show places an effect on whole
  milliseconds, so an effect starting at, say, 12.3456 s begins at
  12345 ms, and the export also took the effect's first look at
  12345 ms, before any of its blocks had started. An effect whose blocks
  are all static is one QLC+ step, so it exported completely dark; an
  animated effect exported its first step (40 ms or more) dark. The app's
  own output showed both lit. The first step now takes its look at the
  effect's real start; the step times stay as they were. This changes
  the exported `.qxw` of `demos/reference/SBD_touring.yaml` (and of any
  project with such starts, for example one built from a tempo map whose
  beats fall between milliseconds): 561 of its 846 effects export
  differently, 286 of them were completely dark and now play lit, and
  the other 275 get a lit first step (568 changed steps; 30 of them merge
  the lit first step into the identical step after it). The demo rigs,
  demo shows and test fixtures start on whole milliseconds, so their
  exports are byte-identical.

- **A second static block inside an effect now reaches the QLC+ export.**
  An effect whose blocks are all static (no pulse, strobe, shape or other
  animation) was written as one QLC+ step holding the look of its first
  moment, so a later static block inside the same effect (a new dimmer
  level, a colour change, a new pan/tilt position, a gap, a colour that
  ends early or starts late) never played in QLC+, while the app's own
  output showed it. The export now starts a new step at every block start
  and end inside such an effect, as native playback switches there. This
  changes the exported `.qxw` only for projects that have such effects:
  none of the demo rigs, demo shows, `demos/reference/SBD_touring.yaml`
  or the test fixtures do, so their exports are byte-identical. Effects
  whose blocks change nothing at those edges keep their single step.

- **OK in a block dialog no longer changes fields you did not touch.** The
  movement block dialog reset the block's movement speed to 0 on every OK
  (its speed box was never filled in), and every block dialog rounded
  values finer than its boxes down: a dragged dimmer intensity such as
  173.4 became 173, the special block's default focus and zoom of 127.5
  became 127, and fades were cut to hundredths of a second. The special
  block dialog also cut a gobo or prism rotation such as 12.5 to 12, and
  the dimmer block dialog turned a fade "out" into "in" and a waterfall
  "up" into "down". A field you leave alone now keeps its exact value; a
  field you change takes the value in the box, as before.

- **Undo after pasting the same effect twice at one spot no longer
  mixes the two copies up.** Pressing Ctrl+V twice without moving the
  playhead makes two identical blocks; undoing the second paste took the
  first one out of the lane but removed the second one's block from the
  screen, so the block left on screen edited a block the song no longer
  held (and Redo did nothing). The same happened with + BLOCK twice at
  one time and with deleting one of two identical blocks. Undo, Redo and
  Delete now act on the exact block.

- **Switching the theme (View > Theme) restyles everything.** Several
  surfaces kept the old theme's colours until the app was restarted: the
  Stage plan's title block, legend, layer badge, layer rows and group
  rows, its section and button icons; the Fixtures table's group tints
  and text; the Structure part cards; the master timeline readout; the
  riff and scene cards and riff tags; the Auto engine log, contrast meter
  and audio-driver hint; and the Shows and Auto pane chevrons, which
  re-inked in the colour of the theme being left. Their stylesheets now
  follow the switch (`gui/theme_style.bind_style`), and the tabs that
  cache tokens (Stage, Fixtures, Structure) refresh them on the switch.
  The orientation panel's +90 buttons keep their narrow padding across
  a switch. Dialogs that block the main window while open (render,
  progress, About, Autogen, colour and movement blocks, workspace
  export options) still read the theme once, which is all they need.
  Nothing changes in either theme's first render.
- **Light theme: dark-only colours left over in a few places.** The
  time-signature "/" in the Structure inspector was white (invisible on
  light), the Render Video dialog and the progress dialogs (plain, with log,
  and the status-bar meter) kept their dark frame, fields and white labels,
  the universe "channels used" meters had a near-black track, and the morph
  patchbay drew near-black row rules and chip borders with an invisible
  light halo on the selected wire. All of them now use the light palette.
  The dark theme is unchanged, and so are the Windows screenshot goldens
  (the only light-theme goldens, `topbar_light.png` and `subnav_light.png`,
  show none of these surfaces).
- **Opening a song from a very old config** (lighting stored as legacy
  effects, no timeline yet) no longer crashes the Shows tab. The tab's own
  conversion used arguments the data model no longer takes; it now goes
  through the same converter as `demos/convert_legacy_show.py`.
- **Audio Settings now change where song audio plays.** The output device,
  sample rate and buffer size were ignored, because songs always played
  through pygame and only the unused fallback player read them. They now open
  the pygame mixer, are remembered between sessions, and apply immediately,
  also during playback. A device that cannot be opened (unplugged, renamed)
  falls back to the system default with an entry in Help > Warnings.
- **The audio lane's M (mute) button works** in the Shows and Structure tabs.
  It was wired only to the fallback player.
- **The Structure tab plays through the same player as the Shows tab**, so
  the two tabs no longer open two audio outputs at once and never pause, seek
  or re-volume each other's song; it also picks up a song's new audio file
  instead of replaying the first one it loaded.
- **Exporting no longer moves the project's audio folder.** After Create
  Workspace (even when cancelled) or Tools > Venue Pre-Flight, the open
  project believed it lived in the system's temporary folder: the next
  audio file loaded was copied there instead of next to the project, so
  the song was silent after a reboot or on another PC. Checking a project's
  identity for these screens now leaves the project untouched. Saved morph
  plans and pre-flight checklists stay valid.
- **Stepping quickly through the song selector no longer empties songs.**
  A second key press or wheel step while a song was still opening on the
  Shows tab stored the half-built, empty timeline in that song.
- **Two songs can use different audio files with the same name.** Loading a
  second `mix.wav` from another folder replaced the first one inside the
  project, so the earlier song played the wrong audio. The second file is
  now stored as `mix-2.wav`, in the Shows and the Structure tab. A file
  that is already in the project is reused instead of copied again.
- **Changes made on the Structure tab are no longer reverted by the next
  save.** The Shows tab keeps its own copy of the open song and wrote it
  back on every save and tab change, which wiped audio loaded (or lanes
  generated) on the Structure tab. It now writes only what was edited there
  and picks up what changed elsewhere; edits, and where possible the undo
  history, are kept.
- **A missing audio file no longer costs the song its audio reference.**
  Opening a project without its `audiofiles` folder (or with the drive
  unplugged) and saving it erased the open song's audio for good. The
  reference now stays, so the song plays again once the file is back.
- **Save As takes the audio files along.** Songs refer to their audio by
  name inside the project's `audiofiles` folder; saving into another folder
  now copies the files there.
- **Timeline edits after renaming a song are saved again.** Renaming a song
  on the Structure tab cut the Shows tab off from it: later edits looked
  fine but never reached the file.
- **The Structure and Shows tabs open the same song.** Picking, creating,
  renaming or deleting a song on one tab now carries over to the other, as
  was always intended. A running show or an armed timecode chase keeps its
  song. AUTOGENERATE SONG on the Structure tab always works on the song
  shown there.
- **Importing over the open song sticks.** Import Show Structure and Import
  Shows from Config reported success, but when the overwritten song was open
  on the Shows tab the next save put the old timeline back.
- **Importing a QLC+ workspace no longer endangers the open project.** The
  import replaced the project but kept its file name, so the next Ctrl+S
  overwrote that file with the imported rig. The import now asks before it
  replaces a project (and says so when there are unsaved changes), and the
  first save afterwards asks for a location.
- **Closing the app while a song is still loading its audio no longer
  crashes.** The window waited only for the Shows tab's file; the Structure
  tab reads the song's audio too.
- **A newly picked audio file is not swapped back.** On a slow machine the
  Structure tab could finish reading a song's old file after another one was
  loaded on the Shows tab, and put the old one back. It also finds audio
  that a project from another PC refers to by its full path.
- **Loading a missing audio file again works on both tabs.** When the file
  was picked on the Structure tab, the Shows tab stayed silent until the
  song was reopened, because the file name had not changed.
- **Rendered videos have sound again for every song.** The render looked for
  bundled audio only in the last import or export folder and otherwise made
  a silent video.
- **Stopping Auto mode no longer kills the DMX output.** With OUTPUT on, the
  next show (or live busking) sent nothing to the rig while the button still
  read ON, and it took two clicks to recover. The output now runs until
  nobody needs it, goes back to the project's own Art-Net node and universe
  numbers after Auto, and the button always shows what is really sent. While
  Auto runs, pressing OUTPUT says that Auto is sending; the output then ends
  with Auto. A refused Auto start no longer redirects the running show, and
  a node or universe the output moves away from goes dark instead of holding
  its last look.
- **Switching OUTPUT on during a song joins the song.** The rig showed the
  full-white idle look (or stayed dark on the Live tab) until the song was
  paused or stopped and started again. It now shows the song from the
  current position with the first frame, also after OUTPUT off and on. A
  paused song gets its held look back the same way, and a song started while
  Auto held the output is sent as soon as Auto stops.
- **Fixtures no lane drives are dark during a song.** In SETUP and SHOW they
  showed the full-white idle look in the middle of a playing song, also after
  a lane was muted, soloed away or removed. From PLAY to STOP the rig now gets
  only what the song drives, pauses included, exactly as on the LIVE tabs: a
  lamp with no dimmer block, or no colour, at that moment is not filled up
  with white either. While nothing plays, the idle look that keeps the rig
  visible stays as it was. OUTPUT switched on while the song is paused shows
  its held look as well, not full white.
- **Removed and muted lanes let go of the rig at once.** A lane removed or
  muted in the middle of a block kept its lights on until the show was
  stopped, and a song without a timeline played the lanes of the song opened
  before it.
- **Rig edits reach the running DMX output.** Once a show had played (or
  OUTPUT was on), a changed address, Compact and Untangle addresses, a
  renamed fixture or a newly added fixture model did not get through: old
  channels stayed lit and new ones dark until the app was restarted. The
  timeline, Auto mode, the live patterns and the idle look now follow every
  change of the patch, the models and the groups, also while playing or
  paused, and channels that are no longer patched go dark. Typing an address
  takes effect shortly after the last key, so 4 and 40 are not lit on the
  way to 400. A changed Target IP takes effect with the next PLAY or OUTPUT
  on.
- **Deleting a universe that still has fixtures really switches them off.** The
  question before it promised fixtures without output, but they kept their
  light, and visiting the Fixtures tab, PLAY, saving or reopening quietly made
  the universe again. The fixtures now go dark at once and stay dark, also
  after the project was saved and reopened; the project file notes it in one
  extra line, `removed_universes`, only when there is such a universe. They
  keep their universe number and address. Add Universe brings the deleted
  universe back before it makes a new one; the status lines of the Setup and
  Fixtures tabs say what is without output until then. New and duplicated
  fixtures are patched past a deleted universe, and one moved onto it stays
  dark too. Once its fixtures are gone or the rig is replaced by an import, the
  number is free again and gets output with the next fixture. The QLC+ export
  contains the universe without an output.
- **Opening another project hands the DMX output over to it.** After the first
  PLAY the output stayed on the old project's patch until the app was
  restarted, so the new show never reached the rig. Opening, recovering or
  importing a project now stops the running show, Auto mode and an armed
  timecode chase, and the old rig goes straight to dark.
- **Opening another project switches OUTPUT off.** If DMX was being sent, the
  button, its readout and the output are off after a project was opened,
  recovered or imported, so a newly opened project never lights a rig by
  itself. The status bar says why. PLAY does not send either until you switch
  OUTPUT on again.
- **A song without audio drives the lights after a song with audio.** The
  timeline ran, but the rig stayed on the song's first moment until STOP,
  and an armed timecode chase kept jumping to correct it.
- **A song longer than its audio file plays to its end.** When the audio was
  over, the playhead and the lights stopped there and the song never ended.
  Playback now runs on in silence, without a jump, to the end of the song,
  on the Shows and the Structure tab; pausing, seeking and starting after
  the end of the audio work too.
- **The Structure tab does not play while a timecode chase is armed.** Its
  Play button started a song against the timecode desk. It now stays quiet
  and the status bar asks to disarm the chase first; a song playing there
  pauses when the chase is armed. Moving the playhead still works.
- **Timecode chase no longer stutters late in a long MP3.** Finding a late
  position in an MP3 can take 0.1 s and more; the chase took that for drift
  and jumped again on every check. It now aims ahead by that time.
- **A show that follows timecode keeps running when you leave the Shows
  tab.** Switching to LIVE or any other tab paused the chased show, and it
  stayed paused until the next song. If the song stops for another reason
  while timecode is coming in (another song was picked or started, or it ran
  out during a signal loss and the desk rolls it again), the chase starts it
  again at the right place. Parts added on the Structure tab are part of the
  chased song, which used to end at its old length. STOP still disarms the
  chase, and so does closing the window.

- **A morph onto half a group still lights it after saving.** A wire with a
  spatial subset (left half, right half, front half, back half) created its
  group, for example "PAR (left half)", without telling the fixtures. After
  saving and opening the project the group was empty and the lanes morphed onto
  it lit nothing. The fixtures are now members of the half as well; their first
  group, which decides colour, orientation and export intensity, stays the
  same. Projects saved with an empty half are repaired by morphing again.

- **The first effect deleted from its context menu comes back with Ctrl+Z.**
  Right after opening a song, "Delete Entire Effect" removed the effect for
  good: undo had nothing to restore. The deleted effect also stayed selected,
  and the next click on the timeline reported an error.

- **Undo and redo keep working after a lane was removed and brought back.**
  Undoing or redoing an effect edit on such a lane reported an error and left
  the timeline showing something else than what plays and is saved. Undoing a
  paste also always removes the pasted copy now, never the original it was
  pasted onto. When Autogen replaces the lanes of the open song, the undo
  history ends there, because it belongs to the lanes that are gone; appending
  keeps it.
- **Enter cancels an export past an open venue pre-flight.** The warning
  "Venue pre-flight incomplete" took Enter as Continue Anyway; now it is
  Cancel, and exporting anyway takes a click.
- **Undoing a lane removal puts the lane back in its old place.** It came back
  at the bottom of the timeline, and because the lower of two lanes wins where
  they drive the same lamp, the show could look different than before. The
  same goes for redo, also in the middle of a playing song.
- **Undo and redo no longer change a locked song.** Ctrl+Z, the redo shortcut
  and the Edit menu went past the lock. They now do nothing while the open song is
  locked, and the status bar says so. The history is kept: after unlocking it
  continues where it was.

- **The Stage tab's orientation panel changes only what you edit.** Any edit
  there, for example the height, switched off Invert pan and Invert tilt, so
  the head ran mirrored on the rig and in the QLC+ export; ticking one of the
  boxes did nothing at first and then hit whichever fixture was edited next.
  The boxes now show the selected fixture's own setting and a click takes
  effect at once. With several fixtures selected, changing the height no longer
  overwrites their orientation, turning them no longer overwrites their
  heights, and the invert settings stay as they are unless you click them,
  which sets them for the whole selection. The same goes for the invert
  settings in the Set Orientation dialog and the pre-flight.

- **Corrections from the venue pre-flight stay.** Orientation and height set
  in Tools > Venue Pre-Flight were put back to the old values by the next edit
  on the Stage tab, which kept showing the old ones.

- **The invert boxes on the Stage tab redraw at once.** After taking fixtures
  out of a selection with different invert settings, the box of an inverted
  head could still look unticked.

- **Lighting tables with addresses like 2.101 import correctly.** The CSV
  wizard read universe 2, address 101 as universe 1, address 2, without a
  word. "2.101" (or "2,101") now gives both when the sheet has no universe
  column, or when that column says the same. Anything else with a fraction,
  such as "2.1", is listed as a row error instead of being rounded.

- **Effect blocks without content keep their time and name.** In a project
  where no effect had any dimmer, colour, movement or special content yet,
  every effect came back at 0 to 4 seconds without a name. The files were
  saved correctly, so a project that has not been saved again since opens
  with the right times.

- **Duplicate and the JSON fixture list keep the invert settings.** A
  duplicated moving head lost Invert pan and Invert tilt, its stage layer, its
  truss and its calibration; it is a full copy now, with its own name and
  address. The JSON fixture list carries the invert settings and the
  calibration too; older lists import as before.

- **Deleting a song no longer takes another song's audio.** When two songs
  used the same file, deleting one left the other silent. The file now stays
  as long as any song uses it, also a song of another project file in the
  same folder (such as the original after Save As), and it goes when you save
  instead of at once, so closing without saving leaves the project as it was.
  Files outside the project's `audiofiles` folder are never deleted.

- **Imported songs bring their own audio.** File > Import Shows from Config
  attached the open project's file when it had the same name as the imported
  song's (`track.wav` in both), so the song played the wrong track. The
  imported file is now copied under a free name (`track-2.wav`) and the result
  message says so. With "Copy audio files" switched off, or while the open
  project has never been saved, the song refers to the original file in the
  other project; importing into an unsaved project used to lose the audio.
- **Import Shows from Config lists .lms projects.** The file dialog offered
  only .yaml and .yml.

- **Max export intensity stays set.** The value per group from the QLC+ export
  dialog was put back to 255 by every save, export and group edit. It is kept
  now, and `lichtmaschine export` on the command line uses it too. If you set
  such a value and it was lost, set it once more. Exports of projects that
  never set it do not change (the demo rigs and shows are byte-identical).
- **Opening another project no longer mixes in the previous one's groups.** A
  group with the same name took over the colour of the project that was open
  before, and empty groups made there appeared in the new project; saving
  wrote both into its file. Empty groups that belong to the project now stay
  when it is saved, until you delete them, and Import Fixture List keeps them
  when adding to the rig. A group colour in an imported JSON rig is used, also
  when the replaced rig had a group of that name.

- **Fixtures with the same name no longer overwrite each other.** Saving put
  the first one at the last one's position, height, angles and layer, and on
  the native output and in the 3D view only one of them got light. Each keeps
  its own values now; names are not changed. Projects already saved with the
  wrong positions need them set once more.
- **A renamed fixture stays connected to the Stage plan.** Moving it there
  right after the rename was lost on save. It also keeps its place in its
  groups' order, and its light: during playback it went dark while the new
  name was typed.

- **Renaming a mark takes the movements along.** Blocks in every song, copied
  blocks, blocks that undo brings back and a position staged in the Live tab
  now follow the new name; the movers used to fall back to the pan and tilt
  stored in the block. Deleting a mark that songs still aim at asks first.
  Scenes in the scene library are shared between projects and keep the name
  they were saved with.
- **Renaming a stage layer takes its truss along.** A fixture dropped on the
  truss gets the layer and its height again. Removing a layer also clears it
  from trusses and other stage elements.

- **No outdated recovery offer after a save.** Saving in the moment an
  autosave was being written left the older state behind as "newer changes".
  Recovered work of a project that was never saved is also not offered a
  second time once it is saved. A save clears only its own project's
  recovery file: unsaved work in one project used to lose its backup when
  you opened another project and saved that one.

- **Opening a project no longer marks it as changed.** The asterisk appeared
  at once and an autosave file was written, so the next open offered to
  recover changes nobody had made. What a file leaves out (group colours,
  group order, missing universes) is filled in while opening instead of on
  the first visit to the Fixtures tab. An old song whose effects are converted
  to a timeline still counts as a change.

- **DMX goes out on the ArtNet universe number you set.** On the Setup tab
  only the Target IP had an effect: the "Universe (0-based)" and "Net"
  fields were ignored and universe 1 was always sent as 0, universe 2 as 1
  and so on. The number now counts for the timeline, Live, Auto mode, the
  venue pre-flight and the visualizer. "Net" is the ArtNet subnet: each one
  counts 16 universes. Projects with the numbers the app filled in send
  exactly what they sent before (those numbers are corrected when the file
  is opened); a number you typed yourself takes effect now. If two universes
  have the same number, the second keeps the one it was sent as so far, and
  Help > Warnings says so. Auto mode's universe table starts from the Setup
  tab and remembers only the numbers you change there. A pre-flight of a
  venue file sends to the Target IP and universe numbers of that file. The
  standalone visualizer on this computer keeps showing the output while Auto
  mode or a pre-flight sends other numbers to the node, and follows a number
  you typed when you leave the Setup tab. The QLC+ export is unchanged.

- **The Shows tab's 3D preview follows the output again after Auto mode.**
  It stood still from Auto's start until the next PLAY.

- **LED bars keep their colour when a dimmer block ends before the colour
  block.** On bars without a master dimmer the colour stayed scaled by the
  dimmer effect's last frame: black after a strobe, a frozen gradient after
  a waterfall, and different after a seek.

- **Auto mode's movement speed limit is the real maximum.** Heads panned
  about 1.5 times faster than set, and tilted slower than set on heads with
  a small tilt range. The limit now follows the clock and each head's own
  pan and tilt range, and also holds when a head goes to its centre between
  two movements. If you had set it by eye, pan now looks slower at the same
  number.

- **The timecode chase follows setlist edits while it is armed.** Start
  times, song names, new parts and removed or added songs only counted after
  arming again: a moved song still fired at its old time and a renamed one
  did not start. Edits count at once now, except for the song that is
  running: it plays on in the window it was started in, and its own new
  start time counts the next time the timecode gets there.

- **Running movement shapes follow the stage plan.** A shape started on the
  Live tab kept circling the old spot when its mark, the stage element or
  the fixture was moved on the Stage tab afterwards. It moves along now,
  without starting over.

- **SOLO works.** The S button of a lane was saved but nothing listened to
  it. Now only the soloed lanes play, in playback, in the rendered video and
  in the QLC+ export, where the other lanes arrive as muted tracks. A lane
  with both M and S pressed stays silent. Check your songs for an S that was
  left on: it takes effect now. Exports of projects without a soloed lane do
  not change (5 of 5 demo rigs and 5 of 5 demo shows are identical).

- **The 3D views follow the patch.** After a change of address, universe or
  mode a fixture stayed dark in the 3D previews, or showed another fixture's
  channels, until it was moved on the stage. It follows at once now, and the
  standalone visualizer gets edits from the Fixtures tab without a detour
  over the Stage tab.

- **The standalone visualizer shows the open project.** After opening
  another project the viewer could keep the old rig: always when the feed
  had been stopped in between, and also for projects without songs.

- **New groups can be busked at once.** A group made on the Fixtures tab had
  no SELECT tile and no submaster on the Live tab until the project was
  opened again, and fixture counts and colours stayed old. The other groups
  keep their submaster levels.

- **Autogenerate keeps every section inside its own time.** In 6/8 and 7/8
  the generated blocks were twice as long as the section and ran over the
  next one, in 2/2 they stopped halfway, and in a part with a gradual tempo
  change they overran the next section or left a dark gap at the end. Phrases
  now start and end on the song's real bar lines. Songs in 4/4 and 3/4 at a
  fixed tempo generate exactly as before.

- **Autogenerate treats a repeated section name as its own section.** In a
  song structured Verse, Chorus, Verse, Chorus the later sections got the
  energy, effects and movement of the first ones, so a loud second verse
  stayed as dark as a quiet first one, and the generation report and the
  Structure tab's audio analysis showed the first section's values. Songs
  with unique section names generate exactly as before.

- **Autogenerate says what is missing when the groups are empty.** With no
  fixture in any group it showed "not enough values to unpack"; now it asks
  you to check the fixture groups and the song structure. A part whose name
  was cleared no longer stops it with "list index out of range".

- **A second QLC+ export follows the changed stage.** Movements aimed at a
  stage plane (for example Back) kept the pan and tilt values of the first
  export until the project was opened again, even after the stage size or a
  fixture height had changed. Every export now works from the current stage.
  Single exports do not change (5 of 5 demo rigs and 5 of 5 demo shows are
  identical).

- **Exporting no longer marks the project as changed.** The asterisk and a
  later recovery offer appeared after an export although nothing had been
  edited.

- **A song named PAUSE survives the export.** In older project files with the
  automatic pause show switched on, exporting replaced a song of that name
  and removed it from the project. The generated show now lives only in the
  workspace, under a free name such as "PAUSE (2)", and its MIDI trigger is
  patched in the first export already. Projects without the pause show export
  as before (5 of 5 demo rigs and 5 of 5 demo shows are identical).

- **Long strobes strobe in the QLC+ export.** A sequence had at most 512
  steps, so a strobe or another fast effect in one long block exported as
  steady light (strobe speed 4 from 32 s on), and long movements jumped twice
  a second. Blocks that would need more steps now export one exact repeat
  that QLC+ loops for the length of the block, which also keeps the file
  small; blocks that never repeat (sparkle, random stroke, colour changes
  along the way) get all the steps they need, so a workspace with minutes of
  those in one block grows.

- **Exported strobes flash evenly at every tempo.** The export timed their
  steps by the song's tempo although a strobe runs at its own rate, so away
  from 120 BPM flashes came out uneven and below it some were lost. This
  changes the export of songs with strobe blocks (2 of 5 demo shows, only
  their strobe sequences; the 5 demo rigs are identical).

- **Exported blocks change when their parts do.** Inside one effect, a second
  colour under a static dimmer was missing from the QLC+ export and came late
  under slow dimmer effects, a short movement in a long effect moved in coarse
  jumps, and an effect that starts between two milliseconds (common away from
  120 BPM) began with one dark step. Steps now begin where a block begins or
  ends, and a movement is as smooth as in an effect of its own length. The 5
  demo rigs and 5 demo shows export as before: their effects have one block
  per row, as long as the effect.

- **Master effects and scenes in the QLC+ export handle fixtures in two
  groups.** A fixture that is also in a second group was written twice, with
  two different values: Ping Pong and Random Stroke skipped it and chased a
  position that did not exist, and scenes such as Fire gave it the colour of
  its last group. It now counts once, with its first group; the same goes for
  the automatic pause show of older project files. Rigs without
  shared fixtures export as before (5 of 5 demo rigs and 5 of 5 demo shows
  are identical).

- **The master buttons of the exported Virtual Console light every fixture.**
  Master colours, scenes, Party, Pulse and Sparkle opened the dimmer only on
  fixtures whose definition calls it a plain dimmer; heads and washes with a
  "master dimmer" channel stayed dark. They now light like the colour buttons
  of their group. Fixtures with a colour wheel show the closest colour of
  their own wheel: Amber gave Yellow on the Hero Spot 60, and scenes left it
  on white. This changes every export with master presets (5 of 5 demo rigs
  and 5 of 5 demo shows, only in the master functions; 35 of them in each).

- **SNAP off places effects freely.** With the SNAP chip switched off, moving,
  trimming, resizing and drawing an effect or one of its blocks still jumped
  to the beat grid. They now end where the mouse is.

- **Lanes stay aligned when their targets change.** Giving a lane targets with
  more or fewer kinds of blocks (dimmer, colour, movement, special) shifted the
  timelines of all lanes below against their headers, and the lane's effects
  kept their old height, so the new rows could not be seen or clicked until the
  song was opened again. The same happened when fixtures of another kind joined
  the lane's group.

- **Part edits on the Structure tab reach the Shows tab at once.** Adding,
  deleting or moving a part, or changing its bars, tempo or signature, left the
  ruler, the length and the beat grid of the open song on the Shows tab as they
  were, and playback stopped at the old end, until the song was opened again.
  Lanes, undo history and a running show stay as they are. A song that the
  timecode chase is playing keeps its old length until it is started again.

- **Shift+click on an effect no longer hides a copy on top of it.** The copy
  sat exactly over the original and kept playing after the original was moved
  or deleted; the click also replaced what you had copied. Shift+drag copies
  as before. If an effect still plays after you delete it, there is such a copy
  underneath: delete it as well.

- **Copied effects go back to the lane they came from.** With two lanes of the
  same name, copy and paste put every effect on the last of them. Ctrl+V after
  "Copy Effect" always pasted onto the first lane. Both now use the lane the
  effects were copied from. Paste in the menu of a lane puts effects copied
  from one lane there, also after Ctrl+C; effects copied from several lanes
  keep their lanes. Ctrl+V can be undone now, and a new lane gets a number no
  other lane has.

- **OK in the colour dialog changes only what you changed.** On a lane that
  targets single fixtures, or groups of which only a later one has a colour
  wheel, the dialog did not offer the wheel, and pressing OK turned a wheel
  colour into RGB. The wheel is offered there now. OK without a change leaves
  the block as it is, also a slot the lane's fixtures do not have (the slot
  list is empty then), and it no longer marks the effect as edited by hand,
  which a morph would have reported.

- **Save as Riff keeps all settings of an effect.** A saved riff lost the
  direction, the chase scope, the build portion and the per-fixture phase of
  its dimmer blocks, the palette role of its colours, and the mark, plane or
  point its movements aim at. Riffs saved before play as they did; save them
  again to add what is missing. In a project without the mark or plane, a
  movement uses its stored point, or its pan and tilt. Saving also works when
  the library has no riff yet.

- **Fractions can be typed in the effect dialogs.** 22.5 degrees of phase
  offset jumped back to 22 and a strobe of 2.25 Hz to 2.2 Hz. The same was
  wrong for pan, tilt and the gobo and prism rotation; the rotations also lost
  their fraction when the dialog was opened again. The movement preview follows
  the typed value.

- **OK in the other effect dialogs changes only what you changed, too.**
  Opening the dimmer dialog on an upward waterfall or a fade out and pressing
  OK turned the direction around, the movement dialog dropped a target mark or
  plane the project does not have, showed the stored speed value as 0 and
  saved that, and all of them rounded values they show without their fraction.
  Such a target is listed in the movement dialog now.

- **Enter presses the right button in every dialog.** On opening, Enter
  pressed "Select All" in the render dialog, "Copy to clipboard" in Warnings
  and Diagnostics, a palette mode in the generator, and DRIVE in the Venue
  Pre-Flight, which moves the rig. It presses Render, Close, GENERATE and
  Close now. DRIVE takes a click or the space bar, never Enter, even when it
  has the focus. In Set Orientation Enter set the mounting to Hanging, also
  after typing an angle; it is Apply now. In the generator Enter could be
  CANCEL after Tab had passed over that button; it stays GENERATE.

- **The INVERT boxes on the Stage tab are off while nothing is selected**,
  like every other field of the orientation panel.

- **MORPH... on the Stage tab works.** The button was greyed out and said
  that morphing had not arrived yet; it opens the same screen as Tools >
  Morph to Venue now.

- **The PLACE MARK tooltip describes what the button does.** It still said
  that a click points the selected movement block at the spot; a click drops
  a mark, and Shift keeps placing.

- **The project file is called "project" everywhere.** The File menu said
  "Save Configuration" and opened a dialog titled "Save Project"; other
  messages said "config" or "config.yaml". It is Save Project, Save Project
  As... and Open Project... now, and all messages and their German texts
  follow. So do the messages of the morph report and of the pre-flight check
  before an export.

- **A song is called a song.** Dialogs, menus and tooltips still said "show"
  for one song of the setlist: "No Show Selected", "Import Show
  Structure...", "Shows to Render", the song picker on the LIVE tab, the
  song buttons in the QLC+ export options. "Show" is the whole setlist now.

- **Messages name tabs and controls that exist.** They sent you to a
  "Configuration tab" (it is Universes), a "Shows tab" and a "Show tab's
  timeline" (Timeline), a "Visualizer Server" switch (OPEN next to
  VISUALIZER in the top bar) and an "AIM click" on the Stage tab, which was
  removed.

- **One spelling and one label per action.** "Color", "center" and
  "Analyzed" are "Colour", "centre" and "Analysed" like the text around
  them. The buttons that generate a song, pop out the 3D view, copy to the
  clipboard, refresh the devices or select all or none carry the same words
  everywhere, and buttons in dialogs use sentence case. A fixture, a
  universe, a part or a palette role is deleted, not "removed" in one place
  and "deleted" in the next.

- **The movement dialog's "Position and Preview" box shows its name.** The
  "&" in it was read as a shortcut mark and drawn as an underline.

- **The LIVE tab no longer crushes its controls on a small window.** Below
  about 1000 pixels of height the SIZE buttons S, M and L were blank
  slivers, and at 720 pixels the colour swatches, position palettes and
  movement shapes covered each other. The colour and position columns scroll
  now, like the intensity and effect columns.

- **Every disabled button and check box looks disabled.** In most styles a
  button that could not be used looked exactly like one that could: PLAY
  without songs, + LANE on a locked song, INSPECTOR before a generation.
  They all go flat and grey now, in both themes.

- **The quick colour presets show what they set.** White was a black button,
  and Yellow, Lime and Cyan had white text nobody could read. The colour
  button of a song part uses the same readable text now, and has square
  corners like everything else.

- **Headlines use the condensed typeface they were designed with.** Song and
  part names, inspector titles, group names and the palette names on the
  LIVE tab came out in the normal text font.

- **Capital-letter buttons that sit side by side share one typeface.**
  MORPH... and EXPORT RIDER PDF on the Stage tab, START and STOP ENGINE on
  the Auto tab, and LOCK and DELETE on the Structure tab match their
  neighbours now. DELETE and LOCK no longer lose the edge of their first
  letter, FILL NOW has its full width back, and PLACE MARK, INSPECTOR and
  LOCK show when they are switched on. The +90 buttons on the Stage tab turn
  grey when nothing is selected.

- **The same action looks the same on every tab.** POP OUT is the
  same plain header button on the Stage, Timeline and Auto tabs, and every
  delete button in a panel is outlined in red. Filled red is left for STOP.

- **LIVE shows whole buttons on a small screen.** At 1280x720 the second
  column of the INTENSITY FX, EFFECTS and SCENES pools was cut off. They
  show one column there now and two where there is room, and the small notes
  beside the titles are only shown when they fit.

- **LIVE stays usable while a lot is running on a small screen.** At
  1280x720 a few playbacks or queued items covered each other and pressed
  QUEUE and STROBE to a line. The two lists scroll now, and the buttons keep
  their size.

- **Yes, No, Save and Qt's other button texts are German in the German
  app.** They come from Qt's own catalog, which is installed and packaged
  now.

- **The venue pre-flight is German in the German app.** The steps of the
  checklist and the warning before an export with open steps were English.
  The report of a morph stays English.

- **Nothing is cut off at 1280x720, in English and German.** The song's
  tempo, bars and duration are under its name on the Structure tab, where
  the duration used to be cut off, and RENAME SONG is RENAME. The 1/16 grid
  button on the Timeline tab stays whole when a swing is set. In German, and
  with long audio device names, the window was wider than the screen. The
  group rows of the Auto tab no longer run out of their panel in German.

- **Dialogs do not squeeze their fields.** The options of the QLC+ workspace
  export scroll when the screen is too small for them (in German the number
  fields were cut in half), and OK and Cancel stay in view. The RGB / WHEEL
  switch of the colour dialog shows its whole text.

- **Delete and Remove mean different things.** What is destroyed is deleted
  (a stage layer, a stage element, a lane); Remove is left for taking
  something out of a list or a group.

- **Button colours have one meaning.** On the main tabs, green is PLAY,
  filled red is STOP, and the filled orange button is the main action of the
  tab. + LANE is a normal outlined button now, the x that deletes a lane is
  outlined in red like every other delete button and has a tooltip, and the
  AUTO button of the input gain no longer competes with FILL NOW.

- **TAP is big enough to hit in time.** The button that takes the tempo from
  your taps is at least 64 x 36 pixels on AUTO and LIVE. It was about half as
  wide.

- **The button that confirms a dialog is always the accent-coloured one.**
  It was plain in many dialogs and green in the render dialog. The buttons
  of the orientation dialog are in the same order as everywhere else.
  In German the second button now says "Abbrechen"; it said "Cancel" in
  nearly every dialog.

- **Drop-downs, number fields and check boxes show their usual marks.**
  Drop-downs and number fields have arrows, a ticked box has a tick, and a
  box that is only partly on (several fixtures that disagree, or a group
  with some of its fixtures picked) shows a dash instead of looking empty.
  Radio buttons are round. The same boxes appear in lists. The angle fields
  of the orientation panel are wide enough for their value.

- **The 3D views are right on a scaled display.** At 150 or 200 percent
  display scaling the orientation preview was small in the lower left corner
  and its rings could not be grabbed where they were drawn, and the main 3D
  view was blurred with its axis cross in the middle of the stage.

### Removed

- **Unreferenced `resources/lightbulb.png`** (1.4 MB).
- **Dead code.** The pre-v3 timeline tab module (`gui/tabs/shows_tab_timeline.py`),
  `utils/make/make_channel_groups.py`, `utils/to_xml/chaser_functions.py` and
  `utils/step_utils.py` are gone, together with about 80 functions, methods and
  classes nothing called (among them the `setup_to_xml` CSV readers, the
  device-manager preference IO, `compute_beat_features`,
  `create_master_rainbow_scene` and the legacy glow-beam pair). No behaviour
  change; rig and demo show exports are byte-identical.
- **Unused imports.** 182 imports nothing used are gone (105 in production,
  77 in tests), including the importer-less `export_aim_dmx` re-export in
  `utils/to_xml/unified_sequence.py`. No behaviour change.
- **pandas dependency.** Nothing imports it any more; it is gone from
  `requirements.txt` and `environment.yml`.
- **Legacy per-fixture `group` key on save** (multi-group stage 5). Saved
  configs (YAML and .lms) carry only `groups`; files that only have `group:`
  still load. Files saved by 1.5.6 need Die Lichtmaschine 1.4.0 or later (the
  first release that reads `groups`). The CSV rig sheet and JSON fixture list keep their `group`
  column (the primary group), and exports are byte-identical.
- **`Fixture.group` compat property.** Code reads the primary group via
  `config.models.primary_group_name()` and writes `fixture.groups`.
- **Code only tests still used**: the unused `PlaybackEngine`
  (`timeline/playback_engine.py`), `get_direction_for_tilt_calculation`,
  `format_target`, `StageView.remove_selected_items`, the single-still morph
  preview `render_pair` (the screen renders strips) and `LiveEngine.kill_prefix`.
  No behaviour change.
- **`utils.orientation.beam_direction_stage`**, an unused helper for the
  pan/tilt home beam direction left over from the reverted 2026-07-12
  mounting-preset table. No behaviour change.
- **The movement block's "Interpolate from previous position" option**
  (`interpolate_from_previous`). It was stored on every movement block (on by
  default) and shown in the movement dialog, but no playback or export code
  ever read it; overlapping movement blocks now crossfade (v1.7), which is
  what blending between positions means. Saves no longer write the key: schema
  step 2 -> 3 (`config/migrations.py`) drops it from older project files on
  load. A re-save loses those lines and bumps `schema_version`; where two
  movement templates differed only in this option, they now merge into
  one, so the block table can shrink too. Riff files that carry it still load, and a riff re-saved from the app
  leaves it out. Rig and demo show exports are byte-identical.
- **Deprecated `LightBlock.duration` and `parameters` fields.** Nothing read
  them and saved files never contained them (only copy and paste carried
  them). Old data that gives a block a `duration` instead of an end time still
  loads. Saves and exports are byte-identical.
- **The second song player** (the sounddevice `AudioEngine`, `AudioMixer` and
  `PlaybackSynchronizer`), which only ran when pygame failed to start. Live
  audio input (Auto mode, LTC) still uses sounddevice.
- **The Audio Input group in Audio Settings.** Nothing read its values; live
  input is chosen on the Auto tab.

## [1.5.5] - 2026-10-13

Version 1.5.0 never shipped as a final release: its alpha went out on
2026-07-27 and the release stalled on two hardware checks. This release
folds the finished 1.5 work (focus geometry and world-space aiming, show
morphing to a new venue, the pre-flight screen, palette roles, marks)
together with the 1.5.5 hardening pass (correctness, thread-safety and
lifetime fixes, export / native playback parity). Coming from 1.4.0,
everything below is new.

### Added

- **The patch cable follows your cursor.** Pulling a wire in Morph to
  Venue used to show nothing until you had already dropped it; now the
  cable is drawn from the source chip to the cursor for the whole drag,
  so you can see what you are about to connect.

- **Four ways to un-patch, three of them new.** Removing a connection
  was only possible by right-clicking an edge chip, which nobody found.
  Every patch now carries a visible **×**; a patch can be focused and
  removed with Delete or Backspace; the wire itself can be clicked to
  select it (it highlights) and removed with Delete; and a patch can be
  dragged off its row to pull it out, the way you would unplug a cable.
  The right-click menu is unchanged.

- **Unpatch everything, at three scopes.** An **Unpatch all** button
  beside Auto-suggest clears the whole plan (handy when a suggestion
  prefills wiring you did not want); each target group that has
  incoming patches grows an **UNPATCH** button that clears just that
  row; and right-clicking a source group offers to unpatch everything
  it feeds, however many targets it fans out to. Removing more than one
  patch at a time asks first.

- **Undo and redo in the patchbay.** Every patch edit can be taken back:
  wiring, unpatching, auto-suggest, unpatch-all, locks, modes,
  transforms and priorities. Undo and Redo buttons sit in the patchbay
  header (with Ctrl+Z / Ctrl+Y while the patchbay has focus), and each
  button says what it will undo. Actions that feel like one gesture undo
  as one step: a fan-out that took one drop takes one Ctrl+Z, and an
  auto-suggest that wired thirty patches comes back in a single press.
  This is the patchbay's own history, separate from the timeline's.

- **The morph preview scrubs the whole song.** RENDER SCRUB now renders
  a frame every 2 seconds across the selected song for both rigs, and
  the slider flips through them instantly instead of showing the single
  moment you happened to render. This costs barely more than the old
  single frame did: rendering walks the song to the frame you asked
  for, so one late frame already paid for all of them. A 4:39 song
  renders both rigs in about 18 seconds, once.

- **Marks, one job per place.** The Stage tab's AIM button became
  **PLACE MARK**: click the plan and ONE mark lands there, ready to
  rename, and the mode disarms so the next click does not drop another
  one. Shift-click to keep placing a row of them. Placement follows
  Snap to grid, like everything else you position on the plan. That is all it does now - marks are the rig's geometry, so
  the Stage tab places and moves them, the movement block dialog picks
  which mark a block aims at, and the Live tab's POSITION pool points
  real movers at one. Aiming used to create an invisible one-off
  coordinate AND assign it to whatever was selected in the timeline,
  which meant selecting a block in one tab and clicking in another.
  Clicking an existing mark selects it instead of stacking a duplicate
  on top. Shows authored with the old coordinates keep working
  unchanged.

- **Marks reach the Live tab straight away.** A mark added while the
  app is running used to be invisible in the POSITION pool until the
  project was reloaded. Now dropping a mark and pointing the movers at
  it is a two-step pre-show rig check, with no show running.

- **The Live tab owns the SMPTE chase now: input, arm and watch.**
  The fade row's SYNC cluster grew the sync INPUT picker (moved off
  the Structure rail - the physical input is a venue concern that
  changes with the rig, not show structure; the choice still saves
  with the project, and a saved device shows even when its interface
  is not attached), an ARM chip (the same chase the Structure tab
  arms; both stay in sync) and an inline timecode readout: while
  armed, the last received SMPTE timecode shows next to SYNC LTC in
  the LED readout voice, with LOCKED / FREEWHEEL / NO SIG at a
  glance. Arming without the setlist in SMPTE sync mode explains
  itself in the status bar instead of silently failing. Render Show
  to Video moved from its one-action Render menu into Tools.

- **Every Live pool is per-group now - a full look per group.** The
  INTENSITY FX and MOVEMENT SHAPES pools work like the POSITION pool:
  touching a key applies it to the selected groups, each group runs
  its own dimmer pattern/shape simultaneously (own loop length, own
  pause), and everything keeps running on its group after deselection
  - build a complete individual configuration per group (colour,
  position, intensity, shape); scenes stay the one whole-rig
  override. Touching a key every selected group already runs releases
  it there. Each group tile reads its running look, the ACTIVE
  PLAYBACKS rows tag their group set (PAUSE freezes exactly that
  key's groups, KILL releases only them), the programmer bar lists
  the selection's keys, and a group joining an already-running
  pattern starts in phase with it instead of restarting anyone. The
  riff-backed pools scroll instead of overflowing their column when
  the library grows.

- **The EFFECTS pool fires composite looks; a COLOUR FX pool cycles
  the colour.** Each EFFECTS cell is now a COMPOSITE macro - one grab
  sets a coordinated intensity FX and movement shape on the selected
  groups at once (colour stays with the swatch), so you build a look
  without touching three pools. Ten composites split into LOOPS
  (sustained) and HITS (short and punchy); firing one shows up in the
  running stack as its intensity + shape parts, and each group tile
  names the composite it holds. New below the colour palettes: a
  COLOUR FX subsection whose RAINBOW look cycles a moving hue across
  the selected groups (overriding the static swatch), the same
  per-group, touch-to-release contract as the swatches.

- **Finished songs can be locked against accidental edits.** A LOCK
  chip on the Structure tab's song header (next to RENAME SONG and
  DELETE) and on the Timeline toolbar - where it replaces the SAVE
  button, which had been a relic since edits started syncing to the
  project automatically. While locked, every timeline and structure
  edit refuses -
  blocks cannot be added, moved, resized, renamed, deleted or edited
  (keyboard shortcuts, drag, context menus, Ctrl+wheel speed and the
  block dialogs included), lanes cannot be added, removed, renamed or
  retargeted, parts and song rename/delete grey out, autogenerate and
  the movement-to-world-targets conversion skip the song. Playback,
  export, morphing, the setlist and the lane mute/solo toggles stay
  fully live, and copy/save-as-riff keep working - the lock protects
  content, not operation. The Shows tab shows a LOCKED tag in its
  footer and refuses with a statusbar note; the flag persists in the
  project file (older files load unlocked, unlocked songs stay
  byte-identical), and a morphed copy of a locked song starts
  unlocked - it is new work.

- **Auto mode shows what the microphone hears - and can turn it up.**
  A live INPUT LEVEL meter on the Auto screen (dB scale, -60 to 0)
  runs as soon as the tab opens, engine started or not, so "does it
  react to sound" is a glance instead of a full engine start. Beside
  it a GAIN slider (-20 to +20 dB, centre 0) amplifies or dampens the
  signal before analysis - a too-quiet source becomes usable by the
  engine - and AUTO measures the last two seconds and sets the gain
  once, aiming peaks at -12 dBFS (it refuses on silence rather than
  amplifying an empty room). The gain persists with the Auto settings;
  the meter reads the true input, not the analyzer's self-normalizing
  energy, and timecode input is untouched. The device is released
  whenever the tab is out of sight.

- **Pause lights between songs (minimal pause-look engine).** While
  the LTC chase is armed and no song is playing, the output arbiter's
  pause slot renders the current setlist entry's pause look - and the
  next timecode-fired song simply covers it (the pause merges below
  playback), so "hold until the next trigger" needs no teardown.
  Rendered modes: a SceneLibrary look by key (new PauseLook mode
  "scene", with the scene's colour, groups and mover aims, scaled by
  the level percent), warm white, and blackout (a claim to zero, so
  it beats the editor's full-white idle floor too). "Hold last" and
  "ambient loop" stay data-only until the full conductor lands. The
  Structure tab's pause rows and mode menu know the new mode.
- **Scenes can aim the movers.** A Scene optionally carries per-group
  positions in the Live POSITION pool's namespace ("mark:<spot>",
  "preset:cross", ...): staging the scene colours its groups AND aims
  their heads in one tap, an explicitly held position still wins on
  its group, and the aim releases with the scene. The pause-look
  engine renders scene aims through the exact same code path as the
  busk layer, so a pause scene points the rig identically.
- **Movement blocks can aim at the world, and old shows can convert.**
  Three authoring surfaces for the new world-space movement targets:
  the movement block editor's target picker now offers, besides named
  spots, the stage's bounding planes and a read-only display of an
  ad-hoc world point; the Stage tab gained an AIM toggle - click the
  stage plan to point the movement block selected in the Show timeline
  at that exact spot (Shift keeps the current target height); and
  Tools > Convert Movement to World Targets... traces where every
  legacy pan/tilt movement block's beam actually lands on the stage
  and writes that point as the block's world target, after showing a
  full per-block report (skipped blocks - e.g. beams pointing at the
  sky - and groups whose fixtures land far apart are called out).
  Pan/tilt values stay as fallback in all three paths.
- **Morph to Venue: take a show to another rig.** Tools > Morph to
  Venue... opens a full-window screen (not a dialog: the shell nav
  stays usable, so you can check the Stage tab or the timeline
  mid-morph and come back - leaving keeps the in-progress plan, and
  the menu resumes it) that adapts the open show to a different
  venue's rig: pick the venue project, wire the patchbay by dragging a
  source chip onto a target capability or by click-then-click (each
  source lane stream docks onto target groups of the same capability -
  INTENSITY, COLOUR, POSITION, BEAM - incompatible targets grey out
  while a wire is pending - with per-wire transforms like mirror,
  phase offset, intensity scale and stage-half subsets, plus
  regenerated movement for rigs that gained movers), review the
  coverage table and the full morph report from a dry run, then commit
  and save the morphed show as a new project. Patch plans save as
  reusable `*.morphplan.yaml` files per venue - reload one to re-morph
  after fixing the master show, with locked target lanes left untouched
  and any hand-edited blocks listed before they are replaced. An
  auto-suggest button prefills the wiring by lighting role; nothing
  routes without confirmation, and discarding the screen changes
  nothing. The review step also carries a side-by-side preview: pick a
  song, scrub to any moment, and RENDER PREVIEW shows the original
  show on the source rig next to the morphed show on the venue rig as
  two stills (rendered on demand in the background; a side without a
  usable GL context or an empty song shows a placeholder instead of
  failing).
- **Colour palette roles are editable.** The colour block editor gained
  a ROLE picker: tag a block with a palette role ("primary", "accent",
  or any name you type) instead of leaving it a hard-coded literal, and
  EDIT PALETTE... manages the song's role-to-colour table with swatch
  pickers. Changing a role's colour re-skins every block tagged with it
  across the song immediately - the indirection that also lets the
  venue morph route colour as intent instead of copying literal values.
- **Venue pre-flight: a checklist that drives the rig.** Tools > Venue
  Pre-Flight... (also offered right after a morph commit) generates the
  on-site checklist from the show itself - flash tests per patched
  group, aim checks per mover group and spot, focus capture, RGB colour
  sanity, gobo steps, a final scrub-through - and DRIVE puts the rig
  into each test state over ArtNet (full-white flash, movers aimed at
  the real spot, stepped pure colours) while a playing show keeps the
  output for itself. CORRECT ticks and advances; INCORRECT opens the
  fix (the orientation editor for aim problems, pointers to the right
  tab for patch/colour problems) and re-tests the same item; CAPTURE
  stores trimmed focus/zoom into the fixtures' calibration in the
  project - never into the show. The checklist saves next to the
  project and resumes after interruptions, and exporting a `.qxw`
  while it is incomplete (or completed before the last config change)
  now warns hard - in the app with Continue Anyway / Cancel, on the
  headless export CLI as a stderr warning.

- **Six house-rig fixture definitions joined the bundled library**,
  hand-authored from the official manufacturer manuals (committable
  and portable, unlike GDTF Share downloads): Expolite TourLED 42CM
  (Ar1.S), Litecraft LED StudioPAR 25x3W (3ch), Cameo Q-Spot 15 RGBW
  (9CH), Cameo ROOT PAR 6 (D12CH), Cameo ROOT PAR 4 (D10CH), and the
  Cameo HydraBeam 4000 RGBW as a per-head definition - one 56-channel
  bar patches as four independent 14-channel moving heads, so each
  head aims from its own stage position (PAN 540 / TILT 270 from the
  manual drive the solver and the export).

- **GDTF definitions fetch themselves.** After a project loads, the
  app quietly pulls GDTF files from GDTF Share for the fixtures the
  project uses (so the visualizer renders native 3D models instead of
  procedural chassis) - when the machine is online and a Share account
  is stored, and never otherwise: an offline venue laptop behaves
  exactly as before. Only exact-identity matches are taken, and a
  downloaded file is kept only when its internal identity matches and
  it offers the channel footprint the fixtures are patched with - a
  GDTF swap changes the fixture's whole definition, so anything less
  strict could silently re-map the DMX wire.

### Changed

- **Morph to Venue patches group to group, once for the whole setlist.**
  The patchbay used to list every song's lanes separately, so the same
  wire had to be drawn again for each song: a real 12-song gig needed
  293 edges to express 39 actual wires. Edges now key on the fixture
  group itself, so the source column is one row per group and a single
  wire covers every song in the set. Per-song overrides remain for a
  song that genuinely differs. Existing plans are converted on load and
  say what they collapsed. Note that a converted plan can render MORE
  than it used to: where the old per-song wiring left a song out, that
  song now follows the same routing as the rest.

- **Help > About is a branded card now.** The generic message box
  became a real dialog: rotor glyph and wordmark with the slogan, a
  short body paragraph, the rating plate (the same verifiable facts
  as the README banner - protocols, sync, compatibility, version,
  license, platforms - from one shared source, shipped items in full
  text colour and outstanding ones dimmed), and the domain as a
  clickable link.
- **Live pool cells read like names, not file keys.** Riff and scene
  names double as library keys ("intensity_crescendo_8bar"), and the
  Live pools displayed them verbatim - underscored, unwrappable and
  clipped mid-word. Every operator-facing label (pool cells, running
  playback rows, the queue, the programmer bar) now reads underscores
  as spaces, the cell text word-wraps onto extra lines, and the cell
  font dropped a point so long single words fit the cell width. Keys
  stay raw everywhere - staging, resolution and lookups are untouched.
- **The README banner speaks facts now.** The banner's side column
  became a rating plate - protocols (ArtNet / E1.31 / DMX at 44 Hz,
  LTC/SMPTE chase), compatibility (GDTF / DIN SPEC 15800, QLC+),
  version, license and platforms - instead of adjectives. Both the
  banner and the GitHub social preview render from
  `scripts/render_brand_assets.py` using the bundled brand fonts, with
  the version stamped at render time.
- **The bundled demo rigs and shows now ship in the native `.lms`
  format** (the content stays YAML; the files carry the current
  schema: `songs:` + `setlist:`, compact block tables, stable lane
  ids, group fixture order). Exports from the converted demos are
  byte-identical to before, and legacy `.yaml` projects keep loading
  everywhere - a legacy-format copy of the mid-size demo is preserved
  as the loader's regression fixture.

- **The Live surface can start the show it busks over.** A SHOW strip
  on the busk screen: pick a song (setlist order, same list as the
  Shows tab), PLAY/STOP, and a position readout showing where the
  show is - so busking over a running timeline no longer needs a trip
  to the Shows tab. The strip is a remote for the Shows tab's own
  transport: PLAY contends for the playback slot exactly like the
  Shows tab's Play button, and STOP is the operator's STOP (it also
  disarms an armed LTC chase).

- **Playback no longer saturates the UI thread.** During playback the
  ~30 FPS visual tick fully repainted every timeline stripe's canvas -
  measured at 4.1 seconds of paint work demanded per second on a real
  project. Four fixes: moving the playhead now invalidates only narrow
  strips around the old and new line; the grid painters cull to the
  exposed region (parts and steps are time-ordered, so a 9 px strip
  costs a handful of lines); the audio waveform renders its peak
  polygon once into a cached pixmap and ticks just blit the exposed
  slice; and the waveform peak cache moved from a multi-second,
  non-atomic JSON blob (an interrupted write corrupted it forever,
  forcing re-analysis on every song load) to an atomic binary format
  that round-trips in milliseconds. Net: the per-tick paint cost
  dropped about 6.5x, and song loads with a warm cache skip analysis
  entirely.
- **Real-sized projects stopped stuttering.** Three UI-thread costs
  that scale with project size ran on timers and made everything feel
  laggy on real projects (a 400 KB show froze the UI for ~1 s every
  15 s while editing, plus a ~50 ms hitch every 5 s even idle):
  project files now parse and write through PyYAML's libyaml C
  extension when present (identical file format, several times
  faster - opening a big project drops from ~1.5 s to ~0.4 s), the
  crash-recovery autosave moved off the UI thread (the UI only takes
  a ~10 ms snapshot; serializing and the atomic write happen on a
  worker), and the unsaved-changes marker fingerprints the project
  via pickle instead of a Python-level full-content walk (~6x). On
  machines whose PyYAML lacks libyaml everything keeps working on the
  old path, just slower.

- **Audio playback no longer runs a pointless drift timer.** The audio
  synchronizer checked every half second for "drift" by comparing the
  audio position with its own reading from half a second earlier, which
  always looked like drift and fed a signal nothing listened to. The
  playhead already follows the audio clock directly, so the check and
  its timer are gone; playback is unchanged.
- **A hanging test fails instead of stalling the run.** Every test gets
  a 120 second budget (new test dependency `pytest-timeout`); one that
  blows it, for example on a modal dialog nobody closes, has every
  thread's stack printed and its test process ended (under `-n` the run
  carries on without that worker), where it used to sit until the CI
  job's one-hour limit.
- **Release builds run the full test suite first.** The release
  workflow calls the Tests workflow and only builds and drafts a release
  once it is green.
- `tests/README.md` documents the end-to-end tier and the current
  suite runtimes.
- **The roadmap is current again.** `ROADMAP.md` gains a v1.5.5
  section listing what this release fixes and the structural work it
  leaves for later, its release-plan banner and branch note describe
  where things actually stand, and it quotes the 1.5.0 release date the
  changelog carries. The docs no longer claim the export hash check
  needs Python's random generator seeded. A test keeps the quoted
  release dates in line with the changelog.
- **Importing part of the audio package no longer loads the GUI.** The
  `audio` package imported its Qt waveform widget, the audio device
  layer and everything else up front, so the headless `morph` command
  and autogen pulled in Qt widgets just to analyse a song. The package's
  names now load on first use; `from audio import ...` works as before.
- The song to Show exporter lost about 700 lines of code nothing called
  any more (old step-timing helpers, an RGB conversion and a movement
  step generator that the shared effect path replaced). All five demo
  show exports are byte-identical before and after.

### Fixed

- **Tagging a colour block with a palette role now colours it.** Picking
  a role only recorded the intent: the block kept its old colour until
  the palette editor happened to be opened and accepted again, so
  tagging a white block "secondary" left it white and read as the role
  doing nothing. The role's colour is applied on OK, and the sliders
  show it the moment you pick the role. A role the palette has no entry
  for yet leaves the colour alone.

- **Selecting a sub-block deselects the previous one.** Clicking a
  colour or dimmer block inside one clip left the previously selected
  sub-block highlighted in another clip, so several looked selected at
  once, and Escape did not clear them.

- **Editing a colour palette re-skins every tagged block on screen.**
  Changing a role's colour updated all its blocks, but only the one
  whose dialog was open repainted - the others kept showing the old
  colour until a scroll or a song switch.

- **Delete removes a mark selected on the stage plan.** It only worked
  while the MARKS list itself had keyboard focus, so selecting a mark
  on the plan and pressing Delete did nothing. Fixtures are left alone
  deliberately - the stage plan has no undo.

- **A saved pre-flight no longer breaks New from Template.** Saving a
  venue pre-flight next to a rig put a sidecar file in the templates
  folder, which then listed as an empty starter project.

- **The morph review page's coverage table looks like the rest of the
  app.** The area below the last row painted white under the dark
  theme, and the columns left dead space instead of filling the width.

- **The test suite no longer leaks every widget tree it builds.** The
  standard UI-fixture teardown (`deleteLater()` followed by
  `processEvents()`) freed nothing: `processEvents()` does not deliver
  `DeferredDelete` when no event loop is running, so every tab and
  dialog a worker ever built stayed alive. Since applying a theme
  re-polishes every widget in the application, each later theme apply
  walked a bigger pile of dead widgets until it crashed - the CI
  access violations in the Live tab tests, and the earlier
  offscreen-Linux segfaults. There is now a suite-wide flush.
  Side effect: the unit suite runs in 34 s instead of 193 s.

- **Audio inputs that refuse 44.1 kHz work now.** Arming the SMPTE
  chase (or Auto mode) on an onboard microphone input failed with
  "Invalid sample rate" - many Windows inputs only accept their
  native mixer rate. Audio capture now falls back to the device's
  native rate (then 48 kHz), and the LTC decoder and the Auto
  analyzer follow the rate the stream actually runs at. The failure
  message, when everything is refused, names the rates it tried.
- **"Build the show" can finally be crossed off.** The Home
  checklist's last step read a lane list attribute that does not
  exist on the timeline model, so it silently saw every project as
  empty and never checked - no matter how many shows were built. It
  now reads the real attribute; loading a project with timeline
  blocks completes the checklist 5 / 5.
- **The Auto screen's SETUP button no longer collapses.** Opening the
  SETUP disclosure into a right-column splitter pane without room
  (easy to reach - the pane split is remembered per machine) crushed
  the toggle to a thin unlabelled bar and left no space for the
  settings themselves. The button now carries a hard height floor, and
  the toggle grows the lower pane to fit the disclosure (borrowing
  from the collapsible 3D preview) and puts the split back the way it
  was on close.
- **Visiting the Structure tab no longer re-decodes the song's
  audio.** Every tab activation re-ran the whole song load, which
  re-decoded the current audio file and re-analyzed its waveform on
  two background threads - wasted work on every visit, and on a brief
  visit the waveform row was still stuck in its loading paint. The
  audio lane now skips a load whose file is already loaded or loading;
  the explicit LOAD buttons still always reload (the file on disk may
  have changed).
- **Startup stopped narrating itself.** The console printed a pair of
  "RenderEngine: Updating stage size" lines for every redundant
  stage-size application (three embedded 3D views x construction,
  config rebind and song load - six-plus pairs before the window was
  up), plus per-fixture colour-wheel parse counts and per-song audio
  resolution traces. Unchanged stage sizes now return without doing
  or saying anything (each engine's GL init re-applies its size, so
  nothing can miss an update), and the remaining traces moved to the
  debug log per the silent-fallback audit's taxonomy - audio
  resolution FAILURES still surface in Help > Warnings as before.
- **The app fits a 720p screen.** The Live tab's palette pools and
  the Structure tab's centre column demanded so much minimum space
  that the window's enforced minimum grew to 1462x1020 - on a small
  laptop the window simply hung off the display. Explicit small-
  screen floors on those two containers let them compress instead;
  every tab is now pinned at 1280x720 by per-tab fit checks, golden
  screenshots of the squeezed layouts, and a window-level "fits a
  720p display" test.
- **The packaged app starts on double-click.** The windowed build has
  no console, so sys.stderr is None - and faulthandler.enable() at
  the top of main.py raised RuntimeError before any window appeared.
  Launching from a shell inherits console handles, which is why every
  CLI check passed while a plain double-click died. Without a stderr
  the native-crash dumps now go to a file in the app log directory.
- **Exporting a rig with an unconfigured universe no longer crashes.**
  A universe whose output was never set in the Setup tab (script-built
  rigs carry an empty output dict) killed the whole .qxw export with
  KeyError 'plugin'; it now exports the Universe without an Output
  element - a normal QLC+ workspace state, outputs get patched on the
  desk. Configured universes are byte-identical.
- **The packaged app ships the scene library.** scenes/ was missing
  from the PyInstaller bundle, so a frozen build had an empty SCENES
  pool - which would also have silenced a scene-mode pause look.
- **Moving heads no longer twitch in the visualizer when output
  broadcasts.** With no universe Target IP the arbiter broadcasts the
  yoke-converted hardware frame, and its always-on loopback mirror
  carries the solver-convention frame for the local viewer - a viewer
  on the same machine received BOTH and rendered whichever packet
  arrived last, flipping every mover between two poses of the same
  aim 44 times a second (pan 170 vs 127, tilt 42 vs 127 at the idle
  floor). The viewer's ArtNet listener now locks each universe to one
  sender: loopback preferred (the mirror is the authoritative feed
  for a local viewer), anything else first-come with a 1.5 s silence
  failover, so following QLC+ or a remote desk still works.
- **Plane-targeted movement blocks now play natively.** The movement
  editor has offered the stage's bounding planes as targets since the
  world-target work, and export and Auto mode rendered them - but
  timeline playback never handed the planes to its renderer, so a
  plane-targeted block silently fell back down the priority chain on
  the wire. The playback controller now feeds the stage planes at
  startup, on song switch and on fixture rebuilds, keeping all three
  consumers of a plane target in parity.
- **Morph provenance survives saving.** The .lms serializer dropped
  LightBlock.provenance ("morphed:...", "hand_edited"), so after a
  save/load a re-morph could no longer list which hand-edited blocks a
  replace would destroy. Provenance now rides on each block's compact
  entry (it is per-instance state and can never live in the dedup
  template); files written before this change load as authored, and
  projects without morph provenance are byte-identical.
- **A project's shows_directory heals when it moved machines.** The
  field stores an absolute path verbatim, so a hand-copied project
  carried the other PC's user directory forever. Loading now points a
  non-existent stored directory at the config file's own directory;
  an existing directory is kept (legacy layouts point it elsewhere on
  purpose).
- **Loading an audio file no longer crashes on a project from another
  machine.** The Shows tab copied freshly loaded audio into
  `<shows_directory>/audiofiles/` - but a project that travelled by
  hand carries the OTHER machine's absolute `shows_directory`, and
  creating it walked the missing parents into a PermissionError
  (`C:\Users\<other user>`). The copy now goes through the config's
  audio bundle dir (`<config dir>/audiofiles/`, the same place loading
  already resolves from), and any bundle failure downgrades to a
  Help > Warnings entry while the show keeps referencing the original
  file.
- **Dimmer-only lanes no longer crush their controls.** A lane whose
  fixtures render only intensity (e.g. Sunstrips) draws a single
  50 px sublane band, and the timeline grid took that as the whole
  row height - the lane name and the mute/solo chips were clipped
  beyond reach. Grid rows now reserve the header's minimum control
  height; the sublane band keeps its geometry at the top of the row.
- **The setlist morphs with the show.** A venue target without its own
  setlist ended up with all the morphed songs but no running order -
  no triggers, nothing for the LTC chase to fire. The morph now adopts
  the source setlist (order, triggers, pause looks) filtered to the
  morphed songs; a target that already has a setlist keeps it, since
  venue-local running order wins over the master's.
- **Spot-anchored movement survives the morph.** Movement blocks that
  aim at a NAMED spot (marks, drum riser, solo positions) carried the
  spot name onto the venue rig, where no such spot exists - and a
  dangling spot name fell back to the raw pan/tilt authored for the
  OLD rig's movers, pointing the venue heads anywhere but the stage
  (and sometimes straight up, since those raw values are meaningless
  on a different mount). Two fixes: the morph now bakes the source
  spot's position into a world point when the target rig lacks the
  spot (a same-named target spot still wins, so venue re-aiming keeps
  working), and playback's target resolution follows its documented
  priority chain - a spot name that does not resolve continues to the
  world point instead of jumping to manual values.
- **Morphed songs keep their audio.** The morph rebuilt each song's
  timeline with fresh lanes and silently dropped the audio file
  reference - a morphed show arrived at the venue with silent
  timelines. The reference now carries over (fresh lanes, same
  music).
- **The morph patchbay's capability gating now works on real
  projects.** Group capabilities were only honoured when a config
  carried them pre-stored - which no loaded project does - so every
  target group offered all four capabilities (a static PAR group
  happily accepted POSITION wires). Capabilities are now detected from
  the fixture definitions; fixtures whose definitions cannot be found
  keep the conservative assume-everything fallback.
- **Morphing a multi-song project no longer drowns in errors.**
  Timeline lanes belong to one song each, but the morph compile
  treated every edge as applying to every song and reported "source
  lane not in this song" for each cross-song combination - a 12-song
  project produced over a thousand bogus errors and the commit stayed
  disabled. Edges for another song's lanes now skip that song
  silently; an edge whose lane exists in no song at all still fails
  plan validation loudly. (The bundled demo shows have a single song
  each, which is why this never surfaced before.)

- **Dragging an effect's edge trims it; Alt-drag stretches it.** The
  edge handles on a timeline effect never changed the show: the right
  edge did nothing, the left edge only moved the outline, and the
  handles could hardly be grabbed. Now grab either end of the effect's
  header strip: a plain drag trims the effect, cutting sub-blocks at the
  new edge and removing the ones left outside; holding Alt stretches
  every sub-block around the opposite edge, so a 4-bar build becomes an
  8-bar one. Both snap to the beat and undo in one step.
- **Shift-drag copying a block copies it where you drop it.** The
  original block's sub-blocks stayed at the drop position while its
  outline jumped back, and the copy's sub-blocks landed a second drag
  distance further along. Both now end up where they belong.
- **Dragging a block during playback no longer glitches the output.**
  Moving or resizing a block while the show played could send one frame
  in which the block was half moved, which often restarted its effect
  for a frame. The output now waits for the edit, or the edit for the
  frame, so every frame sees the block either before or after the move.
- **Quitting during a GDTF Share auto-pull no longer crashes.** The
  background fetch that runs after a project load could still be
  downloading when you closed the app, and closing then tore down a
  running thread, which ends the process abruptly. Quitting now cancels
  the fetch and exits at once. Downloads also land in the fixture
  folder only once complete and checked, so an interrupted fetch can no
  longer leave a broken or unchecked definition behind for the next
  start to load.
- **The QLC+ export matches the rig on colour.** Fixtures with a lime
  emitter got no lime in the exported workspace, and a part with a
  dimmer block but no colour block exported RGB fixtures at full white
  while native playback leaves them dark. The export now writes lime
  and leaves the colour alone when no colour block is set, like the
  rig. None of the demo rig or show exports change.
- **A CSV rig sheet keeps every group a fixture belongs to.** Exporting
  the rig as CSV and importing it again put each fixture in its first
  group only, losing secondary groups and the lanes that use them. The
  sheet now has a `groups` column listing every group separated by `;`
  (first = primary); the `group` column still carries the primary, so
  older sheets import unchanged and older builds still read new ones.
  A hand-written sheet or a venue table in the CSV import wizard can
  also list several groups in its group column, `Front;Side`.
- **The colour editor has an explicit RGB / WHEEL switch.** On a fixture
  with both RGB and a colour wheel or macro channel (a Stairville par in
  8-channel mode, say) the editor stored every colour as a wheel colour,
  even when you only moved the RGB sliders, so the rig played the
  macro's colour instead of your mix. The Color Wheel section now has an
  Output switch: RGB drives the colour mix and leaves the wheel alone,
  WHEEL sends the chosen slot. New blocks start on RGB; fixtures without
  RGB channels (wheel-only movers) are locked to WHEEL as before. Blocks
  saved as wheel colours keep that until you flip the switch, so check
  colour blocks on RGB fixtures with a macro channel in existing shows.
- **Movement in the `.qxw` export keeps the rig's speed in any time
  signature.** A movement's speed counts in beats on the rig (4 beats
  per bar unit, whatever the meter), but the export measured the bar in
  the song part's time signature, so in a 2/4 part the exported circle,
  fan or figure-8 ran twice as fast as on the rig (and 3/4, 6/8 or 7/8
  parts were off too). The export now counts beats the same way. Only
  shows with movement in parts that are not 4/4 export differently; the
  demo shows and rigs are all 4/4 and unchanged. Live output is
  unchanged.
- **Pixel bars and sunstrips animate their cells in the `.qxw` export.**
  The app runs every dimmer effect along a bar's or sunstrip's cells (a
  chase runs down the bar, a fill fills it, a pulse ripples along it),
  but the export did that only for sparkle and waterfall, and only on
  RGB pixel bars: every other effect, and every effect on a sunstrip,
  exported one level for the whole fixture, so in QLC+ those fixtures
  lit up evenly. The export now treats bars and sunstrips exactly like
  the app does, cell by cell, for every effect. Exports of shows with
  bars or sunstrips change and can get noticeably larger (each cell
  carries its own value): `band_midsize`, `club_band`, `dj_edm` and
  `festival_mainstage` in `demos/shows/` export differently,
  `theatre_static` and the demo rigs do not.
- **Waterfall now cascades on pars, washes and movers.** On fixtures
  without segments the app played a waterfall as a plain static look,
  although the Waterfall riff promises a cascade across the group and
  autogen puts it on par groups too; the `.qxw` export did cascade, but
  with a jumbled, per-fixture offset instead of a sweep. Both now run
  one clean sweep across the lane's fixtures, one beat per fixture at
  speed 1, with the same fading tail as on a pixel bar ("down" starts
  at the last fixture of the lane, "up" at the first). Live output
  changes wherever a waterfall sits on fixtures without segments, and
  so do exports of shows that use one; the demo shows and rigs do not,
  their exports are unchanged. Pixel bars are unchanged.
- **`conda env create -f environment.yml` solves.** The file asked
  conda-forge for packages it does not carry under those names: `pyqt`
  there is the Qt5 binding, and the audio libraries are published as
  `python-sounddevice` and `pysoundfile`. PyQt6 now comes from pip (the
  same wheel `requirements.txt` and CI use), the audio packages use
  their conda-forge names, and `nodefaults` keeps the Anaconda channels
  out of the solve. The README's install section explains the
  `CondaToSNonInteractiveError` that recent Miniconda installs raise
  before any create, and the ways around it (Miniforge needs none).
  A test now keeps `environment.yml` and `requirements.txt` listing the
  same packages and version floors.
- **The screensaver tests no longer fail depending on test order.** Two
  of them (the status bar position and the same-phase-same-frame check)
  failed on Linux whenever no earlier test in the same process had
  registered the brand fonts: the screensaver then rendered in a system
  fallback font, which is taller (the clock reached into the status bar
  at the test's 960x540) and anti-aliases the 72px clock slightly
  differently on its first paint. The tests now register the brand fonts
  the way the app does at startup, and a new test checks that the clock
  and wordmark really resolve to IBM Plex Mono and Barlow Condensed. The
  screensaver itself is unchanged.
- **Sparkle no longer reseeds Python's shared random generator.** The
  live sparkle effect, which runs on the output thread 44 times a
  second, and the sparkle paths of the `.qxw` export reset the global
  random generator for every value they drew, so any other code drawing
  random numbers at the same time got a predictable, constantly reset
  sequence. Each draw now uses its own generator; the sparkle pattern
  itself is the same value for value.
- **A `.qxw` export is the same file every time.** The Sparkle master
  preset picked its bright fixtures from the shared random generator
  without seeding it, so exporting the same project twice could produce
  two different workspaces. It now uses its own fixed-seed generator.
  The demo export hashes are unchanged: the new seed reproduces what the
  hash check used to get by seeding the shared generator itself, which
  it no longer needs to do.
- **The `.qxw` export plays the effects the app plays.** The exporter
  kept its own copy of every dimmer and movement effect, and the copies
  had drifted from what the app sends to the rig. Fade, cascade, fill
  and throb exported as a static look; linear sweep and fan exported as
  a parked head; pulse ignored "phase offset per fixture"; diamond,
  square, triangle and bounce ignored the movement phase offset; a
  single-fixture wave ran in the opposite phase; and sparkle (on any
  fixture) and the pixel-bar waterfall drew their randomness from the
  fixture's position in a list, so the exported twinkle was a different
  one from the app's and two groups' bars could twinkle in lockstep. The
  export now evaluates the same effect functions as native playback, at
  each QLC+ step, and throb, fade and cascade get enough steps to show
  their shape. A movement block whose spot name the project does not
  know now aims at its target point in the export too, as it already
  did in the app. A new test compares the export against native
  playback effect by effect.
  Exports of shows using these effects change accordingly: all five
  demo shows (`demos/shows/`) export differently, while the demo rigs
  checked by `scripts/export_hash_check.py` (no shows) are unchanged.
- **New fixture definitions are picked up without a restart.** Changing
  a fixture library folder in Settings, downloading from GDTF Share or
  the automatic GDTF fetch on load refreshed the fixture library, but
  several places that remember what they read from it did not: fixture
  capabilities in the 3D view, the pan/tilt conversion and travel range
  used on the wire and in the export, and the fixture data sent to the
  visualizer kept the old answer, including "fixture not found", until
  the app was restarted. All of them are now refreshed together. The
  pan/tilt conversion also no longer remembers "not found" at all, so a
  mover whose definition arrives mid-session aims correctly as soon as
  it is there.
  Fixture capabilities now follow the pan/tilt conversion in never
  remembering "not found" either.
- **A group only offers what its fixtures' patched mode can do.** The
  colour, movement, dimmer and special sublanes a group gets, and the
  colour wheel offered in the colour editor, were worked out from every
  channel the fixture definition declares in any mode. A Hero Spot 60
  in 8 Channel mode (no colour wheel) offered a colour sublane whose
  values went nowhere, and an RGB edit on a 6 channel par was stored as
  a colour wheel pick because the par's 8 channel mode has a wheel
  (harmless until the par was re-patched to that mode, when the block
  silently switched to the wheel colour). Both now read the channels of
  the mode the fixture is patched in, the same channels the app drives
  on the wire; a mode name the definition does not know keeps the old
  whole-definition behaviour. In the `.qxw` export this removes the
  colour preset scenes (nine empty colour scenes plus a blackout) and
  their Colors buttons in the virtual console for groups whose mode has
  no colour channel: the `band_midsize`, `festival_mainstage` and
  `dj_edm` demo rigs and demo shows export differently because their
  LED Matrix Blinder group is patched in the dimmer-only 26-Channel
  mode. That group's console frame shrinks to its dimmer slider, and
  later function IDs and frame positions shift with it; show tracks
  are unchanged.
- **Editing during playback can no longer drop or restart effects on
  the wire.** The output thread reads the timeline 44 times a second
  while you edit it. Deleting a block during playback could make the
  output skip the block after it for one frame, so that block's effect
  restarted from the beginning; adding a universe mid-show could cost a
  whole output frame; and a seek landing in the middle of a frame could
  start blocks at one time and render them at another. Playback now
  works from a copy of what it reads, taken at the start of each frame,
  and a seek waits for the frame in progress.
- **Busking while the Live tab changes no longer drops output frames.**
  Releasing a swatch, RELEASE ALL or a project reload at the wrong
  moment could make the Live busk layer fail for that frame, so the
  rig briefly showed the show underneath. The busk layer now renders
  each frame from its own copy of the Live state.
- **Stopping or closing output cannot leave a stale frame behind.** When
  the output loop was slow to stop (more than a second), the final
  blackout went out first and the late frame after it, so the rig could
  hold a lit look after OUTPUT was switched off; the late frame could
  also be sent into an already closed socket, and switching output back
  on could leave the old loop running next to the new one. A loop that
  misses the stop deadline is now abandoned for good and never sends
  again, and the blackout is always the last frame on the wire.
- **Auto mode's riff display cannot freeze the engine.** The Auto engine
  told the Auto tab about newly selected riffs while still holding its
  internal lock, so a display update that asked the engine anything
  back would hang Auto mode. The notification now goes out after the
  lock is released.
- **The SYNC chip cannot show a stale timecode state.** When the LTC
  input was stopped while its reader thread was mid-update, that update
  could arrive after the stop and leave the chip reading locked
  (`SYNC LTC`). Status updates from the reader and the stop are now
  ordered, so the chip ends on `SYNC LTC · NO SIG`.
- **Help > Warnings groups warnings correctly.** A warning raised on
  another thread (the output loop, a loader) while you exported or
  loaded a project was listed under that export or load. Each operation
  now collects only the warnings of the work it actually ran.
- **Reconnecting the standalone visualizer keeps the new connection.**
  Disconnecting and reconnecting quickly could let the old connection's
  receiver, still shutting down, close the new connection and report
  the visualizer as disconnected although it had just connected.
- **Saving can no longer destroy the project file.** Save and Save As
  emptied the file before writing the new contents, so a crash, a full
  disk or an error part way through the write left a truncated or empty
  project behind (the crash-recovery autosave already wrote safely).
  Saving now writes a temporary file next to the project and swaps it
  in only once it is complete; if anything goes wrong the previous file
  is untouched. A project saved through a symlink keeps the link, an
  existing file keeps its permissions, and a read-only file is still
  refused rather than replaced.
- **A project saved by a newer version opens.** A fixture, mark, stage
  layer, stage element, MIDI device or pause-show entry carrying a
  setting this version does not know made the whole load fail. Unknown
  settings are now skipped and listed once per kind in Help > Warnings;
  everything else loads as before.
- **Selecting a group on the Stage tab selects all of its fixtures.**
  Clicking a group in the Stage tab's library selected only the fixtures
  that have it as their first group, so a fixture that is also in a
  second group stayed unselected when you clicked that second group,
  although the row counted it.
- **Autogenerate writes to the song you started it on.** Generation runs
  for a while in the background, and its lanes used to land on whichever
  song was open when it finished: switch songs mid-run and the new song
  got the other song's light show (on the Timeline tab next to its own
  lanes, or replacing them). The result now always goes to the song the
  run was started for, even if you renamed it meanwhile; when that song
  is not open the lanes are written into it and the confirmation names
  it, and a song deleted mid-run (or a project loaded) discards the
  result with a message. The generator also works from its own copy of
  the rig instead of the live project, and the default Crowd and Stage
  spots it creates for a project without spots are added only when you
  keep the result. The lock is checked on that song, not the open one.
  On the Structure tab, AUTOGENERATE SONG... no longer stays stuck on
  GENERATING... when the song was locked mid-run or the run ended
  without a result, and switching songs mid-run no longer re-enables it
  (a second click could start a second run over the first, which could
  crash the app). After an error the Timeline tab's AUTOGEN button
  stays disabled on a locked song.
- **Closing Render to Video mid-render no longer crashes the app.**
  Closing the dialog while a video rendered could destroy the render
  thread while it was still running, which ends the process. Closing
  now cancels the render and waits for it to stop. Cancel also stops
  the rest of the queue instead of moving on to the next song (Render
  becomes clickable again once the cancelled render has wound down), a
  cancel clicked just as a render starts is no longer lost, and a
  render that fails with an error is reported as failed instead of
  leaving the dialog stuck in its rendering state.
- **Adding a fixture whose definition fails to load no longer hangs.**
  The "Loading ..." dialog waited for a signal the background load sent
  only when it succeeded, so an error while loading the definition left
  the app waiting forever. It now closes either way, and the error is
  listed in Help > Warnings.
- **Switching songs while audio loads is safe and does not freeze.**
  Loading a song's audio while the previous song's file was still
  decoding froze the window until that decode finished, and the
  previous file then still arrived. Opening a song without audio while
  another song's audio was loading let that audio land on the new song.
  The old load is now left to finish in the background and its result
  ignored. The same applies to the waveform analysis, where a second
  analysis started over a running one could crash the app. Quitting
  the app now also waits for such a background load, and for an
  autogenerate run still in progress, instead of crashing on exit.
- **The automatic GDTF fetch on project load works from a snapshot.**
  It read the project's fixture list from a background thread for the
  whole length of the download, so adding, removing or re-patching a
  fixture meanwhile could make it skip a fixture, check the wrong mode
  or fail. It now reads a copy taken when it starts.
- **The 3D previews stop drawing while nobody can see them.** The
  Stage tab, the show timeline and Auto mode each keep a 3D preview,
  and the Stage tab an orientation preview as well; all of them redrew
  30 to 60 times a second from startup on, also on screens that were
  not open. They now draw only while visible and pick up straight away
  when their tab is shown again. The orientation preview also no
  longer builds and throws away the beam direction line on every frame.
- **The 3D previews release their graphics memory cleanly.** Their
  GPU resources were freed without first selecting the preview's own
  graphics context, so on quit the release could hit another preview's
  context or none at all, and the Stage tab's previews were never
  released. Every preview now releases with its own context selected,
  on quit and when the graphics context goes away, and the orientation
  preview builds the shape for a newly picked fixture type in its own
  context too. What the previews show is unchanged.
- **The orientation preview no longer leaks graphics memory.** Each
  time the Stage tab's orientation preview switched to another fixture
  type (selecting a par after a mover, say), it freed only part of the
  old fixture's shape and kept the rest in graphics memory for the rest
  of the session. It now frees all of it. What the preview shows is
  unchanged.
- **The visualizer feed notices when its port is taken.** When port
  9000 could not be opened (typically another program already listening
  on it), the feed failed silently but still counted as running, so the
  VISUALIZER button opened a viewer with nothing to connect to and the
  next press "stopped" a feed that never started. The failure is now
  known before the button decides anything: no viewer is launched, the
  feed reports as not running, the reason is listed in Help > Warnings,
  and pressing the button again retries.
- **The visualizer feed no longer garbles messages under load.** A
  viewer's own connection thread (its initial setup and the heartbeat)
  and the app (show and config updates) could write to the viewer at
  the same moment, mixing two messages into one unreadable line, and a
  viewer that had just connected could get an update before the setup
  it refers to. Writes to each viewer now take turns, a new viewer gets
  its setup before anything else, and one slow viewer no longer holds up
  the others.
- **The audio engine reports its position about every 100 ms, as
  intended.** It only reported when the frame counter happened to land
  on an exact multiple of 4410, which with the usual 512-frame audio
  blocks meant once every 25 seconds, and never after a seek to an odd
  position. Playback itself was not affected.
- **The Generation Inspector no longer shows stale match scores.**
  Moving into a section where the selected group made no decision, or
  clicking such a group, left the previous section's scores on screen.
  The panel now shows its empty state instead. Section and group names
  containing `&` or `<` also show correctly in the section info panel.
- **A song without timeline lanes is reported correctly on export.**
  Help > Warnings said the song was left out of the `.qxw`, but it is
  exported as an empty show (and its Virtual Console button works); the
  warning now says so. Demo export hashes are unchanged.
- New smoke tests cover the previously untested Generation Inspector,
  the song to Show export, the audio engine and its playback
  synchronizer, the rudiment registry, the mesh builder, the
  visualizer feed server, and the shader, axis gizmo and depth-mask
  code of the 3D view.

## [1.4.0] - 2026-07-15

### Fixed

- **Exported movement patterns now trace the right figure on real
  rigs.** A `.qxw` export converted only the CENTRE of a moving-head
  pattern to the real fixture's yoke and layered the shape's offsets
  on top in the app's internal convention - a mix of two coordinate
  conventions that traced a distorted figure in QLC+ playback. Every
  sequence step is now computed internally first and converted whole,
  so QLC+ moves the heads exactly like the app's native output (which
  was hardware-verified). Rigs without moving heads export
  byte-identically, as before.
- **The 3D stage was a mirror image of the real stage.** The renderer
  mapped stage coordinates by swapping two axes, which is a reflection,
  not a rotation - so the whole scene was flipped. Beams still landed on
  their targets inside the mirror, which is why it went unnoticed, but
  against reality it read as "everything is backwards": aim a mover at a
  spike mark and it appeared to hit the mark's mirror image; aim at the
  audience and the beam flew toward the back of the stage. On top of
  that, the default camera sat behind the band. Both are fixed: the view
  is now a faithful copy of the stage, seen from the audience. DMX
  output is unchanged by this fix.
- **Moving heads aimed to the wrong place on real hardware.** The
  pan/tilt values sent to a physical fixture were computed in the app's
  internal yoke model, which differs from how a real moving head is
  built - so a fixture told to point straight down at a target aimed
  flat/horizontal instead. Native ArtNet output now converts each
  moving head's pan/tilt to the real fixture's yoke on the way to the
  node, so aimed positions and spot targets land where intended. The
  3D visualizer already showed the correct aim and is unchanged; the
  rig now matches it. **Verified on a real moving head** (bench
  protocol: rest/tilt/pan reference poses plus four aimed targets, all
  landing) - which also calibrated the rotation direction of the
  physical pan/tilt axes against the model. (QLC+ export still uses
  the old convention - a known follow-up.)
- **All four wall mounting presets were swapped with their opposites.**
  Wall-back faced upstage, wall-front faced the audience, wall-left
  faced stage left (a right-wall mount) and vice versa. All corrected;
  projects saved with the old values are fixed automatically on load.
- **QLC+ export aims moving heads like the app does.** Spot targets,
  position presets and the Virtual Console XY-pad presets in exported
  workspaces now use the fixture's real pan/tilt ranges and the real
  yoke conversion, so QLC+ playback lands beams where the app and the
  rig do. Exports of rigs containing movers change accordingly;
  mover-less rigs are byte-identical as before. (Animated movement
  patterns still oscillate in the old value space around the corrected
  centre - a known refinement.)
- **`.qxf` movers aim correctly too.** Fixtures without a GDTF
  definition get the standard real-yoke treatment on the wire and in
  the export, the same convention verified on hardware - real moving
  heads are built that way regardless of definition format.
- **The universe's Target IP now drives native ArtNet output.** It was
  honoured only by the QLC+ export - the built-in output always sent to
  broadcast, which on a machine with more than one network interface
  leaves via the default one and never reaches a node wired to a
  second NIC (the classic 2.x.x.x ArtNet network). Output now unicasts
  to the configured node IP (re-read whenever output is toggled or
  playback starts), with a broadcast mirror so the local visualizer
  keeps receiving. No IP configured keeps the old broadcast behaviour.
- **Live position palettes aim with 16-bit precision.** The busk
  layer's position claims now write the pan/tilt fine channels with the
  real 16-bit remainder instead of zero. Coarse-only aim quantizes a
  540-degree pan to about 2 degrees per step - roughly 18 cm of drift
  at a 5 m throw; with the fine bytes the aim resolves to the
  fixture's true precision.
- **Aimed beams missed their targets on GDTF fixtures.** The aiming
  math and the GDTF geometry describe two different yokes: the solver
  aims with the beam perpendicular to the pan axis at tilt centre,
  while a GDTF tree (like a real moving head) has the beam along the
  pan axis at tilt centre. Feeding the solver's pan/tilt into the GDTF
  chain unchanged pointed the head - and its light cone - somewhere
  else entirely, so position presets and spot targets never landed.
  The renderer now converts between the two conventions at the GDTF
  chassis, verified closed-loop: a hanging mover aimed at a stage spot
  through the real solver, DMX and render chain hits it to within a
  few thousandths of a degree.
- **GDTF fixtures rendered upside down.** GDTF authors a fixture
  hanging from its attachment point (the geometry tree extends downward),
  while the app's own fixture bodies are authored standing - so the
  mounting flip that hangs a standing body turned GDTF meshes the wrong
  way up: a hung rig rendered standing, with its beams firing at the
  ceiling (and effectively invisible in the 3D view). GDTF geometry is
  now rotated upright on load when it is authored hanging, so hanging
  and standing read correctly and the beams point where they should.
  Floor-standing GDTF fixtures (bars authored upward) are untouched.
- **The visualizer says where the audience is.** "AUDIENCE" is written
  on the apron at the front edge of the stage, so the orientation of the
  3D view is never in doubt.

### Added

- **Silent fallbacks now speak up (Help > Warnings).** For years the
  app printed problems to a terminal nobody has open and carried on:
  a lane skipped on export, a fixture definition that would not
  parse, missing audio, a dead ArtNet socket. Those paths now report
  into a structured warnings panel - the last operation (export,
  project load) called out on top, full session history below,
  copyable for bug reports, everything mirrored into the log file.
  The export "Success" box now says when the workspace was created
  WITH warnings and opens the panel directly; a failed project load
  finally shows an error dialog instead of silently keeping the old
  project; repeated failures (a 44 Hz output error) fold into one
  counted entry instead of a storm. The headless CLI export prints
  the same warnings to stderr for scripts and CI. Exported files are
  byte-identical - only the reporting changed.
- **Import any CSV lighting table.** Real venues hand over whatever
  spreadsheet they have; the new wizard (File > Import Lighting Table
  (CSV), or the topbar import button, which now offers the choice of
  QLC+ workspace or CSV) takes it as-is. Delimiter (comma, semicolon,
  tab), text encoding (UTF-8 or Windows/Excel umlauts) and the header
  row are detected automatically, with manual overrides and a raw
  preview. Then each rig field picks the CSV column that feeds it,
  auto-guessed from the header names (manufacturer and model are
  required, everything else optional), with a live preview of the
  mapped result. The last page shows the rig resolved through the
  fixture library, exactly like Import Fixture List: known models get
  their real mode lists, models the library does not know are marked
  clearly instead of silently dropped, and bad rows are listed. A
  "position" column (FOH truss, LX1...) becomes a stage layer, so hang
  positions survive into the stage setup. Replace or add to the
  current rig, same as the fixture-list import - and nothing changes
  until IMPORT is confirmed on that last page; Cancel anywhere leaves
  the project untouched.
- **Help > Diagnostics.** One copyable markdown block for bug reports:
  app/Python/Qt versions, platform, OpenGL renderer, detected audio
  host APIs, ArtNet output state, project path and log folder. Every
  probe is guarded - on a machine where a subsystem is broken (exactly
  the machine that needs this), the report shows the error string for
  that row instead of failing to open.
- **GDTF Share, in-app.** The fixture browser grew a GDTF SHARE tab:
  log in with your own gdtf-share.com account, search the catalog
  (manufacturer uploads ranked first), and download definitions
  straight into your GDTF directory - they appear in the library list
  immediately, ready to patch. The catalog is cached for a day and
  stays browsable offline. Credentials are never written in
  plaintext: the username lives in the app settings, the password
  only in the OS credential store (Settings > GDTF Share Account,
  with a TEST LOGIN button) - without a credential store it is kept
  for the session only. Share terms hold as ever: definitions are
  fetched per user, never bundled with the app. Dropping `.gdtf`
  files into the fixtures folder manually keeps working.
- **An honest unsaved-changes asterisk.** The project name in the
  topbar (and the window title) now carries a Reaper-style ` *`
  whenever the project differs from what was last manually saved -
  regardless of where the edit happened: fixtures, stage, structure,
  timeline, dialogs. Previously the marker only tracked timeline
  block edits, so most changes never showed it. Autosave's crash
  backups deliberately do not clear it - only Ctrl+S does. Edits in a
  never-saved project read "UNTITLED *", and hovering the name says
  what the asterisk means.
- **Shows chase incoming SMPTE timecode (LTC).** Set the setlist's
  sync mode to SMPTE, give songs an SMPTE start time, pick the audio
  input carrying the timecode and press ARM CHASE in the Structure
  tab: each song fires the moment the incoming timecode reaches its
  start time, and the playhead follows the signal from then on -
  joining mid-song, following desk locates, and quietly re-syncing
  when drift builds up. A dropped timecode cable never stops the
  show: playback freewheels and re-locks when the signal returns.
  While armed the desk is the master (Play is disabled); STOP is the
  escape hatch and disarms. The Live tab's SYNC chip reads SYNC LTC
  with the lock state and the last received timecode. Frame rates
  24/25/30 and 29.97 drop-frame are detected automatically from the
  signal. No timecode hardware is needed to try it: the decoder ships
  with a generator (`utils/timecode/write_ltc_wav`) that renders a
  timecode WAV to play into the line-in from a phone or DAW.
- **Live colour swatches reach colour-wheel fixtures.** A busked swatch
  on a mover without RGB emitters (colour wheel only, like the Varytec
  Hero Spot 60) used to light the fixture white at best - the wheel
  channel was never driven. The busk layer now steers the wheel to the
  nearest matching slot, the same mapping timeline playback uses.
- **The Live INTENSITY FX pool plays bundled dimmer patterns.** Every
  dimmer rudiment the timeline knows ships as a bundled riff - Pulse,
  Wave, Chase, Sparkle, Heartbeat, Strobe Burst, Stroke, Throb,
  Ping-Pong, Waterfall, Fill, Random Stroke, Fade and Cascade - and
  loops on the selected groups at the live tempo, on its own playback
  slot, so a dimmer pattern runs underneath a colour effect from the
  EFFECTS pool at the same time. Same contract as effects: second
  touch releases, PAUSE freezes, KILL clears. A held colour swatch no
  longer flattens the pattern: the swatch keeps the colour while the
  pattern drives the dimmer (FLASH still forces full), and fixtures
  running a pattern get their shutter opened even with nothing else
  busked - both found on the bench.
- **A STAGGER fader for movement shapes.** Next to the S/M/L size
  chips: at 0 the selected heads trace the shape in unison, raising
  the fader fans them around the cycle (100 spreads them evenly), for
  wave-like sweeps instead of lockstep movement. Changing it restages
  the running shape live.
- **The Live MOVEMENT SHAPES pool moves real movers.** The placeholder
  cells became the ten movement rudiments (circle, figure-8, diamond,
  square, triangle, lissajous, sweep, bounce, random, fan). Touching
  one loops the shape on every selected mover group at the live tempo,
  anchored at the group's held position palette (stage CENTRE when
  none is held) - hold a position to place the orbit, touch the shape
  to spin it, touch again to release. Shapes claim only pan/tilt, so
  they run dark until something opens the fixture. The orbit is
  measured in real meters on the stage, not in DMX travel: S/M/L SIZE
  chips choose a 0.4 / 0.75 / 1.5 m radius around the anchor, and the
  beam stays that close to the target at any throw distance (the
  first cut orbited a fraction of the fixture's full pan range, which
  dwarfed nearby targets - found on the bench).
- **The tempo RESET button resets the tempo.** It used to clear only
  the invisible tap history, which read as a dead button; it now snaps
  the BPM back to 120 as well.
- **The Live EFFECTS pool plays riffs for real.** Touching an effect
  loops its riff on every selected group at the live tempo: TAP
  changes the speed mid-play without a phase jump, re-selecting
  groups moves the effect to them, the queue's GO fires the next
  staged effect, PAUSE freezes the pattern mid-pose (and keeps
  streaming that pose), KILL and a second touch release everything to
  the show underneath. Explicit palette touches still win on top: a
  held swatch overrides the running riff's colour on that group.
- **Colour swatches release on second touch.** A busked colour could
  only be replaced or panic-cleared with RELEASE ALL - touching the
  held swatch again did nothing, and since an explicit swatch
  deliberately outranks a scene, a stuck colour also blocked the scene
  on that group. Swatches now follow the same toggle contract as
  position palettes: touching the swatch every selected group already
  holds releases it, and the group falls through to the active scene
  or the show underneath.
- **The Live SCENES pool makes real light.** Touching a scene applies
  its colour to the groups it lists - whole-rig, independent of the
  current selection, under the same submaster/strobe treatment as
  swatches. An explicitly touched swatch still wins on its group, and
  a second touch releases the scene to whatever plays underneath.
- **Touching a palette with nothing selected now says so.** Colour and
  position palettes are selection-scoped; touching one with no group
  selected used to be pure silence. The programmer bar now flashes
  "NO GROUP SELECTED" for a moment instead.
- **OUTPUT turns on with one press.** The topbar's OUTPUT switch needed
  two clicks when nothing was running yet, because it flipped a stored
  flag that started out claiming output was already on. It now derives
  the toggle from the actual output state (the same cure the
  VISUALIZER button received earlier).
- **The local visualizer always receives output.** Every merged frame
  is now also sent to the local machine (loopback), regardless of what
  the universes' Target IPs say - previously, output aimed at a
  hardware node could leave the 3D viewer dark, since broadcast is not
  reliably heard locally on machines with several network interfaces.
- **FLOOR position preset.** The Live tab's POSITION pool gained a
  Floor preset - every selected mover aims straight down at the deck
  beneath it, the natural rest for a hanging rig (Ceiling remains its
  standing counterpart).
- **The visualizer respects a mover's real tilt travel.** A hanging
  moving head cannot point at the ceiling, but the 3D view pretended it
  could; rendered pan/tilt now clamps to the fixture's physical ranges
  exactly like the values sent to the rig, so an out-of-reach target
  pins at the travel limit in both places identically.
- **Undo / redo on the timeline.** Ctrl+Z / Ctrl+Y now cover the Shows
  tab: adding, moving, resizing, deleting and pasting effect blocks, and
  adding or removing whole lanes. A multi-block delete undoes in one
  step, and a moved or resized block is now saved (that edit previously
  slipped past auto-save). Switching songs starts a fresh history.
- **Untangle and Compact for DMX addresses.** Right-click the patch
  table for two one-shot repairs: **Untangle addresses** fixes address
  conflicts by moving only the offending fixtures to the nearest free
  ranges (fixtures that can stay put do - including the lower-addressed
  half of an overlapping pair), and **Compact addresses** repacks each
  universe to consecutive addresses with no gaps, keeping the order.
  Fixtures that genuinely cannot fit are left alone and named.
- **Riff tags.** Riffs can carry tags: right-click a riff in the
  library rail for Edit Tags (comma-separated), the tags show on the
  riff card, and the rail search matches them - a query starting with
  `#` (like `#chorus`) searches tags only.
- **BUILD look in the standalone visualizer.** A BUILD chip in the
  viewer's header lights the whole received rig with a synthetic look
  (dimmer up, shutter open, pan/tilt centred - the same look the
  in-app 3D preview uses while building) so mounting orientation and
  beam direction can be checked without playing a show. Live DMX is
  ignored while the chip is on; switching it off returns the view to
  the real output (dark until data arrives).
- **Native `.lms` project files.** Projects now save with the `.lms`
  extension (Die Lichtmaschine project); Save and Save As default to it,
  and a bare typed name gets `.lms` automatically. The file is still
  plain YAML inside, so nothing about the format changed - your existing
  `.yaml` projects open exactly as before and can be re-saved as either.
  Passing a project path on the command line (or double-clicking a
  `.lms` file once it is associated with the app) opens it on launch;
  registering that association still needs a manual step until an
  installer ships.
- **Your own fixture library folders.** Settings > Fixture Libraries...
  points the app at a personal GDTF directory and a personal .qxf
  directory. Definitions found there are picked up by the fixture
  browser (tagged [GDTF] / [user]) and take priority over the shipped
  ones - your corrected file wins over the bundled copy of the same
  fixture. The defaults live in the per-user app data folder, so a
  packaged install never needs write access to its own directory.
- **Headless QLC+ export.** `python main.py export show.yaml --out
  venue_a.qxw --qlc-version 5.2.1` writes the workspace without opening
  the app (no display needed) - for scripted setups and exporting many
  venue variants in one go. `--no-vc` skips the Virtual Console,
  `--dark-mode` flips its background, and with no `--out` the workspace
  lands next to the config.

- **The Live tab's POSITION pool aims real light, per group.** Select
  fixture groups and touch a position palette - a computed preset
  (CENTRE, AUDIENCE, CROSS, FAN OUT, CEILING, one per placed drum
  riser / keys / FOH / mic stand) or a spike mark from the Stage tab -
  and the selected groups' moving heads aim at that stage-space target.
  Each group holds its own position (aim one group at the drums while
  another washes the audience); touching the same palette again releases
  that group's pan/tilt back to the running show. Positions claim only
  pan/tilt, so movers can be pre-aimed while dark, and the aim respects
  each fixture's mounting, orientation and its definition's physical
  pan/tilt ranges (from GDTF or .qxf data, with 540°/270° assumed when
  the definition declares none). Native ArtNet playback aiming at spike
  marks and stage planes now honours those true ranges too.

- **A Settings toggle for the timeline sub-lane labels.** The faint
  dimmer/colour/movement/special labels drawn on each sub-lane were
  restyled to the brand, and Settings now has a "Show timeline sub-lane
  labels" switch to hide them (they stay in the code, off is one click).
- **A Live tab.** The touch-palette busking surface (North Star layout
  3b): pick fixture groups, apply colour palettes painted in their real
  colour (with a fade time), per-group submaster faders with flash, a
  grandmaster, strobe and a dead blackout. A tempo cluster (a BPM readout
  with TAP and RESET) sets the rate reference, and a SHOW / LIVE mode
  toggle marks whether a predefined show runs underneath the busk (the
  surface stays live either way; the show engine is a later pass).
  The centre is a five-pool grid: colour, position, intensity FX, plus an
  EFFECTS pool listing the riff library (selection-scoped, greyed with no
  selection) and a SCENES pool backed by a new scene library (whole-rig
  looks spanning multiple groups, always live; predefined scenes arrive
  later). The right column carries a dual queue: fired effects and scenes
  stack up as ACTIVE PLAYBACKS rows (pause and kill per row, the running
  show pinned on top in SHOW mode), and a QUEUE latch reroutes palette
  touches into a NEXT UP list that a GO button fires in order; RELEASE ALL
  is the panic release. Position/movement and intensity-FX pools are laid
  in and marked as arriving next. Drives an in-memory live state (with a
  grand x sub output resolve); live DMX output is a later pass.
- **A fuller timeline grid and percentage swing.** The grid snap now
  ranges from coarse to fine: 4, 2, 1, 1/2, 1/4, 1/8, 1/16 (4 and 2 place
  a line every 4 and every 2 beats; the fractions subdivide the beat). A
  SWING dropdown (0/25/50/75/100%) shifts the off-beat grid lines toward
  a triplet feel by that amount, so blocks snap to swung positions; 100%
  is the full triplet, beat and bar lines are unaffected.
- **Drag to reorder show parts.** In the Show Structure tab, drag a part
  card onto another to move it there, in addition to the Move buttons.
- **Autosave with crash recovery.** While you work, unsaved changes are
  written every few seconds to a backup file next to the project (Reaper
  style). Ctrl+S writes the project and clears the backup. If the app
  stops before a save, the unsaved work is offered back to you: at the
  next launch (for the session you were in, saved or brand-new) and again
  whenever you reopen that specific project. The manual "UPDATE CONFIG"
  button on the Universes tab is gone: edits apply live and are
  autosaved, so there is nothing to push by hand.
- **F7 opens the pause screen** (screensaver). F11 stays fullscreen; F
  and L remain the Stage tab's own zoom/layer keys.
- **The standalone visualizer wears the brand.** The viewer window
  boots with the app's fonts, dark theme and icon; the stock grey
  toolbar became the brand header (rotor glyph, wordmark, VISUALIZER
  tag, CONNECT / RESET VIEW / HELP as chips) and the status bar reads
  in mono caps with the theme's own state colors and the brand
  separator. The 3D scene itself is untouched.
- **One press opens the visualizer.** The VISUALIZER button used to
  need two presses: a stale "enabled" flag from startup made the
  first press a silent no-op. The toggle now derives from whether the
  feed is actually running, so the first press starts it and launches
  the viewer.
- **The topbar chips say what they do: OUTPUT and VISUALIZER.** The
  ArtNet chip is now the OUTPUT master switch and reads streaming
  truth (it shows ON whenever anything is on the wire, Auto included),
  and enabling it no longer locks Auto mode out - the timeline claims
  the exclusive output slot only while it actually plays, so you can
  switch output on, busk on the Live tab, then start Auto without
  being refused. Pressing play while Auto holds the output explains
  itself and keeps the audio running. The cryptic "Vis" dot became a
  VISUALIZER chip with a labelled OPEN/STOP button: OPEN launches the
  standalone visualizer and starts its feed in one click (no more
  "would you like to launch it?" dialog), the status readout shows
  the connected-viewer count, STOP ends the feed.
- **OUT and SYNC readouts in the Live tab.** Two status chips sit next
  to the tempo cluster in the LED-readout voice: OUT shows what is
  actually on the wire - protocol, universe count and a live activity
  dot fed by the output loop's frame counter - with a per-universe
  wire-mapping tooltip, and flags universes configured for E1.31/DMX
  USB (native output is ArtNet-only for now; those settings are
  honoured in the QLC+ export). SYNC names the clock reference -
  internal TAP today, external sources when the v1.7 engine slaves
  the clock. The DBO kill switch now reads its state (quiet red
  outline idle, filled red while armed) and FLASH - like every chip
  of its kind - fills in the accent while held.
- **The Live tab makes real light.** With ArtNet output enabled, the
  busk surface now drives the rig: applied colour palettes (split
  swatches alternate across a group's fixtures), submaster levels,
  FLASH and the strobe reach DMX through the output arbiter's LIVE
  layer, riding on top of whatever plays underneath - a group you
  touch overrides the show for exactly its channels, RELEASE ALL hands
  them back seamlessly, and untouched groups keep playing the show.
  The Live GRAND fader and DBO cap all output, timeline and Auto
  included. The idle floor follows the shell: SETUP/SHOW keep the rig
  visible for authoring, the LIVE section idles to blackout. Still
  data-only until their own milestones: position presets (pan/tilt
  math is v1.5a) and the effects/scenes pools (the v1.7 engine).
- **Computed position presets return to the Live pool.** The POSITION
  pool's new PRESETS subsection lists CENTRE, AUDIENCE, CROSS, FAN OUT
  and CEILING - not canned looks but targets computed from the stage
  setup (stage size, each mover's own position) - plus one preset per
  placed stage element the plot knows a focus for (drum riser, keys,
  FOH desk, mic stand; the element's layer height folds into the
  target). The spike marks keep their own MARKS subsection below.
  Presets carry real target coordinates from day one; pan/tilt math
  and actual movement arrive with the focus-geometry and output-engine
  milestones.

### Fixed

- **Spike marks are position palettes in the Live tab.** The POSITION
  pool lists the stage's spike marks (name + x/y tag) as selectable
  cells - movers-only, the staged mark accent-outlined and shown in the
  programmer bar; a mark removed or renamed on the Stage tab clears
  from the staged position. The fake position presets are gone; with no
  marks the pool says so and points at the Stage tab. Staging is still
  in-memory only until the output engine lands.
- **Stage spots are spike marks in the brand voice.** The stage marker
  renders the spike-mark symbol (X through a circle, the screen 04
  asset) on the stage canvas and the printed plot, replacing the plain
  black X; the marker labels left Arial for the brand mono, centered
  under the mark, and the selected mark reads in the accent. The whole
  printed stage plot now sets its text in Barlow, and its title uses
  the brand separator.
- **Lane names no longer clip, and lanes show their fixture group.**
  The lane-name field sizes from its font instead of a hardcoded
  height, and a quiet subtitle under the name lists the targeted
  fixture group(s), eliding when long and disappearing when the lane
  has no targets.
- **The block header strip no longer covers the dimmer bar.** The
  "BASE · ..." strip on every timeline block now has its own 16px zone
  at the top of the lane; the dimmer band and its drag handle sit fully
  below it, visible and clickable along their whole height. One shared
  band-geometry helper drives the canvas stripes, the block rows and
  the header labels so they can no longer drift apart. The DIM / COL /
  MOV / SPC labels are each aligned with their own sublane row in the
  lane header, and + BLOCK is an accent chip.
- **The fixture-loading dialog no longer runs a modal event loop.** On a
  cold fixture-capabilities cache, adding fixtures from a definition
  showed its progress dialog via a blocking exec; it now waits on the
  background cache worker with a plain event loop while the dialog
  animates. Same behaviour, no modal loop, and the multi-add test runs
  clean on a cold cache.

### Changed

- **One output arbiter drives ArtNet.** All DMX now flows through a
  single merge stage and one 44 Hz send loop (the old per-feature
  senders looped at 30 Hz), per docs/output-sync-plan.md: producers
  render frames with per-channel claims, the arbiter layers them
  (strict priority, dimmer-only HTP), and a grandmaster/dead-blackout
  stage caps everything post-merge. Pausing a show now holds its last
  look on the rig instead of going dark between refreshes, stopping
  returns to a continuously refreshed idle state, and the embedded
  visualizer mirrors exactly what goes on the wire, merge included.
  Timeline playback and Auto mode share one exclusive output slot:
  starting one while the other holds DMX is refused with a clear
  message instead of both blasting the rig from separate sockets, and
  Auto's universe remapping and broadcast mirror now work for every
  producer.
- **The show-directory button is gone; legacy CSV import is a File
  action.** The Structure tab's "SHOW DIRECTORY..." chip only existed
  to point at a pre-v1.0 folder of CSV songs; that is now the explicit
  File > Import Legacy CSV Songs action (pick a folder, it merges and
  reports). The directory hint still self-maintains for import/export
  dialogs and the legacy audiofiles fallback, and old configs load
  unchanged. The dead CSV auto-save/auto-load code went with it.
- **Multi-group rows wear candy stripes.** A fixture in several groups
  gets a row background of gently slanted stripes cycling through its
  groups' colours (primary first, same muted tint as the solid rows, so
  nothing gets harder to read); single-group rows keep the solid tint.
- **Multi-group fixtures work end to end.** A fixture in several groups
  shows up in each group's timeline lane, contributes its capabilities
  to every lane, appears in each group's exported channel groups and
  preset scenes, and answers every group's Live submaster. Indexed lane
  targets (Group:2) count positions within that group's own fixture
  order. The lane header's FIX count now counts distinct fixtures (a
  lane targeting two overlapping groups counted shared fixtures twice).
- **Fixtures can belong to multiple groups.** A fixture carries an
  ordered list of group memberships; the first is its primary (drives
  data colour, orientation defaults and role). Assigning a group from
  the right-click menu now ADDS the membership instead of replacing it
  (entries are checkable; clicking a checked one removes it), "Make
  primary" reorders, the inspector's combo edits the primary slot only,
  Duplicate keeps the full membership, and a new "Delete group" removes
  the membership from its fixtures without deleting them. The GROUP
  column lists all memberships (elided, full list in the tooltip). Old
  configs with the single `group` field load unchanged and re-save in
  both formats for one release; workspace export is byte-identical.
- **Shows became songs in a setlist.** What the app called a show (parts,
  BPM, audio) is now a song, and the show is the whole evening: an
  ordered setlist of songs, each entry carrying a start trigger (manual,
  MIDI PC/note, MTC or SMPTE time, or "follows automatically") and a
  pause look for after the song (blackout, warm white, hold last look,
  ambient loop). Config files write `songs` and `setlist`; older files
  with `shows` load forever and get a setlist synthesized. Editing UI
  and the trigger engine follow in later passes; workspace export is
  byte-identical.
- **The timeline knows the setlist.** Its song selector lists songs in
  setlist order as "01 · Name", with songs outside the setlist after a
  divider; reordering the setlist renumbers it. Autogen wording says
  song instead of show throughout (button, dialog, hints), with the
  German catalog updated.
- **Timeline chrome finished the v3 pass.** The parts band is a slim
  tinted region row with part names and BPM tags behind a shared PARTS
  header cell; the audio track compacts to one 44px row (filename,
  mute, volume, load beside the waveform); the playhead is one accent
  line across every track. The effect-block inspector spells out the
  selected block (bar range with the active snap, the dimmer chain,
  the actual colours as swatches with transition arrows), and the riff
  library rail gained a Scenes section from the shared scene library
  (drag arrives with the cross-lane drop pass).
- **Timeline blocks read like clips, not debug output.** Blocks are
  tinted in their part's colour (group colour when they cross parts) at
  a muted alpha, carry a header strip with the block name and its bar
  range (BARS 3-5), and render each sub-lane as a labelled segment:
  effect + rate (PULSE 1/2), colour with the real gradient painted
  (COL #E17126 -> MAGENTA), movement shapes, honest specials; empty
  rows show a quiet placeholder. The selected block gets an accent
  border, glow and a check; labels elide instead of painting outside
  narrow blocks.
- **The Structure tab inspector edits triggers and pause looks.** For
  the open song's setlist entry: a start-trigger selector across all
  six modes (manual, MIDI PC, MIDI note with note names, MTC, SMPTE,
  follow) with per-mode value editors and timecode validation, a
  disabled LEARN chip until the v1.7 sync engine, and an after-the-song
  pause-look editor (mode, warm-white level, until trigger or a
  duration). Edits update the setlist rail live. The audio-analysis
  rows became real bars fed by the autogen report (session-only), with
  an honest empty state before a run.
- **The Structure tab centre is a song editor.** The open song's name
  heads the page with a BPM · signature · bars · duration line and
  rename/delete chips; part cards are tinted in their part colour with
  the selected card checked; the transition between parts is an inline
  chip menu; the master grid gained a header column (MASTER · N BARS,
  AUDIO + file + load) and a compact transport beneath. The legacy
  show/trigger/pause-show rows are gone - song creation lives in the
  setlist rail, triggers and pause looks on the setlist entries.
- **The Structure tab grew a setlist rail.** A left rail lists the
  setlist: numbered song cards with duration, colour edge and the
  song's start trigger (MIDI PC/note with channel, timecode, "Follows
  automatically" or manual), the open song marked, pause looks shown
  between songs, drag to reorder, a + SONG tile that also adds the
  setlist entry, and a sync-mode selector (MIDI · MTC · SMPTE ·
  MANUAL). Songs outside the setlist list separately as unlisted.
  Trigger and pause-look editing arrives with the inspector pass; the
  engine that obeys them is the v1.7 sync work.
- **One compact timeline toolbar.** Song selector, lane/autogen/inspector
  actions, the transport with a bar-based readout (BAR n.m · mm:ss.s),
  the grid segment, snap, swing and save all live in a single row, with
  the position and zoom sliders on a slim strip directly beneath. The
  separate transport bar row is gone.
- **Timeline lane headers carry everything.** Each light lane's header
  column (now 260px, shared across all track types so the canvases stay
  aligned) shows the group-coloured edge, the lane name with a fixture
  count, a compact chip row (M · S · TARGETS · + BLOCK) and the
  dimmer/colour/movement/special sub-lane labels aligned to their rows.
  The labels are no longer painted on the canvas; the Settings toggle
  now shows/hides them in the header.
- **Live and Auto share one LIVE section.** The topbar nav is SETUP ·
  SHOW · LIVE; the LIVE section hosts the Live busking surface and the
  Auto pilot as sibling sub-tabs (like Setup and Show), remembering
  which of the two you last used. Ctrl+L still jumps straight to Auto.
- **Timeline snap is per-lane again.** The master timeline no longer has
  its own Snap and Grid controls (they overrode the individual lane
  snaps); the per-lane snap checkboxes plus the toolbar's global
  GRID/SNAP/SWING are the controls now.
- **The timeline buttons are consistent.** Across the toolbar, transport
  and lanes they follow one scheme: Add actions green, Auto-Generate the
  single accent CTA, other text buttons bordered caps, toggles as chips,
  Play/Stop in the function colors.
- **The timeline transport moved to the top.** The play / stop / scrubber
  bar now sits under the toolbar instead of at the bottom, matching the
  North Star. (One self-contained change, easy to revert.)
- **The timeline body now matches the brand.** The lanes, blocks, riff
  browser and the block-edit dialogs were still in pre-rebrand
  Material/Windows colors while the toolbar around them was rebranded.
  Lane headers now use the group color, the Barlow name, a fixture count
  and the sub-lane labels; blocks tint from the group's own color instead
  of a fixed palette (colour rows show the real gradient); the riff
  browser and the colour/movement/dimmer/special/target/save dialogs
  moved onto the theme's roles and accent. Custom-painted widgets read the
  theme tokens directly (see docs/archive/timeline-styling-review.md).
- **The Add button stays put between the Universes and Fixtures tabs.**
  The Universes tab now uses the same top action strip as Fixtures, so
  "+ ADD UNIVERSE" and "+ ADD FIXTURE" sit in the identical spot and the
  button no longer jumps when you switch tabs. The redundant "auto-patch"
  hint line under the fixtures table was removed (the behavior stays).
- **The stage plan puts the audience at the bottom.** Front (the audience
  side) now renders along the bottom edge, matching how stage plots are
  conventionally drawn; the AUDIENCE marker moved there, fixture beams now
  point the right way for the flipped layout, and the horizontal position
  numbers moved to the top edge. This applies to both the interactive 2D
  plan and the printable stage-plot export, so the two agree. Display
  change only: stored coordinates and the 3D view are unchanged.
- **Stage tab side sections are flatter and the footer buttons match.**
  The Marks and Layers sections dropped their redundant inner card and
  repeated caption (the collapsible header already names them), and the
  footer's Fit View / Launch Visualizer / Plot Stage buttons now share one
  size, weight and casing instead of three different looks.
- **Stage marks are managed like layers.** The Marks section is now a
  list with add, delete (the button, the Delete key, or right-click) and
  rename, in place of the old two bare buttons.
- **Fit View moved into the Stage tab's action footer**, above the
  exports, and the footer order is now Fit View, Launch Visualizer, Plot
  Stage. Fit View is one click away with every section collapsed; the F
  shortcut is unchanged.
- **Stage tab left panel regrouped for use, not for the mockup.** Under
  STAGE SETTINGS the stage dimensions, grid and view controls are now one
  "Stage" section instead of three; Marks and Layers are their own
  collapsible sections; and the Stage Planes picker (a display-only face
  selector) was removed. Fewer sections to expand to reach what you set
  first.

### Added

- **Right-click to add a fixture or a group.** The Fixtures table's
  right-click menu now leads with "Add fixture..." (works on empty space
  too), and right-clicking the groups panel offers "Add group...".
- **Right-click a fixture row to Duplicate or Remove it** in the Fixtures
  tab, alongside the existing buttons.
- **Assign several fixtures to a group at once**: select multiple rows and
  use the right-click "Assign to group" menu (existing group, a new one,
  or Ungroup).
- **Duplicate a group** by right-clicking it in the groups panel; the copy
  keeps the lighting role and starts empty, ready for its own fixtures.

### Fixed

- **The Fixtures table no longer leaves a dotted focus rectangle** on the
  cell after you select a row; only the row outline shows.
- **"Apply to group default" now works in the Stage tab.** The inline
  orientation editor's checkbox was wired to nothing, so ticking it did
  nothing until some other value changed. It now re-applies to the group
  the moment you click it (and stays silent on the programmatic toggles
  that happen while switching selection).
- **Stage tab polish.** The nested Stage / Marks / Layers sections are now
  indented under STAGE SETTINGS so the hierarchy reads at a glance; the
  orientation editor's 3D preview no longer touches its frame (a few
  pixels of inset); and the "only elements on the active layer are
  selectable" hint is hidden until you hover the LAYER field, reclaiming
  that space the rest of the time.
- **The orientation editor no longer needs sideways scrolling.** In the
  Stage tab the editor packed three group boxes side by side, wider than
  the inspector column, so the preset buttons ran off the edge behind a
  horizontal scrollbar. It now shows Presets and Fine Adjustment as two
  columns with the apply-to-group control on a full-width row below, and
  the right column is a little wider to fit them. The single-fixture 3D
  preview stays above the two panels (height-capped so the controls below
  stay reachable) so the fixture's orientation is always in view. The
  pop-out dialog shows the preview full size.
- **"+ New" did nothing on the Show Structure tab.** Creating a show was
  gated on a shows directory, which v1.0 demoted to an optional
  import/export hint, so the handler silently returned on every config
  that never set one. Shows are created straight into the config again.
- **A truss had no adjustable length.** Stage elements can now be
  resized from their context menu: trusses ask for a length, other
  elements for width and depth. The footprint is stored in the config
  and survives a save/load round trip.
- **Fixture orientation was unreachable.** "Set Orientation..." in the
  stage plan's context menu only filled the inline panel under the 3D
  preview; it now opens the orientation dialog as well, so yaw, pitch
  and mounting can be set from the plan.
- **Buttons mixed three typefaces in one toolbar.** The accent-button
  style pinned the display family (Barlow Condensed) onto sentence-case
  buttons, so Structure and Timeline showed condensed, bold and regular
  labels side by side. Accent fill and display caps are now separate
  roles: uppercase CTAs use the display family, every other button uses
  the UI family at one weight.
- **Pop Out was offered twice** on every tab with a 3D preview: once in
  the pane header and once inside the visualizer widget.
- **Fixtures could be placed with a stale stage size.** Loading a
  config applied the fixture positions before the stage view knew the
  new stage dimensions, so fixtures on a non-default stage landed at
  the wrong metre coordinates (and could be written back that way).
- **Theme choice no longer resets to light.** Running the test suite
  (or anything else calling the theme engine) could overwrite the
  saved theme, so the app kept opening in light mode regardless of
  the View > Theme choice. Applying a theme and persisting it are now
  separate; only the View > Theme action saves, and the test suite is
  fully isolated from the real settings store.
- **Tab pages are actually dark.** Tab contents sat on the platform's
  default light-gray background because the stylesheet never painted
  bare page widgets; every tab page now uses the theme's window color.

### Added

- **Screensaver matched to the original design reference.** The
  fullscreen brand screen gained the faint engineering grid, corner
  registration marks, and a state kicker above the clock; the rotor's
  rotation periods now match the design (16 s inner, 40 s
  counter-rotating outer). Its status bar no longer claims things the
  widget cannot know: the rig and ArtNet readouts are optional and
  injectable rather than hardcoded text, and the activation hint names
  the real trigger (View > Screensaver).
- **Autogenerate dialog rebuilt against the original design
  reference.** A 420px setup column (audio file with LOADED / MISSING
  chip, structure summary, song key, colour-palette source chips with
  swatches, accent GENERATE) beside a generation panel showing the
  real parameter knobs and a GENERATION INSPECTOR table of the last
  run: one row per section with its envelope, the rudiment picked per
  fixture group, and why (energy, flux, vocals), with the peak-energy
  section highlighted. Reference controls with no backing in the
  generator (intensity ceiling, overwrite toggle, seed and rerun) are
  deliberately absent rather than faked, and in "from audio" mode the
  palette swatches stay hidden until the analysis produces colours.
- **Universes screen matched to the original design reference.** The
  tab title row is gone (the subnav names the screen), the inspector
  now leads with a "U1 · MAIN RIG" heading, labels its ArtNet fields
  Target IP / Net / Universe, shows the fixed 44 Hz output rate as a
  readout, offers a Broadcast toggle (which is simply the
  255.255.255.255 target convention, kept in sync when the IP is typed
  by hand), and carries an info explainer about ArtNet's 0-based
  numbering. A mono status strip reads "3 UNIVERSES · 2 CONFIGURED".
- **Timeline chrome rebuilt against the original design reference.**
  The transport readout now shows the real musical position ("BAR
  19.4 · 00:52.6"), derived from the song structure's parts, bars and
  time signatures. A SNAP chip joins the grid-subdivision chips (both
  synced with the master timeline), the 3D pane gained a proper
  header (POP-OUT, collapse chevron) and the riff browser a caption,
  and a new read-only EFFECT BLOCK inspector shows the selected
  block's lane (in its group color), bar range, duration, and its
  DIM / COL / MOV / SPC sub-lane block counts. A mono status footer
  reads "4 LANES · 28 BLOCKS · GRID 1 · ZOOM 1.0X". Per-block overlap
  functions (XFADE / HTP / LTP) remain future work, so they are not
  shown.
- **Stage, Structure, and Auto screens rebuilt against the original
  design references.** Stage: the layer picker moved into the action
  strip as accent-filled segmented chips beside EXPORT RIDER PDF, the
  left rail became a library (fixture-group rows, click-to-place stage
  element and truss tiles) with every previous control preserved in a
  collapsible STAGE SETTINGS section, the plan gained its draughting
  overlays (top-view caption, active-layer badge, legend, title
  block), and the right pane became a SELECTION inspector with X/Y/Z
  stat tiles and a layer field. Structure: song parts render as cards
  with color top bars, tints, and transition chips, over the master
  grid, with a 2x2 stat-tile inspector (BPM / time signature / bars /
  duration). Auto: per-group AUTO / CURATED / LOCKED segmented chips
  with group-colored intensity bars, a centered engine stage (large
  live BPM readout, tap tempo, RMS / contrast / vocals meters, FILL
  NOW), colour override, and a 3D preview pane with an engine log.
- **Fixtures screen rebuilt against the original design reference.**
  The patch table is now calm, read-only display (row number, fixture
  name, type, "8 CH" mode, "U1", zero-padded address ranges, group
  name in its group color, low-alpha group tints, accent outline on
  the selected row) - all editing happens in the inspector, which
  gained the reference's CAPABILITIES chips and the full CHANNEL MAP
  resolved from the fixture definition, plus Duplicate/Remove
  actions. New GROUPS side panel: color-bar rows with fixture counts
  and role summaries, click to select a group's fixtures, "+" to
  create a group. Status strip shows counts and per-universe channel
  usage (U1 226/512). DMX-conflict red cells, tooltips, and the
  warning chip carry over unchanged.
- **Home screen rebuilt against the original design reference.** The
  starting window now matches screen 01 of the design handoff: the
  brand lockup (rotor beside the two-line wordmark) with the accent
  rule and slogan, NEW PROJECT / OPEN actions, recent projects as
  bordered rows with relative age (today / yesterday / N days ago),
  and the new FROM ZERO TO SHOW checklist - five onboarding steps
  whose done-state is computed live from the project (universes
  patched, fixtures imported, placed on stage, structure defined,
  timeline filled), with the current step highlighted and every row
  jumping straight to its screen. The topbar reads "no project
  loaded" until a project exists, and the status bar carries
  dielichtmaschine.de.
- **Truss docking: a truss is its own layer.** Placing a truss on the
  stage plan now auto-creates a stage layer for it (Truss 1, Truss 2,
  ... at a 4 m default hang height). Drop a fixture onto the truss to
  dock it: it joins the truss's layer, its Z snaps to the hang height,
  and on straight trusses it snaps onto the truss axis (clamped to the
  span, rotation respected). Docked fixtures ride along when the truss
  is dragged; dragging a fixture off the truss undocks it (position
  and height stay). Right-click the truss for "Truss Height...", which
  moves the layer and every fixture on it. Removing a truss undocks
  its fixtures but keeps the layer. Docking round-trips through the
  config YAML; older configs load unchanged.
- **Static stage elements on the stage plan.** The Stage tab's left
  rail grew an element palette (drum riser, risers, wedges, amps,
  4x12, mic stands, keys, DI, distro, FOH, backdrop, stairs, hazer,
  plus the four truss shapes as static outlines): click to place at
  stage center, drag with grid snap, right-click to rotate in 45
  degree steps, set a label, assign to a stage layer, or remove.
  Elements follow the layer rules (hidden layers hide them, active-
  layer editing ghosts non-members), draw under fixtures as steel
  line symbols at their real footprint, persist in the config YAML
  (old configs load unchanged), and appear on the printable stage
  plot. Truss docking (fixtures attached to trusses) is a separate
  future step and needs a design decision on trusses vs layers.

### Changed

- **Fixtures, Structure, Timeline, and Stage screens rebuilt to the
  North Star designs.** Fixtures (card 1c): brand toolbar with the
  DMX-conflict chip and an accent ADD FIXTURE button, tracked-mono
  table headers, a counts + auto-patch status footer, and a right
  inspector editing the selected fixture (name, manufacturer/model
  with GDTF/QXF provenance, patch, group, position) in sync with the
  table. Structure (1e): song parts as color-tinted cards with a 3px
  part-color top bar, transition chips between parts, a dashed add
  tile, a MASTER GRID caption over the region-band timeline, and a
  part inspector (BPM, signature, bars, duration, transition, color,
  reorder, delete). Timeline (4a): grid subdivision as a chip row,
  icon transport with play/pause swap, mono readouts, a 3D PREVIEW
  caption with a collapsible pane toggle. Stage (5a): an active-layer
  chip row above the plan (ALL, per-layer chips with show/hide/edit/
  remove, + LAYER, an "others 25% · locked" hint), a restructured
  left rail with micro captions and a PLOT STAGE accent button, and a
  SELECTION inspector with direct layer assignment. All behavior,
  file formats, and shortcuts unchanged; stage-element/truss
  placement and SWING remain future feature work.
- **Universes tab rebuilt to the North Star design.** Universes render
  as row cards (UNI · name · output chip · destination · channels-used
  meter · status dot) with an inspector on the right editing the
  selected universe: name, output type as selectable chips, and only
  the fields the chosen protocol actually uses (the old table's
  confusing protocol-disabled dead cells are gone structurally).
  Channels-used is computed live from the patched fixtures. Data
  format and behavior (E1.31 multicast auto-IP, device refresh,
  add/remove) unchanged.
- **Stage plan matches the design language.** The 2D stage view keeps
  its 3D-matching axis hues but as quiet dashed hairlines, gains the
  AUDIENCE marker at the front edge, and fixture labels moved to the
  mono readout style with the Z/layer line one step quieter.
- **The app is now Die Lichtmaschine** (dielichtmaschine.de). The
  QLC+ Show Creator name described a companion tool; since the
  standalone pivot the product authors and plays shows on its own, so
  the identity follows. This first slice covers the runtime identity:
  window title, application/organisation names, About dialog,
  `--version` output, the new rotor app icon, and the visualizer
  window title. Persisted settings (theme, splitter layouts) migrate
  automatically from the old QLCShowCreator store on first launch.
  The three brand font families (Barlow, Barlow Condensed, IBM Plex
  Mono; all SIL OFL) now ship with the app. File formats, config
  compatibility, and the QLC+ workspace export are unchanged.
- **New brand themes.** Both themes now carry the Lichtmaschine design
  tokens: Glutorange `#F0562E` accent (selections, hovers, checked
  states), near-black `#141416` surfaces with warm off-white `#F4F1EA`
  text in dark, warm paper tones in light, hard edges everywhere
  (border radius 0), Barlow as the UI font and IBM Plex Mono for time
  readouts. Under the hood the two hand-maintained `.qss` files became
  one QSS template rendered from per-theme token dictionaries
  (`gui/theme_tokens.py`), so palette changes are one dict edit.
  Function colors (green/blue/orange/red status and destructive
  states) keep their roles.
- **Packaging and docs renamed.** The PyInstaller spec is now
  `lichtmaschine.spec` building a `Lichtmaschine` app with the rotor
  icon; release artifacts are named `Lichtmaschine-<os>-<version>`;
  README (with the new banner), FEATURES, and docs present the app as
  Die Lichtmaschine with QLC+ export as one interop path. Fixture-list
  JSON exports are stamped `lichtmaschine-fixture-list`; files with
  the old `qlcshowcreator-fixture-list` stamp import unchanged.
  Companion `.qxf` files are stamped `Die Lichtmaschine GDTF import`.

### Added

- **North Star shell.** The menubar and tab row were replaced by the
  Lichtmaschine shell chrome: a 48px topbar with the rotor glyph and
  wordmark, SETUP · SHOW · AUTO section tabs (Barlow Condensed caps,
  Glutorange underline on the active one), save/load/export icon
  buttons, a MENU overflow button hosting the old File/Edit/View/
  Settings/Render/Help menus (all keyboard shortcuts still work), the
  current config filename with dirty marker, and the ArtNet /
  Visualizer status chips (still click-to-toggle). A subnav row lists
  the active section's screens (Setup: Universes · Fixtures · Stage;
  Show: Structure · Timeline), remembering the last visited screen
  per section; Ctrl+L still jumps to Auto. The status bar is now the
  26px mono strip with the app version on the right. Typography
  helpers (`gui/typography.py`) provide the condensed-caps display
  and tracked mono micro-label voices; golden screenshots pin the
  topbar and subnav in both themes.
- **North Star component styling.** The topbar now uses the design
  system's 16px line icons (extracted from the design boards,
  currentColor SVGs rasterized in the active theme's color, crisp on
  HiDPI) instead of Qt's standard icons; the overflow button gets the
  proper hamburger icon. New reusable Chip element (bordered mono-caps
  tag with neutral/warning/error/accent variants): the Fixtures tab's
  DMX addressing issue count is now a warning chip. Timeline lane
  headers carry a 3px left border in their fixture group's color, so
  lanes read by group at a glance (mockup lane anatomy); the border
  follows target changes.
- **Home screen.** The app now opens on a landing page: rotor hero,
  wordmark, slogan, New from Template / Open Configuration quick
  actions, and a recent-configurations list (tracked automatically on
  load and save). Clicking the wordmark in the topbar returns Home;
  any navigation, shortcut, or file open leaves it. Tab behavior and
  shortcuts are unchanged underneath.
- **Screensaver.** View > Screensaver starts the fullscreen brand
  screensaver: the rotor glyph animating (counter-rotating rings,
  pulsing Glutorange center), a large mono clock, and a status line;
  any key or mouse input exits. Automatic idle / live-pause activation
  arrives with the Live milestones.
- **Stage plot symbols.** The stage view and the printable stage plot
  now draw fixtures as the design system's line symbols (PAR, moving
  head, wash, LED bar, pixel bar, sunstrip) in their group color, with
  the beam tick showing orientation; unknown types keep the old
  primitive shapes. The full 30-symbol set (stage elements + trusses)
  ships in resources/stageplot/ for the upcoming stage work.
- **Timeline anatomy.** Lane headers list their sub-lanes (DIM / COL /
  MOV / SPC) as micro-labels; the master timeline's song parts render
  as North Star region bands (3px part-color bar + tint, condensed
  caps names, mono BPM readouts).
- **North Star detailing.** The statusbar now shows a contextual hint
  per screen (verified shortcuts only, e.g. "L cycles the active
  layer · hold Space to pan" on Stage). Timeline effect blocks carry
  the mockup's block anatomy: envelope framed and tinted (~0.18
  alpha) in the lane's group color, hard corners across all block
  painting, and selection marks in Glutorange; colour blocks keep
  rendering their actual color as the swatch. A faint 48px
  engineering grid (steel at 0.04-0.07 alpha) tiles the main-window
  background in both themes.
- **UI translation scaffolding.** Shell strings go through Qt's
  translation system with a started German catalog
  (`translations/lichtmaschine_de.ts`); set the `ui/language` setting
  to `de` and compile the catalog (`scripts/update_translations.py`,
  needs a Qt lrelease) to switch. Default stays English; no
  language-switcher UI yet.
- **Structured local logging.** The app now writes a daily-rotated log
  file (14 days kept) to the per-OS app-data directory (Windows:
  `%LOCALAPPDATA%\dielichtmaschine\Lichtmaschine\logs`), capturing a
  startup banner (version, Python/Qt, platform), warnings, Qt
  messages, and every uncaught exception including background threads.
  Help > Open Log Folder reveals it. Override the location with the
  `QLC_LOG_DIR` environment variable.
- **Crash reporter dialog.** Uncaught exceptions now surface a dialog
  with the full traceback and app version, with copy-to-clipboard,
  save-as-file, and open-log-folder actions for attaching to a GitHub
  issue. Nothing is uploaded automatically.
- **GDTF fixture import (first pass).** `.gdtf` files (General Device Type
  Format, DIN SPEC 15800) are now a first-class fixture-definition source:
  drop them into `gdtf_fixtures/` and they appear in the Add Fixture
  browser (tagged `[GDTF]`), patch, export to `.qxw`, drive live ArtNet
  output, and render in the visualizer with their real photometric data
  (beam angle, pan/tilt ranges, luminous flux from the GDTF geometry tree
  instead of a wattage guess). When a fixture exists as both GDTF and
  `.qxf`, the GDTF definition wins. Implementation: `utils/gdtf_loader.py`
  transpiles the GDTF attribute system, channel functions, wheel slots
  (CIE xyY slot colors to sRGB), multi-byte channels, and geometry-
  reference cells onto the QLC channel-preset model via `pygdtf`, so every
  downstream consumer is format-agnostic. The GDTF-native data that
  exceeds what the channel model can express is extracted structurally
  onto the definition (`utils/gdtf_data.py`): the geometry tree with
  parent-relative transforms and pan/tilt axis joints, 3D model
  references with dimensions and in-archive file paths, beam
  photometrics, and full-resolution physical values - ready for mesh
  rendering (Phase 3) and stage-relative movement (v1.5a). Not yet in:
  3D model rendering itself (planned, `docs/gdtf-integration-plan.md`
  Phase 3), GDTF Share integration, and the demo-rig coverage comparison
  (needs Share downloads, which require a user account).
- **GDTF 3D models render in the visualizer.** Fixtures whose
  definition comes from a `.gdtf` now draw their embedded GLB meshes
  instead of the procedural chassis: the GDTF geometry tree becomes a
  kinematic chain (pan/tilt rotate whole subtrees at the Axis nodes),
  the beam cone emits from the Beam node, and nodes without a usable
  GLB (3DS-only or placeholder files are common in the wild) fall back
  to primitive boxes per node. GL buffers, textures, and the shader
  are shared across all instances of a fixture type, and chassis
  dimensions come from the whole geometry tree instead of the base
  plate. Any failure falls back to the procedural chassis;
  `QLC_GDTF_MESHES=0` disables the mesh path entirely.
- **Mode reconciliation on config load.** When the fixture library
  resolves a different definition than the config was authored against
  (typically a GDTF now shadowing a same-identity `.qxf`, whose mode
  names differ), fixtures no longer fall back to empty channel maps:
  the closest-footprint mode is adopted with a printed warning and the
  definition provenance is restamped.
- **GDTF persistence and QLC+ interop.** Fixtures remember where their
  definition came from (`definition_source` + the GDTF GUID in config
  YAML and the JSON rig format; old configs load unchanged). On `.qxw`
  export, GDTF fixtures QLC+ already knows pass through untouched, and
  unknown ones get a companion `.qxf` generated next to the workspace
  (`gdtf_companion_fixtures/`) to drop into QLC+'s fixture folder, so a
  GDTF-built rig still opens correctly in QLC+.
- **Fixture browser upgrade.** The Add Fixture dialog grew a details pane
  (fixture type + every mode with its channel count, parsed lazily from the
  selected `.qxf`), a `[bundled]` tag on the definitions that ship with the
  app, double-click-to-add, and a quantity field — add 8 PARs in one go,
  auto-patched at consecutive free addresses with unique names.
- **New from Template.** `File -> New from Template` (Ctrl+N) starts a
  project from one of the five bundled starter rigs (club band 9 fixtures up
  to festival mainstage 60), optionally with the ready-to-play demo show and
  audio clip. The template is copied to a location you choose and the copy
  opens — saving can never overwrite a bundled template. The starter rigs
  and demo shows now ship inside the packaged builds (they were previously
  repo-only, so release users had no templates at all).
- **Cross-config show import.** `File -> Import Shows from Config` pulls
  selected shows from another config.yaml into the current one without
  swapping the project ("get last year's set into this venue's config").
  The picker shows part counts, name conflicts (resolve by rename /
  overwrite / skip), and any fixture groups the current config lacks —
  those are reported, not silently fixed; lanes targeting them stay dormant
  until re-pointed. Audio files are copied into this config's
  `audiofiles/` bundle.
- **Stage plot export.** The Stage tab's "Plot Stage" button (non-functional
  since v0.9.5) now exports the rig as a printable stage plot: vector PDF or
  PNG, A4/A3/A2 landscape. Includes a title block (config name, stage
  dimensions, scale, fixture count, date), the stage with grid and meter
  labels, an AUDIENCE edge marker, every fixture as its chassis symbol in
  group color with an orientation tick and a name + universe.address label
  (greedy collision avoidance keeps labels readable on dense rigs), stage
  marks, and a legend listing groups, stage layers, and a scale bar.
- **Stage plane visualization.** The Stage tab gets a plane picker for the 6
  faces of the stage bounding cuboid (Floor / Ceiling / Front / Back / Left /
  Right). Hovering an entry previews the face as a translucent highlight in
  the embedded 3D view; clicking keeps it highlighted, clicking again clears.
  The cuboid's ceiling follows the tallest fixture (min 3 m), matching the
  planes Auto Mode targets. Display-only for now: plane *targeting* from
  movement blocks lands with the v1.5a focus-geometry work.
- **Stage layers (vertical stacking).** The Stage tab gets named Z-planes
  (ground stack, mid-truss, top-truss, ...) with a per-layer visibility
  toggle. Assign fixtures via right-click on the stage; assignment snaps the
  fixture to the layer's height, and editing a layer's height moves
  everything on it. Hidden layers disappear from the 2D plot and every 3D
  preview (embedded and standalone) but still patch, output DMX, and export.
  Layers round-trip through the config YAML and the fixture-list CSV/JSON.
- **Active-layer editing.** Double-click a stage layer (or press L to cycle)
  to edit only that layer: its fixtures stay fully interactive while every
  other fixture ghosts to a faint, locked reference — visible enough to
  place against, impossible to select or drag by accident. Activating a
  hidden layer shows it; hiding or removing the active layer ends the
  editing session.
- **Fixture list import/export.** `File -> Import / Export Fixture List`
  round-trips the rig (patch, grouping, position, orientation) without the
  rest of the project, as `.csv` (flat spec sheet, effective values; a
  hand-written sheet with just manufacturer/model/universe/address imports
  fine) or `.json` (full fidelity: deduplicated fixture definitions, group
  metadata, mode lists). Imports resolve modes against the QLC+ fixture
  library where a `.qxf` is found, and offer Replace / Add when the config
  already has fixtures.
- **DMX address conflict checker.** The Fixtures tab now flags fixtures whose
  channel footprints overlap on the same universe, and fixtures that run past
  DMX address 512: the Universe/Address cells turn red with a tooltip naming
  the clashing fixture and the overlapping channel range, and an issue count
  appears next to the table header. Re-lints live as addresses, universes, or
  modes change.

### Changed

- **Fixture-definition layer unified** (Phase 0 of the GDTF integration
  plan, `docs/gdtf-integration-plan.md`). QXF discovery, parsing, and
  caching now live in one place, `utils/fixture_library.py`, producing a
  canonical `FixtureDefinition`; the five previously independent parsers
  (export/DMX loader, workspace-import scanner, renderer capability
  detection, visualizer payload parse, fixture-browser summary) and the
  five duplicated QLC+ directory-search implementations all delegate to
  it. Search paths are the union of the old variants (some scanners
  missed the `C:\QLC+5` directory or used different casing on Linux) and
  duplicate fixture identities now resolve consistently: first match in
  priority order, bundled `custom_fixtures/` first. Byte-identical `.qxw`
  export for all five demo rigs verified before vs after
  (`scripts/export_hash_check.py`); no behaviour change intended. New onset front end: a
  dedicated undecimated 86 Hz beat-flux path (multi-band log flux, per
  band saturated against its recent peak and reduced to its rising edge,
  hats down-weighted) so a kick/snare backbeat reads at the beat rate
  and subdivision doesn't read as double time. New estimator: harmonic
  comb scoring on a fractional 0.25 BPM grid, a temporal belief filter,
  an octave-raise walk with hysteresis, and a 3-analysis median. Also
  new: beat *phase* - `AutoBPMDetector.get_next_beat()` predicts the
  next beat to 0-12 ms mean error on click benchmarks (not yet consumed
  by the UI). Measured ladder in `docs/beat-tracking.md`: the real-album
  benchmark went from 5% of time correct (pre-fix wiring) to **65%,
  ahead of both QLC+ beat trackers** (63% / 4%), with a perfect 64/64 on
  the synthetic audio suite and 139/140 on the flux-level sweep.

### Fixed

- Auto tab: the "Auto" BPM detection was wrong twice over - the detector
  assumed feature frames arrive at 86 Hz while the analyzer delivers
  ~43 Hz (every estimate came out doubled), and it read the smoothed
  display flux, which degenerates to a bogus 240 BPM on real music. The
  analyzer now exposes the raw onset flux (`LiveFeatureFrame.flux_raw`)
  and its true `frame_rate_hz`, and the detector consumes both. On a real
  track the estimate now matches librosa's reference exactly.
- Stage tab: the layer panel's +/- buttons rendered their glyph as a
  cut-off sliver (32px fixed width vs the theme's 14px button padding);
  they now use the shared 40px toolbar-button width.

### Testing

- **Visual regression harness.** A glyph-clipping sweep grabs every
  fixed-width icon button (both themes) and fails when the rendered ink is
  clipped by the widget bounds or the QSS-padding content rect — the exact
  class of the layer-button bug. Golden-screenshot tests compare
  deterministic renders (stage plot, Fixtures table with conflict cells,
  Stage Layers panel) against per-platform reference images with pixel
  tolerance; regenerate intended changes with `QLC_REGEN_GOLDENS=1`.
  `tests/README.md` rewritten to match reality.
- **Beat tracker test suite + evaluator.** The Auto Mode BPM detectors (tap
  tempo and the autocorrelation auto-detector) got 22 deterministic unit
  tests (fake clock, synthetic click trains) and a benchmark script
  (`scripts/evaluate_bpm_detector.py`) that sweeps 7 scenario types
  (noise, subdivision, swing, drift, dropout, tempo step) across 50-240
  BPM with ground truth, classifies octave errors, and measures estimate
  error, time-to-lock, confidence, and throughput. It can also run any
  audio file through the live onset-flux path against a librosa
  reference (`--audio song.ogg --bpm 128`).
- **BPM comparison vs QLC+ upstream.** `scripts/compare_bpm_qlcplus.py`
  benchmarks our detector head-to-head against faithful Python ports of
  both QLC+ beat trackers (the ACF tempo-induction `BeatTracking` and the
  onset-reactive `BeatTracker`) on synthesized percussion audio and real
  tracks; results and analysis in `docs/bpm-comparison-qlcplus.md`. Our
  core wins (92% vs 75%/84%), and the run exposed two Auto tab wiring
  defects (frame-rate assumption 2x off; detector fed the smoothed
  display flux instead of raw flux) that make in-app estimates unreliable
  on real music - fix planned, tracked in the v1.1 roadmap item.

### Removed

- The root-level `merge_configs.py` script. It merged raw YAML and predated
  the v1.0 compact serializer: shows copied between files kept references
  into the wrong file's `block_defs` template table, silently corrupting
  the merged config. `File -> Import Shows from Config` replaces it and
  goes through the object model instead.

## [1.0.0] - 2026-07-02

The first community-facing release: a ground-up fixture-rendering rewrite, live
and prepared audio-reactive show generation, a modernized UI with an embedded 3D
visualizer, and the show-I/O, QLC+ export, and release plumbing that makes it
shippable.

### Added

- **Capabilities-based 3D renderer.** The visualizer detects each fixture's real
  capabilities (pan/tilt, gobo wheel, prism, focus, cell layout, multi-head)
  straight from its `.qxf` and composes the visual from independent parts
  (chassis + emitter + components), instead of the old six-type hard-coded
  geometry. Adds support for moving wash without gobo (e.g. Martin MAC Aura),
  moving-cell bar (e.g. Ayrton MagicBlade-R), and pixel matrix (e.g. Stairville
  5x5). HDR two-pass rendering keeps fixtures visible under bright beams.
- **Auto Mode (experimental).** A live audio-reactive tab that drives lighting in
  real time with no pre-built show - spectral features (energy, contrast, vocal
  presence, transient, centroid) pick rudiments per fixture group; per-group
  AUTO / CURATED / LOCKED control, FILL NOW, colour override, and BPM tap.
- **Automatic show generation.** Point it at an audio file + song structure and
  it produces an editable timeline: a library of 15 intensity + 11 movement
  rudiments, a matcher that scores them per section, lighting roles
  (wash / key / texture / accent), a colour-palette generator, and a Generation
  Inspector that explains every decision.
- **Modernized UI.** Embedded 3D visualizer in the Stage and Shows tabs,
  selectable light/dark themes (persisted), a single shared timeline grid, a
  docked riff library, zoom/pan 2D stage plot, and finer grid subdivisions.
- **Explicit show import/export.** `File -> Import / Export Show Structure`
  round-trips `.csv` (structure only) and `.yaml` (full show).
- **QLC+ target-version stamp.** Workspace Options dialog picks the exported
  `<Creator><Version>` (4.14.4 or 5.2.1).
- **CI / release pipeline.** `.github/workflows/release.yml` builds Windows +
  Linux via PyInstaller on tag push and drafts a GitHub Release with the
  archives attached.
- **Bundled demos.** Five reproducible demo rigs (`demos/rigs/`) and an
  autogenerated demo show per rig (`demos/shows/`), plus a headless media
  renderer (`demos/generate_media.py`) for the README stills/GIFs and a
  legacy->timeline show converter (`utils/legacy_show_converter.py`).

### Changed

- **Config YAML is the single source of truth.** Loading a config no longer
  auto-creates a `shows/` directory or keeps parallel `shows/*.csv` structure
  files; audio bundles to `<config_dir>/audiofiles/`.
- **Smaller QLC+ exports.** The exporter skips zero-valued `(fixture, channel,
  value)` triples (~44% of a representative export), matching QLC+'s own saver
  convention; output stays semantically identical.
- **Retuned audio metrics.** RMS energy drives intensity (was spectral flux),
  spectral contrast is the secondary signal, and vocal detection uses HPSS +
  MFCC delta - validated against hand-made shows (`docs/metric_analysis_results.md`).
- **Calmer default movement.** Movement runs one shape cycle per 4 bars at speed
  1 (4x slower than before), consistently in both preview and QLC+ export.
- Live audio-reactive engine renamed `live -> auto` across the codebase.

### Fixed

- Virtual Console export: group-control frames no longer overlap the Master
  frame / SpeedDial.
- Shows tab: the emptied lane-widget shell is hidden so it no longer lingers as
  a stray panel over the timeline.
- Visualizer: chassis stays visible under beams (real `glDepthMask` write);
  `RenderEngine` state is buffered before `initializeGL`.
- Autogen zone classification handles centred-Y stage coordinates.
- Stage dimensions reload correctly; submasters panel scrolls; the master
  timeline scrollbar no longer double-renders.

### Removed

- The legacy six-type hard-coded renderer, replaced by the composable one.
- The parallel `shows/*.csv` filesystem that shadowed the config YAML.

### Verified

- The exported `.qxw` was smoke-tested against the real QLC+ **4.14.4** and
  **5.2.1** binaries: it loads cleanly, all fixtures patch to the right
  universe/addresses, functions populate (Chaser / EFX / Scene / Sequence /
  Show), and the Virtual Console renders with no overlapping widgets.

## [0.9.5-beta] - 2025

Polish pass over the v0.9.0 beta.

### Changed

- ArtNet universe numbering is now 0-based (first universe is ArtNet `0`), to
  match the wire protocol.
- Visualizer camera moved closer; the Help window surfaces the ArtNet listen
  address; export log surfaces state during workspace export.

### Added

- `noHead` render path for fixtures without yokes.
- MIDI device + port assignment so show buttons auto-assign.

### Fixed

- Shows tab auto-updates after structure changes.

## [0.9.0-beta] - 2025

The first beta (~137 commits since the alpha).

### Added

- Show-creator core: Configuration, Fixtures, Stage, Structure, Shows tabs.
- Timeline editor with four sublane types (Dimmer / Colour / Movement / Special)
  and per-lane multi-target support.
- Riff system: reusable beat-based effect patterns with drag-and-drop.
- Effect plug-ins (15 intensity + 11 movement) in the `effects/` module.
- 3D visualizer (separate window) - TCP for scene config, ArtNet for live DMX.
- Fixture orientation (yaw / pitch / roll + mounting) with a 3D preview dialog.
- ArtNet output at 44 Hz with BPM-aware movement shapes.
- QLC+ workspace export (`.qxw`), automatic spot/virtual-console/master-preset
  generation, undo/redo, and copy/paste of effect blocks.
- Compact YAML serialization with two-level template deduplication.

## [0.1.0-alpha] - 2024

Initial public alpha - proof-of-concept timeline + export pipeline.

[Unreleased]: https://github.com/varghele/dielichtmaschine/compare/v1.5.5...HEAD
[1.5.5]: https://github.com/varghele/dielichtmaschine/releases/tag/v1.5.5
[1.4.0]: https://github.com/varghele/dielichtmaschine/releases/tag/v1.4.0
[1.0.0]: https://github.com/varghele/dielichtmaschine/releases/tag/v1.0.0
[0.9.5-beta]: https://github.com/varghele/dielichtmaschine/releases/tag/v0.9.5-beta
[0.9.0-beta]: https://github.com/varghele/dielichtmaschine/releases/tag/v0.9.0-beta
[0.1.0-alpha]: https://github.com/varghele/dielichtmaschine/releases/tag/v0.1.0-alpha
