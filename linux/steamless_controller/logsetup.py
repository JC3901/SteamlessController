"""Log file, kept small: ~/.local/state/steamless-controller/log.txt"""

import logging
import logging.handlers
import os

STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
                         "steamless-controller")
LOG_PATH = os.path.join(STATE_DIR, "log.txt")


def setup(verbose=False):
    os.makedirs(STATE_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handlers = [logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=512 * 1024, backupCount=1),
                logging.StreamHandler()]
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    for h in handlers:
        h.setFormatter(fmt)
        root.addHandler(h)
