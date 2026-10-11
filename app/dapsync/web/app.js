"use strict";
/* DapSync web UI: plain JS, state pushed over Server-Sent Events (SPEC §9). */

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function size(b) {
  if (b == null) return "-";
  const a = Math.abs(b);
  if (a >= 1e9) return (b / 1e9).toFixed(1) + " GB";
  if (a >= 1e6) return Math.round(b / 1e6) + " MB";
  return Math.round(b / 1e3) + " KB";
}
function ago(iso) {
  if (!iso) return "never";
  const s = (Date.now() - Date.parse(iso)) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 129600) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " d ago";
}
const pad3 = (n) => String(n).padStart(3, "0");
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

let S = null;
let logs = [];
let wiz = null;
let lz = null; // looser-match review
let settings = { playlists: null, key: null };
const ui = { changesOpen: false, label: "TempoTec V1", bannerHidden: null, showSummary: false, wizardClosed: false, looseClosed: false };
const viewFromHash = () => ({ "#settings": "settings", "#docs": "docs" })[location.hash] || "home";
let view = viewFromHash();

/* ---------- API ---------- */

async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body instanceof Blob) opts.body = body;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch { /* empty */ }
  if (!r.ok) {
    const msg = (data && (data.error || data.detail)) || `${r.status} ${r.statusText}`;
    toast(typeof msg === "string" ? msg : JSON.stringify(msg));
    throw new Error(msg);
  }
  return data;
}

let toastTimer;
function toast(msg) {
  let t = $(".toast");
  if (!t) { t = document.createElement("div"); t.className = "toast"; t.setAttribute("role", "status"); document.body.append(t); }
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 6000);
}

function connect() {
  const es = new EventSource("/api/events");
  es.addEventListener("state", (e) => { S = JSON.parse(e.data); render(); });
  es.addEventListener("log", (e) => {
    const l = JSON.parse(e.data);
    if (logs.length && l.seq <= logs[logs.length - 1].seq) return;
    logs.push(l);
    if (logs.length > 500) logs.shift();
    appendLog(l);
  });
  es.onopen = () => { $("#offline").hidden = true; };
  es.onerror = () => { $("#offline").hidden = false; };
}

/* ---------- shared bits ---------- */

const corners = '<b class="corner tl"></b><b class="corner tr"></b><b class="corner bl"></b><b class="corner br"></b>';
function panel(tab, body, cls = "", code = "") {
  return `<section class="panel ${cls}"><span class="tab">${esc(tab)}</span>${code ? `<span class="code">${esc(code)}</span>` : ""}${corners}${body}</section>`;
}
function seg(parts, n = 40, cls = "") {
  // parts: [[fraction, className], ...] in order
  let cells = "", used = 0;
  for (const [frac, c] of parts) {
    const k = Math.max(0, Math.min(n - used, Math.round(frac * n)));
    cells += `<i class="${c}"></i>`.repeat(k);
    used += k;
  }
  cells += "<i></i>".repeat(Math.max(0, n - used));
  return `<div class="seg ${cls}" style="--n:${n}" aria-hidden="true">${cells}</div>`;
}
function region(el, key, html) {
  if (el._key === key) return false;
  el._key = key;
  el.innerHTML = html;
  return true;
}

/* ---------- header ---------- */

function renderTop() {
  const d = S.device;
  let pill;
  if (d.status === "registered") pill = `<span class="pill ok"><span class="led"></span>${esc(d.label || "V1")} connected · ${size(d.free_bytes)} free</span>`;
  else if (d.status === "unregistered") pill = `<button class="pill warn" data-act="goto-register"><span class="led"></span>New storage: register</button>`;
  else if (d.status === "v1_unmounted") pill = `<button class="pill warn" data-act="mount"><span class="led"></span>V1 found: mount</button>`;
  else pill = `<span class="pill off"><span class="led"></span>V1 not connected</span>`;
  const tab = (v, label) => `<a class="icon-btn ${view === v ? "active" : ""}" href="#${v}" data-act="${v}"
    ${view === v ? 'aria-current="page"' : ""}>${label}</a>`;
  const nav = (view !== "home" ? `<a class="icon-btn" href="#" data-act="home">◂ HOME</a>` : "") +
    tab("docs", "¶ DOCS") + tab("settings", "▤ SETTINGS");
  region($("#top-right"), pill + nav + view, pill + nav);
  // The header waveform "plays" while DapSync is working (pre-flight or sync).
  $("#wavebars").classList.toggle("live", !!(S.job && !["wizard", "summary"].includes(S.job.phase)));
  region($("#ticker"), S.ytdlp || "",
    `<span><b>■</b> SYS-01 // YT MUSIC ⟶ TEMPOTEC V1</span><span>OPUS · NEVER RE-ENCODED</span>` +
    `<span>YT-DLP ${esc(S.ytdlp || "…")}</span><span>▮▮▯ LINK 127.0.0.1</span>`);
}

// Header sound-wave strip: a fixed waveform drawn as pixel bars (heights in px).
const WAVE = [3, 6, 10, 7, 14, 22, 16, 9, 20, 30, 24, 13, 27, 36, 29, 18, 32, 24, 14, 26, 34, 22, 12, 19, 28, 17, 9,
  15, 23, 13, 7, 11, 17, 9, 5, 8, 4];
$("#wavebars").innerHTML = WAVE.map((h, i) => `<i style="--h:${h}px;--i:${i}"></i>`).join("");

/* ---------- home ---------- */

function bannerHTML() {
  const msgs = [];
  if (S.banner && ui.bannerHidden !== S.banner) msgs.push(S.banner);
  if (S.check.status === "error" && S.check.error) msgs.push("Update check failed: " + S.check.error);
  return msgs.map((m) => `<div class="banner" role="alert"><span class="tag">ERROR</span><span>${esc(m)}</span>` +
    (m === S.banner ? `<button data-act="hide-banner" aria-label="Dismiss">✕</button>` : "") + "</div>").join("");
}

