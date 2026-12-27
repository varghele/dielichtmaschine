# gui/tabs/shows_tab.py
# Timeline-based show management tab

import os
import logging
from dataclasses import replace
from typing import Optional

_audio_logger = logging.getLogger("shows.audio")
from PyQt6.QtWidgets import (QVBoxLayout, QHBoxLayout, QComboBox, QPushButton,
                             QLabel, QSlider, QWidget,
                             QSplitter, QMessageBox,
                             QDialog, QButtonGroup, QMenu)
from PyQt6.QtCore import QCoreApplication, Qt, QTimer, QEvent, QPoint, QRect
from PyQt6.QtGui import QShortcut, QKeySequence, QActionGroup
from config.models import (Configuration, Song, TimelineData,
                           retarget_spot)
from utils import user_warnings
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from utils.audio_bundle import (bundle_audio_file, resolve_audio_file,
                                same_audio)
from timeline.song_structure import SongStructure
from timeline.light_lane import LightLane
from utils.fixture_utils import load_fixture_definitions_from_qlc
from timeline_ui import (MasterTimelineContainer, LightLaneWidget, AudioLaneWidget,
                         TimelineGrid)
from timeline_ui.master_timeline_widget import SUBDIVISION_CHOICES
from timeline_ui.light_block_widget import (bar_range_label,
                                            blend_white_channel,
                                            dimmer_segment_label)
from gui.icons import line_icon, shell_icon
from gui.theme_style import active_theme_name
from gui.typography import DisplayLabel, MicroLabel, mono_font
from gui.ui_metrics import TOOLBAR_BTN_WIDTH
from timeline_ui.locking import (LockedControls, clear_locked_note,
                                 flash_locked, say_lanes_dropped,
                                 say_locked_in_menu)
from timeline_ui.selection_manager import SelectionManager
from timeline_ui.selection_overlay import SelectionOverlay
from timeline_ui.effect_clipboard import (clipboard_lane_widget, copy_multiple_effects,
                                          has_clipboard_data)
from gui.progress_manager import get_progress_manager
from gui.widgets.embedded_visualizer import EmbeddedVisualizer
from timeline_ui.riff_browser_widget import RiffBrowserPanel
from .base_tab import BaseTab

# Song audio plays through the app's one pygame player (shared with the
# Structure tab; see audio/simple_audio_player.py).
from audio import simple_audio_player as song_audio

logger = logging.getLogger(__name__)

# Try to import ArtNet components - may not be available
try:
    from utils.artnet import ShowsArtNetController
    ARTNET_AVAILABLE = True
except ImportError:
    ARTNET_AVAILABLE = False

# Try to import TCP components - may not be available
try:
    from utils.tcp import VisualizerTCPServer
    TCP_AVAILABLE = True
except ImportError:
    TCP_AVAILABLE = False

# SWING dropdown steps (percent). 0 = straight grid, 100 = the full
# triplet feel; intermediate steps interpolate the off-beat shift
# linearly (timeline v3 toolbar, screen 06b).
SWING_PERCENT_STEPS = (0, 25, 50, 75, 100)


class TimelineChaseTransport:
    """The SetlistTimecodeRunner's view of the timeline transport
    (docs/ltc-plan.md phase 3): load/play/seek/stop/state over a
    ShowsTab. All calls run on the UI thread (the shell's tick timer).
    Stops go straight to _stop_playback so the runner's own stops can
    never trigger the operator-STOP disarm hook."""

    def __init__(self, tab: "ShowsTab"):
        self._tab = tab

    def load_song(self, name: str) -> None:
        combo = self._tab.show_combo
        index = combo.findData(name)
        if index >= 0 and combo.currentIndex() != index:
            combo.setCurrentIndex(index)   # fires the tab's song load
        elif self._tab.parts_outdated():
            # It would end at its old length, long before its window.
            self._tab._load_show(name)

    def play_at(self, seconds: float) -> None:
        self._tab._seek_to(seconds)
        if not self._tab.is_playing:
            self._tab._start_playback()

    def seek(self, seconds: float) -> None:
        # Timecode runs on while the mixer looks for the position: aim
        # ahead by what that took last time, or every tick seeks again.
        player = self._tab.simple_audio_player
        if self._tab._owns_audio() and player.is_playing():
            seconds += player.start_latency
        self._tab._seek_to(seconds)

    def stop(self) -> None:
        if self._tab.is_playing:
            self._tab._stop_playback()

    def playing_song(self) -> Optional[str]:
        return self._tab.current_song_name if self._tab.is_playing else None

    def position(self) -> float:
        return self._tab._get_current_position()


def _structure_of(song: Song) -> SongStructure:
    """The song's parts with their times, on copies of its own: an edit on
    the Structure tab must not change a structure that is playing."""
    structure = SongStructure()
    structure.load_from_show_parts([replace(part) for part in song.parts])
    return structure


def _lane_state(lanes) -> list:
    """What the timeline edits of these lanes amount to. Blocks are the
    objects both the widgets and the config share, so changes inside a
    block need no copying and the block list counts by identity."""
    return [((lane.name, tuple(lane.fixture_targets), bool(lane.muted),
              bool(lane.solo)), list(lane.light_blocks)) for lane in lanes]


def _same_lanes(state_a: list, state_b: list) -> bool:
    return len(state_a) == len(state_b) and all(
        head_a == head_b and len(blocks_a) == len(blocks_b)
        and all(x is y for x, y in zip(blocks_a, blocks_b))
        for (head_a, blocks_a), (head_b, blocks_b) in zip(state_a, state_b))


class LiveShowTransport:
    """The LIVE tab's view of the timeline transport: the busk surface
    starts/stops the show it busks over and reads where it is. All
    calls run on the UI thread (the Live tab's 500 ms glance timer).

    Unlike TimelineChaseTransport this is the OPERATOR: stop() goes
    through _on_stop_clicked, so it disarms an armed LTC chase exactly
    like the Shows tab's own STOP button."""

    def __init__(self, tab: "ShowsTab"):
        self._tab = tab

    def songs(self):
        """(name, display label) pairs in the Shows combo's order -
        setlist first, extras after the separator."""
        combo = self._tab.show_combo
        result = []
        for i in range(combo.count()):
            name = combo.itemData(i)
            if name:                      # separators carry no data
                result.append((name, combo.itemText(i)))
        return result

    def current(self) -> str:
        return self._tab.current_song_name or ""

    def select(self, name: str) -> None:
        combo = self._tab.show_combo
        index = combo.findData(name)
        if index >= 0 and combo.currentIndex() != index:
            combo.setCurrentIndex(index)   # fires the tab's song load

    def is_playing(self) -> bool:
        return bool(self._tab.is_playing)

    def play(self) -> None:
        if not self._tab.is_playing:
            self._tab._start_playback()

    def stop(self) -> None:
        if self._tab.is_playing:
            self._tab._on_stop_clicked()

    def position(self) -> float:
        return self._tab._get_current_position()

    def duration(self) -> float:
        structure = self._tab.song_structure
        return structure.get_total_duration() if structure else 0.0


