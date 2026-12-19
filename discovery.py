"""Zero-config LAN discovery so you never type an IP.

The Host runs a Responder that listens for a UDP broadcast and replies with its
name + IP. The Viewer calls discover() which broadcasts and collects the
replies, so hosts show up as clickable buttons.
"""
import json
import socket
import threading

DISCOVERY_PORT = 50507
MAGIC = b"LANLINK_DISCOVER_v1"


class Responder:
    """Runs on the Host: answers 'who's there?' broadcasts from viewers."""

    def __init__(self, name=None):
        self.name = name or socket.gethostname()
        self._sock = None
        self._running = False

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except (AttributeError, OSError):
            pass
        self._sock.bind(("", DISCOVERY_PORT))
        self._running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self._running = False
        try:
            if self._sock:
                self._sock.close()
        except OSError:
            pass

    def _loop(self):
        while self._running:
            try:
                data, addr = self._sock.recvfrom(1024)
            except OSError:
                break
            if data.startswith(MAGIC):
                reply = json.dumps({"name": self.name}).encode("utf-8")
                try:
                    self._sock.sendto(reply, addr)
                except OSError:
                    pass


def discover(timeout=1.2):
    """Runs on the Viewer: returns [{'name':.., 'ip':..}] for hosts on the LAN."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.settimeout(timeout)
    found = {}
    try:
        s.sendto(MAGIC, ("255.255.255.255", DISCOVERY_PORT))
    except OSError:
        pass
    try:
        while True:
            try:
                data, addr = s.recvfrom(1024)
            except socket.timeout:
                break
            except OSError:
                break
            try:
                info = json.loads(data)
            except ValueError:
                continue
            ip = addr[0]
            found[ip] = {"name": info.get("name", ip), "ip": ip}
    finally:
        s.close()
    return list(found.values())
