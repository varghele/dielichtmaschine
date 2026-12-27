"""The plot for the venue: the title block, a desk far in the house, the lamp
key, the patch pages and the marks (stage 12 of docs/stage-setup-plan.md,
findings 39, 45 and 56). What lies on what is found by tests/plot_check.py;
the patch list is compared with the project and with the fixture list."""

import csv
import datetime
import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.models import (Configuration, PlotTitle, Spot, StageElement,
                           StageLayer, Universe)
from gui.plot_sheet import SCALES, Sheet
from gui.stage_plot import PAPER_PRESETS, StagePlotRenderer
from tests.plot_check import (
    MM, Pencil, on_texts, overlaps, pages, without_type)
from tests.unit.test_i18n_coverage import german    # noqa: F401
from tests.unit.test_patch_list import HERO, NOBODY, WILD, one
from tests.unit.test_plot_page import DEMOS, bar, demo, groups_of
from tests.unit.test_plot_texts import letters, rig     # noqa: F401
from tests.unit.test_plot_title import FULL
from tests.unit.test_plot_truth import app_fonts    # noqa: F401
from tests.unit.test_plot_truth import lamp
from utils.patch_list import lamp_types, patch_list

STRIP = ("Showtec", "Sunstrip Active", "10 Channels Mode", "SUNSTRIP")
WAYS = [(paper, portrait) for paper in PAPER_PRESETS
        for portrait in (False, True)]


def venue(long=False):
    """Five universes, many models, one that nobody knows, addresses used
    twice, trusses, a desk far in the house and marks."""
    fixtures, elements = [], []
    before = "A rather long name of a lamp, " if long else ""
    for t in range(5):
        elements.append(StageElement(
            "truss-straight", 0, (t - 2) * 1.6, width=13, depth=0.3,
            z_height=5.0, label=f"Truss {t + 1}", element_id=f"t{t}",
            layer=f"Truss {t + 1}"))
        for k in range(9):
            model = (HERO, WILD, NOBODY, STRIP)[(k + t) % 4]
            fixtures.append(one(
                f"{before}{model[1]} {k}", model, t + 1, 1 + 20 * k,
                (k - 4) * 1.5, (t - 2) * 1.6, z=5.0, layer=f"Truss {t + 1}",
                group=f"Group {k % 3}", number=k + 1, docked_to=f"t{t}"))
    fixtures[1].address = 5
    fixtures[-1].address = 508
    return Configuration(
        fixtures=fixtures, groups=groups_of(fixtures), stage_width=14.0,
        stage_height=8.0, stage_layers=[
            StageLayer(f"Truss {t + 1}", 5.0) for t in range(5)],
        universes={n: Universe(n, output={}, name="Floor" if n == 3
                               else f"Universe {n}") for n in range(1, 6)},
        stage_elements=[*elements, StageElement(
            "foh", 3, -20, width=3, depth=1.5, label="FOH desk")],
        spots={"Singer": Spot("Singer", 0, -2.5)},
        plot_title=LONG if long else FULL)


LONG = PlotTitle(
    "A very long name of a show " * 6, "A venue with a long name " * 8,
    "A. Example " * 6, "+49 30 5550100, " + "a.long.address." * 14, "v " * 90,
    "\n".join(f"Line {n} of the notes goes on for a while" for n in
              range(14)))
#: As a band fills it in.
GIG = PlotTitle(
    "Example Tour", "Club Example, Sampletown", "A. Example",
    "+49 30 5550100, light@example.org", "3.1",
    "Doors 19:00\nHaze is needed\nTwo followspots in the house\n"
    "Power at stage left\nNo strobe before 20:00")


def festival():
    """A rig as it is played: all lamps of a demo on named trusses and towers,
    each with its layer, a power distro beside the stage and the desk."""
    config = demo("festival_mainstage")
    config.plot_title = GIG
    trusses = {-4.0: "Front Truss", -1.0: "Mid Truss", 3.0: "Back Truss",
               4.0: "Rear Truss"}
    for y, name in trusses.items():
        config.stage_elements.append(StageElement(
            "truss-straight", 0, y, width=15.6, depth=0.3, z_height=7.0,
            label=name, element_id=name, layer=name))
    for x, name in ((7.5, "Tower L"), (-7.5, "Tower R")):
        config.stage_elements.append(StageElement(
            "truss-tower", x, 0, width=0.5, depth=0.5, z_height=8.5,
            label=name, element_id=name, layer="Towers"))
    for fixture in config.fixtures:
        name = trusses.get(round(fixture.y, 1)) or (
            f"Tower {fixture.groups[0][-1]}"
            if fixture.groups[0].startswith("Side Tower") else "")
        fixture.docked_to = name
        fixture.layer = "Towers" if "Tower" in name else name or "Floor"
    config.stage_layers = [
        StageLayer(name, z) for name, z in (
            ("Floor", 0.0), ("Decor", 0.2), ("Towers", 0.5),
            ("Rear Truss", 6.0), ("Front Truss", 7.0), ("Mid Truss", 7.5),
            ("Back Truss", 8.0))]
    config.stage_elements += [
        StageElement("riser", 0, 1.5, width=3, depth=2, label="Drums",
                     layer="Decor"),
        StageElement("amp", -3, 1, width=0.8, depth=0.5, label="Git",
                     layer="Decor"),
        StageElement("amp", 3, 1, width=0.8, depth=0.5, label="Bass",
                     layer="Decor"),
        StageElement("dimmer", -9.5, 2, width=1, depth=1,
                     label="Dimmer city", layer="Decor"),
        desk(-20.0, x=1.0)]
    return config


