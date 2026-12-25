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


def main(project, folder):
    from PyQt6.QtCore import QPoint, QPointF, QTimer
    from PyQt6.QtWidgets import (
        QApplication, QDialogButtonBox, QDoubleSpinBox)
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

    def menu(point, entry):
        """Right-click a point and choose an entry of the menu."""
        yield from click(point, RIGHT)
        popup = app.activePopupWidget()
        assert popup is not None, f"no menu for {entry}"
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

    def click_around():
        for x_m in range(-5, 6):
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

    def run():
        for _ in range(100):
            if window.config.fixtures:
                break
            yield 100
        window.tabWidget.setCurrentIndex(2)
        yield 1000
        window.activateWindow()
        yield 200
        yield from delete_changed_trusses()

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
