"""Settings, kept in ~/.config/steamless-controller/settings.json.

Read from the controller threads and written from the tray, so every field is
a plain attribute read (atomic enough in CPython) and saving is explicit.
"""

import json
import os
import threading

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                          "steamless-controller")
CONFIG_PATH = os.path.join(CONFIG_DIR, "settings.json")

DEFAULTS = {
    "enabled": True,            # take the controller over at all
    "trackpads": True,          # addon: off = both pads ignored entirely
    "haptics": True,            # addon: off = no vibration of any kind
    "update_check": True,       # addon: check GitHub releases at launch
    "pause_for_steam": True,    # hand the controller to Steam while it runs
    "pointer_speed": 100,       # percent of the Windows app's built-in feel
    "scroll_speed": 100,
    "natural_scroll": True,
    "notifications": True,
}


class Settings:
    def __init__(self, path=CONFIG_PATH):
        self._path = path
        self._lock = threading.Lock()
        self._data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(self._path) as f:
                stored = json.load(f)
            for k, v in stored.items():
                if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                    self._data[k] = v
        except (OSError, ValueError):
            pass

    def save(self):
        with self._lock:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self._data, f, indent=2)
            os.replace(tmp, self._path)

    def __getattr__(self, name):
        data = self.__dict__.get("_data")
        if data is not None and name in data:
            return data[name]
        raise AttributeError(name)

    def set(self, name, value):
        if name not in DEFAULTS:
            raise KeyError(name)
        self._data[name] = value
        self.save()
