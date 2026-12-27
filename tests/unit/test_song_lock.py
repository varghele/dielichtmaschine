# tests/unit/test_song_lock.py
"""The per-song lock (v1.5, 2026-07-22): Song.locked is an EDITOR
fence. When set, timeline and structure edits refuse everywhere
(handler guards + disabled chrome), while playback, export, morphing,
the setlist and the lane mute/solo toggles stay untouched, and every
read-only path (selection, copy) keeps working.

Serialization coverage lives in test_compact_serializer.TestSongLock;
this file covers the behavioral fence: the ShowsTab chip + guards, the
lane/block widget guards, the StructureTab chip + disabled inspector,
the movement-migration skip and the morph-output-unlocked invariant.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.unit.test_shows_tab_chrome import _add_show, _stub_heavy_widgets


@pytest.fixture
def shows_tab(qapp, monkeypatch, sample_configuration):
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QApplication
    from gui.theme_manager import ThemeManager

    _stub_heavy_widgets(monkeypatch)
    ThemeManager().apply(qapp, "dark")
    _add_show(sample_configuration)

    from gui.tabs.shows_tab import ShowsTab
    tab = ShowsTab(sample_configuration, parent=None)
    tab.artnet_enabled = False
    tab.tcp_enabled = False
    tab._load_show("Demo Show")
    try:
        yield tab
    finally:
        tab.cleanup()
        tab.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        QApplication.processEvents()


def _lock_current(tab, locked=True):
    tab.config.songs[tab.current_song_name].locked = locked
    tab._refresh_lock_ui()


class TestShowsTabLock:

    def test_lock_chip_writes_and_reflects_the_model(self, shows_tab):
        """The chip sits in the removed SAVE button's slot; toggling
        writes Song.locked and re-derives the chrome."""
        song = shows_tab.config.songs["Demo Show"]
        assert shows_tab.lock_chip.isCheckable()
        assert not shows_tab.lock_chip.isChecked()

        shows_tab.lock_chip.setChecked(True)
        shows_tab._on_lock_chip_clicked(True)
        assert song.locked is True
        assert not shows_tab.add_lane_btn.isEnabled()

        shows_tab._on_lock_chip_clicked(False)
        assert song.locked is False
        assert shows_tab.add_lane_btn.isEnabled()

    def test_lock_chip_follows_external_toggles(self, shows_tab):
        """Locking from the Structure tab (or a loaded file) must show
        on the chip via _refresh_lock_ui."""
        _lock_current(shows_tab)
        assert shows_tab.lock_chip.isChecked()
        _lock_current(shows_tab, False)
        assert not shows_tab.lock_chip.isChecked()

    def test_locked_disables_edit_chrome_and_tags_the_footer(self,
                                                            shows_tab):
        _lock_current(shows_tab)
        assert not shows_tab.add_lane_btn.isEnabled()
        assert not shows_tab.autogen_btn.isEnabled()
        assert "LOCKED" in shows_tab.status_line.text()
        _lock_current(shows_tab, False)
        assert shows_tab.add_lane_btn.isEnabled()
        assert shows_tab.autogen_btn.isEnabled()
        assert "LOCKED" not in shows_tab.status_line.text()

    def test_add_lane_refuses(self, shows_tab):
        _lock_current(shows_tab)
        before = len(shows_tab.lane_widgets)
        shows_tab._add_new_lane()
        assert len(shows_tab.lane_widgets) == before

    def test_lane_remove_refuses(self, shows_tab):
        shows_tab._add_new_lane()
        _lock_current(shows_tab)
        before = len(shows_tab.lane_widgets)
        shows_tab._on_lane_remove_requested(shows_tab.lane_widgets[0])
        assert len(shows_tab.lane_widgets) == before

    def test_lane_widgets_grey_out(self, shows_tab):
        shows_tab._add_new_lane()
        lane_widget = shows_tab.lane_widgets[0]
        _lock_current(shows_tab)
        assert lane_widget.name_edit.isReadOnly()
        assert not lane_widget.targets_chip.isEnabled()
        assert not lane_widget.add_block_button.isEnabled()
        _lock_current(shows_tab, False)
        assert not lane_widget.name_edit.isReadOnly()
        assert lane_widget.targets_chip.isEnabled()

    def test_lane_level_guards_refuse(self, shows_tab):
        shows_tab._add_new_lane()
        lane_widget = shows_tab.lane_widgets[0]
        _lock_current(shows_tab)
        lane_widget.add_light_block()
        assert lane_widget.lane.light_blocks == []
        lane_widget.on_name_changed("New Name")
        assert lane_widget.lane.name != "New Name"
        lane_widget.on_riff_dropped("loops/whatever", 0.0)
        assert lane_widget.lane.light_blocks == []

    def test_mute_solo_stay_live(self, shows_tab):
        """The lock fences CONTENT, not output controls."""
        shows_tab._add_new_lane()
        lane_widget = shows_tab.lane_widgets[0]
        _lock_current(shows_tab)
        lane_widget.on_mute_toggled(True)
        assert lane_widget.lane.muted is True
        lane_widget.on_solo_toggled(True)
        assert lane_widget.lane.solo is True

    def test_unlocked_paths_still_work(self, shows_tab):
        """Regression half: the guards must not fire when unlocked."""
        shows_tab._add_new_lane()
        assert len(shows_tab.lane_widgets) == 1
        lane_widget = shows_tab.lane_widgets[0]
        lane_widget.add_light_block()
        assert len(lane_widget.lane.light_blocks) == 1


class TestBlockWidgetLock:

    @pytest.fixture
    def locked_block_widget(self, shows_tab):
        """A block on a lane whose song is locked, resolved data-driven
        (the block object is shared with the model, so _find_owning_song
        sees the lock without any tab plumbing)."""
        shows_tab._add_new_lane()
        lane_widget = shows_tab.lane_widgets[0]
        lane_widget.add_light_block()
        shows_tab.save_to_config()
        song = shows_tab.config.songs["Demo Show"]
        song.locked = True
        widget = lane_widget.light_block_widgets[0]
        assert widget._locked() is True     # the data-driven resolution
        return widget

    def test_press_selects_but_never_picks_up_a_drag(self,
                                                     locked_block_widget):
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        widget = locked_block_widget
        event = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress, QPointF(5.0, 5.0),
            QPointF(5.0, 5.0), Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        widget.mousePressEvent(event)
        assert not widget.dragging
        assert not widget.resizing_left and not widget.resizing_right
        assert widget.creating_sublane is None
        assert widget.dragging_sublane is None
        assert widget.resizing_sublane is None
        assert widget.dragging_intensity_handle is None

    def test_mutating_sinks_refuse(self, locked_block_widget):
        widget = locked_block_widget
        block = widget.block
        dimmer_count = len(block.dimmer_blocks)
        widget._create_sublane_block("dimmer", 0.0, 1.0)
        assert len(block.dimmer_blocks) == dimmer_count
        if block.dimmer_blocks:
            widget._delete_sublane_block("dimmer", block.dimmer_blocks[0])
            assert len(block.dimmer_blocks) == dimmer_count
        widget.set_block_name()          # would open a dialog if unfenced
        widget.open_sublane_dialog("dimmer", None)  # ditto

    def test_delete_key_refuses(self, locked_block_widget):
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QKeyEvent
        widget = locked_block_widget
        fired = []
        widget.remove_requested.connect(lambda w: fired.append(w))
        event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Delete,
                          Qt.KeyboardModifier.NoModifier)
        widget.keyPressEvent(event)
        assert fired == []

    def test_copy_still_works(self, locked_block_widget):
        from timeline_ui.effect_clipboard import has_clipboard_data
        locked_block_widget.copy_effect()
        assert has_clipboard_data()


class TestStructureTabLock:

    @pytest.fixture
    def tab(self, qapp):
        from tests.unit.test_structure_tab import make_config
        from gui.tabs.structure_tab import StructureTab
        with patch("utils.midi_utils.discover_midi_profiles",
                   return_value=[]):
            tab = StructureTab(make_config(), parent=None)
        tab.update_from_config()
        yield tab
        tab.cleanup()
        tab.deleteLater()

    def _lock(self, tab, locked=True):
        tab.current_show.locked = locked
        tab.refresh_lock_ui()

    def test_chip_state_and_toggle(self, tab):
        assert tab.lock_song_btn.isCheckable()
        assert not tab.lock_song_btn.isChecked()
        tab.lock_song_btn.setChecked(True)   # toggled -> _on_lock_toggled
        assert tab.current_show.locked is True
        tab.lock_song_btn.setChecked(False)
        assert tab.current_show.locked is False

    def test_locked_disables_the_chrome(self, tab):
        self._lock(tab)
        assert not tab.rename_show_btn.isEnabled()
        assert not tab.delete_show_btn.isEnabled()
        assert not tab.add_part_tile.isEnabled()
        assert not tab.autogen_btn.isEnabled()
        assert not tab.load_audio_btn.isEnabled()
        tab._select_part(0) if hasattr(tab, "_select_part") else None
        assert not tab.bpm_spin.isEnabled()
        assert not tab.delete_part_btn.isEnabled()
        self._lock(tab, False)
        assert tab.rename_show_btn.isEnabled()
        assert tab.add_part_tile.isEnabled()

    def test_part_mutations_refuse(self, tab):
        self._lock(tab)
        parts_before = list(tab.current_show.parts)
        tab._add_new_part()
        tab._delete_part()
        tab._move_part(1)
        tab._reorder_part(0, 1)
        tab._on_bpm_changed(199.0)
        tab._set_transition_out(0, "gradual")
        assert tab.current_show.parts == parts_before
        assert tab.current_show.parts[0].bpm == 120.0
        assert tab.current_show.parts[0].transition == "instant"

    def test_unlocked_part_edit_still_works(self, tab):
        tab._selected_index = 0
        tab._on_bpm_changed(150.0)
        assert tab.current_show.parts[0].bpm == 150.0

    def test_cross_tab_push(self, tab):
        calls = []

        class FakeShowsTab:
            def mark_config_dirty(self):
                calls.append("dirty")

            def _refresh_lock_ui(self):
                calls.append("refresh")

            def _on_autogenerate(self):
                pass

        with patch.object(type(tab), "_shows_tab_delegate",
                          lambda self: FakeShowsTab()):
            tab.lock_song_btn.setChecked(True)
        assert "dirty" in calls and "refresh" in calls


def _press(widget):
    """A click as Qt sends it to a widget that may be disabled."""
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication
    at = QPointF(4.0, 4.0)
    QApplication.sendEvent(widget, QMouseEvent(
        QEvent.Type.MouseButtonPress, at, QPointF(widget.mapToGlobal(at)),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier))


def _answered(page):
    """Is the note up? Then take it down for the next try."""
    note = getattr(page, "_locked_note", None)
    if note is None or note.isHidden():
        return False
    assert "locked" in note.text() and "LOCK" in note.text()
    assert page.song_lock_button.property("refused") is True
    note.done()
    assert not page.song_lock_button.property("refused")
    return True


class TestTheLockAnswers:
    """Every try to edit a locked song is answered where the user looks,
    without a message box (one would freeze this test)."""

    locked_block_widget = TestBlockWidgetLock.locked_block_widget
    tab = TestStructureTabLock.tab

    TIMELINE = {
        "add lane": lambda t, w: t._add_new_lane(),
        "autogen": lambda t, w: t._on_autogenerate(),
        "delete lane": lambda t, w: t._on_lane_remove_requested(
            w.lane_widget),
        "delete selection": lambda t, w: t._delete_selected_blocks(),
        "paste": lambda t, w: t._paste_at_playhead(),
        "drag a block": lambda t, w: _drag(w),
        "double click": lambda t, w: _double_click(w),
        "draw": lambda t, w: w._create_sublane_block("dimmer", 0.0, 1.0),
        "delete a sub-block": lambda t, w: w._delete_sublane_block(
            "dimmer", None),
        "edit a sub-block": lambda t, w: w.open_sublane_dialog(
            "dimmer", None),
        "crossfade": lambda t, w: w.set_crossfade([], True),
        "name": lambda t, w: w.set_block_name(),
        "add block": lambda t, w: w.lane_widget.add_light_block(),
        "targets": lambda t, w: w.lane_widget.open_target_selection(),
        "riff": lambda t, w: w.lane_widget.on_riff_dropped("x/y", 0.0),
        "paste on a lane": lambda t, w: w.lane_widget.paste_effect_at_time(
            0.0),
        "click + LANE": lambda t, w: _press(t.add_lane_btn),
        "click AUTOGEN": lambda t, w: _press(t.autogen_btn),
        "click + BLOCK": lambda t, w: _press(w.lane_widget.add_block_button),
        "click TARGETS": lambda t, w: _press(w.lane_widget.targets_chip),
        "click the lane name": lambda t, w: _press(w.lane_widget.name_edit),
        "click LOAD": lambda t, w: _press(t.audio_lane.load_button),
        "load audio": lambda t, w: t.audio_lane._on_load_clicked(),
    }

    @pytest.mark.parametrize("how", TIMELINE)
    def test_on_the_timeline(self, shows_tab, locked_block_widget, how):
        shows_tab._refresh_lock_ui()
        self.TIMELINE[how](shows_tab, locked_block_widget)
        assert _answered(shows_tab)

    @pytest.mark.parametrize("modifier", ["NoModifier", "ControlModifier"])
    def test_a_click_that_selects_is_no_try(
            self, shows_tab, locked_block_widget, modifier):
        """The note would cover the block beside it."""
        from PyQt6.QtCore import QPoint, Qt
        from PyQt6.QtTest import QTest
        shows_tab._refresh_lock_ui()
        QTest.mousePress(
            locked_block_widget, Qt.MouseButton.LeftButton,
            getattr(Qt.KeyboardModifier, modifier), QPoint(5, 5))
        _move(locked_block_widget, 6.0)
        QTest.mouseRelease(
            locked_block_widget, Qt.MouseButton.LeftButton,
            getattr(Qt.KeyboardModifier, modifier), QPoint(6, 5))
        assert not _answered(shows_tab)
        _move(locked_block_widget, 60, held=False)
        assert not _answered(shows_tab)

    def test_load_keeps_the_file_of_a_locked_song(
            self, shows_tab, monkeypatch):
        from timeline_ui.audio_lane_widget import QFileDialog
        asked = []
        monkeypatch.setattr(QFileDialog, "getOpenFileName",
                            lambda *a: asked.append(1) or ("", ""))
        lane = shows_tab.audio_lane
        _lock_current(shows_tab)
        assert not lane.load_button.isEnabled()
        assert lane.mute_button.isEnabled() and lane.volume_slider.isEnabled()
        lane._on_load_clicked()
        assert asked == []
        _lock_current(shows_tab, False)
        lane.load_button.click()
        assert asked == [1]

    @pytest.mark.parametrize("open_song", ["the locked one", "another"])
    @pytest.mark.parametrize("which", ["timeline", "structure"])
    def test_autogen_ends_for_a_locked_song(
            self, request, monkeypatch, which, open_song):
        from types import SimpleNamespace
        from config.models import Song
        page = request.getfixturevalue(
            "shows_tab" if which == "timeline" else "tab")
        said = []
        monkeypatch.setattr(page, "statusbar", SimpleNamespace(
            showMessage=lambda text, ms: said.append(text)), raising=False)
        name = page.current_song_name
        song = page.config.songs[name]
        if open_song == "another":
            name, song = "Other", Song(name="Other")
            page.config.songs[name] = song
        song.locked = True
        lanes = song.timeline_data
        page._autogen_job = SimpleNamespace(
            song=song, song_name=lambda config: name)
        page._on_autogen_finished([object()])
        assert song.timeline_data is lanes
        assert _answered(page) == (open_song == "the locked one")
        assert len(said) == 1
        assert ("Other" in said[0] and "discarded" in said[0]) \
            == (open_song == "another")

    @pytest.mark.parametrize("name", [
        "rename_show_btn", "delete_show_btn", "add_part_tile", "autogen_btn",
        "load_audio_btn", "part_name_edit", "bpm_spin", "signature_widget",
        "bars_spin", "transition_combo", "part_color_btn", "move_left_btn",
        "move_right_btn", "delete_part_btn"])
    def test_a_control_that_is_off_on_the_structure_tab(self, tab, name):
        tab._select_part(0)
        widget = getattr(tab, name)
        _press(tab.part_name_edit)
        assert not _answered(tab)           # free: nothing to say
        tab.current_show.locked = True
        tab.refresh_lock_ui()
        assert not widget.isEnabled()
        _press(widget)
        assert _answered(tab)

    def test_typing_into_a_lane_name(self, shows_tab, locked_block_widget):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        shows_tab._refresh_lock_ui()
        edit = locked_block_widget.lane_widget.name_edit
        before = edit.text()
        QTest.keyClick(edit, Qt.Key.Key_Left)
        assert not _answered(shows_tab)
        QTest.keyClick(edit, Qt.Key.Key_X)
        assert _answered(shows_tab) and edit.text() == before

    def test_many_tries_are_one_note_and_the_unlock_ends_it(
            self, shows_tab, locked_block_widget):
        from PyQt6.QtCore import Qt
        from timeline_ui.locking import LockedNote
        shows_tab._refresh_lock_ui()
        for _ in range(5):
            shows_tab._delete_selected_blocks()
        note, = shows_tab.findChildren(LockedNote)
        assert not note.isHidden() and note._timer.isActive()
        assert note.testAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        shows_tab.lock_chip.click()
        assert note.isHidden() and not note._timer.isActive()
        assert not shows_tab.lock_chip.property("refused")

    @pytest.mark.parametrize("mouse", [
        (300, 200), (1279, 719), (0, 0), (-50, -50), "button"])
    def test_the_note_is_inside_and_leaves_the_button_free(
            self, shows_tab, locked_block_widget, monkeypatch, mouse):
        from PyQt6.QtCore import QPoint
        from timeline_ui import locking
        shows_tab.resize(1280, 720)
        shows_tab.show()
        chip = shows_tab.lock_chip
        at = (chip.mapTo(shows_tab, QPoint(2, 2)) if mouse == "button"
              else QPoint(*mouse))
        monkeypatch.setattr(locking.QCursor, "pos",
                            lambda: shows_tab.mapToGlobal(at))
        locking.flash_locked(shows_tab)
        note = shows_tab._locked_note
        assert shows_tab.rect().contains(note.geometry())
        assert not note.geometry().intersects(chip.rect().translated(
            chip.mapTo(shows_tab, QPoint(0, 0))))

    def test_the_menu_of_a_block_says_why_its_entries_are_off(
            self, locked_block_widget, monkeypatch):
        from PyQt6.QtCore import QPoint
        from PyQt6.QtGui import QContextMenuEvent
        shown = _shown_menus(monkeypatch)

        def first():
            locked_block_widget.contextMenuEvent(QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, QPoint(5, 5),
                locked_block_widget.mapToGlobal(QPoint(5, 5))))
            return shown[-1][0]
        text, enabled = first()
        assert "LOCK" in text and not enabled
        locked_block_widget._find_owning_song().locked = False
        assert "LOCK" not in first()[0]

    @pytest.mark.parametrize("which", ["place in a lane", "marquee"])
    def test_the_other_menus_of_the_timeline(
            self, shows_tab, locked_block_widget, monkeypatch, which):
        from PyQt6.QtCore import QPoint
        from PyQt6.QtGui import QContextMenuEvent
        shown = _shown_menus(monkeypatch)
        locked_block_widget.copy_effect()
        shows_tab.selection_manager.select(locked_block_widget)
        lane = locked_block_widget.lane_widget.timeline_widget

        def open_menu():
            if which == "marquee":
                shows_tab._show_marquee_context_menu(QPoint(5, 5))
            else:
                lane.contextMenuEvent(QContextMenuEvent(
                    QContextMenuEvent.Reason.Mouse, QPoint(300, 5),
                    lane.mapToGlobal(QPoint(300, 5))))
            return [entry for entry in shown[-1] if entry[0]]
        entry = "Paste Effect" if which != "marquee" else "Delete Effect"
        menu = open_menu()
        assert "LOCK" in menu[0][0] and menu[1] == (entry, False)
        locked_block_widget._find_owning_song().locked = False
        assert open_menu()[0] == (entry, True)

    @pytest.mark.parametrize("which", ["part", "transition"])
    def test_the_menus_of_the_structure_tab(self, tab, monkeypatch, which):
        from PyQt6.QtCore import QPoint
        shown = _shown_menus(monkeypatch)
        tab._select_part(0)

        def open_menu():
            if which == "part":
                tab._show_context_menu(QPoint(5, 5))
            else:
                tab._build_transition_menu(0).exec()
            return [entry for entry in shown[-1] if entry[0]]
        free = open_menu()
        assert len(free) == 2 and all(on for _text, on in free)
        tab.current_show.locked = True
        line, *entries = open_menu()
        assert "LOCK" in line[0]
        assert entries == [(text, False) for text, _on in free]

    @pytest.mark.parametrize("theme", ["dark", "light"])
    def test_the_line_in_the_menu_can_be_read(self, qapp, theme):
        """It was as pale as the entries that are off."""
        from PyQt6.QtGui import QPalette
        from PyQt6.QtWidgets import QLabel, QMenu
        from gui.theme_manager import ThemeManager
        from gui.theme_style import token_color
        from timeline_ui.locking import say_locked_in_menu
        ThemeManager().apply(qapp, theme)
        menu = QMenu()
        try:
            say_locked_in_menu(menu)
            menu.ensurePolished()
            label, = menu.findChildren(QLabel)
            label.ensurePolished()
            assert not menu.actions()[0].isEnabled()
            assert label.palette().color(
                QPalette.ColorGroup.Disabled,
                QPalette.ColorRole.WindowText).name() \
                == token_color("text").name()
        finally:
            menu.deleteLater()
            ThemeManager().apply(qapp, "dark")


def _shown_menus(monkeypatch):
    """The entries of every menu that ``exec`` would have shown."""
    from PyQt6.QtWidgets import QMenu
    shown = []
    monkeypatch.setattr(QMenu, "exec", lambda menu, *a: shown.append(
        [(a.text(), a.isEnabled()) for a in menu.actions()]))
    return shown


def _move(widget, x, held=True):
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication
    at = QPointF(x, 4.0)
    QApplication.sendEvent(widget, QMouseEvent(
        QEvent.Type.MouseMove, at, QPointF(widget.mapToGlobal(at)),
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton if held
        else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def _drag(widget):
    _press(widget)
    _move(widget, 5.0)
    assert not _answered(widget.lane_widget._get_shows_tab())
    _move(widget, 60.0)


def _double_click(widget):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    QTest.mouseDClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))


class TestMigrationSkipsLocked:

    def test_locked_songs_report_skipped(self):
        from tests.unit.test_structure_tab import make_config
        from config.models import LightBlock, LightLane, MovementBlock, \
            TimelineData
        from utils.movement_migration import apply_migration, plan_migration

        config = make_config()
        block = LightBlock(start_time=0.0, end_time=4.0,
                           effect_name="bars.static")
        block.movement_blocks.append(MovementBlock(
            start_time=0.0, end_time=4.0, pan=127.5, tilt=127.5))
        lane = LightLane(name="Movers", fixture_targets=["Movers"],
                         light_blocks=[block])
        config.songs["Demo"].timeline_data = TimelineData(lanes=[lane])
        config.songs["Demo"].locked = True

        entries = plan_migration(config)
        assert entries, "the movement block must appear in the report"
        assert all(e.status == "skipped" and e.reason == "song is locked"
                   for e in entries)
        applied = apply_migration(config, entries)
        assert applied == 0
        assert block.movement_blocks[0].target_point is None


class TestMorphOutputUnlocked:

    def test_song_constructor_allow_list_stays_lock_free(self):
        """Morph output is fresh work: the compile's explicit Song
        constructor must not carry the source lock. Source-level pin -
        cheaper than a full compile and fails on exactly the mistake."""
        import inspect
        from utils.morph import compile as morph_compile
        source = inspect.getsource(morph_compile)
        assert "locked=" not in source
