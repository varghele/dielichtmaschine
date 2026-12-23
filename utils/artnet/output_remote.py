"""The window's side of the output process (trial, docs/trials/d.md).

``LM_OUTPUT_PROCESS=1`` switches it on. The shell and the Shows tab then get
the two classes at the end of this file instead of ``OutputArbiter`` and
``ShowsArtNetController``. They keep the same state as those, so everything
that asks them still gets its answers, but the frames are calculated and sent
by the process in utils/artnet/output_process.py.

Whatever only the window can calculate (Auto mode) runs here as before: while
another producer than the timeline holds the playback slot, the process
pauses and the loop of the base class takes over.
"""

import atexit
import copy
import logging
import multiprocessing
import os
import pickle
import queue
import threading
import time
import weakref

from utils import timeline_edit_lock, user_warnings

from .arbiter import OutputArbiter
from .output_process import (
    FRAME_BYTES, LIVE_FIELDS, FrameBoard, open_sender, run)
from .shows_artnet_controller import SLOT_OWNER, ShowsArtNetController

logger = logging.getLogger(__name__)

PUMP_MS = 20            # frames for the 3D view, edits
SLOW_PUMP_S = 1.0       # everything that is compared as a whole
LANES_PER_PUMP = 1      # searched for changes nobody announced
HOT_S = 1.0             # an edited lane is looked at first for this long


def output_process_wanted() -> bool:
    return os.environ.get("LM_OUTPUT_PROCESS", "") not in ("", "0")


class OutputProcess:
    """The process and the way to it. Sending never waits."""

    def __init__(self, **options):
        spawn = multiprocessing.get_context("spawn")
        self._connection, theirs = spawn.Pipe()
        shared = spawn.RawArray("c", FRAME_BYTES)
        self.board = FrameBoard(shared)
        self.process = self._start(spawn, theirs, shared, options)
        self.broken = False
        self._waiting = queue.SimpleQueue()
        self._writer = threading.Thread(target=self._write, daemon=True,
                                        name="OutputProcessWriter")
        self._writer.start()

    @staticmethod
    def _start(spawn, theirs, shared, options):
        process = spawn.Process(
            target=run, args=(theirs, shared, options),
            name="LichtmaschineOutput", daemon=True)
        process.start()
        theirs.close()
        return process

    def _write(self) -> None:
        while (data := self._waiting.get()) is not None:
            try:
                self._connection.send_bytes(data)
            except (OSError, ValueError):
                return          # gone; the pump notices

    def send(self, kind: str, *arguments) -> None:
        self._waiting.put(pickle.dumps((kind, arguments), 5))

    def alive(self) -> bool:
        return self.process.is_alive()

    def wait(self, seconds: float) -> bool:
        """Until there is an answer; False if there is none or no process."""
        try:
            return self._connection.poll(max(0.0, seconds))
        except (EOFError, OSError):
            return False

    def received(self):
        try:
            while self._connection.poll(0):
                yield self._connection.recv()
        except (EOFError, OSError):
            self.broken = True

    def wait_for(self, kind: str, seconds: float = 60.0):
        """The next answer of this kind (checks and tests)."""
        end = time.monotonic() + seconds
        while self._connection.poll(max(0.0, end - time.monotonic())):
            message = self._connection.recv()
            if message[0] == kind:
                return message[1:]
        raise TimeoutError(kind)

    def close(self, seconds: float = 2.0) -> bool:
        """End it, with a blackout. False if it had to be killed."""
        self.send("quit")
        self._waiting.put(None)
        self.process.join(seconds)
        ended = not self.process.is_alive()
        if not ended:
            self.process.kill()
            self.process.join(1.0)
        self._connection.close()
        return ended


