"""The printed plot tells the venue the truth: where lamps are, how high they
hang, which way they point, what is missing, and whether the file is there.

Stage 4 of docs/stage-setup-plan.md, findings 5, 6 (the plan too), 7, 8 and
27. What the page says is read off a painter that notes every text and line;
directions are compared with the matrix and camera of the 3D view.
"""

import errno
import math
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QTransform
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (QCheckBox, QDialog,
                             QDialogButtonBox, QFileDialog, QMessageBox)

from config.models import (Configuration, FixtureGroup, Spot, StageElement,
                           StageLayer)
from gui.stage_items import BAR_TYPES, FixtureItem
from gui.stage_plot import PAPER_PRESETS, StagePlotRenderer
from tests.unit.test_stage_mouse import _lamp
from tests.unit.test_truss_and_lamps import in_3d
from utils.orientation import MOUNTING_PRESET_ANGLES, plan_axes

MM = 4      # pixels


@pytest.fixture(autouse=True)
def app_fonts(qapp):
    """The texts are measured in the fonts of the app. Windows has none at all
    without a screen, and boxes of 7 mm in place of letters."""
    from gui.fonts import register_brand_fonts
    register_brand_fonts()


class Paper(QPainter):
    """Notes the texts of the page, with their place on it."""

    def __init__(self, image):
        super().__init__(image)
        self.texts = {}

    def drawText(self, rect, flags, text):
        self.texts[text] = self.transform().mapRect(QRectF(rect))
        super().drawText(rect, flags, text)


def page(config, paper="A4", **options):
    width, height = (mm * MM for mm in PAPER_PRESETS[paper][:2])
    image = QImage(int(width), int(height), QImage.Format.Format_ARGB32)
    painter = Paper(image)
    renderer = StagePlotRenderer(config, "rig", **options)
    try:
        renderer._paint(painter, width, height, MM)
    finally:
        painter.end()   # an open one takes the process down
    painter.sheet = QRectF(0, 0, width, height)
    painter.plot = renderer
    painter.metal = [shape.path for shape in renderer.shapes.of("metal")]
    painter.lines = [tick for symbol in renderer.symbols
                     for tick in symbol.ticks]
    return painter


def captions_of(plot):
    """[(plot_lamps.Caption, its box)] of the lamps."""
    return [(placed.offer.caption, placed.box) for placed in plot.captions]


def lamp_at(sheet, name):
    """The middle of a lamp on the page."""
    return next(symbol.turn.map(QPointF(0, 0)) for symbol in
                sheet.plot.symbols for lamp in symbol.stack.lamps
                if lamp.fixture.name == name)


def lamp(name, x, y, z=0.5, kind="PAR", **more):
    group = more.pop("group", "G")
    more = {"z_uses_group_default": False,
            "orientation_uses_group_default": False, **more}
    fixture = _lamp(name, x, y, kind, z=z, **more)
    fixture.groups = [group]
    return fixture


def posed(kind, mounting, turn=0.0, roll=0.0):
    yaw, pitch, preset_roll = MOUNTING_PRESET_ANGLES[mounting]
    return lamp("L", 0.0, 0.0, kind=kind, mounting=mounting, yaw=yaw + turn,
                pitch=pitch, roll=preset_roll + roll)


def front_in_3d(fixture):
    """Where the 3D view has the front of a lamp, on the page. The light of
    a hanging or standing lamp goes straight down or up; its front is then
    the side that faces the wall mount of the same yaw."""
    side = {"hanging": (0, 1, 0), "standing": (0, -1, 0)}.get(
        fixture.mounting, (0, 0, 1))
    right, _, down = in_3d(fixture, *side)
    return right, down


def plan_item(fixture):
    item = FixtureItem(fixture.name, fixture.type, "#ff0000")
    item.mounting = fixture.mounting
    item.rotation_angle = fixture.yaw
    item.pitch, item.roll = fixture.pitch, fixture.roll
    return item


