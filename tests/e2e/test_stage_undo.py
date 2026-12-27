"""Undo of the Stage tab (gui/stage_undo.py, stage 5 of
docs/stage-setup-plan.md) through the real MainWindow.

``ACTIONS`` does everything the tab can change in the project the way a user
does it: with the mouse on the plan, from a menu, with a key, in a dialog.
One test takes each of them back and does it again and compares the whole
project each time, down to the marker for unsaved changes. A new action on
the tab belongs into that table."""
from __future__ import annotations

import os
import sys
from dataclasses import asdict

import pytest
from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt
from PyQt6.QtGui import QContextMenuEvent, QDropEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (QApplication, QDialog, QDoubleSpinBox, QLineEdit,
                             QMessageBox)

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, LightBlock, LightLane,
    MidiBoardMap, MovementBlock, ShowEffect, ShowPart, Song, Spot, StageElement,
    StageLayer, TimelineData, Universe, primary_group)
from gui.stage_items import FixtureItem, SpotItem, StageElementItem
from tests.e2e.conftest import (
    MH_MFR, MH_MODEL, PAR_MFR, PAR_MODEL, TAB_FIXTURES, TAB_SHOWS, TAB_STAGE,
    TAB_STRUCTURE, goto_tab)
from tests.unit.test_layer_picker import layer_names
from tests.unit.test_stage_mouse import ALT, LEFT, NONE, PLAIN, RIGHT, Plan

NO_KEY = Qt.KeyboardModifier.NoModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
OK, CANCEL = QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected


def _lamp(name, x, y, address, **more):
    return Fixture(universe=1, address=address, manufacturer=PAR_MFR,
                   model=PAR_MODEL, name=name, groups=["Pars"],
                   current_mode="6 Channel", type="PAR", x=x, y=y,
                   available_modes=[FixtureMode(name="6 Channel", channels=6)],
                   **more)


def _head(name, x, address, **more):
    return Fixture(universe=1, address=address, manufacturer=MH_MFR,
                   model=MH_MODEL, name=name, groups=["Heads"], type="MH",
                   current_mode="8 Channel", x=x, y=-2.0,
                   available_modes=[FixtureMode(name="8 Channel", channels=8)],
                   **more)


def _movement(start, mark):
    return LightBlock(start_time=start, end_time=start + 1.0, effect_name="",
                      movement_blocks=[MovementBlock(
                          start_time=start, end_time=start + 1.0,
                          target_spot_name=mark)])


def rig() -> Configuration:
    """Lamps on the floor (one off the grid), heads at the default of their
    group, a truss with two lamps on it and a layer of its own, a riser and
    three marks. Two songs and a MIDI pad aim at Singer; one movement aims
    at a mark that is long deleted (Lead)."""
    lamps = [_lamp("PAR 1", -3.0, -1.0, 1), _lamp("PAR 2", -1.234567, -1.0, 7),
             _lamp("PAR 3", 1.0, -1.0, 13, layer="Ground", z=0.3,
                   z_uses_group_default=False)]
    hung = [_lamp(f"Hung {n + 1}", x, 2.0, 19 + 6 * n, docked_to="truss",
                  layer="Truss 1", z=4.0, z_uses_group_default=False)
            for n, x in enumerate((-1.5, 1.5))]
    heads = [_head("MH 1", -3.0, 40), _head("MH 2", 3.0, 50)]
    return Configuration(
        fixtures=[*lamps, *hung, *heads],
        groups={"Pars": FixtureGroup("Pars", [*lamps, *hung],
                                     order_mode="spatial"),
                "Heads": FixtureGroup("Heads", list(heads),
                                      default_pitch=90.0,
                                      default_z_height=2.5)},
        universes={1: Universe(id=1, name="U", output={})},
        stage_layers=[StageLayer("Ground", 0.0), StageLayer("Truss 1", 4.0),
                      StageLayer("Empty", 2.0)],
        stage_elements=[
            StageElement("truss-straight", y=2.0, width=6.0, depth=0.3,
                         label="Truss 1", layer="Truss 1",
                         element_id="truss", z_height=4.0),
            StageElement("riser", x=3.0, y=0.5, width=2.0, element_id="riser",
                         layer="Ground")],
        spots={name: Spot(name, x=x) for name, x in
               (("Crowd", -4.0), ("Singer", 0.0), ("Spot7", 1.5))},
        midi_boards={"b": MidiBoardMap(shared={
            "one": "position:mark:Singer", "two": "position:mark:Singer"})},
        songs={name: Song(name=name, parts=[ShowPart(
            name="A", color="#fff", signature="4/4", bpm=120, num_bars=8,
            transition="instant")], timeline_data=TimelineData(lanes=[
                LightLane(name="Lane", fixture_targets=["Heads"],
                          light_blocks=[_movement(0, "Singer"),
                                        _movement(2, "Lead")])]))
            for name in ("One", "Two")})


class Hand(Plan):
    """The user at the Stage tab."""

    def __init__(self, window, dialogs, menus, inputs):
        super().__init__(window.stage_tab.stage_view, window.config)
        self.window, self.tab = window, window.stage_tab
        self.dialogs, self.menus, self.inputs = dialogs, menus, inputs
        self.undo_list = window.rig_undo.stack

    def item(self, name):
        view = self.view
        return (view.fixtures.get(name) or view.spots.get(name) or next(
            item for item in view.stage_element_items
            if name in (item.element.label, item.element.kind)))

    def element(self, name):
        return self.item(name).element

    def select(self, *names):
        self.view.scene.clearSelection()
        for name in names:
            self.item(name).setSelected(True)

    def menu(self, name, entry, beside=(0.0, 0.0)):
        """Right-click the thing and choose. ``entry`` None: close it.
        ``beside``: metres to the right and up from its middle."""
        item = self.item(name)
        point = self.view.mapFromScene(item.pos() + QPointF(
            beside[0], -beside[1]) * self.view.pixels_per_meter)
        viewport = self.view.viewport()
        self.menus.choose(entry)
        self.send(QEvent.Type.MouseButtonPress, point, RIGHT, RIGHT)
        QApplication.sendEvent(viewport, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point,
            viewport.mapToGlobal(point)))
        self.send(QEvent.Type.MouseButtonRelease, point, RIGHT, NONE)

    def wheel(self, x_m, y_m, notches=1):
        point = QPointF(self.at(x_m, y_m))
        viewport = self.view.viewport()
        for _ in range(abs(notches)):
            QApplication.sendEvent(viewport, QWheelEvent(
                point, QPointF(viewport.mapToGlobal(point.toPoint())),
                QPoint(), QPoint(0, 120 if notches > 0 else -120), NONE,
                SHIFT, Qt.ScrollPhase.NoScrollPhase, False))

    def drop(self, kind, x_m, y_m):
        from gui.StageView import element_mime_data
        mime: QMimeData = element_mime_data(kind)
        self.view.dropEvent(QDropEvent(
            QPointF(self.at(x_m, y_m)), Qt.DropAction.CopyAction, mime, LEFT,
            PLAIN))

    def layer_dialog(self, title, name=None, height=None, answer=OK):
        def fill(dialog):
            if name is not None:
                dialog.findChild(QLineEdit).setText(name)
            if height is not None:
                dialog.findChild(QDoubleSpinBox).setValue(height)
            return answer
        self.dialogs.on(title, fill)

    def layer(self, name, button):
        self.tab._select_layer_row(name)
        button.click()

    def mark(self, name):
        self.tab._select_mark_in_list(name)

    def type(self, spin, text):
        """Type over what stands in a field."""
        field = spin.lineEdit()
        field.selectAll()
        QTest.keyClicks(field, text)

    def key(self, name):
        QTest.keyClick(self.window, Qt.Key.Key_Z if name == "undo"
                       else Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        # Let go of Ctrl: tables ask for it when a row is selected.
        QTest.keyRelease(self.window, Qt.Key.Key_Control)
        return self.window.statusBar().currentMessage()

    def panel(self, *names):
        self.select(*names)
        return self.tab.orientation_panel


# -- every action ------------------------------------------------------------

def turn_with_dialog(hand):
    def fill(dialog):
        dialog.panel.yaw_spin.setValue(45.0)
        dialog.panel.z_spin.setValue(1.5)
        return OK
    hand.dialogs.on("OrientationDialog", fill)
    hand.select("PAR 1", "PAR 2")
    hand.menu("PAR 1", "Set Orientation...")


def drag_a_ring(hand):
    panel = hand.panel("PAR 1")
    panel.preview_widget.dragging_ring = "yaw"
    for yaw in (10.0, 20.0, 35.0):
        panel.preview_widget.orientation_changed.emit(yaw, 0.0, 0.0)
    panel.preview_widget.dragging_ring = None


def default_of_the_group(hand):
    hand.panel("MH 1").pitch_spin.setValue(30.0)
    hand.undo_list.clear()
    hand.window._mark_config_clean()
    hand.before = whole(hand.window)
    hand.tab.orientation_panel.apply_to_group_checkbox.click()


def keys(hand, *names, press=(), modifiers=NO_KEY):
    hand.select(*names)
    for key in press:
        QTest.keyClick(hand.view, key, modifiers)


def type_a_place(hand, axis, text, *names):
    hand.select(*names)
    field = getattr(hand.tab, f"stat_{axis}")
    hand.type(field, text)
    QTest.keyClick(field, Qt.Key.Key_Return)


def in_the_panel(field, text, *names):
    """Type into a field of the page for elements."""
    def act(hand):
        hand.select(*names)
        spin = getattr(hand.tab.element_panel, field + "_field")
        assert spin.isVisible()
        if isinstance(spin, QLineEdit):
            spin.selectAll()
            QTest.keyClicks(spin, text)
        else:
            hand.type(spin, text)
        QTest.keyClick(spin, Qt.Key.Key_Return)
    return act


def hold_the_arrow_of_the_angle(hand):
    hand.select("Truss 1")
    for _ in range(5):
        hand.tab.element_panel.angle_field.stepUp()


def choose_a_layer(layer, *names):
    def act(hand):
        hand.select(*names)
        combo = hand.tab.element_panel.layers
        combo.setCurrentIndex(combo.findData(layer))
        combo.activated.emit(combo.currentIndex())
    return act


def delete_with_the_key(*names):
    return lambda hand: keys(hand, *names, press=[Qt.Key.Key_Delete])


def duplicate_elements(*names, lamps=True, count=2, active=None):
    def act(hand):
        def fill(dialog):
            dialog.count.setValue(count)
            dialog.x.setValue(0.5)
            dialog.y.setValue(-1.0)
            dialog.lamps_too.setChecked(lamps)
            return OK
        if active:
            hand.tab._set_active_layer(active)
        hand.dialogs.on("DuplicateDialog", fill)
        keys(hand, *names, press=[Qt.Key.Key_D],
             modifiers=Qt.KeyboardModifier.ControlModifier)
    return act


def arrange(entry, clicked, *names):
    """Right-click one of the selected lamps and choose."""
    return lambda hand: (hand.select(*names), hand.menu(clicked, entry))


def duplicate(hand, *names, how="key"):
    def fill(dialog):
        dialog.count.setValue(2)
        dialog.x.setValue(0.5)
        dialog.y.setValue(-0.25)
        return OK
    hand.dialogs.on("DuplicateDialog", fill)
    hand.select(*names)
    if how == "key":
        QTest.keyClick(hand.view, Qt.Key.Key_D,
                       Qt.KeyboardModifier.ControlModifier)
    else:
        hand.menu(names[0], "Duplicate...")


def number_all(hand):
    """Right-click where nothing is."""
    point, viewport = hand.at(4.5, 2.5), hand.view.viewport()
    assert hand.view.itemAt(point) is None
    hand.menus.choose("Number all fixtures")
    QApplication.sendEvent(viewport, QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point)))


