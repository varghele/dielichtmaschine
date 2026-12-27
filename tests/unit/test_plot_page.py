"""The printed plot can be measured and read: usual scales that are true on
the paper, sides and distances, bars in their real size, hanging and standing
lamps, stacks, group letters, and a legend that stays on the page. The size of
a lamp and what counts as one place: test_fixture_size.py.

Stage 11 of docs/stage-setup-plan.md, findings 40 to 43, 46, 52 and 53. What
is true to scale is measured in the finished file, PDF and PNG.
"""

import math
import os
import re
import shutil
import subprocess

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QImage, QPainter

from config.models import (Configuration, FixtureGroup, StageElement,
                           StageLayer)
from gui import plot_lamps, plot_sheet
from gui.plot_legend import GAP, TEXT, Row, Section, flow, shortened
from gui.plot_sheet import bar_length, largest_scale, scales, side_of
from gui.stage_plot import FOOT_MM, PAPER_PRESETS, StagePlotRenderer
from tests.unit.test_plot_truth import app_fonts    # noqa: F401
from tests.unit.test_plot_truth import MM, captions_of, lamp, page
from utils.orientation import MOUNTING_PRESET_ANGLES

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
DEMOS = ("band_midsize", "club_band", "dj_edm", "festival_mainstage",
         "theatre_static")
LED_BAR = ("Varghele", "LED BAR")               # 5 x 100 cm, upright
SUNSTRIP = ("Showtec", "Sunstrip Active")       # 100 x 13 x 8 cm


def bar(name="B", x=0.0, y=0.0, model=SUNSTRIP, mounting="hanging", turn=0.0,
        roll=0.0, kind="SUNSTRIP", **more):
    yaw, pitch, preset_roll = MOUNTING_PRESET_ANGLES[mounting]
    fixture = lamp(name, x, y, kind=kind, mounting=mounting, yaw=yaw + turn,
                   pitch=pitch, roll=preset_roll + roll, **more)
    fixture.manufacturer, fixture.model = model
    return fixture


def demo(name):
    return Configuration.load(os.path.join(
        ROOT, "demos", "rigs", f"{name}.lms"))


def groups_of(fixtures, **more):
    names = dict.fromkeys(name for f in fixtures for name in f.groups)
    return {name: FixtureGroup(name, [f for f in fixtures
                                      if name in f.groups], **more)
            for name in names}


