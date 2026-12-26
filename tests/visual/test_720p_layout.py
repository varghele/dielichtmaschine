# tests/visual/test_720p_layout.py
"""Every tab stays functional on a small (720p) screen.

The real MainWindow, demo project loaded, forced to 1280x720 the way a
small laptop would size it. Per tab: (1) the tab's minimumSizeHint
must FIT the viewport the shell leaves it - Qt propagates tab minimums
through the stack into the WINDOW minimum, and Windows enforces that
via WM_GETMINMAXINFO, so a tab that wants more than the screen keeps
the whole window from fitting the display at all; (2) a golden
screenshot pins how the squeezed layout actually renders.

History: as probed 2026-07-18, STRUCTURE wanted 642px of height
against the ~614 the shell leaves at 720p and LIVE wanted 1458x970 -
together they pushed the window minimum to 1462x1020, so a 720p
display could not show the whole app. Fixed the same day with
explicit 720p minimum-size floors on the LIVE pools host and the
STRUCTURE centre column (the floors override the layouts' demanded
minimums; the squeezed renders are pinned by the goldens here). A tab
that regresses past its viewport fails its fit test again - add an
xfail mark in TABS only with a plan to remove it.

Construction mirrors tests/e2e/conftest.main_window (ShowsTab does
not construct headlessly without the stubs); the scene library is
injected in-test because scenes/ categories are machine-local data.
"""

from __future__ import annotations

import os
import re
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.visual.harness import compare_to_golden

W, H = 1280, 720

#: (tab index, golden slug, known-720p-overflow reason or None)
TABS = [
    (0, "configuration", None),
    (1, "fixtures", None),
    (2, "stage", None),
    (3, "structure", None),
    (4, "shows", None),
    (5, "auto", None),
    (6, "live", None),
    (7, "midi", None),
]


def _tab_params():
    for index, slug, overflow in TABS:
        marks = ()
        if overflow:
            marks = (pytest.mark.xfail(strict=True, reason=overflow),)
        yield pytest.param(index, slug, id=slug, marks=marks)


@pytest.fixture(scope="module")
def small_window(qapp, tmp_path_factory):
    yield from open_small_window(qapp, tmp_path_factory)


