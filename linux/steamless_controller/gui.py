"""The main window: status, button remapping with profiles, trackpads, settings."""

import copy
import os

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QKeySequence, QPainter, QPainterPath, QPalette, QPen,
                           QIcon)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QComboBox, QDialog,
                               QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                               QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget,
                               QTabWidget, QVBoxLayout, QWidget, QLineEdit, QCompleter)

from . import APP_NAME, BUILD_TAG
from .autostart import autostart_enabled, set_autostart
from .bindings import (PHYSICAL, PHYSICAL_LABEL, PAD_TARGETS, MOUSE_TARGETS, PAD_MODES,
                       default_profile, describe, all_key_codes, key_name, pretty_key)


class Context(QObject):
    """Settings and manager, plus one signal everything listens to so the
    window and the tray menu never disagree."""
    changed = Signal()
    status = Signal()

    def __init__(self, settings, manager):
        super().__init__()
        self.settings, self.manager = settings, manager

    def set(self, key, value):
        if getattr(self.settings, key) != value:
            self.settings.set(key, value)
            if key in ("enabled", "pause_for_steam"):
                self.manager.rescan_now()
            self.changed.emit()

    def set_binding(self, physical, action):
        prof = copy.deepcopy(self.settings.profile)
        prof["buttons"][physical] = action
        self.settings.update_profile(self.settings.active_profile, prof)
        self.changed.emit()

    def set_pad_mode(self, side, mode):
        prof = copy.deepcopy(self.settings.profile)
        prof[side] = mode
        self.settings.update_profile(self.settings.active_profile, prof)
        self.changed.emit()


# ---------------------------------------------------------------------------
# Small widgets
# ---------------------------------------------------------------------------

