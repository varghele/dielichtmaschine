"""The window that exports the stage plot (gui/dialogs/stage_plot_dialog.py,
finding 55 of docs/stage-setup-plan.md), worked with mouse and keys."""

import errno
import os
import re

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import (
    QCloseEvent, QDesktopServices, QImage, QKeyEvent, QMouseEvent)
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from config.models import Configuration, PlotTitle, Spot, StageLayer
from gui.dialogs.stage_plot_dialog import (
    StagePlotDialog, plot_file, why_not)
from gui.stage_plot import PAPER_PRESETS, StagePlotRenderer
from gui.stage_undo import RigUndo
from tests.unit.test_plot_title import FULL
from tests.unit.test_plot_truth import app_fonts        # noqa: F401
from tests.unit.test_stage_mouse import _lamp
from utils.app_settings import app_settings

LEFT = Qt.MouseButton.LeftButton
CONTROL = Qt.KeyboardModifier.ControlModifier
YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No


def rig(hidden=False, **more):
    return Configuration(
        fixtures=[_lamp("A", 0, 0, layer="Air"), _lamp("B", 1, 0)],
        stage_layers=[StageLayer("Air", 0.5, visible=not hidden)], **more)


def click(widget):
    # A tick box takes a click on its box, not on the empty room beside it.
    QTest.mouseClick(widget, LEFT, pos=QPoint(8, widget.height() // 2))


def write(field, text):
    field.setFocus()
    QTest.keyClick(field, Qt.Key.Key_A, CONTROL)
    for n, line in enumerate(text.split("\n")):
        if n:
            QTest.keyClick(field, Qt.Key.Key_Return)
        QTest.keyClicks(field, line)


def pages_of(path):
    return [tuple(round(float(size) / 72 * 25.4) for size in box)
            for box in re.findall(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]",
                                  path.read_bytes())]


@pytest.fixture
def said(monkeypatch):
    """The messages, and the answer to questions in ``said.answer``."""
    class Said(list):
        answer = YES

    said = Said()
    for kind in ("critical", "information", "warning", "question"):
        def message(_parent, _title, text, *buttons, kind=kind):
            said.append((kind, text, buttons))
            return said.answer
        monkeypatch.setattr(QMessageBox, kind, staticmethod(message))
    return said


@pytest.fixture
def open_dialog(qapp, tmp_path, said):
    """``open_dialog(config)``: shown, with its file in ``tmp_path``."""
    app_settings().remove("stage_plot")
    shown = []

    def open_it(config, undo=None):
        config._loaded_from = str(tmp_path / "gig.lms")
        dialog = StagePlotDialog(config, undo or RigUndo(config))
        dialog.show()
        dialog.activateWindow()
        shown.append(dialog)
        return dialog

    yield open_it
    app_settings().remove("stage_plot")
    for dialog in shown:
        dialog.close()
        dialog.deleteLater()


@pytest.fixture
def made(monkeypatch):
    """The renderers that wrote a file."""
    made = []
    render = StagePlotRenderer.render
    monkeypatch.setattr(
        StagePlotRenderer, "render",
        lambda self, *a, **k: made.append(self) or render(self, *a, **k))
    return made


class TestTheNameOfTheFile:
    @pytest.mark.parametrize("typed, ending, name", (
        ("plot", "pdf", "/d/plot.pdf"),
        ("plot", "png", "/d/plot.png"),
        ("plot.pdf", "png", "/d/plot.png"),
        ("plot.PNG", "pdf", "/d/plot.pdf"),
        ("PLOT.PDF", "pdf", "/d/PLOT.PDF"),
        ("plot.pdf.png", "pdf", "/d/plot.pdf"),
        ("rig v1.2", "pdf", "/d/rig v1.2.pdf"),
        ("plot.", "pdf", "/d/plot.pdf"),
        ("  plot  ", "pdf", "/d/plot.pdf"),
        ("sub/plot", "pdf", "/d/sub/plot.pdf"),
        ("/other/plot", "pdf", "/other/plot.pdf"),
        ("", "pdf", ""), ("   ", "pdf", ""), (".pdf", "pdf", ""),
        (".png", "pdf", ""), ("..", "pdf", ""), ("sub/", "pdf", ""),
    ))
    def test_the_ending_follows_the_format(self, typed, ending, name):
        found = plot_file(typed, ending, os.path.abspath("/d"))
        assert found == (os.path.abspath(name) if name else "")

    def test_the_folder_of_the_user(self):
        assert plot_file("~/plot", "pdf", "/d") == os.path.join(
            os.path.normpath(os.path.expanduser("~")), "plot.pdf")

    def test_beside_the_project(self, open_dialog, tmp_path):
        assert open_dialog(rig()).file() == str(
            tmp_path / "gig_stage_plot.pdf")

    def test_a_project_without_a_file(self, qapp):
        config = rig()
        dialog = StagePlotDialog(config, RigUndo(config))
        assert os.path.basename(dialog.file()) == "stage_plot.pdf"
        assert os.path.isdir(os.path.dirname(dialog.file()))
        dialog.deleteLater()

    def test_typed_without_an_ending(self, open_dialog, tmp_path):
        dialog = open_dialog(rig())
        write(dialog.file_edit, "for the venue")
        QTest.keyClick(dialog.file_edit, Qt.Key.Key_Return)
        assert (tmp_path / "for the venue.pdf").exists()
        assert dialog.file_edit.text() == str(tmp_path / "for the venue.pdf")

    def test_another_format_changes_the_shown_name(self, open_dialog):
        dialog = open_dialog(rig())
        QTest.keyClick(dialog.format_combo, Qt.Key.Key_Down)
        assert dialog.format == "png"
        assert dialog.file_edit.text().endswith("gig_stage_plot.png")

    def test_no_name_no_export(self, open_dialog, tmp_path):
        dialog = open_dialog(rig())
        write(dialog.file_edit, " ")
        assert not dialog.export_btn.isEnabled()
        assert dialog.note.text() == "The file needs a name."
        QTest.keyClick(dialog.file_edit, Qt.Key.Key_Return)
        assert list(tmp_path.iterdir()) == []
        write(dialog.file_edit, "x")
        assert dialog.export_btn.isEnabled() and dialog.note.text() == ""

    def test_browse(self, open_dialog, monkeypatch, tmp_path):
        asked = []

        def choose(_parent, _title, path, kinds, options):
            asked.append((path, kinds, options))
            return str(tmp_path / "typed.png"), ""

        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            staticmethod(choose))
        dialog = open_dialog(rig())
        click(dialog.browse_btn)
        # Export asks about the file that is written, so this must not.
        assert asked == [(str(tmp_path / "gig_stage_plot.pdf"),
                          "PDF (*.pdf)",
                          QFileDialog.Option.DontConfirmOverwrite)]
        assert dialog.file() == str(tmp_path / "typed.pdf")
        assert not list(tmp_path.iterdir())


