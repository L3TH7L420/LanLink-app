"""Windows 'run at startup' toggle for Host mode.

Uses the per-user Run key (HKCU\\...\\Run) — no admin rights needed. When
enabled, Windows launches LanLink with '--host --min' at login, so your
second PC boots straight into a minimized, waiting host.
"""
import os
import sys

try:
    import winreg  # Windows only
except ImportError:
    winreg = None

APP_NAME = "BiggieConnect"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _launch_command():
    """Command Windows should run at startup."""
    if getattr(sys, "frozen", False):
        # Packaged as a PyInstaller .exe — sys.executable is the exe itself.
        return f'"{sys.executable}" --host --min'
    # Running from source — relaunch this script through Python.
    script = os.path.abspath(sys.argv[0])
    return f'"{sys.executable}" "{script}" --host --min'


def is_enabled():
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(value)
    except FileNotFoundError:
        return False


def set_enabled(enable):
    """Add or remove the startup entry. Returns True on success."""
    if winreg is None:
        return False
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _launch_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
    return True