def words(sheet):
    return [text.text for text in sheet.texts]


class TestNothingLiesOnAnything:
    @pytest.mark.parametrize("paper, portrait", WAYS)
    @pytest.mark.parametrize("long", (False, True))
    def test_a_rig_for_a_venue(self, qapp, letters, long, paper,    # noqa: F811
                               portrait):
        plot, *others = pages(venue(long), paper, portrait=portrait,
                              show_marks=True)
        assert overlaps(plot) == []
        assert others and [on_texts(sheet) for sheet in others] == [
            []] * len(others)

    @pytest.mark.parametrize("paper, portrait", WAYS)
    @pytest.mark.parametrize("name", DEMOS)
    def test_the_demos(self, qapp, name, paper, portrait):
        plot, *others = pages(demo(name), paper, portrait=portrait)
        assert overlaps(plot) == []
        assert not any(map(on_texts, others))

    @pytest.mark.parametrize("portrait", (False, True))
    @pytest.mark.parametrize("name", ("venue", "festival_mainstage"))
    def test_in_german(self, german, name, portrait):       # noqa: F811
        config = venue(True) if name == "venue" else demo(name)
        plot, *others = pages(config, portrait=portrait, show_marks=True)
        assert overlaps(plot) == []
        assert not any(map(on_texts, others))

    @pytest.mark.parametrize("seed", range(6))
    def test_any_rig_upright(self, qapp, seed):
        plot, *others = pages(rig(seed), portrait=True, show_marks=True)
        assert overlaps(plot) == []
        assert not any(map(on_texts, others))


class TestTitleBlock:
    def test_what_is_in_it(self, qapp):
        config = venue()
        config._loaded_from = "/somewhere/rig one.lms"
        texts = words(pages(config, title="")[0])
        assert "Example Tour · Stage Plot" in texts
        for label, value in (
                ("Venue:", "Club Example"), ("File:", "rig one"),
                ("Contact:", "A. Example, +49 30 5550100, a@example.org"),
                ("Version:", f"3 · {datetime.date.today().isoformat()}")):
            assert texts[texts.index(label) + 1] == value
        assert "Notes: Doors 19:00 · Haze is needed" in texts

    def test_an_empty_one_is_not_there(self, qapp):
        config = venue()
        with_title = pages(config)[0]
        config.plot_title = PlotTitle(notes="  \n ")
        plot = pages(config)[0]
        assert "rig · Stage Plot" in words(plot)
        assert not any(re.match("Venue|Contact|Version|File|Notes", text)
                       for text in words(plot))
        # And it takes no room. The date is there without a version.
        assert plot.plot.area.top() < with_title.plot.area.top()
        today = datetime.date.today().isoformat()
        assert sum(today in text for text in words(plot)) == 1

    def test_one_field_alone(self, qapp):
        config = venue()
        config.plot_title = PlotTitle(contact="+49 30 5550100")
        texts = words(pages(config)[0])
        assert texts[texts.index("Contact:") + 1] == "+49 30 5550100"

    def test_whom_to_call_and_which_version_stand_out(self, qapp,
                                                      monkeypatch):
        """They were in one line of small thin letters with all the rest."""
        bold, draw = {}, Pencil.drawText
        monkeypatch.setattr(Pencil, "drawText", lambda self, rect, flags, text:
                            (bold.update({text: self.font().bold()}),
                             draw(self, rect, flags, text)))
        pages(venue())
        assert bold["A. Example, +49 30 5550100, a@example.org"]
        assert bold[f"3 · {datetime.date.today().isoformat()}"]
        assert not bold["Contact:"] and not bold["Club Example"]

    @pytest.mark.parametrize("paper", ("A4", "A3"))
    @pytest.mark.parametrize("name", DEMOS)
    def test_it_takes_nothing_from_the_drawing(self, qapp, name, paper):
        """Filled in as a venue gets it, it cost a step of the scale in five
        of these ten, beside an empty right half of the header."""
        config = demo(name)
        empty = pages(config, paper)[0]
        config.plot_title = GIG
        filled, *others = pages(config, paper)
        assert filled.plot.sheet.scale == empty.plot.sheet.scale
        assert overlaps(filled) == [] and not any(map(on_texts, others))
        texts = " · ".join(words(filled))
        for note in GIG.notes.splitlines():
            assert note in texts

    def test_beside_the_heading_only_what_has_room_there(self, qapp):
        config = venue()
        short = pages(config)[0].plot.area.top()
        config.plot_title = config.plot_title._replace(contact="1234 " * 30)
        sheet = pages(config)[0]
        assert sheet.plot.area.top() > short and overlaps(sheet) == []
        assert any(text.startswith("A. Example, 1234 1234")
                   for text in words(sheet))

    def test_no_note_is_lost(self, qapp):
        """The plot has three lines of them, short ones share a line. When
        that is not enough the last page has all."""
        config = venue(True)
        plot, *others = pages(config)
        assert all(line in " ".join(words(plot)) for line in
                   LONG.notes.splitlines())
        assert "last page" not in " ".join(words(plot))
        more = "\n".join(f"Line {n} of many notes" for n in range(150))
        config.plot_title = LONG._replace(notes=more)
        plot, *others = pages(config)
        assert not any(map(on_texts, others))
        note = next(text for text in words(plot) if text.startswith("Notes"))
        assert "last page" in note
        assert set(more.splitlines()) <= set(sum(map(words, others), []))

    def test_the_title_and_the_number_on_each_page(self, qapp):
        found = pages(venue())
        for n, sheet in enumerate(found):
            assert f"{n + 1} / {len(found)}" in words(sheet)
            assert words(sheet).count(
                f"Example Tour · {'Patch List' if n else 'Stage Plot'}") == 1

    def test_one_page_has_no_number(self, qapp):
        found = pages(venue(), picture=True)
        assert not any(re.fullmatch(r"\d+ / \d+", text)
                       for text in words(found[0]))


