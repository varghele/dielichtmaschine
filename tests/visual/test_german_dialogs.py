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
        return self._texts.get((context, source)) or ""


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
