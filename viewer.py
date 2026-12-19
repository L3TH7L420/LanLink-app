"""StreamPanel: the live screen + mouse/keyboard control, rendered into a parent
frame (a tab in the dashboard) rather than its own window.

Key behaviours:
  * start() / stop() toggle the session.
  * While started it auto-reconnects silently on any blip, so the only thing
    that actually ends a session is the user pressing Disconnect (stop()).
  * Ignores HEARTBEAT messages — they just keep an idle socket alive.
Callbacks (all called on the Tk thread via the dashboard) report status/fps/state.
"""
import io
import json
import socket
import threading
import time
import tkinter as tk

from PIL import Image, ImageTk

from protocol import send_msg, recv_msg, HELLO, FRAME, INPUT, HEARTBEAT, CHAT

TK_KEYMAP = {
    "Return": "enter", "BackSpace": "backspace", "Tab": "tab", "space": "space",
    "Escape": "esc", "Shift_L": "shift", "Shift_R": "shift_r",
    "Control_L": "ctrl", "Control_R": "ctrl_r", "Alt_L": "alt", "Alt_R": "alt_r",
    "Super_L": "cmd", "Up": "up", "Down": "down", "Left": "left", "Right": "right",
    "Home": "home", "End": "end", "Prior": "page_up", "Next": "page_down",
    "Delete": "delete", "Insert": "insert", "Caps_Lock": "caps_lock",
    **{f"F{i}": f"f{i}" for i in range(1, 13)},
}


