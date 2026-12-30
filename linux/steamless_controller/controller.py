"""The 2026 Steam Controller's command protocol, ported from the Windows app's
src/steam/SteamController.cpp: lizard mode, keepalive, power-off, trackpad
haptics and the rumble model.
"""

import logging
import struct
import threading
import time

log = logging.getLogger(__name__)

# Feature report 0x01 carries commands: [0x01, cmd, payload_len, payload...], 64 bytes.
FEATURE_REPORT_CMD = 0x01
CMD_CLEAR_DIGITAL_MAPPINGS = 0x81   # lizard off
CMD_SET_DEFAULT_MAPPINGS = 0x85     # lizard on
CMD_SET_SETTINGS = 0x87
CMD_LOAD_DEFAULT_SETTINGS = 0x8E    # lizard on, second half
CMD_TURN_OFF_CONTROLLER = 0x9F

SETTING_RIGHT_TRACKPAD_MODE = 0x07
SETTING_LEFT_TRACKPAD_MODE = 0x08
SETTING_IMU_MODE = 0x30

# Input reports
REPORT_STATE = 0x45
REPORT_STATE_LEGACY = 0x42
REPORT_BATTERY_STATUS = 0x43

# Output reports
OUT_HAPTIC_RUMBLE = 0x80
OUT_HAPTIC_COMMAND = 0x82
HAPTIC_COMMAND_TICK = 1
HAPTIC_COMMAND_CLICK = 2
HAPTIC_SIDE_LEFT = 0x00
HAPTIC_SIDE_RIGHT = 0x01

TRACKPAD_HAPTIC_MIN_GAP = 0.050   # a waveform still playing queues the next into a burst
RUMBLE_PERIOD = 0.040             # the actuators need re-driving to keep vibrating


def build_cmd(cmd, payload=b""):
    buf = bytearray(64)
    buf[0] = FEATURE_REPORT_CMD
    buf[1] = cmd
    buf[2] = len(payload)
    buf[3:3 + len(payload)] = payload
    return buf


def is_state_report(report_id):
    return report_id in (REPORT_STATE, REPORT_STATE_LEGACY)


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def _motor_to_unit(value):
    deadzone = 6.0
    return 0.0 if value <= deadzone else (value - deadzone) / (255.0 - deadzone)


def _unit_to_speed(value, minimum):
    value = _clamp(value)
    if value <= 0.0:
        return 0
    speed = minimum + (value ** 0.68) * (0xFFFF - minimum)
    return max(0, min(0xFFFF, int(round(speed))))