def all_numbered(hand, *names):
    """As if they (none: all) had their numbers from the start."""
    hand.view.number_fixtures([f for f in hand.config.fixtures
                               if not names or f.name in names])
    hand.undo_list.clear()
    hand.window._mark_config_clean()
    hand.before = whole(hand.window)


def place_a_mark(hand):
    hand.tab.aim_btn.setChecked(True)
    hand.click(2.0, -2.5)


def delete_marks_with_the_key(hand):
    hand.select("Crowd", "Singer")
    QTest.keyClick(hand.view, Qt.Key.Key_Delete)


def delete_a_mark_in_the_list(hand):
    hand.mark("Singer")
    hand.tab.remove_item_btn.click()


def rename_a_mark(hand, new="Star"):
    hand.mark("Singer")
    hand.inputs.answer("Rename Mark", new)
    hand.tab.rename_mark_btn.click()


def assign_in_the_panel(hand, layer="Empty"):
    hand.select("PAR 1", "PAR 2")
    combo = hand.tab.layer_combo
    combo.setCurrentIndex(combo.findData(layer))
    combo.activated.emit(combo.currentIndex())


def add_a_layer(hand):
    hand.layer_dialog("Add Stage Layer", "Balcony", 5.5)
    hand.tab.add_layer_btn.click()


def edit_a_layer(hand):
    hand.layer_dialog("Edit Stage Layer", "Sky", 6.0)
    hand.layer("Truss 1", hand.tab.edit_layer_btn)


def size(ok=OK, **values):
    """Fill the dialog for the size of an element."""
    def fill(dialog):
        for name, value in values.items():
            field = getattr(dialog, name if name == "arms_differ"
                            else f"{name}_field")
            (field.setChecked if isinstance(value, bool)
             else field.setValue)(value)
        return ok
    return lambda hand: hand.dialogs.on("ElementSizeDialog", fill)


def height_of_marks(text, *names):
    """Type into the page for marks."""
    def act(hand):
        hand.select(*names)
        assert hand.tab.mark_height.isVisible()
        hand.type(hand.tab.mark_height, text)
        QTest.keyClick(hand.tab.mark_height, Qt.Key.Key_Return)
    return act


def hold_the_arrow_of_a_mark(hand):
    hand.select("Singer")
    for _ in range(5):
        hand.tab.mark_height.stepUp()


def height_of_a_mark_in_the_list(hand, height=1.6, ok=True):
    hand.inputs.answer("Mark Height", height, ok)
    hand.menus.choose("Height...")
    row, = hand.tab.marks_list.findItems("Singer (", Qt.MatchFlag.MatchStartsWith)
    hand.tab._show_marks_menu(hand.tab.marks_list.visualItemRect(row).center())


def with_a(kind, act, *lamps, heights=(), **values):
    """Another truss at the left, with the lamps on it, as if it had been
    in the project from the start; then the action."""
    def run(hand):
        element = hand.view.add_stage_element_at(kind, *OTHER)
        element.label = "Other"
        hand.item("Other").set_geometry(**values)
        for n, name in enumerate(lamps):
            lamp, z = hand.lamp(name), (*heights, *[4.0] * len(lamps))[n]
            lamp.docked_to, lamp.layer, lamp.z, lamp.z_uses_group_default = \
                element.element_id, element.layer, z, False
            lamp.x, lamp.y = (
                a + b for a, b in zip(OTHER, METAL[kind][n]))
        hand.tab.update_from_config()
        hand.window._write_tabs_to_config()
        hand.undo_list.clear()
        hand.window._mark_config_clean()
        hand.before = whole(hand.window)
        act(hand)
    return run


#: The truss of ``with_a``, where its lamps hang, and metal without a lamp.
OTHER = (-3.4, 0.3)
METAL = {"truss-circle": [(-1.35, 0.0), (0.0, 1.35)],
         "truss-corner": [(0.0, 1.35), (-1.35, -1.0)],
         "truss-tower": [(0.1, 0.0), (0.2, 0.0)]}
FREE = {"truss-circle": (1.35, 0.0), "truss-corner": (0.8, 1.35)}
RING = CORNER = {"width": 3.0, "depth": 3.0}


def answer(title, value):
    return lambda hand: hand.inputs.answer(title, value)


def menu(name, entry, prepare=None, beside=(0.0, 0.0)):
    def act(hand):
        if prepare is not None:
            prepare(hand)
        hand.menu(name, entry, beside)
    return act


def fill_in_the_title_block(h):
    path = os.path.join(os.path.dirname(h.config._loaded_from), "plot")

    def export(dialog):
        QTest.keyClicks(dialog.title_edits["show"], "Example Tour")
        QTest.keyClicks(dialog.title_edits["notes"], "Haze is needed")
        dialog.file_edit.setText(path)
        dialog.export_btn.click()
        dialog.cancel_btn.click()
        return dialog.result()

    h.dialogs.on("StagePlotDialog", export)
    h.tab.plot_stage_btn.click()
    assert os.path.exists(path + ".pdf")


