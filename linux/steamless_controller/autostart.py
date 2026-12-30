"""Start on login, through the XDG autostart folder (KDE, GNOME and others)."""

import os

AUTOSTART = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                         "autostart", "steamless-controller.desktop")

ENTRY = """[Desktop Entry]
Type=Application
Name=SteamlessController
Comment=Use the Steam Controller without Steam
Exec=steamless-controller --hidden
Icon=steamless-controller
Terminal=false
X-GNOME-Autostart-enabled=true
"""


def autostart_enabled():
    return os.path.exists(AUTOSTART)


def set_autostart(on):
    if on:
        os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
        with open(AUTOSTART, "w") as f:
            f.write(ENTRY)
    elif os.path.exists(AUTOSTART):
        os.remove(AUTOSTART)
