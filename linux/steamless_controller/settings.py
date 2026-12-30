"""Settings, kept in ~/.config/steamless-controller/settings.json.

Read from the controller threads and written from the tray, so every field is
a plain attribute read (atomic enough in CPython) and saving is explicit.
"""

import json
import os
import copy
import threading

from .bindings import default_profile, DEFAULT_BUTTONS, PAD_MODES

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
    "profiles": {"Default": default_profile()},
    "active_profile": "Default",
}


class Settings:
    def __init__(self, path=CONFIG_PATH):
        self._path = path
        self._lock = threading.Lock()
        self._data = copy.deepcopy(DEFAULTS)
        self.version = 0            # bumped on every change; the controller threads watch it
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
        self._repair_profiles()

    def _repair_profiles(self):
        """Fill in anything a stored profile is missing (a button added in a
        later version, say) and make sure the active one exists."""
        profiles = self._data["profiles"]
        if not profiles:
            profiles["Default"] = default_profile()
        for name, prof in list(profiles.items()):
            if not isinstance(prof, dict):
                prof = profiles[name] = default_profile()
            buttons = prof.get("buttons") if isinstance(prof.get("buttons"), dict) else {}
            prof["buttons"] = {k: buttons.get(k, v) if isinstance(buttons.get(k, v), str) else v
                               for k, v in DEFAULT_BUTTONS.items()}
            for side, default in (("left_pad", "scroll"), ("right_pad", "mouse")):
                if prof.get(side) not in PAD_MODES:
                    prof[side] = default
        if self._data["active_profile"] not in profiles:
            self._data["active_profile"] = next(iter(profiles))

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
        if name == "profiles":
            self._repair_profiles()
        self.version += 1
        self.save()

    @property
    def profile(self):
        """The active profile: {"buttons": {...}, "left_pad": ..., "right_pad": ...}"""
        return self._data["profiles"][self._data["active_profile"]]

    def update_profile(self, name, profile):
        profiles = copy.deepcopy(self._data["profiles"])
        profiles[name] = profile
        self.set("profiles", profiles)
