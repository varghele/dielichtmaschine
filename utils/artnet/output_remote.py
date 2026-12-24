"""The window's side of the output process (output_process.py).

``LM_OUTPUT_PROCESS=1`` switches it on. The shell and the Shows tab then get
the two classes at the end of this file instead of ``OutputArbiter`` and
``ShowsArtNetController``. They keep the same state as those, so everything
that asks them still gets its answers, but the frames are calculated and sent
by the process.

What the window has to calculate itself (Auto mode with its ear for the
music, the venue pre-flight) runs here as before: while another producer than
the timeline holds the playback slot, the process pauses and the loop of the
base class takes over. The same if the process cannot be kept alive.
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

from utils import fixture_library, user_warnings
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK

from .arbiter import OutputArbiter
from .dmx_manager import rig_fingerprint
from .output_process import (
    FRAME_BYTES, LIVE_FIELDS, FrameBoard, live_clocks, run, set_live_clocks)
from .shows_artnet_controller import SLOT_OWNER, ShowsArtNetController

logger = logging.getLogger(__name__)

PUMP_MS = 20            # frames for the 3D view, edits
SLOW_PUMP_S = 0.5       # what is compared as a whole, in case nobody told
#: A process that sends nothing for so long (after its first frame, before it)
#: hangs. Counted while the window itself runs.
SILENT_S, START_S = 5.0, 30.0
#: So many ends within so many seconds: the window sends by itself.
MOST_RESTARTS, RESTARTS_S = 3, 60.0

#: Fields of the Configuration the output has no use for.
NOT_THE_RIG = ("songs", "setlist", "midi_boards", "midi_input_devices",
               "workspace_path", "shows_directory", "pause_show")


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
            self.broken = True
            return False

    def received(self):
        try:
            while self._connection.poll(0):
                yield self._connection.recv()
        except (EOFError, OSError):
            self.broken = True

    def close(self, seconds: float = 2.0) -> bool:
        """End it, with a blackout. False if it had to be killed."""
        self.send("quit")
        self._waiting.put(None)
        self.process.join(seconds)
        ended = not self.process.is_alive()
        if not ended:
            self.process.kill()
            self.process.join(1.0)
        # Closed under a writer, the number of the pipe may already belong to
        # the next process, which then got the "quit" of this one.
        self._writer.join(1.0)
        if not self._writer.is_alive():
            self._connection.close()
        return ended


class LaneFeed:
    """Sends lanes as they change, each block on its own.

    TIMELINE_EDIT_LOCK tells which lane was edited. Pickled blocks are
    compared, so one that nobody told of is found too, only later."""

    def __init__(self):
        self.lanes = []
        self._next = 0
        self.forget()

    def forget(self) -> None:
        """The other side knows nothing (any more)."""
        self._edits = TIMELINE_EDIT_LOCK.edits
        self._order, self._values, self._seen, self._blocks = None, {}, {}, {}

    def changes(self, all_blocks: bool = False):
        """The message about everything that is new, or None."""
        before, self._edits = self._edits, TIMELINE_EDIT_LOCK.edits
        edited = [] if before == self._edits \
            else TIMELINE_EDIT_LOCK.edited_since(before)
        lanes = list(self.lanes)
        keys = set(map(id, lanes))
        if all_blocks or edited is None:
            look_at = keys
        else:
            look_at = set(map(id, edited))
            if lanes:       # one more, in turns
                self._next = (self._next + 1) % len(lanes)
                look_at.add(id(lanes[self._next]))
        found = {}
        for lane in lanes:
            key = id(lane)
            values = {name: value for name, value in lane.__dict__.items()
                      if name != "light_blocks"}
            data = pickle.dumps(values, 5)
            if key in look_at or data != self._values.get(key) \
                    or key not in self._seen:
                change = self._change(key, lane)
                if change is None and data == self._values.get(key):
                    continue
                self._values[key] = data
                found[key] = (values, *(change or (
                    [id(b) for b in lane.light_blocks], {})))
        order = [id(lane) for lane in lanes]
        if not found and order == self._order:
            return None
        self._order = order
        for table in (self._values, self._seen, self._blocks):
            for key in set(table) - keys:
                del table[key]
        return "lanes", (order, found)

    def _change(self, key, lane):
        """(all blocks in order, the new ones), None: as before."""
        data = pickle.dumps(lane.light_blocks, 5)
        if self._seen.get(key) == data:
            return None
        self._seen[key] = data
        before = self._blocks.get(key, {})
        blocks = self._blocks[key] = {
            id(block): pickle.dumps(block, 5) for block in lane.light_blocks}
        return ([id(b) for b in lane.light_blocks],
                {id(b): b for b in lane.light_blocks
                 if before.get(id(b)) != blocks[id(b)]})


class RigFeed:
    """Sends the project without its songs, field by field and fixture by
    fixture. Fixtures have a number, groups name theirs by it."""

    def __init__(self):
        self.forget()

    def forget(self) -> None:
        self._whole = self._library = self._order = self._names = None
        self._of = None
        self._parts = {}

    def library(self, config):
        """The definitions of all fixtures, if they are not what they were."""
        models = {(f.manufacturer, f.model) for f in config.fixtures}
        wanted = fixture_library.generation(), models
        if wanted == self._library:
            return None
        self._library = wanted
        return "library", ({model: fixture_library.get_definition(*model)
                            for model in models},)

    def changes(self, config):
        rig = copy.copy(config)
        for name in NOT_THE_RIG:
            rig.__dict__.pop(name, None)
        whole = pickle.dumps(rig.__dict__, 5)
        fresh = config is not self._of
        if whole == self._whole and not fresh:
            return None
        if fresh:
            self._parts = {}
        self._whole, self._of = whole, config
        parts = {}

        def new(key, value):
            data = parts[key] = pickle.dumps(value, 5)
            return data != self._parts.get(key)
        values = {name: value for name, value in rig.__dict__.items()
                  if name not in ("fixtures", "groups")
                  and new(("value", name), value)}
        fixtures = {id(f): f.__dict__ for f in config.fixtures
                    if new(("fixture", id(f)), f.__dict__)}
        there = set(map(id, config.fixtures))
        groups = {}
        for name, group in config.groups.items():
            fields = {k: v for k, v in group.__dict__.items()
                      if k != "fixtures"}
            members = [id(f) for f in group.fixtures if id(f) in there]
            if new(("group", name), (fields, members)):
                groups[name] = fields, members
        order, names = [*map(id, config.fixtures)], [*config.groups]
        if not (fresh or values or fixtures or groups) \
                and (order, names) == (self._order, self._names):
            return None
        self._parts, self._order, self._names = parts, order, names
        return "rig", (fresh, values, order, fixtures, names, groups)


class RemoteOutputArbiter(OutputArbiter):
    """The arbiter of the window while the output runs elsewhere. Its
    methods belong to the window's thread."""

    #: For OutputProcess (tests).
    OPTIONS: dict = {}
    #: The song playback that belongs to it (set below).
    player_class = None

    def __init__(self, config, config_provider):
        self._link = None
        self._there = False         # the process sends
        self._given_up = self._closed = False
        self._told = {}             # setter -> its last arguments
        self._sent = {}             # what -> the bytes sent last
        self._player = self._live_state = None
        self._timer = None
        self._asked = self._acked = 0
        self._counter = self._remote_frames = 0
        self._silent = self._slow_at = self._pumped_at = 0.0
        self._steps = []
        self.marks = {}             # for measurements
        self.frame_ms = []          # the same, newest last
        self.restarts = []          # when
        self._config_provider = config_provider
        self._rig, self._patch = RigFeed(), None
        super().__init__(config)
        self._told["_set_targets"] = self._targets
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
        try:
            self._link = OutputProcess(**self.OPTIONS)
        except OSError:
            logger.exception("the output process does not start")
            self._give_up()
            return
        self._sent, self._counter = {}, 0
        self._silent = SILENT_S - START_S
        self._rig.forget()
        config = self._config_provider()
        if self._patch is not None and config is not None:
            self._patch = rig_fingerprint(config)
        if self._live_state is not None:
            self._link.send("surface", self._swatches)
        for name, arguments in self._told.items():
            self._link.send("arbiter", name, *arguments)
        if self._player is not None:
            self._player.introduce()
        self.sync(every=True)
        if self._there:
            self._link.send("run", True)

    def tell(self, kind, *arguments) -> None:
        if self._link is not None:
            self._link.send(kind, *arguments)

    def _settle(self, seconds: float = 0.5):
        """Wait until the process has done what it was told: a frame at most.
        After a change of who sends, no older frame may follow. The clocks of
        the Live tab come with the answer."""
        if self._link is None:
            return None
        self._asked += 1
        self._link.send("ack", self._asked)
        end = time.perf_counter() + seconds
        while self._acked < self._asked and time.perf_counter() < end \
                and not self._link.broken:
            if self._link.wait(end - time.perf_counter()):
                self._take_answers()
        return self._clocks if self._acked >= self._asked else None

    def _take_answers(self) -> None:
        for kind, *values in self._link.received():
            if kind == "warning":
                user_warnings.warn(values[0], category=values[1],
                                   once_key="process:" + values[0])
            elif kind == "log":
                logging.getLogger(values[0]).log(
                    values[1], "output process: %s", values[2])
            elif kind == "ack":
                self._acked, self._clocks = values
            elif kind == "mark":
                self.marks[values[0]] = values[1]
            elif kind == "step":
                self._steps.append(values)

    # -- what it has to know -------------------------------------------------

    def _new(self, kind, *arguments):
        """The message, or None if it was the last one of its kind."""
        data = pickle.dumps(arguments, 5)
        if self._sent.get(kind) == data:
            return None
        self._sent[kind] = data
        return kind, arguments

    def sync(self, every: bool = False) -> None:
        """Send what is new, as one message. ``every``: also look where
        nobody told of a change."""
        if self._link is None:
            return
        # The song first: a paused one is held anew when the rig changes.
        found = self._player.news(every) if self._player is not None else []
        config = self._config_provider()
        # A changed patch counts when the shell hands over the new channel
        # maps (set_fixture_maps), as it does without the process.
        if every and config is not None \
                and rig_fingerprint(config) == self._patch:
            found += [self._rig.library(config), self._rig.changes(config)]
        if self._live_state is not None:
            found.append(self._live_news(every))
        found.append(self._pause_look_news())
        found = [message for message in found if message is not None]
        if found:
            self._link.send("all", found)

    def _live_news(self, every):
        state = self._live_state
        if not every:
            return None
        return self._new(
            "live", {name: getattr(state, name) for name in LIVE_FIELDS},
            {key: self._riff_for_key(key)
             for key in sorted(set(state.intensities.values()))},
            self._scene_for_key(state.scene))

    def _pause_look_news(self):
        layer = self._pause_look_layer
        look = getattr(layer, "_look", None)
        if look is None and "pause_look" not in self._sent:
            return None
        return self._new(
            "pause_look", look,
            layer._scene_provider(look.scene) if look is not None
            and look.scene and layer._scene_provider else None)

    def attach_live(self, state, swatches, riff_for_key,
                    scene_for_key) -> None:
        """The Live tab, whose state the process follows."""
        self._live_state = state
        # The labels are for the window.
        self._swatches = [(key, "", one, two)
                          for key, _label, one, two in swatches]
        self._riff_for_key, self._scene_for_key = riff_for_key, scene_for_key
        self.tell("surface", self._swatches)
        self._live_changed()
        state.state_changed.connect(self._live_changed)

    def _live_changed(self) -> None:
        message = self._live_news(True)
        if message is not None:
            self.tell(message[0], *message[1])

    # -- regularly, on the window's thread -------------------------------------

    def pump(self) -> None:
        if self._link is None:
            return
        now = time.monotonic()
        # Not the time the window itself stood still.
        passed, self._pumped_at = min(now - self._pumped_at, 0.1), now
        self._take_answers()
        self._take_frame(passed)
        if self._link.broken or not self._link.alive():
            self._restart("ended (%s)" % self._link.process.exitcode)
        elif self._there and self._silent > SILENT_S:
            self._restart("hangs")
        elif self._there:
            every = now >= self._slow_at
            if every:
                self._slow_at = now + SLOW_PUMP_S
            self.sync(every)

    def _take_frame(self, passed: float) -> None:
        self._silent += passed
        counter, frames, _count, frame_ms = self._link.board.head()
        if counter == self._counter or counter % 2 or not self._there:
            return
        self._silent, self._remote_frames = 0.0, frames
        self.frame_ms.append(frame_ms)
        del self.frame_ms[:-1000]
        callback = self._local_dmx_callback
        frame = self._link.board.read(self._counter) if callback else None
        self._counter = counter
        for universe, values in frame[2] if frame else ():
            try:
                callback(universe, values)
            except Exception:
                logger.exception("local DMX callback failed")

    def _restart(self, why: str) -> None:
        logger.error("the output process %s", why)
        now = time.monotonic()
        self.restarts.append(now)
        self._link.process.kill()
        self._link.close()
        if len([t for t in self.restarts if t > now - RESTARTS_S]) \
                <= MOST_RESTARTS:
            user_warnings.warn("The DMX output stopped and was started again",
                               category="output", once_key="output-restart")
            self._connect()
        else:
            self._give_up()

    def _give_up(self) -> None:
        user_warnings.warn(
            "The DMX output cannot stay in its own process. The window "
            "sends by itself now, until the program is started again",
            category="output", once_key="output-given-up")
        self._link, self._given_up, self._there = None, True, False
        self._place()

    # -- who sends -----------------------------------------------------------

    @property
    def renders_here(self) -> bool:
        return self._given_up \
            or self._playback_owner not in (None, SLOT_OWNER)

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
        there = needed and not here and self._link is not None
        if here and not self._loop_here and self._engine is not None:
            # The first table takes a moment. The process goes on meanwhile.
            self._engine.retry()
            self._engine.ready(wait=True)
        if self._there and not there:
            self.tell("run", False, not needed)
            clocks = self._settle()
            if here and clocks is not None and self._live_layer is not None:
                with self._lock:
                    set_live_clocks(self._live_layer, clocks)
        if self._loop_here and not here:
            owners = set(self._loop_owners)
            super().stop(blackout=not needed)
            self._loop_owners = owners      # stop() is for everybody
            if self._live_layer is not None:
                self.tell("live_clocks", live_clocks(self._live_layer))
            if self._engine is not None:
                self._engine.put_away()     # memory
        was, self._there = self._there, there
        if there and not was:
            self._silent = SILENT_S - START_S
            self.sync(every=True)
            self.tell("run", True)
        elif here and not self._loop_here:
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._loop, args=(self._stop_event,),
                name="OutputArbiter", daemon=True)
            self._thread.start()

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
        if self._closed:
            return
        self._closed = True
        if self._timer is not None:
            self._timer.stop()
        link, self._link = self._link, None
        here = self._loop_here or self._given_up
        self._loop_owners, self._there = set(), False
        # The lamps go dark once, whoever sent last.
        if here or (link is not None and not link.alive()):
            OutputArbiter.stop(self, blackout=True)
        if link is not None and not link.close():
            OutputArbiter._send_blackout(self)
        with self._send_lock:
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
        # Without another one who needs the output it ends in a moment
        # (release_loop) and does not move for that.
        if self._loop_owners - {owner}:
            self._place()

    def status(self) -> dict:
        status = super().status()
        status["frames_sent"] += self._remote_frames
        return status

    def tick_once(self, now: float):
        """One frame by hand (tests), made where it would be made."""
        if self.renders_here or self._link is None:
            return super().tick_once(now)
        self.sync(every=True)
        position = None if self._player is None else self._player.position()
        self._steps.clear()
        self.tell("step", position, now)
        end = time.monotonic() + 60.0
        while not self._steps:
            if self._link.broken or time.monotonic() > end:
                raise RuntimeError("no answer from the output process")
            self._link.wait(1.0)
            self._take_answers()
        (node, viewer, merged, error), = self._steps
        if error:
            raise RuntimeError(f"output process: {error}")
        for sender, packets in ((self._sender, node),
                                (self._mirror_sender, viewer)):
            for ip, universe, values in packets if sender else ():
                if sender is self._sender:
                    sender.target_ip = ip
                sender.send_dmx(universe, values, force=True)
        callback = self._local_dmx_callback
        for universe in sorted(merged) if callback else ():
            callback(universe, merged[universe])
        self._remote_frames += 1
        return merged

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

    def _set_targets(self, targets, other: str) -> None:
        super()._set_targets(targets, other)
        self._both("_set_targets", dict(targets), other)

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
        self._patch = None
        self._rig.forget()          # all of it is sent again
        for name in ("set_universe_mapping", "set_viewer_mapping",
                     "set_dark_universes"):
            self._told.pop(name, None)
        self.tell("arbiter", "forget_universes")

    def set_broadcast_mirror(self, enabled: bool, sender=None) -> None:
        super().set_broadcast_mirror(enabled, sender)
        self._both("set_broadcast_mirror", bool(enabled))

    def set_pause_look_layer(self, layer) -> None:
        super().set_pause_look_layer(layer)
        self.sync()

    def set_fixture_maps(self, fixture_maps, config=None) -> None:
        super().set_fixture_maps(fixture_maps, config)
        project = self._config_provider()
        if project is not None and self._config is project:
            self._patch = rig_fingerprint(project)
            self.sync(every=True)

    def stage_changed(self) -> None:
        super().stage_changed()
        self.sync(every=True)


