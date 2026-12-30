"""Finds controllers, keeps a Slot per interface, and steps aside for Steam."""

import errno
import logging
import os
import threading
import time

from .hidraw import enumerate_candidates
from .slot import Slot
from evdev.uinput import UInputError

from .bindings import all_key_codes
from .virtual import VirtualPad, VirtualMouse, VirtualKeyboard

log = logging.getLogger(__name__)

SCAN_SECONDS = 2.0


def steam_running(proc_root="/proc"):
    """Is the Steam client running? It reads the controller itself, so both of
    us at once would be double input."""
    try:
        pids = [p for p in os.listdir(proc_root) if p.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            with open(os.path.join(proc_root, pid, "comm")) as f:
                if f.read().strip() in ("steam", "steamwebhelper"):
                    return True
        except OSError:
            continue
    return False


class Manager:
    """Status is read by the tray through `status()`; `on_change` is called from
    worker threads whenever it may have changed."""

    def __init__(self, settings, on_change=lambda: None):
        self.settings = settings
        self.on_change = on_change
        self.slots = {}             # node -> Slot
        self.mouse = None
        self.keyboard = None
        self.steam = False
        self.problem = None         # a message for the tray, e.g. no permission
        self._lock = threading.RLock()
        self._running = False
        self._thread = None
        self._failed = {}           # node -> time of last failed open

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="manager")
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
        self._release_all()

    def rescan_now(self):
        """After a setting changed: apply it without waiting for the next scan."""
        threading.Thread(target=self._tick, daemon=True).start()

    # ---- status for the tray -------------------------------------------

    def status(self):
        with self._lock:
            active = [s for s in self.slots.values() if s.active]
            return {
                "enabled": self.settings.enabled,
                "steam": self.steam,
                "problem": self.problem,
                "controllers": [{"transport": s.candidate.transport, "battery": s.battery}
                                for s in active],
            }

    def live_buttons(self):
        """Physical buttons held on any active controller, for the window."""
        held = set()
        for s in list(self.slots.values()):
            held |= s.live
        return held

    # ---- work ------------------------------------------------------------

    def _wanted(self):
        return self.settings.enabled and not (self.settings.pause_for_steam and self.steam)

    def _loop(self):
        while self._running:
            self._tick()
            for _ in range(int(SCAN_SECONDS / 0.1)):
                if not self._running:
                    return
                time.sleep(0.1)

    def _tick(self):
        with self._lock:
            steam = steam_running() if self.settings.pause_for_steam else False
            if steam != self.steam:
                self.steam = steam
                log.info("Steam %s", "started: handing the controller to Steam" if steam
                         else "closed: taking the controller back")
                self.on_change()

            if not self._wanted():
                if self.slots or self.mouse or self.keyboard:
                    self._release_all()
                    self.on_change()
                return

            for node, slot in list(self.slots.items()):
                if slot.dead:
                    slot.stop()
                    del self.slots[node]
            problem = None
            for cand in enumerate_candidates():
                if cand.node in self.slots:
                    continue
                if time.monotonic() - self._failed.get(cand.node, 0) < 10:
                    continue
                try:
                    if self.mouse is None:
                        self.mouse = VirtualMouse()
                    if self.keyboard is None:
                        self.keyboard = VirtualKeyboard(all_key_codes())
                    self.slots[cand.node] = Slot(cand, len(self.slots), self.settings,
                                                 VirtualPad, self.mouse, self.on_change, self.keyboard)
                    self._failed.pop(cand.node, None)
                except OSError as ex:
                    self._failed[cand.node] = time.monotonic()
                    if ex.errno in (errno.EACCES, errno.EPERM):
                        problem = ("No permission to open the controller. Install the package "
                                   "(it adds a udev rule), then unplug and replug the controller.")
                    else:
                        problem = f"Couldn't open {cand.node}: {ex.strerror}"
                    log.warning("%s: %s", cand.node, ex)
                except UInputError as ex:
                    self._failed[cand.node] = time.monotonic()
                    problem = ("Can't create the virtual gamepad (/dev/uinput). Install the "
                               "package, which loads uinput and grants access, then log out and in.")
                    log.warning("uinput: %s", ex)
            if problem != self.problem:
                self.problem = problem
                self.on_change()

    def _release_all(self):
        with self._lock:
            for slot in self.slots.values():
                slot.stop()
            self.slots.clear()
            if self.mouse:
                self.mouse.close()
                self.mouse = None
            if self.keyboard:
                self.keyboard.close()
                self.keyboard = None
