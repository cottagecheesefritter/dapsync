# DapSync — Specification

Status: **v2.4, Opus-only, build in progress** (2026-10-08).
All defaults in v1.1 were confirmed by the user. v2.0 drops the FLAC source
(see Appendix B for why, and Appendix A for the preserved FLAC design).
v2.2 adds the API spike results: the scope stays read-only, ytmusicapi is used
without login, and there's a New playlists wizard step and a new UI art direction.
v2.3 adds the card spike results: **every playlist becomes an album** (its own
folder with a cover), and there are no `.m3u` files.
v2.4 drops the local covers folder: the user is making their playlists public,
so every cover comes from YouTube Music. v2.4 also records the decisions made
during the build (Appendix B, "build" rows) and the end-to-end test results (§11).

DapSync keeps a TempoTec V1 DAP's microSD card in sync with the YouTube Music
playlists the user created. Every track is downloaded with yt-dlp in
YouTube's best available audio format (Opus), never re-encoded.

---

## 1. Scope

### In scope
- Detect the V1 when plugged in by USB (it is USB Mass Storage, not MTP).
- Read **only playlists owned by the user's channel**. Ignore playlists saved
  from others (podcasts, albums, etc.). **Never sync the system playlists:**
  "Liked Music" (`LM`), the podcast playlists **"New Episodes"** (`RDPN`) and
  "Episodes for Later" (`SE`), Liked videos (`LL`), and Watch Later (`WL`).
  `playlists.list(mine=true)` doesn't return any of them (verified 2026-10-08),
  and DapSync also drops those IDs explicitly in case that changes. They get
  no Sync switch and don't appear in Settings.
  Every other owned playlist is synced **unless its Sync switch is turned
  off** (§6.4).
- Download audio with yt-dlp. **Music videos are replaced by their official
  audio version**, and **songs blocked in the user's region are replaced by
  their current version**, both by strict match (§4.3).
- **Each synced playlist appears on the V1 as an album:** its own folder,
  album tag = playlist name, songs numbered newest-first, and the playlist's
  cover (§5.1). The V1's own Playlist screen can't be fed from the card, and
  the user doesn't browse by real album or artist.
- One **Sync** button for both the first full pull to a fresh card and later
  incremental updates.
- Run entirely in Docker on a Linux host. The web UI is reachable on localhost only.

### Out of scope
- FLAC or any lossless source (preserved for later in Appendix A), `.lrc`
  lyrics, ReplayGain tags, scheduled or automatic syncs, writing anything back
  to YouTube, non-Linux hosts, MTP devices, multi-user use, and a download
  cache kept after copying to the device.

---

## 2. Glossary

| Term | Meaning |
|---|---|
| **Entry** | One `videoId` as it appears in an owned YouTube playlist. |
| **Source** | The `videoId` actually downloaded for an entry. It is the entry itself, its official-audio counterpart, or the current version of a region-blocked song (§4.3). |
| **Blocked entry** | An entry whose video can't be played from the user's region (`regionRestriction` in the Data API), usually an old song ID a label replaced. yt-dlp can't download it. |
| **File** | One audio file on the card: **one per (playlist, source)**. A song in two playlists is two files, one in each playlist's folder (14 of the user's 1,093 entries, about 50 MB). |
| **Playlist album** | A synced playlist as it appears on the card: folder `/Playlists/<name>/` plus album tag `<name>` (§5.1). |
| **Owned playlist** | A playlist returned by YouTube Data API `playlists.list?mine=true`, minus the system playlists in §1. Identified by **playlist ID**, never by name. |
| **Synced playlist** | An owned playlist whose Sync switch is on (the default). Only synced playlists reach the card (§6.4). |
| **New playlist** | An owned playlist whose Sync switch hasn't been decided yet: it has no row in the host DB and none was imported from a card manifest. On first use, every playlist is new (§6.3 step 1). |
| **videoType** | ytmusicapi's classification: `ATV` = official audio track, `OMV` = official music video, `UGC` = user upload. |
| **Device / card** | A microSD card in the V1, identified by `/.dapsync/device.json`. |
| **Manifest** | `/.dapsync/manifest.json` on the card: the source of truth for what DapSync has written there. |
| **Plan** | The computed set of adds, removals, and prompts for one sync, built before anything is written. |

---

## 3. Architecture

```
┌──────────────── Linux host ────────────────┐
│ udisks auto-mounts card → /media/<user>/X  │
│                                            │
│  docker: dapsync (127.0.0.1:8484)          │
│   ├─ FastAPI backend + static web UI       │
│   ├─ SQLite  (/config/dapsync.db)          │
│   ├─ staging (/staging, temp only)         │
│   ├─ yt-dlp + deno + ffmpeg                │
│   └─ mutagen (tagging)                     │
│  volumes:                                  │
│   /media/<user> → /media  (rw, rslave)     │
│   /run/dbus/system_bus_socket (udisks)     │
│   dapsync_config → /config                 │
│   dapsync_staging → /staging               │
└────────────────────────────────────────────┘
                     │ HTTPS
       YouTube Data API v3 + ytmusicapi + yt-dlp
```

