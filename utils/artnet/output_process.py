"""The output in a process of its own (trial, docs/trials/d.md).

This module is what runs THERE: the arbiter, the song playback and the Live
layer of today, unchanged, in one loop with one thread. The window's side is
utils/artnet/output_remote.py. Between the two:

- a pipe with messages, ``(kind, arguments)``, handled between two frames;
- a piece of shared memory with the newest frame for the 3D view. A frame the
  window did not fetch in time is overwritten, never queued.

The process is started with "spawn" (Windows has nothing else). When the
window ends for whatever reason, the pipe breaks: one blackout, then the end.
"""

import logging
import os
import pickle
import signal
import struct
import threading
import time
from types import SimpleNamespace

from .sender import ArtNetSender

logger = logging.getLogger(__name__)

# -- the newest frame, in shared memory ---------------------------------------

#: The counter is odd while a frame is being written.
_HEAD = struct.Struct("<QQQd")      # counter, frames sent, universes, tick ms
_NUMBER = struct.Struct("<I")
MOST_UNIVERSES = 1024
_ROW = _NUMBER.size + 512
FRAME_BYTES = _HEAD.size + MOST_UNIVERSES * _ROW


class FrameBoard:
    """One writer (the output), one reader (the window)."""

    def __init__(self, shared):
        self._bytes = memoryview(shared).cast("B")
        self._counter = 0

    def write(self, frames_sent: int, tick_ms: float, merged) -> None:
        board, counter = self._bytes, self._counter
        _HEAD.pack_into(board, 0, counter + 1, frames_sent, 0, tick_ms)
        at, count = _HEAD.size, 0
        for universe in sorted(merged)[:MOST_UNIVERSES]:
            _NUMBER.pack_into(board, at, universe)
            board[at + _NUMBER.size:at + _ROW] = merged[universe]
            at, count = at + _ROW, count + 1
        self._counter = counter + 2
        _HEAD.pack_into(board, 0, counter + 2, frames_sent, count, tick_ms)

    def head(self):
        """(counter, frames sent, universes, tick ms)"""
        return _HEAD.unpack_from(self._bytes, 0)

    def read(self, seen: int):
        """(counter, frames sent, tick ms, [(universe, bytes)]), or None when
        there is nothing newer than ``seen``."""
        for _attempt in range(3):
            counter, frames, count, tick_ms = self.head()
            if counter == seen or counter % 2:
                return None
            block = bytes(self._bytes[_HEAD.size:_HEAD.size + count * _ROW])
            if self.head()[0] == counter:
                return counter, frames, tick_ms, [
                    (_NUMBER.unpack_from(block, at)[0],
                     block[at + _NUMBER.size:at + _ROW])
                    for at in range(0, len(block), _ROW)]
        return None


# -- the clock of the song ----------------------------------------------------

class SongClock:
    """The song position between two messages of the window.

    Each message says "position P at the time T" (time.monotonic, which all
    processes of a computer share). The clock runs on by itself, so the light
    also goes on while the window hangs. Small differences are evened out,
    large ones are a jump in the song."""

    JUMP = 0.1          # seconds
    PULL = 0.1          # share of a small difference taken over per message
    WAIT = 0.1          # how far it runs on without a real clock behind it

    def __init__(self):
        self._offset = None
        self._last_at = 0.0
        self._exact = True
        self._shown = 0.0

    def tell(self, position: float, at: float, exact: bool = True) -> None:
        offset = position - at
        if self._offset is None or abs(offset - self._offset) > self.JUMP:
            self._offset, self._shown = offset, position
        else:
            self._offset += self.PULL * (offset - self._offset)
        self._last_at, self._exact = at, exact

    def position(self, now: float = None) -> float:
        if self._offset is None:
            return 0.0
        now = time.monotonic() if now is None else now
        if not self._exact:     # a song without sound: the window counts
            now = min(now, self._last_at + self.WAIT)
        self._shown = max(self._shown, now + self._offset)
        return self._shown


# -- the output itself --------------------------------------------------------

