"""Exporting the QLC+ workspace from the main window: what one export
leaves behind for the project and for the next export (code review
2026-12: #32).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from config.models import (Configuration, LightBlock, LightLane,
                           MovementBlock, ShowPart, Song, TimelineData)
from tests.e2e.conftest import project_path
from tests.e2e.test_project_switch import open_project
from utils.create_workspace import create_qlc_workspace

NS = "{http://www.qlcplus.org/Workspace}"


@pytest.fixture
def export(main_window, tmp_path, dialogs, message_boxes, monkeypatch):
    """File > Create QLC+ Workspace with the dialog's defaults; returns
    the root element. The menu always writes into the app folder."""
    out = tmp_path / "out.qxw"
    monkeypatch.setattr(
        "gui.gui.create_qlc_workspace",
        lambda config, options: create_qlc_workspace(
            config, options, output_path=str(out)))

    def run():
        dialogs.on("WorkspaceOptionsDialog", lambda dialog: 1)
        message_boxes.expect("Success")
        main_window.create_workspace()
        root = ET.parse(out).getroot()
        out.unlink()
        return root
    return run


def functions(root, kind):
    return [f for f in root.iter(NS + "Function") if f.get("Type") == kind]


def song(name, *movements):
    block = LightBlock(start_time=0.0, end_time=2.0, effect_name="",
                       movement_blocks=list(movements))
    return Song(
        name=name,
        parts=[ShowPart(name="A", color="#fff", signature="4/4", bpm=120.0,
                        num_bars=1, transition="instant")],
        timeline_data=TimelineData(lanes=[LightLane(
            name="Movers", fixture_targets=["Movers"],
            light_blocks=[block])]))


def write_club_band(tmp_path, *songs, **settings):
    """The club_band rig with these songs."""
    config = Configuration.load(project_path("demos/rigs/club_band.lms"))
    config.songs = {s.name: s for s in songs}
    for key, value in settings.items():
        setattr(config, key, value)
    path = tmp_path / "p.lms"
    config.save(str(path))
    return path


@pytest.mark.parametrize("rig", ["club_band", "theatre_static",
                                 "festival_mainstage"])
def test_exporting_is_not_an_edit(main_window, export, tmp_path, rig):
    path = tmp_path / "p.lms"
    Configuration.load(project_path(f"demos/rigs/{rig}.lms")).save(str(path))
    open_project(main_window, path)
    export()
    assert not main_window.is_config_dirty()


class TestExportingTwice:
    def _steps(self, root):
        return [step.text for f in functions(root, "Sequence")
                for step in f.iter(NS + "Step")]

    def test_a_plane_movement_follows_the_stage(self, main_window, export,
                                                tmp_path):
        path = write_club_band(tmp_path, song("One", MovementBlock(
            start_time=0.0, end_time=2.0, effect_type="circle",
            pan_amplitude=20.0, tilt_amplitude=20.0,
            target_plane_name="Back")))
        open_project(main_window, path)
        before = self._steps(export())
        assert not main_window.is_config_dirty()
        main_window.config.stage_height += 4.0
        second = self._steps(export())

        # A project that was never exported before
        path2 = tmp_path / "fresh" / "p.lms"
        path2.parent.mkdir()
        main_window.config.write_copy(str(path2))
        open_project(main_window, path2)
        fresh = self._steps(export())
        assert second == fresh != before

