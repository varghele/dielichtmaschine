"""The texts at the lamps and trusses of the stage plan (finding 36 of
docs/stage-setup-plan.md; gui/plan_labels.py): what they say, that none lies
on another one or on a lamp, that more of them appear when the user zooms in,
and that they are calm during a drag."""

from math import cos, radians, sin

import pytest
from PyQt6.QtCore import QEvent, QRectF
from PyQt6.QtGui import QHelpEvent, QPolygonF
from PyQt6.QtWidgets import QApplication, QToolTip

from config.models import StageElement, StageLayer
from gui import plan_labels
from gui.plan_labels import end_of
from tests.unit.test_stage_group_drag import select
from tests.unit.test_stage_mouse import _lamp, plan   # noqa: F401


@pytest.fixture(autouse=True)
def real_letters(qapp):
    """The font of the app. Without it the offscreen Windows has only boxes,
    much wider than letters, and other texts have room."""
    from gui.fonts import register_brand_fonts
    register_brand_fonts()
    for measured in (plan_labels._metrics, plan_labels._width,
                     plan_labels.end_of, plan_labels._baseline):
        measured.cache_clear()


class Text:
    """One line as it is on the screen."""

    def __init__(self, painter, left, top, text, size):
        turn, wide = painter.transform(), plan_labels._width(text, size)
        rect = QRectF(left, top + 1.5, wide, 8)     # the ink of a line
        self.text, self.outline = text, turn.map(QPolygonF(rect))
        self.right = turn.m11(), turn.m12()     # the way it is read
        self.middle = turn.map(rect.center())
        self.opacity = painter.opacity()

    def __repr__(self):
        return self.text


@pytest.fixture
def written(monkeypatch):
    """What is written into a picture of a view: the trusses, then lamp by
    lamp."""
    def texts(view):
        found, write = [], plan_labels._write

        def spy(painter, line, size, color):
            found.append([Text(painter, *place, size) for place in line])
            return write(painter, line, size, color)
        monkeypatch.setattr(plan_labels, "_write", spy)
        view.grab()
        monkeypatch.setattr(plan_labels, "_write", write)
        names = found[:len(view.labels.names)]
        lamps, both = [], found[len(names):]
        for first, second in zip(both[::2], both[1::2]):
            below = {id(first[n]): text for n, text in zip(
                [n for n, one in enumerate(first)
                 if len(second) == len(first)], second)}
            for text in first:
                lamps += [text, *([below[id(text)]] if id(text) in below
                                  else [])]
            if len(second) != len(first):
                lamps += second
        return [text for line in names for text in line] + lamps
    return texts


def said(texts):
    return [text.text for text in texts]


def show(plan, lamps, elements=(), size=(1000, 700)):   # noqa: F811
    plan.config.fixtures = lamps
    plan.config.stage_elements = list(elements)
    plan.view.resize(*size)
    plan.view.update_from_config()
    QApplication.processEvents()
    plan.view.fit_to_stage()


def truss(kind="truss-straight", x=0.0, y=1.0, width=8.0, depth=0.3,
          rotation=0.0, label="Front Truss", key="t"):
    return StageElement(kind, x=x, y=y, width=width, depth=depth, label=label,
                        rotation=rotation, element_id=key, z_height=4.0)


def row(count, step, y=1.0, numbers=True, on="t", name="Retro Flat Par {}",
        kind="PAR"):
    return [_lamp(name.format(n + 1), (n - (count - 1) / 2) * step, y, kind,
                  docked_to=on, z=4.0, z_uses_group_default=False,
                  number=n + 1 if numbers else None) for n in range(count)]


def lie_apart(view, texts):
    """No text on another one, nor on the symbol of a lamp."""
    # Compared as drawn, with half a pixel for rounding.
    lamps = [(item.fixture_name, view.viewportTransform().map(QPolygonF(
        item._symbol_rect().adjusted(1, 1, -1, -1)).translated(item.pos())))
        for item in view.fixtures.values() if item.isVisible()
        and item._paint_rotation() % 90 == 0 and item.fixture_type != "BAR"]
    for n, one in enumerate(texts):
        for other in texts[n + 1:]:
            assert not one.outline.intersects(other.outline), (one, other)
        for name, symbol in lamps:
            assert not one.outline.intersects(symbol), (one, name)


