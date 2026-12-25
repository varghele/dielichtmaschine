# utils/artnet/arbiter.py
"""The single output arbiter (docs/output-sync-plan.md).

One `OutputArbiter` owns the one ArtNetSender and the one send loop;
every producer of light is a LAYER that renders `(values, mask)`
frames on demand and nobody else touches a socket. The stack, top
wins:

    DBO (post-merge kill)  >  Live busk  >  playback slot
    (timeline XOR auto)    >  pause look (v1.8)  >  idle floor

Merge rules (locked 2026-07-11): strict priority (LTP) for every
channel except dimmer-class channels, which merge HTP (max) BETWEEN
LAYERS; the idle floor never participates in HTP - it only shows
through where no layer claims. The grandmaster scales, and DBO
zeroes, each fixture's intensity channels post-merge: the dimmer
channel where one exists, else the colour channels (a dumb RGB par
has no dimmer, and a grandmaster that skipped it would be a no-op).

A frame is `{config_universe_id: (values512, mask512)}` - the mask is
the claim mask from DMXManager.get_frame (1 = deliberately driven,
a written 0 is a claim to zero). Unclaimed channels fall through.

The loop runs at the ArtNet ceiling (44 Hz) and PULLS: each tick asks
the table of the whole rig for the frame (light_engine.py,
utils/frame_table), which reads the state of the layers. Without one
("classic") it calls every active layer's `render(now)` and merges the
frames; a layer that raises then only loses its own frame. Both under
the arbiter lock, both the same light. Sends are forced past the
sender's own rate limit - the loop is the rate limiter.
"""

import logging
import threading
import time
from contextlib import nullcontext
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from utils import user_warnings

from .dmx_manager import channel_map_of
from .light_engine import TABLE, TableEngine, light_engine, short_turns
from .sender import ArtNetSender

logger = logging.getLogger(__name__)

# One layer frame: config universe id -> (512 value bytes, 512 claim bytes).
Frame = Dict[int, Tuple[bytes, bytes]]

# Idle floor policies (user decision 2026-07-11): the editor keeps the
# rig visible for authoring, live contexts drop to blackout (the pause
# look replaces blackout in v1.8). While a song plays or is paused, or
# Auto mode runs, there is no floor in either (user decisions 2026-12-23
# and 2026-12-25, see hides_idle_look).
IDLE_VISIBLE = "visible"
IDLE_BLACKOUT = "blackout"

TICK_HZ = 44  # ArtNet ceiling; the two legacy senders looped at 30.

# How long stop() waits for the loop thread before giving up on it. A
# loop that overruns this (a stuck layer render) is abandoned: its stop
# event stays set, so it exits on its own and never sends again.
STOP_JOIN_TIMEOUT = 1.0

BROADCAST_IP = "255.255.255.255"

# ArtNet's 15-bit port address.
MAX_ARTNET_UNIVERSE = 32767


def artnet_targets_from_config(config) -> Dict[int, str]:
    """{config universe id: address} of the universes with a "Target IP" in
    the Setup tab. The others are broadcast (user decision 2026-12-23),
    which leaves through ONE network interface and does not reach a node
    on another one. A universe set to E1.31 or DMX USB, which the app sends
    as ArtNet too, has no address to enter: it goes to the first node, as
    all of them did before each had its own."""
    targets, others = {}, []
    for uid, universe in (getattr(config, "universes", None) or {}).items():
        output = getattr(universe, "output", None) or {}
        if output.get("plugin") != "ArtNet":
            others.append(int(uid))
            continue
        ip = ((output.get("parameters") or {}).get("ip") or "").strip()
        if ip:
            targets[int(uid)] = ip
    nodes = [uid for uid in sorted(targets) if targets[uid] != BROADCAST_IP]
    if nodes:
        targets.update(dict.fromkeys(others, targets[nodes[0]]))
    return targets


def _universe_ids(config) -> set:
    """Every universe that is sent: declared, or with a fixture on it."""
    ids = {int(u) for u in getattr(config, "universes", None) or {}}
    ids |= {int(f.universe) for f in getattr(config, "fixtures", None) or []}
    return ids - dark_universes_from_config(config)


def broadcast_universes(config) -> List[int]:
    """The universes that go to the whole network, with or without the
    user choosing it."""
    targets = artnet_targets_from_config(config)
    return sorted(uid for uid in _universe_ids(config)
                  if targets.get(uid, BROADCAST_IP) == BROADCAST_IP)


def universe_list(uids: Iterable[int]) -> str:
    """"U1-U4, U7" for the user."""
    runs: List[List[int]] = []
    for uid in sorted(uids):
        if runs and uid == runs[-1][1] + 1:
            runs[-1][1] = uid
        else:
            runs.append([uid, uid])
    return ", ".join(f"U{a}" if a == b else f"U{a}-U{b}" for a, b in runs)


