"""LanLink — a tiny LAN remote-desktop between your own two PCs.

Run it and pick a mode:
  * Host   (run on your 2nd PC)  — shares this PC's screen; can auto-start on boot.
  * Viewer (run on this PC)      — connects to the 2nd PC and controls it.

Command-line (used by the startup entry):
  --host   launch straight into Host mode and start listening
  --min    start minimized to the system tray (with --host)
"""
import ctypes
import logging
import socket
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import blog

from host import Host, PORT
from fileserver import FileServer
from clientapp import ClientApp
import discovery
import autostart
import updater
import config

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
    img = PILImage.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(91, 140, 255, 255))
    d.rounded_rectangle((15, 19, 39, 41), radius=4, outline=(255, 255, 255, 255), width=4)
    d.rounded_rectangle((27, 25, 51, 47), radius=4, outline=(255, 255, 255, 255), width=4)
    return img


class HostExtras:
    """Host-side draw overlay + chat pop-up. Both are Toplevels off the (often
    hidden) root, so they appear on the host's screen even when it's in the tray.
    Called from the host's input thread, so everything hops to the Tk thread."""

    def __init__(self, root):
        self.root = root
        self.send = lambda text: None     # wired to host.send_chat
        self.overlay = None
        self.canvas = None
        self._last = None
        self._color = "#ff3b30"
        self._width = 6
        self._sid = "0"
        self.chat = None
        self.chat_log = None

    # ---- draw overlay -----------------------------------------------------
    def on_draw(self, ev):
        self.root.after(0, self._draw, ev)

    def _draw(self, ev):
        t = ev.get("t")
        if t == "draw_mode":
            self._show_overlay(ev.get("on"))
        elif t == "draw_down":
            self._ensure_overlay()
            self.overlay.deiconify()
            self._color = ev.get("color", self._color)
            self._width = int(ev.get("width", 6))
            self._sid = str(ev.get("sid", 0))
            x, y = ev.get("x", 0), ev.get("y", 0)
            self._last = (x, y)
            r = max(1, self._width / 2)
            self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=self._color,
                                    outline=self._color, tags=("stroke", self._sid))
        elif t == "draw_move":
            if self.canvas is not None and self._last is not None:
                x, y = ev.get("x", 0), ev.get("y", 0)
                self.canvas.create_line(self._last[0], self._last[1], x, y,
                                        fill=self._color, width=self._width,
                                        capstyle="round", joinstyle="round",
                                        smooth=True, tags=("stroke", self._sid))
                self._last = (x, y)
        elif t == "draw_up":
            self._last = None
        elif t == "draw_undo":
            if self.canvas is not None:
                self.canvas.delete(str(ev.get("sid", "")))
        elif t == "draw_clear":
            if self.canvas is not None:
                self.canvas.delete("all")

    def _ensure_overlay(self):
        if self.overlay is not None:
            return
        self.overlay = tk.Toplevel(self.root)
        self.overlay.attributes("-fullscreen", True)
        self.overlay.attributes("-topmost", True)
        self.overlay.configure(bg="#010101")
        try:
            self.overlay.attributes("-transparentcolor", "#010101")
        except tk.TclError:
            pass
        self.canvas = tk.Canvas(self.overlay, bg="#010101",
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.overlay.update_idletasks()
        self._make_click_through(self.overlay)

    def _show_overlay(self, on):
        if on:
            self._ensure_overlay()
            self.overlay.deiconify()
        # Switching to control mode no longer clears or hides the drawing.
        # The overlay is click-through, so it can stay on screen; strokes
        # persist until the user actually presses Clear (draw_clear).

    @staticmethod
    def _make_click_through(win):
        # So the host can keep using the PC while annotations float on top.
        try:
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT)
        except Exception:
            pass

    # ---- chat pop-up ------------------------------------------------------
    def on_chat(self, text):
        self.root.after(0, self._chat_in, text)

    def _chat_in(self, text):
        self._ensure_chat()
        self._append("Them", text)

    def _ensure_chat(self):
        if self.chat is not None:
            self.chat.deiconify()
            self.chat.lift()
            return
        w, h = 300, 220
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.chat = tk.Toplevel(self.root)
        self.chat.title("BiggieConnect Chat")
        self.chat.geometry(f"{w}x{h}+{sw - w - 20}+{sh - h - 60}")
        self.chat.attributes("-topmost", True)
        self.chat.configure(bg="#16161a")
        self.chat.protocol("WM_DELETE_WINDOW", self.chat.withdraw)
        self.chat_log = tk.Text(self.chat, bg="#1e1e26", fg="#f0f0f3", bd=0,
                                wrap="word", font=("Segoe UI", 10),
                                state="disabled", padx=8, pady=6)
        self.chat_log.pack(fill=tk.BOTH, expand=True)
        entry = tk.Entry(self.chat, bg="#1e1e26", fg="#f0f0f3",
                         insertbackground="#f0f0f3", relief="flat",
                         font=("Segoe UI", 10))
        entry.pack(fill=tk.X, ipady=5)

        def send(*_):
            t = entry.get().strip()
            if t:
                self.send(t)
                self._append("Me", t)
                entry.delete(0, tk.END)

        entry.bind("<Return>", send)

    def _append(self, who, text):
        if self.chat_log is None:
            return
        self.chat_log.configure(state="normal")
        self.chat_log.insert("end", f"{who}: {text}\n")
        self.chat_log.configure(state="disabled")
        self.chat_log.see("end")