class TestWhatItSays:
    def test_number_and_address(self, plan, written):       # noqa: F811
        lamp = _lamp("Head", 0.0, 0.0, number=3)
        lamp.address = 45
        show(plan, [lamp])
        assert said(written(plan.view)) == ["3", "1.045"]

    def test_a_name_without_a_number(self, plan, written):      # noqa: F811
        show(plan, [_lamp("Head 7", 0.0, 0.0, layer="Ground", z=1.5,
                          z_uses_group_default=False)])
        assert said(written(plan.view)) == ["Head 7", "Z 1.5m · Ground"]

    @pytest.mark.parametrize("name,room,shown", [
        ("Par 12", 200, "Par 12"),
        ("Stairville Retro Flat Par 12", 80, "…Flat Par 12"),
        ("Mega Bar 5 LED RGBW (3)", 60, "…RGBW (3)"),
        ("Averyveryverylongname12", 40, "…"),
        ("X", 1, "…X")])
    def test_the_end_of_a_name_stays(self, qapp, name, room, shown,
                                     monkeypatch):
        """Whole words, if they fit; 6 px for a letter."""
        monkeypatch.setattr(plan_labels, "_width",
                            lambda text, size: 6 * len(text))
        end_of.cache_clear()
        text = end_of(name, room)
        end_of.cache_clear()
        assert name.endswith(text.lstrip("…"))
        assert text == shown or (shown == "…" and len(text) == 6)

    def test_the_tooltip_has_it_all(self, plan, monkeypatch):   # noqa: F811
        lamps = row(2, 2.0, name="Stairville Retro Flat Par {}")
        lamps[1].number = None
        show(plan, lamps, [truss()])
        shown = []
        monkeypatch.setattr(QToolTip, "showText", staticmethod(
            lambda _place, text, *_: shown.append(text)))
        for lamp in lamps:
            point = plan.at(lamp.x, lamp.y)
            viewport = plan.view.viewport()
            QApplication.sendEvent(viewport, QHelpEvent(
                QEvent.Type.ToolTip, point, viewport.mapToGlobal(point)))
        assert shown == ["Stairville Retro Flat Par 1\nNumber 1 · 1.001 · 4 m",
                         "Stairville Retro Flat Par 2\n1.001 · 4 m"]


def ring(count=8):
    lamps = row(count, 1.0)
    for n, lamp in enumerate(lamps):
        angle = radians(n * 360 / count)
        lamp.x, lamp.y = 1.35 * sin(angle), 1.0 + 1.35 * cos(angle)
    return lamps


def slope(count, rotation, step=0.6, numbers=True):
    lamps = row(count, step, numbers=numbers)
    for lamp in lamps:
        lamp.x, lamp.y = (lamp.x * cos(radians(rotation)),
                          1.0 - lamp.x * sin(radians(rotation)))
    return lamps