class TestScale:
    """Finding 43: 1:49 fits no ruler."""

    def test_the_largest_usual_one_that_fits(self):
        def size(scale):
            return 10000 / scale, 5000 / scale
        assert largest_scale(size, (200.0, 100.0)) == 50
        assert largest_scale(size, (199.9, 100.0)) == 60
        assert largest_scale(size, (200.0, 99.9)) == 60
        assert largest_scale(size, (9999.0, 9999.0)) == 20
        assert largest_scale(size, (10.0, 5.0)) == 1000

    def test_they_go_on(self):
        found = scales()
        assert [next(found) for _ in range(16)][-4:] == [500, 1000, 1250, 1500]

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("name", DEMOS)
    def test_the_demos(self, qapp, name, paper):
        sheet = page(demo(name), paper)
        plot = sheet.plot
        scale = plot.sheet.scale
        assert scale in plot_sheet.SCALES
        assert f"Scale 1:{scale}" in sheet.texts
        for shape in plot.shapes.of("lamp", "tick", "metal", "edge"):
            assert plot.area.contains(shape.box)
        # The next larger one would not fit.
        larger = [s for s in plot_sheet.SCALES if s < scale]
        if larger:
            plot.sheet.set_scale(larger[-1])
            box = plot._drawn(plot_lamps.stacks(
                plot.config, plot.fixtures()))
            tm = plot.sheet.tm
            assert box.width() + 20 * tm > plot.area.width() \
                or box.height() + 18 * tm > plot.area.height()

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("dpi", (150, 300))
    def test_a_metre_on_the_picture(self, qapp, tmp_path, paper, dpi):
        """The outside of the stage, by the dpi the file itself names."""
        path = tmp_path / "plot.png"
        plot = StagePlotRenderer(Configuration(
            stage_width=10.0, stage_height=6.0))
        plot.render(str(path), paper, dpi)
        image = QImage(str(path))
        per_mm = image.dotsPerMeterX() / 1000
        self._measure(image, per_mm, plot)

    @pytest.mark.skipif(not shutil.which("pdftoppm"), reason="no pdftoppm")
    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    def test_a_metre_on_the_pdf(self, qapp, tmp_path, paper):
        path = tmp_path / "plot.pdf"
        plot = StagePlotRenderer(Configuration(
            stage_width=10.0, stage_height=6.0))
        plot.render(str(path), paper)
        subprocess.run(["pdftoppm", "-r", "300", "-png", "-singlefile",
                        str(path), str(tmp_path / "page")], check=True)
        image = QImage(str(tmp_path / "page.png"))
        self._measure(image, 300 / 25.4, plot)

    @staticmethod
    def _measure(image, per_mm, plot):
        """Between the middles of the lines of the outline, in mm."""
        scale = plot.sheet.scale
        middle = plot.sheet.middle / plot.sheet.mm * per_mm
        # Half a metre beside the lines of the grid and the centre line.
        off = 0.25 * 1000 / scale * per_mm

        def lines(across):
            count = image.width() if across else image.height()
            dark = []
            for n in range(count):
                colour = image.pixelColor(n, int(middle.y() + off)) \
                    if across else image.pixelColor(
                        int(middle.x() + off), n)
                dark.append(max(0.0, 1 - colour.lightnessF() / 0.6))
            return dark

        for across, size in ((True, 10.0), (False, 6.0)):
            dark = lines(across)
            at = middle.x() if across else middle.y()
            half = size / 2 * 1000 / scale * per_mm
            ends = []
            for side in (-1, 1):
                near = range(int(at + side * half - per_mm),
                             int(at + side * half + per_mm))
                weight = sum(dark[n] for n in near)
                ends.append(sum(n * dark[n] for n in near) / weight)
            assert (ends[1] - ends[0]) / per_mm == pytest.approx(
                size * 1000 / scale, abs=0.1)

    @pytest.mark.parametrize("metre, room, length", [
        (20, 44, 2.0), (50, 44, 0.5), (45, 44, 0.5), (4, 44, 10.0),
        (2, 44, 20.0), (500, 44, 0.05)])
    def test_the_length_of_the_bar(self, metre, room, length):
        assert bar_length(metre, room) == length

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("width, height", [
        (1.0, 1.0), (4.0, 3.0), (8.0, 6.0), (60.0, 40.0)])
    def test_the_bar_is_always_at_the_same_place(
            self, qapp, monkeypatch, paper, width, height):
        """club_band at A2: it ended at the edge of the paper (52)."""
        filled = []
        from tests.unit.test_plot_truth import Paper
        fill = Paper.fillRect
        monkeypatch.setattr(Paper, "fillRect", lambda self, box, colour:
                            filled.append((QRectF(box), QColor(colour)))
                            or fill(self, box, colour), raising=False)
        sheet = page(Configuration(stage_width=width, stage_height=height),
                     paper)
        bar_box = [box for box, colour in filled if colour.lightness() < 60
                   and box.height() < 2 * MM][-1]
        wide, high = (mm * MM for mm in PAPER_PRESETS[paper][:2])
        tm = sheet.plot.sheet.tm
        assert bar_box.left() == pytest.approx(
            sheet.plot.area.right() + 4 * MM)
        assert bar_box.top() == pytest.approx(
            high - 8 * MM - (FOOT_MM - 7.5) * tm)
        assert 15 * tm < bar_box.width() <= 42 * tm
        assert bar_box.right() + 4 * tm < wide - 6 * MM
        length = bar_box.width() / sheet.plot.sheet.metre
        assert f"{round(length, 3):g} m" in sheet.texts