def open_small_window(qapp, tmp_path_factory):
    """The real shell at 1280x720 with the demo project open.

    Module-scoped: MainWindow construction is expensive and every test
    only switches tabs. monkeypatch is function-scoped, so the e2e
    stubs ride a manual MonkeyPatch that undoes at teardown.

    Runs against a VIRGIN QSettings directory: earlier tests in the
    same process (the e2e suite's real MainWindows) legitimately
    persist UI state - splitter positions save on tab-away - and a
    splitter state captured at another window's geometry shifts the
    stage/structure layouts off their goldens (2026-07-21: the full
    e2e-then-visual run failed exactly those two goldens while either
    suite alone passed). Golden windows must start from factory state.
    """
    from _pytest.monkeypatch import MonkeyPatch
    from PyQt6.QtCore import QEvent, QSettings
    from PyQt6.QtWidgets import QApplication

    from utils.app_settings import app_settings
    previous_root = os.path.dirname(os.path.dirname(
        app_settings().fileName()))
    QSettings.setPath(QSettings.Format.IniFormat,
                      QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings-720p")))

    from gui.theme_manager import ThemeManager
    from tests.e2e.conftest import _install_headless_stubs, \
        _warm_fixture_cache

    mp = MonkeyPatch()
    _install_headless_stubs(mp)
    _warm_fixture_cache()
    ThemeManager().apply(qapp, "dark")

    from gui.gui import MainWindow
    window = MainWindow()
    window.status_timer.stop()
    # On a slow machine it wrote a recovery copy beside the demo project, and
    # the next run waited for an answer to "Recover unsaved changes".
    window._autosave_timer.stop()
    window.shows_tab.artnet_enabled = False
    window.shows_tab.tcp_enabled = False
    mp.setattr(window, "_launch_visualizer", lambda *a, **k: None,
               raising=False)

    # Machine-independent SCENES pool (scenes/ categories are local
    # gig data): the same in-test library the Live golden uses.
    from config.models import Scene
    from scenes.scene_library import SceneLibrary
    scene_lib = SceneLibrary(scenes_directory=os.path.join(
        os.path.dirname(__file__), "no_such_scenes_dir"))
    for name, cat, color in (("Warm Wash", "looks", "#F0562E"),
                             ("Cold Snap", "looks", "#4ECBD4")):
        scene_lib.add_scene(Scene(name=name, category=cat, color=color),
                            category=cat)
    window.scene_library = scene_lib
    window.live_tab.set_scene_library(scene_lib)

    demo = os.path.join(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))),
        "demos", "shows", "club_band.lms")
    window.open_recent_config(demo)
    # The open flow defers the actual load through a 100 ms
    # QTimer.singleShot; processEvents() alone does not advance the
    # clock, so whether the project was loaded by grab time depended
    # on wall time spent elsewhere (the goldens raced run-to-run).
    # qWait pumps AND waits - block until the load really happened.
    from PyQt6.QtTest import QTest
    for _ in range(200):
        if window.config.songs:
            break
        QTest.qWait(20)
    assert window.config.songs, \
        "the demo project did not load in the 720p fixture"
    _wait_audio_quiescent(window)
    window.page_stack.setCurrentWidget(window.tabWidget)

    # The WINDOW minimum a real WM would enforce, before we override
    # it to force the small geometry (test_window_minimum reads this).
    natural_min = window.minimumSizeHint()

    window.setMinimumSize(1, 1)
    window.resize(W, H)
    window.show()
    for _ in range(20):
        QApplication.processEvents()

    window._natural_min = natural_min
    try:
        yield window
    finally:
        for tab in (window.shows_tab, window.stage_tab, window.auto_tab):
            try:
                tab.cleanup()
            except Exception:
                pass
        window.deleteLater()
        QApplication.sendPostedEvents(None,
                                      QEvent.Type.DeferredDelete.value)
        QApplication.processEvents()
        QSettings.setPath(QSettings.Format.IniFormat,
                          QSettings.Scope.UserScope, previous_root)
        mp.undo()


def _wait_audio_quiescent(window):
    """Pump until the STRUCTURE audio row's load chain is idle with data
    present, held across a stability window.

    The audio row loads through TWO chained worker threads
    (AudioLoaderThread decode, then WaveformGeneratorThread analysis),
    each load_audio_file call flips the widget back to its loading
    paint, and loads re-fire during the session - project open runs
    more than one, and tab switches can trigger another. Whether the
    waveform band was painted at grab time was therefore a race (the
    2026-07-21 hunt caught BOTH outcomes losing: peak-cache warmth
    decided the winner per machine and per run). Waiting once at
    fixture time was not enough - a tab switch inside the tests
    restarted the chain - so every grab waits. The stability window
    covers the idle gap between the decode and analyze stages.
    """
    from PyQt6.QtTest import QTest

    lane = window.structure_tab.audio_lane

    def quiescent():
        loader = lane.audio_loader_thread
        if lane._is_loading_audio or (loader is not None
                                      and loader.isRunning()):
            return False
        waveform = lane.timeline_widget.waveform_widget
        if waveform is None or not window.config.songs:
            return True         # no song, no audio to wait for
        generator = waveform.generator_thread
        return (not waveform.is_loading
                and waveform.waveform_data is not None
                and (generator is None or generator.isFinished()))

    stable = 0
    for _ in range(500):
        stable = stable + 1 if quiescent() else 0
        if stable >= 10:
            return
        QTest.qWait(20)
    raise AssertionError(
        "the demo audio chain did not settle before a 720p grab")


def _open_tab(window, index):
    from PyQt6.QtWidgets import QApplication
    window.tabWidget.setCurrentIndex(index)
    for _ in range(15):
        QApplication.processEvents()
    _wait_audio_quiescent(window)
    return window.tabWidget.widget(index)