function setupPanel() {
  return panel("SETUP // REQUIRED",
    `<h2>Google login isn't configured</h2>
     <p>Set <code>GOOGLE_CLIENT_ID</code> and <code>GOOGLE_CLIENT_SECRET</code> in <code>.env</code>
     (see <code>docs/GOOGLE_CLOUD_SETUP.md</code>), then restart the container.</p>`, "core");
}

function loginPanel() {
  const a = S.auth;
  let body;
  if (a.login) {
    body = `<h2>Connect YouTube</h2>
      <p>On any device, go to <a href="${esc(a.login.verification_url)}" target="_blank" rel="noopener">${esc(a.login.verification_url.replace(/^https?:\/\//, ""))}</a> and enter:</p>
      <div class="code-box">${esc(a.login.user_code)}</div>
      <p class="label">Waiting for approval<span class="cursor"></span></p>
      <p class="small muted">DapSync asks for read-only access to the YouTube account. Google shows an
      “unverified app” warning; continue past it (the app is the personal Google Cloud project made for DapSync).</p>
      <div class="row"><button class="btn" data-act="login-cancel">Cancel</button></div>`;
  } else {
    body = `<h2>Connect YouTube</h2>
      <p>DapSync reads the playlists the account created on YouTube Music (read-only) and copies them to the V1.</p>
      ${a.error ? `<p class="no">${esc(a.error)}</p>` : ""}
      <div class="sync-wrap"><button class="sync-btn" data-act="login"><span class="word" style="font-size:44px">CONNECT</span><span class="sub">YOUTUBE · READ-ONLY</span></button></div>`;
  }
  return panel("SYS-00 // LINK", body, "core", "AUTH ▮▯▯");
}

function changesHTML(ch) {
  if (!ch || !ch.updates) return "";
  const rows = [];
  let n = 0;
  if (ch.new.length) {
    rows.push(`<h3>New playlists <span class="chip yellow">${ch.new.length}</span></h3><ul>` +
      ch.new.map((p) => `<li><span>${esc(p.name)}</span><span class="muted">${plural(p.count, "song")}</span></li>`).join("") + "</ul>");
    n += ch.new.length;
  }
  if (ch.deleted.length) {
    rows.push(`<h3>Deleted on YouTube</h3><ul>` + ch.deleted.map((p) => `<li><span>${esc(p.name)}</span><span class="muted">${plural(p.files, "file")} on the V1</span></li>`).join("") + "</ul>");
    n += ch.deleted.length;
  }
  if (ch.switched_off.length || ch.switched_on.length) {
    rows.push(`<h3>Sync switch changed</h3><ul>` +
      ch.switched_off.map((p) => `<li><span>${esc(p.name)}</span><span class="minus">switched off</span></li>`).join("") +
      ch.switched_on.map((p) => `<li><span>${esc(p.name)}</span><span class="plus">switched on</span></li>`).join("") + "</ul>");
    n += ch.switched_off.length + ch.switched_on.length;
  }
  if (ch.renamed.length) {
    rows.push(`<h3>Renamed</h3><ul>` + ch.renamed.map((p) => `<li><span>${esc(p.old)} → ${esc(p.name)}</span></li>`).join("") + "</ul>");
    n += ch.renamed.length;
  }
  if (ch.playlists.length) {
    rows.push(`<h3>Playlists</h3><ul>` + ch.playlists.map((p) =>
      `<li><span>${esc(p.name)}</span><span>${p.added ? `<span class="plus">+${p.added} added</span>` : ""}${p.added && p.removed ? " / " : ""}${p.removed ? `<span class="minus">−${p.removed} removed</span>` : ""}</span></li>`).join("") + "</ul>");
    n += ch.playlists.length;
  }
  return `<details class="changes" ${ui.changesOpen ? "open" : ""} data-toggle="changesOpen"><summary>What changed<span class="count">${plural(n, "change")}</span></summary><div class="changes-body">${rows.join("")}</div></details>`;
}

function corePanel() {
  const d = S.device, c = S.check, ch = c.changes;
  if (d.status === "unregistered") {
    return panel("SYS-01 // NEW STORAGE",
      `<span class="reg a"><i></i></span><span class="reg b"><i></i></span>
       <h2 style="margin-top:20px">New storage detected</h2>
       <p>Register it as a DAP? DapSync writes <code>/.dapsync/</code> to mark the card, then syncs into
       <code>/Playlists/</code>. Files that are already there are never touched.</p>
       <p class="label">Mounted at ${esc(d.mount)} · ${esc(d.fstype)} · ${size(d.free_bytes)} free of ${size(d.total_bytes)}</p>
       <div class="row" style="margin-top:14px"><input type="text" id="reg-label" value="${esc(ui.label)}" aria-label="Device name" maxlength="60">
       <button class="btn primary" data-act="register">Register as DAP</button></div>`, "core", "REG ▮▯▯");
  }
  const update = !!(ch && ch.updates);
  const busy = !!S.job;
  const disabled = d.status !== "registered" || busy;
  let sub;
  if (d.status === "v1_unmounted") sub = "V1 found, not mounted";
  else if (d.status !== "registered") sub = "V1 not connected";
  else if (update) sub = "Library update available";
  else if (c.status === "running") sub = "Checking YouTube…";
  else if (ch) sub = "Up to date";
  else sub = "Ready";
  const status = [];
  if (d.status === "registered") {
    status.push(`${size(d.free_bytes)} free`);
    status.push(`last sync ${ago(d.last_sync)}`);
  }
  if (c.resolving) status.push(`pre-checking songs ${c.resolving.done}/${c.resolving.total}`);
  else if (c.at && c.status !== "running") status.push(`checked ${ago(c.at)}`);
  const mount = d.status === "v1_unmounted"
    ? `<div class="row" style="justify-content:center;margin-bottom:6px"><button class="btn warn" data-act="mount">Mount the V1</button></div>` : "";
  return panel("SYS-01 // SYNC CORE",
    `<span class="reg a"><i></i></span><span class="reg b"><i></i></span>
     <div class="label">YouTube Music ⟶ TempoTec V1</div>
     <div class="sync-wrap">${update && !disabled ? '<span class="sync-wave" aria-hidden="true" style="--t:-${Math.round(performance.now() % 1800)}ms"><i></i><i></i><i></i></span>' : ""}
       <button class="sync-btn ${update && !disabled ? "update" : ""}" data-act="sync" ${disabled ? "disabled" : ""}>
       <span class="word">SYNC</span><span class="sub">${esc(sub)}</span></button></div>
     ${mount}
     <div class="core-status">${status.map(esc).join('<span class="sep">◆</span>')}
       ${S.auth.connected && c.status !== "running" ? `<div><button class="btn link" data-act="check">Check again</button></div>` : ""}</div>
     ${changesHTML(ch)}`, "core", "▮▮▯ REV 2.4");
}