def rigs():
    yield "a row", row(12, 0.6), [truss()]
    yield "a row of names", row(12, 0.6, numbers=False), [truss()]
    yield "bars", row(8, 1.0, -2.5, False, "", "Mega Bar 5 LED ({})",
                      "BAR"), []
    yield "a ring", ring(), [truss("truss-circle", width=3.0, depth=3.0)]
    for rotation in (0, 30, 45, 90, 135, 180, -60):
        for numbers in (True, False):
            yield (f"turned {rotation} {numbers}",
                   slope(8, rotation, numbers=numbers),
                   [truss(width=6.0, rotation=rotation)])
    yield "two trusses in 60 cm", (
        row(10, 0.7, numbers=False) + row(10, 0.7, 0.4, False, "u")), [
            truss(), truss(y=0.4, key="u", label="Mid Truss")]
    yield "a heap", [_lamp(f"Heap {n}", 0.31 * (n % 7), 0.27 * (n // 7))
                     for n in range(35)], []


@pytest.mark.parametrize("size", [(420, 300), (1000, 700)])
@pytest.mark.parametrize("name,lamps,elements", list(rigs()),
                         ids=[rig[0] for rig in rigs()])
class TestRoom:
    def test_nothing_on_each_other_and_more_when_larger(
            self, plan, written, name, lamps, elements, size):  # noqa: F811
        show(plan, lamps, elements, size)
        view, before = plan.view, 0
        for _ in range(6):
            texts = written(view)
            lie_apart(view, texts)
            named = len(view.labels.labels)
            assert named >= before
            before = named
            view.scale(1.5, 1.5)
        view.scale(4, 4)
        full = said(written(view))
        if name == "a heap":        # its symbols lie on each other
            return
        assert named == len(lamps)
        for lamp in lamps:      # so large that all of it has room
            assert (str(lamp.number) if lamp.number else lamp.name) in full
        for element in elements:
            assert full.count(element.label) == 1


class TestARow:
    def test_all_of_a_truss_show_equally_much(self, plan, written):  # noqa: F811
        """Number and address, or all of them only the number."""
        show(plan, row(12, 0.6), [truss()], (420, 300))
        numbers = [str(n) for n in range(1, 13)]
        short = ["Front Truss", *numbers]
        full = ["Front Truss", *(
            text for n in numbers for text in (n, "1.001"))]
        # From where the addresses have no room to where they have, however
        # wide the letters of this system are.
        room = plan.view.pixels_per_meter * 0.6 * plan.view.transform().m11()
        plan.view.scale(20 / room, 20 / room)
        assert said(written(plan.view)) == short
        for _ in range(6):
            plan.view.scale(1.3, 1.3)
            assert said(written(plan.view)) in (short, full)
        assert said(written(plan.view)) == full

    @pytest.mark.parametrize("numbers", [True, False])
    @pytest.mark.parametrize("apart", [0.5, 0.4, 0.3, 0.2, 0.1])
    def test_two_close_together_leave_the_others_alone(
            self, plan, written, apart, numbers):       # noqa: F811
        """Also while one of them is pushed with the keys."""
        lamps = row(9, 1.2, numbers=numbers)
        show(plan, lamps, [truss(width=11.0)], (1400, 700))
        levels = {label.item.fixture_name: label.level
                  for label in plan.view.labels.labels}
        lamps[4].x = lamps[3].x + apart
        plan.view.update_from_config()
        written(plan.view)
        close = {lamps[3].name, lamps[4].name}
        now = {label.item.fixture_name: label.level
               for label in plan.view.labels.labels}
        assert {n: level for n, level in now.items() if n not in close} \
            == {n: level for n, level in levels.items() if n not in close}

    @pytest.mark.parametrize("size", [(420, 300), (1000, 700)])
    def test_a_mark_takes_room_only_from_the_lamps_below_it(
            self, plan, written, size):     # noqa: F811
        lamps = row(12, 0.55, -2.7, on="") + [
            _lamp(f"Back {n}", (n - 5.5) * 0.55, -2.1, number=n + 13)
            for n in range(12)]
        show(plan, lamps, size=size)
        plan.view.add_spot(0.0, -2.4)
        plan.view.rename_spot("Spot1", "Singer")
        plan.view.scene.clearSelection()
        for _ in range(4):
            texts = written(plan.view)
            lie_apart(plan.view, texts)
            shown = {label.item.number: label.level
                     for label in plan.view.labels.labels}
            assert not {1, 2, 3, 10, 11, 12, 13, 14, 15, 22, 23, 24} \
                - set(shown)
            plan.view.scale(1.6, 1.6)
        assert len(shown) >= 18
        assert all(shown[n] == 0 for n in (1, 2, 3, 10, 11, 12, 13, 14, 15,
                                           22, 23, 24))

    @pytest.mark.parametrize("size", [(600, 420), (1000, 700), (1500, 900)])
    @pytest.mark.parametrize("apart", [0.6, 0.8, 1.0, 1.2])
    def test_no_name_of_a_truss_takes_the_place_of_a_number(
            self, plan, written, apart, size):      # noqa: F811
        lamps = row(20, 0.5, on="t") + row(20, 0.5, 1.0 - apart, on="u")
        show(plan, lamps, [
            truss(width=10.0, label="Mid 1"),
            truss(y=1.0 - apart, width=10.0, key="u", label="Mid 2")], size)
        for _ in range(4):
            texts = written(plan.view)
            lie_apart(plan.view, texts)
            assert len(plan.view.labels.labels) == 40
            assert {"Mid 1", "Mid 2"} <= set(said(texts))
            plan.view.scale(1.5, 1.5)

    def test_a_name_without_room_waits(self, plan, written):    # noqa: F811
        """The truss in the middle of a full plan has its name as soon as
        there is room, and no number goes for it."""
        elements, lamps = [], []
        for n in range(5):
            y = 1.8 - 0.8 * n
            elements.append(truss(y=y, width=11.8, key=str(n),
                                  label=f"A long name {n}"))
            lamps += row(24, 0.5, y, on=str(n))
        def numbered():
            show(plan, lamps, elements, (1000, 700))
            counts = []
            for _ in range(3):
                lie_apart(plan.view, written(plan.view))
                counts.append(len(plan.view.labels.labels))
                plan.view.scale(1.5, 1.5)
            return counts

        names = [element.label for element in elements]
        for element in elements:
            element.label = ""
        without = numbered()
        for element, name in zip(elements, names):
            element.label = name
        assert numbered() == without
        assert without[-1] == len(lamps)
        plan.view.scale(4, 4)
        assert {e.label for e in elements} <= set(said(written(plan.view)))

    def test_beside_a_column_and_below_a_row(self, plan, written):  # noqa: F811
        show(plan, slope(6, 90), [truss(width=6.0, rotation=90)])
        view = plan.view
        for text, lamp in zip(written(view)[1::2], plan.config.fixtures):
            at = view.mapFromScene(view.fixtures[lamp.name].pos())
            assert text.middle.x() > at.x() + 10
            assert abs(text.middle.y() - at.y()) < 12
        show(plan, row(6, 1.0), [truss()])
        for text, lamp in zip(written(view)[1::2], plan.config.fixtures):
            at = view.mapFromScene(view.fixtures[lamp.name].pos())
            assert text.middle.x() == pytest.approx(at.x(), abs=1.5)
            assert text.middle.y() > at.y() + 10

    def test_a_locked_lamp_takes_no_room(self, plan, written):  # noqa: F811
        """Its text is as faint as it is, and gives way."""
        plan.config.stage_layers.append(StageLayer("Air", 4.0))
        lamps = [_lamp("Locked with a long name", 0.0, 0.0, layer="Air"),
                 _lamp("Free 1", 0.7, 0.0, layer="Ground")]
        show(plan, lamps, size=(420, 300))
        plan.view.set_active_layer("Ground")
        texts = {text.text: text.opacity for text in written(plan.view)}
        assert texts["Free 1"] == 1.0
        assert all(opacity < 0.2 for text, opacity in texts.items()
                   if "name" in text)


class TestTheNameOfATruss:
    @pytest.mark.parametrize("rotation", range(0, 360, 15))
    def test_along_it_and_never_upside_down(self, plan, written,
                                            rotation):      # noqa: F811
        show(plan, slope(4, rotation), [truss(width=5.0, rotation=rotation)])
        name, = (t for t in written(plan.view) if t.text == "Front Truss")
        right, down = name.right
        assert right > -1e-9        # read to the right, or straight up
        assert right > 1e-6 or down < 0
        along = cos(radians(rotation)), sin(radians(rotation))
        assert abs(right * along[1] - down * along[0]) < 1e-6
        # Near the metal, however the truss is turned.
        middle = plan.at(0.0, 1.0)
        off = abs((name.middle.x() - middle.x()) * along[1]
                  - (name.middle.y() - middle.y()) * along[0])
        assert off < 0.9 * plan.view.pixels_per_meter \
            * plan.view.transform().m11()

    def test_not_at_the_lamps_too(self, plan, written):     # noqa: F811
        lamps = row(3, 2.0, numbers=False)
        for lamp in lamps:
            lamp.layer = "Front Truss"
        plan.config.stage_layers.append(StageLayer("Front Truss", 4.0))
        show(plan, lamps, [truss()])
        assert "".join(said(written(plan.view))).count("Front Truss") == 1

    @pytest.mark.parametrize("kind", ["truss-circle", "truss-corner",
                                      "truss-tower"])
    def test_every_kind_has_one(self, plan, written, kind):     # noqa: F811
        show(plan, [], [truss(kind, width=3.0, depth=3.0)])
        assert said(written(plan.view)) == ["Front Truss"]
        plan.config.stage_elements[0].label = ""
        plan.view.update_from_config()
        assert written(plan.view) == []


class TestADrag:
    def test_nothing_comes_goes_or_jumps(self, plan, written):  # noqa: F811
        show(plan, row(8, 0.8, numbers=False) + row(
            5, 0.8, -2.0, False, "", "Floor {}"), [truss()])
        view = plan.view
        select(plan, "Floor 2", "Floor 3")
        before = {text.text: text.middle for text in written(view)
                  if not text.text.startswith("Z")}
        start = plan.at(0.0, -2.0)
        plan.press(start)
        way = plan.at(0.0, 1.0) - start
        for n in range(1, 31):
            plan.move(start + way * n / 30)
            now = {text.text: text.middle for text in written(view)
                   if not text.text.startswith("Z")}
            assert now.keys() == before.keys()
            gone = {name for name in now if (
                now[name] - before[name]).manhattanLength() > 0.01}
            assert gone <= {"Floor 2", "Floor 3"}
        assert gone
        plan.release(start + way)

    def test_the_coming_number_shows(self, plan, written):      # noqa: F811
        lamps = [_lamp("Par", -3.0, -2.0)]
        show(plan, lamps, [truss()])
        start = plan.at(-3.0, -2.0)
        plan.press(start)
        plan.move((start + plan.at(-3.0, 1.0)) / 2)
        plan.move(plan.at(-3.0, 1.0))
        assert said(written(plan.view)) == ["Front Truss", "1", "1.001"]
        plan.release(plan.at(-3.0, 1.0))

    def test_places_are_kept_until_something_changes(
            self, plan, written, monkeypatch):      # noqa: F811
        show(plan, row(4, 1.0), [truss()])
        view, done = plan.view, []
        work = view.labels._work_out
        monkeypatch.setattr(view.labels, "_work_out", lambda *a: (
            done.append(1), work(*a)))
        for _ in range(3):
            written(view)
        select(plan, "Retro Flat Par 1")
        view.horizontalScrollBar().setValue(
            view.horizontalScrollBar().value() + 9)
        written(view)
        assert len(done) <= 1
        plan.config.fixtures[0].address = 77
        assert "1.077" in said(written(view))
