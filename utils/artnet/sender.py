# utils/artnet/sender.py
# ArtNet DMX packet sender with 44Hz rate limiting

import logging
import socket
import struct
import threading
import time
from typing import Dict, Optional, Tuple

from utils import user_warnings

from .fast_send import keep_turn

logger = logging.getLogger(__name__)


class ArtNetSender:
    """
    Sends DMX data via ArtNet protocol (OpDmx packets).

    ArtNet OpDmx Packet Format:
    - Bytes 0-7: "Art-Net\0" (header)
    - Bytes 8-9: OpCode 0x5000 (little-endian)
    - Bytes 10-11: Protocol version 0x000e (big-endian, version 14)
    - Byte 12: Sequence counter (1-255, wraps around; 0 means "not used"),
      one for each universe of each node
    - Byte 13: Physical port (0)
    - Bytes 14-15: Universe (little-endian, 15-bit)
    - Bytes 16-17: DMX data length (big-endian, max 512)
    - Bytes 18+: DMX data (up to 512 bytes)

    Rate limited to 44Hz (22.7ms minimum interval) to avoid overloading receivers.
    """

    # ArtNet constants
    ARTNET_HEADER = b'Art-Net\x00'
    ARTNET_OPCODE_DMX = 0x5000
    ARTNET_PROTOCOL_VERSION = 0x000e
    ARTNET_PORT = 6454

    # How long a host name that was not found is left alone
    LOOK_UP_AGAIN_S = 10.0

    # Rate limiting
    MAX_SEND_RATE_HZ = 44
    MIN_SEND_INTERVAL = 1.0 / MAX_SEND_RATE_HZ  # ~22.7ms

    def __init__(self, target_ip: str = "255.255.255.255", target_port: int = ARTNET_PORT):
        """
        Initialize ArtNet sender.

        Args:
            target_ip: Target IP address (default: broadcast)
            target_port: Target UDP port (default: 6454)
        """
        # May change between two packets: each universe has its own node.
        self.target_ip = target_ip
        self.target_port = target_port

        # Create UDP socket
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)

        # There is always room; the timeout is for the day there is not.
        self.socket.settimeout(0.1)
        self._send_now = keep_turn(self.socket)

        # Address as typed in: the number to send to, None while a host
        # name is looked up or was not found.
        self._numbers: Dict[str, Optional[str]] = {}

        # (address, universe): its packet, written over for every frame.
        self._packets: Dict[Tuple[str, int], bytearray] = {}

        # Rate limiting - (address, universe): last send time
        self.last_send_time: Dict[Tuple[str, int], float] = {}

        logger.info(f"ArtNet sender initialized: {target_ip}:{target_port}")

    def _number(self) -> Optional[str]:
        """``target_ip`` as four numbers. A host name, or half an address, is
        looked up beside the send loop: that can take seconds, and all other
        nodes would get nothing meanwhile."""
        ip = self.target_ip
        if ip not in self._numbers:
            parts = ip.split(".")
            if len(parts) == 4 and all(
                    p.isascii() and p.isdigit() and int(p) < 256
                    for p in parts):
                # 002.000.000.010 is .10: the system reads 010 as octal.
                self._numbers[ip] = ".".join(str(int(p)) for p in parts)
            else:
                self._numbers[ip] = None
                threading.Thread(target=self._look_up, args=(ip,),
                                 name="ArtNet address", daemon=True).start()
        return self._numbers[ip]

    def _look_up(self, name: str) -> None:
        try:
            self._numbers[name] = socket.gethostbyname(name)
        except (OSError, UnicodeError) as error:
            user_warnings.warn(
                f"ArtNet address {name} not found: {error}",
                category="output", once_key=f"artnet-address:{name}")
            time.sleep(self.LOOK_UP_AGAIN_S)
            self._numbers.pop(name, None)

    def create_dmx_packet(self, universe: int, dmx_data: bytes) -> bytearray:
        """
        The next ArtNet OpDmx packet of a universe for ``target_ip``.

        Args:
            universe: Universe number (0-32767, 15-bit)
            dmx_data: DMX data bytes (up to 512, filled up with zeros)

        Returns:
            Complete ArtNet packet, valid until the universe's next one
        """
        key = (self.target_ip, universe)
        packet = self._packets.get(key)
        if packet is None:
            packet = self._packets[key] = bytearray(
                self.ARTNET_HEADER
                + struct.pack('<H', self.ARTNET_OPCODE_DMX)
                + struct.pack('>H', self.ARTNET_PROTOCOL_VERSION)
                + bytes(2)                      # sequence, physical port
                + struct.pack('<H', universe & 0x7FFF)
                + struct.pack('>H', 512) + bytes(512))
        packet[12] = packet[12] % 255 + 1
        if len(dmx_data) != 512:
            dmx_data = bytes(dmx_data[:512]).ljust(512, b'\0')
        packet[18:] = dmx_data
        return packet

    def send_dmx(self, universe: int, dmx_data: bytes, force: bool = False) -> bool:
        """
        Send DMX data for a universe via ArtNet.

        Rate limited to 44Hz unless force=True.

        Args:
            universe: Universe number (0-32767)
            dmx_data: DMX data bytes (up to 512 bytes)
            force: If True, bypass rate limiting

        Returns:
            True if packet was sent, False if rate-limited or without a
            known address
        """
        current_time = time.time()

        # Check rate limiting (unless forced)
        if not force:
            last_time = self.last_send_time.get(
                (self.target_ip, universe), 0)
            time_since_last = current_time - last_time

            if time_since_last < self.MIN_SEND_INTERVAL:
                # Rate limited - too soon since last send
                return False

        ip = self._number()
        if ip is None:
            return False

        # Create and send packet
        packet = self.create_dmx_packet(universe, dmx_data)

        try:
            address = (ip, self.target_port)
            if self._send_now is None or not self._send_now(packet, address):
                self.socket.sendto(packet, address)
            self.last_send_time[self.target_ip, universe] = current_time
            return True
        except Exception as e:
            # once_key folds a 44 Hz failure storm into one counted entry
            user_warnings.warn(
                f"ArtNet send to {self.target_ip} failed: {e}",
                category="output",
                once_key=f"artnet-send:{self.target_ip}")
            return False

    def close(self):
        """Close the UDP socket."""
        if self.socket:
            # Its number may belong to something else from now on.
            self._send_now = None
            self.socket.close()
            logger.info("ArtNet sender closed")

    def __del__(self):
        """Cleanup on deletion."""
        self.close()