class TestTheExport:
    def test_it_stays_open_and_says_what_was_written(
            self, open_dialog, said, made, tmp_path):
        dialog = open_dialog(rig())
        assert dialog.open_btn.isHidden()
        click(dialog.export_btn)
        path = tmp_path / "gig_stage_plot.pdf"
        assert path.read_bytes().startswith(b"%PDF-")
        assert said == [] and dialog.isVisible()
        assert dialog.note.text() == \
            f"Exported: gig_stage_plot.pdf, {made[0].pages} pages"
        assert len(pages_of(path)) == made[0].pages > 1
        assert dialog.cancel_btn.text() == "Close"
        assert QApplication.overrideCursor() is None

    def test_opened_with_one_click(self, open_dialog, monkeypatch, tmp_path):
        opened = []
        monkeypatch.setattr(
            QDesktopServices, "openUrl",
            staticmethod(lambda url: not opened.append(url.toLocalFile())))
        dialog = open_dialog(rig())
        click(dialog.export_btn)
        assert opened == []
        click(dialog.open_btn)
        assert list(map(os.path.normpath, opened)) == [
            str(tmp_path / "gig_stage_plot.pdf")]
        assert dialog.isVisible()

    def test_no_program_to_open_it(self, open_dialog, monkeypatch):
        monkeypatch.setattr(QDesktopServices, "openUrl",
                            staticmethod(lambda url: False))
        dialog = open_dialog(rig())
        click(dialog.export_btn)
        click(dialog.open_btn)
        assert "No program could open it" in dialog.note.text()

    @pytest.mark.parametrize("paper", PAPER_PRESETS)
    @pytest.mark.parametrize("portrait", (False, True))
    def test_paper_and_direction(self, open_dialog, tmp_path, paper,
                                 portrait):
        dialog = open_dialog(rig())
        QTest.keyClicks(dialog.paper_combo, paper)
        if portrait:
            QTest.keyClick(dialog.direction_combo, Qt.Key.Key_Down)
        click(dialog.export_btn)
        size = tuple(map(round, PAPER_PRESETS[paper][:2]))
        wide, high = pages_of(tmp_path / "gig_stage_plot.pdf")[0]
        assert (wide, high) == (size[::-1] if portrait else size)

    def test_a_picture(self, open_dialog, tmp_path, made):
        dialog = open_dialog(rig())
        assert not dialog.dpi_combo.isEnabled()
        assert dialog.patch_check.isChecked()
        QTest.keyClick(dialog.format_combo, Qt.Key.Key_Down)
        assert dialog.dpi_combo.isEnabled()
        # A picture has no patch pages, but a PDF after it has.
        assert not dialog.patch_check.isEnabled()
        assert not dialog.patch_check.isChecked()
        QTest.keyClick(dialog.dpi_combo, Qt.Key.Key_Up)
        click(dialog.export_btn)
        image = QImage(str(tmp_path / "gig_stage_plot.png"))
        assert (image.width(), image.height()) == (1754, 1240)
        assert dialog.note.text().endswith(".png, 1 page")
        QTest.keyClick(dialog.format_combo, Qt.Key.Key_Up)
        assert dialog.patch_check.isEnabled()
        assert dialog.patch_check.isChecked()

    def test_the_ticks(self, open_dialog, made, said):
        config = rig(hidden=True, spots={"M": Spot("M", 0, 0)})
        dialog = open_dialog(config)
        click(dialog.export_btn)
        for box in (dialog.patch_check, dialog.hidden_check,
                    dialog.marks_check):
            assert box.isEnabled()
            click(box)
        click(dialog.export_btn)
        assert [(plot.patch_list, plot.include_hidden, plot.show_marks)
                for plot in made] == [(True, False, False),
                                      (False, True, True)]
        assert said == []       # the file is its own

    def test_a_tick_without_anything_to_act_on(self, open_dialog):
        dialog = open_dialog(rig())
        for box in (dialog.hidden_check, dialog.marks_check):
            assert not box.isEnabled() and not box.isChecked()

    def test_a_double_click_exports_once(self, open_dialog, monkeypatch):
        dialog = open_dialog(rig())
        render, times = StagePlotRenderer.render, []

        def slow(plot, *args):
            """The second click comes while the first one works."""
            times.append(1)
            at = dialog.export_btn.rect().center()
            for kind in (QEvent.Type.MouseButtonPress,
                         QEvent.Type.MouseButtonRelease):
                QApplication.postEvent(dialog.export_btn, QMouseEvent(
                    kind, at.toPointF(), dialog.export_btn.mapToGlobal(
                        at).toPointF(), LEFT, LEFT,
                    Qt.KeyboardModifier.NoModifier))
            return render(plot, *args)

        monkeypatch.setattr(StagePlotRenderer, "render", slow)
        click(dialog.export_btn)
        QApplication.processEvents()
        assert len(times) == 1

    def test_a_sign_of_life_meanwhile(self, open_dialog, monkeypatch):
        seen = []
        dialog = open_dialog(rig())
        render = StagePlotRenderer.render

        def look(plot, *args):
            seen.append((dialog.note.text(),
                         QApplication.overrideCursor().shape(),
                         dialog.export_btn.isEnabled()))
            return render(plot, *args)

        monkeypatch.setattr(StagePlotRenderer, "render", look)
        click(dialog.export_btn)
        assert seen == [("Exporting...", Qt.CursorShape.WaitCursor, False)]


    @pytest.mark.parametrize("worked", (True, False))
    def test_what_is_clicked_meanwhile_goes_nowhere(
            self, open_dialog, monkeypatch, said, tmp_path, worked):
        """Cancel closed the window at the end, without a word about the file
        and the title block it had written, and Browse opened under the wait
        cursor."""
        asked = []
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
            lambda *a, **k: (asked.append(1), ("", ""))[1]))
        dialog = open_dialog(rig())
        write(dialog.title_edits["show"], "X")
        render = StagePlotRenderer.render

        def busy(plot, *args):
            for button in (dialog.browse_btn, dialog.cancel_btn):
                at = button.rect().center()
                for kind in (QEvent.Type.MouseButtonPress,
                             QEvent.Type.MouseButtonRelease):
                    QApplication.postEvent(button, QMouseEvent(
                        kind, at.toPointF(), button.mapToGlobal(
                            at).toPointF(), LEFT, LEFT,
                        Qt.KeyboardModifier.NoModifier))
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.postEvent(dialog, QKeyEvent(
                    kind, Qt.Key.Key_Escape,
                    Qt.KeyboardModifier.NoModifier))
            QApplication.postEvent(dialog, QCloseEvent())
            if not worked:
                raise OSError(errno.ENOSPC, "full")
            return render(plot, *args)

        monkeypatch.setattr(StagePlotRenderer, "render", busy)
        click(dialog.export_btn)
        QApplication.processEvents()
        assert dialog.isVisible() and dialog.isEnabled() and asked == []
        assert QApplication.overrideCursor() is None
        assert dialog.config.plot_title.show == ("X" if worked else "")
        assert ("Exported" in dialog.note.text()) == worked
        assert len(said) == (not worked)
        click(dialog.browse_btn)        # it works again
        assert asked == [1]
        click(dialog.cancel_btn)
        assert not dialog.isVisible()


