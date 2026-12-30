"""The slot's read loop end to end, against a socketpair standing in for hidraw."""

import os
import socket
import sys
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from steamless_controller import slot as slot_mod
from steamless_controller.hidraw import Candidate
from test_core import report, FakeMouse, FakePad


class SockDev:
    """HidrawDevice over a SOCK_SEQPACKET pair: one packet per report."""
    instances = []

    def __init__(self, node):
        self.node = node
        self.sock, self.peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.sock.setblocking(False)
        self.fd = self.sock.fileno()
        self.features, self.outputs = [], []
        SockDev.instances.append(self)

    is_open = property(lambda self: self.fd is not None)

    def read(self, size=64):
        try:
            return self.sock.recv(size)
        except BlockingIOError:
            return None

    def write(self, data):
        self.outputs.append(bytes(data))
        return True

    def send_feature(self, buf):
        self.features.append(bytes(buf))
        return True

    def close(self):
        self.fd = None


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_activate_keepalive_idle_and_handback(monkeypatch):
    monkeypatch.setattr(slot_mod, "HidrawDevice", SockDev)
    monkeypatch.setattr(slot_mod, "KEEPALIVE_SECONDS", 0.2)
    monkeypatch.setattr(slot_mod, "IDLE_SECONDS", 0.6)
    pads = []

    def make_pad(index, on_rumble):
        p = FakePad()
        p.close = lambda: setattr(p, "closed", True)
        pads.append(p)
        return p

    from steamless_controller.bindings import default_profile
    settings = types.SimpleNamespace(trackpads=True, haptics=True, pointer_speed=100,
                                     scroll_speed=100, natural_scroll=True,
                                     profile=default_profile(), version=0)
    changes = []
    s = slot_mod.Slot(Candidate("/dev/hidraw9", "hidraw9", 0x1304, "dongle"), 0, settings,
                      make_pad, FakeMouse(), lambda: changes.append(1))
    dev = SockDev.instances[-1]

    # An empty puck slot: nothing happens until a state report arrives.
    time.sleep(0.2)
    assert not s.active and dev.features == []

    dev.peer.send(report(b2=0x01))
    assert wait_for(lambda: s.active)
    assert [f[1] for f in dev.features[:3]] == [0x81, 0x87, 0x87]       # lizard off
    assert wait_for(lambda: pads and pads[0].state.get(0x130) == 1)     # BTN_A reached the pad

    # Keepalives while reports keep coming.
    for _ in range(8):
        dev.peer.send(report())
        time.sleep(0.05)
    assert sum(1 for f in dev.features if f[1] == 0x81) >= 2

    # Silence: goes idle, buttons released.
    dev.peer.send(report(b2=0x01))
    assert wait_for(lambda: not s.active, 2.0)
    assert pads[0].state.get(0x130) == 0

    # Comes back: lizard off again.
    n = sum(1 for f in dev.features if f[1] == 0x81)
    dev.peer.send(report())
    assert wait_for(lambda: s.active)
    assert sum(1 for f in dev.features if f[1] == 0x81) > n

    # Stopping hands the controller back: lizard mode on.
    s.stop()
    assert [f[1] for f in dev.features[-2:]] == [0x85, 0x8E]
    assert getattr(pads[0], "closed", False)
