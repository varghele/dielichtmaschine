"""German labels fit where the English ones were laid out."""

import xml.etree.ElementTree as ET

import pytest
from PyQt6.QtCore import QTranslator
from PyQt6.QtWidgets import QFormLayout, QPushButton

from tests.unit.test_ui_wording import TS_PATH


class _German(QTranslator):
    """The catalog's source file; the compiled one is a build product."""

    def __init__(self):
        super().__init__()
        self._texts = {
            (context.find("name").text, message.find("source").text):
                message.find("translation").text
            for context in ET.parse(TS_PATH).getroot().iter("context")
            for message in context.iter("message")}

    def isEmpty(self):  # noqa: N802 (Qt API)
        return False

    def translate(self, context, source, disambiguation=None, n=-1):
        return self._texts.get((context, source))


@pytest.fixture
def german(qapp):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, "dark")
    translator = _German()
    qapp.installTranslator(translator)
    yield
    qapp.removeTranslator(translator)


def test_the_audio_settings_labels_are_whole(german, qapp):
    """"Geräte aktualisieren" is wider than "Aktualisieren" was and took
    the room from the label "Ausgabegerät"."""
    from gui.audio_settings_dialog import AudioSettingsDialog
    dialog = AudioSettingsDialog(device_lister=lambda: [])
    dialog.show()
    qapp.processEvents()
    try:
        form = dialog.findChild(QFormLayout)
        for row in range(form.rowCount()):
            label = form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget()
            assert label.width() >= label.sizeHint().width(), label.text()
    finally:
        dialog.close()
        dialog.deleteLater()


def test_cancel_is_german(german, qapp):
    """Without Qt's own catalog too: the helper brings the word."""
    from gui.audio_settings_dialog import AudioSettingsDialog
    dialog = AudioSettingsDialog(device_lister=lambda: [])
    texts = {button.text() for button in dialog.findChildren(QPushButton)}
    assert {"OK", "Abbrechen"} <= texts
    assert "Cancel" not in texts
    dialog.deleteLater()


@pytest.fixture(params=["en", "de"])
def language(request, qapp):
    if request.param == "de":
        request.getfixturevalue("german")
    else:
        from gui.theme_manager import ThemeManager
        ThemeManager().apply(qapp, "dark")


def test_the_export_dialog_does_not_squeeze_its_fields(language, qapp):
    """With the longer German texts the options were taller than the
    screen and the number fields were cut in half."""
    from config.models import Configuration, FixtureGroup
    from gui.dialogs.workspace_options_dialog import WorkspaceOptionsDialog
    config = Configuration()
    config.groups = {f"Group {i}": FixtureGroup(f"Group {i}", [])
                     for i in range(12)}
    dialog = WorkspaceOptionsDialog(config=config)
    dialog.show()
    qapp.processEvents()
    try:
        assert dialog.height() <= dialog.screen().availableGeometry().height()
        fields = [*dialog._group_spinboxes.values(), dialog.qlc_version_combo,
                  dialog.dark_mode_checkbox]
        for field in fields:
            assert field.height() >= field.sizeHint().height(), field
        # The buttons do not scroll away with the options.
        ok = next(b for b in dialog.findChildren(QPushButton)
                  if b.text() == "OK")
        assert not dialog._scroll.isAncestorOf(ok)
        assert dialog.rect().contains(ok.geometry().center())
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_plot_dialog_fits_a_small_screen(language, qapp):
    """1280x720 less a title bar and a task bar, and no label is cut."""
    from PyQt6.QtWidgets import QCheckBox, QLabel
    from tests.unit import test_dialog_default_buttons as plain
    dialog = plain._stage_plot()
    dialog.show()
    qapp.processEvents()
    try:
        assert dialog.width() <= 1000 and dialog.height() <= 620
        for widget in [*dialog.findChildren(QLabel),
                       *dialog.findChildren(QCheckBox)]:
            if widget is not dialog.note:
                assert widget.width() >= widget.sizeHint().width(), \
                    widget.text()
    finally:
        dialog.close()
        dialog.deleteLater()


def test_the_rgb_wheel_switch_keeps_its_height(language, qapp):
    """RGB / WHEEL in the colour dialog were 15 px high."""
    from config.models import ColourBlock
    from timeline_ui.colour_block_dialog import ColourBlockDialog
    dialog = ColourBlockDialog(ColourBlock(start_time=0, end_time=4),
                               [("Open", 0, "#ffffff")])
    dialog.show()
    qapp.processEvents()
    try:
        for button in (dialog.mode_rgb_btn, dialog.mode_wheel_btn):
            assert button.height() >= button.sizeHint().height()
    finally:
        dialog.close()
        dialog.deleteLater()