#: What the Live layer reads of gui/tabs/live_tab.LiveState.
LIVE_FIELDS = (
    "submasters", "colours", "colour_fx", "looks", "running", "bpm", "flash",
    "positions", "blackout", "strobe_on", "strobe_rate", "scene",
    "intensities", "shapes", "shape_size", "shape_stagger", "grandmaster",
    "dbo")

#: Setters of the arbiter the window may call here.
ARBITER_CALLS = frozenset((
    "set_idle_policy", "set_universe_mapping", "set_viewer_mapping",
    "set_dark_universes", "forget_universes", "set_target_ip",
    "set_broadcast_mirror"))
PLAYER_CALLS = frozenset(("start_playback", "pause_playback",
                          "stop_playback"))


class CaptureSender:
    """Keeps the packets instead of sending them (checks and tests)."""

    def __init__(self):
        self.target_ip, self.packets = "127.0.0.1", {}

    def send_dmx(self, universe, values, force=False):
        self.packets[universe] = bytes(values)
        return True

    def close(self):
        pass


def open_sender(target_ip: str, port: int):
    """The sender of the process. With LM_ARTNET_LOOPBACK_ONLY set (tests,
    measurements) everything that is not for 127.x is dropped: a test cannot
    replace the socket of another process, so this is what keeps it off the
    network."""
    from . import arbiter
    sender = arbiter.ArtNetSender(target_ip=target_ip, target_port=port)
    if os.environ.get("LM_ARTNET_LOOPBACK_ONLY") \
            and type(sender) is ArtNetSender:
        send = sender.send_dmx
        sender.send_dmx = lambda universe, values, force=False: \
            str(sender.target_ip).startswith("127.") \
            and send(universe, values, force)
    return sender


