"""Small persistent settings store (JSON in %APPDATA%\\LanLink\\settings.json).
Keeps things like the Game-mode hotkey so changes survive restarts.
"""
import json
import os

_DEFAULTS = {"game_hotkey": "F10", "role": "", "firewall_done": False,
             "firewall_path": ""}


def _path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "LanLink")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = os.path.expanduser("~")
    return os.path.join(folder, "settings.json")


def load():
    data = {}
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        pass
    out = dict(_DEFAULTS)
    for k in _DEFAULTS:
        if k in data:
            out[k] = data[k]
    return out


def save(settings):
    try:
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump(settings, f)
    except OSError:
        pass