class TestSides:
    """Finding 46 and decision 9: as the performer sees them."""

    def test_by_the_coordinate_document(self):
        """The audience is at negative Y, Z is up, the frame is
        right-handed: so the right hand of somebody who looks at the audience
        points to negative X."""
        with open(os.path.join(
                ROOT, "docs", "coordinate-frames-and-orientation.md"),
                encoding="utf-8") as file:
            text = file.read().split("**Stage frame**")[1].split("**Scene")[0]
        assert "**The audience is at negative Y.**" in text
        assert "`+Z` up" in text and "Right-handed." in text
        forward, up = (0, -1, 0), (0, 0, 1)
        right = tuple(forward[(n + 1) % 3] * up[(n + 2) % 3]
                      - forward[(n + 2) % 3] * up[(n + 1) % 3]
                      for n in range(3))
        assert right == (-1, 0, 0)
        assert side_of(right[0]) == "SR" and side_of(-right[0]) == "SL"
        assert side_of(0.0) == ""

    def test_stage_right_is_at_the_left_of_the_page(self, qapp):
        sheet = page(Configuration(fixtures=[lamp("A", 0, 0)]))
        stage = sheet.plot._stage_rect()
        assert sheet.texts["STAGE RIGHT"].right() < stage.left()
        assert sheet.texts["STAGE LEFT"].left() > stage.right()
        assert sheet.texts["▼  AUDIENCE  ▼"].top() > stage.bottom()

    def test_the_numbers(self, qapp):
        """Across from the centre line to both sides, depth from the front
        edge, also in front of it."""
        config = Configuration(fixtures=[lamp("Front", 1, -5.2)],
                               stage_width=8.0, stage_height=7.0)
        sheet = page(config)
        plot = sheet.plot
        stage, metre = plot._stage_rect(), plot.sheet.metre
        middle = plot.sheet.middle.x()
        assert sheet.texts["CL"].center().x() == pytest.approx(middle)
        # The last ones drawn are those across: 4 is at both sides.
        assert abs(sheet.texts["4"].center().x() - middle) \
            == pytest.approx(4 * metre)
        for text, depth in (("7", 7), ("6", 6), ("-1", -1)):
            assert sheet.texts[text].center().y() == pytest.approx(
                stage.bottom() - depth * metre)
        assert "-4" not in sheet.texts

    def test_the_numbers_keep_off_what_is_there(self, qapp):
        config = Configuration(
            fixtures=[lamp("L", -5.3, 0), lamp("B", 0, 3.3)],
            stage_elements=[StageElement("truss-straight", 0, 3.4, width=9.0,
                                         depth=0.3)])
        sheet = page(config)
        plot = sheet.plot
        for text in ("CL", "1", "-1", "STAGE RIGHT", "STAGE LEFT"):
            if text in sheet.texts:
                assert not plot.shapes.under(
                    sheet.texts[text], ("lamp", "metal")), text

    @pytest.mark.parametrize("element, text", [
        (("truss-straight", 0, 2, 0, 8, 0.3), "D 6 m"),
        (("truss-straight", -1.5, 2, 90, 4, 0.3), "D 6 m · SR 1.5 m"),
        (("truss-tower", 5.5, -4.5, 0, 0.5, 0.5), "D -0.5 m · SL 5.5 m"),
        (("truss-circle", 0.004, 0, 0, 3, 3), "D 4 m"),
        # The joint: 1.35 m to the back and to the left of the middle.
        (("truss-corner", 0, 0, 0, 3, 3), "D 5.35 m · SR 1.35 m"),
        (("truss-corner", 0, 0, 90, 3, 3), "D 5.35 m · SL 1.35 m"),
        (("truss-corner", 0, 0, 180, 3, 3), "D 2.65 m · SL 1.35 m")])
    def test_where_a_truss_is(self, qapp, element, text):
        kind, x, y, turn, width, depth = element
        config = Configuration(stage_elements=[StageElement(
            kind, x, y, turn, width, depth)], stage_height=8.0)
        sheet = page(config)
        assert any(t == text or t.endswith(f" · {text}") for t in sheet.texts)
        assert "D = truss middle to front edge" in sheet.texts
        assert ("SR, SL = truss middle to centre line" in sheet.texts) == (
            " · " in text)