class OutputCore:
    """Everything the process does, one message or one frame at a time."""

    def __init__(self, reply=lambda *message: None, board=None,
                 capture: bool = False, port: int = 6454):
        from config.models import Configuration
        from .arbiter import OutputArbiter

        class LoopArbiter(OutputArbiter):
            """Driven by the loop of the process instead of a thread."""
            on = False
            running = property(lambda self: self.on)

        self._reply, self._board = reply, board
        # Loopback until the window says where the lamps are.
        self.node = CaptureSender() if capture \
            else open_sender("127.0.0.1", port)
        self.viewer = CaptureSender() if capture \
            else open_sender("127.0.0.1", port)
        self.arbiter = LoopArbiter(None, self.node)
        self.arbiter.set_broadcast_mirror(False, self.viewer)
        self.config = Configuration()
        self.clock = SongClock()
        self.player = None
        self.structure = None
        self.lanes, self._lane_order, self._blocks = {}, [], {}
        self.live = None
        self.binders = ()
        self._riffs, self._scene = {}, None
        self._pause_scene, self._pause = None, None
        self._marks = []
        self._rig_known = False
        self.done = False

    # -- messages --

    def handle(self, kind: str, arguments) -> None:
        getattr(self, "on_" + kind)(*arguments)

    def on_arbiter(self, name, *arguments):
        if name not in ARBITER_CALLS:
            raise ValueError(name)
        getattr(self.arbiter, name)(*arguments)

    def on_run(self, on: bool, blackout: bool = True):
        self.arbiter.on = bool(on)
        if not on and blackout:
            self.arbiter._send_blackout()

    def on_quit(self):
        self.done = True

    def on_mark(self, number):
        """Tell when the first frame with everything up to here is out."""
        self._marks.append(number)

    def on_ack(self, number):
        """Everything up to here is done, and no older frame will follow."""
        self._reply("ack", number)

    def on_memory(self):
        """What this process uses, for measurements (Linux): shared pages in
        part, all of it."""
        with open("/proc/self/smaps_rollup") as file:
            kb = {line.split()[0]: int(line.split()[1]) for line in file
                  if line.startswith(("Pss:", "Rss:"))}
        self._reply("memory", kb["Pss:"], kb["Rss:"])

    def on_rig(self, data: bytes):
        """The project without its songs."""
        from .dmx_manager import DMXManager, rig_fingerprint
        new, old = pickle.loads(data), self.config
        if self._rig_known and rig_fingerprint(new) == rig_fingerprint(old):
            # Something moved: everything that points to these lamps stays.
            for before, after in zip(old.fixtures, new.fixtures):
                before.__dict__.update(after.__dict__)
            for name, after in new.groups.items():
                before = old.groups[name]
                before.__dict__.update({**after.__dict__,
                                        "fixtures": before.fixtures})
            old.__dict__.update({**new.__dict__, "fixtures": old.fixtures,
                                 "groups": old.groups})
            if self.binders:
                self.binders[1].follow_stage()
            return
        self._rig_known = True
        old.__dict__.clear()
        old.__dict__.update(new.__dict__)
        if self.player is not None:
            self.player.update_fixtures(force=True)
        else:
            self.arbiter.set_fixture_maps(DMXManager.build_fixture_maps(old))
        for binder in self.binders:
            binder.restage()

    # -- the song --

    def on_structure(self, structure):
        self.structure = structure
        if self.player is not None:
            self.player.set_song_structure(structure)

    def on_player(self, exists: bool):
        from utils.fixture_utils import load_fixture_definitions_from_qlc
        from .shows_artnet_controller import ShowsArtNetController
        if self.player is not None:
            self.player.cleanup()
            self.player = None
        if not exists:
            self.lanes, self._lane_order, self._blocks = {}, [], {}
            return
        definitions = load_fixture_definitions_from_qlc(
            {(f.manufacturer, f.model) for f in self.config.fixtures})
        self.player = ShowsArtNetController(
            self.config, definitions, self.structure, arbiter=self.arbiter)
        self.player.output_enabled = True   # the window decides (on_run)
        self.player.set_position_callback(self.clock.position)
        self.player.set_light_lanes([self.lanes[k] for k in self._lane_order])

    def on_lanes(self, order, changes):
        """``order``: the keys of all lanes. ``changes``: key -> (what is not
        a block, keys of its blocks in order, the new and changed blocks)."""
        from timeline.light_lane import LightLane
        for key, (values, block_order, blocks) in changes.items():
            lane = self.lanes.get(key)
            if lane is None:
                lane = self.lanes[key] = LightLane("")
            known = {**self._blocks.get(key, {}), **blocks}
            self._blocks[key] = {k: known[k] for k in block_order}
            lane.__dict__.update(values)
            lane.light_blocks = [known[k] for k in block_order]
        for key in set(self.lanes) - set(order):
            del self.lanes[key], self._blocks[key]
        if order != self._lane_order:
            self._lane_order = list(order)
            if self.player is not None:
                self.player.set_light_lanes([self.lanes[k] for k in order])

    def on_clock(self, position, at, exact):
        self.clock.tell(position, at, exact)

    def on_play(self, name):
        if name not in PLAYER_CALLS:
            raise ValueError(name)
        if self.player is not None:
            getattr(self.player, name)()

    def on_hold(self, position):
        """The song is paused here, and was perhaps never played."""
        if self.player is not None:
            self.player.current_time = position
            self.player._hold_paused_song()

    # -- the Live tab --

    def on_surface(self, swatches):
        from .dmx_manager import DMXManager
        from .live_engine import (
            LiveEngine, LiveGroupEffectsBinder, LiveMovementBinder)
        from .live_layer import LiveBuskLayer
        from utils.fixture_utils import load_fixture_definitions_from_qlc

        def manager(structure, override=None):
            config = override or self.config
            return DMXManager(config, load_fixture_definitions_from_qlc(
                {(f.manufacturer, f.model) for f in config.fixtures}),
                structure, emit_safe_idle=False)

        self.live = SimpleNamespace(
            submasters={}, colours={}, colour_fx={}, looks={}, running=[],
            bpm=120.0, flash=set(), positions={}, blackout=False,
            strobe_on=False, strobe_rate=50, scene=None, intensities={},
            shapes={}, shape_size=0.0, shape_stagger=0, grandmaster=100,
            dbo=False)
        engine, config = LiveEngine(manager), lambda: self.config
        self.binders = (
            LiveGroupEffectsBinder(
                self.live, engine, config, lambda key: self._riffs.get(key),
                category="intensity", state_attr="intensities",
                record_kind="intensity"),
            LiveMovementBinder(self.live, engine, config))
        self.arbiter.set_live_layer(LiveBuskLayer(
            self.live, config, swatches, lambda key: self._scene, engine,
            shape_groups_provider=self.binders[1].active_groups,
            dimmer_groups_provider=self.binders[0].dimmer_groups))

    def on_live(self, fields, riffs, scene):
        """The state of the Live tab, with the riffs and the scene its keys
        stand for: the libraries stay with the window."""
        self.live.__dict__.update(fields)
        self._riffs, self._scene = riffs, scene
        for binder in self.binders:
            binder.sync()
        self.arbiter.set_grandmaster(self.live.grandmaster)
        self.arbiter.set_dbo(self.live.dbo)
        self.arbiter.set_blackout(self.live.blackout, [
            fixture for name in self.live.flash if name in self.config.groups
            for fixture in self.config.groups[name].fixtures])

    def on_pause_look(self, look, scene):
        from .pause_layer import PauseLookLayer
        self._pause_scene = scene
        if self._pause is None:
            self._pause = PauseLookLayer(lambda: self.config,
                                         lambda key: self._pause_scene)
        self.arbiter.set_pause_look_layer(self._pause if look else None)
        self._pause.activate(look)

    # -- frames --

    def tick(self, now: float) -> None:
        began = time.perf_counter()
        merged = self.arbiter.tick_once(now)
        took = 1000 * (time.perf_counter() - began)
        if self._board is not None:
            self._board.write(self.arbiter._frames_sent, took, merged)
        if self._marks:
            at = time.monotonic()
            for number in self._marks:
                self._reply("mark", number, at)
            self._marks.clear()

    def on_step(self, position, now):
        """One frame on demand, its packets in the answer (scripts/
        frame_referee.py). ``position`` None: the song stands still."""
        player = self.player
        if position is None:
            player.stop_playback()
        else:
            player.set_position_callback(lambda: position)
            if self.arbiter.playback_slot_owner() is None:
                player.start_playback()
        self.node.packets.clear()
        self.viewer.packets.clear()
        self.tick(now)
        self._reply("packets", dict(self.node.packets),
                    dict(self.viewer.packets))

    def on_fine_pairs(self):
        from scripts.frame_referee import Today
        self._reply("fine_pairs", Today.fine_pairs(
            SimpleNamespace(rig=SimpleNamespace(arbiter=self.arbiter))))

    def close(self) -> None:
        self.arbiter.on = False
        self.arbiter.shutdown()     # one blackout, then the sockets