def scale(*elements, fixtures=None, paper="A4", **size):
    plot = pages(Configuration(
        fixtures=fixtures or [lamp("In", 0, 0)], stage_elements=[*elements],
        **{"stage_width": 10.0, "stage_height": 6.0, **size}), paper,
        picture=True)[0].plot
    return plot.sheet.scale, plot


def desk(y=-13.0, x=2.0, **more):
    return StageElement("foh", x, y, width=2.0, depth=1.0,
                        **{"label": "FOH desk", **more})


class TestFarInTheHouse:
    """Decision 11: a desk far away does not shrink the drawing."""

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    def test_the_drawing_keeps_its_scale(self, qapp, paper):
        """Nearly: a list at the edge takes some room."""
        alone, _plot = scale(paper=paper)
        with_desk, plot = scale(desk(), paper=paper)
        assert with_desk == alone
        assert [element.label for element in plot.far] == ["FOH desk"]

    @pytest.mark.parametrize("portrait", (False, True))
    @pytest.mark.parametrize("paper", ("A4", "A3"))
    @pytest.mark.parametrize("name", DEMOS)
    def test_that_of_the_demos(self, qapp, name, paper, portrait):
        """One desk cost a step in 5 of 30 cases, six things up to three:
        nearly each one had a row of its own."""
        alone = pages(demo(name), paper, portrait=portrait)[0]
        for count in (1, 3, 6):
            config = demo(name)
            front = -config.stage_height / 2
            config.stage_elements += [
                desk(front - 10 - 2 * n, n % 4 - 1.5, label=what)
                for n, what in enumerate(
                    ("FOH desk", "Camera", "Follow spot", "Bar", "Merch",
                     "Sound desk")[:count])]
            sheet = pages(config, paper, portrait=portrait)[0]
            assert sheet.plot.sheet.scale == alone.plot.sheet.scale
            # Where there is room they stand at their place.
            assert len(sheet.plot.far) == count or portrait
            assert overlaps(sheet) == []

    def test_many_things(self, qapp):
        """Twelve gave up the rule, and the whole rig was drawn at 1:500."""
        alone = pages(rig(22))[0].plot.sheet.scale
        config = rig(22)
        config.stage_elements += [
            desk(-12.0 - 2 * n, n % 5 - 2, label=f"Thing {n}")
            for n in range(12)]
        sheet = pages(config)[0]
        assert SCALES.index(sheet.plot.sheet.scale) \
            <= SCALES.index(alone) + 1
        assert overlaps(sheet) == []
        side = {-2: "SR 2 m", 0: "CL", 1: "SL 1 m"}
        front = config.stage_height / 2
        for n in (0, 2, 8):
            assert f"{n + 1} Thing {n}, {12 + 2 * n - front:g} m, " \
                f"{side[n % 5 - 2]}" in words(sheet)

    def test_audience_stands_in_the_same_row(self, qapp):
        _scale, plot = scale(desk())
        rows = [shape.box for shape in plot.shapes.of("text")
                if shape.box.top() > plot.area.bottom()]
        assert plot.strip.audience.translated(
            0, plot.area.bottom()) in rows

    def test_its_side_is_true_and_its_distance_written(self, qapp):
        config = Configuration(fixtures=[lamp("In", 0, 0)],
                               stage_elements=[desk()])
        sheet = pages(config, picture=True)[0]
        plot = sheet.plot
        assert "FOH desk, 10 m from the front edge" in words(sheet)
        assert any("not to scale" in text for text in words(sheet))
        box, = (shape.box for shape in plot.shapes.of("element"))
        assert box.center().x() == pytest.approx(plot.sheet.at(2, 0).x())
        assert box.width() == pytest.approx(2 * plot.sheet.metre)
        assert box.top() > plot.area.bottom()

    def test_the_rest_stays_true(self, qapp):
        _scale, plot = scale(desk(), fixtures=[
            lamp("A", -4, 2), lamp("B", 4, -2)])
        for symbol in plot.symbols:
            fixture = symbol.stack.top.fixture
            at, true = symbol.body.center(), plot.sheet.at(
                fixture.x, fixture.y)
            at = symbol.turn.map(at)
            assert (at.x(), at.y()) == pytest.approx((true.x(), true.y()))
        assert plot.sheet.metre == pytest.approx(
            1000 * MM / plot.sheet.scale)

    @pytest.mark.parametrize("element", [
        desk(-4.0),                 # near enough: there is room
        desk(-5.0, x=0),
        desk(13.0),                 # behind the stage
        desk(0.0, x=20.0),          # beside it
        StageElement("truss-straight", 0, -13, width=6, depth=0.3),
    ], ids=("near", "nearer than two metres", "behind", "beside", "a truss"))
    def test_what_stays_at_its_place(self, qapp, element):
        _scale, plot = scale(element)
        assert plot.far == [] and plot.strip.boxes == []
        assert plot.area.contains(
            plot._element_shape(element).boundingRect())

    def test_not_when_lamps_need_the_room_anyway(self, qapp):
        _scale, plot = scale(desk(), fixtures=[
            lamp("In", 0, 0), lamp("House", 0, -14)])
        assert plot.far == []
        assert len(plot.symbols) == 2

    def test_one_with_a_lamp_on_it_stays(self, qapp):
        _scale, plot = scale(desk(), fixtures=[
            lamp("In", 0, 0), lamp("Desk", 2.5, -13)])
        assert plot.far == []

    def test_only_as_many_as_it_takes(self, qapp):
        near, far, farther = desk(-5.8, label="Near"), desk(
            -20.0, label="Far"), desk(-30.0, label="Farther")
        _scale, plot = scale(farther, near, far)
        assert [element.label for element in plot.far] in (
            ["Far", "Farther"], ["Near", "Far", "Farther"])

    def test_two_that_have_no_room_beside_each_other(self, qapp):
        """Numbers in one row, one box for two at the same place, and a
        list."""
        _scale, plot = scale(desk(-20.0), desk(-30.0, x=2.1), desk(
            -25.0, x=-4.0, label="Camera"))
        assert [(box.number, len(box.elements))
                for box in plot.strip.boxes] == [("2", 1), ("1, 3", 2)]
        assert [text.text for text in plot.strip.texts] == [
            "1 FOH desk, 17 m, SL 2 m", "2 Camera, 22 m, SR 4 m",
            "3 FOH desk, 27 m, SL 2.1 m"]
        middle = plot.strip.boxes[0].place.center().x()
        assert middle == pytest.approx(plot.sheet.at(-4, 0).x())

    def test_one_without_a_name(self, qapp):
        _scale, plot = scale(desk(label=""))
        assert plot.strip.texts[0].text.startswith("FOH desk, ")

    def test_a_hidden_one_is_not_there(self, qapp):
        plot = pages(Configuration(
            fixtures=[lamp("In", 0, 0)], stage_elements=[desk(layer="H")],
            stage_layers=[StageLayer("H", 0.0, visible=False)]))[0].plot
        assert plot.far == []


