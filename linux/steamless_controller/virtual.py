"""The devices games and the desktop see: an Xbox 360 pad (with rumble) and a
mouse, both through uinput."""

import ctypes
import fcntl
import logging
import select
import threading
import time

from evdev import UInput, AbsInfo, ecodes as e
import evdev.ff as ff

log = logging.getLogger(__name__)

# uinput force-feedback handshake. Done by hand rather than through
# python-evdev's begin_upload, which never fills in the request id.
def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord("U") << 8) | nr


class _Erase(ctypes.Structure):
    _fields_ = [("request_id", ctypes.c_uint32), ("retval", ctypes.c_int32),
                ("effect_id", ctypes.c_uint32)]


_UP = ctypes.sizeof(ff.UInputUpload)
_ER = ctypes.sizeof(_Erase)
UI_BEGIN_FF_UPLOAD = _ioc(3, 200, _UP)
UI_END_FF_UPLOAD = _ioc(1, 201, _UP)
UI_BEGIN_FF_ERASE = _ioc(3, 202, _ER)
UI_END_FF_ERASE = _ioc(1, 203, _ER)
EV_UINPUT, UI_FF_UPLOAD, UI_FF_ERASE = 0x0101, 1, 2

STICK = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
TRIGGER = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
HAT = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)

PAD_BUTTONS = [e.BTN_A, e.BTN_B, e.BTN_X, e.BTN_Y, e.BTN_TL, e.BTN_TR, e.BTN_SELECT,
               e.BTN_START, e.BTN_MODE, e.BTN_THUMBL, e.BTN_THUMBR]


class VirtualPad:
    """Looks like a wired Xbox 360 pad (045e:028e), which every game, Proton and
    SDL already know. Rumble requests come back through `on_rumble(large, small)`
    with XInput-style 0-255 motor values."""

    def __init__(self, index, on_rumble):
        self.on_rumble = on_rumble
        self.ui = UInput(
            {e.EV_KEY: PAD_BUTTONS,
             e.EV_ABS: [(e.ABS_X, STICK), (e.ABS_Y, STICK), (e.ABS_RX, STICK), (e.ABS_RY, STICK),
                        (e.ABS_Z, TRIGGER), (e.ABS_RZ, TRIGGER),
                        (e.ABS_HAT0X, HAT), (e.ABS_HAT0Y, HAT)],
             e.EV_FF: [e.FF_RUMBLE]},
            name="Microsoft X-Box 360 pad", vendor=0x045E, product=0x028E, version=0x0114,
            bustype=e.BUS_USB, phys=f"steamless-controller/pad{index}", max_effects=16)
        self._effects = {}     # id -> (strong, weak, length_ms)
        self._playing = {}     # id -> end time (monotonic) or None
        self._last = (0, 0)
        self._state = {}
        self._running = True
        self._thread = threading.Thread(target=self._ff_loop, daemon=True, name=f"ff-pad{index}")
        self._thread.start()

    def close(self):
        self._running = False
        self._thread.join(timeout=1)
        try:
            self.ui.close()
        except OSError:
            pass

    def emit(self, state):
        """state: {code: value} for buttons (EV_KEY codes) and axes (EV_ABS codes).
        Only what changed is written."""
        changed = False
        for code, value in state.items():
            if self._state.get(code) == value:
                continue
            self._state[code] = value
            self.ui.write(e.EV_ABS if code < 0x100 else e.EV_KEY, code, value)
            changed = True
        if changed:
            self.ui.syn()

    def release_all(self):
        self.emit({code: 0 for code in self._state})

    # ---- force feedback ------------------------------------------------

    def _ff_loop(self):
        fd = self.ui.fd
        while self._running:
            r, _, _ = select.select([fd], [], [], 0.02)
            if r:
                try:
                    for ev in self.ui.read():
                        self._handle(ev)
                except (BlockingIOError, OSError):
                    pass
            self._update_rumble()

    def _handle(self, ev):
        if ev.type == EV_UINPUT and ev.code == UI_FF_UPLOAD:
            up = ff.UInputUpload()
            up.request_id = ev.value
            fcntl.ioctl(self.ui.fd, UI_BEGIN_FF_UPLOAD, up)
            eff = up.effect
            if eff.type == e.FF_RUMBLE:
                rumble = eff.u.ff_rumble_effect
                self._effects[eff.id] = (rumble.strong_magnitude, rumble.weak_magnitude,
                                         eff.ff_replay.length)
            up.retval = 0
            fcntl.ioctl(self.ui.fd, UI_END_FF_UPLOAD, up)
        elif ev.type == EV_UINPUT and ev.code == UI_FF_ERASE:
            er = _Erase(request_id=ev.value)
            fcntl.ioctl(self.ui.fd, UI_BEGIN_FF_ERASE, er)
            self._effects.pop(er.effect_id, None)
            self._playing.pop(er.effect_id, None)
            er.retval = 0
            fcntl.ioctl(self.ui.fd, UI_END_FF_ERASE, er)
        elif ev.type == e.EV_FF and ev.code in self._effects:
            if ev.value:
                length = self._effects[ev.code][2]
                self._playing[ev.code] = time.monotonic() + length / 1000.0 if length else None
            else:
                self._playing.pop(ev.code, None)

    def _update_rumble(self):
        now = time.monotonic()
        for eid, end in list(self._playing.items()):
            if end is not None and now >= end:
                del self._playing[eid]
        strong = weak = 0
        for eid in self._playing:
            s, w, _ = self._effects.get(eid, (0, 0, 0))
            strong, weak = max(strong, s), max(weak, w)
        motors = (strong >> 8, weak >> 8)
        if motors != self._last:
            self._last = motors
            try:
                self.on_rumble(*motors)
            except Exception:
                log.exception("rumble callback failed")