class LaneFeed:
    """Sends lanes as they change, each block on its own.

    Pickled blocks are compared: that finds every change, whoever made it,
    and one lane takes about 0.2 ms."""

    def __init__(self, send):
        self._send = send
        self.lanes = []
        self._order = None
        self._next = 0
        self._hot = {}
        self.forget()

    def forget(self) -> None:
        """The other side knows nothing (any more)."""
        self._order, self._seen, self._blocks = None, {}, {}

    def set_lanes(self, lanes) -> None:
        self.lanes = list(lanes)
        self.scan(self.lanes)

    def scan(self, lanes) -> bool:
        """Compare these lanes; whether something had to be sent."""
        changes = {}
        for lane in lanes:
            key = id(lane)
            data = pickle.dumps(lane.__dict__, 5)
            if self._seen.get(key) == data:
                continue
            self._seen[key] = data
            blocks = {id(block): pickle.dumps(block, 5)
                      for block in lane.light_blocks}
            before = self._blocks.get(key, {})
            self._blocks[key] = blocks
            values = {name: value for name, value in lane.__dict__.items()
                      if name != "light_blocks"}
            changes[key] = (values, [id(b) for b in lane.light_blocks],
                            {id(b): b for b in lane.light_blocks
                             if before.get(id(b)) != blocks[id(b)]})
            self._hot[key] = time.monotonic() + HOT_S
        order = [id(lane) for lane in self.lanes]
        if not changes and order == self._order:
            return False
        self._order = order
        for table in (self._seen, self._blocks, self._hot):
            for key in set(table) - set(order):
                del table[key]
        self._send("lanes", order, changes)
        return True

    def pump(self, edited: bool) -> None:
        now = time.monotonic()
        hot = [lane for lane in self.lanes
               if self._hot.get(id(lane), 0.0) > now]
        if hot and self.scan(hot):
            return
        if edited:
            self.scan(self.lanes)
        elif self.lanes:
            count = len(self.lanes)
            self.scan([self.lanes[(self._next + n) % count]
                       for n in range(min(LANES_PER_PUMP, count))])
            self._next = (self._next + LANES_PER_PUMP) % count