@pytest.mark.parametrize("index, slug", _tab_params())
def test_tab_fits_720p(small_window, index, slug):
    """The tab's minimum layout size fits the viewport the shell
    leaves it at 1280x720 - the condition for the window being able to
    exist on a 720p screen with this tab usable."""
    tab = _open_tab(small_window, index)
    hint = tab.minimumSizeHint()
    assert hint.width() <= tab.width() and hint.height() <= tab.height(), (
        f"{slug}: minimumSizeHint {hint.width()}x{hint.height()} exceeds "
        f"the {tab.width()}x{tab.height()} viewport at {W}x{H} - this "
        f"tab pushes the window minimum beyond a 720p screen"
    )


@pytest.mark.parametrize(
    "index, slug",
    [pytest.param(i, s, id=s) for i, s, _ in TABS])
def test_tab_golden_720p(small_window, index, slug):
    """How the tab actually renders squeezed to 720p (including the
    currently-overflowing ones - pinned so they cannot silently get
    worse while they wait for their layout pass)."""
    _open_tab(small_window, index)
    compare_to_golden(small_window.grab().toImage(),
                      f"720p_{slug}_dark")


def test_live_pool_controls_keep_their_size(small_window):
    """The COLOUR and POSITION pools scroll at 720p instead of crushing
    what they hold: the orbit SIZE buttons were 14px high and blank, the
    swatches covered each other."""
    from tests.visual.harness import assert_text_not_clipped
    live = small_window.live_tab
    _open_tab(small_window, 6)
    assert [b.text() for b, _ in live._shape_size_buttons] == ["S", "M", "L"]
    for button, _meters in live._shape_size_buttons:
        assert button.height() >= button.sizeHint().height()
        assert_text_not_clipped(button)
    cells = [*live._movement_cells.values(), *live._position_cells.values(),
             *live._colour_swatches.values()]
    for cell in cells:
        assert cell.height() >= cell.minimumHeight(), cell
        assert not any(cell.geometry().intersects(other.geometry())
                       for other in cells if other is not cell
                       and other.parent() is cell.parent()), cell


def test_live_pools_do_not_cut_off_a_column(small_window):
    """Two columns of cells where they fit, one where they do not: at 720p
    the second column of INTENSITY FX, EFFECTS and SCENES was cut off."""
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QApplication
    live = small_window.live_tab
    pools = [(live._intensity_scroller, live._intensity_cells),
             (live._effects_scroller, live._effect_cells),
             (live._scenes_scroller, live._scene_cells)]
    try:
        for width, height, columns in ((W, H, 1), (1920, 1080, 2), (W, H, 1)):
            small_window.resize(width, height)
            _open_tab(small_window, 6)
            for scroller, cells in pools:
                viewport = scroller.viewport()
                left = [cell.mapTo(viewport, QPoint(0, 0)).x()
                        for cell in cells.values()]
                assert len(set(left)) == columns
                assert min(left) >= 0
                assert all(x + cell.width() <= viewport.width()
                           for x, cell in zip(left, cells.values()))
    finally:
        small_window.resize(W, H)
        QApplication.processEvents()


def test_a_note_beside_a_pool_title_is_whole_or_absent(small_window):
    """EFFECTS had "APPLIES T" beside it."""
    from PyQt6.QtWidgets import QApplication
    from gui.tabs.live_tab import _SideNote
    _open_tab(small_window, 6)

    def colours(note, width):
        note.resize(width, note.height())
        image = note.grab().toImage()
        return {image.pixel(x, y) for x in range(image.width())
                for y in range(image.height())}
    notes = small_window.live_tab.findChildren(_SideNote)
    assert len(notes) >= 6
    for note in notes:
        size, need = note.size(), note.sizeHint().width()
        assert len(colours(note, need)) > 1, note.text()
        assert len(colours(note, need - 1)) == 1, note.text()
        note.resize(size)
    QApplication.processEvents()


