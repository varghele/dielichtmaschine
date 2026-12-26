"""Starts a project in the real app as a user does, with the mouse and the
keys of a virtual screen: an empty stage of a typed size, lamps found with the
search, their mode, copies, Delete, Save and opening it again.

    new_project_driver.py <result folder>

Runs inside the sandbox under xvfb-run. Writes ``new_project.json``; when that
is missing, the app died.
"""

import faulthandler
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from tests.desk.stage_driver import (  # noqa: E402
    A, CONTROL, D, DELETE, DOWN_KEY, LEFT, RETURN, S, SHIFT, Mouse)

TAB, N = 0xff09, 0x6e


def main(folder):
    from PyQt6.QtCore import QPoint, Qt, QTimer
    from PyQt6.QtWidgets import (
        QApplication, QDialogButtonBox, QMessageBox)
    from gui import MainWindow
    from gui.fonts import register_brand_fonts
    from gui.theme_manager import ThemeManager

    faulthandler.enable()
    QApplication.setAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    app = QApplication([])
    errors = []
    sys.excepthook = lambda *error: errors.append(
        "".join(traceback.format_exception(*error)))
    register_brand_fonts()
    ThemeManager().apply(app, "dark")
    window = MainWindow()
    window.resize(1280, 720)
    window.move(0, 0)
    window.show()
    mouse, result = Mouse(), {"errors": errors}
    tab = window.fixtures_tab
    target = os.path.join(folder, "gig.lms")

    # As in stage_driver.py: generators that yield the milliseconds to wait.

    def click(widget, point=None, hold=None):
        point = widget.mapToGlobal(point or widget.rect().center())
        mouse.move(point)
        yield 60
        if hold:
            mouse.key(hold, True)
            yield 40
        mouse.button(LEFT, True)
        mouse.button(LEFT, False)
        yield 60
        if hold:
            mouse.key(hold, False)
        yield 200

    def press(symbol, hold=None):
        if hold:
            mouse.key(hold, True)
        mouse.key(symbol, True)
        mouse.key(symbol, False)
        if hold:
            mouse.key(hold, False)
        yield 80

    def write(text):
        for letter in text:
            yield from press(ord(letter.lower()),
                             SHIFT if letter.isupper() else None)

    def wait_for(condition, what):
        for _ in range(200):
            if condition():
                yield 150
                return
            yield 50
        raise AssertionError(f"waited in vain for {what}")

    def dialog(name):
        yield from wait_for(
            lambda: type(app.activeModalWidget()).__name__ == name, name)
        yield from active(app.activeModalWidget())

    def active(shown):
        """There is no window manager that gives it the keys."""
        shown.activateWindow()
        yield from wait_for(shown.isActiveWindow, "the keys")

    def picture(name):
        app.primaryScreen().grabWindow(0).save(
            os.path.join(folder, name + ".png"))

    def ok():
        box = app.activeModalWidget().findChild(QDialogButtonBox)
        yield from click(box.button(QDialogButtonBox.StandardButton.Ok))

    def row(n, hold=None):
        rect = tab.table.visualRect(tab.table.model().index(n, 0))
        yield from click(tab.table.viewport(), rect.center(), hold)

    def lamps():
        return [[f.manufacturer, f.model, f.current_mode, f.universe,
                 f.address, f.x, f.y] for f in window.config.fixtures]

    def second_mode(combo):
        """The one after the shown one, with the keys."""
        yield from click(combo)
        yield from press(DOWN_KEY)
        yield from press(RETURN)
        yield 200

    def run():
        yield from active(window)
        yield from press(N, CONTROL)
        yield from dialog("NewProjectDialog")
        new = app.activeModalWidget()
        yield from click(new.width_field, QPoint(20, 12))
        yield from press(A, CONTROL)
        yield from write("12.5")
        yield from press(TAB)
        yield from write("8")
        picture("new")
        yield from ok()
        yield from wait_for(lambda: window.config.stage_width != 10,
                            "the project")
        yield from click(window.config_tab.add_universe_btn)
        result["universe"] = window.config.universes[1].output
        picture("universes")

        window.tabWidget.setCurrentIndex(1)
        yield 300
        yield from click(tab.add_btn)
        yield from dialog("FixtureBrowserDialog")
        browser = app.activeModalWidget()
        yield from wait_for(lambda: not browser.reading_names(), "the names")
        yield from write("retro flat")
        items = [browser.list_widget.item(n)
                 for n in range(browser.list_widget.count())]
        found = [item for item in items if not item.isHidden()]
        result["found"] = [item.text() for item in found]
        yield from click(browser.list_widget.viewport(),
                         browser.list_widget.visualItemRect(found[0]).center())
        yield from click(browser.quantity_spin, QPoint(12, 14))
        yield from press(A, CONTROL)
        yield from write("4")
        yield from second_mode(browser.mode_combo)
        picture("browser")
        yield from ok()
        yield from wait_for(lambda: len(window.config.fixtures) == 4
                            and app.activeModalWidget() is None, "4 lamps")
        yield from active(window)
        result["added"] = lamps()

        yield from row(0)
        yield from press(A, CONTROL)
        yield 200
        yield from second_mode(tab.insp_mode)
        result["mode"] = lamps()
        yield from row(0)
        yield from press(A, CONTROL)
        yield from press(D, CONTROL)
        yield from wait_for(lambda: len(window.config.fixtures) == 8, "copies")
        result["copied"] = lamps()
        picture("copies")

        yield from row(1)
        yield from row(2, SHIFT)
        yield from press(DELETE)
        yield from dialog("QMessageBox")
        box = app.activeModalWidget()
        result["question"] = box.text()
        yield from click(box.button(QMessageBox.StandardButton.Yes))
        yield from wait_for(lambda: len(window.config.fixtures) == 6, "6 lamps")
        result["left"] = lamps()
        yield from active(window)

        yield from press(S, CONTROL)
        yield from dialog("QFileDialog")
        app.activeModalWidget().setDirectory(folder)
        yield 300
        yield from write("gig")
        yield from press(RETURN)
        yield from dialog("QMessageBox")
        yield from press(RETURN)
        yield from wait_for(lambda: app.activeModalWidget() is None, "saved")
        result["saved"] = [os.path.exists(target), window.is_config_dirty()]

        former = window.config
        window.open_project_on_launch(target)
        yield from wait_for(lambda: window.config is not former
                            and app.activeModalWidget() is None, "the file")
        result["loaded"] = lamps()
        result["stage"] = [window.config.stage_width,
                           window.config.stage_height]

    steps = run()

    def step():
        try:
            pause = next(steps)
        except (StopIteration, Exception) as error:
            if not isinstance(error, StopIteration):
                errors.append(traceback.format_exc())
            picture("end")
            with open(os.path.join(folder, "new_project.json"), "w") as f:
                json.dump(result, f, indent=1)
            sys.stdout.flush()
            os._exit(0)
        QTimer.singleShot(pause, step)

    QTimer.singleShot(0, step)
    app.exec()


if __name__ == "__main__":
    main(*sys.argv[1:])
