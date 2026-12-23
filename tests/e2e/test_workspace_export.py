"""Exporting the QLC+ workspace from the main window: what one export
leaves behind for the project and for the next export (code review
2026-12: #32, #38).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from config.models import (Configuration, Fixture, FixtureGroup,
                           LightBlock, LightLane,
                           MovementBlock, PauseShowConfig,
                           ShowPart, Song, TimelineData)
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


class TestPauseShow:
    """The generated pause show (older project files) lives only in the
    workspace."""

    PAUSE = PauseShowConfig(enabled=True, color="#0000FF",
                            trigger_device="Pad", trigger_channel=3)

    def test_a_song_called_pause_is_left_alone(self, main_window, export,
                                               tmp_path):
        path = write_club_band(tmp_path, song("PAUSE"), song("Two"),
                               pause_show=self.PAUSE)
        open_project(main_window, path)
        mine = main_window.config.songs["PAUSE"]
        root = export()
        assert list(main_window.config.songs) == ["PAUSE", "Two"]
        assert main_window.config.songs["PAUSE"] is mine
        assert [f.get("Name") for f in functions(root, "Show")] == [
            "PAUSE", "Two", "PAUSE (2)"]
        assert not main_window.is_config_dirty()

    def test_every_export_is_the_same(self, main_window, export, tmp_path):
        path = write_club_band(tmp_path, song("One"), pause_show=self.PAUSE)
        open_project(main_window, path)
        first, second = export(), export()
        assert [f.get("Name") for f in functions(first, "Show")] == [
            "One", "PAUSE"]
        assert ET.tostring(first) == ET.tostring(second)
        # the trigger's MIDI input is patched and its button uses it
        midi = [u for u in first.iter(NS + "Universe")
                if u.find(NS + "Input") is not None]
        assert [u.find(NS + "Input").get("Profile") for u in midi] == ["Pad"]
        button = next(b for b in first.iter(NS + "Button")
                      if b.get("Caption") == "PAUSE")
        assert button.find(NS + "Input").get("Universe") == midi[0].get("ID")
        assert main_window.config.midi_input_devices == []

    def test_a_fixture_in_two_groups_plays_once(self, tmp_path):
        """#35: its groups' lanes would send it two different movements."""
        path = write_club_band(tmp_path, song("One"), pause_show=self.PAUSE)
        config = Configuration.load(str(path))
        mover = config.groups["Movers"].fixtures[0]
        extra = Fixture(
            universe=9, address=1, manufacturer=mover.manufacturer,
            model=mover.model, name="Extra", groups=["All"],
            current_mode=mover.current_mode,
            available_modes=mover.available_modes)
        mover.groups.append("All")
        config.fixtures.append(extra)
        config.groups["All"] = FixtureGroup("All", [mover, extra])
        config.songs = {}
        out = tmp_path / "x.qxw"
        create_qlc_workspace(config, None, output_path=str(out))
        played = [value.get("ID")
                  for scene in functions(ET.parse(out).getroot(), "Scene")
                  for value in scene.iter(NS + "FixtureVal")]
        assert len(played) == len(set(played)) == len(config.fixtures)

    def test_a_failed_export_leaves_the_songs_alone(self, tmp_path,
                                                    monkeypatch):
        path = write_club_band(tmp_path, song("PAUSE"), pause_show=self.PAUSE)
        config = Configuration.load(str(path))
        mine = config.songs["PAUSE"]

        def fail(*args, **kwargs):
            raise RuntimeError("disk full")
        monkeypatch.setattr("utils.create_workspace.create_shows", fail)
        with pytest.raises(RuntimeError):
            create_qlc_workspace(config, None,
                                 output_path=str(tmp_path / "x.qxw"))
        assert config.songs == {"PAUSE": mine}
        assert config.songs["PAUSE"] is mine


@pytest.mark.parametrize("keys, exports", [
    (["Return"], False), (["Enter"], False), (["Escape"], False),
    (["Tab", "Space"], True)])
def test_enter_on_the_preflight_warning_cancels(
        main_window, monkeypatch, keys, exports):
    """Exporting past an open pre-flight takes a deliberate choice."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QMessageBox

    from gui.dialogs.workspace_options_dialog import WorkspaceOptionsDialog

    asked = []

    def press(box):
        asked.append(box.text())
        box.show()
        for key in keys:
            if key == "Tab":
                next(b for b in box.buttons()
                     if b.text() == "Continue Anyway").setFocus()
            else:
                QTest.keyClick(box.focusWidget() or box,
                               getattr(Qt.Key, f"Key_{key}"))

    reached = []
    monkeypatch.setattr(QMessageBox, "exec", press, raising=False)
    monkeypatch.setattr(WorkspaceOptionsDialog, "exec",
                        lambda self: reached.append(1) or 0, raising=False)
    monkeypatch.setattr(main_window, "_preflight_export_warning",
                        lambda: "2 of 5 open")
    main_window.createWorkspaceAction.trigger()
    assert asked == ["2 of 5 open"]
    assert bool(reached) == exports


def test_the_preflight_warning_is_in_the_language_of_the_app(
        main_window, tmp_path, qapp):
    from tests.visual.test_german_dialogs import _German
    from utils.morph.preflight import PreflightChecklist, PreflightItem
    main_window.config_path = str(tmp_path / "gig.lms")
    PreflightChecklist(items=[PreflightItem(
        "flash:A:000", "flash", "A", "", "")]).save(
            PreflightChecklist.default_path(main_window.config_path))
    assert "INCOMPLETE (1 item(s) open)" in \
        main_window._preflight_export_warning()
    german = _German()
    qapp.installTranslator(german)
    try:
        assert "UNVOLLSTÄNDIG (1 Punkt(e) offen)" in \
            main_window._preflight_export_warning()
    finally:
        qapp.removeTranslator(german)
