"""Finding and talking to the controller's hidraw nodes."""

import errno
import fcntl
import os
import time
from dataclasses import dataclass

VALVE_VID = 0x28DE
# Wired, Bluetooth, wireless puck, Nereid receiver.
SC2026_PIDS = {0x1302: "wired", 0x1303: "bluetooth", 0x1304: "dongle", 0x1305: "dongle"}

# Vendor usage page 0xFF00, usage 0x01: the collection that carries game
# input. The puck's dock interface (usage 0x02) and the lizard-mode
# keyboard/mouse interfaces are left alone.
_VENDOR_COLLECTION = bytes([0x06, 0x00, 0xFF, 0x09, 0x01])


def _ioc(direction, type_, nr, size):
    return (direction << 30) | (size << 16) | (ord(type_) << 8) | nr


_IOC_WRITE, _IOC_READ = 1, 2


def HIDIOCSFEATURE(length):
    return _ioc(_IOC_WRITE | _IOC_READ, "H", 0x06, length)


def HIDIOCGFEATURE(length):
    return _ioc(_IOC_WRITE | _IOC_READ, "H", 0x07, length)


@dataclass
class Candidate:
    node: str        # /dev/hidrawN
    sysname: str     # hidrawN
    pid: int
    transport: str


def _read(path, mode="r"):
    try:
        with open(path, mode) as f:
            return f.read()
    except OSError:
        return None


def enumerate_candidates(sys_root="/sys/class/hidraw", dev_root="/dev"):
    """Every hidraw node that is a 2026 Steam Controller game-input interface."""
    out = []
    try:
        names = sorted(os.listdir(sys_root), key=lambda n: int(n[6:]) if n[6:].isdigit() else 0)
    except OSError:
        return out
    for name in names:
        uevent = _read(os.path.join(sys_root, name, "device", "uevent")) or ""
        hid_id = next((l.split("=", 1)[1] for l in uevent.splitlines() if l.startswith("HID_ID=")), "")
        parts = hid_id.split(":")
        if len(parts) != 3:
            continue
        try:
            bus, vid, pid = (int(p, 16) for p in parts)
        except ValueError:
            continue
        if vid != VALVE_VID or pid not in SC2026_PIDS:
            continue
        rdesc = _read(os.path.join(sys_root, name, "device", "report_descriptor"), "rb") or b""
        if rdesc and _VENDOR_COLLECTION not in rdesc:
            continue
        transport = "bluetooth" if bus == 0x05 else SC2026_PIDS[pid]
        out.append(Candidate(os.path.join(dev_root, name), name, pid, transport))
    return out


class HidrawDevice:
    """One open hidraw node. Feature reports and output reports, plus reads."""

    def __init__(self, node):
        self.node = node
        self.fd = os.open(node, os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    @property
    def is_open(self):
        return self.fd is not None

    def fileno(self):
        return self.fd

    def read(self, size=64):
        """One input report, or None if nothing is waiting."""
        try:
            return os.read(self.fd, size)
        except BlockingIOError:
            return None

    def write(self, data):
        """An output report (haptics). data[0] is the report ID."""
        os.write(self.fd, bytes(data))
        return True

    def send_feature(self, data, retries=50):
        """A feature report (command). Retries EPIPE, which a wireless link
        returns now and then, the same way the kernel driver does."""
        buf = bytearray(data)
        for _ in range(retries):
            try:
                fcntl.ioctl(self.fd, HIDIOCSFEATURE(len(buf)), buf)
                return True
            except OSError as e:
                if e.errno != errno.EPIPE:
                    raise
                time.sleep(0.02)
        return False
