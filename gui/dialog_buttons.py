"""The buttons of every dialog (docs/design/GUIDE.md, "Dialogs").

One place, so label, colour, order, language and Enter are the same
everywhere. ``dialog_buttons`` makes the OK / Cancel row: the accept button
wears role ``primary`` and is the default button, the platform decides the
order, Cancel closes the dialog. ``close_button`` is for a dialog that only
shows something.
"""

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QPushButton


def dialog_buttons(dialog: QDialog, accept_text: str = None,
                   on_accept=None) -> QDialogButtonBox:
    """The button row of ``dialog``; the caller adds it to its layout.

    ``accept_text`` is the translated label of the accept button, OK when
    left out. ``on_accept`` runs instead of ``dialog.accept``. The buttons
    are ``box.button(StandardButton.Ok)`` and ``.Cancel``, whatever they
    are called on screen.
    """
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                           | QDialogButtonBox.StandardButton.Cancel)
    accept = box.button(QDialogButtonBox.StandardButton.Ok)
    accept.setText(accept_text
                   or QCoreApplication.translate("DialogButtons", "OK"))
    # Before the box enters the dialog, which styles the buttons; and the
    # default after it, because Qt forgets one set outside a dialog.
    accept.setProperty("role", "primary")
    box.setParent(dialog)
    accept.setDefault(True)
    # Ours, not Qt's: the word is the same whether or not Qt's own catalog
    # was found (utils/translations.py).
    box.button(QDialogButtonBox.StandardButton.Cancel).setText(
        QCoreApplication.translate("DialogButtons", "Cancel"))
    box.accepted.connect(on_accept or dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


def close_button(dialog: QDialog) -> QPushButton:
    """The one button of a dialog that only shows something: plain, and
    Enter presses it."""
    button = QPushButton(
        QCoreApplication.translate("DialogButtons", "Close"), dialog)
    button.setDefault(True)  # in the dialog already, or Qt forgets it
    button.clicked.connect(dialog.accept)
    return button
