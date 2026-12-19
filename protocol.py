"""Tiny length-prefixed message framing shared by Host and Viewer.

Every message on the wire is:  1 byte type | 4 byte big-endian length | payload
Keeps the socket protocol dead simple and robust against partial reads.
"""
import struct

# Message types
HELLO = 0x00      # host -> viewer : JSON {"w": screen_w, "h": screen_h}
FRAME = 0x01      # host -> viewer : JPEG bytes
INPUT = 0x02      # viewer -> host : JSON input event
CONFIG = 0x03     # viewer -> host : JSON {"fps":..,"quality":..,"scale":..}
HEARTBEAT = 0x04  # host -> viewer : empty; keeps an idle connection alive
CHAT = 0x05       # either way : JSON {"text": "..."}

_HEADER = struct.Struct(">BI")


def send_msg(sock, mtype, payload=b""):
    """Send one framed message. payload may be bytes or str."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    sock.sendall(_HEADER.pack(mtype, len(payload)) + payload)


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("socket closed")
        buf.extend(chunk)
    return bytes(buf)


def recv_msg(sock):
    """Receive one framed message. Returns (mtype, payload_bytes)."""
    mtype, length = _HEADER.unpack(_recv_exact(sock, 5))
    payload = _recv_exact(sock, length) if length else b""
    return mtype, payload
