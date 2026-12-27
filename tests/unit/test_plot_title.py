"""The title block of a project (config.models.PlotTitle, finding 45 of
docs/stage-setup-plan.md): saved only when something is in it, undone like the
rest of the rig, and never in another project."""

import os
import pickle

import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.models import Configuration, PlotTitle, Song
from tests.unit.test_plot_page import DEMOS, ROOT, demo
from tests.unit.test_stage_undo import (    # noqa: F401
    config, there_and_back, undo)
from utils import user_warnings

FULL = PlotTitle("Example Tour", "Club Example", "A. Example",
                 "+49 30 5550100, a@example.org", "3",
                 "Doors 19:00\nHaze is needed")


def saved(config, tmp_path):
    path = tmp_path / "p.lms"
    config.save(str(path))
    return path, yaml.safe_load(path.read_text())


class TestTheFile:
    def test_there_and_back(self, tmp_path):
        path, data = saved(Configuration(plot_title=FULL), tmp_path)
        assert data["plot_title"] == FULL._asdict()
        assert Configuration.load(str(path)).plot_title == FULL

    @pytest.mark.parametrize("title", (PlotTitle(), PlotTitle(notes=" \n")))
    def test_nothing_is_left_of_an_empty_one(self, tmp_path, title):
        path, data = saved(Configuration(plot_title=title), tmp_path)
        assert "plot_title" not in data
        assert Configuration.load(str(path)).plot_title == PlotTitle()

    def test_only_the_fields_with_something_in_them(self, tmp_path):
        _path, data = saved(Configuration(
            plot_title=PlotTitle(venue="Club Example")), tmp_path)
        assert data["plot_title"] == {"venue": "Club Example"}

    @pytest.mark.parametrize("name", DEMOS)
    def test_an_old_project_stays_as_it_was(self, tmp_path, name):
        config = demo(name)
        assert config.plot_title == PlotTitle()
        before = pickle.dumps(config, 5)
        _path, data = saved(config, tmp_path)
        assert "plot_title" not in data
        assert pickle.dumps(Configuration.load(os.path.join(
            ROOT, "demos", "rigs", f"{name}.lms")), 5) == before

    def test_typed_by_hand_or_by_a_newer_app(self, tmp_path):
        path = tmp_path / "p.lms"
        path.write_text("plot_title: {version: 1.2, venue: null, logo: x}\n")
        user_warnings.get_log().clear()
        assert Configuration.load(str(path)).plot_title == PlotTitle(
            version="1.2")
        assert any("logo" in str(warning)
                   for warning in user_warnings.get_log().entries())


class TestUndo:
    def test_a_change_is_a_step(self, undo, config):     # noqa: F811
        before = pickle.dumps(config, 5)
        with undo.step("title block", [config]):
            config.plot_title = FULL
        assert undo.stack.undoText() == "Change title block"
        there_and_back(undo, config, before)

    def test_the_same_again_is_none(self, undo, config):     # noqa: F811
        config.plot_title = FULL
        before = pickle.dumps(config, 5)
        with undo.step("title block", [config]):
            config.plot_title = PlotTitle(*FULL)
        assert not undo.stack.count()
        assert pickle.dumps(config, 5) == before


class TestItStaysAtHome:
    """A name and a phone number go nowhere without being asked for."""

    def test_not_with_songs(self):
        from utils.config_merge import merge_shows
        target = Configuration()
        merge_shows(target, Configuration(
            plot_title=FULL, songs={"S": Song("S")}), ["S"])
        assert "S" in target.songs and target.plot_title == PlotTitle()

    def test_not_with_a_morphed_show(self):
        from tests.unit.test_morph_compile import (
            _config, _edge, _fixture, _lane, _song)
        from utils.morph.compile import apply_morph, compile_setlist
        from utils.morph.plan import MorphPlan
        lane = _lane("Pars", ["PARS"])
        source = _config({"PARS": [_fixture("p1")]},
                         {"S": _song(lanes=[lane])})
        source.plot_title = FULL
        target = _config({"WASH": [_fixture("w1", group="WASH")]})
        plan = MorphPlan(edges=[_edge(lane, "dimmer", "WASH")])
        apply_morph(compile_setlist(source, plan, target), target, plan)
        assert "S" in target.songs and target.plot_title == PlotTitle()

    @pytest.mark.parametrize("ending", ("csv", "json"))
    def test_not_with_a_fixture_list(self, tmp_path, ending):
        from utils.fixture_io import write_fixture_list
        config = demo("club_band")
        config.plot_title = FULL
        path = tmp_path / f"rig.{ending}"
        write_fixture_list(str(path), config)
        text = path.read_text()
        assert not any(part in text for part in (
            FULL.show, FULL.venue, FULL.name, FULL.contact[:10]))

    def test_no_template_has_one(self):
        for kind in ("rigs", "shows"):
            for name in DEMOS:
                with open(os.path.join(ROOT, "demos", kind,
                                       f"{name}.lms")) as f:
                    assert "plot_title" not in f.read()