class TestMarks:
    """Finding 56: crosses without a word on every plot."""

    def test_only_on_request(self, qapp):
        config = venue()
        assert "Singer" not in words(pages(config)[0])
        assert not any("ark" in text for text in words(pages(config)[0]))
        sheet = pages(config, show_marks=True)[0]
        assert "Singer" in words(sheet)
        assert "Mark for aiming, not a lamp" in words(sheet)

    def test_without_one_on_the_page_no_line(self, qapp):
        config = venue()
        config.spots = {"Crowd": Spot("Crowd", 0, -40)}
        texts = words(pages(config, show_marks=True)[0])
        assert "Mark for aiming, not a lamp" not in texts
        assert "Marks off the page: Crowd" in texts
        assert not any("Crowd" in text for text in words(pages(config)[0]))


class TestLampKey:
    """Finding 39: the plot did not say model, mode or channels."""

    def test_model_mode_channels_and_count(self, qapp):
        fixtures = [one("A", HERO, 1, 1), one("B", HERO, 1, 20, x=2),
                    one("C", WILD, 1, 40, x=-2)]
        sheet = pages(Configuration(fixtures=fixtures))[0]
        texts = words(sheet)
        assert sheet.plot.key_on == 1
        assert "Varytec Hero Spot 60 (2)" in texts
        assert "14 Channel · 14 ch · 100 W · 4.6 kg" in texts
        # Without the space at the end of its model.
        assert "Stairville Retro Flat Par 18x12W RGBW (1)" in texts

    def test_what_nobody_knows_is_said(self, qapp):
        nothing = one("B", ("", "", "", "PAR"), 1, 9, x=2)
        nothing.available_modes = []
        texts = words(pages(Configuration(fixtures=[
            one("A", NOBODY, 1, 1), nothing,
            one("C", (*HERO[:2], "Gone", "MH"), 1, 30, x=-2)]))[0])
        assert "Mode X · 6 ch · no fixture file" in texts
        assert "? · ? ch · no fixture file" in texts
        assert any(text.startswith("Gone · 6 ch · ")
                   and text.endswith("unknown mode") for text in texts)

    def test_only_what_the_page_shows(self, qapp):
        config = venue()
        for fixture in config.fixtures:
            if fixture.model == HERO[1]:
                fixture.layer, fixture.docked_to = "Off", ""
        config.stage_layers.append(StageLayer("Off", 5.0, visible=False))

        def all_words(**options):
            return " ".join(sum(map(words, pages(config, **options)), []))
        assert "Varytec Hero Spot 60" not in all_words()
        assert "Varytec Hero Spot 60" in all_words(include_hidden=True)

    @pytest.mark.parametrize("paper, portrait", WAYS)
    @pytest.mark.parametrize("name", (*DEMOS, "venue"))
    def test_it_never_costs_the_scale(self, qapp, name, paper, portrait,
                                      monkeypatch):
        config = venue() if name == "venue" else demo(name)
        plot, second = pages(config, paper, portrait=portrait)[:2]
        models = {f"{kind.sample.maker} {kind.sample.model}"
                  for kind in lamp_types(config, config.fixtures)}
        if plot.plot.key_on == 1:
            for model in models:
                assert any(text.startswith(model[:9])
                           for text in words(plot))
        else:
            assert "See page 2" in words(plot)
            assert models <= set(words(second))
        monkeypatch.setattr(StagePlotRenderer, "_key", lambda self: [])
        without = pages(config, paper, portrait=portrait)[0]
        assert plot.plot.sheet.scale == without.plot.sheet.scale

    @pytest.mark.parametrize("paper, portrait", WAYS)
    def test_nor_on_a_full_rig(self, qapp, paper, portrait, monkeypatch):
        """Seven layers and nine groups: the line "See page 2" alone began a
        second column of the legend, 1:125 for 1:100."""
        plot = pages(festival(), paper, portrait=portrait)[0]
        assert overlaps(plot) == []
        monkeypatch.setattr(StagePlotRenderer, "_key", lambda self: [])
        without = pages(festival(), paper, portrait=portrait)[0]
        assert plot.plot.sheet.scale == without.plot.sheet.scale

    def test_without_room_for_a_line_the_title_says_it(self, qapp,
                                                       monkeypatch):
        """Any list of lamp types at all makes the legend too wide."""
        best = StagePlotRenderer._best_layout

        def narrow(self, whole, stacks, sections):
            found = best(self, whole, stacks, sections)
            return found._replace(scale=found.scale * (
                2 if sections[0].rows else 1))
        monkeypatch.setattr(StagePlotRenderer, "_best_layout", narrow)
        plot, second = pages(venue())[:2]
        assert any("Lamp types: page 2" in text for text in words(plot))
        assert "Lamp types" not in words(plot)
        assert "Lamp types" in words(second) and overlaps(plot) == []
        picture = pages(venue(), picture=True)[0]
        assert any("Lamp types: in the PDF" in text
                   for text in words(picture))

    @pytest.mark.parametrize("name", (*DEMOS, "venue", "festival"))
    def test_each_lamp_says_its_type(self, qapp, name):
        """A MagicBlade, an Aura and a Hero Spot had the same square."""
        config = venue() if name == "venue" else festival() \
            if name == "festival" else demo(name)
        for picture in (False, True):
            sheet = pages(config, picture=picture)[0]
            types = lamp_types(config, config.fixtures)
            codes = [{sheet.plot.codes.of(fixture.fixture)
                      for fixture in kind.lamps} for kind in types]
            assert all(len(code) == 1 for code in codes)
            assert len(set.union(*codes)) == len(types) > 1
            assert "" not in set.union(*codes)
            assert without_type(sheet) == []

    def test_a_covered_lamp_and_a_mixed_stack_say_it_in_words(self, qapp):
        config = Configuration(stage_width=24.0, fixtures=[
            one("Low", WILD, 1, 1, z=1.0), one("High", HERO, 1, 9, y=0.2,
                                              z=3.0),
            one("A", HERO, 1, 40, x=3, z=3.0), one("B", WILD, 1, 60, x=3,
                                                   z=1.0)])
        sheet = pages(config)[0]
        said = {lamp.fixture.name: [
            cell.text for line in placed.offer.caption.lines for cell in line
            if cell.what == "type"] for placed in sheet.plot.captions
            for lamp in placed.label.owner.lamps[:1]}
        assert said == {"Low": ["a"], "High": [], "A": ["b", "a"]}
        assert without_type(sheet) == [] and overlaps(sheet) == []

    def test_one_type_alone_has_no_letter(self, qapp):
        config = Configuration(fixtures=[
            one("A", HERO, 1, 1), one("B", HERO, 1, 20, x=2)])
        sheet = pages(config)[0]
        assert not sheet.plot.codes and not sheet.plot.shapes.of("code")

    def test_a_picture_has_no_second_page(self, qapp):
        """One line for each type, before the drawing gets smaller."""
        plot = pages(venue(), picture=True)[0]
        with_pages = pages(venue())[0]
        assert plot.plot.sheet.scale <= 1.1 * with_pages.plot.sheet.scale
        assert any("Hero Spot 60" in text and "14 ch" in text
                   for text in words(plot)) or any(
            "14 Channel" in text for text in words(plot))

    def test_without_the_patch_list_it_still_finds_its_page(self, qapp):
        config = demo("festival_mainstage")
        plot, *others = pages(config, patch_list=False)
        assert plot.plot.key_on == 2 and len(others) == 1
        assert "Varytec Hero Spot 60" in words(others[0])
        assert not any("Patch List" in text for text in words(others[0]))
        assert len(pages(demo("club_band"), patch_list=False)) == 1


