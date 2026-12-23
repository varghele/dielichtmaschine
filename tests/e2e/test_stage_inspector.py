"""The Stage tab's inline orientation panel writes what the user changed
and nothing else, driven through the real MainWindow (code review
2026-12: #57)."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog

from config.models import (Configuration, Fixture, FixtureGroup, FixtureMode,
                           Universe)
from tests.e2e.conftest import MH_MFR, MH_MODEL, TAB_STAGE, goto_tab


def _mover(name, address, **kw):
    return Fixture(universe=1, address=address, manufacturer=MH_MFR,
                   model=MH_MODEL, name=name, groups=["Movers"],
                   current_mode="Std", type="MH",
                   available_modes=[FixtureMode(name="Std", channels=16)],
                   **kw)


@pytest.fixture
def stage(main_window, tmp_path):
    """A saved rig, opened: MH1 inverted on both axes and hanging at the
    group's default, MH2 not inverted, standing at its own height."""
    fixtures = [
        _mover("MH1", 1, z=4.0, invert_pan=True, invert_tilt=True,
               mounting="hanging", pitch=90.0),
        _mover("MH2", 17, x=2.0, z=1.0, mounting="standing", yaw=30.0,
               orientation_uses_group_default=False,
               z_uses_group_default=False)]
    cfg = Configuration(
        fixtures=fixtures,
        groups={"Movers": FixtureGroup("Movers", list(fixtures),
                                       default_pitch=90.0,
                                       default_z_height=4.0)},
        universes={1: Universe(id=1, name="U", output={})})
    path = str(tmp_path / "rig.lms")
    cfg.save(path)
    main_window.config = Configuration.load(path)
    main_window._rebind_tabs_to_config()
    goto_tab(main_window, TAB_STAGE)
    return main_window.stage_tab


def select(stage, *names):
    stage.stage_view.scene.clearSelection()
    for name in names:
        stage.stage_view.fixtures[name].setSelected(True)
    return stage.orientation_panel


def flags(stage):
    return [(f.invert_pan, f.invert_tilt) for f in stage.config.fixtures]


def pose(fixture):
    return (fixture.mounting, fixture.yaw, fixture.pitch, fixture.roll,
            fixture.orientation_uses_group_default)


def test_a_height_edit_keeps_the_invert_flags(stage):
    panel = select(stage, "MH1")
    assert panel.invert_pan_checkbox.isChecked()
    assert panel.invert_tilt_checkbox.isChecked()
    panel.z_spin.setValue(5.0)
    assert stage.config.fixtures[0].z == 5.0
    assert flags(stage) == [(True, True), (False, False)]


def test_a_click_writes_that_flag_to_the_selected_fixture_only(stage):
    panel = select(stage, "MH2")
    assert not panel.invert_pan_checkbox.isChecked()
    panel.invert_pan_checkbox.click()
    assert flags(stage) == [(True, True), (True, False)]
    select(stage, "MH1").z_spin.setValue(5.0)
    assert flags(stage) == [(True, True), (True, False)]
    select(stage, "MH1").invert_tilt_checkbox.click()
    assert flags(stage) == [(True, False), (True, False)]


def test_a_click_without_a_selection_is_not_kept_for_the_next_one(stage):
    panel = select(stage)
    panel.invert_tilt_checkbox.click()
    assert not panel.invert_tilt_checkbox.isChecked()
    boxes = (panel.invert_pan_checkbox, panel.invert_tilt_checkbox)
    assert not any(box.isEnabled() for box in boxes)
    select(stage, "MH1")
    assert all(box.isEnabled() for box in boxes)
    select(stage, "MH2").z_spin.setValue(2.0)
    assert flags(stage) == [(True, True), (False, False)]