function sidePanels() {
  const d = S.device, a = S.auth, r = S.last_run;
  const link = panel("SYS-02 // SOURCES",
    `<dl class="kv">
       <dt>YouTube</dt><dd>${a.connected ? '<span class="yes">✓ connected</span>' : '<span class="no">✗ not connected</span>'}</dd>
       <dt>yt-dlp</dt><dd>${esc(S.ytdlp || "…")}</dd>
       <dt>Cookies</dt><dd>${S.cookies ? "uploaded" : "none"}</dd>
     </dl>`);
  let dev;
  if (d.status === "registered" || d.status === "unregistered") {
    const used = d.total_bytes ? (d.total_bytes - d.free_bytes) / d.total_bytes : 0;
    dev = panel("SYS-03 // DEVICE",
      `<dl class="kv">
         <dt>Name</dt><dd>${esc(d.label || "unregistered")}</dd>
         <dt>Mount</dt><dd class="small">${esc(d.mount)}</dd>
         <dt>Free</dt><dd>${size(d.free_bytes)} / ${size(d.total_bytes)}</dd>
       </dl>
       <div style="margin:14px 0">${seg([[used, "used"]], 24)}</div>
       <button class="btn dark" data-act="eject" ${S.job && S.job.kind === "sync" && S.job.phase !== "summary" ? "disabled" : ""}>⏏ Eject</button>`);
  } else {
    dev = panel("SYS-03 // DEVICE",
      `<p class="muted small">${d.status === "v1_unmounted" ? "The V1 is plugged in but not mounted." : "Plug in the V1 by USB. The card shows up here when it's mounted."}</p>
       ${d.status === "v1_unmounted" ? '<button class="btn warn" data-act="mount">Mount</button>' : ""}`);
  }
  let last = "";
  if (r && r.status) {
    last = panel("SYS-04 // LAST RUN",
      `<div class="row"><span class="chip ${({ done: "green", cancelled: "yellow" })[r.status] || "red"}">${esc(r.status)}</span><span class="label">${esc(ago(r.ended))}</span></div>
       <dl class="kv" style="margin-top:12px"><dt>Added</dt><dd>${r.added ?? 0}</dd><dt>Removed</dt><dd>${r.removed ?? 0}</dd>
       <dt>Failed</dt><dd>${(r.failed || []).length}</dd></dl>
       <div class="row" style="margin-top:12px;gap:16px"><button class="btn link" data-act="show-summary">View summary</button>
       ${(r.skipped_blocked || []).length + (r.skipped_unavailable || []).length && S.auth.connected
         ? `<button class="btn link" data-act="loose-start">Try a looser match (${(r.skipped_blocked || []).length + (r.skipped_unavailable || []).length} skipped)</button>` : ""}</div>`);
  }
  return `<div class="stack">${link}${dev}${last}</div>`;
}

function prepPanel(job) {
  const labels = { fetch: "Reading YouTube playlists", resolve: "Checking songs", covers: "Fetching playlist covers" };
  const frac = job.total ? job.done / job.total : 0;
  const count = job.phase === "resolve" && job.total
    ? `<div class="counter">${pad3(job.done)}<small>/${pad3(job.total)}</small></div>` : `<div class="counter">···</div>`;
  return panel("SYS-05 // PRE-FLIGHT",
    `<div class="label">Phase 1: nothing is written to the V1 yet</div>
     <h2 style="margin-top:10px">${esc(labels[job.phase] || "Preparing")}<span class="cursor"></span></h2>
     ${count}
     <div style="margin:16px 0">${seg([[job.phase === "resolve" ? frac : job.phase === "covers" ? 1 : 0.05, "on"]], 40, "big")}</div>
     <p class="small muted">The first sync looks up every song once (under half a second each); later syncs only look up new songs.</p>
     <div class="row"><button class="btn" data-act="cancel">Cancel</button></div>`, "", "PRE ▮▯▯");
}

function progressPanel(job) {
  const frac = job.total ? job.done / job.total : 0;
  const title = job.phase === "finishing" ? "Finishing: track numbers, covers, manifest"
    : job.phase === "cancelling" ? "Cancelling: finishing the files in progress" : "Syncing";
  return panel("SYS-06 // TRANSFER",
    `<div class="row" style="justify-content:space-between;align-items:flex-end">
       <div><div class="label">${esc(title)}</div><div class="counter">${pad3(job.done || 0)}<small>/${pad3(job.total || 0)}</small></div></div>
       <button class="btn" data-act="cancel" ${job.phase !== "running" ? "disabled" : ""}>Cancel</button></div>
     <div style="margin-top:14px">${seg([[frac, "on"]], 48, "big")}</div>
     <ul class="now">${(job.current || []).map((t) => `<li>▶ ${esc(t)}</li>`).join("")}</ul>
     <div id="log-slot"></div>`, "", "XFER ▮▮▮");
}

function loosePanel(job) {
  const frac = job.total ? job.done / job.total : 0;
  return panel("SYS-08 // LOOSER MATCH",
    `<div class="label">Nothing is added without a tick</div>
     <h2 style="margin-top:10px">Looking for looser matches<span class="cursor"></span></h2>
     <div class="counter">${pad3(job.done || 0)}<small>/${pad3(job.total || 0)}</small></div>
     <div style="margin:16px 0">${seg([[frac, "on"]], 40, "big")}</div>
     <ul class="now">${(job.current || []).map((t) => `<li>▶ ${esc(t)}</li>`).join("")}</ul>
     <div class="row"><button class="btn" data-act="cancel">Cancel</button></div>`, "", "LSE ▮▯▯");
}

