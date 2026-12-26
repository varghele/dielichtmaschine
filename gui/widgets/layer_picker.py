"""The stage layers in one drop-down, for the action strip of the Stage tab.

Closed it names the layer that is edited, or ALL, and says when layers are
hidden. Its width is fixed: neither many layers nor long names make the
window wider. Open it lists the layers, each with an eye that hides or shows
it, and below them + LAYER and DEFINE... The list stays open while eyes are
clicked.

The widget shows what ``show_layers`` gives it and tells what the user
wants; the tab does it (gui/tabs/stage_tab.py).
"""

from PyQt6.QtCore import (QCoreApplication, QPoint, QRect, QSize, Qt,
                          pyqtSignal)
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QListWidget,
                             QListWidgetItem, QPushButton,
                             QStyledItemDelegate, QStyle, QVBoxLayout,
                             QWidget)

from gui.icons import line_icon
from gui.theme_style import active_theme_name, active_tokens, token_color
from gui.typography import mono_font

#: The closed drop-down, and the least width of the open one.
WIDTH = 240
#: The open one is as wide as its names, up to this.
MOST_WIDTH = 420
ROW_HEIGHT = 28
#: More layers than this scroll.
MOST_ROWS = 14
#: The place of the eye at the left of a row, all of it can be clicked.
EYE_WIDTH = 36
ICON = 16

LAYER = Qt.ItemDataRole.UserRole


def height_text(layer) -> str:
    return f"{layer.z_height:g} m"


class _Icons:
    """The line icons in the colours they are drawn in, each made once."""

    def __init__(self):
        self._made = {}

    def draw(self, painter, name, token, rect) -> None:
        key = name, token, active_theme_name()
        if key not in self._made:
            self._made[key] = line_icon(name, active_tokens()[token])
        self._made[key].paint(painter, rect)


