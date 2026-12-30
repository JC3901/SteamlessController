"""Logic tests with a fake controller, pad and mouse. Run: python -m pytest linux/tests"""

import os
import struct
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from evdev import ecodes as e

from steamless_controller import controller as C
from steamless_controller.hidraw import enumerate_candidates
from steamless_controller.slot import ReportProcessor, PAD_PRESS_AREA
from steamless_controller.manager import steam_running


class FakeDev:
    node = "/dev/fake"
    is_open = True

    def __init__(self):
        self.features, self.outputs = [], []

    def send_feature(self, buf):
        self.features.append(bytes(buf))
        return True

    def write(self, data):
        self.outputs.append(bytes(data))
        return True


class FakeSC:
    transport = "dongle"

    def __init__(self):
        self.pulses, self.ticks, self.powered_off = [], [], 0

    def pulse_trackpad(self, left, strong):
        self.pulses.append((left, strong))

    def tick_trackpad(self, left):
        self.ticks.append(left)
        return True

    def power_off(self):
        self.powered_off += 1


class FakePad:
    def __init__(self):
        self.state = {}

    def emit(self, state):
        self.state.update(state)

    def release_all(self):
        self.state = {k: 0 for k in self.state}


class FakeMouse:
    def __init__(self):
        self.dx = self.dy = self.wy = self.wx = 0
        self.buttons = {}

    def move(self, dx, dy):
        self.dx += dx
        self.dy += dy

    def scroll(self, vy, vx):
        self.wy += vy
        self.wx += vx

    def button(self, code, down):
        self.buttons[code] = down

    def release_all(self):
        self.buttons = {k: False for k in self.buttons}


def settings(**kw):
    from steamless_controller.bindings import default_profile
    d = dict(trackpads=True, haptics=True, pointer_speed=100, scroll_speed=100, natural_scroll=True,
             profile=default_profile(), version=0)
    d.update(kw)
    return types.SimpleNamespace(**d)


def report(b2=0, b3=0, b4=0, b5=0, lt=0, rt=0, lx=0, ly=0, rx=0, ry=0,
           lpad=(0, 0, 0), rpad=(0, 0, 0), rid=C.REPORT_STATE):
    buf = bytearray(64)
    buf[0], buf[1] = rid, 1
    buf[2], buf[3], buf[4], buf[5] = b2, b3, b4, b5
    struct.pack_into("<hhhhhh", buf, 6, lt, rt, lx, ly, rx, ry)
    struct.pack_into("<hhH", buf, 18, *lpad)
    struct.pack_into("<hhH", buf, 24, *rpad)
    return bytes(buf)


class FakeKeyboard:
    def __init__(self):
        self.down, self.history = set(), []

    def set_keys(self, wanted):
        if wanted != self.down:
            self.history.append(set(wanted))
        self.down = set(wanted)

    def release_all(self):
        self.set_keys(set())


def make(**kw):
    sc, pad, mouse = FakeSC(), FakePad(), FakeMouse()
    return ReportProcessor(sc, pad, mouse, settings(**kw)), sc, pad, mouse


# ---- protocol ------------------------------------------------------------

def test_lizard_off_sends_the_windows_sequence():
    dev = FakeDev()
    sc = C.SteamController(dev, "wired")
    sc.disable_lizard_mode()
    sc.close()
    assert [f[:3] for f in dev.features] == [bytes([1, 0x81, 0]), bytes([1, 0x87, 3]), bytes([1, 0x87, 6])]
    assert dev.features[2][3:9] == bytes([0x08, 0, 0, 0x07, 0, 0])
    assert all(len(f) == 64 for f in dev.features)


def test_lizard_on_restores_mappings_and_settings():
    dev = FakeDev()
    C.SteamController(dev, "wired").enable_lizard_mode()
    assert [f[1] for f in dev.features][-2:] == [0x85, 0x8E]


def test_power_off_payload():
    dev = FakeDev()
    C.SteamController(dev, "dongle").power_off()
    assert dev.features[-1][:7] == bytes([1, 0x9F, 4]) + b"off!"


