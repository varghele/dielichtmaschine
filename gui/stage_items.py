from PyQt6.QtWidgets import QApplication, QGraphicsItem
from PyQt6.QtCore import QCoreApplication, QEvent, Qt, QRectF, QPointF
from PyQt6.QtGui import (
    QPen, QBrush, QColor, QPainter, QPainterPath, QFontMetrics, QTransform)
from functools import lru_cache
from math import atan2, cos, degrees, radians, sin

from utils.fixture_capabilities import chassis_from_legacy_type
from utils.orientation import (
    BAR_TYPES, PLAN_VERTICAL, plan_axes, plan_symbol_angle)
from gui.theme_style import active_tokens, token_color
from gui import truss_drawing
from gui.hidden_layers import strike_hidden
from gui.widgets import decimal_spin_box
from gui.widgets.fixture_icons import (
    ACCENT_LAMPS,
    ACCENT_PIXELS,
    STAGEPLOT_SYMBOL_BY_TYPE,
    paint_fixture_icon,
)


class _Geometry:
    """An attribute of a graphics item that its boundingRect reads.

    Setting it announces the change first. Announced afterwards, or not at
    all, the scene looks for the item where it is now, does not find the
    old entries, and keeps them after the item is deleted: the next click
    crashes the app (docs/qt-gotchas.md #10)."""

    def __set_name__(self, owner, name):
        self._slot = "_" + name

    def __get__(self, item, owner=None):
        return self if item is None else getattr(item, self._slot)

    def __set__(self, item, value):
        if getattr(item, self._slot, None) != value:
            item.prepareGeometryChange()
            setattr(item, self._slot, value)


#: How faint the things of the other layers are while one is active.
GHOST_OPACITY = 0.18
#: A lamp on no layer, while a layer with a truss is active: it can be hung
#: there, so it is not locked and stands out from those that are.
LOOSE_OPACITY = 0.5
#: Higher things are drawn over lower ones: elements, locked lamps, lamps on
#: no layer (see LOOSE_OPACITY), the others, marks. Within one kind of lamp
#: the height in metres is added.
ELEMENT_Z, LAMP_Z, LOOSE_Z, LOCKED_Z, MARK_Z = -1.0, 2e4, 1e4, 0.0, 1e6

#: The colours of the axes X, Y and Z of a lamp.
AXES = ("plan_axis_red", "plan_axis_green", "plan_axis_blue")


def _outline(rect: QRectF, angle: float = 0.0) -> QPainterPath:
    """The shape of an item: ``rect`` turned by ``angle`` degrees."""
    path = QPainterPath()
    path.addRect(rect)
    return QTransform().rotate(angle).map(path)


@lru_cache(maxsize=None)
def _small_font(size: int):
    """The font of the texts at a lamp, made once: a picture of the plan
    asks for it twice per lamp."""
    from gui.typography import mono_font
    return mono_font(size)


@lru_cache(maxsize=1024)
def _hook_place(reach: float, angle: float) -> tuple:
    """The middle of the hook sign: of the four points beside the front and
    the back of a symbol turned by ``angle`` the highest, the left one of
    two."""
    turn = QTransform().rotate(angle)
    return min((turn.map(x, y) for x in (-reach, reach)
                for y in (-reach, reach)),
               key=lambda corner: (round(corner[1]), corner[0]))


class _Draggable:
    """Moving with the mouse, one way for lamps, elements and marks.

    A press without the usual drag distance is a click and moves nothing.
    From there on the item keeps the distance to the mouse it was grabbed
    with, and with Snap to grid its centre goes from grid point to grid
    point. Everything else that is selected goes the same way with it
    (gui/stage_move.py)."""

    _grab = QPointF()   # from the mouse to the centre, at the press
    _dragging = False   # the drag distance is passed
    _step = None        # (view, undo list, its open step) while it is held

    def mousePressEvent(self, event):
        if not self.scene().views()[0].is_meant(self):
            event.ignore()      # Qt asks the next one below
            return
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._grab = self.pos() - event.scenePos()
            self._dragging = False
            if event.isAccepted():      # a locked item does not hold it
                view = self.scene().views()[0]
                things = [view.model_of(self)]
                things += [thing for thing in view.selected_models()
                           if thing is not things[0]]
                self._step = (view, view.rig_undo,
                              view.rig_undo.begin("move", things))

    def mouseMoveEvent(self, event):
        if getattr(self, "ghosted", False):
            # Locked under the mouse: this moves the item itself, so the
            # cleared ItemIsMovable flag does not stop it.
            event.ignore()
        elif event.buttons() & Qt.MouseButton.LeftButton:
            if self._is_drag(event):
                self.scene().views()[0].drag_to(
                    self, event.scenePos() + self._grab, _alt(event))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        """The end of a drag. A mere click neither docks nor undocks."""
        if event.button() == Qt.MouseButton.LeftButton \
                and self.scene().views()[0].drop(_alt(event)):
            event.accept()      # Qt would take it for a click when it is back
        else:
            super().mouseReleaseEvent(event)

    def sceneEvent(self, event):
        """The mouse lets go of the item, after the release and also when
        the item is taken away under it: the drag is one step."""
        if event.type() == QEvent.Type.UngrabMouse and self._step is not None:
            (view, undo, step), self._step = self._step, None
            view.forget_drag()
            if step is not None:
                undo.end(step)
        return super().sceneEvent(event)

    def _is_drag(self, event) -> bool:
        if not self._dragging:
            way = (event.screenPos()
                   - event.buttonDownScreenPos(Qt.MouseButton.LeftButton))
            self._dragging = (way.manhattanLength()
                              >= QApplication.startDragDistance())
        return self._dragging