#: what: (the action, the name of its step)
ACTIONS = {
    "fill in the title block": (fill_in_the_title_block, "Change title block"),
    "drag a lamp": (
        lambda h: h.drag((-3, -1), (-2, -0.5)), "Move PAR 1"),
    "drag a lamp off the grid": (
        lambda h: h.drag((-1.23, -1), (0, -2)), "Move PAR 2"),
    "hang a lamp on a truss": (
        lambda h: h.drag((-3, -1), (0, 2)), "Move PAR 1"),
    "take a lamp off a truss": (
        lambda h: h.drag((1.5, 2), (1.5, 0)), "Move Hung 2"),
    "take a lamp off with Alt": (
        lambda h: h.drag((1.5, 2), (0.5, 2), modifiers=ALT), "Move Hung 2"),
    "drag a truss with its lamps": (
        lambda h: h.drag((0, 2), (0.5, 1)), "Move Truss 1"),
    "drag an element": (
        lambda h: h.drag((3, 0.5), (2, 1.5)), "Move Riser"),
    "drag a mark": (
        lambda h: h.drag((0, 0), (1, 1)), "Move Singer"),
    "drag selected lamps": (
        lambda h: (h.select("PAR 1", "PAR 2", "MH 1"),
                   h.drag((-3, -1), (-2, 0))), "Move 3 fixtures"),
    "hang selected lamps on a truss": (
        lambda h: (h.select("PAR 1", "PAR 2", "PAR 3"),
                   h.drag((1, -1), (1, 2))), "Move 3 fixtures"),
    "drag lamps, a mark, a truss and an element": (
        lambda h: (h.select("PAR 2", "Hung 1", "Crowd", "Truss 1", "riser"),
                   h.drag((0, 2), (0.5, 1))), "Move 5 objects"),
    "drag selected marks without snap": (
        lambda h: (h.tab.snap_to_grid.setChecked(False),
                   h.select("Singer", "Crowd"),
                   h.drag((0, 0), (0.3, 0.7))), "Move 2 objects"),
    "arrow keys": (
        lambda h: keys(h, "PAR 1", "PAR 2", "Crowd", "riser", press=(
            Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Up)),
        "Move 4 objects"),
    "arrow keys with shift": (
        lambda h: keys(h, "PAR 2", press=[Qt.Key.Key_Left] * 5,
                       modifiers=SHIFT), "Move PAR 2"),
    "arrow keys along a truss": (
        lambda h: keys(h, "Hung 1", "Hung 2", press=[Qt.Key.Key_Left] * 5),
        "Move 2 fixtures"),
    "arrow keys for a truss with its lamps": (
        lambda h: keys(h, "Truss 1", "Hung 1", press=[Qt.Key.Key_Down] * 2),
        "Move 2 objects"),
    "type an X": (
        lambda h: type_a_place(h, "x", "-2.5", "PAR 1"), "Move PAR 1"),
    "type a Y for several": (
        lambda h: type_a_place(h, "y", "2,1", "PAR 1", "PAR 2", "MH 1"),
        "Move 3 fixtures"),
    "type a Y away from the truss": (
        lambda h: type_a_place(h, "y", "0", "Hung 2"), "Move Hung 2"),
    "align in a row": (
        arrange("Align in a row", "MH 1", "PAR 2", "PAR 3", "MH 1"),
        "Align 2 fixtures"),
    "align in a column": (
        arrange("Align in a column", "PAR 1", "PAR 1", "Hung 1"),
        "Align Hung 1"),
    "spread evenly": (
        arrange("Spread evenly", "PAR 3", "PAR 1", "PAR 2", "PAR 3"),
        "Spread PAR 2"),
    "spread along a truss": (
        arrange("Spread along Truss 1", "PAR 1", "PAR 1", "PAR 2", "Hung 1",
                "MH 2"), "Spread 4 fixtures"),
    "spread the lamps of a truss": (
        lambda h: (keys(h, "Hung 1", press=[Qt.Key.Key_Left]),
                   h.undo_list.clear(), h.window._mark_config_clean(),
                   setattr(h, "before", whole(h.window)),
                   h.menu("Truss 1", "Spread fixtures evenly")),
        "Spread Hung 1"),
    "number lamps": (
        arrange("Number fixtures", "PAR 2", "PAR 1", "PAR 2", "MH 1"),
        "Number 3 fixtures"),
    "number the lamps of a truss": (
        menu("Truss 1", "Number fixtures"), "Number 2 fixtures"),
    "number all lamps": (number_all, "Number 7 fixtures"),
    "type a number": (
        lambda h: type_a_place(h, "number", "12", "PAR 2"),
        "Set number of PAR 2"),
    "hang lamps among numbered ones": (
        lambda h: (all_numbered(h, "Hung 1", "Hung 2"),
                   h.select("PAR 1", "PAR 2", "PAR 3"),
                   h.drag((1, -1), (1, 2))), "Move 3 fixtures"),
    "duplicate lamps with numbers": (
        lambda h: (all_numbered(h), duplicate(h, "PAR 1", "Hung 2")),
        "Duplicate 2 fixtures"),
    "duplicate lamps with the key": (
        lambda h: duplicate(h, "PAR 1", "Hung 2", "MH 1"),
        "Duplicate 3 fixtures"),
    "duplicate a lamp from the menu": (
        lambda h: duplicate(h, "PAR 3", how="menu"), "Duplicate PAR 3"),
    "wheel over a lamp": (
        lambda h: h.wheel(-3, -1, 3), "Set height of PAR 1"),
    "wheel over selected lamps": (
        lambda h: (h.select("PAR 1", "MH 2"), h.wheel(0, -2.8, 4)),
        "Set height of 2 fixtures"),
    "layer from the menu": (
        menu("PAR 1", "Empty (2 m)"), "Set layer of PAR 1"),
    "no layer from the menu": (
        menu("PAR 3", "None"), "Set layer of PAR 3"),
    "layer of a hung lamp": (
        menu("Hung 1", "Ground (0 m)"), "Set layer of Hung 1"),
    "layer in the panel": (assign_in_the_panel, "Set layer of 2 fixtures"),
    "orientation dialog": (
        turn_with_dialog, "Set orientation of 2 fixtures"),
    "type an angle": (
        lambda h: h.type(h.panel("PAR 1", "MH 1").yaw_spin, "120"),
        "Set orientation of 2 fixtures"),
    "type a height": (
        lambda h: h.type(h.panel("PAR 1").z_spin, "2.75"),
        "Set height of PAR 1"),
    "a preset": (
        lambda h: h.panel("PAR 1").preset_buttons["wall_left"].click(),
        "Set orientation of PAR 1"),
    "turn by 90": (
        lambda h: h.panel("PAR 1").yaw_90_btn.click(),
        "Set orientation of PAR 1"),
    "drag a ring": (drag_a_ring, "Set orientation of PAR 1"),
    "invert pan": (
        lambda h: h.panel("MH 1", "MH 2").invert_pan_checkbox.click(),
        "Set orientation of 2 fixtures"),
    "default of the group": (
        default_of_the_group, "Set orientation of MH 1"),
    "add an element": (
        lambda h: h.tab.element_buttons["amp"].click(), "Add Amp"),
    "add a truss": (
        lambda h: h.tab.element_buttons["truss-straight"].click(),
        "Add Truss 2"),
    "add a truss while a layer is active": (
        lambda h: (h.tab._set_active_layer("Truss 1"),
                   h.tab.element_buttons["truss-straight"].click()),
        "Add Truss 2"),
    "take a lamp off the active truss": (
        lambda h: (h.tab._set_active_layer("Truss 1"),
                   h.drag((1.5, 2), (1.5, 0))), "Move Hung 2"),
    "hang a lamp on the active truss": (
        lambda h: (h.tab._set_active_layer("Truss 1"),
                   h.drag((-3, -1), (0, 2))), "Move PAR 1"),
    "duplicate a lamp of the active layer": (
        lambda h: (h.tab._set_active_layer("Truss 1"),
                   duplicate(h, "Hung 1")), "Duplicate Hung 1"),
    "drop a truss": (
        lambda h: h.drop("truss-circle", -2.0, 0.0), "Add Truss 2"),
    "turn a truss": (menu("Truss 1", "Rotate +45°"), "Turn Truss 1"),
    "turn an element": (menu("riser", "Rotate -45°"), "Turn Riser"),
    "shorten a truss": (
        menu("Truss 1", "Truss Length...", size(width=2.0)),
        "Resize Truss 1"),
    "resize an element": (
        menu("riser", "Element Size...", size(width=1.25, depth=1.0)),
        "Resize Riser"),
    "arms of a corner": (with_a("truss-corner", menu(
        "Other", "Arm Length...", size(width=1.5), FREE["truss-corner"]), "PAR 1",
        "PAR 2", **CORNER), "Resize Other"),
    "arms of different length": (with_a("truss-corner", menu(
        "Other", "Arm Length...", size(arms_differ=True, depth=1.5),
        FREE["truss-corner"]),
        "PAR 1", "PAR 2", **CORNER), "Resize Other"),
    "diameter of a circle": (with_a("truss-circle", menu(
        "Other", "Diameter...", size(width=2.0), FREE["truss-circle"]), "PAR 1",
        "PAR 2", **RING), "Resize Other"),
    "size of a tower": (with_a("truss-tower", menu(
        "Other", "Tower Size...", size(width=0.3, height=2.0),
        # Off the lamps and the mark Crowd, however large the plan is.
        (-0.3, 0.42)), "PAR 1", "PAR 2", heights=(1.0, 3.5),
        width=1.0, depth=1.0), "Resize Other"),
    "hang a lamp on a circle": (with_a(
        "truss-circle", lambda h: h.drag((1, -1), (-2, 0)), **RING),
        "Move PAR 3"),
    "hang a lamp on a tower": (with_a(
        "truss-tower", lambda h: h.drag((-3, -1), (-3.5, 0.5))), "Move PAR 1"),
    "arrow keys around a circle": (with_a(
        "truss-circle", lambda h: keys(h, "PAR 1", "PAR 2", press=[
            Qt.Key.Key_Right] * 3), "PAR 1", "PAR 2", **RING),
        "Move 2 fixtures"),
    "type an X on a circle": (with_a(
        "truss-circle", lambda h: type_a_place(h, "x", "-3", "PAR 1"),
        "PAR 1", **RING), "Move PAR 1"),
    "spread along a circle": (with_a(
        "truss-circle", arrange("Spread along Other", "PAR 1", "PAR 1",
                                "PAR 2"), "PAR 1", "PAR 2", **RING),
        "Spread 2 fixtures"),
    "wheel over a lamp on a tower": (with_a(
        "truss-tower", lambda h: h.wheel(-3.3, 0.3, 3), "PAR 1", heights=[3.85]),
        "Set height of PAR 1"),
    "type a height on a tower": (with_a(
        "truss-tower", lambda h: h.type(h.panel("PAR 1").z_spin, "2.5"),
        "PAR 1"), "Set height of PAR 1"),
    "lower the layer of a tower": (with_a("truss-tower", lambda h: (
        h.layer_dialog("Edit Stage Layer", height=2.0),
        h.layer(h.element("Other").layer, h.tab.edit_layer_btn)),
        "PAR 1", "PAR 2", heights=(1.0, 3.0)), "Edit Truss 2"),
    "height of a truss": (
        menu("Truss 1", "Truss Height...", answer("Truss Height", 5.5)),
        "Set height of Truss 1"),
    "rename a truss": (
        menu("Truss 1", "Set Label...", answer("Element Label", "Front")),
        "Rename Front"),
    "name an element": (
        menu("riser", "Set Label...", answer("Element Label", "Drums")),
        "Rename Drums"),
    "layer of a truss": (menu("Truss 1", "Ground"), "Set layer of Truss 1"),
    "no layer for a truss": (
        menu("Truss 1", "(none)"), "Set layer of Truss 1"),
    "delete a truss with lamps": (
        menu("Truss 1", "Delete element"), "Delete Truss 1"),
    "delete an element": (menu("riser", "Delete element"), "Delete Riser"),
    "type an X of a truss": (
        in_the_panel("x", "0.5", "Truss 1"), "Move Truss 1"),
    "type a Y of several elements": (
        in_the_panel("y", "1,25", "Truss 1", "riser"), "Move 2 objects"),
    "type an X for lamps and a truss": (
        lambda h: type_a_place(h, "x", "0.5", "PAR 1", "Hung 1", "Truss 1"),
        "Move 2 objects"),
    "type the angle of a truss": (
        in_the_panel("angle", "17,5", "Truss 1"), "Turn Truss 1"),
    "type the angle of several elements": (
        in_the_panel("angle", "-30", "Truss 1", "riser"), "Turn 2 objects"),
    "hold the arrow of the angle": (
        hold_the_arrow_of_the_angle, "Turn Truss 1"),
    "type the length of a truss": (
        in_the_panel("width", "2", "Truss 1"), "Resize Truss 1"),
    "type the depth of an element": (
        in_the_panel("depth", "1.5", "riser"), "Resize Riser"),
    "type the height of a truss": (
        in_the_panel("height", "5.5", "Truss 1"), "Set height of Truss 1"),
    "type the height of a tower": (with_a(
        "truss-tower", in_the_panel("height", "2", "Other"), "PAR 1", "PAR 2",
        heights=(1.0, 3.5)), "Set height of Other"),
    "give a corner equal arms": (with_a(
        "truss-corner", lambda h: (
            h.select("Other"), h.tab.element_panel.arms_differ.click()),
        "PAR 1", "PAR 2", width=3.0, depth=2.0), "Resize Other"),
    "type the name of a truss": (
        in_the_panel("name", "Front", "Truss 1"), "Rename Front"),
    "layer of elements in the panel": (
        choose_a_layer("Empty", "Truss 1", "riser"), "Set layer of 2 objects"),
    "layer of lamps and their truss": (
        lambda h: (h.select("PAR 1", "Hung 1", "Truss 1"),
                   h.menu("PAR 1", "Empty (2 m)")), "Set layer of 3 objects"),
    "turn several elements": (
        lambda h: (h.select("Truss 1", "riser"),
                   h.menu("riser", "Rotate +45°")), "Turn 2 objects"),
    "align elements and a lamp": (
        arrange("Align in a column", "riser", "riser", "Truss 1", "PAR 1",
                "Hung 1"), "Align 2 objects"),
    "delete elements with the key": (
        delete_with_the_key("Truss 1", "riser"), "Delete 2 objects"),
    "delete an element and a mark with the key": (
        delete_with_the_key("riser", "Singer"), "Delete 2 objects"),
    "delete elements from the menu": (
        lambda h: (h.select("Truss 1", "riser"),
                   h.menu("riser", "Delete 2 elements")), "Delete 2 objects"),
    "duplicate a truss with its lamps": (
        duplicate_elements("Truss 1"), "Duplicate Truss 1"),
    "duplicate a truss without its lamps": (
        duplicate_elements("Truss 1", lamps=False), "Duplicate Truss 1"),
    "duplicate a truss of the active layer": (
        duplicate_elements("Truss 1", active="Truss 1"),
        "Duplicate Truss 1"),
    "duplicate lamps, a truss and an element": (
        duplicate_elements("PAR 1", "Hung 1", "Truss 1", "riser", count=1),
        "Duplicate 3 objects"),
    "add a layer": (add_a_layer, "Add Balcony"),
    "edit a layer": (edit_a_layer, "Edit Sky"),
    "delete a layer": (
        lambda h: h.layer("Truss 1", h.tab.remove_layer_btn),
        "Delete Truss 1"),
    "delete an empty layer": (
        lambda h: h.layer("Empty", h.tab.remove_layer_btn), "Delete Empty"),
    "add a mark": (lambda h: h.tab.add_spot_btn.click(), "Add Spot8"),
    "place a mark": (place_a_mark, "Add Spot8"),
    "delete marks with the key": (
        delete_marks_with_the_key, "Delete 2 objects"),
    "delete a mark in the list": (
        delete_a_mark_in_the_list, "Delete Singer"),
    "rename a mark": (rename_a_mark, "Rename Star"),
    "rename a mark to a name still aimed at": (
        lambda h: rename_a_mark(h, "Lead"), "Rename Lead"),
    "type the height of a mark": (
        height_of_marks("1,65", "Singer"), "Set height of Singer"),
    "type the height of two marks": (
        height_of_marks("2", "Singer", "Crowd"), "Set height of 2 objects"),
    "hold the arrow of the height of a mark": (
        hold_the_arrow_of_a_mark, "Set height of Singer"),
    "height of a mark in the list": (
        height_of_a_mark_in_the_list, "Set height of Singer"),
    "type the stage width": (
        lambda h: h.type(h.tab.stage_width, "12.5"), "Change stage size"),
    "type the stage depth": (
        lambda h: h.type(h.tab.stage_height, "8"), "Change stage size"),
    "type the grid size": (
        lambda h: h.type(h.tab.grid_size, "0.25"), "Change grid size"),
}


