"""
Auto DMX Controller - Auto mode as an output-arbiter layer
(docs/output-sync-plan.md phase 2).

Auto renders through the arbiter's EXCLUSIVE playback slot (timeline
XOR auto - starting one while the other holds the slot is refused,
never silently evicted). The engine tick and DMX computation happen
in ``render()`` at the arbiter's 44 Hz cadence (the old private loop
ran at 30); universe remapping and the broadcast visualizer mirror
are arbiter features now instead of a second private sender.
"""

from typing import Optional, Dict, Callable, Tuple

import numpy as np

from utils.artnet.arbiter import (
    Frame, IDLE_BLACKOUT, OutputArbiter, artnet_targets_from_config,
)
from utils.artnet.dmx_manager import DMXManager
from utils.artnet.sender import ArtNetSender
from config.models import Configuration
from auto.engine import AutoShowEngine
from auto.submasters import ColourSubmasters

# The slot owner tag; the Shows controller uses "timeline".
SLOT_OWNER = "auto"


class AutoDMXController:
    """Auto mode's playback-slot adapter."""

    # From start to stop no idle look shows through: a lamp Auto mode gives
    # no brightness is dark, also when SETUP or SHOW is open.
    hides_idle_look = True

    def __init__(self, config: Configuration, fixture_definitions: dict,
                 target_ip: str = "192.168.1.151",
                 local_dmx_callback: Optional[Callable[[int, bytes], None]] = None,
                 arbiter: Optional[OutputArbiter] = None):
        """
        Args:
            config: Fixture configuration from the main app
            fixture_definitions: QLC+ fixture definition dicts
            target_ip: ArtNet node for every universe; empty: each
                universe goes to its own from the project
            local_dmx_callback: Optional ``(universe, dmx_bytes)`` hook
                invoked with each post-merge frame (embedded
                visualizer).
            arbiter: Optional shared OutputArbiter (from MainWindow).
                When omitted a private one is created.
        """
        self.config = config

        # Renderer (no socket).
        self.dmx_manager = DMXManager(config, fixture_definitions)
        # Also for the table (utils/frame_table/sources.AutoSource).
        self.submasters = ColourSubmasters()

        self._owns_arbiter = arbiter is None
        if arbiter is None:
            arbiter = OutputArbiter(
                config=config, sender=ArtNetSender(target_ip=target_ip))
        self.arbiter = arbiter
        # Kept for introspection/back-compat (the arbiter owns it).
        self.artnet_sender = arbiter._sender

        # Auto's routing: its own node, universe mapping and mirror (None
        # = leave the arbiter's) and preview. A running show keeps the arbiter's
        # until Auto holds the slot - its start may be refused.
        self._target_ip = target_ip
        self._universe_mapping: Optional[Dict[int, int]] = None
        self._mirror: Optional[bool] = None
        self._local_dmx_callback = local_dmx_callback
        self._apply_routing()

        # Auto is a live context: idle means blackout, not the
        # editor's "fixtures visible" floor. Only a PRIVATE arbiter
        # takes its policy from the producer - on the shared one the
        # shell owns the policy (it follows the active nav section,
        # and Auto lives inside LIVE, which idles to blackout anyway).
        if self._owns_arbiter:
            self.arbiter.set_idle_policy(IDLE_BLACKOUT)

        # Engine reference
        self._engine: Optional[AutoShowEngine] = None
        self._running = False

    # -- wiring ------------------------------------------------------------

    def set_engine(self, engine: AutoShowEngine):
        """Connect the Auto show engine."""
        self._engine = engine
        engine.set_dmx_manager(self.dmx_manager)

    def set_target_ip(self, ip: str):
        """Change ArtNet target IP at runtime (empty: see __init__)."""
        self._target_ip = ip
        self._apply_routing()

    def set_mirror_to_visualizer(self, enabled: bool):
        """Enable/disable mirroring DMX to broadcast for the visualizer."""
        self._mirror = enabled
        self._apply_routing()

    def set_local_dmx_callback(
        self, callback: Optional[Callable[[int, bytes], None]]
    ) -> None:
        """Update or clear the embedded-visualizer DMX hook after init."""
        self._local_dmx_callback = callback
        self._apply_routing()

    def set_universe_mapping(self, mapping: Dict[int, int]):
        """Set universe mapping.

        Args:
            mapping: {config_universe_id: artnet_universe_number}
                     e.g. {1: 0, 2: 1} for Enttec ODE port 0 + port 1
        """
        self._universe_mapping = dict(mapping)
        self._apply_routing()

    def _apply_routing(self) -> None:
        """Hand Auto's routing and channel maps to the arbiter, unless
        another producer holds the playback slot."""
        arbiter = self.arbiter
        if arbiter.playback_slot_owner() not in (None, SLOT_OWNER):
            return
        if self._target_ip:
            arbiter.set_target_ip(self._target_ip)
        else:
            arbiter.set_targets(
                artnet_targets_from_config(self.dmx_manager.config))
        if self._universe_mapping is not None:
            arbiter.set_universe_mapping(self._universe_mapping)
        if self._mirror is not None:
            arbiter.set_broadcast_mirror(self._mirror)
        arbiter.set_fixture_maps(self.dmx_manager.fixture_maps,
                                 self.dmx_manager.config)
        arbiter.set_local_dmx_callback(self._local_dmx_callback)

    def update_fixtures(self) -> None:
        """Follow a rig edit: the engine keeps running, on new maps."""
        self.dmx_manager.rebuild_fixture_maps()
        self._apply_routing()

    # -- transport -----------------------------------------------------------

    def start(self) -> bool:
        """Claim the playback slot and start streaming. Returns False
        (and starts nothing) when the timeline holds the slot - the
        caller surfaces that to the user."""
        if self._running:
            return True
        if not self.arbiter.acquire_playback_slot(self, SLOT_OWNER):
            return False
        self._apply_routing()

        if self._engine:
            self._engine.start()
        self._running = True
        self.arbiter.start(SLOT_OWNER)
        return True

    def stop(self):
        """Stop the engine and release the slot and the loop. A SHARED
        arbiter keeps streaming while OUTPUT is on (or a show plays) and
        blacks out otherwise; the shell then puts its own routing back
        (MainWindow.output_arbiter)."""
        if self._engine:
            self._engine.stop()
        self._running = False
        # The loop first: without the slot it would send the idle look.
        if self._owns_arbiter:
            self.arbiter.shutdown()
        else:
            self.arbiter.release_loop(SLOT_OWNER)
        self.arbiter.release_playback_slot(SLOT_OWNER)

    # -- the arbiter layer contract -------------------------------------------

    def render(self, now: float) -> Frame:
        """One Auto frame: advance the engine, recompute DMX, return
        per-universe (values, mask) pairs. Empty when not running."""
        if not self._running:
            return {}
        if self._engine:
            self._engine.tick(now)
        manager = self.dmx_manager
        # Before and after: FILL NOW changes the blocks from the UI thread.
        playing = [dict(a) for a in list(manager.active_blocks.values())]
        manager.update_dmx(now)
        playing += [dict(a) for a in list(manager.active_blocks.values())]
        # As the timeline: a removed universe can still have fixtures.
        frames: Frame = {u: manager.get_frame(u)
                         for u in list(manager.dmx_state)}
        values = np.frombuffer(
            b"".join(v for v, _ in frames.values()), np.uint8).copy()
        self.submasters.apply(values, {u: n for n, u in enumerate(frames)},
                              manager.fixture_maps, playing)
        return {u: (values[512 * n:512 * n + 512].tobytes(), mask)
                for n, (u, (_, mask)) in enumerate(frames.items())}

    def pan_references(self) -> Dict[str, Tuple[float, float]]:
        """Channel map key -> the movement block's track (pan and tilt,
        degrees) for the last frame: Auto's movement blocks keep their
        yoke alias like the timeline's (utils/pan_track)."""
        if not self._running:
            return {}
        return self.dmx_manager.pan_references