def _configured_wire_universe(universe) -> Optional[int]:
    """The ArtNet universe number set for a universe in the Setup tab
    (0-based; a subnet counts 16 universes), or None when it is not an
    ArtNet output or the number is unusable."""
    output = getattr(universe, "output", None) or {}
    if output.get("plugin") != "ArtNet":
        return None
    params = output.get("parameters") or {}
    try:
        number = int(str(params.get("universe", "")).strip())
        subnet = int(str(params.get("subnet") or "0").strip())
    except ValueError:
        return None
    wire = subnet * 16 + number
    if number < 0 or subnet < 0 or wire > MAX_ARTNET_UNIVERSE:
        return None
    return wire


def dark_universes_from_config(config) -> set:
    """The universes nothing is sent for, though fixtures are patched to
    them (see Configuration.dark_universes)."""
    dark = getattr(config, "dark_universes", None)
    return dark() if dark is not None else set()


def universe_mapping_from_config(config,
                                 one_node: bool = False) -> Dict[int, int]:
    """{config universe id: 0-based ArtNet universe} for every universe
    the config declares or patches a fixture in, without the dark ones.

    The number set in the Setup tab counts; without one it is the id
    minus one. Two universes that reach the same node never share a number
    (their frames would alternate on the wire): the lowest id keeps it,
    another one gets the id minus one as well, or the next free number.
    ``one_node``: everything goes to one address, whatever the project says
    (the viewer; Auto mode with an address of its own)."""
    declared = getattr(config, "universes", None) or {}
    targets = {} if one_node else artnet_targets_from_config(config)
    mapping: Dict[int, int] = {}
    taken: Dict[int, set] = {}          # number: the addresses that get it
    left_over = []

    def free(uid, wire):
        there = taken.get(wire, set())
        ip = targets.get(uid, BROADCAST_IP)
        return not there or not (
            ip in there or any(map(_reaches_many, {ip} | there)))

    def take(uid, wire):
        mapping[uid] = wire
        taken.setdefault(wire, set()).add(targets.get(uid, BROADCAST_IP))

    for uid in sorted(_universe_ids(config)):
        wire = _configured_wire_universe(declared.get(uid))
        if wire is None or not free(uid, wire):
            left_over.append((uid, wire))
        else:
            take(uid, wire)
    for uid, clash in left_over:
        wire = uid - 1
        while not free(uid, wire):
            wire += 1
        take(uid, wire)
        if clash is not None and not one_node:
            user_warnings.warn(
                f"ArtNet universe {clash} is set for more than one "
                f"universe; universe {uid} is sent as {wire} instead",
                category="output", once_key=f"artnet-universe:{uid}:{clash}")
    return mapping


def _reaches_many(ip: str) -> bool:
    """Broadcast, also that of one network (2.255.255.255)."""
    return ip.endswith(".255")


# set_fixtures_visible() equivalents for the visible floor (values by
# channel class; colour wheel 0 = open/white, pan/tilt 127 = centered).
_VISIBLE_FULL = 255
_VISIBLE_WHEEL_OPEN = 0
_VISIBLE_CENTER = 127

# FixtureChannelMap attributes that count as colour intensity - the
# grandmaster fallback for fixtures without a dimmer channel.
_COLOUR_CHANNEL_ATTRS = (
    "red_channels", "green_channels", "blue_channels", "white_channels",
    "amber_channels", "cyan_channels", "magenta_channels",
    "yellow_channels", "uv_channels", "lime_channels",
)


# ---------------------------------------------------------------------------
# Pure merge core (unit-tested without sockets or threads)
# ---------------------------------------------------------------------------

def build_channel_class_masks(fixture_maps) -> Tuple[Dict[int, bytearray],
                                                     Dict[int, bytearray]]:
    """Per-universe channel-class masks from FixtureChannelMaps.

    Returns ``(htp_masks, gm_masks)``:

    - ``htp_masks``: 1 on dimmer-class channels - the only channels
      that merge HTP between layers.
    - ``gm_masks``: the channels the grandmaster scales and DBO kills:
      a fixture's dimmer channels where it has any, else its colour
      intensity channels.
    """
    htp: Dict[int, bytearray] = {}
    gm: Dict[int, bytearray] = {}

    def _mask(masks, universe):
        if universe not in masks:
            masks[universe] = bytearray(512)
        return masks[universe]

    for fixture_map in fixture_maps.values():
        universe = fixture_map.universe
        if fixture_map.dimmer_channels:
            for offset in fixture_map.dimmer_channels:
                _, channel = fixture_map.get_absolute_address(offset)
                if 0 <= channel < 512:
                    _mask(htp, universe)[channel] = 1
                    _mask(gm, universe)[channel] = 1
        else:
            for attr in _COLOUR_CHANNEL_ATTRS:
                for offset in getattr(fixture_map, attr):
                    _, channel = fixture_map.get_absolute_address(offset)
                    if 0 <= channel < 512:
                        _mask(gm, universe)[channel] = 1
    return htp, gm