@pytest.fixture(autouse=True)
def slot_errors(monkeypatch):
    """Exceptions inside slots and undo commands never reach the test."""
    errors = []
    monkeypatch.setattr(sys, "excepthook",
                        lambda kind, value, tb: errors.append(value))
    yield errors
    assert errors == []


@pytest.fixture(autouse=True)
def axes_as_before(monkeypatch):
    """"Show orientation axes" is kept in the class: a test that ticks it
    must not leave it on for the plans of later tests."""
    monkeypatch.setattr(FixtureItem, "show_orientation_axes", False)


@pytest.fixture
def yes(monkeypatch):
    """Every question is answered with Yes; returns what was asked."""
    asked = []

    def question(_parent, title, text, *a, **k):
        asked.append(title)
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return asked


@pytest.fixture
def hand(main_window, tmp_path, dialogs, menus, inputs, yes):
    yield at_work(main_window, tmp_path, rig(), dialogs, menus, inputs)
    main_window.hide()


def at_work(window, tmp_path, config, dialogs, menus, inputs):
    """The project saved, opened again and shown on the Stage tab."""
    path = str(tmp_path / "rig.lms")
    config.save(path)
    # A test before may have left it pressed, and tables ask for it.
    QTest.keyRelease(window, Qt.Key.Key_Control)
    window.resize(1600, 1000)
    window.show()
    window._pending_config_path = path
    window._do_load_configuration()
    goto_tab(window, TAB_STAGE)
    window.stage_tab.stage_view.fit_to_stage()
    QApplication.processEvents()
    # As the app saves a project: lamps that follow the default of their
    # group have it written into them.
    window._write_tabs_to_config()
    window._mark_config_clean()
    return Hand(window, dialogs, menus, inputs)


def whole(window):
    """The project as it is written, and as the marker for unsaved changes
    sees it."""
    return asdict(window.config), window._config_fingerprint()


def press_undo(hand, field, key=Qt.Key.Key_Z):
    """The key with the cursor in a field, as it comes from the keyboard:
    asked for first (ShortcutOverride), then as a shortcut."""
    hand.window.activateWindow()
    field.setFocus()
    QApplication.processEvents()
    assert field.hasFocus()
    QTest.keyClick(field, key, Qt.KeyboardModifier.ControlModifier)
    QTest.keyRelease(field, Qt.Key.Key_Control)
    QApplication.processEvents()


def key_in_menu(hand, entry):
    """For ``QMenu.exec``: the menu is really open, Ctrl+Z is pressed, then
    the entry is chosen."""
    def run(menu, *_):
        menu.popup(QPoint(5, 5))
        assert QApplication.activePopupWidget() is menu
        index = hand.undo_list.index()
        assert index
        QTest.keyClick(hand.window, Qt.Key.Key_Z,
                       Qt.KeyboardModifier.ControlModifier)
        QTest.keyRelease(hand.window, Qt.Key.Key_Control)
        assert hand.undo_list.index() == index
        chosen = next(a for a in menu.actions() if a.text() == entry)
        menu.close()
        chosen.trigger()        # as the real one does
        return chosen
    return run


def shows_the_project(hand):
    """The plan and everything beside it show the project as it is, and
    nobody holds an item that is no longer on the plan."""
    QApplication.processEvents()
    config, view, tab = hand.config, hand.view, hand.tab
    # The legend is right already, or will be in a moment.
    assert tab._panel_timer.isActive() or not tab.plan_legend.follow()
    tab._refresh_panel()
    items = view.scene.items()
    fixtures = [i for i in items if isinstance(i, FixtureItem)]
    assert {id(i.fixture) for i in fixtures} == set(map(id, config.fixtures))
    for item in fixtures:
        lamp = item.fixture
        group = primary_group(config, lamp)
        assert (item.pos().x(), item.pos().y()) == pytest.approx(
            view.meters_to_pixels(lamp.x, lamp.y))
        assert (item.layer, item.docked_to) == (lamp.layer, lamp.docked_to)
        assert item.number == lamp.number
        assert item.z_height == lamp.get_effective_z(group)
        assert item.rotation_angle == lamp.get_effective_orientation(group)[1]
    assert {id(i.element) for i in items if isinstance(
        i, StageElementItem)} == set(map(id, config.stage_elements))
    assert {i.name for i in items if isinstance(i, SpotItem)} \
        == set(config.spots) == set(view.spots)
    assert [tab.marks_list.item(n).text()
            for n in range(tab.marks_list.count())] == [
                f"{name} ({mark.z:g} m)"
                for name, mark in config.spots.items()]
    for name, mark in config.spots.items():
        assert view.spots[name].z_height == mark.z
    assert [tab.layer_list.item(n).text()
            for n in range(tab.layer_list.count())] == [
                f"{layer.name} ({layer.z_height:g} m)"
                for layer in config.layers_by_height()]
    assert layer_names(tab) == [
        x.name for x in config.layers_by_height()]
    assert tab.stage_width.value() == config.stage_width
    assert tab.stage_height.value() == config.stage_height
    assert (view.stage_width_m, view.stage_depth_m) == (
        config.stage_width, config.stage_height)
    assert tab.grid_size.value() == view.grid_size_m == config.grid_size
    selected = view.get_selected_fixtures()
    assert set(tab.orientation_panel.fixtures) == set(selected)
    elements, page = view.selected_elements(), tab.element_panel
    marks = [] if selected or elements else view.selected_marks()
    assert page.isHidden() != bool(elements and not selected)
    assert tab.mark_page.isHidden() != bool(marks)
    assert tab.fixture_page.isHidden() == bool(
        marks or elements and not selected)
    if len(marks) == 1:
        assert tab.mark_height.value() == config.spots[marks[0].name].z
    if len(elements) == 1:
        element = elements[0].element
        assert page.name_field.text() == element.label
        assert [page.x_field.value(), page.y_field.value(),
                page.angle_field.value()] \
            == pytest.approx([element.x, element.y, element.rotation],
                             abs=0.006)
        assert page.width_field.value() == pytest.approx(
            element.width, abs=0.006)
        if element.z_height is not None:
            assert page.height_field.value() == pytest.approx(element.z_height)
        assert page.layers.currentData() == element.layer
        assert {id(lamp) for lamp in page._lamps} == {
            id(lamp) for lamp in config.fixtures
            if lamp.docked_to == element.element_id}
    if len(selected) == 1 and not elements:
        lamp = selected[0].fixture
        assert (tab.stat_x.text(), tab.stat_y.text(), tab.stat_z.text()) == (
            f"{round(lamp.x, 2) + 0.0:.2f}", f"{round(lamp.y, 2) + 0.0:.2f}",
            f"{selected[0].z_height:.2f}")
        assert tab.stat_number.text() == str(lamp.number or "")
        assert tab.orientation_panel.z_spin.value() == pytest.approx(
            selected[0].z_height, abs=0.01)


def test_a_place_typed_without_enter_is_saved_in_order(hand):
    """The group is sorted by place: with the new one, not the old one, or
    the next save would differ although nothing was changed."""
    pars = hand.config.groups["Pars"]
    assert pars.order_mode == "spatial"
    before = [f.name for f in pars.fixtures]
    hand.select("PAR 1")
    field = hand.tab.stat_x
    field.setFocus()
    field.lineEdit().selectAll()
    QTest.keyClicks(field, "4")
    hand.window._write_tabs_to_config()
    hand.window._mark_config_clean()
    assert hand.lamp("PAR 1").x == 4.0
    assert [f.name for f in pars.fixtures] != before
    hand.window._write_tabs_to_config()
    assert not hand.window.is_config_dirty()


@pytest.mark.parametrize("name", ACTIONS)
def test_every_action(hand, name):
    act, text = ACTIONS[name]
    window = hand.window
    hand.before = whole(window)
    objects = list(map(id, hand.config.fixtures))
    assert not window.is_config_dirty()

    act(hand)
    QApplication.processEvents()
    after = whole(window)
    assert after[0] != hand.before[0]
    assert hand.undo_list.count() == 1          # one step, however long
    assert window.undo_action.text() == f"Undo {text}"
    assert not window.rig_undo.busy()

    for _ in range(2):
        window.undo_action.trigger()
        assert window.statusBar().currentMessage() == f"Undone: {text}"
        assert whole(window)[0] == hand.before[0]
        assert not window.is_config_dirty()     # as it was saved
        shows_the_project(hand)
        assert not window.undo_action.isEnabled()
        assert window.redo_action.text() == f"Redo {text}"

        window.redo_action.trigger()
        assert window.statusBar().currentMessage() == f"Redone: {text}"
        assert whole(window)[0] == after[0]
        assert window.is_config_dirty()
        shows_the_project(hand)
    assert list(map(id, hand.config.fixtures))[:len(objects)] == objects
    window._write_tabs_to_config()              # as a save would
    window.undo_action.trigger()
    window._write_tabs_to_config()
    assert whole(window)[0] == hand.before[0]
    assert not window.is_config_dirty()


@pytest.mark.parametrize("height, ok", [(1.6, False), (0.0, True)])
def test_no_new_height_of_a_mark_is_no_step(hand, height, ok):
    height_of_a_mark_in_the_list(hand, height, ok)
    assert hand.config.spots["Singer"].z == 0.0
    assert not hand.undo_list.count()
    assert not hand.window.is_config_dirty()


def test_the_page_for_marks(hand):
    """It shows what the marks have, also a height from before the field
    had limits, and writes only what the user finished."""
    tab, spots = hand.tab, hand.config.spots
    spots["Crowd"].z, spots["Singer"].z = -0.7, 1.654
    hand.view.update_from_config()
    hand.window._mark_config_clean()
    hand.select("Crowd")
    assert tab.selection_label.text().upper() == "CROWD"
    assert tab.mark_height.value() == -0.7
    hand.select("Crowd", "Singer")
    assert "2" in tab.selection_label.text()
    assert tab.mark_height.text() == "-"
    hand.select("Singer", "PAR 1")      # the lamp has the page
    assert tab.mark_page.isHidden() and not tab.fixture_page.isHidden()
    hand.select("Singer")
    assert tab.mark_height.value() == 1.65
    tab.save_to_config()
    assert (spots["Crowd"].z, spots["Singer"].z) == (-0.7, 1.654)
    assert not hand.window.is_config_dirty()

    hand.type(tab.mark_height, "2,4")
    assert spots["Singer"].z == 1.654       # not finished
    tab.save_to_config()                    # as a save takes it
    assert spots["Singer"].z == 2.4
    assert hand.item("Singer")._z_text() == "Z: 2.4m"
    assert hand.item("Crowd")._z_text() == "Z: -0.7m"
    tab._refresh_panel()
    assert tab.marks_list.findItems("Singer (2.4 m)",
                                    Qt.MatchFlag.MatchExactly)


