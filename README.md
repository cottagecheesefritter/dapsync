# DapSync

Keeps a **TempoTec V1** DAP's microSD card in sync with the YouTube Music playlists an
account created. Every synced playlist becomes an **album** on the V1 (its own folder, the playlist's
cover, songs numbered newest-first). Audio is YouTube's own Opus stream, never re-encoded.

The design, every decision and the spike results are in [`docs/SPEC.md`](docs/SPEC.md).
Once it's running, the **DOCS** button in the app explains every screen.

## Setup

1. **Google Cloud (once, ~10 min):** follow [`docs/GOOGLE_CLOUD_SETUP.md`](docs/GOOGLE_CLOUD_SETUP.md) to get
   an OAuth client of type *TVs and Limited Input devices*.
2. **`.env`:** copy `.env.example` to `.env` and fill in `GOOGLE_CLIENT_ID`,
   `GOOGLE_CLIENT_SECRET` and `DAPSYNC_MEDIA_ROOT` (where the desktop mounts USB drives,
   usually `/media/<user name>`). If `id -u` isn't `1000`, set `DAPSYNC_UID` / `DAPSYNC_GID`.
3. **Docker without sudo:** `sudo usermod -aG docker $USER`, then log out and back in.
4. **Start:**
   ```sh
   docker compose up -d --build
   ```
   Open <http://127.0.0.1:8484>. The UI is only reachable from this computer.
5. **Optional: let DapSync mount and power off the V1.** The desktop doesn't auto-mount the V1,
   and polkit doesn't let a container mount drives by itself. Without this step, mount the card
   from the file manager (or `udisksctl mount -b /dev/sdX1`); Eject still unmounts it safely.
   ```sh
   sed "s/USER_NAME/$USER/" deploy/50-dapsync-udisks.rules | sudo tee /etc/polkit-1/rules.d/50-dapsync-udisks.rules
   ```
   The rule allows only mounting and powering off the TempoTec V1, and only for the current user.

## Using it

1. **Connect YouTube:** the UI shows a code to enter at google.com/device (read-only access).
2. **Plug in the V1** by USB. If it isn't mounted, the status pill offers **V1 found: mount**.
3. **Register** the card once (DapSync writes `/.dapsync/` to recognise it).
4. **SYNC.** A pre-flight wizard asks about new playlists (video-only playlists start unticked),
   playlists deleted on YouTube, files to remove, and free space. Nothing is written to the card
   until **Start** is pressed.
5. **Eject** before unplugging.

On the V1, open **Music → Album**: each playlist is an album, sorted newest first.

Make a playlist public or unlisted on YouTube to use its custom cover on the V1. For private
playlists, DapSync uses the newest song's art.

## Card layout

```
/Playlists/<Playlist name>/<Artist> - <Title>.opus
/Playlists/<Playlist name>/cover.jpg
/.dapsync/device.json, manifest.json
```

DapSync only changes files listed in its manifest. Everything else on the card, including the
V1's own `.temp/` and `playlist_data/`, is never touched.

## Development

```sh
# Tests (in the image, no network needed)
docker compose run --rm --no-deps --entrypoint python -v ./tests:/tests:ro \
  -e PYTHONPATH=/app:/tests -w /tmp dapsync -m unittest discover -s /tests -v
```

The backend is `app/dapsync/` (FastAPI, SQLite in the `dapsync_config` volume); the UI is
plain HTML/CSS/JS in `app/dapsync/web/`, with no build step. yt-dlp is upgraded on every
container start.


## Future updates
- show the exact songs that are being added during a sync
- if something became unavailable on yt music, it shouldn't be considered as "deleted", and should persist on v1