class TestAFileThatIsThere:
    def test_asked_once_about_the_real_name(self, open_dialog, said,
                                            tmp_path):
        old = tmp_path / "old.pdf"
        old.write_bytes(b"old")
        dialog = open_dialog(rig())
        write(dialog.file_edit, "old")
        said.answer = NO
        click(dialog.export_btn)
        (kind, text, buttons), = said
        assert kind == "question" and '"old.pdf"' in text
        assert buttons[-1] == NO        # what Enter answers
        assert old.read_bytes() == b"old"
        assert dialog.config.plot_title == PlotTitle()
        said.answer = YES
        click(dialog.export_btn)
        assert len(said) == 2 and old.read_bytes().startswith(b"%PDF-")
        click(dialog.export_btn)
        assert len(said) == 2           # just written by this window

    def test_one_that_is_not_meant(self, open_dialog, said, tmp_path):
        """"plot.png" is typed, but a PDF is written."""
        (tmp_path / "plot.png").write_bytes(b"old")
        dialog = open_dialog(rig())
        write(dialog.file_edit, "plot.png")
        click(dialog.export_btn)
        assert said == [] and (tmp_path / "plot.pdf").exists()
        assert (tmp_path / "plot.png").read_bytes() == b"old"


class TestWhenItFails:
    @pytest.mark.parametrize("error, words", (
        (PermissionError(errno.EACCES, "Permission denied"), "cannot be"),
        (OSError(errno.ENOSPC, "No space left on device"), "disk is full"),
        (OSError(errno.EIO, "Input/output error"), "Input/output error"),
        (ValueError("odd"), "odd")))
    def test_it_is_said_and_nothing_is_lost(
            self, open_dialog, said, monkeypatch, tmp_path, error, words):
        def refuse(*args, **kwargs):
            raise error

        monkeypatch.setattr("config.models.tempfile.mkstemp", refuse)
        config = rig()
        undo = RigUndo(config)
        dialog = open_dialog(config, undo)
        write(dialog.title_edits["show"], "Example Tour")
        click(dialog.export_btn)
        (kind, text, _buttons), = said
        assert kind == "critical" and words in text
        assert str(tmp_path / "gig_stage_plot.pdf") in text
        assert list(tmp_path.iterdir()) == []
        # The project is as it was, and the typing is still there.
        assert config.plot_title == PlotTitle() and not undo.stack.count()
        assert dialog.title_edits["show"].text() == "Example Tour"
        assert dialog.cancel_btn.text() == "Cancel"
        assert dialog.open_btn.isHidden() and dialog.note.text() == ""
        assert dialog.export_btn.isEnabled()
        assert QApplication.overrideCursor() is None

    def test_a_folder_that_is_not_there(self, open_dialog, said):
        dialog = open_dialog(rig())
        write(dialog.file_edit, "gone/plot")
        click(dialog.export_btn)
        assert "folder does not exist" in said[0][1]


    @pytest.mark.parametrize("name, what", (
        ("n" * 300, "This name is too long."),
        ("ä" * 140, "This name is too long."),
        ("a\0b", "A file cannot have this name."),
        ("a\ud800b", "A file cannot have this name.")))
    @pytest.mark.skipif(os.name == "nt", reason="other limits and reasons")
    def test_a_name_that_is_none(self, open_dialog, said, tmp_path, name,
                                 what):
        dialog = open_dialog(rig())
        dialog.file_edit.setText(name)
        assert os.path.basename(dialog.file()) == f"{name}.pdf"
        click(dialog.export_btn)
        (kind, text, _buttons), = said
        assert kind == "critical" and what in text
        assert os.listdir(tmp_path) == []
        assert dialog.config.plot_title == PlotTitle()

    def test_what_windows_says(self):
        """Of a "?" in the name."""
        assert why_not(OSError(errno.EINVAL, "Invalid argument")) \
            == "A file cannot have this name."
        assert why_not(ValueError("something else")) == "something else"


