"""What opening a project leaves behind: nothing of the previous one, and
no unsaved changes (code review 2026-12: #11, #70, #72, #71), driven
through the real MainWindow.
"""
from __future__ import annotations

import os
import shutil
import threading
import time

import pytest
import yaml

from config.models import Configuration, Fixture, FixtureGroup, FixtureMode, \
    ShowEffect, Universe
from tests.e2e.conftest import (PAR_MFR, PAR_MODE_6CH, PAR_MODEL,
                                TAB_FIXTURES, goto_tab, project_path)
from tests.e2e.test_project_file_safety import (make_song, make_wav,
                                                save, wait_audio)


def open_project(window, path):
    """File > Open Project, after the file dialog."""
    window._pending_config_path = str(path)
    window._do_load_configuration()
    assert window.config_path == str(path)


def par(name, address, *groups, **kw):
    return Fixture(universe=1, address=address, manufacturer=PAR_MFR,
                   model=PAR_MODEL, name=name, groups=list(groups),
                   current_mode=PAR_MODE_6CH,
                   available_modes=[FixtureMode(name=PAR_MODE_6CH,
                                                channels=6)], **kw)


def write_rig(path, colour, *empty_groups, **group_kw):
    pars = [par("P1", 1, "Front"), par("P2", 7, "Front", x=2.0)]
    config = Configuration(
        fixtures=pars,
        groups={"Front": FixtureGroup("Front", list(pars), color=colour,
                                      **group_kw),
                **{name: FixtureGroup(name, [], color="#abcdef")
                   for name in empty_groups}},
        universes={1: Universe(id=1, name="U", output={})})
    path.parent.mkdir(exist_ok=True)
    config.save(str(path))
    return path


