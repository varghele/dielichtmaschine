"""Fields that leave the mouse wheel alone until they were clicked."""

from PyQt6.QtCore import QEvent, QObject, Qt


class _WheelNeedsFocus(QObject):
    def eventFilter(self, field, event):
        if event.type() == QEvent.Type.Wheel and not field.hasFocus():
            event.ignore()      # what is around it may scroll
            return True
        return False


def wheel_needs_focus(*fields) -> None:
    """The wheel over these fields changes nothing unless they have the
    focus: scrolling past must not change the project."""
    for field in fields:
        # The default takes the focus from the wheel itself.
        field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        field.installEventFilter(_WheelNeedsFocus(field))
