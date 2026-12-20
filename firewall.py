"""Auto-allow BiggieConnect through Windows Firewall (host side).

On the host's first run we add an inbound 'allow' rule for this program so the
viewer can reach it, instead of making the user dig through Control Panel.
Adding a firewall rule needs admin, so this triggers one UAC prompt (the user
clicks Yes once); after that it's remembered and never asked again.
"""
import ctypes
import os
import sys
import tempfile


def ensure_allowed(mark_done):
    # Only meaningful for the packaged .exe on Windows.
    if os.name != "nt" or not getattr(sys, "frozen", False):
        mark_done()
        return
    exe = sys.executable
    bat = os.path.join(tempfile.gettempdir(), "_bc_firewall.bat")
    try:
        with open(bat, "w") as f:
            f.write("@echo off\r\n")
            f.write('netsh advfirewall firewall delete rule '
                    'name="BiggieConnect" >nul 2>&1\r\n')
            f.write('netsh advfirewall firewall add rule name="BiggieConnect" '
                    f'dir=in action=allow program="{exe}" enable=yes '
                    'profile=private,domain,public >nul 2>&1\r\n')
            f.write('del "%~f0"\r\n')
        # Elevate once (UAC); runs hidden. r > 32 means the user accepted.
        ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", f'/c "{bat}"', None, 0)
    except Exception:
        pass
    mark_done()
