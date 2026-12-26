"""Works on the Stage tab of the real app with the real mouse of a virtual
screen (XTest), so the presses, the menus and the drags come as they do on a
desktop.

    stage_driver.py <project> <result folder>

Runs inside the sandbox under xvfb-run. Writes ``stage.json``; when that is
missing, the app died.
"""

import ctypes
import faulthandler
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

LEFT, RIGHT = 1, 3
ALT, CONTROL, Y, Z = 0xffe9, 0xffe3, 0x79, 0x7a      # key symbols of X11
S, RETURN, ESCAPE = 0x73, 0xff0d, 0xff1b
A, D, SHIFT, DELETE = 0x61, 0x64, 0xffe1, 0xffff
LEFT_KEY, UP_KEY, RIGHT_KEY, DOWN_KEY = 0xff51, 0xff52, 0xff53, 0xff54


class Mouse:
    """The pointer of the X server."""

    def __init__(self):
        self.x = ctypes.CDLL("libX11.so.6")
        self.test = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(None))

    def move(self, point):
        self.test.XTestFakeMotionEvent(
            self.display, -1, point.x(), point.y(), 0)
        self.x.XFlush(self.display)

    def button(self, number, down):
        self.test.XTestFakeButtonEvent(self.display, number, int(down), 0)
        self.x.XFlush(self.display)

    def key(self, symbol, down):
        code = self.x.XKeysymToKeycode(self.display, ctypes.c_ulong(symbol))
        self.test.XTestFakeKeyEvent(self.display, code, int(down), 0)
        self.x.XFlush(self.display)


