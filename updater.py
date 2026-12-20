"""Auto-update from GitHub Releases, checked every 10 minutes.

GitHub Actions builds LanLink.exe on each push and publishes a release tagged
with version.py's version. This module polls the 'latest release', and if its
tag is newer than the running build, downloads the new LanLink.exe and swaps it
in on a quick restart (via a throwaway .bat). Running from source, it just skips
the swap — there's no binary to replace.
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

from version import __version__

_restart_guard = None     # optional callable -> True if it's OK to restart now


def set_restart_guard(fn):
    global _restart_guard
    _restart_guard = fn


def _marker_path():
    return os.path.join(os.path.dirname(sys.executable), ".bc_launched")


def mark_launched():
    """Called very early at startup so the updater's rollback can tell that a
    freshly-installed build actually ran (a DLL crash never gets this far)."""
    if not getattr(sys, "frozen", False):
        return
    try:
        with open(_marker_path(), "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass


_mutex = None


def acquire_single_instance():
    """True if we're the only instance; False if another is already running
    (so the duplicate can exit and not fight over the ports)."""
    if not getattr(sys, "frozen", False):
        return True
    try:
        import ctypes
        global _mutex
        _mutex = ctypes.windll.kernel32.CreateMutexW(None, False,
                                                     "BiggieConnect_singleton")
        if not _mutex:
            return True
        return ctypes.windll.kernel32.GetLastError() != 183  # ALREADY_EXISTS
    except Exception:
        return True


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _is_fullscreen():
    """True if a full-screen app (e.g. a game) is in the foreground — don't
    interrupt it with an update restart."""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return False
        shell = u.GetShellWindow()
        desktop = u.GetDesktopWindow()
        if hwnd in (shell, desktop):
            return False
        rect = _RECT()
        u.GetWindowRect(hwnd, ctypes.byref(rect))
        sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        return (rect.right - rect.left) >= sw and (rect.bottom - rect.top) >= sh
    except Exception:
        return False

REPO = "L3TH7L420/LanLink-app"      # owner/repo — where releases are published
CHECK_SECONDS = 600                 # every 10 minutes
FIRST_DELAY = 4                     # first check almost right after launch
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
VERSION = __version__               # exposed for the UI

# Remember whether we're running as the host, so an auto-update relaunches in
# the same role no matter how the app was originally started.
_host_mode = "--host" in sys.argv


def set_host_mode(on):
    global _host_mode
    _host_mode = bool(on)


def start(log=print):
    threading.Thread(target=_loop, args=(log,), daemon=True).start()


def _loop(log):
    # First check almost right after launch (covers startup + first-open),
    # then every 10 minutes.
    try:
        cleanup()
    except Exception:
        pass
    time.sleep(FIRST_DELAY)
    while True:
        try:
            _check(log)
        except Exception as e:
            log(f"update check failed: {e}")
        time.sleep(CHECK_SECONDS)


def _ver_tuple(v):
    return tuple(int(x) for x in str(v).strip().lstrip("v").split(".") if x.isdigit())


def _safe_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def cleanup():
    """Delete leftovers from past updates: the backup folder, the extraction
    staging folder, and the downloaded zip."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import shutil
        app_dir = os.path.dirname(sys.executable)
        parent = os.path.dirname(app_dir)
        for p in (app_dir + ".bak",
                  os.path.join(parent, "bc_staging"),
                  os.path.join(parent, "bc_update.zip")):
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.exists(p):
                _safe_remove(p)
    except Exception:
        pass