class VirtualMouse:
    """Trackpad pointer, scroll and clicks."""

    def __init__(self):
        self.ui = UInput(
            {e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_SIDE, e.BTN_EXTRA],
             e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL,
                        e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES]},
            name="SteamlessController Trackpad Mouse", vendor=0x28DE, product=0x13FF,
            bustype=e.BUS_VIRTUAL, phys="steamless-controller/mouse")
        self._wheel_rem = [0, 0]   # hi-res units not yet a whole notch (y, x)
        self._buttons = {}

    def close(self):
        try:
            self.release_all()
            self.ui.close()
        except OSError:
            pass

    def move(self, dx, dy):
        if dx:
            self.ui.write(e.EV_REL, e.REL_X, dx)
        if dy:
            self.ui.write(e.EV_REL, e.REL_Y, dy)
        if dx or dy:
            self.ui.syn()

    def scroll(self, vy, vx):
        """Hi-res wheel units, 120 per notch; whole notches go out as the
        classic events too, for apps that ignore hi-res."""
        wrote = False
        for i, (v, hi, lo) in enumerate(((vy, e.REL_WHEEL_HI_RES, e.REL_WHEEL),
                                         (vx, e.REL_HWHEEL_HI_RES, e.REL_HWHEEL))):
            if not v:
                continue
            self.ui.write(e.EV_REL, hi, v)
            self._wheel_rem[i] += v
            notches = int(self._wheel_rem[i] / 120)
            if notches:
                self._wheel_rem[i] -= notches * 120
                self.ui.write(e.EV_REL, lo, notches)
            wrote = True
        if wrote:
            self.ui.syn()

    def button(self, code, down):
        if self._buttons.get(code, False) == down:
            return
        self._buttons[code] = down
        self.ui.write(e.EV_KEY, code, 1 if down else 0)
        self.ui.syn()

    def release_all(self):
        for code, down in list(self._buttons.items()):
            if down:
                self.button(code, False)
        self._wheel_rem = [0, 0]


class VirtualKeyboard:
    """For buttons bound to keyboard keys."""

    def __init__(self, codes):
        self.ui = UInput({e.EV_KEY: list(codes)}, name="SteamlessController Keyboard",
                         vendor=0x28DE, product=0x13FE, bustype=e.BUS_VIRTUAL,
                         phys="steamless-controller/keyboard")
        self.down = set()

    def set_keys(self, wanted):
        """Press what is newly wanted, release what no longer is. Modifiers go
        down first and come up last, so Ctrl+C is Ctrl+C and not C then Ctrl."""
        mods = {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL, e.KEY_LEFTSHIFT, e.KEY_RIGHTSHIFT,
                e.KEY_LEFTALT, e.KEY_RIGHTALT, e.KEY_LEFTMETA, e.KEY_RIGHTMETA}
        release = self.down - wanted
        press = wanted - self.down
        if not release and not press:
            return
        for code in sorted(release, key=lambda c: c in mods):
            self.ui.write(e.EV_KEY, code, 0)
        for code in sorted(press, key=lambda c: c not in mods):
            self.ui.write(e.EV_KEY, code, 1)
        self.ui.syn()
        self.down = set(wanted)

    def release_all(self):
        self.set_keys(set())

    def close(self):
        try:
            self.release_all()
            self.ui.close()
        except OSError:
            pass
