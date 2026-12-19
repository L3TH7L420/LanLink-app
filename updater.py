"""Auto-update from GitHub Releases, checked every 10 minutes.

GitHub Actions builds LanLink.exe on each push and publishes a release tagged
with version.py's version. This module polls the 'latest release', and if its
tag is newer than the running build, downloads the new LanLink.exe and swaps it
in on a quick restart (via a throwaway .bat). Running from source, it just skips
the swap — there's no binary to replace.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

from version import __version__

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
    time.sleep(FIRST_DELAY)
    while True:
        try:
            _check(log)
        except Exception as e:
            log(f"update check failed: {e}")
        time.sleep(CHECK_SECONDS)


def _ver_tuple(v):
    return tuple(int(x) for x in str(v).strip().lstrip("v").split(".") if x.isdigit())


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
    log(f"New version {tag} available — updating…")
    _download_and_swap(asset["browser_download_url"], log)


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
                _download_and_swap(asset["browser_download_url"], lambda m: None)
        except Exception as e:
            msg = str(e)
            if "404" in msg:
                status_cb("Can't reach releases (is the repo public?)")
            else:
                status_cb(f"Check failed: {msg}")
    threading.Thread(target=run, daemon=True).start()


def _download_and_swap(url, log):
    if not getattr(sys, "frozen", False):
        return  # running from source: nothing to swap
    exe = sys.executable
    folder = os.path.dirname(exe)
    new_exe = os.path.join(folder, "LanLink_new.exe")
    req = urllib.request.Request(url, headers={"User-Agent": "LanLink"})
    with urllib.request.urlopen(req, timeout=120) as r, open(new_exe, "wb") as f:
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)

    # Relaunch in the same role it's running now (host stays host).
    relaunch_args = "--host --min" if _host_mode else ""
    bat = os.path.join(folder, "_update.bat")
    with open(bat, "w") as f:
        f.write(
            "@echo off\r\n"
            "ping 127.0.0.1 -n 3 >nul\r\n"             # wait for us to exit
            f'move /y "{new_exe}" "{exe}" >nul\r\n'
            f'start "" "{exe}" {relaunch_args}\r\n'
            'del "%~f0"\r\n'
        )
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)  # no window
    os._exit(0)