@pytest.mark.parametrize(
    "index, slug", [pytest.param(i, s, id=s) for i, s, _ in TABS])
def test_no_button_is_cut_off(small_window, index, slug):
    """Every visible text button of the window, not a hand-kept list."""
    from tests.visual.harness import CUT_OFF, cut_off_buttons
    _open_tab(small_window, index)
    assert cut_off_buttons(small_window) == [], CUT_OFF


def test_a_missing_note_takes_no_room_from_the_controls(small_window):
    """The device list was down to "Default in" beside an empty space."""
    combo = small_window.live_tab._sync_device_combo
    _open_tab(small_window, 6)
    names = [(combo.itemText(i), combo.itemData(i))
             for i in range(combo.count())]
    current = combo.currentIndex()
    combo.blockSignals(True)
    try:
        combo.clear()
        combo.addItem("Default input", "")
        _open_tab(small_window, 6)
        # The text, and the arrow with its padding. (The size hint still
        # knows the longest device of this machine.)
        assert combo.width() >= 28 + combo.fontMetrics().horizontalAdvance(
            "Default input")
    finally:
        combo.clear()
        for name in names:
            combo.addItem(*name)
        combo.setCurrentIndex(current)
        combo.blockSignals(False)


@pytest.mark.parametrize("index, name", [(5, "auto_tab"), (6, "live_tab")])
def test_tap_is_a_comfortable_target(small_window, index, name):
    """TAP is hit in time with the music: on Auto it had shrunk to a
    31 x 29 px chip, the size it had on Live."""
    from gui.ui_metrics import PERFORMANCE_BTN_MIN
    from tests.visual.harness import assert_text_not_clipped
    _open_tab(small_window, index)
    button = getattr(small_window, name)._tap_btn
    width, height = PERFORMANCE_BTN_MIN
    assert button.width() >= width >= 64
    assert button.height() >= height >= 36
    assert_text_not_clipped(button)


def test_flash_is_a_comfortable_target(small_window):
    """FLASH is hit in time with the music, like TAP."""
    from gui.ui_metrics import PERFORMANCE_BTN_MIN
    from tests.visual.harness import assert_text_not_clipped
    _open_tab(small_window, 6)
    buttons = small_window.live_tab._flash_buttons
    assert buttons
    for button in buttons.values():
        assert button.width() >= PERFORMANCE_BTN_MIN[0]
        assert button.height() >= PERFORMANCE_BTN_MIN[1]
        assert_text_not_clipped(button)


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="a pixel more or less per font engine")
def test_the_button_heights_of_the_guide(small_window):
    """The table had been measured without the fonts of the app: chips 29
    instead of 28, segments 23 instead of 22."""
    from PyQt6.QtWidgets import QPushButton
    from utils.paths import get_project_root
    with open(os.path.join(get_project_root(), "docs", "design", "GUIDE.md"),
              encoding="utf-8") as f:
        table = f.read().split("## Buttons")[1].split("| Rule |")[0]
    heights = {}
    for line in table.splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == 5 and re.search(r"\d", cells[3]):
            for role in re.findall(r"`([\w-]+)`", cells[0]):
                heights[role] = {int(n) for n in re.findall(r"\d+", cells[3])}
    assert len(heights) >= 10
    wrong, seen = set(), set()
    for index, _, _ in TABS:
        for button in _open_tab(small_window, index).findChildren(QPushButton):
            role = button.property("role")
            if (role in heights and button.isVisible()
                    and not button.property("density")):
                seen.add(role)
                if button.height() not in heights[role]:
                    wrong.add((role, button.text(), button.height()))
    assert not wrong
    # Dialogs only, and a chip with a density.
    assert set(heights) - seen <= {"primary", "lane-chip-accent"}


