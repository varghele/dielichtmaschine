# utils/artnet/shows_artnet_controller.py
# Timeline playback as an output-arbiter layer (docs/output-sync-plan.md
# phase 1). Public API kept from the pre-arbiter controller so the
# Shows tab wiring is unchanged.

import logging
import threading
from PyQt6.QtCore import QObject
from typing import Optional, Dict, Tuple, List, Callable

from config.models import Configuration
from utils.target_resolver import resolve_targets_unique
from .arbiter import Frame, IDLE_VISIBLE, OutputArbiter
from .dmx_manager import DMXManager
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
    scheduling goes through the shared timeline sampler (v1.7).

    The arbiter is created here (private) in phase 1; phase 2 shares
    one arbiter between timeline and Auto via the ``arbiter`` kwarg.
    """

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
        self.arbiter.set_local_dmx_callback(local_dmx_callback)

        # Output enabled flag (mirrors arbiter.running).
        self.output_enabled = False

        # Playback state consumed by render() on the arbiter thread;
        # the render lock serialises it against UI-thread mutations.
        self._render_lock = threading.RLock()
        self._state = _STOPPED
        self._last_frames: Frame = {}
        # The pan alias references of the last rendered frame
        # (pan_references, docs/yoke-export-parity-plan.md Stage 3).
        self._last_pan_refs: Dict[str, Tuple[float, float]] = {}

        # Current playback time (set from ShowsTab or callback)
        self.current_time = 0.0

        # Position callback for getting fresh audio position each frame.
        self._position_callback: Optional[Callable[[], float]] = None

        # Kept for callers that reset it; scheduling is stateless per
        # frame since v1.7 (_process_lane_blocks), so it stays empty.
        self.active_block_ids: Dict[str, Dict[str, set]] = {}

        # Reference to light lanes (set from ShowsTab)
        self.light_lanes = []

        # PERFORMANCE: Cache resolved fixtures per lane
        # lane_id -> (targets_tuple, resolved_fixtures, sorted_fixtures)
        self._resolved_fixtures_cache: Dict[int, Tuple[tuple, List, List]] = {}

        # Track fixture fingerprint to avoid redundant rebuilds
        self._last_fixture_fingerprint = self._get_fixture_fingerprint()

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
            # Song switch is the natural refresh point for the planes
            # too: stage geometry may have changed on the Stage tab
            # since the last song (cheap - one walk over the fixtures).
            self._refresh_stage_planes()

    def set_local_dmx_callback(
        self, callback: Optional[Callable[[int, bytes], None]]
    ) -> None:
        """Update or clear the embedded-visualizer DMX callback."""
        self.arbiter.set_local_dmx_callback(callback)

    def set_target_ip(self, ip: str):
        """Set target IP address for ArtNet packets."""
        self.arbiter.set_target_ip(ip)
        logger.info(f"ArtNet target IP set to: {ip}")

    def _get_fixture_fingerprint(self) -> str:
        """Fingerprint of current fixtures for change detection."""
        parts = []
        for f in self.config.fixtures:
            parts.append(f"{f.name}:{f.universe}:{f.address}:{f.current_mode}")
        return "|".join(sorted(parts))

    def update_fixtures(self, force: bool = False):
        """Rebuild fixture mappings when fixtures are added, removed,
        or modified; the arbiter refreshes its floor and class masks
        from the new maps."""
        current_fingerprint = self._get_fixture_fingerprint()
        if not force and current_fingerprint == self._last_fixture_fingerprint:
            return

        self._last_fixture_fingerprint = current_fingerprint
        with self._render_lock:
            self.dmx_manager.rebuild_fixture_maps()
            self._resolved_fixtures_cache.clear()
            self._refresh_stage_planes()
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
        self.arbiter.start()
        logger.info("ArtNet output enabled")
        return True

    def disable_output(self):
        """Disable output: release the slot (if playing) and stop the
        loop with one blackout. On a SHARED arbiter the loop is only
        stopped when no OTHER producer holds the playback slot - never
        out from under a running Auto mode."""
        self.output_enabled = False
        with self._render_lock:
            self._state = _STOPPED
            self._last_frames = {}
        self.arbiter.release_playback_slot(SLOT_OWNER)
        if self._owns_arbiter \
                or self.arbiter.playback_slot_owner() is None:
            self.arbiter.stop(blackout=True)
        logger.info("ArtNet output disabled")

    def start_playback(self) -> bool:
        """Playback started: claim the exclusive playback slot and
        render fresh frames. Returns False - and renders nothing -
        when Auto mode holds the slot (timeline XOR auto applies at
        PLAY time; the transport itself may keep running without
        DMX)."""
        if not self.output_enabled:
            return True   # nothing streams; nothing to claim
        if not self.arbiter.acquire_playback_slot(self, SLOT_OWNER):
            logger.warning("ArtNet playback refused: Auto mode holds the playback slot")
            return False
        with self._render_lock:
            self._state = _PLAYING
        logger.info("ArtNet output started")
        return True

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
        closed); a shared one is released, and stopped only when no
        OTHER producer still holds the playback slot."""
        with self._render_lock:
            self._state = _STOPPED
            self._last_frames = {}
        was_enabled = self.output_enabled
        self.output_enabled = False
        self.arbiter.release_playback_slot(SLOT_OWNER)
        if self._owns_arbiter:
            self.arbiter.shutdown()
        elif was_enabled and self.arbiter.playback_slot_owner() is None:
            self.arbiter.stop(blackout=True)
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

            now_t = self.current_time
            # Block intervals are read here and again in update_dmx; the
            # timeline UI shifts them under the same lock, so a frame
            # never sees a half-applied drag (utils/timeline_edit_lock).
            with TIMELINE_EDIT_LOCK:
                if self.light_lanes:
                    self._process_lane_blocks(now_t)

                self.dmx_manager.update_dmx(now_t)

            frames: Frame = {}
            for universe_id in list(self.config.universes):
                universe_int = int(universe_id)
                frames[universe_int] = self.dmx_manager.get_frame(universe_int)
            self._last_frames = frames
            self._last_pan_refs = dict(self.dmx_manager.pan_references)
            return frames

    def pan_references(self) -> Dict[str, Tuple[float, float]]:
        """Fixture name -> the movement block's track (pan and tilt,
        degrees) for the frame render() returned last (a paused show
        re-sends that frame, and its references with it). The arbiter's
        hardware pass picks each driven mover's yoke alias by it
        (utils/pan_track)."""
        return self._last_pan_refs

    # -- lane block scheduling ------------------------------------------------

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
        """Schedule every lane at ``current_time`` (default: the
        controller's current time).

        STATELESS per frame, like the Live engine (v1.7 stage 2,
        docs/timeline-ramps-plan.md): the manager's active blocks are
        rebuilt from scratch each call through the shared timeline
        sampler (DMXManager.schedule_lane), so a seek lands exactly
        where play-through would, a block contained in another one
        stops at its own end, and a lane muted or removed mid-song
        goes dark on the next frame. Lanes and blocks are iterated over
        copies - the UI edits them while this runs on the arbiter
        thread (see render())."""
        if current_time is None:
            current_time = self.current_time
        manager = self.dmx_manager
        manager.clear_active_blocks()
        for lane in tuple(self.light_lanes):
            if lane.muted:
                continue

            resolved_fixtures, _ = self._get_resolved_fixtures_cached(lane)
            if not resolved_fixtures:
                continue

            targets = list(getattr(lane, 'fixture_targets', None) or [])
            if not targets and hasattr(lane, 'fixture_group') and lane.fixture_group:
                targets = [lane.fixture_group]

            # Unique lane key - id + name (multiple lanes can share a name).
            lane_key = f"{id(lane)}_{lane.name}" if lane.name else f"{id(lane)}_{targets[0]}" if targets else f"{id(lane)}_unknown"

            manager.schedule_lane(lane_key, resolved_fixtures,
                                  lane.light_blocks, current_time)
