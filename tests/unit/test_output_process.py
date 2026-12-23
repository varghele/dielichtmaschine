"""The output in a process of its own (LM_OUTPUT_PROCESS, docs/trials/d.md).

Whether every frame is the same as in the window's process is checked by
scripts/frame_referee.py with scripts/output_process_engine.py; here: the way
there and back, and what happens when one of the two dies. Packets only go to
127.0.0.x, on a port nobody else uses."""
import copy
import pickle
import socket
import struct
import subprocess
import sys
import time

import pytest

from demos.generate_large_rig import SONG, build_large_show
from timeline.light_lane import LightLane
from timeline.song_structure import SongStructure
from utils.artnet.output_process import (
    FRAME_BYTES, FrameBoard, OutputCore, SongClock, open_sender)
from utils.artnet.output_remote import (
    LaneFeed, RemoteOutputArbiter, RemoteShowsController,
    output_process_wanted)
from utils.fixture_utils import load_fixture_definitions_from_qlc
from utils.paths import get_project_root

NODE = "127.0.0.2"

pytestmark = pytest.mark.skipif(
    output_process_wanted(), reason="the process is a thread then (conftest)")


@pytest.fixture
def node():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind((NODE, 0))
        receiver.settimeout(20)
        yield receiver


def values_of(packet):
    return struct.unpack("<H", packet[14:16])[0], packet[18:]


def wait_until(true, seconds=20):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "waited too long"
        time.sleep(0.01)


def test_the_window_gets_only_the_newest_frame():
    shared = bytearray(FRAME_BYTES)
    output, window = FrameBoard(shared), FrameBoard(shared)
    assert window.read(0) is None
    output.write(1, 5.0, {1: bytearray(512)})
    output.write(2, 6.0, {3: b"\x07" * 512, 1: b"\x09" * 512})
    counter, sent, tick_ms, rows = window.read(0)
    assert (sent, tick_ms) == (2, 6.0)
    assert rows == [(1, b"\x09" * 512), (3, b"\x07" * 512)]
    assert window.read(counter) is None


def test_the_clock_runs_on_while_the_window_hangs():
    clock = SongClock()
    clock.tell(10.0, 100.0)
    assert clock.position(100.5) == pytest.approx(10.5)
    # A little behind: evened out, and never back.
    clock.tell(10.55, 100.6)
    assert 10.5 < clock.position(100.6) < 10.6
    before = clock.position(100.6)
    assert clock.position(100.59) == before
    # Far off: somebody jumped, also backwards.
    clock.tell(3.0, 101.0)
    assert clock.position(101.0) == pytest.approx(3.0)


def test_a_song_without_sound_waits_for_the_window():
    clock = SongClock()
    clock.tell(10.0, 100.0, exact=False)
    assert clock.position(105.0) == pytest.approx(10.0 + SongClock.WAIT)


def test_only_the_moved_block_is_sent_and_the_others_stay():
    lanes = [LightLane.from_data_model(lane) for lane in
             build_large_show(1, "mixed").songs[SONG].timeline_data.lanes]
    core, sent = OutputCore(capture=True), []

    def send(*message):
        sent.append(message)
        kind, arguments = pickle.loads(pickle.dumps((message[0],
                                                     message[1:])))
        core.handle(kind, arguments)

    feed = LaneFeed(send)
    feed.set_lanes(lanes)
    there = [core.lanes[key] for key in core._lane_order]
    assert [lane.__dict__ for lane in there] == \
        [lane.__dict__ for lane in lanes]
    before = list(there[1].light_blocks)
    lanes[1].light_blocks[2].start_time += 0.25
    lanes[1].muted = True
    feed.pump(edited=True)
    (_kind, _order, changes), = sent[1:]
    (_values, _keys, blocks), = changes.values()
    assert len(blocks) == 1
    assert there[1].muted
    after = there[1].light_blocks
    assert after == lanes[1].light_blocks
    assert [a is b for a, b in zip(before, after)].count(False) == 1
    # Nothing announced it: found all the same, within a few turns.
    del lanes[-1].light_blocks[0]
    for _turn in range(len(lanes)):
        feed.pump(edited=False)
    assert there[-1].light_blocks == lanes[-1].light_blocks


def shell(node, **parts):
    config = build_large_show(1, "mixed")
    parts.setdefault("config_provider", lambda: config)
    arbiter = RemoteOutputArbiter(config, NODE, port=node.getsockname()[1],
                                  **parts)
    return config, arbiter


