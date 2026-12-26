"""ElementPanel: the page of the Stage panel for the selected trusses, risers,
amps and other elements.

It has no rules of its own: a typed place goes through gui/stage_arrange.py,
everything else through the actions of the plan (gui/StageView.py) that the
menus use, with the size in the words of the size dialog. So lamps go along
with their truss, and the same is said about it.

A number typed for several is for each of them. What they do not have in
common shows "-", what not all of them have is not there."""

from PyQt6.QtCore import QCoreApplication, Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QVBoxLayout, QWidget)

from gui.dialogs.element_size_dialog import is_even, size_with, size_words
from gui.fixture_numbering import double_note
from gui.stage_arrange import set_place
from gui.typography import MicroLabel, mono_font
from gui.widgets.place_field import PlaceField
from gui.widgets.stat_tile import stat_tile
from utils.fixture_numbers import lamps_in_order
from utils.stage_element_catalog import (
    HIGHEST_TRUSS_M, LOWEST_TOP_M, is_tower, is_truss)

#: So many lamps of a truss are listed before the list scrolls.
ROWS = 10
#: A number such as -12.50 with the arrows.
FIELD_WIDTH = 72


class _NameField(QLineEdit):
    """Esc takes the typing back."""

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.isModified():
            self.undo_typing()
            event.accept()
            return
        super().keyPressEvent(event)

    def show_name(self, name: str) -> None:
        self._name = name
        if not (self.hasFocus() and self.isModified()) \
                and self.text() != name:
            self.setText(name)

    def undo_typing(self) -> None:
        self.setText(self._name)


