"""The legend on the stage plan: what the marks there mean.

It has an entry only for what is on the plan now, and draws its mark with the
code that draws it there, so the two cannot differ. The entries wrap; a text
is never cut. A new sign on the plan gets a line in ``_found`` and one in
``_entry``.
"""

from PyQt6.QtCore import QCoreApplication, QPoint, QPointF, QRect, QSize, Qt
from PyQt6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from config.models import StageElement
from gui import truss_drawing
from gui.stage_items import (
    AXES, GHOST_OPACITY, LINE_PX, LOOSE_OPACITY, SMALLEST_BAY_PX, FixtureItem,
    draw_axis, draw_spike_mark)
from gui.theme_style import active_tokens, token_color
from gui.typography import mono_font
from utils.stage_element_catalog import is_truss

ROW_HEIGHT = 18
#: Beside a mark, and between two entries.
TEXT_GAP, ENTRY_GAP = 6, 16
#: The width of a truss sample; the other marks are narrower.
TRUSS_WIDTH = 28

_WALLS = ("wall_left", "wall_right", "wall_back", "wall_front")


class _Sample(FixtureItem):
    """A lamp that is not on the plan; its marks have the plan's colours."""

    def __init__(self, view, kind="PAR", mounting="hanging", pitch=90.0,
                 roll=0.0):
        super().__init__("", kind, "")
        self._view = view
        self.mounting, self.pitch, self.roll = mounting, pitch, roll

    def _view_color(self, name, fallback):
        color = getattr(self._view, name, None)
        return color if color is not None and color.isValid() \
            else QColor(active_tokens()[fallback])


def _found(view) -> list:
    """The signs on the plan, as tuples, in the order of the legend."""
    lamps = [item for item in view.fixtures.values() if item.isVisible()]
    elements = [item for item in view.stage_element_items if item.isVisible()]
    found = []
    if view.active_layer:
        looks = {"other" if item.ghosted else
                 "none" if getattr(item, "loose", False) else "active"
                 for item in lamps + elements}
        found += [("layer", look) for look in ("active", "none", "other")
                  if look in looks]
    mounts = set()
    for item in lamps:
        wall = item.mounting in _WALLS
        name = ("wall" if wall else item.mounting
                if item.mounting in ("hanging", "standing") else "own")
        tilted = not wall and item._is_custom_orientation()
        # Angles of its own that belong to no mounting are a grey ring.
        mounts.add((name, tilted or name == "own"))
    found += [("mount", name, tilted)
              for name in ("hanging", "standing", "wall", "own")
              for tilted in (False, True) if (name, tilted) in mounts]
    if any(item.shown("docked_to") for item in lamps):
        found.append(("hook",))
    view.find_stacks()
    if any(item.here > 1 for item in lamps):
        found.append(("count",))
    if any(is_truss(item.element.kind) for item in elements):
        found.append(("truss",))
    if any(item.isVisible() for item in view.spots.values()):
        found.append(("mark",))
    if lamps and FixtureItem.show_orientation_axes:
        found += [("axis", n) for n in range(3)]
    return found


def _entry(sign) -> tuple:
    """The text of a sign and the width of its mark."""
    if sign[0] == "layer":
        return {
            "active": QCoreApplication.translate(
                "PlanLegend", "ACTIVE LAYER"),
            "none": QCoreApplication.translate("PlanLegend", "NO LAYER"),
            "other": QCoreApplication.translate(
                "PlanLegend", "OTHER LAYERS")}[sign[1]], 16
    if sign[0] == "hook":
        return QCoreApplication.translate("PlanLegend", "ON A TRUSS"), 12
    if sign[0] == "count":
        return QCoreApplication.translate("PlanLegend", "STACKED"), 12
    if sign[0] == "truss":
        return (QCoreApplication.translate("PlanLegend", "TRUSS"),
                TRUSS_WIDTH)
    if sign[0] == "mark":
        return QCoreApplication.translate("PlanLegend", "MARK"), 14
    if sign[0] == "axis":
        return "XYZ"[sign[1]], 18
    text = {
        ("hanging", False): QCoreApplication.translate(
            "PlanLegend", "HANGING"),
        ("hanging", True): QCoreApplication.translate(
            "PlanLegend", "HANGING, TILTED"),
        ("standing", False): QCoreApplication.translate(
            "PlanLegend", "STANDING"),
        ("standing", True): QCoreApplication.translate(
            "PlanLegend", "STANDING, TILTED"),
        ("wall", False): QCoreApplication.translate("PlanLegend", "WALL"),
    }.get(sign[1:]) or QCoreApplication.translate("PlanLegend", "OWN ANGLE")
    return text, 6 if sign[1] == "wall" else 10