- **Language/stack:** Python 3.12, FastAPI, SQLite, mutagen, Pillow,
  ytmusicapi, google-auth, yt-dlp (pip), ffmpeg, deno (yt-dlp's JS runtime).
  The frontend is plain HTML/CSS/JS with no build step, and progress is pushed
  over Server-Sent Events.
- **Config (env / `.env`):**
  - `DAPSYNC_MEDIA_ROOT` (host path, default `/media/$USER`)
  - `DAPSYNC_PORT` (default `8484`, bound to `127.0.0.1` only)
  - `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
  - `DAPSYNC_UID` / `DAPSYNC_GID` (default `1000`): the host user that owns the card mount
  - `DAPSYNC_REGION` (default `US`): the country used to read `regionRestriction` (§4.3)
- **Startup:** `pip install -U yt-dlp` runs on every container start. If the
  upgrade fails, it logs a warning and continues with the installed version.
- **No login** on the web UI. It is safe only because it binds to 127.0.0.1.
- **Runs as the host user.** The entrypoint starts as root only to upgrade yt-dlp and
  `chown` the `/config` and `/staging` volumes, then drops to `DAPSYNC_UID:DAPSYNC_GID`
  with `setpriv` (works for any uid, unlike a fixed image user). The exFAT mount gives
  write access only to the mounting user's uid (`fmask=0022`), and udisks/polkit
  authorize D-Bus calls by uid, so the app must run as that user.

---

## 4. External sources

### 4.1 YouTube metadata (read-only)
- **One-time setup by the user:** create a Google Cloud project, enable YouTube
  Data API v3, and create an OAuth client of type **"TVs and Limited Input
  devices"**. Set the consent screen to **"In production"**, not "Testing",
  because Testing expires refresh tokens after 7 days. The "unverified app"
  warning is expected; click through it. Google won't publish the app until
  Branding has an app home page and a privacy policy URL; any public page
  (e.g. a GitHub gist) works. Full steps: `docs/GOOGLE_CLOUD_SETUP.md`.
- **Login:** device-code flow in the UI ("go to google.com/device, enter
  ABCD-EFGH"). Scope: **`youtube.readonly` only**. The refresh token is
  stored in `/config`. *(Verified 2026-10-08: the device flow grants this
  scope and returns a refresh token.)*
- **Data API v3 (authoritative for what is in each playlist):**
  - `playlists.list(mine=true)` → owned playlists (id, title, itemCount,
    privacy status).
  - `playlistImages.list(parent=<id>)` → whether the playlist has a **custom
    cover** on YouTube. It returns only size and type (`hero`), never the image
    (spike: 13 of 19 playlists have one).
  - `playlistItems.list` → `videoId`, `snippet.publishedAt` (**date added to
    playlist**), position, title, `videoOwnerChannelTitle`.
  - `videos.list(part=snippet,contentDetails,status)` for every **new** entry
    (50 per call) → duration (for the space estimate),
    `regionRestriction` (blocked entries, §4.3), privacy status, and the
    description. For official audio tracks, YouTube auto-generates the
    description: `Provided to YouTube by <label>`, then `<Title> · <Artist> · …`,
    `<Album>`, and `Released on: YYYY-MM-DD`. That gives exact tags from the
    Data API alone and is the fallback whenever ytmusicapi can't help.
  - Quota: about 1 unit per 50 items; it stays far under 10k/day.
- **ytmusicapi (enrichment, no login):**
  - ytmusicapi **rejects** the `youtube.readonly` token (HTTP 403,
    "insufficient authentication scopes"; spike 2026-10-08). The user chose to
    keep read-only access rather than grant the full `youtube` scope, so
    ytmusicapi runs **unauthenticated**. Private playlists can't be read
    anonymously, so playlist membership always comes from the Data API, and
    ytmusicapi is called **per video**.
  - `get_watch_playlist(videoId, limit=1)` → `tracks[0]`: `videoType`, title,
    structured artists, and thumbnail (the song's art). Called once per
    **new** entry and cached in `tracks`. **If `tracks[0].videoId` isn't the
    requested ID, its data is discarded.** For a blocked video, YouTube returns
    an unrelated filler song (seen in 61 cases). The entry is then treated as
    blocked if the Data API says so; otherwise it is tagged from the Data API
    description.
  - `get_playlist(id, limit=1)` → the YouTube Music **playlist cover**, only for
    public/unlisted playlists (private ones need a login). The image URL is
    signed, so it can't be built from the playlist ID (§5.2).
  - `get_album` isn't needed: album, track number, and year aren't written
    (§7), which saves ~834 lookups on the first sync.
  - `search(..., filter="songs")` → the official-audio counterpart of an `OMV`
    entry, or the current version of a blocked entry (§4.3). Used only for
    those two cases and cached per videoId.
  - If a lookup fails, the entry is tagged from Data API fields (title,
    channel name without " - Topic"), and the lookup is retried on the next sync.
- Unavailable or private-to-others videos (deleted, region-locked, age-gated)
  are **skipped**, listed in the summary, and retried on the next sync.

### 4.2 yt-dlp (audio)
- Downloads **per source videoId** (`https://music.youtube.com/watch?v=<id>`),
  never by playlist URL. This avoids needing cookies for private playlists.
- Format: `-f "bestaudio[acodec=opus]/bestaudio[ext=m4a]/bestaudio"` with
  `-x --audio-format best`. **Audio is never re-encoded:**
  - Opus stream (the normal case, about 130–160 kbps) → `.opus`
  - If a video has no Opus stream → AAC kept as `.m4a` (the V1 plays AAC)
  - Lossy-to-lossy transcoding never happens.
- yt-dlp writes **no metadata**. DapSync writes all tags and cover art itself
  (§7), so tagging is the same for every file.
- 2 parallel downloads.
- **Retries:** YouTube sometimes answers one media URL with `HTTP Error 403`
  (seen on 4 of 24 songs in the build test; the same songs downloaded on retry).
  Transient errors (403, 5xx, timeouts, connection resets) are retried up to 3
  times, 4 s then 8 s apart, each with a fresh yt-dlp extraction.

### 4.3 Source resolution: music videos and blocked songs
For every entry, the source is resolved once and cached:
```
if entry is blocked (§2)                     → source = replacement  (replacement)  or skip
elif videoType == ATV                        → source = entry        (official-audio)
elif videoType == OMV and a counterpart match → source = counterpart  (counterpart)
else                                         → source = entry        (video-audio)
```
Both searches use `search("<primary artist> <title>", filter="songs", limit=5)`
and take the **first** result that passes every check:
- It isn't the entry itself, and it is an official audio track.
- **Same title** after normalization: NFKC, casefold, punctuation removed, and
  bracketed parts dropped when they contain `official / video / audio / lyric /
  visualizer / remaster / HD / 4K / MV` or start with `feat. / ft. / featuring /
  with`. A trailing ` - … Remaster…` is also dropped, and so is an `Artist - `
  prefix when it names one of the artists.
- **At least one artist in common** (names compared casefolded).
- **Length:**
  - Replacement (blocked entry): within **±3 s** of the entry, i.e. the same
    recording. Title and artists for the check come from the Data API
    description.
  - Counterpart (music video): the official audio is **at most 10 s longer and
    at most 60 s shorter** than the video, which allows for video intros.
    Outside that, it's a different edit, and the video's own audio is kept.

Spike results on the user's library (1,079 songs, 2026-10-08):
- **Counterparts:** 6 of 7 music videos matched. With the length rule, 2 of
  those 6 (orchestral covers whose video is 2–3 min longer) are kept as video
  audio instead.
- **Replacements:** 53 of 63 matched. The 61 US-blocked entries had all been
  re-released under new IDs, often on the canonical or deluxe album. The 10
  misses are compilation-only or snippet versions and one mashup; they are
  skipped.
- **Build run (2026-10-08), full library:** the spike only counted blocked songs
  for which ytmusicapi returned filler. The Data API flags **103** entries as
  blocked in the US, 39 of which ytmusicapi still returns normally; yt-dlp
  confirms they are unavailable. **92 of 103 get a replacement**, 11 are skipped.

Rules:
- This is automatic, with no prompt (user decision 2026-10-08 for both kinds).
- `counterpart` and `replacement` files are tagged from the **new** video's
  metadata (title, artists, song art).
- **video-audio** files (OMV without a counterpart, UGC, and any other
  `videoType` such as `PODCAST_EPISODE` or `OFFICIAL_SOURCE_MUSIC`) are tagged
  from what is available. The title is split on `" - "` into artist and title
  when the channel isn't an artist channel.
- If an entry and its counterpart or replacement are both in **one** playlist,
  that playlist gets one file, at the newer position.
- If yt-dlp reports "Video unavailable" for an entry that wasn't flagged as
  blocked, it is treated as blocked, and the replacement search runs during
  the same sync. A replacement identical to the failing video is rejected. If
  a **counterpart** is the one unavailable, the music video's own audio is used
  for that sync. With nothing downloadable, the entry is **skipped as
  unavailable** (listed, retried next sync), not counted as failed.
- "Try again later" answers (rate limiting) are retried like other transient
  errors (§4.2) and never trigger a replacement.

**Looser match: opt-in, reviewed fallback** (user, 2026-10-08). Syncs use only the
strict rules above. For songs still skipped (blocked with no replacement, or
unavailable), the user can run **Try a looser match**:
- **Where:** from the summary or the Last Run panel.
- **Search:** with the full title and the core title.
- **What it accepts:**
  - Official audio by an artist in common, ignoring punctuation and spaces
    ("M.M." = "M. M.").
  - The same **core title**: the title once bracketed parts and a ` - …` tail are
    dropped.
  - Not a live / remix / performance / acoustic / karaoke / instrumental / cover /
    slowed / sped-up / reverb / nightcore / 8D / mashup / demo / edit / extended /
    acapella version, unless the entry itself is one.
- **One candidate per song:** same length (±3 s) first, then the smallest
  difference.
- **Review:** a checkbox list, entry beside candidate, with a "same length"
  badge or "+0:39 longer" / "−1:36 shorter".
  - **Boxes start unticked**, since these are less certain than automatic
    replacements.
  - Songs with no candidate are listed with a hint to add the wanted version on
    YouTube.
- **Approved candidates** become the entry's source for good: `source_kind`
  `replacement`, `loose_approved`, and no retry, so later lookups never undo
  them. They are added through the normal pre-flight, and the summary marks
  them "looser match".
- **First run on the user's 11 skipped songs:** 7 same-length candidates (the 5
  near misses plus *Bones* 0:47 and *Macarena (River Re-Mix)* 5:05), 2 with
  different lengths, and 2 with none.
