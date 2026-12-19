"""ClientApp: the control panel on YOUR PC. Opens connected to the chosen host,
stays open with Screen / Files / Chat tabs, and a Disconnect/Connect toggle.

Screen tab has a small toolbar: Draw (3 colors + Clear) and Game mode.
Chat tab lets you type with your own keyboard; the host sees a pop-up.
"""
import tkinter as tk

from viewer import StreamPanel
from filebrowser import FilePanel
import config

BG = "#16161a"
FG = "#f0f0f3"
ACCENT = "#50a0ff"
OFF = "#2a2a33"

COLORS = [("Red", "#ff3b30"), ("Green", "#34c759"), ("Blue", "#0a84ff")]


class ClientApp:
    def __init__(self, root, host, on_home=None):
        self.root = root
        self.host_ip = host["ip"]
        self.host_name = host.get("name", host["ip"])
        self.on_home = on_home
        self.streaming = False
        self.settings = config.load()
        self.game_hotkey = self.settings.get("game_hotkey", "F10")
        self._capturing = False

        root.title(f"LanLink \u2014 {self.host_name}")
        root.geometry("1180x780")
        root.minsize(920, 620)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._close)

        # ---- header -------------------------------------------------------
        header = tk.Frame(root, bg=BG)
        header.pack(fill=tk.X, padx=12, pady=(10, 4))
        if on_home:
            tk.Button(header, text="\u2630 Menu", command=self._to_menu,
                      relief="flat", bg=OFF, fg="white", bd=0,
                      padx=10, pady=4, cursor="hand2").pack(side=tk.LEFT, padx=(0, 10))
        self.dot = tk.Label(header, text="\u25cf", fg="#e0a24a", bg=BG,
                            font=("Segoe UI", 13))
        self.dot.pack(side=tk.LEFT)
        tk.Label(header, text=self.host_name, fg=FG, bg=BG,
                 font=("Segoe UI Semibold", 14)).pack(side=tk.LEFT, padx=(6, 12))
        self.statusvar = tk.StringVar(value="Connecting\u2026")
        tk.Label(header, textvariable=self.statusvar, fg="#9a9aa6", bg=BG,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT)
        self.fpsvar = tk.StringVar(value="")
        tk.Label(header, textvariable=self.fpsvar, fg="#6b6b76", bg=BG,
                 font=("Segoe UI", 10)).pack(side=tk.RIGHT)
        self.toggle = tk.Button(header, text="Disconnect", command=self._toggle,
                                relief="flat", bg=OFF, fg="white", bd=0,
                                padx=16, pady=6, cursor="hand2")
        self.toggle.pack(side=tk.RIGHT, padx=10)

        # ---- tab bar ------------------------------------------------------
        tabbar = tk.Frame(root, bg=BG)
        tabbar.pack(fill=tk.X, padx=12)
        self._tabs = {}

        body = tk.Frame(root, bg=BG)
        body.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
        self.header, self.tabbar, self.body = header, tabbar, body
        self.screen_frame = tk.Frame(body, bg="black")
        self.files_frame = tk.Frame(body, bg=BG)
        self.chat_frame = tk.Frame(body, bg=BG)
        self.settings_frame = tk.Frame(body, bg=BG)
        for f in (self.screen_frame, self.files_frame, self.chat_frame,
                  self.settings_frame):
            f.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._mk_tab(tabbar, "Screen", self.screen_frame)
        self._mk_tab(tabbar, "Files", self.files_frame)
        self._mk_tab(tabbar, "Chat", self.chat_frame)
        self._mk_tab(tabbar, "Settings", self.settings_frame)

        # ---- screen toolbar + panel --------------------------------------
        self._build_screen_toolbar(self.screen_frame)
        self.stream = StreamPanel(
            self.screen_frame, self.host_ip,
            on_status=lambda t: self.root.after(0, self.statusvar.set, t),
            on_fps=self._set_fps,
            on_state=self._set_state,
            on_chat=lambda t: self.root.after(0, self._chat_in, t))

        self.stream.set_game_hotkey(self.game_hotkey)
        self.files = FilePanel(self.files_frame, self.host_ip)
        self._build_chat(self.chat_frame)
        self._build_settings(self.settings_frame)

        # Global hotkey (works whatever tab/focus): toggle Game mode.
        self.root.bind_all("<KeyPress>", self._global_key)

        self._show(self.screen_frame)
        self.streaming = True
        self.stream.start()

    # ---- tabs -------------------------------------------------------------
    def _mk_tab(self, bar, name, frame):
        b = tk.Button(bar, text=name, command=lambda: self._show(frame),
                      relief="flat", bg=BG, fg="#7a7a85", bd=0,
                      padx=18, pady=8, cursor="hand2",
                      font=("Segoe UI Semibold", 10))
        b.pack(side=tk.LEFT)
        self._tabs[frame] = b

    def _show(self, frame):
        frame.tkraise()
        for f, b in self._tabs.items():
            b.configure(fg="white" if f is frame else "#7a7a85")

    # ---- screen toolbar ---------------------------------------------------
    def _build_screen_toolbar(self, parent):
        bar = tk.Frame(parent, bg="#101014")
        bar.pack(side=tk.TOP, fill=tk.X)
        self.draw_btn = tk.Button(bar, text="\u270e Draw", command=self._toggle_draw,
                                  relief="flat", bg=OFF, fg="white", bd=0,
                                  padx=12, pady=5, cursor="hand2")
        self.draw_btn.pack(side=tk.LEFT, padx=(8, 4), pady=6)
        self._swatches = []
        for _, hexcol in COLORS:
            sw = tk.Button(bar, bg=hexcol, width=2, relief="flat", bd=2,
                           highlightthickness=2, highlightbackground="#101014",
                           cursor="hand2",
                           command=lambda c=hexcol: self._pick_color(c))
            sw.pack(side=tk.LEFT, padx=2, pady=6)
            self._swatches.append((hexcol, sw))
        tk.Button(bar, text="Clear", command=self._clear_draw, relief="flat",
                  bg=OFF, fg="white", bd=0, padx=10, pady=5,
                  cursor="hand2").pack(side=tk.LEFT, padx=(6, 10), pady=6)

        self.lock_btn = tk.Button(bar, text="\U0001f513 Control",
                                  command=self._toggle_lock, relief="flat",
                                  bg=OFF, fg="white", bd=0, padx=12, pady=5,
                                  cursor="hand2")
        self.lock_btn.pack(side=tk.LEFT, padx=4, pady=6)

        self.game_btn = tk.Button(bar, text="\U0001f3ae Game mode",
                                  command=self._toggle_game, relief="flat",
                                  bg=OFF, fg="white", bd=0, padx=12, pady=5,
                                  cursor="hand2")
        self.game_btn.pack(side=tk.RIGHT, padx=8, pady=6)
        self.fs_btn = tk.Button(bar, text="\u26f6 Fullscreen",
                                command=self._toggle_fullscreen, relief="flat",
                                bg=OFF, fg="white", bd=0, padx=12, pady=5,
                                cursor="hand2")
        self.fs_btn.pack(side=tk.RIGHT, padx=4, pady=6)
        self._hint = tk.Label(bar, text="", bg="#101014", fg="#6b6b76",
                              font=("Segoe UI", 9))
        self._hint.pack(side=tk.RIGHT, padx=6)
        self._mark_color(COLORS[0][1])

    def _toggle_draw(self):
        on = not self.stream.draw_mode
        self.stream.set_draw_mode(on)
        self.draw_btn.configure(bg=ACCENT if on else OFF)
        self.game_btn.configure(bg=OFF)
        self._hint.configure(text="Drawing on their screen" if on else "")

    def _pick_color(self, hexcol):
        self.stream.set_draw_color(hexcol)
        self._mark_color(hexcol)
        if not self.stream.draw_mode:     # picking a color turns drawing on
            self._toggle_draw()

    def _mark_color(self, hexcol):
        for c, sw in self._swatches:
            sw.configure(highlightbackground="white" if c == hexcol else "#101014")

    def _clear_draw(self):
        self.stream.clear_drawing()

    def _toggle_lock(self):
        locked = not self.stream.control_locked
        self.stream.set_control_lock(locked)
        if locked:
            self.lock_btn.configure(text="\U0001f512 Locked", bg=ACCENT)
            self._hint.configure(
                text="Control locked \u2014 your mouse won't move theirs "
                     "(you can still draw)")
        else:
            self.lock_btn.configure(text="\U0001f513 Control", bg=OFF)
            self._hint.configure(text="")

    def _toggle_fullscreen(self):
        if getattr(self, "_fs", False):
            self._exit_fullscreen()
            return
        self._fs = True
        self._show(self.screen_frame)
        self.header.pack_forget()
        self.tabbar.pack_forget()
        self.root.attributes("-fullscreen", True)
        self.root.bind("<Escape>", lambda e: self._exit_fullscreen())
        self.fs_btn.configure(bg=ACCENT, text="\u26f6 Exit")

    def _exit_fullscreen(self):
        self._fs = False
        self.root.attributes("-fullscreen", False)
        self.root.unbind("<Escape>")
        self.header.pack(fill=tk.X, padx=12, pady=(10, 4), before=self.body)
        self.tabbar.pack(fill=tk.X, padx=12, before=self.body)
        self.fs_btn.configure(bg=OFF, text="\u26f6 Fullscreen")

    def _toggle_game(self):
        on = not self.stream.game_mode
        self.stream.set_game_mode(on)
        self.game_btn.configure(bg=ACCENT if on else OFF)
        if on:
            self.draw_btn.configure(bg=OFF)
        self._hint.configure(
            text=f"Game mode ON \u2014 press {self.game_hotkey} to release"
            if on else "")

    # ---- hotkey -----------------------------------------------------------
    def _global_key(self, e):
        if self._capturing:
            self._finish_rebind(e.keysym)
            return
        if e.keysym == self.game_hotkey:
            self._toggle_game()

    def _start_rebind(self):
        self._capturing = True
        self.hotkey_btn.configure(text="Press a key\u2026  (Esc cancels)", bg=ACCENT)

    def _finish_rebind(self, keysym):
        self._capturing = False
        if keysym != "Escape":              # Esc = cancel, never binds
            self.game_hotkey = keysym
            self.settings["game_hotkey"] = keysym
            config.save(self.settings)
            self.stream.set_game_hotkey(keysym)
        self.hotkey_var.set(self.game_hotkey)
        self.hotkey_btn.configure(text="Change", bg=OFF)

    def _build_settings(self, parent):
        tk.Label(parent, text="Settings", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 14)).pack(anchor="w", pady=(6, 12))
        row = tk.Frame(parent, bg=BG)
        row.pack(fill=tk.X, pady=4)
        tk.Label(row, text="Game-mode hotkey:", bg=BG, fg="#c8c8d0",
                 font=("Segoe UI", 11)).pack(side=tk.LEFT)
        self.hotkey_var = tk.StringVar(value=self.game_hotkey)
        tk.Label(row, textvariable=self.hotkey_var, bg="#1e1e26", fg=ACCENT,
                 font=("Consolas", 12), padx=12, pady=4).pack(side=tk.LEFT, padx=10)
        self.hotkey_btn = tk.Button(row, text="Change", command=self._start_rebind,
                                    relief="flat", bg=OFF, fg="white", bd=0,
                                    padx=14, pady=5, cursor="hand2")
        self.hotkey_btn.pack(side=tk.LEFT)
        tk.Label(parent,
                 text="Click Change, then press the key you want. Esc cancels, "
                      "so you're never stuck mid-bind.",
                 bg=BG, fg="#6b6b76", font=("Segoe UI", 9),
                 wraplength=520, justify="left").pack(anchor="w", pady=(10, 0))

    # ---- chat -------------------------------------------------------------
    def _build_chat(self, parent):
        self.chat_log = tk.Text(parent, bg="#1e1e26", fg=FG, bd=0, wrap="word",
                                font=("Segoe UI", 10), state="disabled",
                                padx=10, pady=8)
        self.chat_log.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        row = tk.Frame(parent, bg=BG)
        row.pack(fill=tk.X)
        self.chat_entry = tk.Entry(row, bg="#1e1e26", fg=FG, insertbackground=FG,
                                   relief="flat", font=("Segoe UI", 11))
        self.chat_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6)
        self.chat_entry.bind("<Return>", lambda e: self._chat_send())
        tk.Button(row, text="Send", command=self._chat_send, relief="flat",
                  bg=ACCENT, fg="white", bd=0, padx=16, cursor="hand2").pack(
                      side=tk.LEFT, padx=(6, 0))

    def _chat_append(self, who, text):
        self.chat_log.configure(state="normal")
        self.chat_log.insert("end", f"{who}: {text}\n")
        self.chat_log.configure(state="disabled")
        self.chat_log.see("end")

    def _chat_send(self):
        text = self.chat_entry.get().strip()
        if not text:
            return
        self.stream.send_chat(text)
        self._chat_append("Me", text)
        self.chat_entry.delete(0, tk.END)

    def _chat_in(self, text):
        self._chat_append(self.host_name, text)

    # ---- toggle / state ---------------------------------------------------
    def _toggle(self):
        if self.streaming:
            self.stream.stop()
            self.streaming = False
            self.toggle.configure(text="Connect")
        else:
            self.streaming = True
            self.toggle.configure(text="Disconnect")
            self.stream.start()

    def _set_fps(self, n):
        self.root.after(0, self.fpsvar.set, f"{n} fps" if self.streaming else "")

    def _set_state(self, connected):
        self.root.after(
            0, lambda: self.dot.configure(fg="#3ec46d" if connected else "#e0574a"))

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
