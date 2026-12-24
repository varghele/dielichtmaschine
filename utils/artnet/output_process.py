"""The output in a process of its own (LM_OUTPUT_PROCESS=1).

This module is what runs THERE: the arbiter with the light calculation, the
song playback, the Live layer and the pause look of the program, in one loop.
The window's side is utils/artnet/output_remote.py. Between the two:

- a pipe with messages, ``(kind, arguments)``, handled between two frames.
  What belongs together comes as one message ("all");
- a piece of shared memory with the newest frame for the 3D view. A frame the
  window did not fetch in time is overwritten, never queued.

The process is started with "spawn" (Windows has nothing else). When the
window ends for whatever reason, the pipe breaks: one blackout, then the end.
It loads neither Qt nor the 3D view, and it reads no fixture files: the
window sends the definitions.
"""

import logging
import os
import pickle
import queue
import signal
import struct
import threading
import time
from types import SimpleNamespace

from .sender import ArtNetSender

logger = logging.getLogger(__name__)

# -- the newest frame, in shared memory ---------------------------------------

#: The counter is odd while a frame is being written.
_HEAD = struct.Struct("<QQQd")      # counter, frames sent, universes, frame ms
_NUMBER = struct.Struct("<I")
MOST_UNIVERSES = 1024
_ROW = _NUMBER.size + 512
FRAME_BYTES = _HEAD.size + MOST_UNIVERSES * _ROW


class FrameBoard:
    """One writer (the output), one reader (the window)."""

    def __init__(self, shared):
        self._bytes = memoryview(shared).cast("B")
        self._counter = 0

    def write(self, frames_sent: int, frame_ms: float, merged) -> None:
        board, counter = self._bytes, self._counter
        _HEAD.pack_into(board, 0, counter + 1, frames_sent, 0, frame_ms)
        at, count = _HEAD.size, 0
        for universe in sorted(merged)[:MOST_UNIVERSES]:
            _NUMBER.pack_into(board, at, universe)
            board[at + _NUMBER.size:at + _ROW] = merged[universe]
            at, count = at + _ROW, count + 1
        self._counter = counter + 2
        _HEAD.pack_into(board, 0, counter + 2, frames_sent, count, frame_ms)

    def head(self):
        """(counter, frames sent, universes, frame ms)"""
        return _HEAD.unpack_from(self._bytes, 0)

    def read(self, seen: int):
        """(counter, frames sent, [(universe, bytes)]), or None when there is
        nothing newer than ``seen``."""
        for _attempt in range(3):
            counter, frames, count, _ms = self.head()
            if counter == seen or counter % 2:
                return None
            block = bytes(self._bytes[_HEAD.size:_HEAD.size + count * _ROW])
            if self.head()[0] == counter:
                return counter, frames, [
                    (_NUMBER.unpack_from(block, at)[0],
                     block[at + _NUMBER.size:at + _ROW])
                    for at in range(0, len(block), _ROW)]
        return None


# -- the clock of the song ----------------------------------------------------