class TestWhatIsMissing:
    """What the plot had no room for is said on it, and never cut off."""

    @pytest.fixture
    def full(self):
        config = rig(57)
        config.stage_layers.append(StageLayer("Not here", 2.0, visible=False))
        for fixture in config.fixtures[:2]:
            fixture.layer = "Not here"
        for n in range(45):
            fixture = lamp(f"Extra {n}", n % 9 * 0.4 - 2, n // 9 * 0.4 - 1,
                           3.0, group="Front")
            fixture.address = 9 * n + 1
            config.fixtures.append(fixture)
        for n in range(4):
            name = f"A place far off the stage {n}"
            config.spots[name] = Spot(name, 40 + n, 0)
        return config

    @pytest.mark.parametrize("portrait", (False, True))
    @pytest.mark.parametrize("title", (PlotTitle(), GIG))
    def test_in_german(self, german, full, title, portrait):    # noqa: F811
        """At A4 upright the last number was off the paper."""
        full.plot_title = title
        sheet = pages(full, portrait=portrait, show_marks=True)[0]
        assert not [text for text in on_texts(sheet) if "page" in text]
        text = next(text for text in words(sheet) if "Nicht gezeigt:" in text)
        plot = sheet.plot
        for number in (plot.unlabelled, plot.incomplete):
            assert number and f": {number} Lampe" in text
        assert text.endswith(": 4")

    def test_never_longer_than_its_room(self, qapp, full):
        sheet = pages(full, show_marks=True)[0]
        plot, tm = sheet.plot, sheet.plot.sheet.tm
        lost = ["A place far off the stage"] * 4
        for wide in (194, 165):     # the least the title keeps for it
            size, text = plot._fitting(plot.sheet, plot._notes(lost), lost,
                                       wide * tm)
            assert text.endswith(": 4") and size >= 2.1
            assert plot.sheet.width_of(text, size, True) <= wide * tm

    def test_the_names_are_in_the_patch_list(self, qapp, full):
        """"Other names left out: 5": among them both towers."""
        plot, second = pages(full, show_marks=True)[:2]
        assert plot.plot.unnamed
        texts = words(second)
        assert "Not named on the plot" in texts
        found = " ".join(texts)
        for thing, text in plot.plot.left_out:
            assert all(word in found for word in text.split())
            if not isinstance(thing, str):
                assert " · D " in text or text.startswith("D ")

    def test_no_sign_for_what_is_not_there(self, qapp, monkeypatch):
        """"Top = height of a tower" when no tower had its text."""
        config = Configuration(stage_elements=[
            StageElement("truss-tower", 2, 0, width=0.5, depth=0.5,
                         label="Tower"),
            StageElement("truss-straight", 0, 1, width=4, depth=0.3)])
        top, side = "Top = height of a tower", \
            "SR, SL = truss middle to centre line"
        assert {top, side} <= set(words(pages(config)[0]))
        from gui import plot_texts
        place = StagePlotRenderer._place_along
        monkeypatch.setattr(
            StagePlotRenderer, "_place_along", lambda self, truss, texts:
            None if truss.label else place(self, truss, texts))
        monkeypatch.setattr(plot_texts.Places, "find",
                            lambda self, label: None)
        sheet = pages(config)[0]
        assert sheet.plot.unnamed == 1
        assert not {top, side} & set(words(sheet))
        assert "D = truss middle to front edge" in words(sheet)


