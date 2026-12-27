# Tests

```bash
python -m pytest tests/unit -n auto -q  # the main suite, parallel
python -m pytest tests/e2e -q           # end-to-end MainWindow workflows
python -m pytest tests/visual -q        # visual/pixel regression tests (serial)
python -m pytest tests/integration -q   # network/hardware-adjacent tests
python -m pytest tests/desk -n 7 -q     # the real QLC+ and the real window
```

Runtimes as of 2026-10 on a 16-core Linux box: unit about 10 s under
`-n auto`, e2e about 10 s, visual about 5 s. CI (`.github/workflows/
tests.yml`) runs unit, e2e and visual on Linux and Windows, on every
push and before every release build; the Windows visual run is where
the win32 goldens get compared (see "Pinned Qt/GL stack" below).

Everything runs headless via `QT_QPA_PLATFORM=offscreen` (set at the top
of each Qt-touching test module).

## Parallel runs (pytest-xdist)

`-n auto` runs the unit tier across all cores (seconds on a many-core
machine, where a serial run of the same tier takes the better part of
an hour; needs `pip install pytest-xdist`). Each worker is
its own process with its own QApplication, so the Qt fixtures are safe.
Rules of thumb:

- `tests/unit` parallelizes cleanly. Tests that write files must use
  `tmp_path` (never a shared repo-root path - `test_vc_layout.py` was
  the one offender and is fixed).
- Keep `tests/visual` serial, and NEVER regenerate goldens
  (`QLC_REGEN_GOLDENS=1`) under `-n` - concurrent writers to the same
  golden PNG race.
- A parallel failure that passes serially usually means shared mutable
  state (a shared output file, QSettings cross-talk); fix the isolation,
  don't drop xdist.
- Do NOT run whole UI-heavy test files (`test_live_tab.py`,
  `test_structure_tab.py`, `test_shows_tab_chrome.py`, ...) serially in
  one process "to check a few files": their per-test fixtures re-apply
  the theme to every widget in the process, and torn-down widgets
  accumulate, so theme-apply cost grows with every test - a run that
  takes seconds per test under `-n auto` (fresh worker processes,
  tests spread out) crawls to 30+ minutes single-process (found
  2026-07-14, a three-file serial run sat in `ThemeManager.apply` for
  49 minutes). Run single test classes serially, or use `-n auto` for
  anything file-sized.
- Every test has a 120 s hang budget (`timeout` in `pytest.ini`,
  pytest-timeout, thread method). A test that blows it gets every
  thread's stack dumped and its process ended; under `-n` xdist reports
  the crashed worker and carries on. Raise it for one test with
  `@pytest.mark.timeout(N)`, never globally.
- When a run seems stuck: check `Get-Process python` ages first (a
  suite whose workers are far older than the expected runtime is hung
  or crawling, not busy), then `py-spy dump --pid <worker>` names the
  exact test and blocking call. See docs/qt-gotchas.md #7 for the
  modal-dialog variant of a silent hang.

## Layout

- `unit/` - the main suite: data model, serialization, exporters,
  effects, tabs/widgets behavior, renderer state. One
  `test_<area>.py` per area; every shipped feature has tests here.
- `visual/` - pixel-level regression tests (see below) plus a few older
  interactive scripts that open windows for manual inspection
  (`test_sublane_blocks.py`, `test_sublane_ui.py`).
- `e2e/` - end-to-end workflows driving the real `MainWindow` (universe
  -> fixtures -> stage -> structure -> timeline -> playback), asserting on
  the configuration model, never on pixels. `e2e/conftest.py` states the
  rules: only GL surfaces, sockets and hardware probes are stubbed, and
  every modal is guarded so none can block.
  `e2e/test_same_light.py` makes random edits in two windows, one for each
  calculation of the light, and compares the packets; its docstring says how to
  search longer. A new way to edit the light gets a `do_` method in
  `e2e/twin.py`. The output process (`LM_OUTPUT_PROCESS=1`) is compared there
  too.
- `LM_OUTPUT_PROCESS=1 pytest tests/unit tests/e2e -n auto` runs the suite with
  the output beside the window (as a thread, so that the replaced senders of
  the tests are used). Tests that look into the calculation itself are skipped.
  `unit/test_output_process.py` has the ones with a real process.
- `integration/` - tests that touch sockets/devices (marked
  `integration`; deselect with `-m "not integration"`).
- `desk/` - the checks that used to need somebody at the desk (see
  "Desk tests" below).
- `fixtures/`, `test_fixtures/` - shared test data.

## Desk tests

`tests/desk` runs on a Linux PC, takes about two minutes and needs nobody to
watch. It skips where a tool is missing (CI skips it). Once per computer:

