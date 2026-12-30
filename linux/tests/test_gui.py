"""The window builds, follows settings both ways, and remaps a button. Skipped
where PySide6 isn't installed (the package build container)."""

import os
import sys
import types

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    from steamless_controller.settings import Settings
    from steamless_controller.gui import Context, MainWindow
    s = Settings(str(tmp_path / "s.json"))
    mgr = types.SimpleNamespace(status=lambda: {"enabled": True, "steam": False, "problem": None,
                                                "controllers": []},
                                rescan_now=lambda: None, live_buttons=lambda: {"A"})
    tray = types.SimpleNamespace(_install_update=lambda: None, check_updates=lambda **k: None,
                                 _open_log=lambda: None)
    ctx = Context(s, mgr)
    return s, ctx, MainWindow(ctx, tray)


def test_window_switches_and_bindings(app, tmp_path, monkeypatch):
    s, ctx, w = make_window(tmp_path, monkeypatch)
    w.show()
    w._poll_live()
    assert "A" in w.home.view.live
    # flipping the switch on Home reaches settings and the Trackpads page
    w.home.toggles["haptics"].click()
    assert s.haptics is False
    assert w.pads.t_hap.isChecked() is False
    # remap through the context, as the dialog does
    ctx.set_binding("L4", "key:KEY_SPACE")
    assert s.profile["buttons"]["L4"] == "key:KEY_SPACE"
    assert w.buttons.rows["L4"][2].text() == "Space"


def test_key_capture_combination(app):
    from steamless_controller.gui import KeyCapture
    cap = KeyCapture()
    got = []
    cap.captured.connect(got.append)
    cap.show()
    QTest.keyPress(cap, Qt.Key_Control)
    QTest.keyPress(cap, Qt.Key_C)
    QTest.keyRelease(cap, Qt.Key_C)
    QTest.keyRelease(cap, Qt.Key_Control)
    assert got == [["KEY_LEFTCTRL", "KEY_C"]]


def test_profiles_new_and_switch(app, tmp_path, monkeypatch):
    s, ctx, w = make_window(tmp_path, monkeypatch)
    p = dict(s.profiles)
    from steamless_controller.bindings import default_profile
    p["Elden Ring"] = default_profile()
    s.set("profiles", p)
    ctx.set("active_profile", "Elden Ring")
    assert w.buttons.profiles.currentText() == "Elden Ring"
    assert w.buttons.profiles.count() == 2
