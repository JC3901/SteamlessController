"""One controller: its read loop, and what each state report turns into."""

import logging
import select
import struct
import threading
import time

from evdev import ecodes as e

from .controller import SteamController, REPORT_BATTERY_STATUS, is_state_report
from .hidraw import HidrawDevice

log = logging.getLogger(__name__)

# State report byte 2..5 button bits (see SteamController.h in the Windows app)
B2 = {0x01: e.BTN_A, 0x02: e.BTN_B, 0x04: e.BTN_X, 0x08: e.BTN_Y,
      0x20: e.BTN_THUMBR, 0x40: e.BTN_START}
B3 = {0x02: e.BTN_TR, 0x40: e.BTN_SELECT, 0x80: e.BTN_THUMBL}
B4 = {0x01: e.BTN_MODE, 0x08: e.BTN_TL}
DPAD_DN, DPAD_RT, DPAD_LT, DPAD_UP = 0x04, 0x08, 0x10, 0x20   # byte 3
BTN_STEAM, BTN_Y = 0x01, 0x08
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


class ReportProcessor:
    """Turns state reports into pad, mouse and haptic output. No I/O of its own,
    so it can be driven by a test with fakes."""

    def __init__(self, sc, pad, mouse, settings):
        self.sc, self.pad, self.mouse, self.settings = sc, pad, mouse, settings
        self.left, self.right = _Pad(), _Pad()
        self.battery = None          # (percent, charge_state)
        self._power_combo = False

    def reset(self):
        self.left.reset()
        self.right.reset()
        self.mouse.release_all()
        self.pad.release_all()

    def process(self, buf):
        if not buf:
            return
        if buf[0] == REPORT_BATTERY_STATUS and len(buf) >= 3:
            self.battery = (buf[2], buf[1])
            return
        if not is_state_report(buf[0]) or len(buf) < 18:
            return
        buf = bytearray(buf)
        n = len(buf)

        # Addon: trackpads off — scrubbed from the report before anything
        # reads it, so a touch in progress reads as a lift.
        if not self.settings.trackpads:
            if n > 4: buf[4] &= ~(TP_RT | TP_RT_CLICK) & 0xFF
            if n > 5: buf[5] &= ~(TP_LT | TP_LT_CLICK) & 0xFF
            if n > 18: buf[18:min(n, 30)] = bytes(min(n, 30) - 18)

        b2, b3, b4, b5 = buf[2], buf[3], buf[4], buf[5]

        # Steam + Y powers a wireless controller off, as in Steam.
        if b4 & BTN_STEAM and b2 & BTN_Y:
            if not self._power_combo and self.sc.transport != "wired":
                log.info("Steam + Y: powering the controller off")
                self.sc.power_off()
            self._power_combo = True
        elif not b2 & BTN_Y:
            self._power_combo = False

        lt, rt, lx, ly, rx, ry = struct.unpack_from("<hhhhhh", buf, 6)
        state = {code: int(bool(b2 & bit)) for bit, code in B2.items()}
        state.update({code: int(bool(b3 & bit)) for bit, code in B3.items()})
        state.update({code: int(bool(b4 & bit)) for bit, code in B4.items()})
        if self._power_combo:
            state[e.BTN_Y] = 0
            state[e.BTN_MODE] = 0
        state[e.ABS_X] = lx
        state[e.ABS_Y] = max(-32768, min(32767, -ly))   # pad: up is +, evdev: up is -
        state[e.ABS_RX] = rx
        state[e.ABS_RY] = max(-32768, min(32767, -ry))
        state[e.ABS_Z] = max(0, lt) >> 7
        state[e.ABS_RZ] = max(0, rt) >> 7
        state[e.ABS_HAT0X] = (1 if b3 & DPAD_RT else 0) - (1 if b3 & DPAD_LT else 0)
        state[e.ABS_HAT0Y] = (1 if b3 & DPAD_DN else 0) - (1 if b3 & DPAD_UP else 0)
        self.pad.emit(state)

        if n >= 30:
            lx_, ly_, larea, rx_, ry_, rarea = struct.unpack_from("<hhHhhH", buf, 18)
            self._trackpad(self.right, left=False, touching=bool(b4 & TP_RT),
                           click=bool(b4 & TP_RT_CLICK), x=rx_, y=ry_, area=rarea)
            self._trackpad(self.left, left=True, touching=bool(b5 & TP_LT),
                           click=bool(b5 & TP_LT_CLICK), x=lx_, y=ly_, area=larea)

    def _trackpad(self, p, left, touching, click, x, y, area):
        pressed = p.press.update(area, click)
        if pressed != p.was_pressed:
            p.was_pressed = pressed
            self.sc.pulse_trackpad(left, True)
            # Right pad click = left button, left pad click = right button.
            self.mouse.button(e.BTN_RIGHT if left else e.BTN_LEFT, pressed)

        if touching and p.touching:
            dx, dy = x - p.prev[0], y - p.prev[1]
            if dx or dy:
                if left:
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

    def __init__(self, candidate, index, settings, make_pad, mouse, on_change):
        self.candidate = candidate
        self.index = index
        self.settings = settings
        self.on_change = on_change
        self.dev = HidrawDevice(candidate.node)
        self.sc = SteamController(self.dev, candidate.transport, lambda: settings.haptics)
        self._make_pad = make_pad
        self.mouse = mouse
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

    def stop(self):
        self._running = False
        self._thread.join(timeout=2)

    def _activate(self):
        if self.pad is None:
            self.pad = self._make_pad(self.index, self.sc.set_rumble)
            self.proc = ReportProcessor(self.sc, self.pad, self.mouse, self.settings)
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
