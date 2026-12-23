# gui/dialogs/render_dialog.py
# Dialog for rendering shows to video files

import os
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                              QComboBox, QPushButton, QFileDialog, QLineEdit,
                              QCheckBox, QGroupBox, QScrollArea, QWidget,
                              QProgressBar, QTextEdit)
from PyQt6.QtCore import QThread, pyqtSignal, QCoreApplication
from PyQt6.QtGui import QFont

from config.models import Configuration
from gui.theme_style import active_tokens
from utils.render.camera_presets import CAMERA_PRESETS


class RenderWorker(QThread):
    """Background thread for rendering a show to video.

    ``render_done`` reports the outcome on every exit path of run(),
    including a renderer that raises. It used to be called ``finished``,
    which shadowed QThread.finished: a crashing render then never
    reported back and the dialog sat in its rendering state forever.
    """
    progress = pyqtSignal(int, int, str)  # current, total, message
    render_done = pyqtSignal(str, bool)  # show_name, success

    def __init__(self, config, show, fixture_definitions, camera_preset,
                 output_path, parent=None):
        super().__init__(parent)
        self.config = config
        self.show = show
        self.fixture_definitions = fixture_definitions
        self.camera_preset = camera_preset
        self.output_path = output_path
        self._renderer = None
        self._cancel_requested = False

    def run(self):
        success = False
        try:
            from utils.render.offline_renderer import OfflineRenderer
            self._renderer = OfflineRenderer(
                config=self.config,
                show=self.show,
                fixture_definitions=self.fixture_definitions,
                camera_preset_name=self.camera_preset,
                output_path=self.output_path,
                progress_callback=lambda cur, tot, msg: self.progress.emit(cur, tot, msg),
            )
            if self._cancel_requested:
                # cancel() arrived before the renderer existed
                self._renderer.cancel()
            success = bool(self._renderer.render())
        except Exception as e:
            self.progress.emit(0, 0, QCoreApplication.translate(
                "RenderDialog", "Render error: {0}").format(e))
        self.render_done.emit(self.show.name, success)

    def cancel(self):
        self._cancel_requested = True
        if self._renderer:
            self._renderer.cancel()


