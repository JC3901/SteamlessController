"""One controller: its read loop, and what each state report turns into."""

import logging
import select
import struct
import threading
import time

from evdev import ecodes as e

from .bindings import PHYSICAL, PAD_TARGETS, parse_keys
from .controller import SteamController, REPORT_BATTERY_STATUS, is_state_report
from .hidraw import HidrawDevice

log = logging.getLogger(__name__)

BTN_STEAM, BTN_Y = 0x01, 0x08   # bytes 4 and 2: the power-off combination
TP_RT, TP_RT_CLICK = 0x20, 0x40   # byte 4
TP_LT, TP_LT_CLICK = 0x02, 0x04   # byte 5

PAD_PRESS_AREA = 1800      # contact area that counts as a press; the click bit misses most
PAD_PRESS_FRAMES = 2
POINTER_SENSITIVITY = 0.01125
SCROLL_SENSITIVITY = 0.02   # hi-res wheel units (120 = one notch) per pad unit, as on Windows
HAPTIC_TICK_DISTANCE = 6500.0
KEEPALIVE_SECONDS = 2.0
IDLE_SECONDS = 3.0


class _Press:
    def __init__(self):
        self.pressed, self.above, self.below = False, 0, 0

    def update(self, area, click_bit):
        if area >= PAD_PRESS_AREA or click_bit:
            self.above, self.below = self.above + 1, 0
        else:
            self.below, self.above = self.below + 1, 0
        if not self.pressed and self.above >= PAD_PRESS_FRAMES:
            self.pressed = True
        elif self.pressed and self.below >= PAD_PRESS_FRAMES:
            self.pressed = False
        return self.pressed


class _Pad:
    """One trackpad's movement state."""

    def __init__(self):
        self.touching = False
        self.prev = (0, 0)
        self.rem = [0.0, 0.0]
        self.tick_accum = 0.0
        self.press = _Press()
        self.was_pressed = False

    def reset(self):
        self.__init__()


PAD_KEY_CODES = [code for _, code in PAD_TARGETS.values() if isinstance(code, int)]
MOUSE_BUTTONS = {"BTN_LEFT": e.BTN_LEFT, "BTN_RIGHT": e.BTN_RIGHT, "BTN_MIDDLE": e.BTN_MIDDLE,
                 "BTN_SIDE": e.BTN_SIDE, "BTN_EXTRA": e.BTN_EXTRA}


def _resolve(action):
    """An action string -> (kind, payload) the processor can apply quickly."""
    kind, _, value = (action or "none").partition(":")
    if kind == "pad" and value in PAD_TARGETS:
        return ("pad", PAD_TARGETS[value][1])
    if kind == "key":
        codes = parse_keys(value)
        return ("key", tuple(codes)) if codes else ("none", None)
    if kind == "mouse":
        if value in MOUSE_BUTTONS:
            return ("mbtn", MOUSE_BUTTONS[value])
        if value in ("WHEEL_UP", "WHEEL_DOWN"):
            return ("wheel", 120 if value == "WHEEL_UP" else -120)
    return ("none", None)