function summaryHTML(r) {
  if (!r) return "";
  const list = (title, rows, fmt) => rows && rows.length
    ? `<details class="list"><summary>${esc(title)} (${rows.length})</summary><ul>${rows.map(fmt).join("")}</ul></details>` : "";
  const song = (x) => `<li>${esc(x.artist ? x.artist + " - " : "")}${esc(x.title)} <span class="muted">· ${esc(x.playlist)}</span>${x.looser ? ' <span class="chip tone">looser match</span>' : ""}</li>`;
  const skipped = (r.skipped_blocked || []).length + (r.skipped_unavailable || []).length;
  const heads = { done: "SYNC COMPLETE", cancelled: "CANCELLED", interrupted: "INTERRUPTED", failed: "FAILED" };
  return panel("SYS-07 // SUMMARY",
    `<div class="status-head ${esc(r.status)}">${heads[r.status] || esc(r.status)}</div>
     ${r.error ? `<p class="no">${esc(r.error)}</p>` : ""}
     <div class="stats">
       <div class="stat red"><span class="label" style="color:inherit">Added</span><b>${r.added ?? 0}</b></div>
       <div class="stat"><span class="label">Removed</span><b>${r.removed ?? 0}</b></div>
       <div class="stat"><span class="label">Videos → audio</span><b>${(r.swapped || []).length}</b></div>
       <div class="stat"><span class="label">Replaced</span><b>${(r.replaced || []).length}</b></div>
       <div class="stat ${(r.failed || []).length ? "yellow" : ""}"><span class="label">Failed</span><b>${(r.failed || []).length}</b></div>
     </div>
     ${list("Music videos swapped for official audio", r.swapped, song)}
     ${list("Music videos with no official audio (kept as video audio)", r.kept_video_audio, song)}
     ${list("Blocked songs replaced by their current version", r.replaced, song)}
     ${list("Skipped: blocked in this region, no replacement (retried next sync)", r.skipped_blocked, song)}
     ${list("Skipped: unavailable on YouTube (retried next sync)", r.skipped_unavailable, song)}
     ${skipped && S.auth.connected ? `<div class="row" style="margin-top:12px"><button class="btn warn" data-act="loose-start">Try a looser match for skipped songs</button>
       <span class="small muted">Every match is reviewed; nothing is added without a tick.</span></div>` : ""}
     ${list("Same song twice in one playlist (remove the extra copy on YouTube if it isn't wanted)", r.duplicates,
       (x) => `<li>${esc(x.artist ? x.artist + " - " : "")}${esc(x.title)} <span class="muted">· ${esc(x.playlist)} · tracks ${x.tracks.map(Number).join(" & ")}</span></li>`)}
     ${list("Failed downloads (retried next sync)", r.failed, (x) => `<li>${esc(x.title)} <span class="muted">· ${esc(x.playlist)}</span><br><code class="small">${esc(x.error)}</code></li>`)}
     <div class="row end" style="margin-top:18px"><button class="btn primary" data-act="close-summary">Done</button></div>`, "", "SUM ▮▮▮");
}

function renderHome() {
  const main = $("#main");
  const job = S.job;
  let key, html;
  if (!S.auth.configured) { key = "setup"; html = setupPanel(); }
  else if (!S.auth.connected) { key = JSON.stringify(["login", S.auth]); html = loginPanel(); }
  else if (job && job.kind === "prepare" && job.phase !== "wizard") { key = JSON.stringify(["prep", job]); html = prepPanel(job); }
  else if (job && job.kind === "sync" && job.phase !== "summary") { key = JSON.stringify(["run", job]); html = progressPanel(job); }
  else if (job && job.kind === "loose" && job.phase === "searching") { key = JSON.stringify(["loose", job]); html = loosePanel(job); }
  else if ((job && job.phase === "summary") || ui.showSummary) { key = JSON.stringify(["sum", S.last_run]); html = summaryHTML(S.last_run); }
  else {
    const vm = [S.device, S.check, S.auth.connected, S.ytdlp, S.cookies, S.last_run, ui.changesOpen, !!job];
    key = JSON.stringify(["home", vm]);
    html = `<div class="grid">${corePanel()}${sidePanels()}</div>`;
  }
  const bkey = JSON.stringify([S.banner, S.check.error, S.check.status, ui.bannerHidden]);
  if (region(main, key + bkey, bannerHTML() + html)) mountLog();
}

/* persistent log element, moved into the progress panel */
const logEl = document.createElement("div");
logEl.className = "log";
logEl.setAttribute("aria-live", "polite");
function logLine(l) {
  const d = document.createElement("div");
  d.className = l.level === "error" ? "error" : "";
  d.innerHTML = `<span class="t">${esc(l.t)}</span>${esc(l.msg)}`;
  return d;
}
function appendLog(l) {
  const stick = logEl.scrollTop + logEl.clientHeight >= logEl.scrollHeight - 20;
  logEl.append(logLine(l));
  while (logEl.childElementCount > 500) logEl.firstElementChild.remove();
  if (stick) logEl.scrollTop = logEl.scrollHeight;
}
function mountLog() {
  const slot = $("#log-slot");
  if (slot) { slot.replaceWith(logEl); logEl.scrollTop = logEl.scrollHeight; }
}

/* ---------- wizard (SPEC §6.3 phase 2) ---------- */

const STEPS = [
  { id: "new", title: "New playlists" },
  { id: "deleted", title: "Deleted playlists" },
  { id: "removals", title: "Removals" },
  { id: "space", title: "Space check" },
  { id: "confirm", title: "Confirm" },
];