def _dialogs():
    """name -> builder of the dialogs that open without a project."""
    from config.models import (ColourBlock, Configuration, DimmerBlock,
                               MovementBlock, Song, SpecialBlock)
    from tests.unit import test_dialog_default_buttons as plain

    def workspace():
        from gui.dialogs.workspace_options_dialog import \
            WorkspaceOptionsDialog
        return WorkspaceOptionsDialog(config=Configuration())

    def colour():
        from timeline_ui.colour_block_dialog import ColourBlockDialog
        return ColourBlockDialog(ColourBlock(start_time=0, end_time=4),
                                 [("Open", 0, "#ffffff")],
                                 song=Song(name="S"))

    def palette():
        from timeline_ui.colour_block_dialog import PaletteEditorDialog
        return PaletteEditorDialog(Song(name="S", palette={"a": [9, 9, 9]}))

    def dimmer():
        from timeline_ui.dimmer_block_dialog import DimmerBlockDialog
        return DimmerBlockDialog(DimmerBlock(start_time=0, end_time=4))

    def movement():
        from timeline_ui.movement_block_dialog import MovementBlockDialog
        return MovementBlockDialog(MovementBlock(start_time=0, end_time=4))

    def special():
        from timeline_ui.special_block_dialog import SpecialBlockDialog
        return SpecialBlockDialog(SpecialBlock(start_time=0, end_time=4))

    def csv():
        from gui.dialogs.csv_import_wizard import CsvImportWizard
        return CsvImportWizard()

    def migration():
        from gui.dialogs.movement_migration_dialog import \
            MovementMigrationDialog
        return MovementMigrationDialog([])

    def about():
        from gui.dialogs.about_dialog import AboutDialog
        return AboutDialog()

    def library():
        from gui.dialogs.library_paths_dialog import LibraryPathsDialog
        return LibraryPathsDialog()

    builders = [workspace, colour, palette, dimmer, movement, special, csv,
                migration, about, library]
    return {**{build.__name__: build for build in builders},
            **{build.__name__[1:]: build for build, _ in plain.CASES}}


@pytest.mark.parametrize("name", _dialogs())
def test_no_button_of_a_dialog_is_cut_off(language, qapp, name):
    from tests.visual.harness import CUT_OFF, cut_off_buttons
    dialog = _dialogs()[name]()
    dialog.show()
    qapp.processEvents()
    try:
        assert cut_off_buttons(dialog) == [], CUT_OFF
    finally:
        dialog.done(0)
        dialog.deleteLater()


def test_the_sweep_finds_a_cut_off_button(qapp):
    """Planted: too narrow, too flat, sticking out of its parent, out of
    reach in a scroll area without a horizontal bar."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QScrollArea, QWidget
    from gui.theme_manager import ThemeManager
    from tests.visual.harness import cut_off_buttons
    ThemeManager().apply(qapp, "dark")
    root = QWidget()
    root.resize(400, 300)
    box = QWidget(root)
    box.setGeometry(0, 200, 100, 40)
    content = QWidget()
    content.resize(200, 900)
    scroll = QScrollArea(root)
    scroll.setGeometry(200, 0, 200, 100)
    scroll.setWidget(content)
    wide = QWidget()
    wide.resize(300, 50)
    no_bar = QScrollArea(root)
    no_bar.setGeometry(200, 120, 200, 60)
    no_bar.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    no_bar.setWidget(wide)
    for text, parent, rect in (("Whole", root, (0, 0, 120, 36)),
                               ("Narrow text", root, (0, 40, 50, 36)),
                               ("Flat", root, (0, 80, 120, 14)),
                               ("Outside", box, (0, 20, 100, 36)),
                               ("Unreachable", wide, (150, 0, 120, 36)),
                               ("Scrolled", content, (0, 600, 120, 36))):
        button = QPushButton(text, parent)
        if text == "Flat":  # the theme keeps a plain button 36 px high
            button.setProperty("role", "segment")
        button.setGeometry(*rect)
    root.show()
    qapp.processEvents()
    try:
        assert {line.split("'")[1] for line in cut_off_buttons(root)} == \
            {"Narrow text", "Flat", "Outside", "Unreachable"}
    finally:
        root.close()
        root.deleteLater()