class TestTheTitleBlock:
    def test_typed_exported_and_in_the_project(self, open_dialog, made):
        config = rig()
        undo = RigUndo(config)
        dialog = open_dialog(config, undo)
        for name, text in FULL._asdict().items():
            write(dialog.title_edits[name], text)
        assert config.plot_title == PlotTitle()     # not before the export
        click(dialog.export_btn)
        assert config.plot_title == FULL
        assert undo.stack.undoText() == "Change title block"
        undo.undo()
        assert config.plot_title == PlotTitle()

    def test_cancel_forgets_it(self, open_dialog):
        config = rig()
        dialog = open_dialog(config)
        write(dialog.title_edits["venue"], "Club Example")
        click(dialog.cancel_btn)
        assert not dialog.isVisible()
        assert config.plot_title == PlotTitle()

    def test_an_export_without_typing_is_no_change(self, open_dialog):
        """Neither spaces nor line ends that a field shows differently."""
        title = PlotTitle(show=" Tour ", notes="a\r\nb\n")
        config = rig(plot_title=title)
        undo = RigUndo(config)
        dialog = open_dialog(config, undo)
        click(dialog.export_btn)
        assert config.plot_title is title and not undo.stack.count()

    def test_close_only_when_nothing_is_lost(self, open_dialog):
        dialog = open_dialog(rig())
        assert dialog.cancel_btn.text() == "Cancel"
        click(dialog.export_btn)
        assert dialog.cancel_btn.text() == "Close"
        write(dialog.title_edits["version"], "2")
        assert dialog.cancel_btn.text() == "Cancel"
        click(dialog.export_btn)
        assert dialog.cancel_btn.text() == "Close"

    def test_enter_in_the_notes_is_a_new_line(self, open_dialog, made):
        dialog = open_dialog(rig())
        notes = dialog.title_edits["notes"]
        write(notes, "one")
        QTest.keyClick(notes, Qt.Key.Key_Return)
        QTest.keyClicks(notes, "two")
        assert made == [] and notes.toPlainText() == "one\ntwo"
        QTest.keyClick(notes, Qt.Key.Key_Tab)
        assert notes.toPlainText() == "one\ntwo"