class ElementPanel(QWidget):
    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.view = view
        self._shown = ()            # the ids of the elements that are shown
        self._arms_for = None       # those the user ticked "different" for
        self._naming = False
        self._lamps, self._rows = [], None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.name_field = _NameField()
        self.name_field.setToolTip(QCoreApplication.translate(
            "ElementPanel", "A truss and the layer made for it are renamed "
            "together"))
        self.name_field.editingFinished.connect(self._set_name)
        layout.addLayout(self._row(QCoreApplication.translate(
            "ElementPanel", "Name"), self.name_field))

        self.x_field, self.y_field = PlaceField(), PlaceField()
        self.x_field.setToolTip(QCoreApplication.translate(
            "ElementPanel", "Metres from the centre to the middle of the "
            "element, negative to the left"))
        self.y_field.setToolTip(QCoreApplication.translate(
            "ElementPanel", "Metres from the centre to the middle of the "
            "element, negative to the audience"))
        self.height_field = PlaceField(lowest=0.0, highest=HIGHEST_TRUSS_M,
                                 step=0.5, short=True)
        self.angle_field = PlaceField(lowest=-360.0, highest=360.0, step=1.0,
                                short=True)
        self.angle_field.setToolTip(QCoreApplication.translate(
            "ElementPanel", "Degrees, clockwise on the plan. The fixtures on "
            "a truss turn with it"))
        tile_x, _ = stat_tile(QCoreApplication.translate(
            "ElementPanel", "X / m"), self.x_field)
        tile_y, _ = stat_tile(QCoreApplication.translate(
            "ElementPanel", "Y / m"), self.y_field)
        self._height_tile, _ = stat_tile("", self.height_field)
        tile_angle, _ = stat_tile(QCoreApplication.translate(
            "ElementPanel", "Angle / °"), self.angle_field)
        layout.addLayout(self._tiles(
            tile_x, tile_y, self._height_tile, tile_angle))

        self.width_field, self.depth_field = (PlaceField(
            lowest=0.1, highest=100.0, step=0.5, short=True)
            for _ in range(2))
        self._width_tile, _ = stat_tile("", self.width_field)
        self._depth_tile, _ = stat_tile("", self.depth_field)
        layout.addLayout(self._tiles(self._width_tile, self._depth_tile))
        self.arms_differ = QCheckBox(QCoreApplication.translate(
            "ElementSizeDialog", "Arms of different length"))
        self.arms_differ.clicked.connect(self._set_arms)
        layout.addWidget(self.arms_differ)
        self.note = self._hint(layout)

        self.layers = QComboBox()
        self.layers.setFont(mono_font(9))
        self.layers.setProperty("role", "accent-field")
        self.layers.setToolTip(QCoreApplication.translate(
            "ElementPanel", "The fixtures on a truss go along. All heights "
            "stay"))
        self.layers.activated.connect(self._set_layer)
        layout.addLayout(self._row(QCoreApplication.translate(
            "ElementPanel", "Layer"), self.layers))

        self._lamps_caption = MicroLabel("", point_size=8, tracking_em=0.12)
        layout.addWidget(self._lamps_caption)
        self.lamps = QListWidget()
        self.lamps.setFont(mono_font(9))
        self.lamps.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.lamps.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lamps.setToolTip(QCoreApplication.translate(
            "ElementPanel", "Click a fixture to select it"))
        self.lamps.itemClicked.connect(self._select_lamp)
        self.lamps.itemActivated.connect(self._select_lamp)
        layout.addWidget(self.lamps)
        self.number_note = self._hint(layout)

        for field in self.fields:
            # A field asks for the room of -1000.00: four are too wide.
            field.setMinimumWidth(FIELD_WIDTH)
        for axis, field in (("x", self.x_field), ("y", self.y_field)):
            field.valueChanged.connect(
                lambda metres, axis=axis: self._do(lambda items: set_place(
                    self.view, items, axis, metres)))
        self.height_field.valueChanged.connect(lambda metres: self._do(
            lambda items: self.view.raise_trusses(items, metres, "height")))
        self.angle_field.valueChanged.connect(lambda degrees: self._do(
            lambda items: self.view.turn_elements_to(
                items, degrees, "angle")))
        for side, field in (("width", self.width_field),
                            ("depth", self.depth_field)):
            field.valueChanged.connect(
                lambda metres, side=side: self._resize(**{side: metres}))

    # -- building --------------------------------------------------------

    @staticmethod
    def _row(caption, field) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(MicroLabel(caption, point_size=8, tracking_em=0.12))
        row.addWidget(field, 1)
        return row

    @staticmethod
    def _tiles(*tiles) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        for tile in tiles:
            row.addWidget(tile, 1)
        return row

    @staticmethod
    def _hint(layout) -> QLabel:
        hint = QLabel("")
        hint.setProperty("role", "hint-info")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        return hint

    # -- showing ---------------------------------------------------------

    @property
    def fields(self) -> tuple:
        return (self.x_field, self.y_field, self.height_field,
                self.angle_field, self.width_field,
                self.depth_field)

    def show_layers(self, layers) -> None:
        """The stage layers of the project, the lowest first."""
        self.layers.clear()
        self.layers.addItem(QCoreApplication.translate(
            "ElementPanel", "No layer"), "")
        for layer in layers:
            self.layers.addItem(f"{layer.name} · {layer.z_height:g} m",
                                layer.name)
        self.refresh()

    def take_typed(self) -> None:
        """What was typed without Enter counts now."""
        for field in self.fields:
            field.interpretText()
        self._set_name()

    def refresh(self) -> None:
        """Show the selected elements as they are now, but not over
        something that is being typed for them."""
        items = self.view.selected_elements()
        elements = [item.element for item in items]
        shown = tuple(map(id, elements))
        if shown != self._shown:
            self._shown, self._arms_for = shown, None
            for field in self.fields:
                field.drop_typing()
            self.name_field.setModified(False)
        one = elements[0] if len(elements) == 1 else None
        self.name_field.setEnabled(one is not None)
        self.name_field.show_name(one.label if one is not None else "")
        self.name_field.setPlaceholderText("-" if len(elements) > 1 else "")

        places = [self.view.pixels_to_meters(item.x(), item.y())
                  for item in items]
        self.x_field.show_places([x for x, _y in places])
        self.y_field.show_places([y for _x, y in places])
        self.angle_field.show_places([
            round(element.rotation, 2) % 360 for element in elements])
        self._show_height(elements)
        self._show_size(elements)

        layers = {element.layer for element in elements}
        self.layers.setEnabled(self.layers.count() > 1)
        self.layers.setCurrentIndex(
            self.layers.findData(layers.pop()) if len(layers) == 1 else -1)
        self._show_lamps(one if one and is_truss(one.kind) else None)

    def _show_height(self, elements) -> None:
        high = bool(elements) and all(is_truss(e.kind) for e in elements)
        self._height_tile.setVisible(high)
        towers = any(is_tower(e.kind) for e in elements)
        self.height_field.set_lowest(LOWEST_TOP_M if towers else 0.0)
        self._height_tile.caption.setText(self._in_metres(
            size_words("truss-tower")[2]))
        self.height_field.setToolTip(
            QCoreApplication.translate(
                "ElementSizeDialog",
                "The top of the tower. Fixtures on it hang between the floor "
                "and there, each at its own height") if towers
            else QCoreApplication.translate(
                "ElementPanel",
                "The fixtures that hang on the truss go along"))
        self.height_field.show_places(
            [e.z_height for e in elements] if high else [])

    def _show_size(self, elements) -> None:
        """The words are those of the kind: none for several kinds."""
        kinds = {e.kind for e in elements}
        if len({size_words(kind) for kind in kinds}) == 1:
            width, depth, _height = size_words(next(iter(kinds)))
        else:
            width = depth = None
        corner = kinds == {"truss-corner"}
        differ = not all(map(is_even, elements)) \
            or self._arms_for == self._shown
        self.arms_differ.setVisible(corner)
        self.arms_differ.setChecked(corner and differ)
        self.depth_field.setEnabled(not corner or differ)
        for tile, field, word, sizes in (
                (self._width_tile, self.width_field, width,
                 [e.width for e in elements]),
                (self._depth_tile, self.depth_field, depth,
                 [e.depth for e in elements])):
            tile.setVisible(word is not None)
            tile.caption.setText(self._in_metres(word or ""))
            field.show_places(sizes if word is not None else [])

        # A single size does not get as wide as the whole panel.
        policy = self._depth_tile.sizePolicy()
        policy.setRetainSizeWhenHidden(width is not None)
        self._depth_tile.setSizePolicy(policy)

        uneven = next((e for e in elements if not is_even(e)), None)
        text = ""
        if uneven is not None and kinds == {"truss-circle"}:
            text = QCoreApplication.translate(
                "ElementPanel", "This circle is an oval of {0:g} x {1:g} m. "
                "Another diameter makes it round.")
        elif uneven is not None and kinds == {"truss-tower"}:
            text = QCoreApplication.translate(
                "ElementPanel", "The profile of this tower is {0:g} x {1:g} "
                "m. Another one makes it square.")
        self.note.setText(text and text.format(uneven.width, uneven.depth))
        self.note.setVisible(bool(text))

    @staticmethod
    def _in_metres(word: str) -> str:
        """A caption of the size dialog as that of a tile."""
        return word.rstrip(":") + " / m"

    def _show_lamps(self, truss) -> None:
        """The lamps on a truss in the order of their numbers. One that is
        hidden or locked cannot be selected and is grey."""
        self._lamps_caption.setVisible(truss is not None)
        self.lamps.setVisible(truss is not None)
        self.number_note.setVisible(False)
        if truss is None:
            self._lamps, self._rows = [], None
            return
        self._lamps = lamps_in_order(self.view.config, truss)
        free = {id(item.fixture) for item in self.view.lamps_on(truss)
                if item.isVisible() and not item.out_of_reach}
        rows = [(lamp.name if lamp.number is None
                 else f"{lamp.number} · {lamp.name}", id(lamp) in free)
                for lamp in self._lamps]
        if rows != self._rows:
            self._rows = rows
            self.lamps.clear()
            for text, enabled in rows:
                row = QListWidgetItem(text, self.lamps)
                if not enabled:
                    row.setFlags(Qt.ItemFlag.NoItemFlags)
            high = max(self.lamps.sizeHintForRow(0), 1)
            self.lamps.setFixedHeight(
                high * min(len(rows), ROWS) + 2 * self.lamps.frameWidth() + 2)
        self._lamps_caption.setText(
            QCoreApplication.translate(
                "ElementPanel", "Fixtures on it: {0}").format(len(rows)))
        self.lamps.setVisible(bool(rows))
        text = double_note(self.view.config, self._lamps)
        self.number_note.setText(text)
        self.number_note.setVisible(bool(text))

    # -- changing --------------------------------------------------------

    def _do(self, act) -> None:
        """A number was typed or stepped for the selected elements."""
        items = self.view.selected_elements()
        if items:
            act(items)
        # The rules may have made another number of it.
        QTimer.singleShot(0, self.refresh)

    def _resize(self, **typed) -> None:
        differ = self.arms_differ.isChecked()
        self._do(lambda items: self.view.resize_elements(
            items, lambda element: size_with(
                element, **typed, arms_differ=differ),
            next(iter(typed), None)))

    def _set_arms(self, differ: bool) -> None:
        """The tick alone changes nothing; without it both arms are as long
        as the first."""
        self._arms_for = self._shown if differ else None
        if differ:
            self.refresh()
        else:
            self._resize()

    def _set_name(self) -> None:
        items = self.view.selected_elements()
        if self._naming or len(items) != 1 or not self.name_field.isModified():
            return
        self._naming = True     # a message takes the focus: once is enough
        try:
            self.view.rename_stage_element(items[0], self.name_field.text())
        finally:
            self._naming = False
            self.name_field.setModified(False)
        self.refresh()

    def _set_layer(self, index: int) -> None:
        name = self.layers.itemData(index) or ""
        self._do(lambda items: self.view.set_layer_of_elements(items, name))

    def _select_lamp(self, row) -> None:
        lamp = self._lamps[self.lamps.row(row)]
        self.view.setFocus()    # this page goes, and the focus with it
        self.view.select_models([lamp])
