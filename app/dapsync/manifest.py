"""`/.dapsync/` on the card: device.json and manifest.json (SPEC §5, §5.3)."""
import json
import os
import threading
import uuid

from .db import now

SCHEMA = 3


def _write_atomic(path, data):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def read_device(root):
    try:
        return json.loads((root / ".dapsync" / "device.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def register(root, label):
    d = root / ".dapsync"
    d.mkdir(exist_ok=True)
    device = {"device_id": str(uuid.uuid4()), "registered_at": now(), "label": label}
    _write_atomic(d / "device.json", json.dumps(device, indent=2))
    m = Manifest(root, empty(device["device_id"]))
    m.save()
    return device


def empty(device_id):
    return {"schema": SCHEMA, "device_id": device_id, "last_sync": None, "playlists": {}, "files": {}}


class Manifest:
    """What DapSync wrote to the card. Only paths listed here are ever modified or deleted."""

    def __init__(self, root, data):
        self.root = root
        self.data = data
        self.lock = threading.RLock()
        self.pending = {}

    @classmethod
    def load(cls, root, device_id):
        try:
            data = json.loads((root / ".dapsync" / "manifest.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = empty(device_id)
        data.setdefault("playlists", {})
        data.setdefault("files", {})
        return cls(root, data)

    @property
    def playlists(self):
        return self.data["playlists"]

    @property
    def files(self):
        return self.data["files"]

    def save(self):
        with self.lock:
            text = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
            _write_atomic(self.root / ".dapsync" / "manifest.json", text)

    def files_of(self, pid):
        with self.lock:
            return {p: f for p, f in self.files.items() if f["playlist_id"] == pid}

    def apply_rename(self, pid, old, new):
        with self.lock:
            for rel in list(self.files):
                if rel.startswith(old + "/"):
                    self.files[new + rel[len(old):]] = self.files.pop(rel)
            self.playlists.setdefault(pid, {})["folder"] = new

    # ---- journal: card writes that happen before the manifest records them ----

    def journal(self, key, value):
        """Record (value) or clear (None) an in-flight card change in /.dapsync/pending.json."""
        with self.lock:
            if value is None:
                self.pending.pop(key, None)
            else:
                self.pending[key] = value
            path = self.root / ".dapsync" / "pending.json"
            if self.pending:
                _write_atomic(path, json.dumps(self.pending, ensure_ascii=False))
            else:
                path.unlink(missing_ok=True)

    def recover(self, save):
        """Bring the manifest in line with the card (SPEC §5.3):
        - replay the journal: adopt files renamed into place before an unplug, finish folder renames;
        - forget files that are gone (deleted by hand, or an unsaved removal), so they are added again.
        With save=False only the in-memory copy changes (the update check never writes the card).
        Returns the number of changes."""
        if read_device(self.root) is None:  # card gone or unreadable: every file would look missing
            return 0
        changes = 0
        path = self.root / ".dapsync" / "pending.json"
        try:
            pending = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pending = {}
        with self.lock:
            for key, value in pending.items():
                kind, _, arg = key.partition(":")
                if kind == "rename":
                    old, new, tmp = value
                    if save and (self.root / tmp).exists() and not (self.root / new).exists():
                        os.rename(self.root / tmp, self.root / new)
                    if not (self.root / old).exists() and (self.root / new).exists():
                        self.apply_rename(arg, old, new)
                        changes += 1
                elif kind == "file" and arg not in self.files and (self.root / arg).exists():
                    self.files[arg] = dict(value, size=(self.root / arg).stat().st_size)
                    changes += 1
            for rel, f in list(self.files.items()):
                if not (self.root / rel).exists():
                    del self.files[rel]
                    mp = self.playlists.get(f["playlist_id"])
                    if mp:
                        mp["entries"] = [e for e in mp.get("entries", []) if e["video_id"] != f["entry_video_id"]]
                    changes += 1
            if save and read_device(self.root) is not None:
                if changes:
                    self.save()
                path.unlink(missing_ok=True)
        return changes