class StreamPanel:
    def __init__(self, parent, host_ip, port=50505,
                 on_status=None, on_fps=None, on_state=None, on_chat=None):
        self.parent = parent
        self.host_ip = host_ip
        self.port = port
        self.on_status = on_status or (lambda s: None)
        self.on_fps = on_fps or (lambda n: None)
        self.on_state = on_state or (lambda c: None)
        self.on_chat = on_chat or (lambda text: None)

        self.sock = None
        self.running = False
        self._user_stop = False
        self.remote_w, self.remote_h = 1920, 1080
        self._latest = None
        self._lock = threading.Lock()
        self._map = (0, 0, 1, 1)
        self._frames = 0

        # feature modes
        self.draw_mode = False
        self.draw_color = "#ff3b30"
        self._drawing = False
        self.game_mode = False
        self._warping = False
        self.game_hotkey = "F10"      # keysym; the dashboard keeps this in sync
        self.control_locked = False   # when True, hovering/clicking/typing is NOT
        #                               sent to the host — but drawing still works

        self.label = tk.Label(parent, bg="black", fg="#6b6b76",
                              text="Stream off", font=("Segoe UI", 14),
                              cursor="arrow")
        self.label.pack(fill=tk.BOTH, expand=True)
        self._bind_input()

    # ---- lifecycle --------------------------------------------------------
    def start(self):
        if self.running:
            return
        self._user_stop = False
        self.running = True
        self.label.configure(text="")
        threading.Thread(target=self._run, daemon=True).start()
        self._render()
        self._tick_fps()

    def stop(self):
        self._user_stop = True
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None
        with self._lock:
            self._latest = None
        self.on_state(False)
        self.on_status("Disconnected")
        self.on_fps(0)
        try:
            self.label.configure(image="", text="Stream off",
                                 fg="#6b6b76", font=("Segoe UI", 14))
            self.label.image = None
        except tk.TclError:
            pass

    # ---- connection (with auto-reconnect) --------------------------------
    def _run(self):
        while self.running and not self._user_stop:
            try:
                self.on_status("Connecting\u2026")
                self.on_state(False)
                self.sock = socket.create_connection(
                    (self.host_ip, self.port), timeout=5)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                self.on_status(f"Connected \u2014 {self.host_ip}")
                self.on_state(True)
                self._recv_loop()
            except OSError:
                pass
            if self._user_stop or not self.running:
                break
            # Unexpected drop — keep trying quietly until it's back.
            self.on_state(False)
            self.on_status("Reconnecting\u2026")
            with self._lock:
                self._latest = None
            time.sleep(2.0)

    def _recv_loop(self):
        while self.running and not self._user_stop:
            mtype, payload = recv_msg(self.sock)
            if mtype == FRAME:
                img = Image.open(io.BytesIO(payload))
                img.load()
                with self._lock:
                    self._latest = img
                self._frames += 1
            elif mtype == HELLO:
                info = json.loads(payload)
                self.remote_w = int(info["w"])
                self.remote_h = int(info["h"])
            elif mtype == CHAT:
                try:
                    self.on_chat(json.loads(payload).get("text", ""))
                except ValueError:
                    pass
            elif mtype == HEARTBEAT:
                pass

    # ---- rendering --------------------------------------------------------
    def _render(self):
        if not self.running:
            return
        with self._lock:
            img = self._latest
        if img is not None:
            ww = max(1, self.label.winfo_width())
            wh = max(1, self.label.winfo_height())
            scale = min(ww / img.width, wh / img.height)
            dw, dh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
            disp = img.resize((dw, dh), Image.BILINEAR)
            photo = ImageTk.PhotoImage(disp)
            self.label.configure(image=photo)
            self.label.image = photo
            self._map = ((ww - dw) // 2, (wh - dh) // 2, dw, dh)
        try:
            self.label.after(8, self._render)
        except tk.TclError:
            pass

    def _tick_fps(self):
        if not self.running:
            return
        self.on_fps(self._frames)
        self._frames = 0
        try:
            self.label.after(1000, self._tick_fps)
        except tk.TclError:
            pass

    # ---- input forwarding -------------------------------------------------
    def _bind_input(self):
        L = self.label
        L.bind("<Motion>", self._on_move)
        L.bind("<ButtonPress-1>", lambda e: self._on_click(e, "left", True))
        L.bind("<ButtonRelease-1>", lambda e: self._on_click(e, "left", False))
        L.bind("<ButtonPress-3>", lambda e: self._on_click(e, "right", True))
        L.bind("<ButtonRelease-3>", lambda e: self._on_click(e, "right", False))
        L.bind("<ButtonPress-2>", lambda e: self._on_click(e, "middle", True))
        L.bind("<ButtonRelease-2>", lambda e: self._on_click(e, "middle", False))
        L.bind("<MouseWheel>", lambda e: self._scroll(0, 1 if e.delta > 0 else -1))
        L.bind("<Button-4>", lambda e: self._scroll(0, 1))
        L.bind("<Button-5>", lambda e: self._scroll(0, -1))
        L.bind("<KeyPress>", lambda e: self._on_key(e, True))
        L.bind("<KeyRelease>", lambda e: self._on_key(e, False))

    def _to_remote(self, x, y):
        ox, oy, dw, dh = self._map
        fx = min(1.0, max(0.0, (x - ox) / dw))
        fy = min(1.0, max(0.0, (y - oy) / dh))
        return int(fx * self.remote_w), int(fy * self.remote_h)

    def _send(self, ev):
        s = self.sock
        if not self.running or s is None:
            return
        try:
            send_msg(s, INPUT, json.dumps(ev))
        except OSError:
            pass

    def _on_move(self, e):
        if self.draw_mode:
            if self._drawing:
                rx, ry = self._to_remote(e.x, e.y)
                self._send({"t": "draw_move", "x": rx, "y": ry})
            return
        if self.control_locked:
            return
        if self.game_mode:
            if self._warping:            # ignore the synthetic warp event
                self._warping = False
                return
            cx = self.label.winfo_width() // 2
            cy = self.label.winfo_height() // 2
            dx, dy = e.x - cx, e.y - cy
            if dx or dy:
                _, _, dw, dh = self._map
                sx = self.remote_w / dw if dw else 1.0
                sy = self.remote_h / dh if dh else 1.0
                self._send({"t": "move_rel", "dx": int(dx * sx), "dy": int(dy * sy)})
                self._warping = True
                try:
                    self.label.event_generate("<Motion>", warp=True, x=cx, y=cy)
                except tk.TclError:
                    self._warping = False
            return
        rx, ry = self._to_remote(e.x, e.y)
        self._send({"t": "move", "x": rx, "y": ry})

    def _on_click(self, e, button, down):
        self.label.focus_set()
        if self.draw_mode:
            if button != "left":
                return
            if down:
                self._drawing = True
                rx, ry = self._to_remote(e.x, e.y)
                self._send({"t": "draw_down", "x": rx, "y": ry, "color": self.draw_color})
            else:
                self._drawing = False
                self._send({"t": "draw_up"})
            return
        if self.control_locked:
            return
        if self.game_mode:
            self._send({"t": "btn", "b": button, "down": down})
            return
        rx, ry = self._to_remote(e.x, e.y)
        self._send({"t": "click", "x": rx, "y": ry, "b": button, "down": down})

    def _scroll(self, dx, dy):
        if self.control_locked:
            return
        self._send({"t": "scroll", "dx": dx, "dy": dy})

    def _on_key(self, e, down):
        if e.keysym == self.game_hotkey:
            return   # reserved for the Game-mode toggle; don't forward it
        if self.control_locked:
            return   # locked: don't send keystrokes to the host
        name = TK_KEYMAP.get(e.keysym)
        if name is None:
            if e.char and len(e.char) == 1 and e.char.isprintable():
                name = e.char
            elif len(e.keysym) == 1:
                name = e.keysym
            else:
                return
        self._send({"t": "key", "k": name, "down": down})

    # ---- feature controls -------------------------------------------------
    def set_draw_mode(self, on):
        self.draw_mode = bool(on)
        self._drawing = False
        if self.draw_mode and self.game_mode:
            self.set_game_mode(False)
        self._send({"t": "draw_mode", "on": self.draw_mode})
        try:
            self.label.configure(cursor="pencil" if self.draw_mode else "arrow")
        except tk.TclError:
            pass

    def set_draw_color(self, color):
        self.draw_color = color

    def set_game_hotkey(self, keysym):
        self.game_hotkey = keysym

    def set_control_lock(self, on):
        self.control_locked = bool(on)

    def clear_drawing(self):
        self._send({"t": "draw_clear"})

    def set_game_mode(self, on):
        self.game_mode = bool(on)
        if self.game_mode and self.draw_mode:
            self.set_draw_mode(False)
        try:
            self.label.configure(cursor="none" if self.game_mode else "arrow")
        except tk.TclError:
            pass
        if self.game_mode:
            self.label.focus_set()

    def send_chat(self, text):
        s = self.sock
        if s is None:
            return
        try:
            send_msg(s, CHAT, json.dumps({"text": text}))
        except OSError:
            pass
