"""Settings from the environment (SPEC §3)."""
import os
from pathlib import Path

CONFIG = Path(os.environ.get("DAPSYNC_CONFIG", "/config"))
STAGING = Path(os.environ.get("DAPSYNC_STAGING", "/staging"))
MEDIA = Path(os.environ.get("DAPSYNC_MEDIA", "/media"))
# The same directory as MEDIA, as the host sees it. udisks reports host paths.
HOST_MEDIA_ROOT = os.environ.get("DAPSYNC_HOST_MEDIA_ROOT", "").rstrip("/")

CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
REGION = os.environ.get("DAPSYNC_REGION", "US").upper()

PORT = 8484
WEB = Path(__file__).resolve().parent / "web"
DB_PATH = CONFIG / "dapsync.db"
COOKIES = CONFIG / "cookies.txt"
COVER_CACHE = CONFIG / "covers"

# Never synced and never shown (SPEC §1).
SYSTEM_PLAYLISTS = frozenset({"LM", "LL", "WL", "RDPN", "SE"})

# Space estimate: duration x 160 kbps x 1.1 (SPEC §5).
BYTES_PER_SECOND = 160_000 / 8 * 1.1
# Kept free on the card on top of the estimate.
SPACE_RESERVE = 64 * 1024 * 1024

ALBUM_ARTIST = "DapSync"
PLAYLISTS_DIR = "Playlists"
DOWNLOAD_WORKERS = 2
LOOKUP_WORKERS = 3