def test_mixed_selection_keeps_what_was_not_edited(stage):
    before = [pose(f) for f in stage.config.fixtures]
    assert before[0] != before[1]
    panel = select(stage, "MH1", "MH2")
    assert panel.invert_pan_checkbox.checkState() == \
        Qt.CheckState.PartiallyChecked

    panel.z_spin.setValue(3.0)
    assert [f.z for f in stage.config.fixtures] == [3.0, 3.0]
    assert flags(stage) == [(True, True), (False, False)]
    assert [pose(f) for f in stage.config.fixtures] == before

    # A click on a mixed box ticks it for all, the next one unticks it.
    panel.invert_pan_checkbox.click()
    assert flags(stage) == [(True, True), (True, False)]
    panel.invert_pan_checkbox.click()
    assert flags(stage) == [(False, True), (False, False)]
    assert [pose(f) for f in stage.config.fixtures] == before

    panel.preset_buttons["standing"].click()
    assert {pose(f) for f in stage.config.fixtures} == \
        {("standing", *panel.PRESET_VALUES["standing"], False)}
    assert flags(stage) == [(False, True), (False, False)]


def test_the_box_is_redrawn_when_the_selection_is_no_longer_mixed(
        main_window, stage):
    """Ctrl+click MH2 out of the selection: a mixed box counts as checked
    for Qt, so ticking it did not repaint it and it still looked mixed."""
    class Paints(QObject):
        count = 0

        def eventFilter(self, _obj, event):
            self.count += event.type() == QEvent.Type.Paint
            return False
    main_window.show()
    panel = select(stage, "MH1", "MH2")
    QTest.qWait(100)
    paints = Paints()
    panel.invert_pan_checkbox.installEventFilter(paints)
    stage.stage_view.fixtures["MH2"].setSelected(False)
    QTest.qWait(100)
    assert panel.invert_pan_checkbox.checkState() == Qt.CheckState.Checked
    assert paints.count > 0


def test_apply_to_group_default_still_takes_pose_and_height(stage):
    group = stage.config.groups["Movers"]
    panel = select(stage, "MH2")
    panel.apply_to_group_checkbox.click()
    assert (group.default_mounting, group.default_yaw,
            group.default_z_height) == ("custom", 30.0, 1.0)
    # MH1 follows the group default, its invert flags are its own.
    follower = stage.config.fixtures[0]
    assert (follower.mounting, follower.yaw, follower.z) == (
        "custom", 30.0, 1.0)
    assert flags(stage) == [(True, True), (False, False)]


def test_the_dialog_keeps_the_flags_of_a_mixed_selection(stage, dialogs):
    def lower(dialog):
        dialog.panel.z_spin.setValue(2.5)
        return QDialog.DialogCode.Accepted
    dialogs.on("OrientationDialog", lower)
    items = [stage.stage_view.fixtures[n] for n in ("MH1", "MH2")]
    stage.stage_view.set_orientation_requested.emit(items)
    assert [f.z for f in stage.config.fixtures] == [2.5, 2.5]
    assert flags(stage) == [(True, True), (False, False)]


def test_a_venue_preflight_correction_survives_the_next_stage_edit(
        main_window, stage, dialogs):
    """Tools > Venue Pre-Flight over the open Stage tab: the plan and the
    panel used to keep the old pose and write it back."""
    def aim_check(dialog):
        dialog.apply_orientation_values("Movers", {
            "mounting": "standing", "yaw": 15.0, "pitch": -90.0,
            "roll": 0.0, "z_height": 2.0, "apply_to_group": False,
            "invert_pan": False})
        return QDialog.DialogCode.Accepted
    dialogs.on("PreflightDialog", aim_check)
    select(stage, "MH1")
    main_window.open_venue_preflight()

    panel = select(stage, "MH1")
    assert (panel.z_spin.value(), panel.yaw_spin.value()) == (2.0, 15.0)
    assert not panel.invert_pan_checkbox.isChecked()
    panel.invert_tilt_checkbox.click()
    assert flags(stage) == [(False, False), (False, False)]
    assert [(pose(f), f.z) for f in stage.config.fixtures] == [
        (("standing", 15.0, -90.0, 0.0, False), 2.0)] * 2
