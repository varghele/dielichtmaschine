"""The output in a process of its own (LM_OUTPUT_PROCESS).

Whether the light is the same as without it is checked by
scripts/frame_referee.py (engine frame_referee_table:InProcess) and
tests/e2e/test_same_light.py; here: the way there and back, and what happens
when one of the two dies. Packets only go to 127.0.0.x, on a port nobody else
uses."""
import pickle
import socket
import struct
import subprocess
import sys
import time
from dataclasses import fields
from types import SimpleNamespace

import pytest

from config.models import Configuration, PauseLook
from demos.generate_large_rig import SONG, build_large_show
from timeline.light_lane import LightLane
from timeline.song_structure import SongStructure
from utils import fixture_library, user_warnings
from utils.artnet import output_process, output_remote
from utils.artnet.output_process import (
    FRAME_BYTES, FrameBoard, OutputCore, SongClock, open_sender)
from utils.artnet.output_remote import (
    NOT_THE_RIG, LaneFeed, RemoteOutputArbiter, RigFeed)
from utils.artnet.sender import ArtNetSender
from utils.fixture_utils import load_fixture_definitions_from_qlc
from utils.paths import get_project_root
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK

NODE = "127.0.0.2"

apart = pytest.mark.skipif(
    output_remote.output_process_wanted(),
    reason="the process is a thread then (tests/conftest.py)")


def wait_until(true, seconds=30):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.01)


# -- there and back -----------------------------------------------------------

def test_the_window_gets_only_the_newest_frame():
    shared = bytearray(FRAME_BYTES)
    output, window = FrameBoard(shared), FrameBoard(shared)
    assert window.read(0) is None
    output.write(1, 5.0, {1: bytearray(512)})
    output.write(2, 6.0, {3: b"\x07" * 512, 1: b"\x09" * 512})
    counter, sent, rows = window.read(0)
    assert (sent, window.head()[3]) == (2, 6.0)
    assert rows == [(1, b"\x09" * 512), (3, b"\x07" * 512)]
    assert window.read(counter) is None


def test_the_clock_runs_on_while_the_window_hangs():
    clock = SongClock()
    clock.tell(10.0, 100.0)
    assert clock.position(100.5) == pytest.approx(10.5)
    # A little behind: evened out, and never back.
    clock.tell(10.55, 100.6)
    before = clock.position(100.6)
    assert 10.5 < before < 10.6
    assert clock.position(100.59) == before
    # Far off: somebody jumped, also backwards.
    clock.tell(3.0, 101.0)
    assert clock.position(101.0) == pytest.approx(3.0)
    # PLAY after a short pause: exactly here, however near.
    clock.tell(2.98, 101.0, jump=True)
    assert clock.position(101.0) == pytest.approx(2.98)


def test_a_song_without_sound_waits_for_the_window():
    clock = SongClock()
    clock.tell(10.0, 100.0, exact=False)
    assert clock.position(105.0) == pytest.approx(10.0 + SongClock.WAIT)


class Wire:
    """A core in this process, told as through the pipe."""

    def __init__(self, monkeypatch):
        monkeypatch.setattr(OutputCore, "on_library", lambda *a: None)
        monkeypatch.setattr("utils.artnet.arbiter.ArtNetSender",
                            lambda *a, **k: output_process.CaptureSender())
        self.core, self.sizes = OutputCore(), []

    def __call__(self, message):
        if message is None:
            return self.sizes.append(0)
        data = pickle.dumps(message)
        self.sizes.append(len(data))
        self.core.handle(*pickle.loads(data))


