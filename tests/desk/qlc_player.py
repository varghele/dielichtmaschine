"""Plays a function of a workspace in QLC+ and records the DMX it sends.

Runs inside the sandbox: ``qlc_player.py <workspace> <function id> <seconds>
<recording.json> <program...>``. QLC+ is driven through its web interface. Only the
standard library, because it runs under the system's Python.
"""

import base64
import json
import os
import re
import socket
import subprocess
import sys
import time

NODE = "127.0.0.2"      # the stand-in for an ArtNet node
WEB = ("127.0.0.1", 9999)


def patch_outputs(workspace, target):
    """The workspace with every universe on ArtNet to the stand-in node."""
    with open(workspace, encoding="utf-8") as f:
        text = f.read()
    ids = [int(i) for i in re.findall(r'<Universe [^>]*ID="(\d+)"', text)]
    universes = "".join(
        f'<Universe Name="U{i}" ID="{i}"><Output Plugin="ArtNet" '
        f'UID="127.0.0.1" Line="0"><PluginParameters outputIP="{NODE}" '
        f'outputUni="{i}"/></Output></Universe>' for i in ids)
    text, count = re.subn(
        r"<InputOutputMap>.*?</InputOutputMap>",
        f"<InputOutputMap>{universes}</InputOutputMap>", text, flags=re.S)
    assert count == 1, "no InputOutputMap in the workspace"
    with open(target, "w", encoding="utf-8") as f:
        f.write(text)


class Remote:
    """The few bits of a websocket client that QLC+'s remote needs."""

    def __init__(self, process):
        for _ in range(120):
            try:
                self.socket = socket.create_connection(WEB, 1)
                break
            except OSError:
                assert process.poll() is None, "QLC+ ended early"
                time.sleep(0.25)
        else:
            raise AssertionError("QLC+ did not open its web interface")
        # QLC+ 5 opens the port first and answers once it has read the file.
        self.socket.settimeout(900)
        key = base64.b64encode(os.urandom(16)).decode()
        self.socket.sendall((
            "GET /qlcplusWS HTTP/1.1\r\nHost: localhost\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode())
        assert b" 101 " in self.socket.recv(4096)

    def send(self, message):
        data, mask = message.encode(), os.urandom(4)
        self.socket.sendall(
            bytes([0x81, 0x80 | len(data)]) + mask
            + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def ask(self, message):
        self.send(message)
        self.socket.settimeout(5)
        return self.socket.recv(65536).decode("utf-8", "replace")


def main(workspace, function, seconds, target, *program):
    home = os.environ["HOME"]
    patched = os.path.join(home, "patched.qxw")
    patch_outputs(workspace, patched)
    node = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    node.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4_000_000)
    node.bind((NODE, 6454))
    node.settimeout(0.5)
    frames = []
    with open(os.path.join(home, "qlcplus.log"), "w") as log:
        process = subprocess.Popen(
            [*program, "--web", "--nowm", "--open", patched],
            stdout=log, stderr=subprocess.STDOUT)
        try:
            remote = Remote(process)
            kind = remote.ask(f"QLC+API|getFunctionType|{function}")
            assert kind.endswith("|Show"), kind
            start = time.monotonic()
            remote.send(f"QLC+API|setFunctionStatus|{function}|1")
            while time.monotonic() - start < float(seconds):
                try:
                    data, _ = node.recvfrom(2048)
                except socket.timeout:
                    continue
                if data[:8] == b"Art-Net\0" and data[8:10] == b"\x00\x50":
                    at = round((time.monotonic() - start) * 1000, 1)
                    universe = data[14] | data[15] << 8
                    frames.append((at, universe, data[18:].hex()))
            assert process.poll() is None, "QLC+ ended while playing"
        finally:
            process.kill()
            process.wait()
    with open(target, "w") as f:
        json.dump(frames, f)


if __name__ == "__main__":
    main(*sys.argv[1:])