def test_the_plot_from_the_file_menu(hand):
    """On any tab, and with the same undo list."""
    seen = []
    hand.dialogs.on("StagePlotDialog", lambda dialog: (
        seen.append(dialog.rig_undo), CANCEL)[1])
    goto_tab(hand.window, TAB_STRUCTURE)
    action, = (action for action in hand.window.menuFile.actions()
               if action.text() == "Export Stage Plot...")
    action.trigger()
    assert seen == [hand.window.rig_undo]
    assert not hand.undo_list.count()
    assert not hand.window.is_config_dirty()


def test_all_of_them_one_after_the_other(hand):
    """And all the way back, and forward again."""
    window = hand.window
    states = [whole(window)]
    skip = ("default of the group",     # starts a list of its own
            "delete a mark in the list", "rename a mark",    # no Singer left
            "rename a mark to a name still aimed at",
            "delete marks with the key")
    for name in ("rename a mark", "drag a lamp", "hang a lamp on a truss",
                 "turn a truss", "height of a truss", "layer from the menu",
                 "add a truss", "add a layer", "invert pan",
                 "delete an element", "shorten a truss", "rename a truss",
                 "add a mark", "type the stage width", "delete an empty layer",
                 "orientation dialog", "a preset"):
        assert name in ACTIONS and (name not in skip or name == "rename a mark")
        if name == "hang a lamp on a truss":
            hand.drag((-2, -0.5), (0.5, 2))
        else:
            ACTIONS[name][0](hand)
        QApplication.processEvents()
        assert hand.undo_list.count() == len(states), name
        states.append(whole(window))
    for state in reversed(states[:-1]):
        window.undo_action.trigger()
        assert whole(window)[0] == state[0]
        shows_the_project(hand)
    assert not window.is_config_dirty()
    for state in states[1:]:
        window.redo_action.trigger()
        assert whole(window)[0] == state[0]
    shows_the_project(hand)


# -- no step -----------------------------------------------------------------

def cancel(title):
    return lambda hand: hand.inputs.answer(title, 9.0, ok=False)


def cancelled_dialog(hand):
    hand.layer_dialog("Add Stage Layer", "Never", 1.0, answer=CANCEL)
    hand.tab.add_layer_btn.click()


def cancelled_orientation(hand):
    hand.dialogs.on("OrientationDialog", lambda dialog: (
        dialog.panel.yaw_spin.setValue(33.0), CANCEL)[1])
    hand.menu("PAR 1", "Set Orientation...")


def there_and_back(hand):
    hand.drag((-3, -1), (0, 0), (-3, -1))


def taken_back_with_esc(hand):
    """Lamps off the grid too, a hung one, a mark and the riser."""
    hand.select("PAR 1", "PAR 2", "Hung 1", "Crowd", "riser")
    start, end = hand.at(-3, -1), hand.at(0, 2)
    hand.press(start)
    for n in range(1, 9):
        hand.move(start + (end - start) * n / 8)
    assert hand.window.statusBar().currentMessage() == \
        "2 hang on Truss 1 at 4 m"
    QTest.keyClick(hand.view, Qt.Key.Key_Escape)
    assert hand.window.statusBar().currentMessage() == ""
    hand.release(end)
    assert not hand.window.is_config_dirty()


def typed_and_back(hand):
    spin = hand.panel("PAR 3").z_spin
    hand.type(spin, "2.5")
    hand.type(spin, "0.3")


def cancelled_copies(hand):
    hand.dialogs.on("DuplicateDialog", lambda dialog: CANCEL)
    hand.select("PAR 1")
    hand.menu("PAR 1", "Duplicate...")


@pytest.mark.parametrize("act", [
    lambda h: h.click(-3, -1), lambda h: h.click(-3, -1, wobble=3),
    lambda h: h.click(0, 2), lambda h: h.click(0, 0),
    lambda h: h.click(4.5, 2.8), lambda h: h.drag((-4.5, -2.8), (4, 2.5)),
    there_and_back, taken_back_with_esc, typed_and_back,
    lambda h: keys(h, "PAR 1", press=(Qt.Key.Key_Left, Qt.Key.Key_Right)),
    lambda h: keys(h, "Hung 1", press=(Qt.Key.Key_Up, Qt.Key.Key_Down)),
    lambda h: keys(h, press=(Qt.Key.Key_Left, Qt.Key.Key_Up)),
    lambda h: keys(h, press=[Qt.Key.Key_A],
                   modifiers=Qt.KeyboardModifier.ControlModifier),
    lambda h: type_a_place(h, "x", "-3", "PAR 1"), cancelled_copies,
    arrange("Align in a row", "PAR 1", "PAR 1", "PAR 2"),
    cancelled_dialog, cancelled_orientation,
    menu("Truss 1", "Truss Length...", size(CANCEL, width=2.0)),
    menu("Truss 1", "Truss Height...", cancel("Truss Height")),
    menu("Truss 1", "Set Label...", cancel("Element Label")),
    menu("Truss 1", "Truss Height...", answer("Truss Height", 4.0)),
    menu("Truss 1", "Truss 1"), menu("PAR 1", "Select All Fixtures"),
    lambda h: h.tab._set_active_layer("Ground"),
    lambda h: h.tab._set_layer_visible("Ground", False),
    lambda h: h.tab.snap_to_grid.setChecked(False),
    lambda h: h.tab.show_axes_checkbox.click(),
    lambda h: h.tab.lock_elements_btn.click(),
    lambda h: (h.tab.lock_elements_btn.click(), h.drag((3, 0.5), (2, 1.5))),
    lambda h: h.drag((1.6, -0.4), (4.4, 1.4)),
    in_the_panel("angle", "360", "Truss 1"),
    in_the_panel("name", "Truss 1", "Truss 1"),
    lambda h: (
        h.dialogs.on("DuplicateDialog", lambda dialog: CANCEL),
        keys(h, "Truss 1", press=[Qt.Key.Key_D],
             modifiers=Qt.KeyboardModifier.ControlModifier)),
], ids=["click", "wobbling click", "click on a truss", "click on a mark",
        "click on nothing", "rubber band", "there and back", "esc", "typed and back",
        "keys and back", "keys across a truss", "keys for nothing",
        "select all with the key", "the same place", "cancelled copies",
        "in a row already",
        "cancelled layer", "cancelled orientation", "cancelled length",
        "cancelled height", "cancelled label", "the same height",
        "the same layer", "select all", "active layer", "hide a layer",
        "snap", "axes", "lock elements", "drag a locked element",
        "a frame around an element", "a full turn", "the same name",
        "cancelled copies of a truss"])
def test_no_step(hand, act):
    lamps = asdict(hand.config)["fixtures"][:3]
    act(hand)
    assert hand.undo_list.count() == 0
    assert not hand.window.rig_undo.busy()
    assert asdict(hand.config)["fixtures"][:3] == lamps


def test_a_locked_lamp_leaves_no_open_step(hand):
    hand.tab._set_active_layer("Ground")
    hand.drag((-3, -1), (0, 0))
    assert hand.undo_list.count() == 0
    assert not hand.window.rig_undo.busy()


# -- one step or several -----------------------------------------------------

class TestMerging:
    def test_a_pause_starts_another_step(self, hand, monkeypatch):
        now = [100.0]
        monkeypatch.setattr("gui.stage_undo.time.monotonic", lambda: now[0])
        spin = hand.panel("PAR 1").yaw_spin
        for _ in range(5):          # the arrow is held down
            now[0] += 0.05
            spin.stepUp()
        assert hand.undo_list.count() == 1
        now[0] += 5.0
        spin.stepUp()
        assert hand.undo_list.count() == 2

    def test_another_field_lamp_or_button_is_another_step(self, hand):
        panel = hand.panel("PAR 1")
        panel.yaw_spin.stepUp()
        panel.roll_spin.stepUp()
        panel.yaw_90_btn.click()
        panel.yaw_90_btn.click()
        hand.panel("PAR 2").yaw_spin.stepUp()
        hand.wheel(-3, -1)
        assert hand.undo_list.count() == 6

    def test_the_arrow_keys(self, hand, monkeypatch):
        """One step until a pause or until something else is selected."""
        now = [100.0]
        monkeypatch.setattr("gui.stage_undo.time.monotonic", lambda: now[0])
        keys(hand, "PAR 1", "PAR 2", press=[Qt.Key.Key_Up] * 3)
        keys(hand, "PAR 2", "PAR 1", press=[Qt.Key.Key_Left])
        assert hand.undo_list.count() == 1
        keys(hand, "PAR 1", press=[Qt.Key.Key_Up])
        assert hand.undo_list.count() == 2
        now[0] += 5.0
        keys(hand, "PAR 1", press=[Qt.Key.Key_Up])
        assert hand.undo_list.count() == 3
        for _ in range(3):
            hand.key("undo")
        assert not hand.window.is_config_dirty()

    def test_each_grab_of_a_ring_is_a_step(self, hand):
        preview = hand.panel("PAR 1").preview_widget
        for grab, yaw in ((1, 10.0), (1, 20.0), (2, 40.0)):
            preview.grabs = grab
            preview.orientation_changed.emit(yaw, 0.0, 0.0)
        assert hand.undo_list.count() == 2

    def test_what_was_saved_can_be_reached_again(self, hand):
        spin = hand.panel("PAR 1").yaw_spin
        spin.stepUp()
        hand.window._mark_config_clean()
        spin.stepUp()
        assert hand.undo_list.count() == 2
        hand.window.undo_action.trigger()
        assert not hand.window.is_config_dirty()
        hand.window.undo_action.trigger()
        assert hand.window.is_config_dirty()


    def test_the_name_is_that_of_the_whole_step(self, hand):
        """The first notch changed only one: the other is on the floor."""
        for name, z in (("PAR 1", 0.0), ("PAR 3", 1.0)):
            hand.lamp(name).z = z
            hand.lamp(name).z_uses_group_default = False
        hand.tab.update_from_config()
        hand.select("PAR 1", "PAR 3")
        hand.wheel(0, -2.8, -1)
        assert hand.window.undo_action.text() == "Undo Set height of PAR 3"
        hand.wheel(0, -2.8, 5)
        assert hand.undo_list.count() == 1
        assert hand.window.undo_action.text() \
            == "Undo Set height of 2 fixtures"
        hand.select("PAR 2")
        assert hand.key("undo") == "Undone: Set height of 2 fixtures"
        assert (hand.lamp("PAR 1").z, hand.lamp("PAR 3").z) == (0.0, 1.0)
        assert {f.name for f in hand.view.selected_models()} \
            == {"PAR 1", "PAR 3"}

    def test_an_ampersand_in_a_name(self, hand):
        hand.lamp("PAR 1").name = "Wash & Spot"
        hand.tab.update_from_config()
        hand.drag((-3, -1), (-2, 0))
        assert hand.window.undo_action.text() == "Undo Move Wash && Spot"
        assert hand.key("undo") == "Undone: Move Wash & Spot"