def test_song_edit_auto_mode_and_a_new_process(node, qapp):
    config, arbiter = shell(node)
    try:
        song = config.songs[SONG]
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        frames = []
        player = RemoteShowsController(
            config, load_fixture_definitions_from_qlc(
                {(f.manufacturer, f.model) for f in config.fixtures}),
            structure, arbiter=arbiter,
            local_dmx_callback=lambda *frame: frames.append(frame))
        player.set_light_lanes([LightLane.from_data_model(lane)
                                for lane in song.timeline_data.lanes])
        assert player.join_playback(3.5)
        assert arbiter.running and not arbiter._loop_here
        universe, values = values_of(node.recv(1024))
        assert universe == 0 and any(values)
        wait_until(lambda: arbiter.pump() or frames)
        assert frames[-1][0] == 1 and len(frames[-1][1]) == 512

        # Auto mode calculates in the window: the loop moves over and back.
        class Auto:
            @staticmethod
            def render(_now):
                return {1: (b"\x21" * 512, b"\x01" * 512)}
        assert not arbiter.acquire_playback_slot(Auto, "auto")
        player.stop_playback()
        assert arbiter.acquire_playback_slot(Auto, "auto")
        assert arbiter._loop_here and not arbiter._there
        wait_until(lambda: b"\x21" * 16 in node.recv(1024))
        arbiter.release_playback_slot("auto")
        assert arbiter._there and not arbiter._loop_here

        # The process dies: another one takes over with the same song.
        player.join_playback(3.5)
        arbiter._link.process.kill()
        arbiter._link.process.join()
        node.settimeout(0.3)
        with pytest.raises(socket.timeout):
            while True:
                node.recv(1024)
        node.settimeout(20)
        arbiter._slow_at = 0
        arbiter.pump()
        assert arbiter.restarts == 1
        assert any(values_of(node.recv(1024))[1])
    finally:
        arbiter.shutdown()
    # Switched off: the last packet is dark.
    node.settimeout(0.5)
    last = None
    with pytest.raises(socket.timeout):
        while True:
            last = node.recv(1024)
    assert last is None or not any(values_of(last)[1])


WINDOW = """
import os, sys, time
from tests.unit.test_output_process import *
config = build_large_show(1, "mixed")
arbiter = RemoteOutputArbiter(config, NODE, lambda: config, int(sys.argv[1]))
arbiter.start("test")
print(arbiter._link.process.pid, flush=True)
sys.stdin.read()
os._exit(1)
"""


def test_the_lamps_go_dark_when_the_window_dies(node):
    window = subprocess.Popen(
        [sys.executable, "-W", "ignore", "-c", WINDOW,
         str(node.getsockname()[1])], cwd=get_project_root(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert int(window.stdout.readline())
    assert any(values_of(node.recv(1024))[1])   # the idle look
    window.kill()
    window.wait()
    node.settimeout(2)
    last = b""
    with pytest.raises(socket.timeout):         # it also ends
        while True:
            last = node.recv(1024)
    assert not any(values_of(last)[1])


def test_the_process_does_not_load_the_window():
    """Under "spawn" the child imports main.py first."""
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c",
         "import runpy, sys; runpy.run_path('main.py', "
         "run_name='__mp_main__'); print('gui' in sys.modules)"],
        cwd=get_project_root(), capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "False", done.stderr


def test_measurements_and_tests_stay_off_the_network(monkeypatch):
    sent = []
    monkeypatch.setattr("utils.artnet.sender.ArtNetSender.send_dmx",
                        lambda self, *_: sent.append(self.target_ip) or True)
    sender = open_sender("255.255.255.255", 6454)
    assert not sender.send_dmx(0, bytes(512), force=True)
    sender.target_ip = "10.0.0.9"
    assert not sender.send_dmx(0, bytes(512), force=True)
    sender.target_ip = NODE
    assert sender.send_dmx(0, bytes(512), force=True)
    assert sent == [NODE]


def test_moved_lamps_do_not_restart_anything():
    config = build_large_show(1, "mixed")
    config.songs = {}
    core = OutputCore(capture=True)
    core.on_rig(pickle.dumps(config))
    lamp, maps = core.config.fixtures[0], core.arbiter._fixture_maps
    moved = copy.deepcopy(config)
    moved.fixtures[0].x += 1
    core.on_rig(pickle.dumps(moved))
    assert core.config.fixtures[0] is lamp
    assert lamp.x == moved.fixtures[0].x
    assert core.arbiter._fixture_maps is maps
    moved.fixtures[0].address += 100
    core.on_rig(pickle.dumps(moved))
    assert core.arbiter._fixture_maps is not maps
