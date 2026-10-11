"use strict";
/* DapSync documentation page (the DOCS button). Plain text style: no emojis, no em dashes. */

const DOCS = [
  ["overview", "What DapSync does", `
    <p>DapSync copies the YouTube Music playlists an account created to the microSD card in a TempoTec V1 music
    player, and keeps the card up to date when those playlists change.</p>
    <ul>
      <li><b>Every playlist becomes an album on the V1.</b> It gets its own folder, the playlist's cover, and its
      songs are numbered newest first, so the album plays like the playlist.</li>
      <li><b>Audio is YouTube's own stream</b> (Opus, about 130 to 160 kbps), copied without re-encoding.</li>
      <li><b>One button.</b> SYNC does the first full copy and every later update. Before anything is written,
      a pre-flight check shows exactly what will change.</li>
      <li><b>It runs locally.</b> DapSync is a Docker container with a web page at
      <code>http://127.0.0.1:8484</code>, which only this computer can open.</li>
    </ul>`],

  ["setup", "Before starting", `
    <h3>Requirements</h3>
    <ul>
      <li>A Linux computer with Docker.</li>
      <li>A TempoTec V1 with a microSD card (exFAT or FAT32). The V1 connects as a USB drive.</li>
      <li>A YouTube account that has created playlists.</li>
      <li>A personal Google login key for DapSync (a one-time, roughly 10-minute setup, below).</li>
    </ul>
    <h3>1. Google Cloud (one time)</h3>
    <ol class="steps">
      <li>At <code>console.cloud.google.com</code>, create a project named <code>dapsync</code>.</li>
      <li>APIs &amp; Services, Library: enable <b>YouTube Data API v3</b>.</li>
      <li>OAuth consent screen: Get started. App name <code>DapSync</code>, audience <b>External</b>, an email
      address as contact. Add nothing under Data Access.</li>
      <li>Branding: set an application home page and a privacy policy link (any public page, such as a GitHub
      gist describing DapSync). Google won't publish the app without them.</li>
      <li>Audience: <b>Publish app</b>, so it says <b>In production</b>. In Testing, the login expires after
      7 days. Submitting it for verification isn't needed.</li>
      <li>Clients: Create client, type <b>TVs and Limited Input devices</b>. Copy the Client ID and Client secret
      (the secret is shown only once).</li>
    </ol>
    <h3>2. Settings file</h3>
    <p>In the DapSync folder, copy <code>.env.example</code> to <code>.env</code> and fill in:</p>
    <dl class="kv doc-kv">
      <dt>GOOGLE_CLIENT_ID</dt><dd>from step 6 above</dd>
      <dt>GOOGLE_CLIENT_SECRET</dt><dd>from step 6 above</dd>
      <dt>DAPSYNC_MEDIA_ROOT</dt><dd>where the desktop mounts USB drives, usually <code>/media/&lt;user name&gt;</code></dd>
      <dt>DAPSYNC_UID / GID</dt><dd>optional, only if <code>id -u</code> is not 1000</dd>
      <dt>DAPSYNC_REGION</dt><dd>optional, the country code (default US), used to tell which songs are blocked</dd>
      <dt>DAPSYNC_PORT</dt><dd>optional, default 8484</dd>
    </dl>
    <h3>3. Start it</h3>
    <p>The current user must be able to run Docker without sudo (<code>sudo usermod -aG docker $USER</code>, then log
    out and back in). Then, in the DapSync folder:</p>
    <pre class="doc-code">docker compose up -d --build</pre>
    <p>Open <code>http://127.0.0.1:8484</code>. DapSync restarts by itself after a reboot.</p>
    <h3>4. Optional: let DapSync mount the V1</h3>
    <p>Linux doesn't mount the V1 automatically, and it doesn't let a container mount drives by itself. Without
    this step, mount the card from the file manager before syncing. With it, the status pill gets a working
    <span class="ui">V1 found: mount</span> button, and Eject also powers the V1 off. The rule allows only
    those two actions, only for the V1, and only for the current user:</p>
    <pre class="doc-code">sed "s/USER_NAME/$USER/" deploy/50-dapsync-udisks.rules | sudo tee /etc/polkit-1/rules.d/50-dapsync-udisks.rules</pre>`],

  ["first", "The first sync, step by step", `
    <ol class="steps">
      <li><b>Connect YouTube.</b> Press <span class="ui">Connect</span>. DapSync shows a code: open
      <code>google.com/device</code> on any device, enter the code, and sign in with the account that owns the
      playlists. Google warns that the app is unverified. That's expected for a personal key: choose Advanced,
      then continue to DapSync. DapSync asks for read-only access and can never change the account.</li>
      <li><b>Plug in the V1</b> by USB. If the pill says <span class="ui">V1 found: mount</span>, mount it (or
      mount it from the file manager).</li>
      <li><b>Register the card.</b> The first time, DapSync shows <span class="ui">New storage detected</span>.
      Give it a name and press <span class="ui">Register as DAP</span>. This writes a small
      <code>.dapsync</code> folder that marks the card as a DapSync card.</li>
      <li><b>Wait for the check.</b> DapSync compares the playlists with the card, then looks up the songs in
      the background (about 7 minutes per 1,000 songs the first time, seconds after that).</li>
      <li><b>Press SYNC.</b> The pre-flight check opens. Review it and press <span class="ui">Start</span>.
      About 1,000 songs take around half an hour.</li>
      <li><b>Read the summary</b>, then press <span class="ui">Eject</span> before unplugging.</li>
      <li><b>On the V1,</b> open Music, then Album. Each playlist is an album.</li>
    </ol>`],

  ["home", "The home screen", `
    <h3>Status pill (top right)</h3>
    <dl class="kv doc-kv">
      <dt><span class="pill ok"><span class="led"></span>Connected</span></dt><dd>A registered card is mounted. Shows its free space.</dd>
      <dt><span class="pill warn"><span class="led"></span>New storage</span></dt><dd>A card without DapSync's mark is mounted. Register it.</dd>
      <dt><span class="pill warn"><span class="led"></span>V1 found</span></dt><dd>The V1 is plugged in but not mounted.</dd>
      <dt><span class="pill off"><span class="led"></span>Not connected</span></dt><dd>No card. SYNC is disabled.</dd>
    </dl>
    <h3>The SYNC button</h3>
    <ul>
      <li><b>Grey, dotted:</b> no card is connected, or DapSync is busy.</li>
      <li><b>Red:</b> ready, and the card is up to date.</li>
      <li><b>Yellow, sending out rings:</b> the playlists changed since the last sync.
      <span class="ui">What changed</span> under the button lists new playlists, playlists deleted on YouTube,
      changed Sync switches, renamed playlists, and songs added or removed per playlist.</li>
    </ul>
    <p>DapSync checks YouTube when the page opens, when a card is plugged in, and on
    <span class="ui">Check again</span>. Checking never writes to the card. The pixel waveform in the header
    moves while DapSync is working.</p>
    <h3>Side panels</h3>
    <ul>
      <li><b>Sources:</b> YouTube login, the yt-dlp version (the download tool, updated on every restart), and
      whether a cookies file is uploaded.</li>
      <li><b>Device:</b> card name, where it's mounted, space used, and <span class="ui">Eject</span>.</li>
      <li><b>Last run:</b> the result of the last sync, with links to its summary and to the looser match.</li>
    </ul>`],

  ["preflight", "The pre-flight check", `
    <p>Pressing SYNC first fetches the playlists and looks up any new songs. Then a short checklist opens.
    Steps with nothing to show are skipped. <b>Nothing is written to the card until Start is pressed</b>, and
    Cancel leaves everything as it was.</p>
    <ol class="steps">
      <li><b>New playlists.</b> Playlists DapSync hasn't seen. Ticked ones sync. They start ticked, except
      playlists that are mostly videos rather than songs, which start unticked and are tagged
      <span class="chip tone">videos, not songs</span>. The choice becomes that playlist's Sync switch.</li>
      <li><b>Deleted playlists.</b> Playlists on the card that are gone from YouTube. Choose Keep (the default)
      or Remove from V1. Kept ones are asked about again next time.</li>
      <li><b>Removals.</b> Songs removed from a playlist on YouTube, and every song of a playlist whose Sync
      switch was turned off. All start ticked. Untick a song to keep it in its album; it is offered again next
      time.</li>
      <li><b>Space check.</b> Appears only when the new songs won't fit. Go back and untick playlists.</li>
      <li><b>Confirm.</b> Totals to add and remove, music videos swapped for official audio, blocked songs
      replaced, and a space bar. Press Start.</li>
    </ol>`],

  ["running", "While it syncs", `
    <ul>
      <li>The progress screen shows the count, the songs in progress, and a log.</li>
      <li>Songs are downloaded two at a time, tagged, and copied to the card. YouTube sometimes refuses a
      download once; DapSync retries automatically.</li>
      <li><b>Cancel is safe.</b> Finished songs stay, and the albums are tidied up (track numbers, covers). The
      next sync adds the rest.</li>
      <li><b>If the card is unplugged</b> mid-sync, the run stops and is marked interrupted. DapSync cleans up
      half-written files the next time the card is connected.</li>
      <li>Closing the browser doesn't stop a sync; it runs inside the container. Keep the V1 plugged in and the
      computer awake.</li>
    </ul>`],

  ["summary", "The summary", `
    <p>After every sync:</p>
    <ul>
      <li><b>Added, removed:</b> files written and deleted.</li>
      <li><b>Music videos swapped for official audio:</b> a music video in a playlist was replaced by the
      song's official audio track.</li>
      <li><b>Kept as video audio:</b> music videos whose official audio is a different edit (a different length),
      so the video's own sound was kept.</li>
      <li><b>Blocked songs replaced:</b> songs blocked in the configured region, swapped for the same recording under its
      current YouTube ID. Ones approved through the looser match are marked
      <span class="chip tone">looser match</span>.</li>
      <li><b>Skipped:</b> blocked songs with no replacement, and videos that are deleted or unavailable. They are
      tried again on every sync. Use <span class="ui">Try a looser match</span> for these.</li>
      <li><b>Failed:</b> downloads that didn't work, with the error. They are retried next sync.</li>
      <li><b>Same song twice in one playlist:</b> the same song added to a playlist under two YouTube IDs, so it
      plays twice in that album. DapSync keeps both and shows their track numbers; remove the extra copy on
      YouTube if it isn't wanted.</li>
    </ul>`],

  ["looser", "Looser match", `
    <p>Automatic matching is strict on purpose: a replacement must have the same title, a shared artist, and the
    same length within 3 seconds. Some songs miss only because the title is written differently. For those,
    press <span class="ui">Try a looser match</span> in the summary or the Last run panel.</p>
    <ul>
      <li>DapSync searches again, ignoring bracketed text and " - ..." tails in titles, and punctuation in artist
      names. It never picks live, remix, karaoke, cover, slowed or similar versions unless the original song is one.</li>
      <li>A list shows each skipped song beside its candidate, with <span class="chip green">same length</span>
      or how much longer or shorter it is. Boxes start unticked; tick only the ones that are the right
      song.</li>
      <li><span class="ui">Add selected</span> saves the choices and opens the pre-flight check to add them.
      Approved songs stay approved on later syncs.</li>
      <li>For songs with no match, add the wanted version to the playlist on YouTube; DapSync picks it up on
      the next sync.</li>
    </ul>`],

  ["settings", "Settings", `
    <ul>
      <li><b>Playlists:</b> every playlist the account created, with its cover, song count, privacy and a Sync switch.
      Switch changes don't touch the card by themselves; the next sync applies them (turning one off offers its
      songs for removal). Playlists marked <span class="chip yellow">new, decided at next sync</span> are chosen
      in the pre-flight check.</li>
      <li><b>YouTube:</b> log out (this also revokes DapSync's access at Google).</li>
      <li><b>Cookies:</b> only needed if YouTube asks for a bot check. Export
      <code>cookies.txt</code> (Netscape format) from a browser signed in to YouTube and upload it here.</li>
      <li><b>Device:</b> the registered card, its last sync, and Eject.</li>
    </ul>`],

  ["card", "What goes on the card", `
    <pre class="doc-code">/Playlists/&lt;Playlist name&gt;/&lt;Artist&gt; - &lt;Title&gt;.opus
/Playlists/&lt;Playlist name&gt;/cover.jpg
/.dapsync/device.json, manifest.json</pre>
    <ul>
      <li><b>Tags:</b> title, artist, album (the playlist's name), album artist <code>DapSync</code> (this keeps each
      playlist together as one album), track number, and the song's own art. Year, disc number and the real
      album name are left out so they can't split a playlist album.</li>
      <li><b>Track numbers</b> follow the playlist, newest first. When songs are added, DapSync renumbers the tags in
      place; files are never re-downloaded or renamed for this.</li>
      <li><b>Covers:</b> public and unlisted playlists get their YouTube Music cover. Private playlists get the
      newest song's art (make the playlist public or unlisted to use its cover). <code>cover.jpg</code> is
      rewritten only when the image changes.</li>
      <li><b>One file per song per playlist.</b> A song in two playlists is two files. DapSync copies it from the
      card instead of downloading it twice. If two songs in a folder would get the same name, the second gets
      " (2)".</li>
      <li><b>A renamed playlist</b> gets its folder renamed and its album tag updated.</li>
      <li><b>DapSync only changes files it wrote.</b> Anything else on the card, including the V1's own
      <code>.temp</code> and <code>playlist_data</code> folders, is never touched. Its record of what it wrote is
      <code>/.dapsync/manifest.json</code>.</li>
    </ul>`],

  ["v1", "On the V1", `
    <ul>
      <li><b>The Album view</b> (Music, then Album) is where the playlists are: one album per playlist, sorted
      newest first, with the playlist's cover.</li>
      <li><b>The Artists view</b> lists each artist's songs across all the playlist albums.</li>
      <li>The V1 keeps play counts per file. DapSync never renames files during normal syncs, so counts survive.
      Renaming a playlist on YouTube renames its folder, which resets the counts for that playlist.</li>
      <li>The V1's own Playlist screen keeps its playlists in internal memory, so nothing on the card can fill it.
      Use the albums instead.</li>
    </ul>`],

  ["audio", "How DapSync picks the audio", `
    <ul>
      <li><b>Official audio first.</b> For a song from YouTube Music's catalogue, the official audio track is
      downloaded.</li>
      <li><b>Music videos</b> are swapped for the official audio of the same song when it has the same title, a
      shared artist, and is at most 10 seconds longer or 60 seconds shorter than the video. Otherwise the video's
      own sound is kept.</li>
      <li><b>Blocked songs</b> (old YouTube IDs that labels replaced, which are blocked in the configured region) are swapped
      for the same recording under its current ID: same title, shared artist, same length within 3 seconds.</li>
      <li><b>Quality:</b> YouTube's best audio stream, normally Opus. If a song has no Opus stream, its AAC
      stream is kept as <code>.m4a</code>. Nothing is ever re-encoded.</li>
    </ul>`],

  ["which", "Which playlists sync", `
    <ul>
      <li>Only playlists the account's channel created. Saved albums and other people's playlists are ignored.</li>
      <li>Liked Music, Liked videos, Watch Later, New Episodes and Episodes for Later never sync.</li>
      <li>Every playlist syncs unless its Sync switch is off. New playlists are asked about in the pre-flight
      check.</li>
    </ul>`],

  ["trouble", "Troubleshooting", `
    <dl class="doc-faq">
      <dt>The pill says "V1 not connected" but the V1 is plugged in.</dt>
      <dd>Unplug the V1 and plug it in again. If the pill then says "V1 found: mount" and the button fails,
      mount the card from the file manager or install the optional rule (Before starting, step 4).</dd>
      <dt>"Connect YouTube first" or the login stopped working.</dt>
      <dd>Connect again on the home screen. If it keeps expiring after 7 days, the Google app is still in
      Testing: publish it (Before starting, Google Cloud step 5).</dd>
      <dt>"YouTube asked for a bot check."</dt>
      <dd>Upload a cookies.txt in Settings and sync again. DapSync continues where it stopped.</dd>
      <dt>A song is missing from an album.</dt>
      <dd>Look in the summary under Skipped or Failed. Failed and skipped songs are retried on every sync. For
      skipped ones, try the looser match or add a current version to the playlist on YouTube.</dd>
      <dt>The card is full.</dt>
      <dd>The space check stops the sync before it starts. Switch off some playlists in Settings, or use a larger
      card.</dd>
      <dt>Eject says the card is busy.</dt>
      <dd>Close any file manager window or terminal that is open on the card, then press Eject again.</dd>
      <dt>Eject says "Unmounted. Safe to unplug." instead of "Ejected".</dt>
      <dd>Normal without the optional rule: the card is safely unmounted, but the V1 isn't powered off.</dd>
      <dt>Downloads keep failing for every song.</dt>
      <dd>YouTube may have changed something. Restart DapSync (<code>docker compose restart</code>); it updates
      yt-dlp on every start.</dd>
      <dt>Files on the card were deleted by hand.</dt>
      <dd>DapSync notices and adds them back on the next sync, unless they were also removed from the playlist.</dd>
    </dl>`],

  ["safety", "Privacy and safety", `
    <ul>
      <li>DapSync asks Google for read-only YouTube access. It can't change or delete anything in the account.</li>
      <li>The login is stored only in DapSync's own Docker volume on this computer.</li>
      <li>The web page is only reachable from this computer (127.0.0.1).</li>
      <li>Nothing is written to the card until Start is pressed, and only files DapSync wrote are ever changed.</li>
    </ul>`],

  ["maint", "Maintenance", `
    <dl class="kv doc-kv">
      <dt>See what it's doing</dt><dd><code>docker compose logs -f dapsync</code></dd>
      <dt>Update yt-dlp</dt><dd><code>docker compose restart</code> (it updates on every start)</dd>
      <dt>Update DapSync</dt><dd>replace the files, then <code>docker compose up -d --build</code></dd>
      <dt>Stop it</dt><dd><code>docker compose down</code> (the login and settings stay)</dd>
      <dt>Remove everything</dt><dd><code>docker compose down -v</code> deletes the login, switches and caches. The card is not touched.</dd>
    </dl>
    <ul>
      <li><b>New computer:</b> install DapSync, connect YouTube, plug in the card. The Sync switches are read
      from the card.</li>
      <li><b>Another card:</b> register it like the first one. Its first sync copies everything.</li>
    </ul>`],
];

function docsHTML() {
  const toc = DOCS.map(([id, title], i) =>
    `<li><button class="toc-link" data-act="docs-jump" data-id="${id}"><span>${String(i + 1).padStart(2, "0")}</span>${title}</button></li>`).join("");
  const body = DOCS.map(([id, title, html], i) =>
    `<section class="panel doc" id="doc-${id}"><span class="tab">DOC-${String(i + 1).padStart(2, "0")} // ${id}</span>
     <b class="corner tl"></b><b class="corner tr"></b><b class="corner bl"></b><b class="corner br"></b>
     <h2>${title}</h2>${html}</section>`).join("");
  return `<div class="docs-grid">
    <nav class="panel toc" aria-label="Contents"><span class="tab">INDEX</span>
      <b class="corner tr"></b><b class="corner bl"></b><b class="corner br"></b>
      <h2>Documentation</h2><ol>${toc}</ol></nav>
    <div class="stack">${body}</div></div>`;
}
