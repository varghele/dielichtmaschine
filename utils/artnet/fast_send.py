# utils/artnet/fast_send.py
"""A UDP send that keeps Python's turn.

``socket.sendto`` lets go of the interpreter lock for every packet. A busy
thread (the window) then keeps it for up to 5 ms each time, so one frame of
20 universes could take 150 ms (docs/profiling-plan.md, finding 3). Here the
same system call is made without letting go; it only copies the packet into
the socket's buffer, some microseconds.

``keep_turn(sock)``, for a socket with a timeout (the system call must never
wait while nothing else can run), returns ``send(packet, address) -> bool`` or None where
this is not possible. False means: not sent, use ``sock.sendto``, which also
raises the proper error.
"""
import ctypes
import socket
import struct
import sys

_ADDRESS = struct.Struct("=H2s4s8x")            # sockaddr_in


def _system_call():
    """The sendto of the system, or None."""
    if sys.platform.startswith("linux"):
        call, handle, size = (ctypes.PyDLL(None).sendto, ctypes.c_int,
                              ctypes.c_size_t)
        call.restype, length = ctypes.c_ssize_t, ctypes.c_uint32
    elif sys.platform == "win32":
        call, handle, size = (ctypes.PyDLL("ws2_32").sendto,
                              ctypes.c_size_t, ctypes.c_int)
        call.restype, length = ctypes.c_int, ctypes.c_int
    else:
        return None
    call.argtypes = (handle, ctypes.c_void_p, size, ctypes.c_int,
                     ctypes.c_char_p, length)
    return call


def keep_turn(sock):
    try:
        call = _system_call()
        handle = sock.fileno()
        if call is None or not isinstance(handle, int):
            return None
    except (AttributeError, OSError):
        return None
    known = {}      # (ip, port): sockaddr_in, None: not four numbers

    def send(packet: bytearray, address) -> bool:
        if address not in known:
            ip, port = address
            try:
                known[address] = _ADDRESS.pack(
                    socket.AF_INET, port.to_bytes(2, "big"),
                    socket.inet_pton(socket.AF_INET, ip))
            except OSError:
                known[address] = None
        where = known[address]
        if where is None:
            return False
        start = (ctypes.c_char * len(packet)).from_buffer(packet)
        return call(handle, start, len(packet), 0, where,
                    len(where)) == len(packet)

    return send