def test_filled_buttons_keep_their_meaning(small_window):
    """Accent is the one main action of a screen, green is PLAY, red is
    STOP; the accept colour belongs to dialogs. + LANE was green, the x of
    a lane filled red and the gain's AUTO a second accent button."""
    from PyQt6.QtWidgets import QPushButton
    window = small_window
    transport = {window.shows_tab.play_btn, window.shows_tab.stop_btn,
                 window.structure_tab.play_btn, window.structure_tab.stop_btn}
    assert window.shows_tab.lane_widgets
    for index, slug, _ in TABS:
        filled = {}
        for button in _open_tab(window, index).findChildren(QPushButton):
            if button.property("role") in ("cta-accent", "primary",
                                           "success", "destructive"):
                filled.setdefault(button.property("role"), []).append(button)
        assert len(filled.pop("cta-accent", [])) <= 1, slug
        rest = [b for buttons in filled.values() for b in buttons
                if b not in transport]
        assert [(b.text(), b.property("role")) for b in rest] == [], slug


#: Compact chips and coloured transport buttons speak the UI font by
#: design, also next to a display-caps button.
CHIP_ROLES = {"output-select", "segment", "lane-chip", "lane-chip-accent",
              "success", "destructive", "pane-icon"}


def _rows(root):
    """The buttons of every horizontal row below ``root``."""
    from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget

    def layouts(layout):
        yield layout
        for i in range(layout.count()):
            child = layout.itemAt(i).layout()
            if child is not None:
                yield from layouts(child)
    for widget in [root, *root.findChildren(QWidget)]:
        for layout in layouts(widget.layout()) if widget.layout() else ():
            if isinstance(layout, QHBoxLayout):
                items = [layout.itemAt(i).widget()
                         for i in range(layout.count())]
                yield [w for w in items if isinstance(w, QPushButton)]


@pytest.mark.parametrize(
    "index, slug", [pytest.param(i, s, id=s) for i, s, _ in TABS])
def test_caps_buttons_in_a_row_share_one_typeface(small_window, index, slug):
    """PLACE MARK was condensed beside MORPH... and EXPORT RIDER PDF in
    the text font; the same on the Structure and Auto tabs."""
    from PyQt6.QtGui import QFontInfo
    from gui.typography import FONT_DISPLAY
    tab = _open_tab(small_window, index)
    for row in _rows(tab):
        if not any((b.property("role") or "").startswith("cta-")
                   for b in row):
            continue
        for button in row:
            text = button.text()
            if (button.property("role") in CHIP_ROLES
                    or text != text.upper() or not text.strip("+×✕▶■ ")):
                continue
            button.ensurePolished()
            assert QFontInfo(button.font()).family() == FONT_DISPLAY, (
                f"{slug}: {text!r} (role {button.property('role')!r})")


def test_local_sheets_name_the_role_of_their_widget(small_window):
    """A local stylesheet for role "primary" on a cta-accent button never
    matches: FILL NOW lost its padding that way."""
    from PyQt6.QtWidgets import QWidget
    for widget in small_window.findChildren(QWidget):
        for role in re.findall(r'\[role="([\w-]+)"\]', widget.styleSheet()):
            assert role == widget.property("role") or any(
                child.property("role") == role
                for child in widget.findChildren(QWidget)), (
                'docs/design/GUIDE.md, "Buttons": the local style rule is '
                f"for a role that {widget!r} does not have: "
                f"{widget.styleSheet()}")


def assert_song_header_is_whole(window):
    from PyQt6.QtWidgets import QApplication
    _open_tab(window, 3)
    tab = window.structure_tab
    parts = tab.current_show.parts
    bars = [part.num_bars for part in parts]
    try:
        # A normal song: a bar count with three digits.
        parts[0].num_bars = 148
        tab._update_title_row()
        QApplication.processEvents()
        assert "148" not in tab.song_meta.text()  # the sum of the parts
        assert tab.song_meta.width() >= tab.song_meta.sizeHint().width(), \
            tab.song_meta.text()
        load = tab.load_audio_btn
        assert load.visibleRegion().boundingRect() == load.rect(), \
            "the LOAD button of the audio row is cut off"
    finally:
        for part, count in zip(parts, bars):
            part.num_bars = count
        tab._update_title_row()