class SongClock:
    """The song position between two messages of the window.

    Each message says "position P at the time T" (time.perf_counter, which all
    processes of a computer share; time.monotonic counts in steps of 16 ms on
    Windows before Python 3.13). The clock runs on by itself, so the light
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

    def tell(self, position: float, at: float, exact: bool = True,
             jump: bool = False) -> None:
        offset = position - at
        if jump or self._offset is None \
                or abs(offset - self._offset) > self.JUMP:
            self._offset, self._shown = offset, position
        else:
            self._offset += self.PULL * (offset - self._offset)
        self._last_at, self._exact = at, exact

    def position(self, now: float = None) -> float:
        if self._offset is None:
            return 0.0
        now = time.perf_counter() if now is None else now
        if not self._exact:     # a song without sound: the window counts
            now = min(now, self._last_at + self.WAIT)
        self._shown = max(self._shown, now + self._offset)
        return self._shown


# -- the clocks of the Live tab -----------------------------------------------

def live_clocks(layer) -> tuple:
    """Where the effects and looks of a LiveBuskLayer are, for the one that
    goes on with them in the other process."""
    slots = layer._engine._slots if layer._engine is not None else {}
    return ({name: (slot.beat_pos, slot.last_now)
             for name, slot in dict(slots).items()},
            dict(layer._look_beats), layer._looks_at)


def set_live_clocks(layer, clocks: tuple) -> None:
    slots, beats, at = clocks
    if layer._engine is not None:
        for name, slot in layer._engine._slots.items():
            if name in slots:
                slot.beat_pos, slot.last_now = slots[name]
    layer._look_beats, layer._looks_at = dict(beats), at


# -- the output itself --------------------------------------------------------

#: What the Live layer reads of gui/tabs/live_tab.LiveState.
LIVE_FIELDS = (
    "submasters", "colours", "colour_fx", "looks", "running", "bpm", "flash",
    "positions", "blackout", "strobe_on", "strobe_rate", "scene",
    "intensities", "shapes", "shape_size", "shape_stagger", "grandmaster",
    "dbo")


class CaptureSender:
    """Keeps the packets instead of sending them (``OutputCore.on_step``)."""

    def __init__(self):
        self.target_ip, self.packets = "", []

    def send_dmx(self, universe, values, force=False):
        self.packets.append((self.target_ip, universe, bytes(values)))
        return True


def open_sender(port: int):
    """The sender of the process. With LM_ARTNET_LOOPBACK_ONLY set (tests,
    measurements) everything that is not for 127.x is dropped: a test cannot
    replace the socket of another process, so this is what keeps it off the
    network."""
    from . import arbiter
    # Loopback until the window says where the lamps are.
    sender = arbiter.ArtNetSender(target_ip="127.0.0.1", target_port=port)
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
                 port: int = ArtNetSender.ARTNET_PORT):
        from config.models import Configuration
        from .arbiter import OutputArbiter
        from .shows_artnet_controller import ShowsArtNetController

        class LoopArbiter(OutputArbiter):
            """Driven by the loop of the process instead of a thread."""
            on = False
            running = property(lambda self: self.on)

        class Player(ShowsArtNetController):
            def _refresh_stage_planes(self):
                """The window sends the ones it has (on_aim)."""

        self._reply, self._board = reply, board
        self.arbiter = LoopArbiter(None, open_sender(port))
        self.arbiter.set_broadcast_mirror(False, open_sender(port))
        self.config = Configuration()
        self.clock = SongClock()
        self._make_player, self.player = Player, None
        self._fixtures = {}         # the window's number: the fixture here
        self._patch = self._inverted = None
        self._structure, self._aim = None, (None, 0.0)
        self._lanes, self._lane_order, self._blocks = {}, [], {}
        self._live_state = self._live = None
        self._binders = ()
        self._riffs, self._scene = {}, None
        self._pause, self._pause_scene = None, None
        self._position = None       # of on_step
        self._marks = []
        self._never = threading.Event()
        self.done = False

    # -- messages --

    def handle(self, kind: str, arguments) -> None:
        getattr(self, "on_" + kind)(*arguments)

    def on_all(self, messages):
        """Changes that belong together: no frame in between."""
        for kind, arguments in messages:
            try:
                self.handle(kind, arguments)
            except Exception:
                logger.exception("output process: %r failed", kind)

    def on_arbiter(self, name, *arguments):
        """A setter of the arbiter."""
        if name == "forget_universes":
            # Nothing may learn them again from the old project.
            self.arbiter.set_fixture_maps({})
            self._patch = None
        getattr(self.arbiter, name)(*arguments)

    def on_run(self, on: bool, blackout: bool = True):
        if on and not self.arbiter.on and self.arbiter._engine is not None:
            self.arbiter._engine.retry()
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
        self._reply("ack", number,
                    live_clocks(self._live) if self._live else None)

    def on_live_clocks(self, clocks):
        if self._live is not None:
            set_live_clocks(self._live, clocks)

    # -- the rig --

    def on_library(self, definitions):
        """{(manufacturer, model): definition or None} of the whole rig."""
        from utils import fixture_library
        fixture_library.use_only(definitions)
        if self._patch is not None:
            self._new_maps()

    def on_rig(self, fresh, values, order, fixtures, group_order, groups):
        """What changed in the project. ``fresh``: it is another one.
        ``values``: other fields of the Configuration. ``order``: the numbers
        of all fixtures, ``fixtures``: number: fields. ``groups``: name:
        (fields, numbers of its fixtures)."""
        from config.models import Configuration, Fixture, FixtureGroup
        from .dmx_manager import rig_fingerprint
        if fresh:
            self.config, self._fixtures, self._patch = Configuration(), {}, None
        config = self.config
        config.__dict__.update(values)
        for number, fields in fixtures.items():
            if number not in self._fixtures:
                self._fixtures[number] = Fixture.__new__(Fixture)
            self._fixtures[number].__dict__.update(fields)
        self._fixtures = {number: self._fixtures[number] for number in order}
        if [*map(id, config.fixtures)] != [*map(id, self._fixtures.values())]:
            config.fixtures = list(self._fixtures.values())
        known = config.groups
        for name, (fields, members) in groups.items():
            if name not in known:
                known = {**known, name: FixtureGroup.__new__(FixtureGroup)}
            known[name].__dict__.update(fields)
            known[name].fixtures = [self._fixtures[n] for n in members]
        if [*known] != group_order:
            known = {name: known[name] for name in group_order}
        config.groups = known

        before, self._patch = self._patch, rig_fingerprint(config)
        turned, self._inverted = self._inverted, [
            (f.invert_pan, f.invert_tilt) for f in config.fixtures]
        if self._patch != before:
            self._new_maps()
        else:       # something moved
            self.arbiter.stage_changed()
            if turned != self._inverted and self.arbiter._engine is not None:
                self.arbiter._engine.rebuild()
            if self._binders:
                self._binders[1].follow_stage()
        self._masters()

    def _new_maps(self):
        from .dmx_manager import DMXManager
        if self.player is not None:
            self.player.update_fixtures(force=True)
        else:
            self.arbiter.set_fixture_maps(
                DMXManager.build_fixture_maps(self.config), self.config)
        for binder in self._binders:
            binder.restage()

    # -- the song --

    def on_structure(self, structure):
        self._structure = structure
        if self.player is not None:
            self.player.set_song_structure(structure)

    def on_aim(self, planes, speed):
        """What the movements of the song depend on besides the project."""
        self._aim = planes, speed
        if self.player is not None:
            manager = self.player.dmx_manager
            if planes is not None:
                manager.set_stage_planes(planes)
            manager.set_max_pan_tilt_speed(speed)

    def on_player(self, exists: bool):
        if self.player is not None:
            self.player.cleanup()
            self.player = None
        if not exists:
            self._lanes, self._lane_order, self._blocks = {}, [], {}
            return
        self.player = self._make_player(
            self.config, self._definitions(self.config), self._structure,
            arbiter=self.arbiter)
        self.player.output_enabled = True   # the window decides (on_run)
        self.player.set_position_callback(
            lambda: self.clock.position() if self._position is None
            else self._position)
        self.player.set_light_lanes(
            [self._lanes[key] for key in self._lane_order])
        self.on_aim(*self._aim)

    @staticmethod
    def _definitions(config):
        from utils.fixture_utils import load_fixture_definitions_from_qlc
        return load_fixture_definitions_from_qlc(
            {(f.manufacturer, f.model) for f in config.fixtures})

    def on_lanes(self, order, changes):
        """``order``: the keys of all lanes. ``changes``: key -> (what is not
        a block, keys of its blocks in order, the new and changed blocks)."""
        from timeline.light_lane import LightLane
        from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
        for key, (values, block_order, blocks) in changes.items():
            lane = self._lanes.get(key)
            if lane is None:
                lane = self._lanes[key] = LightLane("")
            with TIMELINE_EDIT_LOCK.of(lane):
                known = {**self._blocks.get(key, {}), **blocks}
                self._blocks[key] = {k: known[k] for k in block_order}
                lane.__dict__.update(values)
                lane.light_blocks = [known[k] for k in block_order]
        for key in set(self._lanes) - set(order):
            del self._lanes[key], self._blocks[key]
        if order != self._lane_order:
            self._lane_order = list(order)
            if self.player is not None:
                self.player.set_light_lanes([self._lanes[k] for k in order])

    def on_clock(self, *told):
        self.clock.tell(*told)

    def on_play(self, name):
        """A method of the player without arguments."""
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

        def manager(structure, override=None):
            config = override or self.config
            return DMXManager(config, self._definitions(config), structure,
                              emit_safe_idle=False)

        state = self._live_state = SimpleNamespace(
            submasters={}, colours={}, colour_fx={}, looks={}, running=[],
            bpm=120.0, flash=set(), positions={}, blackout=False,
            strobe_on=False, strobe_rate=50, scene=None, intensities={},
            shapes={}, shape_size=0.0, shape_stagger=0, grandmaster=100,
            dbo=False)
        engine = LiveEngine(manager, lazy=self.arbiter.uses_table)
        self._binders = (
            LiveGroupEffectsBinder(
                state, engine, lambda: self.config,
                lambda key: self._riffs.get(key), category="intensity",
                state_attr="intensities", record_kind="intensity"),
            LiveMovementBinder(state, engine, lambda: self.config))
        self._live = LiveBuskLayer(
            state, lambda: self.config, swatches, lambda key: self._scene,
            engine, shape_groups_provider=self._binders[1].active_groups,
            dimmer_groups_provider=self._binders[0].dimmer_groups)
        self.arbiter.set_live_layer(self._live)

    def on_live(self, fields, riffs, scene):
        """The state of the Live tab, with the riffs and the scene its keys
        stand for: the libraries stay with the window."""
        self._live_state.__dict__.update(fields)
        self._riffs, self._scene = riffs, scene
        for binder in self._binders:
            binder.sync()
        self._masters()

    def _masters(self):
        state, groups = self._live_state, self.config.groups
        if state is None:
            return
        self.arbiter.set_grandmaster(state.grandmaster)
        self.arbiter.set_dbo(state.dbo)
        self.arbiter.set_blackout(state.blackout, [
            fixture for name in state.flash if name in groups
            for fixture in groups[name].fixtures])

    def on_pause_look(self, look, scene):
        from .pause_layer import PauseLookLayer
        self._pause_scene = scene
        if self._pause is None:
            self._pause = PauseLookLayer(lambda: self.config,
                                         lambda key: self._pause_scene)
        self._pause.activate(look)
        self.arbiter.set_pause_look_layer(self._pause if look else None)

    # -- frames --

    def tick(self) -> None:
        began = time.perf_counter()
        # Never waits for a table that is being made.
        merged = self.arbiter._tick(time.monotonic(), self._never)
        took = 1000 * (time.perf_counter() - began)
        if self._board is not None:
            self._board.write(self.arbiter._frames_sent, took, merged)
        if self._marks:
            at = time.monotonic()
            for number in self._marks:
                self._reply("mark", number, at)
            self._marks.clear()

    def prepare(self, until) -> None:
        """Work ahead between two frames."""
        if self.arbiter._engine is not None:
            self.arbiter._engine.prepare(until)

    def on_step(self, position, now):
        """One frame on demand; its packets are in the answer, nothing is
        sent (OutputArbiter.tick_once of the window: tests)."""
        arbiter = self.arbiter
        node, viewer = CaptureSender(), CaptureSender()
        mine = arbiter._sender, arbiter._mirror_sender
        arbiter._sender, arbiter._mirror_sender = node, viewer
        self._position = position
        try:
            merged = arbiter.tick_once(now)
        finally:
            arbiter._sender, arbiter._mirror_sender = mine
            self._position = None
        end = time.perf_counter() + 0.002
        self.prepare(lambda: time.perf_counter() > end)
        engine = arbiter._engine
        self._reply("step", node.packets, viewer.packets,
                    {u: bytes(v) for u, v in merged.items()},
                    repr(engine.error) if engine and engine.error else "")

    def close(self) -> None:
        self.arbiter.on = False
        self.arbiter.shutdown()     # one blackout, then the sockets


# -- the loop -----------------------------------------------------------------

#: Messages may hold a frame up for this long; the rest waits for the next.
MESSAGE_SECONDS = 0.005
#: Answers that wait for a window that hangs; more are dropped.
MOST_ANSWERS = 1000


def _ask_to_end(_signal, _frame):
    raise SystemExit


class _Answers:
    """The way back. Written by a thread of its own: a window that hangs does
    not empty the pipe, and the light must not wait for that."""

    def __init__(self, connection):
        self._connection = connection
        self._waiting = queue.Queue(MOST_ANSWERS)
        threading.Thread(target=self._write, daemon=True,
                         name="OutputProcessAnswers").start()

    def _write(self):
        while True:
            try:
                self._connection.send(self._waiting.get())
            except (OSError, ValueError):
                return

    def __call__(self, *message):
        try:
            self._waiting.put_nowait(message)
        except queue.Full:
            pass


class _LogToWindow(logging.Handler):
    """The window writes the log file."""

    def __init__(self, reply):
        super().__init__(logging.INFO)
        self._tell = reply

    def emit(self, record):
        if record.name == "user.warnings":
            return          # comes as "warning"
        try:
            self._tell("log", record.name, record.levelno,
                       self.format(record))
        except Exception:
            self.handleError(record)


def run(connection, shared, options) -> None:
    """The process: take over what the window sent, make a frame, work
    ahead, sleep until the next one is due."""
    from .arbiter import TICK_HZ
    from utils import user_warnings
    reply = _Answers(connection)
    apart = threading.current_thread() is threading.main_thread()
    if apart:
        signal.signal(signal.SIGINT, signal.SIG_IGN)    # Ctrl+C: the window's
        signal.signal(signal.SIGTERM, _ask_to_end)
        logging.basicConfig(level=logging.INFO, format="%(message)s",
                            handlers=[_LogToWindow(reply)])

    def warned(entry):
        reply("warning", entry.message, entry.category)

    by_hand = options.pop("by_hand", False)     # frames only from on_step
    core = OutputCore(reply, FrameBoard(shared), **options)
    if apart:       # as a thread (tests) it shares the log of the window
        user_warnings.get_log().add_listener(warned)
    step = 1.0 / TICK_HZ
    due = time.perf_counter()
    try:
        while not core.done:
            ticking = core.arbiter.on and not by_hand
            if ticking:
                due = max(due + step, time.perf_counter())
                core.prepare(lambda: time.perf_counter() > due - step / 2)
                time.sleep(max(0.0, due - time.perf_counter()))
            else:
                connection.poll(None)
                due = time.perf_counter()
            until = time.perf_counter() + MESSAGE_SECONDS
            while not core.done and connection.poll(0):
                data, kind = connection.recv_bytes(), "unreadable"
                try:
                    kind, arguments = pickle.loads(data)
                    core.handle(kind, arguments)
                except Exception:
                    logger.exception("output process: %r failed", kind)
                if time.perf_counter() > until:
                    break
            if ticking and core.arbiter.on and not core.done:
                try:
                    core.tick()
                except Exception:
                    logger.exception("output process: frame failed")
    except (EOFError, OSError, SystemExit):
        pass                        # the window is gone
    finally:
        core.close()