async function openWizard() {
  if (wiz && wiz.loading) return;
  wiz = { loading: true };
  try {
    const plan = await api("GET", "/api/sync/plan");
    wiz = { plan, step: 0, new: {}, del: {}, rm: {} };
    for (const p of plan.new_playlists) wiz.new[p.id] = p.default;
    for (const d of plan.deleted_playlists) wiz.del[d.id] = false;
    wiz.step = stepsActive().findIndex((x) => x) ;
    renderWizard();
  } catch { wiz = null; }
}

function totals() {
  const p = wiz.plan;
  let adds = 0, files = 0, swapped = 0, replaced = 0, frees = 0, removed = 0;
  const addOne = (s) => { adds += s.bytes; files += s.adds; swapped += s.counterparts; replaced += s.replacements; };
  p.synced.forEach(addOne);
  p.new_playlists.filter((n) => wiz.new[n.id]).forEach(addOne);
  for (const d of p.deleted_playlists) if (wiz.del[d.id]) { frees += d.bytes; removed += d.files; }
  for (const g of p.removals) for (const f of g.files) if (wiz.rm[f.path] !== false) { frees += f.size; removed += 1; }
  const after = p.free_bytes + frees - adds;
  return { adds, files, swapped, replaced, frees, removed, after, fits: after >= p.reserve_bytes, renames: p.renames.length };
}

function stepsActive() {
  const p = wiz.plan, t = totals();
  return [p.new_playlists.length > 0, p.deleted_playlists.length > 0, p.removals.length > 0, !t.fits, true];
}

function spaceBar(t) {
  const p = wiz.plan;
  const total = S.device.total_bytes || (p.free_bytes + t.adds);
  const used = (total - p.free_bytes - t.frees) / total;
  return `${seg([[Math.max(0, used), "used"], [Math.max(0, t.adds / total), "new"]], 48)}
    <div class="row" style="margin-top:8px;gap:18px"><span class="label">■ on the card</span><span class="label" style="color:var(--red)">■ this sync</span><span class="label">□ free after: ${size(t.after)}</span></div>`;
}

function stepBody(id) {
  const p = wiz.plan, t = totals();
  if (id === "new") {
    return `<h2>New playlists</h2>
      <p>${p.new_playlists.length === 1 ? "This playlist is" : "These playlists are"} new. Ticked playlists sync to the V1, and this can be changed later in Settings.</p>
      <div class="row" style="margin-bottom:12px"><button class="btn" data-act="wiz-all">Select all</button><button class="btn" data-act="wiz-none">Select none</button></div>
      <table class="list-table"><thead><tr><th></th><th>Playlist</th><th class="num">Songs</th><th class="num">Est. size</th></tr></thead><tbody>
      ${p.new_playlists.map((n) => `<tr class="${wiz.new[n.id] ? "" : "dim"}" data-row="${esc(n.id)}">
        <td><label class="check"><input type="checkbox" data-new="${esc(n.id)}" ${wiz.new[n.id] ? "checked" : ""} aria-label="Sync ${esc(n.name)}"><span class="box"></span></label></td>
        <td>${esc(n.name)} ${n.video_playlist ? '<span class="chip tone">videos, not songs</span>' : ""}</td>
        <td class="num">${n.count}</td><td class="num">${size(n.bytes)}</td></tr>`).join("")}
      </tbody></table>
      <div id="wiz-totals" style="margin-top:16px"></div>`;
  }
  if (id === "deleted") {
    return `<h2>Deleted playlists</h2>
      <p>These playlists are on the V1 but gone from YouTube. Keep them as they are, or remove their folders.</p>
      <table class="list-table"><thead><tr><th>Playlist</th><th class="num">Files</th><th class="num">Size</th><th></th></tr></thead><tbody>
      ${p.deleted_playlists.map((d) => `<tr><td>${esc(d.name)}</td><td class="num">${d.files}</td><td class="num">${size(d.bytes)}</td>
        <td class="num"><span class="row end" style="gap:8px">
          <button class="btn ${wiz.del[d.id] ? "primary" : ""}" data-act="wiz-del" data-id="${esc(d.id)}" data-val="1">Remove from V1</button>
          <button class="btn ${wiz.del[d.id] ? "" : "dark"}" data-act="wiz-del" data-id="${esc(d.id)}" data-val="0">Keep</button></span></td></tr>`).join("")}
      </tbody></table>
      <p class="small muted">Kept playlists are asked about again on the next sync.</p>`;
  }
  if (id === "removals") {
    const reason = { removed: '<span class="chip red">removed on YouTube</span>', "switched-off": '<span class="chip ink">Sync switched off</span>' };
    return `<h2>Removals</h2>
      <p>These files will be deleted from the V1. Untick any to keep; kept files stay in their playlist album and are offered again next sync.</p>
      ${p.removals.map((g, gi) => `<div class="group">
        <div class="group-head"><label class="check"><input type="checkbox" data-group="${gi}" aria-label="All of ${esc(g.name)}"><span class="box"></span></label>
          <b>${esc(g.name)}</b>${reason[g.reason] || ""}<span class="label" style="margin-left:auto">${plural(g.files.length, "file")}</span></div>
        <div class="group-body">${g.files.map((f) => `<label class="check"><input type="checkbox" data-rm="${esc(f.path)}" data-g="${gi}" ${wiz.rm[f.path] !== false ? "checked" : ""}><span class="box"></span>
          <span>${esc(f.name)} <span class="muted small">${size(f.size)}</span> ${f.orphan_kept ? '<span class="chip tone">kept last time</span>' : ""}</span></label>`).join("")}</div></div>`).join("")}
      <div id="wiz-totals"></div>`;
  }
  if (id === "space") {
    return `<h2>Space check</h2>
      <div class="blocked"><p><b>Need ${size(t.adds - t.frees)}, the card has ${size(p.free_bytes)} free.</b></p>
      <div style="background:var(--paper);color:var(--ink);padding:12px;border:2px solid var(--ink)">${spaceBar(t)}</div></div>
      <p>Go back and untick some new playlists. Playlists that already sync can be switched off in Settings before running Sync again.</p>`;
  }
  // confirm
  return `<h2>Confirm</h2>
    <div class="stats">
      <div class="stat red"><span class="label" style="color:inherit">Add</span><b>${t.files}</b><span class="small">≈ ${size(t.adds)}</span></div>
      <div class="stat"><span class="label">Remove</span><b>${t.removed}</b><span class="small">${size(t.frees)}</span></div>
      <div class="stat"><span class="label">Videos → audio</span><b>${t.swapped}</b></div>
      <div class="stat"><span class="label">Blocked → replaced</span><b>${t.replaced}</b></div>
    </div>
    ${t.renames ? `<p>${plural(t.renames, "playlist")} renamed on YouTube: ${p.renames.map((r) => `${esc(r.old)} → ${esc(r.name)}`).join(", ")}.</p>` : ""}
    ${spaceBar(t)}
    <p class="small muted" style="margin-top:16px">Track numbers and covers are updated after the files are copied. Cancelling is safe at any time; finished files stay on the card.</p>`;
}

