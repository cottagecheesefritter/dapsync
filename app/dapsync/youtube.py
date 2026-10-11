"""YouTube Data API v3 with a youtube.readonly device-code login (SPEC §4.1)."""
import logging
import threading
import time

import requests

from . import config

log = logging.getLogger("dapsync.youtube")

SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
API = "https://www.googleapis.com/youtube/v3"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class AuthError(Exception):
    """No usable login: never connected, or the token was revoked or expired."""


class ApiError(Exception):
    pass


class YouTube:
    def __init__(self, db, on_change=lambda: None):
        self.db = db
        self.on_change = on_change
        self.http = requests.Session()
        self.login = None          # pending device-code login shown in the UI
        self.login_error = None
        self._lock = threading.Lock()

    # ---- login ----

    @property
    def configured(self):
        return bool(config.CLIENT_ID and config.CLIENT_SECRET)

    @property
    def connected(self):
        return bool((self.db.get("auth") or {}).get("refresh_token"))

    def start_login(self):
        if not self.configured:
            raise AuthError("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not set in .env")
        r = self.http.post("https://oauth2.googleapis.com/device/code",
                           data={"client_id": config.CLIENT_ID, "scope": SCOPE}, timeout=30)
        if r.status_code != 200:
            raise AuthError(f"Google refused the login request (HTTP {r.status_code}): {r.text[:300]}")
        d = r.json()
        self.login = {"user_code": d["user_code"], "verification_url": d["verification_url"],
                      "expires_at": time.time() + d["expires_in"]}
        self.login_error = None
        threading.Thread(target=self._poll_login, args=(d, self.login), daemon=True).start()
        self.on_change()
        return self.login

    def _poll_login(self, d, login):
        interval = d.get("interval", 5)
        while self.login is login and time.time() < login["expires_at"]:
            time.sleep(interval)
            try:
                t = self.http.post(TOKEN_URL, data={
                    "client_id": config.CLIENT_ID, "client_secret": config.CLIENT_SECRET,
                    "device_code": d["device_code"],
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}, timeout=30).json()
            except requests.RequestException as e:
                log.warning("login poll failed: %s", e)
                continue
            err = t.get("error")
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 5
                continue
            if self.login is not login:
                return
            if err:
                self.login_error = f"Login failed: {t.get('error_description') or err}"
            elif SCOPE not in t.get("scope", "").split():
                self.login_error = "Google didn't grant YouTube read access. Try again and allow it."
            else:
                self.db.put("auth", {"refresh_token": t["refresh_token"], "access_token": t["access_token"],
                                     "expires_at": time.time() + t["expires_in"]})
                log.info("YouTube connected")
            self.login = None
            self.on_change()
            return
        if self.login is login:
            self.login = None
            self.login_error = "The code expired before it was used. Start again."
            self.on_change()

    def cancel_login(self):
        self.login = None
        self.on_change()

    def logout(self):
        auth = self.db.get("auth") or {}
        if auth.get("refresh_token"):
            try:
                self.http.post("https://oauth2.googleapis.com/revoke", data={"token": auth["refresh_token"]},
                               timeout=15)
            except requests.RequestException:
                pass
        self.db.delete("auth")
        self.on_change()

    def access_token(self):
        with self._lock:
            auth = self.db.get("auth") or {}
            if not auth.get("refresh_token"):
                raise AuthError("Connect YouTube first")
            if auth.get("expires_at", 0) - 60 > time.time():
                return auth["access_token"]
            r = self.http.post(TOKEN_URL, data={
                "client_id": config.CLIENT_ID, "client_secret": config.CLIENT_SECRET,
                "refresh_token": auth["refresh_token"], "grant_type": "refresh_token"}, timeout=30)
            if r.status_code in (400, 401) and "invalid_grant" in r.text:
                self.db.delete("auth")
                self.on_change()
                raise AuthError("The YouTube login was revoked or expired. Reconnect YouTube.")
            if r.status_code != 200:
                raise ApiError(f"Token refresh failed (HTTP {r.status_code}): {r.text[:300]}")
            new = r.json()
            auth.update(access_token=new["access_token"], expires_at=time.time() + new["expires_in"])
            self.db.put("auth", auth)
            return auth["access_token"]

    # ---- Data API ----

    def get(self, resource, **params):
        for attempt in range(3):
            try:
                r = self.http.get(f"{API}/{resource}", params=params, timeout=30,
                                  headers={"Authorization": f"Bearer {self.access_token()}"})
            except requests.RequestException as e:
                if attempt == 2:
                    raise ApiError(f"YouTube API unreachable: {e}") from e
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code == 401:
                self.db.put("auth", {**(self.db.get("auth") or {}), "expires_at": 0})
                continue
            if r.status_code >= 500 and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            reason = ""
            try:
                reason = r.json()["error"]["errors"][0]["reason"]
            except (ValueError, KeyError, IndexError):
                pass
            if reason in ("quotaExceeded", "dailyLimitExceeded"):
                raise ApiError("YouTube API daily quota used up. Try again tomorrow.")
            raise ApiError(f"YouTube API {resource}: HTTP {r.status_code} {reason or r.text[:200]}")
        raise ApiError(f"YouTube API {resource}: no response")

    def get_all(self, resource, **params):
        items, token = [], None
        while True:
            page = self.get(resource, maxResults=50, **params, **({"pageToken": token} if token else {}))
            items += page.get("items", [])
            token = page.get("nextPageToken")
            if not token:
                return items

    def owned_playlists(self):
        """Playlists the user's channel created, minus the system playlists (SPEC §1)."""
        out = []
        for p in self.get_all("playlists", part="snippet,contentDetails,status", mine="true"):
            if p["id"] in config.SYSTEM_PLAYLISTS:
                continue
            th = p["snippet"].get("thumbnails") or {}
            best = th.get("maxres") or th.get("standard") or th.get("high") or th.get("medium") or {}
            out.append({"id": p["id"], "name": p["snippet"]["title"],
                        "privacy": p.get("status", {}).get("privacyStatus", "private"),
                        "item_count": p["contentDetails"]["itemCount"], "thumbnail_url": best.get("url")})
        return out

    def playlist_items(self, pid):
        out = []
        for i in self.get_all("playlistItems", part="snippet,contentDetails", playlistId=pid):
            sn = i["snippet"]
            out.append({"video_id": i["contentDetails"]["videoId"], "added_at": sn.get("publishedAt"),
                        "position": sn.get("position", 0), "title": sn.get("title", "")})
        return out

    def videos(self, ids):
        out = {}
        ids = list(ids)
        for i in range(0, len(ids), 50):
            for v in self.get("videos", part="snippet,contentDetails,status", id=",".join(ids[i:i + 50]),
                              maxResults=50).get("items", []):
                out[v["id"]] = v
        return out

    def has_custom_cover(self, pid):
        return bool(self.get("playlistImages", part="snippet", parent=pid).get("items"))