def test_an_edit_sends_only_the_edited_block(monkeypatch):
    lanes = [LightLane.from_data_model(lane) for lane in
             build_large_show(1, "mixed").songs[SONG].timeline_data.lanes]
    wire, feed = Wire(monkeypatch), LaneFeed()
    feed.lanes = lanes
    wire(feed.changes(all_blocks=True))
    core = wire.core
    there = [core._lanes[key] for key in core._lane_order]
    assert [lane.__dict__ for lane in there] == \
        [lane.__dict__ for lane in lanes]
    before = list(there[1].light_blocks)

    with TIMELINE_EDIT_LOCK.of(lanes[1]):
        lanes[1].light_blocks[2].start_time += 0.25
    edits = TIMELINE_EDIT_LOCK.edits
    _kind, (_order, changes) = message = feed.changes()
    wire(message)
    (_values, _keys, blocks), = changes.values()
    assert len(blocks) == 1 and wire.sizes[-1] < wire.sizes[0] / 10
    after = there[1].light_blocks
    assert after == lanes[1].light_blocks
    assert [a is b for a, b in zip(before, after)].count(False) == 1
    # The calculation there hears of it the same way.
    assert TIMELINE_EDIT_LOCK.edited_since(edits) == [there[1]]

    # Mute counts at once, though nobody announces it.
    lanes[-1].muted = True
    wire(feed.changes())
    assert there[-1].muted
    # A block nobody told of is found within some turns.
    del lanes[-1].light_blocks[0]
    for _turn in lanes:
        wire(feed.changes())
    assert there[-1].light_blocks == lanes[-1].light_blocks
    wire(feed.changes())
    assert wire.sizes[-1] == 0


def test_a_change_of_the_rig_sends_only_what_changed(monkeypatch):
    config = build_large_show(2, "mixed")
    wire, feed = Wire(monkeypatch), RigFeed()
    wire(feed.changes(config))
    core = wire.core

    def the_same():
        for field in fields(Configuration):
            if field.name not in NOT_THE_RIG:
                assert getattr(core.config, field.name) \
                    == getattr(config, field.name), field.name
        numbers = {id(f): n for n, f in enumerate(core.config.fixtures)}
        for group in core.config.groups.values():
            assert all(id(f) in numbers for f in group.fixtures)
    the_same()
    lamp, maps = core.config.fixtures[0], core.arbiter._fixture_maps

    config.fixtures[0].x += 1               # moved: nothing starts over
    wire(feed.changes(config))
    the_same()
    assert wire.sizes[-1] < wire.sizes[0] / 4
    assert core.config.fixtures[0] is lamp
    assert core.arbiter._fixture_maps is maps

    wire(feed.changes(config))
    assert wire.sizes[-1] == 0

    kept = core.config.fixtures[1:]
    gone = config.fixtures.pop(0)           # another patch
    for group in config.groups.values():
        group.fixtures = [f for f in group.fixtures if f is not gone]
    name = next(iter(config.groups))
    config.groups["Renamed"] = config.groups.pop(name)
    config.groups["Renamed"].name = "Renamed"
    wire(feed.changes(config))
    the_same()
    assert all(a is b for a, b in zip(core.config.fixtures, kept))
    assert core.arbiter._fixture_maps is not maps

    config = build_large_show(1, "mixed")   # another project
    wire(feed.changes(config))
    the_same()


def test_nothing_of_the_old_project_is_sent_on(monkeypatch):
    wire, feed = Wire(monkeypatch), RigFeed()
    monkeypatch.undo()          # on_library counts here
    monkeypatch.setattr(fixture_library, "use_only", lambda _: None)
    wire(feed.changes(build_large_show(3, "mixed")))
    assert wire.core.arbiter._universes == {1, 2, 3}
    wire(("arbiter", ("forget_universes",)))
    config = build_large_show(1, "mixed")
    wire(("library", ({},)))
    wire(("arbiter", ("set_universe_mapping", {1: 0})))
    wire(feed.changes(config))
    assert wire.core.arbiter._universes == {1}


