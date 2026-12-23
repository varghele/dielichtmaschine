# utils/artnet/shows_artnet_controller.py
# Timeline playback as an output-arbiter layer (docs/output-sync-plan.md
# phase 1). Public API kept from the pre-arbiter controller so the
# Shows tab wiring is unchanged.

import logging
import threading
from PyQt6.QtCore import QObject
from typing import Optional, Dict, Tuple, List, Callable

from config.models import Configuration, audible_lanes
from utils.target_resolver import resolve_targets_unique
from .arbiter import Frame, IDLE_VISIBLE, OutputArbiter
from .dmx_manager import DMXManager, rig_fingerprint
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from .sender import ArtNetSender

logger = logging.getLogger(__name__)

# Debug flag - set to False to disable verbose prints
DEBUG_PRINTS = False

# The playback-slot owner tag; Auto mode uses "auto".
SLOT_OWNER = "timeline"

# Playback layer states. Stopped renders nothing (the arbiter floor
# shows through - "fixtures visible" in the editor, exactly the old
# stop_playback behaviour but continuously refreshed). Paused holds
# and keeps re-sending the last rendered frame instead of dropping to
# the floor mid-song.
_STOPPED = "stopped"
_PLAYING = "playing"
_PAUSED = "paused"


class ShowsArtNetController(QObject):
    """
    Timeline playback producer for the Shows tab.

    Since the arbiter pass this no longer owns a socket or a send
    thread: it renders (values, mask) frames on demand as the
    arbiter's PLAYBACK layer, at the arbiter's 44 Hz cadence (the old
    private loop ran at 30). The DMXManager stays the renderer; block
    scheduling from the light lanes is unchanged.

    The arbiter is created here (private) in phase 1; phase 2 shares
    one arbiter between timeline and Auto via the ``arbiter`` kwarg.
    """

    # It holds the playback slot from PLAY to STOP, pauses included: no
    # idle look shows through a song, so it looks as it does in LIVE.
    hides_idle_look = True

    def __init__(self, config: Configuration, fixture_definitions: dict,
                 song_structure=None, target_ip: str = "255.255.255.255",
                 local_dmx_callback: Optional[Callable[[int, bytes], None]] = None,
                 arbiter: Optional[OutputArbiter] = None):
        """
        Args:
            config: Configuration with fixtures and universes
            fixture_definitions: Dictionary of parsed fixture definitions
            song_structure: Optional SongStructure for BPM-aware timing
            target_ip: Target IP for ArtNet packets (default: broadcast)
            local_dmx_callback: Optional callback ``(universe, dmx_bytes)``
                invoked with each post-merge frame. Lets the embedded
                in-process visualizer mirror what's on the wire.
            arbiter: Optional shared OutputArbiter. When omitted a
                private one is created (owning its own ArtNetSender at
                ``target_ip``).
        """
        super().__init__()

        self.config = config
        self.fixture_definitions = fixture_definitions

        # Renderer (no socket): DMX state + channel maps + block engine.
        self.dmx_manager = DMXManager(config, fixture_definitions, song_structure)
        # Stage planes for target_plane_name movement blocks. Without
        # this the renderer's plane branch never fires and a
        # plane-targeted block silently falls to spot/point/manual -
        # export and Auto mode had the planes, timeline playback did
        # not (found 2026-07-17).
        self._refresh_stage_planes()

        # The arbiter owns the sender and the 44 Hz loop. The sender is
        # constructed HERE from this module's namespace so tests can
        # monkeypatch shows_artnet_controller.ArtNetSender.
        self._owns_arbiter = arbiter is None
        if arbiter is None:
            arbiter = OutputArbiter(
                config=config, sender=ArtNetSender(target_ip=target_ip))
        self.arbiter = arbiter
        # Kept for introspection/back-compat (the arbiter owns it).
        self.artnet_sender = arbiter._sender

        self.arbiter.set_fixture_maps(self.dmx_manager.fixture_maps)
        self._local_dmx_callback = local_dmx_callback
        if self.arbiter.playback_slot_owner() in (None, SLOT_OWNER):
            self.arbiter.set_local_dmx_callback(local_dmx_callback)

        # Output enabled flag (mirrors arbiter.running).
        self.output_enabled = False

        # Playback state consumed by render() on the arbiter thread;
        # the render lock serialises it against UI-thread mutations.
        self._render_lock = threading.RLock()
        self._state = _STOPPED
        self._last_frames: Frame = {}
        # The output was switched off with the song paused.
        self._paused_while_off = False

        # Current playback time (set from ShowsTab or callback)
        self.current_time = 0.0

        # Position callback for getting fresh audio position each frame.
        self._position_callback: Optional[Callable[[], float]] = None

        # Track active blocks per lane - used for detecting block endings
        # lane_key -> {sublane_type -> set of block ids}
        self.active_block_ids: Dict[str, Dict[str, set]] = {}

        # Reference to light lanes (set from ShowsTab)
        self.light_lanes = []

        # PERFORMANCE: Cache resolved fixtures per lane
        # lane_id -> (targets_tuple, resolved_fixtures, sorted_fixtures)
        self._resolved_fixtures_cache: Dict[int, Tuple[tuple, List, List]] = {}

        # Track fixture fingerprint to avoid redundant rebuilds
        self._last_fixture_fingerprint = rig_fingerprint(config)

        logger.info("ShowsArtNet Controller initialized (arbiter layer)")

    # -- wiring ------------------------------------------------------------

    def set_position_callback(self, callback: Callable[[], float]):
        """Set callback for sample-accurate audio position; render()
        pulls it every frame."""
        self._position_callback = callback

    def set_song_structure(self, song_structure):
        """Update song structure for BPM-aware calculations."""
        self.dmx_manager.set_song_structure(song_structure)

    def set_light_lanes(self, lanes: list):
        """Set light lanes for processing."""
        with self._render_lock:
            self.light_lanes = lanes
            self._resolved_fixtures_cache.clear()
            # The renderer applies the lanes in the order they started
            # in: the running blocks start over, so that a lane put back
            # between two others comes before the lower one again.
            self.active_block_ids.clear()
            self.dmx_manager.clear_active_blocks()
            # Song switch is the natural refresh point for the planes
            # too: stage geometry may have changed on the Stage tab
            # since the last song (cheap - one walk over the fixtures).
            self._refresh_stage_planes()

    def set_local_dmx_callback(
        self, callback: Optional[Callable[[int, bytes], None]]
    ) -> None:
        """Update or clear the embedded-visualizer DMX callback."""
        self._local_dmx_callback = callback
        self.arbiter.set_local_dmx_callback(callback)

    def take_preview_back(self) -> None:
        """Another producer fed its own preview and let go."""
        if self.arbiter.playback_slot_owner() in (None, SLOT_OWNER):
            self.arbiter.set_local_dmx_callback(self._local_dmx_callback)

    def set_target_ip(self, ip: str):
        """Set target IP address for ArtNet packets."""
        self.arbiter.set_target_ip(ip)
        logger.info(f"ArtNet target IP set to: {ip}")

    def update_fixtures(self, force: bool = False):
        """Rebuild fixture mappings when fixtures are added, removed,
        or modified (or groups change members); the arbiter refreshes
        its floor and class masks from the new maps. The running blocks
        start over on the lanes' new fixtures, and a paused show holds
        its frame at the new addresses."""
        current_fingerprint = rig_fingerprint(self.config)
        if not force and current_fingerprint == self._last_fixture_fingerprint:
            return

        self._last_fixture_fingerprint = current_fingerprint
        with self._render_lock:
            self.dmx_manager.rebuild_fixture_maps()
            self._resolved_fixtures_cache.clear()
            self._refresh_stage_planes()
            self.active_block_ids.clear()
            self.dmx_manager.clear_active_blocks()
            if self._state == _PAUSED:
                self._last_frames = self._render_frames()
        self.arbiter.set_fixture_maps(self.dmx_manager.fixture_maps)
        logger.debug(f"ShowsArtNet: Fixture mappings updated ({len(self.config.fixtures)} fixtures)")

    def _refresh_stage_planes(self):
        """Give the renderer the stage's target planes, in the same
        (spatial-module) frame the export sampler and Auto mode use -
        the three consumers of target_plane_name must stay in parity."""
        from autogen.spatial import compute_stage_planes
        self.dmx_manager.set_stage_planes(
            {plane.name: plane
             for plane in compute_stage_planes(self.config)})

    # -- output / transport ------------------------------------------------

    def enable_output(self) -> bool:
        """Enable output: start the arbiter loop as the MASTER output
        switch (the idle floor and the Live busk layer stream). The
        exclusive playback slot is deliberately NOT claimed here -
        enabling output to busk must not lock Auto mode out; the
        timeline claims the slot when it actually PLAYS."""
        # The Shows tab is an editor context: idle keeps the rig
        # visible for authoring. Only a PRIVATE arbiter takes its
        # policy from the producer - on the shared one the shell owns
        # the policy (it follows the active nav section).
        if self._owns_arbiter:
            self.arbiter.set_idle_policy(IDLE_VISIBLE)
        self.output_enabled = True
        if self._paused_while_off:
            self._hold_paused_song()
        self.arbiter.start(SLOT_OWNER)
        logger.info("ArtNet output enabled")
        return True

    def _hold_paused_song(self):
        """The output is back on with the song still paused: hold its
        frame again, unless another producer took the slot meanwhile."""
        self._paused_while_off = False
        if not self.arbiter.acquire_playback_slot(self, SLOT_OWNER):
            return
        self.arbiter.set_local_dmx_callback(self._local_dmx_callback)
        with self._render_lock:
            self._last_frames = self._render_frames()
            self._state = _PAUSED

    def disable_output(self):
        """Disable output: release the slot (if playing) and the loop,
        which stops with one blackout unless another producer (a
        running Auto mode) still needs it."""
        self.output_enabled = False
        with self._render_lock:
            self._paused_while_off |= self._state == _PAUSED
            self._state = _STOPPED
            self._last_frames = {}
        # The loop first: without the slot it would send the idle look.
        self.arbiter.release_loop(SLOT_OWNER)
        self.arbiter.release_playback_slot(SLOT_OWNER)
        logger.info("ArtNet output disabled")

    def start_playback(self) -> bool:
        """Playback started: claim the exclusive playback slot and
        render fresh frames. Returns False - and renders nothing -
        when Auto mode holds the slot (timeline XOR auto applies at
        PLAY time; the transport itself may keep running without
        DMX)."""
        self._paused_while_off = False
        if not self.output_enabled:
            return True   # nothing streams; nothing to claim
        if not self.arbiter.acquire_playback_slot(self, SLOT_OWNER):
            logger.warning("ArtNet playback refused: Auto mode holds the playback slot")
            return False
        # The preview of whoever plays gets the frames (Auto feeds its
        # own while it runs).
        self.arbiter.set_local_dmx_callback(self._local_dmx_callback)
        with self._render_lock:
            self._state = _PLAYING
        logger.info("ArtNet output started")
        return True

    def join_playback(self, position: float) -> bool:
        """Switch the output on with the song in it, from ``position``.
        The slot is claimed before the loop starts, so no frame of the
        idle floor flashes in between. False when another producer holds
        the slot (the output is on all the same)."""
        self.update_position(position)
        self.output_enabled = True
        joined = self.start_playback()
        self.enable_output()
        return joined

    def join_paused(self, position: float) -> None:
        """Switch the output on with the song paused at ``position``: it
        holds its look, also when it never played to the rig. Nothing but
        the output is on while another producer has the slot."""
        self.update_position(position)
        self._paused_while_off = True
        self.enable_output()

    def pause_playback(self):
        """Playback paused: hold (and keep refreshing) the last frame
        instead of dropping to the idle floor mid-song. The slot stays
        claimed - a paused show still owns the rig."""
        with self._render_lock:
            if self._state == _PLAYING:
                self._state = _PAUSED
        logger.info("ArtNet output paused")

    def stop_playback(self):
        """Playback stopped: clear block tracking, stop rendering and
        release the playback slot - the arbiter floor takes over
        (visible in the editor) and Auto may claim the slot."""
        with self._render_lock:
            self._state = _STOPPED
            self._paused_while_off = False
            self._last_frames = {}
            self.active_block_ids.clear()
            self.dmx_manager.clear_active_blocks()
        self.arbiter.release_playback_slot(SLOT_OWNER)
        logger.info("ArtNet output stopped - idle floor takes over")

    def update_position(self, position: float):
        """Update current playback position (from ShowsTab). With a
        position callback set, block processing happens in render()
        with fresh audio position instead. The write takes the render
        lock: render() runs on the arbiter thread and must see ONE time
        for the whole frame."""
        with self._render_lock:
            self.current_time = position
            if self.light_lanes and not self._position_callback:
                self._process_lane_blocks(position)

    def cleanup(self):
        """Cleanup resources. A private arbiter is shut down (socket
        closed); a shared one is released."""
        with self._render_lock:
            self._state = _STOPPED
            self._last_frames = {}
        self.output_enabled = False
        # The loop first, as in disable_output.
        if self._owns_arbiter:
            self.arbiter.shutdown()
        else:
            self.arbiter.release_loop(SLOT_OWNER)
        self.arbiter.release_playback_slot(SLOT_OWNER)
        logger.info("ShowsArtNet Controller cleaned up")

    # -- the arbiter layer contract -----------------------------------------

    def render(self, now: float) -> Frame:
        """One playback frame for the arbiter merge.

        Stopped: {} (floor shows through). Paused: the cached last
        frames, re-sent so the wire keeps refreshing. Playing: pull
        fresh audio position, process lane blocks, recompute DMX and
        return per-universe (values, mask) pairs.

        Runs on the ARBITER thread while the UI keeps editing the same
        lanes and config: every collection it walks is copied first
        (an atomic C-level copy under the GIL), so a block, lane or
        universe added or removed mid-frame can neither raise "changed
        size during iteration" nor shift a list iteration past a block.
        """
        with self._render_lock:
            if self._state == _STOPPED:
                return {}
            if self._state == _PAUSED:
                return self._last_frames

            if self._position_callback:
                try:
                    self.current_time = self._position_callback()
                except Exception:
                    logger.debug("Playback position callback failed", exc_info=True)
                    # keep last known position

            self._last_frames = self._render_frames()
            return self._last_frames

    def _render_frames(self) -> Frame:
        """The frames at ``current_time``."""
        with self._render_lock:
            now_t = self.current_time
            # Block intervals are read here and again in update_dmx; the
            # timeline UI shifts them under the same lock, so a frame
            # never sees a half-applied drag (utils/timeline_edit_lock).
            with TIMELINE_EDIT_LOCK:
                self._process_lane_blocks(now_t)
                self.dmx_manager.update_dmx(now_t)

            frames: Frame = {}
            # The renderer's universes, not the config's: a universe
            # removed in the Setup tab can still have fixtures.
            for universe_id in list(self.dmx_manager.dmx_state):
                frames[universe_id] = self.dmx_manager.get_frame(universe_id)
            return frames

    # -- lane block scheduling (unchanged behaviour) -------------------------

    def _get_resolved_fixtures_cached(self, lane) -> Tuple[List, List]:
        """Resolved and sorted fixtures for a lane, cached per targets."""
        lane_id = id(lane)

        targets = list(getattr(lane, 'fixture_targets', None) or [])
        if not targets and hasattr(lane, 'fixture_group') and lane.fixture_group:
            targets = [lane.fixture_group]

        targets_tuple = tuple(targets)

        if lane_id in self._resolved_fixtures_cache:
            cached_targets, resolved, sorted_fixtures = self._resolved_fixtures_cache[lane_id]
            if cached_targets == targets_tuple:
                return resolved, sorted_fixtures

        resolved = resolve_targets_unique(targets, self.config)
        sorted_fixtures = sorted(resolved, key=lambda f: f.x) if resolved else []
        self._resolved_fixtures_cache[lane_id] = (targets_tuple, resolved, sorted_fixtures)
        return resolved, sorted_fixtures

    def _process_lane_blocks(self, current_time: Optional[float] = None):
        """Process blocks for all lanes at ``current_time`` (default:
        the controller's current time). Lanes and blocks are iterated
        over copies - the UI edits them while this runs on the arbiter
        thread (see render())."""
        if current_time is None:
            current_time = self.current_time
        driving = set()
        for lane in audible_lanes(self.light_lanes):
            resolved_fixtures, _ = self._get_resolved_fixtures_cached(lane)
            if not resolved_fixtures:
                continue

            targets = list(getattr(lane, 'fixture_targets', None) or [])
            if not targets and hasattr(lane, 'fixture_group') and lane.fixture_group:
                targets = [lane.fixture_group]

            # Unique lane key - id + name (multiple lanes can share a name).
            lane_key = f"{id(lane)}_{lane.name}" if lane.name else f"{id(lane)}_{targets[0]}" if targets else f"{id(lane)}_unknown"
            driving.add(lane_key)

            if lane_key not in self.active_block_ids:
                self.active_block_ids[lane_key] = {
                    'dimmer': set(), 'colour': set(),
                    'movement': set(), 'special': set(),
                }

            currently_active = {
                'dimmer': set(), 'colour': set(),
                'movement': set(), 'special': set(),
            }

            for light_block in tuple(lane.light_blocks):
                for sublane_type, sub_blocks in (
                    ('dimmer', light_block.dimmer_blocks),
                    ('colour', light_block.colour_blocks),
                    ('movement', light_block.movement_blocks),
                    ('special', light_block.special_blocks),
                ):
                    for sub_block in tuple(sub_blocks):
                        block_id = id(sub_block)
                        if sub_block.start_time <= current_time < sub_block.end_time:
                            currently_active[sublane_type].add(block_id)
                            if block_id not in self.active_block_ids[lane_key][sublane_type]:
                                if DEBUG_PRINTS:
                                    logger.debug(f"[{current_time:.2f}s] Starting {sublane_type} block on lane {lane.name}")
                                self.dmx_manager.block_started(
                                    lane_key, resolved_fixtures, sub_block,
                                    sublane_type, current_time)
                                self.active_block_ids[lane_key][sublane_type].add(block_id)

            # End blocks that are no longer active (granular per sublane)
            for sublane_type in ('dimmer', 'colour', 'movement', 'special'):
                ended_blocks = self.active_block_ids[lane_key][sublane_type] - currently_active[sublane_type]
                if ended_blocks:
                    if not currently_active[sublane_type]:
                        if DEBUG_PRINTS:
                            logger.debug(f"[{current_time:.2f}s] Ending {sublane_type} blocks on lane {lane.name}")
                        self.dmx_manager.block_ended(lane_key, sublane_type)
                    self.active_block_ids[lane_key][sublane_type] = currently_active[sublane_type]

        # A lane that was removed, muted, soloed away or lost its fixtures lets go at
        # once; nothing above would ever end its running blocks.
        for lane_key in self.active_block_ids.keys() - driving:
            for sublane_type in self.active_block_ids.pop(lane_key):
                self.dmx_manager.block_ended(lane_key, sublane_type)
