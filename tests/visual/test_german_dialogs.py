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
    """Qt's own label stayed English: its catalogs are not shipped."""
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