class ReportProcessor:
    """Turns state reports into pad, keyboard, mouse and haptic output, through
    the active profile's bindings. No I/O of its own, so a test can drive it
    with fakes."""

    def __init__(self, sc, pad, mouse, settings, keyboard=None):
        self.sc, self.pad, self.mouse, self.settings = sc, pad, mouse, settings
        self.keyboard = keyboard
        self.left, self.right = _Pad(), _Pad()
        self.battery = None          # (percent, charge_state)
        self.live = frozenset()      # physical buttons held right now, for the window
        self._power_combo = False
        self._version = None
        self._table = {}
        self._modes = ("scroll", "mouse")
        self._prev_pressed = frozenset()

    def reset(self):
        self.left.reset()
        self.right.reset()
        self.mouse.release_all()
        self.pad.release_all()
        if self.keyboard:
            self.keyboard.release_all()
        self.live = frozenset()
        self._prev_pressed = frozenset()

    def _load_profile(self):
        version = getattr(self.settings, "version", 0)
        if version == self._version:
            return
        if self._version is not None:
            self.reset()             # a binding changed under a held button: let go of everything
        self._version = version
        prof = self.settings.profile
        self._table = {pid: _resolve(prof["buttons"].get(pid, "none")) for pid, *_ in PHYSICAL}
        self._modes = (prof.get("left_pad", "scroll"), prof.get("right_pad", "mouse"))

    def process(self, buf):
        if not buf:
            return
        if buf[0] == REPORT_BATTERY_STATUS and len(buf) >= 3:
            self.battery = (buf[2], buf[1])
            return
        if not is_state_report(buf[0]) or len(buf) < 18:
            return
        self._load_profile()
        buf = bytearray(buf)
        n = len(buf)

        # Addon: trackpads off — scrubbed from the report before anything
        # reads it, so a touch in progress reads as a lift.
        if not self.settings.trackpads:
            if n > 4: buf[4] &= ~(TP_RT | TP_RT_CLICK) & 0xFF
            if n > 5: buf[5] &= ~(TP_LT | TP_LT_CLICK) & 0xFF
            if n > 18: buf[18:min(n, 30)] = bytes(min(n, 30) - 18)

        # Which physical buttons are down.
        pressed = {pid for pid, _, _, bit in PHYSICAL if bit and buf[bit[0]] & bit[1]}
        pads = None
        if n >= 30:
            pads = struct.unpack_from("<hhHhhH", buf, 18)
            if self.left.press.update(pads[2], bool(buf[5] & TP_LT_CLICK)):
                pressed.add("LPAD_CLICK")
            if self.right.press.update(pads[5], bool(buf[4] & TP_RT_CLICK)):
                pressed.add("RPAD_CLICK")
            for pid, p, left in (("LPAD_CLICK", self.left, True), ("RPAD_CLICK", self.right, False)):
                down = pid in pressed
                if down != p.was_pressed:
                    p.was_pressed = down
                    self.sc.pulse_trackpad(left, True)

        # Steam + Y powers a wireless controller off, as in Steam.
        if "STEAM" in pressed and "Y" in pressed:
            if not self._power_combo and self.sc.transport != "wired":
                log.info("Steam + Y: powering the controller off")
                self.sc.power_off()
            self._power_combo = True
        elif "Y" not in pressed:
            self._power_combo = False
        self.live = frozenset(pressed)
        if self._power_combo:
            pressed -= {"STEAM", "Y"}

        # Bindings.
        pad_down, keys, mbtns = set(), set(), set()
        lt_full = rt_full = False
        for pid in pressed:
            kind, val = self._table.get(pid, ("none", None))
            if kind == "pad":
                if val == "LT":
                    lt_full = True
                elif val == "RT":
                    rt_full = True
                else:
                    pad_down.add(val)
            elif kind == "key":
                keys.update(val)
            elif kind == "mbtn":
                mbtns.add(val)
            elif kind == "wheel" and pid not in self._prev_pressed:
                self.mouse.scroll(val, 0)
        self._prev_pressed = frozenset(pressed)

        lt, rt, lx, ly, rx, ry = struct.unpack_from("<hhhhhh", buf, 6)
        state = {code: int(code in pad_down) for code in PAD_KEY_CODES}
        state[e.ABS_X] = lx
        state[e.ABS_Y] = max(-32768, min(32767, -ly))   # pad: up is +, evdev: up is -
        state[e.ABS_RX] = rx
        state[e.ABS_RY] = max(-32768, min(32767, -ry))
        state[e.ABS_Z] = 255 if lt_full else max(0, lt) >> 7
        state[e.ABS_RZ] = 255 if rt_full else max(0, rt) >> 7
        state[e.ABS_HAT0X] = int("DR" in pad_down) - int("DL" in pad_down)
        state[e.ABS_HAT0Y] = int("DD" in pad_down) - int("DU" in pad_down)
        for special in ("DU", "DD", "DL", "DR"):
            state.pop(special, None)
        self.pad.emit(state)
        if self.keyboard:
            self.keyboard.set_keys(keys)
        for code in MOUSE_BUTTONS.values():
            self.mouse.button(code, code in mbtns)

        if pads:
            lx_, ly_, _, rx_, ry_, _ = pads
            self._trackpad(self.right, False, bool(buf[4] & TP_RT), rx_, ry_, self._modes[1])
            self._trackpad(self.left, True, bool(buf[5] & TP_LT), lx_, ly_, self._modes[0])

    def _trackpad(self, p, left, touching, x, y, mode):
        if mode == "off":
            touching = False
        if touching and p.touching:
            dx, dy = x - p.prev[0], y - p.prev[1]
            if dx or dy:
                if mode == "scroll":
                    self._scroll(p, dx, dy)
                else:
                    self._pointer(p, dx, -dy)   # pad Y grows up, screen Y grows down
                p.tick_accum += (dx * dx + dy * dy) ** 0.5
                if p.tick_accum >= HAPTIC_TICK_DISTANCE:
                    if self.sc.tick_trackpad(left):
                        p.tick_accum = 0.0
                    else:
                        p.tick_accum = HAPTIC_TICK_DISTANCE
        elif not touching:
            p.tick_accum = 0.0
            p.rem = [0.0, 0.0]
        if touching:
            p.prev = (x, y)
        p.touching = touching

    def _pointer(self, p, dx, dy):
        s = POINTER_SENSITIVITY * self.settings.pointer_speed / 100.0
        fx, fy = dx * s + p.rem[0], dy * s + p.rem[1]
        ix, iy = int(fx), int(fy)
        p.rem = [fx - ix, fy - iy]
        self.mouse.move(ix, iy)

    def _scroll(self, p, dx, dy):
        if self.settings.natural_scroll:
            dx, dy = -dx, -dy
        s = SCROLL_SENSITIVITY * self.settings.scroll_speed / 100.0
        # Wheel-up is positive on Linux as on Windows, and the pad's Y grows
        # upward, so with natural scrolling a thumb moving up scrolls the page
        # down — the content follows the thumb, as on a touchscreen.
        fy, fx = dy * s + p.rem[1], dx * s + p.rem[0]
        iy, ix = int(fy), int(fx)
        p.rem = [fx - ix, fy - iy]
        self.mouse.scroll(iy, ix)


