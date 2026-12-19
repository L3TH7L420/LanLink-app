"""File-transfer server — runs on the Host PC alongside the screen stream, on
its own port so transfers and video never fight for the same socket.

Protocol (length-prefixed messages from protocol.py):
  REQ  (viewer -> host)  JSON {"op":"list"|"get"|"put", ...}
  META (host -> viewer)  JSON result / file header
  DATA (either way)       raw bytes chunk
  END  (either way)       end of a file stream
  ERR  (host -> viewer)   JSON {"error": "..."}

Note: this exposes the host's filesystem to the LAN with no password — it's
built for your own two PCs on your own network.
"""
import json
import os
import socket
import string
import threading

from protocol import send_msg, recv_msg

FILE_PORT = 50506
REQ, META, DATA, END, ERR = 0x10, 0x11, 0x12, 0x13, 0x14
CHUNK = 256 * 1024


class FileServer:
    def __init__(self, log=print):
        self.log = log
        self._srv = None
        self._running = False

    def start(self):
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("0.0.0.0", FILE_PORT))
        self._srv.listen(2)
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        self.log(f"File server on port {FILE_PORT}")

    def stop(self):
        self._running = False
        try:
            if self._srv:
                self._srv.close()
        except OSError:
            pass

    def _accept_loop(self):
        while self._running:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        try:
            mtype, payload = recv_msg(conn)
            if mtype != REQ:
                return
            req = json.loads(payload)
            op = req.get("op")
            if op == "list":
                self._list(conn, req.get("path", ""))
            elif op == "get":
                self._get(conn, req["path"])
            elif op == "put":
                self._put(conn, req)
            elif op == "thumb":
                self._thumb(conn, req["path"])
        except (ConnectionError, OSError, ValueError, KeyError) as e:
            try:
                send_msg(conn, ERR, json.dumps({"error": str(e)}))
            except OSError:
                pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _list(self, conn, path):
        # Empty path -> list the drive letters (top level).
        if not path:
            drives = [f"{d}:\\" for d in string.ascii_uppercase
                      if os.path.exists(f"{d}:\\")]
            send_msg(conn, META, json.dumps(
                {"path": "", "drives": drives, "entries": []}))
            return
        entries = []
        for name in sorted(os.listdir(path), key=str.lower):
            full = os.path.join(path, name)
            try:
                is_dir = os.path.isdir(full)
                size = 0 if is_dir else os.path.getsize(full)
            except OSError:
                continue
            entries.append({"name": name, "dir": is_dir, "size": size})
        # folders first, then files
        entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        send_msg(conn, META, json.dumps({"path": path, "entries": entries}))

    def _get(self, conn, path):
        size = os.path.getsize(path)
        send_msg(conn, META, json.dumps(
            {"name": os.path.basename(path), "size": size}))
        with open(path, "rb") as f:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                send_msg(conn, DATA, chunk)
        send_msg(conn, END, b"")

    def _thumb(self, conn, path):
        # Small JPEG thumbnail for an image file (viewer shows it in the list).
        try:
            from PIL import Image
            im = Image.open(path)
            im.thumbnail((96, 96))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=70)
            send_msg(conn, META, json.dumps({"ok": True}))
            send_msg(conn, DATA, buf.getvalue())
            send_msg(conn, END, b"")
        except Exception as e:
            send_msg(conn, ERR, json.dumps({"error": str(e)}))

    def _put(self, conn, req):
        dest = os.path.join(req["path"], req["name"])
        with open(dest, "wb") as f:
            while True:
                mtype, payload = recv_msg(conn)
                if mtype == DATA:
                    f.write(payload)
                elif mtype == END:
                    break
                else:
                    break
        send_msg(conn, META, json.dumps({"ok": True, "saved": dest}))


if __name__ == "__main__":
    fs = FileServer()
    fs.start()
    import time
    while True:
        time.sleep(1)