class App:
    def __init__(self, root):
        self.root = root
        self.host = None
        self.fileserver = None
        self.responder = None
        self.tray = None
        self._connect_mode = "control"
        self.settings = config.load()
        self.status = tk.StringVar(value="")
        root.title("BiggieConnect")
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
        self._header(self.root, "BiggieConnect",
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
        self.host = Host(log=logging.getLogger("host").info)
        self.host.on_status = lambda t: self.root.after(0, self.status.set, t)
        self.host.on_connected = lambda c, a="": self.root.after(
            0, self._set_connected, c)
        self.host.start()
        updater.set_host_mode(True)   # updates relaunch as host, however started
        self.extras = HostExtras(self.root)
        self.host.on_draw = self.extras.on_draw
        self.fileserver = FileServer(log=logging.getLogger("fileserver").info)
        self.fileserver.start()
        self.responder = discovery.Responder()
        self.responder.start()
        self._save_role("host")
        # Don't let an auto-update restart interrupt an active control session.
        updater.set_restart_guard(
            lambda: self.host is None or getattr(self.host, "_conn", None) is None)
        exe_path = sys.executable
        if self.settings.get("firewall_path") != exe_path and not updater._is_fullscreen():
            import firewall
            firewall.ensure_allowed(
                lambda: self._save_flag("firewall_path", exe_path))

    def _save_role(self, role):
        if self.settings.get("role") != role:
            self.settings["role"] = role
            config.save(self.settings)

    def _save_flag(self, key, val):
        if self.settings.get(key) != val:
            self.settings[key] = val
            config.save(self.settings)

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
            "BiggieConnect", _tray_image(), "BiggieConnect",
            menu=pystray.Menu(
                pystray.MenuItem("Open BiggieConnect",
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
        self._header(self.root, "BiggieConnect", "Looking for your PC\u2026")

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
        self._save_role("viewer")
        self._clear()
        self.client = ClientApp(self.root, host, on_home=self._back_to_home)

    def _back_to_home(self):
        self.client = None
        self.root.minsize(420, 380)
        self.root.geometry("460x420")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_root)
        self._home()


def main():
    blog.setup()
    updater.mark_launched()               # signal "this build started OK"
    if not updater.acquire_single_instance():
        logging.getLogger("boot").info("another instance is running; exiting")
        return                            # don't fight over the ports
    root = tk.Tk()
    blog.wire_tk(root)
    try:
        from PIL import ImageTk
        root._iconimg = ImageTk.PhotoImage(_tray_image())
        root.iconphoto(True, root._iconimg)
    except Exception:
        pass
    app = App(root)
    updater.start(log=logging.getLogger("updater").info)   # silent, every 10 min
    if "--host" in sys.argv:
        if "--min" in sys.argv:
            app.start_background()        # headless: straight to tray, no window
        else:
            app.show_host()
    else:
        role = app.settings.get("role", "")
        if role == "host":
            app.start_background()        # 2nd PC: silent background, no window
        elif role == "viewer":
            app.autostart_connect()       # main PC: find + connect automatically
        # else: first run — the home menu (from __init__) lets you pick a role
    root.mainloop()


if __name__ == "__main__":
    main()
