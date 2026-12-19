"""ClientApp: the control panel on YOUR PC. Opens connected to the chosen host,
stays open with Screen + Files tabs, and a single Disconnect/Connect toggle that
turns the stream+control on and off without closing anything.
"""
import tkinter as tk

from viewer import StreamPanel
from filebrowser import FilePanel

BG = "#16161a"
FG = "#f0f0f3"
ACCENT = "#50a0ff"


class ClientApp:
    def __init__(self, root, host, on_home=None):
        self.root = root
        self.host_ip = host["ip"]
        self.host_name = host.get("name", host["ip"])
        self.on_home = on_home
        self.streaming = False

        root.title(f"LanLink \u2014 {self.host_name}")
        root.geometry("1180x760")
        root.minsize(900, 600)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._close)

        # ---- header -------------------------------------------------------
        header = tk.Frame(root, bg=BG)
        header.pack(fill=tk.X, padx=12, pady=(10, 4))
        if on_home:
            tk.Button(header, text="\u2630 Menu", command=self._to_menu,
                      relief="flat", bg="#2a2a33", fg="white", bd=0,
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
                                relief="flat", bg="#2a2a33", fg="white", bd=0,
                                padx=16, pady=6, cursor="hand2")
        self.toggle.pack(side=tk.RIGHT, padx=10)

        # ---- tab bar ------------------------------------------------------
        tabbar = tk.Frame(root, bg=BG)
        tabbar.pack(fill=tk.X, padx=12)
        self._tabs = {}

        body = tk.Frame(root, bg=BG)
        body.pack(fill=tk.BOTH, expand=True, padx=12, pady=8)
        self.screen_frame = tk.Frame(body, bg="black")
        self.files_frame = tk.Frame(body, bg=BG)
        for f in (self.screen_frame, self.files_frame):
            f.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._mk_tab(tabbar, "Screen", self.screen_frame)
        self._mk_tab(tabbar, "Files", self.files_frame)

        # ---- panels -------------------------------------------------------
        self.stream = StreamPanel(
            self.screen_frame, self.host_ip,
            on_status=lambda t: self.root.after(0, self.statusvar.set, t),
            on_fps=self._set_fps,
            on_state=self._set_state)
        self.files = FilePanel(self.files_frame, self.host_ip)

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