def test_rumble_report_layout_and_haptics_switch():
    dev = FakeDev()
    on = [True]
    sc = C.SteamController(dev, "wired", lambda: on[0])
    sc.set_rumble(255, 0)
    rid, side, intensity, left, lg, right, rg = struct.unpack("<BBHHBHB", dev.outputs[-1])
    assert rid == 0x80 and left > 0xF000 and right > 0x9000
    on[0] = False
    sc.set_rumble(255, 255)
    assert struct.unpack("<BBHHBHB", dev.outputs[-1])[3:6:2] == (0, 0)
    n = len(dev.outputs)
    sc.pulse_trackpad(True, True)
    assert len(dev.outputs) == n           # haptics off: no trackpad click either
    on[0] = True
    sc.pulse_trackpad(False, True)
    assert dev.outputs[-1] == bytes([0x82, 0x01, 0x02, 0x00])


def test_tick_rate_limit():
    dev = FakeDev()
    sc = C.SteamController(dev, "wired")
    assert sc.tick_trackpad(True) is True
    assert sc.tick_trackpad(True) is False   # within 50 ms
    assert sc.tick_trackpad(False) is True   # other pad has its own limit


# ---- report processing ---------------------------------------------------

def test_buttons_sticks_triggers_dpad():
    proc, sc, pad, mouse = make()
    proc.process(report(b2=0x01 | 0x40, b3=0x02 | 0x20 | 0x08, b4=0x08, lt=32767, rt=16384,
                        lx=1000, ly=32767, rx=-500, ry=-32768))
    s = pad.state
    assert s[e.BTN_A] == 1 and s[e.BTN_START] == 1 and s[e.BTN_TR] == 1 and s[e.BTN_TL] == 1
    assert s[e.BTN_B] == 0
    assert s[e.ABS_Z] == 255 and s[e.ABS_RZ] == 128
    assert s[e.ABS_X] == 1000 and s[e.ABS_Y] == -32767        # stick up -> evdev negative
    assert s[e.ABS_RY] == 32767                                 # clamped, not overflowed
    assert s[e.ABS_HAT0Y] == -1 and s[e.ABS_HAT0X] == 1


def test_right_pad_moves_the_pointer_and_clicks():
    proc, sc, pad, mouse = make()
    proc.process(report(b4=0x20, rpad=(0, 0, 500)))
    proc.process(report(b4=0x20, rpad=(8000, 4000, 500)))
    assert mouse.dx == 90 and mouse.dy == -45                  # 8000 * 0.01125, pad Y up = screen up
    for _ in range(2):
        proc.process(report(b4=0x20, rpad=(8000, 4000, PAD_PRESS_AREA + 1)))
    assert mouse.buttons[e.BTN_LEFT] is True
    assert sc.pulses[-1] == (False, True)
    for _ in range(2):
        proc.process(report(b4=0x20, rpad=(8000, 4000, 500)))
    assert mouse.buttons[e.BTN_LEFT] is False


def test_pointer_speed_setting():
    proc, sc, pad, mouse = make(pointer_speed=200)
    proc.process(report(b4=0x20, rpad=(0, 0, 500)))
    proc.process(report(b4=0x20, rpad=(8000, 0, 500)))
    assert mouse.dx == 180


def test_left_pad_scrolls_naturally():
    proc, sc, pad, mouse = make()
    proc.process(report(b5=0x02, lpad=(0, 0, 500)))
    proc.process(report(b5=0x02, lpad=(0, 6000, 500)))          # thumb moves up the pad
    assert mouse.wy == -120 and mouse.dx == 0                   # one notch down: content follows thumb
    proc2, _, _, mouse2 = make(natural_scroll=False)
    proc2.process(report(b5=0x02, lpad=(0, 0, 500)))
    proc2.process(report(b5=0x02, lpad=(0, 6000, 500)))
    assert mouse2.wy == 120


def test_movement_ticks():
    proc, sc, pad, mouse = make()
    proc.process(report(b4=0x20, rpad=(0, 0, 500)))
    proc.process(report(b4=0x20, rpad=(7000, 0, 500)))
    assert sc.ticks == [False]


def test_trackpads_switch_off_ignores_both_pads():
    proc, sc, pad, mouse = make(trackpads=False)
    proc.process(report(b4=0x20 | 0x40, b5=0x02 | 0x04, rpad=(0, 0, 3000), lpad=(0, 0, 3000)))
    proc.process(report(b4=0x20 | 0x40, b5=0x02 | 0x04, rpad=(9000, 9000, 3000), lpad=(0, 9000, 3000)))
    proc.process(report(b4=0x20 | 0x40, b5=0x02 | 0x04, rpad=(9000, 9000, 3000), lpad=(0, 9000, 3000)))
    assert mouse.dx == mouse.dy == mouse.wy == 0
    assert not any(mouse.buttons.values())
    assert sc.pulses == [] and sc.ticks == []


