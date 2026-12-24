# tests/unit/test_artnet_sender.py
"""Unit tests for utils/artnet/sender.py - ArtNet packet creation."""

import socket
import struct
import sys
import threading
import time
import pytest
from unittest.mock import patch, MagicMock
from utils.artnet import fast_send, sender as sender_module
from utils.artnet.sender import ArtNetSender


@pytest.fixture
def sender():
    """Create an ArtNetSender with mocked socket."""
    with patch('utils.artnet.sender.socket.socket') as mock_sock:
        s = ArtNetSender(target_ip="127.0.0.1")
        s.socket = MagicMock()
        yield s


class TestCreateDmxPacket:

    def test_packet_length(self, sender):
        packet = sender.create_dmx_packet(0, bytes(512))
        # 8 (header) + 2 (opcode) + 2 (version) + 1 (seq) + 1 (physical)
        # + 2 (universe) + 2 (length) + 512 (data) = 530
        assert len(packet) == 530

    def test_header(self, sender):
        packet = sender.create_dmx_packet(0, bytes(10))
        assert packet[:8] == b'Art-Net\x00'

    def test_opcode(self, sender):
        packet = sender.create_dmx_packet(0, bytes(10))
        opcode = struct.unpack('<H', packet[8:10])[0]
        assert opcode == 0x5000

    def test_protocol_version(self, sender):
        packet = sender.create_dmx_packet(0, bytes(10))
        version = struct.unpack('>H', packet[10:12])[0]
        assert version == 0x000e  # Version 14

    def test_universe_encoding(self, sender):
        packet = sender.create_dmx_packet(5, bytes(10))
        universe = struct.unpack('<H', packet[14:16])[0]
        assert universe == 5

    def test_data_length(self, sender):
        packet = sender.create_dmx_packet(0, bytes(100))
        length = struct.unpack('>H', packet[16:18])[0]
        assert length == 512  # Padded to 512

    def test_short_data_padded(self, sender):
        data = bytes([255, 128, 64])
        packet = sender.create_dmx_packet(0, data)
        # Data starts at byte 18
        assert packet[18] == 255
        assert packet[19] == 128
        assert packet[20] == 64
        assert packet[21] == 0  # Padded

    def test_long_data_truncated(self, sender):
        data = bytes([200] * 600)
        packet = sender.create_dmx_packet(0, data)
        assert len(packet) == 530  # Still 530 total

    def test_each_universe_of_each_node_counts_for_itself(self, sender):
        """The specification numbers the packets of a universe 1 to 255; a 0
        tells the node not to look at the order."""
        counts = [sender.create_dmx_packet(3, bytes(10))[12]
                  for _ in range(256)]
        assert counts == [*range(1, 256), 1]
        assert sender.create_dmx_packet(4, bytes(10))[12] == 1
        sender.target_ip = "127.0.0.2"
        assert sender.create_dmx_packet(3, bytes(10))[12] == 1
        sender.target_ip = "127.0.0.1"
        assert sender.create_dmx_packet(3, bytes(10))[12] == 2

    def test_nothing_of_the_last_frame_stays(self, sender):
        sender.create_dmx_packet(0, bytes([9]) * 512)
        packet = sender.create_dmx_packet(0, bytes([1, 2]))
        assert bytes(packet[18:]) == bytes([1, 2]) + bytes(510)

    def test_physical_port_is_zero(self, sender):
        packet = sender.create_dmx_packet(0, bytes(10))
        assert packet[13] == 0


class TestSendDmx:

    def test_send_success(self, sender):
        sender.socket.sendto = MagicMock()
        result = sender.send_dmx(0, bytes(10), force=True)
        assert result is True
        sender.socket.sendto.assert_called_once()

    def test_rate_limiting(self, sender):
        sender.socket.sendto = MagicMock()
        # First send should work
        result1 = sender.send_dmx(0, bytes(10), force=True)
        assert result1 is True
        # Immediate second send should be rate-limited (not forced)
        result2 = sender.send_dmx(0, bytes(10), force=False)
        assert result2 is False

    def test_force_bypasses_rate_limit(self, sender):
        sender.socket.sendto = MagicMock()
        sender.send_dmx(0, bytes(10), force=True)
        result = sender.send_dmx(0, bytes(10), force=True)
        assert result is True

    def test_different_universes_independent(self, sender):
        sender.socket.sendto = MagicMock()
        sender.send_dmx(0, bytes(10), force=True)
        # Different universe should not be rate-limited
        result = sender.send_dmx(1, bytes(10), force=False)
        assert result is True

    def test_socket_error_returns_false(self, sender):
        sender.socket.sendto = MagicMock(side_effect=OSError("Network error"))
        result = sender.send_dmx(0, bytes(10), force=True)
        assert result is False