class RemoteOutputArbiter(OutputArbiter):
    """The arbiter of the window while the output runs elsewhere."""

    def __init__(self, config, target_ip, config_provider, port: int = 6454):
        self._link = None
        self._there = False         # the process sends
        self._told = {}             # setter -> its last arguments
        self._sent = {}             # what -> the bytes sent last
        self._player = self._live_state = None
        self._binders, self._timer = (), None
        self._asked = self._acked = 0
        self._counter = self._slow_at = self._edits = 0
        self._remote_frames = 0
        self._marks = {}
        self.tick_ms = []           # for measurements, newest last
        self.restarts = 0
        self._config_provider, self._port = config_provider, port
        super().__init__(config, sender=open_sender(target_ip, port))
        self._told["set_target_ip"] = (target_ip,)
        self._told["set_universe_mapping"] = (dict(self._universe_mapping),)
        self._told["set_dark_universes"] = (set(self._dark),)
        self._connect()
        this = weakref.ref(self)
        atexit.register(lambda: this() is not None and this().shutdown())
        from PyQt6.QtCore import QCoreApplication, QTimer, Qt
        if QCoreApplication.instance() is not None:
            self._timer = QTimer()
            self._timer.setTimerType(Qt.TimerType.PreciseTimer)
            self._timer.timeout.connect(self.pump)
            self._timer.start(PUMP_MS)

    # -- the process -------------------------------------------------------

    def _connect(self) -> None:
        """Start the process and tell it everything."""
        self._link = OutputProcess(port=self._port)
        self._sent, self._counter = {}, 0
        self.sync_rig()
        for name, arguments in self._told.items():
            self._link.send("arbiter", name, *arguments)
        if self._live_state is not None:
            self._link.send("surface", self._swatches)
            self._sync_live()
        self._sync_pause_look()
        if self._player is not None:
            self._player.introduce()
        if self._there:
            self._link.send("run", True)

    def tell(self, kind, *arguments) -> None:
        if self._link is not None:
            self._link.send(kind, *arguments)

    def _settle(self, seconds: float = 0.25) -> bool:
        """Wait until the process has done what it was told: a frame at most.
        After a change of who sends where, no older frame may follow."""
        if self._link is None:
            return False
        self._asked += 1
        self._link.send("ack", self._asked)
        end = time.monotonic() + seconds
        while self._acked < self._asked and time.monotonic() < end:
            if self._link.broken \
                    or not self._link.wait(end - time.monotonic()):
                break
            for message in self._link.received():
                self._answer(*message)
        return self._acked >= self._asked

    def _tell_if_new(self, kind, *arguments) -> bool:
        data = pickle.dumps(arguments, 5)
        if self._link is None or self._sent.get(kind) == data:
            return False
        self._sent[kind] = data
        self._link.send(kind, *arguments)
        return True

    def sync_rig(self) -> None:
        """The project without its songs, if it is not the same any more."""
        config = self._config_provider()
        if config is None:
            return
        rig = copy.copy(config)
        rig.songs = {}
        self._tell_if_new("rig", pickle.dumps(rig, 5))

    def pump(self) -> None:
        """Regularly on the window's thread."""
        if self._link is None:
            return
        frame = self._link.board.read(self._counter)
        if frame is not None:
            self._counter, self._remote_frames, tick_ms, rows = frame
            self.tick_ms.append(tick_ms)
            del self.tick_ms[:-1000]
            callback = self._local_dmx_callback
            if self._there and callback is not None:
                for universe, values in rows:
                    callback(universe, values)
        edits = timeline_edit_lock.edits()
        if self._player is not None:
            self._player.feed.pump(edits != self._edits)
        self._edits = edits
        now = time.monotonic()
        if now < self._slow_at:
            return
        self._slow_at = now + SLOW_PUMP_S
        for message in self._link.received():
            self._answer(*message)
        if not self._link.alive():
            self.restarts += 1
            logger.error("the output process ended (%s), starting another",
                         self._link.process.exitcode)
            user_warnings.warn("The DMX output stopped and was started again",
                               category="output")
            self._link.close()
            self._connect()
            return
        self.sync_rig()
        self._sync_live()
        self._sync_pause_look()

    def _answer(self, kind, *values) -> None:
        if kind == "warning":
            user_warnings.warn(values[0], category=values[1],
                               once_key="process:" + values[0])
        elif kind == "ack":
            self._acked = values[0]
        elif kind == "mark":
            self._marks[values[0]] = values[1]

    # -- the Live tab and the pause look -------------------------------------

    def attach_live(self, state, swatches, riff_for_key, scene_for_key,
                    binders) -> None:
        """``binders`` work only while the frames are calculated here."""
        self._live_state, self._swatches = state, list(swatches)
        self._riff_for_key, self._scene_for_key = riff_for_key, scene_for_key
        self._binders = binders
        self.tell("surface", self._swatches)
        self._sync_live()
        state.state_changed.connect(self._live_changed)

    def _live_changed(self) -> None:
        self._sync_live()
        if self.renders_here:
            for binder in self._binders:
                binder.sync()

    def _sync_live(self) -> None:
        state = self._live_state
        if state is not None:
            self._tell_if_new(
                "live", {name: getattr(state, name) for name in LIVE_FIELDS},
                {key: self._riff_for_key(key)
                 for key in sorted(set(state.intensities.values()))},
                self._scene_for_key(state.scene))

    def _sync_pause_look(self) -> None:
        layer = self._pause_look_layer
        look = getattr(layer, "_look", None)
        if look is None and "pause_look" not in self._sent:
            return
        scene = layer._scene_provider(getattr(look, "scene", "")) \
            if look is not None and layer._scene_provider else None
        self._tell_if_new("pause_look", look, scene)

    def set_pause_look_layer(self, layer) -> None:
        super().set_pause_look_layer(layer)
        self._sync_pause_look()

    # -- who sends -----------------------------------------------------------

    @property
    def renders_here(self) -> bool:
        return self._playback_owner not in (None, SLOT_OWNER)

    @property
    def _loop_here(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def running(self) -> bool:
        return self._there or self._loop_here

    def _place(self) -> None:
        """Exactly one of the two loops runs, as long as somebody needs it."""
        needed = bool(self._loop_owners)
        here = needed and self.renders_here
        there = needed and not here
        if self._there and not there:
            self.tell("run", False, not needed)
            self._settle()
        if self._loop_here and not here:
            owners = set(self._loop_owners)
            super().stop(blackout=not needed)
            self._loop_owners = owners      # stop() is for everybody
        self._there = there and self._link is not None
        if here and not self._loop_here:
            for binder in self._binders:
                binder.restage()
                binder.sync()
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._loop, args=(self._stop_event,),
                name="OutputArbiter", daemon=True)
            self._thread.start()
        elif there:
            self.tell("run", True)

    def start(self, owner: str = "") -> None:
        self._loop_owners.add(owner)
        self._place()

    def release_loop(self, owner: str) -> None:
        if owner in self._loop_owners:
            self._loop_owners.discard(owner)
            self._place()

    def stop(self, blackout: bool = True) -> None:
        if self._loop_here:
            super().stop(blackout)
        self._loop_owners = set()
        was, self._there = self._there, False
        self.tell("run", False, blackout)
        if was:
            self._settle()

    def shutdown(self) -> None:
        link, self._link = self._link, None
        if link is None:
            return
        if self._timer is not None:
            self._timer.stop()
        here = self._loop_here
        self._loop_owners, self._there = set(), False
        if here:
            OutputArbiter.stop(self, blackout=True)
        if not link.close():
            OutputArbiter._send_blackout(self)
        self._sender.close()
        if self._mirror_sender is not None:
            self._mirror_sender.close()

    def acquire_playback_slot(self, layer, owner: str) -> bool:
        got = super().acquire_playback_slot(layer, owner)
        if got:
            self._place()
        return got

    def release_playback_slot(self, owner: str) -> None:
        super().release_playback_slot(owner)
        self._place()

    def status(self) -> dict:
        status = super().status()
        status["frames_sent"] += self._remote_frames
        return status

    # -- what both sides have to know ------------------------------------------

    def _send_blackout(self, node=None, viewer=None) -> None:
        """The process blacks out itself what it sent."""
        if not self._there:
            super()._send_blackout(node, viewer)

    def _both(self, name, *arguments) -> None:
        new = self._told.pop(name, None) != arguments   # the order counts
        self._told[name] = arguments
        if new:
            self.tell("arbiter", name, *arguments)
            if self._there:
                self._settle()

    def set_target_ip(self, ip: str) -> None:
        if ip == self._sender.target_ip:
            return
        if self._loop_here:
            super().set_target_ip(ip)
        else:
            self._sender.target_ip = ip
        self._both("set_target_ip", ip)

    def set_idle_policy(self, policy: str) -> None:
        super().set_idle_policy(policy)
        self._both("set_idle_policy", policy)

    def set_universe_mapping(self, mapping) -> None:
        super().set_universe_mapping(mapping)
        self._both("set_universe_mapping", dict(mapping))

    def set_viewer_mapping(self, mapping) -> None:
        super().set_viewer_mapping(mapping)
        self._both("set_viewer_mapping", dict(mapping))

    def set_dark_universes(self, universes) -> None:
        super().set_dark_universes(universes)
        self._both("set_dark_universes", set(universes))

    def forget_universes(self) -> None:
        super().forget_universes()
        for name in ("set_universe_mapping", "set_viewer_mapping",
                     "set_dark_universes"):
            self._told.pop(name, None)
        self.tell("arbiter", "forget_universes")

    def set_broadcast_mirror(self, enabled: bool, sender=None) -> None:
        super().set_broadcast_mirror(enabled, sender)
        self._both("set_broadcast_mirror", bool(enabled))

    def set_fixture_maps(self, fixture_maps) -> None:
        super().set_fixture_maps(fixture_maps)
        self.sync_rig()


