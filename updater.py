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
    """Delete leftovers from past updates: staged exe, backups, update scripts,
    and stale PyInstaller _MEI temp folders from previous runs."""
    if not getattr(sys, "frozen", False):
        return
    try:
        folder = os.path.dirname(sys.executable)
        for n in os.listdir(folder):
            low = n.lower()
            if low in ("biggieconnect_new.exe", "_update.bat") or low.endswith(".bak"):
                _safe_remove(os.path.join(folder, n))
    except Exception:
        pass
    try:
        import shutil
        import tempfile
        tmp = tempfile.gettempdir()
        current = getattr(sys, "_MEIPASS", "")
        for n in os.listdir(tmp):
            if n.startswith("_MEI"):
                p = os.path.join(tmp, n)
                if p and p != current:
                    shutil.rmtree(p, ignore_errors=True)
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
                  if a.get("name", "").lower() == "biggieconnect.exe"), None)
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
    exe = sys.executable
    folder = os.path.dirname(exe)
    new_exe = os.path.join(folder, "BiggieConnect_new.exe")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BiggieConnect"})
        with urllib.request.urlopen(req, timeout=180) as r, open(new_exe, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
    except Exception as e:
        log(f"download failed: {e}")
        _safe_remove(new_exe)
        return False
    # Never install a partial/garbage file — that's what bricks the launch.
    if expected_size and os.path.getsize(new_exe) != expected_size:
        log("download incomplete; discarding")
        _safe_remove(new_exe)
        return False
    try:
        with open(new_exe, "rb") as fh:
            if fh.read(2) != b"MZ":        # valid Windows executables start with MZ
                log("downloaded file is not a valid .exe; discarding")
                _safe_remove(new_exe)
                return False
    except OSError:
        _safe_remove(new_exe)
        return False

    # Self-healing swap: back up the working exe, install the new one, launch it,
    # and if it doesn't come up within ~10s, roll back to the backup. So a bad
    # update can never leave a broken app or need a manual reinstall.
    relaunch_args = "--host --min" if _host_mode else ""
    exe_name = os.path.basename(exe)
    bak = exe + ".bak"
    marker = _marker_path()
    bat = os.path.join(folder, "_update.bat")
    # Flow: kill any stale instance (release the lock), back up the working exe,
    # install the new one, launch it, then wait up to ~60s for the new build to
    # signal it actually ran (it writes the marker very early). If it never
    # signals (DLL crash, AV, etc.), kill it and roll back to the backup.
    with open(bat, "w") as f:
        f.write(
            "@echo off\r\n"
            "ping 127.0.0.1 -n 3 >nul\r\n"
            f'taskkill /im "{exe_name}" /f >nul 2>&1\r\n'
            "ping 127.0.0.1 -n 4 >nul\r\n"
            f'del /f /q "{marker}" >nul 2>&1\r\n'
            f'if exist "{bak}" del /f /q "{bak}" >nul 2>&1\r\n'
            f'copy /y "{exe}" "{bak}" >nul 2>&1\r\n'
            f'move /y "{new_exe}" "{exe}" >nul 2>&1\r\n'
            f'start "" "{exe}" {relaunch_args}\r\n'
            "for /l %%i in (1,1,30) do (\r\n"
            f'  if exist "{marker}" goto ok\r\n'
            "  ping 127.0.0.1 -n 2 >nul\r\n"
            ")\r\n"
            ":ok\r\n"
            f'if not exist "{marker}" (\r\n'
            f'  taskkill /im "{exe_name}" /f >nul 2>&1\r\n'
            f'  copy /y "{bak}" "{exe}" >nul 2>&1\r\n'
            f'  start "" "{exe}" {relaunch_args}\r\n'
            ")\r\n"
            f'del /f /q "{bak}" >nul 2>&1\r\n'
            'del "%~f0"\r\n'
        )
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)  # no window
    os._exit(0)