def _latest():
    """Return (tag, asset_dict_or_None) for the latest release, or ('', None)."""
    req = urllib.request.Request(
        API_LATEST,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "LanLink"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    tag = data.get("tag_name", "")
    asset = next((a for a in data.get("assets", [])
                  if a.get("name", "").lower() == "biggieconnect.zip"), None)
    return tag, asset


def _check(log):
    tag, asset = _latest()
    if not tag or _ver_tuple(tag) <= _ver_tuple(__version__) or not asset:
        return
    # Don't interrupt a full-screen game or an active control session.
    if _is_fullscreen() or (_restart_guard and not _restart_guard()):
        log(f"{tag} ready; deferring (busy)")
        return
    log(f"New version {tag} available — updating…")
    _download_and_swap(asset["browser_download_url"], asset.get("size"), log)


def check_now(status_cb=lambda s: None):
    """Manual 'Check for updates' — reports a short status string back."""
    def run():
        try:
            tag, asset = _latest()
            if not tag:
                status_cb("Couldn't read releases")
            elif _ver_tuple(tag) <= _ver_tuple(__version__):
                status_cb(f"Up to date ({__version__})")
            elif not getattr(sys, "frozen", False):
                status_cb(f"{tag} available \u2014 run the built .exe to auto-update")
            elif not asset:
                status_cb(f"{tag} available (no .exe on the release)")
            else:
                status_cb(f"Updating to {tag}\u2026")
                ok = _download_and_swap(asset["browser_download_url"],
                                        asset.get("size"), lambda m: None)
                if ok is False:
                    status_cb("Download was incomplete \u2014 try again")
        except Exception as e:
            msg = str(e)
            if "404" in msg:
                status_cb("Can't reach releases (is the repo public?)")
            else:
                status_cb(f"Check failed: {msg}")
    threading.Thread(target=run, daemon=True).start()


def _download_and_swap(url, expected_size, log):
    if not getattr(sys, "frozen", False):
        return  # running from source: nothing to swap
    import shutil
    import tempfile
    import zipfile

    exe = sys.executable
    exe_name = os.path.basename(exe)
    app_dir = os.path.dirname(exe)            # ...\BiggieConnect
    parent = os.path.dirname(app_dir)
    zpath = os.path.join(parent, "bc_update.zip")
    staging = os.path.join(parent, "bc_staging")

    # 1) download the new one-folder build as a zip
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BiggieConnect"})
        with urllib.request.urlopen(req, timeout=300) as r, open(zpath, "wb") as f:
            shutil.copyfileobj(r, f, 256 * 1024)
    except Exception as e:
        log(f"download failed: {e}")
        _safe_remove(zpath)
        return False

    # 2) verify it's complete and actually a zip
    if expected_size and os.path.getsize(zpath) != expected_size:
        log("zip download incomplete; discarding")
        _safe_remove(zpath)
        return False
    try:
        with open(zpath, "rb") as fh:
            if fh.read(2) != b"PK":
                log("downloaded file is not a zip; discarding")
                _safe_remove(zpath)
                return False
    except OSError:
        _safe_remove(zpath)
        return False

    # 3) extract to staging
    try:
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(staging)
    except Exception as e:
        log(f"extract failed: {e}")
        shutil.rmtree(staging, ignore_errors=True)
        _safe_remove(zpath)
        return False

    # 4) find the extracted app folder (contains BiggieConnect.exe)
    new_app = os.path.join(staging, "BiggieConnect")
    if not os.path.isfile(os.path.join(new_app, exe_name)):
        new_app = None
        for root, _dirs, files in os.walk(staging):
            if exe_name in files:
                new_app = root
                break
        if not new_app:
            log("new build not found inside zip")
            return False

    # 5) hand off to a self-healing folder swap (runs from TEMP, not inside the
    #    folder being replaced). Rolls back if the new build doesn't signal it ran.
    relaunch_args = "--host --min" if _host_mode else ""
    bak = app_dir + ".bak"
    marker = _marker_path()                   # app_dir\.bc_launched
    bat = os.path.join(tempfile.gettempdir(), "bc_update.bat")
    with open(bat, "w") as f:
        f.write(
            "@echo off\r\n"
            "ping 127.0.0.1 -n 3 >nul\r\n"
            f'taskkill /im "{exe_name}" /f >nul 2>&1\r\n'
            "ping 127.0.0.1 -n 4 >nul\r\n"
            f'if exist "{bak}" rmdir /s /q "{bak}" >nul 2>&1\r\n'
            f'move "{app_dir}" "{bak}" >nul 2>&1\r\n'
            f'move "{new_app}" "{app_dir}" >nul 2>&1\r\n'
            f'start "" "{exe}" {relaunch_args}\r\n'
            "for /l %%i in (1,1,30) do (\r\n"
            f'  if exist "{marker}" goto ok\r\n'
            "  ping 127.0.0.1 -n 2 >nul\r\n"
            ")\r\n"
            ":ok\r\n"
            f'if not exist "{marker}" (\r\n'
            f'  taskkill /im "{exe_name}" /f >nul 2>&1\r\n'
            f'  if exist "{app_dir}" rmdir /s /q "{app_dir}" >nul 2>&1\r\n'
            f'  move "{bak}" "{app_dir}" >nul 2>&1\r\n'
            f'  start "" "{exe}" {relaunch_args}\r\n'
            ") else (\r\n"
            f'  rmdir /s /q "{bak}" >nul 2>&1\r\n'
            f'  rmdir /s /q "{staging}" >nul 2>&1\r\n'
            f'  del /f /q "{zpath}" >nul 2>&1\r\n'
            ")\r\n"
            'del "%~f0"\r\n'
        )
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)  # no window
    os._exit(0)
