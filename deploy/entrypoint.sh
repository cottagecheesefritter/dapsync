#!/bin/sh
# Upgrade yt-dlp (SPEC §3), then drop to the host user that owns the card mount.
set -e
uid="${DAPSYNC_UID:-1000}"
gid="${DAPSYNC_GID:-1000}"
if [ "$(id -u)" = 0 ]; then
  echo "dapsync: upgrading yt-dlp"
  if ! timeout 180 pip install -q -U "yt-dlp[default]"; then
    echo "dapsync: WARNING: yt-dlp upgrade failed, continuing with the installed version"
  fi
  mkdir -p /config /staging
  chown -R "$uid:$gid" /config /staging
  exec setpriv --reuid="$uid" --regid="$gid" --clear-groups -- python -m dapsync
fi
exec python -m dapsync