def test_the_song_info_is_whole(small_window):
    """"192.0 BPM · 4/4 · 19 BARS ·": the duration was cut off."""
    assert_song_header_is_whole(small_window)


def test_the_song_buttons_have_room_for_their_text(small_window):
    _open_tab(small_window, 3)
    tab = small_window.structure_tab
    for button in (tab.lock_song_btn, tab.rename_show_btn,
                   tab.delete_show_btn):
        assert button.width() >= button.sizeHint().width(), button.text()


def assert_a_busy_live_tab_is_whole(window):
    """Everything touched that starts a playback, and four in the queue."""
    from PyQt6.QtCore import QEvent, QPoint
    from PyQt6.QtWidgets import QApplication
    from tests.visual.harness import CUT_OFF, cut_off_buttons
    _open_tab(window, 6)
    live = window.live_tab
    first = {}
    for name in ("_queue_latch_btn", "_strobe_btn", "_release_all_btn"):
        first[name] = getattr(live, name).height()

    def pump():
        # The replaced rows are gone only after this (qt-gotchas.md #9).
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        for _ in range(5):
            QApplication.processEvents()
    try:
        for name in list(live.config.groups)[:2]:
            live.state.toggle_group(name)
        for cells in (live._effect_cells, live._scene_cells):
            next(iter(cells.values())).clicked.emit(next(iter(cells)))
        live._queue_latch_btn.click()
        for key in list(live._effect_cells)[:4]:
            live._effect_cells[key].clicked.emit(key)
        pump()
        assert len(live._kill_buttons) >= 3
        assert len(live._queue_remove_buttons) == 4
        assert cut_off_buttons(window) == [], CUT_OFF
        for name, height in first.items():
            assert getattr(live, name).height() == height, name
        hint = live.minimumSizeHint()
        assert hint.width() <= live.width() and hint.height() <= live.height()
        for rows, buttons in ((live._playbacks_list, live._kill_buttons),
                              (live._next_up_list,
                               live._queue_remove_buttons)):
            # At least one row is in view, the others can be scrolled to.
            shown = [b for b in buttons if rows.viewport().rect().contains(
                b.geometry().translated(
                    b.parentWidget().mapTo(rows.viewport(), QPoint(0, 0))))]
            assert shown
            hidden = rows.widget().height() - rows.viewport().height()
            assert rows.verticalScrollBar().maximum() == max(0, hidden)
    finally:
        if live._queue_latch_btn.isChecked():
            live._queue_latch_btn.click()
        while live.state.next_up:
            live.state.remove_queued(0)
        live.state.release_all()
        live.state.clear_selection()
        pump()


def test_a_busy_live_tab_is_whole(small_window):
    """Three playbacks covered each other and pressed QUEUE and STROBE to
    a line."""
    assert_a_busy_live_tab_is_whole(small_window)