def test_trackpads_off_mid_touch_releases_the_click():
    s = settings()
    sc, pad, mouse = FakeSC(), FakePad(), FakeMouse()
    proc = ReportProcessor(sc, pad, mouse, s)
    for _ in range(2):
        proc.process(report(b4=0x20, rpad=(0, 0, 3000)))
    assert mouse.buttons[e.BTN_LEFT] is True
    s.trackpads = False
    for _ in range(2):
        proc.process(report(b4=0x20, rpad=(0, 0, 3000)))
    assert mouse.buttons[e.BTN_LEFT] is False


def test_steam_plus_y_powers_off_wireless_only_once():
    proc, sc, pad, mouse = make()
    for _ in range(3):
        proc.process(report(b2=0x08, b4=0x01))
    assert sc.powered_off == 1
    assert pad.state[e.BTN_Y] == 0 and pad.state[e.BTN_MODE] == 0
    proc.process(report())
    sc.transport = "wired"
    proc.process(report(b2=0x08, b4=0x01))
    assert sc.powered_off == 1


def test_battery_report():
    proc, *_ = make()
    proc.process(bytes([C.REPORT_BATTERY_STATUS, 2, 87]))
    assert proc.battery == (87, 2)


# ---- discovery -------------------------------------------------------------

def _fake_node(root, name, hid_id, rdesc):
    d = os.path.join(root, name, "device")
    os.makedirs(d)
    with open(os.path.join(d, "uevent"), "w") as f:
        f.write(f"DRIVER=hid-steam\nHID_ID={hid_id}\nHID_NAME=Valve\n")
    with open(os.path.join(d, "report_descriptor"), "wb") as f:
        f.write(rdesc)


def test_enumerate_picks_only_game_interfaces(tmp_path):
    vendor = bytes([0x06, 0x00, 0xFF, 0x09, 0x01, 0xA1, 0x01])
    dock = bytes([0x06, 0x00, 0xFF, 0x09, 0x02, 0xA1, 0x01])
    mouse = bytes([0x05, 0x01, 0x09, 0x02])
    root = str(tmp_path)
    _fake_node(root, "hidraw3", "0003:000028DE:00001304", vendor)
    _fake_node(root, "hidraw4", "0003:000028DE:00001304", dock)
    _fake_node(root, "hidraw2", "0003:000028DE:00001304", mouse)
    _fake_node(root, "hidraw7", "0005:000028DE:00001303", vendor)
    _fake_node(root, "hidraw1", "0003:0000046D:0000C547", vendor)    # a Logitech receiver
    found = enumerate_candidates(root, "/dev")
    assert [(c.node, c.transport) for c in found] == [("/dev/hidraw3", "dongle"),
                                                      ("/dev/hidraw7", "bluetooth")]


def test_steam_detection(tmp_path):
    for pid, comm in (("10", "bash"), ("22", "steam"), ("self", "x")):
        os.makedirs(tmp_path / pid)
        (tmp_path / pid / "comm").write_text(comm + "\n")
    assert steam_running(str(tmp_path))
    (tmp_path / "22" / "comm").write_text("steamless\n")
    assert not steam_running(str(tmp_path))


# ---- bindings ----------------------------------------------------------------

def make_bound(buttons=None, **prof):
    from steamless_controller.bindings import default_profile
    p = default_profile()
    p["buttons"].update(buttons or {})
    p.update(prof)
    st = settings(profile=p)
    sc, pad, mouse, kb = FakeSC(), FakePad(), FakeMouse(), FakeKeyboard()
    return ReportProcessor(sc, pad, mouse, st, kb), st, pad, mouse, kb


def test_remap_face_button_to_another_pad_button():
    proc, st, pad, mouse, kb = make_bound({"A": "pad:B"})
    proc.process(report(b2=0x01))
    assert pad.state[e.BTN_B] == 1 and pad.state[e.BTN_A] == 0


def test_paddle_to_keyboard_combo_and_release():
    proc, st, pad, mouse, kb = make_bound({"L4": "key:KEY_LEFTCTRL+KEY_C"})
    proc.process(report(b4=0x02))
    assert kb.down == {e.KEY_LEFTCTRL, e.KEY_C}
    proc.process(report())
    assert kb.down == set()


