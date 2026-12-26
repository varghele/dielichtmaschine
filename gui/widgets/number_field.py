"""NumberField: the number of a fixture, empty for none."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QValidator
from PyQt6.QtWidgets import QSpinBox

from utils.fixture_numbers import HIGHEST


class NumberField(QSpinBox):
    """``valueChanged`` comes when the number is finished: with Enter, by
    leaving the field or from its arrows. 0 is none, shown and typed as an
    empty field. Esc takes the typing back."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, HIGHEST)
        self.setKeyboardTracking(False)
        self._typed = None      # the text after the last key
        self.lineEdit().textEdited.connect(self._keep_typed)
        self.editingFinished.connect(self.drop_typing)

    def _keep_typed(self, text: str) -> None:
        self._typed = text

    def _is_typed(self) -> bool:
        return self._typed is not None \
            and self._typed == self.lineEdit().text()

    def drop_typing(self) -> None:
        """What was typed is done, or the field is for another fixture."""
        self._typed = None

    def show_number(self, number) -> None:
        """Show the number of a fixture, None for none, but not over one
        that is being typed."""
        if self.hasFocus() and self._is_typed():
            return
        self.blockSignals(True)
        self.setValue(number or 0)
        self.lineEdit().setText(self.textFromValue(self.value()))
        self.blockSignals(False)

    def number(self):
        return self.value() or None

    def textFromValue(self, value: int) -> str:
        return str(value) if value else ""

    def valueFromText(self, text: str) -> int:
        return int(text) if text.strip() else 0

    def validate(self, text: str, pos: int):
        if not text.strip():
            return QValidator.State.Acceptable, text, pos
        return super().validate(text, pos)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._is_typed():
            self.drop_typing()
            self.lineEdit().setText(self.textFromValue(self.value()))
            self.lineEdit().selectAll()
            event.accept()
            return
        super().keyPressEvent(event)
