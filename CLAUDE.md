# CLAUDE.md

Working notes for Claude Code sessions on this repo. The user is
varghele; Die Lichtmaschine (formerly QLC+ Show Creator) is their
hobby project - standalone visual light-show authoring with native
ArtNet playback, PyQt6 + ModernGL, developed on Linux (no Windows PC since
December 2026; Windows is covered by CI).

## Working agreements

- **Branches:** milestone work happens on a milestone branch
  (`v1.1-stage-rig-data` style, matching the milestone in ROADMAP.md).
  Never commit feature work directly to `main`; `main` receives merges
  and release chores only.
- **Commits:** Claude commits directly as the user. One-line
  conventional-commit message (`feat(stage): ...`), no body, no
  `Co-Authored-By` or any AI attribution (user removed Claude from the
  contributor history and wants it kept out). Stage with explicit file
  paths, never `git add -A`. Do not push unless asked.
- **Tests:** every feature ships with tests proving it works, in the
  same commit. UI/widget changes also need visual checks - see
  `tests/README.md` (glyph-clipping sweep + golden screenshots,
  `QLC_REGEN_GOLDENS=1` to regenerate goldens after intended changes).
- **Style:** no em-dashes in any written output (docs, commit messages,
  UI strings). Roadmap additions go into focused, themed milestones
  with concrete version numbers; completed items get ticked with a
  short "Done:" note describing what shipped and where the tests live.
- **Changelog:** Keep a Changelog format; work lands under
  `[Unreleased]`; the release workflow uses that section verbatim as
  GitHub Release notes (`docs/releasing.md`).

## Where state lives

- `ROADMAP.md` - the backlog, per milestone, with done-notes.
- `CHANGELOG.md` `[Unreleased]` - what shipped since the last tag.
- `docs/` - architecture and theory notes; `qt-gotchas.md` and
  `gl-gotchas.md` are the trap references (read before Qt styling or
  ModernGL work; add entries when a diagnosis took >20 min).
  `coordinate-frames-and-orientation.md` is REQUIRED READING before
  touching stage->3D mapping, mounting presets, or pan/tilt: the three
  frames, the bugs fixed 2026-07-12/13, and the yoke findings with the
  hardware protocol that verified them.
- `docs/design/GUIDE.md` - the authority for buttons, sizes, type,
  dialogs, states, tables, icons and wording. REQUIRED READING before
  any UI work; a change of the look changes the guide in the same commit
  (`docs/design/README.md` is history).
- `tests/README.md` - suite layout + visual-regression workflow.
- `demos/README.md` - the reproducible demo rigs/shows that double as
  project templates and test data.

## Non-obvious facts that cost time to learn

- The **offscreen Qt platform on Windows has no font database**: text
  renders as fallback boxes. Pixel tests that involve glyph shapes are
  therefore per-platform (`tests/visual/goldens/<platform>/`); for a
  true-font look, render on the native platform (no QT_QPA_PLATFORM
  override - works on a desktop session).
- **QLC+ model names can carry trailing spaces** (e.g. the bundled
  Stairville par: `"Retro Flat Par 18x12W RGBW "`). Keep
  manufacturer/model strings verbatim; library lookup matches exactly.
- The **compact serializer stores show block templates in per-file
  top-level tables** (`block_defs` / `light_block_defs`). Never merge or
  copy show dicts between config YAMLs at the raw-YAML level - refs
  land in the wrong file's table and corrupt silently. Go through the
  object model (`utils/config_merge.py` is the reference).
- **Fixed-width buttons narrower than ~40px clip their glyph**: the
  theme puts 14px horizontal padding on QPushButton, and Qt clips the
  label to the content rect (the glyph truncates *inside* the widget,
  no overflow). Use `TOOLBAR_BTN_WIDTH` from
  `gui/ui_metrics.py`; the sweep in
  `tests/visual/test_widget_clipping.py` enforces this - add new
  fixed-width icon buttons to its collectors.