def rows_of(sheets) -> list:
    """The rows of the patch pages, their texts from left to right."""
    found = {}
    for n, sheet in enumerate(sheets):
        for text in sheet.texts:
            found.setdefault((n, round(text.room.top())), []).append(text)
    return [[text.text for text in sorted(
        row, key=lambda text: text.room.left())]
        for _place, row in sorted(found.items())
        if any(re.match(r"U\d+\.\d", text.text) for text in row)]


class TestPatchPages:
    @pytest.mark.parametrize("name", (*DEMOS, "venue"))
    def test_every_lamp_once_and_in_order(self, qapp, name):
        config = venue() if name == "venue" else demo(name)
        rows = rows_of(pages(config)[1:])
        there = [tuple(map(int, re.match(r"U(\d+)\.(\d+)", row[0]).groups()))
                 for row in rows]
        assert there == sorted((f.universe, f.address)
                               for f in config.fixtures)

    def test_what_a_row_says(self, qapp):
        row = next(row for row in rows_of(pages(venue())[1:])
                   if row[0] == "U2.21-26")
        assert row == ["U2.21-26", "2", "Mystery Light 1",
                       "Nobody Mystery Light", "Mode X", "6 *", "Group 1",
                       "Truss 2", "5 m", "SR 4.5 m", "2.4 m"]

    def test_no_column_without_anything_in_it(self, qapp):
        heads = {"#", "Truss or layer"}
        assert heads <= set(words(pages(venue())[1]))
        config = demo("club_band")      # no numbers, no trusses, no layers
        assert not heads & set(words(pages(config)[1]))
        config.fixtures[3].number = 7
        assert heads & set(words(pages(config)[1])) == {"#"}
        row, = (row for row in rows_of(pages(config)[1:]) if "7" in row)
        assert row[1:3] == ["7", config.fixtures[3].name]

    def test_the_same_as_the_fixture_list(self, qapp, tmp_path):
        """No second truth: compared with the file it writes."""
        from utils.fixture_io import write_fixture_list_csv
        config = demo("festival_mainstage")
        path = tmp_path / "rig.csv"
        write_fixture_list_csv(str(path), config)
        with open(path, newline="") as f:
            table = {row["name"]: row for row in csv.DictReader(f)}
        for universe in patch_list(config, config.fixtures):
            for fixture in universe.lamps:
                row = table[fixture.name]
                assert int(row["address"]) == fixture.first
                assert int(row["channels"]) == fixture.channels
                assert row["model"].strip() == fixture.model
                assert float(row["z"]) == pytest.approx(fixture.row["z"])

    @pytest.mark.parametrize("portrait", (False, True))
    def test_the_head_of_the_table_on_each_page(self, qapp, portrait):
        config = venue()
        config.fixtures += [
            one(f"More {n}", NOBODY, 9, 1 + 6 * n, (n % 20 - 10) * 0.6,
                (n // 20 - 2) * 0.9) for n in range(80)]
        found = pages(config, portrait=portrait)
        assert len(found) > 3
        for sheet in found[1:]:
            table = [text for text in words(sheet) if re.match(
                r"U\d+\.\d|Address$|Universe", text)]
            assert table[0].startswith("Universe") and table[1] == "Address"
            assert not table[-1].startswith(("Universe", "Address"))
        assert "Universe 9 (continued)" in sum(map(words, found), [])

    def test_a_block_for_each_universe(self, qapp):
        texts = sum(map(words, pages(venue())[1:]), [])
        for heading in ("Universe 1", "Universe 2", "Universe 3 · Floor",
                        "Universe 4", "Universe 5"):
            assert heading in texts
        # 2 heads (one lies on the next lamp), 3 pars, 2 of 6, 2 strips.
        assert any(re.fullmatch(r"\d+ of 512 channels used · 9 lamps", text)
                   for text in texts)

    def test_addresses_used_twice(self, qapp):
        texts = sum(map(words, pages(venue())[1:]), [])
        assert any(text.startswith("! Used more than once: U1.5-12 by Hero "
                                   "Spot 60 0, Retro Flat Par")
                   for text in texts)
        assert "U1.1-14 !" in texts and "U1.5-12 !" in texts
        assert sum(text.startswith("! Used") for text in texts) == 1
        assert any(text.startswith("! Past channel 512: ")
                   for text in texts)
        # Who reads down the rows must not miss it.
        assert "U5.508-521 !" in texts and "U5.508-521" not in texts

    @pytest.mark.parametrize("portrait", (False, True))
    def test_each_page_explains_its_columns(self, qapp, portrait):
        """They are handed out without the plot."""
        for sheet in pages(venue(), portrait=portrait)[1:]:
            found = " ".join(words(sheet))
            for text in ("SR, SL = stage right", "facing the audience",
                         "from the front edge", "above the stage floor."):
                assert text in found

    def test_what_hangs_on_each_truss(self, qapp):
        """The sum of all lamps, a third of them on the floor, says nothing
        about a truss."""
        config = festival()
        nobody = one("New", NOBODY, 9, 1, docked_to="Tower L")
        config.fixtures.append(nobody)
        texts = sum(map(words, pages(config)[1:]), [])
        assert "Back Truss: 12 lamps · Weight 134.4 kg · Power 2400 W" \
            in texts
        assert "Tower L: 5 lamps · Weight 18.4 kg (not known: 1 lamp) · " \
            "Power 400 W (not known: 1 lamp)" in texts
        assert any(text.startswith("Not on a truss: 16 lamps · ")
                   for text in texts)
        order = [text.split(":")[0] for text in texts if re.match(
            r"(\w+ Truss|Tower \w|Not on a truss): ", text)]
        assert order == ["Back Truss", "Front Truss", "Mid Truss",
                         "Rear Truss", "Tower L", "Tower R",
                         "Not on a truss"]
        assert "On each truss" not in sum(map(words, pages(
            demo("club_band"))[1:]), [])

    def test_with_a_lamp_that_is_not_shown(self, qapp):
        config = Configuration(
            fixtures=[one("Seen", NOBODY, 1, 1), one(
                "Away", NOBODY, 1, 4, layer="H")],
            stage_layers=[StageLayer("H", 1.0, visible=False)])
        texts = words(pages(config)[1])
        assert "! Used more than once: U1.4-6 by Seen, Away (not shown)" \
            in texts
        assert "Not shown: H (1 lamp)" in texts
        assert [row[0] for row in rows_of(pages(config)[1:])] == ["U1.1-6 !"]
        assert len(rows_of(pages(config, include_hidden=True)[1:])) == 2

    def test_many_on_one_address_are_one_line(self, qapp):
        config = Configuration(fixtures=[
            one(f"P {n}", NOBODY, 1, 1, x=n * 0.7 - 7) for n in range(20)])
        found = [text for text in words(pages(config)[1])
                 if text.startswith("!")]
        assert found == ["! Used more than once: U1.1-6 by P 0, P 1, P 2, "
                         "P 3, P 4, P 5, P 6, and 13 more"]

    def test_the_totals(self, qapp):
        config = Configuration(fixtures=[
            one("A", HERO, 1, 1), one("B", HERO, 2, 1, x=2),
            one("C", NOBODY, 2, 30, x=-2)])
        assert ("3 lamps · 2 universes · 34 channels · Power 200 W (not "
                "known: 1 lamp) · Weight 9.2 kg (not known: 1 lamp)"
                ) in words(pages(config)[1])
        config.fixtures = config.fixtures[2:]
        assert "1 lamp · 1 universe · 6 channels" in words(pages(config)[1])

    def test_no_lamps_no_pages(self, qapp):
        assert len(pages(Configuration())) == 1


class TestTheFile:
    @pytest.mark.parametrize("portrait", (False, True))
    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    def test_the_sizes_of_the_pages(self, qapp, tmp_path, paper, portrait):
        """The plot has the paper chosen, the lists are A4."""
        path = tmp_path / "plot.pdf"
        plot = StagePlotRenderer(venue(), "rig", portrait=portrait)
        plot.render(str(path), paper)
        boxes = [tuple(map(float, box)) for box in re.findall(
            rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", path.read_bytes())]
        assert len(boxes) == plot.pages > 1
        for n, (wide, high) in enumerate(boxes):
            size = PAPER_PRESETS["A4" if n else paper][:2]
            size = size[::-1] if portrait else size
            assert wide / 72 * 25.4 == pytest.approx(size[0], abs=0.5)
            assert high / 72 * 25.4 == pytest.approx(size[1], abs=0.5)

    def test_an_upright_picture(self, qapp, tmp_path):
        from PyQt6.QtGui import QImage
        path = tmp_path / "plot.png"
        StagePlotRenderer(venue(), "rig", portrait=True).render(
            str(path), "A4", 100)
        image = QImage(str(path))
        assert (image.width(), image.height()) == (827, 1169)

    def test_no_contact_in_the_hidden_data(self, qapp, tmp_path):
        """What a PDF says about itself is not seen on the paper."""
        path = tmp_path / "plot.pdf"
        StagePlotRenderer(venue(), "rig").render(str(path))
        data = path.read_bytes()
        for text in (FULL.name, FULL.contact[:10]):
            assert text.encode() not in data
            assert text.encode("utf-16-be") not in data


def test_wrapped(qapp):
    sheet = Sheet(297 * MM, 210 * MM, MM)

    def lines(text, width, most=40):
        return sheet.wrapped(text, 2.5, False, width * MM, most)
    assert lines("", 20) == ([], True)
    assert lines("one\ntwo", 20) == (["one", "two"], True)
    found, all_there = lines("some words that go on and on", 12)
    assert all_there and " ".join(found) == "some words that go on and on"
    found, all_there = lines("x" * 90, 12)
    assert all_there and "".join(found) == "x" * 90
    found, all_there = lines("word " * 90, 12, 2)
    assert not all_there and len(found) == 2 and found[1].endswith(" …")
    for line in lines("x" * 30 + " word" * 20, 12)[0]:
        assert sheet.width_of(line, 2.5) <= 12 * MM
