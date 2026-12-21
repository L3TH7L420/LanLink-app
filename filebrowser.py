"""FilePanel: a file-explorer view of the host's drives — type icons, live
image thumbnails, extension + size columns, breadcrumb navigation, and
download/upload. Rendered into a parent frame (the Files tab).
"""
import io
import json
import logging
import os
import queue
import socket
import threading
import tkinter as tk
from tkinter import filedialog, ttk

LOG = logging.getLogger("files")

from PIL import Image, ImageDraw, ImageFont, ImageTk

from protocol import send_msg, recv_msg
from fileserver import FILE_PORT, REQ, META, DATA, END, ERR, CHUNK

BG = "#14141b"
CARD = "#181821"
FG = "#f2f2f6"
MUT = "#9aa0ad"
DIM = "#636370"
LINE = "#282833"
ACCENT = "#5b8cff"

IMG_EXT = {"png", "jpg", "jpeg", "gif", "bmp", "webp"}
VID_EXT = {"mp4", "mkv", "mov", "avi", "webm", "wmv", "flv", "m4v"}
AUD_EXT = {"mp3", "wav", "flac", "ogg", "m4a", "aac"}
ARC_EXT = {"zip", "rar", "7z", "tar", "gz"}
DOC_EXT = {"txt", "md", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "csv"}
EXE_EXT = {"exe", "msi", "bat", "cmd"}

CAT_COLOR = {"folder": "#e0a24a", "drive": "#7a8296", "image": "#3f8cff",
             "video": "#9b6bff", "audio": "#36c08a", "archive": "#e07a3a",
             "doc": "#2fb0c0", "exe": "#8893a6", "other": "#5a5a66"}


def _font(size):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _category(name, is_dir, is_drive=False):
    if is_drive:
        return "drive"
    if is_dir:
        return "folder"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in IMG_EXT:
        return "image"
    if ext in VID_EXT:
        return "video"
    if ext in AUD_EXT:
        return "audio"
    if ext in ARC_EXT:
        return "archive"
    if ext in DOC_EXT:
        return "doc"
    if ext in EXE_EXT:
        return "exe"
    return "other"