```bash
sudo apt install bubblewrap xvfb
python scripts/install_desk_tools.py    # QLC+ 4 and 5, into ~/.cache
```

- `test_qlcplus_playback.py` exports the demo shows, plays them in the
  real QLC+ 4 and QLC+ 5 and compares each ArtNet frame with what the app sends itself.
  Its docstring lists what is left out of the comparison.
- `test_real_window.py` opens the real window on a virtual screen, clicks
  through the tabs, plays a song, and checks the 3D view and the DMX. Use
  `DESK_PICTURES=<folder>` to keep its screenshots. Under `-n` the workers
  share one run of the window, and the window sees only its own MIDI board.
- `test_stage_window.py` works the Stage tab with the mouse of the virtual
  screen (XTest): clicks, drags, right-click menus, turning and
  shortening a truss with a lamp on it, and deleting trusses, which once
  crashed inside Qt.
- `test_new_project_window.py` starts a project from nothing, with mouse and
  keys: empty stage, search, mode, copies, Delete, save, open.
- `test_plot_window.py` types the title block, exports the stage plot, reads the
  PDF, saves, and opens the project and the window of the export again.

Everything runs in a sandbox (`sandbox.py`) with its own home folder and no
network, so it cannot reach a rig or the settings of the user. Playback is
in real time, hence `-n`. Run it before a release and after changes to the
export, the output or the 3D views.

MIDI ports belong to the whole computer: two windows at once press each
other's board. If `test_real_window.py` fails under `-n`, run it with
`--dist loadfile`. With `LM_OUTPUT_PROCESS=1` in front the desk tests check the
output process.

## Visual regression testing

Functional tests can't see a glyph that renders as a cut-off sliver.
`tests/visual/harness.py` provides two kinds of pixel checks:

**Glyph-clipping sweep** (`test_widget_clipping.py`, default suite).
Grabs each fixed-width icon button with and without its text; the diff
is exactly the glyph ink, which must stay inside the widget and span at
least the font-metrics advance. Catches the "+ clipped by QSS padding"
class of bug in both themes. When you add a fixed-width icon button,
add it to the collector for its tab. Auto-sized buttons can't clip;
long-text fixed-width buttons would false-positive under the offscreen
fallback font - review those by hand.

**Golden screenshots** (`test_golden_screenshots.py`, default suite,
skips when no golden exists for the platform). Deterministic scenes
(the stage plot PNG, the Fixtures table with tints + conflict cells,
the Stage Layers panel) compared against
`tests/visual/goldens/<platform>/*.png` with per-pixel tolerance.
After an intended UI change:

```bash
QLC_REGEN_GOLDENS=1 python -m pytest tests/visual/test_golden_screenshots.py
# review the changed PNGs, then commit them
```

There is no Windows desk any more, so the win32 goldens come from the
Windows CI runner: when a comparison fails there, the Tests workflow
renders the whole set anew and uploads it as `win32-goldens` (kept 14
days), with the differences next to it. Fetch it, look at every changed
picture, copy the intended ones over and commit them:

```bash
gh run download <run id> -n win32-goldens -D <empty directory>
```

Caveat: the offscreen platform on Windows has no font database - text
renders as fallback boxes. Goldens therefore pin layout, geometry, and
colors, not glyph shapes, and are per-platform. For a true-font look at
painted output (e.g. the stage plot), render on the native platform
(no `QT_QPA_PLATFORM` override) and inspect by eye.

### Pinned Qt/GL stack

`requirements.txt` floats PyQt6 and the GL packages (`>=`), and a newer
Qt raster engine legitimately moves pixels, so a golden is only
comparable against the stack that rendered it. `constraints/qt-gl.txt`
pins that stack exactly (PyQt6, PyQt6-Qt6, PyQt6-sip, moderngl,
glcontext, PyGLM), and every CI install plus the release build use it:

```bash
pip install -r requirements.txt -c constraints/qt-gl.txt
```

The Windows CI runner has no GL 3.3 driver, so the real-GL tests (and
the GDTF mesh golden among them) skip there and stay a desk check; the
Qt-raster goldens all compare. Install the same way on the desk before
regenerating goldens. Bumping a
pin is a pixel change: take the win32 goldens from the Windows CI run with the
new versions and commit both together. `tests/unit/test_repo_infra.py`
(`TestQtGlConstraints`) checks the file pins with `==`, covers exactly
that stack, and is used by every workflow install.

## Conventions

- `conftest.py` provides the session `qapp` and small model fixtures
  (`sample_configuration` etc.).
- Test modules start with a docstring stating the *contract* under
  test, and where useful, the historical breakage the test pins.
- New feature = tests in the same commit; UI change = visual check in
  the same commit.