function renderWizard() {
  const ov = $("#overlay");
  if (!wiz || !wiz.plan) { ov.hidden = true; ov.innerHTML = ""; return; }
  const act = stepsActive();
  if (!act[wiz.step]) wiz.step = act.findIndex((x, i) => x && i > wiz.step);
  const id = STEPS[wiz.step].id;
  const t = totals();
  const prev = act.slice(0, wiz.step).lastIndexOf(true);
  const nextDisabled = id === "space" && !t.fits;
  ov.hidden = false;
  ov.innerHTML = `<div class="wizard" role="dialog" aria-modal="true" aria-label="Sync pre-flight">
    <div class="wizard-head"><h2>Pre-flight</h2><span class="label">Nothing is written until Start is pressed</span></div>
    <div class="stepper">${STEPS.map((s, i) => `<div class="${i === wiz.step ? "active" : act[i] ? (i < wiz.step ? "done" : "") : "skipped"}"><b>0${i + 1}</b>${esc(s.title)}</div>`).join("")}</div>
    <div class="wizard-body">${stepBody(id)}</div>
    <div class="wizard-foot">
      <button class="btn" data-act="wiz-cancel">Cancel</button><span class="spacer"></span>
      ${prev >= 0 ? `<button class="btn" data-act="wiz-back">◂ Back</button>` : ""}
      ${id === "confirm" ? `<button class="btn primary" data-act="wiz-start" ${t.fits ? "" : "disabled"}>Start ▸</button>`
        : `<button class="btn dark" data-act="wiz-next" ${nextDisabled ? "disabled" : ""}>Next ▸</button>`}
    </div></div>`;
  wizTotals();
  syncGroupBoxes();
  const focus = $(".wizard-body h2", ov);
  if (focus) { focus.tabIndex = -1; focus.focus({ preventScroll: true }); }
}

function wizTotals() {
  const el = $("#wiz-totals");
  if (!el) return;
  const t = totals(), p = wiz.plan;
  el.innerHTML = `<div class="space-line"><span>Download ≈ ${size(t.adds)}${t.frees ? ` · frees ${size(t.frees)}` : ""}</span>
    <span class="${t.fits ? "" : "no"}">Card free: ${size(p.free_bytes)}${t.fits ? "" : ", doesn't fit"}</span></div>${spaceBar(t)}`;
}

function syncGroupBoxes() {
  $$("input[data-group]").forEach((g) => {
    const kids = $$(`input[data-g="${g.dataset.group}"]`);
    const on = kids.filter((k) => k.checked).length;
    g.checked = on === kids.length;
    g.indeterminate = on > 0 && on < kids.length;
  });
}

/* ---------- looser-match review (SPEC §4.3) ---------- */

const clock = (s) => (s == null ? "?" : `${Math.floor(s / 60)}:${String(Math.round(s) % 60).padStart(2, "0")}`);

async function openLoose() {
  if (lz && lz.loading) return;
  lz = { loading: true };
  try {
    lz = { rows: await api("GET", "/api/loose"), pick: {} };
    renderLoose();
  } catch { lz = null; }
}

function looseCount() { return Object.values(lz.pick).filter(Boolean).length; }

function renderLoose() {
  const ov = $("#overlay");
  if (!lz || !lz.rows) { if (!wiz) { ov.hidden = true; ov.innerHTML = ""; } return; }
  const found = lz.rows.filter((r) => r.candidate), none = lz.rows.filter((r) => !r.candidate);
  const diff = (c) => (c.same_length ? '<span class="chip green">same length</span>'
    : `<span class="chip yellow">${c.delta > 0 ? "+" : "−"}${clock(Math.abs(c.delta))} ${c.delta > 0 ? "longer" : "shorter"}</span>`);
  ov.hidden = false;
  ov.innerHTML = `<div class="wizard" role="dialog" aria-modal="true" aria-label="Looser matches">
    <div class="wizard-head"><h2>Looser matches</h2><span class="label">Tick only the right songs</span></div>
    <div class="wizard-body">
      <p>${found.length ? `Found a candidate for ${found.length} of ${lz.rows.length} skipped songs. Ticked songs replace the skipped
        ones from now on and are added in the next pre-flight.` : `No looser match for any of the ${lz.rows.length} skipped songs.`}</p>
      ${found.length ? `<div class="row" style="margin-bottom:12px"><button class="btn" data-act="loose-all">Select all</button><button class="btn" data-act="loose-none">Select none</button></div>
      <table class="list-table"><thead><tr><th></th><th>Skipped song</th><th>Looser match</th><th class="num">Length</th></tr></thead><tbody>
      ${found.map((r) => `<tr>
        <td><label class="check"><input type="checkbox" data-loose="${esc(r.entry)}" ${lz.pick[r.entry] ? "checked" : ""} aria-label="Use the match for ${esc(r.title)}"><span class="box"></span></label></td>
        <td>${esc(r.artists.join(", "))} - ${esc(r.title)}<br><span class="muted small">${clock(r.duration)} · ${esc(r.playlists.join(", "))}</span></td>
        <td>${esc(r.candidate.artists.join(", "))} - ${esc(r.candidate.title)}<br><span class="muted small">${clock(r.candidate.duration)}</span></td>
        <td class="num">${diff(r.candidate)}</td></tr>`).join("")}
      </tbody></table>` : ""}
      ${none.length ? `<h3>No looser match (${none.length})</h3><ul class="small">${none.map((r) => `<li>${esc(r.artists.join(", "))} - ${esc(r.title)} <span class="muted">· ${esc(r.playlists.join(", "))}</span></li>`).join("")}</ul>
        <p class="small muted">To get these, add the wanted version to the playlist on YouTube; DapSync picks it up on the next sync.</p>` : ""}
    </div>
    <div class="wizard-foot"><button class="btn" data-act="loose-cancel">${found.length ? "Cancel" : "Close"}</button><span class="spacer"></span>
      ${found.length ? `<button class="btn primary" data-act="loose-apply" ${looseCount() ? "" : "disabled"}>Add ${looseCount()} selected ▸</button>` : ""}</div></div>`;
}