def test_the_process_reads_no_fixture_files(monkeypatch):
    config = build_large_show(1, "mixed")
    kind, (definitions,) = RigFeed().library(config)
    assert all(definitions.values())
    definitions = pickle.loads(pickle.dumps(definitions))
    try:
        fixture_library.use_only(definitions)
        monkeypatch.setattr(fixture_library, "iter_fixture_files",
                            lambda *a: pytest.fail("looked for files"))
        for model, definition in definitions.items():
            assert fixture_library.get_definition(*model) is definition
        assert fixture_library.get_definition("Nobody", "Nothing") is None
    finally:
        fixture_library.invalidate_fixture_caches()


def test_a_new_library_is_sent_again():
    config, feed = build_large_show(1, "mixed"), RigFeed()
    assert feed.library(config) and not feed.library(config)
    fixture_library.invalidate_fixture_caches()
    assert feed.library(config)


def test_tests_and_measurements_stay_off_the_network(monkeypatch):
    sent = []
    monkeypatch.setattr(ArtNetSender, "send_dmx",
                        lambda self, *_: sent.append(self.target_ip) or True)
    sender = open_sender(6454)
    for ip in ("255.255.255.255", "10.0.0.9"):
        sender.target_ip = ip
        assert not sender.send_dmx(0, bytes(512), force=True)
    sender.target_ip = NODE
    assert sender.send_dmx(0, bytes(512), force=True)
    assert sent == [NODE]


# -- a real process -----------------------------------------------------------

@pytest.fixture
def node():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind((NODE, 0))
        receiver.settimeout(30)
        yield receiver


def values_of(packet):
    return struct.unpack("<H", packet[14:16])[0], packet[18:]


def last_packet(node, quiet=0.5):
    """The last one before nothing comes for a while."""
    node.settimeout(quiet)
    last = None
    try:
        while True:
            last = node.recv(1024)
    except socket.timeout:
        node.settimeout(30)
        return last


class Shell:
    """What gui/gui.py and the Shows tab make of it."""

    def __init__(self, node, monkeypatch):
        port = node.getsockname()[1]
        monkeypatch.setattr(ArtNetSender.__init__, "__defaults__",
                            ("255.255.255.255", port))
        monkeypatch.setattr(RemoteOutputArbiter, "OPTIONS", {"port": port})
        self.config = build_large_show(1, "mixed")
        self.arbiter = RemoteOutputArbiter(self.config, lambda: self.config)
        self.arbiter.set_target_ip(NODE)
        self.frames = []

    def play(self, position=3.5):
        song = self.config.songs[SONG]
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        self.player = self.arbiter.player_class(
            self.config, load_fixture_definitions_from_qlc(
                {(f.manufacturer, f.model) for f in self.config.fixtures}),
            structure, arbiter=self.arbiter,
            local_dmx_callback=lambda *frame: self.frames.append(frame))
        self.player.set_light_lanes([
            LightLane.from_data_model(lane)
            for lane in song.timeline_data.lanes])
        assert self.player.join_playback(position)

    def pumped(self, true):
        wait_until(lambda: self.arbiter.pump() or true())


@pytest.fixture
def shell(node, monkeypatch):
    shell = Shell(node, monkeypatch)
    yield shell
    process = shell.arbiter._link and shell.arbiter._link.process
    shell.arbiter.shutdown()
    assert process is None or not process.is_alive()


class Auto:
    @staticmethod
    def render(_now):
        return {1: (b"\x21" * 512, b"\x01" * 512)}