- **Skipped** (retried next sync): deleted or private videos (Data API titles
  `Deleted video` / `Private video`), and blocked entries with no replacement.
- The summary lists music videos swapped for official audio, blocked songs
  replaced by their current version, and music videos / blocked songs with no
  match.

---

## 5. Device handling

- **The V1 on USB** (spike 2026-10-08): it appears as SCSI `TempoTec V1 U-DISK`
  (USB `22e1:0101`, usb-storage). It first reports a slightly smaller size and
  corrects it ~2 s later. The test card is **exFAT**, 128 GB, with **no volume
  label**, so it mounts at `/media/<user>/<UUID>` (e.g. `/media/tsharma/3263-3031`)
  with `uid=1000,gid=1000,fmask=0022,iocharset=utf8`. The V1 keeps its own
  `/.temp/most_played.db` on the card, which DapSync never touches. It is SQLite
  (`most_played(path, name, info_id, frequency, begin_time, end_time)`) and
  shows the firmware's **DOS-style paths: the card root is `a:\` with
  backslashes**, e.g. `a:\Music\…\02 - AAC Track.m4a`. A playlist entry is
  stored as the playlist folder plus the raw `.m3u` line
  (`a:\Playlists\../Music/…`), with no normalization.
- **The desktop did not auto-mount the V1** (GNOME automount is on; it's probably
  confused by the size change). So the backend also looks for an **unmounted
  V1 partition** through udisks on the host D-Bus (`GetManagedObjects`: a Drive
  with Vendor `TempoTec` and Model `V1 U-DISK`, and its Filesystem block; this
  replaces the sysfs scan and also yields the object path to mount). In that
  case the pill shows `V1 FOUND — MOUNT`, which calls udisks `Filesystem.Mount`.
  `udisksctl mount` worked as the user without a password, but **from the
  container polkit asks for admin rights** (the container isn't in the desktop
  session; §11 #6). Mount and power-off therefore need a one-time host polkit
  rule (`deploy/50-dapsync-udisks.rules`, limited to the V1 and the user's uid).
  Without it, the user mounts the card from the file manager, and Eject still
  unmounts safely.
- **Detection:** the backend polls `/media/*` every 2 s. A mount counts as:
  - **Registered device:** it contains `/.dapsync/device.json`
    (`{device_id: uuid4, registered_at, label}`).
  - **Unregistered storage:** a removable FAT32/exFAT mount without that file.
    The UI shows **"New storage detected — Register as DAP?"**
  - **Nothing:** the status pill shows **"V1 not connected"** and Sync is disabled.
- **One registration per card.** A new card is a new device, and its first sync
  is a full pull (empty manifest means everything is new).
- **Moving to a new machine:** everything needed to keep syncing a card lives in
  its manifest, including a copy of the Sync switches. The host DB holds the
  login, the Sync switches, and caches. On a new machine with no switch
  settings yet, they are imported silently from the first card connected, so
  the YouTube login is all it needs.
- **Safe eject button:** flush (`sync`) the filesystem, then try to unmount
  through udisks over the host D-Bus socket. udisks refuses with `DeviceBusy`
  while any process has its cwd or an open file on the card (seen in the
  spike). The backend never keeps its cwd on the card, and it retries 3× at
  1 s intervals before reporting "busy". If that is not permitted, show
  "Writes flushed — safe to unplug."
- **Free space:** checked after planning (§6.3). Estimated size = sum of
  duration × 160 kbps × 1.1. If it won't fit, sync is **blocked** with "Need X
  GB, card has Y GB free."
- **Filesystem safety:** file names are sanitized for FAT32/exFAT (strip
  `<>:"/\|?*` and control chars, trim trailing dots and spaces, cap each path
  segment at 120 bytes, cap the full path at 240 chars).

### 5.1 Card layout: playlists as albums
```
/Playlists/<Playlist name>/<Artist> - <Title>.opus
/Playlists/<Playlist name>/cover.jpg          (the playlist's cover, §5.2)
/.dapsync/device.json
/.dapsync/manifest.json
```
(`.m4a` instead of `.opus` in the rare no-Opus case, §4.2.)

**Why albums:** spike rounds 1–4 (§11 #2) showed:
- The V1 never reads `.m3u` tags or `#EXTINF`.
- `.m3u` files open only from the file browser.
- The V1's Playlist screen lives in internal memory and can't be fed from the
  card.
- Album view **does** work well: an album with mixed track artists stays one
  album when they share an album artist, it **sorts by track number**, and it
  shows the folder's `cover.jpg` as the album icon.

So each playlist is a folder and an album:
- **Album tag = the playlist's YouTube name** (unsanitized). **Album artist =
  `DapSync`** for every file, so one playlist is always one album.
- **Track number = position, newest first** (1 = most recently added, sorted by
  `playlistItems.publishedAt` descending; ties and entries without a date
  follow in YouTube position order, position 0 being the newest, §11 #4). It's
  renumbered on every sync where the order changed.
- **File names `<Artist> - <Title>`**, stable for the life of the file. Order
  comes from the track tag, not the file name. Renaming would reset the V1's
  path-keyed play history (`most_played.db`, §5) for no gain. In the file
  browser, a playlist folder is therefore alphabetical.
  - `<Artist>` is the artists joined with `, `. If the name would exceed 120
    bytes, only the first artist is used, then the title is truncated.
- **One file per (playlist, source).** A song in two playlists is two files.
  A source appearing twice in one playlist (a duplicate entry, or an entry plus
  its counterpart or replacement) is one file at the newer position.
- **Name collisions:**
  - Two files in one folder with the same name: the second gets ` (2)` before
    the extension.
  - Two playlists that sanitize to the same folder name, or a folder that
    already exists and isn't DapSync's: the second gets ` (2)`, stored per
    playlist ID so it stays stable.
- **Renamed playlist** on YouTube: the folder is renamed, and the album tag is
  rewritten in place on its files.
- **Files DapSync didn't create are never touched.** DapSync only modifies or
  deletes paths listed in its manifest. This includes the V1's own `/.temp/`
  and `/playlist_data/`.
- No `.m3u` files are written. A playlist album is already the playlist, both
  in Album view and as a folder in the file browser.

### 5.2 Playlist covers
Each playlist album gets `cover.jpg`: a baseline JPEG, center-cropped square,
600×600. It's chosen in this order:
1. **The YouTube Music cover**, for public and unlisted playlists, via
   anonymous `get_playlist` (the user's custom cover if one is set). Private
   playlists' covers can't be read with `youtube.readonly`. The user is making
   their playlists public for this (2026-10-08).
2. **The newest song's art** (the same image YouTube uses as the playlist
   thumbnail in the Data API). It changes as songs are added.

- `cover.jpg` is rewritten only when the chosen image's content hash changes.
- Settings shows each playlist's cover and its source ("YouTube" / "newest
  song"). If a **private** playlist has a custom cover on YouTube
  (`playlistImages`), Settings shows the hint: *"Has a custom cover, but the
  playlist is private: make it public or unlisted on YouTube to use it."*
- Each audio file also embeds its **own song art** (Opus `METADATA_BLOCK_PICTURE`,
  M4A `covr`) for other players. The V1 ignores embedded art in Opus/M4A.

### 5.3 Manifest (`/.dapsync/manifest.json`)
```jsonc
{
  "schema": 3,
  "device_id": "…",
  "last_sync": "2026-10-08T18:00:00Z",
  "playlists": {
    "<playlistId>": {
      "name": "…",                    // YouTube name = album tag
      "folder": "Playlists/…",        // null while its Sync switch is off
      "sync": true,                   // copy of the Sync switch (§6.4)
      "deleted_on_youtube": false,    // true = user chose to keep it (§6.3 step 2)
      "cover": { "source": "youtube|newest-song", "sha1": "…" },
      "entries": [ { "video_id": "…", "added_at": "…" } ]
    }
  },
  "files": {
    "Playlists/…/Artist - Title.opus": {
      "playlist_id": "…",
      "entry_video_id": "…",          // the entry in the YouTube playlist
      "source_video_id": "…",         // what was downloaded (§4.3)
      "source_kind": "official-audio|counterpart|replacement|video-audio",
      "codec": "opus|aac",
      "track": 1,                     // current track number tag
      "orphan_kept": false,           // user unticked its removal (§6.3 step 3)
      "size": 4194304,
      "written_at": "…"
    }
  }
}
```
- A playlist's `cover.jpg` is deleted together with its folder. An empty folder
  that DapSync created is removed.
- The manifest is written **atomically** (temp file + fsync + rename) **after
  every completed file**, so a cancel or an unplug loses at most the
  in-flight file.
- **Journal** (`/.dapsync/pending.json`, build): just before a file is renamed
  into place, and before a playlist folder is renamed, the change is recorded
  there, and cleared once the manifest is saved. On the next connect, a journaled
  file that exists is adopted into the manifest, and an interrupted folder rename
  is completed, so an unplug at the wrong moment can't leave an untracked copy
  that a later sync would duplicate as ` (2)`.
- **Reconcile** (build): on connect and before every plan, files listed in the
  manifest but missing from the card (deleted by hand, or removed just before an
  unplug) are dropped from it, so their songs are added again. If the card's
  `device.json` can't be read at that moment, nothing is dropped.
- `codec` and `source_kind` are what a future FLAC source would extend
  (Appendix A).

---

## 6. The Sync button

### 6.1 States
| State | Look | Text |
|---|---|---|
| No device | disabled, dim | `SYNC` + "V1 not connected" |
| Up to date | normal | `SYNC` |
| Updates available | distinct style (§9.2) | `SYNC · LIBRARY UPDATE AVAILABLE` |
| Running | progress | `SYNCING 42/310` + **Cancel** |
| Needs YouTube login | disabled | "Connect YouTube first" |

### 6.2 On connect: update check (no writes)
When a registered device is detected (and also on page load and via a
**"Check again"** link):
1. Fetch owned playlists and their entries from YouTube. **No downloads.**
2. Diff the **synced** playlists against the card's manifest. Playlists with
   their switch off are ignored, apart from switch changes not yet applied.
3. If anything differs, put the button into the "update available" state and fill a
   **collapsed dropdown** ("▸ What changed") with:
   - New playlists, with their track counts (chosen on the New playlists step)
   - Playlists deleted on YouTube
   - Playlists switched off or on since the last sync
   - For each synced playlist: `+N added / −M removed`
4. **Nothing is written to the V1 until the user clicks Sync.**

### 6.3 Sync phases
Clicking Sync runs a **pre-flight wizard**. Every step is skipped when it has
nothing to show. Nothing is written to the card until the wizard finishes.

**Phase 1: Fetch and resolve.** Same YouTube fetch as §6.2 (fresh). Then, for
new entries only: Data API `videos.list`, ytmusicapi enrichment, and source
resolution: counterparts for `OMV` entries and replacements for blocked
entries (§4.3). Covers (§5.2) are resolved for every synced playlist.

**Phase 2: Wizard steps, in order**
1. **New playlists.** Every new playlist (§2) is listed together in **one
   checkbox list**. On first use, that is every owned playlist. Each row shows
   name, track count, and estimated size. **Boxes start ticked**, except for
   **video playlists**: fewer than half of the entries are songs (`ATV`/`OMV`).
   Those start unticked and are tagged "videos, not songs". The step
   has **Select all / Select none** and a running total of the download against
   the card's free space. Ticking or unticking a box recomputes the later steps.
   The choices are saved as Sync switches when the user clicks **Start**. If the
   wizard is cancelled first, the playlists stay new and are asked again next time.
2. **Deleted playlists.** For each playlist that was on the card but is gone
   from YouTube: "Remove `<name>` from the V1?" Yes removes its folder (files
   and cover). No keeps it as-is and asks again on the next sync.
3. **Removals.** Files whose entry was removed from their playlist on YouTube,
   and every file of a playlist that was switched off. Shown as a warning list
   with checkboxes, grouped by playlist and reason, **all ticked by default**.
   Unticked files stay in their playlist album (marked `orphan_kept`, numbered
   after the live entries) and are offered again on the next sync.
4. **Space check** (§5). This step blocks if the download won't fit. It
   offers **Back** to the New playlists step; playlists that already sync can
   be switched off in Settings before running Sync again.
5. **Confirm.** Counts (add / remove / music videos swapped for official
   audio), then **Start**.

**Phase 3: Execute.** First the **removals** (deleted playlists the user chose
to remove, ticked removal files), so the space they free is available for the
adds; unticked removals are marked `orphan_kept`. Then renamed playlists'
folders are renamed. Then, for each missing (playlist, source) file (2 parallel
workers):
1. Get the audio, without downloading a source twice:
   - If the source already exists on the card (another playlist's file) or in
     `/staging`, copy it.
   - Otherwise download it to `/staging`.
2. Tag it for this playlist (§7).
3. Copy it to the card as `*.part`, fsync, then rename.
4. Update the manifest.
5. A staging file is deleted once every playlist that needs it has its copy.

Then, in order:
- Renumber track tags where positions changed (and rewrite the album tag of
  renamed playlists).
- Write changed `cover.jpg` files.
- Remove empty DapSync folders (and their `cover.jpg`).
- Write the per-playlist snapshot used by the update check (§6.2): the entries
  now **settled** on the card, i.e. on it or permanently skipped (deleted or
  blocked without a replacement). Failed downloads and entries not reached
  before a cancel aren't settled, so the next check shows them as `+N added`.

These also run on cancel, so albums match what is on the card.

**Cancel:** finish or abort the in-flight file (delete its `.part`), then run
the steps above for what is on the card, and show the summary. Completed files
stay.

**Unplug during sync:** abort, mark the run as interrupted, and show the summary.
Leftover `*.part` files are deleted on the next connect, and the journal is
replayed (§5.3).

**Errors (build):** any write error on the card (full, read-only after a
filesystem error, I/O error, unplugged) stops the sync, then the finishing steps
run on what's there. Any other error while adding one file (an odd download, a
tagging error) fails only that file, which is listed and retried next sync.

**Phase 4: Summary**
- Added, removed
- Music videos swapped for official audio (count, expandable list)
- Music videos with no official audio, kept as video audio (list)
- Blocked songs replaced by their current version (count, expandable list)
- Skipped: blocked in the configured region with no replacement (retried next sync)
- Skipped: unavailable on YouTube (retried next sync)
- Failed downloads, with the error text (retried next sync)
- With skipped songs: a **Try a looser match** button (§4.3)
- **Same song twice in one playlist** under two videoIds (same title, an
  artist in common, ±3 s): listed with both track numbers. They are not merged;
  the user removes the extra copy on YouTube (user, 2026-10-08).

### 6.4 Per-playlist Sync switch
- Every owned playlist (except the system playlists in §1) has a **Sync**
  switch. It is **on by default**, including for playlists created later: their
  boxes start ticked on the New playlists step.
- New playlists get their switch on the New playlists step (§6.3 step 1). It can
  be changed in **Settings** (§9.2) at any time after that.
- A switch change **never touches the card by itself**. It shows up in the
  "What changed" dropdown and is applied on the next Sync:
  - **On → off:** the playlist's files go through the Removals step (§6.3
    step 3). Removing all of them removes its folder.
  - **Off → on:** the playlist's songs are added like any new playlist. Songs
    already on the card in another playlist are copied, not downloaded.
- Switches are global (not per card), stored in the host DB and mirrored to
  each card's manifest on every sync (§5).

---

## 7. Tagging

All tags are written by DapSync with mutagen (Vorbis comments in `.opus`, MP4
atoms in `.m4a`). Every file belongs to exactly one playlist album (§5.1).

| Tag | Value |
|---|---|
| Title | ytmusicapi title, or the Data API description (§4.1). For video-audio: the video title, split on `" - "` when possible. |
| Artist | ytmusicapi artists joined with `, `. For video-audio without artists: channel name minus ` - Topic` / `VEVO`. |
| Album | The playlist's YouTube name |
| Album artist | `DapSync` (constant, keeps one playlist = one album) |
| Track number | Position in the playlist, newest first (1 = newest); no total |
| Embedded picture | The song's own art: ytmusicapi thumbnail at `=w600-h600`, or for video-audio the video thumbnail, center-cropped square, 600×600 |

- **Not written:** disc number, year/date, the real album name, lyrics, and
  ReplayGain. A mixed year or a disc number inside one playlist album could make
  the V1 split or re-sort it, and the user doesn't browse by year or real album.
- Files are written with **tag padding** (mutagen default, ≥1 KiB), so
  renumbering and album renames rewrite only the Ogg header pages, not the
  whole file. *Verify during the build that the page count stays the same.*
- The album icon on the V1 is the folder's `cover.jpg` (§5.2).

---

## 8. Persistence (host SQLite)

| Table | Key | Purpose |
|---|---|---|
| `auth` | — | Google refresh token |
| `playlists` | playlist_id | name, folder_name, **sync_enabled** (default true), privacy, has_custom_cover, cover_source, cover_sha1, last_seen. A row is created once the switch is decided, so no row means *new* (§2). |
| `entries` | (playlist_id, video_id) | added_at, position |
| `tracks` | video_id | title, artists, duration, video_type, thumbnail_url, region_blocked, source_video_id, source_kind, resolved_at |
| `devices` | device_id | label, last_seen, last_sync |
| `runs` | run_id | started, ended, status, summary JSON |

The card manifest (§5.3) is authoritative for **what is on the card** and for
the user's keep/remove choices. The host DB is authoritative for the Sync
switches (mirrored to the manifest). Everything else in it is a cache that can
be rebuilt from YouTube plus the manifest.

---

## 9. Web UI

### 9.1 Visual design
Direction (user, 2026-10-08): a two-tone red and paper-white look with **halftone
dot ("dot-dot") screentones, hard flat colors, and a retro-futuristic feel**.
**No glow and no gradients anywhere** (backgrounds, buttons, text, borders, or
shadows). The logo is `design/DapSync.svg` / `design/DapSync.png` (pixel art on red), used
for the header and the favicon.
*Final tokens are confirmed with a mockup when the UI is built.*

- Palette (CSS tokens). The base is red, paper and ink; the status
  colors come from the logo's pixel tiles:
  - `--paper #f4f0ea` (page background)
  - `--red #e31e24` (signal red = logo background; primary action and big panels)
  - `--oxblood #741c18` (hard shadows, pressed states, error blocks)
  - `--ink #1c1616` (line art, text, borders)
  - `--tone #bdb6b3` and `--tone-light #ddd5d2` (screentone greys, panels)
  - `--yellow #ffe000` (update available, warnings)
  - `--green #43c402` (ok / connected)
  - `--blue #04a9ed` (info / progress)
- Halftone textures: dot screentones (ink or red dots on paper, paper dots on
  red) and diagonal hatching, drawn as **SVG `<pattern>` tiles**. CSS
  `radial-gradient` tricks are not used, so there's no gradient anywhere.
- **Page backdrop** (user feedback 2026-10-08: "lot of white"): the field behind
  the panels is composed as fixed diagonal regions with 3px ink
  edges:
  - mostly **solid red**
  - a **grey screentone** triangle in the lower left
  - a **red-dotted** band
  - a **white** field on the right, with red scan stripes in its lower part
  The header's dotted band and white wedge continue the same diagonals. The
  SYNC panel's offset layer is grey screentone. The
  panel keeps a full ink outline on all four sides above that layer, so the
  panel and its screentone shadow stay distinct (user, 2026-10-08).
- Shadows: hard offset only (`4px 4px 0 var(--ink)` or `var(--oxblood)`), with no blur.
- Lines: crisp 2px ink outlines, like comic panel lines;
  `shape-rendering: crispEdges` / `image-rendering: pixelated` for the logo.
- Retro-futuristic details: corner brackets on panels, small technical labels
  (e.g. `SYS-01`, `▮▮▯`), registration marks, red/paper striped bands, and a
  segmented (pixel-block) progress bar that echoes the logo.
- Type (Google Fonts): **Chakra Petch** (bold) for headings and the Sync button,
  **Silkscreen** for small pixel labels and the status pill, and **IBM Plex Mono**
  for tables and the log.
- Responsive down to ~400 px wide, though desktop is the main target.

### 9.2 Screens
1. **Home**
   - Device pill (`● V1 CONNECTED — 41.2 GB free` / `○ V1 NOT CONNECTED` /
     `NEW STORAGE — REGISTER`).
   - Big centered **SYNC** button: `--red` with paper text and a hard ink shadow.
     In the update-available state it is filled `--yellow` with ink text, has a
     thick ink border and **no shadow** (user, 2026-10-08), and **emits a sound wave**
     (user, 2026-10-08, replacing the blinking cursor):
     - Three square rings step outward from the box, a third of a cycle apart,
       in a 1.8 s cycle.
     - As each ring travels it thins and goes from solid ink to dashed ink to
       dashed and then dotted red, then disappears.
     - The motion is stepped (no easing, no glow).
     - With reduced motion, the three rings are shown still.
   - Header **sound-wave strip**: a pixel waveform of paper bars next to the logo.
     It's still while idle and bounces in steps while a pre-flight or sync runs.
   - "▸ What changed" collapsed dropdown (§6.2).
   - Source status row: `YOUTUBE ✓/✗ | YT-DLP 2026.09.xx`.
   - Last sync time and a link to the last summary.
2. **Pre-flight wizard** (§6.3 Phase 2), a stepper across the top.
3. **Progress:** overall bar, current track, scrolling per-track log, **Cancel**.
4. **Summary** (§6.3 Phase 4).
5. **Documentation** (user, 2026-10-08): a DOCS button beside SETTINGS opens an
   in-app guide for first-time users (`web/docs.js`). It has a contents panel and
   16 sections: what it does, setup (Google Cloud, `.env`, Docker, optional
   polkit rule), first sync, home screen, pre-flight, while syncing, summary,
   looser match, settings, card layout, on the V1, how audio is picked, which
   playlists sync, troubleshooting, privacy, and maintenance. **Docs and UI text
   use no emojis and no em or en dashes** (user rule).
6. **Settings:**
   - **Playlists:** every owned playlist (cover thumbnail, name, track count)
     with its **Sync** switch (§6.4) and its cover source plus hint (§5.2).
     Switched-off playlists are shown dimmed.
   - YouTube login/logout
   - Optional `cookies.txt` upload (§10)
   - Registered devices, and Eject

---

## 10. Error handling summary

| Situation | Behavior |
|---|---|
| YouTube token revoked or expired | Sync disabled, "Reconnect YouTube" |
| YouTube API error or quota | Sync aborts before writing, with an error banner |
| yt-dlp fails for a track | Listed as failed, retried next sync |
| YouTube bot check (yt-dlp's "Sign in to confirm ... not a bot" error) | Error banner. A `cookies.txt` from the user's browser can be uploaded in Settings, and yt-dlp then uses it. Not used unless uploaded. |
| yt-dlp broken (YouTube changes) | Error banner suggesting a container restart (auto-upgrades yt-dlp) |
| Counterpart lookup fails | Entry downloads as video-audio, and the lookup is retried next sync |
| Entry blocked in the configured region | Replacement search (§4.3). With no match, it's skipped, listed, and retried next sync |
| ytmusicapi returns a different videoId | Its data is discarded; the entry is tagged from the Data API (§4.1) |
| Card full mid-sync | Abort, renumber/cover what's on the card, show summary |
| Card unplugged mid-sync | Abort; `.part` cleanup on next connect |

---

## 11. Spike: verify before building

1. ✅ The V1 is USB mass storage (`TempoTec V1 U-DISK`). The card is exFAT
   and was **not** auto-mounted; `udisksctl mount` works (§5).
2. Round 1 (2026-10-08), user's report:
   - ✅ `.opus` and `.m4a` both play.
   - ✅ UTF-8 names display correctly (tags, folders, playlist names).
   - ✅ Album/track tags work: "Spike Album" lists tracks 1–2. An empty album
     tag shows as "Unknown album".
   - ❌ **No cover shown** for embedded 600×600 JPEG in Opus or M4A.
   - **`.m3u` files only work from the file browser** (Music → Files →
     sd-card → Playlists). The V1's own Music → List → Playlist screen shows none.
   - ✅ Relative `../Music/...` paths play.
   - ❌ Absolute `/Music/...` (T2) does not play.
   - ✅ The V1 keeps playlist order.
   - ⚠️ **`#EXTINF` and tags are ignored in the playlist view.** Without a BOM,
     entries show the raw path line (`../Music/DapSync Test/…`); with a UTF-8
     BOM, they show the file name.
   Round 2 (2026-10-08):
   - **Covers shown:** `cover.jpg`, `folder.jpg`, MP3 APIC, FLAC picture.
     **Not shown:** Opus/M4A embedded at 300 px either. → `cover.jpg` (§5.2).
   - **Playlists:**
     - Play and show the file name: plain + BOM, `#EXT` + BOM + CRLF,
       `..\` + BOM, `a:\…` (with or without `#EXT`), `..\` without BOM.
     - Play but show the raw path: plain, `../`, no BOM.
     - Don't play: `Music\…`, `\Music\…`.
     - A `.m3u` at the card root isn't shown.
     - → `..\` relative, no BOM (later superseded by playlist albums).
   Round 3 (2026-10-08):
   - A playlist made on the V1 creates `/playlist_data/<name>.m3u` but leaves
     it **0 bytes** even with 2 songs added; the contents stay in internal
     memory.
   - DapSync-format `.m3u` files placed in `/playlist_data/` don't appear on
     the V1's Playlist screen. → The card can't feed that screen.
   Round 4 (2026-10-08), albums as playlists (user's idea):
   - ✅ `cover.jpg` is the album icon.
   - ✅ Three track artists with one album artist stay **one** album.
   - ✅ Album view **sorts by track number** (Zebra 1, Apple 2, Mango 3,
     despite file names 001-Mango / 002-Zebra / 003-Apple).
   - ✅ The Artists view lists each artist's songs across playlist albums, and
     they're playable. → §5.1.
   Covers (2026-10-08):
   - The Data API playlist thumbnail is just the newest song's art.
   - The YouTube Music cover (`i.ytimg.com/pl_c/<id>/studio_square_thumbnail.jpg`)
     needs signed URL parameters, so a bare URL returns 404. Anonymous
     `get_playlist` returns it, signed, for public/unlisted playlists only.
   - `playlistImages.list` (read-only works) shows 13 of 19 playlists have a
     custom cover, but gives no image. → YouTube Music cover for public
     playlists, newest song's art otherwise (§5.2).
3. ✅ The Google device-code flow works with `youtube.readonly`.
   ❌ ytmusicapi does **not** accept that token (403). Resolved: ytmusicapi
   runs without login (§4.1).
4. ✅ `playlistItems.publishedAt` is the date added. On 507 items in 2
   playlists, every value is distinct, none equals `videoPublishedAt`, and
   position 0 is the newest. The spike also confirmed that
   `playlists.list(mine=true)` returns only `PL…` playlists the user created
   (19); no system playlist appears.
5. ✅ `get_album` returns track numbers, year, and cover without login.
   ❌ `get_watch_playlist` returns no `counterpart` field without login.
   Resolved: strict search match (§4.3).
   **First-sync load test** (all 19 playlists, 1,079 unique songs, anonymous, 3
   workers): 4.7 min, 0.26 s per song, no throttling.
   - Types: 1,021 ATV (all with album data), 45 UGC, 7 OMV, 2 PODCAST_EPISODE,
     and 1 OFFICIAL_SOURCE_MUSIC. There are 834 unique albums.
   - 3 deleted or private videos.
   - **63 lookups returned a different song.** 61 are US-blocked old IDs that
     yt-dlp also can't download (§4.3).
   - yt-dlp (2026.08.19) picks format 251, Opus at ~139 kbps, for a normal song.
   - 5 of the 19 owned playlists are video-only (makerspace, flipper,
     minecraft, cook, To draw list), so they start unticked (§6.3 step 1).
6. Host side ✅: `udisksctl unmount` + `power-off` as the user works.
   From the container (build, 2026-10-08):
   - ✅ The host system bus is reachable (no AppArmor block); udisks lists drives.
   - ✅ **Unmount works without any rule** (udisks lets the uid that mounted a
     filesystem unmount it). Tested on an exFAT loop card mounted by udisks.
   - ❌ **Mount and power-off are refused** without a rule: `pkcheck` against the
     container process says "requires authentication" for
     `filesystem-mount`, `filesystem-unmount-others` and `power-off-drive`.
     → optional polkit rule (§5).
   - ✅ Real V1 (2026-10-08): udisks reports Drive Vendor `TempoTec`, Model
     `V1 U-DISK`, which match both the detection code and the rule. The app
     showed `V1 FOUND — MOUNT` for the unmounted card.
   - ✅ Real V1 eject from the app (2026-10-08): unmounted; power-off refused
     without the polkit rule, so the app says "Unmounted — safe to unplug".
8. **First real sync (2026-10-08), 14 music playlists on the V1's 128 GB card:**
   - Run 1: 1,028 files in 33 min. 4 music videos swapped for official audio,
     90 blocked songs replaced, 3 music videos kept as video audio, 11 blocked
     songs skipped, 1 deleted video skipped, 2 failed with HTTP 403 after 3 tries.
   - Run 2 added those 2.
   - Audit of the card: 1,030 files = manifest, nothing untracked or left over.
     All tags right, all 14 albums in YouTube's newest-first order (checked
     against live data), 14 YouTube covers at 600×600 baseline. 1,026 Opus +
     4 AAC, median 138 kbps, 4.06 GB.
   - Open points for the user:
     - Of the 11 skipped blocked songs, 5 look like the same recording but the
       strict text match missed them (Traditional vs Simplified Chinese, extra
       "(Original Master Recording)", "(As featured in Superman)", "- Morbius",
       "M.M." vs "M. M.").
     - 3 songs are in `not of this earth` twice under two video IDs, giving
       ` (2)` files.
7. End-to-end build test (2026-10-08), real YouTube data, exFAT card image
   loop-mounted by udisks at `/media/tsharma/<UUID>` with the V1's mount options:
   - ✅ A card mounted after the container started appears inside it (`rslave`).
   - ✅ Register, update check (19 new playlists), pre-flight wizard (the same 5
     video playlists unticked), 5.2 GB first pull blocked by the space check on a
     2 GB card.
   - ✅ Sync of 4 playlists: names, tags (album, album artist `DapSync`,
     newest-first track numbers, embedded art), 600×600 baseline `cover.jpg`
     (YouTube cover for the unlisted playlist), Opus 48 kHz ~150 kbps copied
     without re-encoding, one blocked song replaced, one deleted video skipped.
   - ✅ Incremental sync: the 4 songs that failed with 403 were added at their
     newest-first positions and the rest renumbered in place.
   - ✅ Cancel after 5 of 47 files: files kept, no `.dapsync-part` left, album
     numbered 1–5, next check shows `+42 added`.
   - ✅ Tag padding (§7): renumbering and album renames keep the file size and the
     Ogg page count, for `.opus` and `.m4a` (unit test).

---

## 12. Project

- Location: `~/Media/Music/dapsync` (its own git repo, separate from monochrome).
- Layout (reorganised 2026-10-08):
  ```
  README.md  Dockerfile  docker-compose.yml  requirements.txt  .env.example
  app/dapsync/        backend (FastAPI) and web/ (UI, docs page)
  tests/              unit and sync-flow tests
  deploy/             entrypoint.sh (container start) and 50-dapsync-udisks.rules (optional host polkit rule)
  docs/               SPEC.md, NEXT_STEPS.md, GOOGLE_CLOUD_SETUP.md
  design/             DapSync.svg / .png (logo)
  ```

---

## Appendix A: FLAC source (future, not in v2)

Kept so FLAC can be added later without redoing the research or the decisions.

### A.1 Findings (2026-10-04)
- **Only working source:** `https://tracks.monochrome.st`, the API behind the
  live monochrome.st web player (Monochrome moved from monochrome.tf in
  September 2026).
  - Search: `GET /search/tracks?q=<query>&limit=<n>` → `tracks[]` with
    `trackId`, `title`, `artistNames[]`, `releaseId`, `artwork`, `duration` (ms),
    `isrc`, `playable`.
  - Stream: `GET /track/<trackId>` → direct 16-bit/44.1 kHz FLAC with
    `Accept-Ranges: bytes`.
  - The FLAC is pre-tagged (title, artist, album, track/disc, date, ISRC) and
    **includes REPLAYGAIN_\* tags, which would need stripping**. It has no
    embedded cover; artwork is a separate 640×640 JPEG at
    `/proxy/mi/<releaseId>-1A01.jpg`.
- **Dead:** `api.monochrome.tf` and the other `*.monochrome.tf` API hosts
  (NXDOMAIN), the qqdl mirrors (time out), and `tidal.kinoplus.online` (NXDOMAIN).
- **Throughput blocker:** about 12.8 KB/s per connection, with each connection
  dropped after about 30 s. This was the same with browser headers, on
  different tracks, and on repeat requests. Parallel byte-range requests add up
  (8 connections ≈ 100 KB/s), which is still about 5 minutes per 30 MB track.
- **MusicGrabber** (gitlab.com/g33kphr33k/musicgrabber, v4.3.0) uses the same
  tracks API and does not get around the cap. Two ideas worth borrowing:
  1. Discover the tracks-API address from monochrome.st's client bundle and
     re-check every 6 hours, to survive domain moves.
  2. Get the exact ISRC from Deezer's public API (no key) and accept only the
     monochrome result with that ISRC. That is more precise than fuzzy title
     matching.
- **Other lossless option:** Soulseek via slskd. It needs an account, sharing is
  expected, and quality varies.

### A.2 Decisions the user made for FLAC (v1.1), to reuse if it returns
- Per-playlist flag `attempt-FLAC` / `do-not-attempt-FLAC`, asked once per new playlist.
- A track is FLAC if any of its playlists is attempt-FLAC; one shared file.
- No FLAC match → Opus automatically, listed in the summary, manual "Retry FLAC" only.
- Doubtful matches → a **Review list before sync** (YouTube side vs. up to 3
  candidates; Approve / Pick another / Reject = Opus permanently; Accept all /
  Reject all).
- Source down → warn again before sync; on Continue, use Opus and retry FLAC
  automatically on later syncs.
- **Format swaps in either direction always ask first.**
- Music videos never go to review; they fall back to Opus.
- 16-bit/44.1 kHz only, ReplayGain stripped, cover embedded at 600×600.

### A.3 Hooks already in v2
- Manifest `files.*.codec` and `source_kind` can take `flac` / `flac-match`.
- Each file records its `source_video_id`, so swapping a source's format is a per-file change.
- The wizard is a list of skippable steps, so Review and Swap steps slot back in.

---

## Appendix B: Decision log

| Date | Decision | Why |
|---|---|---|
| 2026-10-04 | v1.1: FLAC via monochrome + Opus via yt-dlp, per-playlist flags | Initial plan |
| 2026-10-04 | `.m3u` only, no `.m3u8` | The V1 reads `.m3u` only *(superseded 2026-10-08: no `.m3u` at all)* |
| 2026-10-04 | **v2.0: Opus-only** | 98% of the user's playlists are official audio tracks, so YouTube's Opus is a single encode from label masters, which is transparent in blind tests. The only FLAC source is throttled to ~5 min/track. |
| 2026-10-04 | Music videos → official-audio counterpart, automatic | Cleaner audio and tags for the remaining 2% |
| 2026-10-04 | Per-playlist Sync switch, on by default, in Settings and on the Confirm step | Lets the user keep any owned playlist off the card |
| 2026-10-08 | Keep `youtube.readonly`; ytmusicapi without login, per video | ytmusicapi rejects the read-only token. The full `youtube` scope would let a leaked token edit or delete the account. The anonymous path also avoids ytmusicapi's login support, which has broken before. |
| 2026-10-08 | Music video → official audio via a strict search match | YouTube Music's own counterpart link needs a login (§4.3) |
| 2026-10-08 | New playlists get their own first wizard step: one checkbox list, ticked by default, Select all/none | The old order put the space check before the Confirm step, so a too-big first pull blocked before the user could untick anything |
| 2026-10-08 | Podcast playlists ("New Episodes", "Episodes for Later") never sync, like `LM` | User request |
| 2026-10-08 | Blocked songs are auto-replaced by the same recording (±3 s, same title + artist) | 61 of the user's songs are old IDs that are blocked in the US; strict matching recovers 53 |
| 2026-10-08 | Counterparts need length within +10/−60 s of the video | Search-based matching (instead of YouTube Music's own link) can find a different edit |
| 2026-10-08 | Video-only playlists start unticked, tagged "videos, not songs" | 5 of the user's 19 owned playlists hold only videos; the user counts ~14 music playlists |
| 2026-10-08 | UI restyled in red/paper halftone after the `DapSync.svg` logo | User request; replaces the synthwave palette |
| 2026-10-08 | **v2.3: playlists become albums** (folder `/Playlists/<name>/`, album tag = name, album artist `DapSync`, track = newest-first position, `cover.jpg`). No `.m3u` files. | User's idea. The V1 ignores `.m3u` tags and `#EXTINF` and can't import playlists, but Album view sorts by track number and shows folder covers (spike round 4) |
| 2026-10-08 | One file per (playlist, source); a source already on the card is copied, not re-downloaded | Each file can carry its own playlist's album tag. Only 14 duplicates in the user's library |
| 2026-10-08 | Stable file names `<Artist> - <Title>`, order via track tag only | Renaming on every sync would reset the V1's path-keyed play history |
| 2026-10-08 | No year, disc number, or real album name in tags; `get_album` dropped | Could split or re-sort a playlist album on the V1, and the user doesn't browse by them |
| 2026-10-08 | Playlist cover: user's covers folder > YouTube Music cover (public/unlisted) > newest song's art | Private playlists' custom covers can't be read with `youtube.readonly`; the user offered to supply the images *(superseded by v2.4)* |
| 2026-10-08 | **v2.4: no covers folder.** Playlist cover = YouTube Music cover (public/unlisted) > newest song's art | The user will make their playlists public, so YouTube Music serves every custom cover |
| 2026-10-08 | Build: removals run before the adds in Phase 3 | The space check counts the space removals free; deleting first means a nearly full card can't run out mid-sync |
| 2026-10-08 | Build: optional host polkit rule for mount and power-off; unmount needs none | polkit refuses container processes (not in the desktop session); the rule is limited to the V1 and the user's uid |
| 2026-10-08 | Build: V1 detection through udisks D-Bus instead of sysfs | The same query gives the object path to mount, and works unprivileged in the container |
| 2026-10-08 | Build: entrypoint drops root with `setpriv` instead of compose `user:` | Root is needed for the yt-dlp upgrade and to `chown` named volumes for any uid |
| 2026-10-08 | Build: transient download errors (403, 5xx, timeouts) retried up to 3× | 4 of 24 test downloads hit a one-off 403 and succeeded on retry |
| 2026-10-08 | Build: the update check is followed by a background pre-check of new songs (read-only, cached) | The first lookup of 1,079 songs takes ~7 min; doing it before the Sync click makes the wizard appear quickly. A new check or a Sync click interrupts it, and finished lookups are kept |
| 2026-10-08 | Build: the update check compares YouTube with a per-playlist snapshot of settled entries in the manifest | It needs no lookups, and failed or cancelled songs keep the button in the "update available" state until they are on the card |
| 2026-10-08 | Build: the Deleted playlists step defaults to **Keep** | Removing a whole folder should be an explicit choice |
| 2026-10-08 | Build (code review): journal `pending.json` + reconcile the manifest with the card on connect and before planning | An unplug between a file's rename and the manifest save left an untracked file; hand-deleted files or folders were never re-added and broke the covers step |
| 2026-10-08 | Build (code review): card write errors stop the sync; other per-file errors fail only that file | One bad file aborted the run, while a read-only card would have downloaded every remaining song only to fail writing it |
| 2026-10-08 | Build (code review): no replacement equal to the failing video; an unavailable counterpart falls back to the video's audio; "try again later" is transient | A rate-limited counterpart could deadlock the sync, or be saved for good as a "replacement" |
| 2026-10-08 | Looser matching only as an opt-in, reviewed fallback after the strict sync; boxes start unticked; approved matches persist | User decision: keep automatic matching strict, let the user decide on looser matches song by song |
| 2026-10-08 | The same song added twice to one playlist is flagged in the summary, not merged | User decision: they'll remove the extra copy on YouTube themselves |
| 2026-10-08 | Build: 64 MB stays free on top of the space estimate; `DAPSYNC_REGION` (default `US`) decides what counts as blocked | Headroom for the manifest and covers; region was implicit in the spike |
