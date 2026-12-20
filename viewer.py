"""StreamPanel: the live screen + control + annotation layer, on a Canvas so
strokes render locally (instant) over the video and also mirror to the host's
overlay. Locked = draw (paint palette), unlocked = control, game = relative.
"""
import io
import json
import socket
import threading
import time
import tkinter as tk

from PIL import Image, ImageTk

from protocol import send_msg, recv_msg, HELLO, FRAME, INPUT, HEARTBEAT, CONFIG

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
                 on_status=None, on_fps=None, on_state=None):
        self.host_ip = host_ip
        self.port = port
        self.on_status = on_status or (lambda s: None)
        self.on_fps = on_fps or (lambda n: None)
        self.on_state = on_state or (lambda c: None)

        self.sock = None
        self.running = False
        self._user_stop = False
        self.remote_w, self.remote_h = 1920, 1080
        self._latest = None
        self._lock = threading.Lock()
        self._map = (0, 0, 1, 1)      # ox, oy, dispw, disph
        self._frames = 0
        self._photo = None

        # modes
        self.game_mode = False
        self._warping = False
        self.game_hotkey = "F10"
        self.control_locked = True   # start in draw-lock (drawing) mode by default

        # paint model (strokes stored in remote-screen coords)
        self.draw_color = "#ff3b30"
        self.brush = 7
        self._strokes = []            # [{"sid","color","width","pts":[(rx,ry)]}]
        self._cur = None
        self._sid = 0
        self._cfg = None              # pending {"fps","quality","scale"} for host

        self.canvas = tk.Canvas(parent, bg="black", highlightthickness=0, bd=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self._placeholder = self.canvas.create_text(
            10, 10, anchor="nw", fill="#6b6b76", font=("Segoe UI", 13),
            text="Stream off")
        self._bind_input()

    # ---- lifecycle --------------------------------------------------------
    def start(self):
        if self.running:
            return
        self._user_stop = False
        self.running = True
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
            self.canvas.delete("all")
            self.canvas.create_text(10, 10, anchor="nw", fill="#6b6b76",
                                    font=("Segoe UI", 13), text="Stream off")
        except tk.TclError:
            pass

    # ---- connection -------------------------------------------------------
    def _run(self):
        while self.running and not self._user_stop:
            try:
                self.on_status("Connecting\u2026")
                self.on_state(False)
                self.sock = socket.create_connection((self.host_ip, self.port), timeout=5)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                self.on_status(f"Connected \u2014 {self.host_ip}")
                self.on_state(True)
                if self._cfg:
                    self._send_config()
                # sync the current draw/control mode to the host on every connect
                self._send({"t": "draw_mode", "on": self.control_locked})
                self._recv_loop()
            except Exception:
                pass          # any hiccup -> fall through and retry, never die
            if self._user_stop or not self.running:
                break
            self.on_state(False)
            self.on_status("Reconnecting\u2026")
            with self._lock:
                self._latest = None
            time.sleep(1.0)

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
            elif mtype == HEARTBEAT:
                pass

    # ---- rendering --------------------------------------------------------
    def _render(self):
        if not self.running:
            return
        with self._lock:
            img = self._latest
        c = self.canvas
        try:
            c.delete("all")
            if img is not None:
                ww = max(1, c.winfo_width())
                wh = max(1, c.winfo_height())
                scale = min(ww / img.width, wh / img.height)
                dw, dh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
                ox, oy = (ww - dw) // 2, (wh - dh) // 2
                disp = img.resize((dw, dh), Image.BILINEAR)
                self._photo = ImageTk.PhotoImage(disp)
                c.create_image(ox, oy, anchor="nw", image=self._photo)
                self._map = (ox, oy, dw, dh)
            self._draw_strokes(c)
            c.after(8, self._render)
        except tk.TclError:
            pass

    def _draw_strokes(self, c):
        ox, oy, dw, dh = self._map
        sx, sy = dw / self.remote_w, dh / self.remote_h
        strokes = self._strokes + ([self._cur] if self._cur else [])
        for st in strokes:
            pts = st["pts"]
            w = max(1, st["width"] * sx)
            col = st["color"]
            if len(pts) == 1:
                x, y = ox + pts[0][0] * sx, oy + pts[0][1] * sy
                r = w / 2
                c.create_oval(x - r, y - r, x + r, y + r, fill=col, outline=col)
            else:
                coords = []
                for rx, ry in pts:
                    coords += [ox + rx * sx, oy + ry * sy]
                c.create_line(*coords, fill=col, width=w, capstyle="round",
                              joinstyle="round", smooth=True)

    def _tick_fps(self):
        if not self.running:
            return
        self.on_fps(self._frames)
        self._frames = 0
        try:
            self.canvas.after(1000, self._tick_fps)
        except tk.TclError:
            pass

    # ---- input ------------------------------------------------------------
    def _bind_input(self):
        c = self.canvas
        c.bind("<Motion>", self._on_move)
        c.bind("<ButtonPress-1>", lambda e: self._on_click(e, "left", True))
        c.bind("<ButtonRelease-1>", lambda e: self._on_click(e, "left", False))
        c.bind("<ButtonPress-3>", lambda e: self._on_click(e, "right", True))
        c.bind("<ButtonRelease-3>", lambda e: self._on_click(e, "right", False))
        c.bind("<ButtonPress-2>", lambda e: self._on_click(e, "middle", True))
        c.bind("<ButtonRelease-2>", lambda e: self._on_click(e, "middle", False))
        c.bind("<MouseWheel>", lambda e: self._scroll(0, 1 if e.delta > 0 else -1))
        c.bind("<Button-4>", lambda e: self._scroll(0, 1))
        c.bind("<Button-5>", lambda e: self._scroll(0, -1))
        c.bind("<KeyPress>", lambda e: self._on_key(e, True))
        c.bind("<KeyRelease>", lambda e: self._on_key(e, False))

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
        if self.control_locked:
            if self._cur is not None:
                rx, ry = self._to_remote(e.x, e.y)
                self._cur["pts"].append((rx, ry))
                self._send({"t": "draw_move", "x": rx, "y": ry, "sid": self._cur["sid"]})
            return
        if self.game_mode:
            if self._warping:
                self._warping = False
                return
            cx = self.canvas.winfo_width() // 2
            cy = self.canvas.winfo_height() // 2
            dx, dy = e.x - cx, e.y - cy
            if dx or dy:
                _, _, dw, dh = self._map
                sx = self.remote_w / dw if dw else 1.0
                sy = self.remote_h / dh if dh else 1.0
                self._send({"t": "move_rel", "dx": int(dx * sx), "dy": int(dy * sy)})
                self._warping = True
                try:
                    self.canvas.event_generate("<Motion>", warp=True, x=cx, y=cy)
                except tk.TclError:
                    self._warping = False
            return
        rx, ry = self._to_remote(e.x, e.y)
        self._send({"t": "move", "x": rx, "y": ry})

    def _on_click(self, e, button, down):
        self.canvas.focus_set()
        if self.control_locked:
            if button != "left":
                return
            if down:
                self._sid += 1
                rx, ry = self._to_remote(e.x, e.y)
                self._cur = {"sid": self._sid, "color": self.draw_color,
                             "width": self.brush, "pts": [(rx, ry)]}
                self._send({"t": "draw_down", "x": rx, "y": ry,
                            "color": self.draw_color, "width": self.brush,
                            "sid": self._sid})
            elif self._cur is not None:
                self._send({"t": "draw_up", "sid": self._cur["sid"]})
                self._strokes.append(self._cur)
                self._cur = None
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
            return
        if self.control_locked:
            return
        name = TK_KEYMAP.get(e.keysym)
        if name is None:
            if e.char and len(e.char) == 1 and e.char.isprintable():
                name = e.char
            elif len(e.keysym) == 1:
                name = e.keysym
            else:
                return
        self._send({"t": "key", "k": name, "down": down})

    # ---- paint / mode controls -------------------------------------------
    def set_stream_config(self, fps=None, quality=None, scale=None):
        cfg = dict(self._cfg or {})
        if fps is not None:
            cfg["fps"] = int(fps)
        if quality is not None:
            cfg["quality"] = int(quality)
        if scale is not None:
            cfg["scale"] = float(scale)
        self._cfg = cfg
        self._send_config()

    def _send_config(self):
        s = self.sock
        if s is None or not self._cfg:
            return
        try:
            send_msg(s, CONFIG, json.dumps(self._cfg))
        except OSError:
            pass

    def set_draw_color(self, color):
        self.draw_color = color

    def set_brush(self, width):
        self.brush = int(width)

    def undo(self):
        if self._strokes:
            st = self._strokes.pop()
            self._send({"t": "draw_undo", "sid": st["sid"]})

    def clear_drawing(self):
        self._strokes = []
        self._cur = None
        self._send({"t": "draw_clear"})

    def set_game_hotkey(self, keysym):
        self.game_hotkey = keysym

    def set_control_lock(self, on):
        self.control_locked = bool(on)
        self._cur = None
        if self.control_locked and self.game_mode:
            self.set_game_mode(False)
        self._send({"t": "draw_mode", "on": self.control_locked})
        try:
            self.canvas.configure(cursor="pencil" if self.control_locked else "arrow")
        except tk.TclError:
            pass

    def set_game_mode(self, on):
        self.game_mode = bool(on)
        if self.game_mode and self.control_locked:
            self.set_control_lock(False)
        try:
            self.canvas.configure(cursor="none" if self.game_mode else "arrow")
        except tk.TclError:
            pass
        if self.game_mode:
            self.canvas.focus_set()