- **Coordinate frames:** stage/config space is X centered left-right,
  Y depth centered (negative = front/audience), Z height. Renderers
  build geometry in the Y-up SCENE frame: stage X -> scene X, stage Z
  (height) -> scene Y, stage Y -> scene Z. That mapping SWAPS two axes,
  so it is a REFLECTION (det -1) - the scene is a mirror of the stage.
  It is corrected once, at the view matrix (`DISPLAY_FLIP` in
  visualizer/renderer/camera.py, negates scene Z), giving stage ->
  display (x, z, -y), det +1. Consequences: the camera orbits in
  DISPLAY space (a given azimuth views the opposite side from what it
  used to - hand-placed test cameras carry +180), and the solver keeps
  working in the SCENE frame, so DMX is unaffected by the correction.
  Full write-up: docs/gl-gotchas.md #4. Marks and stage planes
  (`autogen/spatial.py`) are in the centred stage frame like fixtures.
- **Fixture orientation has exactly ONE table**
  (`utils/orientation.py` `MOUNTING_PRESET_ANGLES`): absolute
  (yaw, pitch, roll) per mounting, in the scene frame, with
  R = Ry(yaw) @ Rx(pitch) @ Rz(roll). Never write a second copy.
  The presets are BODY orientations (how the chassis sits), NOT
  home-beam directions - a mover's aim comes from the pan/tilt solve.
  `hanging` is a +90 pitch that flips the chassis (pre-rebrand
  convention, restored 2026-07-13 after a 2026-07-12 "beam-direction"
  rewrite broke every mover rig). DO NOT re-derive these from where the
  home beam points - that is exactly what went wrong. `mounting` is a
  LABEL; the angles carry the truth, and config load corrects the
  2026-07-12 values + all-zero angles onto the table
  (`migrate_orientation_angles`). Correctness is pinned END TO END by
  `test_orientation.py::TestAimingEndToEnd` (aimed mover lands its beam
  on target), never by the home-beam direction.
- The QLC+ workspace XML schema is **identical between QLC+ 4.14.4 and
  5.2.1**; the export version selector only stamps `<Creator><Version>`.

## Current state (update when it changes)

As of 2026-12-25: **v1.5.7 is the latest release** (tag `v1.5.7` at
`31afa6d`, the truss crash and the order of the universes in the export; merged
into v1.6). **In progress: v1.7
timeline ergonomics** on branch `v1.7-timeline-ergonomics` (edge fades,
crossfade on overlap, 16-bit pan/tilt, yoke export parity, undo of
dialogs); v1.5.6 is merged into it (notes at the end of
`docs/timeline-ramps-plan.md`). Open before `main`: the Hero Spot 60
hardware tests. **MIDI control of the Live tab is built** on branch
`v1.9-midi-control` (from v1.7; `docs/midi-control-plan.md`), to be checked
on the user's APC mini mk2. **In progress: matrix effects (v1.6b)** on
branch `v1.6b-matrix-effects` (from the MIDI branch), all six stages
built, decisions in `docs/matrix-plan.md`. **Many universes: built, in the matrix branch**
(`docs/profiling-plan.md`, target 20 universes at 44 Hz on an i3 NUC). New light
calculation on by default; the faster 3D view and the output in its own process
(`LM_OUTPUT_PROCESS=1`) are off until `scripts/nuc_check.py` ran on the NUC;
without either of them the output can still drop to 14 packets a second while
the 3D view is open. **In progress: v1.6 stage
refinement** on branch `v1.6-stage-refinement` (from the matrix branch),
all 12 stages and a finishing round built (`docs/stage-setup-plan.md`, what is
left is at the end of its stage 12). The rig-blocked checks (bench pre-flight, INVERT DMX, the
LTC bench, busking against a real node) are post-release verification
in ROADMAP's "v1.5.0 release gate" section.

