"""ClientApp: the control panel on YOUR PC — "Workspace" layout.

Left sidebar (Home / Files / Settings + device card), a top status bar,
and a Home workspace where the live screen is one contained panel beside a
stats card and placeholder tiles (System info, Clipboard sync) with room to grow.
Fullscreen expands the screen; the Disconnect toggle stops/starts the session.
"""
import tkinter as tk

from viewer import StreamPanel
from filebrowser import FilePanel
from procpanel import ProcessPanel
import config
import updater
import blog

BG = "#14141b"
SIDE = "#0f0f15"
CARD = "#181821"
FG = "#f2f2f6"
MUT = "#9aa0ad"
DIM = "#636370"
LINE = "#282833"
ACCENT = "#5b8cff"
OFF = "#20202b"

COLORS = [("Red", "#ff3b30"), ("Orange", "#ff9500"), ("Yellow", "#ffd60a"),
          ("Green", "#34c759"), ("Blue", "#0a84ff"), ("White", "#ffffff")]
SIZES = [("S", 4), ("M", 8), ("L", 16)]


class ClientApp:
    def __init__(self, root, host, on_home=None):
        self.root = root
        self.host_ip = host["ip"]
        self.host_name = host.get("name", host["ip"])
        self.on_home = on_home
        self.streaming = False
        self._screen_connected = False
        self.settings = config.load()
        self.game_hotkey = self.settings.get("game_hotkey", "F10")
        self._capturing = False
        self._fs = False

        root.title(f"BiggieConnect \u2014 {self.host_name}")
        root.geometry("1200x780")
        root.minsize(960, 620)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._close)

        # ---- sidebar ------------------------------------------------------
        self.sidebar = tk.Frame(root, bg=SIDE, width=156)
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self.sidebar.pack_propagate(False)
        brand = tk.Frame(self.sidebar, bg=SIDE)
        brand.pack(fill=tk.X, padx=12, pady=(14, 12))
        tk.Label(brand, text="L", bg=ACCENT, fg="white", font=("Segoe UI", 13, "bold"),
                 width=2).pack(side=tk.LEFT)
        tk.Label(brand, text="BiggieConnect", bg=SIDE, fg=FG,
                 font=("Segoe UI Semibold", 12)).pack(side=tk.LEFT, padx=8)

        self._navbtns = {}
        self.mainwrap = tk.Frame(root, bg=BG)       # created early for refs
        # (packed after sidebar below)

        # ---- main ---------------------------------------------------------
        self.mainwrap.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.top = tk.Frame(self.mainwrap, bg=BG)
        self.top.pack(side=tk.TOP, fill=tk.X)
        self.dot = tk.Label(self.top, text="\u25cf", fg="#e0a24a", bg=BG,
                            font=("Segoe UI", 12))
        self.dot.pack(side=tk.LEFT, padx=(16, 6), pady=12)
        tk.Label(self.top, text=self.host_name, bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 13)).pack(side=tk.LEFT)
        self.statusvar = tk.StringVar(value="Connecting\u2026")
        tk.Label(self.top, textvariable=self.statusvar, bg=BG, fg=DIM,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=8)
        self.toggle = tk.Button(self.top, text="Disconnect", command=self._toggle,
                                relief="flat", bg=OFF, fg="white", bd=0,
                                padx=14, pady=6, cursor="hand2")
        self.toggle.pack(side=tk.RIGHT, padx=14)
        self.fpsvar = tk.StringVar(value="")
        tk.Label(self.top, textvariable=self.fpsvar, bg=BG, fg=DIM,
                 font=("Consolas", 10)).pack(side=tk.RIGHT, padx=6)

        self.content = tk.Frame(self.mainwrap, bg=BG)
        self.content.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # stacked views
        self.home_frame = tk.Frame(self.content, bg=BG)
        self.files_frame = tk.Frame(self.content, bg=BG)
        self.proc_frame = tk.Frame(self.content, bg=BG)
        self.settings_frame = tk.Frame(self.content, bg=BG)
        for f in (self.home_frame, self.files_frame, self.proc_frame,
                  self.settings_frame):
            f.place(relx=0, rely=0, relwidth=1, relheight=1)

        # nav (after frames exist so commands can reference them)
        for label, frame in (("\u25a6  Home", self.home_frame),
                             ("\U0001f4c1  Files", self.files_frame),
                             ("\u2630  Processes", self.proc_frame),
                             ("\u2699  Settings", self.settings_frame)):
            b = tk.Button(self.sidebar, text=label, anchor="w",
                          command=lambda fr=frame: self._show(fr),
                          relief="flat", bg=SIDE, fg=MUT, bd=0,
                          padx=14, pady=9, cursor="hand2",
                          font=("Segoe UI", 11), activebackground="#17171f",
                          activeforeground="white")
            b.pack(fill=tk.X, padx=8, pady=1)
            self._navbtns[frame] = b

        spacer = tk.Frame(self.sidebar, bg=SIDE)
        spacer.pack(fill=tk.BOTH, expand=True)
        dev = tk.Frame(self.sidebar, bg="#13131a", highlightbackground=LINE,
                       highlightthickness=1)
        dev.pack(fill=tk.X, padx=10, pady=(0, 8))
        drow = tk.Frame(dev, bg="#13131a")
        drow.pack(fill=tk.X, padx=8, pady=(8, 2))
        tk.Label(drow, text="\u25cf", fg="#36d07a", bg="#13131a",
                 font=("Segoe UI", 9)).pack(side=tk.LEFT)
        tk.Label(drow, text=self.host_name, fg=FG, bg="#13131a",
                 font=("Segoe UI Semibold", 10)).pack(side=tk.LEFT, padx=5)
        tk.Label(dev, text=self.host_ip, fg=DIM, bg="#13131a",
                 font=("Consolas", 9)).pack(anchor="w", padx=10, pady=(0, 8))
        if on_home:
            tk.Button(self.sidebar, text="\u21c4  Switch PC", anchor="w",
                      command=self._to_menu, relief="flat", bg=SIDE, fg=DIM,
                      bd=0, padx=14, pady=8, cursor="hand2",
                      font=("Segoe UI", 10)).pack(fill=tk.X, padx=8, pady=(0, 2))
        tk.Label(self.sidebar, text=f"v{updater.VERSION}", bg=SIDE, fg=DIM,
                 font=("Consolas", 9)).pack(anchor="w", padx=14, pady=(0, 8))

        # ---- build the views ---------------------------------------------
        self._build_home(self.home_frame)
        self._popout_bar(self.files_frame, "Files")
        self.files = FilePanel(self.files_frame, self.host_ip)
        self._popout_bar(self.proc_frame, "Processes")
        self.proc = ProcessPanel(self.proc_frame, self.host_ip)
        self._build_settings(self.settings_frame)

        self.stream.set_game_hotkey(self.game_hotkey)
        self.root.bind_all("<KeyPress>", self._global_key)

        # Draw-lock is on by default; reflect that in the toolbar.
        self._apply_lock_ui(self.stream.control_locked)

        # Everything starts disconnected — the user presses Connect per tab.
        self._show(self.home_frame)
        self.streaming = False
        self._refresh_toggle()

    # ---- home workspace ---------------------------------------------------
    def _build_home(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        # left: screen card (expands)
        self.screen_card = tk.Frame(row, bg=CARD, highlightbackground=LINE,
                                    highlightthickness=1)
        self.screen_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        hdr = tk.Frame(self.screen_card, bg=CARD)
        hdr.pack(fill=tk.X, padx=12, pady=(10, 6))
        tk.Label(hdr, text="LIVE SCREEN", bg=CARD, fg=DIM,
                 font=("Segoe UI Semibold", 9)).pack(side=tk.LEFT)
        self.fs_btn = tk.Button(hdr, text="\u26f6 Fullscreen",
                                command=self._toggle_fullscreen, relief="flat",
                                bg=OFF, fg="white", bd=0, padx=10, pady=4,
                                cursor="hand2", font=("Segoe UI", 9))
        self.fs_btn.pack(side=tk.RIGHT)

        screen_body = tk.Frame(self.screen_card, bg="black")
        screen_body.pack(fill=tk.BOTH, expand=True, padx=12)
        self.stream = StreamPanel(
            screen_body, self.host_ip,
            on_status=lambda t: self.root.after(0, self.statusvar.set, t),
            on_fps=self._set_fps,
            on_state=self._set_state)

        self._build_toolbar(self.screen_card)

        # right column: stats + placeholders
        self.rightcol = tk.Frame(row, bg=BG, width=230)
        self.rightcol.pack(side=tk.LEFT, fill=tk.Y, padx=(12, 0))
        self.rightcol.pack_propagate(False)

        stats = self._card(self.rightcol, "CONNECTION")
        self.stat_fps = self._stat(stats, "Frame rate", "\u2014 fps")
        self.stat_res = self._stat(stats, "Resolution", "\u2014")
        self.stat_mode = self._stat(stats, "Input", "Control")

        sysc = self._card(self.rightcol, "SYSTEM INFO", dashed=True)
        tk.Label(sysc, text="CPU / RAM / disk of the\nremote PC \u2014 coming soon",
                 bg=CARD, fg=DIM, font=("Segoe UI", 9), justify="left").pack(
                     anchor="w")
        clip = self._card(self.rightcol, "CLIPBOARD SYNC", dashed=True)
        tk.Label(clip, text="Copy here, paste there \u2014\ncoming soon",
                 bg=CARD, fg=DIM, font=("Segoe UI", 9), justify="left").pack(
                     anchor="w")

    def _card(self, parent, title, dashed=False):
        c = tk.Frame(parent, bg=CARD, highlightbackground=("#34343f" if dashed
                     else LINE), highlightthickness=1)
        c.pack(fill=tk.X, pady=(0, 10))
        tk.Label(c, text=title, bg=CARD, fg=DIM,
                 font=("Segoe UI Semibold", 9)).pack(anchor="w", padx=12, pady=(10, 6))
        inner = tk.Frame(c, bg=CARD)
        inner.pack(fill=tk.X, padx=12, pady=(0, 10))
        return inner

    def _stat(self, parent, k, v):
        r = tk.Frame(parent, bg=CARD)
        r.pack(fill=tk.X, pady=3)
        tk.Label(r, text=k, bg=CARD, fg=DIM, font=("Segoe UI", 11)).pack(side=tk.LEFT)
        var = tk.StringVar(value=v)
        tk.Label(r, textvariable=var, bg=CARD, fg=FG,
                 font=("Segoe UI Semibold", 12)).pack(side=tk.RIGHT)
        return var

    # ---- screen toolbar ---------------------------------------------------
    def _build_toolbar(self, parent):
        bar = tk.Frame(parent, bg="#101017")
        bar.pack(fill=tk.X, padx=12, pady=10)
        self.lock_btn = self._tbtn(bar, "\U0001f513 Control", self._toggle_lock)
        self._swatches = []
        for _, hexcol in COLORS:
            sw = tk.Button(bar, bg=hexcol, width=2, relief="flat", bd=2,
                           highlightthickness=2, highlightbackground="#101017",
                           cursor="hand2", command=lambda c=hexcol: self._pick_color(c))
            sw.pack(side=tk.LEFT, padx=2, pady=6)
            self._swatches.append((hexcol, sw))
        self._size_btns = {}
        for lbl, w in SIZES:
            b = tk.Button(bar, text=lbl, command=lambda ww=w: self._set_size(ww),
                          relief="flat", bg=OFF, fg="white", bd=0, padx=9, pady=5,
                          cursor="hand2", font=("Segoe UI", 10))
            b.pack(side=tk.LEFT, padx=1, pady=6)
            self._size_btns[w] = b
        self._tbtn(bar, "\u21b6 Undo", self._undo)
        self._tbtn(bar, "Clear", self._clear_draw)
        self.game_btn = self._tbtn(bar, "\U0001f3ae Game", self._toggle_game,
                                   side=tk.RIGHT)
        self._hint = tk.Label(bar, text="", bg="#101017", fg=DIM,
                              font=("Segoe UI", 9))
        self._hint.pack(side=tk.RIGHT, padx=8)
        self._mark_color(COLORS[0][1])
        self._set_size(8)

    def _tbtn(self, bar, text, cmd, side=tk.LEFT):
        b = tk.Button(bar, text=text, command=cmd, relief="flat", bg=OFF,
                      fg="white", bd=0, padx=11, pady=5, cursor="hand2",
                      font=("Segoe UI", 10))
        b.pack(side=side, padx=4, pady=6)
        return b

    def _toggle_lock(self):
        locked = not self.stream.control_locked
        self.stream.set_control_lock(locked)
        if locked:
            self.game_btn.configure(bg=OFF)
        self._apply_lock_ui(locked)

    def _apply_lock_ui(self, locked):
        self.lock_btn.configure(
            text="\U0001f512 Draw (locked)" if locked else "\U0001f513 Control",
            bg=ACCENT if locked else OFF)
        self.stat_mode.set("Draw" if locked else "Control")
        self._hint.configure(
            text="Locked \u2014 drag to draw (pick a colour). Unlock to control."
            if locked else "")

    def _pick_color(self, hexcol):
        self.stream.set_draw_color(hexcol)
        self._mark_color(hexcol)

    def _mark_color(self, hexcol):
        for c, sw in self._swatches:
            sw.configure(highlightbackground="white" if c == hexcol else "#101017")

    def _set_size(self, w):
        self.stream.set_brush(w)
        for ww, b in self._size_btns.items():
            b.configure(bg=ACCENT if ww == w else OFF)

    def _undo(self):
        self.stream.undo()

    def _clear_draw(self):
        self.stream.clear_drawing()

    def _toggle_game(self):
        on = not self.stream.game_mode
        self.stream.set_game_mode(on)
        self.game_btn.configure(bg=ACCENT if on else OFF)
        if on:
            self.lock_btn.configure(text="\U0001f513 Control", bg=OFF)
        self.stat_mode.set("Game" if on else "Control")
        self._hint.configure(
            text=f"Game mode ON \u2014 press {self.game_hotkey} to release" if on else "")

    # ---- fullscreen -------------------------------------------------------
    def _toggle_fullscreen(self):
        if self._fs:
            self._exit_fullscreen()
            return
        self._fs = True
        self._show(self.home_frame)
        self.sidebar.pack_forget()
        self.top.pack_forget()
        self.rightcol.pack_forget()
        self.root.attributes("-fullscreen", True)
        self.root.bind("<Escape>", lambda e: self._exit_fullscreen())
        self.fs_btn.configure(bg=ACCENT, text="\u26f6 Exit")

    def _exit_fullscreen(self):
        self._fs = False
        self.root.attributes("-fullscreen", False)
        self.root.unbind("<Escape>")
        self.sidebar.pack(side=tk.LEFT, fill=tk.Y, before=self.mainwrap)
        self.top.pack(side=tk.TOP, fill=tk.X, before=self.content)
        self.rightcol.pack(side=tk.LEFT, fill=tk.Y, padx=(12, 0))
        self.fs_btn.configure(bg=OFF, text="\u26f6 Fullscreen")

    # ---- pop-out windows --------------------------------------------------
    def _popout_bar(self, parent, kind):
        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill=tk.X, padx=12, pady=(8, 0))
        tk.Button(bar, text="\u21f1 Pop out", command=lambda: self._popout(kind),
                  relief="flat", bg=OFF, fg="white", bd=0, padx=10, pady=3,
                  cursor="hand2", font=("Segoe UI", 9)).pack(side=tk.RIGHT)

    def _popout(self, kind):
        win = tk.Toplevel(self.root)
        win.title(f"BiggieConnect \u2014 {kind} ({self.host_name})")
        win.geometry("760x560")
        win.minsize(520, 400)
        win.configure(bg=BG)
        holder = tk.Frame(win, bg=BG)
        holder.pack(fill=tk.BOTH, expand=True)
        # A pop-out is opened on purpose, so connect it straight away.
        panel = FilePanel(holder, self.host_ip) if kind == "Files" \
            else ProcessPanel(holder, self.host_ip)
        panel.connect()

    # ---- nav --------------------------------------------------------------
    def _show(self, frame):
        frame.tkraise()
        self._active = frame
        for f, b in self._navbtns.items():
            b.configure(fg="white" if f is frame else MUT,
                        bg="#20202b" if f is frame else SIDE)
        self._refresh_toggle()

    def _tab_state(self):
        """(is_connected, connect_fn, disconnect_fn) for the current tab, or
        None if the current tab has no connection to toggle (Settings)."""
        f = getattr(self, "_active", self.home_frame)
        if f is self.files_frame:
            return (self.files.connected, self.files.connect, self.files.disconnect)
        if f is self.proc_frame:
            return (self.proc.connected, self.proc.connect, self.proc.disconnect)
        if f is self.settings_frame:
            return None
        # Home / screen
        return (self.streaming, self._screen_start, self._screen_stop)

    def _refresh_toggle(self):
        st = self._tab_state()
        if st is None:
            self.toggle.pack_forget()
            return
        connected = st[0]
        # Button is an ACTION, not a status light: neutral colour in both states
        # so it can't be misread as "green = connected". State is shown by the dot.
        self.toggle.configure(text="Disconnect" if connected else "Connect", bg=OFF)
        self.toggle.pack(side=tk.RIGHT, padx=14)
        # Dot + status word reflect THIS tab's connection.
        f = getattr(self, "_active", self.home_frame)
        if f is self.files_frame or f is self.proc_frame:
            self.dot.configure(fg="#3ec46d" if connected else "#e0574a")
            self.statusvar.set("Connected" if connected else "Disconnected")
        else:  # Home / screen: follow the live stream state
            self.dot.configure(
                fg="#3ec46d" if self._screen_connected else "#e0574a")

    def _screen_start(self):
        self.streaming = True
        self.stream.start()

    def _screen_stop(self):
        self.stream.stop()
        self.streaming = False

    # ---- settings + hotkey ------------------------------------------------
    def _build_settings(self, parent):
        tk.Label(parent, text="Settings", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 14)).pack(anchor="w", padx=14, pady=(12, 12))
        rowf = tk.Frame(parent, bg=BG)
        rowf.pack(fill=tk.X, padx=14, pady=4)
        tk.Label(rowf, text="Game-mode hotkey:", bg=BG, fg="#c8c8d0",
                 font=("Segoe UI", 11)).pack(side=tk.LEFT)
        self.hotkey_var = tk.StringVar(value=self.game_hotkey)
        tk.Label(rowf, textvariable=self.hotkey_var, bg=CARD, fg=ACCENT,
                 font=("Consolas", 12), padx=12, pady=4).pack(side=tk.LEFT, padx=10)
        self.hotkey_btn = tk.Button(rowf, text="Change", command=self._start_rebind,
                                    relief="flat", bg=OFF, fg="white", bd=0,
                                    padx=14, pady=5, cursor="hand2")
        self.hotkey_btn.pack(side=tk.LEFT)
        tk.Label(parent, text="Click Change, then press the key you want. Esc cancels, "
                 "so you're never stuck mid-bind.", bg=BG, fg=DIM,
                 font=("Segoe UI", 9), wraplength=540, justify="left").pack(
                     anchor="w", padx=14, pady=(10, 20))

        tk.Label(parent, text="Performance", bg=BG, fg="#c8c8d0",
                 font=("Segoe UI", 11)).pack(anchor="w", padx=14, pady=(4, 2))
        prow = tk.Frame(parent, bg=BG)
        prow.pack(fill=tk.X, padx=14, pady=(0, 6))
        tk.Label(prow, text="Max FPS:", bg=BG, fg=DIM,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT)
        self._fps_btns = {}
        for f in (30, 60, 90):
            b = tk.Button(prow, text=str(f), command=lambda ff=f: self._set_fps_opt(ff),
                          relief="flat", bg=OFF, fg="white", bd=0, padx=11, pady=4,
                          cursor="hand2", font=("Segoe UI", 10))
            b.pack(side=tk.LEFT, padx=2)
            self._fps_btns[f] = b
        qrow = tk.Frame(parent, bg=BG)
        qrow.pack(fill=tk.X, padx=14, pady=(0, 16))
        tk.Label(qrow, text="Quality:", bg=BG, fg=DIM,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT)
        self._q_map = {"Smooth": (45, 0.85), "Balanced": (65, 1.0), "Sharp": (85, 1.0)}
        self._q_btns = {}
        for name in self._q_map:
            b = tk.Button(qrow, text=name, command=lambda nn=name: self._set_quality(nn),
                          relief="flat", bg=OFF, fg="white", bd=0, padx=11, pady=4,
                          cursor="hand2", font=("Segoe UI", 10))
            b.pack(side=tk.LEFT, padx=2)
            self._q_btns[name] = b
        self._fps_btns[60].configure(bg=ACCENT)
        self._q_btns["Balanced"].configure(bg=ACCENT)

        tk.Label(parent, text=f"Updates \u2014 you're on v{updater.VERSION}", bg=BG,
                 fg="#c8c8d0", font=("Segoe UI", 11)).pack(anchor="w", padx=14)
        urow = tk.Frame(parent, bg=BG)
        urow.pack(fill=tk.X, padx=14, pady=(6, 0))
        tk.Button(urow, text="Check for updates", command=self._check_updates,
                  relief="flat", bg=OFF, fg="white", bd=0, padx=14, pady=5,
                  cursor="hand2").pack(side=tk.LEFT)
        self.update_var = tk.StringVar(value="")
        tk.Label(urow, textvariable=self.update_var, bg=BG, fg=DIM,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=10)

        tk.Label(parent, text="Diagnostics", bg=BG, fg="#c8c8d0",
                 font=("Segoe UI", 11)).pack(anchor="w", padx=14, pady=(16, 2))
        tk.Button(parent, text="Open log folder", command=blog.open_log,
                  relief="flat", bg=OFF, fg="white", bd=0, padx=14, pady=5,
                  cursor="hand2").pack(anchor="w", padx=14)
        tk.Label(parent, text="Errors are written to a log here \u2014 open it and "
                 "paste the text if something goes wrong.", bg=BG, fg=DIM,
                 font=("Segoe UI", 9), wraplength=540, justify="left").pack(
                     anchor="w", padx=14, pady=(4, 0))

    def _check_updates(self):
        self.update_var.set("Checking\u2026")
        updater.check_now(lambda s: self.root.after(0, self.update_var.set, s))

    def _set_fps_opt(self, f):
        self.stream.set_stream_config(fps=f)
        for ff, b in self._fps_btns.items():
            b.configure(bg=ACCENT if ff == f else OFF)

    def _set_quality(self, name):
        q, sc = self._q_map[name]
        self.stream.set_stream_config(quality=q, scale=sc)
        for nn, b in self._q_btns.items():
            b.configure(bg=ACCENT if nn == name else OFF)

    def _global_key(self, e):
        if self._capturing:
            self._finish_rebind(e.keysym)
            return
        if e.keysym == self.game_hotkey:
            self._toggle_game()

    def _start_rebind(self):
        self._capturing = True
        self.hotkey_btn.configure(text="Press a key\u2026 (Esc cancels)", bg=ACCENT)

    def _finish_rebind(self, keysym):
        self._capturing = False
        if keysym != "Escape":
            self.game_hotkey = keysym
            self.settings["game_hotkey"] = keysym
            config.save(self.settings)
            self.stream.set_game_hotkey(keysym)
        self.hotkey_var.set(self.game_hotkey)
        self.hotkey_btn.configure(text="Change", bg=OFF)

    # ---- state ------------------------------------------------------------
    def _toggle(self):
        st = self._tab_state()
        if st is None:
            return
        connected, connect_fn, disconnect_fn = st
        if connected:
            disconnect_fn()
        else:
            connect_fn()
        self._refresh_toggle()

    def _set_fps(self, n):
        self.root.after(0, self._apply_fps, n)

    def _apply_fps(self, n):
        self.fpsvar.set(f"{n} fps" if self.streaming else "")
        try:
            self.stat_fps.set(f"{n} fps")
            self.stat_res.set(f"{self.stream.remote_w}\u00d7{self.stream.remote_h}")
        except Exception:
            pass

    def _set_state(self, connected):
        # Remember the screen's real state, but only paint the dot from it while
        # the Home/screen tab is the one on show (Files/Processes drive it instead).
        self._screen_connected = connected

        def apply():
            if getattr(self, "_active", self.home_frame) is self.home_frame:
                self.dot.configure(fg="#3ec46d" if connected else "#e0574a")
        self.root.after(0, apply)

    # ---- shutdown ---------------------------------------------------------
    def shutdown(self):
        try:
            self.root.unbind_all("<KeyPress>")
        except Exception:
            pass
        try:
            self.stream.stop()
        except Exception:
            pass

    def _to_menu(self):
        self.shutdown()
        if self.on_home:
            self.on_home()

    def _close(self):
        self.shutdown()
        self.root.destroy()