@apart
def test_the_song_plays_there_and_auto_mode_here(shell, node):
    shell.play()
    arbiter = shell.arbiter
    assert arbiter.running and not arbiter._loop_here
    universe, values = values_of(node.recv(1024))
    assert universe == 0 and any(values)
    shell.pumped(lambda: shell.frames)
    assert shell.frames[-1][0] == 1 and len(shell.frames[-1][1]) == 512
    assert arbiter.status()["frames_sent"] > 0

    # The window makes the frames of Auto mode: the loop moves over and back.
    assert not arbiter.acquire_playback_slot(Auto, "auto")
    shell.player.stop_playback()
    assert arbiter.acquire_playback_slot(Auto, "auto")
    assert arbiter._loop_here and not arbiter._there
    wait_until(lambda: b"\x21" * 16 in node.recv(1024))
    arbiter.release_playback_slot("auto")
    assert arbiter._there and not arbiter._loop_here
    assert arbiter._engine is None or arbiter._engine._table is None
    # No frame of the window after that.
    while b"\x21" * 16 in node.recv(1024):
        pass
    for _ in range(20):
        assert b"\x21" * 16 not in node.recv(1024)

    # OUTPUT off: the last packet is dark.
    shell.player.disable_output()
    assert not arbiter.running
    assert not any(values_of(last_packet(node))[1])


@apart
def test_the_pause_look_arrives(shell, node):
    from utils.artnet.pause_layer import PauseLookLayer
    layer = PauseLookLayer(lambda: shell.config, lambda key: None)
    arbiter = shell.arbiter
    arbiter.set_idle_policy("blackout")
    arbiter.set_fixture_maps(_maps(shell.config), shell.config)
    arbiter.start("test")
    arbiter.set_pause_look_layer(layer)

    def light():        # a head at rest has 128 on its pan
        return max(values_of(node.recv(1024))[1])
    assert light() == 128
    layer.activate(PauseLook(mode="warm_white", level=100))
    shell.pumped(lambda: light() == 255)
    layer.clear()
    shell.pumped(lambda: light() == 128)


def _maps(config):
    from utils.artnet.dmx_manager import DMXManager
    return DMXManager.build_fixture_maps(config)


@apart
def test_another_process_takes_over_when_it_dies(shell, node):
    shell.play()
    arbiter = shell.arbiter
    before = values_of(node.recv(1024))
    dead = arbiter._link.process
    dead.kill()
    dead.join()
    last_packet(node, 0.3)
    arbiter.pump()
    assert len(arbiter.restarts) == 1 and arbiter._link.process is not dead
    assert any(values_of(node.recv(1024))[1]) and before


@apart
def test_one_that_hangs_is_replaced(shell, node, monkeypatch):
    import os
    import signal
    if not hasattr(signal, "SIGSTOP"):
        pytest.skip("nothing to make it hang with")
    monkeypatch.setattr(output_remote, "SILENT_S", 0.5)
    shell.play()
    shell.pumped(lambda: shell.arbiter.frame_ms)
    os.kill(shell.arbiter._link.process.pid, signal.SIGSTOP)
    shell.pumped(lambda: shell.arbiter.restarts)
    last_packet(node, 0.1)
    assert any(values_of(node.recv(1024))[1])


@apart
def test_the_window_sends_when_it_dies_again_and_again(shell, node):
    shell.play()
    arbiter = shell.arbiter
    for _ in range(output_remote.MOST_RESTARTS + 1):
        arbiter._link.process.kill()
        arbiter._link.process.join()
        arbiter.pump()
    assert arbiter._link is None and arbiter._loop_here
    last_packet(node, 0.0001)
    assert any(values_of(node.recv(1024))[1])
    assert any("in its own process" in e.message
               for e in user_warnings.get_log().entries())


def test_nothing_for_the_old_process_reaches_the_next_one(monkeypatch):
    """Closing the pipe under its writer frees its number for the next pipe."""
    class Pipe:
        closed = False
        late = []

        def send_bytes(self, _data):
            time.sleep(0.2)
            self.late.append(self.closed)

        def close(self):
            self.closed = True

    ended = SimpleNamespace(join=lambda _seconds: None,
                            is_alive=lambda: False)
    monkeypatch.setattr(output_remote.OutputProcess, "_start",
                        staticmethod(lambda *_: ended))
    link = output_remote.OutputProcess()
    link._connection.close()
    link._connection = Pipe()
    assert link.close()
    assert Pipe.late == [False] and link._connection.closed