class RenderDialog(QDialog):
    """Dialog for selecting shows and rendering to video."""

    def __init__(self, config: Configuration, fixture_definitions: dict, parent=None):
        super().__init__(parent)
        self.config = config
        self.fixture_definitions = fixture_definitions
        self._worker = None
        self._cancelled = False
        self._queue_camera_preset = None
        self._render_queue = []
        self._current_render_idx = 0

        self.setWindowTitle(QCoreApplication.translate(
            "RenderDialog", "Render Songs to Video"))
        self.setMinimumWidth(550)
        self.setMinimumHeight(500)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        # Show selection
        show_group = QGroupBox(QCoreApplication.translate(
            "RenderDialog", "Songs to Render"))
        show_layout = QVBoxLayout(show_group)

        # Select all / none buttons
        btn_row = QHBoxLayout()
        select_all_btn = QPushButton(QCoreApplication.translate(
            "RenderDialog", "Select All"))
        select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        select_none_btn = QPushButton(QCoreApplication.translate(
            "RenderDialog", "Select None"))
        select_none_btn.clicked.connect(lambda: self._set_all_checked(False))
        # Enter belongs to Render; an auto-default button takes it as soon
        # as it has the focus, and the first one has it on opening.
        select_all_btn.setAutoDefault(False)
        select_none_btn.setAutoDefault(False)
        btn_row.addWidget(select_all_btn)
        btn_row.addWidget(select_none_btn)
        btn_row.addStretch()
        show_layout.addLayout(btn_row)

        # Scrollable show checkboxes
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(200)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout(scroll_widget)
        scroll_layout.setSpacing(4)

        self._show_checkboxes = {}
        for show_name in sorted(self.config.songs.keys()):
            show = self.config.songs[show_name]
            # Only include shows with timeline data and parts
            if show.parts:
                cb = QCheckBox(show_name)
                cb.setChecked(False)
                scroll_layout.addWidget(cb)
                self._show_checkboxes[show_name] = cb

        scroll_layout.addStretch()
        scroll.setWidget(scroll_widget)
        show_layout.addWidget(scroll)
        layout.addWidget(show_group)

        # Camera preset
        cam_row = QHBoxLayout()
        cam_row.addWidget(QLabel(QCoreApplication.translate(
            "RenderDialog", "Camera:")))
        self._camera_combo = QComboBox()
        for name, preset in CAMERA_PRESETS.items():
            self._camera_combo.addItem(f"{name} - {preset['description']}", name)
        self._camera_combo.setCurrentIndex(0)
        cam_row.addWidget(self._camera_combo, stretch=1)
        layout.addLayout(cam_row)

        # Output directory
        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel(QCoreApplication.translate(
            "RenderDialog", "Output:")))
        self._output_dir_edit = QLineEdit()
        self._output_dir_edit.setPlaceholderText(QCoreApplication.translate(
            "RenderDialog", "Select output directory..."))
        # Default to shows directory
        if self.config.shows_directory:
            default_dir = os.path.join(self.config.shows_directory, "renders")
            self._output_dir_edit.setText(default_dir)
        dir_row.addWidget(self._output_dir_edit, stretch=1)
        browse_btn = QPushButton(QCoreApplication.translate(
            "RenderDialog", "Browse..."))
        browse_btn.setAutoDefault(False)
        browse_btn.clicked.connect(self._browse_output)
        dir_row.addWidget(browse_btn)
        layout.addLayout(dir_row)

        # Render / Cancel buttons
        self._render_btn = QPushButton(QCoreApplication.translate(
            "RenderDialog", "Render"))
        # Read once: only ever inside a modal dialog (exec'd), so no
        # theme switch can happen while it is open.
        tokens = active_tokens()
        self._render_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {tokens['success']}; color: {tokens['on_function']}; font-weight: bold;
                border: none; border-radius: 0; padding: 8px 20px; font-size: 14px;
            }}
            QPushButton:hover {{ background-color: {tokens['success_light']}; }}
            QPushButton:disabled {{ background-color: {tokens['border']}; }}
        """)
        self._render_btn.setDefault(True)
        self._render_btn.clicked.connect(self._start_render)

        self._cancel_btn = QPushButton(QCoreApplication.translate(
            "RenderDialog", "Cancel"))
        self._cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {tokens['destructive']}; color: {tokens['on_function']}; font-weight: bold;
                border: none; border-radius: 0; padding: 8px 20px; font-size: 14px;
            }}
            QPushButton:hover {{ background-color: {tokens['destructive_light']}; }}
        """)
        self._cancel_btn.clicked.connect(self._cancel_render)
        self._cancel_btn.setVisible(False)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        btn_layout.addWidget(self._render_btn)
        btn_layout.addWidget(self._cancel_btn)
        layout.addLayout(btn_layout)

        # Progress section
        self._progress_label = QLabel("")
        layout.addWidget(self._progress_label)

        self._progress_bar = QProgressBar()
        self._progress_bar.setVisible(False)
        layout.addWidget(self._progress_bar)

        # Log area
        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setFont(QFont("Consolas", 9))
        self._log.setMaximumHeight(150)
        self._log.setVisible(False)
        layout.addWidget(self._log)

        # Styling
        # The regular surfaces (window, raised fields, border, text) like
        # every other dialog; a modal: no theme switch can happen while
        # it is open, so read once.
        bg, field = tokens['window'], tokens['raised']
        border, text = tokens['border'], tokens['text']
        self.setStyleSheet(f"""
            QDialog {{ background-color: {bg}; }}
            QLabel {{ color: {text}; }}
            QGroupBox {{ color: {text}; font-weight: bold; border: 1px solid {border}; border-radius: 0; margin-top: 10px; padding-top: 15px; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 3px; }}
            QCheckBox {{ color: {text}; }}
            QComboBox, QLineEdit {{ background-color: {field}; color: {text}; border: 1px solid {border}; border-radius: 0; padding: 4px; }}
            QScrollArea {{ border: none; background-color: {field}; }}
            QScrollArea > QWidget > QWidget {{ background-color: {field}; }}
            QProgressBar {{ border: 1px solid {border}; border-radius: 0; background-color: {field}; text-align: center; color: {text}; }}
            QProgressBar::chunk {{ background-color: {tokens['success']}; border-radius: 0; }}
            QTextEdit {{ background-color: {tokens['raised']}; color: {tokens['text_secondary']}; border: 1px solid {border}; border-radius: 0; }}
        """)

    def _set_all_checked(self, checked: bool):
        for cb in self._show_checkboxes.values():
            cb.setChecked(checked)

    def _browse_output(self):
        directory = QFileDialog.getExistingDirectory(self, QCoreApplication.translate(
            "RenderDialog", "Select Output Directory"))
        if directory:
            self._output_dir_edit.setText(directory)

    def _get_selected_shows(self) -> list:
        return [name for name, cb in self._show_checkboxes.items() if cb.isChecked()]

    def _start_render(self):
        selected = self._get_selected_shows()
        if not selected:
            return

        output_dir = self._output_dir_edit.text().strip()
        if not output_dir:
            return

        os.makedirs(output_dir, exist_ok=True)

        camera_preset = self._camera_combo.currentData()

        # Build render queue
        self._render_queue = []
        for show_name in selected:
            show = self.config.songs[show_name]
            output_path = os.path.join(output_dir, f"{show_name}.mp4")
            self._render_queue.append((show, output_path))

        self._current_render_idx = 0
        self._cancelled = False

        # UI state
        self._render_btn.setEnabled(False)
        self._cancel_btn.setVisible(True)
        self._progress_bar.setVisible(True)
        self._log.setVisible(True)
        self._log.clear()

        self._log.append(QCoreApplication.translate(
            "RenderDialog", "Rendering {0} song(s)...").format(
                len(self._render_queue)))

        # Start first render
        self._render_next(camera_preset)

    def _render_next(self, camera_preset: str):
        if self._cancelled:
            self._log.append(QCoreApplication.translate(
                "RenderDialog", "\nRender cancelled."))
            self._progress_label.setText(QCoreApplication.translate(
                "RenderDialog", "Cancelled"))
            self._render_btn.setEnabled(True)
            self._cancel_btn.setVisible(False)
            return
        if self._current_render_idx >= len(self._render_queue):
            # All done
            self._log.append(QCoreApplication.translate(
                "RenderDialog", "\nAll renders complete!"))
            self._render_btn.setEnabled(True)
            self._cancel_btn.setVisible(False)
            self._progress_label.setText(QCoreApplication.translate(
                "RenderDialog", "Done!"))
            return

        show, output_path = self._render_queue[self._current_render_idx]
        total = len(self._render_queue)
        self._progress_label.setText(
            QCoreApplication.translate(
                "RenderDialog", "Rendering {0}/{1}: {2}").format(
                    self._current_render_idx + 1, total, show.name)
        )
        self._log.append(f"\n--- {show.name} ---")

        # Parented to the dialog so Python never owns (and garbage
        # collects) a thread that is still running; each worker deletes
        # itself once its thread has really ended.
        self._worker = RenderWorker(
            self.config, show, self.fixture_definitions,
            camera_preset, output_path, parent=self,
        )
        self._worker.progress.connect(self._on_progress)
        # A bound method, not a lambda: Qt drops a result still queued
        # for a dialog that has since been destroyed.
        self._queue_camera_preset = camera_preset
        self._worker.render_done.connect(self._on_worker_render_done)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.start()

    def _on_progress(self, current: int, total: int, message: str):
        if total > 0:
            self._progress_bar.setMaximum(total)
            self._progress_bar.setValue(current)
        self._log.append(message)
        # Auto-scroll
        scrollbar = self._log.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _on_worker_render_done(self, show_name: str, success: bool):
        self._on_render_finished(show_name, success,
                                 self._queue_camera_preset)

    def _on_render_finished(self, show_name: str, success: bool, camera_preset: str):
        if success:
            self._log.append(QCoreApplication.translate(
                "RenderDialog", "{0}: Render complete!").format(show_name))
        else:
            self._log.append(QCoreApplication.translate(
                "RenderDialog", "{0}: Render FAILED").format(show_name))

        self._current_render_idx += 1
        self._render_next(camera_preset)

    def _cancel_render(self):
        if self._worker:
            self._cancelled = True
            self._worker.cancel()
            self._log.append(QCoreApplication.translate(
                "RenderDialog", "Cancelling..."))
            # Render re-enables once the running worker has reported
            # back (_render_next), so a second render cannot start on
            # top of the one still winding down.
            self._cancel_btn.setVisible(False)

    def _stop_worker(self):
        """Cancel a running render and wait for its thread to end. The
        dialog owns the worker, so closing the dialog while a render
        runs would otherwise destroy a running QThread (a fatal abort)."""
        worker = self._worker
        self._cancelled = True
        try:
            running = worker is not None and worker.isRunning()
        except RuntimeError:            # C++ side already deleted
            running = False
        if running:
            worker.cancel()
            worker.wait()

    def done(self, result):
        """Every close path (Close button, Escape, the window's close
        box) ends here before exec() returns."""
        self._stop_worker()
        super().done(result)

    def closeEvent(self, event):
        self._stop_worker()
        super().closeEvent(event)
