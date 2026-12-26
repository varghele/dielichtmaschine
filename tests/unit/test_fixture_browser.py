"""Fixture browser dialog (gui/dialogs/fixture_browser_dialog.py) and the
multi-add flow in FixturesTab.

Contract:
- parse_qxf_summary extracts manufacturer/model/type/modes from a .qxf.
- The dialog finds word by word in the real names, says when there is no hit, shows a lazy details pane for the
  selected entry (modes + channel counts), tags bundled definitions,
  disables OK until something is selected, and returns (path, quantity).
- FixturesTab._add_fixtures_from_qxf adds N copies with unique names at
  consecutive free addresses — verified conflict-free with the DMX lint.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PAR_QXF = os.path.join(PROJECT_ROOT, "custom_fixtures",
                       "Stairville-Retro-Flat-Par-18x12W-RGBW-.qxf")
SPOT_QXF = os.path.join(PROJECT_ROOT, "custom_fixtures",
                        "Varytec-Hero-Spot-60.qxf")


def entries():
    return [
        {"manufacturer": "Stairville", "model": "Retro Flat Par",
         "path": PAR_QXF, "source": "bundled"},
        {"manufacturer": "Varytec", "model": "Hero Spot 60",
         "path": SPOT_QXF, "source": "library"},
    ]


def shown(dialog):
    items = [dialog.list_widget.item(n)
             for n in range(dialog.list_widget.count())]
    return [item.text() for item in items if not item.isHidden()]


def wait_for_the_names(dialog):
    from PyQt6.QtTest import QTest
    while dialog.reading_names():       # the test has a time limit
        QTest.qWait(10)


class TestParseSummary:

    def test_reads_real_qxf(self):
        from gui.dialogs.fixture_browser_dialog import parse_qxf_summary
        summary = parse_qxf_summary(PAR_QXF)
        assert summary["manufacturer"] == "Stairville"
        assert summary["model"] == "Retro Flat Par 18x12W RGBW "
        assert ("8 Channel", 8) in summary["modes"]
        assert summary["type"]  # classified to something non-empty

    def test_invalid_file_raises(self, tmp_path):
        from gui.dialogs.fixture_browser_dialog import parse_qxf_summary
        bad = tmp_path / "broken.qxf"
        bad.write_text("this is not xml <")
        with pytest.raises(Exception):
            parse_qxf_summary(str(bad))


class TestBrowserDialog:

    @pytest.fixture
    def dialog(self, qapp):
        from gui.dialogs.fixture_browser_dialog import FixtureBrowserDialog
        dialog = FixtureBrowserDialog(entries(), parent=None)
        yield dialog
        dialog.deleteLater()

    def test_lists_sorted_with_bundled_tag(self, dialog):
        texts = [dialog.list_widget.item(i).text()
                 for i in range(dialog.list_widget.count())]
        assert len(texts) == 2
        assert texts[0].startswith("Stairville")
        assert "[bundled]" in texts[0]
        assert "[bundled]" not in texts[1]

    def test_search_filters(self, dialog):
        dialog.search_box.setText("hero")
        hidden = [dialog.list_widget.item(i).isHidden()
                  for i in range(dialog.list_widget.count())]
        assert hidden == [True, False]
        dialog.search_box.setText("")
        assert not any(dialog.list_widget.item(i).isHidden()
                       for i in range(dialog.list_widget.count()))

    @pytest.mark.parametrize("typed, model", [
        ("retro flat", "Retro Flat Par"), ("Hero Spot", "Hero Spot 60"),
        ("moving head varytec", "Hero Spot 60"),
        ("par stairville", "Retro Flat Par")])
    def test_the_search_of_the_bundled_fixtures(self, qapp, typed, model):
        """Finding 38. They all had the maker "custom_fixtures"."""
        from PyQt6.QtTest import QTest
        from gui.dialogs.fixture_browser_dialog import FixtureBrowserDialog
        from utils.fixture_library import (
            all_fixture_files, project_custom_fixtures_dir)
        dialog = FixtureBrowserDialog(
            [entry for entry in all_fixture_files()
             if entry["path"].startswith(project_custom_fixtures_dir())])
        try:
            wait_for_the_names(dialog)
            QTest.keyClicks(dialog.search_box, typed)
            found = shown(dialog)
            assert any(model in text for text in found)
            assert len(found) < dialog.list_widget.count() / 2
            assert not any("custom_fixtures" in text for text in found)
        finally:
            dialog.deleteLater()

    def test_nothing_found_is_said(self, dialog):
        dialog.list_widget.setCurrentRow(0)
        dialog.search_box.setText("<b>no such lamp</b>")
        assert dialog.list_stack.currentWidget() is dialog.nothing_found
        assert "<b>no such lamp</b>" in dialog.nothing_found.text()
        dialog.search_box.setText("")
        assert dialog.list_stack.currentWidget() is dialog.list_widget
        assert len(shown(dialog)) == 2

    def test_a_fixture_that_is_not_shown_is_not_added(self, dialog):
        """The selection stayed behind the filter, and OK added it."""
        dialog.list_widget.setCurrentRow(0)
        dialog.search_box.setText("stairville")
        assert dialog.selection()[0] == PAR_QXF
        dialog.search_box.setText("spot flat")
        assert dialog.selection() is None
        assert not dialog._ok_button.isEnabled()

    def test_the_only_hit_is_chosen(self, dialog):
        """Enter adds it, with its modes in sight."""
        dialog.search_box.setText("hero")
        assert dialog.selection()[0] == SPOT_QXF
        assert dialog.mode_combo.count() and dialog._ok_button.isEnabled()

    def test_with_the_keys_only(self, dialog):
        """Down and Enter from the search field did nothing."""
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        dialog.show()
        dialog.activateWindow()
        assert QTest.qWaitForWindowActive(dialog)
        assert dialog.focusWidget() is dialog.search_box
        QTest.keyClicks(dialog.search_box, "e")
        assert len(shown(dialog)) == 2 and dialog.selection() is None
        paths = []
        for key in (Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Up):
            QTest.keyClick(dialog.search_box, key)
            paths.append(dialog.selection()[0])
        assert paths == [PAR_QXF, SPOT_QXF, PAR_QXF]
        assert dialog.focusWidget() is dialog.search_box
        QTest.keyClick(dialog.search_box, Qt.Key.Key_Return)
        assert dialog.result() == dialog.DialogCode.Accepted

    def test_the_answer_can_be_read(self, dialog, qapp):
        """It had the colour of what is switched off."""
        from gui.theme_manager import ThemeManager
        from gui.theme_tokens import THEMES
        for theme in ("dark", "light"):
            ThemeManager().apply(qapp, theme)
            dialog.search_box.setText("fog machine")
            dialog.nothing_found.ensurePolished()
            assert dialog.nothing_found.palette().windowText().color().name() \
                == THEMES[theme]["text_secondary"].lower()
            assert "Try fewer" in dialog.nothing_found.text()
        ThemeManager().apply(qapp, "dark")

    def test_a_slow_library_does_not_hold_the_dialog(self, qapp,
                                                     monkeypatch):
        """It opens with the names of the files. When the real ones are
        there, what was typed and chosen stays."""
        import threading
        from gui.dialogs import fixture_browser_dialog as browser
        from utils import fixture_library, fixture_names
        fixture_library.clear_library_cache()
        monkeypatch.setattr(browser, "NAMES_WAIT_S", 0)
        read, go_on = fixture_names._read, threading.Event()
        monkeypatch.setattr(fixture_names, "_read",
                            lambda path: go_on.wait(60) and read(path))
        files = [{**entry, "manufacturer": "folder"} for entry in entries()]
        dialog = browser.FixtureBrowserDialog(files)
        try:
            assert dialog.reading_names()
            assert all("folder" in text for text in shown(dialog))
            dialog.search_box.setText("moving head")
            assert "still being read" in dialog.nothing_found.text()
            dialog.search_box.setText("spot")
            dialog.list_widget.setCurrentRow(next(
                n for n in range(2)
                if not dialog.list_widget.item(n).isHidden()))
            dialog.mode_combo.setCurrentIndex(1)
            chosen = dialog.selection()
            go_on.set()
            wait_for_the_names(dialog)
            assert shown(dialog) == ["Varytec · Hero Spot 60"]
            assert dialog.selection() == chosen
            assert chosen[0] == SPOT_QXF
        finally:
            go_on.set()
            dialog.deleteLater()

    @pytest.fixture
    def two_files(self, tmp_path):
        """The same maker and model twice, with other modes, and one whose
        model has a space at the end. The app uses the first of the two."""
        files = []
        for name, model, modes in (("own", "Q-Spot", ["9CH"]),
                                   ("qlc", "Q-Spot", ["Basic", "9CH"]),
                                   ("space", "Q-Spot ", ["Other"])):
            path = tmp_path / f"{name}.qxf"
            path.write_text(
                '<FixtureDefinition xmlns="http://www.qlcplus.org/'
                'FixtureDefinition"><Manufacturer>Cameo</Manufacturer>'
                f'<Model>{model}</Model><Type>Moving Head</Type>'
                '<Channel Name="Dimmer" Preset="IntensityMasterDimmer"/>'
                + "".join(f'<Mode Name="{mode}"><Channel Number="0">Dimmer'
                          '</Channel></Mode>' for mode in modes)
                + '</FixtureDefinition>')
            files.append({"manufacturer": name, "model": name,
                          "path": str(path), "source": "library"})
        return files

    def test_only_the_file_that_the_app_uses(self, qapp, two_files):
        """A mode of the other one gave a lamp without channels."""
        from gui.dialogs.fixture_browser_dialog import FixtureBrowserDialog
        dialog = FixtureBrowserDialog(two_files)
        try:
            wait_for_the_names(dialog)
            items = [dialog.list_widget.item(n)
                     for n in range(dialog.list_widget.count())]
            assert [item.data(256) for item in items] == [
                two_files[0]["path"], two_files[2]["path"]]
        finally:
            dialog.deleteLater()

    @pytest.mark.parametrize("mode, closes", [("Basic", False), ("9CH", True)])
    def test_ok_before_the_library_is_read(self, qapp, two_files,
                                           monkeypatch, mode, closes):
        """The names of the files stand there, also of one that the app does
        not use. OK takes the other one, if it has the mode."""
        import threading
        from gui.dialogs import fixture_browser_dialog as browser
        from utils import fixture_names
        monkeypatch.setattr(browser, "NAMES_WAIT_S", 0)
        read, go_on = fixture_names._read, threading.Event()
        monkeypatch.setattr(fixture_names, "_read",
                            lambda path: go_on.wait(60) and read(path))
        dialog = browser.FixtureBrowserDialog(two_files)
        try:
            assert dialog.reading_names()
            dialog.list_widget.setCurrentRow(1)
            assert dialog.selection()[0] == two_files[1]["path"]
            combo = dialog.mode_combo
            combo.setCurrentIndex(combo.findData(mode))
            go_on.set()
            dialog.accept()
            assert dialog.selection() == (two_files[0]["path"], 1, "9CH")
            assert (dialog.result() == dialog.DialogCode.Accepted) == closes
        finally:
            go_on.set()
            dialog.deleteLater()

    def test_ok_disabled_until_selection(self, dialog):
        assert not dialog._ok_button.isEnabled()
        dialog.list_widget.setCurrentRow(0)
        assert dialog._ok_button.isEnabled()

    def test_details_pane_shows_modes(self, dialog):
        dialog.list_widget.setCurrentRow(0)
        text = dialog.details.toPlainText()
        assert "Stairville" in text
        assert "8 Channel" in text
        assert "8 ch" in text

    def test_selection_returns_path_and_quantity(self, dialog):
        dialog.list_widget.setCurrentRow(1)
        dialog.quantity_spin.setValue(6)
        assert dialog.selection() == (SPOT_QXF, 6, dialog.mode_combo.itemData(0))

    def test_the_modes_to_choose_from(self, dialog):
        """Those of the selected fixture with their channels, the first one
        chosen. They change with the selection."""
        combo = dialog.mode_combo
        assert not combo.isEnabled() and not combo.count()
        dialog.list_widget.setCurrentRow(0)
        assert combo.isEnabled() and combo.currentIndex() == 0
        assert combo.itemText(combo.findData("8 Channel")) \
            == "8 Channel · 8 ch"
        combo.setCurrentIndex(combo.findData("8 Channel"))
        assert dialog.selection() == (PAR_QXF, 1, "8 Channel")
        dialog.list_widget.setCurrentRow(1)
        modes = [mode for mode, _n in dialog._summary_for(SPOT_QXF)["modes"]]
        assert [combo.itemData(n) for n in range(combo.count())] == modes
        assert dialog.selection() == (SPOT_QXF, 1, modes[0])

    def test_no_selection_returns_none(self, dialog):
        assert dialog.selection() is None

    def test_unreadable_qxf_disables_ok(self, qapp, tmp_path):
        from gui.dialogs.fixture_browser_dialog import FixtureBrowserDialog
        bad = tmp_path / "broken.qxf"
        bad.write_text("not xml <")
        dialog = FixtureBrowserDialog(
            [{"manufacturer": "X", "model": "Broken",
              "path": str(bad), "source": "library"}],
            parent=None,
        )
        try:
            dialog.list_widget.setCurrentRow(0)
            assert not dialog._ok_button.isEnabled()
            assert "Could not read" in dialog.details.toPlainText()
        finally:
            dialog.deleteLater()


class TestMultiAdd:

    def test_adds_n_conflict_free_copies_with_unique_names(
            self, qapp, sample_configuration):
        from gui.tabs.fixtures_tab import FixturesTab
        from utils.dmx_conflicts import lint_dmx_addresses

        tab = FixturesTab(sample_configuration, parent=None)
        try:
            before = len(sample_configuration.fixtures)
            tab._add_fixtures_from_qxf(PAR_QXF, quantity=4)

            fixtures = sample_configuration.fixtures
            assert len(fixtures) == before + 4

            added = fixtures[before:]
            names = [f.name for f in added]
            assert len(set(names)) == 4  # all unique
            assert all(f.model == "Retro Flat Par 18x12W RGBW " for f in added)
            assert all(f.available_modes for f in added)

            # Side by side at the front edge of the stage, not in one pile.
            front = -sample_configuration.stage_height / 2 + 0.5
            assert [(f.x, f.y) for f in added] == [
                (x, front) for x in (-1.5, -0.5, 0.5, 1.5)]

            # Consecutively patched, and the whole config lints clean.
            assert lint_dmx_addresses(fixtures).is_clean
        finally:
            tab.deleteLater()

    def test_in_the_chosen_mode(self, qapp, sample_configuration):
        """With the steps of its channels, not of those of the first one."""
        from gui.dialogs.fixture_browser_dialog import parse_qxf_summary
        from gui.tabs.fixtures_tab import FixturesTab
        modes = parse_qxf_summary(PAR_QXF)["modes"]
        name, channels = max(modes, key=lambda mode: mode[1])
        assert channels != modes[0][1]
        sample_configuration.fixtures.clear()
        tab = FixturesTab(sample_configuration, parent=None)
        try:
            tab._add_fixtures_from_qxf(PAR_QXF, 3, name)
            assert [(f.current_mode, f.address)
                    for f in sample_configuration.fixtures] == [
                (name, 1 + n * channels) for n in range(3)]
        finally:
            tab.deleteLater()