@apart
@pytest.mark.parametrize("later", (False, True))
def test_the_window_sends_when_no_process_can_be_started(
        node, monkeypatch, later):
    """No memory left, or a virus scanner in between."""
    def none(*_arguments):
        raise OSError("not possible")
    start = output_remote.OutputProcess._start
    if not later:
        monkeypatch.setattr(output_remote.OutputProcess, "_start", none)
    shell = Shell(node, monkeypatch)
    try:
        if later:
            shell.play()
            monkeypatch.setattr(output_remote.OutputProcess, "_start", none)
            shell.arbiter._link.process.kill()
            shell.arbiter._link.process.join()
            shell.arbiter.pump()
            last_packet(node, 0.0001)
        else:
            shell.play()
        assert shell.arbiter._link is None and shell.arbiter._loop_here
        assert any(values_of(node.recv(1024))[1])
        shell.arbiter.pump()
    finally:
        shell.arbiter.shutdown()
        monkeypatch.setattr(output_remote.OutputProcess, "_start", start)


@apart
def test_a_message_it_cannot_read_does_not_end_it(shell, node):
    shell.play()
    node.recv(1024)
    shell.arbiter._link._waiting.put(b"not a message")
    assert shell.arbiter._settle(10) is None    # no Live tab: no clocks
    assert shell.arbiter._acked == shell.arbiter._asked
    assert shell.arbiter._link.alive()


@apart
def test_a_paused_song_is_held_where_it_was_by_the_next_process(
        shell, node, monkeypatch):
    told = []
    shell.play(3.5)
    player = shell.player
    player.set_position_callback(lambda: 4.25)      # the sound is further on
    player.pause_playback()
    player.update_position(20.0)                    # a jump in the pause
    monkeypatch.setattr(shell.arbiter, "tell",
                        lambda *message: told.append(message))
    player.introduce()
    assert ("hold", 4.25) in told


WINDOW = """
import os, sys, time
from tests.unit.test_output_process import *
from tests.unit.test_output_process import _maps
port = int(sys.argv[1])
RemoteOutputArbiter.OPTIONS = {"port": port}
config = build_large_show(1, "mixed")
arbiter = RemoteOutputArbiter(config, lambda: config)
arbiter.set_target_ip(NODE)
arbiter.set_fixture_maps(_maps(config), config)
arbiter.start("test")
print(arbiter._link.process.pid, flush=True)
time.sleep(60)      # reading stdin here would stop the new process on Windows
"""


@apart
def test_the_lamps_go_dark_when_the_window_dies(node):
    window = subprocess.Popen(
        [sys.executable, "-W", "ignore", "-c", WINDOW,
         str(node.getsockname()[1])], cwd=get_project_root(),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    output = int(window.stdout.readline())
    assert any(values_of(node.recv(1024))[1])   # the idle look
    window.kill()
    window.wait()
    assert not any(values_of(last_packet(node, 1.0))[1])
    # Nothing is left behind.
    wait_until(lambda: not _runs(output), 10)


def _runs(pid) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as file:
            return file.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


@apart
def test_it_loads_neither_the_window_nor_the_3d_view(shell, node):
    """Its memory counts: 8 GB have to do."""
    shell.play()
    node.recv(1024)
    pid = shell.arbiter._link.process.pid
    try:
        with open(f"/proc/{pid}/maps") as file:
            loaded = file.read()
    except OSError:
        pytest.skip("needs /proc")
    for library in ("QtCore", "QtGui", "moderngl", "libGL", "pygame", "glm",
                    "scipy/", "sounddevice", "portaudio"):
        assert library not in loaded, library


def test_the_start_of_the_process_does_not_load_the_window():
    """Under "spawn" the child imports main.py first."""
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c",
         "import runpy, sys; runpy.run_path('main.py', "
         "run_name='__mp_main__'); "
         "print([m for m in ('gui', 'PyQt6', 'numpy') if m in sys.modules])"],
        cwd=get_project_root(), capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "[]", done.stderr
