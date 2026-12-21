"""ProcessPanel: a Process-Hacker-style view of the host's processes, rendered
into a parent frame (the Processes tab). List name / PID / CPU / memory, sort
by any column, refresh (manual or auto), and End task on the selected process.
"""
import json
import logging
import socket
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from protocol import send_msg, recv_msg
from fileserver import FILE_PORT, REQ, META, ERR

LOG = logging.getLogger("processes")

BG = "#14141b"
CARD = "#181821"
FG = "#f2f2f6"
MUT = "#9aa0ad"
DIM = "#636370"
LINE = "#282833"
ACCENT = "#5b8cff"
WARN = "#ff5a52"
OFF = "#20202b"


class ProcessPanel:
    def __init__(self, parent, host_ip):
        self.host_ip = host_ip
        self.connected = False   # start disconnected; user presses Connect
        self.busy = False
        self._procs = []
        self._sort = ("cpu", True)   # column, descending
        self._auto = False
        self._auto_job = None

        top = tk.Frame(parent, bg=BG)
        top.pack(fill=tk.X, padx=12, pady=(10, 6))
        tk.Label(top, text="Processes", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 13)).pack(side=tk.LEFT)
        self.count = tk.StringVar(value="")
        tk.Label(top, textvariable=self.count, bg=BG, fg=DIM,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=10)
        # search / filter box
        self.search_var = tk.StringVar()
        sbox = tk.Frame(top, bg=CARD)
        sbox.pack(side=tk.LEFT, padx=10)
        tk.Label(sbox, text="\U0001f50d", bg=CARD, fg=MUT,
                 font=("Segoe UI", 10)).pack(side=tk.LEFT, padx=(8, 2))
        se = tk.Entry(sbox, textvariable=self.search_var, bg=CARD, fg=FG,
                      insertbackground=FG, relief="flat", width=22,
                      font=("Segoe UI", 10))
        se.pack(side=tk.LEFT, ipady=4, padx=(0, 6))
        se.bind("<KeyRelease>", lambda e: self._populate())
        tk.Button(top, text="\u21bb Refresh", command=self.refresh, relief="flat",
                  bg=OFF, fg="white", bd=0, padx=12, pady=5, cursor="hand2").pack(
                      side=tk.RIGHT)
        self.auto_var = tk.BooleanVar(value=False)
        tk.Checkbutton(top, text="Auto", variable=self.auto_var,
                       command=self._toggle_auto, bg=BG, fg=MUT,
                       selectcolor=OFF, activebackground=BG, activeforeground=FG,
                       bd=0, highlightthickness=0,
                       font=("Segoe UI", 9)).pack(side=tk.RIGHT, padx=8)

        mid = tk.Frame(parent, bg=BG)
        mid.pack(fill=tk.BOTH, expand=True, padx=12)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("PC.Treeview", background=CARD, fieldbackground=CARD,
                        foreground=FG, rowheight=26, borderwidth=0,
                        font=("Consolas", 10))
        style.configure("PC.Treeview.Heading", background="#101017",
                        foreground=MUT, borderwidth=0, font=("Segoe UI", 9))
        style.map("PC.Treeview", background=[("selected", ACCENT)],
                  foreground=[("selected", "white")])
        self.tree = ttk.Treeview(mid, style="PC.Treeview", selectmode="browse",
                                 columns=("name", "pid", "cpu", "mem"),
                                 show="headings")
        for col, txt, w, anchor in (("name", "Name", 300, "w"),
                                    ("pid", "PID", 70, "e"),
                                    ("cpu", "CPU %", 80, "e"),
                                    ("mem", "Memory", 100, "e")):
            self.tree.heading(col, text=txt,
                              command=lambda c=col: self._sort_by(c))
            self.tree.column(col, width=w, anchor=anchor)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.tree.bind("<Double-1>", lambda e: self._end_task())
        self.center = tk.Label(mid, text="", bg=CARD, fg=DIM,
                               font=("Segoe UI", 11), wraplength=320,
                               justify="center")
        self.center.place(relx=0.5, rely=0.5, anchor="center")

        bottom = tk.Frame(parent, bg=BG)
        bottom.pack(fill=tk.X, padx=12, pady=8)
        tk.Button(bottom, text="End task", command=self._end_task, relief="flat",
                  bg=WARN, fg="white", bd=0, padx=16, pady=6, cursor="hand2").pack(
                      side=tk.LEFT)
        self.status = tk.StringVar(value="")
        tk.Label(bottom, textvariable=self.status, bg=BG, fg=MUT,
                 font=("Segoe UI", 9)).pack(side=tk.RIGHT)

        self.disconnect()   # show the disconnected placeholder until Connect

    # ---- networking -------------------------------------------------------
    def _conn(self):
        c = socket.create_connection((self.host_ip, FILE_PORT), timeout=5)
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return c

    def _set_status(self, text):
        self.tree.after(0, self.status.set, text)

    def connect(self):
        """Re-enable and reload (per-tab Connect button)."""
        self.connected = True
        self.refresh()

    def disconnect(self):
        """Clear the list and stop auto-refresh (per-tab Disconnect)."""
        self.connected = False
        if self._auto:
            self.auto_var.set(False)
            self._toggle_auto()
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._procs = []
        self.count.set("")
        self._center("Disconnected \u2014 press Connect to view this PC's processes")

    def refresh(self):
        if self.busy or not self.connected:
            return
        self.busy = True
        self._set_status("Refreshing\u2026")
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            with self._conn() as s:
                send_msg(s, REQ, json.dumps({"op": "proc_list"}))
                mtype, payload = recv_msg(s)
        except OSError as e:
            LOG.error("proc_list failed on port %s: %s", FILE_PORT, e)
            self._set_status(f"Can't reach host: {e}")
            cmsg = f"Can't reach the other PC on port {FILE_PORT}.\n{e}"
            self.tree.after(0, lambda: (
                self._center(cmsg),
                self.count.set("\u26a0 can't reach host")))
            self.busy = False
            return
        if mtype == ERR:
            msg = json.loads(payload).get("error", "error")
            LOG.error("proc_list returned error: %s", msg)
            self._set_status(msg)
            self.tree.after(0, lambda: (self._center(msg), self.count.set("\u26a0 " + msg)))
            self.busy = False
            return
        if mtype != META:
            LOG.error("proc_list: unexpected reply type 0x%02x", mtype)
            m = ("The other PC replied in a format this version doesn't "
                 "understand \u2014 it's probably still on an older build.\n"
                 "Let it finish updating, then press \u21bb Refresh.")
            self.tree.after(0, lambda: (self._center(m),
                                        self.count.set("\u26a0 host out of date")))
            self.busy = False
            return
        self._procs = json.loads(payload).get("procs", [])
        LOG.info("proc_list ok: %d processes", len(self._procs))
        self.tree.after(0, self._populate)
        self.busy = False

    def _populate(self):
        col, desc = self._sort
        self._procs.sort(key=lambda p: p.get(col) if col == "name"
                         else -p.get(col, 0) if desc else p.get(col, 0))
        if col == "name" and desc:
            self._procs.reverse()
        flt = self.search_var.get().strip().lower()
        rows = [p for p in self._procs
                if flt in p["name"].lower()] if flt else self._procs
        try:
            for iid in self.tree.get_children():
                self.tree.delete(iid)
            for p in rows:
                self.tree.insert("", "end", iid=str(p["pid"]),
                                 values=(p["name"], p["pid"], f"{p['cpu']:.1f}",
                                         f"{p['mem']:.0f} MB"))
            if flt:
                self.count.set(f"{len(rows)} of {len(self._procs)}")
            else:
                self.count.set(f"{len(self._procs)} processes")
            self._set_status("")
            if not self._procs:
                self._center("No processes returned.")
            elif not rows:
                self._center(f"No processes match \u201c{flt}\u201d.")
            else:
                self._center("")
        except tk.TclError:
            # window/tab was closed while a refresh was in flight — ignore.
            return

    def _center(self, text):
        try:
            self.center.configure(text=text)
            self.center.lift()
        except tk.TclError:
            pass

    def _sort_by(self, col):
        c, desc = self._sort
        self._sort = (col, not desc if c == col else True)
        self._populate()

    def _toggle_auto(self):
        self._auto = self.auto_var.get()
        if self._auto:
            self._auto_tick()
        elif self._auto_job:
            try:
                self.tree.after_cancel(self._auto_job)
            except Exception:
                pass
            self._auto_job = None

    def _auto_tick(self):
        if not self._auto:
            return
        self.refresh()
        self._auto_job = self.tree.after(3000, self._auto_tick)

    # ---- actions ----------------------------------------------------------
    def _end_task(self):
        sel = self.tree.selection()
        if not sel:
            return
        pid = sel[0]
        name = next((p["name"] for p in self._procs if str(p["pid"]) == pid), pid)
        # No confirmation dialog — End task fires immediately (per user request).
        self._set_status(f"Ending {name} (PID {pid})\u2026")
        threading.Thread(target=self._kill, args=(pid, name), daemon=True).start()

    def _kill(self, pid, name):
        try:
            with self._conn() as s:
                send_msg(s, REQ, json.dumps({"op": "proc_kill", "pid": int(pid)}))
                mtype, payload = recv_msg(s)
            if mtype == ERR:
                self._set_status(json.loads(payload).get("error", "error"))
            else:
                self._set_status(f"Ended {name} (PID {pid})")
                self.tree.after(400, self.refresh)
        except OSError as e:
            self._set_status(f"Couldn't end task: {e}")