def render_visible_floor(fixture_maps) -> Frame:
    """The "fixtures visible" idle floor: dimmer + RGBW full, shutter
    open, colour wheel open, pan/tilt centered - the exact writes of
    DMXManager.set_fixtures_visible, expressed as a claimed frame."""
    values: Dict[int, bytearray] = {}
    claims: Dict[int, bytearray] = {}

    def _write(fixture_map, offsets, value):
        for offset in offsets:
            _, channel = fixture_map.get_absolute_address(offset)
            if not 0 <= channel < 512:
                continue
            universe = fixture_map.universe
            if universe not in values:
                values[universe] = bytearray(512)
                claims[universe] = bytearray(512)
            values[universe][channel] = value
            claims[universe][channel] = 1

    for fixture_map in fixture_maps.values():
        _write(fixture_map, fixture_map.dimmer_channels, _VISIBLE_FULL)
        _write(fixture_map, fixture_map.red_channels, _VISIBLE_FULL)
        _write(fixture_map, fixture_map.green_channels, _VISIBLE_FULL)
        _write(fixture_map, fixture_map.blue_channels, _VISIBLE_FULL)
        _write(fixture_map, fixture_map.white_channels, _VISIBLE_FULL)
        for offset, value in fixture_map.shutter_open.items():
            _write(fixture_map, [offset], value)
        _write(fixture_map, fixture_map.color_wheel_channels,
               _VISIBLE_WHEEL_OPEN)
        for attr in ("pan_channels", "tilt_channels",
                     "pan_fine_channels", "tilt_fine_channels"):
            _write(fixture_map, getattr(fixture_map, attr), _VISIBLE_CENTER)

    return {u: (bytes(values[u]), bytes(claims[u])) for u in values}


