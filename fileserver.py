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
import io
import json
import os
import socket
import stat
import string
import threading
import time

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
            self.log(f"request: {op} {req.get('path', '')}".rstrip())
            if op == "list":
                self._list(conn, req.get("path", ""))
            elif op == "get":
                self._get(conn, req["path"])
            elif op == "put":
                self._put(conn, req)
            elif op == "thumb":
                self._thumb(conn, req["path"])
            elif op == "proc_list":
                self._proc_list(conn)
            elif op == "proc_kill":
                self._proc_kill(conn, req.get("pid"))
            else:
                send_msg(conn, ERR, json.dumps(
                    {"error": f"This PC's BiggieConnect is too old for '{op}' "
                              f"\u2014 update it."}))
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
                st = os.lstat(full)
                attrs = getattr(st, "st_file_attributes", 0)
                # Skip hidden+system entries: these are the legacy junctions
                # ("My Documents", "My Music", ...) that deny access and used to
                # blow up navigation. Ordinary hidden files are still shown.
                if (attrs & stat.FILE_ATTRIBUTE_HIDDEN
                        and attrs & stat.FILE_ATTRIBUTE_SYSTEM):
                    continue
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

    def _proc_list(self, conn):
        try:
            import psutil
        except Exception:
            send_msg(conn, ERR, json.dumps({"error": "psutil not available"}))
            return
        # Prime CPU counters, briefly sample, then read (process_iter caches the
        # Process objects between calls so cpu_percent is meaningful).
        for p in psutil.process_iter():
            try:
                p.cpu_percent(None)
            except Exception:
                pass
        time.sleep(0.12)
        ncpu = psutil.cpu_count() or 1
        procs = []
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                info = p.info
                cpu = p.cpu_percent(None) / ncpu
                mem = info["memory_info"].rss / 1048576 if info.get("memory_info") else 0
                procs.append({"pid": info["pid"], "name": info.get("name") or "?",
                              "cpu": round(cpu, 1), "mem": round(mem, 1)})
            except Exception:
                continue
        procs.sort(key=lambda x: -x["mem"])
        send_msg(conn, META, json.dumps({"procs": procs[:500]}))

    def _proc_kill(self, conn, pid):
        try:
            import psutil
            p = psutil.Process(int(pid))
            p.terminate()
            try:
                p.wait(timeout=2)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            send_msg(conn, META, json.dumps({"ok": True}))
        except Exception as e:
            send_msg(conn, ERR, json.dumps({"error": str(e)}))

    def _put(self, conn, req):
        dest = os.path.join(req["path"], req["name"])
        # Try to open the destination FIRST and report any problem (e.g. a
        # protected folder like Program Files) cleanly, before the viewer
        # streams the whole file and hits a confusing connection reset.
        try:
            f = open(dest, "wb")
        except OSError as e:
            self.log(f"put rejected: {e}")
            send_msg(conn, ERR, json.dumps({"error": str(e)}))
            return
        send_msg(conn, META, json.dumps({"ready": True}))
        with f:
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