class SteamController:
    """One controller interface. `haptics_enabled` is a callable read on every
    send, so the tray switch takes effect at once."""

    def __init__(self, device, transport, haptics_enabled=lambda: True):
        self.dev = device
        self.transport = transport
        self.haptics_enabled = haptics_enabled
        self._write_lock = threading.Lock()
        self._rumble_lock = threading.Lock()
        self._base = (0, 0)
        self._boost = (0, 0)
        self._boost_until = 0.0
        self._last_motor = (0, 0)
        self._has_rumble = False
        self._last_tick = [0.0, 0.0]   # left, right
        self._running = False
        self._thread = None
        self._wake = threading.Event()

    # ---- commands -------------------------------------------------------

    def _feature(self, cmd, payload=b""):
        with self._write_lock:
            return self.dev.send_feature(build_cmd(cmd, payload))

    def disable_lizard_mode(self):
        ok = self._feature(CMD_CLEAR_DIGITAL_MAPPINGS)
        ok = self._feature(CMD_SET_SETTINGS, bytes([SETTING_IMU_MODE, 0, 0])) and ok
        ok = self._feature(CMD_SET_SETTINGS, bytes([SETTING_LEFT_TRACKPAD_MODE, 0, 0,
                                                    SETTING_RIGHT_TRACKPAD_MODE, 0, 0])) and ok
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._rumble_loop, daemon=True,
                                            name=f"rumble-{self.dev.node}")
            self._thread.start()
        return ok

    def keepalive(self):
        """The firmware drifts back into lizard mode, autonomous click haptics
        and all, without regular feature reports."""
        ok = self._feature(CMD_CLEAR_DIGITAL_MAPPINGS)
        return self._feature(CMD_SET_SETTINGS, bytes([SETTING_LEFT_TRACKPAD_MODE, 0, 0,
                                                      SETTING_RIGHT_TRACKPAD_MODE, 0, 0])) and ok

    def enable_lizard_mode(self):
        self._stop_rumble_thread()
        try:
            self._send_rumble(0, 0)
            self._feature(CMD_SET_SETTINGS, bytes([SETTING_IMU_MODE, 0, 0]))
            self._feature(CMD_SET_DEFAULT_MAPPINGS)
            return self._feature(CMD_LOAD_DEFAULT_SETTINGS)
        except OSError:
            return False

    def power_off(self):
        self.set_rumble(0, 0)
        return self._feature(CMD_TURN_OFF_CONTROLLER, b"off!")

    def close(self):
        self._stop_rumble_thread()

    def _stop_rumble_thread(self):
        if self._running:
            self._running = False
            self._wake.set()
            if self._thread and self._thread is not threading.current_thread():
                self._thread.join(timeout=1)
        self._thread = None

    # ---- trackpad haptics -----------------------------------------------

    def _haptic_command(self, side, command):
        if not self.haptics_enabled():
            return True  # dropped, not failed
        with self._write_lock:
            return self.dev.write(bytes([OUT_HAPTIC_COMMAND, side, command, 0]))

    def pulse_trackpad(self, left, strong_click):
        self._last_tick[0 if left else 1] = time.monotonic()
        try:
            self._haptic_command(HAPTIC_SIDE_LEFT if left else HAPTIC_SIDE_RIGHT,
                                 HAPTIC_COMMAND_CLICK if strong_click else HAPTIC_COMMAND_TICK)
        except OSError:
            pass

    def tick_trackpad(self, left):
        """A light tick while the thumb moves. False when rate-limited."""
        now = time.monotonic()
        i = 0 if left else 1
        if now - self._last_tick[i] < TRACKPAD_HAPTIC_MIN_GAP:
            return False
        self._last_tick[i] = now
        try:
            self._haptic_command(HAPTIC_SIDE_LEFT if left else HAPTIC_SIDE_RIGHT, HAPTIC_COMMAND_TICK)
        except OSError:
            return False
        return True

    # ---- rumble -----------------------------------------------------------

    def set_rumble(self, large, small):
        """XInput-style motor bytes (0-255). Power curve, cross-mixing between
        the grips, and a short attack boost on rising edges, as on Windows."""
        low, high = _motor_to_unit(large), _motor_to_unit(small)
        left_demand = _clamp(low * 1.00 + high * 0.30)
        right_demand = _clamp(low * 0.78 + high * 0.88)
        base = (_unit_to_speed(left_demand, 0x1200), _unit_to_speed(right_demand, 0x1200))
        now = time.monotonic()
        with self._rumble_lock:
            if self._has_rumble:
                large_rise, small_rise = large - self._last_motor[0], small - self._last_motor[1]
            else:
                large_rise, small_rise = large, small
            self._last_motor = (large, small)
            self._has_rumble = True
            self._base = base
            if base == (0, 0):
                self._boost, self._boost_until = (0, 0), 0.0
            else:
                punch = max(max(large_rise, 0) / 255.0 * 0.55, max(small_rise, 0) / 255.0 * 0.38)
                if punch >= 0.08:
                    self._boost = (
                        _unit_to_speed(_clamp(left_demand + punch * 0.70 + low * 0.08), 0x2200),
                        _unit_to_speed(_clamp(right_demand + punch * 0.62 + high * 0.10), 0x2200))
                    self._boost_until = now + (0.055 + (0.025 if large >= 180 else 0.0))
            frame = self._frame_locked(now)
        try:
            self._send_rumble(*frame)
        except OSError:
            pass
        self._wake.set()

    def _frame_locked(self, now):
        if not self.haptics_enabled():
            return (0, 0)
        left, right = self._base
        if self._boost_until > now:
            left, right = max(left, self._boost[0]), max(right, self._boost[1])
        return (left, right)

    def _send_rumble(self, left, right):
        if not self.dev.is_open:
            return False
        report = struct.pack("<BBHHBHB", OUT_HAPTIC_RUMBLE, 0, 0, left, 0, right, 0)
        with self._write_lock:
            return self.dev.write(report)

    def _rumble_loop(self):
        driving = False
        while self._running:
            self._wake.wait(RUMBLE_PERIOD)
            self._wake.clear()
            if not self._running:
                break
            with self._rumble_lock:
                frame = self._frame_locked(time.monotonic())
            try:
                if frame != (0, 0):
                    self._send_rumble(*frame)
                    driving = True
                elif driving:
                    self._send_rumble(0, 0)
                    driving = False
            except OSError:
                pass