def raw(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


class TestNothingLeaksIntoTheNextProject:
    def test_group_colours_and_empty_groups(self, main_window, tmp_path,
                                            message_boxes):
        a = write_rig(tmp_path / "a" / "a.lms", "#4477cc")
        b = write_rig(tmp_path / "b" / "b.lms", "#123456", "Later")
        open_project(main_window, a)
        goto_tab(main_window, TAB_FIXTURES)
        main_window.fixtures_tab._create_group("OnlyInA", "accent")
        open_project(main_window, b)
        saved = save(main_window, message_boxes)
        assert {name: g.color for name, g in saved.groups.items()} == {
            "Front": "#123456", "Later": "#abcdef"}

        # A group made here gets the first free colour, whatever A used.
        main_window.fixtures_tab._create_group("New")
        assert main_window.config.groups["New"].color == \
            main_window.fixtures_tab.predefined_colors[0].name()

    @pytest.mark.parametrize("name", ["theatre_static", "festival_mainstage"])
    def test_saved_as_if_it_was_opened_first(self, main_window, tmp_path,
                                             message_boxes, name):
        for folder in ("first", "second"):
            shutil.copytree(project_path("demos/shows"), tmp_path / folder)

        def visit_and_save(folder):
            open_project(main_window, tmp_path / folder / f"{name}.lms")
            for index in range(7):
                goto_tab(main_window, index)
            save(main_window, message_boxes)
            return raw(main_window.config_path)
        first = visit_and_save("first")
        open_project(main_window, tmp_path / "first" / "club_band.lms")
        for index in range(7):
            goto_tab(main_window, index)
        main_window.fixtures_tab._create_group("Leak")
        assert visit_and_save("second") == first


class TestExportIntensity:
    def test_it_survives_group_edits_save_and_reopen(
            self, main_window, tmp_path, dialogs, message_boxes):
        path = write_rig(tmp_path / "p" / "p.lms", "#4477cc")
        open_project(main_window, path)

        def set_120(dialog):
            dialog._group_spinboxes["Front"].setValue(120)
            return 1
        dialogs.on("WorkspaceOptionsDialog", set_120)
        import gui.gui
        exported = []
        with pytest.MonkeyPatch.context() as m:
            m.setattr(gui.gui, "create_qlc_workspace",
                      lambda config, options: exported.append(
                          options["group_intensities"]))
            message_boxes.expect("Success")
            main_window.create_workspace()
        assert exported == [{"Front": 120}]

        goto_tab(main_window, TAB_FIXTURES)
        tab = main_window.fixtures_tab
        tab.table.selectRow(1)
        tab._assign_selected_to_group("Side")
        tab.duplicate_btn.click()
        saved = save(main_window, message_boxes)
        assert saved.groups["Front"].export_intensity == 120
        open_project(main_window, path)
        assert main_window.config.groups["Front"].export_intensity == 120

    def test_the_command_line_export_uses_it(self, tmp_path):
        """It only knows the project file, not the options dialog."""
        from utils.export_cli import run_export_cli
        source = Configuration.load(project_path(
            "demos/shows/theatre_static.lms"))

        def export(intensity):
            for group in source.groups.values():
                group.export_intensity = intensity
            source.write_copy(str(tmp_path / "p.lms"))
            out = tmp_path / f"{intensity}.qxw"
            assert run_export_cli([str(tmp_path / "p.lms"),
                                   "--out", str(out)]) == 0
            return out.read_bytes()
        assert export(255) != export(120)


class TestOpeningIsNotAnEdit:
    """#72: the marker, and with it the autosave, reacts to edits only."""

    def _visit_everything(self, window):
        for index in range(7):
            goto_tab(window, index)
        for name in window.config.songs:
            window.shows_tab._load_show(name)

    @pytest.mark.parametrize("name", [
        "demos/shows/theatre_static.lms", "demos/rigs/club_band.lms",
        "tests/fixtures/legacy_band_midsize.yaml"])
    def test_shipped_projects(self, main_window, tmp_path, name):
        path = tmp_path / os.path.basename(name)
        shutil.copy(project_path(name), path)
        open_project(main_window, path)
        assert not main_window.is_config_dirty()
        assert not main_window.windowTitle().endswith(" *")
        self._visit_everything(main_window)
        assert not main_window.is_config_dirty()
        main_window._autosave_tick()
        main_window.wait_for_background_workers()
        assert [p.name for p in tmp_path.glob("*.autosave")] == []

    def test_a_project_the_tabs_complete(self, main_window, tmp_path):
        """No group colours, no universe for the fixtures, groups not in
        the fixtures' order, and audio named by its full path."""
        audio = tmp_path / "audiofiles" / "a.wav"
        audio.parent.mkdir()
        make_wav(audio)
        pars = [par("P1", 1, "Z", "A"), par("P2", 7, "A")]
        for fixture in pars:
            fixture.universe = 3
        songs = {name: make_song(name, str(audio)) for name in ("X", "Y")}
        path = tmp_path / "p.lms"
        Configuration(
            fixtures=pars, songs=songs,
            groups={"A": FixtureGroup("A", list(pars)),
                    "Z": FixtureGroup("Z", pars[:1])}).save(str(path))
        open_project(main_window, path)
        assert not main_window.is_config_dirty()
        self._visit_everything(main_window)
        wait_audio(main_window.shows_tab.audio_lane)
        assert not main_window.is_config_dirty()
        assert [s.timeline_data.audio_file_path
                for s in main_window.config.songs.values()] == ["a.wav"] * 2

        main_window.config.fixtures[0].x += 1.0
        assert main_window.is_config_dirty()

    def test_a_converted_legacy_song_is_unsaved(self, main_window, tmp_path):
        song = make_song("Old")
        song.timeline_data = None
        song.effects = [ShowEffect(show_part=song.parts[0].name,
                                   fixture_group="Front", effect="static",
                                   speed="1", color="#ff0000")]
        path = write_rig(tmp_path / "p" / "p.lms", "#4477cc")
        config = Configuration.load(str(path))
        config.songs = {"Old": song}
        config.save(str(path))
        open_project(main_window, path)
        assert main_window.config.songs["Old"].timeline_data is not None
        assert main_window.is_config_dirty()


class TestNoRecoveryFileOutlivesASave:
    """#71."""

    def test_a_save_during_an_autosave(self, main_window, tmp_path,
                                       message_boxes, monkeypatch):
        path = write_rig(tmp_path / "p" / "p.lms", "#4477cc")
        open_project(main_window, path)
        import utils.autosave
        write, running = utils.autosave.write_snapshot, threading.Event()

        def slow_write(data, dest):
            running.set()
            time.sleep(0.3)
            write(data, dest)
        monkeypatch.setattr(utils.autosave, "write_snapshot", slow_write)
        main_window.config.fixtures[0].x = 1.0
        main_window._autosave_tick()
        assert running.wait(5)
        main_window.config.fixtures[0].x = 2.0
        main_window.stage_tab.update_from_config()
        assert save(main_window, message_boxes).fixtures[0].x == \
            pytest.approx(2.0)
        main_window.wait_for_background_workers()
        assert utils.autosave.find_recoverable(str(path), str(tmp_path)) \
            is None
        assert list(path.parent.glob("*.autosave")) == []

    def test_the_other_projects_backup_is_not_cleared(
            self, main_window, tmp_path, message_boxes):
        """Unsaved work in A, then B is opened and saved."""
        from utils.autosave import find_recoverable
        a = write_rig(tmp_path / "a" / "a.lms", "#4477cc")
        b = write_rig(tmp_path / "b" / "b.lms", "#123456")
        open_project(main_window, a)
        main_window.config.fixtures[0].x = 1.5
        main_window._autosave_tick()
        main_window.wait_for_background_workers()
        backup = find_recoverable(str(a), str(tmp_path))
        assert backup
        open_project(main_window, b)
        save(main_window, message_boxes)
        assert find_recoverable(str(a), str(tmp_path)) == backup
        assert Configuration.load(backup).fixtures[0].x == 1.5

    def test_recovered_untitled_work_that_was_saved(
            self, main_window, tmp_path, monkeypatch, message_boxes):
        """Saved before the next autosave tick: the next launch offered
        the same recovery again."""
        from PyQt6.QtWidgets import QMessageBox
        from utils.autosave import autosave_dir, find_recoverable
        os.makedirs(autosave_dir(), exist_ok=True)
        backup = os.path.join(autosave_dir(), "untitled.autosave.yaml")
        shutil.copy(write_rig(tmp_path / "p" / "p.lms", "#4477cc"), backup)
        with monkeypatch.context() as m:
            m.setattr(QMessageBox, "question",
                      lambda *a, **k: QMessageBox.StandardButton.Yes)
            main_window._offer_launch_recovery()
        assert main_window.is_config_dirty()
        main_window.config_path = str(tmp_path / "saved.lms")
        assert len(save(main_window, message_boxes).fixtures) == 2
        assert find_recoverable(None, autosave_dir()) is None
