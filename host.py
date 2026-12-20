"""Host mode: runs on the PC whose screen you want to control (your 2nd PC).

Design goals:
  * Light when nobody's connected - while no viewer is attached the host just
                       blocks on accept(): essentially zero CPU/RAM. Set it to
                       run at Windows startup and it quietly waits for you.
  * Full speed while connected    - streams up to TARGET_FPS (default 60) with
                       TCP_NODELAY so there's no buffering lag. A pixel-identical
                       frame is skipped (nothing to show) but we re-check every
                       1/FPS s, so motion resumes with no catch-up delay.
  * No GPU                        - plain CPU JPEG via Pillow.

Only one viewer connects at a time (it's your own two PCs on a LAN).
"""
import io
import json
import socket
import threading
import time
import traceback

import mss
from PIL import Image
from pynput.mouse import Button, Controller as MouseController
from pynput.keyboard import Controller as KeyboardController, Key, KeyCode

from protocol import send_msg, recv_msg, HELLO, FRAME, INPUT, CONFIG, HEARTBEAT, CHAT

PORT = 50505

# Defaults — the viewer can override these live via a CONFIG message.
TARGET_FPS = 60      # max frames/sec while a viewer is connected
QUALITY = 60         # JPEG quality 1..95
SCALE = 1.0          # 1.0 = native resolution; lower = smaller/faster frames

# Map incoming key names to pynput special keys (printable chars pass through).
_SPECIAL = {
    "enter": Key.enter, "return": Key.enter, "backspace": Key.backspace,
    "tab": Key.tab, "space": Key.space, "esc": Key.esc, "escape": Key.esc,
    "shift": Key.shift, "shift_r": Key.shift_r, "ctrl": Key.ctrl,
    "ctrl_r": Key.ctrl_r, "alt": Key.alt, "alt_r": Key.alt_gr, "cmd": Key.cmd,
    "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
    "home": Key.home, "end": Key.end, "page_up": Key.page_up,
    "page_down": Key.page_down, "delete": Key.delete, "insert": Key.insert,
    "caps_lock": Key.caps_lock, "f1": Key.f1, "f2": Key.f2, "f3": Key.f3,
    "f4": Key.f4, "f5": Key.f5, "f6": Key.f6, "f7": Key.f7, "f8": Key.f8,
    "f9": Key.f9, "f10": Key.f10, "f11": Key.f11, "f12": Key.f12,
}


