"""The notice that somebody else changed the project file, and RELOAD.

It never reloads by itself: a reload stops the show and switches OUTPUT off.
The notice sits in the status bar, where it moves nothing on the tabs: a
FLASH button must not jump away under a finger."""

import logging
import os

from PyQt6.QtCore import QCoreApplication, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QMessageBox, QPushButton, QWidget

from gui.project_watch import ProjectWatch
from gui.typography import mono_font
from gui.widgets.chip import Chip

logger = logging.getLogger(__name__)


class OutsideChangeNotice(QWidget):

    reload_wanted = pyqtSignal()
    dismissed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = Chip(QCoreApplication.translate(
            "OutsideChange", "The project changed on disk"), "warning")
        self.reload_btn = self._button(
            QCoreApplication.translate("OutsideChange", "RELOAD"),
            QCoreApplication.translate(
                "OutsideChange", "Open the changed project. This stops the "
                "show and switches OUTPUT off."))
        self.dismiss_btn = self._button(
            QCoreApplication.translate("OutsideChange", "DISMISS"),
            QCoreApplication.translate(
                "OutsideChange", "Hide this until the file changes again"))
        self.reload_btn.clicked.connect(self.reload_wanted)
        self.dismiss_btn.clicked.connect(self.dismissed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for widget in (self.text, self.reload_btn, self.dismiss_btn):
            layout.addWidget(widget)
        self.hide()

    @staticmethod
    def _button(text: str, tooltip: str) -> QPushButton:
        """Like the buttons of the status chips in the topbar."""
        button = QPushButton(text)
        button.setProperty("role", "output-select")
        button.setProperty("density", "compact")
        button.setFont(mono_font(8))
        button.setFixedHeight(20)
        button.setToolTip(tooltip)
        # Space is PLAY, it must not end up here.
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return button


class OutsideChange:
    """Connects the watch, the notice and the window."""

    def __init__(self, window):
        self._window = window
        self._dismissed = None      # the content that was waved away
        self.watch = ProjectWatch()
        self.notice = OutsideChangeNotice()
        self.notice.reload_wanted.connect(self.reload)
        self.notice.dismissed.connect(self._dismiss)
        # Behind the hint, in front of the version.
        window.statusbar.insertPermanentWidget(1, self.notice)
        self.notice.hide()
        window.destroyed.connect(self.watch.close)

    def tick(self, unsaved: bool) -> None:
        """Every second, and whenever the window looks for unsaved
        changes."""
        path = self._window.config_path
        self.watch.tell(path, unsaved)
        other = self.watch.other_content(path)
        self._show(other is not None and other != self._dismissed)

    def _dismiss(self) -> None:
        self._dismissed = self.watch.other_content(self._window.config_path)
        self._show(False)

    def _show(self, on: bool) -> None:
        if on != self.notice.isHidden():
            return
        # The hint of the tab makes room: both do not fit on a small screen.
        bar, hint = self._window.statusbar, self._window.status_hint
        if on:
            bar.removeWidget(hint)
        else:
            bar.addWidget(hint)
            hint.setVisible(not bar.currentMessage())
        self.notice.setVisible(on)

    # -- reload -----------------------------------------------------------

    def reload(self) -> None:
        window, path = self._window, self._window.config_path
        if not path or not self._may_reload():
            return
        window._pending_config_path = path
        window.progress_manager.start_modal(
            QCoreApplication.translate("OutsideChange", "Reloading Project"),
            QCoreApplication.translate("OutsideChange", "Opening file..."),
            maximum=8)
        # As when opening a project: the dialog is drawn first.
        QTimer.singleShot(100, self._load)

    def _load(self) -> None:
        window, before = self._window, self._window.config
        # The user decided about the unsaved changes. A backup of them would
        # be offered as work to recover.
        worker = window._autosave_worker
        if worker is not None:
            worker.wait()
        window._autosave.clear()
        window._do_load_configuration()
        if window.config is before and window.is_config_dirty():
            # It could not be read, and the work is still here.
            try:
                window._autosave_write_async(window._autosave.backup_path())
            except OSError:
                logger.warning("No backup after a failed reload",
                               exc_info=True)

    def _may_reload(self) -> bool:
        """Ask when a reload costs something: unsaved changes, or a show
        that is running."""
        window, path = self._window, self._window.config_path
        try:
            window._write_tabs_to_config()
        except Exception:
            # Ask with what the config has.
            logger.exception("Could not collect the edits of the tabs")
        unsaved = window.is_config_dirty()
        if not (unsaved or self._show_is_running()):
            return True
        lines = []
        if unsaved:
            lines.append(QCoreApplication.translate(
                "OutsideChange", "\"{0}\" has changes that are not saved. "
                "Reloading loses them.").format(os.path.basename(path)))
        if self._show_is_running():
            lines.append(QCoreApplication.translate(
                "OutsideChange",
                "Reloading stops the show and switches OUTPUT off."))
        buttons = QMessageBox.StandardButton
        box = QMessageBox(window)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(QCoreApplication.translate(
            "OutsideChange", "Reload Project"))
        box.setText("\n\n".join(lines))
        box.setStandardButtons(buttons.Yes | buttons.Cancel)
        box.button(buttons.Yes).setText(QCoreApplication.translate(
            "OutsideChange", "Reload"))
        if unsaved:
            box.addButton(buttons.Save).setText(QCoreApplication.translate(
                "OutsideChange", "Save As..."))
        box.setDefaultButton(buttons.Save if unsaved else buttons.Cancel)
        box.setEscapeButton(buttons.Cancel)
        answer = box.exec()
        if answer == buttons.Save:
            # The own work goes into another file, then this one is opened
            # as it is now, unless it was the one written over.
            return window.save_configuration_as() \
                and window.config_path != path
        return answer == buttons.Yes

    def _show_is_running(self) -> bool:
        window = self._window
        arbiter = getattr(window, "_output_arbiter", None)
        return bool((arbiter is not None and arbiter.running)
                    or getattr(window.shows_tab, "is_playing", False)
                    or window.ltc_chase_armed())