class RemoteShowsController(ShowsArtNetController):
    """The song playback of the window: passes on what happens to it."""

    def __init__(self, *arguments, **named):
        self.feed = None
        #: Whether the position comes from the sound and not from a timer.
        self.exact_clock = lambda: True
        super().__init__(*arguments, **named)
        self._structure = self.dmx_manager.song_structure
        self.feed = LaneFeed(self.arbiter.tell)
        self.arbiter._player = self
        self.introduce()

    def introduce(self) -> None:
        """Tell a new process everything about the song."""
        tell = self.arbiter.tell
        tell("structure", self._structure)
        self.feed.forget()
        self.feed.set_lanes(self.light_lanes)
        tell("player", True)
        self._tell_clock(self.current_time)
        if self._state == "playing":
            tell("play", "start_playback")
        elif self._state == "paused":
            tell("hold", self.current_time)

    def _tell_clock(self, position: float) -> None:
        self.arbiter.tell("clock", position, time.monotonic(),
                          bool(self.exact_clock()))

    def set_song_structure(self, song_structure):
        super().set_song_structure(song_structure)
        self._structure = song_structure
        self.arbiter.tell("structure", song_structure)

    def set_light_lanes(self, lanes: list):
        super().set_light_lanes(lanes)
        self.feed.set_lanes(lanes)

    def update_position(self, position: float):
        super().update_position(position)
        self._tell_clock(position)

    def start_playback(self) -> bool:
        started = super().start_playback()
        if started and self.output_enabled:
            self.feed.scan(self.feed.lanes)
            self.arbiter.tell("play", "start_playback")
        return started

    def pause_playback(self):
        super().pause_playback()
        self.arbiter.tell("play", "pause_playback")

    def stop_playback(self):
        super().stop_playback()
        self.arbiter.tell("play", "stop_playback")

    def disable_output(self):
        super().disable_output()
        self.arbiter.tell("play", "stop_playback")

    def _hold_paused_song(self):
        super()._hold_paused_song()
        if self._state == "paused":
            self.arbiter.tell("hold", self.current_time)

    def cleanup(self):
        super().cleanup()
        if self.arbiter._player is self:
            self.arbiter._player = None
            self.arbiter.tell("player", False)