/* ---------- settings ---------- */

async function loadPlaylists() {
  try { settings.playlists = await api("GET", "/api/playlists"); } catch { settings.playlists = []; }
  settings.key = null;
  renderSettings();
}

function renderSettings() {
  const main = $("#main");
  const pls = settings.playlists;
  const key = JSON.stringify([pls, S.auth, S.cookies, S.device, S.check.at]);
  if (settings.key === key && main._key === "settings") return;
  settings.key = key;
  main._key = "settings";
  const coverLabel = { youtube: "cover: YouTube", "newest-song": "cover: newest song" };
  const rows = pls === null ? `<tr><td class="muted">Loading…</td></tr>`
    : !pls.length ? `<tr><td class="muted">No playlists yet. Connect YouTube and run a check.</td></tr>`
    : pls.map((p) => `<tr class="${p.sync === false ? "off" : ""}">
        <td style="width:72px"><img class="cover-thumb" alt="" src="/api/playlists/${encodeURIComponent(p.id)}/cover?v=${esc(p.cover_sha1 || "")}" onerror="this.removeAttribute('src')"></td>
        <td><div class="pl-name">${esc(p.name)}</div>
          <div class="row" style="gap:6px;margin-top:6px"><span class="chip tone">${esc(p.privacy)}</span>${p.cover_source ? `<span class="chip ${p.cover_source === "youtube" ? "blue" : "tone"}">${esc(coverLabel[p.cover_source] || p.cover_source)}</span>` : ""}${p.sync === null ? '<span class="chip yellow">new, decided at next sync</span>' : ""}</div>
          ${p.hint ? `<div class="hint">${esc(p.hint)}</div>` : ""}</td>
        <td class="num" style="white-space:nowrap">${plural(p.count ?? 0, "song")}</td>
        <td style="width:90px"><label class="switch ${p.sync === null ? "new" : ""}"><input type="checkbox" data-switch="${esc(p.id)}" ${p.sync ? "checked" : ""} aria-label="Sync ${esc(p.name)}"><span class="track"><span class="on">ON</span><span class="off">OFF</span></span></label></td>
      </tr>`).join("");
  const d = S.device;
  main.innerHTML = bannerHTML() + `<div class="grid">
    ${panel("CFG-01 // PLAYLISTS", `<h2>Playlists</h2>
      <p class="small muted">Switch changes don't touch the card by themselves; they're applied on the next Sync. Liked Music, Watch Later and podcast playlists never sync.</p>
      <table class="pl-table">${rows}</table>`)}
    <div class="stack">
      ${panel("CFG-02 // YOUTUBE", S.auth.connected
        ? `<p><span class="yes">✓ Connected</span> (read-only)</p><button class="btn" data-act="logout">Log out</button>`
        : `<p class="no">Not connected</p><button class="btn primary" data-act="go-login">Connect</button>`)}
      ${panel("CFG-03 // COOKIES", `<p class="small">Only needed if YouTube asks yt-dlp for a bot check. Export <code>cookies.txt</code> from a browser signed in to YouTube.</p>
        <p>${S.cookies ? '<span class="yes">✓ cookies.txt uploaded</span>' : '<span class="muted">None uploaded</span>'}</p>
        <div class="row"><label class="btn">Upload<input type="file" id="cookies" accept=".txt,text/plain" hidden></label>
        ${S.cookies ? '<button class="btn" data-act="cookies-delete">Remove</button>' : ""}</div>`)}
      ${panel("CFG-04 // DEVICE", d.status === "registered"
        ? `<dl class="kv"><dt>Name</dt><dd>${esc(d.label)}</dd><dt>ID</dt><dd class="small">${esc((d.device_id || "").slice(0, 8))}</dd>
           <dt>Last sync</dt><dd>${esc(ago(d.last_sync))}</dd></dl><div style="margin-top:14px"><button class="btn dark" data-act="eject">⏏ Eject</button></div>`
        : `<p class="muted small">No registered card connected.</p>`)}
    </div></div>`;
}

/* ---------- docs ---------- */

function renderDocs() {
  const main = $("#main");
  if (main._key === "docs") return;
  main._key = "docs";
  main.innerHTML = docsHTML();
}

/* ---------- render ---------- */

function render() {
  if (!S) return;
  renderTop();
  if (view === "settings") renderSettings();
  else if (view === "docs") renderDocs();
  else renderHome();
  // wizardClosed: the user left the wizard; ignore stale "wizard" states until the server moves on.
  if (S.job && S.job.phase === "wizard") { if (!wiz && !ui.wizardClosed) openWizard(); }
  else { ui.wizardClosed = false; if (wiz) { wiz = null; renderWizard(); } }
  if (S.job && S.job.kind === "loose" && S.job.phase === "review") { if (!lz && !ui.looseClosed) openLoose(); }
  else { ui.looseClosed = false; if (lz) { lz = null; renderLoose(); } }
}

/* ---------- actions ---------- */

