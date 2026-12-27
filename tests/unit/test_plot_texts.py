"""Every text on the printed plot can be read: none lies on another one, on a
lamp or on the outline, none runs off the page, and what has no room is
counted and not left out in silence.

Stage 11 of docs/stage-setup-plan.md, findings 18 and 54. The pages are looked
at by tests/plot_check.py, which knows nothing of how the places are found.
"""

import os
import random
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtGui import QFontMetricsF, QPolygonF

from config.models import Configuration, Spot, StageElement, StageLayer
from gui import plot_sheet
from gui.plot_lamps import Caption, Cell, Offer
from gui.plot_sheet import Shapes, Sheet
from gui.plot_texts import Label, Places
from gui.stage_plot import PAPER_PRESETS, StagePlotRenderer
from tests.plot_check import (
    corners, draw, on_each_other, overlaps, unnamed_lamps)
from tests.unit.test_i18n_coverage import german    # noqa: F401
from tests.unit.test_plot_page import DEMOS, ROOT, bar, groups_of
from tests.unit.test_plot_truth import lamp
from utils.orientation import MOUNTING_PRESET_ANGLES


@pytest.fixture(params=[("Barlow", 1.0), ("DejaVu Sans", 1.0),
                        ("DejaVu Sans Mono", 1.0), ("Barlow", 1.25)],
                ids=lambda font: f"{font[0]} {font[1]:g}")
def letters(request, monkeypatch):
    """Other fonts and sizes, as on another system."""
    family, factor = request.param
    make = Sheet.font

    def font(self, size, bold=False):
        found = make(self, size * factor, bold)
        found.setFamily(family)
        return found
    monkeypatch.setattr(Sheet, "font", font)
    return request.param


def load(kind, name):
    return Configuration.load(os.path.join(
        ROOT, "demos", kind, f"{name}.lms"))


def rig(seed):
    """Some rig, with all that makes a plot difficult: trusses in every
    direction with their lamps, towers, a ring, bars at the front edge, lamps
    close together and in front of the stage, long names, layers, marks."""
    dice = random.Random(seed)
    wide, deep = dice.choice(((8.0, 6.0), (12.0, 8.0), (18.0, 10.0)))
    lamps, elements = [], []

    def add(name, x, y, z, kind, **more):
        fixture = lamp(name, x, y, z, kind, group=dice.choice(
            ("Front", "Back wash of the band", "Movers")), **more)
        if dice.random() < 0.2:
            fixture.groups.append("All")
        fixture.address = len(lamps) * 9 % 500 + 1
        fixture.universe = 1 + len(lamps) * 9 // 500
        lamps.append(fixture)
        return fixture
    yaw, pitch, roll = MOUNTING_PRESET_ANGLES["hanging"]
    down = {"mounting": "hanging", "yaw": yaw, "pitch": pitch, "roll": roll}
    from math import cos, radians, sin
    for n in range(dice.randint(1, 4)):
        turn = dice.choice((0, 0, 0, 90, 30, -45))
        length = dice.uniform(3, 0.8 * (deep if turn == 90 else wide))
        x = dice.uniform(-0.2, 0.2) * wide
        y = dice.uniform(-0.55, 0.45) * deep
        elements.append(StageElement(
            "truss-straight", x, y, turn, length, 0.3, z_height=4.0 + n,
            label=dice.choice(("", f"Truss {n}", "The long one at the back"))))
        count = dice.randint(2, 9)
        for k in range(count):
            along = (k + 0.5) / count * length - length / 2
            fixture = add(dice.choice((
                f"Spot {k}", f"Front Par LED 18x12W RGBW {k}")),
                x + along * cos(radians(turn)),
                y - along * sin(radians(turn)), 4.0 + n,
                dice.choice(("PAR", "MH", "WASH")), layer=dice.choice(
                    ("Air", "")), **down)
            if n % 2:
                fixture.number = k + 1
    for side in dice.sample((-1, 1), dice.randint(0, 2)):
        elements.append(StageElement(
            "truss-tower", side * wide * 0.45, 0, width=0.5, depth=0.5,
            z_height=5.0, label="Tower"))
        for k in range(dice.randint(1, 9)):
            add(f"Side {k}", side * wide * 0.45, 0, 1.0 + k / 2, "MH",
                mounting="wall_left", yaw=90.0)
    if dice.random() < 0.5:
        elements.append(StageElement("truss-circle", 1, 0, width=3, depth=3,
                                     label="Ring", z_height=6.0))
    if dice.random() < 0.5:
        elements.append(StageElement("riser", 0, 1, width=2, depth=2,
                                     label="Drums"))
    for k in range(dice.randint(0, 6)):
        strip = bar(f"Strip {k}", k * 1.3 - 3, -deep / 2 + 0.2,
                    turn=dice.choice((0, 0, 20)))
        strip.address, strip.universe = 20 * k + 1, 9
        lamps.append(strip)
    for k in range(dice.randint(0, 8)):
        add(f"Floor {k}", dice.uniform(-1, 1), dice.uniform(-1, 1), 0.2,
            "PAR")
    return Configuration(
        fixtures=lamps, groups=groups_of(lamps), stage_elements=elements,
        stage_width=wide, stage_height=deep,
        stage_layers=[StageLayer("Air", 4.0)],
        spots={"Singer": Spot("Singer", 0, -1.5),
               "Bass": Spot("Bass", 2, 0)})


