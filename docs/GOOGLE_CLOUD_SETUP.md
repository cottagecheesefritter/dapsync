# Google Cloud setup (one time, ~10 min)

DapSync reads playlists through the YouTube Data API, using a personal
OAuth client with read-only access. (Song details come from YouTube Music
without a login, so this client is the only credential DapSync needs.)

## 1. Create a project
1. Go to <https://console.cloud.google.com> and sign in.
2. Click the project picker at the top left → **New project**.
3. Name: `dapsync` → **Create**. Wait for it, then make sure `dapsync` is the
   selected project in the picker.

## 2. Enable YouTube Data API v3
1. ☰ menu → **APIs & Services** → **Library**.
2. Search `YouTube Data API v3` → open it → **Enable**.

## 3. Register the app (consent screen)
1. ☰ menu → **APIs & Services** → **OAuth consent screen**. This opens
   **Google Auth Platform**. Click **Get started**.
2. **App information:** App name `DapSync`, User support email = the Google account's email → **Next**.
3. **Audience:** **External** → **Next**.
4. **Contact information:** the same email → **Next**.
5. **Finish:** tick the policy agreement → **Continue** → **Create**.
6. Don't add anything under **Data Access**. The app asks for its scope
   (`youtube.readonly`) at login time.

## 4. Publish it (so the login doesn't expire after 7 days)
1. Google won't publish until the app has a home page and a privacy policy
   link. Any public URL works; a GitHub gist describing DapSync is enough.
   Left sidebar → **Branding** → **App domain**: set **Application home page**
   and **Application privacy policy link** → **Save**.
1. Left sidebar → **Audience**.
2. Under **Publishing status: Testing**, click **Publish app** → **Confirm**.
3. It should now say **In production**. Submitting it for verification
   isn't needed.

## 5. Create the OAuth client
1. Left sidebar → **Clients** → **+ Create client**.
2. Application type: **TVs and Limited Input devices**.
3. Name: `DapSync` → **Create**.
4. A dialog shows the **Client ID** and **Client secret**.
   **The secret is shown only this once.** Click **Download JSON** as a
   backup and keep it outside the project folder, then copy both values into
   `.env` in the DapSync folder:
   ```
   GOOGLE_CLIENT_ID=1234567890-abc….apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=GOCSPX-…
   ```

## What to expect at login
- During login (google.com/device + code), use the Google account that
  **owns the YouTube Music playlists**. If the channel is a Brand Account,
  pick that channel when asked.
- A warning appears: **"Google hasn't verified this app."** This is expected for a
  personal client. Click **Advanced** → **Go to DapSync (unsafe)** → **Allow**.
