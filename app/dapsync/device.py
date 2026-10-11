"""Finding the card, and mounting / ejecting the V1 through udisks on the host D-Bus (SPEC §5)."""
import logging
import os
import threading
import time
from pathlib import Path

from jeepney import DBusAddress, new_method_call
from jeepney.io.blocking import open_dbus_connection
from jeepney.wrappers import DBusErrorResponse, unwrap_msg

from . import config
from .manifest import read_device

log = logging.getLogger("dapsync.device")

CARD_FS = {"exfat", "vfat", "msdos", "fat"}
V1_VENDOR = "tempotec"
UD = "org.freedesktop.UDisks2"
NO_INTERACTION = {"auth.no_user_interaction": ("b", True)}


def is_v1(vendor, model):
    """udisks reports the V1 as Vendor "TempoTec", Model "V1 U-DISK" (sysfs pads them with spaces)."""
    v = " ".join((vendor or "").replace("_", " ").split()).casefold()
    m = " ".join((model or "").replace("_", " ").split()).casefold()
    return v.startswith(V1_VENDOR) and m.startswith("v1")


class DeviceError(Exception):
    pass


def _unescape_mountinfo(s):
    return s.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def card_mounts():
    """FAT/exFAT filesystems mounted directly below MEDIA: [(Path, fstype)]."""
    out = []
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return out
    media = str(config.MEDIA).rstrip("/")
    for line in lines:
        left, _, right = line.partition(" - ")
        fields = left.split()
        if len(fields) < 5 or not right:
            continue
        mp = _unescape_mountinfo(fields[4])
        fstype = right.split()[0]
        if os.path.dirname(mp) == media and fstype in CARD_FS:
            out.append((Path(mp), fstype))
    return out


def space(root):
    st = os.statvfs(root)
    return {"free_bytes": st.f_bavail * st.f_frsize, "total_bytes": st.f_blocks * st.f_frsize}


def host_to_container(host_path):
    root = config.HOST_MEDIA_ROOT
    if root and (host_path == root or host_path.startswith(root + "/")):
        return config.MEDIA / os.path.relpath(host_path, root)
    return None


def container_to_host(path):
    rel = os.path.relpath(str(path), str(config.MEDIA))
    return f"{config.HOST_MEDIA_ROOT}/{rel}" if config.HOST_MEDIA_ROOT else None


def scan():
    """The current card situation: a registered card, unregistered storage, or nothing."""
    mounts = card_mounts()
    for root, fstype in mounts:
        dev = read_device(root)
        if dev and dev.get("device_id"):
            return {"status": "registered", "root": root, "fstype": fstype, "device": dev}
    for root, fstype in mounts:
        return {"status": "unregistered", "root": root, "fstype": fstype}
    return {"status": "none"}


def _bytes_str(v):
    return bytes(v).rstrip(b"\0").decode("utf-8", "replace")


class UDisks:
    """udisks2 on the host system bus. Calls run as the container user, so polkit decides:
    unmounting what this uid mounted needs no rule; mounting and powering off do (deploy/50-dapsync-udisks.rules)."""

    def __init__(self):
        self._conn = None
        self._lock = threading.Lock()
        self.available = os.path.exists("/run/dbus/system_bus_socket")

    def _call(self, path, interface, method, signature=None, body=()):
        with self._lock:
            for attempt in (0, 1):
                try:
                    if self._conn is None:
                        self._conn = open_dbus_connection(bus="SYSTEM")
                    msg = new_method_call(DBusAddress(path, bus_name=UD, interface=interface), method,
                                          signature, body)
                    return unwrap_msg(self._conn.send_and_get_reply(msg, timeout=60))
                except DBusErrorResponse:
                    raise
                except (OSError, ConnectionError, TimeoutError) as e:
                    self._conn = None
                    if attempt:
                        raise DeviceError(f"udisks unreachable: {e}") from e

    def objects(self):
        return self._call("/org/freedesktop/UDisks2", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")[0]

    def find_v1(self):
        """The V1's filesystem, mounted or not: {block, drive, device, mount_points}."""
        objs = self.objects()
        drives = {p: i[f"{UD}.Drive"] for p, i in objs.items() if f"{UD}.Drive" in i}
        v1 = {p for p, d in drives.items() if is_v1(d["Vendor"][1], d["Model"][1])}
        for path, ifaces in sorted(objs.items()):
            block, fs = ifaces.get(f"{UD}.Block"), ifaces.get(f"{UD}.Filesystem")
            if block and fs and block["Drive"][1] in v1:
                return {"block": path, "drive": block["Drive"][1], "device": _bytes_str(block["Device"][1]),
                        "mount_points": [_bytes_str(m) for m in fs["MountPoints"][1]]}
        return None

    def block_for_mount(self, host_path):
        for path, ifaces in self.objects().items():
            fs, block = ifaces.get(f"{UD}.Filesystem"), ifaces.get(f"{UD}.Block")
            if fs and block and host_path in [_bytes_str(m) for m in fs["MountPoints"][1]]:
                return path, block["Drive"][1]
        return None, None

    def mount(self, block):
        return self._call(block, f"{UD}.Filesystem", "Mount", "a{sv}", (NO_INTERACTION,))[0]

    def unmount(self, block):
        self._call(block, f"{UD}.Filesystem", "Unmount", "a{sv}", (NO_INTERACTION,))

    def power_off(self, drive):
        self._call(drive, f"{UD}.Drive", "PowerOff", "a{sv}", (NO_INTERACTION,))


def is_not_authorized(e):
    return isinstance(e, DBusErrorResponse) and "NotAuthorized" in (e.name or "")


def is_busy(e):
    return isinstance(e, DBusErrorResponse) and "DeviceBusy" in (e.name or "")


def eject(udisks, root):
    """Flush, unmount (3 tries, 1 s apart, while busy), then power off. Returns a message for the UI."""
    os.sync()
    host_path = container_to_host(root)
    if not (udisks.available and host_path):
        return {"ok": True, "message": "Writes flushed. Safe to unplug."}
    try:
        block, drive = udisks.block_for_mount(host_path)
    except (DeviceError, DBusErrorResponse) as e:
        log.warning("eject: %s", e)
        return {"ok": True, "message": "Writes flushed. Safe to unplug."}
    if not block:
        return {"ok": True, "message": "Writes flushed. Safe to unplug."}
    for attempt in range(3):
        try:
            udisks.unmount(block)
            break
        except DBusErrorResponse as e:
            if is_busy(e) and attempt < 2:
                time.sleep(1)
                continue
            if is_busy(e):
                return {"ok": False, "message": "The card is busy: close any window or terminal open on it, "
                                                "then try again."}
            log.warning("unmount refused: %s %s", e.name, e.data)
            return {"ok": True, "message": "Writes flushed. Safe to unplug."}
    try:
        udisks.power_off(drive)
        return {"ok": True, "message": "Ejected. Safe to unplug."}
    except DBusErrorResponse as e:
        log.info("power-off refused (%s); the card is unmounted", e.name)
        return {"ok": True, "message": "Unmounted. Safe to unplug."}