# -- the loop -----------------------------------------------------------------

#: Messages may hold a frame up for this long; the rest waits for the next.
MESSAGE_SECONDS = 0.005


def _ask_to_end(_signal, _frame):
    raise SystemExit


def run(connection, shared, options) -> None:
    """The process. Sleeps until the next frame is due, takes over what the
    window sent, sends the frame."""
    from .arbiter import TICK_HZ
    from utils import user_warnings
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, signal.SIG_IGN)    # Ctrl+C: the window's
        signal.signal(signal.SIGTERM, _ask_to_end)
    left = [200]        # warnings: a window that hangs must not block us

    def reply(*message):
        connection.send(message)

    def warned(entry):
        if left[0] > 0:
            left[0] -= 1
            reply("warning", entry.message, entry.category)

    core = OutputCore(reply, FrameBoard(shared), **options)
    user_warnings.get_log().add_listener(warned)
    due = time.monotonic()
    try:
        while not core.done:
            if core.arbiter.on:
                due = max(due + 1.0 / TICK_HZ, time.monotonic())
                wait = due - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            else:
                connection.poll(None)
                due = time.monotonic()
            until = time.monotonic() + MESSAGE_SECONDS
            while not core.done and connection.poll(0):
                kind, arguments = pickle.loads(connection.recv_bytes())
                try:
                    core.handle(kind, arguments)
                except Exception:
                    logger.exception("output process: %r failed", kind)
                if time.monotonic() > until:
                    break
            if core.arbiter.on and not core.done:
                try:
                    core.tick(time.monotonic())
                except (OSError, EOFError):
                    raise
                except Exception:
                    logger.exception("output process: frame failed")
    except (EOFError, OSError, SystemExit):
        pass                        # the window is gone
    finally:
        core.close()
