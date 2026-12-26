"""
Audio waveform visualization widget.
Displays waveform envelope as semi-transparent overlay on timeline.
"""

from PyQt6.QtWidgets import QWidget
from PyQt6.QtGui import QPainter, QColor, QPen, QPixmap, QPolygonF
from PyQt6.QtCore import QCoreApplication, Qt, QPointF, QThread, pyqtSignal
from typing import Optional

from audio.audio_file import AudioFile
from audio.waveform_analyzer import WaveformAnalyzer, WaveformData


#: Worker threads whose result is no longer wanted but whose run() has
#: not returned yet. A decode or an analysis cannot be interrupted (run()
#: has no event loop, so QThread.quit() does nothing), and dropping the
#: last reference to a running QThread aborts the process - so a
#: superseded worker is parked here until it has really ended.
_PARKED_THREADS = []


def park_running_thread(thread) -> None:
    """Let go of ``thread`` without blocking on it: a running thread is
    kept alive here until it ends (finished ones are pruned on the next
    call). Its owner must ignore the results it still delivers."""
    _PARKED_THREADS[:] = [t for t in _PARKED_THREADS if t.isRunning()]
    if thread is not None and thread.isRunning():
        _PARKED_THREADS.append(thread)


def wait_parked_threads(timeout_ms: int = 10000) -> None:
    """Let every parked thread end (app shutdown: the list is torn down
    with the interpreter, and a running QThread destroyed then aborts
    the process)."""
    for thread in list(_PARKED_THREADS):
        thread.wait(timeout_ms)
    _PARKED_THREADS[:] = [t for t in _PARKED_THREADS if t.isRunning()]


class AudioLoaderThread(QThread):
    """Background thread for loading audio files"""

    audio_loaded = pyqtSignal(object)  # Emits AudioFile
    error_occurred = pyqtSignal(str)  # Emits error message

    def __init__(self, file_path: str):
        super().__init__()
        self.file_path = file_path

    def run(self):
        """Load audio file in background"""
        try:
            audio_file = AudioFile()
            success = audio_file.load(self.file_path)
            if success:
                self.audio_loaded.emit(audio_file)
            else:
                self.error_occurred.emit(
                    QCoreApplication.translate("AudioWaveformWidget", "Failed to load audio file: {0}").format(
                        self.file_path))
        except Exception as e:
            self.error_occurred.emit(
                QCoreApplication.translate("AudioWaveformWidget", "Audio loading error: {0}").format(e))


class WaveformGeneratorThread(QThread):
    """Background thread for waveform generation"""

    waveform_ready = pyqtSignal(object)  # Emits WaveformData
    error_occurred = pyqtSignal(str)  # Emits error message

    def __init__(self, audio_file: AudioFile, analyzer: WaveformAnalyzer):
        super().__init__()
        self.audio_file = audio_file
        self.analyzer = analyzer

    def run(self):
        """Generate waveform data in background"""
        try:
            waveform_data = self.analyzer.analyze_file(self.audio_file)
            if waveform_data:
                self.waveform_ready.emit(waveform_data)
            else:
                self.error_occurred.emit(
                    QCoreApplication.translate("AudioWaveformWidget", "Failed to generate waveform data"))
        except Exception as e:
            self.error_occurred.emit(
                QCoreApplication.translate("AudioWaveformWidget", "Waveform generation error: {0}").format(e))


