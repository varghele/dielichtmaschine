"""Every text on the printed plot can be read: none lies on another one, on a
lamp or on the outline, none runs off the page, and what has no room is
counted and not left out in silence.

Stage 11 of docs/stage-setup-plan.md, findings 18 and 54. The pages are looked
at by tests/plot_check.py, which knows nothing of how the places are found.
"""

import os
import random
import re

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtGui import QFontMetricsF, QImage, QPainterPath, QPolygonF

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
from tests.unit.test_plot_truth import app_fonts    # noqa: F401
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
        monkeypatch.setattr(Places, "_taken", lambda self, label, free, rows,
                            *more: np.zeros((len(free.costs[rows]), 0), bool))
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

    @pytest.mark.parametrize("seed, paper", [
        # The line of a mark through a lamp's text or line.
        (5240, "A4"), (5319, "A2"), (5057, "A2"), (5077, "A4"),
        # The line of a stack through its number, a number under a lamp.
        (5000, "A4"), (5270, "A4"), (5303, "A4"), (5011, "A4"),
        (5031, "A4"), (5170, "A4"), (5332, "A4"),
        # A text without a line that is nearer to another lamp.
        (5028, "A4"), (5035, "A4")])
    def test_what_a_review_has_found(self, qapp, seed, paper):
        assert overlaps(draw(rig(seed), paper)) == []

    def test_stacks_in_a_row(self, qapp):
        config = Configuration(fixtures=[
            lamp(f"S{n} {k}", n * 0.8 - 2, 0, 1.0 + k * 0.1)
            for n, count in enumerate((30, 14, 3, 8, 2, 20))
            for k in range(count)])
        assert overlaps(draw(config, "A3")) == []

    def test_hidden_layers_and_many_notes(self, qapp):
        config = rig(3)
        config.stage_layers = [StageLayer("Air", 4.0, visible=False)]
        config.spots["House"] = Spot("House", 0, -90)
        assert overlaps(draw(config)) == []


class TestALampUnderAnother:
    """A small one 20 to 28 cm beside a large panel was not on the page."""

    @staticmethod
    def pair(x, y, small="bar"):
        panel = bar("Panel", 0, 0, z=3.0, kind="PIXELBAR", model=(
            "Stairville", "LED Matrix Blinder 5x5"))
        other = bar("Side", x, y, z=0.5, kind="PIXELBAR", model=(
            "Varghele", "LED BAR"), mounting="wall_back") \
            if small == "bar" else lamp("Side", x, y, 0.5)
        other.address = 101
        return Configuration(fixtures=[panel, other], stage_width=10.0,
                             stage_height=8.0)

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("x, y, small", [
        (0.2, 0, "bar"), (0.2, 0.2, "bar"), (0, 0.25, "bar"),
        (0.25, 0, "bar"), (0.25, 0.25, "bar"), (0.28, 0, "bar"),
        (-0.21, 0.05, "par")])
    def test_both_are_there(self, qapp, letters, x, y, small, paper):
        sheet = draw(self.pair(x, y, small), paper)
        assert overlaps(sheet) == []
        assert {"U1.1", "U1.101"} <= {text.text for text in sheet.texts}
        plot = sheet.plot
        assert not plot.unlabelled and not plot.incomplete
        for symbol, above, placed in zip(
                plot.symbols, plot.hidden, sorted(
                    plot.captions, key=lambda one: one.label.owner.top.z)):
            # Beside the panel its text would be that of the panel.
            assert not above or placed.line is not None

    @pytest.mark.parametrize("x, y", [(0.2, 0), (0.2, 0.2), (0, 0.25)])
    def test_its_edge_is_on_the_page(self, qapp, tmp_path, x, y):
        """In the picture, where the panel is."""
        inks = []
        for config in (self.pair(x, y), self.pair(4, 3)):
            path = str(tmp_path / "x.png")
            plot = StagePlotRenderer(config, "x")
            plot.render(path)
            at = plot.sheet.at(x, y)
            half = int(1.2 * plot.sheet.mm)
            image = QImage(path)
            inks.append(sum(
                image.pixelColor(int(at.x()) + n, int(at.y()) + m)
                .lightness() < 90 for n in range(-half, half)
                for m in range(-half, half)))
        assert inks[0] > inks[1] + 60

    def test_the_legend_says_what_the_dashes_are(self, qapp):
        dashed = "Dashed: lamp under another one"
        for config, there in ((self.pair(0.2, 0), True),
                              (self.pair(3, 0), False)):
            assert (dashed in {text.text for text in draw(config).texts}) \
                == there

    def test_most_of_it_must_be_hidden(self, qapp):
        """Two of a size half over each other are both seen well enough."""
        assert not any(draw(Configuration(fixtures=[
            lamp("A", 0, 0, 1.0), lamp("B", 0.21, 0, 2.0)],
            stage_width=8.0), "A2").plot.hidden)


