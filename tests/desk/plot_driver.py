"""Exports the stage plot in the real app as a user does, with the mouse and
the keys of a virtual screen: the title block typed, a PDF, Save, the project
opened again, and the window of the export once more.

    plot_driver.py <project> <result folder>

Runs inside the sandbox under xvfb-run. Writes ``plot.json``; when that is
missing, the app died.
"""

import faulthandler
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from tests.desk.stage_driver import (  # noqa: E402
    A, CONTROL, DOWN_KEY, LEFT, RETURN, S, SHIFT, Mouse)

TAB = 0xff09


def main(project, folder):
    from PyQt6.QtCore import QPoint, Qt, QTimer
    from PyQt6.QtGui import QDesktopServices
    from PyQt6.QtWidgets import QApplication
    from gui import MainWindow
    from gui.fonts import register_brand_fonts
    from gui.theme_manager import ThemeManager

    faulthandler.enable()
    QApplication.setAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    app = QApplication([])
    errors, opened = [], []
    sys.excepthook = lambda *error: errors.append(
        "".join(traceback.format_exception(*error)))
    QDesktopServices.openUrl = staticmethod(
        lambda url: not opened.append(url.toLocalFile()))
    register_brand_fonts()
    ThemeManager().apply(app, "dark")
    window = MainWindow()
    window.resize(1280, 720)
    window.move(0, 0)
    window.show()
    window.open_project_on_launch(project)
    mouse = Mouse()
    result = {"errors": errors, "opened": opened}

    # As in stage_driver.py: generators that yield the milliseconds to wait.

    def click(widget, point=None):
        mouse.move(widget.mapToGlobal(point or widget.rect().center()))
        yield 60
        mouse.button(LEFT, True)
        mouse.button(LEFT, False)
        yield 260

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
        for _ in range(400):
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

    def choices(shown):
        return {"format": shown.format,
                "paper": shown.paper_combo.currentData(),
                "portrait": shown.direction_combo.currentData(),
                "patch list": shown.patch_check.isChecked(),
                "marks": shown.marks_check.isChecked(),
                "title": shown._typed()}

    def run():
        yield from wait_for(lambda: window.config.fixtures
                            and app.activeModalWidget() is None, "the project")
        window.tabWidget.setCurrentIndex(2)
        yield 800
        yield from active(window)
        yield from click(window.stage_tab.plot_stage_btn)
        yield from dialog("StagePlotDialog")
        shown = app.activeModalWidget()
        result["fits"] = app.primaryScreen().geometry().contains(
            shown.frameGeometry())
        yield from click(shown.title_edits["show"])
        for text in ("Example Tour", "Club Example", "A. Example",
                     "030 5550100", "3"):
            yield from write(text)
            yield from press(TAB)
        yield from write("Haze is needed")
        yield from press(RETURN)
        yield from write("Doors at 19")
        yield from click(shown.direction_combo)
        yield from press(DOWN_KEY)
        yield from press(RETURN)
        yield 200
        yield from click(shown.marks_check,
                         QPoint(8, shown.marks_check.height() // 2))
        yield from click(shown.file_edit)
        yield from press(A, CONTROL)
        yield from write("for the venue")
        picture("typed")
        result["before"] = [window.is_config_dirty(), os.listdir(folder)]
        yield from press(RETURN)
        yield from wait_for(lambda: shown.written, "the file")
        result["said"] = shown.note.text()
        result["written"] = shown.written
        picture("exported")
        yield from click(shown.open_btn)
        yield from click(shown.cancel_btn)
        yield from wait_for(lambda: app.activeModalWidget() is None, "closed")
        yield from active(window)
        result["undo"] = window.undo_action.text()
        result["dirty"] = [window.is_config_dirty()]

        yield from press(S, CONTROL)
        yield from dialog("QMessageBox")
        yield from press(RETURN)
        yield from wait_for(lambda: app.activeModalWidget() is None, "saved")
        result["dirty"].append(window.is_config_dirty())

        former = window.config
        window.open_project_on_launch(project)
        yield from wait_for(lambda: window.config is not former
                            and app.activeModalWidget() is None, "it again")
        yield 500
        result["loaded"] = window.config.plot_title._asdict()
        window.tabWidget.setCurrentIndex(2)
        yield 500
        yield from active(window)
        yield from click(window.stage_tab.plot_stage_btn)
        yield from dialog("StagePlotDialog")
        result["again"] = choices(app.activeModalWidget())
        picture("again")
        yield from click(app.activeModalWidget().cancel_btn)

    steps = run()

    def step():
        try:
            pause = next(steps)
        except (StopIteration, Exception) as error:
            if not isinstance(error, StopIteration):
                errors.append(traceback.format_exc())
                picture("error")
            with open(os.path.join(folder, "plot.json"), "w") as f:
                json.dump(result, f, indent=1)
            sys.stdout.flush()
            os._exit(0)
        QTimer.singleShot(pause, step)

    QTimer.singleShot(0, step)
    app.exec()


if __name__ == "__main__":
    main(*sys.argv[1:])