class FilePanel:
    def __init__(self, parent, host_ip):
        self.host_ip = host_ip
        self.path = ""
        self.connected = False   # start disconnected; user presses Connect
        self.busy = False
        self._items = {}          # tree id -> entry
        self._icons = {}          # category -> PhotoImage
        self._thumbs = {}         # tree id -> PhotoImage (keep refs)
        self._gen = 0             # listing generation (ignore stale thumbs)
        self._tq = queue.Queue()  # thumbnail work queue
        self._alive = True

        self._build_icons()

        top = tk.Frame(parent, bg=BG)
        top.pack(fill=tk.X, padx=12, pady=(10, 6))
        tk.Button(top, text="\u2b05 Up", command=self._up, relief="flat",
                  bg="#20202b", fg="white", bd=0, padx=10, pady=5,
                  cursor="hand2").pack(side=tk.LEFT)
        tk.Button(top, text="\u21bb", command=self.refresh, relief="flat",
                  bg="#20202b", fg="white", bd=0, padx=11, pady=5,
                  cursor="hand2").pack(side=tk.LEFT, padx=(6, 10))
        self.pathvar = tk.StringVar(value="This PC")
        tk.Label(top, textvariable=self.pathvar, bg=BG, fg=MUT,
                 font=("Consolas", 10), anchor="w").pack(
                     side=tk.LEFT, fill=tk.X, expand=True)

        mid = tk.Frame(parent, bg=BG)
        mid.pack(fill=tk.BOTH, expand=True, padx=12)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("BC.Treeview", background=CARD, fieldbackground=CARD,
                        foreground=FG, rowheight=46, borderwidth=0,
                        font=("Segoe UI", 10))
        style.configure("BC.Treeview.Heading", background="#101017",
                        foreground=DIM, borderwidth=0, font=("Segoe UI", 9))
        style.map("BC.Treeview", background=[("selected", ACCENT)],
                  foreground=[("selected", "white")])
        self.tree = ttk.Treeview(mid, style="BC.Treeview",
                                 columns=("type", "size"), selectmode="browse")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.heading("type", text="Type", anchor="w")
        self.tree.heading("size", text="Size", anchor="e")
        self.tree.column("#0", width=360, anchor="w")
        self.tree.column("type", width=90, anchor="w")
        self.tree.column("size", width=90, anchor="e")
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.tree.bind("<Double-1>", lambda e: self._open_selected())

        bottom = tk.Frame(parent, bg=BG)
        bottom.pack(fill=tk.X, padx=12, pady=8)
        tk.Button(bottom, text="Download", command=self._download, relief="flat",
                  bg=ACCENT, fg="white", bd=0, padx=14, pady=6,
                  cursor="hand2").pack(side=tk.LEFT)
        tk.Button(bottom, text="Upload here", command=self._upload, relief="flat",
                  bg="#20202b", fg="white", bd=0, padx=14, pady=6,
                  cursor="hand2").pack(side=tk.LEFT, padx=(6, 0))
        self.status = tk.StringVar(value="")
        tk.Label(bottom, textvariable=self.status, bg=BG, fg=MUT,
                 font=("Segoe UI", 9)).pack(side=tk.RIGHT)

        threading.Thread(target=self._thumb_worker, daemon=True).start()
        self.disconnect()   # show the disconnected placeholder until Connect

    # ---- icons ------------------------------------------------------------
    def _build_icons(self):
        for cat, col in CAT_COLOR.items():
            self._icons[cat] = self._make_icon(cat, col)

    def _make_icon(self, cat, color):
        s = 40
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
        if cat in ("folder", "drive"):
            d.rounded_rectangle((4, 12, 36, 33), radius=4, fill=rgb + (255,))
            d.rounded_rectangle((4, 8, 20, 15), radius=3, fill=rgb + (255,))
        else:
            d.rounded_rectangle((7, 4, 33, 36), radius=5, fill=rgb + (255,))
            d.polygon([(26, 4), (33, 11), (26, 11)], fill=(255, 255, 255, 120))
            label = {"image": "IMG", "video": "VID", "audio": "AUD",
                     "archive": "ZIP", "doc": "DOC", "exe": "EXE",
                     "other": ""}.get(cat, "")
            if label:
                f = _font(10)
                try:
                    w = d.textlength(label, font=f)
                except Exception:
                    w = len(label) * 6
                d.text(((s - w) / 2, 17), label, fill=(255, 255, 255, 235), font=f)
        return ImageTk.PhotoImage(img)

    # ---- networking -------------------------------------------------------
    def _conn(self):
        c = socket.create_connection((self.host_ip, FILE_PORT), timeout=5)
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # connect fast (5s), but allow slow disk/large transfers afterwards so a
        # big upload/download doesn't trip the timeout mid-transfer.
        c.settimeout(120)
        return c

    def _set_status(self, text):
        self.tree.after(0, self.status.set, text)

    # ---- listing ----------------------------------------------------------
    def connect(self):
        """Re-enable and reload (used by the per-tab Connect button)."""
        self.connected = True
        self.refresh()

    def disconnect(self):
        """Clear the view and stop loading (per-tab Disconnect)."""
        self.connected = False
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._items.clear()
        self.pathvar.set("Disconnected")
        self.status.set("Disconnected \u2014 press Connect to browse this PC")

    def refresh(self):
        if not self.connected:
            return
        self._set_status("Loading\u2026")
        path = self.path
        threading.Thread(target=self._load, args=(path,), daemon=True).start()

    def _load(self, path):
        try:
            with self._conn() as s:
                send_msg(s, REQ, json.dumps({"op": "list", "path": path}))
                mtype, payload = recv_msg(s)
        except OSError as e:
            LOG.error("list failed on port %s: %s", FILE_PORT, e)
            msg = f"Can't reach the other PC on port {FILE_PORT}: {e}"
            self.tree.after(0, lambda: self._fail(msg))
            return
        if mtype == ERR:
            err = json.loads(payload).get("error", "error")
            LOG.error("list returned error: %s", err)
            self.tree.after(0, lambda: self._fail(err))
            return
        if mtype != META:
            LOG.error("list: unexpected reply type 0x%02x", mtype)
            self.tree.after(0, lambda: self._fail(
                "The other PC replied in a format this version doesn't "
                "understand \u2014 it's probably still on an older build. "
                "Let it finish updating, then hit \u21bb."))
            return
        try:
            data = json.loads(payload)
        except Exception as e:
            LOG.error("list: bad JSON: %s", e)
            msg = f"Bad reply from host: {e}"
            self.tree.after(0, lambda: self._fail(msg))
            return
        LOG.info("list ok: %d drives, %d entries",
                 len(data.get("drives", [])), len(data.get("entries", [])))
        # commit to this path only now that the listing succeeded
        self.tree.after(0, self._populate, data, path)

    def _fail(self, msg):
        try:
            self.pathvar.set("\u26a0 " + msg)
            self.status.set(msg)
        except tk.TclError:
            pass

    def _populate(self, data, path=None):
        if path is not None:
            self.path = path   # commit the now-confirmed folder
        self._gen += 1
        gen = self._gen
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self._items.clear()
        self._thumbs.clear()

        if not self.path:
            self.pathvar.set("This PC")
            for drv in data.get("drives", []):
                e = {"name": drv, "dir": True, "size": 0, "drive": True}
                iid = self.tree.insert("", "end", text="  " + drv,
                                       image=self._icons["drive"],
                                       values=("Drive", ""))
                self._items[iid] = e
        else:
            self.pathvar.set(self.path)
            for e in data.get("entries", []):
                cat = _category(e["name"], e["dir"])
                ext = ("" if e["dir"] else
                       (e["name"].rsplit(".", 1)[-1].upper() if "." in e["name"]
                        else ""))
                typ = "Folder" if e["dir"] else (ext or "File")
                size = "" if e["dir"] else _human(e["size"])
                iid = self.tree.insert("", "end", text="  " + e["name"],
                                       image=self._icons[cat],
                                       values=(typ, size))
                self._items[iid] = e
                if cat == "image":
                    full = os.path.join(self.path, e["name"])
                    self._tq.put((gen, iid, full))
        n = len(self._items)
        self._set_status(f"{n} item{'' if n == 1 else 's'}" if n else "(empty)")

    # ---- thumbnails -------------------------------------------------------
    def _thumb_worker(self):
        while self._alive:
            try:
                gen, iid, path = self._tq.get(timeout=0.5)
            except queue.Empty:
                continue
            if gen != self._gen:
                continue
            try:
                with self._conn() as s:
                    send_msg(s, REQ, json.dumps({"op": "thumb", "path": path}))
                    mtype, payload = recv_msg(s)
                    if mtype != META:
                        continue
                    mt, blob = recv_msg(s)
                    if mt != DATA:
                        continue
                im = Image.open(io.BytesIO(blob))
                im.load()
                im.thumbnail((40, 40))
                photo = ImageTk.PhotoImage(im)
                self.tree.after(0, self._apply_thumb, gen, iid, photo)
            except Exception:
                continue

    def _apply_thumb(self, gen, iid, photo):
        if gen != self._gen or not self.tree.exists(iid):
            return
        self._thumbs[iid] = photo
        self.tree.item(iid, image=photo)

    # ---- navigation -------------------------------------------------------
    def _selected(self):
        sel = self.tree.selection()
        return self._items.get(sel[0]) if sel else None

    def _open_selected(self):
        e = self._selected()
        if not e:
            return
        if e["dir"]:
            target = e["name"] if e.get("drive") else os.path.join(self.path, e["name"])
            self._navigate(target)
        else:
            self._download()

    def _navigate(self, target):
        # Load `target` WITHOUT committing self.path — it's committed only once
        # the listing succeeds (see _load/_populate), so a failed folder can't
        # corrupt the current path and cascade.
        if not self.connected:
            return
        self._set_status("Loading\u2026")
        threading.Thread(target=self._load, args=(target,), daemon=True).start()

    def _up(self):
        if not self.path:
            return
        p = self.path.rstrip("\\")
        if len(p) == 2 and p.endswith(":"):
            target = ""
        else:
            parent = os.path.dirname(p)
            target = parent if parent else ""
        self._navigate(target)

    # ---- transfers --------------------------------------------------------
    def _download(self):
        e = self._selected()
        if not e or e["dir"] or self.busy:
            return
        remote = os.path.join(self.path, e["name"])
        dest = filedialog.asksaveasfilename(initialfile=e["name"])
        if not dest:
            return
        self.busy = True
        threading.Thread(target=self._dl, args=(remote, dest), daemon=True).start()

    def _dl(self, remote, dest):
        try:
            with self._conn() as s:
                send_msg(s, REQ, json.dumps({"op": "get", "path": remote}))
                mtype, payload = recv_msg(s)
                if mtype == ERR:
                    self._set_status(json.loads(payload).get("error", "error"))
                    return
                total = json.loads(payload).get("size", 0)
                got = 0
                with open(dest, "wb") as f:
                    while True:
                        mt, blob = recv_msg(s)
                        if mt == DATA:
                            f.write(blob)
                            got += len(blob)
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
            self._set_status("Open a folder first.")
            return
        local = filedialog.askopenfilename()
        if not local:
            return
        self.busy = True
        threading.Thread(target=self._ul, args=(local,), daemon=True).start()

    def _ul(self, local):
        name = os.path.basename(local)
        try:
            size = os.path.getsize(local)
            LOG.info("upload start: %r -> %r (%d bytes)", local,
                     os.path.join(self.path, name), size)
            with self._conn() as s:
                send_msg(s, REQ, json.dumps(
                    {"op": "put", "path": self.path, "name": name, "size": size}))
                # pre-flight: host confirms it can write here before we stream
                mtype, payload = recv_msg(s)
                if mtype == ERR:
                    err = json.loads(payload).get("error", "error")
                    LOG.error("upload rejected by host: %s", err)
                    self._set_status(f"Can't save there: {err}")
                    return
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
                    err = json.loads(payload).get("error", "error")
                    LOG.error("upload rejected by host: %s", err)
                    self._set_status(f"Host refused: {err}")
                    return
            LOG.info("upload ok: %s (%d bytes sent)", name, sent)
            self._set_status(f"Uploaded {name} ({_human(sent)})")
            self.tree.after(0, self.refresh)
        except Exception as e:
            LOG.exception("upload failed: %s", e)
            self._set_status(f"Upload failed: {e}")
        finally:
            self.busy = False


def _human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
