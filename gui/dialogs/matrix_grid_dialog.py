"""The matrix grid of a group: see it, check it, correct its rows.

docs/matrix-plan.md. The grid comes from the stage plan
(utils/matrix_grid.py); the drawing shows it as the audience sees it. The
dialog works on a copy: ``result_matrix()`` is what the group gets on OK.
"""

from copy import deepcopy
from typing import List, Optional, Set

from PyQt6.QtCore import QCoreApplication, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout,
                             QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                             QToolTip, QVBoxLayout, QWidget)

from config.models import FixtureGroup, MatrixGrid
from gui.dialog_buttons import dialog_buttons
from gui.group_palette import saved_group_color
from gui.theme_style import token_color
from gui.typography import mono_font
from utils.matrix_grid import Grid, build_grid, fixture_rows, rows_axis

_MARGIN = 12
_NUMBERS = 24           # the strip with the row numbers


def grid_size_text(grid: Grid) -> str:
    return QCoreApplication.translate(
        "MatrixGridDialog", "{0} rows x {1} columns · {2} cells").format(
            grid.rows, grid.cols, len(grid.cells))


class GridView(QWidget):
    """The cells of a grid. A click selects a fixture, Ctrl adds one, a
    double click takes the whole row."""

    selection_changed = pyqtSignal()

    def __init__(self, group: FixtureGroup, parent=None):
        super().__init__(parent)
        self._group = group
        self._grid = Grid(0, 0, (), ())
        self.selected: Set[int] = set()
        self.setMinimumSize(480, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

    def set_grid(self, grid: Grid) -> None:
        self._grid = grid
        self.update()

    def select(self, fixtures) -> None:
        self.selected = set(fixtures)
        self.update()
        self.selection_changed.emit()

    # -- places ----------------------------------------------------------------
    def _step(self) -> float:
        return min((self.width() - 2 * _MARGIN - _NUMBERS)
                   / max(self._grid.cols, 1),
                   (self.height() - 2 * _MARGIN) / max(self._grid.rows, 1),
                   48)

    def _cell_rect(self, row: int, col: int) -> QRectF:
        step = self._step()
        left = _NUMBERS + (self.width() - _NUMBERS
                           - step * self._grid.cols) / 2
        top = (self.height() - step * self._grid.rows) / 2
        return QRectF(left + col * step, top + row * step, step, step)

    def fixture_rect(self, fixture: int) -> QRectF:
        """Around all cells of the fixture."""
        rect = QRectF()
        for cell in self._grid.cells:
            if cell.fixture == fixture:
                rect = rect.united(self._cell_rect(cell.row, cell.col))
        return rect

    def fixture_at(self, pos) -> Optional[int]:
        return next((c.fixture for c in self._grid.cells
                     if self._cell_rect(c.row, c.col).contains(QPointF(pos))),
                    None)

    # -- painting ----------------------------------------------------------------
    def paintEvent(self, event):    # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), token_color("panel"))
        color = QColor(saved_group_color(self._group)
                       or token_color("text_secondary"))
        inset = max(1.0, self._step() * 0.12)
        for cell in self._grid.cells:
            painter.fillRect(
                self._cell_rect(cell.row, cell.col).adjusted(
                    inset, inset, -inset, -inset), color)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        rects = {}
        for index in range(len(self._group.fixtures)):
            rects[index] = self.fixture_rect(index)
            painter.setPen(QPen(token_color("border"), 1))
            painter.drawRect(rects[index])
        painter.setPen(QPen(token_color("accent"), 2))
        for index in self.selected & rects.keys():
            painter.drawRect(rects[index])

        painter.setPen(token_color("text_secondary"))
        painter.setFont(mono_font(8))
        for row, rect in self._bands(rects).items():
            painter.drawText(
                QRectF(_MARGIN, rect.top(), _NUMBERS, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                str(row + 1))

    def _bands(self, rects) -> dict:
        bands = {}
        for index, row in enumerate(self._grid.fixture_rows):
            bands[row] = bands.get(row, QRectF()).united(rects[index])
        return bands

    # -- mouse -------------------------------------------------------------------
    def mousePressEvent(self, event):    # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hit = self.fixture_at(event.position())
        adds = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if hit is None:
            if not adds:
                self.select(())
        else:
            self.select(self.selected ^ {hit} if adds else {hit})

    def mouseDoubleClickEvent(self, event):    # noqa: N802
        hit = self.fixture_at(event.position())
        if hit is not None:
            rows = self._grid.fixture_rows
            self.select(i for i, row in enumerate(rows) if row == rows[hit])

    def mouseMoveEvent(self, event):    # noqa: N802
        hit = self.fixture_at(event.position())
        if hit is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(event.globalPosition().toPoint(),
                              self._group.fixtures[hit].name, self)


class MatrixGridDialog(QDialog):
    def __init__(self, config, group: FixtureGroup, parent=None):
        super().__init__(parent)
        self._config = config
        self._group = group
        self.matrix = deepcopy(group.matrix) or MatrixGrid()
        self.setWindowTitle(QCoreApplication.translate(
            "MatrixGridDialog", "Matrix Grid · {0}").format(group.name))

        layout = QVBoxLayout(self)
        intro = QLabel(QCoreApplication.translate(
            "MatrixGridDialog",
            "The group as one surface, seen from the audience."))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.use_check = QCheckBox(QCoreApplication.translate(
            "MatrixGridDialog", "Use this group as a matrix"))
        self.use_check.setChecked(True)
        self.use_check.toggled.connect(self._refresh)
        layout.addWidget(self.use_check)

        form = QFormLayout()
        self.axis_combo = QComboBox()
        for text, key in (
                (QCoreApplication.translate(
                    "MatrixGridDialog", "Automatic"), "auto"),
                (QCoreApplication.translate(
                    "MatrixGridDialog", "Height"), "height"),
                (QCoreApplication.translate(
                    "MatrixGridDialog", "Depth on stage"), "depth")):
            self.axis_combo.addItem(text, key)
        self.axis_combo.setCurrentIndex(
            max(0, self.axis_combo.findData(self.matrix.rows_from)))
        self.axis_combo.currentIndexChanged.connect(self._on_axis)
        form.addRow(QCoreApplication.translate(
            "MatrixGridDialog", "Rows from:"), self.axis_combo)
        layout.addLayout(form)

        self.view = GridView(group, self)
        self.view.selection_changed.connect(self._refresh_buttons)
        layout.addWidget(self.view, 1)

        self.size_label = QLabel()
        layout.addWidget(self.size_label)

        row = QHBoxLayout()
        self.up_btn = QPushButton(QCoreApplication.translate(
            "MatrixGridDialog", "Row up"))
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = QPushButton(QCoreApplication.translate(
            "MatrixGridDialog", "Row down"))
        self.down_btn.clicked.connect(lambda: self._move(1))
        self.reset_btn = QPushButton(QCoreApplication.translate(
            "MatrixGridDialog", "Reset rows"))
        self.reset_btn.clicked.connect(self._reset)
        for button in (self.up_btn, self.down_btn, self.reset_btn):
            button.setAutoDefault(False)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)

        layout.addWidget(dialog_buttons(self))
        self.resize(720, 480)
        self._refresh()

    def result_matrix(self) -> Optional[MatrixGrid]:
        """What the group gets: None when it is no matrix."""
        return self.matrix if self.use_check.isChecked() else None

    # -- edits -----------------------------------------------------------------
    def _on_axis(self, _index: int) -> None:
        self.matrix = MatrixGrid(rows_from=self.axis_combo.currentData())
        self._refresh()

    def _reset(self) -> None:
        self.matrix.rows = {}
        self._refresh()

    def _move(self, step: int) -> None:
        """The selected fixtures one row up or down. Past the edge they
        make a new row; an edge row nobody is in any more goes away."""
        rows: List[int] = fixture_rows(self._config, self._group, self.matrix)
        for index in self.view.selected:
            rows[index] += step
        top = min(rows)
        # Fixtures of one name move together: rows are kept by name.
        self.matrix.rows = {
            fixture.name: rows[index] - top
            for index, fixture in enumerate(self._group.fixtures)}
        for index in self.view.selected:
            self.matrix.rows[self._group.fixtures[index].name] = (
                rows[index] - top)
        self._refresh()

    # -- showing ---------------------------------------------------------------
    def _refresh(self, *_args) -> None:
        grid = build_grid(self._config, self._group, self.matrix)
        self.view.set_grid(grid)
        text = grid_size_text(grid)
        if self.matrix.rows:
            text += QCoreApplication.translate(
                "MatrixGridDialog", " · rows set by hand")
        elif self.matrix.rows_from == "auto":
            text += (QCoreApplication.translate(
                         "MatrixGridDialog", " · rows from the depth")
                     if rows_axis(self._config, self._group, self.matrix)
                     == "depth" else QCoreApplication.translate(
                         "MatrixGridDialog", " · rows from the height"))
        self.size_label.setText(text)
        used = self.use_check.isChecked()
        for widget in (self.axis_combo, self.view, self.size_label):
            widget.setEnabled(used)
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        used = self.use_check.isChecked()
        self.up_btn.setEnabled(used and bool(self.view.selected))
        self.down_btn.setEnabled(used and bool(self.view.selected))
        self.reset_btn.setEnabled(used and bool(self.matrix.rows))
