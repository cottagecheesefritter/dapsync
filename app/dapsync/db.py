"""Host SQLite (SPEC §8). Holds the login, the Sync switches and caches."""
import json
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
-- sync_enabled NULL = a new playlist whose switch hasn't been decided (SPEC §2).
CREATE TABLE IF NOT EXISTS playlists (
    playlist_id TEXT PRIMARY KEY,
    name TEXT,
    folder_name TEXT,
    sync_enabled INTEGER,
    privacy TEXT,
    item_count INTEGER,
    has_custom_cover INTEGER,
    cover_source TEXT,
    cover_sha1 TEXT,
    thumbnail_url TEXT,
    last_seen TEXT
);
CREATE TABLE IF NOT EXISTS entries (
    playlist_id TEXT,
    video_id TEXT,
    added_at TEXT,
    position INTEGER,
    title TEXT,
    PRIMARY KEY (playlist_id, video_id)
);
-- One row per entry videoId: Data API facts, ytmusicapi enrichment and the
-- resolved source (SPEC §4.3). meta holds the source's tag fields and skip reason.
CREATE TABLE IF NOT EXISTS tracks (
    video_id TEXT PRIMARY KEY,
    title TEXT,
    artists TEXT,
    duration INTEGER,
    video_type TEXT,
    thumbnail_url TEXT,
    region_blocked INTEGER,
    source_video_id TEXT,
    source_kind TEXT,
    meta TEXT,
    retry INTEGER NOT NULL DEFAULT 0,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    label TEXT,
    last_seen TEXT,
    last_sync TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT,
    started TEXT,
    ended TEXT,
    status TEXT,
    summary TEXT
);
"""


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DB:
    def __init__(self, path=None):
        path = path or config.DB_PATH
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)

    def execute(self, sql, params=()):
        with self._lock:
            return self._conn.execute(sql, params)

    def executemany(self, sql, rows):
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.executemany(sql, rows)
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def all(self, sql, params=()):
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        with self._lock:
            r = self._conn.execute(sql, params).fetchone()
            return dict(r) if r else None

    # key/value

    def get(self, key, default=None):
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(r["value"]) if r else default

    def put(self, key, value):
        self.execute("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value)))

    def delete(self, key):
        self.execute("DELETE FROM kv WHERE key=?", (key,))

    # playlists

    def playlist(self, pid):
        return self.one("SELECT * FROM playlists WHERE playlist_id=?", (pid,))

    def playlists(self):
        return {r["playlist_id"]: r for r in self.all("SELECT * FROM playlists")}

    def upsert_playlist(self, pid, **fields):
        cols = ["playlist_id", *fields]
        sets = ", ".join(f"{c}=excluded.{c}" for c in fields) or "playlist_id=playlist_id"
        self.execute(f"INSERT INTO playlists({', '.join(cols)}) VALUES({', '.join('?' * len(cols))}) "
                     f"ON CONFLICT(playlist_id) DO UPDATE SET {sets}", (pid, *fields.values()))

    # tracks

    def tracks(self, video_ids=None):
        if video_ids is None:
            rows = self.all("SELECT * FROM tracks")
        else:
            rows = []
            ids = list(video_ids)
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                rows += self.all(f"SELECT * FROM tracks WHERE video_id IN ({','.join('?' * len(chunk))})", chunk)
        out = {}
        for r in rows:
            r["artists"] = json.loads(r["artists"] or "[]")
            r["meta"] = json.loads(r["meta"] or "{}")
            out[r["video_id"]] = r
        return out

    def save_track(self, t):
        self.execute(
            "INSERT INTO tracks(video_id, title, artists, duration, video_type, thumbnail_url, region_blocked,"
            " source_video_id, source_kind, meta, retry, resolved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(video_id) DO UPDATE SET title=excluded.title, artists=excluded.artists,"
            " duration=excluded.duration, video_type=excluded.video_type, thumbnail_url=excluded.thumbnail_url,"
            " region_blocked=excluded.region_blocked, source_video_id=excluded.source_video_id,"
            " source_kind=excluded.source_kind, meta=excluded.meta, retry=excluded.retry,"
            " resolved_at=excluded.resolved_at",
            (t["video_id"], t.get("title"), json.dumps(t.get("artists") or []), t.get("duration"),
             t.get("video_type"), t.get("thumbnail_url"), int(bool(t.get("region_blocked"))),
             t.get("source_video_id"), t.get("source_kind"), json.dumps(t.get("meta") or {}),
             int(bool(t.get("retry"))), t.get("resolved_at") or now()))
