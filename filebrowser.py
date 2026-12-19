"""FilePanel: browse the host's drives/folders and move files both ways,
rendered into a parent frame (the Files tab). Works whenever the host is on.
"""
import json
import os
import socket
import threading
import tkinter as tk
from tkinter import filedialog

from protocol import send_msg, recv_msg
from fileserver import FILE_PORT, REQ, META, DATA, END, ERR, CHUNK

BG = "#16161a"
FG = "#f0f0f3"
ACCENT = "#50a0ff"


class FilePanel:
    def __init__(self, parent, host_ip):
        self.host_ip = host_ip
        self.path = ""
        self.entries = []
        self.busy = False

        top = tk.Frame(parent, bg=BG)
        top.pack(fill=tk.X, pady=(6, 4))
        tk.Button(top, text="\u2191 Up", command=self._up, relief="flat",
                  bg="#2a2a33", fg="white", bd=0, padx=10, pady=4,
                  cursor="hand2").pack(side=tk.LEFT)
        tk.Button(top, text="Refresh", command=self._refresh, relief="flat",
                  bg="#2a2a33", fg="white", bd=0, padx=10, pady=4,
                  cursor="hand2").pack(side=tk.LEFT, padx=(6, 0))
        self.pathvar = tk.StringVar(value="This PC")
        tk.Label(top, textvariable=self.pathvar, bg=BG, fg="#9a9aa6",
                 font=("Consolas", 10), anchor="w").pack(
                     side=tk.LEFT, fill=tk.X, expand=True, padx=10)

        mid = tk.Frame(parent, bg=BG)
        mid.pack(fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(mid)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.lb = tk.Listbox(mid, bg="#1e1e26", fg=FG, bd=0,
                             selectbackground=ACCENT, activestyle="none",
                             font=("Consolas", 11), yscrollcommand=sb.set)
        self.lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.config(command=self.lb.yview)
        self.lb.bind("<Double-Button-1>", lambda e: self._open_selected())

        bottom = tk.Frame(parent, bg=BG)
        bottom.pack(fill=tk.X, pady=(6, 2))
        tk.Button(bottom, text="Download", command=self._download, relief="flat",
                  bg=ACCENT, fg="white", bd=0, padx=14, pady=6,
                  cursor="hand2").pack(side=tk.LEFT)
        tk.Button(bottom, text="Upload here", command=self._upload, relief="flat",
                  bg="#2a2a33", fg="white", bd=0, padx=14, pady=6,
                  cursor="hand2").pack(side=tk.LEFT, padx=(6, 0))
        self.status = tk.StringVar(value="")
        tk.Label(bottom, textvariable=self.status, bg=BG, fg="#9a9aa6",
                 font=("Segoe UI", 9)).pack(side=tk.RIGHT)

        self._refresh()

    # ---- networking -------------------------------------------------------
    def _conn(self):
        s = socket.create_connection((self.host_ip, FILE_PORT), timeout=5)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s

    def _set_status(self, text):
        self.lb.after(0, self.status.set, text)

    # ---- listing ----------------------------------------------------------
    def _refresh(self):
        try:
            with self._conn() as s:
                send_msg(s, REQ, json.dumps({"op": "list", "path": self.path}))
                mtype, payload = recv_msg(s)
        except OSError as e:
            self.status.set(f"Can't reach host: {e}")
            return
        if mtype == ERR:
            self.status.set(json.loads(payload).get("error", "error"))
            return
        data = json.loads(payload)
        self.lb.delete(0, tk.END)
        self.entries = []
        if not self.path:
            self.pathvar.set("This PC  (pick a drive)")
            for drv in data.get("drives", []):
                self.entries.append({"name": drv, "dir": True, "size": 0, "drive": True})
                self.lb.insert(tk.END, f"[DRIVE]  {drv}")
        else:
            self.pathvar.set(self.path)
            for e in data.get("entries", []):
                self.entries.append(e)
                if e["dir"]:
                    self.lb.insert(tk.END, f"[DIR]   {e['name']}")
                else:
                    self.lb.insert(tk.END, f"        {e['name']}   ({_human(e['size'])})")
        self.status.set(f"{len(self.entries)} items")

    def _open_selected(self):
        sel = self.lb.curselection()
        if not sel:
            return
        e = self.entries[sel[0]]
        if e["dir"]:
            self.path = e["name"] if e.get("drive") else os.path.join(self.path, e["name"])
            self._refresh()

    def _up(self):
        if not self.path:
            return
        p = self.path.rstrip("\\")
        if len(p) == 2 and p.endswith(":"):
            self.path = ""
        else:
            parent = os.path.dirname(p)
            self.path = parent if parent else ""
        self._refresh()

    # ---- transfers --------------------------------------------------------
    def _download(self):
        sel = self.lb.curselection()
        if not sel or self.busy:
            return
        e = self.entries[sel[0]]
        if e["dir"]:
            self._open_selected()
            return
        remote = os.path.join(self.path, e["name"])
        dest = filedialog.asksaveasfilename(initialfile=e["name"])
        if not dest:
            return
        self.busy = True
        threading.Thread(target=self._download_worker,
                         args=(remote, dest), daemon=True).start()

    def _download_worker(self, remote, dest):
        try:
            with self._conn() as s:
                send_msg(s, REQ, json.dumps({"op": "get", "path": remote}))
                mtype, payload = recv_msg(s)
                if mtype == ERR:
                    self._set_status(json.loads(payload).get("error", "error"))
                    return
                meta = json.loads(payload)
                total = meta.get("size", 0)
                got = 0
                with open(dest, "wb") as f:
                    while True:
                        mt, data = recv_msg(s)
                        if mt == DATA:
                            f.write(data)
                            got += len(data)
                            self._set_status(f"Downloading\u2026 {_human(got)} / {_human(total)}")
                        elif mt == END:
                            break
                        else:
                            break
            self._set_status(f"Saved {os.path.basename(dest)} ({_human(got)})")
        except OSError as e:
            self._set_status(f"Download failed: {e}")
        finally:
            self.busy = False

    def _upload(self):
        if self.busy:
            return
        if not self.path:
            self.status.set("Open a folder on the host first.")
            return
        local = filedialog.askopenfilename()
        if not local:
            return
        self.busy = True
        threading.Thread(target=self._upload_worker, args=(local,), daemon=True).start()

    def _upload_worker(self, local):
        try:
            name = os.path.basename(local)
            size = os.path.getsize(local)
            with self._conn() as s:
                send_msg(s, REQ, json.dumps(
                    {"op": "put", "path": self.path, "name": name, "size": size}))
                sent = 0
                with open(local, "rb") as f:
                    while True:
                        chunk = f.read(CHUNK)
                        if not chunk:
                            break
                        send_msg(s, DATA, chunk)
                        sent += len(chunk)
                        self._set_status(f"Uploading\u2026 {_human(sent)} / {_human(size)}")
                send_msg(s, END, b"")
                mtype, payload = recv_msg(s)
                if mtype == ERR:
                    self._set_status(json.loads(payload).get("error", "error"))
                    return
            self._set_status(f"Uploaded {name} ({_human(sent)})")
            self.lb.after(0, self._refresh)
        except OSError as e:
            self._set_status(f"Upload failed: {e}")
        finally:
            self.busy = False


def _human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)}B" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