class TestSenderInit:

    def test_default_port(self):
        assert ArtNetSender.ARTNET_PORT == 6454

    def test_max_rate(self):
        assert ArtNetSender.MAX_SEND_RATE_HZ == 44

    def test_min_interval(self):
        expected = 1.0 / 44
        assert abs(ArtNetSender.MIN_SEND_INTERVAL - expected) < 0.001


class TestOnTheWire:
    """Real packets, to this computer only."""

    @pytest.fixture
    def nodes(self):
        """Two nodes on one free port."""
        first = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        second = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            first.bind(("127.0.0.1", 0))
            try:
                second.bind(("127.0.0.2", first.getsockname()[1]))
            except OSError:
                pytest.skip("no second address on this computer")
            for node in (first, second):
                node.settimeout(5)
            yield first, second
        finally:
            first.close()
            second.close()

    @pytest.mark.parametrize("fast", [True, False])
    def test_each_node_gets_its_own_packets(self, nodes, fast):
        first, second = nodes
        sender = ArtNetSender("127.0.0.1", first.getsockname()[1])
        if not fast:
            sender._send_now = None
        elif sys.platform in ("linux", "win32"):
            # Nothing may fall back to the slow way unnoticed.
            assert sender._send_now(bytearray(b"x"), ("127.0.0.1",
                                                      sender.target_port))
            assert first.recv(600) == b"x"
        try:
            for ip, value in (("127.0.0.1", 7), ("127.0.0.2", 8)):
                sender.target_ip = ip
                assert sender.send_dmx(5, bytearray([value]) * 512, True)
        finally:
            sender.close()
        for node, value in ((first, 7), (second, 8)):
            packet = node.recv(600)
            assert packet[:18] == b"Art-Net\0\x00\x50\x00\x0e\x01\x00" \
                b"\x05\x00\x02\x00"
            assert packet[18:] == bytes([value]) * 512

    def test_a_name_never_holds_up_the_other_nodes(self, nodes, monkeypatch):
        """Looking it up takes seconds without a network. It is done beside
        the send loop, once, and reported when nothing is found."""
        asked, answer, said = [], threading.Event(), []

        def look_up(name):
            asked.append(name)
            answer.wait(5)
            if name == "nobody":
                raise OSError("no such host")
            return "127.0.0.2"
        monkeypatch.setattr(sender_module.socket, "gethostbyname", look_up)
        monkeypatch.setattr(sender_module.user_warnings, "warn",
                            lambda text, **_: said.append(text))
        first, second = nodes
        sender = ArtNetSender("127.0.0.1", first.getsockname()[1])
        try:
            began = time.monotonic()
            for ip in ("node.local", "nobody", "127.0.0.1") * 3:
                sender.target_ip = ip
                assert sender.send_dmx(0, bytes(512), True) == (
                    ip == "127.0.0.1")
            assert time.monotonic() - began < 2
            assert len(first.recv(600)) == 530
            answer.set()
            sender.target_ip = "node.local"
            while not sender.send_dmx(0, bytes(512), True):
                assert time.monotonic() - began < 5
                time.sleep(0.005)
            assert len(second.recv(600)) == 530
            while not said:
                assert time.monotonic() - began < 5
                time.sleep(0.005)
            assert "nobody" in said[0]
            assert sorted(asked) == ["nobody", "node.local"]
        finally:
            answer.set()
            sender.close()

    def test_zeros_in_front_do_not_make_it_octal(self, sender):
        """The system reads 010 as 8: somebody else's address."""
        sender.target_ip = "002.000.000.010"
        assert sender._number() == "2.0.0.10"

    def test_no_system_call_after_close(self):
        sender = ArtNetSender("127.0.0.1")
        sender.close()
        assert sender._send_now is None
        assert sender.send_dmx(0, bytes(512), force=True) is False

    def test_another_system_sends_the_usual_way(self, monkeypatch):
        monkeypatch.setattr(fast_send.sys, "platform", "darwin")
        sender = ArtNetSender("127.0.0.1")
        assert sender._send_now is None
        sender.close()