class AudioWaveformWidget(QWidget):
    """Widget that displays audio waveform on timeline"""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.waveform_data: Optional[WaveformData] = None
        self.audio_file: Optional[AudioFile] = None
        self.analyzer = WaveformAnalyzer()

        # Display parameters
        self.pixels_per_second = 60  # Base display resolution
        self.zoom_factor = 1.0
        self.scroll_offset = 0  # Horizontal scroll offset in pixels

        # Visual styling
        # (deferred import: the gui package imports timeline_ui)
        from gui.theme_style import token_color
        self.waveform_color = token_color("waveform", 120)  # semi-transparent
        self.background_color = token_color("waveform_bg", 50)  # very subtle

        # Loading state
        self.is_loading = False
        self.load_error: Optional[str] = None

        # Background thread
        self.generator_thread: Optional[WaveformGeneratorThread] = None

        # Set minimum height
        self.setMinimumHeight(80)

    def load_audio_file(self, audio_file: AudioFile):
        """
        Load and analyze an audio file for waveform display

        Args:
            audio_file: Loaded AudioFile object
        """
        if not audio_file.is_loaded():
            self.load_error = QCoreApplication.translate("AudioWaveformWidget", "Audio file not loaded")
            self.update()
            return

        self.audio_file = audio_file
        self.is_loading = True
        self.load_error = None
        self.update()

        # Start background generation. A previous analysis still
        # running is superseded: parked (replacing the only reference
        # to a running QThread would abort the process) and its result
        # ignored.
        park_running_thread(self.generator_thread)
        self.generator_thread = WaveformGeneratorThread(audio_file, self.analyzer)
        self.generator_thread.waveform_ready.connect(self._on_generator_ready)
        self.generator_thread.error_occurred.connect(self._on_generator_error)
        self.generator_thread.start()

    def clear(self) -> None:
        """No audio file any more. An analysis that still runs is parked,
        as for another file."""
        park_running_thread(self.generator_thread)
        self.generator_thread = None
        self.audio_file = self.waveform_data = self.load_error = None
        self.is_loading = False
        self._render_cache = None
        self.update()

    def _from_current_generator(self) -> bool:
        sender = self.sender()
        return sender is not None and sender is self.generator_thread

    def _on_generator_ready(self, waveform_data):
        if self._from_current_generator():
            self.on_waveform_ready(waveform_data)

    def _on_generator_error(self, error_message: str):
        if self._from_current_generator():
            self.on_waveform_error(error_message)

    def on_waveform_ready(self, waveform_data: WaveformData):
        """Handle waveform data ready"""
        self.waveform_data = waveform_data
        self.is_loading = False
        self.update()

    def on_waveform_error(self, error_message: str):
        """Handle waveform generation error"""
        self.load_error = error_message
        self.is_loading = False
        self.update()

    def set_zoom_factor(self, zoom_factor: float):
        """Update zoom level"""
        self.zoom_factor = zoom_factor
        self.update()

    def set_scroll_offset(self, offset: int):
        """Update scroll offset"""
        self.scroll_offset = offset
        self.update()

    def time_to_pixel(self, time_seconds: float) -> int:
        """Convert time to pixel position"""
        return int(time_seconds * self.pixels_per_second * self.zoom_factor)

    def pixel_to_time(self, pixel: int) -> float:
        """Convert pixel position to time"""
        return pixel / (self.pixels_per_second * self.zoom_factor)

    def paintEvent(self, event):
        """Draw the waveform"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        width = self.width()
        height = self.height()

        # Draw subtle background
        painter.fillRect(0, 0, width, height, self.background_color)

        # Handle loading/error states
        if self.is_loading:
            self.draw_loading_state(painter, width, height)
            return

        if self.load_error:
            self.draw_error_state(painter, width, height)
            return

        if not self.waveform_data or not self.audio_file:
            self.draw_no_audio_state(painter, width, height)
            return

        # Draw the waveform from the render cache: the widget spans the
        # FULL song canvas and sits under the playhead overlay, so
        # playback's ~30 FPS strip invalidations repaint slices of it -
        # rebuilding the peak polygon in Python cost ~60 ms per tick on
        # a real project (2026-07-16 lag fix). The polygon renders once
        # per (size, zoom, scroll, data) into a pixmap; ticks just blit
        # the exposed slice.
        key = (width, height, self.zoom_factor, self.scroll_offset,
               id(self.waveform_data))
        cached = getattr(self, "_render_cache", None)
        if cached is None or cached[0] != key:
            pixmap = QPixmap(width, height)
            pixmap.fill(Qt.GlobalColor.transparent)
            cache_painter = QPainter(pixmap)
            cache_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.draw_waveform(cache_painter, width, height)
            cache_painter.end()
            cached = (key, pixmap)
            self._render_cache = cached
        painter.drawPixmap(event.rect(), cached[1], event.rect())

    def draw_waveform(self, painter: QPainter, width: int, height: int):
        """Draw the actual waveform"""
        if not self.waveform_data:
            return

        # Get appropriate peak data for current zoom
        pixels_per_second = self.pixels_per_second * self.zoom_factor
        peaks = self.waveform_data.get_peaks_for_zoom(pixels_per_second)

        if not peaks or len(peaks.min_peaks) == 0:
            return

        # Calculate visible time range
        visible_start_time = self.pixel_to_time(self.scroll_offset)
        visible_end_time = self.pixel_to_time(self.scroll_offset + width)

        # Calculate peak indices for visible range
        samples_per_peak = peaks.resolution
        sample_rate = self.waveform_data.sample_rate

        start_peak_idx = int(visible_start_time * sample_rate / samples_per_peak)
        end_peak_idx = int(visible_end_time * sample_rate / samples_per_peak) + 1

        # Clamp to valid range
        start_peak_idx = max(0, start_peak_idx)
        end_peak_idx = min(len(peaks.min_peaks), end_peak_idx)

        if start_peak_idx >= end_peak_idx:
            return

        # Create polygon for waveform envelope
        top_points = []
        bottom_points = []

        center_y = height / 2
        scale = height / 2.5  # Leave some margin

        for i in range(start_peak_idx, end_peak_idx):
            # Calculate time and x position for this peak
            peak_time = (i * samples_per_peak) / sample_rate
            x = self.time_to_pixel(peak_time) - self.scroll_offset

            # Get peak values
            min_val = peaks.min_peaks[i]
            max_val = peaks.max_peaks[i]

            # Scale to widget coordinates
            top_y = center_y - (max_val * scale)
            bottom_y = center_y - (min_val * scale)

            top_points.append(QPointF(x, top_y))
            bottom_points.append(QPointF(x, bottom_y))

        # Create closed polygon (top line forward, bottom line backward)
        polygon = QPolygonF(top_points + list(reversed(bottom_points)))

        # Draw filled waveform
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.waveform_color)
        painter.drawPolygon(polygon)

        # Draw outline for clarity
        outline_color = QColor(self.waveform_color)
        outline_color.setAlpha(200)
        painter.setPen(QPen(outline_color, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(QPolygonF(top_points))
        painter.drawPolyline(QPolygonF(bottom_points))

    def draw_loading_state(self, painter: QPainter, width: int, height: int):
        """Draw loading indicator"""
        from gui.theme_style import token_color  # deferred (cycle)
        painter.setPen(token_color("waveform_text"))
        painter.drawText(0, 0, width, height, Qt.AlignmentFlag.AlignCenter,
                         QCoreApplication.translate("AudioWaveformWidget", "Generating waveform..."))

    def draw_error_state(self, painter: QPainter, width: int, height: int):
        """Draw error message"""
        from gui.theme_style import token_color  # deferred (cycle)
        painter.setPen(token_color("waveform_error"))
        painter.drawText(0, 0, width, height, Qt.AlignmentFlag.AlignCenter,
                         QCoreApplication.translate("AudioWaveformWidget", "Error: {0}").format(
                             self.load_error))

    def draw_no_audio_state(self, painter: QPainter, width: int, height: int):
        """Draw placeholder when no audio loaded"""
        from gui.theme_style import token_color  # deferred (cycle)
        painter.setPen(token_color("waveform_hint"))
        painter.drawText(0, 0, width, height, Qt.AlignmentFlag.AlignCenter,
                         QCoreApplication.translate("AudioWaveformWidget", "No audio loaded"))

    def cleanup(self):
        """Cleanup resources"""
        # quit() cannot stop run() (no event loop): just let it end
        if self.generator_thread and self.generator_thread.isRunning():
            self.generator_thread.wait()