def assert_many_layers_need_no_width(window):
    from PyQt6.QtWidgets import QApplication
    from config.models import StageLayer
    from gui.tabs.fixtures_tab import COL_LAYER
    from tests.visual.harness import CUT_OFF, cut_off_buttons
    config, tab = window.config, window.stage_tab
    before = list(config.stage_layers), [f.layer for f in config.fixtures]
    assert config.fixtures

    def show(layers, active):
        config.stage_layers[:] = layers
        for n, fixture in enumerate(config.fixtures):
            fixture.layer = layers[n % len(layers)].name if layers else ""
        tab.update_from_config()
        window.fixtures_tab.update_from_config()
        for section in tab.sections.values():
            section.set_expanded(True)
        tab._set_active_layer(active)
        widths = {}
        for index, slug, _ in TABS:
            widths[slug] = _open_tab(window, index).minimumSizeHint().width()
            if slug == "fixtures":
                table = window.fixtures_tab.table
                assert table.horizontalScrollBar().maximum() == 0
                assert table.item(0, COL_LAYER).text() == (
                    layers[0].name if layers else "")
                assert min(map(table.columnWidth, range(8))) >= 40
            if slug == "stage":
                assert cut_off_buttons(window) == [], CUT_OFF
                area = tab.layer_picker.rect().translated(
                    tab.layer_picker.mapTo(window, tab.rect().topLeft()))
                assert window.rect().contains(area)
                library = tab.control_panel.layout().itemAt(0).widget()
                assert library.widget().minimumSizeHint().width() \
                    <= library.viewport().width()
        QApplication.processEvents()
        return widths, window.minimumSizeHint().width()

    expanded = {key: section.toggle.isChecked()
                for key, section in tab.sections.items()}
    many = [StageLayer(f"Front of house delay tower, audience left, "
                       f"upper deck {n}", 12.25 - n, visible=n % 3 > 0)
            for n in range(12)]
    try:
        none = show([], None)
        assert none[1] <= W
        assert show(many, None) == none
        # The hint "Others: 18%" comes with every active layer.
        assert show(many, many[1].name) == show(
            [StageLayer("A", 0.0)], "A")
        assert window.minimumSizeHint().width() <= W
    finally:
        show([], None)
        config.stage_layers[:] = before[0]
        for fixture, layer in zip(config.fixtures, before[1]):
            fixture.layer = layer
        for key, was in expanded.items():
            tab.sections[key].set_expanded(was)
        tab.update_from_config()
        window.fixtures_tab.update_from_config()
        QApplication.processEvents()


def test_many_layers_need_no_width(small_window):
    """With twelve of them the row of buttons made the window 2055 px wide,
    on every tab."""
    assert_many_layers_need_no_width(small_window)


def test_window_minimum_fits_a_720p_screen(small_window):
    """The WM-enforced window minimum (minimumSizeHint with no
    explicit override) fits a 1280x720 display - THE small-screen
    guarantee; every tab minimum feeds it through the tab stack."""
    natural = small_window._natural_min
    assert natural.width() <= W and natural.height() <= H, (
        f"window effective minimum {natural.width()}x{natural.height()} "
        f"exceeds {W}x{H}"
    )


def assert_the_page_of_an_element_fits(window):
    from PyQt6.QtWidgets import QApplication
    from tests.visual.harness import CUT_OFF, cut_off_buttons
    from utils.stage_element_catalog import CATALOG
    config, tab = window.config, window.stage_tab
    before = list(config.stage_elements), list(config.stage_layers)
    _open_tab(window, 2)
    width = window.minimumSizeHint().width()
    page = tab.element_panel
    try:
        for kind in CATALOG:
            element = tab.stage_view.add_stage_element_at(kind, -10.25, -8.5)
            if kind in ("truss-circle", "truss-tower"):
                element.depth += 0.25       # with the line about it
                tab.stage_view.update_from_config()
            tab.stage_view.select_models([element])
            for _ in range(1000):       # the scrolled page is laid out later
                QApplication.processEvents()
                if page.height() >= page.minimumSizeHint().height():
                    break
            assert page.isVisible() and tab.isVisible(), kind
            assert page.minimumSizeHint().width() <= page.width(), kind
            area = page.parentWidget()
            while not hasattr(area, "viewport"):
                area = area.parentWidget()
            assert area.widget().width() <= area.viewport().width(), kind
            assert page.layers.height() >= page.layers.sizeHint().height()
            for field in page.fields:
                if field.isVisible():
                    line = field.lineEdit()
                    assert line.fontMetrics().horizontalAdvance(
                        line.text()) < line.width(), (kind, line.text())
            assert cut_off_buttons(window) == [], CUT_OFF
        assert window.minimumSizeHint().width() == width <= W
    finally:
        config.stage_elements[:], config.stage_layers[:] = before
        tab.update_from_config()
        window.rig_undo.stack.clear()
        QApplication.processEvents()


def test_the_page_of_an_element_fits(small_window):
    assert_the_page_of_an_element_fits(small_window)
