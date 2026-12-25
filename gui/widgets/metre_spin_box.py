"""MetreSpinBox: a length in metres, 12 instead of 12.00."""

from gui.widgets.decimal_spin_box import DecimalSpinBox


class MetreSpinBox(DecimalSpinBox):
    def __init__(self, parent=None, *, short: bool = True):
        """``short`` leaves out zeros at the end: 12, not 12.00."""
        self._short = short
        super().__init__(parent)

    def textFromValue(self, value):
        text = super().textFromValue(value)
        mark = self.locale().decimalPoint()
        if self._short and mark in text:
            text = text.rstrip("0").rstrip(mark)
        return text