class TestBars:
    """Finding 42: every bar was 11 mm long at any scale."""

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("fixture, across, deep", [
        (bar(), 1.0, 0.13),
        (bar(turn=30), 1.0, 0.13),
        (bar(mounting="wall_back"), 1.0, 0.08),
        # As the 3D view has it: a body that is long in its height.
        (bar(model=LED_BAR, mounting="standing", kind="PIXELBAR"), 0.05, 1.0),
        # Upright: its foot.
        (bar(model=LED_BAR, mounting="wall_back", kind="PIXELBAR"),
         0.05, 0.05),
        (bar(mounting="wall_back", roll=60), 0.5 + 0.13 * 0.75 ** 0.5, 0.08)])
    def test_the_real_size(self, qapp, paper, fixture, across, deep):
        plot = page(Configuration(fixtures=[fixture]), paper).plot
        body, metre = plot.symbols[0].body, plot.sheet.metre
        least = plot_lamps.BAR_MM * MM
        assert body.width() == pytest.approx(max(across * metre, least))
        assert body.height() == pytest.approx(max(deep * metre, least))

    @pytest.mark.parametrize("turn", (0, 30, 90))
    def test_it_lies_as_it_is_turned(self, qapp, turn):
        plot = page(Configuration(fixtures=[bar(turn=turn)])).plot
        symbol, = plot.symbols
        end = symbol.turn.map(QPointF(1, 0)) - symbol.turn.map(QPointF(0, 0))
        assert abs(end.x()) == pytest.approx(abs(math.cos(
            math.radians(turn))))

    def test_other_lamps_keep_a_symbol_that_can_be_read(self, qapp):
        plot = page(Configuration(fixtures=[lamp("A", 0, 0)],
                                  stage_width=60.0)).plot
        assert plot.symbols[0].body.width() == plot_lamps.SYMBOL_MM * MM


class TestHangingAndStanding:
    """Finding 41."""

    @staticmethod
    def symbol(mounting, kind="PAR", **more):
        yaw, pitch, roll = MOUNTING_PRESET_ANGLES[mounting]
        tilt = more.pop("tilt", 0)
        fixture = lamp("L", 0, 0, kind=kind, mounting=mounting, yaw=yaw,
                       pitch=pitch + tilt, roll=roll, **more)
        return page(Configuration(fixtures=[fixture])).plot.symbols[0]

    @pytest.mark.parametrize("kind", ("PAR", "MH", "BAR"))
    def test_told_apart_without_colour(self, qapp, kind):
        hangs, stands = (self.symbol(m, kind) for m in (
            "hanging", "standing"))
        assert not hangs.ticks and not stands.ticks
        edge = (stands.outline.boundingRect().width()
                - hangs.outline.boundingRect().width()) / 2
        assert edge == pytest.approx(plot_lamps.EDGE_MM * MM)

    @pytest.mark.parametrize("mounting", ("hanging", "standing"))
    def test_a_tilted_one_has_its_line(self, qapp, mounting):
        symbol = self.symbol(mounting, tilt=20)
        assert len(symbol.ticks) == 1
        assert symbol.stack.top.stands == (mounting == "standing")

    def test_the_light_of_one_with_its_own_angles_counts(self, qapp):
        up = lamp("L", 0, 0, mounting="hanging", pitch=-90.0, roll=20.0)
        assert page(Configuration(fixtures=[up])).plot.symbols[
            0].stack.top.stands

    def test_angles_nobody_has_set(self, qapp):
        """As after saving and loading."""
        unset = lamp("L", 0, 0, mounting="standing")
        symbol = page(Configuration(fixtures=[unset])).plot.symbols[0]
        assert symbol.stack.top.stands and not symbol.ticks

    def test_the_legend_has_what_is_there(self, qapp):
        down = "Hangs, shines straight down"
        up = "Stands (double edge), shines up"
        side = "Arrow: the light goes to this side"

        def legend(*mountings):
            return {down, up, side} & set(page(Configuration(fixtures=[
                bar(m, n, 0, mounting=m)
                for n, m in enumerate(mountings)])).texts)
        assert legend("hanging") == {down}
        assert legend("standing", "wall_back") == {up, side}
        assert legend("hanging", "standing", "wall_left") == {down, up, side}


