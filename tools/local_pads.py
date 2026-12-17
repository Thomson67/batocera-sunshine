"""Prefer Batocera pads over Sunshine's UHID gamepads for this session."""
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import signal
import time

INPUT = Path("/sys/class/input")
UDEV = Path("/run/udev/data")
UHID = Path("/sys/devices/virtual/misc/uhid")
VIRTUAL = Path("/sys/devices/virtual")
DRIVERS = Path("/sys/bus/hid/drivers")
LOCK = Path("/run/batocera-sunshine-pads.lock")
PREFIX = "Sunshine (libvirtualhid) "
PHYS = "libvirtualhid/uhid/"
INTERVAL = 0.6


def log(text):
    try:
        print(time.strftime("[%H:%M:%S]"), text, flush=True)
    except OSError:
        pass  # A log write failure must never prevent restoration.


def field(path):
    return path.read_text(errors="replace").strip()


def bits(path):
    # Input sysfs prints native unsigned longs, most significant word first.
    words = field(path).split()
    return sum(int(word, 16) << (64 * i) for i, word in enumerate(reversed(words)))


def is_pad(node):
    # A motion sensor, touchpad or absolute mouse can also have a jsN node.
    # Consume Batocera's udev classification without launching udevadm in a loop.
    event = next(node.glob("event[0-9]*"), None)
    if not event:
        return False
    try:
        number = field(event / "dev")
        if re.fullmatch(r"[0-9]+:[0-9]+", number):
            for prop in field(UDEV / ("c" + number)).splitlines():
                if prop.startswith("E:ID_INPUT_JOYSTICK="):
                    return prop == "E:ID_INPUT_JOYSTICK=1"
    except OSError:
        pass
    # Missing or incomplete udev database, e.g. right after hotplug.
    buttons = bits(node / "capabilities/key")
    return bool((buttons >> 0x120) & 0xffffffff)


def identity(hid):
    props = dict(line.split("=", 1) for line in field(hid / "uevent").splitlines() if "=" in line)
    return props.get("HID_NAME", ""), props.get("HID_PHYS", "")


@dataclass(frozen=True)
class Remote:
    hid: Path
    name: str
    phys: str
    driver: Path
    inode: int

    def matches(self):
        return (self.hid.parent == UHID and self.driver.parent == DRIVERS
                and re.fullmatch(r"[0-9A-Fa-f]{4,8}:[0-9A-Fa-f]{4,8}:[0-9A-Fa-f]{4,8}\.[0-9A-Fa-f]{4,8}", self.hid.name)
                and self.name.startswith(PREFIX) and self.phys.startswith(PHYS)
                and self.hid.stat().st_ino == self.inode
                and identity(self.hid) == (self.name, self.phys))

    def bound(self):
        return (self.hid / "driver").is_symlink()

    def change(self, hide):
        # Revalidate just before writing. Never guess a driver or detach
        # anything based on a controller name, VID:PID or event number alone.
        if not self.matches():
            return False
        if hide:
            if (self.hid / "driver").resolve(strict=True) != self.driver:
                return False
            if (self.driver / "bind").is_symlink() or not os.access(self.driver / "bind", os.W_OK):
                raise PermissionError("rattachement impossible")
        elif self.bound():
            return False
        target = self.driver / ("unbind" if hide else "bind")
        # No O_CREAT or truncation. One sysfs write per transition.
        fd = os.open(target, os.O_WRONLY | os.O_NOFOLLOW)
        try:
            data = self.hid.name.encode("ascii")
            if os.write(fd, data) != len(data):
                raise OSError("écriture HID incomplète")
        finally:
            os.close(fd)
        if self.hid.exists() and self.bound() == hide:
            raise OSError("le pilote HID n'a pas changé d’état")
        return True


