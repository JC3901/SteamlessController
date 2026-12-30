"""The tray icon and its menu (KDE Plasma's system tray, or any StatusNotifier host)."""

import logging
import os
import sys
import threading

from PySide6.QtCore import QObject, QTimer, Signal, Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPainter, QPixmap, QColor, QPen
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import APP_NAME, BUILD_TAG, updater
from .gui import Context, MainWindow
from .logsetup import LOG_PATH

log = logging.getLogger(__name__)

UPDATE_INTERVAL_MS = 12 * 60 * 60 * 1000


def _icon(color):
    """A small gamepad, tinted by state. Drawn rather than shipped so it follows
    the state without a set of image files."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(4, 18, 56, 30, 14, 14)
    p.drawEllipse(4, 26, 22, 30)
    p.drawEllipse(38, 26, 22, 30)
    p.setBrush(QColor("#1b1e23"))
    p.drawEllipse(14, 26, 12, 12)   # left pad
    p.drawEllipse(38, 26, 12, 12)   # right pad
    pen = QPen(QColor("#1b1e23"))
    pen.setWidth(3)
    p.setPen(pen)
    p.drawLine(28, 24, 36, 24)
    p.end()
    return QIcon(pm)


class _Bridge(QObject):
    changed = Signal()
    update_result = Signal(object)
    install_done = Signal(bool, str)


class Tray:
    def __init__(self, app, settings, manager, show_window=False):
        self.app, self.settings, self.manager = app, settings, manager
        self.ctx = Context(settings, manager)
        self.ctx.changed.connect(self._sync_menu)
        self._last_update = None
        self.bridge = _Bridge()
        self.bridge.changed.connect(self.refresh)
        self.bridge.update_result.connect(self._on_update_result)
        self.bridge.install_done.connect(self._on_install_done)
        self._update = None
        self._announced = None

        self.icons = {k: _icon(c) for k, c in
                      (("on", "#4fb3ff"), ("idle", "#9aa4b1"), ("off", "#5c636e"), ("warn", "#f0a93b"))}
        self.tray = QSystemTrayIcon(self.icons["idle"])
        self.tray.setToolTip(APP_NAME)
        self.tray.messageClicked.connect(self._message_clicked)
        self.tray.activated.connect(self._activated)
        self._build_menu()
        self.tray.show()
        self.window = MainWindow(self.ctx, self)
        if show_window or not QSystemTrayIcon.isSystemTrayAvailable():
            self.window.present()

        self.timer = QTimer()
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.update_timer = QTimer()
        self.update_timer.timeout.connect(lambda: self.check_updates(manual=False))
        self.update_timer.start(UPDATE_INTERVAL_MS)
        if settings.update_check:
            QTimer.singleShot(5000, lambda: self.check_updates(manual=False))
        self.refresh()

    # thread-safe entry for the manager
    def notify_changed(self):
        self.bridge.changed.emit()

    # ---- menu -------------------------------------------------------------

    def _toggle(self, menu, text, key, after=None):
        act = QAction(text, menu, checkable=True)
        act.setChecked(getattr(self.settings, key))

        def flip(on):
            if getattr(self.settings, key) == on:
                return
            self.ctx.set(key, on)
            log.info("user: %s %s", key, "on" if on else "off")
            if after:
                after(on)
        act.toggled.connect(flip)
        menu.addAction(act)
        self._toggles[key] = act
        return act

    def _sync_menu(self):
        for key, act in self._toggles.items():
            act.blockSignals(True)
            act.setChecked(getattr(self.settings, key))
            act.blockSignals(False)
        self._build_profiles_menu()

    def _build_profiles_menu(self):
        self.profiles_menu.clear()
        group = QActionGroup(self.profiles_menu)
        for name in self.settings.profiles:
            a = QAction(name, self.profiles_menu, checkable=True)
            a.setChecked(name == self.settings.active_profile)
            a.triggered.connect(lambda _=False, n=name: self.ctx.set("active_profile", n))
            group.addAction(a)
            self.profiles_menu.addAction(a)

    def _build_menu(self):
        m = QMenu()
        self._toggles = {}
        self.status_action = m.addAction("Starting…")
        self.status_action.setEnabled(False)
        m.addSeparator()
        m.addAction(QIcon.fromTheme("input-gaming"), "Open SteamlessController…").triggered.connect(
            lambda: self.window.present())
        self.profiles_menu = m.addMenu("Profile")
        self._build_profiles_menu()
        m.addSeparator()
        self._toggle(m, "Enabled", "enabled")
        m.addSeparator()
        # The addons
        self._toggle(m, "Trackpads", "trackpads")
        self._toggle(m, "Haptic Vibration", "haptics")

        self._toggle(m, "Check for Updates", "update_check",
                     lambda on: on and self.check_updates(manual=True))
        self.install_action = m.addAction("Install Update")
        self.install_action.setVisible(False)
        self.install_action.triggered.connect(self._install_update)
        m.addSeparator()
        ver = m.addAction(f"Build {BUILD_TAG}")
        ver.setEnabled(False)
        m.addAction("Quit").triggered.connect(self.app.quit)
        self.menu = m
        self.tray.setContextMenu(m)

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.window.isVisible() and self.window.isActiveWindow():
                self.window.hide()
            else:
                self.window.present()

    def _open_log(self):
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        open(LOG_PATH, "a").close()
        os.spawnlp(os.P_NOWAIT, "xdg-open", "xdg-open", LOG_PATH)

    # ---- status -----------------------------------------------------------

    def refresh(self):
        st = self.manager.status()
        if not st["enabled"]:
            text, icon = "Disabled", "off"
        elif st["steam"]:
            text, icon = "Paused — Steam is running", "idle"
        elif st["problem"]:
            text, icon = st["problem"], "warn"
        elif st["controllers"]:
            parts = []
            for c in st["controllers"]:
                bat = c["battery"]
                parts.append(f"{c['transport']}" + (f", {bat[0]}%" + (" charging" if bat[1] == 2 else "")
                                                    if bat else ""))
            text, icon = "Connected (" + "; ".join(parts) + ")", "on"
        else:
            text, icon = "Waiting for the controller", "idle"
        short = text if len(text) < 60 else text[:57] + "…"
        self.status_action.setText(short)
        self.tray.setToolTip(f"{APP_NAME}\n{text}")
        self.tray.setIcon(self.icons[icon])
        if hasattr(self, "window"):
            self.window.update_status(st)

    def _notify(self, title, body, force=False):
        if force or self.settings.notifications:
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 8000)

    # ---- updates ------------------------------------------------------------

    def check_updates(self, manual):
        if not manual and not self.settings.update_check:
            return
        threading.Thread(target=lambda: self.bridge.update_result.emit((updater.check(), manual)),
                         daemon=True).start()

    def _on_update_result(self, payload):
        r, manual = payload
        self.window.settings_page.show_update(r)
        if r.ok and r.newer:
            self._update = r
            self.install_action.setText(f"Install Update ({r.latest_tag})")
            self.install_action.setVisible(bool(r.package_url))
            if manual or self._announced != r.latest_tag:
                self._announced = r.latest_tag
                # Shown even with notifications off: this switch is its own opt-in.
                self._notify(f"Update available: {r.latest_tag}",
                             f"You have {BUILD_TAG}. Click here, or use Install Update in the menu.",
                             force=True)
        elif manual:
            if r.ok:
                self._notify("You're up to date", f"This is the latest build ({r.latest_tag}).", force=True)
            else:
                self._notify("Couldn't check for updates", r.error or "GitHub did not answer.", force=True)

    def _message_clicked(self):
        if self._update:
            if self._update.package_url:
                self._install_update()
            else:
                os.spawnlp(os.P_NOWAIT, "xdg-open", "xdg-open", self._update.page_url)

    def _install_update(self):
        if not self._update:
            return
        r = self._update
        self.install_action.setEnabled(False)
        self.install_action.setText("Installing…")
        threading.Thread(target=lambda: self.bridge.install_done.emit(*updater.install(r)),
                         daemon=True).start()

    def _on_install_done(self, ok, message):
        self.install_action.setEnabled(True)
        if ok:
            self._notify("Update installed", message + " Restarting…", force=True)
            QTimer.singleShot(1500, self._restart)
        else:
            self.install_action.setText(f"Install Update ({self._update.latest_tag})")
            self._notify("Update failed", message, force=True)

    def _restart(self):
        self.manager.stop()
        os.execv(sys.executable, [sys.executable, "-m", "steamless_controller"] + sys.argv[1:])