class Toggle(QAbstractButton):
    """A pill switch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 24)

    def sizeHint(self):
        return QSize(44, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        on = self.isChecked()
        track = pal.color(QPalette.Highlight) if on else pal.color(QPalette.Mid)
        if not self.isEnabled():
            track.setAlpha(90)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 2, 44, 20), 10, 10)
        p.setBrush(QColor("#ffffff"))
        x = 24 if on else 4
        p.drawEllipse(QRectF(x, 4, 16, 16))


def card():
    f = QFrame()
    f.setObjectName("card")
    return f


def heading(text, size=15):
    l = QLabel(text)
    f = l.font()
    f.setPointSizeF(size)
    f.setWeight(QFont.DemiBold)
    l.setFont(f)
    return l


def muted(text):
    l = QLabel(text)
    l.setObjectName("muted")
    l.setWordWrap(True)
    return l


def switch_row(title, subtitle, checked, on_toggle):
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(0, 6, 0, 6)
    v = QVBoxLayout()
    v.setSpacing(1)
    v.addWidget(QLabel(title))
    if subtitle:
        v.addWidget(muted(subtitle))
    h.addLayout(v, 1)
    t = Toggle()
    t.setChecked(checked)
    t.toggled.connect(on_toggle)
    h.addWidget(t, 0, Qt.AlignVCenter)
    return row, t


# ---------------------------------------------------------------------------
# Controller picture: lights up held buttons, click one to remap it
# ---------------------------------------------------------------------------

class ControllerView(QWidget):
    clicked = Signal(str)

    # Shapes on a 520 x 300 canvas: id -> ("circle", cx, cy, r) / ("rect", x, y, w, h, radius)
    SHAPES = {
        "LB": ("rect", 70, 22, 110, 18, 8), "RB": ("rect", 340, 22, 110, 18, 8),
        "LT_FULL": ("rect", 90, 0, 80, 16, 6), "RT_FULL": ("rect", 350, 0, 80, 16, 6),
        "LPAD_CLICK": ("circle", 150, 175, 50), "RPAD_CLICK": ("circle", 370, 175, 50),
        "LS": ("circle", 205, 92, 22), "RS": ("circle", 315, 92, 22),
        "DPAD_UP": ("rect", 110, 70, 16, 18, 3), "DPAD_DOWN": ("rect", 110, 106, 16, 18, 3),
        "DPAD_LEFT": ("rect", 90, 89, 18, 16, 3), "DPAD_RIGHT": ("rect", 128, 89, 18, 16, 3),
        "Y": ("circle", 410, 74, 11), "A": ("circle", 410, 118, 11),
        "X": ("circle", 388, 96, 11), "B": ("circle", 432, 96, 11),
        "VIEW": ("circle", 238, 58, 8), "MENU": ("circle", 282, 58, 8),
        "STEAM": ("circle", 260, 150, 13), "QAM": ("circle", 260, 185, 8),
        "L4": ("rect", 40, 235, 46, 16, 6), "L5": ("rect", 40, 258, 46, 16, 6),
        "R4": ("rect", 434, 235, 46, 16, 6), "R5": ("rect", 434, 258, 46, 16, 6),
    }
    LABELS = {"Y": "Y", "A": "A", "X": "X", "B": "B", "LB": "LB", "RB": "RB",
              "LT_FULL": "LT", "RT_FULL": "RT", "L4": "L4", "L5": "L5", "R4": "R4", "R5": "R5",
              "LS": "L3", "RS": "R3", "VIEW": "⧉", "MENU": "≡", "STEAM": "S", "QAM": "…"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.live = set()
        self.selected = None
        self.hover = None
        self.setMouseTracking(True)
        self.setMinimumSize(360, 210)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self):
        return QSize(520, 300)

    def heightForWidth(self, w):
        return int(w * 300 / 520)

    def _transform(self):
        s = min(self.width() / 520, self.height() / 300)
        ox = (self.width() - 520 * s) / 2
        oy = (self.height() - 300 * s) / 2
        return s, ox, oy

    def _hit(self, pos):
        s, ox, oy = self._transform()
        x, y = (pos.x() - ox) / s, (pos.y() - oy) / s
        # smaller shapes first so the pads don't swallow the sticks
        for pid, sh in sorted(self.SHAPES.items(), key=lambda kv: kv[1][3] if kv[1][0] == "circle" else 0):
            if sh[0] == "circle" and (x - sh[1]) ** 2 + (y - sh[2]) ** 2 <= sh[3] ** 2:
                return pid
            if sh[0] == "rect" and sh[1] <= x <= sh[1] + sh[3] and sh[2] <= y <= sh[2] + sh[4]:
                return pid
        return None

    def mouseMoveEvent(self, ev):
        h = self._hit(ev.position())
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.setToolTip(PHYSICAL_LABEL.get(h, "") if h else "")
            self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mousePressEvent(self, ev):
        h = self._hit(ev.position())
        if h:
            self.clicked.emit(h)

    def set_live(self, live):
        live = set(live)
        if live != self.live:
            self.live = live
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s, ox, oy = self._transform()
        p.translate(ox, oy)
        p.scale(s, s)
        pal = self.palette()
        dark = pal.color(QPalette.Window).lightness() < 128
        body = QColor("#2b3038") if dark else QColor("#d9dde3")
        edge = QColor("#3b424d") if dark else QColor("#b9bfc8")
        part = QColor("#3d4450") if dark else QColor("#f3f5f8")
        text = pal.color(QPalette.WindowText)
        accent = pal.color(QPalette.Highlight)

        # body
        path = QPainterPath()
        path.addRoundedRect(QRectF(60, 34, 400, 140), 60, 60)
        grip_l = QPainterPath()
        grip_l.addRoundedRect(QRectF(40, 90, 150, 190), 70, 70)
        grip_r = QPainterPath()
        grip_r.addRoundedRect(QRectF(330, 90, 150, 190), 70, 70)
        path = path.united(grip_l).united(grip_r)
        p.setPen(QPen(edge, 2))
        p.setBrush(body)
        p.drawPath(path)

        f = p.font()
        f.setPointSizeF(7.5)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        for pid, sh in self.SHAPES.items():
            lit = pid in self.live
            sel = pid == self.selected
            hov = pid == self.hover
            fill = accent if lit else part
            pen = QPen(accent if (sel or hov) else edge, 3 if sel else 1.5)
            p.setPen(pen)
            p.setBrush(fill)
            if sh[0] == "circle":
                r = QRectF(sh[1] - sh[3], sh[2] - sh[3], sh[3] * 2, sh[3] * 2)
                p.drawEllipse(r)
            else:
                r = QRectF(sh[1], sh[2], sh[3], sh[4])
                p.drawRoundedRect(r, sh[5], sh[5])
            label = self.LABELS.get(pid)
            if label:
                p.setPen(QColor("#ffffff") if lit else text)
                p.drawText(r, Qt.AlignCenter, label)
        # the back buttons are underneath; say so
        p.setPen(text)
        f.setPointSizeF(6.5)
        f.setWeight(QFont.Normal)
        p.setFont(f)
        p.drawText(QRectF(20, 278, 90, 14), Qt.AlignCenter, "back, left")
        p.drawText(QRectF(410, 278, 90, 14), Qt.AlignCenter, "back, right")


# ---------------------------------------------------------------------------
# Choosing what a button does
# ---------------------------------------------------------------------------

def _qt_key_fallback(qkey):
    """For a platform that gives no scan code: the keys people bind most."""
    if Qt.Key_A <= qkey <= Qt.Key_Z:
        return "KEY_" + chr(qkey)
    if Qt.Key_0 <= qkey <= Qt.Key_9:
        return "KEY_" + chr(qkey)
    if Qt.Key_F1 <= qkey <= Qt.Key_F12:
        return f"KEY_F{qkey - Qt.Key_F1 + 1}"
    return {Qt.Key_Space: "KEY_SPACE", Qt.Key_Return: "KEY_ENTER", Qt.Key_Enter: "KEY_ENTER",
            Qt.Key_Escape: "KEY_ESC", Qt.Key_Tab: "KEY_TAB", Qt.Key_Backspace: "KEY_BACKSPACE",
            Qt.Key_Shift: "KEY_LEFTSHIFT", Qt.Key_Control: "KEY_LEFTCTRL", Qt.Key_Alt: "KEY_LEFTALT",
            Qt.Key_Meta: "KEY_LEFTMETA", Qt.Key_Up: "KEY_UP", Qt.Key_Down: "KEY_DOWN",
            Qt.Key_Left: "KEY_LEFT", Qt.Key_Right: "KEY_RIGHT", Qt.Key_Delete: "KEY_DELETE",
            Qt.Key_Home: "KEY_HOME", Qt.Key_End: "KEY_END", Qt.Key_PageUp: "KEY_PAGEUP",
            Qt.Key_PageDown: "KEY_PAGEDOWN"}.get(qkey)


class KeyCapture(QFrame):
    """Click, then press a key or a combination."""
    captured = Signal(list)

    MODS = {"KEY_LEFTCTRL", "KEY_RIGHTCTRL", "KEY_LEFTSHIFT", "KEY_RIGHTSHIFT",
            "KEY_LEFTALT", "KEY_RIGHTALT", "KEY_LEFTMETA", "KEY_RIGHTMETA"}

    def __init__(self):
        super().__init__()
        self.setObjectName("capture")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(70)
        self.keys = []
        self.held = set()
        self.label = QLabel("Click here, then press a key or a combination")
        self.label.setAlignment(Qt.AlignCenter)
        v = QVBoxLayout(self)
        v.addWidget(self.label)

    def focusInEvent(self, ev):
        self.label.setText("Press a key or a combination…")
        super().focusInEvent(ev)

    def _evdev_name(self, ev):
        code = ev.nativeScanCode() - 8   # X11 and Wayland hand Qt the xkb keycode
        if code > 0:
            return key_name(code)
        return _qt_key_fallback(ev.key())

    def keyPressEvent(self, ev):
        if ev.isAutoRepeat():
            return
        name = self._evdev_name(ev)
        if not name:
            return
        if not self.held:
            self.keys = []
        self.held.add(name)
        if name not in self.keys:
            self.keys.append(name)
        self._show()

    def keyReleaseEvent(self, ev):
        if ev.isAutoRepeat():
            return
        name = self._evdev_name(ev)
        self.held.discard(name)
        if not self.held and self.keys:
            # modifiers first: Ctrl + C, not C + Ctrl
            self.keys.sort(key=lambda k: k not in self.MODS)
            self._show()
            self.captured.emit(list(self.keys))

    def _show(self):
        self.label.setText(" + ".join(pretty_key(k) for k in self.keys))


class BindingDialog(QDialog):
    def __init__(self, physical, current, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{PHYSICAL_LABEL[physical]} — choose what it does")
        self.setMinimumWidth(520)
        self.result_action = current
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(heading(PHYSICAL_LABEL[physical], 13))
        top.addStretch()
        self.current = QLabel(f"Now: <b>{describe(current)}</b>")
        top.addWidget(self.current)
        v.addLayout(top)

        tabs = QTabWidget()
        v.addWidget(tabs)

        # Controller
        w = QWidget()
        g = QGridLayout(w)
        for i, (tid, (label, _)) in enumerate(PAD_TARGETS.items()):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(current == f"pad:{tid}")
            b.clicked.connect(lambda _=False, t=tid: self._pick(f"pad:{t}"))
            g.addWidget(b, i // 3, i % 3)
        tabs.addTab(w, "Xbox controller")

        # Keyboard
        w = QWidget()
        kv = QVBoxLayout(w)
        self.capture = KeyCapture()
        self.capture.captured.connect(lambda keys: self._set_pending("key:" + "+".join(keys)))
        kv.addWidget(self.capture)
        kv.addWidget(muted("Or pick one from the list (useful for keys your keyboard doesn't have, "
                           "like media keys):"))
        self.key_box = QComboBox()
        self.key_box.setEditable(True)
        self.key_box.setInsertPolicy(QComboBox.NoInsert)
        names = [key_name(c) for c in all_key_codes()]
        for n in names:
            self.key_box.addItem(f"{pretty_key(n)}   ({n})", n)
        self.key_box.completer().setFilterMode(Qt.MatchContains)
        self.key_box.completer().setCompletionMode(QCompleter.PopupCompletion)
        self.key_box.setCurrentIndex(-1)
        self.key_box.lineEdit().setPlaceholderText("Search keys…")
        self.key_box.activated.connect(
            lambda i: self._set_pending("key:" + self.key_box.itemData(i)))
        kv.addWidget(self.key_box)
        self.pending = QLabel("")
        kv.addWidget(self.pending)
        use = QPushButton("Use this key")
        use.clicked.connect(lambda: self._pick(self._pending) if self._pending else None)
        kv.addWidget(use, 0, Qt.AlignRight)
        kv.addStretch()
        self._pending = None
        tabs.addTab(w, "Keyboard")

        # Mouse
        w = QWidget()
        mg = QGridLayout(w)
        for i, (mid, label) in enumerate(MOUSE_TARGETS.items()):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(current == f"mouse:{mid}")
            b.clicked.connect(lambda _=False, m=mid: self._pick(f"mouse:{m}"))
            mg.addWidget(b, i // 2, i % 2)
        tabs.addTab(w, "Mouse")

        if current.startswith("key:"):
            tabs.setCurrentIndex(1)
        elif current.startswith("mouse:"):
            tabs.setCurrentIndex(2)

        bottom = QHBoxLayout()
        none = QPushButton("Do nothing")
        none.clicked.connect(lambda: self._pick("none"))
        bottom.addWidget(none)
        bottom.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        v.addLayout(bottom)

    def _set_pending(self, action):
        self._pending = action
        self.pending.setText(f"Selected: <b>{describe(action)}</b>")

    def _pick(self, action):
        self.result_action = action
        self.accept()


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

class HomePage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(16)
        v.addWidget(heading(APP_NAME, 20))

        c = card()
        cv = QVBoxLayout(c)
        top = QHBoxLayout()
        self.dot = QLabel("●")
        self.state = heading("…", 14)
        top.addWidget(self.dot)
        top.addWidget(self.state, 1)
        self.battery = QLabel("")
        top.addWidget(self.battery)
        cv.addLayout(top)
        self.detail = muted("")
        cv.addWidget(self.detail)
        self.view = ControllerView()
        self.view.clicked.connect(lambda pid: self.window().open_binding(pid))
        cv.addWidget(self.view, 1)
        cv.addWidget(muted("Buttons light up as you press them. Click one to change what it does."))
        v.addWidget(c, 1)

        q = card()
        qv = QVBoxLayout(q)
        qv.addWidget(heading("Quick switches", 12))
        s = ctx.settings
        self.toggles = {}
        for key, title, sub in (("enabled", "Enabled", "Use the controller through SteamlessController"),
                                ("trackpads", "Trackpads", "Off: both trackpads are ignored"),
                                ("haptics", "Haptic vibration", "Off: no clicks, ticks or rumble")):
            row, t = switch_row(title, sub, getattr(s, key), lambda on, k=key: ctx.set(k, on))
            self.toggles[key] = t
            qv.addWidget(row)
        v.addWidget(q)
        ctx.changed.connect(self.sync)

    def sync(self):
        for key, t in self.toggles.items():
            t.blockSignals(True)
            t.setChecked(getattr(self.ctx.settings, key))
            t.blockSignals(False)

    def update_status(self, st):
        if not st["enabled"]:
            text, color, detail = "Disabled", "#8a919c", "Switch Enabled on to use the controller."
        elif st["steam"]:
            text, color, detail = "Paused while Steam runs", "#8a919c", \
                "Steam is handling the controller. SteamlessController takes over again when Steam closes."
        elif st["problem"]:
            text, color, detail = "Needs attention", "#f0a93b", st["problem"]
        elif st["controllers"]:
            kinds = ", ".join(c["transport"] for c in st["controllers"])
            text, color = "Connected", "#3fbf6f"
            detail = f"Over {kinds}. Games see an Xbox 360 controller. Profile: {self.ctx.settings.active_profile}."
        else:
            text, color, detail = "Waiting for the controller", "#8a919c", \
                "Turn the controller on, or plug it in."
        self.state.setText(text)
        self.dot.setStyleSheet(f"color: {color}; font-size: 18px;")
        self.detail.setText(detail)
        bats = [c["battery"] for c in st["controllers"] if c["battery"]]
        if bats:
            pct, charge = bats[0]
            self.battery.setText(f"🔋 {pct}%" + (" ⚡" if charge == 2 else ""))
        else:
            self.battery.setText("")


class ButtonsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(12)
        v.addWidget(heading("Buttons", 20))
        v.addWidget(muted("Choose what each button does. Press a button on the controller to find it "
                          "in the list. Profiles let you keep a layout per game."))

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Profile"))
        self.profiles = QComboBox()
        self.profiles.setMinimumWidth(180)
        self.profiles.activated.connect(self._switch_profile)
        bar.addWidget(self.profiles)
        for text, slot in (("New", self._new), ("Duplicate", self._duplicate),
                           ("Rename", self._rename), ("Delete", self._delete),
                           ("Reset to default", self._reset)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        bar.addStretch()
        v.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(16)
        left = card()
        lv = QVBoxLayout(left)
        self.view = ControllerView()
        self.view.clicked.connect(self.edit)
        lv.addWidget(self.view)
        body.addWidget(left, 4)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        self.list = QVBoxLayout(inner)
        self.list.setSpacing(2)
        self.rows = {}
        group = None
        for pid, label, grp, _ in PHYSICAL:
            if grp != group:
                group = grp
                g = QLabel(grp.upper())
                g.setObjectName("group")
                self.list.addWidget(g)
            row = QFrame()
            row.setObjectName("row")
            h = QHBoxLayout(row)
            h.setContentsMargins(10, 4, 6, 4)
            dot = QLabel("●")
            dot.setObjectName("livedot")
            h.addWidget(dot)
            name = QLabel(label)
            name.setMinimumWidth(130)
            h.addWidget(name, 1)
            b = QPushButton("")
            b.setObjectName("binding")
            b.setMinimumWidth(150)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, p=pid: self.edit(p))
            h.addWidget(b)
            self.list.addWidget(row)
            self.rows[pid] = (row, dot, b)
        self.list.addStretch()
        scroll.setWidget(inner)
        self.scroll = scroll
        body.addWidget(scroll, 5)
        v.addLayout(body, 1)
        ctx.changed.connect(self.sync)
        self.sync()

    def sync(self):
        s = self.ctx.settings
        self.profiles.blockSignals(True)
        self.profiles.clear()
        for name in s.profiles:
            self.profiles.addItem(name)
        self.profiles.setCurrentText(s.active_profile)
        self.profiles.blockSignals(False)
        for pid, (_, _, b) in self.rows.items():
            b.setText(describe(s.profile["buttons"].get(pid, "none")))

    def set_live(self, live):
        self.view.set_live(live)
        for pid, (row, dot, _) in self.rows.items():
            on = pid in live
            if row.property("live") != on:
                row.setProperty("live", on)
                row.style().unpolish(row)
                row.style().polish(row)
                dot.setProperty("live", on)
                dot.style().unpolish(dot)
                dot.style().polish(dot)
                if on:
                    self.scroll.ensureWidgetVisible(row, 0, 40)

    def edit(self, pid):
        self.view.selected = pid
        self.view.update()
        current = self.ctx.settings.profile["buttons"].get(pid, "none")
        dlg = BindingDialog(pid, current, self)
        if dlg.exec() == QDialog.Accepted and dlg.result_action != current:
            self.ctx.set_binding(pid, dlg.result_action)
        self.view.selected = None
        self.view.update()

    # profiles
    def _profiles(self):
        return copy.deepcopy(self.ctx.settings.profiles)

    def _switch_profile(self, _=None):
        self.ctx.set("active_profile", self.profiles.currentText())

    def _ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "Profile name:", text=text)
        name = name.strip()
        if not ok or not name:
            return None
        if name in self.ctx.settings.profiles and name != text:
            QMessageBox.warning(self, title, f"There's already a profile called {name}.")
            return None
        return name

    def _new(self):
        name = self._ask_name("New profile")
        if name:
            p = self._profiles()
            p[name] = default_profile()
            self.ctx.settings.set("profiles", p)
            self.ctx.set("active_profile", name)
            self.ctx.changed.emit()

    def _duplicate(self):
        cur = self.ctx.settings.active_profile
        name = self._ask_name("Duplicate profile", f"{cur} copy")
        if name:
            p = self._profiles()
            p[name] = copy.deepcopy(p[cur])
            self.ctx.settings.set("profiles", p)
            self.ctx.set("active_profile", name)
            self.ctx.changed.emit()

    def _rename(self):
        cur = self.ctx.settings.active_profile
        name = self._ask_name("Rename profile", cur)
        if name and name != cur:
            p = {(name if k == cur else k): v for k, v in self._profiles().items()}
            self.ctx.settings.set("profiles", p)
            self.ctx.set("active_profile", name)
            self.ctx.changed.emit()

    def _delete(self):
        s = self.ctx.settings
        if len(s.profiles) == 1:
            QMessageBox.information(self, "Delete profile", "You need at least one profile.")
            return
        cur = s.active_profile
        if QMessageBox.question(self, "Delete profile", f"Delete the profile {cur}?") != QMessageBox.Yes:
            return
        p = self._profiles()
        del p[cur]
        s.set("active_profile", next(iter(p)))
        s.set("profiles", p)
        self.ctx.changed.emit()

    def _reset(self):
        cur = self.ctx.settings.active_profile
        if QMessageBox.question(self, "Reset profile",
                                f"Put every button in {cur} back to its default?") == QMessageBox.Yes:
            self.ctx.settings.update_profile(cur, default_profile())
            self.ctx.changed.emit()


class TrackpadsPage(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(16)
        v.addWidget(heading("Trackpads", 20))

        c = card()
        cv = QVBoxLayout(c)
        row, self.t_pads = switch_row("Trackpads", "Off: both trackpads are ignored completely",
                                      s.trackpads, lambda on: ctx.set("trackpads", on))
        cv.addWidget(row)
        row, self.t_hap = switch_row("Haptic vibration", "Clicks and ticks under your thumbs, and game rumble",
                                     s.haptics, lambda on: ctx.set("haptics", on))
        cv.addWidget(row)
        v.addWidget(c)

        c = card()
        g = QGridLayout(c)
        g.setColumnStretch(1, 1)
        self.modes = {}
        for r, (side, title) in enumerate((("left_pad", "Left trackpad"), ("right_pad", "Right trackpad"))):
            g.addWidget(QLabel(title), r, 0)
            box = QComboBox()
            for mid, label in PAD_MODES.items():
                box.addItem(label, mid)
            box.activated.connect(lambda i, sd=side, b=box: ctx.set_pad_mode(sd, b.itemData(i)))
            g.addWidget(box, r, 1)
            self.modes[side] = box
        g.addWidget(muted("Pressing a trackpad is a button too: change it on the Buttons page. "
                          "Layout is saved in the current profile."), 2, 0, 1, 2)
        v.addWidget(c)

        c = card()
        g = QGridLayout(c)
        g.setColumnStretch(1, 1)
        self.sliders, self.slider_labels = {}, {}
        for r, (key, title) in enumerate((("pointer_speed", "Mouse speed"), ("scroll_speed", "Scroll speed"))):
            g.addWidget(QLabel(title), r, 0)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(25, 300)
            sl.setSingleStep(5)
            sl.setPageStep(25)
            val = QLabel("")
            val.setMinimumWidth(48)
            sl.valueChanged.connect(lambda x, l=val: l.setText(f"{x}%"))
            sl.sliderReleased.connect(lambda k=key, w=sl: ctx.set(k, w.value()))
            sl.valueChanged.connect(lambda x, k=key, w=sl: None if w.isSliderDown() else ctx.set(k, x))
            g.addWidget(sl, r, 1)
            g.addWidget(val, r, 2)
            self.sliders[key] = sl
            self.slider_labels[key] = val
        row, self.t_nat = switch_row("Natural scrolling", "The page follows your thumb, like a touchscreen",
                                     s.natural_scroll, lambda on: ctx.set("natural_scroll", on))
        g.addWidget(row, 2, 0, 1, 3)
        v.addWidget(c)
        v.addStretch()
        ctx.changed.connect(self.sync)
        self.sync()

    def sync(self):
        s = self.ctx.settings
        for t, key in ((self.t_pads, "trackpads"), (self.t_hap, "haptics"), (self.t_nat, "natural_scroll")):
            t.blockSignals(True)
            t.setChecked(getattr(s, key))
            t.blockSignals(False)
        for side, box in self.modes.items():
            box.setCurrentIndex(box.findData(s.profile.get(side)))
        for key, sl in self.sliders.items():
            if not sl.isSliderDown():
                sl.blockSignals(True)
                sl.setValue(getattr(s, key))
                sl.blockSignals(False)
            self.slider_labels[key].setText(f"{sl.value()}%")


class SettingsPage(QWidget):
    def __init__(self, ctx, tray):
        super().__init__()
        self.ctx, self.tray = ctx, tray
        s = ctx.settings
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(16)
        v.addWidget(heading("Settings", 20))

        c = card()
        cv = QVBoxLayout(c)
        self.toggles = {}
        for key, title, sub in (
                ("enabled", "Enabled", "Use the controller through SteamlessController"),
                ("pause_for_steam", "Pause while Steam is running",
                 "Let Steam handle the controller while it's open, so you don't get double input"),
                ("notifications", "Show notifications", None)):
            row, t = switch_row(title, sub, getattr(s, key), lambda on, k=key: ctx.set(k, on))
            self.toggles[key] = t
            cv.addWidget(row)
        row, self.t_auto = switch_row("Start on login", None, autostart_enabled(), set_autostart)
        cv.addWidget(row)
        v.addWidget(c)

        c = card()
        cv = QVBoxLayout(c)
        cv.addWidget(heading("Updates", 12))
        row, t = switch_row("Check for updates", "Checks your fork's releases at launch and twice a day",
                            s.update_check, lambda on: ctx.set("update_check", on))
        self.toggles["update_check"] = t
        cv.addWidget(row)
        h = QHBoxLayout()
        self.update_label = muted(f"This is build {BUILD_TAG}.")
        h.addWidget(self.update_label, 1)
        self.install_btn = QPushButton("Install update")
        self.install_btn.setVisible(False)
        self.install_btn.clicked.connect(tray._install_update)
        h.addWidget(self.install_btn)
        b = QPushButton("Check now")
        b.clicked.connect(lambda: tray.check_updates(manual=True))
        h.addWidget(b)
        cv.addLayout(h)
        v.addWidget(c)

        c = card()
        cv = QHBoxLayout(c)
        cv.addWidget(muted("Something not working? The log says what the app saw."), 1)
        b = QPushButton("Open log")
        b.clicked.connect(tray._open_log)
        cv.addWidget(b)
        v.addWidget(c)
        v.addStretch()
        ctx.changed.connect(self.sync)

    def sync(self):
        for key, t in self.toggles.items():
            t.blockSignals(True)
            t.setChecked(getattr(self.ctx.settings, key))
            t.blockSignals(False)
        self.t_auto.blockSignals(True)
        self.t_auto.setChecked(autostart_enabled())
        self.t_auto.blockSignals(False)

    def show_update(self, result):
        if result is None:
            return
        if result.ok and result.newer:
            self.update_label.setText(f"Update available: {result.latest_tag} (you have {BUILD_TAG}).")
            self.install_btn.setVisible(bool(result.package_url))
        elif result.ok:
            self.update_label.setText(f"Up to date ({BUILD_TAG}).")
            self.install_btn.setVisible(False)
        else:
            self.update_label.setText(f"Couldn't check: {result.error}")


# ---------------------------------------------------------------------------
# Window
# ---------------------------------------------------------------------------

STYLE = """
#sidebar { background: palette(base); border: none; padding-top: 12px; outline: 0; }
#sidebar::item { padding: 10px 18px; border-radius: 8px; margin: 2px 10px; }
#sidebar::item:selected { background: palette(highlight); color: palette(highlighted-text); }
#card { background: palette(base); border: 1px solid palette(mid); border-radius: 12px; padding: 10px; }
#muted { color: palette(placeholder-text); }
#group { color: palette(placeholder-text); font-size: 8pt; font-weight: 600; padding: 12px 4px 4px 4px; }
#row { border-radius: 8px; }
#row[live="true"] { background: palette(highlight); }
#row[live="true"] QLabel { color: palette(highlighted-text); }
#livedot { color: palette(mid); font-size: 10px; }
#livedot[live="true"] { color: palette(highlighted-text); }
#binding { text-align: left; padding: 5px 10px; }
#capture { border: 2px dashed palette(mid); border-radius: 10px; }
#capture:focus { border-color: palette(highlight); }
"""


class MainWindow(QMainWindow):
    def __init__(self, ctx, tray):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon.fromTheme("steamless-controller", QIcon.fromTheme("input-gaming")))
        self.resize(1040, 680)
        self.setStyleSheet(STYLE)

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setFixedWidth(190)
        self.stack = QStackedWidget()
        self.home = HomePage(ctx)
        self.buttons = ButtonsPage(ctx)
        self.pads = TrackpadsPage(ctx)
        self.settings_page = SettingsPage(ctx, tray)
        for icon, name, page in (("go-home", "Home", self.home),
                                 ("input-gaming", "Buttons", self.buttons),
                                 ("input-touchpad", "Trackpads", self.pads),
                                 ("configure", "Settings", self.settings_page)):
            it = QListWidgetItem(QIcon.fromTheme(icon), name)
            it.setSizeHint(QSize(160, 42))
            self.nav.addItem(it)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        h.addWidget(self.nav)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        self.live_timer = QTimer(self)
        self.live_timer.timeout.connect(self._poll_live)
        self.live_timer.start(40)

    def _poll_live(self):
        if not self.isVisible():
            return
        live = self.ctx.manager.live_buttons()
        self.home.view.set_live(live)
        self.buttons.set_live(live)

    def update_status(self, st):
        self.home.update_status(st)

    def open_binding(self, pid):
        self.nav.setCurrentRow(1)
        self.buttons.edit(pid)

    def closeEvent(self, ev):
        # Closing the window leaves the app running in the tray.
        ev.ignore()
        self.hide()

    def present(self):
        self.show()
        self.raise_()
        self.activateWindow()
