"""Button remapping: which physical buttons exist, what they can be bound to,
and the default layout.

An action is a string:
  "none"                      nothing
  "pad:A"                     an Xbox pad button (see PAD_TARGETS)
  "key:KEY_SPACE"             a keyboard key; "key:KEY_LEFTCTRL+KEY_C" for a combination
  "mouse:BTN_LEFT"            a mouse button
"""

from evdev import ecodes as e

# id, label, group, (report byte, bit) or None for the pad clicks, which are
# worked out from contact area instead of a bit.
PHYSICAL = [
    ("A", "A", "Face buttons", (2, 0x01)),
    ("B", "B", "Face buttons", (2, 0x02)),
    ("X", "X", "Face buttons", (2, 0x04)),
    ("Y", "Y", "Face buttons", (2, 0x08)),
    ("LB", "Left bumper", "Bumpers and triggers", (4, 0x08)),
    ("RB", "Right bumper", "Bumpers and triggers", (3, 0x02)),
    ("LT_FULL", "Left trigger, fully pulled", "Bumpers and triggers", (5, 0x08)),
    ("RT_FULL", "Right trigger, fully pulled", "Bumpers and triggers", (4, 0x80)),
    ("DPAD_UP", "D-pad up", "D-pad", (3, 0x20)),
    ("DPAD_DOWN", "D-pad down", "D-pad", (3, 0x04)),
    ("DPAD_LEFT", "D-pad left", "D-pad", (3, 0x10)),
    ("DPAD_RIGHT", "D-pad right", "D-pad", (3, 0x08)),
    ("LS", "Left stick click", "Sticks", (3, 0x80)),
    ("RS", "Right stick click", "Sticks", (2, 0x20)),
    ("VIEW", "View  ⧉", "Menu buttons", (3, 0x40)),
    ("MENU", "Menu  ≡", "Menu buttons", (2, 0x40)),
    ("STEAM", "Steam", "Menu buttons", (4, 0x01)),
    ("QAM", "Quick access  …", "Menu buttons", (2, 0x10)),
    ("L4", "L4 (upper left)", "Back buttons", (4, 0x02)),
    ("L5", "L5 (lower left)", "Back buttons", (4, 0x04)),
    ("R4", "R4 (upper right)", "Back buttons", (2, 0x80)),
    ("R5", "R5 (lower right)", "Back buttons", (3, 0x01)),
    ("LPAD_CLICK", "Left trackpad press", "Trackpads", None),
    ("RPAD_CLICK", "Right trackpad press", "Trackpads", None),
]
PHYSICAL_IDS = [p[0] for p in PHYSICAL]
PHYSICAL_LABEL = {p[0]: p[1] for p in PHYSICAL}

# Xbox pad targets: id -> (label, evdev key code, or a special)
PAD_TARGETS = {
    "A": ("A", e.BTN_A), "B": ("B", e.BTN_B), "X": ("X", e.BTN_X), "Y": ("Y", e.BTN_Y),
    "LB": ("Left bumper", e.BTN_TL), "RB": ("Right bumper", e.BTN_TR),
    "LT": ("Left trigger", "LT"), "RT": ("Right trigger", "RT"),
    "BACK": ("View / Back", e.BTN_SELECT), "START": ("Menu / Start", e.BTN_START),
    "GUIDE": ("Guide (Xbox button)", e.BTN_MODE),
    "L3": ("Left stick click", e.BTN_THUMBL), "R3": ("Right stick click", e.BTN_THUMBR),
    "DPAD_UP": ("D-pad up", "DU"), "DPAD_DOWN": ("D-pad down", "DD"),
    "DPAD_LEFT": ("D-pad left", "DL"), "DPAD_RIGHT": ("D-pad right", "DR"),
}

MOUSE_TARGETS = {
    "BTN_LEFT": "Left click", "BTN_RIGHT": "Right click", "BTN_MIDDLE": "Middle click",
    "BTN_SIDE": "Back (side button)", "BTN_EXTRA": "Forward (side button)",
    "WHEEL_UP": "Scroll up", "WHEEL_DOWN": "Scroll down",
}

PAD_MODES = {"mouse": "Mouse pointer", "scroll": "Scroll wheel", "off": "Nothing"}

DEFAULT_BUTTONS = {
    "A": "pad:A", "B": "pad:B", "X": "pad:X", "Y": "pad:Y",
    "LB": "pad:LB", "RB": "pad:RB", "LT_FULL": "none", "RT_FULL": "none",
    "DPAD_UP": "pad:DPAD_UP", "DPAD_DOWN": "pad:DPAD_DOWN",
    "DPAD_LEFT": "pad:DPAD_LEFT", "DPAD_RIGHT": "pad:DPAD_RIGHT",
    "LS": "pad:L3", "RS": "pad:R3", "VIEW": "pad:BACK", "MENU": "pad:START",
    "STEAM": "pad:GUIDE", "QAM": "none",
    "L4": "none", "L5": "none", "R4": "none", "R5": "none",
    "LPAD_CLICK": "mouse:BTN_RIGHT", "RPAD_CLICK": "mouse:BTN_LEFT",
}


def default_profile():
    return {"buttons": dict(DEFAULT_BUTTONS), "left_pad": "scroll", "right_pad": "mouse"}


def key_name(code):
    names = e.KEY.get(code)
    if isinstance(names, (list, tuple)):
        names = names[0]
    return names or f"KEY_{code}"


def pretty_key(name):
    special = {"LEFTCTRL": "Ctrl", "RIGHTCTRL": "Right Ctrl", "LEFTSHIFT": "Shift",
               "RIGHTSHIFT": "Right Shift", "LEFTALT": "Alt", "RIGHTALT": "AltGr",
               "LEFTMETA": "Meta", "RIGHTMETA": "Right Meta", "ESC": "Esc",
               "ENTER": "Enter", "SPACE": "Space", "BACKSPACE": "Backspace", "TAB": "Tab",
               "PAGEUP": "Page Up", "PAGEDOWN": "Page Down", "CAPSLOCK": "Caps Lock",
               "VOLUMEUP": "Volume Up", "VOLUMEDOWN": "Volume Down", "MUTE": "Mute",
               "PLAYPAUSE": "Play/Pause", "NEXTSONG": "Next Track", "PREVIOUSSONG": "Previous Track",
               "SYSRQ": "Print Screen", "GRAVE": "`", "MINUS": "-", "EQUAL": "=",
               "LEFTBRACE": "[", "RIGHTBRACE": "]", "SEMICOLON": ";", "APOSTROPHE": "'",
               "BACKSLASH": "\\", "COMMA": ",", "DOT": ".", "SLASH": "/"}
    n = name[4:] if name.startswith("KEY_") else name
    return special.get(n, n.title() if len(n) > 1 else n)


def describe(action):
    """What a binding button shows."""
    if not action or action == "none":
        return "Nothing"
    kind, _, value = action.partition(":")
    if kind == "pad":
        return "Xbox " + PAD_TARGETS.get(value, (value,))[0]
    if kind == "mouse":
        return "Mouse " + MOUSE_TARGETS.get(value, value).lower()
    if kind == "key":
        return " + ".join(pretty_key(k) for k in value.split("+"))
    return action


def parse_keys(value):
    codes = []
    for name in value.split("+"):
        code = e.ecodes.get(name)
        if isinstance(code, int):
            codes.append(code)
    return codes


def all_key_codes():
    """Every key the virtual keyboard can press."""
    return sorted({c for c in e.KEY if isinstance(c, int) and 1 <= c <= 248})