def crowd(columns=40, rows=12, name="Lamp", step=0.5):
    fixtures = []
    for n in range(columns * rows):
        fixture = lamp(f"{name} {n}", (n % columns - columns / 2) * step,
                       n // columns - rows / 2, 4.0, group=f"G{n % 12}")
        fixture.universe, fixture.address = 1 + n // 125, n * 4 % 500 + 1
        fixtures.append(fixture)
    return Configuration(fixtures=fixtures, groups=groups_of(fixtures),
                         stage_width=columns * step + 2,
                         stage_height=rows + 2.0)


class TestTheChecker:
    """It finds what it looks for."""

    @pytest.mark.parametrize("other, there", [
        (QRectF(5, 5, 10, 10), True), (QRectF(10, 0, 10, 10), False),
        (QRectF(2, 2, 2, 2), True), (QRectF(30, 0, 2, 2), False),
        # In the corner of the box around it, but beside it.
        (QPolygonF([QPointF(14, 0), QPointF(20, 6), QPointF(6, 20),
                    QPointF(0, 14)]), True),
        (QPolygonF([QPointF(22, 0), QPointF(28, 6), QPointF(6, 28),
                    QPointF(0, 22)]), False)])
    def test_areas(self, other, there):
        box = QRectF(0, 0, 10, 10)
        assert on_each_other(corners(box), corners(other)) == there
        assert on_each_other(corners(other), corners(box)) == there

    def test_a_bad_page(self, qapp, monkeypatch):
        """Texts that take the first place, whatever is there."""
        monkeypatch.setattr(Shapes, "near", lambda self, box: [])
        monkeypatch.setattr(Shapes, "is_taken", lambda self, shape: False)
        config = Configuration(stage_height=6.0, fixtures=[
            lamp(f"A long name {n}", n * 0.3, y, 1.0)
            for n in range(3) for y in (0.0, -0.4, -2.75)])
        found = "\n".join(overlaps(draw(config)))
        assert "'A long name 0' lies on 'A long name 1'" in found
        assert "lies on the lamp" in found
        assert "lies on the edge of the stage" in found


class TestNothingLiesOnATextAnywhere:
    """Finding 18."""

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("kind", ("rigs", "shows"))
    @pytest.mark.parametrize("name", DEMOS)
    def test_the_demos(self, qapp, letters, name, kind, paper):
        sheet = draw(load(kind, name), paper)
        assert overlaps(sheet) == []
        # And everything has found a place.
        assert sheet.plot.unlabelled == unnamed_lamps(sheet) == 0
        assert not sheet.plot.unnamed
        if letters == ("Barlow", 1.0):
            assert not sheet.plot.incomplete

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("name", DEMOS)
    def test_in_german(self, german, name, paper):     # noqa: F811
        sheet = draw(load("rigs", name), paper)
        assert "Gruppen" in {text.text for text in sheet.texts}
        assert overlaps(sheet) == []
        assert not sheet.plot.unlabelled

    @pytest.mark.parametrize("seed", range(24))
    def test_any_rig(self, qapp, letters, seed):
        sheet = draw(rig(seed), ("A4", "A3", "A2")[seed % 3])
        assert overlaps(sheet) == []
        assert sheet.plot.unlabelled == unnamed_lamps(sheet)

    @pytest.mark.parametrize("seed", range(6))
    def test_any_rig_in_german(self, german, seed):     # noqa: F811
        assert overlaps(draw(rig(seed + 100))) == []

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    def test_a_crowd(self, qapp, paper):
        sheet = draw(crowd(20, 6), paper)
        assert overlaps(sheet) == []
        assert sheet.plot.unlabelled == unnamed_lamps(sheet)

    def test_hidden_layers_and_many_notes(self, qapp):
        config = rig(3)
        config.stage_layers = [StageLayer("Air", 4.0, visible=False)]
        config.spots["House"] = Spot("House", 0, -90)
        assert overlaps(draw(config)) == []


class TestLessBeforeNothing:
    """What is left out is the least important first, and it is said."""

    def test_the_page_says_how_many(self, qapp):
        sheet = draw(crowd())
        plot = sheet.plot
        note = next(text.text for text in sheet.texts
                    if "No room for a label" in text.text)
        assert plot.unlabelled == unnamed_lamps(sheet) > 0
        assert f"No room for a label: {plot.unlabelled} lamps" in note
        assert f"Label not complete: {plot.incomplete} lamps" in note

    def test_nothing_to_say(self, qapp):
        texts = [text.text for text in draw(crowd(5, 3, step=2.0)).texts]
        assert not any("label" in text.lower() for text in texts)

    def test_in_this_order(self, qapp):
        """Letters of the groups, height, name, and the address last."""
        for placed in draw(crowd(), "A3").plot.captions:
            what = {cell.what for line in placed.offer.caption.lines
                    for cell in line}
            assert "address" in what
            assert "name" in what or not what & {"group", "height"}
            assert "height" in what or "group" not in what
            assert placed.offer.complete == (
                what == {"group", "name", "address", "height"})

    def test_a_lamp_without_the_rest_is_complete(self, qapp):
        """No group, and the legend has its height."""
        config = Configuration(
            fixtures=[lamp("A", 0, 0, 4.0, layer="Air")],
            stage_layers=[StageLayer("Air", 4.0)])
        plot = draw(config).plot
        assert not plot.incomplete

    def test_other_names_are_counted_too(self, qapp, monkeypatch):
        """A mark in the middle of a heap of lamps."""
        from gui import stage_plot
        monkeypatch.setattr(stage_plot, "REACH_MM", 6.0)
        sheet = draw(Configuration(
            fixtures=[lamp(f"{n}", n * 0.21 - 1.0, m * 0.21 - 1.0, 4.0)
                      for n in range(10) for m in range(10)],
            spots={"In the middle": Spot("In the middle", 0, 0)}))
        assert sheet.plot.unnamed == 1
        assert any("Other names left out: 1" in text.text
                   for text in sheet.texts)


class TestLongNames:

    @pytest.mark.parametrize("name, end", [
        ("Front Par LED 18x12W RGBW 12", " 12"),
        ("Front_Par_LED_18x12W_RGBW_12", "12"),
        ("The one lamp with a really very long name in this rig #7", " #7")])
    @pytest.mark.parametrize("width", (13, 20, 30))
    def test_the_end_stays(self, qapp, letters, name, end, width):
        sheet = Sheet(1188, 840, 4)
        text = sheet.shortened(name, 2.5, False, width * sheet.tm)
        assert text.endswith(end)
        assert sheet.width_of(text, 2.5) <= width * sheet.tm
        assert text == name or "…" in text

    def test_a_short_one_is_whole(self, qapp):
        sheet = Sheet(1188, 840, 4)
        assert sheet.shortened("Spot 1", 2.5, False, 99) == "Spot 1"

    def test_on_the_page(self, qapp):
        config = Configuration(fixtures=[
            lamp(f"The one lamp with a really very long name {n}",
                 n * 0.8 - 4, 0, 4.0) for n in range(11)])
        sheet = draw(config)
        names = [text.text for text in sheet.texts if "…" in text.text]
        assert {re.search(r"\d+$", name)[0] for name in names} == {
            str(n) for n in range(11)}
        assert overlaps(sheet) == []


class TestSize:
    """Finding 54: 6 pt, also on A2."""

    def test_it_grows_with_the_paper(self, qapp):
        sizes = []
        for wide, high, _page in PAPER_PRESETS.values():
            sheet = Sheet(wide * 10, high * 10, 10)
            sizes.append(sheet.font(2.5).pixelSize() / 10)
        assert sizes[0] == 2.5
        assert 1.1 < sizes[1] / sizes[0] < 1.3
        assert 1.3 < sizes[2] / sizes[0] < 1.5

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    def test_the_address_is_bold_and_large_enough(self, qapp, paper):
        plot = draw(Configuration(fixtures=[lamp("A", 0, 0)]), paper).plot
        cell, = (cell for line in plot.captions[0].offer.caption.lines
                 for cell in line if cell.what == "address")
        assert cell.bold
        # 7 pt of 0.353 mm.
        assert cell.size * plot.sheet.tm / plot.sheet.mm >= 7 * 0.3527

    def test_no_text_of_a_lamp_is_below_6_pt(self, qapp):
        plot = draw(load("rigs", "band_midsize")).plot
        assert all(cell.size >= 5.9 * 0.3527
                   for placed in plot.captions
                   for line in placed.offer.caption.lines for cell in line
                   if cell.what != "sign" and cell.text)

    @pytest.mark.parametrize("size", (2.1, 2.5, 3.0))
    def test_a_line_is_as_high_as_its_font(self, qapp, letters, size):
        sheet = Sheet(1188, 840, 4)
        assert sheet.line_of(size) >= QFontMetricsF(sheet.font(size)).height()


class TestPlaces:
    """How a place is found, without a plot."""

    ANCHOR = QRectF(100, 100, 20, 20)
    PAGE = QRectF(0, 0, 400, 400)

    def find(self, *taken, page=PAGE, kind="text", **more):
        sheet = Sheet(1188, 840, 4)
        caption = Caption(sheet, [[Cell("name", "Lamp 1", 2.5)]])
        shapes = Shapes(50)
        for shape in taken:
            shapes.add(kind, shape)
        return Places(shapes, page, sheet.tm).find(Label(
            "me", self.ANCHOR, [Offer(caption, 0.0)], 26.0, **more))

    def test_below_when_free(self, qapp):
        placed = self.find()
        assert placed.line is None and placed.box.top() > 120
        assert placed.box.center().x() == pytest.approx(110)

    def test_above_when_below_is_taken(self, qapp):
        assert self.find(QRectF(50, 122, 120, 20)).box.bottom() < 100

    def test_not_off_the_page(self, qapp):
        assert self.find(page=QRectF(0, 0, 400, 125)).box.bottom() < 100

    def test_further_away_with_a_line(self, qapp):
        around = [QRectF(60, 121, 100, 20), QRectF(60, 79, 100, 20),
                  QRectF(121, 95, 60, 30), QRectF(39, 95, 60, 14)]
        placed = self.find(*around)
        assert placed.line is not None
        assert self.ANCHOR.adjusted(-0.1, -0.1, 0.1, 0.1).contains(
            placed.line.p1())
        assert placed.box.adjusted(-0.1, -0.1, 0.1, 0.1).contains(
            placed.line.p2())
        for box in around:
            assert not on_each_other(corners(box), corners(placed.box))

    def test_shut_in(self, qapp):
        assert self.find(self.PAGE) is None

    def test_a_truss_only_when_there_is_nothing_else(self, qapp):
        below = QRectF(0, 121, 400, 60)
        assert self.find(below, kind="metal").box.bottom() < 100
        assert self.find(self.PAGE, kind="metal") is not None

    def test_what_is_turned_is_no_box(self, qapp):
        """The corner of the box around a turned truss is free."""
        shapes = Shapes(50)
        shapes.add("metal", QPolygonF([QPointF(0, 0), QPointF(10, 0),
                                       QPointF(200, 190), QPointF(190, 190)]))
        assert not shapes.under(QRectF(150, 10, 20, 20))
        assert shapes.under(QRectF(90, 90, 20, 20))
        assert not shapes.under(QRectF(90, 90, 20, 20), kinds=("text",))
        assert not shapes.cost(QRectF(150, 10, 20, 20))
        assert shapes.cost(QRectF(90, 90, 20, 20)) \
            == plot_sheet.SOFT["metal"]

    def test_neighbours_make_room(self, qapp):
        """The back row of festival_mainstage at A4: with the first come first
        served one in five lost its name beside an empty stage."""
        sheet = draw(load("rigs", "festival_mainstage"))
        assert not sheet.plot.incomplete

    def test_the_text_of_a_truss_gives_way(self, qapp):
        """A long one above a row of lamps left four of them without a text,
        with an empty stage behind it."""
        fixtures = [lamp(f"Front Par LED 18x12W RGBW {n}",
                         n * 0.5 - 2.25, y, 4.0, "WASH")
                    for n in range(10) for y in (0.0, 0.5)]
        for n, fixture in enumerate(fixtures):
            fixture.address = 9 * n + 1
        config = Configuration(
            fixtures=fixtures, stage_width=8.0, stage_height=6.0,
            stage_elements=[StageElement(
                "truss-straight", 0, y, width=5.5, depth=0.3, z_height=4.0,
                label=f"The long one at the back {y:g}")
                for y in (0.0, 0.5)])
        sheet = draw(config)
        assert unnamed_lamps(sheet) == sheet.plot.unnamed == 0
        assert overlaps(sheet) == []
        texts = {text.text for text in sheet.texts}
        for y in ("0", "0.5"):
            assert any(text.startswith(f"The long one at the back {y} ·")
                       for text in texts)

    def test_a_line_reaches_a_round_or_turned_lamp(self, qapp):
        """Not only the box around it."""
        found = 0
        for seed in range(12):
            plot = draw(rig(seed)).plot
            for placed in plot.captions:
                if placed.line is None:
                    continue
                symbol, = (s for s in plot.symbols
                           if s.stack is placed.label.owner)
                start = placed.line.p1()
                assert symbol.outline.intersects(
                    QRectF(start, start).adjusted(-1, -1, 1, 1))
                found += symbol.stack.top.fixture.type == "PAR"
        assert found > 3

    def test_a_line_ends_at_its_own_lamp(self, qapp):
        for seed in range(6):
            plot = draw(rig(seed)).plot
            for placed in plot.captions:
                if placed.line is None:
                    continue
                symbol, = (s for s in plot.symbols
                           if s.stack is placed.label.owner)
                near = 2 * plot.sheet.mm
                assert symbol.box().adjusted(-near, -near, near, near) \
                    .contains(placed.line.p1())
                assert QLineF(placed.line.p2(), placed.box.center()).length() \
                    <= max(placed.box.width(), placed.box.height())

    def test_a_mark_on_a_lamp_has_its_name(self, qapp):
        """In the show band_midsize it was left out."""
        sheet = draw(load("shows", "band_midsize"))
        assert "Crowd" in {text.text for text in sheet.texts}


class TestTheSamePage:

    @pytest.mark.parametrize("seed", (1, 5))
    def test_twice(self, qapp, seed, tmp_path):
        pages = []
        for n in range(2):
            path = tmp_path / f"{n}.png"
            StagePlotRenderer(rig(seed), "x").render(str(path), dpi=100)
            pages.append(path.read_bytes())
        assert pages[0] == pages[1]