def scan():
    local, remote, skipped = [], set(), set()
    for entry in INPUT.glob("input[0-9]*"):
        try:
            node = entry.resolve(strict=True)
            if not is_pad(node):
                continue
            name = field(node / "name")
            parent = node.parent.parent
            if parent.parent == UHID:
                # A Bluetooth DualSense can also be under virtual/misc/uhid.
                label, phys = identity(parent)
                if phys.startswith(PHYS) or "libvirtualhid" in label.lower() or "libvirtualhid" in name.lower():
                    if label.startswith(PREFIX) and phys.startswith(PHYS):
                        driver = (parent / "driver").resolve(strict=True)
                        pad = Remote(parent, label, phys, driver, parent.stat().st_ino)
                        if pad.matches():
                            remote.add(pad)
                            continue
                    skipped.add(name)
                    continue
            elif "libvirtualhid" in name.lower():
                skipped.add(name)
                continue
            elif VIRTUAL in node.parents:
                continue  # Synthetic uinput devices (including evmapy).
            if field(node / "id/bustype") in ("0003", "0005"):
                local.append(name)
        except (OSError, ValueError):
            continue  # Hotplug may remove any child while enumerating.
    return sorted(local), remote, sorted(skipped)


class Priority:
    def __init__(self):
        self.held = set()
        self.pending = set()
        self.retry = {}
        self.reported = set()
        self.empty = 0

    def failed(self, pad, action, exc, delay):
        # A persistent driver error must not fill the service log.
        if pad not in self.reported:
            log(f"{action} impossible pour {pad.hid.name} ({exc})")
            self.reported.add(pad)
        self.retry[pad] = time.monotonic() + delay

    def restore(self, *, force=True):
        for pad in list(self.held):
            if not force and self.retry.get(pad, 0) > time.monotonic():
                continue
            try:
                pad.change(False)
            except OSError as exc:
                if pad.hid.exists():
                    self.failed(pad, "Rattachement", exc, 5)
                    continue
            self.held.remove(pad)
            self.retry.pop(pad, None)
            self.reported.discard(pad)

    def step(self):
        local, remote, _ = scan()
        # A stopped stream destroys its UHID devices. Do not retain stale IDs.
        self.held = {pad for pad in self.held if pad.hid.exists() and not pad.bound()}
        present = remote | self.held
        self.reported.intersection_update(present)
        now = time.monotonic()
        self.retry = {p: t for p, t in self.retry.items() if p in present and t > now}
        self.empty = 0 if local else self.empty + 1
        if not local:
            self.pending.clear()
            if self.empty >= 3:
                self.restore(force=False)
            return
        # Confirm both sides twice. Give a newly created controller time to initialize.
        for pad in self.pending & remote:
            if pad in self.retry:
                continue
            try:
                if pad.change(True):
                    self.held.add(pad)
                    self.reported.discard(pad)
            except OSError as exc:
                self.failed(pad, "Suspension", exc, 15)
        self.pending = remote


def status():
    local, remote, skipped = scan()
    print("Locales USB/Bluetooth ·", ", ".join(local) or "aucune")
    print("Moonlight prises en charge et visibles ·", len(remote))
    if skipped:
        print("Profils laissés intacts ·", ", ".join(skipped))
    if LOCK.exists():
        with LOCK.open() as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Surveillance active · manettes suspendues", handle.read().strip() or "0")


def watch(active, wait_seconds=0):
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    with LOCK.open("a") as lock:
        # A previous service instance may still be restoring its pads.
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if stopping or not active():
                    return
                if time.monotonic() >= deadline:
                    return  # Repeated 'pads on' while another watcher owns the lock.
                time.sleep(.1)
        policy = Priority()
        try:
            count = None
            while not stopping and active():
                policy.step()
                if count != len(policy.held):
                    count = len(policy.held)
                    lock.truncate(0)
                    print(count, file=lock, flush=True)
                time.sleep(INTERVAL)
        finally:
            for _ in range(3):
                policy.restore()
                if not policy.held:
                    break
                time.sleep(0.3)
            if policy.held:
                log("Reconnexion Moonlight nécessaire pour recréer les manettes.")
