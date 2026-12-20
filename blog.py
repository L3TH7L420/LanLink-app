"""Logging + crash-suppression for BiggieConnect.

Writes everything to a rotating log file (so errors can be read back instead of
guessed at), routes uncaught / thread / Tk-callback exceptions there instead of
to popup dialogs, and asks Windows not to show its error dialogs for this process.
"""
import logging
import logging.handlers
import os
import sys
import threading

_ready = False


def log_dir():
    base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            or os.path.expanduser("~"))
    d = os.path.join(base, "BiggieConnect", "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = os.path.expanduser("~")
    return d


def log_path():
    return os.path.join(log_dir(), "biggieconnect.log")


def _ver():
    try:
        from version import __version__
        return __version__
    except Exception:
        return "?"


def setup():
    global _ready
    if _ready:
        return log_path()
    _ready = True
    try:
        handler = logging.handlers.RotatingFileHandler(
            log_path(), maxBytes=512 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
    except Exception:
        pass

    def _excepthook(exc_type, exc, tb):
        logging.getLogger("uncaught").error("uncaught exception",
                                            exc_info=(exc_type, exc, tb))
    sys.excepthook = _excepthook

    try:
        def _thread_hook(args):
            logging.getLogger("thread").error(
                "thread exception",
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        threading.excepthook = _thread_hook
    except Exception:
        pass

    # Ask Windows not to pop its own error dialogs for this process.
    try:
        import ctypes
        # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    except Exception:
        pass

    logging.getLogger("boot").info(
        "==== BiggieConnect %s starting (frozen=%s, argv=%s) ====",
        _ver(), getattr(sys, "frozen", False), sys.argv[1:])
    return log_path()


def wire_tk(root):
    """Route Tk callback errors to the log instead of a traceback/dialog."""
    def report(exc, val, tb):
        logging.getLogger("tk").error("tk callback error", exc_info=(exc, val, tb))
    try:
        root.report_callback_exception = report
    except Exception:
        pass


def open_log():
    try:
        os.startfile(log_dir())
        return True
    except Exception:
        return False