class TestTheKeyInAField:
    """The field first, but only while it has something to take back."""

    FIELDS = {
        "yaw": lambda h: h.panel("PAR 1").yaw_spin,
        "height": lambda h: h.panel("PAR 3").z_spin,
        "width": lambda h: h.tab.stage_width,
        "x": lambda h: (h.select("PAR 2"), h.tab.stat_x)[1],
        "grid": lambda h: h.tab.grid_size,
    }

    @pytest.mark.parametrize("name", FIELDS)
    @pytest.mark.parametrize("how", ["arrow", "enter"])
    def test_after_a_step_or_enter(self, hand, name, how):
        spin = self.FIELDS[name](hand)
        before, shown = whole(hand.window)[0], spin.value()
        spin.setFocus()
        if how == "arrow":
            spin.stepUp()
        else:
            hand.type(spin, "2")
            QTest.keyClick(spin, Qt.Key.Key_Return)
        assert whole(hand.window)[0] != before
        press_undo(hand, spin)
        assert whole(hand.window)[0] == before
        assert spin.value() == pytest.approx(shown)
        press_undo(hand, spin, Qt.Key.Key_Y)
        assert whole(hand.window)[0] != before

    def test_typed_without_enter_gets_to_the_start(self, hand):
        spin = hand.panel("PAR 1").yaw_spin
        spin.setFocus()
        hand.type(spin, "45")
        press_undo(hand, spin)
        assert hand.undo_list.index() == 1      # the field, its last digit
        for _ in range(3):
            press_undo(hand, spin)
        assert (hand.lamp("PAR 1").yaw, spin.value()) == (0.0, 0.0)


class TestAMenuIsOpen:
    """It is for the things that were there when it opened."""

    def test_of_a_truss(self, hand, monkeypatch):
        hand.drag((0, 2), (0, 1))
        monkeypatch.setattr("PyQt6.QtWidgets.QMenu.exec",
                            key_in_menu(hand, "Rotate +45°"))
        hand.menu("Truss 1", None)
        lamp = hand.lamp("Hung 1")
        assert (lamp.x, lamp.y) == pytest.approx((-1.0607, 2.0607), abs=1e-3)
        assert hand.undo_list.count() == 2

    def test_of_a_lamp(self, hand, monkeypatch):
        def fill(dialog):
            dialog.panel.yaw_spin.setValue(45.0)
            return OK
        hand.dialogs.on("OrientationDialog", fill)
        hand.drag((-3, -1), (-2, 0))
        monkeypatch.setattr("PyQt6.QtWidgets.QMenu.exec",
                            key_in_menu(hand, "Set Orientation..."))
        hand.menu("PAR 1", None)
        assert hand.lamp("PAR 1").yaw == 45.0
        assert hand.undo_list.count() == 2

    def test_the_edit_menu_still_works(self, hand):
        """Its entry acts after the menu has closed."""
        hand.drag((-3, -1), (-2, 0))
        window = hand.window
        window.menuEdit.popup(QPoint(5, 5))
        QTest.mouseClick(window.menuEdit, LEFT, pos=window.menuEdit
                         .actionGeometry(window.undo_action).center())
        assert hand.undo_list.index() == 0


class TestDuringADrag:
    def hold(self, hand, start, end=None):
        hand.send(QEvent.Type.MouseButtonPress, hand.at(*start), LEFT, LEFT)
        if end is not None:
            hand.send(QEvent.Type.MouseMove, hand.at(*end), NONE, LEFT)

    @pytest.mark.parametrize("moved", [False, True])
    def test_delete_waits(self, hand, moved):
        """It took the mark away without a step."""
        hand.drag((-3, -1), (-2, 0))
        self.hold(hand, (-4, 0), (-3, 1) if moved else None)
        QTest.keyClick(hand.view, Qt.Key.Key_Delete)
        assert "Crowd" in hand.config.spots
        hand.send(QEvent.Type.MouseButtonRelease, hand.at(-3, 1), LEFT, NONE)
        QTest.keyClick(hand.view, Qt.Key.Key_Delete)
        assert "Crowd" not in hand.config.spots
        assert hand.key("undo") == "Undone: Delete Crowd"
        assert "Crowd" in hand.config.spots

    def test_a_mark_deleted_under_the_mouse_comes_back(self, hand):
        self.hold(hand, (-4, 0))
        hand.view.delete_spots(["Crowd"])
        assert hand.undo_list.count() == 1
        hand.key("undo")
        assert "Crowd" in hand.config.spots
        assert not hand.window.is_config_dirty()

    @pytest.mark.parametrize("opens", ["dialog", "menu"])
    def test_a_dialog_or_menu_ends_it(self, hand, opens):
        """The release goes to the dialog. The step stayed open, and took
        in what was done after it. A lamp over a truss hangs on it."""
        self.hold(hand, (-3, -1), (0, 2))
        if opens == "menu":
            hand.menu("PAR 2", "Deselect All")
        else:
            dialog = QDialog(hand.window)
            dialog.setModal(True)
            dialog.show()
            QApplication.processEvents()
            dialog.close()
            hand.window.activateWindow()
            QApplication.processEvents()
        assert not hand.window.rig_undo.busy()
        assert hand.lamp("PAR 1").docked_to == "truss"
        assert hand.window.undo_action.text() == "Undo Move PAR 1"
        add_a_layer(hand)
        assert hand.undo_list.count() == 2
        hand.key("undo")
        hand.key("undo")
        assert hand.lamp("PAR 1").x == -3.0
        shows_the_project(hand)

    @pytest.mark.parametrize("space", [False, True])
    def test_a_dialog_ends_a_frame_and_a_moved_plan(self, hand, space):
        if space:
            QTest.keyPress(hand.view, Qt.Key.Key_Space)
        self.hold(hand, (-4.5, -2.8), (4, 2.5))
        assert hand.window.rig_undo.busy()
        QApplication.sendEvent(hand.window, QEvent(QEvent.Type.WindowBlocked))
        assert not hand.window.rig_undo.busy()

    def test_the_key_does_nothing(self, hand):
        hand.drag((3, 0.5), (2, 1.5))
        start = hand.at(-3, -1)
        hand.send(QEvent.Type.MouseButtonPress, start, LEFT, LEFT)
        hand.send(QEvent.Type.MouseMove, hand.at(-1, 0), NONE, LEFT)
        hand.key("undo")
        assert hand.undo_list.index() == 1
        hand.send(QEvent.Type.MouseButtonRelease, hand.at(-1, 0), LEFT, NONE)
        assert hand.undo_list.count() == 2
        hand.key("undo")
        assert hand.undo_list.index() == 1
        assert hand.lamp("PAR 1").x == -3.0

    @pytest.mark.parametrize("space", [False, True])
    def test_not_while_a_frame_is_drawn_or_the_plan_is_dragged(
            self, hand, space):
        button = LEFT
        hand.drag((3, 0.5), (2, 1.5))
        if space:
            QTest.keyPress(hand.view, Qt.Key.Key_Space)
        a, b = hand.at(-4.5, -2.8), hand.at(4, 2.5)
        hand.send(QEvent.Type.MouseButtonPress, a, button, button)
        hand.send(QEvent.Type.MouseMove, b, NONE, button)
        hand.key("undo")
        assert hand.undo_list.index() == 1
        hand.send(QEvent.Type.MouseButtonRelease, b, button, NONE)
        hand.key("undo")
        assert hand.undo_list.index() == 0

    def test_a_plan_built_anew_under_the_mouse(self, hand):
        """The item in the hand is gone; its step must not stay open."""
        hand.send(QEvent.Type.MouseButtonPress, hand.at(-3, -1), LEFT, LEFT)
        hand.send(QEvent.Type.MouseMove, hand.at(-1, 0), NONE, LEFT)
        hand.tab.update_from_config()
        hand.send(QEvent.Type.MouseButtonRelease, hand.at(-1, 0), LEFT, NONE)
        assert not hand.window.rig_undo.busy()
        shows_the_project(hand)


class TestCopiesOnThePlan:
    """The same as on the Fixtures tab, but at a distance."""

    def test_as_on_the_fixtures_tab(self, hand):
        import copy
        window, config = hand.window, hand.config
        duplicate(hand, "MH 1")
        here = copy.deepcopy(config.fixtures[-2])
        members = [f.name for f in config.groups["Heads"].fixtures]
        hand.key("undo")
        tab = window.fixtures_tab
        for _ in range(2):
            tab._select_fixtures([hand.lamp("MH 1")])
            tab._duplicate_fixture()
        there = config.fixtures[-2]
        assert members == [f.name for f in config.groups["Heads"].fixtures]
        for name in vars(here):
            if name not in ("x", "y"):
                assert getattr(here, name) == getattr(there, name), name

    def test_everything_shows_them(self, hand):
        window = hand.window
        duplicate(hand, "PAR 1", "Hung 1")
        QApplication.processEvents()
        names = ["PAR 1 (Copy)", "Hung 1 (Copy)", "PAR 1 (Copy 2)",
                 "Hung 1 (Copy 2)"]
        copies = hand.config.fixtures[-4:]
        assert [f.name for f in copies] == names
        assert hand.selected() == sorted(names)
        assert window.fixtures_tab.table.rowCount() == 11
        # A quarter of a metre beside the truss still hangs, half does not.
        assert [(round(f.x, 2), round(f.y, 2), f.docked_to) for f in copies] \
            == [(-2.5, -1.25, ""), (-1.0, 2.0, "truss"),
                (-2.0, -1.5, ""), (-0.5, 1.5, "")]
        shows_the_project(hand)
        assert window.is_config_dirty()


# -- what else is there ------------------------------------------------------