class TestStacks:
    """Finding 40: four names around one symbol."""

    def tower(self, count=4, x=-4.0, **more):
        lamps = [lamp(f"T{x:g} {n}", x, 0, 1.0 + n, "MH",
                      mounting="wall_left", yaw=90.0, **more)
                 for n in range(count)]
        for n, fixture in enumerate(lamps):
            fixture.address = n * 10 + 1
        return lamps

    def test_from_the_top_down(self, qapp):
        fixtures = self.tower()
        fixtures[2].number = 7
        plot = page(Configuration(
            fixtures=fixtures, groups=groups_of(fixtures))).plot
        symbol, = plot.symbols
        assert len(symbol.ticks) == 1       # all go to the same side
        (caption, box), = captions_of(plot)
        assert [[cell.text for cell in line] for line in caption.lines] == [
            ["H 4 m", "A", "T-4 3", "U1.31"], ["H 3 m", "A", "7", "U1.21"],
            ["H 2 m", "A", "T-4 1", "U1.11"], ["H 1 m", "A", "T-4 0", "U1.1"]]
        assert not plot.shapes.under(box, ("lamp", "tick"))

    def test_who_stands_and_who_hangs(self, qapp):
        fixtures = [bar("Up", mounting="standing", z=0.2),
                    bar("Down", mounting="hanging", z=4.0)]
        (caption, _box), = captions_of(page(
            Configuration(fixtures=fixtures)).plot)
        assert [[cell.text for cell in line if cell.what == "sign"]
                for line in caption.lines] == [["hangs"], ["stands"]]

    def test_where_the_light_of_each_goes(self, qapp):
        """All of them hung on the symbol of the top one, and three had the
        sign for "shines straight down"."""
        mountings = ("hanging", "wall_left", "wall_right", "standing")
        plot = page(Configuration(fixtures=[
            bar(m, mounting=m, z=4.0 - n) for n, m in enumerate(
                mountings)])).plot
        assert not plot.symbols[0].ticks
        (caption, _box), = captions_of(plot)
        signs = [(cell.text, cell.light) for line in caption.lines
                 for cell in line if cell.what == "sign"]
        assert [text for text, _light in signs] == [
            "hangs", "hangs", "hangs", "stands"]
        down, left, right, up = [light for _text, light in signs]
        assert down is None and up is None
        assert abs((left - right) % 360 - 180) < 1
        assert left == plot_lamps.lamp_of(plot.config, plot.config.fixtures[
            1]).light

    def test_only_the_light_of_the_top_one_at_the_symbol(self, qapp):
        plot = page(Configuration(fixtures=[
            bar("Up", mounting="wall_left", z=4.0),
            bar("Low", mounting="wall_back", z=1.0)])).plot
        symbol, = plot.symbols
        assert len(symbol.ticks) == 1
        # Both hang: the table has to say it all the same.
        (caption, _box), = captions_of(plot)
        assert [cell.light is not None for line in caption.lines
                for cell in line if cell.what == "sign"] == [True, True]
        light = plot_lamps.lamp_of(plot.config, plot.config.fixtures[0]).light
        # A line of Qt counts its angle the other way round.
        assert math.cos(math.radians(
            symbol.ticks[0].angle() + light)) == pytest.approx(1)

    @pytest.mark.parametrize("light", (None, 0, 45, 90, 180, 270))
    @pytest.mark.parametrize("stands", (True, False))
    def test_a_sign_stays_in_its_row(self, qapp, stands, light):
        sheet = plot_sheet.Sheet(1188, 840, 10)
        cells = [plot_lamps.Cell("sign", "stands" if stands else "hangs", 0,
                                 light=light)]
        caption = plot_lamps.Caption(sheet, [cells], True)
        image = QImage(200, 200, QImage.Format.Format_ARGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        try:
            plot_lamps.draw_sign(painter, sheet, QPointF(100, 100), stands,
                                 light)
        finally:
            painter.end()
        dark = [(x, y) for x in range(200) for y in range(200)
                if image.pixelColor(x, y).lightness() < 128]
        half = caption._row / 2 + 1
        assert dark and all(abs(x - 100) <= half and abs(y - 100) <= half
                            for x, y in dark)

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    def test_long_ones_side_by_side(self, qapp, paper):
        config = Configuration(fixtures=[
            f for x in (-3.0, 0.0, 3.0) for f in self.tower(30, x)])
        plot = page(config, paper).plot
        boxes = [box for _caption, box in captions_of(plot)]
        assert len(boxes) == 3
        for n, box in enumerate(boxes):
            assert plot.area.contains(box)
            assert box.height() < 50 * plot.sheet.tm
            assert not any(box.intersects(other) for other in boxes[:n])


class TestGroups:
    """Finding 53: nine groups become the same grey."""

    def test_by_name_not_by_the_order_in_memory(self):
        """Saving sorts the groups: the letters must not change with it."""
        names = ["Truss 10", "front", "Truss 2", "Back"]
        one, other = (Configuration(groups={
            name: FixtureGroup(name, []) for name in order})
            for order in (names, sorted(names)))
        assert plot_lamps.group_letters(one) == \
            plot_lamps.group_letters(other) == {
                "Back": "A", "front": "B", "Truss 2": "C", "Truss 10": "D"}

    def test_more_than_the_alphabet(self):
        config = Configuration(groups={
            f"G{n}": FixtureGroup(f"G{n}", []) for n in range(100)})
        letters = plot_lamps.group_letters(config)
        assert len(set(letters.values())) == 100
        assert letters["G23"] == "Z" and letters["G24"] == "AA"
        assert not set("".join(letters.values())) & set("IO")

    def test_in_a_box_of_its_own(self, qapp):
        """Never a part of the number or the address."""
        fixture = lamp("Par 1", 0, 0, group="Front")
        fixture.groups.append("All")
        plot = page(Configuration(
            fixtures=[fixture], groups=groups_of([fixture]))).plot
        (caption, _box), = captions_of(plot)
        assert [(c.what, c.text) for c in caption.lines[0]] == [
            ("group", "B"), ("group", "A"), ("name", "Par 1")]

    def test_a_hidden_group_keeps_its_letter(self, qapp):
        fixtures = [lamp("A", 0, 0, group="Air", layer="L"),
                    lamp("B", 1, 0, group="Floor")]
        config = Configuration(
            fixtures=fixtures, groups=groups_of(fixtures),
            stage_layers=[StageLayer("L", 4.0, visible=False)])
        (caption, _box), = captions_of(page(config).plot)
        assert caption.lines[0][0].text == "B"
        texts = page(config).texts
        assert "Floor (1)" in texts and "Air (1)" not in texts

    @pytest.mark.parametrize("colour", ("#000000", "#ffffff", "#202080",
                                        "#d0d040", "#cc4444", "#44cc88"))
    def test_read_in_grey(self, colour):
        ink = plot_lamps.ink_on(QColor(colour))
        grey = [QColor(c).convertTo(QColor.Spec.Rgb) for c in (ink, colour)]
        light = [0.299 * c.redF() + 0.587 * c.greenF() + 0.114 * c.blueF()
                 for c in grey]
        assert abs(light[0] - light[1]) > 0.4


class TestLegend:
    """Finding 52: with 40 groups the layers were gone."""

    ROWS = [Row(str(n)) for n in range(30)]

    def test_columns(self):
        columns = flow([Section("A", self.ROWS[:6]),
                        Section("B", self.ROWS[:3])], 8)
        assert [[row if isinstance(row, str) else row.name
                 for _at, row in column] for column in columns] == [
            ["A", "0", "1", "2", "3", "4", "5"], ["B", "0", "1", "2"]]
        assert columns[1][0][0] == 0
        assert flow([Section("A", self.ROWS[:1]), Section(
            "B", self.ROWS[:1])], 8)[0][2][0] == 2 + GAP

    @pytest.mark.parametrize("most", (1, 2, 3))
    @pytest.mark.parametrize("rows", (9, 14, 31))
    def test_the_rest_is_counted(self, rows, most):
        sections = [Section("A", self.ROWS), Section("B", self.ROWS[:9]),
                    Section("C", self.ROWS[:3], may_end=False)]
        cut = shortened(sections, rows, most)
        if rows * most >= 9:
            assert len(flow(cut, rows)) <= most
        assert cut[2].rows == sections[2].rows
        for before, after in zip(sections, cut):
            last = re.fullmatch(r"and (\d+) more", after.rows[-1].rest)
            shown = len(after.rows) - bool(last)
            assert shown + int(last[1] if last else 0) == len(before.rows)
            assert not last or int(last[1]) > 1

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("groups, layers", [(5, 2), (40, 30), (150, 80)])
    def test_everything_stays_on_the_page(self, qapp, paper, groups, layers):
        fixtures = [lamp(f"L{n}", n % 10 - 5, n % 7 - 3, 1.0,
                         group=f"A rather long name of a group of lamps {n}",
                         layer=f"Layer {n % layers}")
                    for n in range(groups)]
        config = Configuration(
            fixtures=fixtures, groups=groups_of(
                fixtures, lighting_role="movement"),
            stage_layers=[StageLayer(f"Layer {n}", 1.0 + n, visible=n > 0)
                          for n in range(layers)])
        sheet = page(config, paper)
        inside = sheet.sheet.adjusted(8 * MM, 8 * MM, -8 * MM, -8 * MM)
        foot = sheet.sheet.bottom() - 8 * MM \
            - FOOT_MM * sheet.plot.sheet.tm
        for text in ("Groups", "Layers", "Not shown", "Signs",
                     "Hangs, shines straight down"):
            assert text in sheet.texts
        legend = [box for text, box in sheet.texts.items()
                  if box.left() > sheet.plot.area.right()
                  and box.top() >= sheet.plot.area.top() and "Scale" not in text
                  and box.top() < foot]
        assert all(inside.contains(box.adjusted(0, 0, -0.01, 0))
                   and box.bottom() <= foot + 0.01 for box in legend)
        assert sheet.plot.area.width() > 0.4 * sheet.sheet.width()
        rest = [int(t.split()[1]) for t in sheet.texts
                if re.fullmatch(r"and \d+ more", t)]
        shown = sum(t.endswith("movement)") for t in sheet.texts)
        assert shown + (max(rest) if rest else 0) >= groups - 5

    @pytest.mark.parametrize("family", ("Barlow", "DejaVu Sans", "Serif"))
    def test_a_long_name_keeps_number_and_count(
            self, qapp, monkeypatch, family):
        """Also in the wider fonts of another system."""
        make = plot_sheet.Sheet.font

        def font(self, *args, **more):
            found = make(self, *args, **more)
            found.setFamily(family)
            return found
        monkeypatch.setattr(plot_sheet.Sheet, "font", font)
        name = "The movers on the truss at the very back of the stage 12"
        fixture = lamp("A", 0, 0, group=name)
        sheet = page(Configuration(fixtures=[fixture],
                                   groups=groups_of([fixture])))
        text, = (t for t in sheet.texts if t.endswith("12 (1)"))
        assert text.startswith("The") and "…" in text
        assert sheet.plot.sheet.width_of(text, TEXT) <= \
            sheet.texts[text].width()


class TestShapes:
    """Everything that is drawn can be asked for, so that a text can keep off
    it (test_plot_texts.py)."""

    def test_all_kinds(self, qapp):
        from config.models import Spot
        fixtures = [lamp("A", 0, 0), *TestStacks().tower()]
        config = Configuration(
            fixtures=fixtures, spots={"Singer": Spot("Singer", 0, -1)},
            stage_elements=[
                StageElement("truss-straight", 0, 2, width=4, depth=0.3),
                StageElement("riser", 2, 0, width=1, depth=1)])
        plot = page(config, show_marks=True).plot
        kinds = {shape.kind for shape in plot.shapes.all}
        assert kinds >= {"lamp", "count", "tick", "metal", "element",
                         "rim", "edge",
                         "centre", "mark", "text"}
        assert kinds <= set(plot.shapes.KINDS)
        # Each is something a text keeps off, always or if it can.
        assert plot_sheet.SOLID | set(plot_sheet.SOFT) == set(
            plot.shapes.KINDS)
        assert not plot_sheet.SOLID & set(plot_sheet.SOFT)

    def test_the_same_page_twice(self, qapp, tmp_path):
        paths = [tmp_path / f"{n}.png" for n in range(2)]
        for path in paths:
            StagePlotRenderer(demo("festival_mainstage"), "x").render(
                str(path), dpi=100)
        assert paths[0].read_bytes() == paths[1].read_bytes()

    def test_a_large_rig_does_not_take_long(self, qapp, tmp_path, steps):
        fixtures = [lamp(f"Lamp {n}", n % 40 * 0.5 - 10, n // 40 - 6.0,
                         4.0, group=f"G{n % 12}", number=n % 40 + 1)
                    for n in range(480)]
        config = Configuration(fixtures=fixtures, groups=groups_of(fixtures),
                               stage_width=22.0, stage_height=14.0)
        StagePlotRenderer(config, "x").render(str(tmp_path / "x.pdf"), "A3")
        assert 0 < steps() < LARGE_RIG

    @pytest.mark.parametrize("paper", ("A4", "A3"))
    @pytest.mark.parametrize("trusses, places", [(2, 16), (3, 16), (8, 30)])
    def test_nor_one_with_two_lamps_in_each_place(
            self, qapp, tmp_path, steps, trusses, places, paper):
        """64 moving heads took 30 s at A4: the tables need far more room."""
        config = pairs(trusses, places)
        StagePlotRenderer(config, "x").render(str(tmp_path / "x.pdf"), paper)
        assert 0 < steps() < (
            SMALL_RIG if len(config.fixtures) < 100 else LARGE_RIG)


#: So many steps of the search for places are 3 s and 10 s on a desk PC. A
#: number and not a time: the computers of GitHub are several times slower.
SMALL_RIG, LARGE_RIG = 90_000_000, 180_000_000


@pytest.fixture
def steps(monkeypatch):
    """How much the search for places has looked at, all rounds together."""
    from gui import plot_texts
    made, begin = [], plot_texts.Places.__init__

    def watched(self, *args, **kwargs):
        begin(self, *args, **kwargs)
        made.append(self)
    monkeypatch.setattr(plot_texts.Places, "__init__", watched)
    return lambda: sum(plot_texts.WORK - places.work for places in made)


def pairs(trusses, places, step=0.7):
    """Two moving heads above each other in each place of a truss."""
    fixtures, elements = [], []
    for n in range(trusses):
        y = (n - (trusses - 1) / 2) * 1.5
        elements.append(StageElement(
            "truss-straight", 0, y, width=places * step + 0.4, depth=0.3,
            z_height=6.0, label=f"Truss {n}"))
        for k in range(places):
            for z in (6.0, 4.0):
                fixtures.append(bar(
                    f"Mover {n}-{k} {z:g}", (k - (places - 1) / 2) * step, y,
                    kind="MH", z=z, group=f"T{n}"))
    for n, fixture in enumerate(fixtures):
        fixture.universe, fixture.address = 1 + n // 40, n % 40 * 12 + 1
    return Configuration(
        fixtures=fixtures, groups=groups_of(fixtures),
        stage_elements=elements, stage_width=places * step + 2,
        stage_height=trusses * 1.5 + 3)


class TestPictures:
    """The other elements are the background: a drum riser had lines of
    1.2 mm, three times those of the stage."""

    @pytest.mark.parametrize("dpi", (150, 300))
    @pytest.mark.parametrize("kind", ("riser", "drum-riser", "amp", "wedge"))
    def test_their_lines_are_thin(self, qapp, tmp_path, kind, dpi):
        size = 2.4
        config = Configuration(stage_elements=[StageElement(
            kind, 0.3, 0.25, width=size, depth=size)], stage_width=6.0,
            stage_height=5.0)
        path = str(tmp_path / "x.png")
        plot = StagePlotRenderer(config, "x")
        plot.render(path, "A4", dpi)
        image, share = QImage(path), dpi / 25.4 / plot.sheet.mm
        middle = plot.sheet.at(0.3, 0.25) * share
        half = size / 2 * plot.sheet.metre * share
        # Down through the front edge, some of the ways to miss a dash. None
        # is on the centre line: from there it is 6 cm to the next one.
        thick = []
        for part in range(-8, 9):
            x = int(middle.x() + part / 10 * half)
            column = [1 - image.pixelColor(x, int(middle.y() + half + n))
                      .lightnessF() for n in range(-dpi // 25, dpi // 25)]
            thick.append(sum(column))
        inks = max(thick) / (1 - QColor("#8d9299").lightnessF())
        assert 0.1 < inks / dpi * 25.4 < 0.35