def main(project, folder):
    from PyQt6.QtCore import QPoint, QPointF, QTimer
    from PyQt6.QtWidgets import (
        QApplication, QDialogButtonBox, QDoubleSpinBox, QMessageBox, QScrollArea,
        QStyle, QStyleOptionSpinBox)
    from gui import MainWindow
    from gui.fonts import register_brand_fonts
    from gui.theme_manager import ThemeManager

    faulthandler.enable()
    app = QApplication([])
    errors = []
    sys.excepthook = lambda *error: errors.append(
        "".join(traceback.format_exception(*error)))
    register_brand_fonts()
    ThemeManager().apply(app, "dark")
    window = MainWindow()
    window.resize(1600, 1000)
    window.move(0, 0)
    window.show()
    window.open_project_on_launch(project)
    view = window.stage_tab.stage_view
    mouse = Mouse()
    result = {"errors": errors}

    # Everything below is a generator: it yields the milliseconds to wait,
    # and a timer goes on with it, also inside the loop of a menu or dialog.

    def at(x_m, y_m):
        """The place on the screen of a point of the stage."""
        return view.viewport().mapToGlobal(view.mapFromScene(
            QPointF(*view.meters_to_pixels(x_m, y_m))))

    def click(point, button=LEFT):
        mouse.move(point)
        yield 60
        mouse.button(button, True)
        mouse.button(button, False)
        yield 250

    def drag(start, end, hold=None):
        """With the key ``hold`` pressed when it lets go."""
        mouse.move(start)
        yield 60
        mouse.button(LEFT, True)
        yield 60
        for n in range(1, 9):
            mouse.move(start + (end - start) * n / 8)
            yield 30
        if hold:
            mouse.key(hold, True)
            yield 60
        mouse.button(LEFT, False)
        yield 60
        if hold:
            mouse.key(hold, False)
        yield 250

    def with_control(letter):
        mouse.key(CONTROL, True)
        mouse.key(letter, True)
        mouse.key(letter, False)
        mouse.key(CONTROL, False)
        yield 200

    def press(*symbols):
        for symbol in symbols:
            mouse.key(symbol, True)
            mouse.key(symbol, False)
            yield 60

    def picture(name):
        app.primaryScreen().grabWindow(window.winId()).save(
            os.path.join(folder, name + ".png"))

    def menu(point, entry):
        """Right-click a point and choose an entry of the menu."""
        yield from click(point, RIGHT)
        popup = app.activePopupWidget()
        assert popup is not None, f"no menu for {entry}"
        picture("menu")
        action = next(a for a in popup.actions() if a.text() == entry)
        yield from click(popup.mapToGlobal(
            popup.actionGeometry(action).center()))

    def answer(value):
        """Type a number into the open dialog and accept it."""
        dialog = app.activeModalWidget()
        dialog.findChild(QDoubleSpinBox).setValue(value)
        ok = dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok)
        yield from click(ok.mapToGlobal(
            QPoint(ok.width() // 2, ok.height() // 2)))

    def reply(button):
        """Answer the open question."""
        box = app.activeModalWidget()
        picture("question")
        result["question"] = box.text()
        chosen = box.button(button)
        yield from click(chosen.mapToGlobal(
            QPoint(chosen.width() // 2, chosen.height() // 2)))

    def click_around():
        for x_m in range(-4, 5, 2):
            for y_m in (1, 3):
                yield from click(at(x_m, y_m))

    def delete_changed_trusses():
        for change in ("rotated", "shortened"):
            element = view.add_stage_element_at("truss-straight", 0.0, 2.0)
            view.stage_element_items[-1].set_size(8.0, 0.3)
            view.scene.clearSelection()
            yield 200
            if change == "rotated":
                yield from menu(at(2.5, 2.0), "Rotate +45\N{DEGREE SIGN}")
                assert element.rotation == 45
                yield from menu(at(1.5, 0.5), "Delete element")
            else:
                yield from menu(at(2.5, 2.0), "Truss Length...")
                yield from answer(3.0)
                assert element.width == 3.0
                yield from menu(at(1.0, 2.0), "Delete element")
            assert element not in window.config.stage_elements
            yield from click_around()
            result["deleted " + change] = True

    def lamp(number):
        """Place, height, layer of a PAR, and whether it hangs."""
        fixture = window.config.fixtures[number - 1]
        return [round(fixture.x, 2), round(fixture.y, 2), fixture.z,
                fixture.layer, bool(fixture.docked_to)]

    def touch_things():
        """PAR 1 to 8 stand in a row a metre apart, below a truss."""
        truss = view.add_stage_element_at("truss-straight", 0.0, -2.0)
        view.stage_element_items[-1].set_size(8.0, 0.3)
        view.scene.clearSelection()
        yield 200
        yield from click(at(-3.5, -2.0))
        result["clicked"] = view.get_selected_fixtures()[0].fixture_name
        result["click"] = lamp(1)
        # Between PAR 7 and 8 is the truss; it goes to the back alone.
        yield from drag(at(3.0, -2.0), at(3.0, 0.5))
        result["truss"] = [truss.x, truss.y]
        result["below the truss"] = lamp(7)
        yield from drag(at(-2.5, -2.0), at(-2.5, 0.5))
        result["hung"] = lamp(2)
        tab = window.stage_tab
        result["panel"] = [
            tab.stat_x.text(), tab.stat_y.text(), tab.stat_z.text(),
            tab.layer_combo.currentText(),
            tab.orientation_panel.z_spin.value()]
        yield from drag(at(-0.5, -2.0), at(-0.5, 0.5), hold=ALT)
        result["passed with Alt"] = lamp(4)
        picture("hung")
        yield from drag(at(3.0, 0.5), at(3.0, 1.5))
        result["carried"] = lamp(2)
        result["not carried"] = lamp(4)
        # PAR 1 is selected, the menu is for the truss all the same.
        yield from click(at(-3.5, -2.0))
        yield from menu(at(3.0, 1.5), "Rotate +45\N{DEGREE SIGN}")
        result["truss turned"] = truss.rotation
        for name, letter in (("ctrl+z", Z), ("ctrl+y", Y)):
            yield from with_control(letter)
            result[name] = [window.statusBar().currentMessage(),
                            truss.rotation, lamp(2)]
            picture(name)
        # The truss runs from the back left to the front right now, with
        # PAR 2 near its back end.
        result["turned along"] = lamp(2) + [window.config.fixtures[1].yaw]
        yield from menu(at(2.0, -0.5), "Truss Length...")
        yield from answer(3.0)
        result["at the new end"] = lamp(2)
        result["said"] = window.statusBar().currentMessage()
        picture("shortened")
        for button in (QMessageBox.StandardButton.No,
                       QMessageBox.StandardButton.Yes):
            yield from menu(at(0.5, 1.0), "Delete element")
            yield from reply(button)
            result[f"deleted after {button.name}"] = \
                truss not in window.config.stage_elements
        result["after the truss"] = lamp(2)
        # All the way back, with the items built anew each time.
        history = window.rig_undo.stack
        while history.index():
            window.undo_action.trigger()
            yield 40
        yield from click_around()
        result["all taken back"] = [
            [lamp(n) for n in range(1, 9)],
            len(window.config.stage_elements), window.is_config_dirty()]
        while history.index() < history.count():
            window.redo_action.trigger()
            yield 40
        yield from click_around()
        result["all done again"] = lamp(2)

    def undo_in_the_way():
        """Saved during a drag, a menu open, the cursor in a field."""
        history = window.rig_undo.stack
        history.clear()
        start, end = at(1.5, -2.0), at(1.5, -3.0)       # PAR 6
        mouse.move(start)
        yield 60
        mouse.button(LEFT, True)
        yield 60
        for n in range(1, 9):
            mouse.move(start + (end - start) * n / 8)
            yield 30
        yield from with_control(S)
        yield 300
        result["saved"] = app.activeModalWidget() is not None
        mouse.key(RETURN, True)
        mouse.key(RETURN, False)
        yield 200
        mouse.button(LEFT, False)
        yield 200
        result["after the dialog"] = [
            window.rig_undo.busy(), window.undo_action.text(), lamp(6)[1]]
        yield from click(at(1.5, -3.0), RIGHT)
        result["menu"] = app.activePopupWidget() is not None
        yield from with_control(Z)
        result["key in the menu"] = history.index()
        mouse.key(ESCAPE, True)
        mouse.key(ESCAPE, False)
        yield 200
        yield from with_control(Z)
        result["key after the menu"] = [history.index(), lamp(6)[1]]
        width = window.stage_tab.stage_width
        before = width.value()
        option = QStyleOptionSpinBox()
        width.initStyleOption(option)
        arrow = width.style().subControlRect(
            QStyle.ComplexControl.CC_SpinBox, option,
            QStyle.SubControl.SC_SpinBoxUp, width).center()
        yield from click(width.mapToGlobal(arrow))
        result["arrow"] = width.value() - before
        yield from with_control(Z)
        result["key in the field"] = width.value() - before

    def many_at_once():
        """PAR 5 to 8 in a frame, one of them dragged to a truss."""
        view.add_stage_element_at("truss-straight", 1.0, 2.0)
        view.stage_element_items[-1].set_size(4.0, 0.3)
        yield 200
        yield from drag(at(0.1, -2.7), at(4.0, -1.4))
        result["framed"] = sorted(
            f.name for f in view.selected_models())
        before = [lamp(n) for n in range(5, 9)]
        start, end = at(0.5, -2.0), at(0.5, 2.0)
        for last in ("esc", "release"):
            mouse.move(start)
            yield 60
            mouse.button(LEFT, True)
            yield 60
            for n in range(1, 9):
                mouse.move(start + (end - start) * n / 8)
                yield 30
            result["said during it"] = window.statusBar().currentMessage()
            picture("many")
            if last == "esc":
                mouse.key(ESCAPE, True)
                mouse.key(ESCAPE, False)
                yield 200
                result["after esc"] = [lamp(n) for n in range(5, 9)] == before
            mouse.button(LEFT, False)
            yield 250
        result["many"] = [lamp(n) for n in range(5, 9)]
        result["the step"] = [
            window.undo_action.text(), window.statusBar().currentMessage()]

    def eight_on_a_truss():
        """The job of finding 16, from a stage with eight lamps in a row at
        the front. Every click, frame and typed text is an action."""
        actions = 0

        def user(count, doing):
            nonlocal actions
            yield from doing
            actions += count

        tile = window.stage_tab.element_buttons["truss-straight"]
        library = window.stage_tab.control_panel.findChild(QScrollArea)
        library.ensureWidgetVisible(tile)
        yield 200
        yield from user(1, click(tile.mapToGlobal(
            tile.rect().center())))
        library.verticalScrollBar().setValue(0)
        truss = window.config.stage_elements[-1]
        yield from user(2, menu(
            at(1.0, 0.0), "Truss Length..."))
        yield from user(1, press(0x31, 0x30, RETURN))
        yield 200
        yield from user(1, drag(at(-4.4, -2.9), at(4.3, -1.4)))
        yield from user(2, menu(
            at(0.5, -2.0), "Spread along Truss 1"))
        picture("eight")
        result["eight"] = [truss.width, [lamp(n) for n in range(1, 9)]]
        result["actions"] = actions
        result["steps"] = window.rig_undo.stack.index()

    def keys_on_the_plan():
        """The real keyboard, with the plan clicked before."""
        truss_y = window.config.stage_elements[-1].y
        yield from click(at(0.625, truss_y))            # PAR 5
        yield from press(RIGHT_KEY, UP_KEY)
        result["along"] = lamp(5)[:2]
        mouse.key(SHIFT, True)
        yield from press(LEFT_KEY)
        mouse.key(SHIFT, False)
        result["fine"] = lamp(5)[0]
        yield from with_control(A)
        result["ctrl+a"] = len(view.get_selected_fixtures())
        yield from click(at(3.125, truss_y))            # PAR 7
        yield from with_control(D)
        yield 200
        picture("duplicate")
        yield from press(0x32, RETURN)                  # two copies
        yield 400
        result["copies"] = [[f.name, round(f.x, 2), bool(f.docked_to)]
                            for f in window.config.fixtures[8:]]
        result["copies selected"] = len(view.get_selected_fixtures())
        # In a field the keys are those of the field.
        field = window.stage_tab.stat_y
        yield from click(field.mapToGlobal(QPoint(20, field.height() // 2)))
        yield from with_control(A)
        yield from press(0x31, LEFT_KEY, RETURN)
        yield 200
        result["typed"] = [round(f.y, 2) for f in window.config.fixtures[8:]]
        picture("typed")
        # They differ in X: a click behind the "-" and a number. Esc first.
        field = window.stage_tab.stat_x
        for last in (ESCAPE, RETURN):
            yield from click(field.mapToGlobal(
                QPoint(20, field.height() // 2)))
            yield from press(0x32, last)
            yield 200
            result[f"X after {'esc' if last == ESCAPE else 'enter'}"] = [
                field.text(),
                [round(f.x, 2) for f in window.config.fixtures[8:]]]

    def take_all_back():
        while window.rig_undo.stack.index():
            window.undo_action.trigger()
            yield 40

    def ring_and_tower():
        """PAR 1 to 4 around a circle and into its middle, PAR 7 and 8 at a
        tower, one of them higher; then the tower gets lower."""
        view.add_stage_element_at("truss-circle", -2.5, 1.0)
        tower = view.add_stage_element_at("truss-tower", 3.0, 1.0)
        view.scene.clearSelection()
        yield 200
        for start, end in ((-3.5, (-2.5, 2.5)), (-2.5, (-2.5, 1.0))):
            yield from drag(at(start, -2.0), at(*end))
        result["ring"] = [lamp(1), lamp(2)]
        yield from drag(at(-4.0, -2.7), at(-0.1, -1.4))     # PAR 3 and 4
        yield from menu(at(-1.5, -2.0), "Spread along Truss 1")
        picture("ring")
        result["ring spread"] = [lamp(3), lamp(4)]
        yield from click(at(-2.5, 2.35))                    # PAR 1
        yield from press(*[RIGHT_KEY] * 9)
        result["around the ring"] = lamp(1)
        window.config.fixtures[7].z = 3.0
        view.update_from_config()
        yield from drag(at(2.5, -2.0), at(3.0, 1.0))
        yield from drag(at(3.5, -2.0), at(3.5, 1.0))
        result["tower"] = [lamp(7), lamp(8)]
        yield from menu(at(2.62, 1.0), "Tower Size...")
        dialog = app.activeModalWidget()
        dialog.height_field.setFocus()
        dialog.height_field.selectAll()
        picture("tower size")
        yield from press(0x32, RETURN)
        yield 300
        result["lower tower"] = [tower.width, tower.z_height, lamp(7),
                                 lamp(8), window.statusBar().currentMessage()]
        picture("tower")

    def a_truss_as_a_whole():
        """Two lamps on a truss get numbers; the truss is turned in the
        panel, copied with its lamps and deleted, with the keyboard."""
        config = window.config
        truss = view.add_stage_element_at("truss-straight", 0.0, 1.0)
        view.stage_element_items[-1].set_size(4.0, 0.3)
        view.scene.clearSelection()
        yield 200
        yield from drag(at(-0.5, -2.0), at(-1.0, 1.0))      # PAR 4
        yield from drag(at(0.5, -2.0), at(1.0, 1.0))        # PAR 5
        yield from menu(at(0.3, 1.0), "Number fixtures")
        result["numbers"] = [config.fixtures[n].number for n in (3, 4)]
        yield from click(at(0.3, 1.0))
        panel = window.stage_tab.element_panel
        picture("element")
        result["element page"] = [panel.name_field.text()] + [
            panel.lamps.item(n).text() for n in range(panel.lamps.count())]
        field = panel.angle_field
        yield from click(field.mapToGlobal(QPoint(20, field.height() // 2)))
        yield from with_control(A)
        yield from press(0x39, 0x30, RETURN)
        yield 200
        result["turned"] = [truss.rotation, lamp(4), lamp(5)]
        yield from click(at(0.0, 1.3))
        yield from with_control(D)
        yield 200
        picture("duplicate a truss")
        yield from press(RETURN)
        yield 400
        copy = config.stage_elements[-1]
        result["copy"] = [
            copy.label, copy.rotation, len(config.stage_elements),
            [[f.name, f.number, f.docked_to == copy.element_id,
              round(f.x - copy.x, 2), round(f.y - copy.y, 2)]
             for f in config.fixtures[8:]]]
        picture("copy of a truss")
        yield from press(DELETE)
        yield 300
        yield from reply(QMessageBox.StandardButton.Yes)
        yield 200
        result["deleted"] = [result["question"].split("\n")[0],
                             [e.label for e in config.stage_elements],
                             [bool(f.docked_to) for f in config.fixtures[8:]]]

    def layers():
        """The drop-down of the layers, with the mouse and the keys."""
        from config.models import StageLayer
        tab, config = window.stage_tab, window.config
        picker = tab.layer_picker
        rows, opened = picker.layer_list, picker.popup.isVisible
        config.stage_layers += [StageLayer("Sky", 5.0),
                                StageLayer("Floor", 0.0)]
        tab.update_from_config()

        def row(n, x):
            place = rows.visualItemRect(rows.item(n)).center()
            return rows.viewport().mapToGlobal(QPoint(x, place.y()))
        button = picker.mapToGlobal(picker.rect().center())
        seen = result["layers"] = []
        yield from click(button)
        picture("layers")
        seen.append(["open", opened()])
        yield from click(row(1, 16))
        seen.append(["eye", opened(), config.get_stage_layer(
            "Floor").visible])
        yield from click(button)
        seen.append(["button", opened()])
        yield from click(button)
        yield from click(row(2, 80))
        seen.append(["row", opened(), view.active_layer])
        yield from click(button)
        yield from press(UP_KEY, UP_KEY, RETURN)
        seen.append(["keys", opened(), view.active_layer])
        yield from press(DOWN_KEY)
        seen.append(["arrow", opened()])
        yield from press(ESCAPE)
        seen.append(["esc", opened(), view.active_layer])
        config.stage_layers.clear()
        tab.update_from_config()

    def stacked():
        """PAR 1 to 3 in one place, PAR 2 the highest: clicked again and
        again, then the reached one is dragged away."""
        lamps = window.config.fixtures[:3]
        before = [(f.x, f.y, f.z, f.z_uses_group_default) for f in lamps]
        for fixture, metres in zip(lamps, (1.0, 3.0, 2.0)):
            fixture.x, fixture.y, fixture.z = 0.0, 0.5, metres
            fixture.z_uses_group_default = False
        view.update_from_config()
        yield 300
        picture("stacked")
        seen = result["stacked"] = []
        for _ in range(5):
            yield from click(at(0.0, 0.5))
            seen.append([[item.fixture.name for item in
                          view.get_selected_fixtures()],
                         window.statusBar().currentMessage()])
            yield 400       # no double click
        yield from drag(at(0.0, 0.5), at(2.0, 0.5))
        result["pulled out"] = [lamp(1)[:3], lamp(2)[:3], lamp(3)[:3]]
        yield from take_all_back()
        for fixture, (x, y, z, default) in zip(lamps, before):
            fixture.x, fixture.y, fixture.z = x, y, z
            fixture.z_uses_group_default = default
        view.update_from_config()
        result["names"] = [f.name for f in lamps]

    def run():
        for _ in range(100):
            if window.config.fixtures:
                break
            yield 100
        window.tabWidget.setCurrentIndex(2)
        yield 1000
        window.activateWindow()
        yield 200
        result["3D preview"] = window.stage_tab._right_splitter.sizes()
        yield from layers()
        yield from stacked()
        yield from eight_on_a_truss()
        yield from keys_on_the_plan()
        yield from take_all_back()
        yield from ring_and_tower()
        yield from take_all_back()
        window.config.fixtures[7].z = 0.5       # was no step
        view.update_from_config()
        yield from a_truss_as_a_whole()
        yield from take_all_back()
        yield from delete_changed_trusses()
        yield from touch_things()
        yield from undo_in_the_way()
        yield from many_at_once()

    steps = run()

    def step():
        try:
            pause = next(steps)
        except (StopIteration, Exception) as error:
            if not isinstance(error, StopIteration):
                errors.append(traceback.format_exc())
            app.primaryScreen().grabWindow(0).save(
                os.path.join(folder, "stage.png"))
            with open(os.path.join(folder, "stage.json"), "w") as f:
                json.dump(result, f, indent=1)
            sys.stdout.flush()
            os._exit(0)
        QTimer.singleShot(pause, step)

    QTimer.singleShot(0, step)
    app.exec()


if __name__ == "__main__":
    main(*sys.argv[1:])
