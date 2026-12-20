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
import tempfile
import threading
import time
import urllib.request

from version import __version__

_restart_guard = None     # optional callable -> True if it's OK to restart now

# If applying a given release fails this many times, stop retrying it (until a
# newer release appears or the user reinstalls). This is the hard stop that
# makes a self-update loop impossible.
MAX_ATTEMPTS = 2


def _state_dir():
    base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            or tempfile.gettempdir())
    d = os.path.join(base, "BiggieConnect")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def _state_path():
    # Lives OUTSIDE the app folder, so it survives the folder swap/rollback.
    return os.path.join(_state_dir(), "update_state.json")


def _load_state():
    try:
        with open(_state_path(), "r") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(st):
    try:
        with open(_state_path(), "w") as f:
            json.dump(st, f)
    except Exception:
        pass


def set_restart_guard(fn):
    global _restart_guard
    _restart_guard = fn


def _marker_path():
    return os.path.join(os.path.dirname(sys.executable), ".bc_launched")


def mark_launched():
    """Called very early at startup so the updater's rollback can tell that a
    freshly-installed build actually ran (a DLL crash never gets this far).

    Also clears the failed-attempt guard once we've actually reached (or passed)
    the version an update was aiming for — i.e. the update really landed."""
    if not getattr(sys, "frozen", False):
        return
    try:
        with open(_marker_path(), "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass
    # If we're now running the version a past update was trying to install
    # (or anything newer), that update succeeded — wipe the retry guard.
    try:
        st = _load_state()
        pend = st.get("pending")
        if pend and _ver_tuple(__version__) >= _ver_tuple(pend):
            st.pop("pending", None)
            st.pop("attempts", None)
            _save_state(st)
    except Exception:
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
FIRST_DELAY = 20                    # first check a short while after launch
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
    # Hard stop against update loops: if this exact release has already failed
    # to apply MAX_ATTEMPTS times, leave it alone until a newer one shows up or
    # the user reinstalls. (A newer tag gets its own fresh counter.)
    st = _load_state()
    attempts = st.get("attempts", {})
    done = int(attempts.get(tag, 0))
    if done >= MAX_ATTEMPTS:
        log(f"{tag} failed to install {done}x already — not retrying "
            f"(staying on {__version__}). Reinstall once to recover.")
        return
    # Don't interrupt a full-screen game or an active control session.
    if _is_fullscreen() or (_restart_guard and not _restart_guard()):
        log(f"{tag} ready; deferring (busy)")
        return
    # Record the attempt BEFORE swapping: the swap ends by killing us, so on a
    # rollback the restored old build reads this incremented count and knows to
    # back off instead of thrashing.
    attempts[tag] = done + 1
    st["attempts"] = attempts
    st["pending"] = tag
    _save_state(st)
    log(f"New version {tag} available — updating (attempt {done + 1}/{MAX_ATTEMPTS})…")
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
    swlog = os.path.join(_state_dir(), "logs", "update_swap.log")
    bat = os.path.join(tempfile.gettempdir(), "bc_update.bat")
    with open(bat, "w") as f:
        f.write(
            "@echo off\r\n"
            "setlocal enabledelayedexpansion\r\n"
            f'set "LOG={swlog}"\r\n'
            'echo(>>"%LOG%"\r\n'
            'echo ==== swap %date% %time% ====>>"%LOG%"\r\n'
            f'echo app_dir={app_dir}>>"%LOG%"\r\n'
            f'echo new_app={new_app}>>"%LOG%"\r\n'
            # give our own process a moment to exit, then make sure nothing is
            # still holding the exe/folder open.
            "ping 127.0.0.1 -n 3 >nul\r\n"
            f'taskkill /im "{exe_name}" /f >nul 2>&1\r\n'
            "ping 127.0.0.1 -n 4 >nul\r\n"
            f'if exist "{bak}" rmdir /s /q "{bak}" >nul 2>&1\r\n'
            # --- move the current folder aside (retry; it can stay locked for a
            #     while after the process dies, e.g. by Explorer or a sync client) ---
            "set MOVED=0\r\n"
            "for /l %%i in (1,1,25) do (\r\n"
            "  if !MOVED!==0 (\r\n"
            f'    move "{app_dir}" "{bak}" >nul 2>&1 && set MOVED=1\r\n'
            "    if !MOVED!==0 ping 127.0.0.1 -n 2 >nul\r\n"
            "  )\r\n"
            ")\r\n"
            'echo move-aside result=!MOVED!>>"%LOG%"\r\n'
            # couldn't move it -> abort safely, old build is untouched.
            "if !MOVED!==0 (\r\n"
            'echo ABORT: app folder stayed locked, could not move it aside>>"%LOG%"\r\n'
            f'  start "" "{exe}" {relaunch_args}\r\n'
            '  del "%~f0"\r\n'
            "  exit /b\r\n"
            ")\r\n"
            # --- move the new folder into place (retry) ---
            "set INST=0\r\n"
            "for /l %%i in (1,1,25) do (\r\n"
            "  if !INST!==0 (\r\n"
            f'    move "{new_app}" "{app_dir}" >nul 2>&1 && set INST=1\r\n'
            "    if !INST!==0 ping 127.0.0.1 -n 2 >nul\r\n"
            "  )\r\n"
            ")\r\n"
            'echo move-in result=!INST!>>"%LOG%"\r\n'
            # new folder didn't land -> put the old one back and relaunch it.
            "if !INST!==0 (\r\n"
            'echo ABORT: could not move new build into place; restoring old>>"%LOG%"\r\n'
            f'  if exist "{app_dir}" rmdir /s /q "{app_dir}" >nul 2>&1\r\n'
            f'  move "{bak}" "{app_dir}" >nul 2>&1\r\n'
            f'  start "" "{exe}" {relaunch_args}\r\n'
            '  del "%~f0"\r\n'
            "  exit /b\r\n"
            ")\r\n"
            # clear any stale launch marker so ONLY a genuine fresh launch counts
            f'del /f /q "{marker}" >nul 2>&1\r\n'
            'echo launching new build>>"%LOG%"\r\n'
            f'start "" "{exe}" {relaunch_args}\r\n'
            "for /l %%i in (1,1,40) do (\r\n"
            f'  if exist "{marker}" goto ok\r\n'
            "  ping 127.0.0.1 -n 2 >nul\r\n"
            ")\r\n"
            ":ok\r\n"
            f'if not exist "{marker}" (\r\n'
            # new build never signalled it ran -> roll back to the old one.
            'echo ROLLBACK: new build never signalled it started>>"%LOG%"\r\n'
            f'  taskkill /im "{exe_name}" /f >nul 2>&1\r\n'
            "  ping 127.0.0.1 -n 3 >nul\r\n"
            f'  if exist "{app_dir}" rmdir /s /q "{app_dir}" >nul 2>&1\r\n'
            f'  move "{bak}" "{app_dir}" >nul 2>&1\r\n'
            f'  start "" "{exe}" {relaunch_args}\r\n'
            ") else (\r\n"
            'echo SUCCESS: new build is running>>"%LOG%"\r\n'
            f'  rmdir /s /q "{bak}" >nul 2>&1\r\n'
            f'  rmdir /s /q "{staging}" >nul 2>&1\r\n'
            f'  del /f /q "{zpath}" >nul 2>&1\r\n'
            ")\r\n"
            'del "%~f0"\r\n'
        )
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)  # no window
    os._exit(0)
