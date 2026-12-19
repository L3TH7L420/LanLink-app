"""LanLink — a tiny LAN remote-desktop between your own two PCs.

Run it and pick a mode:
  * Host   (run on your 2nd PC)  — shares this PC's screen; can auto-start on boot.
  * Viewer (run on this PC)      — connects to the 2nd PC and controls it.

Command-line (used by the startup entry):
  --host   launch straight into Host mode and start listening
  --min    start minimized to the system tray (with --host)
"""
import socket
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from host import Host, PORT
from fileserver import FileServer
from clientapp import ClientApp
import discovery
import autostart
import updater

try:
    import pystray
    from PIL import Image as PILImage, ImageDraw
    HAVE_TRAY = True
except Exception:
    HAVE_TRAY = False

ACCENT = "#50a0ff"
BG = "#16161a"
FG = "#f0f0f3"


def get_lan_ip():
    """Best-effort local LAN IP (the address the other PC should dial)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _tray_image():
    img = PILImage.new("RGB", (64, 64), (22, 22, 26))
    d = ImageDraw.Draw(img)
    d.ellipse((14, 14, 50, 50), outline=(80, 160, 255), width=6)
    return img


class App:
    def __init__(self, root):
        self.root = root
        self.host = None
        self.fileserver = None
        self.responder = None
        self.tray = None
        self._connect_mode = "control"
        self.status = tk.StringVar(value="")
        root.title("LanLink")
        root.configure(bg=BG)
        root.geometry("460x420")
        root.minsize(420, 380)
        root.protocol("WM_DELETE_WINDOW", self._on_close_root)
        self._home()

    def _on_close_root(self):
        # While hosting, the X button hides to the tray so it keeps running
        # 24/7 in the background. Quit is only from the tray menu / Stop.
        if self.host is not None:
            self._to_tray()
        else:
            self._quit()

    # ---- helpers ----------------------------------------------------------
    def _clear(self):
        for w in self.root.winfo_children():
            w.destroy()

    def _header(self, parent, text, sub=""):
        tk.Label(parent, text=text, bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 18)).pack(pady=(24, 2))
        if sub:
            tk.Label(parent, text=sub, bg=BG, fg="#9a9aa6",
                     font=("Segoe UI", 10)).pack(pady=(0, 16))

    def _button(self, parent, text, cmd, primary=False):
        b = tk.Button(parent, text=text, command=cmd, relief="flat",
                      font=("Segoe UI Semibold", 11),
                      bg=ACCENT if primary else "#2a2a33",
                      fg="white", activebackground=ACCENT,
                      activeforeground="white", cursor="hand2",
                      padx=16, pady=10, bd=0)
        b.pack(fill=tk.X, padx=40, pady=6)
        return b

    # ---- home -------------------------------------------------------------
    def _home(self):
        self._clear()
        self._header(self.root, "LanLink",
                     "Remote desktop between your two PCs, over the LAN")
        self._button(self.root, "Share this PC   (Host)",
                     self.show_host, primary=True)
        self._button(self.root, "Control another PC",
                     self.show_connect)
        tk.Label(self.root, text="Host runs on your 2nd PC · control from here",
                 bg=BG, fg="#6b6b76", font=("Segoe UI", 9)).pack(side=tk.BOTTOM, pady=12)

    # ---- host -------------------------------------------------------------
    def _start_host_backend(self):
        """Start the screen host, file server and discovery responder once.
        Safe to call with or without the host window being built."""
        if self.host is not None:
            return
        self.host = Host(log=lambda m: None)
        self.host.on_status = lambda t: self.root.after(0, self.status.set, t)
        self.host.on_connected = lambda c, a="": self.root.after(
            0, self._set_connected, c)
        self.host.start()
        self.fileserver = FileServer(log=lambda m: None)
        self.fileserver.start()
        self.responder = discovery.Responder()
        self.responder.start()

    def start_background(self):
        """Startup entry: run headless in the tray, no window shown at all."""
        self._start_host_backend()
        self.root.withdraw()
        self._start_tray()

    def show_host(self):
        self._clear()
        ip = get_lan_ip()
        self._header(self.root, "Host — sharing this PC")

        card = tk.Frame(self.root, bg="#1e1e26")
        card.pack(fill=tk.X, padx=30, pady=4)
        tk.Label(card, text="On your other PC, connect to:", bg="#1e1e26",
                 fg="#9a9aa6", font=("Segoe UI", 10)).pack(pady=(14, 2))
        tk.Label(card, text=ip, bg="#1e1e26", fg=ACCENT,
                 font=("Consolas", 22, "bold")).pack()
        tk.Label(card, text=f"port {PORT}", bg="#1e1e26", fg="#6b6b76",
                 font=("Segoe UI", 9)).pack(pady=(0, 2))
        tk.Label(card, text="Your other PC finds this automatically — no IP needed.",
                 bg="#1e1e26", fg="#6b6b76", font=("Segoe UI", 8)).pack(pady=(0, 12))

        bar = tk.Frame(self.root, bg="#1e1e26")
        bar.pack(fill=tk.X, padx=30, pady=10, ipady=6)
        self._host_dot = tk.Label(bar, text="\u25cf", bg="#1e1e26", fg="#e0574a",
                                  font=("Segoe UI", 12))
        self._host_dot.pack(side=tk.LEFT, padx=(10, 6))
        tk.Label(bar, textvariable=self.status, bg="#1e1e26", fg=FG,
                 font=("Segoe UI", 10), wraplength=320, justify="left").pack(
                     side=tk.LEFT)

        self.autostart_var = tk.BooleanVar(value=autostart.is_enabled())
        chk = tk.Checkbutton(
            self.root, text="Start automatically when Windows starts (minimized)",
            variable=self.autostart_var, command=self._toggle_autostart,
            bg=BG, fg="#c8c8d0", selectcolor="#2a2a33",
            activebackground=BG, activeforeground=FG, font=("Segoe UI", 9),
            bd=0, highlightthickness=0)
        chk.pack(pady=4)

        row = tk.Frame(self.root, bg=BG)
        row.pack(side=tk.BOTTOM, fill=tk.X, pady=14, padx=30)
        if HAVE_TRAY:
            tk.Button(row, text="Minimize to tray", command=self._to_tray,
                      relief="flat", bg="#2a2a33", fg="white", bd=0,
                      padx=12, pady=8, cursor="hand2").pack(side=tk.LEFT)
        tk.Button(row, text="Stop", command=self._stop_host,
                  relief="flat", bg="#2a2a33", fg="white", bd=0,
                  padx=12, pady=8, cursor="hand2").pack(side=tk.RIGHT)

        # Start the backend (idempotent) and reflect current connection state.
        self._start_host_backend()
        self._set_connected(self.host._conn is not None)

    def _set_connected(self, connected):
        if hasattr(self, "_host_dot") and self._host_dot.winfo_exists():
            self._host_dot.configure(fg="#3ec46d" if connected else "#e0574a")

    def _toggle_autostart(self):
        ok = autostart.set_enabled(self.autostart_var.get())
        if not ok:
            self.autostart_var.set(False)
            messagebox.showinfo("LanLink",
                                "Startup toggle is only available on Windows.")

    def _stop_host(self):
        if self.host:
            self.host.stop()
            self.host = None
        if self.fileserver:
            self.fileserver.stop()
            self.fileserver = None
        if self.responder:
            self.responder.stop()
            self.responder = None
        self._home()

    def _to_tray(self):
        if not HAVE_TRAY:
            self.root.iconify()
            return
        self.root.withdraw()
        self._start_tray()

    def _start_tray(self):
        if not HAVE_TRAY or self.tray is not None:
            return
        self.tray = pystray.Icon(
            "LanLink", _tray_image(), "LanLink Host",
            menu=pystray.Menu(
                pystray.MenuItem("Open LanLink",
                                 lambda *_: self.root.after(0, self._from_tray),
                                 default=True),
                pystray.MenuItem("Quit",
                                 lambda *_: self.root.after(0, self._quit)),
            ))
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _from_tray(self):
        self.show_host()
        self.root.deiconify()
        self.root.lift()

    def _quit(self):
        if self.tray:
            self.tray.stop()
            self.tray = None
        if self.host:
            self.host.stop()
        if self.fileserver:
            self.fileserver.stop()
        if self.responder:
            self.responder.stop()
        self.root.destroy()

    # ---- connect ----------------------------------------------------------
    def show_connect(self):
        self._clear()
        self._header(self.root, "Control another PC")

        info = tk.Label(self.root, text="Looking for PCs on your network\u2026",
                        bg=BG, fg="#9a9aa6", font=("Segoe UI", 10))
        info.pack(pady=(4, 6))

        listframe = tk.Frame(self.root, bg=BG)
        listframe.pack(fill=tk.BOTH, expand=True, padx=40)

        hint = "or type an IP"
        manual = tk.Frame(self.root, bg=BG)
        manual.pack(fill=tk.X, padx=40, pady=(4, 2))
        entry = tk.Entry(manual, font=("Consolas", 12), justify="center",
                         bg="#1e1e26", fg=FG, insertbackground=FG, relief="flat")
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=6)
        entry.insert(0, hint)
        entry.bind("<FocusIn>",
                   lambda e: entry.get() == hint and entry.delete(0, tk.END))

        def go(*_):
            ip = entry.get().strip()
            if ip and ip != hint:
                self.open_client({"ip": ip, "name": ip})

        tk.Button(manual, text="Go", command=go, relief="flat", bg="#2a2a33",
                  fg="white", bd=0, padx=12, cursor="hand2").pack(
                      side=tk.LEFT, padx=(6, 0))
        entry.bind("<Return>", go)

        tk.Button(self.root, text="Rescan", command=self.show_connect, relief="flat",
                  bg=BG, fg=ACCENT, bd=0, cursor="hand2").pack(
                      side=tk.BOTTOM, pady=(0, 4))
        tk.Button(self.root, text="Back", command=self._home, relief="flat",
                  bg=BG, fg="#9a9aa6", bd=0, cursor="hand2").pack(side=tk.BOTTOM)

        def done(hosts):
            if not listframe.winfo_exists():
                return
            for w in listframe.winfo_children():
                w.destroy()
            if hosts:
                info.config(text="Click your PC to connect:")
                for h in hosts:
                    tk.Button(listframe, text=f"  {h['name']}   ({h['ip']})",
                              anchor="w", relief="flat", bg=ACCENT, fg="white",
                              bd=0, padx=14, pady=10, cursor="hand2",
                              font=("Segoe UI Semibold", 11),
                              command=lambda hh=h: self.open_client(hh)).pack(
                                  fill=tk.X, pady=4)
            else:
                info.config(text="No PCs found. Is Host running on the other PC? "
                                 "You can also type its IP below.")

        def scan():
            hosts = discovery.discover()
            self.root.after(0, done, hosts)

        threading.Thread(target=scan, daemon=True).start()

    # ---- auto-connect on open --------------------------------------------
    def autostart_connect(self):
        self._clear()
        self._header(self.root, "LanLink", "Looking for your PC\u2026")

        def scan():
            hosts = discovery.discover()
            self.root.after(0, self._after_scan, hosts)

        threading.Thread(target=scan, daemon=True).start()

    def _after_scan(self, hosts):
        if hosts:
            self.open_client(hosts[0])
        else:
            self._home()

    def open_client(self, host):
        self._clear()
        self.client = ClientApp(self.root, host, on_home=self._back_to_home)

    def _back_to_home(self):
        self.client = None
        self.root.geometry("460x420")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_root)
        self._home()


def main():
    root = tk.Tk()
    app = App(root)
    updater.start(log=lambda m: None)     # check GitHub for updates every 10 min
    if "--host" in sys.argv:
        if "--min" in sys.argv:
            app.start_background()        # headless: straight to tray, no window
        else:
            app.show_host()
    else:
        app.autostart_connect()           # your PC: find + connect automatically
    root.mainloop()


if __name__ == "__main__":
    main()