def _alt(event) -> bool:
    return bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)


class FixtureItem(_Draggable, QGraphicsItem):
    # Class-level toggle for orientation-axis overlay (controlled by
    # stage_tab.py's "Show orientation axes" checkbox). When True every
    # FixtureItem draws its XYZ axes on top of the fixture symbol.
    show_orientation_axes = False

    WALL_MARK = 4       # px, the bar at the back of a wall mount
    HOOK = 9            # px, the sign of a lamp that hangs on a truss
    COUNT = 11          # px, the box for the number of lamps in one place

    #: How many lamps stand here (the number is drawn at the top one),
    #: whether the text here is that of another one, and whether the lamp is
    #: left out: dimmed ones that lie on each other would add up to a clear
    #: one. StageView.find_stacks sets them.
    here, covered, left_out = 1, False, False
    _bounds_of = _bounds = None

    #: How much larger than the lamp the number is drawn, so that it can be
    #: read on a small plan.
    count_scale = _Geometry()
    _count_scale = 1.0

    fixture_type = _Geometry()
    rotation_angle = _Geometry()
    pitch = _Geometry()
    roll = _Geometry()

    def __init__(self, fixture_name, fixture_type, channel_color, parent=None):
        super().__init__(parent)
        self.fixture_name = fixture_name
        # The config's Fixture this item shows (StageView sets it). Never
        # look it up by name: names change and need not be unique.
        self.fixture = None
        self.fixture_type = fixture_type
        self.channel_color = channel_color
        self.rotation_angle = 0  # Yaw rotation

        # Orientation fields (new)
        self.mounting = "hanging"  # "hanging", "standing", "wall_left", "wall_right", "wall_back", "wall_front"
        self.pitch = 0.0
        self.roll = 0.0
        self.orientation_uses_group_default = True
        self.z_uses_group_default = True  # Whether to use group's default_z_height
        self.layer = ""  # Stage layer assignment ("" = none)
        self.docked_to = ""  # element_id of the truss this hangs on
        # Active-layer editing: fixtures NOT on the active layer ghost to
        # a faint, locked reference (see StageView.set_active_layer).
        self.ghosted = False
        self.loose = False  # see set_dimmed
        self._preview = {}  # see set_preview

        self.z_height = 0

        # Enable dragging and mouse interaction
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)

        # Size of the fixture symbol
        self.size = 30

        # Text height
        self.text_height = 25  # Height reserved for text

    @property
    def z_height(self) -> float:
        return self._z_height

    @z_height.setter
    def z_height(self, metres: float) -> None:
        self._z_height = metres
        self._stack()

    def _stack(self) -> None:
        """Take the place in the drawing order that belongs to the height."""
        self.setZValue((LOCKED_Z if self.ghosted else
                        LOOSE_Z if self.loose else LAMP_Z)
                       + max(0.0, self._z_height))

    def boundingRect(self):
        # Qt asks for it several times per lamp and picture.
        key = (self.rotation_angle, self.pitch, self.roll, self.fixture_type,
               self.size, self.text_height, self.count_scale)
        if key != self._bounds_of:
            self._bounds_of, self._bounds = key, self._bounds_now()
        return self._bounds

    def _bounds_now(self):
        # Include the main fixture symbol plus text area (wider for long names)
        text_width = max(self.size * 3, 100)  # At least 100px wide for text

        # For bar-type fixtures, account for the rotated extent
        if self.fixture_type in BAR_TYPES:
            rotation_2d = self._paint_rotation()
            # Bar symbol dimensions: width = size*2; the vertical extent
            # covers the SVG bar body plus its beam tick (tick top sits
            # 0.583*size above center) and the selection ring.
            bar_half_width = self.size  # half of bar_width
            bar_half_height = max(self.size * 0.62,
                                  self.size / 2 + self.WALL_MARK)
            # Calculate the extent after rotation
            angle_rad = radians(rotation_2d)
            horizontal_extent = abs(bar_half_width * cos(angle_rad)) + abs(bar_half_height * sin(angle_rad))
            vertical_extent = abs(bar_half_width * sin(angle_rad)) + abs(bar_half_height * cos(angle_rad))
            # Use max of text width and fixture horizontal extent
            total_width = max(text_width, horizontal_extent * 2)
            total_height = vertical_extent + self.text_height + 3  # +3 for padding
            return QRectF(-total_width / 2, -vertical_extent, total_width,
                          total_height + vertical_extent).united(
                              self._signs_rect())

        # The symbol turns inside paint(), its corners reach further then.
        angle = radians(self._paint_rotation())
        half = ((self.size / 2 + self.WALL_MARK)
                * (abs(cos(angle)) + abs(sin(angle))))
        bottom = half + self.text_height
        return QRectF(-text_width / 2, -half, text_width,
                      half + bottom).united(self._signs_rect())

    def _symbol_rect(self):
        """The box of the symbol, before it is turned."""
        half_w = half_h = self.size / 2
        if self.fixture_type in BAR_TYPES:
            half_w, half_h = self.size, self.size * 0.62
        return QRectF(-half_w, -half_h, 2 * half_w, 2 * half_h)

    def _hook_rect(self):
        """Where the hook sign stands: upright on the edge of the symbol, so
        that it is nearer to its lamp than to the next one, and between the
        front and the sides. The front and the wall of a lamp are in the
        middle of the sides, and the place turns along."""
        # The body of a drawn symbol is smaller than its box.
        reach = self.size / (3 if self.fixture_type in STAGEPLOT_SYMBOL_BY_TYPE
                             else 2)
        x, y = _hook_place(reach, self._paint_rotation())
        return QRectF(x - self.HOOK / 2, y - self.HOOK / 2,
                      self.HOOK, self.HOOK)

    def _signs_rect(self):
        """Room for the hook, and for the number beside it."""
        return self._hook_rect().united(
            self._count_rect(10).adjusted(-1, -1, 1, 1))

    def _count_rect(self, count: int):
        """Where the number of lamps in this place stands: as high as the
        hook, on the other side of the symbol. When it is larger, it grows
        away from the symbol."""
        hook, size, larger = self._hook_rect(), self.COUNT, self.count_scale
        return QRectF(max(-hook.center().x() - size / 2, hook.right() + 1),
                      hook.center().y() + size / 2 - size * larger,
                      (size if count < 10 else size + 6) * larger,
                      size * larger)

    def _draw_count(self, painter, count: int):
        """A filled box with the number. Of dimmed lamps only its outline:
        through a dimmed box the number would not be seen."""
        place, larger = self._count_rect(count), self.count_scale
        painter.save()
        painter.translate(place.topLeft())
        painter.scale(larger, larger)
        rect = QRectF(QPointF(0, 0), place.size() / larger)
        ink = self._theme_text_color()
        if self.ghosted or self.loose:
            painter.setPen(QPen(ink, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            ink = self._view_color("stageFillColor", "stage_fallback_fill")
        painter.drawRect(rect)
        painter.setPen(ink)
        painter.setFont(_small_font(7))
        painter.drawText(rect.adjusted(-4, -4, 4, 4),
                         Qt.AlignmentFlag.AlignCenter, str(min(count, 99)))
        painter.restore()

    def _draw_hook(self, painter):
        """A lamp that hangs on a truss, also while it is dragged there: a
        hook, open to the left, that goes over the tube of the truss."""
        rect = self._hook_rect().adjusted(1, 1, -1, -1)
        bow = rect.width() * 0.8
        right = rect.center().x() + bow / 2
        hook = QPainterPath(QPointF(right, rect.bottom()))
        hook.arcTo(QRectF(right - bow, rect.top(), bow, bow), 0, 200)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # On a rim of the colour of the stage it stands out from the symbol.
        for color, width in ((self._view_color(
                "stageFillColor", "stage_fallback_fill"), 4),
                (self._theme_text_color(), 1.5)):
            painter.setPen(QPen(color, width, cap=Qt.PenCapStyle.RoundCap))
            painter.drawPath(hook)

    def shape(self):
        """What a click hits: the symbol, not the text below it. The text
        is up to two metres wide and would cover the neighbours."""
        return _outline(self._symbol_rect(), self._paint_rotation())

    def set_dimmed(self, ghosted: bool, loose: bool = False):
        """How the lamp looks and reacts while a stage layer is edited.

        Ghosted, on another layer: barely visible and locked. It stays on
        the plan as a reference, but can't be selected, dragged or edited.
        Loose, on no layer: half visible and not locked, so that it can be
        hung on the truss of the active layer."""
        if (ghosted, loose) == (self.ghosted, self.loose):
            return
        self.ghosted, self.loose = ghosted, loose
        self.setOpacity(GHOST_OPACITY if ghosted else
                        LOOSE_OPACITY if loose else 1.0)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not ghosted)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, not ghosted)
        if ghosted:
            self.setSelected(False)
        self._stack()
        self.update()

    def set_preview(self, changes: dict) -> None:
        """What the end of the drag will change, shown already now."""
        if changes != self._preview:
            self._preview = changes
            self.update()

    def shown(self, name):
        """A value as the plan shows it, during a drag the coming one."""
        return self._preview.get(name, getattr(self, name))

    def paint(self, painter, option, widget):
        if self.left_out:
            return
        painter.save()  # Save the current painter state

        # Apply rotation transformation
        painter.translate(0, 0)  # Translate to center point
        painter.rotate(self._paint_rotation())

        # Set smaller font size
        font = painter.font()
        font.setPointSize(8)
        painter.setFont(font)

        # Set up pens and brushes based on selection state
        if self.isSelected():
            painter.setPen(QPen(QColor(active_tokens()["plan_select_pen"]), 3))
            selected_color = QColor(self.channel_color)
            selected_color.setAlpha(160)
            painter.setBrush(QBrush(selected_color))
        else:
            painter.setPen(QPen(QColor(active_tokens()["plan_item_pen"]), 2))
            painter.setBrush(QBrush(QColor(self.channel_color)))

        # Draw the fixture icon. Mapped types render their North Star
        # stage-plot symbol (line art in the group color); unknown types
        # fall back to the chassis-keyed primitives, where the legacy
        # fixture_type string still drives the accent.
        chassis = chassis_from_legacy_type(self.fixture_type)
        if self.fixture_type == "PIXELBAR":
            accent = ACCENT_PIXELS
        elif self.fixture_type == "SUNSTRIP":
            accent = ACCENT_LAMPS
        else:
            accent = None
        used_symbol = paint_fixture_icon(
            painter, chassis, self.size, accent=accent,
            fixture_type=self.fixture_type,
        )
        if used_symbol and self.isSelected():
            # The line symbols have no filled body for the blue selection
            # pen to outline (the legacy primitives got that for free), so
            # draw an explicit selection ring around the symbol box.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._symbol_rect().adjusted(-2, -2, 2, 2))

        # Draw mounting indicator (colored dot/ring in center)
        self._draw_mounting_indicator(painter)

        # Reset transformation for rotation handle and text
        painter.restore()  # Restore the original painter state
        painter.save()

        # Draw orientation axes if enabled (single class-level toggle
        # — see show_orientation_axes for the rationale behind not
        # gating on selection).
        if FixtureItem.show_orientation_axes:
            self._draw_orientation_axes(painter)

        painter.restore()

        if self.shown("docked_to"):
            self._draw_hook(painter)
        if self.here > 1:
            self._draw_count(painter, self.here)
        if self.covered:
            return      # several names in one place cannot be read

        # Draw text (not rotated) - name and Z-height separately
        text_width = max(self.size * 3, 100)

        # Calculate the vertical offset for text based on fixture type and rotation
        # For bar-type fixtures, account for the rotated extent
        if self.fixture_type in BAR_TYPES:
            rotation_2d = self._paint_rotation()
            # Must match boundingRect's bar extents (symbol body + beam
            # tick + selection ring) so labels clear the artwork.
            bar_half_width = self.size  # half of bar_width
            bar_half_height = self.size * 0.62
            # Calculate the maximum vertical extent after rotation
            angle_rad = radians(rotation_2d)
            # The vertical extent is the max of the rotated corners
            vertical_extent = abs(bar_half_width * sin(angle_rad)) + abs(bar_half_height * cos(angle_rad))
            text_y_offset = vertical_extent + 3  # 3px padding
        else:
            text_y_offset = self.size / 2
            mark = self._wall_mark()
            if mark is not None:    # the bar of a wall in front is below
                text_y_offset = max(text_y_offset, QTransform().rotate(
                    self._paint_rotation()).mapRect(mark).bottom())

        # Draw fixture name (regular font). Text colour comes from
        # the parent StageView's ``fixtureTextColor`` qproperty, which
        # the active QSS theme drives via
        # ``StageView { qproperty-fixtureTextColor: #...; }`` —
        # hardcoding black left the labels invisible on the dark-mode
        # stage fill.
        text_color = self._theme_text_color()

        # North Star stage plan labels: small mono name, and the Z/layer
        # readout one step quieter (secondary label color, not bold - the
        # old bold Z line dominated the whole plot).
        painter.setFont(_small_font(7))
        painter.setPen(QPen(text_color))

        name_rect = QRectF(-text_width / 2, text_y_offset, text_width, 12)
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignCenter, self.fixture_name)

        painter.setFont(_small_font(6))
        painter.setPen(QPen(self._theme_label_color()))

        z_rect = QRectF(-text_width / 2, text_y_offset + 11, text_width, 12)
        z_label = f"Z {self.shown('z_height'):.1f}m"
        if self.shown("layer"):
            z_label += f" · {self.shown('layer')}"
        painter.drawText(z_rect, Qt.AlignmentFlag.AlignCenter, z_label)

    def wheelEvent(self, event):
        """Shift and wheel set the height; the view does it
        (StageView.wheelEvent), for the lamp that is meant."""
        event.ignore()

    def _wall_mark(self):
        """The bar on the wall side of a wall mount, before it is turned,
        or None: behind the lamp, whose front is the top of a bar symbol
        and the right of all others."""
        if self.mounting not in (
                "wall_left", "wall_right", "wall_back", "wall_front"):
            return None
        width, length = self.WALL_MARK, self.size * 0.6
        if self.fixture_type in BAR_TYPES:
            return QRectF(-length / 2, self.size / 2, length, width)
        return QRectF(-self.size / 2 - width, -length / 2, width, length)

    def _draw_mounting_indicator(self, painter):
        """Draw mounting indicator based on mounting type.

        - Blue dot/ring: Beam points down (hanging)
        - Orange dot/ring: Beam points up (standing)
        - Colored bar on edge: Wall mount (positioned on the wall side)
        """
        indicator_size = 8

        # Determine color based on mounting
        tokens = active_tokens()
        if self.mounting == "hanging":
            color = QColor(tokens["mount_hanging"])  # beam down
        elif self.mounting == "standing":
            color = QColor(tokens["mount_standing"])  # beam up
        elif self.mounting in ("wall_left", "wall_right", "wall_back", "wall_front"):
            color = QColor(tokens["mount_wall"])
        else:
            color = QColor(tokens["mount_unknown"])

        # Check if this is a custom orientation (non-preset values)
        is_custom = self._is_custom_orientation()

        mark = self._wall_mark()
        if mark is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawRect(mark)
        else:
            # Draw a dot/ring in the center for hanging/standing
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))

            if is_custom:
                # Draw ring (hollow) for custom orientation
                painter.setPen(QPen(color, 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QRectF(-indicator_size/2, -indicator_size/2, indicator_size, indicator_size))
            else:
                # Draw filled dot for preset orientation
                painter.drawEllipse(QRectF(-indicator_size/2, -indicator_size/2, indicator_size, indicator_size))

    def _is_custom_orientation(self) -> bool:
        """Whether pitch/roll differ from the mounting's preset.

        Compared against the canonical preset values: the presets are
        body orientations with non-zero components (hanging = pitch 90),
        so the old "any non-zero pitch/roll" test would flag every
        preset as custom. Yaw is excluded - the item's rotation_angle is
        free on-plan rotation, not an orientation override.
        """
        from utils.orientation import preset_angles
        _, preset_pitch, preset_roll = preset_angles(self.mounting)
        return (abs(self.pitch - preset_pitch) > 0.1
                or abs(self.roll - preset_roll) > 0.1)

    def _paint_rotation(self) -> float:
        """Screen rotation (degrees) of the symbol, the same as on the
        plot and from the same matrix as the 3D view."""
        return plan_symbol_angle(self.rotation_angle, self.pitch, self.roll,
                                 bar=self.fixture_type in BAR_TYPES)

    def _theme_text_color(self):
        """Return the theme-driven label colour from the parent
        StageView's ``fixtureTextColor`` qproperty.

        Falls back to black if the item isn't yet attached to a scene
        (e.g. during early construction or in unit tests). The active
        QSS theme writes this property via the ``StageView { ... }``
        rule, so adding a new theme is just a matter of adding the
        right ``qproperty-fixtureTextColor`` line.
        """
        return self._view_color("fixtureTextColor", "plan_text_fallback")

    def _view_color(self, name, fallback):
        """A colour the theme gives the plan, else a token."""
        scene = self.scene()
        if scene is not None:
            views = scene.views()
            if views:
                color = getattr(views[0], name, None)
                if color is not None and color.isValid():
                    return color
        return QColor(active_tokens()[fallback])

    def _theme_label_color(self):
        """The quieter secondary label colour (StageView's
        ``stageLabelColor`` qproperty), for the Z/layer readout."""
        return self._view_color("stageLabelColor", "plan_label_fallback")

    def _draw_orientation_axes(self, painter):
        """Draw the axes of the body as they lie in the 3D view, seen from
        above: X red, Y green, Z blue. An axis that is tilted is shorter,
        one that points up is a circle with a dot (out of the page), one
        that points down a circle with a cross."""
        axes = plan_axes(self.rotation_angle, self.pitch, self.roll)
        for (x, y, up), token in zip(axes, AXES):
            draw_axis(painter, self.size * 0.6, x, y, up, token)


def draw_axis(painter, length: float, x: float, y: float, up: float,
              token: str) -> None:
    """One axis of a lamp from 0/0, see _draw_orientation_axes."""
    color = QColor(active_tokens()[token])
    arrow_size = 4
    painter.save()
    painter.setPen(QPen(color, 2))
    if x * x + y * y >= PLAN_VERTICAL ** 2:
        tip = QPointF(x, y) * length
        painter.drawLine(QPointF(0, 0), tip)
        painter.translate(tip)
        painter.rotate(degrees(atan2(y, x)))
        for side in (-1, 1):
            painter.drawLine(QPointF(0, 0), QPointF(
                -arrow_size, side * arrow_size / 2))
    else:
        painter.translate(length * 0.4, length * 0.4)
        painter.drawEllipse(QRectF(-4, -4, 8, 8))
        if up > 0:
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QRectF(-2, -2, 4, 4))
        else:
            painter.drawLine(QPointF(-2.4, -2.4), QPointF(2.4, 2.4))
            painter.drawLine(QPointF(-2.4, 2.4), QPointF(2.4, -2.4))
    painter.restore()