const actions = {
  async sync() { await api("POST", "/api/sync/prepare"); },
  async check() { await api("POST", "/api/check", { force: true }); },
  async login() { await api("POST", "/api/auth/login"); },
  async "login-cancel"() { await api("POST", "/api/auth/cancel"); },
  async logout() { if (confirm("Log out of YouTube? Syncing stops until YouTube is connected again.")) await api("POST", "/api/auth/logout"); },
  "go-login"() { go("home"); },
  async mount() { await api("POST", "/api/device/mount"); },
  async eject() { const r = await api("POST", "/api/device/eject"); toast(r.message); },
  async register() { await api("POST", "/api/device/register", { label: $("#reg-label").value }); },
  "goto-register"() { go("home"); },
  async cancel() { await api("POST", "/api/sync/cancel"); },
  async "close-summary"() { ui.showSummary = false; if (S.job && S.job.phase === "summary") await api("POST", "/api/sync/close"); else render(); },
  "show-summary"() { ui.showSummary = true; render(); },
  "hide-banner"() { ui.bannerHidden = S.banner; render(); },
  settings() { go("settings"); },
  docs() { go("docs"); },
  "docs-jump"(el) {
    const target = document.getElementById(`doc-${el.dataset.id}`);
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (target) target.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "start" });
  },
  home() { go("home"); },
  async "cookies-delete"() { await api("DELETE", "/api/cookies"); },
  async "loose-start"() { ui.showSummary = false; await api("POST", "/api/loose/start"); },
  "loose-all"() { lz.rows.filter((r) => r.candidate).forEach((r) => { lz.pick[r.entry] = true; }); renderLoose(); },
  "loose-none"() { lz.pick = {}; renderLoose(); },
  async "loose-cancel"() { lz = null; ui.looseClosed = true; renderLoose(); await api("POST", "/api/loose/close"); },
  async "loose-apply"(el) {
    el.disabled = true;
    try {
      const r = await api("POST", "/api/loose/apply", { accept: Object.keys(lz.pick).filter((k) => lz.pick[k]) });
      lz = null; ui.looseClosed = true; renderLoose();
      toast(r.preflight ? `Saved ${r.approved}. Opening the pre-flight; nothing is written until Start is pressed.`
        : `Saved ${r.approved}. They'll be added on the next sync.`);
    } catch { el.disabled = false; }
  },
  "wiz-all"() { for (const n of wiz.plan.new_playlists) wiz.new[n.id] = true; renderWizard(); },
  "wiz-none"() { for (const n of wiz.plan.new_playlists) wiz.new[n.id] = false; renderWizard(); },
  "wiz-del"(el) { wiz.del[el.dataset.id] = el.dataset.val === "1"; renderWizard(); },
  "wiz-next"() { const a = stepsActive(); wiz.step = a.findIndex((x, i) => x && i > wiz.step); renderWizard(); },
  "wiz-back"() {
    const a = stepsActive();
    // From the space check, Back goes to the New playlists step (SPEC §6.3 step 4).
    wiz.step = STEPS[wiz.step].id === "space" && a[0] ? 0 : a.slice(0, wiz.step).lastIndexOf(true);
    renderWizard();
  },
  async "wiz-cancel"() { wiz = null; ui.wizardClosed = true; renderWizard(); await api("POST", "/api/sync/close"); },
  async "wiz-start"(el) {
    el.disabled = true;
    try {
      await api("POST", "/api/sync/start", { new: wiz.new, delete: wiz.del, remove: wiz.rm });
      wiz = null; ui.wizardClosed = true; renderWizard();
    } catch { el.disabled = false; }
  },
};

function go(v) {
  view = v;
  history.replaceState(null, "", v === "home" ? location.pathname : `#${v}`);
  $("#main")._key = null;
  if (v === "settings") loadPlaylists();
  render();
  window.scrollTo(0, 0);
}

document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-act]");
  if (!el || el.disabled) return;
  e.preventDefault();
  const fn = actions[el.dataset.act];
  if (fn) { try { await fn(el); } catch { /* toast shown */ } }
});

document.addEventListener("toggle", (e) => {
  const k = e.target.dataset && e.target.dataset.toggle;
  if (k) ui[k] = e.target.open;
}, true);

document.addEventListener("input", (e) => { if (e.target.id === "reg-label") ui.label = e.target.value; });

document.addEventListener("change", async (e) => {
  const t = e.target;
  if (t.dataset.new) {
    wiz.new[t.dataset.new] = t.checked;
    t.closest("tr").classList.toggle("dim", !t.checked);
    wizTotals();
    refreshStepper();
  } else if (t.dataset.rm) {
    wiz.rm[t.dataset.rm] = t.checked;
    syncGroupBoxes(); wizTotals(); refreshStepper();
  } else if (t.dataset.group) {
    $$(`input[data-g="${t.dataset.group}"]`).forEach((k) => { k.checked = t.checked; wiz.rm[k.dataset.rm] = t.checked; });
    syncGroupBoxes(); wizTotals(); refreshStepper();
  } else if (t.dataset.loose) {
    lz.pick[t.dataset.loose] = t.checked;
    const b = $('[data-act="loose-apply"]');
    if (b) { b.textContent = `Add ${looseCount()} selected ▸`; b.disabled = !looseCount(); }
  } else if (t.dataset.switch) {
    try { await api("PUT", `/api/playlists/${encodeURIComponent(t.dataset.switch)}`, { sync: t.checked }); await loadPlaylists(); }
    catch { t.checked = !t.checked; }
  } else if (t.id === "cookies" && t.files[0]) {
    try { await api("POST", "/api/cookies", t.files[0]); toast("cookies.txt uploaded"); } catch { /* toast shown */ }
  }
});

function refreshStepper() {
  // The space check step appears or disappears as boxes change; re-render only the stepper and footer.
  const act = stepsActive();
  $$(".stepper div").forEach((d, i) => { d.className = i === wiz.step ? "active" : act[i] ? (i < wiz.step ? "done" : "") : "skipped"; });
}

window.addEventListener("hashchange", () => { const v = viewFromHash(); if (v !== view) go(v); });

connect();
if (view === "settings") loadPlaylists();
api("POST", "/api/check", {}).catch(() => {});