def test_two_buttons_on_one_target_hold_it_until_both_let_go():
    proc, st, pad, mouse, kb = make_bound({"R4": "pad:A"})
    proc.process(report(b2=0x01 | 0x80))
    proc.process(report(b2=0x80))
    assert pad.state[e.BTN_A] == 1
    proc.process(report())
    assert pad.state[e.BTN_A] == 0


def test_button_to_dpad_and_trigger():
    proc, st, pad, mouse, kb = make_bound({"R5": "pad:DPAD_LEFT", "L5": "pad:LT"})
    proc.process(report(b3=0x01, b4=0x04))
    assert pad.state[e.ABS_HAT0X] == -1 and pad.state[e.ABS_Z] == 255


def test_unbound_button_does_nothing_and_qam_is_unbound_by_default():
    proc, st, pad, mouse, kb = make_bound({"A": "none"})
    proc.process(report(b2=0x01 | 0x10))
    assert not any(v for k, v in pad.state.items() if k >= 0x100)
    assert kb.down == set() and not any(mouse.buttons.values())


def test_mouse_button_and_wheel_bindings():
    proc, st, pad, mouse, kb = make_bound({"X": "mouse:BTN_SIDE", "Y": "mouse:WHEEL_DOWN"})
    proc.process(report(b2=0x04 | 0x08))
    proc.process(report(b2=0x04 | 0x08))
    assert mouse.buttons[e.BTN_SIDE] is True
    assert mouse.wy == -120                       # one notch per press, not per report


def test_pad_click_rebind_and_pad_mode_off():
    proc, st, pad, mouse, kb = make_bound({"RPAD_CLICK": "pad:A"}, right_pad="off")
    proc.process(report(b4=0x20, rpad=(0, 0, 500)))
    proc.process(report(b4=0x20, rpad=(9000, 0, 500)))
    assert mouse.dx == 0                          # pointer off
    for _ in range(2):
        proc.process(report(b4=0x20, rpad=(9000, 0, PAD_PRESS_AREA + 5)))
    assert pad.state[e.BTN_A] == 1 and not mouse.buttons.get(e.BTN_LEFT)


def test_right_pad_as_scroll():
    proc, st, pad, mouse, kb = make_bound(right_pad="scroll")
    proc.process(report(b4=0x20, rpad=(0, 0, 500)))
    proc.process(report(b4=0x20, rpad=(0, 6000, 500)))
    assert mouse.wy == -120 and mouse.dx == 0


def test_changing_a_binding_releases_what_was_held():
    proc, st, pad, mouse, kb = make_bound({"A": "key:KEY_SPACE"})
    proc.process(report(b2=0x01))
    assert kb.down == {e.KEY_SPACE}
    st.profile["buttons"]["A"] = "key:KEY_ENTER"
    st.version += 1
    proc.process(report(b2=0x01))
    assert kb.history[-2:] == [set(), {e.KEY_ENTER}]


def test_live_buttons_for_the_window():
    proc, *_ = make_bound()
    proc.process(report(b2=0x01, b4=0x02))
    assert proc.live == {"A", "L4"}


def test_settings_profiles_repair_and_persist(tmp_path):
    from steamless_controller.settings import Settings
    path = tmp_path / "s.json"
    path.write_text('{"profiles": {"Game": {"buttons": {"A": "key:KEY_SPACE"}}}, "active_profile": "Gone"}')
    s = Settings(str(path))
    assert s.active_profile == "Game"
    assert s.profile["buttons"]["A"] == "key:KEY_SPACE" and s.profile["buttons"]["B"] == "pad:B"
    assert s.profile["right_pad"] == "mouse"
    v = s.version
    prof = s.profile
    prof["buttons"]["L4"] = "pad:A"
    s.update_profile("Game", prof)
    assert s.version > v
    assert Settings(str(path)).profile["buttons"]["L4"] == "pad:A"


def test_describe():
    from steamless_controller.bindings import describe
    assert describe("pad:GUIDE") == "Xbox Guide (Xbox button)"
    assert describe("key:KEY_LEFTCTRL+KEY_C") == "Ctrl + C"
    assert describe("mouse:BTN_LEFT") == "Mouse left click"
    assert describe("none") == "Nothing"
