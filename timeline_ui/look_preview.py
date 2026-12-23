"""A look (effects/looks.py) running over the grid of a lane, small, for the
colour block dialog."""

from PyQt6.QtCore import QElapsedTimer, QRectF, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QSizePolicy, QWidget

from effects.content import PICTURE
from effects.looks import Places, look_colours
from gui.theme_style import token_color

_FRAME_MS = 40
_MARGIN = 8
_CELL_MAX = 24
_USUAL_WIDTH = 440          # in the dialog; only for a fitting height


class LookPreview(QWidget):
    """Moves while it can be seen."""

    def __init__(self, grid, bpm: float, parent=None):
        super().__init__(parent)
        self._grid = grid
        self._places = Places.of(grid)
        self._bpm = bpm
        self._look, self._first, self._second = "", (255, 255, 255), None
        self._speed, self._content = 1.0, None
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        cell = min(16.0, _USUAL_WIDTH / grid.cols)
        self.setFixedHeight(
            max(40, min(140, round(grid.rows * cell) + 2 * _MARGIN)))
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(_FRAME_MS)
        self._timer.timeout.connect(self.update)

    def show_look(self, look, first, second, speed: float,
                  content=None) -> None:
        """``content``: the text or picture of the look
        (effects/content.look_content)."""
        self._look, self._first, self._second = look, first, second
        self._speed, self._content = speed, content
        self.update()

    def showEvent(self, event):    # noqa: N802
        self._clock.start()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):    # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def beat(self) -> float:
        if not self._clock.isValid():
            return 0.0
        return self._clock.elapsed() / 60000 * self._bpm * self._speed

    def paintEvent(self, event):    # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), token_color("panel"))
        if not self._look:
            return
        light, colours = look_colours(self._look, self._places, self.beat(),
                                      self._first, self._second, self._content)
        if self._look == PICTURE:
            # Its dark is black in a light theme too, or it looks washed out
            light, colours = [1.0] * len(light), colours * light[:, None]
        grid = self._grid
        step = min((self.width() - 2 * _MARGIN) / grid.cols,
                   (self.height() - 2 * _MARGIN) / grid.rows, _CELL_MAX)
        left = (self.width() - step * grid.cols) / 2
        top = (self.height() - step * grid.rows) / 2
        gap = min(1.0, step * 0.12)
        dark = token_color("window")
        for cell, level, rgb in zip(grid.cells, light, colours):
            rect = QRectF(left + cell.col * step, top + cell.row * step,
                          step, step).adjusted(gap, gap, -gap, -gap)
            painter.fillRect(rect, dark)
            lit = QColor(*(int(v) for v in rgb))
            lit.setAlphaF(float(level))
            painter.fillRect(rect, lit)