class Slot:
    """An open controller interface and its read thread."""

    def __init__(self, candidate, index, settings, make_pad, mouse, on_change, keyboard=None):
        self.candidate = candidate
        self.index = index
        self.settings = settings
        self.on_change = on_change
        self.dev = HidrawDevice(candidate.node)
        self.sc = SteamController(self.dev, candidate.transport, lambda: settings.haptics)
        self._make_pad = make_pad
        self.mouse = mouse
        self.keyboard = keyboard
        self.pad = None
        self.proc = None
        self.active = False          # producing state reports, lizard mode off
        self.dead = False
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"slot-{candidate.sysname}")
        self._thread.start()

    @property
    def battery(self):
        return self.proc.battery if self.proc else None

    @property
    def live(self):
        return self.proc.live if self.proc and self.active else frozenset()

    def stop(self):
        self._running = False
        self._thread.join(timeout=2)

    def _activate(self):
        if self.pad is None:
            self.pad = self._make_pad(self.index, self.sc.set_rumble)
            self.proc = ReportProcessor(self.sc, self.pad, self.mouse, self.settings, self.keyboard)
        self.sc.disable_lizard_mode()
        self.active = True
        log.info("%s (%s): controller active", self.candidate.node, self.candidate.transport)
        self.on_change()

    def _deactivate(self, reason):
        if not self.active:
            return
        self.active = False
        if self.proc:
            self.proc.reset()
        log.info("%s: %s", self.candidate.node, reason)
        self.on_change()

    def _loop(self):
        last_report = 0.0
        last_keepalive = 0.0
        try:
            while self._running:
                r, _, _ = select.select([self.dev.fd], [], [], 0.1)
                now = time.monotonic()
                if r:
                    data = self.dev.read(64)
                    if data:
                        if is_state_report(data[0]):
                            last_report = now
                            if not self.active:
                                self._activate()
                                last_keepalive = now
                        if self.active:
                            self.proc.process(data)
                if self.active:
                    if now - last_report > IDLE_SECONDS:
                        self._deactivate("no input for a while (asleep or out of range)")
                    elif now - last_keepalive > KEEPALIVE_SECONDS:
                        last_keepalive = now
                        try:
                            self.sc.keepalive()
                        except OSError as ex:
                            log.warning("%s: keepalive failed: %s", self.candidate.node, ex)
        except OSError as ex:
            log.info("%s: closed (%s)", self.candidate.node, ex)
            self.dead = True
        except Exception:
            # Anything else ends this slot too; the manager drops it and opens
            # the controller afresh on its next scan.
            log.exception("%s: read loop failed", self.candidate.node)
            self.dead = True
            self._hand_back = True
        finally:
            self._shutdown()

    def _shutdown(self):
        was_active = self.active
        self.active = False
        if self.proc:
            self.proc.reset()
        if was_active and (not self.dead or getattr(self, "_hand_back", False)):
            self.sc.enable_lizard_mode()
        self.sc.close()
        self.dev.close()
        if self.pad:
            self.pad.close()
            self.pad = None
        self.on_change()