Ground rules for fix and cleanup work (from v1.5.5, still in force):
no unintended rendered-pixel changes; win32 goldens come from the Windows
CI run (`win32-goldens` artifact, tests/README.md), never from Linux; and every export hash change is named in the CHANGELOG.

History: the dated session notes (July to November 2026) were
condensed into the facts below on 2026-11-21; the full log is
`git show 8ed6258:CLAUDE.md`. Per-feature decisions and status logs
live in the plan docs (`docs/*-plan.md`; finished ones in
`docs/archive/`, indexed by its README). Docs older than 2026-07-14
use the OLD milestone numbers (old v1.6 timeline = v1.7, old v1.7 sync
engine = v1.8). Pattern worth remembering from the v1.5 desk checks:
the engine maths was right every time and every defect was the UI
misreporting state, so a green suite does not mean a working surface.

## Subsystem facts and traps

### Tests and environment

- Linux env: `~/miniforge3/envs/lichtmaschine/bin/python` (no
  `python` on PATH). New PC: `pip install -r requirements.txt`
  (pytest-timeout is in it; the suite's 120 s budget needs it).
- `pytest tests/unit -n auto` and `tests/e2e -n auto`; `tests/visual`
  SERIAL, and never regenerate goldens under `-n` (tests/README.md).
  Run anything file-sized with `-n auto`: ThemeManager.apply cost
  accumulates when whole UI files run serially in one process.
- `QMenu.exec` freezes the suite silently (guarded; qt-gotchas #7 has
  the py-spy recipe). `processEvents()` never delivers DeferredDelete,
  so a suite-wide autouse fixture flushes it (qt-gotchas #9).
- Anything that destroys a MainWindow without closing it must call
  `MainWindow.wait_for_background_workers()` first (the autosave
  QThread abort of the 1.5.5 release run).
- `tests/desk` plays the exports in the real QLC+ 4 and 5 and drives the real
  window on a virtual screen, sandboxed (tests/README.md "Desk tests").
  Run it with `-n 7` after changes to the export, the output or the 3D
  views; it finds what the offscreen tests stub out.
- GL tests: the Windows OFFSCREEN platform never initialises a
  QOpenGLWidget (`isValid()` False), so skip on that, not on
  `context() is None`; the Windows desk has a real standalone moderngl
  context (GL 3.3). On Mesa, `simple_framebuffer` leaves
  GL_INVALID_OPERATION behind: drain `ctx.error` first. Several GL test
  processes at once can crash the Windows driver. Two live standalone
  moderngl contexts on one thread are unsafe.
- Python locks are not fair: bound the writers in concurrency tests.
- Export hashes: `PYTHONHASHSEED=0 python scripts/export_hash_check.py
  out.txt` covers the demo RIGS only; hash the demo SHOWS with
  `main.py export demos/shows/<x>.lms --out ...`. The export draws only
  from its own `random.Random` instances. Compare base vs head on ONE
  machine: the user GDTF dir and the gitignored `gdtf_fixtures/` shadow
  definitions, and a git worktree lacks `gdtf_fixtures/`.
- `tests/conftest.py` excludes `gdtf_fixtures/` and the user library
  sources from the hermetic suite (the unwrapped function is parked as
  `fl._real_fixture_search_dirs`).
- Known one-off CI intermittents (steps run `-v` to name a repeat):
  Ubuntu `test_screensaver.py::test_grid_and_corner_marks_are_painted`
  read a 239 background once; a Windows e2e run died silently once.
- PERF RULE: anything on a timer that walks the whole config must be
  measured against a ~1 MB project, not the demos.

### Shell, Qt, theme, i18n

- There is NO QMenuBar: the topbar (`gui/widgets/topbar.py`) carries
  SETUP/SHOW/LIVE nav driving a tab-bar-hidden QTabWidget by index;
  gui.py inserts Edit/Render into `overflow_menu`. Shortcuts only work
  because `register_menu_shortcuts` re-adds them to the window.
- Themes are token dicts (`gui/theme_tokens.py`) rendered through
  `resources/themes/theme.qss.template`; there are no .qss files.
  Accent Glutorange #F0562E, radius 0, Barlow UI font (fonts in
  `resources/fonts/`, registered by `gui/fonts.py`; visual tests
  register them too, so goldens pin real glyphs). The app-wide
  `QWidget { font-family }` rule overrides `setFont`: a widget that
  needs another family pins it in its own stylesheet. Letter-spacing
  and caps go through `gui/typography.py` (QSS cannot).
- Chrome colours live ONLY in `gui/theme_tokens.py` (lint:
  `tests/unit/test_theme_lint.py`; data palettes are its allowlist).
  Inline `setStyleSheet` strings are baked and never see a theme
  switch: use `gui/theme_style.bind_style` (re-applies on StyleChange)
  or a template rule keyed by objectName/property. Read the theme only
  through `gui/theme_style.active_tokens` / `active_theme_name` (the
  APPLIED theme; `ThemeManager.current()` lags a switch); no private
  copies (lint), deferred import inside `timeline_ui`.
- ALL QSettings access goes through `utils/app_settings.app_settings()`;
  identity lives in `utils/app_identity.py`.
- i18n: every UI string is a literal
  `QCoreApplication.translate("<Context>", "...")` call, one context per
  module (pylupdate6 cannot see wrappers, aliases or f-strings: format
  AFTER translate). Module constants cannot translate at import time
  (the translator is installed later): mark them with
  `QT_TRANSLATE_NOOP` (imported by bare name) and translate where shown.
  Never read a displayed text back as a key (itemData or a flag).
  `translations/lichtmaschine_de.ts` is the source of truth;
  `scripts/update_translations.py` scans gui/, timeline_ui/ and
  visualizer/ and normalises the .ts layout, and
  `tests/unit/test_i18n_coverage.py` fails on any string without German.
- UI separator is " · ". Song combo itemData carries the raw name:
  never read `currentText` for the key.
- `main.py` dispatches CLI subcommands (`export`, `morph`) BEFORE any
  PyQt import; keep new subcommands above the Qt imports. The packaged
  exe (`lichtmaschine.spec`) is windowed, so console output is
  invisible.

### Data model and persistence

- SHOW (setlist) -> SONGS -> PARTS. `Song` was `Show` (`config.songs`);
  YAML writes `songs:` + `setlist:` and loads legacy `shows:` forever
  (fixture: `tests/fixtures/legacy_band_midsize.yaml`).
- **Multi-group fixtures:** `Fixture.groups` is the source of truth;
  there is NO `fixture.group` (removed in v1.5.6, stage 5 of
  `docs/multi-group-fixtures-plan.md`). Read the primary with
  `config.models.primary_group_name` / `primary_group`, write
  `fixture.groups`. groups[0] is primary (data colour, orientation,
  role, export intensity: first-group-wins). Legacy `group:` loads
  forever; save writes only `groups` (CSV/JSON fixture lists still
  carry the primary as `group`). Indexed targets (`Group:N`) index into
  that group's derived order. Two groups' lanes writing the same
  channel is the output arbiter's job: lane order wins.
- Project files carry a top-level `schema_version` (missing = 0);
  raw-dict upgrades go in `config/migrations.py` as ONE new step per
  version (append, bump CURRENT, never renumber), run on the compact
  dict before `expand_compact`. Repairs that must run on every load
  stay at object level (orientation correction).
- `Configuration.save` writes a temp file and swaps it in; unknown keys
  from newer files are skipped and listed in Help > Warnings. libyaml C
  dumper/loader; autosave snapshots on the UI thread and writes on a
  worker (`utils/autosave.write_snapshot`); the dirty fingerprint is
  pickle-based.
- Fixture definitions: one canonical `FixtureDefinition`
  (`utils/fixture_library.py`); GDTF via `utils/gdtf_loader.py`. Search
  priority: user GDTF > `gdtf_fixtures/` > `custom_fixtures/` > user
  QXF > QLC+ dirs. Every rescan calls `invalidate_fixture_caches()`,
  which clears caches in other modules BY NAME (vulture reports those
  clearers as unused: keep them). GDTF Share files must never be
  committed or bundled; the Share password lives only in keyring.
  GDTF auto-pull keeps its gates (exact identity + channel footprint +
  geometry), because a GDTF shadow swaps the whole definition.
- Matrix grid: `FixtureGroup.matrix` (None = a line, as before) holds only
  the row source and rows set by hand; cells, columns and pixels are derived
  by `utils/matrix_grid.build_grid`. Per frame use `lane_grid`, which keeps
  what it built. Dimmer effects run ONLY through `effects/spread.run_dimmer`,
  natively and in the export; do not call the registry yourself. Movement
  counts its heads through `effects/spread.head_place` on `head_grid` (only
  heads that move, each one cell) before anything else sees the index. The looks
  (`effects/looks.py`) are pure functions of place and beat; DMX for them is
  sampled only by `utils/artnet/look_writer.LookPlan`, pixel by pixel, for
  the Live tab, the timeline (a colour block with `look` set) and the export.
  A look must repeat after 16 beats, or its export cannot loop.
  Saved texts and pictures are in `Configuration.look_pool`; their look id on
  the Live tab is `pool:<name>`. Replace that dict, never change it in place:
  the output thread reads it.
  Text and pictures (`effects/content.py`) are looks with content, on the
  timeline only: `look_content` keeps what it built for a grid size and knows
  when a text repeats. The picture is inside the block, a PNG in base64.
- Undo of the rig: an action on the Stage or Fixtures tab that changes the
  project runs in `with rig_undo.step(...)` (`gui/stage_undo.py`) and gets a
  line in `ACTIONS` of `tests/e2e/test_stage_undo.py` or
  `test_fixtures_undo.py`; what changes the rig as a whole runs in
  `rig_undo.outside()`. A change that is no step makes an older step refuse
  when both touch the same value, and then the whole list is gone.
- A truss has its own height (`StageElement.z_height`, schema 4), a tower its
  top: a lamp on a tower keeps its own height below it, so never write the
  height of a truss into its lamps yourself (`height_on`, `height_set`,
  `goes_with` in `utils/stage_element_catalog.py`). The layer
  only shows and hides, its height is for lamps put on it by hand.
- Where the metal of a truss is knows only `utils/truss_shape.py` (metres, y
  DOWN the plan, not turned); from and to the scene with `on_truss` and
  `place_on` of `gui/stage_move.py`. Symbols on plan and
  plot turn only through `utils/orientation.plan_symbol_angle`.
- The printed plot: whatever is drawn there goes into `Shapes`
  (`gui/plot_sheet.py`) so that texts keep off it, and a new text gets its place
  from `gui/plot_texts.Places`, before anything is painted. A page is laid out at
  300 dpi (`DPI`), also for a coarser PNG. Sizes of texts are in
  `sheet.tm`, never `mm`. `tests/plot_check.py` finds overlaps. Sides are the performer's
  there (`side_of`): -X is stage right. Real sizes of lamps come from
  `utils/fixture_size.py`.
- What the mouse means on the plan decides `StageView.thing_at` alone, never
  `itemAt`: several lamps may lie there. The z value of a lamp is its height;
  do not raise a selected one. What a layer locks and what a lamp gets that is
  put on one is in `utils/stage_layers.py`, for both tabs.
- Things on the plan move only through `gui/stage_move.py` (a drag, or `put` for
  places without the mouse) and `gui/stage_arrange.py` (keys, align, spread,
  copies); which truss catches a lamp decides `docking_at` alone. New lamps
  get their places from `utils/free_places.py`, copies their address, name and
  groups from `utils/fixture_copies.py`.
- What moves a selection asks `stage_move.movers` for it: a truss takes its
  lamps along, so lamps selected with it must not be moved again. The page for
  elements (`gui/element_panel.py`) only calls methods of `StageView`.
- Positions: ids are namespaced `preset:` / `preset:element:` /
  `mark:`. The Stage tab PLACES marks, the movement dialog PICKS one,
  the Live POSITION pool AIMS movers at one. Movement targets resolve
  plane > spot > point > manual, and a dangling spot name falls
  through to the world point.
- Morph (`utils/morph/`, authority `docs/design-show-morphing.md`):
  morphed lane ids are DERIVED for determinism; the compile MUTATES
  config B in two reported cases, so deepcopy B for dry runs. Patchbay
  edges are GROUP-keyed (format 2); `migrate_legacy_edges` collapses
  format 1 and broadens coverage (union semantics).

### Output and playback

- ONE `OutputArbiter` (`utils/artnet/arbiter.py`) owns the one
  ArtNetSender and a 44 Hz pull loop; layers carry channel CLAIM masks.
  The playback slot is EXCLUSIVE (timeline XOR Auto, contended at PLAY
  time; a second producer is refused). The loop has OWNERS: a producer
  calls `start(OWNER)` / `release_loop(OWNER)`, never `stop()`. The SHELL owns policy on
  the shared arbiter (`MainWindow.output_arbiter()`), adapters only on
  private ones. Every producer keeps channel maps from when it was
  built: after a rig edit call `MainWindow.on_groups_changed()` (its
  `sync_output_rig` refreshes them all). Pause layer sits below playback, the Live busk layer on
  top; Live composites write `state.intensities` + `state.shapes`
  (there is no effect engine slot in production). Native output is
  ArtNet only.
- Each universe has its own node (`arbiter.artnet_targets_from_config`,
  `set_targets`), without an address it is broadcast; E1.31 and USB ones go to
  the first node. Setup edits reach a running output through
  `MainWindow.follow_output_addresses()`. ArtNet numbers are
  unique per node, not per project; where everything goes to one address (the
  viewer, Auto mode's own address) ask `universe_mapping_from_config` with
  `one_node=True`. Packets leave through `utils/artnet/fast_send.py`.
- `get_channels_by_property` matches preset OR group, so RGB channels
  land in `color_wheel_channels` (documented in
  `tests/unit/test_dmx_masks.py`).
- Timeline edits during playback: one
  `utils/timeline_edit_lock.TIMELINE_EDIT_LOCK`; never take the
  controller's `_render_lock` inside it. EVERY change of a block goes
  `with TIMELINE_EDIT_LOCK.of(lane):` (the runtime lane): that is also how
  the output hears of it. `tests/e2e/edit_watch.py` checks it.
- The light is calculated by the table of the whole rig
  (`utils/artnet/light_engine.py`, `utils/frame_table/`), which reads the
  STATE of the layers and does not call their `render`. `render`, `compose`
  and `_hardware_frame` are the classic way (`LM_LIGHT_ENGINE=classic`, and
  after an error). Whatever the table reads may change in the middle of a
  frame: iterate over copies.
- **A changed or new effect has to be written twice:** a dimmer effect in
  `effects/dimmer_effects.py` and in `KERNELS` of
  `utils/frame_table/dimmers.py`, a movement shape in
  `effects/movement_effects.py` and in `shape_at` of
  `utils/frame_table/heads.py`. A look only once (`effects/looks.py`). A new
  field of a block that changes the light belongs into
  `utils/frame_table/lanes.py`, one of the Live tab into `busk.py` and into
  `LIVE_FIELDS` of `utils/artnet/output_process.py`. An effect the table does
  not know ends it for the WHOLE rig (Help > Warnings).
- Reporting a change to the output: blocks through the edit lock above, places
  and marks through `arbiter.stage_changed()`, the patch through
  `MainWindow.on_groups_changed()`. A new way to edit gets a `do_` method in
  `tests/e2e/twin.py`.
- The referee after every change of the light, a few minutes:
  `python scripts/frame_referee.py check <reference> --engine
  scripts.frame_referee_table:Program`. The reference comes from
  `... record <reference>` in a checkout from before the change; after an
  intended change record it anew with the classic way.
- `LM_OUTPUT_PROCESS=1` runs the output in its own process
  (`utils/artnet/output_remote.py` is the window's side, README there). It has
  only what the window sent it; a setter of the arbiter that is not passed on
  through `_both` does nothing there.
- Shutters: 255 is NOT always open and 0 is often closed. Take the value
  from `utils/shutter.py` (native: `FixtureChannelMap.shutter_open`,
  export: `shutter_values_to_export`), never write 255 yourself.
- LTC: `MainWindow.ltc_service()` / `arm_ltc_chase()` own policy; the
  STOP button goes through `_on_stop_clicked` (operator stop disarms),
  runner stops bypass it; NO_SIGNAL never stops the show.
- MIDI boards: `utils/midi/` (Qt-free but `runtime.py`), `gui/midi/` and the
  MIDI tab. `gui/midi/controller.py` runs without the tab. A board is one
  JSON file (`resources/midi_boards/README.md`); a new one needs no code.
  Tests never see real ports (`tests/conftest.py`), use
  `tests/midi_fakes.FakePorts`. `utils/midi_utils.py` and
  `config.midi_input_devices` are something else: QLC+ export profiles.
- The visualizer feed is off by default; the viewer's ArtNet listener
  locks each universe to one source (loopback mirror wins).

### Geometry and visualizer

(The coordinate-frame and mounting-preset facts are in "Non-obvious
facts" above; `docs/coordinate-frames-and-orientation.md` has the
detail.)

- GDTF meshes are authored HANGING; `gdtf_draw_plan` canonicalizes
  posture by tree z-extent. The GDTF chain is the real yoke:
  `solver_to_gdtf_axes` converts solver degrees at the GDTF chassis
  boundary and in the arbiter (hardware packets only; mirror and
  callbacks stay in solver convention). Physical pan/tilt rotate
  opposite-handed about the GDTF axes (hardware-verified on a Hero
  Spot 60). `.qxf` movers get the synthetic yoke
  (`utils/yoke.fixture_yoke`). The `.qxw` export converts through the
  arbiter's own `utils/yoke.wire_pan_tilt` (movement steps via
  `convert_solver_dmx`, static aims via `export_aim_wire`), so it is
  byte-identical to the wire; `scripts/yoke_parity_census.py` checks
  that (docs/yoke-export-parity-plan.md).
- The composable renderer is the default; `FIXTURE_RENDERER=legacy`
  and failed capability detection fall back to the legacy classes in
  `visualizer/renderer/fixtures.py`. `QLC_GDTF_MESHES=0` disables GDTF
  meshes. `RenderEngine` replays its last state on every
  `initializeGL`.
- Views get their lamps from `visualizer/lamp_drawing.create_fixture_manager`:
  one by one, or equal lamps together (`renderer/batched_fixtures.py`, off by
  default, Settings > "Faster 3D view (trial)" or `LAMP_DRAWING=batched`). A
  change to the picture in `composable_fixtures.py`, `emitters.py`,
  `chassis.py`, `components.py` or `floor_projection.py` belongs in both;
  `tests/visual/test_batched_fixtures.py` compares them.

### Gig kit (machine-local, never committed)

`shoo_bee_doom/` (the real SBD project, venue configs, per-song LTC
WAVs, audio), `gdtf_fixtures/`, `dist/Lichtmaschine/` (rebuild:
`pyinstaller lichtmaschine.spec`) and the bench kit (`bench_kit.*`,
`tester.lms`, `scenes/bench/`) live only on the desk PC.
`retarget_heads.py` then `tame_head_envelopes.py` must re-run after
any re-morph, in that order; both match on `target_point`. Share
credentials sit in each machine's Windows vault (re-enter via
Settings > GDTF Share Account).
