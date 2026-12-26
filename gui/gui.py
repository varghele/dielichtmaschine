# gui/gui.py
# Refactored MainWindow using tab components

import logging
import os
import sys
from PyQt6 import QtWidgets, sip
from PyQt6.QtWidgets import QMainWindow, QFileDialog, QMessageBox
from PyQt6.QtCore import QCoreApplication, QTimer, Qt
from PyQt6.QtGui import QUndoStack, QKeySequence, QAction
from config.models import Configuration, retarget_spot
from utils import app_identity
from utils.create_workspace import create_qlc_workspace
from utils.free_places import place_new_lamps
from utils.position_presets import ELEMENT_PRESET_PREFIX, mark_id
from utils.project_file import SeenFile, content_hash
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from gui.Ui_MainWindow import Ui_MainWindow
from gui.tabs import (ConfigurationTab, FixturesTab, AutoTab, LiveTab, MidiTab,
                       ShowsTab, StageTab, StructureTab)
from gui.audio_settings_dialog import AudioSettingsDialog
from gui.dialog_buttons import dialog_buttons
from gui.dialogs.workspace_options_dialog import WorkspaceOptionsDialog
from gui.progress_manager import ProgressManager, set_progress_manager
from gui.stage_undo import RigUndo, aims_in, share_undo_keys
from timeline_ui.riff_browser_widget import RiffBrowserWidget
from riffs.riff_library import RiffLibrary
from scenes.scene_library import SceneLibrary

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow, Ui_MainWindow):
    """Main application window with tab-based architecture

    Orchestrates tab components and handles application-level operations:
    - File operations (save/load configuration)
    - Workspace import/export
    - Cross-tab coordination
    - Toolbar and menu actions
    """

    def __init__(self):
        super().__init__()

        # Initialize configuration
        self.config = Configuration()

        # Set up UI from designer file
        self.setupUi(self)

        # Initialize paths
        self._initialize_paths()

        # Create and integrate tab components
        self._create_tabs()

        # Connect application-level signals
        self._connect_signals()

        # Set up status indicator timer
        self._setup_status_timer()

        # Initialize progress manager
        self.progress_manager = ProgressManager(self)
        set_progress_manager(self.progress_manager)

        # Initialize undo stack
        self._create_undo_stack()

        # With no menubar, actions living only in the overflow popup
        # would never fire their shortcuts; re-register them all on the
        # window (must run after every menu exists, incl. Edit/Render).
        from gui.widgets.topbar import register_menu_shortcuts
        register_menu_shortcuts(self, self.overflow_menu)

        # Initial statusbar hint (tab changes keep it current after this).
        self._update_status_hint(self.tabWidget.currentIndex())

    def _update_status_hint(self, index: int) -> None:
        """Show the current screen's contextual hint in the statusbar."""
        from gui.widgets.topbar import screen_hints
        hint = screen_hints().get(index)
        if hint and hasattr(self, "status_hint"):
            self.status_hint.setText(hint)

    def _setup_status_timer(self):
        """Set up timer for updating toolbar status indicators."""
        self.status_timer = QTimer()
        self.status_timer.timeout.connect(self._update_toolbar_status)
        self.status_timer.start(1000)  # Update every second
        # Initial update
        self._update_toolbar_status()

    def _update_toolbar_status(self):
        """Update ArtNet and TCP status indicators in the topbar.

        Drives the QSS dynamic-property selectors (`status="off"|"on"|"active"|"ready"`)
        rather than re-applying inline stylesheets, so the active theme stays
        in charge of the actual colors. Also refreshes the topbar's
        filename readout (config basename + dirty marker) on the same
        1 s tick.
        """
        if hasattr(self, 'topbar'):
            # Reaper-style dirty marker: the truth is the content
            # fingerprint vs the last MANUAL save/load (autosave
            # backups do not count), throttled because it hashes the
            # whole config.
            dirty = self._dirty_for_tick()
            self._refresh_dirty_marker(dirty)
            if getattr(self, 'config_path', None):
                name = os.path.basename(self.config_path)
            elif dirty:
                # Edits exist but the project was never saved: own it.
                name = QCoreApplication.translate("MainWindow", "untitled")
            else:
                # Reference screen 01: the filename slot reads
                # "no project loaded" until a project exists.
                name = QCoreApplication.translate("MainWindow", "no project loaded")
            if dirty:
                name += " *"
            self.topbar.set_filename(
                name,
                tooltip=QCoreApplication.translate("MainWindow", "Unsaved changes · Ctrl+S saves") if dirty else "")
            # Keep the Home checklist live while the user works.
            if hasattr(self, 'home_screen') and self.home_screen.isVisible():
                self.home_screen.refresh_checklist(self.config)
        # OUTPUT (master DMX switch; native ArtNet). ON is the truth on
        # the wire: every producer streams through the shared arbiter.
        arbiter = getattr(self, "_output_arbiter", None)
        if arbiter is not None and arbiter.running:
            if self.statusBar().currentMessage() == self._output_off_text():
                self.statusBar().clearMessage()
            self.artnet_status_indicator.setText(QCoreApplication.translate("MainWindow", "ON"))
            self._set_status(self.artnet_status_indicator, "on")
            self._set_status(self.artnet_toggle_btn, "on")
            self.artnet_status_indicator.setToolTip(
                QCoreApplication.translate("MainWindow", "DMX output is streaming (native ArtNet)"))
            self.artnet_toggle_btn.setToolTip(
                self._auto_streams_text() if self._auto_holds_output()
                else QCoreApplication.translate("MainWindow", "Click to disable DMX output"))
        else:
            self.artnet_status_indicator.setText(QCoreApplication.translate("MainWindow", "OFF"))
            self._set_status(self.artnet_status_indicator, "off")
            self._set_status(self.artnet_toggle_btn, "off")
            self.artnet_status_indicator.setToolTip(
                QCoreApplication.translate("MainWindow", "DMX output is off (native ArtNet)"))
            self.artnet_toggle_btn.setToolTip(QCoreApplication.translate("MainWindow", "Click to enable DMX output"))

        # VISUALIZER: one labelled action button (OPEN launches the
        # standalone visualizer AND starts its TCP feed; STOP ends the
        # feed) + a status readout showing the connection truth.
        tcp_server = getattr(self.shows_tab, 'tcp_server', None)
        if tcp_server and tcp_server.is_running():
            client_count = tcp_server.get_client_count()
            if client_count > 0:
                self.tcp_status_indicator.setText(f"{client_count}")
                self._set_status(self.tcp_status_indicator, "active")
                self._set_status(self.tcp_toggle_btn, "active")
                self.tcp_status_indicator.setToolTip(
                    QCoreApplication.translate("MainWindow", "Visualizer feed: {0} viewer(s) connected").format(client_count)
                )
            else:
                self.tcp_status_indicator.setText(QCoreApplication.translate("MainWindow", "ON"))
                self._set_status(self.tcp_status_indicator, "ready")
                self._set_status(self.tcp_toggle_btn, "ready")
                self.tcp_status_indicator.setToolTip(
                    QCoreApplication.translate("MainWindow", "Visualizer feed running · no viewer connected yet"))
            self.tcp_toggle_btn.setText(QCoreApplication.translate("MainWindow", "STOP"))
            self.tcp_toggle_btn.setToolTip(
                QCoreApplication.translate("MainWindow", "Stop the visualizer feed (the viewer window stays open)"))
        else:
            self.tcp_status_indicator.setText(QCoreApplication.translate("MainWindow", "OFF"))
            self._set_status(self.tcp_status_indicator, "off")
            self._set_status(self.tcp_toggle_btn, "off")
            self.tcp_status_indicator.setToolTip(QCoreApplication.translate("MainWindow", "Visualizer feed: off"))
            self.tcp_toggle_btn.setText(QCoreApplication.translate("MainWindow", "OPEN"))
            self.tcp_toggle_btn.setToolTip(
                QCoreApplication.translate("MainWindow", "Launch the standalone visualizer and start its feed"))

    def _set_status(self, widget, value):
        """Set the `status` dynamic property on a widget and re-polish so QSS
        selectors keyed off it (e.g. ``QLabel[status="on"]``) re-evaluate."""
        widget.setProperty("status", value)
        style = widget.style()
        if style:
            style.unpolish(widget)
            style.polish(widget)

    def _start_screensaver(self):
        """View > Screensaver (North Star 11a). Manual trigger for now;
        idle / LIVE-pause activation arrives with the Live milestones."""
        from gui.screens.screensaver import ScreensaverWindow
        self._screensaver = ScreensaverWindow()
        self._screensaver.dismissed.connect(
            lambda: setattr(self, "_screensaver", None))
        self._screensaver.activate()

    def _toggle_fullscreen(self):
        """F11 — switch between fullscreen and the previous (maximized) state."""
        if self.isFullScreen():
            self.showMaximized()
            self.actionToggleFullscreen.setChecked(False)
        else:
            self.showFullScreen()
            self.actionToggleFullscreen.setChecked(True)

    def _set_theme(self, name: str):
        """Apply and persist the selected theme (View > Theme).

        This is the ONLY place a theme choice is persisted - apply()
        itself deliberately doesn't save, so test runs and startup can
        never overwrite the user's saved theme."""
        from gui.theme_manager import ThemeManager
        manager = ThemeManager()
        manager.apply(QtWidgets.QApplication.instance(), name)
        manager.set_current(name)
        # Force the toolbar-status pills to re-evaluate their dynamic props
        # against the new theme, and re-rasterize the topbar line icons
        # in the new theme's color.
        self._update_toolbar_status()
        self.apply_shell_icons(name)

    def _toggle_artnet(self):
        """Toggle ArtNet output via shows tab. A running Auto mode
        keeps the output on whatever OUTPUT says, so a press then only
        switches OFF (the output ends with Auto) and says why."""
        if hasattr(self.shows_tab, 'toggle_artnet'):
            if self._auto_holds_output():
                if self.shows_tab.output_on():
                    self.shows_tab.toggle_artnet()
                self.statusBar().showMessage(self._auto_streams_text(), 6000)
            else:
                self.shows_tab.toggle_artnet()
            self._update_toolbar_status()

    def _auto_holds_output(self) -> bool:
        from auto.dmx_output import SLOT_OWNER
        arbiter = getattr(self, "_output_arbiter", None)
        return arbiter is not None \
            and arbiter.playback_slot_owner() == SLOT_OWNER

    @staticmethod
    def _auto_streams_text() -> str:
        return QCoreApplication.translate(
            "MainWindow", "Auto mode is sending DMX. Stop Auto mode to "
            "switch the output off.")

    def _toggle_tcp(self):
        """The topbar VISUALIZER action. OPEN = start the TCP feed AND
        launch the standalone visualizer in one click (clicking
        VISUALIZER already says what the user wants - no question
        dialog); STOP = end the feed, leaving the viewer window to
        idle."""
        if hasattr(self.shows_tab, 'toggle_tcp'):
            # Branch on the server's ACTUAL state (not a flag that can
            # go stale and eat the first press).
            tcp_server = getattr(self.shows_tab, 'tcp_server', None)
            was_running = tcp_server is not None and tcp_server.is_running()

            self.shows_tab.toggle_tcp()
            self._update_toolbar_status()

            if not was_running:
                tcp_server = getattr(self.shows_tab, 'tcp_server', None)
                if (tcp_server and tcp_server.is_running()
                        and tcp_server.get_client_count() == 0):
                    self._launch_visualizer()

    def _launch_visualizer(self):
        """Launch the 3D Visualizer application."""
        # Use stage_tab's launch functionality if available
        if hasattr(self.stage_tab, '_launch_visualizer'):
            self.stage_tab._launch_visualizer()
        else:
            # Fallback: launch directly
            import subprocess
            project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            visualizer_path = os.path.join(project_root, "visualizer", "main.py")

            if os.path.exists(visualizer_path):
                try:
                    subprocess.Popen(
                        [sys.executable, visualizer_path],
                        cwd=project_root
                    )
                    logger.info("Visualizer launched")
                except Exception as e:
                    QMessageBox.critical(
                        self,
                        QCoreApplication.translate("MainWindow", "Launch Error"),
                        QCoreApplication.translate("MainWindow", "Failed to launch Visualizer:\n{0}").format(str(e))
                    )

    def _initialize_paths(self):
        """Initialize project paths"""
        self.project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.setup_dir = os.path.join(self.project_root, "setup")
        self.config_path = None
        # The project file as last read or written here (_ask_about_outside_change).
        self._seen_file = SeenFile()

    def output_arbiter(self):
        """The ONE shared OutputArbiter (docs/output-sync-plan.md):
        every DMX producer (timeline, Auto, the Live busk layer) plugs
        into it, so the exclusive playback slot and the merge actually
        arbitrate across features. Created lazily - most sessions
        never enable output."""
        from utils.artnet.arbiter import OutputArbiter
        if getattr(self, "_output_arbiter", None) is None:
            from utils.artnet.live_layer import LiveBuskLayer
            from utils.artnet.live_engine import (
                LiveEngine, LiveGroupEffectsBinder, LiveMovementBinder,
            )
            from gui.tabs.live_tab import COLOUR_SWATCHES

            # LM_OUTPUT_PROCESS=1: the same output in a process of its own.
            from utils.artnet.output_remote import (
                RemoteOutputArbiter, output_process_wanted)
            remote = output_process_wanted()
            arbiter = RemoteOutputArbiter(
                self.config, lambda: self.config) if remote \
                else OutputArbiter(config=self.config)

            # The Live engine replays staged riffs on a looping beat
            # clock through private DMXManagers (emit_safe_idle=False:
            # a riff claims ONLY what its blocks drive). The binder
            # follows LiveState on every state change.
            def _live_manager_factory(structure, config_override=None):
                from utils.artnet.dmx_manager import DMXManager
                from utils.fixture_utils import (
                    load_fixture_definitions_from_qlc,
                )
                # config_override is the movement binder's spot-overlay
                # view (anchor spots live in the private manager only).
                config = config_override \
                    if config_override is not None else self.live_tab.config
                models = {(f.manufacturer, f.model)
                          for f in config.fixtures}
                definitions = load_fixture_definitions_from_qlc(models)
                return DMXManager(config, definitions, structure,
                                  emit_safe_idle=False)

            self._live_engine = LiveEngine(
                _live_manager_factory, lazy=arbiter.uses_table)
            # Intensity FX: a per-group binder on its own slot family
            # ("intensity:<group>"), fed from LiveState.intensities -
            # each group's dimmer pattern runs under its colour riff
            # concurrently. (The EFFECTS pool is now composites that
            # SET intensity + shape - 2026-07-24 - so there is no
            # separate effect slot: composites render through this
            # binder and the movement binder below.)
            self._live_intensity_binder = LiveGroupEffectsBinder(
                state=self.live_tab.state,
                engine=self._live_engine,
                config_provider=lambda: self.live_tab.config,
                riff_provider=self.live_tab.riff_for_key,
                category="intensity", state_attr="intensities",
                record_kind="intensity",
            )
            self.live_tab.state.state_changed.connect(
                self._live_intensity_binder.sync)
            self._live_intensity_binder.sync()

            # Movement shapes: same pattern, "movement" slot; the busk
            # layer suppresses its static position aim for the groups
            # the shape covers (the position is the shape's anchor).
            self._live_movement_binder = LiveMovementBinder(
                state=self.live_tab.state,
                engine=self._live_engine,
                config_provider=lambda: self.live_tab.config,
            )
            self.live_tab.state.state_changed.connect(
                self._live_movement_binder.sync)
            self._live_movement_binder.sync()

            # The Live busk surface rides on top of whatever plays
            # (busk-on-top): register its layer once, for the arbiter's
            # lifetime. Channel maps arrive when a playback controller
            # registers its own (the arbiter forwards them). The engine
            # frame renders BELOW the layer's explicit writes.
            self._live_busk_layer = LiveBuskLayer(
                state=self.live_tab.state,
                config_provider=lambda: self.live_tab.config,
                swatches=COLOUR_SWATCHES,
                scene_provider=self.live_tab.scene_for_key,
                engine=self._live_engine,
                shape_groups_provider=(
                    self._live_movement_binder.active_groups),
                dimmer_groups_provider=(
                    self._live_intensity_binder.dimmer_groups),
            )
            arbiter.set_live_layer(self._live_busk_layer)
            if remote:
                arbiter.attach_live(
                    self.live_tab.state, COLOUR_SWATCHES,
                    self.live_tab.riff_for_key, self.live_tab.scene_for_key)

            # The Live tab's GRAND fader and DBO drive the arbiter's
            # post-merge master stage, capping playback too.
            self._output_arbiter = arbiter
            self.live_tab.state.state_changed.connect(
                self._push_live_masters)
            self._push_live_masters()

            # Idle-floor policy follows the active shell section
            # (editor visible, live blackout - locked 2026-07-11).
            self._sync_idle_policy(self.tabWidget.currentIndex())

            # The Live tab's OUT chip polls this arbiter's status.
            self.live_tab.set_status_arbiter(arbiter)

        self.route_output()

        self._register_output_maps()
        return self._output_arbiter

    def route_output(self):
        """Every universe to the node and number of the Setup tab: on every
        access to the output (OUTPUT toggle, PLAY), and when an address was
        typed in while it runs. A no-op while there is no output."""
        if getattr(self, "_output_arbiter", None) is None:
            return
        from utils.artnet.arbiter import (
            artnet_targets_from_config, broadcast_universes, universe_list,
            universe_mapping_from_config,
        )
        # The loopback mirror is ALWAYS on so the local standalone
        # visualizer receives every frame regardless of the universe
        # IPs (a unicast primary would otherwise starve it, and a
        # broadcast primary is not reliably heard locally on a
        # multi-homed machine). A running Auto mode keeps its own node
        # and mapping; stopping it calls here again.
        self._output_arbiter.set_dark_universes(self.config.dark_universes())
        if not self._auto_holds_output():
            self._output_arbiter.set_targets(
                artnet_targets_from_config(self.config))
            self._output_arbiter.set_universe_mapping(
                universe_mapping_from_config(self.config))
            self._output_arbiter.set_broadcast_mirror(True)
            from utils import user_warnings
            broadcast = broadcast_universes(self.config)
            if broadcast:
                names = universe_list(broadcast)
                user_warnings.warn(
                    f"No ArtNet Target IP: {names} go to the whole network "
                    f"(broadcast)",
                    category="output", once_key=f"artnet-broadcast:{names}")
        self._sync_viewer_numbers()

    def follow_output_addresses(self):
        """An address or number was changed in the Setup tab."""
        self.route_output()
        self.auto_tab.follow_addresses()

    def _sync_viewer_numbers(self):
        """The mirror sends on the project's ArtNet numbers, and the
        standalone viewer is told them: the two change together, also
        while Auto mode or a pre-flight sends other numbers."""
        arbiter = getattr(self, "_output_arbiter", None)
        if arbiter is None:
            return
        from utils.artnet.arbiter import universe_mapping_from_config
        numbers = universe_mapping_from_config(self.config, one_node=True)
        arbiter.set_viewer_mapping(numbers)
        if numbers != getattr(self, "_viewer_numbers", None):
            self._viewer_numbers = numbers
            self.shows_tab.refresh_viewer_feed()

    def take_output_back(self):
        """Auto mode let go of the output: back to the project's node
        and mapping, and to a song that runs without DMX meanwhile."""
        self.output_arbiter()
        self.shows_tab.rejoin_output()

    def _register_output_maps(self):
        """Hand the open project's channel maps to the arbiter."""
        # Register channel maps from the config directly, so the
        # "fixtures visible" idle floor lights the rig as soon as
        # OUTPUT is on - previously the maps only arrived when a
        # playback controller initialized, and OUTPUT-before-PLAY
        # streamed an all-zero floor (found live against the NET-2,
        # 2026-07-13). Playback re-registers its own identical maps.
        try:
            from utils.artnet.dmx_manager import DMXManager
            self._output_arbiter.set_fixture_maps(
                DMXManager.build_fixture_maps(self.config), self.config)
        except Exception as e:
            from utils import user_warnings
            user_warnings.warn(
                f"Live output fixture maps could not be built; busk "
                f"output is degraded: {e}",
                category="output", once_key="arbiter-maps")

    def sync_output_rig(self):
        """Every output producer follows a rig edit (patch, models, mode,
        groups). They all keep channel maps from when they were built;
        this is the one place that refreshes them. A no-op while there is
        no output, and when nothing the output uses has changed."""
        if getattr(self, "_output_arbiter", None) is None:
            return
        from utils.artnet.arbiter import (
            artnet_targets_from_config, universe_mapping_from_config)
        from utils.artnet.dmx_manager import rig_fingerprint
        fingerprint = rig_fingerprint(self.config)
        if fingerprint == getattr(self, "_output_rig", None):
            return
        self._output_rig = fingerprint
        # First, while the arbiter still knows the numbers they went out on.
        self._output_arbiter.set_dark_universes(self.config.dark_universes())
        if not self._auto_holds_output():
            # A universe that came with the edit has a node and a number of
            # its own.
            self._output_arbiter.set_targets(
                artnet_targets_from_config(self.config))
            self._output_arbiter.set_universe_mapping(
                universe_mapping_from_config(self.config))
        self._sync_viewer_numbers()
        self.auto_tab.follow_rig_edit()
        if self.shows_tab.artnet_controller is not None:
            self.shows_tab.artnet_controller.update_fixtures()
        else:
            self._register_output_maps()
        self._live_intensity_binder.restage()
        self._live_movement_binder.restage()

    def _sync_live_shapes(self):
        """The output and running Live shapes follow what moved on the stage
        plan."""
        if getattr(self, "_output_arbiter", None) is not None:
            self._output_arbiter.stage_changed()
            self._live_movement_binder.follow_stage()

    def _push_live_masters(self):
        """Forward the Live tab's grandmaster and blackouts into the arbiter."""
        arbiter = getattr(self, "_output_arbiter", None)
        if arbiter is None:
            return
        state = self.live_tab.state
        arbiter.set_grandmaster(state.grandmaster)
        arbiter.set_dbo(state.dbo)
        groups = self.config.groups
        arbiter.set_blackout(state.blackout, [
            fixture for name in state.flash if name in groups
            for fixture in groups[name].fixtures])

    # -- LTC chase (docs/ltc-plan.md phase 3): the shell owns the
    # arm/disarm policy on the shared service, tabs only request and
    # display - the same ownership rule as the output arbiter.

    def ltc_service(self):
        """The one LTCInputService, created lazily (most sessions never
        chase timecode). Its signals feed the Live tab's SYNC chip."""
        if getattr(self, "_ltc_service", None) is None:
            from gui.ltc_input_service import LTCInputService
            self._ltc_service = LTCInputService(parent=self)
            self._ltc_last_tc_label = ""
            self._ltc_service.state_changed.connect(self._on_ltc_state)
            self._ltc_service.timecode.connect(self._on_ltc_timecode)
        return self._ltc_service

    def pause_look_layer(self):
        """The one PauseLookLayer (utils/artnet/pause_layer.py),
        created lazily; arm_ltc_chase installs it into the arbiter's
        pause slot, disarm clears and removes it. The shell owns the
        policy (WHEN a pause look shows - see _ltc_tick); the layer
        only renders."""
        if getattr(self, "_pause_look_layer", None) is None:
            from utils.artnet.pause_layer import PauseLookLayer
            self._pause_look_layer = PauseLookLayer(
                config_provider=lambda: self.config,
                scene_provider=lambda key:
                    self.scene_library.get_scene(key) if key else None)
        return self._pause_look_layer

    def _current_pause_look(self):
        """The pause look between songs: the ``pause_after`` of the
        setlist entry whose song the transport last loaded (the pause
        AFTER that song), falling back to the first entry's - so an
        armed chase before the first song already shows the pre-show
        look instead of the raw idle floor."""
        entries = getattr(self.config.setlist, "entries", None) or []
        if not entries:
            return None
        current = getattr(self.shows_tab, "current_song_name", None)
        for entry in entries:
            if entry.song == current:
                return entry.pause_after
        return entries[0].pause_after

    def ltc_chase_armed(self) -> bool:
        return getattr(self, "_ltc_timer", None) is not None

    def _on_chase_arm_requested(self, armed: bool):
        if armed:
            if getattr(self.config.setlist, "sync_mode", "") != "smpte":
                self.statusBar().showMessage(
                    QCoreApplication.translate("MainWindow", "Set the setlist sync mode to SMPTE on the "
                    "Structure tab before arming the chase"), 6000)
                self.structure_tab.set_chase_armed(False)
                self.live_tab.set_chase_armed(False)
                return
            if not self.arm_ltc_chase():
                self.structure_tab.set_chase_armed(False)
                self.live_tab.set_chase_armed(False)
        else:
            self.disarm_ltc_chase()

    def arm_ltc_chase(self) -> bool:
        """Start chasing incoming SMPTE: the desk becomes the transport
        master (manual Play disabled, STOP disarms). False when the
        audio input cannot be opened."""
        if self.ltc_chase_armed():
            return True
        service = self.ltc_service()
        service.device_hint = getattr(self.config.setlist,
                                      "sync_device", "")
        if not service.start():
            self.statusBar().showMessage(
                QCoreApplication.translate("MainWindow", "LTC input could not be opened - check the sync device "
                "in the Structure tab"), 6000)
            return False
        self._ltc_runner = None    # built once the incoming rate is known
        self.shows_tab.set_chase_armed(True, disarm=self.disarm_ltc_chase)
        self.structure_tab.set_chase_armed(True)
        self.live_tab.set_chase_armed(True)
        self.live_tab.set_sync_status("ltc", "no_signal")
        # The pause-look layer lives exactly as long as the chase is
        # armed: between songs the arbiter renders the entry's
        # pause_after (a song firing covers it - playback merges above
        # the pause slot), _ltc_tick drives activate/clear.
        self.output_arbiter().set_pause_look_layer(self.pause_look_layer())
        from PyQt6.QtCore import QTimer
        timer = QTimer(self)
        timer.setInterval(100)
        timer.timeout.connect(self._ltc_tick)
        timer.start()
        self._ltc_timer = timer
        self._sync_idle_policy(self.tabWidget.currentIndex())
        return True

    def disarm_ltc_chase(self):
        """Back to manual transport. Reached from the ARM chip and from
        the timeline's operator STOP - never from the runner."""
        timer = getattr(self, "_ltc_timer", None)
        if timer is None:
            return
        self._ltc_timer = None
        timer.stop()
        timer.deleteLater()
        self._ltc_runner = None
        if getattr(self, "_ltc_service", None) is not None:
            self._ltc_service.stop()
        self.shows_tab.set_chase_armed(False)
        self.structure_tab.set_chase_armed(False)
        self.live_tab.set_chase_armed(False)
        self.live_tab.set_sync_status("int")
        layer = getattr(self, "_pause_look_layer", None)
        if layer is not None:
            layer.clear()
            arbiter = getattr(self, "_output_arbiter", None)
            if arbiter is not None:
                arbiter.set_pause_look_layer(None)
                self._sync_idle_policy(self.tabWidget.currentIndex())

    def _ltc_tick(self):
        service = getattr(self, "_ltc_service", None)
        if service is None:
            return
        if getattr(self, "_ltc_runner", None) is None:
            # The entry timecodes parse at the DETECTED incoming rate,
            # so the runner waits for the decoder's verdict.
            rate = service.detected_rate()
            if rate is not None:
                from utils.timecode import SetlistTimecodeRunner
                self._ltc_runner = SetlistTimecodeRunner(
                    self.config.setlist,
                    self.shows_tab.chase_transport(),
                    duration_of=self._chase_song_duration,
                    rate=rate)
                self._ltc_setlist = self._setlist_signature()
        if self._ltc_runner is not None:
            signature = self._setlist_signature()
            if signature != self._ltc_setlist:
                self._ltc_setlist = signature
                self._ltc_runner.setlist = self.config.setlist
                self._ltc_runner.rebuild()
            self._ltc_runner.update(service.position())
        # Pause look policy: armed + no song playing = the current
        # entry's pause_after shows; a playing song clears it (playback
        # would cover it anyway - the pause slot merges below - but a
        # cleared layer also stops claiming groups the song leaves
        # unclaimed).
        layer = getattr(self, "_pause_look_layer", None)
        if layer is not None:
            if getattr(self.shows_tab, "is_playing", False):
                layer.clear()
            else:
                look = self._current_pause_look()
                if look is not None:
                    layer.activate(look)
                else:
                    layer.clear()

    def _setlist_signature(self) -> tuple:
        """Changes with everything the chase takes from the setlist:
        entries, triggers and the songs' lengths. Compared on every tick,
        so nothing that edits them has to know about the chase."""
        songs = self.config.songs
        return tuple(
            (id(entry), entry.song, entry.trigger.timecode,
             tuple((part.signature, part.bpm, part.num_bars, part.transition)
                   for part in getattr(songs.get(entry.song), "parts", ())))
            for entry in self.config.setlist.entries
            if entry.trigger.mode == "smpte")

    def _chase_song_duration(self, name: str) -> float:
        from timeline.song_structure import SongStructure
        song = self.config.songs.get(name)
        if song is None or not getattr(song, "parts", None):
            return 0.0
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        return structure.get_total_duration()

    def _on_ltc_state(self, state: str):
        if self.ltc_chase_armed():
            self.live_tab.set_sync_status(
                "ltc", state, getattr(self, "_ltc_last_tc_label", ""))

    def _on_ltc_timecode(self, label: str):
        self._ltc_last_tc_label = label
        if self.ltc_chase_armed():
            self.live_tab.set_sync_status("ltc", self._ltc_service.state(),
                                          label)

    def _sync_idle_policy(self, tab_index: int):
        """The shell owns the idle-floor policy: SETUP/SHOW keep the
        rig visible for authoring, the LIVE section idles to blackout
        (the pause look replaces blackout in v1.8). An armed chase is a
        show, whatever tab is open: dark between the songs, or the rig
        flashes white while the next one loads."""
        arbiter = getattr(self, "_output_arbiter", None)
        if arbiter is None:
            return
        from utils.artnet.arbiter import IDLE_BLACKOUT, IDLE_VISIBLE
        section = self.shell_nav.section_for_tab(tab_index) \
            if hasattr(self, "shell_nav") else None
        arbiter.set_idle_policy(
            IDLE_BLACKOUT if section == "live" or self.ltc_chase_armed()
            else IDLE_VISIBLE)

    def _create_tabs(self):
        """Create and integrate tab components"""
        # Undo for the rig: one list, because both tabs change the lamps.
        self.rig_undo = RigUndo(self.config, self)
        self.rig_undo.recorded.connect(self._keep_live_state)
        self.rig_undo.keep_aims_outside = self._keep_aims_outside
        self.rig_undo.stepped.connect(self._after_rig_step)

        # Create tab instances with shared configuration
        self.config_tab = ConfigurationTab(self.config, self)
        self.fixtures_tab = FixturesTab(self.config, self)
        self.stage_tab = StageTab(self.config, self)
        self.structure_tab = StructureTab(self.config, self)
        self.shows_tab = ShowsTab(self.config, self)
        self.auto_tab = AutoTab(self.config, self)
        self.live_tab = LiveTab(self.config, self)
        self.midi_tab = MidiTab(self.config, self.live_tab, self)

        self.stage_tab.share_rig_undo(self.rig_undo)
        self.fixtures_tab.share_rig_undo(self.rig_undo)
        self.fixtures_tab.active_layer = (
            lambda: self.stage_tab.stage_view.active_layer)
        for tab in (self.stage_tab, self.fixtures_tab):
            share_undo_keys(tab)
        self.stage_tab.stage_view.spot_renamed.connect(self._on_mark_renamed)
        self.stage_tab.stage_view.patch_changed.connect(
            self._on_fixtures_added_on_stage)
        self.stage_tab.morph_requested.connect(self.open_morph_screen)

        # LTC chase: the Structure tab's ARM CHASE chip only requests;
        # the SHELL arms/disarms (docs/ltc-plan.md phase 3).
        self.structure_tab.chase_arm_requested.connect(
            self._on_chase_arm_requested)
        self.live_tab.chase_arm_requested.connect(
            self._on_chase_arm_requested)

        # The Live tab's show strip drives the Shows tab's transport
        # (operator semantics: its STOP disarms an armed chase too).
        self.live_tab.set_show_transport(self.shows_tab.live_transport())

        # Replace placeholder tabs with actual tab widgets
        # The tab widget structure is created in Ui_MainWindow
        # We need to replace the placeholder widgets

        # Configuration tab (tab_config)
        layout = self.tab_config.layout()
        if layout:
            # Clear existing widgets
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            layout.deleteLater()

        # Set the config_tab as the layout/content
        new_layout = QtWidgets.QVBoxLayout(self.tab_config)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.config_tab)

        # Fixtures tab (tab)
        layout = self.tab.layout()
        if layout:
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            layout.deleteLater()

        new_layout = QtWidgets.QVBoxLayout(self.tab)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.fixtures_tab)

        # Stage tab (tab_stage) - already has StageView, update it
        # Stage tab already has a layout from setupStageTab, we'll replace it entirely
        if self.tab_stage.layout():
            old_layout = self.tab_stage.layout()
            while old_layout.count():
                item = old_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            old_layout.deleteLater()

        new_layout = QtWidgets.QVBoxLayout(self.tab_stage)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.stage_tab)

        # Structure tab (tab_structure)
        layout = self.tab_structure.layout()
        if layout:
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            layout.deleteLater()

        new_layout = QtWidgets.QVBoxLayout(self.tab_structure)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.structure_tab)

        # Shows tab (tab_2)
        layout = self.tab_2.layout()
        if layout:
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            layout.deleteLater()

        new_layout = QtWidgets.QVBoxLayout(self.tab_2)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.shows_tab)

        # Auto tab (tab_auto)
        layout = self.tab_auto.layout()
        if layout:
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            layout.deleteLater()

        new_layout = QtWidgets.QVBoxLayout(self.tab_auto)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.auto_tab)

        # Live tab (tab_live)
        layout = self.tab_live.layout()
        if layout:
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            layout.deleteLater()

        new_layout = QtWidgets.QVBoxLayout(self.tab_live)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.live_tab)

        # MIDI tab (tab_midi)
        new_layout = QtWidgets.QVBoxLayout(self.tab_midi)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.addWidget(self.midi_tab)

        # Create Riff Browser dockable panel
        self._create_riff_browser()

    def _create_riff_browser(self):
        """Create the riff browser dockable panel."""
        # Initialize riff library (effects) and scene library (whole-rig
        # looks) and hand both to the Live tab's library-backed pools.
        self.riff_library = RiffLibrary()
        self.scene_library = SceneLibrary()
        if hasattr(self, "live_tab"):
            self.live_tab.set_effect_library(self.riff_library)
            self.live_tab.set_scene_library(self.scene_library)
        # The board works from here on, also while its tab was never open.
        self.midi_tab.update_from_config()
        self.midi_tab.midi.start()

        # Create riff browser widget
        self.riff_browser = RiffBrowserWidget(self.riff_library, self)

        # Add as dock widget on the right side
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.riff_browser)

        # Start hidden - will be shown when Shows tab is activated
        self.riff_browser.hide()

        # Track collapsed state for persistence across tab switches
        self._riff_browser_collapsed = False

    def _create_undo_stack(self):
        """Create the undo list of the timeline and the Edit menu. The
        rig has a list of its own (gui/stage_undo.py)."""
        self.undo_stack = QUndoStack(self)

        # Create Edit menu if it doesn't exist
        if not hasattr(self, 'menuEdit'):
            self.menuEdit = QtWidgets.QMenu(QCoreApplication.translate("MainWindow", "Edit"), parent=self)
            # Menu order (user call 2026-07-23): File, Edit, View,
            # Tools, Settings, Help - Edit slots in before View.
            self.overflow_menu.insertMenu(self.menuView.menuAction(),
                                          self.menuEdit)

        # Undo / Redo: plain actions that follow the list of the shown tab
        # like createUndoAction's ("Undo <step>", enabled when there is
        # one). On the Timeline tab they go through the locked-song fence
        # first (v1.7): its list only holds edits of the current song.
        self.undo_action = self._make_undo_action(
            QCoreApplication.translate("MainWindow", "Undo"), False)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.menuEdit.addAction(self.undo_action)

        self.redo_action = self._make_undo_action(
            QCoreApplication.translate("MainWindow", "Redo"), True)
        # The key of the desktop first, the menu shows that one. Linux
        # desktops differ, and Ctrl+Y is what the hands know.
        redo_keys = [QKeySequence(QKeySequence.StandardKey.Redo)]
        redo_keys += [key for key in map(QKeySequence, ("Ctrl+Y",
                                                        "Ctrl+Shift+Z"))
                      if key not in redo_keys]
        self.redo_action.setShortcuts(redo_keys)
        self.redo_action.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        self.menuEdit.addAction(self.redo_action)

        # Connect clean state changed for save indicator (optional)
        self.undo_stack.cleanChanged.connect(self._on_undo_clean_changed)

        # Undo/redo mutate the runtime timeline lanes directly; without
        # this resync the config's timeline data drifts until the next
        # ordinary edit (and stale selections would dangle).
        self.undo_stack.indexChanged.connect(self._on_undo_index_changed)

        self._init_autosave()

    def _make_undo_action(self, prefix, forward: bool) -> QAction:
        action = QAction(prefix, self)

        def refresh(*_):
            # On a tab without a list the action names no step and stays
            # on, so that the key can say why nothing happens. The morph
            # screen has an undo of its own: two owners of one key and
            # neither answers. (A window that is taken down still changes
            # its pages.)
            if sip.isdeleted(self.undo_stack) \
                    or sip.isdeleted(self.rig_undo.stack):
                return
            stack = self._shown_history()
            if stack is None:
                step_text = ""
                on = self.page_stack.currentWidget() in (
                    self.home_screen, self.tabWidget)
            elif forward:
                step_text, on = stack.redoText(), stack.canRedo()
            else:
                step_text, on = stack.undoText(), stack.canUndo()
            # A single & of a name would underline the letter behind it.
            action.setText(f"{prefix} {step_text.replace('&', '&&')}"
                           if step_text else prefix)
            action.setEnabled(on)

        refresh()
        for stack in (self.undo_stack, self.rig_undo.stack):
            for changed in ((stack.canRedoChanged, stack.redoTextChanged)
                            if forward else
                            (stack.canUndoChanged, stack.undoTextChanged)):
                changed.connect(refresh)
        for changed in (self.tabWidget.currentChanged,
                        self.page_stack.currentChanged):
            changed.connect(refresh)
        action.triggered.connect(lambda: self._step_history(forward))
        return action

    def _shown_history(self):
        """The undo list of the shown tab, None on a tab without one."""
        if self.shows_tab.isVisibleTo(self):
            return self.undo_stack
        if self.stage_tab.isVisibleTo(self) \
                or self.fixtures_tab.isVisibleTo(self):
            return self.rig_undo.stack
        return None

    def _step_history(self, forward: bool) -> None:
        """Undo or redo on the shown tab. On the Timeline tab not while
        the open song is locked: the list only ever holds commands of that
        song (opening another one clears it), and it stays as it is until
        the unlock. On a tab without a list nothing happens: the step
        would be one nobody sees."""
        stack = self._shown_history()
        if stack is None:
            self.statusBar().showMessage(
                QCoreApplication.translate(
                    "MainWindow", "Undo and redo work on the Fixtures, "
                    "Stage and Timeline tabs. Nothing was changed."), 6000)
            return
        if stack is self.rig_undo.stack:
            (self.rig_undo.redo if forward else self.rig_undo.undo)()
            return
        shows_tab = self.shows_tab
        if shows_tab.is_current_song_locked():
            self.statusBar().showMessage(
                QCoreApplication.translate(
                    "MainWindow", "The song \"{0}\" is locked: unlock it "
                    "to undo or redo.").format(shows_tab.current_song_name),
                6000)
            return
        (stack.redo if forward else stack.undo)()

    def _after_rig_step(self, step, forward: bool) -> None:
        """Everything follows an undo or redo of the rig: the tabs, the 3D
        views, the running output and the marker for unsaved changes. The
        status bar names the step: the shown tab may not show it."""
        selected = self.stage_tab.stage_view.selected_models()
        patch = step.change.touches_patch()
        self._keep_live_state(step, forward)
        silent = self._restore_group_levels(step, forward)
        astray = [group for group in self._lost_positions(step, forward)
                  if group not in silent]
        if patch:
            # A lamp that is back may be patched to a universe that was
            # deleted meanwhile.
            self.config.ensure_universes_for_fixtures()
        self.fixtures_tab.follow_undo(step)
        self.stage_tab.follow_layer_names(step, forward)
        # Either way all items of the plan are new after this.
        if patch:
            self.on_groups_changed()
        else:
            self.stage_tab.update_from_config()
            self.sync_output_rig()
            self.on_visualizer_config_changed()
            self.shows_tab.refresh_viewer_feed()
        self.stage_tab.select_after_undo(step, selected)
        self._refresh_dirty_now()
        message = (QCoreApplication.translate("MainWindow", "Redone: {0}")
                   if forward else QCoreApplication.translate(
                       "MainWindow", "Undone: {0}")).format(step.text())
        if silent:
            message += " · " + QCoreApplication.translate(
                "MainWindow", "Not back on the Live tab: colour, effects and "
                "position of {0}").format(", ".join(silent))
        if astray:
            message += " · " + QCoreApplication.translate(
                "MainWindow", "Not back on the Live tab: position of {0}"
                ).format(", ".join(astray))
        self.statusBar().showMessage(message, 6000)

    def _keep_live_state(self, step, forward: bool = True) -> None:
        """A group that goes takes its levels on the Live and Auto tabs
        along, which are not in the project. The step keeps them: back at
        full, the group would be brighter than it was. A mark or element
        takes the positions of the groups that are at it along."""
        live = self.live_tab.state
        going = self._position_ids(step, forward, 0)
        if going:
            step.positions = {group: position for group, position
                              in live.positions.items() if position in going}
        for group in step.change.moves(forward, "groups")[0]:
            step.levels[group.name] = (
                live.submasters.get(group.name, 100),
                self.auto_tab.group_settings(group.name),
                live.drives(group.name))

    @staticmethod
    def _position_ids(step, forward: bool, coming: int) -> set:
        """The Live positions at the marks and elements that leave the
        project with the step (0) or come (1)."""
        return {mark_id(mark.name)
                for mark in step.change.moves(forward, "spots")[coming]} | {
            ELEMENT_PRESET_PREFIX + element.element_id for element
            in step.change.moves(forward, "stage_elements")[coming]}

    def _lost_positions(self, step, forward: bool) -> list:
        """The groups that were at a mark or element that comes back, and
        are at none now: the Live tab dropped it meanwhile."""
        back = self._position_ids(step, forward, 1)
        return [group for group, position in step.positions.items()
                if position in back and group in self.config.groups
                and group not in self.live_tab.state.positions]

    def _restore_group_levels(self, step, forward: bool) -> list:
        """The groups that come back get their levels before the output
        drives them. Returns those that stay without what ran on them on the
        Live tab: no light goes on because of an undo."""
        silent = []
        for group in step.change.moves(forward, "groups")[1]:
            if group.name not in step.levels:
                continue
            level, auto, driven = step.levels[group.name]
            self.live_tab.state.submasters[group.name] = level
            self.auto_tab.restore_group_settings(group.name, auto)
            if driven:
                silent.append(group.name)
        return silent

    def _on_undo_index_changed(self, _index: int) -> None:
        shows_tab = getattr(self, "shows_tab", None)
        if shows_tab is not None and hasattr(shows_tab,
                                             "on_undo_stack_changed"):
            shows_tab.on_undo_stack_changed()

    def _rebind_tabs_to_config(self):
        """Point every tab and 3D preview at the current self.config and
        refresh them. The one config-rebind ladder (used by file load and
        by crash recovery) - add new tabs here, nowhere else.

        Whatever drove the old rig stops first and the rig goes dark.
        OUTPUT stays off: only the operator lets another project drive
        the rig."""
        self.rig_undo.follow(self.config)       # another project: empty
        dmx_was_sent = self._stop_output_for_rebind()
        self._preload_fixture_definitions()

        self.fixtures_tab.config = self.config
        self.fixtures_tab.complete_config()

        self.config_tab.config = self.config
        self.config_tab.update_from_config()

        self.fixtures_tab.schedule_update()

        self.stage_tab.config = self.config
        self.stage_tab.update_from_config()

        self.structure_tab.config = self.config
        self.structure_tab.update_from_config()

        self.shows_tab.config = self.config
        self.shows_tab.mark_config_dirty()
        self.shows_tab.update_from_config()

        # Auto tab was bound to the old Configuration at construction; without
        # rebinding it keeps showing the previous session's fixtures.
        self.auto_tab.config = self.config
        self.auto_tab.update_from_config()

        # Live busking surface - refresh its SELECT tiles from the new
        # group set (no output engine wired yet).
        self.live_tab.config = self.config
        self.live_tab.update_from_config()
        self.midi_tab.config = self.config
        self.midi_tab.update_from_config()

        # Repaint all three embedded 3D previews with the new fixture set.
        self.on_visualizer_config_changed()
        self.shows_tab.refresh_viewer_feed()

        self._rebind_output(dmx_was_sent)

    def _stop_output_for_rebind(self) -> bool:
        """Stop the chase, the show and Auto, and black the old rig out
        at the addresses and node it was driven on. Returns whether DMX
        was being sent (OUTPUT read ON)."""
        arbiter = getattr(self, "_output_arbiter", None)
        dmx_was_sent = arbiter is not None and arbiter.running
        self.disarm_ltc_chase()
        self.shows_tab.release_output()
        self.auto_tab.stop_engine()
        if arbiter is not None and arbiter.running:
            arbiter.stop(blackout=True)
        return dmx_was_sent

    def _rebind_output(self, dmx_was_sent: bool) -> None:
        arbiter = getattr(self, "_output_arbiter", None)
        if arbiter is None:
            return
        # Same names or addresses, but other fixture objects.
        self._output_rig = None
        arbiter.forget_universes()
        self.output_arbiter()       # node, universes and channel maps
        self.sync_output_rig()
        if dmx_was_sent:
            # As if switched off by hand: PLAY does not send either.
            self.shows_tab.artnet_enabled = False
            # No timeout: a dialog may still cover the status bar.
            self.statusBar().showMessage(self._output_off_text())
        self._update_toolbar_status()

    @staticmethod
    def _output_off_text() -> str:
        return QCoreApplication.translate(
            "MainWindow", "OUTPUT is off: another project was opened. "
            "Switch it on to send DMX to the rig.")

    def _clear_autosave(self):
        """Drop the crash-recovery backup (and the pointer to it) after a
        real save, so a later crash offers no stale recovery."""
        if hasattr(self, "_autosave"):
            # A write under way would put an older state back afterwards.
            worker = self._autosave_worker
            if worker is not None:
                worker.wait()
            self._autosave.clear()
        from utils.app_settings import app_settings
        app_settings().remove("autosave/last_project")
        # Every real save lands here: reset the dirty-marker baseline.
        self._mark_config_clean()

    def _config_snapshot_bytes(self):
        """The whole config as pickle bytes - ONE fast pass (~10 ms on
        a real project) that serves both the dirty fingerprint and the
        autosave worker's snapshot. Raises when something unpicklable
        was attached to the config; callers fall back."""
        import pickle
        return pickle.dumps(self.config, 5)

    def _config_fingerprint(self):
        """A value that changes when the config content changes, for
        the autosave and the dirty marker. Pickle-based since the
        2026-07-16 performance pass (the asdict+repr walk cost ~50 ms
        per tick on a real project - a visible periodic stutter on
        older machines; pickle does the same full-content walk in C)."""
        try:
            return hash(self._config_snapshot_bytes())
        except Exception:
            logger.debug("Config snapshot failed; fingerprinting via repr", exc_info=True)
            from dataclasses import asdict
            try:
                return hash(repr(asdict(self.config)))
            except Exception:
                return None

    # -- dirty marker (Reaper-style " *" on the topbar filename + window
    # title). Truth = the content fingerprint differs from the last
    # MANUAL save/load; the undo stack is NOT the source (most edit
    # paths never push undo commands), and autosave backups do not
    # count as saves (they are crash recovery).

    def _mark_config_clean(self):
        """Remember the just-persisted content as the clean baseline."""
        self._saved_fingerprint = self._config_fingerprint()
        self._dirty_cache = False
        self._dirty_ticks = 0
        # A number typed on after this is a step of its own.
        self.rig_undo.stack.setClean()
        self._refresh_dirty_marker(False)

    def is_config_dirty(self) -> bool:
        """Does the live config differ from what was last manually
        saved or loaded? (Recomputes the fingerprint - use
        _dirty_for_tick on hot paths.)"""
        saved = getattr(self, "_saved_fingerprint", None)
        if saved is None:
            return False   # no baseline yet (early startup)
        return self._config_fingerprint() != saved

    def _dirty_for_tick(self) -> bool:
        """The 1 s status tick's throttled view: the fingerprint hashes
        the whole config, so recompute at most every 5th tick. Save,
        load and undo boundaries refresh immediately instead."""
        self._dirty_ticks = getattr(self, "_dirty_ticks", 0) - 1
        if self._dirty_ticks < 0:
            self._dirty_cache = self.is_config_dirty()
            self._dirty_ticks = 4
        return getattr(self, "_dirty_cache", False)

    def _refresh_dirty_marker(self, dirty: bool):
        title = self.windowTitle()
        if dirty and not title.endswith(" *"):
            self.setWindowTitle(title + " *")
        elif not dirty and title.endswith(" *"):
            self.setWindowTitle(title[:-2])

    def _init_autosave(self):
        """Crash-recovery autosave: every few seconds, unsaved changes are
        written to a sidecar backup next to the project (Reaper-style).
        Ctrl+S clears it; a crash leaves it for recovery on next launch
        (see utils/autosave.py and _do_load_configuration)."""
        from utils.autosave import AutosaveManager
        self._autosave_worker = None
        self._autosave = AutosaveManager(
            save_fn=self._autosave_write_async,
            fingerprint_fn=self._config_fingerprint,
            current_path=lambda: self.config_path)
        self._autosave.prime()
        self._mark_config_clean()
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(15000)  # 15 seconds
        self._autosave_timer.timeout.connect(self._autosave_tick)
        self._autosave_timer.start()
        # After the window is up, offer to recover a previous session that
        # ended (crashed) with unsaved changes.
        QTimer.singleShot(300, self._offer_launch_recovery)

    def _autosave_write_async(self, path):
        """The autosave's save_fn: snapshot on the UI thread (a ~10 ms
        pickle), serialize + write on a worker (utils.autosave.
        write_snapshot; the YAML dump of a real project is the part
        that used to freeze the UI for near a second every 15 s -
        2026-07-16 performance pass).

        Backpressure: while a previous write is still running, raise
        OSError so the manager treats this tick as a failed write and
        retries next tick. An unpicklable config (something transient
        attached at runtime) falls back to the old synchronous save -
        the backup must never silently stop happening."""
        worker = self._autosave_worker
        if worker is not None and worker.isRunning():
            raise OSError("autosave writer still busy")
        try:
            snapshot = self._config_snapshot_bytes()
        except Exception:
            logger.debug("Config snapshot failed; autosaving synchronously", exc_info=True)
            self.config.write_copy(path)
            return
        from PyQt6.QtCore import QThread

        class _Writer(QThread):
            def __init__(self, data, dest, parent=None):
                super().__init__(parent)
                self._data = data
                self._dest = dest

            def run(self):
                from utils.autosave import write_snapshot
                try:
                    write_snapshot(self._data, self._dest)
                except Exception as exc:   # next content change retries
                    import logging
                    logging.getLogger("lichtmaschine.autosave").warning(
                        "autosave write failed: %s", exc)

        self._autosave_worker = _Writer(snapshot, path, parent=self)
        self._autosave_worker.start()

    def _autosave_tick(self):
        """Timer tick: back up if changed, and remember which project the
        unsaved work belongs to so it can be recovered at next launch
        (empty string == an unsaved, never-saved project)."""
        if self._autosave.maybe_backup() is not None:
            from utils.app_settings import app_settings
            app_settings().setValue("autosave/last_project",
                                    self.config_path or "")

    def _offer_launch_recovery(self):
        """At launch, if the last session left unsaved changes, offer to
        recover them into the current (still empty) session."""
        from PyQt6.QtWidgets import QMessageBox
        from utils.app_settings import app_settings
        from utils.autosave import autosave_dir, find_recoverable

        # Only when nothing has been opened/edited yet this launch.
        if self.config_path or self.config.fixtures or self.config.universes \
                or self.config.groups or self.config.songs:
            return
        last = app_settings().value("autosave/last_project", "", type=str)
        backup = find_recoverable(last or None, autosave_dir())
        if not backup:
            return
        resp = QMessageBox.question(
            self, QCoreApplication.translate("MainWindow", "Recover unsaved changes"),
            QCoreApplication.translate("MainWindow", "Unsaved changes from your last session were found.\n\n"
            "Recover them?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if resp != QMessageBox.StandardButton.Yes:
            return
        self.config = Configuration.load(backup)
        if hasattr(self, "_autosave"):
            self._autosave.adopt(backup)
        self.config_path = last or None  # None keeps it an untitled project
        self._seen_file.remember(self.config_path)
        self._rebind_tabs_to_config()
        # Leave it dirty (no prime) so the recovered work keeps autosaving
        # until the user saves it. Show the tab pages instead of Home.
        if hasattr(self, "show_pages"):
            self.show_pages()

    def _on_undo_clean_changed(self, clean: bool):
        """An undo boundary is a cheap moment to refresh the dirty
        marker immediately. The ``clean`` argument is deliberately
        ignored: the undo stack only covers timeline block edits and is
        cleared on song switch, so it is NOT the truth about unsaved
        changes - the content fingerprint is."""
        self._refresh_dirty_now()

    def _refresh_dirty_now(self) -> None:
        self._dirty_cache = self.is_config_dirty()
        self._dirty_ticks = 4
        self._refresh_dirty_marker(self._dirty_cache)

    def get_undo_stack(self) -> QUndoStack:
        """Get the application's undo stack."""
        return self.undo_stack

    def _connect_signals(self):
        """Connect application-level signals"""
        # Toolbar actions
        self.saveAction.triggered.connect(self.save_configuration)
        self.loadAction.triggered.connect(self.load_configuration)
        self.importWorkspaceAction.triggered.connect(self.import_workspace)
        self.createWorkspaceAction.triggered.connect(self.create_workspace)

        # Status toggle button clicks
        self.artnet_toggle_btn.clicked.connect(self._toggle_artnet)
        self.tcp_toggle_btn.clicked.connect(self._toggle_tcp)

        # File menu actions
        self.actionSaveConfig.triggered.connect(self.save_configuration)
        self.actionSaveConfigAs.triggered.connect(self.save_configuration_as)
        self.actionLoadConfig.triggered.connect(self.load_configuration)
        self.actionImportShowStructure.triggered.connect(self.import_show_structure_file)
        self.actionExportShowStructure.triggered.connect(self.export_show_structure_file)
        self.actionImportFixtureList.triggered.connect(self.import_fixture_list_file)
        self.actionExportFixtureList.triggered.connect(self.export_fixture_list_file)
        self.actionImportCsvTable.triggered.connect(self.import_csv_lighting_table)
        self.actionImportShowsFromConfig.triggered.connect(self.import_shows_from_config_file)
        self.actionImportLegacyCsv.triggered.connect(self.import_legacy_csv_songs)
        self.actionMorphToVenue.triggered.connect(self.open_morph_screen)
        self.actionNewFromTemplate.triggered.connect(self.new_from_template)
        self.actionImportWorkspace.triggered.connect(self.import_workspace)
        self.actionCreateWorkspace.triggered.connect(self.create_workspace)
        self.actionExit.triggered.connect(self.close)

        # Tab change handler
        self.tabWidget.currentChanged.connect(self._on_tab_changed)

        # Tools menu actions
        self.actionConvertMovementTargets.triggered.connect(
            self.convert_movement_targets)
        self.actionVenuePreflight.triggered.connect(
            self.open_venue_preflight)
        self.actionRenderToVideo.triggered.connect(self.render_to_video)

        # Settings menu actions
        self.actionAudioSettings.triggered.connect(self.open_audio_settings)
        self.actionLibraryPaths.triggered.connect(self.open_library_paths)
        self.actionGDTFShareAccount.triggered.connect(
            self.open_gdtf_share_account)

        # Hidden deep setting: canvas sub-lane purpose labels in the Show
        # Timeline. Reflect the persisted state in the check box, then
        # persist + repaint on toggle.
        from utils.app_settings import app_settings
        self.actionShowSublaneLabels.setChecked(
            app_settings().value(
                "timeline/show_sublane_labels", True, type=bool))
        self.actionShowSublaneLabels.toggled.connect(
            self._on_toggle_sublane_labels)
        from visualizer import lamp_drawing
        self.actionFasterLamps.setChecked(lamp_drawing.together())
        # The environment (LAMP_DRAWING) goes before the setting.
        self.actionFasterLamps.setEnabled(lamp_drawing.forced() is None)
        self.actionFasterLamps.toggled.connect(self._on_toggle_faster_lamps)

        # View menu actions
        self.actionToggleFullscreen.triggered.connect(self._toggle_fullscreen)
        self.actionScreensaver.triggered.connect(self._start_screensaver)
        self.actionThemeDark.triggered.connect(lambda: self._set_theme("dark"))
        self.actionThemeLight.triggered.connect(lambda: self._set_theme("light"))
        # Reflect the active theme in the menu's check state.
        from gui.theme_manager import ThemeManager
        active = ThemeManager().current() or "dark"
        if active == "light":
            self.actionThemeLight.setChecked(True)
        else:
            self.actionThemeDark.setChecked(True)
        self._init_language_menu()

        # Ctrl+L focuses the embedded Auto tab (index 5) — the auto-DJ
        # audio-reactive lighting mode. Was originally a separate "Live
        # Mode" window opened from a "Live" menu before being folded in
        # as the sixth tab. Renamed from "Live" to "Auto" since the
        # engine is the auto-generation pipeline driven by live audio
        # rather than a generic "live mode".
        self.actionGotoAuto = QAction(QCoreApplication.translate("MainWindow", "Auto Mode"), self)
        self.actionGotoAuto.setShortcut("Ctrl+L")
        self.actionGotoAuto.triggered.connect(
            lambda: self._go_to_tab(5)
        )
        self.addAction(self.actionGotoAuto)

        # Help menu actions
        self.actionOpenLogFolder.triggered.connect(self.open_log_folder)
        self.actionDiagnostics.triggered.connect(self.open_diagnostics)
        self.actionWarnings.triggered.connect(self.open_warnings)
        self.actionAbout.triggered.connect(self.show_about)

        # Home screen quick actions + recents + checklist
        self.home_screen.new_from_template_requested.connect(self.new_from_template)
        self.home_screen.open_requested.connect(self.load_configuration)
        self.home_screen.recent_requested.connect(self.open_recent_config)
        self.home_screen.go_to_screen.connect(self._go_to_tab)
        from utils.app_settings import recent_configs
        self.home_screen.refresh(recent_configs())
        self.home_screen.refresh_checklist(self.config)

    def _go_to_tab(self, index):
        """Show a tab, from Home or the morph screen too. With the tab
        that was open last the index does not change, and the shell would
        not hear of it."""
        self.tabWidget.setCurrentIndex(index)
        self.show_pages()

    def _on_tab_changed(self, index):
        """Handle tab change - notify tabs of activation/deactivation."""
        try:

            # Map tab indices to tab widgets (check actual attribute names)
            tab_map = {}

            # Try to get the actual tab widgets
            if hasattr(self, 'config_tab'):
                tab_map[0] = self.config_tab
            if hasattr(self, 'fixtures_tab'):
                tab_map[1] = self.fixtures_tab
            if hasattr(self, 'stage_tab'):
                tab_map[2] = self.stage_tab
            if hasattr(self, 'structure_tab'):
                tab_map[3] = self.structure_tab
            if hasattr(self, 'shows_tab'):
                tab_map[4] = self.shows_tab
            if hasattr(self, 'auto_tab'):
                tab_map[5] = self.auto_tab
            if hasattr(self, 'live_tab'):
                tab_map[6] = self.live_tab
            if hasattr(self, 'midi_tab'):
                tab_map[7] = self.midi_tab
                # Marks and stage elements may have changed on the way.
                if index != 7:
                    self.midi_tab.midi.follow_project()

            # Call on_tab_deactivated on the previous tab
            if hasattr(self, '_current_tab_index') and self._current_tab_index in tab_map:
                prev_tab = tab_map[self._current_tab_index]
                if prev_tab and hasattr(prev_tab, 'on_tab_deactivated'):
                    prev_tab.on_tab_deactivated()

            # Store current tab index
            self._current_tab_index = index

            # Call on_tab_activated on the newly activated tab
            if index in tab_map:
                tab = tab_map[index]
                if tab and hasattr(tab, 'on_tab_activated'):
                    tab.on_tab_activated()

            # Show/hide riff browser based on tab (only visible in Shows tab = index 4)
            self._update_riff_browser_visibility(index)

            # Contextual statusbar hint for the new screen.
            self._update_status_hint(index)

            # The output arbiter's idle floor follows the shell section
            # (editor visible, LIVE blackout). No-op until output is
            # first enabled (no arbiter exists before that).
            self._sync_idle_policy(index)
            self._sync_live_shapes()
            # A number typed on the Setup tab.
            self._sync_viewer_numbers()

        except Exception as e:
            logger.exception(f"_on_tab_changed failed: {e}")

    def _update_riff_browser_visibility(self, tab_index: int):
        """Show or hide the global riff-browser dock based on the current
        tab.

        The Shows tab now hosts an inline ``RiffBrowserPanel`` under the
        embedded visualizer (see ``shows_tab.setup_ui``), so the global
        dock would just be a duplicate when the user is on Shows. Keep
        the dock hidden in that case. No other tab uses the riff browser
        today, so the dock effectively stays hidden across the whole app
        — it sticks around only as a reusable home if a future tab wants
        a free-floating one.
        """
        if not hasattr(self, 'riff_browser'):
            return
        # Save the collapsed state if the dock was visible, then hide.
        if self.riff_browser.isVisible():
            self._riff_browser_collapsed = self.riff_browser.is_collapsed()
        self.riff_browser.hide()

    def _on_mark_renamed(self, old_name: str, new_name: str):
        """The config follows a mark's new name by itself; these are the
        holders outside it."""
        from timeline_ui import effect_clipboard
        from timeline_ui.undo_commands import light_blocks_in_history
        self.shows_tab.retarget_spot(old_name, new_name)
        retarget_spot(light_blocks_in_history(self.undo_stack),
                      old_name, new_name)
        effect_clipboard.retarget_spot(old_name, new_name)
        self.live_tab.state.rename_mark(old_name, new_name)

    def _keep_aims_outside(self, names):
        """What outside the project aims at a mark of these names, for the
        undo of a rename. Returns what puts it back once the first name is
        the mark's again: the others may have aimed at the second one."""
        from timeline_ui import effect_clipboard
        from timeline_ui.undo_commands import light_blocks_in_history
        aims = aims_in(light_blocks_in_history(self.undo_stack))
        for widget in self.shows_tab.lane_widgets:
            aims += aims_in(widget.lane.light_blocks)
        aims += [(block, "target_spot_name")
                 for block in effect_clipboard.copied_movements()]
        aims = [(table, key, table[key]) for table, key in aims
                if table.get(key) in names]
        live = self.live_tab.state
        ids = list(map(mark_id, names))
        positions = {group: position for group, position
                     in live.positions.items() if position in ids}

        def put_back():
            with TIMELINE_EDIT_LOCK:
                for table, key, name in aims:
                    if table.get(key) == names[0]:
                        table[key] = name
            changed = {group: position for group, position
                       in positions.items()
                       if live.positions.get(group) == ids[0] != position}
            if changed:
                live.positions = {**live.positions, **changed}
                live.state_changed.emit()
        return put_back

    def on_groups_changed(self):
        """Coordinate updates when fixture groups change

        Called by FixturesTab when groups are modified.
        Propagates changes to dependent tabs (Stage, Structure, Shows and
        Live).
        """
        self.stage_tab.update_from_config()
        self.structure_tab.update_from_config()
        # Use lightweight update for shows tab - only update lane group combos
        # instead of recreating all lanes (major performance improvement)
        self.shows_tab.update_fixture_groups_only()
        # Before the output: what ran on a deleted group ends with it.
        self.live_tab.update_from_config()
        self.midi_tab.update_from_config()
        self.sync_output_rig()
        # Auto tab's embedded visualizer otherwise wouldn't see new
        # fixtures until the user manually activates the tab — push the
        # current config now so its 3D preview stays in sync.
        self.on_visualizer_config_changed()
        self.shows_tab.refresh_viewer_feed()

    def _on_fixtures_added_on_stage(self):
        """Copies made on the plan: the table has them too."""
        self.fixtures_tab.update_from_config(force=True)
        self.on_groups_changed()

    def on_visualizer_config_changed(self):
        """Refresh every embedded 3D preview with the current config.

        Stage / Shows / Auto each own their own ``EmbeddedVisualizer``
        and historically each tab refreshed only its own on its own
        triggers — so changing stage dimensions in Stage tab left the
        Shows/Auto previews stale, and adding fixtures in Fixtures tab
        left Auto's preview stale, until the user manually activated
        the affected tab.

        This central push is called from any place that mutates the
        config in a way the previews care about: stage dims, fixture
        moves, fixture add/remove. ``EmbeddedVisualizer.set_config`` is
        idempotent and cheap (RenderEngine batches GL state internally),
        so calling it on every tab on every change is fine.
        """
        self._sync_live_shapes()
        for tab_attr in ("stage_tab", "shows_tab", "auto_tab"):
            tab = getattr(self, tab_attr, None)
            if tab is None:
                continue
            vis = getattr(tab, "embedded_visualizer", None)
            if vis is None:
                continue
            try:
                vis.set_config(self.config)
            except Exception as e:
                # Don't let one tab's visualizer failure block the
                # others — log and keep going.
                logger.warning(f"{tab_attr} embedded visualizer refresh failed: {e}", exc_info=True)

    def on_show_selected(self, show_name: str, source_tab: str):
        """Coordinate show selection across tabs.

        Called when a show is selected in either Structure or Shows tab,
        and when the Structure tab created, renamed or deleted one.
        Syncs the selection to the other tab. An armed LTC chase or a
        running show keeps its song: the Shows tab then only catches up
        with the change and does not follow the selection.

        Args:
            show_name: Name of the selected show
            source_tab: Which tab triggered the selection ('structure' or 'shows')
        """
        if source_tab == 'shows':
            if self.ltc_chase_armed():
                return   # song changes come from the desk, mid-show
            # Update structure tab to match
            if self.structure_tab.show_combo.currentText() != show_name:
                self.structure_tab.show_combo.blockSignals(True)
                self.structure_tab.show_combo.setCurrentText(show_name)
                self.structure_tab.show_combo.blockSignals(False)
                self.structure_tab._load_show(show_name)
        elif source_tab == 'structure':
            # The sync never emits a selection, so nothing bounces back.
            follow = not (self.shows_tab.is_playing or self.ltc_chase_armed())
            self.shows_tab.sync_from_config(select=show_name if follow else "")

    def _init_language_menu(self) -> None:
        """View > Language: the languages this copy has a catalog for. A
        source checkout without compiled catalogs has only English, and
        then there is nothing to pick."""
        from PyQt6.QtGui import QAction, QActionGroup
        from utils.translations import available_languages, chosen_language
        languages = available_languages()
        if len(languages) < 2:
            return
        self.menuLanguage = QtWidgets.QMenu(QCoreApplication.translate(
            "MainWindow", "Language"), parent=self.menuView)
        self.languageActionGroup = QActionGroup(self)
        self.languageActionGroup.setExclusive(True)
        chosen = chosen_language()
        for code, name in languages.items():
            action = QAction(name, self)      # each in its own language
            action.setCheckable(True)
            action.setChecked(code == chosen)
            action.setData(code)
            self.languageActionGroup.addAction(action)
            self.menuLanguage.addAction(action)
        self.languageActionGroup.triggered.connect(
            lambda action: self._set_language(action.data()))
        self.menuView.insertMenu(self.menuTheme.menuAction(),
                                 self.menuLanguage)

    def _set_language(self, language: str) -> None:
        """Keep the choice. Texts are translated when they are built, so
        it shows from the next start on."""
        from utils.app_settings import app_settings
        app_settings().setValue("ui/language", language)
        self.statusBar().showMessage(QCoreApplication.translate(
            "MainWindow", "The language changes at the next start."), 8000)

    def _write_tabs_to_config(self) -> None:
        """Let every tab write what it still holds to the config."""
        # First: the Fixtures tab sorts groups by the places.
        self.stage_tab.take_typed_places()
        self.fixtures_tab.take_typed()
        self.config_tab.save_to_config()
        self.fixtures_tab.save_to_config()
        self.stage_tab.save_to_config()
        self.structure_tab.save_to_config()
        self.shows_tab.save_to_config()

    def _may_leave_project(self, lead: str = "") -> bool:
        """Ask Save / Don't Save / Cancel before unsaved work goes away
        (another project, or the app closes). False: stay here.

        Args:
            lead: a sentence that says why the project closes
        """
        try:
            self._write_tabs_to_config()
        except Exception:
            # Ask with what the config has; the app must stay closable.
            logger.exception("Could not collect the edits of the tabs")
        if not self.is_config_dirty():
            return True
        name = os.path.basename(self.config_path) if self.config_path \
            else QCoreApplication.translate("MainWindow", "Untitled project")
        text = QCoreApplication.translate(
            "MainWindow", "\"{0}\" has changes that are not saved.\n\n"
            "Save them?").format(name)
        buttons = QMessageBox.StandardButton
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(QCoreApplication.translate(
            "MainWindow", "Unsaved Changes"))
        box.setText(f"{lead}\n\n{text}" if lead else text)
        box.setStandardButtons(
            buttons.Save | buttons.Discard | buttons.Cancel)
        box.button(buttons.Discard).setText(QCoreApplication.translate(
            "MainWindow", "Don't Save"))
        box.setDefaultButton(buttons.Save)
        box.setEscapeButton(buttons.Cancel)
        answer = box.exec()
        if answer == buttons.Save:
            return self.save_configuration(quiet=True)
        if answer == buttons.Discard:
            # Nor offer it as recovered work next time.
            self._clear_autosave()
            return True
        return False

    def save_configuration(self, *, quiet: bool = False) -> bool:
        """Save the project; True when it was written.

        Args:
            quiet: no message on success (another step follows)
        """
        try:
            # Save all tabs to configuration
            self._write_tabs_to_config()

            # Prompt for file path if not set
            if not self.config_path:
                file_path, _ = QFileDialog.getSaveFileName(
                    self,
                    QCoreApplication.translate("MainWindow", "Save Project"),
                    "",
                    app_identity.project_save_filter()
                )
                if not file_path:
                    return False
                self.config_path = app_identity.ensure_project_ext(file_path)
            elif self._seen_file.changed_outside(self.config_path):
                answer = self._ask_about_outside_change()
                if answer == QMessageBox.StandardButton.Save:
                    return self.save_configuration_as()
                if answer != QMessageBox.StandardButton.Yes:
                    return False

            # Save configuration
            self._carry_audio_bundle(self.config_path)
            self.config.save(self.config_path)
            self._seen_file.remember(self.config_path)
            self._clear_autosave()
            self.structure_tab.delete_unused_audio()
            self._record_recent_config(self.config_path)
            if not quiet:
                QMessageBox.information(
                    self,
                    QCoreApplication.translate("MainWindow", "Success"),
                    QCoreApplication.translate("MainWindow", "Project saved to {0}").format(self.config_path)
                )
            logger.info(f"Configuration saved to {self.config_path}")
            return True

        except Exception as e:
            QMessageBox.critical(
                self,
                QCoreApplication.translate("MainWindow", "Error"),
                QCoreApplication.translate("MainWindow", "The project could not be saved: {0}").format(str(e))
            )
            logger.exception(f"Error saving configuration: {e}")
            return False

    def _ask_about_outside_change(self):
        """Another window or program wrote the project file since it was
        read here. Save: under another name (loses nothing, the default),
        Yes: overwrite the other change, Cancel."""
        buttons = QMessageBox.StandardButton
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(QCoreApplication.translate(
            "MainWindow", "Project Changed on Disk"))
        box.setText(QCoreApplication.translate(
            "MainWindow", "\"{0}\" was changed by another window or program "
            "since you opened it.\n\n"
            "Overwriting it loses those changes.").format(
                os.path.basename(self.config_path)))
        box.setStandardButtons(buttons.Save | buttons.Yes | buttons.Cancel)
        box.button(buttons.Save).setText(QCoreApplication.translate(
            "MainWindow", "Save As..."))
        box.button(buttons.Yes).setText(QCoreApplication.translate(
            "MainWindow", "Overwrite"))
        box.setDefaultButton(buttons.Save)
        box.setEscapeButton(buttons.Cancel)
        return box.exec()

    def _name_bundled_audio(self) -> None:
        """Old projects refer to files of their own bundle by full path;
        everything newer uses the name."""
        from utils.audio_bundle import bundled_audio_of
        bundle_dir = self.config.audio_bundle_dir()
        for song in self.config.songs.values():
            path = bundled_audio_of(song, bundle_dir)
            if path:
                song.timeline_data.audio_file_path = os.path.basename(path)

    def _carry_audio_bundle(self, new_path: str) -> None:
        """Before a save into another folder: songs name their audio by
        basename, looked up next to the project file, so the files have
        to come along."""
        from utils import user_warnings
        from utils.audio_bundle import bundle_audio_file, resolve_audio_file
        old_dir = self.config.audio_bundle_dir()
        new_folder = os.path.dirname(os.path.abspath(new_path))
        old_file = getattr(self.config, "_loaded_from", None)
        if not old_dir or (old_file
                           and os.path.dirname(old_file) == new_folder):
            return
        new_dir = os.path.join(new_folder, "audiofiles")
        for song in self.config.songs.values():
            reference = song.timeline_data.audio_file_path \
                if song.timeline_data else None
            source = resolve_audio_file(reference, old_dir) \
                if reference else None
            # A file outside the bundle keeps its absolute path.
            if not source or os.path.dirname(source) != old_dir:
                continue
            try:
                os.makedirs(new_dir, exist_ok=True)
                song.timeline_data.audio_file_path = bundle_audio_file(
                    source, new_dir)
            except OSError as e:
                user_warnings.warn(
                    f"Audio file could not be copied along to the new "
                    f"project folder: {source}: {e}", category="audio")

    def _record_recent_config(self, path: str) -> None:
        """Track a config for the Home screen recents and refresh it
        (including the FROM ZERO TO SHOW checklist states)."""
        from utils.app_settings import recent_configs, record_recent_config
        try:
            record_recent_config(path)
            if hasattr(self, "home_screen"):
                self.home_screen.refresh(recent_configs())
                self.home_screen.refresh_checklist(self.config)
        except Exception as e:
            logger.warning(f"recent configs: {e}", exc_info=True)

    def open_recent_config(self, path: str):
        """Open a config picked from the Home screen recent list."""
        if not os.path.isfile(path):
            QMessageBox.warning(self, QCoreApplication.translate("MainWindow", "File missing"),
                                QCoreApplication.translate("MainWindow", "The file no longer exists:\n{0}").format(path))
            self._record_recent_config(self.config_path or "")
            return
        if not self._may_leave_project():
            return
        # Same deferred load flow as File > Open Project.
        self._pending_config_path = path
        from PyQt6.QtWidgets import QApplication
        dialog = self.progress_manager.start_modal(
            QCoreApplication.translate("MainWindow", "Opening Project"), QCoreApplication.translate("MainWindow", "Opening file..."), maximum=8)
        for _ in range(5):
            QApplication.processEvents()
        if dialog:
            dialog.repaint()
            QApplication.processEvents()
        QTimer.singleShot(100, self._do_load_configuration)

    def open_project_on_launch(self, path: str):
        """Open a project handed to the app at startup: a command-line
        path, or a file the OS passed us from a .lms double-click. Uses
        the same deferred load flow as the recent list; setting the
        project path here also suppresses the crash-recovery prompt (it
        only fires on an untouched session)."""
        self.open_recent_config(path)

    def save_configuration_as(self) -> bool:
        """Save configuration to a new YAML file (always prompts for
        location); True when it was written."""
        try:
            # Save all tabs to configuration
            self._write_tabs_to_config()

            # Always prompt for file path
            default_dir = os.path.dirname(self.config_path) if self.config_path else ""
            file_path, _ = QFileDialog.getSaveFileName(
                self,
                QCoreApplication.translate("MainWindow", "Save Project As"),
                default_dir,
                app_identity.project_save_filter()
            )
            if not file_path:
                return False

            # Update the current config path to the new location
            self.config_path = app_identity.ensure_project_ext(file_path)

            # Save configuration
            self._carry_audio_bundle(self.config_path)
            self.config.save(self.config_path)
            self._seen_file.remember(self.config_path)
            self._clear_autosave()
            self.structure_tab.delete_unused_audio()
            self._record_recent_config(self.config_path)
            QMessageBox.information(
                self,
                QCoreApplication.translate("MainWindow", "Success"),
                QCoreApplication.translate("MainWindow", "Project saved to {0}").format(self.config_path)
            )
            logger.info(f"Configuration saved to {self.config_path}")
            return True

        except Exception as e:
            QMessageBox.critical(
                self,
                QCoreApplication.translate("MainWindow", "Error"),
                QCoreApplication.translate("MainWindow", "The project could not be saved: {0}").format(str(e))
            )
            logger.exception(f"Error saving configuration: {e}")
            return False

    def new_from_template(self):
        """File -> New from Template: start a project from a starter rig.

        Copy-then-open, never open-in-place: the chosen template (rig
        only, or rig + demo show + audio) is copied to a user-picked
        location and THAT file becomes the project, so Ctrl+S can never
        overwrite a bundled template or write into the install dir.
        """
        from utils.templates import list_templates, instantiate_template

        templates = list_templates()
        if not templates:
            QMessageBox.warning(
                self, QCoreApplication.translate("MainWindow", "No Templates"),
                QCoreApplication.translate("MainWindow", "No starter rigs found (demos/rigs/ is missing).")
            )
            return

        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(QCoreApplication.translate("MainWindow", "New Project from Template"))
        dialog.resize(560, 380)
        layout = QtWidgets.QVBoxLayout(dialog)

        layout.addWidget(QtWidgets.QLabel(QCoreApplication.translate("MainWindow", "Choose a starter rig:")))
        template_list = QtWidgets.QListWidget()
        for template in templates:
            item = QtWidgets.QListWidgetItem(
                QCoreApplication.translate("MainWindow", "{0}  ({1} fixtures)\n    {2}").format(template.name, template.fixture_count, template.description)
            )
            item.setData(Qt.ItemDataRole.UserRole, template)
            template_list.addItem(item)
        template_list.setCurrentRow(0)
        layout.addWidget(template_list)

        include_show_check = QtWidgets.QCheckBox(
            QCoreApplication.translate("MainWindow", "Include the ready-to-play demo show + audio clip")
        )
        include_show_check.setChecked(True)
        layout.addWidget(include_show_check)

        buttons = dialog_buttons(dialog)
        layout.addWidget(buttons)

        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        current = template_list.currentItem()
        if current is None:
            return
        template = current.data(Qt.ItemDataRole.UserRole)

        dest_path, _ = QFileDialog.getSaveFileName(
            self,
            QCoreApplication.translate("MainWindow", "Create Project From Template"),
            os.path.join(os.path.expanduser("~"),
                         f"{template.key}{app_identity.PROJECT_EXT}"),
            app_identity.project_save_filter()
        )
        if not dest_path or not self._may_leave_project():
            return
        dest_path = app_identity.ensure_project_ext(dest_path)

        try:
            new_path = instantiate_template(
                template, dest_path,
                include_show=include_show_check.isChecked(),
            )
        except Exception as e:
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Template Failed"),
                QCoreApplication.translate("MainWindow", "Could not create the project:\n{0}").format(e)
            )
            return

        # Open the copy through the normal deferred load flow (progress
        # modal + all-tab refresh), same as File > Open Project.
        self._pending_config_path = new_path
        from PyQt6.QtWidgets import QApplication
        dialog = self.progress_manager.start_modal(
            QCoreApplication.translate("MainWindow", "Opening Project"),
            QCoreApplication.translate("MainWindow", "Opening file..."),
            maximum=8
        )
        for _ in range(5):
            QApplication.processEvents()
        if dialog:
            dialog.repaint()
            QApplication.processEvents()
        QTimer.singleShot(100, self._do_load_configuration)

    def load_configuration(self):
        """Load a project (.lms, or a legacy .yaml/.yml)."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate("MainWindow", "Open Project"),
            "",
            app_identity.project_open_filter()
        )

        if not file_path or not self._may_leave_project():
            return

        # Store path for the delayed loader
        self._pending_config_path = file_path

        # Show progress dialog first
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import QTimer

        dialog = self.progress_manager.start_modal(
            QCoreApplication.translate("MainWindow", "Opening Project"),
            QCoreApplication.translate("MainWindow", "Opening file..."),
            maximum=8  # Steps: open, parse, pre-cache, 5 tabs
        )

        # Force the dialog to actually render before starting blocking operations
        for _ in range(5):
            QApplication.processEvents()

        # Force repaint the dialog window
        if dialog:
            dialog.repaint()
            QApplication.processEvents()

        # Use a timer to delay the actual loading, giving the dialog time to fully render
        QTimer.singleShot(100, self._do_load_configuration)

    def _do_load_configuration(self):
        """Perform the actual configuration loading (called after dialog is visible)."""
        from PyQt6.QtWidgets import QApplication, QMessageBox

        try:
            file_path = self._pending_config_path

            # Step 1: Parse YAML. If a crash left an autosave backup newer
            # than this project, offer to recover it; either way the project
            # path is what Ctrl+S writes to.
            self.progress_manager.update_modal(1, QCoreApplication.translate("MainWindow", "Reading the project..."))
            load_from = file_path
            recovered = False
            from utils.autosave import autosave_dir, find_recoverable
            backup = find_recoverable(file_path, autosave_dir())
            if backup:
                resp = QMessageBox.question(
                    self, QCoreApplication.translate("MainWindow", "Recover unsaved changes"),
                    QCoreApplication.translate("MainWindow", "Autosaved changes newer than this project were found, "
                    "from a session that did not save.\n\nRecover them?"),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes)
                if resp == QMessageBox.StandardButton.Yes:
                    load_from = backup
                    recovered = True
            from utils import user_warnings
            seen = content_hash(file_path)
            with user_warnings.operation("Load project"):
                self.config = Configuration.load(load_from)
            self.config_path = file_path
            self._seen_file.remember(file_path, seen)
            if hasattr(self, "_autosave") and recovered:
                self._autosave.adopt(backup)
            if hasattr(self, "_autosave") and not recovered:
                # Freshly loaded, unchanged content is clean. When recovered
                # we leave it dirty so it keeps backing up until the user
                # saves the recovered work.
                self._autosave.prime()
                self._mark_config_clean()

            # Steps 2-7: rebind every tab and preview to the new config.
            self.progress_manager.update_modal(4, QCoreApplication.translate("MainWindow", "Updating tabs..."))
            legacy_songs = [song for song in self.config.songs.values()
                            if song.effects and song.timeline_data is None]
            self._name_bundled_audio()
            self._rebind_tabs_to_config()
            if hasattr(self, "_autosave") and not recovered and not any(
                    song.timeline_data for song in legacy_songs):
                # The tabs filled in what the file leaves out (part times,
                # group colours): nothing to save. A legacy song that was
                # converted is.
                self._autosave.prime()
                self._mark_config_clean()

            self.progress_manager.update_modal(8, QCoreApplication.translate("MainWindow", "Done"))
            self.progress_manager.finish_modal()

            logger.info(f"Configuration loaded from {file_path}")

            # Home screen bookkeeping: remember the file and leave the
            # landing page for the tab pages.
            self._record_recent_config(file_path)
            if hasattr(self, "show_pages"):
                self.show_pages()

            # Legacy-CSV merge prompt. Old configs may have shows on disk in
            # the shows_directory hint that aren't in the YAML (the v1.0
            # cleanup stopped silently re-scanning them on load). Offer a
            # one-shot opt-in to merge them in. User still has to Save to
            # persist.
            self._offer_legacy_csv_merge()

            # Fetch GDTF definitions for this project's fixtures in the
            # background so the visualizer renders native models
            # (stored Share credentials + internet permitting - quiet
            # otherwise).
            self._start_gdtf_autopull()

        except Exception as e:
            self.progress_manager.finish_modal()
            logger.exception(f"Error loading configuration: {e}")
            # A failed load used to be console-only - the UI just sat
            # there with the old (or no) project. Say it out loud.
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Error"),
                QCoreApplication.translate("MainWindow", "Failed to load {0}:\n{1}").format(getattr(self, '_pending_config_path', 'project'), e))

    def _start_gdtf_autopull(self):
        """After a project load: pull GDTF definitions for the loaded
        fixtures from GDTF Share on a worker thread (2026-07-16).

        Everything is gated inside utils.gdtf_share.pull_missing_gdtf:
        no stored credentials, no internet, no exact-identity match,
        or a channel-footprint mismatch all mean nothing happens - the
        offline venue laptop behaves exactly as before. Kept downloads
        land in the project gdtf_fixtures/ dir (machine-local, never
        committed - Share terms); the definition cache invalidates so
        the next visualizer open renders the native models."""
        from utils.gdtf_share import auto_pull_enabled, autopull_snapshot, \
            stored_password, stored_username
        if not auto_pull_enabled():
            return
        user = stored_username()
        if not user or not stored_password(user):
            return
        worker = getattr(self, "_gdtf_autopull_worker", None)
        if worker is not None and worker.is_alive():
            return

        import threading
        from PyQt6.QtCore import QObject, pyqtSignal

        class _Relay(QObject):
            pulled = pyqtSignal(list)

        # A plain DAEMON thread, not a QThread: a Share request can block
        # for up to 180 s and cannot be interrupted, and quitting must
        # neither wait for it nor destroy a running QThread (which aborts
        # the process). closeEvent sets the cancel event; the pull then
        # moves nothing into the library and the process exits without
        # joining it. The relay lives on the UI thread, so the result
        # arrives there as a queued signal.
        relay = _Relay(self)
        relay.pulled.connect(self._on_gdtf_autopull_done)
        cancel = threading.Event()
        # A snapshot, never the live config: the worker walks the
        # fixtures for the length of a network pull.
        snapshot = autopull_snapshot(self.config)

        def run():
            try:
                from utils.fixture_library import project_gdtf_fixtures_dir
                from utils.gdtf_share import pull_missing_gdtf
                kept = pull_missing_gdtf(
                    snapshot, project_gdtf_fixtures_dir(), cancel=cancel)
            except Exception:
                logger.debug("GDTF auto-pull failed", exc_info=True)
                kept = []
            if cancel.is_set():
                return
            try:
                relay.pulled.emit(kept)
            except RuntimeError:
                pass        # window already gone

        worker = threading.Thread(target=run, name="gdtf-autopull",
                                  daemon=True)
        self._gdtf_autopull_cancel = cancel
        self._gdtf_autopull_relay = relay
        self._gdtf_autopull_worker = worker
        worker.start()

    def _on_gdtf_autopull_done(self, kept):
        if not kept:
            return
        from utils.fixture_library import invalidate_fixture_caches
        invalidate_fixture_caches()
        names = ", ".join(os.path.splitext(os.path.basename(p))[0]
                          .split("@")[1] if "@" in os.path.basename(p)
                          else os.path.basename(p) for p in kept)
        self.statusbar.showMessage(
            QCoreApplication.translate("MainWindow", "GDTF Share: fetched {0} fixture definition(s) ({1}) - the visualizer uses them on next open").format(len(kept), names), 10000)

    def open_morph_screen(self):
        """Tools > Morph to Venue: the full-window morph flow
        (gui/screens/morph_screen.py), hosted in the page_stack like
        Home so the shell nav stays usable mid-morph. The open project
        is the SOURCE and stays read-only; the screen loads the target
        rig itself and writes results only through its own save
        buttons. Navigating away keeps an in-progress morph alive;
        re-opening from the menu resumes it. A screen authored against
        a project this window no longer holds is stale (load swapped
        the config reference) and is discarded, never resumed."""
        screen = getattr(self, '_morph_screen', None)
        if screen is not None and screen.source_config is not self.config:
            self._discard_morph_screen()
            screen = None
        if screen is None:
            if not self.config.songs:
                QMessageBox.information(
                    self, QCoreApplication.translate("MainWindow", "Morph to Venue"),
                    QCoreApplication.translate("MainWindow", "The open project has no songs to morph. Open the "
                    "show you want to take to another venue first."))
                return
            from gui.screens.morph_screen import MorphScreen
            screen = MorphScreen(
                self.config,
                source_path=getattr(self, 'config_path', '') or '')
            screen.leave_requested.connect(self.show_pages)
            screen.closed.connect(self._discard_morph_screen)
            self.page_stack.addWidget(screen)
            self._morph_screen = screen
        self.page_stack.setCurrentWidget(screen)
        # Like Home: no shell section is active on a stack screen.
        self.topbar.set_active_section(None)
        self.subnav.setVisible(False)

    def _discard_morph_screen(self):
        """Tear the morph screen down (flow closed, or stale after a
        project load). Idempotent."""
        screen = getattr(self, '_morph_screen', None)
        if screen is None:
            return
        self._morph_screen = None
        screen.shutdown()
        if self.page_stack.currentWidget() is screen:
            self.show_pages()
        self.page_stack.removeWidget(screen)
        screen.deleteLater()

    def open_venue_preflight(self):
        """Tools > Venue Pre-Flight: run (or resume) the on-site
        checklist for the CURRENT config - the standalone path, plan
        derived from the config's own lanes. The morph screen opens the
        same dialog with the real plan for config B."""
        from gui.dialogs.preflight_dialog import PreflightDialog
        dialog = PreflightDialog(
            self.config,
            config_path=getattr(self, 'config_path', '') or '',
            arbiter_provider=self.output_arbiter,
            parent=self)
        with self.rig_undo.outside():
            dialog.exec()
        # It writes orientation and height to the config. The Stage tab
        # edits copies of them and would write the old ones back.
        self.stage_tab.update_from_config()
        self.on_visualizer_config_changed()

    def import_legacy_csv_songs(self):
        """File > Import Legacy CSV Songs: pick a folder of pre-v1.0
        show CSVs and merge them into config.songs.

        This replaced the Structure tab's "SHOW DIRECTORY..." chip: the
        only interactive reason to point at a folder was exactly this
        merge, so it became an explicit import action. The chosen folder
        is remembered as the shows_directory hint (which also keeps the
        legacy audiofiles/ fallback working for old projects)."""
        from PyQt6.QtWidgets import QFileDialog
        start_dir = (getattr(self.config, 'shows_directory', None)
                     or (os.path.dirname(self.config_path)
                         if getattr(self, 'config_path', None) else '')
                     or os.path.expanduser('~'))
        chosen = QFileDialog.getExistingDirectory(
            self, QCoreApplication.translate("MainWindow", "Import Legacy CSV Songs"), start_dir,
            QFileDialog.Option.ShowDirsOnly)
        if not chosen:
            return
        self.config.shows_directory = chosen
        self._offer_legacy_csv_merge(interactive=True)

    def _offer_legacy_csv_merge(self, interactive: bool = False):
        """Scan config.shows_directory for *.csv shows not in config.songs.

        If any are found, prompt once. On accept, read each via
        ``utils.show_io.read_show`` and add to ``config.songs`` in memory.
        Skips silently if shows_directory is unset / missing / has no
        unrecognised CSVs - except when ``interactive`` (the explicit
        File > Import Legacy CSV Songs path), which reports the empty
        result instead of leaving the user wondering.
        """
        shows_dir = getattr(self.config, 'shows_directory', None)
        if not shows_dir or not os.path.isdir(shows_dir):
            if interactive:
                QMessageBox.information(
                    self, QCoreApplication.translate("MainWindow", "No Folder"),
                    QCoreApplication.translate("MainWindow", "The chosen folder does not exist."))
            return
        try:
            csv_files = [f for f in os.listdir(shows_dir) if f.lower().endswith('.csv')]
        except OSError:
            if interactive:
                QMessageBox.information(
                    self, QCoreApplication.translate("MainWindow", "No Legacy Songs"),
                    QCoreApplication.translate("MainWindow", "Could not read the folder:\n{0}").format(shows_dir))
            return
        candidates = []
        for csv_name in csv_files:
            stem = os.path.splitext(csv_name)[0]
            if stem in self.config.songs:
                continue
            candidates.append((stem, os.path.join(shows_dir, csv_name)))
        if not candidates:
            if interactive:
                QMessageBox.information(
                    self, QCoreApplication.translate("MainWindow", "No Legacy Songs"),
                    QCoreApplication.translate("MainWindow", "No CSV songs found in:\n{0}\n\n(Songs already in the project are skipped.)").format(shows_dir))
            return

        names_preview = ', '.join(stem for stem, _ in candidates[:5])
        more = QCoreApplication.translate("MainWindow", " (and {0} more)").format(len(candidates) - 5) if len(candidates) > 5 else ''
        reply = QMessageBox.question(
            self,
            QCoreApplication.translate("MainWindow", "Legacy CSV Songs Found"),
            QCoreApplication.translate("MainWindow", "Found {0} song CSV file(s) in:\n{1}\n\nthat are not in the project: {2}{3}\n\nImport them into the project? (Save the project afterwards to keep them.)").format(len(candidates), shows_dir, names_preview, more),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        from utils.show_io import read_show
        imported = 0
        for stem, path in candidates:
            try:
                show, _ = read_show(path)
                # Use the stem we derived from the filename in case the
                # file's internal name disagrees.
                show.name = stem
                self.config.songs[stem] = show
                imported += 1
            except Exception as e:
                from utils import user_warnings
                user_warnings.warn(
                    f"Legacy CSV show skipped (unreadable): {path}: {e}",
                    category="import")
        if imported:
            self.structure_tab.update_from_config()
            self.shows_tab.sync_from_config()
            QMessageBox.information(
                self, QCoreApplication.translate("MainWindow", "Songs Imported"),
                QCoreApplication.translate("MainWindow", "Imported {0} legacy CSV song(s) into the project.\nSave the project to keep them.").format(imported)
            )

    def _preload_fixture_definitions(self):
        """Pre-load fixture definitions into cache for faster access."""
        try:
            from utils.fixture_utils import get_cached_fixture_definitions

            # Collect all fixture models from configuration
            models_in_config = set()
            for fixture in self.config.fixtures:
                models_in_config.add((fixture.manufacturer, fixture.model))
            for group in self.config.groups.values():
                for fixture in group.fixtures:
                    models_in_config.add((fixture.manufacturer, fixture.model))

            # Load into cache
            if models_in_config:
                get_cached_fixture_definitions(models_in_config)
                logger.info(f"Pre-loaded {len(models_in_config)} fixture definition(s) into cache")
        except Exception as e:
            from utils import user_warnings
            user_warnings.warn(
                f"Could not pre-load fixture definitions: {e}",
                category="fixture-library")

    def _confirm_replace_project(self, file_path: str) -> bool:
        """Ask before an import throws the open project away; an empty
        untitled one goes without a question."""
        config = self.config
        name = os.path.basename(file_path)
        self._write_tabs_to_config()
        if self.is_config_dirty():
            return self._may_leave_project(QCoreApplication.translate(
                "MainWindow", "Importing '{0}' closes the open project and "
                "starts a new one with the imported fixtures.").format(name))
        if not (self.config_path or config.fixtures
                or config.groups or config.universes or config.songs):
            return True
        text = QCoreApplication.translate("MainWindow", "Importing '{0}' closes the open project and starts a new one with the imported fixtures. The open project's file is not changed.\n\nImport?").format(name)
        return QMessageBox.question(
            self, QCoreApplication.translate("MainWindow", "Replace Open Project?"),
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        ) == QMessageBox.StandardButton.Yes

    def import_workspace(self):
        """Import configuration from QLC+ workspace file"""
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                QCoreApplication.translate("MainWindow", "Import QLC+ Workspace"),
                "",
                "QLC+ Workspace (*.qxw);;"
                + QCoreApplication.translate("MainWindow", "All Files") + " (*)"
            )

            if not file_path:
                return

            if not self._confirm_replace_project(file_path):
                return

            # Show progress dialog
            self.progress_manager.start_modal(
                QCoreApplication.translate("MainWindow", "Importing Workspace"),
                QCoreApplication.translate("MainWindow", "Parsing QLC+ workspace file..."),
                maximum=3  # Steps: import, tabs, done
            )

            # Import from workspace
            self.progress_manager.update_modal(1, QCoreApplication.translate("MainWindow", "Importing fixtures and universes..."))
            self.config = Configuration.from_workspace(file_path)
            # A workspace has no places for them.
            place_new_lamps(self.config, self.config.fixtures)
            # A new, untitled project: the first save asks where to put
            # it. Keeping the old path would overwrite that project.
            self.config_path = None

            self.progress_manager.update_modal(2, QCoreApplication.translate("MainWindow", "Updating tabs..."))
            self._rebind_tabs_to_config()

            self.progress_manager.update_modal(3, QCoreApplication.translate("MainWindow", "Done"))
            self.progress_manager.finish_modal()

            QMessageBox.information(
                self,
                QCoreApplication.translate("MainWindow", "Success"),
                QCoreApplication.translate("MainWindow", "Workspace imported from {0}").format(file_path)
            )
            logger.info(f"Workspace imported from {file_path}")

        except Exception as e:
            self.progress_manager.finish_modal()
            QMessageBox.critical(
                self,
                QCoreApplication.translate("MainWindow", "Error"),
                QCoreApplication.translate("MainWindow", "Failed to import workspace: {0}").format(str(e))
            )
            logger.exception(f"Error importing workspace: {e}")

    def import_show_structure_file(self):
        """File -> Import Show Structure: read a .csv or .yaml into the config.

        CSV input: show name comes from the file basename, only ``parts`` are
        populated. YAML input: full show (parts + effects + timeline_data +
        triggers) reconstructed from a self-contained show file.

        If a show with the same name already exists, the user is asked to
        confirm overwrite. The imported show is selected in the Structure
        tab on success.
        """
        from utils.show_io import read_show
        default_dir = self.config.shows_directory or (
            os.path.dirname(self.config_path) if self.config_path else ""
        )
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate("MainWindow", "Import Song Structure"),
            default_dir,
            QCoreApplication.translate("MainWindow", "Song files")
            + " (*.csv *.yaml *.yml);;CSV (*.csv);;YAML (*.yaml *.yml)"
        )
        if not file_path:
            return
        try:
            show, fmt = read_show(file_path)
        except Exception as e:
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Import Failed"),
                QCoreApplication.translate("MainWindow", "Could not import {0}:\n{1}").format(os.path.basename(file_path), e)
            )
            return

        if show.name in self.config.songs:
            reply = QMessageBox.question(
                self, QCoreApplication.translate("MainWindow", "Overwrite Song?"),
                QCoreApplication.translate("MainWindow", "A song named '{0}' already exists in the project.\n\nOverwrite it with the imported one?").format(show.name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        self.config.songs[show.name] = show
        # Refresh the Structure tab so the imported show shows up + selects.
        self.structure_tab.update_from_config()
        if hasattr(self.structure_tab, 'show_combo'):
            idx = self.structure_tab.show_combo.findText(show.name)
            if idx >= 0:
                self.structure_tab.show_combo.setCurrentIndex(idx)
        # Also when the song was already selected there: an overwritten
        # one is a new object the Shows tab has to load.
        self.on_show_selected(show.name, 'structure')
        # Remember this directory for the next import/export dialog.
        self.config.shows_directory = os.path.dirname(file_path)

        QMessageBox.information(
            self, QCoreApplication.translate("MainWindow", "Imported"),
            QCoreApplication.translate("MainWindow", "Imported song '{0}' from {1}.\nSave the project to keep it.").format(show.name, fmt.upper())
        )

    def export_show_structure_file(self):
        """File -> Export Show Structure: write the current show to .csv or .yaml.

        CSV writes the 6-column structure (parts only). YAML writes the full
        show including timeline_data, effects, and triggers. Format is picked
        by the extension of the chosen path.
        """
        from utils.show_io import write_show
        current_name = getattr(self.structure_tab, 'current_song_name', '')
        show = self.config.songs.get(current_name) if current_name else None
        if not show:
            QMessageBox.warning(
                self, QCoreApplication.translate("MainWindow", "No Song Selected"),
                QCoreApplication.translate("MainWindow", "Open a song in the Structure tab before exporting.")
            )
            return
        default_dir = self.config.shows_directory or (
            os.path.dirname(self.config_path) if self.config_path else ""
        )
        default_path = os.path.join(default_dir, f"{show.name}.csv") if default_dir else f"{show.name}.csv"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            QCoreApplication.translate("MainWindow", "Export Song Structure"),
            default_path,
            "CSV (*.csv);;YAML (*.yaml)"
        )
        if not file_path:
            return
        # Auto-append extension if the user didn't type one (Qt's filter
        # selection alone doesn't guarantee it on every platform).
        if not os.path.splitext(file_path)[1]:
            file_path += ".csv"
        try:
            fmt = write_show(file_path, show)
        except Exception as e:
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Export Failed"),
                QCoreApplication.translate("MainWindow", "Could not export to {0}:\n{1}").format(os.path.basename(file_path), e)
            )
            return
        self.config.shows_directory = os.path.dirname(file_path)
        QMessageBox.information(
            self, QCoreApplication.translate("MainWindow", "Exported"),
            QCoreApplication.translate("MainWindow", "Exported '{0}' to {1}:\n{2}").format(show.name, fmt.upper(), file_path)
        )

    def import_shows_from_config_file(self):
        """File > Import Songs from Project: pull selected shows from another
        config.yaml into the current one without swapping the project.

        The picker lists every show in the source config with its part
        count, name conflicts, and any fixture groups this config doesn't
        have. Missing groups are reported, not fixed — those lanes stay
        dormant until re-pointed (retargeting is the v1.5b morphing work).
        Audio files are copied into this config's audiofiles/ bundle.
        """
        from utils.config_merge import list_import_candidates, merge_shows

        default_dir = os.path.dirname(self.config_path) if self.config_path else ""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate("MainWindow", "Import Songs from Project"),
            default_dir,
            app_identity.project_open_filter()
        )
        if not file_path:
            return
        if self.config_path and os.path.abspath(file_path) == os.path.abspath(self.config_path):
            QMessageBox.warning(
                self, QCoreApplication.translate("MainWindow", "Same Project"),
                QCoreApplication.translate("MainWindow", "That is the open project: nothing to import.")
            )
            return

        try:
            source = Configuration.load(file_path)
        except Exception as e:
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Import Failed"),
                QCoreApplication.translate("MainWindow", "Could not load {0}:\n{1}").format(os.path.basename(file_path), e)
            )
            return
        if not source.songs:
            QMessageBox.warning(
                self, QCoreApplication.translate("MainWindow", "No Songs"),
                QCoreApplication.translate("MainWindow", "{0} contains no songs.").format(os.path.basename(file_path))
            )
            return

        candidates = list_import_candidates(source, self.config)

        # ── Picker dialog ────────────────────────────────────────────
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(QCoreApplication.translate("MainWindow", "Import Songs from {0}").format(os.path.basename(file_path)))
        dialog.resize(520, 420)
        layout = QtWidgets.QVBoxLayout(dialog)

        layout.addWidget(QtWidgets.QLabel(QCoreApplication.translate("MainWindow", "Select the songs to import:")))
        show_list = QtWidgets.QListWidget()
        for candidate in candidates:
            text = QCoreApplication.translate("MainWindow", "{0} · {1} part(s)").format(candidate.name, candidate.num_parts)
            if candidate.audio_file:
                text += QCoreApplication.translate("MainWindow", ", audio: {0}").format(candidate.audio_file)
            if candidate.name_conflict:
                text += QCoreApplication.translate("MainWindow", "   [name exists]")
            if candidate.missing_groups:
                text += QCoreApplication.translate("MainWindow", "   [missing groups: {0}]").format(', '.join(candidate.missing_groups))
            item = QtWidgets.QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, candidate.name)
            show_list.addItem(item)
        layout.addWidget(show_list)

        form = QtWidgets.QFormLayout()
        conflict_combo = QtWidgets.QComboBox()
        conflict_combo.addItem(QCoreApplication.translate("MainWindow", "Rename the imported song"), "rename")
        conflict_combo.addItem(QCoreApplication.translate("MainWindow", "Overwrite the existing song"), "overwrite")
        conflict_combo.addItem(QCoreApplication.translate("MainWindow", "Skip the imported song"), "skip")
        form.addRow(QCoreApplication.translate("MainWindow", "If a song name exists:"), conflict_combo)
        copy_audio_check = QtWidgets.QCheckBox(QCoreApplication.translate("MainWindow", "Copy audio files into this project's bundle"))
        copy_audio_check.setChecked(True)
        form.addRow(copy_audio_check)
        layout.addLayout(form)

        buttons = dialog_buttons(dialog)
        layout.addWidget(buttons)

        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return

        selected = [
            show_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(show_list.count())
            if show_list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not selected:
            return

        results = merge_shows(
            self.config, source, selected,
            on_conflict=conflict_combo.currentData(),
            copy_audio=copy_audio_check.isChecked(),
        )

        # Refresh both song tabs so the imported shows appear and an
        # overwritten open one is loaded anew.
        self.structure_tab.update_from_config()
        self.shows_tab.sync_from_config()

        lines = []
        for r in results:
            if r.action == 'skipped':
                lines.append(QCoreApplication.translate("MainWindow", "- {0}: skipped (name exists)").format(r.source_name))
                continue
            line = f"- {r.source_name}: {r.action}"
            if r.action == 'renamed':
                line += QCoreApplication.translate("MainWindow", " as '{0}'").format(r.final_name)
            if r.audio_action == 'copied':
                line += QCoreApplication.translate("MainWindow", ", audio copied")
                if r.audio_renamed_to:
                    line += QCoreApplication.translate("MainWindow", " as '{0}'").format(r.audio_renamed_to)
            elif r.audio_action == 'not-found':
                line += QCoreApplication.translate("MainWindow", ", AUDIO FILE NOT FOUND")
            if r.missing_groups:
                line += QCoreApplication.translate("MainWindow", ", missing groups: {0}").format(', '.join(r.missing_groups))
            lines.append(line)
        imported = sum(1 for r in results if r.action != 'skipped')
        msg = QCoreApplication.translate("MainWindow", "Imported {0} song(s) from {1}:\n\n").format(imported, os.path.basename(file_path))
        msg += "\n".join(lines)
        if any(r.missing_groups for r in results):
            msg += (
                QCoreApplication.translate("MainWindow", "\n\n"
                "Lanes targeting missing groups stay dormant until you "
                "re-point them at this project's groups.")
            )
        msg += QCoreApplication.translate("MainWindow", "\n\nSave the project to keep the imported songs.")
        QMessageBox.information(self, QCoreApplication.translate("MainWindow", "Imported"), msg)

    def import_fixture_list_file(self):
        """File -> Import Fixture List: read a rig .csv or .json into the config.

        CSV input: flat spec-sheet rows; each fixture arrives with a single
        synthesized mode that library resolution upgrades to the real .qxf
        mode list where possible. JSON input: full-fidelity rig including
        group metadata and mode lists.

        If the config already has fixtures, the user picks Replace (swap the
        whole rig) or Add (append; name collisions get a numbered suffix).
        """
        from utils.fixture_io import (
            apply_fixture_list, read_fixture_list, resolve_modes_from_library,
        )
        default_dir = os.path.dirname(self.config_path) if self.config_path else ""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate("MainWindow", "Import Fixture List"),
            default_dir,
            QCoreApplication.translate("MainWindow", "Fixture lists")
            + " (*.csv *.json);;CSV (*.csv);;JSON (*.json)"
        )
        if not file_path:
            return
        try:
            fixtures, group_props, layers, fmt = read_fixture_list(file_path)
        except Exception as e:
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Import Failed"),
                QCoreApplication.translate("MainWindow", "Could not import {0}:\n{1}").format(os.path.basename(file_path), e)
            )
            return
        if not fixtures:
            QMessageBox.warning(
                self, QCoreApplication.translate("MainWindow", "Nothing to Import"),
                QCoreApplication.translate("MainWindow", "{0} contains no fixtures.").format(os.path.basename(file_path))
            )
            return

        replace = False
        if self.config.fixtures:
            box = QMessageBox(self)
            box.setWindowTitle(QCoreApplication.translate("MainWindow", "Import Fixture List"))
            box.setText(
                QCoreApplication.translate("MainWindow", "The project already has {0} fixture(s).\n\nReplace the current rig with the {1} imported fixture(s), or add them to it?").format(len(self.config.fixtures), len(fixtures))
            )
            replace_btn = box.addButton(
                QCoreApplication.translate("MainWindow", "Replace"), QMessageBox.ButtonRole.DestructiveRole)
            add_btn = box.addButton(QCoreApplication.translate("MainWindow", "Add"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            clicked = box.clickedButton()
            if clicked is replace_btn:
                replace = True
            elif clicked is not add_btn:
                return

        # Resolution also warms the shared definitions cache, so the
        # visualizer and capability detection see the imported models.
        warnings = resolve_modes_from_library(fixtures)
        with self.rig_undo.outside():
            apply_fixture_list(self.config, fixtures, group_props, layers,
                               replace=replace)

        self.fixtures_tab.update_from_config(force=True)
        self.on_groups_changed()

        msg = QCoreApplication.translate("MainWindow", "Imported {0} fixture(s) from {1}.").format(len(fixtures), fmt.upper())
        if warnings:
            msg += QCoreApplication.translate("MainWindow", "\n\nWarnings:\n- ") + "\n- ".join(warnings)
        msg += QCoreApplication.translate("MainWindow", "\n\nSave the project to keep the imported rig.")
        QMessageBox.information(self, QCoreApplication.translate("MainWindow", "Imported"), msg)

    def import_csv_lighting_table(self):
        """File -> Import Lighting Table (CSV): a foreign spreadsheet in,
        mapped columns out.

        The wizard (gui/dialogs/csv_import_wizard.py) sniffs delimiter,
        encoding and header row, maps the sheet's columns onto the rig
        fields, and previews the rig resolved through the same library
        pipeline as Import Fixture List. Nothing touches the config
        until the wizard's IMPORT is confirmed; the Replace/Add choice
        mirrors the fixture-list import.
        """
        from gui.dialogs.csv_import_wizard import CsvImportWizard
        from utils.fixture_io import apply_fixture_list
        default_dir = os.path.dirname(self.config_path) if self.config_path else ""
        wizard = CsvImportWizard(
            existing_fixture_count=len(self.config.fixtures),
            start_dir=default_dir, parent=self)
        if wizard.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        fixtures = wizard.result_fixtures()
        if not fixtures:
            return
        with self.rig_undo.outside():
            apply_fixture_list(self.config, fixtures,
                               replace=wizard.replace_rig())
            place_new_lamps(self.config, fixtures)  # the table has no places

        self.fixtures_tab.update_from_config(force=True)
        self.on_groups_changed()

        msg = QCoreApplication.translate("MainWindow", "Imported {0} fixture(s) from the lighting table.").format(len(fixtures))
        notes = wizard.row_errors() + wizard.resolution_warnings()
        if notes:
            msg += QCoreApplication.translate("MainWindow", "\n\nWarnings:\n- ") + "\n- ".join(notes)
        msg += QCoreApplication.translate("MainWindow", "\n\nSave the project to keep the imported rig.")
        QMessageBox.information(self, QCoreApplication.translate("MainWindow", "Imported"), msg)

    def export_fixture_list_file(self):
        """File -> Export Fixture List: write the rig to .csv or .json.

        CSV writes the flat spec sheet (effective z/orientation). JSON
        writes the full-fidelity rig. Format is picked by the extension of
        the chosen path.
        """
        from utils.fixture_io import write_fixture_list
        if not self.config.fixtures:
            QMessageBox.warning(
                self, QCoreApplication.translate("MainWindow", "No Fixtures"),
                QCoreApplication.translate("MainWindow", "Add fixtures in the Fixtures tab before exporting a fixture list.")
            )
            return
        default_dir = os.path.dirname(self.config_path) if self.config_path else ""
        default_path = os.path.join(default_dir, "fixtures.csv") if default_dir else "fixtures.csv"
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            QCoreApplication.translate("MainWindow", "Export Fixture List"),
            default_path,
            "CSV (*.csv);;JSON (*.json)"
        )
        if not file_path:
            return
        if not os.path.splitext(file_path)[1]:
            file_path += ".csv"
        try:
            fmt = write_fixture_list(file_path, self.config)
        except Exception as e:
            QMessageBox.critical(
                self, QCoreApplication.translate("MainWindow", "Export Failed"),
                QCoreApplication.translate("MainWindow", "Could not export to {0}:\n{1}").format(os.path.basename(file_path), e)
            )
            return
        QMessageBox.information(
            self, QCoreApplication.translate("MainWindow", "Exported"),
            QCoreApplication.translate("MainWindow", "Exported {0} fixture(s) to {1}:\n{2}").format(len(self.config.fixtures), fmt.upper(), file_path)
        )

    def _preflight_export_warning(self):
        """The pre-flight export guard (design doc 7.5): the hard
        warning text when the config's checklist exists and is
        incomplete or stale, else None. A missing or corrupt checklist
        file must never break an export - everything is guarded."""
        config_path = getattr(self, 'config_path', '') or ''
        if not config_path:
            return None
        try:
            from utils.morph.plan import config_hash
            from utils.morph.preflight import (PreflightChecklist,
                                               export_guard_message)
            return export_guard_message(
                PreflightChecklist.default_path(config_path),
                config_hash(self.config),
                lambda text: QCoreApplication.translate("Preflight", text))
        except Exception:
            logger.warning("Pre-flight export guard check failed", exc_info=True)
            return None

    def _confirm_preflight_export(self, message) -> bool:
        """Hard warning, not a footnote: Continue anyway / Cancel, and
        Enter is Cancel.
        Split out so tests drive create_workspace without a modal."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(QCoreApplication.translate("MainWindow", "Venue pre-flight incomplete"))
        box.setText(message)
        continue_btn = box.addButton(
            QCoreApplication.translate("MainWindow", "Continue Anyway"), QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(
            box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        return box.clickedButton() is continue_btn

    def create_workspace(self):
        """Create QLC+ workspace file from configuration"""
        try:
            # Pre-flight export guard (design doc 7.5): a .qxw export
            # MATERIALIZES pan/tilt, so exporting past an incomplete or
            # stale checklist bakes unverified geometry into the file.
            guard_message = self._preflight_export_warning()
            if guard_message is not None \
                    and not self._confirm_preflight_export(guard_message):
                return

            # Show workspace options dialog
            options_dialog = WorkspaceOptionsDialog(self, config=self.config)
            if options_dialog.exec() != options_dialog.DialogCode.Accepted:
                return  # User cancelled

            options_dialog.save_group_intensities()
            vc_options = options_dialog.get_options()

            # Show progress dialog with log area
            self.progress_manager.start_modal_with_log(
                QCoreApplication.translate("MainWindow", "Creating Workspace"),
                QCoreApplication.translate("MainWindow", "Saving the project..."),
                maximum=4 if vc_options.get('generate_vc') else 3
            )

            # Save all tabs to configuration first
            self.progress_manager.update_modal(1, QCoreApplication.translate("MainWindow", "Saving tab data..."))
            self._write_tabs_to_config()

            # Create workspace with log capture
            if vc_options.get('generate_vc'):
                self.progress_manager.update_modal(2, QCoreApplication.translate("MainWindow", "Generating Virtual Console..."))
                self.progress_manager.update_modal(3, QCoreApplication.translate("MainWindow", "Generating QLC+ workspace XML..."))
            else:
                self.progress_manager.update_modal(2, QCoreApplication.translate("MainWindow", "Generating QLC+ workspace XML..."))

            from utils import user_warnings
            self.progress_manager.start_log_capture()
            try:
                with user_warnings.operation("Export QLC+ workspace"):
                    create_qlc_workspace(self.config, vc_options)
            finally:
                self.progress_manager.stop_log_capture()

            self.progress_manager.update_modal(
                4 if vc_options.get('generate_vc') else 3,
                QCoreApplication.translate("MainWindow", "Done!")
            )
            self.progress_manager.finish_modal()

            workspace_path = os.path.join(self.project_root, 'workspace.qxw')
            _op, export_warnings = user_warnings.get_log().last_operation()
            if export_warnings:
                # The box that used to say plain "Success" while lanes
                # were silently dropped. Offer the panel directly.
                box = QMessageBox(self)
                box.setIcon(QMessageBox.Icon.Warning)
                box.setWindowTitle(QCoreApplication.translate("MainWindow", "Workspace created with warnings"))
                box.setText(
                    QCoreApplication.translate("MainWindow", "Workspace created at {0}\n\n{1} warning(s) during export - parts of the show may be missing from the file.").format(workspace_path, len(export_warnings)))
                view_btn = box.addButton(
                    QCoreApplication.translate("MainWindow", "View Warnings"), QMessageBox.ButtonRole.ActionRole)
                box.addButton(QMessageBox.StandardButton.Ok)
                box.exec()
                if box.clickedButton() is view_btn:
                    self.open_warnings()
            else:
                QMessageBox.information(
                    self,
                    QCoreApplication.translate("MainWindow", "Success"),
                    QCoreApplication.translate("MainWindow", "Workspace created at {0}").format(workspace_path)
                )
            logger.info(f"Workspace created at {workspace_path}")

        except Exception as e:
            self.progress_manager.stop_log_capture()
            self.progress_manager.finish_modal()
            QMessageBox.critical(
                self,
                QCoreApplication.translate("MainWindow", "Error"),
                QCoreApplication.translate("MainWindow", "Failed to create workspace: {0}").format(str(e))
            )
            logger.exception(f"Error creating workspace: {e}")

    def render_to_video(self):
        """Open the render-to-video dialog."""
        try:
            if not self.config.songs:
                QMessageBox.warning(self, QCoreApplication.translate("MainWindow", "No Songs"), QCoreApplication.translate("MainWindow", "No songs available to render."))
                return

            # Load fixture definitions
            models_in_config = {(f.manufacturer, f.model)
                                for g in self.config.groups.values()
                                for f in g.fixtures}
            from utils.fixture_utils import load_fixture_definitions_from_qlc
            fixture_definitions = load_fixture_definitions_from_qlc(models_in_config)

            from gui.dialogs.render_dialog import RenderDialog
            dialog = RenderDialog(self.config, fixture_definitions, parent=self)
            dialog.exec()

        except Exception as e:
            QMessageBox.critical(self, QCoreApplication.translate("MainWindow", "Error"), QCoreApplication.translate("MainWindow", "Failed to open render dialog: {0}").format(str(e)))
            logger.exception("Failed to open render dialog")

    def _on_toggle_sublane_labels(self, checked):
        """Persist the sub-lane-label deep setting and repaint the timeline."""
        from utils.app_settings import app_settings
        app_settings().setValue("timeline/show_sublane_labels", checked)
        if hasattr(self, "shows_tab") and self.shows_tab is not None:
            self.shows_tab.refresh_sublane_labels_setting()

    def _on_toggle_faster_lamps(self, checked):
        """Keep the choice and draw with it at once, so that both ways can
        be compared by switching to and fro."""
        from utils.app_settings import app_settings
        from visualizer.lamp_drawing import SETTING
        app_settings().setValue(SETTING, checked)
        for tab in (self.stage_tab, self.shows_tab, self.auto_tab):
            tab.embedded_visualizer.rebuild_lamps()
        self.statusBar().showMessage(QCoreApplication.translate(
            "MainWindow", "The 3D views are redrawn. A separate visualizer "
            "window follows when it is opened again."), 8000)

    def open_library_paths(self):
        """Settings > Fixture Libraries: the user's own GDTF / .qxf
        directories. Accepting persists via app_settings (which
        invalidates the definition cache), so the next browser open or
        config load rescans - nothing to push from here."""
        from gui.dialogs.library_paths_dialog import LibraryPathsDialog
        LibraryPathsDialog(parent=self).exec()

    def convert_movement_targets(self):
        """Tools > Convert Movement to World Targets... (v1.5a).

        Traces every manual pan/tilt movement block's centre beam onto
        the stage with the solver forward pass and writes the landing
        point into target_point (utils/movement_migration.py); pan/tilt
        stay as fallback. The confirmation dialog lists the full report
        first - nothing changes until CONVERT - and the write is
        in-memory only: the user saves manually.
        """
        from gui.dialogs.movement_migration_dialog import (
            run_movement_migration,
        )
        # Fold the Shows tab's live timeline edits into the config so
        # the sweep sees what the user sees.
        self.shows_tab.save_to_config()
        applied = run_movement_migration(self.config, parent=self)
        if applied is None:
            return
        self.shows_tab.mark_config_dirty()
        self.shows_tab.update_from_config()
        self.statusbar.showMessage(
            QCoreApplication.translate("MainWindow", "Converted {0} movement block(s) to world targets (save the project to keep them)").format(applied), 6000)

    def open_diagnostics(self):
        """Help > Diagnostics: the copyable bug-report block."""
        from gui.dialogs.diagnostics_dialog import DiagnosticsDialog
        DiagnosticsDialog(main_window=self, parent=self).exec()

    def open_warnings(self):
        """Help > Warnings: what the last export/load worked around."""
        from gui.dialogs.warnings_dialog import WarningsDialog
        WarningsDialog(parent=self).exec()

    def open_gdtf_share_account(self):
        """Settings > GDTF Share Account: credentials for the fixture
        browser's Share tab (username in QSettings, password in the OS
        credential store, never plaintext)."""
        from gui.dialogs.gdtf_share_account_dialog import (
            GDTFShareAccountDialog,
        )
        GDTFShareAccountDialog(parent=self).exec()

    def open_audio_settings(self):
        """Settings > Audio Settings: the song player's output device,
        sample rate and buffer. The dialog persists and applies on OK."""
        try:
            AudioSettingsDialog(parent=self).exec()
        except Exception as e:
            QMessageBox.critical(
                self,
                QCoreApplication.translate("MainWindow", "Error"),
                QCoreApplication.translate("MainWindow", "Failed to open audio settings: {0}").format(str(e))
            )
            logger.exception(f"Error opening audio settings: {e}")

    def open_log_folder(self):
        """Open the application log directory in the system file browser."""
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from utils.app_logging import log_dir
        directory = log_dir()
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(directory))

    def show_about(self):
        """Show the branded About dialog (gui/dialogs/about_dialog.py)."""
        from gui.dialogs.about_dialog import AboutDialog
        AboutDialog(self).exec()

    def wait_for_background_workers(self, timeout_ms: int = 10000):
        """Block until the QThreads that cannot be interrupted are done:
        a QThread destroyed while running aborts the process. Called by
        closeEvent, and by anything else that destroys the window
        without closing it (the e2e fixture: an autosave tick writing at
        teardown aborted the whole run, 2026-10-13)."""
        # A live autosave write (atomic either way, but let it finish).
        worker = getattr(self, "_autosave_worker", None)
        if worker is not None and worker.isRunning():
            worker.wait(timeout_ms)
        # An autogen run and superseded audio decodes / waveform analyses.
        for tab_name in ("shows_tab", "structure_tab"):
            tab = getattr(self, tab_name, None)
            worker = getattr(tab, "_autogen_worker", None)
            if worker is not None and worker.isRunning():
                worker.wait(timeout_ms)
            # Opening a song decodes its audio on both tabs.
            audio_lane = getattr(tab, "audio_lane", None)
            if audio_lane is not None:
                audio_lane.cleanup()
        waveform_module = sys.modules.get(
            "timeline_ui.audio_waveform_widget")
        if waveform_module is not None:
            waveform_module.wait_parked_threads(timeout_ms)

    def closeEvent(self, event):
        """Handle application close"""
        # Tests drive this on duck-typed shells without a project.
        may_leave = getattr(self, "_may_leave_project", None)
        if may_leave is not None and not may_leave():
            event.ignore()
            return
        # A GDTF auto-pull is never waited on (its requests block for up
        # to 180 s): cancel it so it moves nothing into the library, and
        # let the daemon thread die with the process.
        cancel = getattr(self, "_gdtf_autopull_cancel", None)
        if cancel is not None:
            cancel.set()
        # Unbound on purpose: tests drive closeEvent on duck-typed shells.
        MainWindow.wait_for_background_workers(self)

        # Before the show stops: an armed chase would start it again.
        MainWindow.disarm_ltc_chase(self)

        # Clean up shows tab audio resources
        if hasattr(self.shows_tab, 'cleanup'):
            self.shows_tab.cleanup()

        # Tear down Auto Mode threads (audio input, analyser, DMX) and
        # persist its session state. Auto Mode is performance-oriented so
        # it stays running across tab switches; closing the app is the
        # only place that stops it.
        if hasattr(self, 'auto_tab') and hasattr(self.auto_tab, 'cleanup'):
            self.auto_tab.cleanup()

        # The MIDI board goes dark.
        if hasattr(self, 'midi_tab'):
            self.midi_tab.cleanup()

        # Release the Stage tab's GL surfaces while their contexts still
        # exist (the Shows and Auto tabs release theirs in cleanup above).
        if hasattr(self, 'stage_tab') and hasattr(self.stage_tab, 'cleanup'):
            self.stage_tab.cleanup()

        # The shared output arbiter outlives the per-tab controllers;
        # close its socket last.
        if getattr(self, "_output_arbiter", None) is not None:
            self._output_arbiter.shutdown()

        event.accept()
