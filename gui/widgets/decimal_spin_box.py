"""Fields for decimal numbers that take 8.5 and 8,5.

Qt reads a number by the rules of the system language. On a German system
the point separates thousands: it is swallowed and 8.5 becomes 85. Here
both marks are the decimal mark, and there is no mark for thousands.

Use these everywhere instead of ``QDoubleSpinBox`` and
``QInputDialog.getDouble`` (tests/unit/test_decimal_fields.py checks it)."""

from PyQt6.QtWidgets import QDialog, QDoubleSpinBox, QLabel, QVBoxLayout

from gui.dialog_buttons import dialog_buttons


class DecimalSpinBox(QDoubleSpinBox):
    def _with_own_mark(self, text: str) -> str:
        mark = self.locale().decimalPoint()
        return text.replace(".", mark).replace(",", mark)

    def validate(self, text, pos):
        return super().validate(self._with_own_mark(text), pos)

    def valueFromText(self, text):
        return super().valueFromText(self._with_own_mark(text))


class NumberDialog(QDialog):
    """One number, OK and Cancel."""

    def __init__(self, parent, title, label, value, minimum, maximum,
                 decimals):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        caption = QLabel(label)
        layout.addWidget(caption)
        self.field = DecimalSpinBox()
        self.field.setDecimals(decimals)
        self.field.setRange(minimum, maximum)
        self.field.setValue(value)
        self.field.selectAll()
        caption.setBuddy(self.field)
        layout.addWidget(self.field)
        layout.addWidget(dialog_buttons(self))
        self.field.setFocus()


def get_double(parent, title, label, value=0.0, minimum=-2147483647.0,
               maximum=2147483647.0, decimals=1):
    """``QInputDialog.getDouble`` with a field that takes both marks:
    (number, True), or (value, False) when cancelled."""
    dialog = NumberDialog(parent, title, label, value, minimum, maximum,
                          decimals)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return value, False
        return dialog.field.value(), True
    finally:
        dialog.deleteLater()