class PlanLegend(QWidget):
    """Painted on the plan; ``fit`` gives it its size."""

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        self._signs = []
        self._places = []       # (sign, text, width of the mark, rect)
        self.setFont(mono_font(7, tracking_em=0.05))

    def follow(self) -> bool:
        """Look at the plan again; True when other signs are on it."""
        signs = _found(self._view)
        if signs == self._signs:
            return False
        self._signs = signs
        return True

    def texts(self) -> list:
        return [text for _, text, _, _ in self._places]

    def fit(self, room: int) -> None:
        """Wrap the entries in ``room`` pixels. One that is wider has a
        line for itself and is as wide as it needs."""
        metrics = QFontMetrics(self.font())
        self._places, x, y, right = [], 0, 0, 0
        for sign in self._signs:
            text, mark = _entry(sign)
            width = mark + TEXT_GAP + metrics.horizontalAdvance(text) + 2
            if x and x + width > room:
                x, y = 0, y + ROW_HEIGHT
            self._places.append(
                (sign, text, mark, QRect(QPoint(x, y),
                                         QSize(width, ROW_HEIGHT))))
            right = max(right, x + width)
            x += width + ENTRY_GAP
        self.setFixedSize(right, y + ROW_HEIGHT if self._places else 0)
        self.setVisible(bool(self._places))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for sign, text, mark, rect in self._places:
            painter.save()
            painter.translate(QPointF(rect.left() + mark / 2,
                                      rect.top() + ROW_HEIGHT / 2))
            self._draw(painter, sign, mark)
            painter.restore()
            painter.setFont(self.font())
            painter.setPen(token_color("text_secondary"))
            painter.drawText(rect.adjusted(mark + TEXT_GAP, 0, 0, 0),
                             Qt.AlignmentFlag.AlignVCenter, text)

    def _draw(self, painter, sign, width) -> None:
        """The mark of a sign around 0/0, as on the plan."""
        if sign[0] == "layer":
            painter.setOpacity({"none": LOOSE_OPACITY,
                                "other": GHOST_OPACITY}.get(sign[1], 1.0))
            painter.setPen(QPen(token_color("text"), 2))
            painter.drawEllipse(QPointF(0, 0), 6, 6)
        elif sign[0] == "hook":
            sample = _Sample(self._view)
            painter.translate(-sample._hook_rect().center())
            sample._draw_hook(painter)
        elif sign[0] == "count":
            sample = _Sample(self._view)
            painter.translate(-sample._count_rect(2).center())
            sample._draw_count(painter, 2)
        elif sign[0] == "truss":
            piece = StageElement(kind="truss-straight", width=1.0, depth=0.3)
            truss_drawing.draw(painter, piece, width, token_color("plan_truss"),
                               LINE_PX, SMALLEST_BAY_PX)
        elif sign[0] == "mark":
            draw_spike_mark(painter, width)
        elif sign[0] == "axis":
            painter.translate(-width / 2, 0)
            draw_axis(painter, width, 1.0, 0.0, 0.0, AXES[sign[1]])
        else:
            self._draw_mount(painter, *sign[1:])

    def _draw_mount(self, painter, name, tilted) -> None:
        if name == "wall":
            sample = _Sample(self._view, mounting="wall_back")
            painter.translate(-sample._wall_mark().center())
        else:
            from utils.orientation import preset_angles
            _, pitch, roll = preset_angles(name)
            sample = _Sample(self._view, mounting=name,
                             pitch=pitch + 45 * tilted, roll=roll)
        sample._draw_mounting_indicator(painter)
