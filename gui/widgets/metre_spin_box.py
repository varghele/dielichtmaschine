"""MetreSpinBox: a length in metres that takes 8.5 and 8,5.

Qt reads a number by the rules of the system language. On a German system
the point separates thousands: it is swallowed and 8.5 becomes 85. Here
both marks are the decimal mark, and there is no mark for thousands."""

from PyQt6.QtWidgets import QDoubleSpinBox


class MetreSpinBox(QDoubleSpinBox):
    def __init__(self, parent=None, *, short: bool = True):
        """``short`` leaves out zeros at the end: 12, not 12.00."""
        self._short = short
        super().__init__(parent)

    def _with_own_mark(self, text: str) -> str:
        mark = self.locale().decimalPoint()
        return text.replace(".", mark).replace(",", mark)

    def validate(self, text, pos):
        return super().validate(self._with_own_mark(text), pos)

    def valueFromText(self, text):
        return super().valueFromText(self._with_own_mark(text))

    def textFromValue(self, value):
        text = super().textFromValue(value)
        mark = self.locale().decimalPoint()
        if self._short and mark in text:
            text = text.rstrip("0").rstrip(mark)
        return text
