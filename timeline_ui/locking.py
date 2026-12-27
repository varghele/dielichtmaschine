# timeline_ui/locking.py
"""The per-song lock's shared refusal feedback (v1.5, 2026-07-22).

Song.locked is an EDITOR fence: every timeline/structure mutation
handler early-returns when the owning song is locked, and calls
flash_locked, which answers without a modal: a note beside the mouse with
the way to unlock, and the LOCK button filled while it stands. Playback,
export, morphing and the setlist are untouched by design - as are the
lane mute/solo/snap toggles, the volume and mute of the audio (output
controls, not show content) and every read-only path (selection, copy,
save-as-riff).

Kept in timeline_ui so both the timeline widgets and the gui tabs can
import it without a gui -> timeline_ui -> gui cycle.
"""

from PyQt6.QtCore import (QT_TRANSLATE_NOOP, QCoreApplication, QEvent,
                          QObject, QPoint, Qt, QTimer)
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QLabel, QWidget, QWidgetAction

# Marked for pylupdate6, translated where it is shown (a translate()
# at import time would run before the translator is installed).
LOCKED_MSG = QT_TRANSLATE_NOOP(
    "Locking", "Song is locked · click LOCK at the top to unlock")

#: How long the answer stands. A further try starts it anew.
NOTE_MS = 4000


def _message() -> str:
    return QCoreApplication.translate("Locking", LOCKED_MSG)


def _page_of(widget):
    """The tab a widget is on (it has a ``song_lock_button``), or None."""
    while widget is not None:
        if isinstance(getattr(widget, "song_lock_button", None), QWidget):
            return widget
        widget = widget.parentWidget()
    return None


class LockedNote(QLabel):
    """The answer on a tab. One for each tab, so many tries never pile up;
    it takes no click and no focus."""

    def __init__(self, page):
        super().__init__(page)
        self.setObjectName("LockedNote")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self._button = page.song_lock_button
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.done)

    def answer(self) -> None:
        self.setText(_message())
        self.adjustSize()
        self.move(self._place())
        self.show()
        self.raise_()
        self._fill_button(True)
        self._timer.start(NOTE_MS)

    def done(self) -> None:
        self._timer.stop()
        self.hide()
        self._fill_button(False)

    def _place(self) -> QPoint:
        """Beside the mouse, inside the tab and never over the button;
        below the button when the mouse is elsewhere."""
        page = self.parentWidget()
        button = self._button.rect().translated(
            self._button.mapTo(page, QPoint(0, 0)))
        below = QPoint(button.right() - self.width(), button.bottom() + 6)
        mouse = page.mapFromGlobal(QCursor.pos())
        spot = mouse + QPoint(14, 18) if page.rect().contains(mouse) else below

        def inside(point):
            return QPoint(
                max(0, min(point.x(), page.width() - self.width())),
                max(0, min(point.y(), page.height() - self.height())))
        spot = inside(spot)
        if self.rect().translated(spot).intersects(button):
            spot = inside(below)
        return spot

    def _fill_button(self, on: bool) -> None:
        button = self._button
        if bool(button.property("refused")) == on:
            return
        button.setProperty("refused", on)
        button.style().unpolish(button)
        button.style().polish(button)


def flash_locked(widget) -> None:
    """Say that the song is locked and how to unlock it: beside the mouse,
    on the LOCK button and in the status bar. Never a message box. Silent
    for a bare widget (tests): the early return is the fence, this is only
    the answer."""
    page = _page_of(widget)
    if page is not None:
        note = getattr(page, "_locked_note", None)
        if note is None:
            note = page._locked_note = LockedNote(page)
        note.answer()
    window = widget.window() if widget is not None else None
    statusbar = getattr(window, "statusbar", None)
    if statusbar is not None:
        statusbar.showMessage(_message(), 6000)


def clear_locked_note(page) -> None:
    """The song is free now: nothing to say any more."""
    note = getattr(page, "_locked_note", None)
    if note is not None:
        note.done()


def say_locked_in_menu(menu) -> None:
    """The first line of a menu whose entries are off for the lock. A label,
    because an entry that is off is too pale to be the only answer."""
    line = QWidgetAction(menu)
    line.setText(_message())
    label = QLabel(_message())
    label.setObjectName("LockedMenuLine")
    line.setDefaultWidget(label)
    line.setEnabled(False)      # no click and no arrow key chooses it
    menu.addAction(line)
    menu.addSeparator()


def is_locked_at(widget) -> bool:
    """Whether the Timeline tab a widget is on shows a locked song."""
    check = getattr(_page_of(widget), "is_current_song_locked", None)
    return bool(check is not None and check())


def say_lanes_dropped(widget, song_name: str) -> None:
    """Autogen is done for a locked song that is not the open one. The note
    and the LOCK button would be about the wrong song."""
    statusbar = getattr(widget.window(), "statusbar", None)
    if statusbar is not None:
        statusbar.showMessage(QCoreApplication.translate(
            "Locking", "\"{0}\" is locked · the generated lanes were "
            "discarded").format(song_name), 6000)


class LockedControls(QObject):
    """Answers a click (or typing) on a control that the lock has switched
    off: Qt shows a disabled widget no event, but its filters get them."""

    def __init__(self, page, is_locked):
        super().__init__(page)
        self._page, self._is_locked = page, is_locked

    def watch(self, *widgets) -> None:
        for widget in widgets:
            widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            tried = event.button() == Qt.MouseButton.LeftButton
        elif kind == QEvent.Type.KeyPress:      # a read-only field
            tried = event.text().isprintable() and event.text() != ""
        else:
            return False
        if tried and self._is_locked() and (
                not obj.isEnabled()
                or getattr(obj, "isReadOnly", bool)()):
            flash_locked(self._page)
        return False