class TestOtherEdits:
    def test_edits_on_the_fixtures_tab_survive(self, hand):
        """Address, name, mode, a new lamp and a new group in between."""
        config, window = hand.config, hand.window
        hand.drag((-3, -1), (-2, 0))
        hand.menu("Truss 1", "Delete element")
        lamp, hung = hand.lamp("PAR 1"), hand.lamp("Hung 1")
        lamp.address, lamp.name, lamp.current_mode = 200, "Renamed", "Other"
        hung.address = 230
        new = _lamp("New", 4.0, -2.0, 300)
        config.fixtures.append(new)
        config.groups["Pars"].fixtures.append(new)
        config.groups["Extra"] = FixtureGroup("Extra", [lamp])
        lamp.groups.append("Extra")
        window.on_groups_changed()
        for _ in range(2):
            hand.key("undo")
        assert (lamp.x, lamp.y) == (-3.0, -1.0)
        assert (hung.docked_to, hung.layer) == ("truss", "Truss 1")
        assert (lamp.address, lamp.name, lamp.current_mode, hung.address) \
            == (200, "Renamed", "Other", 230)
        assert lamp.groups == ["Pars", "Extra"] and new in config.fixtures
        assert list(config.groups) == ["Pars", "Heads", "Extra"]
        assert new in config.groups["Pars"].fixtures
        shows_the_project(hand)

    def test_a_lamp_that_is_gone_ends_the_list(self, hand):
        hand.drag((-1.23, -1), (0, -2))
        hand.drag((-3, -1), (-2, 0))
        lamp = hand.lamp("PAR 1")
        hand.config.fixtures.remove(lamp)
        hand.config.groups["Pars"].fixtures.remove(lamp)
        hand.window.on_groups_changed()
        before = whole(hand.window)
        assert "PAR 1 is no longer in the project" in hand.key("undo")
        assert whole(hand.window) == before
        assert hand.undo_list.count() == 0
        assert not hand.window.undo_action.isEnabled()

    def test_a_value_changed_elsewhere_is_not_overwritten(self, hand):
        hand.drag((-3, -1), (-2, 0))
        hand.lamp("PAR 1").x = 4.0
        assert "PAR 1 was changed" in hand.key("undo")
        assert hand.lamp("PAR 1").x == 4.0

    def test_another_default_of_the_group_is_no_conflict(self, hand):
        """The lamps that follow it get it written into them with a save."""
        hand.wheel(3, -2)
        hand.drag((3, -2), (2, -2))
        hand.config.groups["Heads"].default_yaw = 15.0
        hand.tab.update_from_config()
        hand.window._write_tabs_to_config()
        hand.key("undo")
        hand.key("undo")
        head = hand.lamp("MH 2")
        assert (head.x, head.z_uses_group_default) == (3.0, True)
        hand.window._write_tabs_to_config()
        assert head.yaw == 15.0

    def test_another_project_starts_empty(self, hand, tmp_path):
        hand.drag((-3, -1), (-2, 0))
        path = str(tmp_path / "other.lms")
        rig().save(path)
        hand.window._pending_config_path = path
        hand.window._do_load_configuration()
        assert hand.undo_list.count() == 0
        assert not hand.window.undo_action.isEnabled()
        hand.drag((-3, -1), (-2, 0))
        assert hand.undo_list.count() == 1
        hand.key("undo")
        assert hand.window.config.fixtures[0].x == -3.0

    @pytest.mark.parametrize("changes", [True, False])
    def test_the_preflight_ends_the_list_if_it_changed_the_rig(
            self, hand, monkeypatch, changes):
        def run(dialog):
            if changes:
                dialog.config.fixtures[0].x = 3.0
            return 0
        monkeypatch.setattr(
            "gui.dialogs.preflight_dialog.PreflightDialog.exec", run)
        hand.drag((-3, -1), (-2, 0))
        hand.window.open_venue_preflight()
        assert hand.undo_list.count() == (0 if changes else 1)
        said = hand.window.statusBar().currentMessage()
        assert ("list is empty" in said) == changes


class TestTheOtherTabs:
    def test_the_fixtures_tab_shares_the_list(self, hand):
        hand.drag((-3, -1), (-2, 0))
        goto_tab(hand.window, TAB_FIXTURES)
        assert hand.window.undo_action.text() == "Undo Move PAR 1"
        assert hand.key("undo") == "Undone: Move PAR 1"
        assert hand.lamp("PAR 1").x == -3.0

    @pytest.mark.parametrize("key, more", [
        (Qt.Key.Key_Y, NO_KEY), (Qt.Key.Key_Z, SHIFT)])
    def test_both_keys_redo(self, hand, key, more):
        """Whichever of them the desktop has as its own."""
        hand.drag((-3, -1), (-2, 0))
        hand.key("undo")
        QTest.keyClick(hand.window, key,
                       Qt.KeyboardModifier.ControlModifier | more)
        assert hand.undo_list.index() == 1

    def test_elsewhere_nothing_happens(self, hand):
        hand.drag((-3, -1), (-2, 0))
        goto_tab(hand.window, TAB_STRUCTURE)
        assert hand.window.undo_action.text() == "Undo"
        assert "Nothing was changed" in hand.key("undo")
        assert hand.undo_list.index() == 1

    def test_the_timeline_keeps_its_own(self, hand):
        window = hand.window
        goto_tab(window, TAB_SHOWS)
        window.shows_tab._load_show("One")
        window.shows_tab.add_lane_btn.click()
        assert (window.undo_stack.count(), hand.undo_list.count()) == (1, 0)
        goto_tab(window, TAB_STAGE)
        assert not window.undo_action.isEnabled()
        hand.view.fit_to_stage()
        hand.drag((-3, -1), (-2, 0))
        hand.key("undo")
        assert window.undo_stack.index() == 1
        goto_tab(window, TAB_SHOWS)
        assert window.undo_action.text() == "Undo Add Lane"
        window.undo_action.trigger()
        assert (window.undo_stack.index(), hand.undo_list.index()) == (0, 0)
        assert window.redo_action.text() == "Redo Add Lane"

    def test_a_field_takes_its_own_text_back_first(self, hand):
        hand.drag((-3, -1), (-2, 0))
        field = hand.panel("PAR 2").z_spin.lineEdit()
        hand.window.activateWindow()
        field.setFocus()
        QApplication.processEvents()
        field.selectAll()
        QTest.keyClicks(field, "7")
        QTest.keyClick(field, Qt.Key.Key_Z,
                       Qt.KeyboardModifier.ControlModifier)
        assert hand.lamp("PAR 1").x == -2.0


# -- marks -------------------------------------------------------------------

def targets(config):
    return [m.target_spot_name for song in config.songs.values()
            for lane in song.timeline_data.lanes
            for block in lane.light_blocks for m in block.movement_blocks]


class TestMarks:
    def test_a_name_reaches_what_is_outside_the_project(self, hand):
        """The history of the timeline, the clipboard, the Live tab."""
        from timeline_ui.effect_clipboard import copy_effect, paste_effect
        from timeline_ui.undo_commands import DeleteBlockCommand
        from utils.position_presets import mark_id
        window = hand.window
        goto_tab(window, TAB_SHOWS)
        window.shows_tab._load_show("One")
        widget = window.shows_tab.lane_widgets[0]
        first = widget.lane.light_blocks[0]
        copy_effect(first)
        window.undo_stack.push(DeleteBlockCommand(widget, first))
        state = window.live_tab.state
        state.set_selection(["Heads"])
        state.positions = {"Heads": mark_id("Singer")}
        state.position_labels = {mark_id("Singer"): "Singer"}
        goto_tab(window, TAB_STAGE)
        rename_a_mark(hand)

        def named():
            return (first.movement_blocks[0].target_spot_name,
                    paste_effect(0.0).movement_blocks[0].target_spot_name,
                    state.positions, state.position_labels,
                    "Singer" in targets(hand.config))
        new = ("Star", "Star", {"Heads": mark_id("Star")},
               {mark_id("Star"): "Star"}, False)
        old = ("Singer", "Singer", {"Heads": mark_id("Singer")},
               {mark_id("Singer"): "Singer"}, True)
        assert named() == new
        hand.key("undo")
        assert named() == old
        hand.key("redo")
        assert named() == new
        hand.key("undo")
        window.undo_stack.undo()
        assert first in widget.lane.light_blocks
        assert first.movement_blocks[0].target_spot_name == "Singer"

    def test_what_aimed_at_the_new_name_before_keeps_it(self, hand):
        """Lead is long deleted, but a pad, blocks in the history and on
        the clipboard, a group on the Live tab and an old effect still aim
        at it. They went to Singer with the undo of a rename to Lead."""
        from timeline_ui.effect_clipboard import copy_effect, paste_effect
        from timeline_ui.undo_commands import DeleteBlockCommand
        window, config = hand.window, hand.config
        config.midi_boards["b"].shared["three"] = "position:mark:Lead"
        song = config.songs["Two"]
        song.effects = [ShowEffect(show_part="A", fixture_group="Heads",
                                   effect="x", speed="1", color="",
                                   spot=name) for name in ("Lead", "Singer")]
        goto_tab(window, TAB_SHOWS)
        window.shows_tab._load_show("One")
        widget = window.shows_tab.lane_widgets[0]
        block = widget.lane.light_blocks[1]
        copy_effect(block)
        window.undo_stack.push(DeleteBlockCommand(widget, block))
        goto_tab(window, TAB_STAGE)
        window._write_tabs_to_config()
        window._mark_config_clean()
        state = window.live_tab.state
        state.positions = {"Heads": "mark:Singer", "Pars": "mark:Lead"}
        before = whole(window)[0]

        rename_a_mark(hand, "Lead")
        for _ in range(2):
            hand.key("undo")
            assert whole(window)[0] == before
            assert not window.is_config_dirty()
            assert block.movement_blocks[0].target_spot_name == "Lead"
            assert paste_effect(0.0).movement_blocks[0].target_spot_name \
                == "Lead"
            assert state.positions == {
                "Heads": "mark:Singer", "Pars": "mark:Lead"}
            hand.key("redo")
            assert set(config.midi_boards["b"].shared.values()) \
                == {"position:mark:Lead"}
            assert set(state.positions.values()) == {"mark:Lead"}

    def test_a_second_rename_after_a_save(self, hand):
        """The mark was filed under a string of its own then, and the
        project stayed marked as unsaved."""
        window = hand.window
        rename_a_mark(hand)
        window._write_tabs_to_config()
        window._mark_config_clean()
        before = whole(window)
        hand.mark("Star")
        hand.inputs.answer("Rename Mark", "Moon")
        hand.tab.rename_mark_btn.click()
        for _ in range(2):
            hand.key("undo")
            assert whole(window) == before
            assert not window.is_config_dirty()
            hand.key("redo")
            assert "Moon" in hand.config.spots and window.is_config_dirty()

    def test_another_mark_takes_the_name_of_a_deleted_one(self, hand):
        """The pads and movements that aimed at it are its again."""
        window = hand.window
        before = whole(window)[0]
        delete_a_mark_in_the_list(hand)
        hand.mark("Spot7")
        hand.inputs.answer("Rename Mark", "Singer")
        hand.tab.rename_mark_btn.click()
        hand.key("undo")
        hand.key("undo")
        assert whole(window)[0] == before
        assert not window.is_config_dirty()

    @pytest.mark.parametrize("what", ["mark", "element"])
    def test_a_live_position_that_does_not_come_back_is_named(
            self, hand, what):
        window = hand.window
        state = window.live_tab.state
        if what == "mark":
            name = "Singer"
            state.positions = {"Heads": "mark:Singer"}
            delete_a_mark_in_the_list(hand)
        else:
            name = "Drum riser"
            drums = hand.view.add_stage_element_at("drum-riser", 0.0, -2.0)
            window.live_tab.update_from_config()
            state.positions = {"Heads": f"preset:element:{drums.element_id}"}
            hand.menu("drum-riser", "Delete element")
        said = f"Undone: Delete {name}"
        assert hand.key("undo") == said         # it is still there
        hand.key("redo")
        window.live_tab.update_from_config()    # looked at in between
        assert state.positions == {}
        assert hand.key("undo") == (
            said + " · Not back on the Live tab: position of Heads")
        assert state.positions == {}

    def test_asks_before_an_aimed_at_mark_goes(self, hand, yes, monkeypatch):
        delete_a_mark_in_the_list(hand)
        assert yes == ["Delete Mark?"]
        hand.key("undo")
        monkeypatch.setattr(QMessageBox, "question", staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.No))
        hand.key("redo")
        assert "Singer" in hand.config.spots
        assert hand.undo_list.index() == 0
        monkeypatch.setattr(QMessageBox, "question", staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Yes))
        hand.key("redo")
        assert "Singer" not in hand.config.spots