class Host:
    def __init__(self, log=print):
        self.log = log
        self.fps = TARGET_FPS
        self.quality = QUALITY
        self.scale = SCALE
        self._srv = None
        self._running = False
        self._conn = None
        self._mouse = MouseController()
        self._kbd = KeyboardController()
        self.on_status = lambda text: None                    # GUI hook (text)
        self.on_connected = lambda connected, addr="": None   # GUI hook (bool)
        self.on_draw = lambda ev: None                        # GUI hook (draw event)
        self.on_chat = lambda text: None                      # GUI hook (chat text)

    # ---- lifecycle --------------------------------------------------------
    def start(self):
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("0.0.0.0", PORT))
        self._srv.listen(1)
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        self.log(f"Host listening on port {PORT}")
        self.on_status("Waiting for your other PC to connect…")

    def stop(self):
        self._running = False
        try:
            if self._conn:
                self._conn.close()
        except OSError:
            pass
        try:
            if self._srv:
                self._srv.close()
        except OSError:
            pass
        self.on_status("Stopped.")

    # ---- networking -------------------------------------------------------
    def _accept_loop(self):
        while self._running:
            try:
                conn, addr = self._srv.accept()
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            self._conn = conn
            self.log(f"Viewer connected from {addr[0]}")
            self.on_status(f"Connected: {addr[0]} is viewing this PC")
            self.on_connected(True, addr[0])
            try:
                self._serve(conn)
            except (ConnectionError, OSError) as e:
                self.log(f"Viewer disconnected ({e})")
            except Exception:
                self.log("serve crashed:\n" + traceback.format_exc())
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
                self._conn = None
                self.on_connected(False)
                if self._running:
                    self.on_status("Waiting for your other PC to connect…")

    def _serve(self, conn):
        # Input events arrive on their own thread so they stay responsive
        # even between video frames.
        threading.Thread(target=self._input_loop, args=(conn,), daemon=True).start()
        self._stream_loop(conn)

    # ---- video ------------------------------------------------------------
    def _stream_loop(self, conn):
        try:
            sct = mss.mss()
        except Exception:
            # Can't init screen capture at all — keep the connection alive
            # (heartbeats) so the viewer doesn't reconnect-loop, and log why.
            self.log("capture init failed:\n" + traceback.format_exc())
            while self._running and self._conn is conn:
                send_msg(conn, HEARTBEAT)   # OSError here ends the session
                time.sleep(2.0)
            return
        try:
            mon = sct.monitors[1]  # primary monitor
            send_msg(conn, HELLO, json.dumps({"w": mon["width"], "h": mon["height"]}))
            last_raw = None
            last_send = time.perf_counter()
            cap_errs = 0
            while self._running and self._conn is conn:
                t0 = time.perf_counter()
                # --- capture (a glitch here must NOT drop the connection) ---
                try:
                    shot = sct.grab(mon)
                    raw = shot.rgb
                    cap_errs = 0
                except Exception as e:
                    cap_errs += 1
                    if cap_errs <= 3 or cap_errs % 30 == 0:
                        self.log(f"capture error ({cap_errs}): {e!r}")
                    send_msg(conn, HEARTBEAT)   # socket error ends session; capture error doesn't
                    time.sleep(0.3)
                    continue

                if raw == last_raw:
                    if t0 - last_send > 2.0:
                        send_msg(conn, HEARTBEAT)
                        last_send = t0
                    budget = 1.0 / self.fps
                    spent = time.perf_counter() - t0
                    if spent < budget:
                        time.sleep(budget - spent)
                    continue
                last_raw = raw

                # --- encode (a glitch here must NOT drop the connection) ---
                try:
                    img = Image.frombytes("RGB", shot.size, raw)
                    if self.scale != 1.0:
                        img = img.resize(
                            (max(1, int(img.width * self.scale)),
                             max(1, int(img.height * self.scale))),
                            Image.BILINEAR,
                        )
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=self.quality)
                    data = buf.getvalue()
                except Exception as e:
                    self.log(f"encode error: {e!r}")
                    time.sleep(0.2)
                    continue

                send_msg(conn, FRAME, data)   # socket errors propagate (viewer gone)
                last_send = time.perf_counter()

                budget = 1.0 / self.fps
                spent = time.perf_counter() - t0
                if spent < budget:
                    time.sleep(budget - spent)
        finally:
            try:
                sct.close()
            except Exception:
                pass

    # ---- input ------------------------------------------------------------
    def _input_loop(self, conn):
        while self._running and self._conn is conn:
            mtype, payload = recv_msg(conn)
            if mtype == CONFIG:
                self._apply_config(payload)
            elif mtype == INPUT:
                try:
                    self._apply_input(json.loads(payload))
                except Exception as e:  # never let one bad event kill the loop
                    self.log(f"input error: {e}")
            elif mtype == CHAT:
                try:
                    self.on_chat(json.loads(payload).get("text", ""))
                except Exception as e:
                    self.log(f"chat error: {e}")

    def send_chat(self, text):
        conn = self._conn
        if conn is None:
            return
        try:
            send_msg(conn, CHAT, json.dumps({"text": text}))
        except OSError:
            pass

    def _apply_config(self, payload):
        cfg = json.loads(payload)
        self.fps = int(cfg.get("fps", self.fps))
        self.quality = int(cfg.get("quality", self.quality))
        self.scale = float(cfg.get("scale", self.scale))
        self.log(f"config: fps={self.fps} quality={self.quality} scale={self.scale}")

    def _apply_input(self, ev):
        kind = ev.get("t")
        if kind is not None and kind.startswith("draw"):
            self.on_draw(ev)
            return
        if kind == "move":
            self._mouse.position = (ev["x"], ev["y"])
        elif kind == "move_rel":
            # relative movement for Game mode (captured pointer / FPS games)
            self._mouse.move(int(ev.get("dx", 0)), int(ev.get("dy", 0)))
        elif kind == "btn":
            # press/release at the current position (no absolute move)
            btn = {"left": Button.left, "right": Button.right,
                   "middle": Button.middle}.get(ev.get("b", "left"), Button.left)
            if ev.get("down"):
                self._mouse.press(btn)
            else:
                self._mouse.release(btn)
        elif kind == "click":
            self._mouse.position = (ev["x"], ev["y"])
            btn = {"left": Button.left, "right": Button.right,
                   "middle": Button.middle}.get(ev.get("b", "left"), Button.left)
            if ev.get("down"):
                self._mouse.press(btn)
            else:
                self._mouse.release(btn)
        elif kind == "scroll":
            self._mouse.scroll(ev.get("dx", 0), ev.get("dy", 0))
        elif kind == "key":
            key = self._resolve_key(ev["k"])
            if key is None:
                return
            if ev.get("down"):
                self._kbd.press(key)
            else:
                self._kbd.release(key)

    @staticmethod
    def _resolve_key(name):
        if name in _SPECIAL:
            return _SPECIAL[name]
        if len(name) == 1:
            return KeyCode.from_char(name)
        return None


if __name__ == "__main__":
    h = Host()
    h.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        h.stop()