class TestDirections:
    """Finding 6: side lamps pointed away from the stage."""

    @pytest.mark.parametrize("turn", range(0, 360, 45))
    @pytest.mark.parametrize("mounting", MOUNTING_PRESET_ANGLES)
    @pytest.mark.parametrize("kind", ["MH", "PAR", "WASH", *BAR_TYPES])
    def test_the_plot_points_where_the_3d_view_does(
            self, qapp, kind, mounting, turn):
        fixture = posed(kind, mounting, turn)
        lines = page(Configuration(fixtures=[fixture])).lines
        if mounting in ("hanging", "standing"):
            assert not lines    # straight down or up (finding 41)
            return
        tick, = lines
        assert (tick.dx() / tick.length(), tick.dy() / tick.length()) == \
            pytest.approx(front_in_3d(fixture), abs=0.01)

    @pytest.mark.parametrize("turn", range(0, 360, 45))
    @pytest.mark.parametrize("mounting", MOUNTING_PRESET_ANGLES)
    @pytest.mark.parametrize("kind, reach", [("PAR", 25), ("BAR", 26)])
    def test_so_does_the_plan(self, qapp, kind, reach, mounting, turn):
        """Read from the picture: the tick is there, and nothing behind."""
        fixture = posed(kind, mounting, turn)
        image = QImage(240, 240, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        painter.translate(120, 120)
        item = plan_item(fixture)
        item.fixture_name, item.size = "", 60
        item.paint(painter, None, None)
        painter.end()

        def ink(way):
            x, y = (120 + way * reach * part for part in front_in_3d(fixture))
            near = [image.pixelColor(int(x) + i, int(y) + j)
                    for i in (-1, 0) for j in (-1, 0)]
            return any(c.alpha() > 60 and c.red() > 200 and c.blue() < 60
                       for c in near)

        assert ink(1) and not ink(-1)

    @pytest.mark.parametrize("roll", (0, 30, 90))
    @pytest.mark.parametrize("turn", range(0, 360, 45))
    @pytest.mark.parametrize("mounting", MOUNTING_PRESET_ANGLES)
    def test_a_bar_lies_as_in_the_3d_view(self, qapp, mounting, turn, roll):
        """A hanging bar turned by 90 degrees was drawn as if it was not."""
        fixture = posed("BAR", mounting, turn, roll)
        right, _, down = in_3d(fixture, 1, 0, 0)
        length = math.hypot(right, down)
        if length < 0.01:       # upright: across its front
            front = front_in_3d(fixture)
            right, down, length = -front[1], front[0], 1.0
        drawn = QTransform().rotate(plan_item(fixture)._paint_rotation()).map(
            QPointF(1, 0))
        assert abs(drawn.x() * right + drawn.y() * down) / length == \
            pytest.approx(1.0, abs=0.001)

    @pytest.mark.parametrize("pose", [
        (0, 90, 0), (30, 90, 45), (-90, 0, 0), (180, 20, 0), (10, -90, 200),
        (40, 50, 60)])
    def test_the_axes_are_those_of_the_3d_view(self, pose):
        yaw, pitch, roll = pose
        body = lamp("L", 0, 0, yaw=yaw, pitch=pitch, roll=roll)
        for row, axis in zip(plan_axes(*pose), ((1, 0, 0), (0, 1, 0),
                                                (0, 0, 1))):
            right, up, down = in_3d(body, *axis)
            assert tuple(row) == pytest.approx((right, down, up), abs=0.001)

    def test_the_overlay_draws_the_axes_turned(self, qapp):
        """Show orientation axes: X was always drawn to the right."""
        image = QImage(60, 60, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        painter.translate(30, 30)
        plan_item(posed("MH", "hanging", 90))._draw_orientation_axes(painter)
        painter.end()
        assert image.pixelColor(30, 40) == QColor(255, 80, 80)  # X, down
        assert image.pixelColor(40, 30) != QColor(255, 80, 80)

    @pytest.mark.parametrize("mounting, wall", [
        ("wall_left", (-1, 0)), ("wall_right", (1, 0)),
        ("wall_back", (0, -1)), ("wall_front", (0, 1))])
    @pytest.mark.parametrize("kind", ["MH", "BAR"])
    def test_the_wall_is_behind_the_lamp(self, qapp, kind, mounting, wall):
        """On the plan a wall mount has a bar on the side of its wall."""
        item = plan_item(posed(kind, mounting))
        image = QImage(80, 80, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        painter.translate(40, 40)
        painter.rotate(item._paint_rotation())
        item._draw_mounting_indicator(painter)
        painter.end()
        at = item.size / 2 + 2
        x, y = 40 + at * wall[0], 40 + at * wall[1]
        assert image.pixelColor(int(x), int(y)).alpha() == 255
        assert item.boundingRect().contains(
            QPointF(wall[0], wall[1]) * (item.size / 2 + 4))


    @pytest.mark.parametrize("turn", (0, 30, -45))
    @pytest.mark.parametrize("kind", ["MH", "BAR"])
    def test_the_name_is_not_on_the_wall_mark(self, qapp, kind, turn):
        """A wall in front is below the lamp, where its name stands: the
        texts keep clear of ``marks_box`` (test_plan_labels.py)."""
        item = plan_item(posed(kind, "wall_front", turn))
        mark = QTransform().rotate(item._paint_rotation()).mapRect(
            item._wall_mark())
        assert item.marks_box().bottom() >= mark.bottom() - 0.01
        assert item.boundingRect().contains(item.marks_box())


class TestHeights:
    """Finding 7."""

    @pytest.fixture
    def rig(self, qapp):
        truss = StageElement("truss-straight", 0.0, 1.0, width=8.0, depth=0.3,
                             label="Mid", z_height=4.5, element_id="t")
        return Configuration(
            fixtures=[lamp("Free", -3, -2, 2.25),
                      lamp("Layer", -1, -2, 2.6, layer="Front"),
                      lamp("Higher", 1, -2, 4.5, layer="Front"),
                      lamp("Hung", 0, 1, 4.5, docked_to="t")],
            stage_elements=[truss],
            stage_layers=[StageLayer("Front", 2.6)])

    def test_every_height_is_on_the_paper(self, rig):
        """At the lamp, unless the legend gives it for its layer."""
        texts = page(rig).texts
        assert "U1.1" in texts
        plot = page(rig).plot
        lines = [[cell.text for cell in caption.lines[1]]
                 for caption, _box in captions_of(plot)]
        assert sorted(lines) == [["U1.1", "H 2.25 m"], ["U1.1", "H 4.5 m"],
                                 ["U1.1", "L1"], ["U1.1", "L1", "H 4.5 m"]]
        assert "L1 = Front (H 2.6 m, 2 lamps)" in texts
        assert "H = height above the stage floor" in texts

    def test_a_number_stands_in_place_of_the_name(self, rig):
        """Address and height stay (finding 44)."""
        before = page(rig).texts
        assert {"Free", "Hung"} <= set(before)
        rig.fixtures[0].number = 17
        after = page(rig).texts
        assert set(before) - set(after) == {"Free"}
        assert set(after) - set(before) == {"17"}

    def test_the_height_of_the_group_counts(self, rig):
        """The 3D view takes it as well."""
        fixture = rig.fixtures[0]
        fixture.z_uses_group_default = True
        rig.groups = {"G": FixtureGroup("G", rig.fixtures,
                                        default_z_height=3.75)}
        assert "H 3.75 m" in page(rig).texts

    @pytest.mark.parametrize("rotation", (0, 45, 90, 135, -45, 180))
    def test_a_truss_has_its_height_beside_it(self, rig, rotation):
        """Beside, not in it and not on its lamps, however it is turned."""
        truss = rig.stage_elements[0]
        truss.rotation = rotation
        rig.stage_height = 10.0
        paper = page(rig)
        text = paper.texts["Mid · H 4.5 m · D 6 m"]
        assert paper.sheet.contains(text)
        assert not text.adjusted(4, 4, -4, -4).intersects(paper.texts["Hung"])
        # The lamp hangs in the middle of the truss.
        middle, metre = lamp_at(paper, "Hung"), paper.plot.sheet.metre
        way = text.center() - middle
        angle = math.radians(rotation)
        beside = abs(way.y() * math.cos(angle) - way.x() * math.sin(angle))
        assert 0.15 * metre + 1.5 * MM < beside < 0.15 * metre + 3 * MM

    def test_a_height_does_not_stand_on_another_truss(self, qapp):
        """There it reads as the height of that one."""
        config = Configuration(
            fixtures=[lamp("A", 0, 0), lamp("B", 0, 2)],
            stage_elements=[
                StageElement("truss-circle", 0, 0, width=2.4, depth=2.4,
                             z_height=4.0),
                StageElement("truss-straight", 0, 1.45, width=8.0, depth=0.3,
                             z_height=5.0)])
        sheet = page(config)
        a, metre = lamp_at(sheet, "A").y(), sheet.plot.sheet.metre
        text = sheet.texts["H 4 m"]
        assert (text.top() > a - 1.3 * metre
                or text.bottom() < a - 1.6 * metre)

    @pytest.mark.parametrize("rotation", (0, 45, 90, 135, 180, 200, 270))
    def test_that_of_a_corner_is_at_its_metal(self, qapp, rotation):
        """In its open side it was 0.65 m away, nearly at the next truss."""
        config = Configuration(stage_elements=[StageElement(
            "truss-corner", 0, 0, width=2.5, depth=2.5, rotation=rotation,
            z_height=4.0)])
        sheet = page(config)
        path, = sheet.metal
        middles = [box.center() for text, box in sheet.texts.items()
                   if text == "H 4 m" or text.startswith("D ")
                   and "=" not in text]
        assert len(middles) == 2

        def near(mm):
            return any(path.intersects(QRectF(middle, middle).adjusted(
                *[side * mm * MM for side in (-1, -1, 1, 1)]))
                for middle in middles)
        assert near(3.5) and not near(0.5)

    def test_the_legend_explains_the_top_of_a_tower(self, qapp):
        tower = StageElement("truss-tower", 0, 0, width=0.5, depth=0.5)
        truss = StageElement("truss-straight", 0, 2, width=4.0, depth=0.3)
        line = "Top = height of a tower"
        assert line in page(Configuration(stage_elements=[tower])).texts
        assert line not in page(Configuration(stage_elements=[truss])).texts

    @pytest.mark.parametrize("paper", ["A4", "A3", "A2"])
    @pytest.mark.parametrize("kind, places", [
        ("truss-straight", [(-1.5, 1.0), (0.0, 1.0), (1.5, 1.0)]),
        ("truss-circle", [(-1.85, 1.0), (1.85, 1.0), (0.0, 2.85)]),
        ("truss-corner", [(0.0, 2.85), (-1.85, 0.5)])])
    def test_no_name_on_the_metal(self, qapp, paper, kind, places):
        """A truss in its true size is wider than a lamp on large paper: its
        edge went through the names."""
        size = {"width": 4.0, "depth": 4.0 if kind != "truss-straight"
                else 0.3}
        config = Configuration(
            fixtures=[lamp(f"PAR {n}", x, y, 4.0)
                      for n, (x, y) in enumerate(places)],
            stage_elements=[StageElement(kind, 0, 1, **size)],
            stage_width=12.0, stage_height=8.0)
        sheet = page(config, paper)
        for n in range(len(places)):
            assert not sheet.metal[0].intersects(sheet.texts[f"PAR {n}"])

    def test_a_name_that_must_stand_on_metal_has_a_white_ground(self, qapp):
        """Trusses side by side leave no free place."""
        config = Configuration(
            fixtures=[lamp("PAR", 0, 0, 4.0)],
            stage_elements=[StageElement("truss-straight", 0, n * 0.3,
                                         width=8.0, depth=0.3)
                            for n in range(-8, 9)])
        width, height = (int(mm * MM) for mm in PAPER_PRESETS["A4"][:2])
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        plot = StagePlotRenderer(config, "rig")
        try:
            plot._paint(painter, width, height, MM)
        finally:
            painter.end()
        (_caption, box), = captions_of(plot)
        assert plot.shapes.under(box, ("metal",))
        # A column of pixels beside the letters: the trusses would cross it.
        x = int(box.left()) + 1
        assert {image.pixelColor(x, y).name() for y in range(
            int(box.top()) + 1, int(box.bottom()) - 1)} == {"#ffffff"}

    def test_the_h_is_explained_where_there_is_one(self, qapp):
        """At a lamp, or only in the legend for a layer."""
        explained = "H = height above the stage floor"
        config = Configuration(
            fixtures=[lamp("A", 0, 0, 2.6, layer="Front")],
            stage_layers=[StageLayer("Front", 2.6)])
        assert explained in page(config).texts
        assert explained not in page(Configuration()).texts


class TestNothingIsLost:
    """Finding 8: a lamp in front of the stage was not on the page."""

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("x, y", [
        (0, -4.5), (0, -30), (-9, 0), (25, 0), (0, 8), (-12, -12)])
    def test_lamps_around_the_stage(self, qapp, paper, x, y):
        config = Configuration(fixtures=[
            lamp("In", 0, 0), lamp("Out", x, y),
            lamp("Bar", x, y + 1, kind="BAR")])
        sheet = page(config, paper)
        for symbol in sheet.plot.symbols:
            assert sheet.sheet.contains(symbol.box())
        assert len(sheet.plot.symbols) == 3
        for text in ("In", "Out", "Bar", "▼  AUDIENCE  ▼"):
            assert sheet.sheet.contains(sheet.texts[text]), text

    def test_a_turned_element_far_out(self, qapp):
        """Behind the stage. In front of it: test_plot_venue.py."""
        config = Configuration(
            fixtures=[lamp("In", 0, 0)],
            stage_elements=[StageElement("foh", 3, 14, 90.0, 2.0, 1.0,
                                         label="FOH")])
        sheet = page(config)
        plot = sheet.plot
        desk = plot._element_shape(plot.elements()[0]).boundingRect()
        assert desk.width() < desk.height()
        assert plot.area.contains(desk)
        assert sheet.sheet.contains(sheet.texts["FOH"])

    def test_a_rig_on_the_stage_keeps_its_scale(self, qapp):
        scales = [page(Configuration(
            fixtures=fixtures, stage_width=10.0,
            stage_height=6.0)).plot.sheet.scale
            for fixtures in ([], [lamp("In", 0, 0)])]
        assert scales[0] == scales[1]

    def test_audience_gives_way_to_lamps(self, qapp):
        """Aside from one lamp, below a full row."""
        one = Configuration(fixtures=[lamp("A", 0, -3.4)])
        row = Configuration(fixtures=[
            lamp(f"L{n}", n * 0.4 - 5, -3.4) for n in range(26)])
        for config in (one, row):
            sheet = page(config)
            marker = sheet.texts["▼  AUDIENCE  ▼"]
            for symbol in sheet.plot.symbols:
                assert not marker.intersects(symbol.box())

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("desk", (-7, -12))
    def test_audience_is_not_printed_on_a_front_truss(
            self, qapp, paper, desk):
        """Nor on its lamps, nor below the desk."""
        config = Configuration(
            fixtures=[lamp("Truss", 0, -3.7), lamp("Middle", 0, 0)],
            stage_elements=[
                StageElement("truss-straight", 0, -3.7, width=10.0, depth=0.3),
                StageElement("foh", 0, desk, width=2.0, depth=1.0)])
        sheet = page(config, paper)
        marker = sheet.texts["▼  AUDIENCE  ▼"]
        hung, middle = (lamp_at(sheet, name).y()
                        for name in ("Truss", "Middle"))
        metre = sheet.plot.sheet.metre
        assert (marker.top() > hung + 0.15 * metre
                or marker.bottom() < hung - 0.15 * metre)
        assert marker.bottom() < middle + (-desk - 0.5) * metre
        assert not marker.intersects(sheet.texts["Truss"])

    def test_a_mark_in_the_house_is_named_not_lost(self, qapp):
        """It does not shrink the rig."""
        config = Configuration(
            fixtures=[lamp("In", 0, 0)],
            spots={"Singer": Spot("Singer", 0, -1),
                   "Crowd": Spot("Crowd", 0, -30)})
        texts = page(config, show_marks=True).texts
        assert "Singer" in texts and "Crowd" not in texts
        assert "Marks off the page: Crowd" in texts


class TestHiddenLayers:
    """Finding 27 and decision 3."""

    @pytest.fixture
    def rig(self, qapp):
        fixtures = [lamp(f"F{n}", n - 3, -2, 4.0, layer="Front Truss",
                         group="Front") for n in range(3)]
        fixtures += [lamp("Back", 0, 2, group="Back")]
        return Configuration(
            fixtures=fixtures,
            groups={"Front": FixtureGroup("Front", fixtures[:3]),
                    "Back": FixtureGroup("Back", fixtures[3:])},
            stage_layers=[StageLayer("Front Truss", 4.0, visible=False),
                          StageLayer("Drums", 0.0),
                          StageLayer("Empty", 0.0, visible=False)],
            stage_elements=[
                StageElement("truss-straight", 0, -2, width=8, depth=0.3,
                             label="Front Truss", layer="Front Truss"),
                StageElement("riser", 0, 0, layer="Drums", label="Riser")])

    def test_left_out_and_named(self, rig):
        sheet = page(rig)
        assert len(sheet.plot.symbols) == 1
        assert "Back" in sheet.texts and "F0" not in sheet.texts
        assert not any(t.startswith("Front Truss ·") for t in sheet.texts)
        # In the legend too, with the count (finding 52).
        assert {"Not shown", "Front Truss (3 lamps)"} <= set(sheet.texts)
        assert "Not shown: Front Truss (3 lamps)" in sheet.texts

    def test_the_counts_are_those_of_the_page(self, rig):
        texts = page(rig).texts
        assert any("1 of 4 fixtures" in t for t in texts)
        assert "Back (1)" in texts and "L1 = Drums (H 0 m)" in texts
        assert not any(t.startswith(
            ("Front (", "L2 =", "L3 =")) for t in texts)

    def test_included_on_request(self, rig):
        sheet = page(rig, include_hidden=True)
        assert len(sheet.plot.symbols) == 4
        assert "Front Truss · H 4 m · D 1 m" in sheet.texts
        assert "Front (3)" in sheet.texts
        assert "L3 = Front Truss (H 4 m, 3 lamps)" in sheet.texts
        assert any("4 fixtures" in t and " of " not in t for t in sheet.texts)
        assert not any("Not shown" in t for t in sheet.texts)

    def test_elements_are_named_too(self, rig):
        rig.stage_layers[1].visible = False
        assert StagePlotRenderer(rig).not_shown() == \
            "Not shown: Drums (1 element), Front Truss (3 lamps)"
        rig.fixtures = rig.fixtures[3:]
        assert StagePlotRenderer(rig).not_shown() == \
            "Not shown: Drums (1 element), Front Truss (1 truss)"

    def test_many_layers_give_the_sum(self, rig):
        """Names that do not fit the row are not cut off in silence."""
        for n in range(30):
            rig.stage_layers.append(
                StageLayer(f"A layer with a long name {n}", 1.0, False))
            rig.fixtures.append(
                lamp(f"X{n}", 0, 0, layer=f"A layer with a long name {n}"))
        assert "Not shown: 31 layers (33 lamps)" in page(rig).texts

    def test_nothing_hidden_no_line(self, rig):
        rig.stage_layers[0].visible = True
        assert not any("Not shown" in t for t in page(rig).texts)


class TestTheFile:
    """Finding 5: "Exported" although no file was written."""

    @pytest.fixture
    def renderer(self, qapp):
        return StagePlotRenderer(Configuration(fixtures=[lamp("A", 0, 0)]))

    @pytest.fixture(params=("plot.pdf", "plot.png"))
    def path(self, tmp_path, request):
        return tmp_path / request.param

    def test_a_whole_file(self, renderer, path):
        renderer.render(str(path), dpi=72)
        data = path.read_bytes()
        if path.suffix == ".pdf":
            assert data.startswith(b"%PDF-") and b"%%EOF" in data[-10:]
        else:
            assert not QImage(str(path)).isNull()
        assert [p.name for p in path.parent.iterdir()] == [path.name]

    def test_a_folder_that_is_not_there(self, renderer, path):
        with pytest.raises(OSError):
            renderer.render(str(path.parent / "gone" / path.name), dpi=72)

    def test_a_protected_old_plot(self, renderer, path):
        path.write_bytes(b"old")
        path.chmod(0o444)
        if os.access(path, os.W_OK):
            pytest.skip("this user may write everything")
        with pytest.raises(OSError):
            renderer.render(str(path), dpi=72)
        assert path.read_bytes() == b"old"

    def test_a_full_disk_leaves_the_old_plot(self, renderer, path,
                                             monkeypatch):
        path.write_bytes(b"old")

        def full(_descriptor):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr("config.models.os.fsync", full)
        with pytest.raises(OSError, match="No space") as error:
            renderer.render(str(path), dpi=72)
        assert error.value.filename == str(path)    # not the temporary one
        assert path.read_bytes() == b"old"
        assert [p.name for p in path.parent.iterdir()] == [path.name]

    def test_a_page_that_cannot_be_drawn(self, renderer, path, monkeypatch):
        """Qt says so only in the answer of begin()."""
        monkeypatch.setattr(QPainter, "begin", lambda *a: False)
        with pytest.raises(OSError):
            renderer.render(str(path), dpi=72)
        assert not path.exists()


class TestTheDialog:
    @pytest.fixture
    def export(self, qapp, monkeypatch, tmp_path):
        """PLOT STAGE with the mouse; ``use(dialog)`` works its options."""
        from gui.tabs.stage_tab import StageTab
        tabs, said = [], []
        for kind in ("critical", "information", "warning"):
            monkeypatch.setattr(
                QMessageBox, kind,
                lambda _p, title, text, kind=kind: said.append((kind, text)))
        path = tmp_path / "plot.pdf"
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            lambda *a, **k: (str(path), ""))
        made = []
        render = StagePlotRenderer.render
        monkeypatch.setattr(
            StagePlotRenderer, "render",
            lambda self, *a, **k: made.append(self) or render(self, *a, **k))

        def run(config, use=lambda dialog: None):
            def opened(dialog):
                dialog.show()
                use(dialog)
                QTest.mouseClick(
                    dialog.findChild(QDialogButtonBox).button(
                        QDialogButtonBox.StandardButton.Ok),
                    Qt.MouseButton.LeftButton)
                return dialog.result()

            monkeypatch.setattr(QDialog, "exec", opened)
            tab = StageTab(config)
            tabs.append(tab)
            tab.plot_stage_btn.click()
            return said[-1]

        run.path, run.made = path, made
        yield run
        for tab in tabs:
            tab.cleanup()
            tab.deleteLater()

    @staticmethod
    def _config(visible=False):
        return Configuration(
            fixtures=[lamp("A", 0, 0, layer="Air"), lamp("B", 1, 0)],
            stage_layers=[StageLayer("Air", 0.5, visible=visible)])

    def test_success_only_with_a_file(self, export):
        kind, text = export(self._config())
        assert kind == "information" and str(export.path) in text
        assert export.path.exists()

    def test_a_failure_is_said(self, export, monkeypatch):
        def refuse(*args, **kwargs):
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr("config.models.tempfile.mkstemp", refuse)
        kind, text = export(self._config())
        assert kind == "critical" and "Permission denied" in text
        assert not export.path.exists()

    def test_the_tick_box_prints_the_hidden_layers(self, export):
        def tick(dialog):
            box = dialog.findChild(QCheckBox)
            assert box.isEnabled() and not box.isChecked()
            QTest.mouseClick(box, Qt.MouseButton.LeftButton,
                             pos=QPoint(8, box.height() // 2))
            assert box.isChecked()

        export(self._config())
        export(self._config(), tick)
        assert [r.include_hidden for r in export.made] == [False, True]

    def test_it_is_off_without_hidden_lamps(self, export):
        states = []
        export(self._config(visible=True), lambda dialog: states.append(
            dialog.findChild(QCheckBox).isEnabled()))
        assert states == [False]