class TestItRemembers:
    def test_after_an_export(self, open_dialog):
        config = rig(hidden=True, spots={"M": Spot("M", 0, 0)})
        dialog = open_dialog(config)
        QTest.keyClicks(dialog.paper_combo, "A3")
        QTest.keyClick(dialog.direction_combo, Qt.Key.Key_Down)
        for box in (dialog.patch_check, dialog.marks_check):
            click(box)
        write(dialog.title_edits["name"], "A. Example")
        click(dialog.export_btn)
        again = open_dialog(rig(hidden=True, spots={"M": Spot("M", 0, 0)}))
        assert (again.format, again.paper_combo.currentData(),
                again.direction_combo.currentData()) == ("pdf", "A3", True)
        assert [box.isChecked() for box in (
            again.patch_check, again.hidden_check, again.marks_check)] == \
            [False, False, True]
        # That is another project: no name comes along.
        assert set(again._typed().values()) == {""}
        assert not [key for key in app_settings().allKeys()
                    if "Example" in str(app_settings().value(key))]

    def test_a_tick_that_had_nothing_to_act_on(self, open_dialog):
        """An export of a rig without marks or as a picture does not
        forget what is wanted for the next one."""
        dialog = open_dialog(rig(spots={"M": Spot("M", 0, 0)}))
        click(dialog.marks_check)
        click(dialog.export_btn)
        dialog = open_dialog(rig())
        QTest.keyClick(dialog.format_combo, Qt.Key.Key_Down)
        click(dialog.export_btn)
        again = open_dialog(rig(spots={"M": Spot("M", 0, 0)}))
        assert again.format == "png" and again.marks_check.isChecked()
        QTest.keyClick(again.format_combo, Qt.Key.Key_Up)
        assert again.patch_check.isChecked()

    def test_not_after_cancel(self, open_dialog):
        dialog = open_dialog(rig())
        QTest.keyClicks(dialog.paper_combo, "A2")
        click(dialog.cancel_btn)
        assert open_dialog(rig()).paper_combo.currentData() == "A4"

    def test_nonsense_in_the_settings(self, open_dialog):
        for key in ("format", "paper", "dpi", "portrait"):
            app_settings().setValue("stage_plot/" + key, "7x")
        dialog = open_dialog(rig())
        assert (dialog.format, dialog.paper_combo.currentData()) == \
            ("pdf", "A4")


class TestTheWayIn:
    @pytest.fixture
    def tab(self, qapp):
        from gui.tabs.stage_tab import StageTab
        tab = StageTab(rig())
        yield tab
        tab.cleanup()
        tab.deleteLater()

    def test_plot_stage(self, tab, monkeypatch):
        shown = []
        monkeypatch.setattr(QDialog, "exec",
                            lambda dialog: shown.append(dialog) or 0)
        click(tab.plot_stage_btn)
        dialog, = shown
        assert isinstance(dialog, StagePlotDialog)
        assert dialog.config is tab.config
        assert dialog.rig_undo is tab.stage_view.rig_undo

    def test_without_fixtures(self, tab, said):
        tab.config.fixtures.clear()
        click(tab.plot_stage_btn)
        assert said[0][0] == "warning"