class RemoteShowsController(ShowsArtNetController):
    """The song playback of the window: passes on what happens to it."""

    def __init__(self, *arguments, **named):
        self._feed = None
        #: Where the paused song is held, whatever is jumped to meanwhile.
        self._held_at = 0.0
        #: Whether the position comes from the sound and not from a timer.
        self.exact_clock = lambda: True
        super().__init__(*arguments, **named)
        self._feed = LaneFeed()
        self.arbiter._player = self
        self.introduce()

    def introduce(self) -> None:
        """Tell a new process everything about the song."""
        tell = self.arbiter.tell
        self.arbiter._sent.pop("structure", None)
        self.arbiter._sent.pop("aim", None)
        self._feed.forget()
        self._feed.lanes = self.light_lanes
        self.arbiter.sync(every=True)
        tell("player", True)
        self._tell_clock(jump=True)
        if self._state == "playing":
            tell("play", "start_playback")
        elif self._state == "paused":
            tell("hold", self._held_at)

    def news(self, every: bool) -> list:
        """What is new about the song, for RemoteOutputArbiter.sync."""
        manager = self.dmx_manager
        return [self.arbiter._new("structure", manager.song_structure),
                self.arbiter._new("aim", manager._stage_planes,
                                  manager._max_pan_tilt_speed),
                self._feed.changes(every)] if self._feed else []

    def position(self) -> float:
        return self._position_callback() if self._position_callback \
            else self.current_time

    def _tell_clock(self, jump: bool = False) -> None:
        self.arbiter.tell("clock", self.position(), time.perf_counter(),
                          bool(self.exact_clock()), jump)

    def set_light_lanes(self, lanes: list):
        super().set_light_lanes(lanes)
        self._feed.lanes = lanes
        self.arbiter.sync(every=True)

    def set_song_structure(self, song_structure):
        super().set_song_structure(song_structure)
        self.arbiter.sync()

    def update_position(self, position: float):
        super().update_position(position)
        self._tell_clock()

    def start_playback(self) -> bool:
        started = super().start_playback()
        if started and self.output_enabled:
            self.arbiter.sync(every=True)
            self._tell_clock(jump=True)
            self.arbiter.tell("play", "start_playback")
        return started

    def pause_playback(self):
        if self._state == "playing":
            self._held_at = self.position()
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
            self._held_at = self.current_time
            self.arbiter.sync(every=True)
            self.arbiter.tell("hold", self._held_at)

    def cleanup(self):
        super().cleanup()
        if self.arbiter._player is self:
            self.arbiter._player = None
            self.arbiter.tell("player", False)


RemoteOutputArbiter.player_class = RemoteShowsController