# -- what is shown afterwards ------------------------------------------------

class TestAfterwards:
    def selected(self, hand):
        return {thing.name if hasattr(thing, "name") else thing.label
                for thing in hand.view.selected_models()}

    def test_the_lamps_concerned_are_selected(self, hand):
        hand.select("PAR 1", "MH 2")
        hand.wheel(0, -2.8)
        hand.select("PAR 3")
        hand.key("undo")
        assert self.selected(hand) == {"PAR 1", "MH 2"}
        hand.select("PAR 3")
        hand.key("redo")
        assert self.selected(hand) == {"PAR 1", "MH 2"}
        shows_the_project(hand)

    @pytest.mark.parametrize("why", ["hidden", "locked"])
    def test_unless_they_cannot_be(self, hand, why):
        hand.drag((-3, -1), (-2, -1))
        hand.select("PAR 3")
        if why == "hidden":
            hand.config.groups["Pars"].fixtures[0].layer = "Empty"
            hand.tab.update_from_config()
            hand.tab._set_layer_visible("Empty", False)
        else:
            hand.tab._set_active_layer("Ground")
        hand.select("PAR 3")
        hand.key("undo")
        assert hand.lamp("PAR 1").x == -3.0
        assert self.selected(hand) == {"PAR 3"}

    def test_visibility_is_left_alone(self, hand):
        edit_a_layer(hand)
        hand.tab._set_layer_visible("Sky", False)
        hand.key("undo")
        assert not hand.config.get_stage_layer("Truss 1").visible

    def test_the_active_layer_keeps_its_name(self, hand):
        hand.tab._set_active_layer("Truss 1")
        edit_a_layer(hand)
        assert hand.view.active_layer == "Sky"
        hand.key("undo")
        assert hand.view.active_layer == "Truss 1"
        hand.key("redo")
        assert hand.view.active_layer == "Sky"

    def test_the_active_layer_of_a_new_truss(self, hand):
        """It became the active one, and goes with the truss."""
        view = hand.view
        hand.tab._set_active_layer("Ground")
        hand.tab.element_buttons["truss-straight"].click()
        for _ in range(2):
            assert view.active_layer == "Truss 2"
            assert hand.tab.layer_picker._active.name == "Truss 2"
            assert not hand.item("Truss 2").ghosted
            assert hand.item("PAR 3").ghosted
            hand.key("undo")
            assert view.active_layer == "Ground"
            assert hand.tab.layer_picker._active.name == "Ground"
            assert not hand.item("PAR 3").ghosted
            shows_the_project(hand)
            hand.key("redo")

    def test_a_hidden_layer_does_not_become_the_active_one(self, hand):
        """Nothing on the plan could be reached then."""
        view = hand.view
        hand.tab._set_active_layer("Ground")
        hand.tab.element_buttons["truss-straight"].click()
        hand.tab._click_layer_eye("Ground")
        assert view.active_layer == "Truss 2"
        hand.key("undo")
        assert view.active_layer is None
        assert not hand.config.get_stage_layer("Ground").visible
        assert hand.tab.layer_picker._active is None
        assert not hand.item("PAR 1").ghosted
        shows_the_project(hand)

    def test_the_layer_of_a_deleted_truss_is_not_the_active_one(self, hand):
        hand.tab._set_active_layer("Ground")
        hand.tab.element_buttons["truss-straight"].click()
        assert "Truss 2" in hand.tab.active_layer_label.text()
        hand.menu("Truss 2", "Delete element")
        tab = hand.tab
        assert hand.view.active_layer is None
        assert tab.layer_picker._active is None
        assert "all layers" in tab.active_layer_label.text()
        assert tab.layer_lock_hint.isHidden()
        shows_the_project(hand)

    @pytest.mark.parametrize("chosen", [None, "Truss 1"])
    def test_unless_another_one_was_chosen_since(self, hand, chosen):
        hand.tab._set_active_layer("Ground")
        hand.tab.element_buttons["truss-straight"].click()
        hand.tab._set_active_layer(chosen)
        hand.key("undo")
        assert hand.view.active_layer == chosen
        hand.key("redo")
        assert hand.view.active_layer == (chosen and "Truss 2")

    def test_with_all_a_new_truss_leaves_all(self, hand):
        hand.tab.element_buttons["truss-straight"].click()
        assert hand.view.active_layer is None
        hand.key("undo")
        hand.key("redo")
        assert hand.view.active_layer is None

    def test_the_layer_before_was_renamed_or_deleted(self, hand):
        hand.tab._set_active_layer("Empty")
        hand.tab.element_buttons["truss-straight"].click()
        hand.layer("Empty", hand.tab.remove_layer_btn)
        hand.key("undo")
        assert hand.view.active_layer == "Truss 2"
        hand.key("undo")
        assert hand.view.active_layer == "Empty"

    def test_the_active_layer_can_go(self, hand):
        add_a_layer(hand)
        hand.tab._set_active_layer("Balcony")
        hand.key("undo")
        assert hand.view.active_layer is None
        assert not hand.item("PAR 1").ghosted

    def test_the_note_on_a_stack_follows_the_height(self, hand):
        """It said the old height and place after a turn of the wheel."""
        for name, height in (("PAR 1", 6.0), ("PAR 2", 6.5)):
            lamp = hand.lamp(name)
            lamp.x, lamp.y, lamp.z = 2.0, -2.5, height
            lamp.z_uses_group_default = False
        hand.tab.update_from_config()
        bar = hand.window.statusBar()
        hand.click(2.0, -2.5)
        assert bar.currentMessage() == "PAR 2 · 6.5 m · 1 of 2 here"
        hand.wheel(2.0, -2.5, -2)
        assert bar.currentMessage() == "PAR 2 · 6.3 m · 1 of 2 here"
        hand.wheel(2.0, -2.5, -5)
        assert bar.currentMessage() == "PAR 2 · 5.8 m · 2 of 2 here"
        hand.tab.orientation_panel.z_spin.setValue(7.0)
        assert bar.currentMessage() == "PAR 2 · 7 m · 1 of 2 here"
        bar.showMessage("Saved")
        hand.wheel(2.0, -2.5)
        assert bar.currentMessage() == "Saved"

    def test_the_menus_strike_out_a_hidden_layer(self, hand, monkeypatch):
        from PyQt6.QtWidgets import QMenu
        hand.tab._set_layer_visible("Empty", False)
        struck = []

        def look(menu, *_):
            for entry in menu.actions():
                if entry.menu():
                    struck.append([a.text() for a in entry.menu().actions()
                                   if a.font().strikeOut()])
        monkeypatch.setattr(QMenu, "exec", look)
        hand.menu("PAR 1", None)
        hand.menu("riser", None)
        assert struck == [["Empty (2 m)"], ["Empty"]]

    def test_the_view_stays_where_it_is(self, hand):
        hand.drag((-3, -1), (-2, -1))
        hand.view.scale(1.7, 1.7)
        hand.view.centerOn(100, 100)
        view = hand.view
        before = (view.transform(), view.mapToScene(50, 50))
        hand.key("undo")
        assert (view.transform(), view.mapToScene(50, 50)) == before

    def test_the_3d_views_and_the_fixtures_table_follow(
            self, hand, monkeypatch):
        window = hand.window
        hand.drag((-3, -1), (-2, -1))
        seen = []
        for tab in (window.stage_tab, window.shows_tab, window.auto_tab):
            monkeypatch.setattr(
                tab.embedded_visualizer, "set_config",
                lambda config, *a, **k: seen.append(config.fixtures[0].x))
        hand.key("undo")
        assert seen and set(seen) == {-3.0}

    def test_the_running_output_follows(self, hand, monkeypatch):
        """A shape that runs at a mark, on the Live tab."""
        from tests.e2e.test_output_follows_rig import Wire, settle
        wire = Wire()
        monkeypatch.setattr("utils.artnet.arbiter.ArtNetSender", wire.sender)
        window = hand.window
        window._toggle_artnet()
        try:
            window.live_tab.on_tab_activated()
            state = window.live_tab.state
            state.set_selection(["Heads"])
            state.stage_shape("circle")
            state.stage_position("mark:Singer")
            assert settle(wire)

            def anchor():
                engine = window._live_engine
                slot = engine._slots["movement:Heads"]
                return {plane.point[0] for plane
                        in slot.manager._stage_planes.values()}
            goto_tab(window, TAB_STAGE)
            before = anchor()
            hand.drag((0, 0), (3, 0))
            window._sync_live_shapes()
            assert anchor() != before
            hand.key("undo")
            assert anchor() == before
        finally:
            window._output_arbiter.shutdown()

    def test_the_autosave_writes_what_was_taken_back(self, hand, tmp_path):
        hand.drag((-3, -1), (-2, -1))
        hand.key("undo")
        hand.key("redo")
        window = hand.window
        path = str(tmp_path / "backup.lms")
        window._autosave_write_async(path)
        window._autosave_worker.wait()
        assert Configuration.load(path).fixtures[0].x == -2.0


def test_heights_on_a_tower_in_the_panel_and_of_its_layer(hand):
    """No higher than its top, and the status bar says why."""
    with_a("truss-tower", lambda h: h.type(h.panel("PAR 1").z_spin, "9"),
           "PAR 1", "PAR 2", heights=(2.0, 3.0))(hand)
    hand.tab._refresh_panel()
    assert hand.lamp("PAR 1").z == 4.0
    assert hand.tab.orientation_panel.z_spin.value() == 4.0
    assert hand.window.statusBar().currentMessage() == "Other is 4 m high."
    hand.layer_dialog("Edit Stage Layer", height=2.5)
    hand.layer(hand.element("Other").layer, hand.tab.edit_layer_btn)
    assert [hand.lamp(f"PAR {n}").z for n in (1, 2)] == [2.5, 2.5]
    assert hand.window.statusBar().currentMessage() \
        == "2 fixture(s) on Other moved down to its top."
    hand.layer_dialog("Edit Stage Layer", height=6.0)
    hand.layer(hand.element("Other").layer, hand.tab.edit_layer_btn)
    assert hand.element("Other").z_height == 6.0
    assert [hand.lamp(f"PAR {n}").z for n in (1, 2)] == [2.5, 2.5]