class _Row(QStyledItemDelegate):
    """One layer: its eye, name and height. The active one has the accent
    bar and tint, a hidden one is struck out."""

    def __init__(self, parent):
        super().__init__(parent)
        self._icons = _Icons()

    def sizeHint(self, option, index):  # noqa: N802 (Qt API)
        return QSize(0, ROW_HEIGHT)

    def paint(self, painter, option, index):
        layer, active = index.data(LAYER)
        rect = option.rect
        painter.save()
        if active:
            painter.fillRect(rect, token_color("accent", 36))
            painter.fillRect(QRect(rect.topLeft(), QSize(3, rect.height())),
                             token_color("accent"))
        if option.state & QStyle.StateFlag.State_Selected:
            # A veil, so that the active row stays the active one below it.
            painter.fillRect(rect, token_color("text", 26))
        hidden = layer is not None and not layer.visible
        if layer is not None:
            self._icons.draw(
                painter, "eye-off" if hidden else "eye",
                "text_disabled" if hidden else "text_secondary",
                QRect(rect.x() + (EYE_WIDTH - ICON) // 2 + 1,
                      rect.y() + (rect.height() - ICON) // 2, ICON, ICON))
        font = option.font
        font.setStrikeOut(hidden)
        font.setBold(active)
        painter.setFont(font)
        room = rect.adjusted(EYE_WIDTH, 0, -12, 0)
        if layer is not None:
            height = height_text(layer)
            painter.setPen(token_color(
                "text_disabled" if hidden else "text_secondary"))
            painter.drawText(room, int(Qt.AlignmentFlag.AlignRight
                                       | Qt.AlignmentFlag.AlignVCenter),
                             height)
            room.setRight(room.right() - 12
                          - painter.fontMetrics().horizontalAdvance(height))
        painter.setPen(token_color("text_disabled" if hidden else "text"))
        painter.drawText(room, int(Qt.AlignmentFlag.AlignLeft
                                   | Qt.AlignmentFlag.AlignVCenter),
                         painter.fontMetrics().elidedText(
                             index.data(), Qt.TextElideMode.ElideRight,
                             room.width()))
        painter.restore()


class _LayerList(QListWidget):
    """The rows of the open drop-down. The row under the mouse is the
    current one, as in a menu."""

    chosen = pyqtSignal(object)         # the name of a layer, None for ALL
    eye_clicked = pyqtSignal(str)
    menu_requested = pyqtSignal(str, QPoint)
    left_below = pyqtSignal()           # arrow down on the last row

    def __init__(self, parent):
        super().__init__(parent)
        self._pressed = None
        self.setItemDelegate(_Row(self))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(ROW_HEIGHT)

    def name_of(self, item):
        layer = item.data(LAYER)[0]
        return layer.name if layer is not None else None

    def _spot(self, point):
        """The item at a point and whether that is its eye."""
        item = self.itemAt(point)
        return item, (item is not None and self.name_of(item) is not None
                      and point.x() < EYE_WIDTH)

    def mousePressEvent(self, event):  # noqa: N802 (Qt API)
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._spot(event.position().toPoint())
        event.accept()

    def mouseDoubleClickEvent(self, event):  # noqa: N802 (Qt API)
        self.mousePressEvent(event)     # two clicks on an eye are two

    def mouseMoveEvent(self, event):  # noqa: N802 (Qt API)
        item = self.itemAt(event.position().toPoint())
        if item is not None:
            self.setCurrentItem(item)

    def mouseReleaseEvent(self, event):  # noqa: N802 (Qt API)
        spot = self._spot(event.position().toPoint())
        pressed, self._pressed = self._pressed, None
        event.accept()
        if (event.button() != Qt.MouseButton.LeftButton or spot[0] is None
                or spot != pressed):
            return
        name = self.name_of(spot[0])
        if spot[1]:
            self.eye_clicked.emit(name)
        else:
            self.chosen.emit(name)

    def contextMenuEvent(self, event):  # noqa: N802 (Qt API)
        by_key = event.reason() == event.Reason.Keyboard
        item = self.currentItem() if by_key else self.itemAt(event.pos())
        if item is None or self.name_of(item) is None:
            return
        self.setCurrentItem(item)
        self.menu_requested.emit(
            self.name_of(item),
            self.viewport().mapToGlobal(self.visualItemRect(item).center())
            if by_key else event.globalPos())

    def keyPressEvent(self, event):  # noqa: N802 (Qt API)
        item, key = self.currentItem(), event.key()
        if item is not None and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.chosen.emit(self.name_of(item))
        elif item is not None and key == Qt.Key.Key_Space:
            if self.name_of(item) is not None:
                self.eye_clicked.emit(self.name_of(item))
        elif key == Qt.Key.Key_Down and self.currentRow() == self.count() - 1:
            self.left_below.emit()
        else:
            super().keyPressEvent(event)


class _Popup(QFrame):
    """The open drop-down. A click beside it closes it, on its button too:
    without this the same click would open it again."""

    def __init__(self, button):
        super().__init__(button, Qt.WindowType.Popup)
        self._button = button
        self.setObjectName("LayerPopup")

    def mousePressEvent(self, event):  # noqa: N802 (Qt API)
        point = self._button.mapFromGlobal(event.globalPosition().toPoint())
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay,
                          self._button.rect().contains(point))
        super().mousePressEvent(event)


class LayerPicker(QPushButton):
    layer_chosen = pyqtSignal(object)   # the name of a layer, None for ALL
    eye_clicked = pyqtSignal(str)
    menu_requested = pyqtSignal(str, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layers, self._active = [], None
        self._icons = _Icons()
        self.setProperty("role", "output-select")
        self.setCheckable(True)
        self.setFont(mono_font(8))      # the size; the family is the theme's
        self.setFixedWidth(WIDTH)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.popup = _Popup(self)
        self.layer_list = _LayerList(self.popup)
        self.add_button = self._foot_button(
            QCoreApplication.translate("LayerPicker", "+ LAYER"),
            QCoreApplication.translate(
                "LayerPicker", "Add a stage layer (named Z-plane)"))
        self.define_button = self._foot_button(
            QCoreApplication.translate("LayerPicker", "DEFINE..."),
            QCoreApplication.translate(
                "LayerPicker",
                "Rename the active layer or move it to another height"))
        self.define_button.setProperty("divider", "true")
        foot = QWidget()
        foot.setObjectName("LayerPopupFoot")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(foot)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(0)
        row.addWidget(self.add_button, 1)
        row.addWidget(self.define_button, 1)
        column = QVBoxLayout(self.popup)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.layer_list, 1)
        column.addWidget(foot)

        self.clicked.connect(self.open)
        self.layer_list.left_below.connect(self.add_button.setFocus)
        self.layer_list.chosen.connect(self._choose)
        self.layer_list.eye_clicked.connect(self.eye_clicked)
        self.layer_list.menu_requested.connect(self.menu_requested)

    def _foot_button(self, text, tip) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("role", "segment")
        button.setFont(mono_font(8))
        button.setToolTip(tip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAutoDefault(True)     # Enter presses it, not only Space
        # First of what a click does: a dialog may follow.
        button.clicked.connect(self.popup.hide)
        return button

    # -- what is shown ------------------------------------------------------

    def show_layers(self, layers, active) -> None:
        """The layers in the order to list them, and the name of the active
        one or None. Also while the list is open."""
        self._layers = list(layers)
        self._active = next(
            (layer for layer in self._layers if layer.name == active), None)
        self.define_button.setEnabled(self._active is not None)
        self.setChecked(self._active is not None)
        self._fill()
        name, tip = self._all(), QCoreApplication.translate(
            "LayerPicker", "All layers can be edited.")
        if self._active is not None:
            name = f"{active} · {height_text(self._active)}"
            tip = QCoreApplication.translate(
                "LayerPicker",
                "Only this layer can be edited, the others are dimmed and "
                "locked.")
        lines = [name, tip]
        if self.hidden_count():
            lines.append(QCoreApplication.translate(
                "LayerPicker", "Hidden layers: {0}").format(
                    self.hidden_count()))
        self.setToolTip("\n".join(lines))
        self.setAccessibleName(name)
        self.update()

    def hidden_count(self) -> int:
        return sum(not layer.visible for layer in self._layers)

    @staticmethod
    def _all() -> str:
        return QCoreApplication.translate("LayerPicker", "ALL")

    def _fill(self) -> None:
        rows, bar = self.layer_list, self.layer_list.verticalScrollBar()
        row, scrolled = rows.currentRow(), bar.value()
        rows.clear()
        for layer in [None, *self._layers]:
            item = QListWidgetItem(
                self._all() if layer is None else layer.name)
            item.setData(LAYER, (layer, layer is self._active))
            if layer is not None:
                item.setToolTip(f"{layer.name} · {height_text(layer)}" + (
                    "" if layer.visible else "\n" + QCoreApplication.translate(
                        "LayerPicker", "Hidden, its DMX goes on.")))
            rows.addItem(item)
        rows.setCurrentRow(min(row, rows.count() - 1))
        bar.setValue(scrolled)

    def closed_text(self) -> tuple:
        """What the closed drop-down shows: the name, with "…" where it does
        not fit, the height or "", and how many layers are hidden or ""."""
        hidden = str(self.hidden_count() or "")
        if self._active is None:
            return self._all(), "", hidden
        height = " · " + height_text(self._active)
        width = self.fontMetrics().horizontalAdvance
        room = (WIDTH - 10 - 28 - width(height)
                - (ICON + 4 + width(hidden) + 10 if hidden else 0))
        return self.fontMetrics().elidedText(
            self._active.name, Qt.TextElideMode.ElideRight,
            room), height, hidden

    def paintEvent(self, event):  # noqa: N802 (Qt API)
        super().paintEvent(event)       # without a text: only the frame
        tokens = active_tokens()
        ink = tokens["on_accent" if self.isDown() else
                     "accent_line" if self.isChecked() else "text"]
        icon_ink = "on_accent" if self.isDown() else "text_secondary"
        painter = QPainter(self)
        painter.setPen(QColor(ink))
        middle, box = (self.height() - ICON) // 2, self.rect()
        name, height, hidden = self.closed_text()
        left = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        painter.drawText(box.adjusted(10, 0, 0, 0), left, name + height)
        self._icons.draw(painter, "chevron-down", icon_ink, QRect(
            box.right() - 7 - ICON, middle, ICON, ICON))
        if hidden:
            count = self.fontMetrics().horizontalAdvance(hidden)
            x = box.right() - 7 - ICON - 6 - count
            painter.setPen(QColor(tokens[icon_ink]))
            painter.drawText(QRect(x, 0, count + 1, box.height()), left,
                             hidden)
            self._icons.draw(painter, "eye-off", icon_ink, QRect(
                x - 4 - ICON, middle, ICON, ICON))

    # -- opening and choosing -----------------------------------------------

    def open(self) -> None:
        """The list below the button, or above it when more of it fits
        there."""
        self.setChecked(self._active is not None)   # the click turned it
        rows, screen = self.layer_list, self.screen().availableGeometry()
        self.popup.ensurePolished()
        rows.setCurrentRow(self._layers.index(self._active) + 1
                           if self._active is not None else 0)
        button = QRect(self.mapToGlobal(QPoint(0, 0)), self.size())
        bold = rows.font()
        bold.setBold(True)
        metrics = type(self.fontMetrics())(bold)
        widest = max((metrics.horizontalAdvance(layer.name + "   " +
                                                height_text(layer))
                      for layer in self._layers), default=0)
        foot = self.popup.sizeHint().height() - rows.sizeHint().height()
        wanted = min(rows.count(), MOST_ROWS)
        below, above = ((room - 2 - foot) // ROW_HEIGHT for room in (
            screen.bottom() - button.bottom(), button.y() - screen.y()))
        upwards = below < min(wanted, above)
        shown = min(wanted, max(3, above if upwards else below))
        scrolls = shown < rows.count()
        width = min(MOST_WIDTH, max(WIDTH, widest + EYE_WIDTH + 24 + (
            rows.verticalScrollBar().sizeHint().width() if scrolls else 0)))
        rows.setFixedHeight(shown * ROW_HEIGHT + 2 * rows.frameWidth())
        self.popup.layout().activate()
        height = self.popup.sizeHint().height()
        self.popup.setGeometry(
            max(screen.x(), min(button.x(), screen.right() + 1 - width)),
            button.y() - 2 - height if upwards else button.bottom() + 3,
            width, height)
        # Before it opens: Qt gives the keys to the focus of a new popup.
        rows.setFocus(Qt.FocusReason.PopupFocusReason)
        self.popup.show()
        rows.scrollToItem(rows.currentItem())

    def _choose(self, name) -> None:
        self.popup.hide()
        self.layer_chosen.emit(name)

    def keyPressEvent(self, event):  # noqa: N802 (Qt API)
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up,
                           Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.open()
        else:
            super().keyPressEvent(event)