class ShowsTab(BaseTab):
    """Timeline-based show management tab.

    Provides a visual timeline interface for managing show structure,
    audio tracks, and light effect lanes with full playback support.
    """

    # Versioned: the right pane gained a third child (block inspector).
    RIGHT_SPLITTER_KEY = "shows/right_splitter_v2"

    def __init__(self, config: Configuration, parent=None):
        """Initialize shows tab.

        Args:
            config: Shared Configuration object
            parent: Parent widget (typically MainWindow)
        """
        # Initialize state before super().__init__
        self.song_structure = None
        self.lane_widgets = []
        self.current_song_name = ""
        self.is_playing = False
        self.playhead_position = 0.0
        self._is_activating = False
        self._config_dirty = True
        # The open song. The tab edits a widget copy of its lanes and
        # audio; the baselines are both sides as of the last load or
        # write (rule: save_to_config and sync_from_config).
        self._loaded_song = None
        self._widget_lanes_baseline = []
        self._config_lanes_baseline = []
        self._lane_audio_baseline = ""
        self._config_audio_baseline = ""
        # A song load must not start inside another one: the inner lanes
        # and the outer lanes would end up in the same timeline.
        self._loading_song = False
        self._queued_song = None

        # Song audio: the shared pygame player once this tab has opened
        # it (lazy, on first play). Only drive it while it is ours
        # (_owns_audio); the Structure tab plays through the same one.
        self.simple_audio_player = None
        self._audio_controls_wired = False
        self._chase_armed = False   # the LTC desk drives the transport

        # ArtNet controller (lazy init)
        self.artnet_controller = None
        self.artnet_enabled = True  # Default to enabled
        self._song_paused = False   # paused, not stopped

        # TCP server for Visualizer (lazy init)
        self.tcp_server = None
        # False until the server actually runs: the flag must reflect
        # reality, or the first VISUALIZER press walks the disable
        # branch as a no-op and the user has to press twice.
        self.tcp_enabled = False

        # Playback timer
        self.playback_timer = QTimer()
        self.playback_timer.setInterval(16)  # ~60 FPS
        self.playback_timer.timeout.connect(self._update_playback)

        # Visual update throttling - reduce UI repaint frequency during playback
        # ArtNet updates happen every frame, but visual playhead updates are throttled
        self._visual_update_counter = 0
        self._visual_update_interval = 2  # Update visuals every 2 frames (~30 FPS)

        # Generation inspector
        self._generation_report = None
        self._inspector_window = None
        # The running autogen worker and the AutogenJob it was launched
        # for (song + config snapshot); see _on_autogenerate.
        self._autogen_worker = None
        self._autogen_job = None

        # Selection manager for multi-select
        self.selection_manager = SelectionManager()

        # Selection state for rubber-band
        self._is_selecting = False
        self._selection_start_global = QPoint()
        self._selection_extend = False
        self._selection_source_timeline = None
        self._selection_overlay = None
        # Tracks which button initiated the marquee. Right-button finalisation
        # shows a context menu with bulk-delete; left-button just selects.
        self._selection_button = Qt.MouseButton.LeftButton
        # For right-button marquee: defer overlay start until drag threshold met,
        # so a plain right-click still falls through to the native context menu.
        self._right_press_pending = False
        self._right_press_pos = QPoint()
        self._right_press_timeline = None
        self._suppress_next_context_menu = False
        self._marquee_drag_threshold_px = 6

        super().__init__(config, parent)

    def setup_ui(self):
        """Set up the timeline-based UI."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        # Top toolbar (a real QWidget so visual tests can grab it)
        self.toolbar_widget = self._create_toolbar()
        main_layout.addWidget(self.toolbar_widget)

        # Master + audio + light lanes share a single horizontal scrollbar
        # and a single column boundary inside TimelineGrid. We still keep
        # references to the lane widgets themselves so signals/methods on
        # them keep working — TimelineGrid just owns their visual layout.
        # compact=True is the timeline v3 look (stage T4): the master row
        # is the 26px PARTS band, the audio row the 44px AUDIO row, and
        # both carry the unified 2px accent playhead (light lanes follow
        # via TimelineGrid). The Structure tab keeps the default look.
        self.master_timeline = MasterTimelineContainer(compact=True)
        self.audio_lane = AudioLaneWidget(compact=True)
        self.timeline_grid = TimelineGrid()
        self.timeline_grid.set_master(self.master_timeline)
        self.timeline_grid.set_audio_lane(self.audio_lane)

        # Right-side embedded 3D preview. While playback is running and
        # the ArtNet controller is wired up, the preview mirrors the show
        # via the local_dmx_callback path (no TCP/ArtNet round-trip).
        # When stopped, it falls back to build mode so the user always
        # sees their fixtures lit. The standalone visualizer subprocess
        # keeps working unchanged for QLC+ interop.
        self.embedded_visualizer = EmbeddedVisualizer(self)
        self.embedded_visualizer.set_pop_out_callback(self._launch_visualizer)
        self.embedded_visualizer.set_config(self.config)
        self.embedded_visualizer.set_preview_mode("build")
        # The 3D pane header carries Pop Out (reference 06); don't offer
        # the same action twice.
        self.embedded_visualizer.set_inner_pop_out_visible(False)

        # Inline riff browser under the visualizer. Reuses the shared
        # RiffLibrary instance from MainWindow so we don't double-load
        # the disk catalog. The global QDockWidget version stays for the
        # Structure tab; gui.py hides it on the Shows tab so the user
        # doesn't see two copies.
        riff_library = self._get_shared_riff_library()
        self.embedded_riff_panel = RiffBrowserPanel(riff_library, self)

        # Pane caption in tracked micro caps (reference right pane header:
        # "3D PREVIEW" + POP-OUT + collapse chevron). The visualizer keeps
        # its own Reset Camera / FPS row; this wrapper adds the header.
        vis_pane = QWidget()
        vis_pane.setObjectName("VisualizerPane")
        vis_layout = QVBoxLayout(vis_pane)
        vis_layout.setContentsMargins(0, 0, 0, 0)
        vis_layout.setSpacing(2)
        vis_layout.addWidget(self._create_pane_header())
        vis_layout.addWidget(self.embedded_visualizer, 1)
        self._vis_pane = vis_pane

        # Read-only inspector for the selected effect block (reference:
        # "EFFECT BLOCK · <name>" under the render).
        self.block_inspector = self._create_block_inspector()

        # Riff browser gets the reference's caption treatment.
        riff_pane = QWidget()
        riff_pane.setObjectName("RiffPane")
        riff_layout = QVBoxLayout(riff_pane)
        riff_layout.setContentsMargins(0, 0, 0, 0)
        riff_layout.setSpacing(2)
        riff_layout.addWidget(self._caption_strip(QCoreApplication.translate(
            "ShowsTab",
            "Riff Library")))
        riff_layout.addWidget(self.embedded_riff_panel, 1)
        self._riff_pane = riff_pane

        # Right pane: visualizer (~16:9 top) + block inspector + riff panel.
        right_splitter = QSplitter(Qt.Orientation.Vertical)
        right_splitter.addWidget(vis_pane)
        right_splitter.addWidget(self.block_inspector)
        right_splitter.addWidget(riff_pane)
        right_splitter.setStretchFactor(0, 0)
        right_splitter.setStretchFactor(1, 0)
        right_splitter.setStretchFactor(2, 1)
        right_splitter.setCollapsible(0, True)
        right_splitter.setCollapsible(1, True)
        right_splitter.setCollapsible(2, True)
        self._right_splitter = right_splitter

        # Outer splitter: timeline (left) | right pane. Collapsible so
        # the user can drag the right pane shut for full timeline width.
        # Sizes persist via QSettings under `shows/main_splitter` and
        # `shows/right_splitter`.
        self._main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._main_splitter.addWidget(self.timeline_grid)
        self._main_splitter.addWidget(right_splitter)
        self._main_splitter.setStretchFactor(0, 1)
        self._main_splitter.setStretchFactor(1, 0)
        self._main_splitter.setCollapsible(0, False)
        self._main_splitter.setCollapsible(1, True)
        self._restore_splitter_states()
        self._main_splitter.splitterMoved.connect(self._save_main_splitter_state)
        right_splitter.splitterMoved.connect(self._save_right_splitter_state)
        main_layout.addWidget(self._main_splitter, 1)

        # Reflect the restored splitter state on the pane-toggle chevron
        # (a previous session may have left the 3D pane collapsed).
        sizes = self._main_splitter.sizes()
        pane_visible = not (len(sizes) == 2 and sum(sizes) > 0 and sizes[1] == 0)
        self.pane_toggle_btn.blockSignals(True)
        self.pane_toggle_btn.setChecked(pane_visible)
        self.pane_toggle_btn.blockSignals(False)

        # Create selection overlay for rubber-band selection (parented to self for proper stacking)
        self._selection_overlay = SelectionOverlay(self)
        self._selection_overlay.hide()

        # Timeline v3 (screen 06b): the transport lives INSIDE the main
        # toolbar row (play/stop + inline BAR readout, built by
        # _create_toolbar). The former separate transport bar row is gone.

        # Footer status line (reference statusbar): one mono line of real
        # timeline state.
        self.status_footer = self._create_status_footer()
        main_layout.addWidget(self.status_footer)

        # Rasterize the line icons for the active theme.
        self._apply_chrome_icons()
        self._update_status_line()
        self._refresh_block_inspector()

    def _create_toolbar(self):
        """Create the single compact toolbar row (timeline v3, screen 06b).

        One row carries the whole chrome, left to right: SONG caption +
        selector, + LANE / AUTOGEN / INSPECTOR actions, the play/stop
        transport with the inline BAR readout, the bordered GRID segment
        group, the SNAP chip and the SWING percentage dropdown, then Save
        and the 3D-pane chevron right-aligned. The position slider (with
        the total-time readout) and the zoom control sit on a slim strip
        directly UNDER the row: the row plus two usable sliders does not
        fit 1280px. Returns a QWidget so visual tests can grab just the
        toolbar.
        """
        toolbar_widget = QWidget()
        toolbar_widget.setObjectName("ShowsToolbar")
        # Paint the themed window background ourselves: a bare QWidget
        # falls back to the platform palette, which shows up as a light
        # strip in golden grabs (and would flash on repaint glitches).
        toolbar_widget.setProperty("role", "tab-page")
        toolbar_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rows = QVBoxLayout(toolbar_widget)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(4)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)
        rows.addLayout(toolbar)

        # Song selection. The combo carries the lane-chip role for the
        # mock's bordered mono chip; the existing rule is QPushButton-only
        # (NEEDED-QSS: a QComboBox[role="lane-chip"] variant), so until
        # that lands the base QComboBox chrome applies - no inline styles.
        toolbar.addWidget(MicroLabel(QCoreApplication.translate("ShowsTab", "Song"), point_size=8))

        self.show_combo = QComboBox()
        # The one item of the row that can give way: at 720p in German the
        # row is full to the pixel with the fonts of Windows.
        self.show_combo.setMinimumWidth(108)
        self.show_combo.setProperty("role", "lane-chip")
        toolbar.addWidget(self.show_combo)

        # Add lane button ("+ LANE" per the 06b mock)
        self.add_lane_btn = QPushButton(QCoreApplication.translate("ShowsTab", "+ LANE"))
        self.add_lane_btn.setProperty("role", "cta-outline")
        self.add_lane_btn.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Add an empty light lane"))
        toolbar.addWidget(self.add_lane_btn)

        # Auto-generate button - the single loud CTA of the toolbar
        # ("AUTOGEN" in the 06b mock, the same label as on the Structure
        # tab): accent-filled display caps, the
        # only accent-filled button in the strip.
        self.autogen_btn = QPushButton(QCoreApplication.translate("ShowsTab", "AUTOGEN"))
        self.autogen_btn.setProperty("role", "cta-accent")
        self.autogen_btn.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Automatically generate the song from audio analysis"))
        toolbar.addWidget(self.autogen_btn)

        # Inspector toggle - a bordered display-caps action so it reads
        # uniform with the other text actions (Save, POP OUT). Checkable:
        # the base :checked rule tints it while the inspector is open.
        self.inspector_btn = QPushButton(QCoreApplication.translate("ShowsTab", "INSPECTOR"))
        self.inspector_btn.setProperty("role", "cta-outline")
        self.inspector_btn.setCheckable(True)
        self.inspector_btn.setEnabled(False)
        self.inspector_btn.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Show how the generator decided (requires an autogenerated song)"))
        toolbar.addWidget(self.inspector_btn)

        # Transport, merged into the toolbar row (timeline v3): compact
        # icon-only play/stop on their function-color fills. Glyphs are
        # line icons, swapped play/pause by state in _apply_chrome_icons.
        # TOOLBAR_BTN_WIDTH keeps the glyphs clear of the ~40px clipping
        # floor (theme puts 14px horizontal padding on QPushButton).
        self.play_btn = QPushButton()
        self.play_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.play_btn.setProperty("role", "success")
        self.play_btn.setToolTip(QCoreApplication.translate("ShowsTab", "Play / Pause"))
        toolbar.addWidget(self.play_btn)

        self.stop_btn = QPushButton()
        self.stop_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.stop_btn.setProperty("role", "destructive")
        self.stop_btn.setToolTip(QCoreApplication.translate("ShowsTab", "Stop and return to start"))
        toolbar.addWidget(self.stop_btn)

        # Time display, inline right of the transport - styled by the
        # `#TimeReadout` rule in the active theme. Reference readout is
        # bar-based: "BAR 28.3 · 01:52.6". The bar position is derived
        # from the SongStructure parts (bars, meter, BPM); with no
        # structure loaded the bar field reads "--.-". The width holds
        # "TAKT 128.4 · 11:52.6"; every pixel more is missing in the grid
        # group at 720p in German. (The 06b mock uses
        # a smaller 11px readout - NEEDED-QSS for a compact variant; the
        # existing rule is reused unchanged so nothing breaks.)
        self.time_label = QLabel(self._format_readout(0.0))
        self.time_label.setObjectName("TimeReadout")
        # Measured, because the digits of Windows are wider than Linux's.
        shown = self.time_label.text()
        self.time_label.setText(
            shown.replace("--.-", "128.4").replace("00:00.0", "11:52.6"))
        self.time_label.ensurePolished()
        self.time_label.setFixedWidth(
            max(220, self.time_label.sizeHint().width()))
        self.time_label.setText(shown)
        toolbar.addWidget(self.time_label)

        # Grid subdivision segments (06b GRID switcher): ONE bordered
        # group with the active cell accent-filled. Same sanctioned
        # pattern as the Stage tab layer bar: role="card" supplies the
        # panel background + 1px border, each cell is a borderless
        # role="segment" chip that fills with accent when checked. Clicks
        # fan out through TimelineGrid to master + audio + every lane.
        toolbar.addWidget(MicroLabel(QCoreApplication.translate("ShowsTab", "Grid"), point_size=8))
        self.grid_group_frame = QWidget()
        self.grid_group_frame.setProperty("role", "card")
        self.grid_group_frame.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True)
        chips = QHBoxLayout(self.grid_group_frame)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(0)
        self.grid_chip_group = QButtonGroup(toolbar_widget)
        self.grid_chip_group.setExclusive(True)
        self.grid_chips = {}
        for label, value in SUBDIVISION_CHOICES:
            chip = QPushButton(label)
            chip.setCheckable(True)
            chip.setProperty("role", "segment")
            chip.setFont(mono_font(8, tracking_em=0.05))
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(QCoreApplication.translate("ShowsTab", "Grid: a line every {0} beat(s)").format(label))
            self.grid_chip_group.addButton(chip)
            self.grid_chips[value] = chip
            chips.addWidget(chip)
        # Default to the on-beat grid (value 1.0), regardless of catalog order.
        self.grid_chips[1.0].setChecked(True)
        toolbar.addWidget(self.grid_group_frame)

        # SNAP chip (reference toolbar, right of the grid switcher). Real
        # state: TimelineGrid.set_snap_to_grid fans out to master + audio +
        # every lane. Checked = accent border + accent text (output-select);
        # the mock's accent-TINTED checked background needs a theme rule
        # (NEEDED-QSS), not an inline style.
        self.snap_chip = QPushButton(QCoreApplication.translate("ShowsTab", "SNAP"))
        self.snap_chip.setCheckable(True)
        self.snap_chip.setChecked(True)
        self.snap_chip.setProperty("role", "output-select")
        self.snap_chip.setFont(mono_font(8, tracking_em=0.05))
        self.snap_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.snap_chip.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Snap block edges to the grid"))
        toolbar.addWidget(self.snap_chip)

        # SWING percentage dropdown ("SWING 0% ▾" in the mock, right of
        # SNAP): 0% keeps the straight grid, 100% is the full triplet
        # feel, and the steps in between interpolate the off-beat shift
        # linearly. lane-chip = the mock's bordered mono chip. The mock's
        # ▾ triangle is not in the brand fonts (tofu on the offscreen
        # platform), so the drop indicator is U+2193, same as the lane
        # header TARGETS chip. The menu opens via popup() (non-blocking)
        # and the chosen amount fans out through TimelineGrid.set_swing.
        # Session state only - like the on/off toggle it replaces, swing
        # is not persisted.
        self.swing_btn = QPushButton(QCoreApplication.translate("ShowsTab", "SWING 0% ↓"))
        self.swing_btn.setProperty("role", "lane-chip")
        self.swing_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.swing_btn.setToolTip(
            QCoreApplication.translate(
                "ShowsTab",
                "Swing the off-beat grid (0% straight, 100% full triplet feel)"))
        self.swing_percent = 0
        self.swing_menu = QMenu(self.swing_btn)
        self._swing_action_group = QActionGroup(self.swing_menu)
        self._swing_action_group.setExclusive(True)
        self.swing_actions = {}
        for percent in SWING_PERCENT_STEPS:
            action = self.swing_menu.addAction(f"{percent}%")
            action.setCheckable(True)
            action.setData(percent)
            self._swing_action_group.addAction(action)
            self.swing_actions[percent] = action
        self.swing_actions[0].setChecked(True)
        toolbar.addWidget(self.swing_btn)

        toolbar.addStretch()

        # LOCK chip (v1.5) - in the slot the SAVE button held until
        # 2026-07-22 (save_to_config runs on every edit via the
        # undo-stack/block_edited fan-in, so manual SAVE was a no-op
        # relic). Checkable, snap_chip treatment; checked = the current
        # song refuses timeline/structure edits everywhere.
        self.lock_chip = QPushButton(QCoreApplication.translate("ShowsTab", "LOCK"))
        self.lock_chip.setCheckable(True)
        self.lock_chip.setProperty("role", "output-select")
        self.lock_chip.setFont(mono_font(8, tracking_em=0.05))
        self.lock_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_chip.setToolTip(
            QCoreApplication.translate(
                "ShowsTab",
                "Lock this song against timeline and structure edits · "
                "playback, export and mute/solo stay live"))
        toolbar.addWidget(self.lock_chip)
        self.song_lock_button = self.lock_chip      # locking.flash_locked
        self.locked_controls = LockedControls(self, self.is_current_song_locked)

        # 3D-pane chevron (right-pane collapse affordance, kept in the
        # always-visible toolbar so a collapsed pane can be re-opened).
        # Icon set in _apply_chrome_icons. Pop-out already lives on the
        # embedded visualizer's own row - not duplicated here.
        self.pane_toggle_btn = QPushButton()
        self.pane_toggle_btn.setCheckable(True)
        self.pane_toggle_btn.setChecked(True)
        self.pane_toggle_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        # Flat icon-only chevron (role="pane-icon", same as the Auto tab and
        # riff-browser collapse chevrons) so the icon-only buttons read as
        # one family; the base :checked accent border would fight an
        # always-checked toggle.
        self.pane_toggle_btn.setProperty("role", "pane-icon")
        self.pane_toggle_btn.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Show or hide the 3D preview pane"))
        toolbar.addWidget(self.pane_toggle_btn)

        # Slim strip directly under the row: the shuttle (position) slider
        # with the total-time readout, plus the zoom control right-aligned.
        # Both sliders keep their attribute names - gui.py and the e2e
        # suite drive them directly.
        sliders = QHBoxLayout()
        sliders.setContentsMargins(0, 0, 0, 0)
        sliders.setSpacing(6)
        rows.addLayout(sliders)

        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setRange(0, 1000)
        self.position_slider.setValue(0)
        sliders.addWidget(self.position_slider, 1)

        # Total time display
        self.total_time_label = QLabel("/ 00:00")
        self.total_time_label.setObjectName("TimeReadoutSecondary")
        sliders.addWidget(self.total_time_label)

        sliders.addSpacing(8)

        # Zoom control
        sliders.addWidget(MicroLabel(QCoreApplication.translate("ShowsTab", "Zoom"), point_size=8))

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(10, 500)  # 0.1x to 5.0x
        self.zoom_slider.setValue(100)  # 1.0x default
        self.zoom_slider.setFixedWidth(120)
        sliders.addWidget(self.zoom_slider)

        self.zoom_label = QLabel("1.0x")
        self.zoom_label.setFont(mono_font(9))
        self.zoom_label.setFixedWidth(40)
        sliders.addWidget(self.zoom_label)

        return toolbar_widget

    # ── Right pane chrome ─────────────────────────────────────────────

    def _caption_strip(self, text: str) -> QWidget:
        """A hairline-bounded micro-caps caption strip (reference: panel
        headers such as "3D PREVIEW" / the riff library caption)."""
        strip = QWidget()
        strip.setProperty("role", "section-caption")
        strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(strip)
        row.setContentsMargins(10, 4, 10, 4)
        row.setSpacing(8)
        row.addWidget(MicroLabel(text, point_size=8))
        row.addStretch()
        return strip

    def _create_pane_header(self) -> QWidget:
        """The reference's "3D PREVIEW" header: caption, POP-OUT, chevron."""
        header = self._caption_strip(QCoreApplication.translate("ShowsTab", "3D Preview"))
        row = header.layout()

        self.pane_popout_btn = QPushButton(QCoreApplication.translate("ShowsTab", "POP OUT"))
        self.pane_popout_btn.setProperty("role", "pane-icon")
        self.pane_popout_btn.setFont(mono_font(8))
        self.pane_popout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pane_popout_btn.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Open the visualizer on a second monitor"))
        row.addWidget(self.pane_popout_btn)

        # Second affordance for the same collapse action the toolbar
        # chevron drives (reference puts one in the pane header).
        self.pane_collapse_btn = QPushButton()
        self.pane_collapse_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        # Flat icon-only chevron (role="pane-icon"), consistent with the
        # toolbar pane-toggle chevron.
        self.pane_collapse_btn.setProperty("role", "pane-icon")
        self.pane_collapse_btn.setToolTip(QCoreApplication.translate(
            "ShowsTab",
            "Collapse the 3D preview pane"))
        row.addWidget(self.pane_collapse_btn)
        return header

    def _stat_tile(self, caption: str, value: str) -> QWidget:
        """Bordered caption-over-value readout cell (theme stat-tile role)."""
        tile = QWidget()
        tile.setProperty("role", "stat-tile")
        tile.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        box = QVBoxLayout(tile)
        box.setContentsMargins(8, 5, 8, 5)
        box.setSpacing(1)
        cap = QLabel(caption)
        cap.setProperty("role", "stat-caption")
        cap.setFont(mono_font(7, tracking_em=0.12))
        val = QLabel(value)
        val.setProperty("role", "stat-value")
        val.setFont(mono_font(10))
        val.setObjectName(f"BlockStat{caption}")
        box.addWidget(cap)
        box.addWidget(val)
        return tile

    def _create_block_inspector(self) -> QWidget:
        """Read-only inspector for the current block selection.

        Timeline v3 (stage T5): under the title + meta line the panel
        carries the mock's field rows for the selected block - RANGE
        (bar span + snap state), DIM (the dimmer effect chain) and COL
        (painted colour swatches with an arrow when the block
        transitions between colours) - then the DIM/COL/MOV/SPC count
        tiles. The reference also shows an OVERLAP row (XFADE / 1 BAR):
        per-block overlap functions do not exist in the data model
        (roadmap v1.7, see docs/archive/timeline-v3-plan.md "Deferred"), so that
        row is deliberately absent - everything here reflects real state.
        """
        panel = QWidget()
        panel.setObjectName("ShowBlockInspector")
        panel.setProperty("role", "inspector")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)

        self.inspector_title = DisplayLabel(QCoreApplication.translate("ShowsTab", "Effect Block"), point_size=11)
        self.inspector_title.setObjectName("ShowBlockInspectorTitle")
        outer.addWidget(self.inspector_title)

        self.inspector_meta = QLabel("")
        self.inspector_meta.setObjectName("ShowBlockInspectorMeta")
        self.inspector_meta.setFont(mono_font(8))
        self.inspector_meta.setTextFormat(Qt.TextFormat.RichText)
        outer.addWidget(self.inspector_meta)

        # Field rows (mock 06b right rail): mono caption left, value
        # right. Captions use the stat-caption treatment so the rows and
        # tiles read as one family.
        self.inspector_rows = QWidget()
        self.inspector_rows.setObjectName("ShowBlockInspectorRows")
        rows = QVBoxLayout(self.inspector_rows)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(3)

        def field_row(caption: str) -> QHBoxLayout:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            cap = QLabel(caption)
            cap.setProperty("role", "stat-caption")
            cap.setFont(mono_font(7, tracking_em=0.12))
            row.addWidget(cap)
            row.addStretch()
            return row

        range_row = field_row(QCoreApplication.translate("ShowsTab", "RANGE"))
        self.inspector_range_value = QLabel("")
        self.inspector_range_value.setObjectName("ShowBlockInspectorRange")
        self.inspector_range_value.setFont(mono_font(8))
        range_row.addWidget(self.inspector_range_value)
        rows.addLayout(range_row)

        dim_row = field_row("DIM")
        self.inspector_dim_value = QLabel("")
        self.inspector_dim_value.setObjectName("ShowBlockInspectorDim")
        self.inspector_dim_value.setFont(mono_font(8))
        dim_row.addWidget(self.inspector_dim_value)
        rows.addLayout(dim_row)

        col_row = field_row("COL")
        col_value = QWidget()
        self._inspector_col_box = QHBoxLayout(col_value)
        self._inspector_col_box.setContentsMargins(0, 0, 0, 0)
        self._inspector_col_box.setSpacing(4)
        self.inspector_col_chips = []
        col_row.addWidget(col_value)
        rows.addLayout(col_row)

        # FADE (v1.7): the block's fades and crossfades, in its own row
        # widget so it takes no space while hidden (shown only when a
        # sublane block has a fade or a crossfade flag).
        self.inspector_fade_row = QWidget()
        self.inspector_fade_row.setObjectName("ShowBlockInspectorFadeRow")
        fade_row = field_row(QCoreApplication.translate("ShowsTab", "FADE"))
        self.inspector_fade_row.setLayout(fade_row)
        self.inspector_fade_value = QLabel("")
        self.inspector_fade_value.setObjectName("ShowBlockInspectorFade")
        self.inspector_fade_value.setFont(mono_font(8))
        fade_row.addWidget(self.inspector_fade_value)
        self.inspector_fade_row.setVisible(False)
        rows.addWidget(self.inspector_fade_row)

        outer.addWidget(self.inspector_rows)

        self.inspector_stats_row = QWidget()
        stats = QHBoxLayout(self.inspector_stats_row)
        stats.setContentsMargins(0, 0, 0, 0)
        stats.setSpacing(5)
        self.inspector_stat_values = {}
        for caption in ("DIM", "COL", "MOV", "SPC"):
            tile = self._stat_tile(caption, "0")
            self.inspector_stat_values[caption] = tile.findChild(
                QLabel, f"BlockStat{caption}")
            stats.addWidget(tile)
        outer.addWidget(self.inspector_stats_row)

        # Dim empty state (dashed hint-box role = the theme's disabled
        # placeholder treatment).
        self.inspector_empty = QLabel(QCoreApplication.translate("ShowsTab", "No block selected"))
        self.inspector_empty.setObjectName("ShowBlockInspectorEmpty")
        self.inspector_empty.setProperty("role", "hint-box")
        self.inspector_empty.setFont(mono_font(8, tracking_em=0.12))
        outer.addWidget(self.inspector_empty)

        outer.addStretch()
        return panel

    def _create_status_footer(self) -> QWidget:
        """The reference's bottom status line, as real timeline state."""
        footer = QWidget()
        footer.setObjectName("ShowsStatusFooter")
        footer.setProperty("role", "tab-page")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(footer)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.status_line = MicroLabel("", point_size=8)
        self.status_line.setObjectName("ShowsStatusLine")
        row.addWidget(self.status_line)
        row.addStretch()
        return footer

    # ── Readouts derived from real state ──────────────────────────────

    @staticmethod
    def _beats_per_bar(signature: str) -> float:
        try:
            numerator, denominator = map(int, signature.split("/"))
            return (numerator * 4) / denominator
        except (ValueError, ZeroDivisionError, AttributeError):
            return 4.0

    def _bar_beat_at(self, position: float):
        """(bar, beat) for a time in seconds, both 1-based, or None.

        Derived from the loaded SongStructure: parts carry num_bars,
        signature, bpm, start_time and duration, so the bar index is the
        count of bars in earlier parts plus the fraction through this
        part. Exact for instant transitions (duration == bars * beats *
        60/bpm); for gradual transitions it linearises within the part,
        which is the same approximation the ruler uses.
        """
        structure = self.song_structure
        if not structure or not structure.parts:
            return None

        bars_before = 0
        for part in structure.parts:
            duration = part.duration or 0.0
            beats_per_bar = self._beats_per_bar(part.signature)
            if duration > 0 and position < part.start_time + duration:
                frac = max(0.0, (position - part.start_time) / duration)
                beats_in = frac * part.num_bars * beats_per_bar
                bar_in_part = int(beats_in // beats_per_bar)
                beat_in_bar = int(beats_in % beats_per_bar) + 1
                return (bars_before + bar_in_part + 1, beat_in_bar)
            bars_before += part.num_bars

        # At or past the end: pin to the final beat of the final bar.
        last = structure.parts[-1]
        return (bars_before, int(self._beats_per_bar(last.signature)))

    def _format_readout(self, position: float) -> str:
        """"BAR 28.3 · 01:52.6" - bar.beat plus tenths-of-a-second time."""
        bar_beat = self._bar_beat_at(position)
        bar = f"{bar_beat[0]}.{bar_beat[1]}" if bar_beat else "--.-"
        minutes = int(position // 60)
        seconds = position % 60
        return QCoreApplication.translate("ShowsTab", "BAR {0}").format(bar) + f" · {minutes:02d}:{seconds:04.1f}"

    def _grid_label(self) -> str:
        labels = {value: label for label, value in SUBDIVISION_CHOICES}
        for value, chip in self.grid_chips.items():
            if chip.isChecked():
                return labels.get(value, "1")
        return "1"

    def _update_status_line(self):
        """"<n> LANES · <n> BLOCKS · GRID 1/4 · ZOOM 1.0x" (+ LOCKED)."""
        if not hasattr(self, "status_line"):
            return
        lanes = len(self.lane_widgets)
        blocks = sum(len(w.lane.light_blocks) for w in self.lane_widgets)
        zoom = self.zoom_slider.value() / 100.0
        # The lock is toggled on the Structure tab's song header (the
        # toolbar row is width-critical at 720p, no room for a chip);
        # here it reads as footer state.
        locked = (" · " + QCoreApplication.translate("ShowsTab", "LOCKED")
                  if self.is_current_song_locked() else "")
        self.status_line.setText(
            QCoreApplication.translate("ShowsTab", "{0} LANES · {1} BLOCKS · GRID {2} · ZOOM {3}X").format(
                lanes, blocks, self._grid_label(), f"{zoom:.1f}")
            + locked
        )

    @staticmethod
    def _colour_chip(color) -> QLabel:
        """A painted 14px colour swatch (an actual pixel fill, not a
        stylesheet, so tests and users see the real QColor)."""
        from PyQt6.QtGui import QPixmap
        chip = QLabel()
        pixmap = QPixmap(14, 14)
        pixmap.fill(color)
        chip.setPixmap(pixmap)
        chip.setFixedSize(14, 14)
        chip.setToolTip(color.name().upper())
        return chip

    def _set_inspector_colours(self, colour_blocks):
        """Rebuild the COL row: one swatch per colour the block moves
        through (consecutive duplicates collapse), an arrow between
        swatches when a transition exists, a "-" when the block has no
        colour content. Capped at 3 swatches + a "+N" overflow tag."""
        while self._inspector_col_box.count():
            item = self._inspector_col_box.takeAt(0)
            child = item.widget()
            if child is not None:
                child.deleteLater()
        self.inspector_col_chips = []

        def tag(text: str) -> QLabel:
            label = QLabel(text)
            label.setFont(mono_font(8))
            return label

        ordered = sorted(colour_blocks,
                         key=lambda b: (b.start_time, b.end_time))
        colours = []
        for colour_block in ordered:
            if colour_block.look in ("rainbow", "picture"):
                continue            # which bring their colours
            rgb = blend_white_channel(
                colour_block.red, colour_block.green, colour_block.blue,
                getattr(colour_block, "white", 0))
            from PyQt6.QtGui import QColor
            qcolor = QColor(*rgb)
            if not colours or colours[-1].rgb() != qcolor.rgb():
                colours.append(qcolor)
            if colour_block.look and colour_block.second_color:
                colours.append(QColor(
                    *(int(v) for v in colour_block.second_color)))

        looks = dict.fromkeys(b.look for b in ordered if b.look)
        if not colours and not looks:
            self._inspector_col_box.addWidget(tag("-"))
            return
        shown = colours[:3]
        for index, qcolor in enumerate(shown):
            if index:
                self._inspector_col_box.addWidget(tag("→"))
            chip = self._colour_chip(qcolor)
            self.inspector_col_chips.append(chip)
            self._inspector_col_box.addWidget(chip)
        overflow = len(colours) - len(shown)
        if overflow > 0:
            self._inspector_col_box.addWidget(tag(f"+{overflow}"))
        if looks:
            from gui.tabs.live_tab import look_label
            self._inspector_col_box.addWidget(tag(" · ".join(
                look_label(look).upper() for look in looks)))

    @staticmethod
    def _fade_summary_text(block) -> str:
        """The inspector's FADE value: "DIM IN 2.0S OUT 1.0S · COL XF"
        over the block's faded or crossfading sublane blocks in timeline
        order; "" when there is none (the row stays hidden)."""
        from utils.sublane_edit import ramp_summary
        parts = []
        for caps, ramp_in, ramp_out, crossfade in ramp_summary(block):
            words = [caps]
            if crossfade:
                words.append(QCoreApplication.translate("ShowsTab", "XF"))
            if ramp_in > 0:
                words.append(QCoreApplication.translate(
                    "ShowsTab", "IN {0}S").format(f"{ramp_in:.1f}"))
            if ramp_out > 0:
                words.append(QCoreApplication.translate(
                    "ShowsTab", "OUT {0}S").format(f"{ramp_out:.1f}"))
            parts.append(" ".join(words))
        return " · ".join(parts)

    def _refresh_block_inspector(self):
        """Mirror the current block selection into the right-pane inspector.

        Blocks enter the selection through the marquee, Ctrl+A or the
        block context menu (SelectionManager is the single source).
        """
        if not hasattr(self, "inspector_title"):
            return
        selected = self.selection_manager.get_selected_blocks()

        if len(selected) != 1:
            self.inspector_stats_row.setVisible(False)
            self.inspector_meta.setVisible(False)
            self.inspector_rows.setVisible(False)
            self.inspector_empty.setVisible(True)
            if selected:
                self.inspector_title.setText(QCoreApplication.translate(
                    "ShowsTab",
                    "Effect Blocks"))
                self.inspector_empty.setText(
                    QCoreApplication.translate("ShowsTab", "{0} BLOCKS SELECTED").format(len(selected)))
            else:
                self.inspector_title.setText(QCoreApplication.translate("ShowsTab", "Effect Block"))
                self.inspector_empty.setText(QCoreApplication.translate(
                    "ShowsTab",
                    "NO BLOCK SELECTED"))
            return

        widget = selected[0]
        block = widget.block
        lane_widget = widget.lane_widget
        name = block.name or block.effect_name or "base"
        self.inspector_title.setText(
            QCoreApplication.translate("ShowsTab", "Effect Block · {0}").format(name))

        lane_name = lane_widget.lane.name if lane_widget else "-"
        color = None
        if lane_widget is not None and hasattr(lane_widget, "group_color"):
            color = lane_widget.group_color()
        # Group colors are data colors: inlining one is the sanctioned
        # widget-local override (same rule as the lane header border).
        lane_html = (f'<span style="color:{color}">{lane_name.upper()}</span>'
                     if color else lane_name.upper())

        duration = block.get_duration()
        self.inspector_meta.setText(f"{lane_html} · {duration:.1f}S")

        # RANGE: the block's bar span (same counting as the T3 block
        # header strip) plus the live snap state.
        bars = bar_range_label(self.song_structure, block.start_time,
                               block.end_time) or "BARS -"
        snap = (QCoreApplication.translate("ShowsTab", "SNAP {0}").format(self._grid_label())
                if self.snap_chip.isChecked() else QCoreApplication.translate(
                    "ShowsTab",
                    "SNAP OFF"))
        self.inspector_range_value.setText(f"{bars} · {snap}")

        # DIM: the dimmer effect chain in timeline order.
        ordered_dimmers = sorted(block.dimmer_blocks,
                                 key=lambda b: (b.start_time, b.end_time))
        chain = " → ".join(
            dimmer_segment_label(d.effect_type, d.effect_speed, d.intensity)
            for d in ordered_dimmers)
        self.inspector_dim_value.setText(chain or "-")

        # COL: painted swatches with transition arrows.
        self._set_inspector_colours(block.colour_blocks)

        # FADE: only when a sublane block has a fade or a crossfade.
        fade_text = self._fade_summary_text(block)
        self.inspector_fade_value.setText(fade_text)
        self.inspector_fade_row.setVisible(bool(fade_text))

        counts = {
            "DIM": len(block.dimmer_blocks),
            "COL": len(block.colour_blocks),
            "MOV": len(block.movement_blocks),
            "SPC": len(block.special_blocks),
        }
        for caption, value in counts.items():
            self.inspector_stat_values[caption].setText(str(value))

        self.inspector_empty.setVisible(False)
        self.inspector_meta.setVisible(True)
        self.inspector_rows.setVisible(True)
        self.inspector_stats_row.setVisible(True)

    # ── Cross-tab movement-target selection (v1.5a click-to-aim) ──────

    def _apply_chrome_icons(self):
        """(Re)rasterize the toolbar/transport line icons.

        The transport glyphs sit on the filled success/destructive
        buttons and use the shared on-function white (same in both
        themes); the pane chevron uses the active theme's secondary
        text color via shell_icon, so this is re-run on StyleChange
        (theme switch) via changeEvent.
        """
        if not hasattr(self, "play_btn") or not hasattr(self, "pane_toggle_btn"):
            return
        from gui.theme_tokens import THEMES
        on_function = THEMES["dark"]["on_function"]  # shared by all themes
        self.play_btn.setIcon(
            line_icon("pause" if self.is_playing else "play", on_function))
        self.stop_btn.setIcon(line_icon("stop", on_function))
        expanded = self.pane_toggle_btn.isChecked()
        self.pane_toggle_btn.setIcon(
            shell_icon("chevron-right" if expanded else "chevron-left",
                       active_theme_name()))
        if hasattr(self, "pane_collapse_btn"):
            self.pane_collapse_btn.setIcon(shell_icon("chevron-right", active_theme_name()))

    def changeEvent(self, event):
        # Theme switches restyle the whole app via app.setStyleSheet,
        # which lands here as a StyleChange - re-ink the themed icons.
        if event.type() == QEvent.Type.StyleChange:
            self._apply_chrome_icons()
        super().changeEvent(event)

    def connect_signals(self):
        """Connect widget signals to handlers."""
        # Toolbar. The song selector's display text is "NN · Name"
        # (setlist numbering), NOT the song key - route through the
        # index signal and read the raw name from itemData.
        self.show_combo.currentIndexChanged.connect(self._on_show_index_changed)
        self.add_lane_btn.clicked.connect(self._add_new_lane)
        self.autogen_btn.clicked.connect(self._on_autogenerate)
        self.inspector_btn.toggled.connect(self._on_inspector_toggled)
        self.zoom_slider.valueChanged.connect(self._on_zoom_changed)
        self.lock_chip.clicked.connect(self._on_lock_chip_clicked)
        self.pane_toggle_btn.toggled.connect(self._on_pane_toggle)

        # Grid chips are the single global GRID control (the master's own
        # combobox was removed): a click fans the subdivision out to master
        # + audio + every lane via TimelineGrid.
        for value, chip in self.grid_chips.items():
            chip.clicked.connect(
                lambda _=False, v=value: self._on_grid_chip_clicked(v))

        # SNAP chip is the single global SNAP control (the master's own snap
        # checkbox was removed): a click fans out via TimelineGrid. Per-lane
        # snap checkboxes stay as individual overrides.
        self.snap_chip.clicked.connect(self._on_snap_chip_clicked)

        # SWING dropdown: one-way push (no master swing control to sync
        # back). The chip opens a non-blocking popup menu; the checked
        # action carries the percent.
        self.swing_btn.clicked.connect(self._show_swing_menu)
        self._swing_action_group.triggered.connect(
            lambda action: self._set_swing_percent(action.data()))

        # Right-pane header affordances.
        self.pane_popout_btn.clicked.connect(lambda: self._launch_visualizer())
        self.pane_collapse_btn.clicked.connect(
            lambda: self.pane_toggle_btn.setChecked(False))

        # Block inspector follows the shared selection state.
        self.selection_manager.selection_changed.connect(
            self._refresh_block_inspector)

        # Playback controls
        self.play_btn.clicked.connect(self._toggle_playback)
        self.stop_btn.clicked.connect(self._on_stop_clicked)
        self.position_slider.sliderPressed.connect(self._on_position_slider_pressed)
        self.position_slider.sliderReleased.connect(self._on_position_slider_released)
        self.position_slider.valueChanged.connect(self._on_position_slider_changed)

        # TimelineGrid is the single source of truth for playhead/zoom/audio
        # signals — its internals route from whichever lane originated the
        # change. No more cross-wiring between separate scroll areas.
        self.timeline_grid.playhead_moved.connect(self._on_playhead_moved)
        self.timeline_grid.zoom_changed.connect(self._on_external_zoom_changed)
        self.timeline_grid.audio_file_changed.connect(self._on_audio_file_loaded)

        # Keyboard shortcuts for selection operations
        self._setup_selection_shortcuts()

    def _populate_show_combo(self, select: str = ""):
        """Fill the SONG selector from ``config.setlist``: songs in
        setlist order as "NN · Name" (2-digit position, matching the
        Structure rail's card titles), then a separator, then any songs
        not in the setlist, unnumbered.

        The display text is NOT the song key anymore - the raw name
        travels as itemData (Qt.ItemDataRole.UserRole). Read the current
        song via ``currentData()``, select one via ``findData()``.
        Signals stay blocked throughout; the caller decides whether to
        load the resulting selection.
        """
        self.show_combo.blockSignals(True)
        self.show_combo.clear()

        setlist = getattr(self.config, "setlist", None)
        listed = []
        seen = set()
        for entry in (setlist.entries if setlist else []):
            if entry.song in self.config.songs and entry.song not in seen:
                listed.append(entry.song)
                seen.add(entry.song)
        for position, name in enumerate(listed, start=1):
            self.show_combo.addItem(f"{position:02d} · {name}", name)

        unlisted = sorted(n for n in self.config.songs if n not in seen)
        if listed and unlisted:
            self.show_combo.insertSeparator(self.show_combo.count())
        for name in unlisted:
            self.show_combo.addItem(name, name)

        # Index 0 is always a real song (the separator only ever sits
        # between the two groups), so falling back there is safe.
        index = self.show_combo.findData(select) if select else -1
        if index < 0 and self.show_combo.count():
            index = 0
        self.show_combo.setCurrentIndex(index)
        self.show_combo.blockSignals(False)

    def update_from_config(self):
        """Rebuild the timeline from the configuration (unsaved edits are
        written to their song first, by _load_show)."""
        # Update show combo (setlist order + numbering); keep the
        # selection by data - the display text carries the position.
        current = self._loaded_song_name() or self.show_combo.currentData()
        self._populate_show_combo(select=current or "")

        # Load current show
        self._load_show(self.show_combo.currentData() or "")
        self._config_dirty = False

    def on_tab_activated(self):
        """Called when tab becomes visible. Only reload if config changed."""
        if self._is_activating:
            return
        try:
            self._is_activating = True
            # A full reload stops the show; one that runs (chased, or
            # started from the LIVE tab) only catches up.
            if self._config_dirty and not self.is_playing:
                self._config_dirty = False
                self.update_from_config()
            else:
                self.sync_from_config()
            # Lock may have been toggled from the Structure tab.
            self._refresh_lock_ui()
        finally:
            self._is_activating = False

    def sync_from_config(self, select: str = ""):
        """Catch up with changes made to the songs outside this tab: the
        one call for everything that writes to them. Pending edits go to
        their song first; then only what really changed is reloaded, so
        an unchanged song keeps its widgets, undo history and playback.

        ``select`` opens that song; without it the open song stays open,
        also under a new name.
        """
        self.save_to_config()
        name = select or self._loaded_song_name() \
            or self.show_combo.currentData() or ""
        # Always refreshed: setlist edits change the numbering.
        self._populate_show_combo(select=name)
        name = self.show_combo.currentData() or ""
        song = self.config.songs.get(name)
        if song is not self._loaded_song:
            self._load_show(name)
        elif song is not None:
            self.current_song_name = name
            timeline = song.timeline_data or TimelineData()
            if not _same_lanes(_lane_state(timeline.lanes),
                               self._config_lanes_baseline):
                self._load_show(name)
                return
            if self.parts_outdated() and not (
                    self.is_playing and self._chase_armed):
                # A chased song plays on in the window it was started in;
                # the chase itself loads the new parts next time.
                self._reload_structure(song)
            if self._audio_changed_outside(timeline.audio_file_path or ""):
                self._load_song_audio(song)
            else:
                self._remember_audio(song)

    def _audio_changed_outside(self, reference: str) -> bool:
        """The song's file is not the one in the audio lane. Judged by the
        file, not by its name: a missing file may be back, and another one
        may have taken the name."""
        path = resolve_audio_file(reference, self.config.audio_bundle_dir()) \
            if reference else None
        if path is None:
            return reference != (self._config_audio_baseline or "")
        loaded = self.audio_lane.audio_file_path
        return path != loaded and not same_audio(path, loaded)

    def parts_outdated(self) -> bool:
        """The open song's parts changed since it was loaded."""
        return self._loaded_song is not None \
            and self.song_structure is not None \
            and self.song_structure.parts != \
            _structure_of(self._loaded_song).parts

    def _loaded_song_name(self) -> str:
        """The open song's current name in the config; "" when no song is
        open or it was deleted or replaced. By identity: names change."""
        return next((name for name, song in self.config.songs.items()
                     if song is self._loaded_song), "")

    def _remember_lanes(self):
        """Lane widgets and config agree now."""
        timeline = self._loaded_song.timeline_data
        self._widget_lanes_baseline = _lane_state(
            widget.lane for widget in self.lane_widgets)
        self._config_lanes_baseline = _lane_state(
            timeline.lanes if timeline else [])

    def _remember_audio(self, song: Song):
        """Audio lane and ``song`` agree now (the lane may be empty
        because the file is missing)."""
        self._lane_audio_baseline = self.audio_lane.audio_file_path
        self._config_audio_baseline = \
            song.timeline_data.audio_file_path if song.timeline_data else ""

    def mark_config_dirty(self):
        """Mark that config has changed externally and needs reload on next activation."""
        self._config_dirty = True

    def update_fixture_groups_only(self):
        """Lightweight update when only fixture groups changed.

        Updates lane group combos without recreating the entire timeline.
        Called by on_groups_changed for better performance.
        """
        fixture_groups = list(self.config.groups.keys())
        for lane_widget in self.lane_widgets:
            lane_widget.update_fixture_groups(fixture_groups)

        # Refresh the embedded visualizer's fixture set so newly-added /
        # removed fixtures appear (or vanish) in the 3D preview too.
        if hasattr(self, "embedded_visualizer") and self.embedded_visualizer:
            self.embedded_visualizer.set_config(self.config)

    def _on_show_index_changed(self, index: int):
        """Combo index -> raw song name (itemData carries the key; the
        display text is the numbered "NN · Name" label)."""
        self._on_show_changed(self.show_combo.itemData(index) or "")

    def _on_show_changed(self, show_name: str):
        """Handle show selection change."""
        self._load_show(show_name)
        # window(), not parent(): the tab widget owns the tabs.
        if hasattr(self.window(), 'on_show_selected'):
            self.window().on_show_selected(self.current_song_name, 'shows')

    def _on_audio_file_loaded(self, file_path: str):
        """Handle audio file loaded.

        Copies the file into the project's audio bundle
        (Configuration.audio_bundle_dir: <config dir>/audiofiles/, the
        same place loading resolves from) and stores the basename in
        the show. shows_directory is deliberately NOT the copy target:
        a project that travelled from another machine carries that
        machine's absolute path, and makedirs on it walks into a
        PermissionError (hit on the Stellwerk gig kit 2026-07-17).
        Any bundle failure falls back to referencing the original
        location with a user warning instead of crashing.
        """
        # What the song stores: the bundled basename, or the original
        # location when the file could not be bundled.
        local_path = stored = file_path

        audiofiles_dir = None
        try:
            audiofiles_dir = self.config.audio_bundle_dir(create=True)
        except OSError as e:
            user_warnings.warn(
                f"Audio bundle folder could not be created; the project "
                f"keeps referencing the original location: {e}",
                category="audio")

        if audiofiles_dir and os.path.exists(file_path):
            try:
                stored = bundle_audio_file(file_path, audiofiles_dir)
                local_path = os.path.join(audiofiles_dir, stored)
                # Update the audio lane to use the local copy
                self.audio_lane.audio_file_path = local_path
                self.audio_lane.file_path_edit.setText(stored)
                self.audio_lane.file_path_edit.setToolTip(local_path)
            except Exception as e:
                user_warnings.warn(f"Audio file could not be copied into the project; the project keeps referencing the original location: {e}", category="audio")

        if self.current_song_name and self.current_song_name in self.config.songs:
            show = self.config.songs[self.current_song_name]
            if show.timeline_data is None:
                show.timeline_data = TimelineData()
            show.timeline_data.audio_file_path = stored
            self._remember_audio(show)
            _audio_logger.info(f"Stored audio reference in show: {stored}")

        # Swap the file in the shared player if this tab is driving it
        # (otherwise the next play claims it with the new file).
        if self.simple_audio_player and \
                self.simple_audio_player.is_owned_by(self):
            try:
                self.simple_audio_player.load(local_path)
            except Exception as e:
                _audio_logger.warning(f"Failed to load audio into the player: {e}", exc_info=True)

    def _load_show(self, show_name: str):
        """Load show into timeline, after writing pending edits to the
        song they were made on. Requested while a load is running, the
        song is opened right after it (the last request wins)."""
        if self._loading_song:
            self._queued_song = show_name
            return
        self.save_to_config()
        self._loading_song = True
        try:
            self._build_song(show_name)
            while self._queued_song is not None:
                show_name, self._queued_song = self._queued_song, None
                self._build_song(show_name)
        finally:
            self._loading_song = False
            self._queued_song = None

    def _build_song(self, show_name: str):
        """Tear the timeline down and build it for ``show_name``. Runs
        only from _load_show and never pumps events: a key press or wheel
        step handled in here would switch songs on a half-built timeline,
        and saving that empties the song (#41, review 2026-12)."""
        # No song owns the widgets until they are all built.
        self._loaded_song = None

        # Stop playback
        self._stop_playback()

        if not show_name or show_name not in self.config.songs:
            self._clear_timeline()
            return

        self.current_song_name = show_name
        show = self.config.songs[show_name]

        # Convert old effects if no timeline data
        if show.timeline_data is None and show.effects:
            self._convert_effects_to_timeline(show)

        self._load_structure(show)

        # Update TCP server with new configuration
        self.refresh_viewer_feed()

        # Clear and rebuild light lanes. The old lane widgets are hidden
        # and detached at once; their deleteLater runs from the event loop
        # after this method, so it cannot hit the half-built layout.
        self._clear_light_lanes()

        self._load_song_audio(show)
        if show.timeline_data:
            # Create lane widgets. Don't pump events inside this loop -
            # any pending deleteLater from _clear_light_lanes above would
            # fire mid-build and corrupt the layout.
            for lane_data in show.timeline_data.lanes:
                runtime_lane = LightLane.from_data_model(lane_data)
                self._add_lane_widget(runtime_lane)

        # Also for a song without a timeline: the output must let go of
        # the previous song's lanes.
        if self.artnet_controller:
            self.artnet_controller.set_light_lanes(
                [widget.lane for widget in self.lane_widgets]
            )
        self._loaded_song = show
        self._remember_lanes()

        # Footer + bar readout now that the structure and lanes are in place.
        self._update_status_line()
        self._update_playhead_display(self.playhead_position)
        self._refresh_lock_ui()

    def _load_structure(self, song: Song):
        """Build the song structure from the song's parts and hand it to
        the timelines and the output."""
        self.song_structure = _structure_of(song)
        self.timeline_grid.set_song_structure(self.song_structure)
        if self.artnet_controller:
            self.artnet_controller.set_song_structure(self.song_structure)

        # Update total time display
        total_duration = self.song_structure.get_total_duration()
        self.total_time_label.setText(f"/ {self._format_time(total_duration)}")

    def _reload_structure(self, song: Song):
        """The parts of the open song changed: new ruler, grid and length.
        Lanes, undo history and playback stay."""
        self._load_structure(song)
        if not self.is_playing and \
                self.playhead_position > self.song_structure.get_total_duration():
            self._seek_to(0.0)
        self._update_status_line()
        self._update_playhead_display(self.playhead_position)
        self._refresh_block_inspector()

    def _load_song_audio(self, song: Song):
        """Point the audio lane at the song's file (empty when it has none
        or the file cannot be found; the song keeps its reference)."""
        audio_filename = song.timeline_data.audio_file_path \
            if song.timeline_data else None
        if audio_filename:
            # Resolve via Configuration.audio_bundle_dir which tries
            # <config_dir>/audiofiles/ first, then falls back to
            # <shows_directory>/audiofiles/ for legacy configs. Same
            # helper the Structure tab uses, so audio resolution is
            # consistent across tabs.
            bundle_dir = self.config.audio_bundle_dir()
            audio_path = resolve_audio_file(audio_filename, bundle_dir)
            # (Success logs at debug; only the not-found case is
            # user-facing, via user_warnings - the v1.4 audit taxonomy.)
            if audio_path:
                _audio_logger.debug("using audio file: %s", audio_path)
                self.audio_lane.load_audio_file(audio_path)
                # Migrate old absolute paths to filename-only on first read.
                basename = os.path.basename(audio_filename)
                if os.path.isabs(audio_filename) and \
                        audio_path == os.path.join(bundle_dir or "",
                                                   basename):
                    song.timeline_data.audio_file_path = basename
            else:
                user_warnings.warn(f"Audio file not found for '{audio_filename}' (looked in {bundle_dir}); the song plays without audio", category="audio")
                self.audio_lane.clear_audio()
        else:
            # No audio for this show, clear it
            self.audio_lane.clear_audio()
        self._remember_audio(song)

    def _clear_timeline(self):
        """Clear all timeline data."""
        self.current_song_name = ""
        self.song_structure = None
        self.total_time_label.setText("/ 00:00")
        self._clear_light_lanes()
        self.master_timeline.timeline_widget.set_song_structure(None)
        self.audio_lane.set_song_structure(None)
        self.audio_lane.clear_audio()
        self._refresh_lock_ui()

    # -- Song lock (v1.5) ---------------------------------------------------
    # Toggled here (the LOCK chip in the SAVE button's old slot) and on
    # the Structure tab's song header; enforced by guarded handlers +
    # disabled edit chrome + the LOCKED footer tag + statusbar flashes.

    def is_current_song_locked(self) -> bool:
        """Public: lane widgets duck-type this through _get_shows_tab."""
        song = self.config.songs.get(self.current_song_name) \
            if self.current_song_name else None
        return bool(song is not None and getattr(song, "locked", False))

    def _on_lock_chip_clicked(self, checked: bool) -> None:
        song = self.config.songs.get(self.current_song_name) \
            if self.current_song_name else None
        if song is None:
            self.lock_chip.setChecked(False)
            return
        song.locked = bool(checked)
        self.mark_config_dirty()
        self._refresh_lock_ui()
        structure_tab = getattr(self.window(), "structure_tab", None)
        if structure_tab is not None and hasattr(structure_tab,
                                                 "refresh_lock_ui"):
            structure_tab.refresh_lock_ui()

    def _refresh_lock_ui(self) -> None:
        """Sync the chip and the cheap-to-disable edit chrome with the
        current song's lock. Handlers stay guarded regardless - this is
        the visible half of the fence, not the fence."""
        locked = self.is_current_song_locked()
        self.lock_chip.setChecked(locked)
        self.lock_chip.setEnabled(bool(self.current_song_name))
        self.add_lane_btn.setEnabled(not locked)
        # A flag, not the button text: the label is translated.
        if not getattr(self, "_autogen_generating", False):
            self.autogen_btn.setEnabled(not locked)
        self.locked_controls.watch(self.add_lane_btn, self.autogen_btn)
        for lane_widget in (self.audio_lane, *self.lane_widgets):
            if hasattr(lane_widget, "set_locked"):
                lane_widget.set_locked(locked)
                self.locked_controls.watch(*lane_widget.lock_controls())
        if not locked:
            clear_locked_note(self)
        self._update_status_line()

    def _clear_light_lanes(self):
        """Remove all light lane widgets.

        Order matters: hide first to avoid the widget receiving paint
        events after we've disconnected its signals and removed it from
        the layout, setParent(None) to detach immediately (deleteLater
        alone is deferred and can leave a phantom widget visible until
        Qt processes the event queue), then deleteLater for the actual
        Python-side cleanup. This pattern fixed a native crash on Windows
        (STATUS_STACK_BUFFER_OVERRUN) where a paint event arriving for a
        deleted-but-still-visible widget tore through PyQt's binding.

        Selection is dropped first: the selected block widgets are children
        of these lanes, and SelectionManager touches every selected block
        when it clears.

        The undo stack is cleared too: its commands hold references to
        these lane widgets, and replaying them against a different song
        (or a torn-down timeline) would corrupt it. The teardown guard
        stops the stack's indexChanged resync from writing the OLD
        song's lanes into the newly selected song (current_song_name
        switches before the lanes do).
        """
        self._tearing_down_lanes = True
        try:
            undo_stack = self._get_undo_stack()
            if undo_stack is not None:
                undo_stack.clear()
        finally:
            self._tearing_down_lanes = False
        self.selection_manager.clear_selection()
        for lane_widget in self.lane_widgets:
            try:
                lane_widget.remove_requested.disconnect()
                lane_widget.zoom_changed.disconnect()
                lane_widget.playhead_moved.disconnect()
                lane_widget.block_edited.disconnect()
            except (TypeError, RuntimeError):
                pass  # Signal already disconnected or widget deleted
            lane_widget.hide()
            self.timeline_grid.remove_light_lane(lane_widget)
            lane_widget.setParent(None)
            lane_widget.deleteLater()
        self.lane_widgets.clear()
        self._update_status_line()

    def _add_lane_widget(self, lane: LightLane, index: int = None):
        """Add a lane widget for the given lane data: at ``index``, or
        below the others. Lane order is a setting: on a channel two lanes
        share, the lower one wins."""
        if index is None or index > len(self.lane_widgets):
            index = len(self.lane_widgets)
        # Get fixture groups from config
        fixture_groups = list(self.config.groups.keys())

        lane_widget = LightLaneWidget(lane, fixture_groups, self, config=self.config)
        lane_widget.set_song_structure(self.song_structure)
        lane_widget.set_zoom_factor(self.zoom_slider.value() / 100.0)
        lane_widget.set_playhead_position(self.playhead_position)

        # Connect signals — TimelineGrid handles horizontal scroll sync, so
        # the per-lane scroll_position_changed wiring is gone. The header
        # "x" routes through the undo stack (_on_lane_remove_requested).
        lane_widget.remove_requested.connect(self._on_lane_remove_requested)
        lane_widget.zoom_changed.connect(self._on_external_zoom_changed)
        lane_widget.playhead_moved.connect(self._on_playhead_moved)
        lane_widget.block_edited.connect(self.save_to_config)  # Auto-save on effect edit

        # Install event filter on timeline widget for rubber-band selection.
        lane_widget.timeline_widget.installEventFilter(self)
        lane_widget.timeline_widget.setMouseTracking(True)

        # Hand the lane's pieces over to the grid; this also re-parents header
        # and stripe and inserts a new aligned row.
        self.timeline_grid.add_light_lane(lane_widget, index)
        self.lane_widgets.insert(index, lane_widget)
        self._update_status_line()

        # Every add path (button, show load, undo-restore) keeps the
        # playback controller's lane list current.
        if self.artnet_controller:
            self.artnet_controller.set_light_lanes(
                [widget.lane for widget in self.lane_widgets]
            )

    def _add_new_lane(self):
        """Add a new empty light lane."""
        if not self.current_song_name:
            QMessageBox.warning(
                self,
                QCoreApplication.translate("ShowsTab", "No Song Selected"),
                QCoreApplication.translate(
                    "ShowsTab",
                    "Select or add a song before adding lanes."),
                QMessageBox.StandardButton.Ok
            )
            return
        if self.is_current_song_locked():
            flash_locked(self)
            return

        # Show status indicator
        progress = get_progress_manager()
        if progress:
            progress.start_status(QCoreApplication.translate("ShowsTab", "Creating lane..."), 0)  # Indeterminate

        # Create new lane with default name (no default targets - user selects them)
        names = {widget.lane.name for widget in self.lane_widgets}
        lane_num = len(self.lane_widgets) + 1
        while f"Lane {lane_num}" in names:
            lane_num += 1

        lane = LightLane(f"Lane {lane_num}")
        self._add_lane_widget(lane)

        # Undoable: pushed already-applied (the widget exists), so the
        # push-time redo is a no-op; Ctrl+Z removes the lane again.
        undo_stack = self._get_undo_stack()
        if undo_stack is not None:
            from timeline_ui.undo_commands import AddLaneCommand
            undo_stack.push(AddLaneCommand(self, lane))

        if progress:
            progress.finish_status()

    def _autogen_running(self) -> bool:
        """A run is in flight: its worker is still running, or its
        result is queued but not handled yet."""
        if getattr(self, "_autogen_job", None) is not None:
            return True
        worker = getattr(self, "_autogen_worker", None)
        return worker is not None and worker.isRunning()

    def _on_autogen_thread_done(self):
        """QThread.finished of the autogen worker: the safety net for a
        run that ended without delivering a result or an error, so the
        button never stays stuck on GENERATING..."""
        if self.sender() is not self._autogen_worker:
            return
        if self._autogen_job is not None:
            self._autogen_job = None
            self._reset_autogen_button()

    def _on_autogenerate(self):
        """Open auto-generation dialog and generate show."""
        if self._autogen_running():
            # One run at a time: replacing the worker reference would
            # let Python destroy a QThread that is still running.
            return
        if not self.current_song_name:
            QMessageBox.warning(self, QCoreApplication.translate("ShowsTab", "No Song Selected"),
                QCoreApplication.translate("ShowsTab", "Select a song first."), QMessageBox.StandardButton.Ok)
            return
        if self.is_current_song_locked():
            flash_locked(self)
            return

        show = self.config.songs.get(self.current_song_name)
        if not show or not show.parts:
            QMessageBox.warning(self, QCoreApplication.translate("ShowsTab", "No Song Structure"),
                QCoreApplication.translate(
                    "ShowsTab",
                    "The song has no parts. Add parts in the Structure tab first."),
                QMessageBox.StandardButton.Ok)
            return

        # Get audio file path
        audio_path = self.audio_lane.get_audio_file_path() if hasattr(self, 'audio_lane') else None
        if not audio_path:
            QMessageBox.warning(self, QCoreApplication.translate("ShowsTab", "No Audio File"),
                QCoreApplication.translate("ShowsTab", "Load an audio file first for analysis."),
                QMessageBox.StandardButton.Ok)
            return

        # Resolve audio path
        import os
        if not os.path.isabs(audio_path):
            shows_dir = self.config.shows_directory or "shows"
            audio_path = os.path.join(shows_dir, "audiofiles", audio_path)

        if not os.path.exists(audio_path):
            QMessageBox.warning(self, QCoreApplication.translate(
                "ShowsTab",
                "Audio File Not Found"),
                QCoreApplication.translate("ShowsTab", "Cannot find audio file:\n{0}").format(audio_path),
                QMessageBox.StandardButton.Ok)
            return

        # Check for fixture groups
        if not self.config.groups:
            QMessageBox.warning(self, QCoreApplication.translate("ShowsTab", "No Fixture Groups"),
                QCoreApplication.translate(
                    "ShowsTab",
                    "Define fixture groups in the Fixtures tab first."),
                QMessageBox.StandardButton.Ok)
            return

        # Open config dialog
        from gui.dialogs.autogen_dialog import (
            AutogenDialog, AutogenJob, AutogenWorker)
        dialog = AutogenDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        autogen_config = dialog.result_config
        key_signature = dialog.result_key_signature
        song_palette = dialog.result_palette

        # Build song structure
        song_structure = SongStructure()
        song_structure.load_from_show_parts(show.parts)

        # Disable button during generation
        self.autogen_btn.setEnabled(False)
        self.autogen_btn.setText(QCoreApplication.translate("ShowsTab", "GENERATING..."))
        self._autogen_generating = True

        # Run in background thread, bound to THIS song: the user may
        # switch songs (or edit the rig) while the worker runs, so the
        # result goes to the launch song and the worker reads a
        # snapshot, never the live config.
        self._autogen_job = AutogenJob(self.config, show)
        self._autogen_worker = AutogenWorker(
            audio_path, song_structure, self._autogen_job.snapshot,
            autogen_config, key_signature, song_palette,
        )
        self._autogen_worker.generated.connect(self._on_autogen_finished)
        self._autogen_worker.error.connect(self._on_autogen_error)
        self._autogen_worker.finished.connect(self._on_autogen_thread_done)
        self._autogen_worker.start()

    def _reset_autogen_button(self):
        """Back from GENERATING... on every exit path of a run."""
        self._autogen_generating = False
        self.autogen_btn.setText(QCoreApplication.translate("ShowsTab", "AUTOGEN"))
        self.autogen_btn.setEnabled(not self.is_current_song_locked())

    def _on_autogen_finished(self, lanes, report=None):
        """Handle generated lanes from background worker. They land on
        the song the run was launched for, which need not be the song
        open now."""
        job, self._autogen_job = self._autogen_job, None
        self._reset_autogen_button()
        song_name = job.song_name(self.config) if job is not None else None
        if song_name is None:
            QMessageBox.information(self, QCoreApplication.translate("ShowsTab", "Autogenerate"),
                QCoreApplication.translate(
                    "ShowsTab",
                    "The song this generation was started for is no longer "
                    "in the project. The result was discarded."),
                QMessageBox.StandardButton.Ok)
            return
        song = job.song
        if getattr(song, "locked", False):
            # A worker started pre-lock finished post-lock: drop it.
            if song_name == self.current_song_name:
                flash_locked(self)
            else:
                say_lanes_dropped(self, song_name)
            return
        is_current = (song_name == self.current_song_name
                      and self.config.songs.get(song_name) is song)

        # Store generation report for inspector (it describes the open
        # song only when the run was for the open song)
        if is_current:
            self._generation_report = report
            self.inspector_btn.setEnabled(report is not None)

        if not lanes:
            QMessageBox.information(self, QCoreApplication.translate("ShowsTab", "Autogenerate"),
                QCoreApplication.translate(
                    "ShowsTab",
                    "No lanes were generated. Check fixture groups and song structure."),
                QMessageBox.StandardButton.Ok)
            return

        # Ask user whether to replace or append
        if is_current:
            generated = QCoreApplication.translate("ShowsTab", 
                "Generated {0} lanes with light blocks.").format(len(lanes))
        else:
            generated = QCoreApplication.translate("ShowsTab", 
                "Generated {0} lanes with light blocks for \"{1}\"."
                ).format(len(lanes), song_name)
        result = QMessageBox.question(
            self, QCoreApplication.translate("ShowsTab", "Autogenerate Complete"),
            generated + "\n\n"
            + QCoreApplication.translate("ShowsTab", "Replace existing lanes or append to them?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.No,      # append: loses nothing
        )

        if result == QMessageBox.StandardButton.Cancel:
            return
        replace = result == QMessageBox.StandardButton.Yes
        job.adopt_new_spots()

        if not is_current:
            # Not on screen: write the song's timeline data directly
            # (the timeline builds its lanes from it when it is opened).
            if song.timeline_data is None:
                song.timeline_data = TimelineData()
            new_lanes = []
            for lane_data in lanes:
                lane = LightLane(lane_data.name)
                lane.fixture_targets = lane_data.fixture_targets
                lane.light_blocks = lane_data.light_blocks
                new_lanes.append(lane.to_data_model())
            if replace:
                song.timeline_data.lanes = new_lanes
            else:
                song.timeline_data.lanes.extend(new_lanes)
            QMessageBox.information(self, QCoreApplication.translate("ShowsTab", "Autogenerate"),
                QCoreApplication.translate("ShowsTab", "Successfully generated {0} lanes for \"{1}\".").format(
                    len(lanes), song_name),
                QMessageBox.StandardButton.Ok)
            return

        if replace:
            # Replace: remove all existing lanes
            for widget in list(self.lane_widgets):
                self._remove_lane_widget(widget)

        # Add generated lanes
        for lane_data in lanes:
            lane = LightLane(lane_data.name)
            lane.fixture_targets = lane_data.fixture_targets
            lane.light_blocks = lane_data.light_blocks
            self._add_lane_widget(lane)

        if replace:
            # The undo history belongs to the lanes that are gone.
            undo_stack = self._get_undo_stack()
            if undo_stack is not None:
                undo_stack.clear()

        # Update ArtNet controller
        if self.artnet_controller:
            self.artnet_controller.set_light_lanes(
                [widget.lane for widget in self.lane_widgets]
            )

        # Save to config
        self.save_to_config()

        QMessageBox.information(self, QCoreApplication.translate("ShowsTab", "Autogenerate"),
            QCoreApplication.translate("ShowsTab", "Successfully generated {0} lanes.").format(len(lanes)),
            QMessageBox.StandardButton.Ok)

    def _on_autogen_error(self, error_msg):
        """Handle auto-generation error."""
        self._autogen_job = None
        self._reset_autogen_button()
        QMessageBox.critical(self, QCoreApplication.translate("ShowsTab", "Autogenerate Error"),
            QCoreApplication.translate("ShowsTab", "Generation failed:\n{0}").format(error_msg),
            QMessageBox.StandardButton.Ok)

    def _on_inspector_toggled(self, checked):
        """Toggle the generation inspector window."""
        if checked and self._generation_report:
            from gui.dialogs.generation_inspector import GenerationInspector
            audio_path = self.audio_lane.get_audio_file_path() if hasattr(self, 'audio_lane') else ""
            if audio_path and not os.path.isabs(audio_path):
                shows_dir = self.config.shows_directory or "shows"
                audio_path = os.path.join(shows_dir, "audiofiles", audio_path)
            self._inspector_window = GenerationInspector(
                self._generation_report, audio_path=audio_path or "", parent=self
            )
            self._inspector_window.destroyed.connect(
                lambda: self.inspector_btn.setChecked(False)
            )
            self._inspector_window.show()
        elif self._inspector_window:
            self._inspector_window.close()
            self._inspector_window = None

    def _on_lane_remove_requested(self, lane_widget: LightLaneWidget):
        """The lane header's "x": remove through the undo stack so
        Ctrl+Z brings the lane (and every block on it) back."""
        if self.is_current_song_locked():
            flash_locked(self)
            return
        undo_stack = self._get_undo_stack()
        if undo_stack is not None:
            from timeline_ui.undo_commands import RemoveLaneCommand
            undo_stack.push(RemoveLaneCommand(self, lane_widget))
        else:
            self._remove_lane_widget(lane_widget)

    def _get_undo_stack(self):
        """The MainWindow's shared undo stack, or None standalone."""
        widget = self.parent()
        while widget is not None:
            if hasattr(widget, "get_undo_stack"):
                return widget.get_undo_stack()
            widget = widget.parent()
        return None

    def _remove_lane_widget(self, lane_widget: LightLaneWidget):
        """Remove a lane widget."""
        if lane_widget in self.lane_widgets:
            # Drop this lane's blocks from the shared selection before the
            # widgets go away (the inspector reads them back).
            for block in lane_widget.get_all_block_widgets():
                self.selection_manager.remove_block(block)
            lane_widget.remove_requested.disconnect()
            lane_widget.zoom_changed.disconnect()
            lane_widget.playhead_moved.disconnect()
            lane_widget.block_edited.disconnect()
            self.timeline_grid.remove_light_lane(lane_widget)
            self.lane_widgets.remove(lane_widget)
            lane_widget.deleteLater()
            self._update_status_line()
            self._refresh_block_inspector()

            # Update ArtNet controller with the updated lane list
            if self.artnet_controller:
                self.artnet_controller.set_light_lanes(
                    [widget.lane for widget in self.lane_widgets]
                )

    def _convert_effects_to_timeline(self, show: Song):
        """Give a legacy effects-only song a timeline before it opens.

        Goes through the shared best-effort converter
        (utils/legacy_show_converter.py, also behind
        demos/convert_legacy_show.py); the song's legacy ``effects`` stay
        untouched. The tab's own conversion used to build blocks with
        constructor arguments the models no longer take, so opening such
        a song raised a TypeError."""
        from utils.legacy_show_converter import convert_show_in_place
        convert_show_in_place(show)

    def on_undo_stack_changed(self):
        """Called by MainWindow after every undo-stack index change
        (push, undo, redo): prune the selection of block widgets that
        an undo removed, resync the config timeline data (undo/redo
        mutate the runtime lanes directly and would otherwise drift
        from config.songs until the next edit), and refresh chrome."""
        if getattr(self, "_tearing_down_lanes", False):
            return   # song switch: stale lanes must not resync
        live = set()
        for lane_widget in self.lane_widgets:
            live.update(id(w) for w in lane_widget.get_all_block_widgets())
        for block_widget in list(
                self.selection_manager.get_selected_blocks()):
            if id(block_widget) not in live:
                self.selection_manager.remove_block(block_widget)
        self.save_to_config()
        self._update_status_line()
        self._refresh_block_inspector()

    def retarget_spot(self, old_name: str, new_name: str):
        """Blocks that are not written to the song yet follow a renamed
        mark too (the written ones are the config's own objects)."""
        with TIMELINE_EDIT_LOCK:
            for widget in self.lane_widgets:
                retarget_spot(widget.lane.light_blocks, old_name, new_name)

    def save_to_config(self):
        """Write this tab's edits to the open song.

        Writes only what was changed HERE since the last load or write.
        The Structure tab, imports and tools write to the same song, and
        an unconditional write-back would undo their work. The song is the
        object that was loaded, whatever it is called by now; once it is
        deleted or replaced there is nothing to write to.
        """
        show = self._loaded_song
        if show is None or not self._loaded_song_name():
            return
        audio_path = self.audio_lane.audio_file_path
        audio_changed = audio_path != self._lane_audio_baseline
        lanes_changed = not _same_lanes(
            _lane_state(widget.lane for widget in self.lane_widgets),
            self._widget_lanes_baseline)
        if not audio_changed and not lanes_changed:
            return

        if show.timeline_data is None:
            show.timeline_data = TimelineData()
        if audio_changed:
            # A picked file that is still decoding (_on_audio_file_loaded
            # bundles it afterwards), or an emptied lane.
            show.timeline_data.audio_file_path = audio_path
            self._remember_audio(show)
        if lanes_changed:
            show.timeline_data.lanes = [
                widget.lane.to_data_model() for widget in self.lane_widgets]
            self._remember_lanes()

    # === Zoom Synchronization (horizontal scroll is owned by TimelineGrid) ===

    def _on_zoom_changed(self, value: int):
        """Handle zoom slider change."""
        zoom_factor = value / 100.0
        self.zoom_label.setText(f"{zoom_factor:.1f}x")
        self._apply_zoom(zoom_factor)

    def _on_external_zoom_changed(self, zoom_factor: float):
        """Handle zoom change from a timeline widget."""
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(int(zoom_factor * 100))
        self.zoom_slider.blockSignals(False)
        self.zoom_label.setText(f"{zoom_factor:.1f}x")
        self._apply_zoom(zoom_factor)

    def _apply_zoom(self, zoom_factor: float):
        """Apply zoom factor to all timeline widgets."""
        self.master_timeline.set_zoom_factor(zoom_factor)
        self.audio_lane.set_zoom_factor(zoom_factor)
        for lane in self.lane_widgets:
            lane.set_zoom_factor(zoom_factor)
        self._update_status_line()

    # === Grid Subdivision Chips ===

    def _on_grid_chip_clicked(self, value: float):
        """Toolbar chip -> TimelineGrid (fans out to master + audio +
        every lane; the master's grid drawing follows)."""
        self.timeline_grid.set_grid_subdivision(value)
        self._update_status_line()
        # The inspector RANGE row echoes the snap resolution.
        self._refresh_block_inspector()

    def _on_snap_chip_clicked(self, checked: bool):
        """Toolbar SNAP chip -> TimelineGrid (master + audio + lanes)."""
        self.timeline_grid.set_snap_to_grid(checked)
        # The inspector RANGE row echoes the snap state.
        self._refresh_block_inspector()

    def _show_swing_menu(self):
        """Open the SWING percentage menu under the chip (non-blocking)."""
        self.swing_menu.popup(
            self.swing_btn.mapToGlobal(self.swing_btn.rect().bottomLeft()))

    def _set_swing_percent(self, percent: int):
        """SWING dropdown -> TimelineGrid (master + audio + lanes).

        0 keeps the straight grid, 100 is the full triplet feel, and the
        off-beat shift interpolates linearly in between. Session state
        only, matching the on/off toggle this replaced (swing was never
        persisted to QSettings or the config)."""
        percent = int(percent)
        self.swing_percent = percent
        self.swing_btn.setText(QCoreApplication.translate("ShowsTab", "SWING {0}% ↓").format(percent))
        action = self.swing_actions.get(percent)
        if action is not None and not action.isChecked():
            action.setChecked(True)
        self.timeline_grid.set_swing(percent / 100.0)

    def refresh_sublane_labels_setting(self):
        """Repaint the lane timelines after the hidden
        ``timeline/show_sublane_labels`` deep setting is toggled from the
        Settings menu. Only light-lane timelines draw the canvas sub-lane
        purpose labels, so only those need invalidating."""
        for lane_widget in self.lane_widgets:
            tw = getattr(lane_widget, "timeline_widget", None)
            if tw is not None:
                tw.update()

    # === 3D Preview Pane Toggle ===

    def _on_pane_toggle(self, visible: bool):
        """Collapse or restore the right 3D+riff pane (4a pane chevron).

        Collapsing remembers the current sizes; restoring uses them (or
        the default split when there is nothing sensible to restore).
        """
        sizes = self._main_splitter.sizes()
        if visible:
            saved = getattr(self, "_saved_right_pane_sizes", None)
            if not saved or len(saved) != 2 or saved[1] <= 0:
                saved = [1000, 520]
            self._main_splitter.setSizes(saved)
        else:
            if len(sizes) == 2 and sizes[1] > 0:
                self._saved_right_pane_sizes = sizes
            self._main_splitter.setSizes([max(1, sum(sizes)), 0])
        self._save_main_splitter_state()
        self._apply_chrome_icons()

    # === Playhead and Playback ===

    def _on_playhead_moved(self, position: float):
        """Handle playhead position change from timeline click."""
        self.playhead_position = position
        self._update_playhead_display(position)

        # Update all timelines
        self.master_timeline.set_playhead_position(position)
        self.audio_lane.set_playhead_position(position)
        for lane in self.lane_widgets:
            lane.set_playhead_position(position)

    def _update_playhead_display(self, position: float):
        """Update time display and position slider."""
        self.time_label.setText(self._format_readout(position))

        if self.song_structure:
            total = self.song_structure.get_total_duration()
            if total > 0:
                slider_pos = int((position / total) * 1000)
                self.position_slider.blockSignals(True)
                self.position_slider.setValue(slider_pos)
                self.position_slider.blockSignals(False)

    def _format_time(self, seconds: float) -> str:
        """Format time as MM:SS.ss"""
        minutes = int(seconds // 60)
        secs = seconds % 60
        return f"{minutes:02d}:{secs:05.2f}"

    def _on_position_slider_pressed(self):
        """Handle position slider press - pause updates during drag."""
        self._slider_dragging = True

    def _on_position_slider_released(self):
        """Handle position slider release - seek to position."""
        self._slider_dragging = False
        if self.song_structure:
            total = self.song_structure.get_total_duration()
            position = (self.position_slider.value() / 1000.0) * total
            self._seek_to(position)

    def _on_position_slider_changed(self, value: int):
        """Handle position slider value change during drag."""
        if hasattr(self, '_slider_dragging') and self._slider_dragging:
            if self.song_structure:
                total = self.song_structure.get_total_duration()
                position = (value / 1000.0) * total
                self.time_label.setText(self._format_readout(position))

    # -- LTC chase transport (docs/ltc-plan.md phase 3) --------------------

    def chase_transport(self):
        """The SetlistTimecodeRunner's transport adapter over this tab.
        Programmatic control only - it bypasses the operator's STOP
        hook, so a window exit never disarms the chase."""
        return TimelineChaseTransport(self)

    def live_transport(self):
        """The LIVE tab's show-transport adapter over this tab (the
        busk surface starts/stops the show it busks over and shows
        where it is). OPERATOR semantics, unlike chase_transport:
        stop() goes through the STOP hook, so it also disarms an armed
        chase - from the busk surface the human is always the master."""
        return LiveShowTransport(self)

    def set_chase_armed(self, armed: bool, disarm=None) -> None:
        """While the LTC chase is armed the desk is the master: Play is
        disabled and the STOP button becomes the one escape hatch - it
        DISARMS (via the shell's ``disarm`` callback) before stopping."""
        self._chase_armed = armed
        self._chase_disarm = disarm if armed else None
        self.play_btn.setEnabled(not armed)
        self.play_btn.setToolTip(
            QCoreApplication.translate(
                "ShowsTab",
                "Transport follows the incoming timecode (chase armed)")
            if armed else QCoreApplication.translate("ShowsTab", "Play / Pause"))

    def _on_stop_clicked(self):
        """The operator's STOP: disarm an armed chase first, then stop.
        Programmatic stops (the chase runner's own window-exit stop)
        call _stop_playback directly and never land here."""
        disarm = getattr(self, "_chase_disarm", None)
        if disarm is not None:
            self._chase_disarm = None
            disarm()
        self._stop_playback()

    def _toggle_playback(self):
        """Toggle play/pause."""
        if self.is_playing:
            self._pause_playback()
        else:
            self._start_playback()

    def _start_playback(self):
        """Start playback."""
        if not self.song_structure:
            return

        self.is_playing = True
        self._song_paused = False
        self._apply_chrome_icons()  # play glyph -> pause glyph

        # Reset visual update counter for consistent timing
        self._visual_update_counter = 0

        # Initialize audio if available
        audio_path = self.audio_lane.get_audio_file_path()
        if audio_path:
            self._init_audio_engine()
            player = self.simple_audio_player
            if player:
                try:
                    # Take the shared player over (loads this song's
                    # file if another tab or song left a different one)
                    # and carry this lane's volume + mute across.
                    if player.claim(self, audio_path):
                        player.set_volume(
                            self.audio_lane.volume_slider.value() / 100.0)
                        player.set_muted(
                            self.audio_lane.mute_button.isChecked())
                        player.play(self.playhead_position)
                except Exception as e:
                    _audio_logger.warning(f"Audio playback failed: {e}", exc_info=True)

        # Initialize and start ArtNet if enabled
        if ARTNET_AVAILABLE and self.artnet_enabled:
            self._send_song_to_output()

        # Switch the embedded preview to live so the show drives it via
        # local_dmx_callback. If ArtNet is off the callback never fires
        # and the preview stays on whatever was last shown.
        if hasattr(self, "embedded_visualizer") and self.embedded_visualizer:
            self.embedded_visualizer.set_preview_mode("live")

        self.playback_timer.start()

    def _send_song_to_output(self):
        """Switch the output on with the playing song in it, from the
        current position."""
        self._ready_artnet_controller()
        # The exclusive playback slot is contended at PLAY time
        # (timeline XOR auto); a refusal keeps the audio transport
        # running, only DMX stays with Auto.
        if self.artnet_controller and not \
                self.artnet_controller.join_playback(self.playhead_position):
            self.show_error(
                QCoreApplication.translate("ShowsTab", "DMX output busy"),
                QCoreApplication.translate(
                    "ShowsTab",
                    "Auto mode holds the DMX output. Stop Auto mode to send "
                    "this song to the rig - playback continues without DMX."),
            )

    def _pause_playback(self):
        """Pause playback."""
        self._song_paused |= self.is_playing
        self.is_playing = False
        self._apply_chrome_icons()  # pause glyph -> play glyph
        self.playback_timer.stop()

        if self._owns_audio():
            self.simple_audio_player.pause()

        # Pause ArtNet output
        if self.artnet_controller:
            self.artnet_controller.pause_playback()

    def _stop_playback(self):
        """Stop playback and reset position."""
        self.is_playing = False
        self._song_paused = False
        self._apply_chrome_icons()  # pause glyph -> play glyph
        self.playback_timer.stop()

        if self._owns_audio():
            self.simple_audio_player.stop()

        # Stop ArtNet output
        if self.artnet_controller:
            self.artnet_controller.stop_playback()

        # Drop the embedded preview back to build mode so every fixture
        # is visible again instead of frozen on the last live DMX frame.
        if hasattr(self, "embedded_visualizer") and self.embedded_visualizer:
            self.embedded_visualizer.set_preview_mode("build")

        self._seek_to(0.0)

    def _seek_to(self, position: float):
        """Seek to a specific position."""
        self.playhead_position = position
        self._on_playhead_moved(position)

        if self._owns_audio():
            self.simple_audio_player.seek(position)

    def _get_current_position(self) -> float:
        """Get current playback position (sample-accurate if audio available).

        Used by ArtNet controller to get fresh position on each DMX update.
        A player that is not playing (the song has no audio, or its file
        did not open) has no say: the playhead is the clock then, as in
        _update_playback.

        Returns:
            Current position in seconds
        """
        if self.is_playing and self._owns_audio() \
                and self.simple_audio_player.is_playing():
            return self.simple_audio_player.get_current_position()
        return self.playhead_position

    def _update_playback(self):
        """Called by timer during playback to update position."""
        if not self.is_playing or not self.song_structure:
            return

        # Get position from audio if available, otherwise use timer
        if self._owns_audio() and self.simple_audio_player.is_playing():
            position = self.simple_audio_player.get_current_position()
        else:
            # Fallback: increment by timer interval
            position = self.playhead_position + 0.016  # 16ms

        total = self.song_structure.get_total_duration()
        if position >= total:
            self._stop_playback()
            return

        self.playhead_position = position

        # Update ArtNet controller position FIRST (high priority, every frame)
        if self.artnet_controller:
            self.artnet_controller.update_position(position)

        # Throttle visual updates to reduce UI repaint overhead
        self._visual_update_counter += 1
        if self._visual_update_counter >= self._visual_update_interval:
            self._visual_update_counter = 0

            # Update time display and slider
            self._update_playhead_display(position)

            # Update all timeline playheads
            self.master_timeline.set_playhead_position(position)
            self.audio_lane.set_playhead_position(position)
            for lane in self.lane_widgets:
                lane.set_playhead_position(position)

            # Update inspector dashboard
            if self._inspector_window and self._inspector_window.isVisible():
                self._inspector_window.update_position(position)

    def _owns_audio(self) -> bool:
        """True while this tab is the shared player's driver."""
        return bool(self.simple_audio_player
                    and self.simple_audio_player.is_owned_by(self))

    def _init_audio_engine(self):
        """Open the shared song player on first use (stored Audio
        Settings) and wire this tab's lane volume + mute to it once.

        Without an audio output the playhead still runs on the timer."""
        if self.simple_audio_player is None:
            self.simple_audio_player = song_audio.ensure_shared_player()
            if self.simple_audio_player is None:
                return
        if not self._audio_controls_wired:
            # Connect alongside the lane's own slots (its % readout);
            # never disconnect() the signal wholesale.
            self.audio_lane.volume_slider.valueChanged.connect(
                self._on_lane_volume_changed)
            self.audio_lane.mute_button.toggled.connect(
                self._on_lane_mute_toggled)
            self._audio_controls_wired = True

    def _on_lane_volume_changed(self, value: int) -> None:
        if self._owns_audio():
            self.simple_audio_player.set_volume(value / 100.0)

    def _on_lane_mute_toggled(self, muted: bool) -> None:
        if self._owns_audio():
            self.simple_audio_player.set_muted(muted)

    def _ready_artnet_controller(self):
        """Build the controller, or point the shared output of an
        existing one at the node the project names now (its Target IP can
        have changed since)."""
        if self.artnet_controller is None:
            self._init_artnet_controller()
            return
        window = self.window()
        if hasattr(window, "output_arbiter"):
            window.output_arbiter()

    def _init_artnet_controller(self):
        """Build the ArtNet controller on first use, output still off."""
        if not ARTNET_AVAILABLE:
            return

        if self.artnet_controller is None:
            try:
                # Ensure universes exist for all fixtures (auto-create for visualizer if needed)
                self.config.ensure_universes_for_fixtures()

                # Load fixture definitions with full channel data
                models_in_config = {(f.manufacturer, f.model) for f in self.config.fixtures}
                fixture_defs = load_fixture_definitions_from_qlc(models_in_config)

                # Create controller. The local_dmx_callback feeds the
                # embedded visualizer in-process so the right-side preview
                # mirrors what's being broadcast over ArtNet — no TCP
                # round-trip. Wrap in a guard so a torn-down visualizer
                # doesn't blow up the DMX thread mid-show.
                def _feed_embedded(universe: int, dmx_bytes: bytes) -> None:
                    vis = getattr(self, "embedded_visualizer", None)
                    if vis is not None:
                        vis.feed_dmx(universe, dmx_bytes)

                # Use the app-wide shared arbiter when hosted in the
                # main window, so the exclusive playback slot actually
                # arbitrates between timeline and Auto; standalone
                # (tests) the controller builds a private one.
                window = self.window()
                shared_arbiter = window.output_arbiter() \
                    if hasattr(window, "output_arbiter") else None

                # An arbiter whose output runs in its own process has a
                # playback of its own (utils/artnet/output_remote.py).
                controller_class = getattr(
                    shared_arbiter, "player_class", ShowsArtNetController)
                self.artnet_controller = controller_class(
                    config=self.config,
                    fixture_definitions=fixture_defs,
                    song_structure=self.song_structure,
                    target_ip="255.255.255.255",  # Broadcast
                    local_dmx_callback=_feed_embedded,
                    arbiter=shared_arbiter,
                )

                # Set light lanes
                self.artnet_controller.set_light_lanes(
                    [widget.lane for widget in self.lane_widgets]
                )

                # Set position callback for sample-accurate sync
                # This allows ArtNet to get fresh audio position on each DMX update
                self.artnet_controller.set_position_callback(self._get_current_position)
                self.artnet_controller.exact_clock = lambda: bool(
                    self._owns_audio()
                    and self.simple_audio_player.is_playing())

                logger.info("ArtNet controller initialized")

            except Exception as e:
                logger.exception(f"Failed to initialize ArtNet controller: {e}")
                self.artnet_controller = None

    def toggle_artnet(self):
        """Toggle ArtNet output on/off. Called from MainWindow toolbar.
        Derives the flip from the controller's ACTUAL output state, not
        the stored flag: artnet_enabled defaults True while nothing
        runs, so flipping the flag made the first OUTPUT press a no-op
        "disable" and demanded a double press - the same stale-flag
        disease toggle_tcp was cured of."""
        self._on_artnet_toggle(not self.output_on())

    def release_output(self) -> None:
        """Stop the show and drop the output controller, which is bound
        to the open project; the next PLAY or OUTPUT builds a new one."""
        controller, self.artnet_controller = self.artnet_controller, None
        # The output goes first: a stopped show shows the idle look (full
        # white) until the loop ends.
        if controller is not None:
            controller.cleanup()
        if self.is_playing or controller is not None:
            self._stop_playback()

    def rejoin_output(self) -> None:
        """Auto mode let go of the output: a song that runs without DMX
        because of it is sent from here on, as its message promises; one
        paused meanwhile gets its held look.
        The preview shows the output again, playing or not."""
        if self.artnet_controller is not None:
            self.artnet_controller.take_preview_back()
        if self.is_playing and self.output_on():
            self._send_song_to_output()
        elif self._song_paused and self.output_on():
            self.artnet_controller.join_paused(self.playhead_position)

    def output_on(self) -> bool:
        """Whether the OUTPUT switch is on (not whether DMX streams: a
        running Auto mode streams without it)."""
        return bool(getattr(self.artnet_controller, "output_enabled", False))

    def toggle_tcp(self):
        """Toggle TCP server on/off. Called from MainWindow toolbar.
        Derives the flip from the server's ACTUAL state, not the flag,
        so a stale flag can never demand a double press."""
        running = self.tcp_server is not None and self.tcp_server.is_running()
        self._on_tcp_toggle(not running)

    def _on_artnet_toggle(self, checked: bool):
        """Handle ArtNet toggle."""
        self.artnet_enabled = checked

        if checked:
            if self.artnet_controller:
                # Update song structure and lanes
                self.artnet_controller.set_song_structure(self.song_structure)
                self.artnet_controller.set_light_lanes(
                    [widget.lane for widget in self.lane_widgets]
                )
            if self.is_playing:
                self._send_song_to_output()
            else:
                self._ready_artnet_controller()
                # The master switch alone never contends the playback
                # slot; timeline XOR auto applies at PLAY time.
                if self.artnet_controller:
                    if self._song_paused:
                        self.artnet_controller.join_paused(
                            self.playhead_position)
                    else:
                        self.artnet_controller.enable_output()
        else:
            # Disable
            if self.artnet_controller:
                self.artnet_controller.disable_output()

    def _init_tcp_server(self):
        """Initialize TCP server for Visualizer."""
        if not TCP_AVAILABLE:
            return

        if self.tcp_server is None:
            try:
                # Create server
                self.tcp_server = VisualizerTCPServer(
                    config=self.config,
                    port=9000  # Default port
                )

                # Connect signals
                self.tcp_server.client_connected.connect(self._on_tcp_client_connected)
                self.tcp_server.client_disconnected.connect(self._on_tcp_client_disconnected)
                self.tcp_server.error_occurred.connect(self._on_tcp_error)

                # Start server if enabled
                if self.tcp_enabled:
                    self.tcp_server.start()

                logger.info("TCP server initialized")

            except Exception as e:
                logger.exception(f"Failed to initialize TCP server: {e}")
                self.tcp_server = None

    def refresh_viewer_feed(self):
        """Send the project as it is now to the standalone viewer."""
        if self.tcp_server and self.tcp_server.is_running():
            self.tcp_server.update_config(self.config)

    def _on_tcp_toggle(self, checked: bool):
        """Handle TCP server toggle."""
        self.tcp_enabled = checked

        if checked:
            # Initialize and start
            if self.tcp_server is None:
                self._init_tcp_server()
            elif self.tcp_server and not self.tcp_server.is_running():
                # The project may be another one than last time.
                self.tcp_server.update_config(self.config)
                self.tcp_server.start()
        else:
            # Stop server
            if self.tcp_server and self.tcp_server.is_running():
                self.tcp_server.stop()

    def _on_tcp_client_connected(self, client_addr: str):
        """Handle TCP client connection."""
        logger.info(f"Visualizer connected: {client_addr}")

    def _on_tcp_client_disconnected(self, client_addr: str):
        """Handle TCP client disconnection."""
        logger.info(f"Visualizer disconnected: {client_addr}")

    def _on_tcp_error(self, error_msg: str):
        """Handle TCP server error."""
        logger.warning(f"TCP server error: {error_msg}")

    # ── Embedded visualizer plumbing ──────────────────────────────────

    def _launch_visualizer(self):
        """Pop-out callback for the embedded visualizer. Launches the
        standalone visualizer subprocess via the existing Stage tab logic
        so QLC+ interop / TCP / ArtNet to the standalone view stays the
        same — we just delegate the heavy lifting."""
        main_window = self.window()
        stage_tab = getattr(main_window, "stage_tab", None) if main_window else None
        launcher = getattr(stage_tab, "_launch_visualizer", None) if stage_tab else None
        if callable(launcher):
            launcher()
            return
        # Fallback: minimal subprocess launch in case the Stage tab is
        # somehow unavailable. Mirrors stage_tab._launch_visualizer's core
        # behaviour without the user prompts.
        import subprocess
        import sys
        project_root = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        visualizer_path = os.path.join(project_root, "visualizer", "main.py")
        if os.path.exists(visualizer_path):
            subprocess.Popen([sys.executable, visualizer_path], cwd=project_root)

    def _get_shared_riff_library(self):
        """Return MainWindow's RiffLibrary instance (preferred) or build
        a local one. Sharing avoids re-scanning the riffs/ directory
        twice and keeps the embedded panel in sync with the global dock."""
        main_window = self.window()
        lib = getattr(main_window, "riff_library", None) if main_window else None
        if lib is not None:
            return lib
        # Fallback: stand-alone construction (mostly for tests / dev runs
        # that instantiate ShowsTab without a MainWindow).
        from riffs.riff_library import RiffLibrary
        return RiffLibrary()

    def _restore_splitter_states(self) -> None:
        """Restore both splitter sizes from QSettings.

        Defaults - main: timeline ~1000 / right pane ~520; right: vis
        ~290 / block inspector ~170 / riff fills below. 520x290 is roughly
        16:9 so the visualizer reads as a wide preview rather than a tall
        column. The right key is versioned: the pane gained a third child
        (the block inspector), and a two-child saved state restores wrong.
        """
        from utils.app_settings import app_settings
        settings = app_settings()

        main_state = settings.value("shows/main_splitter")
        if main_state is not None:
            try:
                self._main_splitter.restoreState(main_state)
            except Exception:
                self._main_splitter.setSizes([1000, 520])
        else:
            self._main_splitter.setSizes([1000, 520])

        right_state = settings.value(self.RIGHT_SPLITTER_KEY)
        if right_state is not None:
            try:
                self._right_splitter.restoreState(right_state)
            except Exception:
                self._right_splitter.setSizes([290, 170, 430])
        else:
            self._right_splitter.setSizes([290, 170, 430])

    def _save_main_splitter_state(self, *_args) -> None:
        from utils.app_settings import app_settings
        settings = app_settings()
        settings.setValue("shows/main_splitter", self._main_splitter.saveState())
        # Keep the toolbar chevron honest when the user drags the pane
        # shut (or open) by hand instead of using the toggle button.
        if hasattr(self, "pane_toggle_btn"):
            sizes = self._main_splitter.sizes()
            visible = not (len(sizes) == 2 and sum(sizes) > 0 and sizes[1] == 0)
            if self.pane_toggle_btn.isChecked() != visible:
                self.pane_toggle_btn.blockSignals(True)
                self.pane_toggle_btn.setChecked(visible)
                self.pane_toggle_btn.blockSignals(False)
                self._apply_chrome_icons()

    def _save_right_splitter_state(self, *_args) -> None:
        from utils.app_settings import app_settings
        settings = app_settings()
        settings.setValue(self.RIGHT_SPLITTER_KEY,
                          self._right_splitter.saveState())

    def cleanup(self):
        """Clean up audio and ArtNet resources."""
        self._stop_playback()

        # App shutdown: close the shared song player's mixer.
        if self.simple_audio_player:
            try:
                self.simple_audio_player.cleanup()
            except Exception:
                pass
            self.simple_audio_player = None

        # Clean up ArtNet
        if self.artnet_controller:
            try:
                self.artnet_controller.cleanup()
            except Exception:
                pass
            self.artnet_controller = None

        # Clean up TCP server
        if self.tcp_server:
            try:
                self.tcp_server.stop()
            except Exception:
                pass
            self.tcp_server = None

        # Clean up embedded visualizer (stops its timers and releases
        # the engine's GL resources with its context current).
        if hasattr(self, "embedded_visualizer") and self.embedded_visualizer:
            try:
                self.embedded_visualizer.cleanup()
            except Exception:
                pass

        self.audio_lane.cleanup()

    def on_tab_deactivated(self):
        """Called when leaving the tab. A chased show plays on: the desk
        is its transport, not this tab."""
        if not self._chase_armed:
            self._pause_playback()
        self.save_to_config()

    # === Selection/Rubber-Band Methods ===

    def _setup_selection_shortcuts(self):
        """Set up keyboard shortcuts for selection operations."""
        # Ctrl+C - Copy selected blocks
        copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, self)
        copy_shortcut.activated.connect(self._copy_selected_blocks)

        # Ctrl+V - Paste at playhead
        paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        paste_shortcut.activated.connect(self._paste_at_playhead)

        # Delete - Delete selected blocks
        delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self)
        delete_shortcut.activated.connect(self._delete_selected_blocks)

        # Backspace - Also delete selected blocks
        backspace_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Backspace), self)
        backspace_shortcut.activated.connect(self._delete_selected_blocks)

        # Escape - Clear selection
        escape_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape_shortcut.activated.connect(self._clear_selection)

        # Ctrl+A - Select all blocks
        select_all_shortcut = QShortcut(QKeySequence.StandardKey.SelectAll, self)
        select_all_shortcut.activated.connect(self._select_all_blocks)

    def eventFilter(self, obj, event):
        """Filter events for rubber-band selection on timeline widgets."""
        from PyQt6.QtCore import QEvent
        from timeline_ui import TimelineWidget

        # Find which lane this widget belongs to (could be timeline widget or viewport)
        source_lane = None
        timeline_widget = None

        for lane_widget in self.lane_widgets:
            if lane_widget.timeline_widget is obj:
                source_lane = lane_widget
                timeline_widget = obj
                break
            # NOTE: pre-TimelineGrid (refactor 985b2fb, 2026-05-07) the lane
            # widget owned its own QScrollArea (`timeline_scroll`) and the
            # mouse/click events came in via its viewport. After the
            # TimelineGrid refactor, `detach_pieces()` nulls `timeline_scroll`
            # because the timeline_widget is now hosted directly by the
            # grid's shared scroll area. Accessing `.viewport()` on None was
            # the source of a native STATUS_STACK_BUFFER_OVERRUN crash on
            # show switch: Qt dispatches mouse/paint events to this filter,
            # the filter hits None.viewport(), and PyQt6 escalates the
            # AttributeError into a native fatal on Windows. Guard against
            # the None case to preserve any legacy detached lanes from
            # breaking, but the branch should be a no-op now.
            scroll = getattr(lane_widget, "timeline_scroll", None)
            if scroll is not None and scroll.viewport() is obj:
                source_lane = lane_widget
                timeline_widget = lane_widget.timeline_widget
                break

        if source_lane is None:
            return super().eventFilter(obj, event)

        if event.type() == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position().toPoint()
                if obj is not timeline_widget:
                    pos = timeline_widget.mapFrom(obj, pos)
                if self._is_click_on_empty_space_in_timeline(timeline_widget, pos):
                    self._selection_button = Qt.MouseButton.LeftButton
                    self._start_rubber_band_selection(timeline_widget, pos, event)
                    return True  # Consume to prevent playhead movement
            elif event.button() == Qt.MouseButton.RightButton:
                pos = event.position().toPoint()
                if obj is not timeline_widget:
                    pos = timeline_widget.mapFrom(obj, pos)
                # Defer marquee start — a plain right-click should still open
                # the native Paste context menu. Track the press; activate only
                # if the user actually drags.
                if self._is_click_on_empty_space_in_timeline(timeline_widget, pos):
                    self._right_press_pending = True
                    self._right_press_pos = pos
                    self._right_press_timeline = timeline_widget
                # Don't consume — let contextMenuEvent fire later if no drag.

        elif event.type() == QEvent.Type.MouseMove:
            # Right-button drag: lazily start the marquee once threshold is met.
            if self._right_press_pending and (event.buttons() & Qt.MouseButton.RightButton):
                pos = event.position().toPoint()
                if obj is not self._right_press_timeline:
                    pos = self._right_press_timeline.mapFromGlobal(obj.mapToGlobal(pos))
                if (pos - self._right_press_pos).manhattanLength() >= self._marquee_drag_threshold_px:
                    self._right_press_pending = False
                    self._selection_button = Qt.MouseButton.RightButton
                    self._start_rubber_band_selection(
                        self._right_press_timeline, self._right_press_pos, event
                    )
                    self._update_rubber_band_selection(self._selection_source_timeline, pos)
                    return True

            if self._is_selecting:
                pos = event.position().toPoint()
                if obj is not self._selection_source_timeline:
                    pos = self._selection_source_timeline.mapFromGlobal(obj.mapToGlobal(pos))
                self._update_rubber_band_selection(self._selection_source_timeline, pos)
                return True

        elif event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton and self._is_selecting:
                self._finish_rubber_band_selection(event)
                return True
            if event.button() == Qt.MouseButton.RightButton:
                if self._is_selecting and self._selection_button == Qt.MouseButton.RightButton:
                    # Drag-marquee was active. Finalise and show bulk-delete menu.
                    self._finish_rubber_band_selection(event)
                    self._suppress_next_context_menu = True
                    self._show_marquee_context_menu(event.globalPosition().toPoint())
                    return True
                # No drag occurred — clear the pending state and let the
                # native Paste contextMenuEvent fire normally.
                self._right_press_pending = False

        elif event.type() == QEvent.Type.ContextMenu:
            if self._suppress_next_context_menu:
                self._suppress_next_context_menu = False
                return True

        return super().eventFilter(obj, event)

    def _is_click_on_empty_space_in_timeline(self, timeline_widget, pos: QPoint) -> bool:
        """Check if a click position in a timeline widget is on empty space.

        Args:
            timeline_widget: The TimelineWidget being clicked
            pos: Position relative to timeline_widget

        Returns:
            True if clicking on empty space (not on a block)
        """
        # Find the lane widget for this timeline
        for lane_widget in self.lane_widgets:
            if lane_widget.timeline_widget is timeline_widget:
                # Check if position is on any block widget
                for block_widget in lane_widget.light_block_widgets:
                    # Map pos to block widget coordinates
                    block_pos = block_widget.mapFrom(timeline_widget, pos)
                    if block_widget.rect().contains(block_pos):
                        return False  # Clicked on a block
                return True  # Clicked on empty space in this lane

        return True  # Default to empty space

    def _start_rubber_band_selection(self, timeline_widget, pos: QPoint, event):
        """Start rubber-band selection.

        Args:
            timeline_widget: The timeline widget where selection started
            pos: Start position relative to timeline_widget
            event: The mouse event
        """
        # Check for Shift modifier to extend selection
        extend = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)

        if not extend:
            # Clear existing selection if not Shift+drag
            self.selection_manager.clear_selection()

        self._is_selecting = True
        self._selection_extend = extend
        self._selection_source_timeline = timeline_widget

        # Grab mouse to ensure we get all move/release events
        timeline_widget.grabMouse()

        # Store the global position for the selection start
        global_pos = timeline_widget.mapToGlobal(pos)
        self._selection_start_global = global_pos

        # Position the overlay over the timeline grid (covers stripes + headers).
        scroll_rect = self.timeline_grid.geometry()
        self._selection_overlay.setGeometry(scroll_rect)
        self._selection_overlay.show()
        self._selection_overlay.raise_()

        # Convert to overlay-relative coordinates
        overlay_pos = self._selection_overlay.mapFromGlobal(global_pos)
        self._selection_overlay.start_selection(overlay_pos)

    def _update_rubber_band_selection(self, timeline_widget, pos: QPoint):
        """Update rubber-band selection rectangle.

        Args:
            timeline_widget: The timeline widget receiving the mouse move
            pos: Current position relative to timeline_widget
        """
        if not self._is_selecting:
            return

        # Convert to global then to overlay coordinates
        global_pos = timeline_widget.mapToGlobal(pos)
        overlay_pos = self._selection_overlay.mapFromGlobal(global_pos)

        self._selection_overlay.update_selection(overlay_pos)

        # Highlight blocks that intersect with the selection
        self._highlight_blocks_in_selection()

    def _finish_rubber_band_selection(self, event):
        """Finish rubber-band selection.

        Args:
            event: The mouse event
        """
        if not self._is_selecting:
            return

        # Release mouse grab
        if self._selection_source_timeline:
            self._selection_source_timeline.releaseMouse()

        # Finalize selection
        self._selection_overlay.finish_selection()

        # Select all highlighted blocks
        self._finalize_selection()

        # Reset state
        self._is_selecting = False
        self._selection_overlay.hide()
        self._selection_source_timeline = None

    def _highlight_blocks_in_selection(self):
        """Highlight blocks that intersect with the current selection rectangle."""
        # Get selection rectangle in overlay coordinates
        rect = self._selection_overlay.get_selection_rect()

        # Convert rectangle corners to time values
        start_time, end_time = self._overlay_rect_to_time_range(rect)

        if start_time is None or end_time is None:
            return

        # For each lane, check if it intersects with the selection rectangle vertically
        for lane_widget in self.lane_widgets:
            # Get lane's position in overlay coordinates (use the lane widget itself, not just timeline)
            lane_rect = self._get_lane_rect_in_overlay(lane_widget)

            # Check Y overlap between selection rect and lane
            y_overlap = (rect.top() <= lane_rect.bottom() and
                        rect.bottom() >= lane_rect.top())

            if not y_overlap:
                # Lane doesn't intersect - remove highlight from its blocks
                for block in lane_widget.get_all_block_widgets():
                    if not self.selection_manager.is_selected(block):
                        block.set_multi_selected(False)
                continue

            # Get blocks in time range for this lane
            blocks_in_range = lane_widget.get_blocks_in_time_range(start_time, end_time)

            # Highlight matching blocks
            for block in blocks_in_range:
                block.set_multi_selected(True)

            # Remove highlight from blocks not in range (unless already selected)
            for block in lane_widget.get_all_block_widgets():
                if block not in blocks_in_range and not self.selection_manager.is_selected(block):
                    block.set_multi_selected(False)

    def _finalize_selection(self):
        """Finalize the selection by adding all highlighted blocks to selection manager."""
        # Get selection rectangle in overlay coordinates
        rect = self._selection_overlay.get_selection_rect()

        # Convert to time range
        start_time, end_time = self._overlay_rect_to_time_range(rect)

        if start_time is None or end_time is None:
            return

        blocks_to_select = []

        for lane_widget in self.lane_widgets:
            # Check Y overlap using the lane widget rect (not just timeline)
            lane_rect = self._get_lane_rect_in_overlay(lane_widget)

            y_overlap = (rect.top() <= lane_rect.bottom() and
                        rect.bottom() >= lane_rect.top())

            if not y_overlap:
                continue

            # Get blocks in time range
            blocks = lane_widget.get_blocks_in_time_range(start_time, end_time)
            blocks_to_select.extend(blocks)

        # Add to selection manager
        if blocks_to_select:
            self.selection_manager.select_multiple(blocks_to_select, self._selection_extend)

    def _get_lane_rect_in_overlay(self, lane_widget) -> QRect:
        """Get a lane widget's rectangle in overlay coordinates.

        Inside TimelineGrid the LightLaneWidget itself is a hollow logical
        container — its visual geometry now lives on its timeline widget.
        Use the timeline widget's bounds for Y-overlap detection.
        """
        timeline = lane_widget.timeline_widget
        global_top_left = timeline.mapToGlobal(QPoint(0, 0))
        global_bottom_right = timeline.mapToGlobal(QPoint(timeline.width(), timeline.height()))

        overlay_top_left = self._selection_overlay.mapFromGlobal(global_top_left)
        overlay_bottom_right = self._selection_overlay.mapFromGlobal(global_bottom_right)

        return QRect(overlay_top_left, overlay_bottom_right)

    def _overlay_rect_to_time_range(self, rect: QRect):
        """Convert a rectangle in overlay coordinates to a time range.

        Args:
            rect: Rectangle in overlay coordinates

        Returns:
            Tuple of (start_time, end_time) or (None, None) if conversion fails
        """
        if not self.lane_widgets:
            return (None, None)

        # Use first lane's timeline widget for coordinate conversion
        lane_widget = self.lane_widgets[0]
        timeline = lane_widget.timeline_widget

        # Convert overlay rect corners to timeline coordinates
        overlay_left = QPoint(rect.left(), rect.top())
        overlay_right = QPoint(rect.right(), rect.top())

        global_left = self._selection_overlay.mapToGlobal(overlay_left)
        global_right = self._selection_overlay.mapToGlobal(overlay_right)

        timeline_left = timeline.mapFromGlobal(global_left)
        timeline_right = timeline.mapFromGlobal(global_right)

        # Convert pixel positions to time
        x_start = timeline_left.x()
        x_end = timeline_right.x()

        # Clamp to valid range
        x_start = max(0, x_start)
        x_end = max(0, x_end)

        # Ensure start < end
        if x_start > x_end:
            x_start, x_end = x_end, x_start

        # Convert pixels to time using timeline's conversion method
        start_time = timeline.pixel_to_time(x_start)
        end_time = timeline.pixel_to_time(x_end)

        return (start_time, end_time)

    def _copy_selected_blocks(self):
        """Copy selected blocks to clipboard."""
        selected = self.selection_manager.get_selected_blocks()
        if selected:
            copy_multiple_effects(selected)
            logger.debug(f"Copied {len(selected)} block(s) to clipboard")

    def _paste_at_playhead(self):
        """Paste the clipboard at the playhead (Ctrl+V): every effect goes
        back to the lane it was copied from, as ONE undo step with the
        crossfade flags it sets (plan D4)."""
        if self.is_current_song_locked():
            flash_locked(self)
            return
        target_lane = clipboard_lane_widget(self.lane_widgets)
        if target_lane is None or not has_clipboard_data():
            return
        target_lane.paste_effect_at_time(self.playhead_position,
                                         to_source_lanes=True)
        self.save_to_config()
        self._update_status_line()

    def _show_marquee_context_menu(self, global_pos: QPoint):
        """Show the bulk-action menu after a right-button marquee finalises.

        Currently offers delete-N for the marquee selection. Cancel just clears.
        """
        from PyQt6.QtWidgets import QMenu

        selected = self.selection_manager.get_selected_blocks()
        count = len(selected)

        menu = QMenu(self)
        if count == 0:
            empty = menu.addAction(QCoreApplication.translate(
                "ShowsTab",
                "No effects in selection"))
            empty.setEnabled(False)
        else:
            if count == 1:
                label = QCoreApplication.translate("ShowsTab", "Delete Effect")
            else:
                label = QCoreApplication.translate("ShowsTab", "Delete {0} Effects").format(count)
            locked = self.is_current_song_locked()
            if locked:
                say_locked_in_menu(menu)
            delete = menu.addAction(label)
            delete.triggered.connect(self._delete_selected_blocks)
            delete.setEnabled(not locked)
            menu.addSeparator()
            cancel = menu.addAction(QCoreApplication.translate("ShowsTab", "Cancel"))
            cancel.triggered.connect(self.selection_manager.clear_selection)
        menu.exec(global_pos)

    def _delete_selected_blocks(self):
        """Delete all selected blocks - one undo macro, so a single
        Ctrl+Z restores the whole selection."""
        if self.is_current_song_locked():
            flash_locked(self)
            return
        selected = self.selection_manager.get_selected_blocks()
        if not selected:
            return

        count = len(selected)
        undo_stack = self._get_undo_stack()
        if undo_stack is not None:
            undo_stack.beginMacro(
                QCoreApplication.translate("ShowsTab", "Delete Block") if count == 1
                else QCoreApplication.translate("ShowsTab", "Delete {0} Blocks").format(count))

        for block_widget in selected:
            # Find the lane widget this block belongs to
            lane_widget = block_widget.lane_widget
            if lane_widget:
                # Remove from selection first
                self.selection_manager.remove_block(block_widget)
                lane_widget.remove_light_block_widget(
                    block_widget, use_undo=undo_stack is not None)

        if undo_stack is not None:
            undo_stack.endMacro()

        logger.debug(f"Deleted {count} block(s)")
        self.save_to_config()
        self._update_status_line()
        self._refresh_block_inspector()

    def _clear_selection(self):
        """Clear all selection."""
        self.selection_manager.clear_selection()

        # ...including the per-widget SUBLANE highlight, which is a
        # separate system from the SelectionManager's envelope selection
        # and used to survive Escape entirely (2026-08-09).
        for lane in self.lane_widgets:
            for widget in getattr(lane, "light_block_widgets", []):
                if widget.selected_sublane_block is not None or \
                        widget.selected_sublane_type is not None:
                    widget.selected_sublane_type = None
                    widget.selected_sublane_block = None
                    widget.update()

        # Also cancel any in-progress rubber-band
        if self._is_selecting:
            # Release mouse grab
            if self._selection_source_timeline:
                self._selection_source_timeline.releaseMouse()
            self._is_selecting = False
            self._selection_source_timeline = None
            self._selection_overlay.cancel_selection()
            self._selection_overlay.hide()

    def _select_all_blocks(self):
        """Select all blocks in all lanes."""
        all_blocks = []
        for lane_widget in self.lane_widgets:
            all_blocks.extend(lane_widget.get_all_block_widgets())

        if all_blocks:
            self.selection_manager.select_multiple(all_blocks, extend=False)
            logger.debug(f"Selected {len(all_blocks)} block(s)")
