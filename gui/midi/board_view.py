"""The drawing of a MIDI board: every control at its place, in the colour
its light has, with the name of its function.

Colours of functions are data; everything else comes from the theme.
"""

from typing import Dict, List, Optional

from PyQt6.QtCore import QCoreApplication, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QSizePolicy, QToolTip, QWidget

from gui.theme_style import ink_on, token_color
from gui.typography import display_font
from utils.midi.boards import Board, Control
from utils.midi.lights import BLINK, DARK, DIM, ON, Look, shown

MARGIN = 14
FUNCTION_MIME = "application/x-lichtmaschine-midi-function"


def _mix(a: QColor, b: QColor, part: float) -> QColor:
    return QColor(*(round(x * part + y * (1 - part)) for x, y in zip(
        (a.red(), a.green(), a.blue()), (b.red(), b.green(), b.blue()))))


class BoardView(QWidget):
    #: In ASSIGN: the selected controls changed, a function was dropped,
    #: or Delete was pressed.
    selection_changed = pyqtSignal()
    dropped = pyqtSignal(str, str)          # control id, function id
    remove_requested = pyqtSignal()
    #: In PLAY: the drawing is used like the board.
    pressed = pyqtSignal(str)
    released = pyqtSignal(str)
    level_moved = pyqtSignal(str, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._board: Optional[Board] = None
        self.playing = False
        self.selected: List[str] = []
        self._looks: Dict[str, Look] = {}
        self._labels: Dict[str, str] = {}
        self._gone: set = set()
        self._levels: Dict[str, float] = {}
        self._waiting: Dict[str, float] = {}
        self.blink_on = True
        self._held: Optional[str] = None
        self._band: Optional[QRectF] = None
        self._band_adds: List[str] = []
        self._drop: Optional[str] = None

    # -- what it shows --------------------------------------------------------
    def set_board(self, board: Optional[Board]) -> None:
        if board is not self._board:
            self._let_go()
            self._board = board
            self.selected = [i for i in self.selected
                             if board and i in board.by_id]
            self.update()

    def board(self) -> Optional[Board]:
        return self._board

    def show_state(self, looks, labels, gone, levels, waiting) -> None:
        """``labels`` {control id: function name}; ``gone`` the controls
        whose function is no longer there; ``levels`` 0 to 100;
        ``waiting`` where a fader stands that has not taken over."""
        new = (looks, labels, gone, levels, waiting)
        if new != (self._looks, self._labels, self._gone, self._levels,
                   self._waiting):
            (self._looks, self._labels, self._gone, self._levels,
             self._waiting) = new
            self.update()

    def blink(self, on: bool) -> None:
        self.blink_on = on
        if any(look.state == BLINK for look in self._looks.values()):
            self.update()

    def select(self, ids) -> None:
        ids = [i for i in ids if self._board and i in self._board.by_id
               and not self._board.by_id[i].fixed]
        if ids != self.selected:
            self.selected = ids
            self.update()
            self.selection_changed.emit()

    # -- places ---------------------------------------------------------------
    def _scale(self) -> float:
        width, height = self._board.size
        return min((self.width() - 2 * MARGIN) / width,
                   (self.height() - 2 * MARGIN) / height, 96)

    def rect_of(self, control: Control) -> QRectF:
        scale = self._scale()
        width, height = self._board.size
        left = (self.width() - width * scale) / 2
        top = (self.height() - height * scale) / 2
        return QRectF(left + control.x * scale, top + control.y * scale,
                      control.w * scale, control.h * scale)

    def control_at(self, pos) -> Optional[Control]:
        if self._board is None:
            return None
        return next((c for c in self._board.controls
                     if self.rect_of(c).contains(QPointF(pos))), None)

    # -- painting ---------------------------------------------------------------
    def paintEvent(self, event):    # noqa: N802
        if self._board is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = self._scale()
        width, height = self._board.size
        painter.fillRect(QRectF(
            (self.width() - width * scale) / 2 - MARGIN / 2,
            (self.height() - height * scale) / 2 - MARGIN / 2,
            width * scale + MARGIN, height * scale + MARGIN),
            token_color("panel"))
        for control in self._board.controls:
            rect = self.rect_of(control)
            if control.kind in ("knob", "encoder"):
                self._paint_knob(painter, control, rect)
            elif control.is_level:
                self._paint_fader(painter, control, rect)
            else:
                self._paint_key(painter, control, rect)
            if control.id in self.selected or control.id == self._drop:
                painter.setPen(QPen(token_color("accent"), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(rect.adjusted(-2, -2, 2, 2))
        if self._band is not None:
            painter.setPen(QPen(token_color("accent"), 1))
            painter.setBrush(token_color("accent", 40))
            painter.drawRect(self._band.normalized())
        painter.end()

    def _colour(self, control: Control) -> Optional[QColor]:
        look = shown(control, self._looks.get(control.id, DARK))
        return QColor(look.colour) if look.state in (DIM, ON, BLINK) else None

    def _paint_key(self, painter, control, rect) -> None:
        base = token_color("raised")
        look = self._looks.get(control.id, DARK)
        lit = look.state == ON or look.state == BLINK and self.blink_on
        colour = self._colour(control)
        fill = base
        if colour is not None and control.kind == "pad":
            fill = colour if lit else _mix(colour, base, 0.32)
        elif colour is not None and lit:
            fill = colour
        painter.setPen(QPen(token_color("border"), 1))
        painter.setBrush(fill)
        painter.drawRect(rect)
        label = self._labels.get(control.id, "")
        ink = QColor(ink_on(fill))
        if control.id in self._gone:
            painter.setPen(QPen(token_color("warning"), 1,
                                Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(1, 1, -1, -1))
            ink = token_color("warning")
        elif not label:
            label, ink = control.label, token_color("text_disabled")
        elif fill == base:
            ink = token_color("text")
        self._paint_text(painter, rect, label, ink)

    def _paint_text(self, painter, rect, text, ink) -> None:
        if not text:
            return
        font = display_font(9)
        painter.setPen(ink)
        inner = rect.adjusted(2, 1, -2, -1)
        flags = (Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
        for size in (12, 11, 10, 9, 8):
            font.setPixelSize(size)
            painter.setFont(font)
            needed = painter.boundingRect(inner, int(flags), text)
            if inner.width() >= needed.width() \
                    and inner.height() >= needed.height():
                painter.drawText(inner, int(flags), text)
                return
        painter.drawText(inner, int(Qt.AlignmentFlag.AlignCenter),
                         painter.fontMetrics().elidedText(
                             text, Qt.TextElideMode.ElideRight,
                             int(inner.width())))

    def _level_colour(self, control) -> QColor:
        """Of a handle: the function's, whatever light the control has."""
        look = self._looks.get(control.id, DARK)
        return (token_color("warning") if control.id in self._gone
                else QColor(look.colour))

    def _fader_parts(self, control, rect):
        """(track, name): the name sits under an upright fader and right
        of a lying one."""
        if rect.width() > rect.height():
            return rect.adjusted(4, 4, -4, -4), rect
        name = min(30.0, rect.height() * 0.3)
        return rect.adjusted(0, 6, 0, -name - 6), QRectF(
            rect.left(), rect.bottom() - name, rect.width(), name)

    def _paint_fader(self, painter, control, rect) -> None:
        painter.setPen(QPen(token_color("border"), 1))
        painter.setBrush(token_color("raised"))
        painter.drawRect(rect)
        track, name = self._fader_parts(control, rect)
        colour = self._level_colour(control)
        lying = rect.width() > rect.height()

        def handle(level, filled):
            if lying:
                x = track.left() + track.width() * level / 100
                bar = QRectF(x - 3, track.top(), 6, track.height())
            else:
                y = track.bottom() - track.height() * level / 100
                bar = QRectF(track.left() + 4, y - 3, track.width() - 8, 6)
            painter.setPen(QPen(colour, 1))
            painter.setBrush(colour if filled else Qt.BrushStyle.NoBrush)
            painter.drawRect(bar)

        painter.setPen(QPen(token_color("border"), 3))
        centre = track.center()
        if lying:
            painter.drawLine(QPointF(track.left(), centre.y()),
                             QPointF(track.right(), centre.y()))
        else:
            painter.drawLine(QPointF(centre.x(), track.top()),
                             QPointF(centre.x(), track.bottom()))
        if control.id in self._levels:
            handle(self._levels[control.id], True)
        if control.id in self._waiting:
            handle(self._waiting[control.id], False)
        self._paint_name(painter, control, name)

    def _paint_name(self, painter, control, rect) -> None:
        label = self._labels.get(control.id)
        ink = token_color("warning" if control.id in self._gone else "text")
        if not label:
            label, ink = control.label, token_color("text_disabled")
        self._paint_text(painter, rect, label, ink)

    def _paint_knob(self, painter, control, rect) -> None:
        name = min(24.0, rect.height() * 0.4)
        side = min(rect.width(), rect.height() - name) - 6
        dial = QRectF(rect.center().x() - side / 2, rect.top() + 2, side,
                      side)
        painter.setBrush(token_color("raised"))
        painter.setPen(QPen(token_color("border"), 2))
        painter.drawEllipse(dial)
        for table, style in ((self._waiting, Qt.PenStyle.DotLine),
                             (self._levels, Qt.PenStyle.SolidLine)):
            if control.id in table:
                painter.setPen(QPen(self._level_colour(control), 3, style))
                painter.drawArc(dial, 225 * 16,
                                -round(270 * 16 * table[control.id] / 100))
        self._paint_name(painter, control, QRectF(
            rect.left(), rect.bottom() - name, rect.width(), name))

    # -- mouse and keys -----------------------------------------------------------
    def _level_at(self, control, pos) -> float:
        rect = self.rect_of(control)
        if control.kind in ("knob", "encoder"):
            part = (rect.bottom() - pos.y()) / rect.height()
        else:
            track, _name = self._fader_parts(control, rect)
            part = ((pos.x() - track.left()) / track.width()
                    if rect.width() > rect.height()
                    else (track.bottom() - pos.y()) / track.height())
        return max(0.0, min(100.0, part * 100))

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or not self._board:
            return
        control = self.control_at(event.position())
        if self.playing:
            if control is not None and not control.fixed:
                self._held = control.id
                if control.is_level:
                    self.level_moved.emit(control.id, self._level_at(
                        control, event.position()))
                else:
                    self.pressed.emit(control.id)
            return
        adding = bool(event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.ShiftModifier))
        self._band_adds = list(self.selected) if adding else []
        if adding and control is not None:
            ids = list(self.selected)
            (ids.remove if control.id in ids else ids.append)(control.id)
            self.select(ids)
            return
        self._band = QRectF(event.position(), event.position())
        self.select([control.id] if control is not None
                    else self._band_adds)

    def mouseMoveEvent(self, event):    # noqa: N802
        if self._held is not None and self._board is not None:
            control = self._board.by_id[self._held]
            if control.is_level:
                self.level_moved.emit(control.id, self._level_at(
                    control, event.position()))
        elif self._band is not None:
            self._band.setBottomRight(event.position())
            band = self._band.normalized()
            if band.width() + band.height() > 8:
                self._select_band(band)
            self.update()

    def _select_band(self, band) -> None:
        """What the band touches, of the kind it began with: pads and
        faders have no function in common."""
        band = band.adjusted(-1, -1, 1, 1)      # a straight line has no area
        touched = [c for c in self._board.controls
                   if self.rect_of(c).intersects(band) and not c.fixed]
        start = self.control_at(self._band.topLeft())
        if start is not None or touched:
            first = start or touched[0]
            touched = [c for c in touched if c.is_level == first.is_level
                       and c.kind == first.kind]
        ids = [c.id for c in touched]
        self.select([*(i for i in self._band_adds if i not in ids), *ids])

    def mouseReleaseEvent(self, event):     # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._let_go()

    def _let_go(self) -> None:
        held, self._held = self._held, None
        if held is not None and not self._board.by_id[held].is_level:
            self.released.emit(held)
        if self._band is not None:
            self._band = None
            self.update()

    def hideEvent(self, event):     # noqa: N802
        self._let_go()
        super().hideEvent(event)

    def keyPressEvent(self, event):     # noqa: N802
        if not self.playing and event.key() in (
                Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove_requested.emit()
        else:
            super().keyPressEvent(event)

    def event(self, event):
        if event.type() == event.Type.ToolTip:
            control = self.control_at(event.pos())
            if control is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(event.globalPos(), self.describe(control))
            return True
        return super().event(event)

    def describe(self, control: Control) -> str:
        """The control in words: its name on the board, function and MIDI
        message."""
        msg, channel, number = control.address
        address = {"note": "Note", "cc": "CC", "pitch": "Pitch"}[msg]
        if msg != "pitch":
            address += f" {number}"
        parts = [control.label] if control.label else []
        if control.fixed:
            parts.append(QCoreApplication.translate(
                "MidiTab", "used by the board itself"))
        elif control.id in self._gone:
            parts.append(QCoreApplication.translate(
                "MidiTab", "{0} is no longer in the project").format(
                    self._labels[control.id]))
        elif control.id in self._labels:
            parts.append(self._labels[control.id])
        parts.append(QCoreApplication.translate(
            "MidiTab", "{0}, channel {1}").format(address, channel))
        return " · ".join(parts)

    # -- drag and drop --------------------------------------------------------------
    def dragEnterEvent(self, event):    # noqa: N802
        if not self.playing and event.mimeData().hasFormat(FUNCTION_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):     # noqa: N802
        control = self.control_at(event.position())
        self._drop = control.id if control and not control.fixed else None
        self.update()
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):    # noqa: N802
        self._drop = None
        self.update()

    def dropEvent(self, event):     # noqa: N802
        target, self._drop = self._drop, None
        self.update()
        if target:
            self.dropped.emit(target, bytes(event.mimeData().data(
                FUNCTION_MIME)).decode())
            event.acceptProposedAction()