def compose(universes: Iterable[int], floor: Frame, layers: List[Frame],
            htp_masks: Dict[int, bytearray], grandmaster: int = 100,
            dbo: bool = False,
            gm_masks: Optional[Dict[int, bytearray]] = None,
            blackout: bool = False,
            lit_masks: Optional[Dict[int, bytearray]] = None,
            ) -> Dict[int, bytearray]:
    """Merge the floor and the layer frames (bottom-up order) into one
    output buffer per universe, then apply grandmaster/DBO.

    Pure: frames in, buffers out. The floor is fall-through only; a
    layer channel claimed on top of ANOTHER LAYER's claim merges HTP
    if dimmer-class, else the upper layer wins (LTP). A claim to zero
    is a claim (it beats the floor and, on non-HTP channels, lower
    layers). ``blackout`` is the soft one: like DBO, but the channels of
    ``lit_masks`` (the groups whose FLASH is held) stay lit.
    """
    all_universes = set(int(u) for u in universes) | set(floor)
    for frame in layers:
        all_universes |= set(frame)

    gm_masks = gm_masks or {}
    grandmaster = max(0, min(100, int(grandmaster)))
    if grandmaster < 100:
        gm_table = bytes(v * grandmaster // 100 for v in range(256))
    else:
        gm_table = None

    out: Dict[int, bytearray] = {}
    for universe in all_universes:
        values = bytearray(512)
        floor_pair = floor.get(universe)
        if floor_pair is not None:
            floor_values, floor_mask = floor_pair
            for channel in range(512):
                if floor_mask[channel]:
                    values[channel] = floor_values[channel]

        htp = htp_masks.get(universe)
        layer_claims = bytearray(512)   # claims ABOVE the floor
        for frame in layers:
            pair = frame.get(universe)
            if pair is None:
                continue
            layer_values, layer_mask = pair
            for channel in range(512):
                if not layer_mask[channel]:
                    continue
                if (htp is not None and htp[channel]
                        and layer_claims[channel]):
                    if layer_values[channel] > values[channel]:
                        values[channel] = layer_values[channel]
                else:
                    values[channel] = layer_values[channel]
                layer_claims[channel] = 1

        gm = gm_masks.get(universe)
        if gm is not None:
            if dbo:
                for channel in range(512):
                    if gm[channel]:
                        values[channel] = 0
            else:
                if blackout:
                    lit = (lit_masks or {}).get(universe)
                    for channel in range(512):
                        if gm[channel] and not (lit and lit[channel]):
                            values[channel] = 0
                if gm_table is not None:
                    for channel in range(512):
                        if gm[channel]:
                            values[channel] = gm_table[values[channel]]

        out[universe] = values
    return out


def merge_pan_references(rendered,
                         fixture_maps) -> Dict[str, Tuple[float, float]]:
    """The yoke alias references for one merged frame
    (docs/yoke-export-parity-plan.md, Stage 3 and the tilt-flip alias):
    channel map key (the fixture's name, unless another has it too)
    -> the block's track (pan, tilt; degrees), from the
    layer whose claim WINS the mover's pan channel.

    ``rendered`` is ``[(layer, frame)]`` bottom up. A layer offers
    references through an optional ``pan_references()`` (the playback
    producers, whose DMXManager tracks each movement block's pan); a
    layer that claims the pan channel without offering one (the Live
    busk, the pause look) clears it, so its aim keeps the principal
    value as before. Pure apart from calling ``pan_references()``."""
    offered = []
    for layer, frame in rendered:
        getter = getattr(layer, "pan_references", None)
        refs = None
        if getter is not None:
            try:
                refs = getter() or None
            except Exception:
                logger.exception("pan_references failed: %r", layer)
        offered.append((frame, refs))
    if not any(refs for _, refs in offered):
        return {}
    out: Dict[str, Tuple[float, float]] = {}
    for key, fmap in fixture_maps.items():
        fx = getattr(fmap, "fixture", None)
        pans = getattr(fmap, "pan_channels", None)
        if fx is None or not pans:
            continue
        universe, channel = fmap.get_absolute_address(pans[0])
        if not 0 <= channel < 512:
            continue
        reference = None
        for frame, refs in offered:
            pair = frame.get(universe)
            if pair is None or not pair[1][channel]:
                continue
            reference = (refs or {}).get(key)
        if reference is not None:
            out[key] = reference
    return out


# ---------------------------------------------------------------------------
# The arbiter
# ---------------------------------------------------------------------------

class OutputArbiter:
    """One send loop, one sender, layered producers.

    Layers plug into named SLOTS (never a free-form priority list):
    ``set_playback_layer`` is the exclusive playback slot (timeline
    XOR auto - phase 2 enforces the swap), ``set_live_layer`` the busk
    surface (phase 3), ``set_pause_look_layer`` v1.8. A layer is any
    object with ``render(now) -> Frame``; returning {} means "nothing
    running, let lower layers through". One with a true
    ``hides_idle_look`` takes the idle floor away while it holds its
    slot (a song and Auto mode: what they do not drive is dark).

    Thread-safety: slot/config mutators and the tick both take the
    arbiter lock; layer ``render`` is called under it, so layers may
    mutate their own state from the UI thread behind the same lock via
    the mutators they already own.
    """

    def __init__(self, config=None, sender: Optional[ArtNetSender] = None,
                 target_ip: str = BROADCAST_IP,
                 tick_hz: int = TICK_HZ, engine: Optional[str] = None):
        """``engine``: light_engine.TABLE or CLASSIC, None = the user's."""
        self._lock = threading.RLock()
        self._sender = sender if sender is not None \
            else ArtNetSender(target_ip=target_ip)
        self._tick_interval = 1.0 / float(tick_hz)

        # ({config universe id: address}, the address of all others).
        self._targets: Tuple[Dict[int, str], str] = (
            {}, getattr(self._sender, "target_ip", target_ip))
        # config universe id -> ArtNet universe number (0-based wire).
        self._universe_mapping: Dict[int, int] = \
            universe_mapping_from_config(config)
        self._universes: set = set(self._universe_mapping)
        # Never sent, whatever a layer renders (see set_dark_universes).
        self._dark: set = dark_universes_from_config(config)
        # The same for the mirror; None = as the node (see
        # set_viewer_mapping).
        self._viewer_mapping: Optional[Dict[int, int]] = None

        self._playback_layer = None
        self._playback_owner: Optional[str] = None
        self._live_layer = None
        self._pause_look_layer = None
        # A producer that is ready to take the playback slot.
        self._next_playback_layer = None

        self._config = config
        self._engine = TableEngine(self._layers) \
            if (engine or light_engine()) == TABLE else None

        # Optional broadcast mirror (Auto mode's visualizer path,
        # generalised): a second sender that repeats every frame to
        # broadcast when the primary target is unicast.
        self._mirror_enabled = False
        self._mirror_sender: Optional[ArtNetSender] = None

        self._fixture_maps: Dict = {}
        self._htp_masks: Dict[int, bytearray] = {}
        self._gm_masks: Dict[int, bytearray] = {}
        self._idle_policy = IDLE_VISIBLE
        self._floor: Frame = {}

        self._grandmaster = 100
        self._dbo = False
        self._blackout = False
        self._lit_fixtures: tuple = ()      # held by FLASH meanwhile

        self._local_dmx_callback: Optional[Callable[[int, bytes], None]] = \
            None

        self._thread: Optional[threading.Thread] = None
        # Who needs the loop (see start/release_loop).
        self._loop_owners: set = set()
        # One stop event PER RUN: a loop that outlives stop()'s join
        # keeps its own (set) event, so a restart cannot revive it.
        self._stop_event = threading.Event()
        # Serialises every socket use (frame sends, the blackout, close)
        # so a late frame from an abandoned loop can neither follow the
        # blackout onto the wire nor hit a closed socket.
        self._send_lock = threading.Lock()

        # Monotonic frame counter for status displays (the Live tab's
        # OUT chip polls it to light its activity dot).
        self._frames_sent = 0

    # -- configuration ---------------------------------------------------

    @property
    def uses_table(self) -> bool:
        """Whether utils/frame_table calculates the light."""
        return self._engine is not None

    def _layers(self):
        """For the table: the layers bottom up, and who may play next."""
        return ((self._pause_look_layer, self._playback_layer,
                 self._live_layer), self._next_playback_layer)

    def _tell_engine(self) -> None:
        if self._engine is not None and self._config is not None \
                and self._fixture_maps:
            self._engine.set_rig(self._config, self._fixture_maps,
                                 self._universes)

    def stage_changed(self) -> None:
        """Fixtures, marks or the rows of a matrix are somewhere else (the
        table would find out by itself, but only after a second or so)."""
        if self._engine is not None:
            self._engine.stage_changed()

    def set_fixture_maps(self, fixture_maps, config=None) -> None:
        """Adopt the fixture channel maps (from the playback layer's
        DMXManager): rebuilds the HTP/grandmaster class masks and the
        idle floor, learns any universes the maps introduce, and
        forwards the maps to map-less layers (the Live busk layer and
        the future pause look render through the same maps). ``config``:
        the project they belong to, None = as before."""
        with self._lock:
            if config is not None:
                self._config = config
            self._fixture_maps = dict(fixture_maps)
            self._htp_masks, self._gm_masks = \
                build_channel_class_masks(self._fixture_maps)
            for fixture_map in self._fixture_maps.values():
                universe = int(fixture_map.universe)
                if universe not in self._universes:
                    self._universes.add(universe)
                    if universe not in self._universe_mapping:
                        wire = self._wire_universe(universe)
                        if wire is not None:
                            self._universe_mapping[universe] = wire
            self._rebuild_floor()
            self._forward_fixture_maps()
            self._tell_engine()

    def _forward_fixture_maps(self) -> None:
        for layer in (self._live_layer, self._pause_look_layer):
            forward = getattr(layer, "set_fixture_maps", None)
            if forward is not None:
                forward(self._fixture_maps)

    def set_idle_policy(self, policy: str) -> None:
        """"visible" (editor: rig lit for authoring) or "blackout"
        (live contexts). The shell wires this to the active surface."""
        with self._lock:
            self._idle_policy = policy if policy in (IDLE_VISIBLE,
                                                     IDLE_BLACKOUT) \
                else IDLE_VISIBLE
            self._rebuild_floor()

    def _rebuild_floor(self) -> None:
        if self._idle_policy == IDLE_VISIBLE:
            self._floor = render_visible_floor(self._fixture_maps)
        else:
            self._floor = {}

    def set_universe_mapping(self, mapping: Dict[int, int]) -> None:
        """{config universe id: ArtNet universe number} - Auto mode's
        venue remapping, generalised to every producer. While frames
        stream, an ArtNet universe that is no longer sent gets one
        blackout: its node would hold the last frame forever."""
        with self._lock:
            node, viewer = self._routes(), self._viewer_universes()
            before = self._universes
            self._universe_mapping = dict(mapping)
            self._universes = {int(u) for u in mapping} | {
                int(m.universe) for m in self._fixture_maps.values()}
            if self._universes - before:
                self._tell_engine()
            node -= self._routes()
            viewer -= self._viewer_universes()
        if (node or viewer) and self.running:
            self._send_blackout(node, viewer)

    def set_viewer_mapping(self, mapping: Dict[int, int]) -> None:
        """The numbers the standalone viewer was told with the open
        project. The mirror keeps them while Auto mode or a venue
        pre-flight sends other ones to the node."""
        with self._lock:
            viewer = self._viewer_universes()
            self._viewer_mapping = dict(mapping)
            viewer -= self._viewer_universes()
        if viewer and self.running:
            self._send_blackout((), viewer)

    def set_dark_universes(self, universes: Iterable[int]) -> None:
        """Universes deleted in the Setup tab with fixtures left on them.
        Their node gets one blackout while frames stream and nothing
        after it; the previews get them dark."""
        with self._lock:
            node, viewer = self._routes(), self._viewer_universes()
            self._dark = {int(u) for u in universes}
            node -= self._routes()
            viewer -= self._viewer_universes()
        if (node or viewer) and self.running:
            self._send_blackout(node, viewer)

    def forget_universes(self) -> None:
        """Drop every universe learned so far (another project was
        opened; the loop is stopped and the old rig dark)."""
        with self._lock:
            self._universes = set()
            self._universe_mapping = {}
            self._viewer_mapping = None
            self._dark = set()
            if self._engine is not None:
                self._engine.forget()

    def _route(self, universe: int) -> Optional[Tuple[str, int]]:
        """(address, ArtNet universe) ``universe`` is sent to, or None."""
        wire = self._wire_universe(universe)
        if wire is None:
            return None
        targets, other = self._targets
        return targets.get(universe, other), wire

    def _routes(self) -> set:
        """Every (address, ArtNet universe) the loop sends to."""
        with self._lock:
            return {self._route(u) for u in self._universes} - {None}

    def _send_to(self, route: Tuple[str, int], values) -> None:
        """One universe to its node (under the send lock)."""
        self._sender.target_ip, wire = route
        self._sender.send_dmx(wire, values, force=True)

    def _viewer_universes(self) -> set:
        """The ArtNet universes the mirror sends to."""
        with self._lock:
            wires = {self._wire_universe(u, self._viewer_mapping)
                     for u in self._universes}
            return wires - {None}

    def _wire_universe(self, universe: int,
                       mapping: Optional[Dict[int, int]] = None
                       ) -> Optional[int]:
        """The number ``universe`` is sent as. One without a mapping (a
        layer still renders a removed universe) is the id minus one, but
        never the number another universe is sent as (None). A dark one
        is not sent."""
        if universe in self._dark:
            return None
        if mapping is None:
            mapping = self._universe_mapping
        if universe in mapping:
            return mapping[universe]
        return None if universe - 1 in mapping.values() else universe - 1

    def set_target_ip(self, ip: str) -> None:
        """Send every universe to one node."""
        self._set_targets({}, ip)

    def set_targets(self, targets: Dict[int, str]) -> None:
        """{config universe id: address}, each universe to its own node;
        those without an address are broadcast."""
        self._set_targets(dict(targets), BROADCAST_IP)

    def _set_targets(self, targets: Dict[int, str], other: str) -> None:
        """While frames stream, a node that no longer gets a universe gets
        one blackout for it (it would hold the last frame forever)."""
        with self._lock:
            node = self._routes()
            self._targets = (targets, other)
            node -= self._routes()
        if node and self.running:
            self._send_blackout(node, ())

    def set_local_dmx_callback(
            self, callback: Optional[Callable[[int, bytes], None]]) -> None:
        """Per-universe post-merge frame hook for the embedded
        visualizer: called with (config universe id, 512 bytes)."""
        with self._lock:
            self._local_dmx_callback = callback

    def set_grandmaster(self, percent: int) -> None:
        with self._lock:
            self._grandmaster = max(0, min(100, int(percent)))

    def set_dbo(self, on: bool) -> None:
        with self._lock:
            self._dbo = bool(on)

    def set_blackout(self, on: bool, lit_fixtures: Iterable = ()
                     ) -> None:
        """The soft blackout: everything dark but ``lit_fixtures``, the
        fixtures of the groups whose FLASH is held."""
        with self._lock:
            self._blackout = bool(on)
            self._lit_fixtures = tuple(lit_fixtures)

    def _lit_masks(self) -> Dict[int, bytearray]:
        """The intensity channels the soft blackout leaves alone."""
        if not (self._blackout and self._lit_fixtures):
            return {}
        maps = (channel_map_of(self._fixture_maps, fixture)
                for fixture in self._lit_fixtures)
        return build_channel_class_masks(
            {i: m for i, m in enumerate(maps) if m is not None})[1]

    def set_broadcast_mirror(self, enabled: bool,
                             sender: Optional[ArtNetSender] = None) -> None:
        """Repeat every merged frame on a second sender so the LOCAL
        standalone visualizer always receives ArtNet, whatever the
        primary target is. The default mirror goes to loopback
        (127.0.0.1): a 255.255.255.255 broadcast leaves via ONE
        interface on a multi-homed machine (the default route), which
        is typically NOT the lighting NIC and does not reliably reach
        local listeners - the viewer went dark exactly that way once
        output learned to unicast to the node (2026-07-13). A viewer on
        ANOTHER machine should be fed by pointing the primary target at
        it or at broadcast. Pass ``sender`` to inject a stub in tests."""
        with self._lock:
            self._mirror_enabled = bool(enabled)
            if sender is not None:
                self._mirror_sender = sender
            elif enabled and self._mirror_sender is None:
                self._mirror_sender = ArtNetSender(
                    target_ip="127.0.0.1")

    # -- layer slots -------------------------------------------------------

    def set_playback_layer(self, layer) -> None:
        """Low-level slot write (tests, teardown). Producers use
        acquire_playback_slot/release_playback_slot so exclusivity is
        enforced."""
        with self._lock:
            self._playback_layer = layer
            if layer is None:
                self._playback_owner = None

    def expect_playback_layer(self, layer) -> None:
        """``layer`` may ask for the playback slot soon: its light is
        prepared, so that its first frame is not late."""
        with self._lock:
            self._next_playback_layer = layer

    def forget_playback_layer(self, layer) -> None:
        with self._lock:
            if self._next_playback_layer is layer:
                self._next_playback_layer = None

    def acquire_playback_slot(self, layer, owner: str) -> bool:
        """Claim the EXCLUSIVE playback slot (timeline XOR auto, user
        decision 2026-07-11). Returns False when another owner holds
        it - the caller refuses its start and tells the user, rather
        than silently evicting a running show."""
        with self._lock:
            if (self._playback_layer is not None
                    and self._playback_owner not in (None, owner)):
                return False
            self._playback_layer = layer
            self._playback_owner = owner
            return True

    def release_playback_slot(self, owner: str) -> None:
        """Release the slot if ``owner`` holds it (idempotent)."""
        with self._lock:
            if self._playback_owner == owner:
                self._playback_layer = None
                self._playback_owner = None

    def playback_slot_owner(self) -> Optional[str]:
        with self._lock:
            return self._playback_owner

    def set_live_layer(self, layer) -> None:
        with self._lock:
            self._live_layer = layer
            self._forward_fixture_maps()

    def set_pause_look_layer(self, layer) -> None:
        with self._lock:
            self._pause_look_layer = layer
            self._forward_fixture_maps()

    # -- the loop ----------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, owner: str = "") -> None:
        """Start the 44 Hz send loop (idempotent). While running, the
        merged frame streams continuously - the floor alone when
        nothing plays, which doubles as the periodic refresh ArtNet
        receivers expect.

        The loop is SHARED: each ``owner`` that starts it needs it until
        its own release_loop(), whoever started it first."""
        with self._lock:
            self._loop_owners.add(owner)
            if self.running:
                return
            if self._engine is not None:
                self._engine.retry()
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._loop, args=(self._stop_event,),
                name="OutputArbiter", daemon=True)
            self._thread.start()

    def release_loop(self, owner: str) -> None:
        """``owner`` no longer needs the loop. It stops (with one
        blackout) when nobody else does; releasing what was never
        started is a no-op."""
        with self._lock:
            if owner not in self._loop_owners:
                return
            self._loop_owners.discard(owner)
            if self._loop_owners:
                return
        self.stop(blackout=True)

    def stop(self, blackout: bool = True) -> None:
        """Stop the loop for EVERY owner (teardown; a producer calls
        release_loop); by default send one forced blackout so the
        rig (and any visualizer) does not hold the last frame.

        A loop that does not finish within STOP_JOIN_TIMEOUT is
        abandoned rather than waited for: its stop event is set, so a
        frame it is still rendering is dropped instead of being sent
        after the blackout (or into the sockets shutdown() closes)."""
        # No arbiter lock around the join: an overrunning render holds
        # it. (The blackout below still waits for that render to finish,
        # as before; the dropped late frame is what keeps it last.)
        self._loop_owners = set()
        thread = self._thread
        stop_event = self._stop_event
        stop_event.set()
        if thread is not None and thread.is_alive() \
                and thread is not threading.current_thread():
            thread.join(timeout=STOP_JOIN_TIMEOUT)
            if thread.is_alive():
                logger.warning(
                    "OutputArbiter loop did not stop within %.1f s; "
                    "abandoning it (its late frame is dropped)",
                    STOP_JOIN_TIMEOUT)
        self._thread = None
        if blackout:
            self._send_blackout()

    def shutdown(self) -> None:
        """stop() + close the sockets. The arbiter is done after this."""
        self.stop(blackout=True)
        with self._send_lock:
            self._sender.close()
            if self._mirror_sender is not None:
                self._mirror_sender.close()

    def _loop(self, stop_event: threading.Event) -> None:
        due = time.perf_counter()
        while not stop_event.is_set():
            try:
                self._tick(time.monotonic(), stop_event)
            except Exception:
                logger.exception("OutputArbiter tick failed")
            # From when the frame was due: a sleep always lasts a little too
            # long. What a frame that took too long lost is not caught up.
            due = max(due + self._tick_interval, time.perf_counter())
            if self._engine is not None:
                # One step can take longer than the time given.
                enough = due - self._tick_interval / 2
                self._engine.prepare(lambda: stop_event.is_set()
                                     or time.perf_counter() > enough)
            time.sleep(max(0.0, due - time.perf_counter()))

    def tick_once(self, now: float) -> Dict[int, bytearray]:
        """Render, merge and send exactly one frame. Public so tests
        (and the e2e workflow) can drive deterministic single frames.
        Returns the merged buffers keyed by config universe id."""
        return self._tick(now, None)

    def _tick(self, now: float,
              stop_event: Optional[threading.Event]) -> Dict[int, bytearray]:
        """tick_once's body. The send loop passes its run's stop event:
        a frame whose run was stopped while it rendered is not sent."""
        # Outside the lock: the first table takes a moment.
        table = self._engine is not None \
            and self._engine.ready(wait=stop_event is None)
        with short_turns() if table else nullcontext():
            with self._lock:
                callback = self._local_dmx_callback
                mirror = self._mirror_sender if self._mirror_enabled else None
                frames = self._table_frames(now) if table else None
                if frames is None:
                    merged, references, fixture_maps = \
                        self._classic_frame(now)
            # Hardware gets the real-yoke conversion (utils/yoke); the mirror
            # and local callback keep the solver-convention frame because
            # the visualizer converts in its own renderer. So the rig and
            # the 3D view agree. Every mover with a definition is converted.
            if frames is not None:
                merged, hw = frames
            else:
                hw = self._hardware_frame(merged, fixture_maps, references)
            if not self._send(merged, hw, mirror, stop_event):
                return merged       # stopped mid-render: never after blackout
        # The local visualizer hook runs outside the send lock (a slow
        # callback must not hold up stop()'s blackout), same stop gate.
        if callback is not None and not (
                stop_event is not None and stop_event.is_set()):
            for universe in sorted(merged):
                try:
                    callback(universe, bytes(merged[universe]))
                except Exception:
                    logger.exception("local DMX callback failed")
        self._frames_sent += 1
        return merged

    def _table_frames(self, now: float):
        """(merged, the same for the lamps) from the table, None: it has
        none (under the arbiter lock)."""
        player = self._playback_layer
        frames = self._engine.frame(
            now, floor=bool(self._floor) and not getattr(
                player, "hides_idle_look", False),
            grandmaster=self._grandmaster, dbo=self._dbo,
            blackout=self._blackout, lit=self._lit_fixtures, dark=self._dark)
        if frames is None or player is not None:
            return frames
        # Universes of the project that nobody drives and nobody mapped.
        unused = frames[0].keys() - self._universes - self._floor.keys()
        return tuple({u: v for u, v in frame.items() if u not in unused}
                     for frame in frames) if unused else frames

    def _classic_frame(self, now: float):
        """(merged frame, yoke references, channel maps) by the layers' own
        render (under the arbiter lock)."""
        frames: List[Frame] = []
        rendered = []
        # Bottom-up: pause look, playback, live.
        for layer in self._layers()[0]:
            if layer is None:
                continue
            try:
                frame = layer.render(now) or {}
            except Exception:
                logger.exception("output layer render failed: %r", layer)
                frame = {}
            frames.append(frame)
            rendered.append((layer, frame))
        floor = {} if getattr(self._playback_layer, "hides_idle_look",
                              False) else self._floor
        merged = compose(self._universes, floor, frames,
                         self._htp_masks, self._grandmaster, self._dbo,
                         self._gm_masks, self._blackout,
                         self._lit_masks())
        for universe in self._dark & merged.keys():
            merged[universe] = bytearray(512)
        fixture_maps = dict(self._fixture_maps)
        return merged, merge_pan_references(rendered, fixture_maps), \
            fixture_maps

    def _send(self, merged, hw, mirror, stop_event) -> bool:
        """One frame to the nodes and the mirror. False: the loop was
        stopped meanwhile, nothing was sent."""
        with self._send_lock:
            if stop_event is not None and stop_event.is_set():
                return False
            # Read here, not above: a universe retired while this frame
            # rendered must not be lit again after its blackout.
            for universe in sorted(merged):
                route = self._route(universe)
                if route is not None:
                    self._send_to(route, hw[universe])
                viewer_universe = self._wire_universe(
                    universe, self._viewer_mapping)
                if mirror is not None and viewer_universe is not None:
                    try:
                        mirror.send_dmx(viewer_universe, merged[universe],
                                        force=True)
                    except Exception:
                        logger.exception("broadcast mirror send failed")
        return True

    def _hardware_frame(self, merged: Dict[int, bytearray],
                        fixture_maps: Dict,
                        pan_references: Optional[Dict] = None
                        ) -> Dict[int, bytearray]:
        """A copy of the merged frame with each GDTF-chain mover's
        pan/tilt converted from solver convention to the real yoke, for
        the physical node only. Returns ``merged`` itself when nothing
        needs converting (the common no-movers / no-GDTF case), so the
        hot path allocates nothing extra. ``pan_references`` (channel
        map key -> the block's track, pan and tilt in degrees,
        :func:`merge_pan_references`) picks the yoke alias of the
        movers a movement block drives; the others keep the principal
        pose."""
        from utils.yoke import apply_yoke_to_universe, fixture_yoke

        references = pan_references or {}
        # Pan channel: its head. Heads on one address share the bytes, which
        # are converted once, for the one a movement block drives.
        heads: Dict[Tuple[int, int], str] = {}
        for key, fmap in fixture_maps.items():
            if getattr(fmap, "pan_channels", None):
                where = fmap.get_absolute_address(fmap.pan_channels[0])
                if where not in heads or key in references:
                    heads[where] = key

        converted: Dict[int, bytearray] = {}
        for key in heads.values():
            fmap = fixture_maps[key]
            if not getattr(fmap, "tilt_channels", None):
                continue
            fx = getattr(fmap, "fixture", None)
            if fx is None:
                continue
            uses_chain, flipped = fixture_yoke(
                fx.manufacturer, fx.model, getattr(fmap, "mode_name", ""))
            invert_pan = getattr(fx, "invert_pan", False)
            invert_tilt = getattr(fx, "invert_tilt", False)
            # No yoke chain AND no inversion = nothing to rewrite; an
            # inverted head converts (invert-only) even without a chain.
            if not uses_chain and not (invert_pan or invert_tilt):
                continue
            universe = fmap.universe
            buf = merged.get(universe)
            if buf is None:
                continue
            if universe not in converted:
                converted[universe] = bytearray(buf)
            apply_yoke_to_universe(
                converted[universe], fmap, flipped, convert=uses_chain,
                invert_pan=invert_pan, invert_tilt=invert_tilt,
                pan_reference=references.get(key))
        if not converted:
            return merged
        return {u: converted.get(u, merged[u]) for u in merged}

    def status(self) -> dict:
        """A cheap snapshot for status displays: whether the loop is
        streaming, how many frames have gone out (poll the delta for
        an activity indicator), and the universe wire mapping."""
        with self._lock:
            return {
                "running": self.running,
                "frames_sent": self._frames_sent,
                "universe_mapping": dict(self._universe_mapping),
                "targets": {u: self._targets[0].get(u, self._targets[1])
                            for u in self._universe_mapping},
            }

    def _send_blackout(self, node=None, viewer=None) -> None:
        """One zero frame to these (address, ArtNet universe) of the nodes
        and these ArtNet universes of the mirror (default: all)."""
        with self._lock:
            if node is None:
                node = self._routes()
            if viewer is None:
                viewer = self._viewer_universes()
            # The mirror gets the blackout even when currently disabled:
            # a viewer would otherwise hold the last mirrored frame if
            # mirroring was toggled off mid-show (kept from Auto mode).
            mirror = self._mirror_sender
        blackout = bytearray(512)
        with self._send_lock:
            for route in node:
                try:
                    self._send_to(route, blackout)
                except Exception:
                    logger.exception("blackout send failed")
            for wire_universe in viewer if mirror is not None else ():
                try:
                    mirror.send_dmx(wire_universe, blackout, force=True)
                except Exception:
                    logger.exception("blackout send failed")