def draw_spike_mark(painter, size: float) -> None:
    """A stage mark around 0/0, always in the brand accent: the SVG, or an
    X when the asset is missing."""
    from gui.widgets.fixture_icons import _paint_symbol_icon
    ink = QColor(active_tokens()["accent"])
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(ink))
    if not _paint_symbol_icon(painter, SpotItem.SYMBOL, size):
        painter.setPen(QPen(ink, 2))
        half = size / 2
        painter.drawLine(QPointF(-half, -half), QPointF(half, half))
        painter.drawLine(QPointF(-half, half), QPointF(half, -half))
    painter.restore()


class SpotItem(_Draggable, QGraphicsItem):
    """A spike mark: the taped stage position marker (screen 04 asset
    resources/stageplot/spike-mark.svg - X through a circle). Labels
    render in the brand mono voice, centered under the mark; colors
    come from the active theme tokens (accent when selected)."""

    SYMBOL = "spike-mark"

    name = _Geometry()
    z_height = _Geometry()

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.size = 32  # Symbol box (the SVG spans the whole box)
        self.name = name
        self.z_height = 0.0  # Z height in meters (for 3D targeting)
        self.setZValue(MARK_Z)

    def _label_fonts(self):
        from gui.typography import mono_font
        return mono_font(8), mono_font(7)

    def boundingRect(self):
        name_font, z_font = self._label_fonts()
        name_w = QFontMetrics(name_font).horizontalAdvance(self.name)
        z_w = QFontMetrics(z_font).horizontalAdvance(
            f"Z: {self.z_height:.1f}m")
        # +5: room for the selection ring (size/2 + 3 + pen width).
        half_w = max(self.size / 2 + 5, name_w / 2, z_w / 2)
        # Symbol box + two centered label lines below.
        label_h = (QFontMetrics(name_font).height()
                   + QFontMetrics(z_font).height() + 6)
        return QRectF(-half_w, -self.size / 2 - 5,
                      half_w * 2, self.size + 10 + label_h)

    def shape(self):
        """What a click hits: the mark, not its label."""
        return _outline(QRectF(-self.size / 2, -self.size / 2,
                               self.size, self.size))

    def wheelEvent(self, event):
        """Handle mouse wheel events for changing z-height (Shift+scroll)."""
        modifiers = event.modifiers()

        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            if hasattr(event, 'angleDelta'):
                delta = event.angleDelta().y()
            else:
                delta = event.delta()

            delta = delta / 120.0
            z_step = 0.1
            view = self.scene().views()[0]
            with view.height_step([self]):
                if delta > 0:
                    self.z_height = self.z_height + z_step
                else:
                    self.z_height = self.z_height - z_step

                self.update()

                # Auto-save to config after z-height change
                view.save_positions_to_config()

            event.accept()
        else:
            event.ignore()

    def paint(self, painter, option, widget):
        tokens = active_tokens()
        selected = self.isSelected()
        # Selection adds a ring in the text colour around the mark.
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if selected:
            painter.setPen(QPen(QColor(tokens["text"]), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            ring = self.size / 2 + 3
            painter.drawEllipse(QRectF(-ring, -ring, ring * 2, ring * 2))

        draw_spike_mark(painter, self.size)

        # Labels: name + Z height, brand mono, centered under the mark.
        name_font, z_font = self._label_fonts()
        name_metrics = QFontMetrics(name_font)
        z_metrics = QFontMetrics(z_font)

        painter.setPen(QPen(QColor(tokens["text"]), 1))
        painter.setFont(name_font)
        name_y = self.size / 2 + 3 + name_metrics.ascent()
        painter.drawText(
            QPointF(-name_metrics.horizontalAdvance(self.name) / 2, name_y),
            self.name)

        z_text = f"Z: {self.z_height:.1f}m"
        painter.setPen(QPen(QColor(tokens["text_secondary"]), 1))
        painter.setFont(z_font)
        painter.drawText(
            QPointF(-z_metrics.horizontalAdvance(z_text) / 2,
                    name_y + z_metrics.height()),
            z_text)


#: The lines of a truss, and its narrowest bay, in pixels of the screen.
LINE_PX = 2.0
SMALLEST_BAY_PX = 9.0


class StageElementItem(_Draggable, QGraphicsItem):
    """A static stage element (riser, wedge, amp, truss shape, ...) on
    the plan (StageElement model, utils/stage_element_catalog.py).

    Drawn in its true size (gui/truss_drawing.py), draggable with grid
    snap, rotatable via context menu, ghosted by the active-layer mode
    exactly like fixtures. Draws under fixtures (zValue -1). Holds a
    direct reference to its StageElement model; the view writes positions
    back on drag.
    """

    def __init__(self, element, pixels_per_meter, parent=None):
        super().__init__(parent)
        self.element = element
        self.ppm = pixels_per_meter
        self.ghosted = False
        self._catching = False  # see set_catching
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(ELEMENT_Z)   # under fixtures

    def boundingRect(self):
        # Rotation happens inside paint(): the turned shape, which is the
        # outermost thing drawn, plus the label strip.
        box = self.shape().boundingRect()
        # The same to both sides of the middle, for the label.
        half_w = max(-box.left(), box.right())
        half_h = max(-box.top(), box.bottom())
        label_h = 14 if self.element.label else 0
        return QRectF(-half_w, -half_h, 2 * half_w, 2 * half_h + label_h)

    def shape(self):
        """What a click hits: the metal where it is drawn and a few pixels
        around it (a truss is thin), not the hole of a circle, the open
        side of a corner or the square a turned one spans. A tower is
        smaller than the symbol of a lamp on it: it gets a wider edge."""
        from utils.stage_element_catalog import is_tower
        return QTransform().rotate(self.element.rotation).map(
            truss_drawing.outline(self.element, self.ppm,
                                  10 if is_tower(self.element.kind) else 4))

    def set_ghosted(self, ghosted: bool):
        if ghosted == self.ghosted:
            return
        self.ghosted = ghosted
        self.setOpacity(GHOST_OPACITY if ghosted else 1.0)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not ghosted)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, not ghosted)
        if ghosted:
            self.setSelected(False)
        self.update()

    def set_catching(self, catching: bool) -> None:
        """A truss lights up while a lamp is dragged that will hang on it."""
        if catching != self._catching:
            self._catching = catching
            self.update()

    @staticmethod
    def _placeholder_color() -> str:
        """Dashed outline of an element whose SVG failed to load: the
        active theme's token (same tab sniff as SpotItem._tokens)."""
        return active_tokens()["stage_placeholder"]

    def paint(self, painter, option, widget):
        painter.save()
        painter.rotate(self.element.rotation)
        zoom = abs(painter.worldTransform().determinant()) ** 0.5 or 1.0
        truss_drawing.draw(
            painter, self.element, self.ppm, token_color("plan_truss"),
            LINE_PX / zoom, SMALLEST_BAY_PX / zoom,
            QPen(QColor(self._placeholder_color()), 1, Qt.PenStyle.DashLine))
        frame = truss_drawing.outline(self.element, self.ppm, 3)
        if self._catching:
            painter.setPen(QPen(token_color("accent"), 2))
            painter.setBrush(token_color("accent", 90))
            painter.drawPath(frame)
        if self.isSelected():
            painter.setPen(QPen(QColor(active_tokens()["plan_select_pen"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(frame)
        painter.restore()

        if self.element.label:
            from gui.typography import mono_font
            painter.setFont(mono_font(6))
            view_color = self._label_color()
            painter.setPen(QPen(view_color))
            body = self.boundingRect()
            painter.drawText(
                QRectF(body.left(), body.bottom() - 13, body.width(), 12),
                Qt.AlignmentFlag.AlignCenter, self.element.label)

    def _label_color(self):
        scene = self.scene()
        if scene is not None:
            views = scene.views()
            if views:
                color = getattr(views[0], "stageLabelColor", None)
                if color is not None and color.isValid():
                    return color
        return QColor(active_tokens()["plan_label_fallback"])

    def set_geometry(self, **values) -> None:
        """Change what boundingRect reads from the element (rotation,
        width, depth, label). The only place that may: the scene has to
        hear of the change before it happens (see _Geometry). The lamps on
        a truss do not go along here, that is the view's part."""
        self.prepareGeometryChange()
        for name, value in values.items():
            setattr(self.element, name, value)

    def set_size(self, width_m: float, depth_m: float) -> None:
        """Resize the element's footprint in metres (length x depth for a
        straight truss)."""
        self.set_geometry(width=max(0.1, float(width_m)),
                          depth=max(0.1, float(depth_m)))

    def _edit_size(self) -> bool:
        """Ask for the size in the words of the kind. Returns False when the
        user cancels."""
        from PyQt6.QtWidgets import QDialog
        from gui.dialogs.element_size_dialog import ElementSizeDialog
        view = self.scene().views()[0]
        dialog = ElementSizeDialog(self.element, view)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            view.resize_stage_element(self, *dialog.size())
            return True
        finally:
            dialog.deleteLater()

    def contextMenuEvent(self, event):
        if self.ghosted:
            event.ignore()
            return
        from PyQt6.QtWidgets import QMenu, QInputDialog
        from gui.dialogs.element_size_dialog import size_entry
        from gui.stage_arrange import has_line
        from utils.stage_element_catalog import is_tower, is_truss
        view = self.scene().views()[0]
        menu = QMenu()
        rotate_left = menu.addAction(QCoreApplication.translate("StageItems", "Rotate -45°"))
        rotate_right = menu.addAction(QCoreApplication.translate("StageItems", "Rotate +45°"))
        rename = menu.addAction(QCoreApplication.translate("StageItems", "Set Label..."))
        size_action = menu.addAction(size_entry(self.element.kind))
        spread_action = height_action = None
        # The height of a tower is one of its sizes.
        if is_truss(self.element.kind) and not is_tower(self.element.kind):
            height_action = menu.addAction(QCoreApplication.translate(
                "StageItems",
                "Truss Height..."))
        if has_line(self.element) and len(view.to_spread_on(self)) > 1:
            spread_action = menu.addAction(QCoreApplication.translate(
                "StageItems", "Spread fixtures evenly"))
        layer_menu = menu.addMenu(QCoreApplication.translate("StageItems", "Assign to Layer"))
        layer_actions = {}
        clear_action = layer_menu.addAction(QCoreApplication.translate("StageItems", "(none)"))
        for layer in view.config.layers_by_height():
            action = layer_menu.addAction(layer.name)
            strike_hidden(action, layer)
            layer_actions[action] = layer.name
        menu.addSeparator()
        remove = menu.addAction(QCoreApplication.translate("StageItems", "Delete element"))

        chosen = menu.exec(event.screenPos())
        if chosen is rotate_left:
            view.turn_stage_element(self, -45)
        elif chosen is rotate_right:
            view.turn_stage_element(self, 45)
        elif spread_action is not None and chosen is spread_action:
            view.spread_on(self)
        elif chosen is size_action:
            if not self._edit_size():
                event.accept()
                return
        elif height_action is not None and chosen is height_action:
            value, ok = decimal_spin_box.get_double(
                None, QCoreApplication.translate("StageItems", "Truss Height"),
                QCoreApplication.translate(
                    "StageItems",
                    "Hang height (m), for the truss and the fixtures on it:"),
                self.element.z_height, 0.0, 30.0, 2)
            if ok:
                view.set_truss_height(self.element, value)
            event.accept()
            return
        elif chosen is rename:
            text, ok = QInputDialog.getText(
                None,
                QCoreApplication.translate("StageItems", "Element Label"),
                QCoreApplication.translate("StageItems", "Label:"),
                text=self.element.label)
            if ok:
                view.rename_stage_element(self, text)
        elif chosen is clear_action:
            view.set_element_layer(self, "")
        elif chosen in layer_actions:
            view.set_element_layer(self, layer_actions[chosen])
        elif chosen is remove:
            view.delete_stage_element(self)
            event.accept()
            return
        else:
            event.accept()
            return
        self.update()
        view.apply_layer_visibility()
        event.accept()
