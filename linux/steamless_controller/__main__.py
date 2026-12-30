"""Entry point: steamless-controller [--verbose] [--no-tray]"""

import argparse
import fcntl
import logging
import os
import signal
import sys

from . import APP_NAME, BUILD_TAG
from .logsetup import setup as setup_logging, STATE_DIR
from .manager import Manager
from .settings import Settings

log = logging.getLogger("steamless_controller")


def _runtime_dir():
    d = os.environ.get("XDG_RUNTIME_DIR") or STATE_DIR
    os.makedirs(d, exist_ok=True)
    return d


def _show_request_path():
    return os.path.join(_runtime_dir(), "steamless-controller.show")


def _single_instance():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or STATE_DIR
    os.makedirs(runtime, exist_ok=True)
    lock = open(os.path.join(runtime, "steamless-controller.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return lock


def main(argv=None):
    ap = argparse.ArgumentParser(prog="steamless-controller", description=f"{APP_NAME} for Linux")
    ap.add_argument("--verbose", action="store_true", help="log more detail")
    ap.add_argument("--no-tray", action="store_true", help="run without a tray icon (Ctrl+C to stop)")
    ap.add_argument("--hidden", action="store_true", help="start in the tray without opening the window")
    args = ap.parse_args(argv)

    setup_logging(args.verbose)
    lock = _single_instance()
    if lock is None:
        # Already running: ask that copy to show its window, then leave.
        try:
            with open(_show_request_path(), "w") as f:
                f.write("show")
        except OSError:
            pass
        print("SteamlessController is already running; showing its window.", file=sys.stderr)
        return 0
    log.info("%s for Linux, build %s", APP_NAME, BUILD_TAG)

    settings = Settings()

    if args.no_tray:
        import threading
        stop = threading.Event()
        manager = Manager(settings)
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        manager.start()
        stop.wait()
        manager.stop()
        return 0

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from .tray import Tray

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("steamless-controller")
    app.setQuitOnLastWindowClosed(False)

    tray_ref = []
    manager = Manager(settings, on_change=lambda: tray_ref and tray_ref[0].notify_changed())
    tray_ref.append(Tray(app, settings, manager, show_window=not args.hidden))
    manager.start()

    # A second launch (from the app menu, say) leaves a note asking us to show the window.
    def check_show_request():
        path = _show_request_path()
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
            tray_ref[0].window.present()
    show_poll = QTimer()
    show_poll.timeout.connect(check_show_request)

    # Ctrl+C / logout: hand the controller back (lizard mode on) before leaving.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    show_poll.start(500)
    pump = QTimer()
    pump.timeout.connect(lambda: None)   # lets Python see signals while Qt runs
    pump.start(300)

    code = app.exec()
    manager.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