class TestTheNumberOfAStack:

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("x, y", [(0.3, 0.3), (0.3, -0.3), (-0.3, 0.3)])
    def test_no_neighbour_lies_on_it(self, qapp, paper, x, y):
        config = Configuration(fixtures=[
            lamp("Low", 0, 0, 2.0), lamp("High", 0, 0, 4.0),
            lamp("Beside", x, y, 6.0)], stage_width=12.0, stage_height=8.0)
        sheet = draw(config, paper)
        assert overlaps(sheet) == []
        symbol, = (s for s in sheet.plot.symbols if s.count is not None)
        assert not sheet.plot.shapes.under(
            symbol.count, ("lamp", "tick"), but=symbol.stack)


class TestLines:

    def test_the_legend_explains_them_when_there_are_some(self, qapp):
        line = "Thin line: from a text to its place"
        for config, there in ((TestALampUnderAnother.pair(0.2, 0), True),
                              (crowd(3, 2, step=2.0), False)):
            sheet = draw(config)
            assert bool(sheet.plot.leaders) == there
            assert (line in {text.text for text in sheet.texts}) == there

    @pytest.mark.parametrize("name", DEMOS)
    def test_none_goes_far_while_there_is_room(self, qapp, name):
        """The table of a bar in band_midsize stood 50 mm away, because the
        text of its neighbour did not move by 5 mm. In the font of the app:
        in a wider one it can still be so far."""
        from gui.fonts import register_brand_fonts
        register_brand_fonts()
        plot = draw(load("rigs", name)).plot
        assert all(placed.line.length() < 30 * plot.sheet.tm
                   for placed in plot.leaders)

    def test_the_light_has_a_head(self, qapp, tmp_path):
        """So no line to a text looks like it."""
        config = Configuration(fixtures=[bar(mounting="wall_back")])
        plot = StagePlotRenderer(config, "x")
        path = str(tmp_path / "x.png")
        plot.render(path)
        image, tick = QImage(path), plot.symbols[0].ticks[0]

        def across(share):
            at = tick.pointAt(share)
            return sum(image.pixelColor(int(at.x()) + n, int(at.y()))
                       .lightness() < 128 for n in range(-12, 13))
        assert tick.dx() == pytest.approx(0, abs=1e-6)
        assert across(0.6) > 1.6 * across(0.25) > 0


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

    @pytest.mark.parametrize("length", (20, 62, 78, 84, 150))
    @pytest.mark.parametrize("paper", ("A4", "A3"))
    def test_a_long_name_never_cuts_a_number(self, qapp, letters, paper,
                                             length):
        """"No room for a label: 26..." for 265 lamps."""
        self.long_name(paper, length, "{} lamps")

    @pytest.mark.parametrize("length", (62, 150))
    def test_nor_in_german(self, german, length):       # noqa: F811
        self.long_name("A4", length, "{} Lampen")

    def long_name(self, paper, length, amount):
        config = crowd(24, 8)
        layer = "The truss " + "x" * (length - 13) + " 12"
        config.stage_layers = [StageLayer(layer, 4.0, visible=False)]
        for fixture in config.fixtures[:3]:
            fixture.layer = layer
        config.spots["House"] = Spot("House " + "y" * length, 0, -90)
        sheet = draw(config, paper)
        plot = sheet.plot
        # In the title, not in the legend.
        row = min((text for text in sheet.texts
                   if amount.format(3) in text.text),
                  key=lambda text: text.room.top())
        for count in (plot.unlabelled, plot.incomplete):
            assert not count or re.search(rf": {count} [Ll]amp", row.text)
        assert not re.search(r"\d…", row.text)
        assert row.ink[1][0] <= sheet.page.right() - 8 * plot.sheet.mm + 1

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

    @pytest.mark.parametrize("dots", (4, 5.9, 11.81, 14.05))
    @pytest.mark.parametrize("size", (2.1, 2.2, 2.5, 2.8))
    def test_never_smaller_than_it_says(self, qapp, dots, size):
        sheet = Sheet(297 * dots, 210 * dots, dots)
        assert sheet.font(size).pixelSize() >= size * sheet.tm - 1e-6

    def test_a_coarse_picture_says_the_same(self, qapp, tmp_path):
        said = []
        for dpi in (150, 300):
            plot = StagePlotRenderer(rig(8), "x")
            plot.render(str(tmp_path / "x.png"), dpi=dpi)
            said.append([(placed.box, placed.offer.caption.lines)
                         for placed in plot.captions])
        assert said[0] == said[1]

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

    def test_a_line_when_another_lamp_is_nearer(self, qapp):
        """Below its own lamp it would touch the next one."""
        other = QRectF(100, 135, 20, 20)
        assert self.find(other, kind="lamp", strict=True).box.top() < 120
        around = [other, QRectF(100, 65, 20, 20), QRectF(131, 100, 20, 20),
                  QRectF(69, 100, 20, 20)]
        assert self.find(*around, kind="lamp", strict=True).line is not None

    @pytest.mark.parametrize("kind, crossed", [
        ("lamp", True), ("tick", True), ("text", False), ("leader", False),
        ("count", False)])
    def test_what_the_line_of_a_mark_may_cross(self, qapp, kind, crossed):
        """The lamp it lies on, but not the text of that."""
        ring = [QRectF(80, 80, 60, 10), QRectF(80, 130, 60, 10),
                QRectF(80, 80, 10, 60), QRectF(130, 80, 10, 60)]
        sheet = Sheet(1188, 840, 4)
        shapes = Shapes(50)
        for shape in ring:
            shapes.add(kind, shape, "lamp")
        found = Places(shapes, self.PAGE, sheet.tm).find(Label(
            "mark", self.ANCHOR, [Offer(Caption(sheet, [[
                Cell("name", "Singer", 2.5)]]), 0.0)], 26.0,
            passes=["lamp"]))
        assert (found is not None) == crossed

    def test_not_through_its_own_number(self, qapp):
        number = QRectF(80, 121, 60, 10)
        sheet = Sheet(1188, 840, 4)
        shapes = Shapes(50)
        shapes.add("count", number, "me")
        for block in (QRectF(0, 0, 400, 110), QRectF(0, 0, 98, 400),
                      QRectF(122, 0, 278, 400)):
            shapes.add("metal", block)
            shapes.add("text", block)
        assert Places(shapes, self.PAGE, sheet.tm).find(Label(
            "me", self.ANCHOR, [Offer(Caption(sheet, [[
                Cell("name", "1", 2.5)]]), 0.0)], 26.0,
            number=number)) is None

    def test_a_riser_is_not_cut_up(self, qapp):
        """Its text stands beside its outline or wholly inside."""
        rim = QPainterPath()
        rim.addRect(QRectF(60, 121, 100, 60))
        rim.addRect(QRectF(62, 123, 96, 56))
        placed = self.find(rim, kind="rim")
        assert placed.box.bottom() < 100

    def test_a_line_before_a_riser_is_cut_up(self, qapp):
        """The table of a tower lay across the edge of the riser beside it,
        with free stage one centimetre further away."""
        around = QRectF(56, 56, 108, 108)
        placed = self.find(around, kind="rim")
        assert placed.line is not None
        assert not on_each_other(corners(around), corners(placed.box))

    def test_a_limit_that_is_not_the_time(self, qapp, monkeypatch):
        """With next to no work allowed everything still has its first
        place, and the same one each time."""
        from gui import plot_texts
        monkeypatch.setattr(plot_texts, "WORK", 1000)
        pages = [draw(rig(5)) for _ in range(2)]
        assert overlaps(pages[0]) == []
        assert [placed.box for placed in pages[0].plot.captions] \
            == [placed.box for placed in pages[1].plot.captions]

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
