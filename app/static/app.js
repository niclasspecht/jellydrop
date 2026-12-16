"use strict";
const TEXT = {
  en: {
    loginHint: "Sign in with your Jellyfin administrator account.", user: "Username", password: "Password",
    login: "Sign in", logout: "Sign out", openJellyfin: "Open Jellyfin", addLabel: "Magnet links, one per line",
    chooseFile: "Choose .torrent", add: "Download", empty: "Nothing here yet. Add a magnet link or drop a .torrent file.",
    watchHint: "Files placed in this server folder start automatically:", protocol: "Open magnet links with this page",
    legal: "Only download content that you are allowed to download.", dropHere: "Drop .torrent files",
    kind: "Type", auto: "Detect automatically", movie: "Movie", show: "Show", other: "Not for Jellyfin",
    free: "free of", added: "Added", duplicate: "Already in the list", invalid: "Please enter a magnet link or choose a .torrent file.",
    badLogin: "Wrong username or password, or not an administrator.", tooMany: "Too many attempts. Try again in 10 minutes.",
    offline: "The server is not answering. Trying again.", metadata: "Fetching torrent information", paused: "Paused",
    checking: "Checking files", queued: "Queued", peers: "peers", left: "left", importing: "Adding to Jellyfin",
    imported: "Ready in Jellyfin", otherDone: "Finished, no video for Jellyfin", failed: "Import failed", seeding: "seeding, ratio",
    pause: "Pause", resume: "Resume", remove: "Remove, keep media", removeAll: "Delete with media",
    confirmRemove: "Stop this torrent and remove it from the list?", confirmAll: "Delete this torrent and all of its media files?",
  },
  de: {
    loginHint: "Melde dich mit deinem Jellyfin-Administratorkonto an.", user: "Benutzername", password: "Passwort",
    login: "Anmelden", logout: "Abmelden", openJellyfin: "Jellyfin öffnen", addLabel: "Magnet-Links, einer pro Zeile",
    chooseFile: ".torrent auswählen", add: "Herunterladen", empty: "Noch nichts da. Füge einen Magnet-Link ein oder zieh eine .torrent-Datei hierher.",
    watchHint: "Dateien in diesem Ordner auf dem Server starten automatisch:", protocol: "Magnet-Links mit dieser Seite öffnen",
    legal: "Lade nur Inhalte herunter, die du herunterladen darfst.", dropHere: ".torrent-Dateien hier ablegen",
    kind: "Art", auto: "Automatisch erkennen", movie: "Film", show: "Serie", other: "Nicht für Jellyfin",
    free: "frei von", added: "Hinzugefügt", duplicate: "Schon in der Liste", invalid: "Bitte einen Magnet-Link eingeben oder eine .torrent-Datei auswählen.",
    badLogin: "Benutzername oder Passwort falsch, oder kein Administrator.", tooMany: "Zu viele Versuche. Versuch es in 10 Minuten noch einmal.",
    offline: "Der Server antwortet nicht. Neuer Versuch läuft.", metadata: "Torrent-Informationen werden geladen", paused: "Pausiert",
    checking: "Dateien werden geprüft", queued: "In der Warteschlange", peers: "Peers", left: "übrig", importing: "Wird in Jellyfin eingefügt",
    imported: "In Jellyfin verfügbar", otherDone: "Fertig, kein Video für Jellyfin", failed: "Import fehlgeschlagen", seeding: "wird verteilt, Ratio",
    pause: "Pausieren", resume: "Fortsetzen", remove: "Entfernen, Medien behalten", removeAll: "Samt Medien löschen",
    confirmRemove: "Torrent stoppen und aus der Liste entfernen?", confirmAll: "Torrent und alle zugehörigen Mediendateien löschen?",
  },
};
const lang = navigator.language.startsWith("de") ? "de" : "en";
const t = TEXT[lang];
const $ = (id) => document.getElementById(id);
const KINDS = ["auto", "movie", "show", "other"];

document.documentElement.lang = lang;
document.querySelectorAll("[data-t]").forEach((el) => { el.textContent = t[el.dataset.t]; });
$("kind").setAttribute("aria-label", t.kind);
KINDS.forEach((kind) => $("kind").add(new Option(t[kind], kind)));

async function api(path, options = {}) {
  const response = await fetch("api/" + path, { ...options, headers: { "X-Jellydrop": "1", ...options.headers } });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== "login") showLogin();
  if (!response.ok) throw Object.assign(new Error(body.error || response.statusText), { status: response.status });
  return body;
}
const post = (path, body) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

function bytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
  return n.toLocaleString(lang, { maximumFractionDigits: n < 10 && i ? 1 : 0 }) + " " + units[i];
}
function duration(s) {
  if (s < 60) return s + " s";
  if (s < 3600) return Math.round(s / 60) + " min";
  return Math.floor(s / 3600) + " h " + Math.round((s % 3600) / 60) + " min";
}
function element(tag, props = {}, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
}

function describe(x) {
  if (x.error) return ["error", x.error];
  if (x.import === "failed") return ["error", `${t.failed}: ${x.message}`];
  const complete = x.metadata && x.progress >= 1;
  if (complete) {
    const seeding = x.status === 6 ? `, ${t.seeding} ${Math.max(0, x.ratio).toLocaleString(lang, { maximumFractionDigits: 1 })}` : "";
    if (x.import === "imported") return ["done", `${t.imported} (${t[x.found]}), ${bytes(x.size)}${seeding}`];
    if (x.import === "other") return ["done", `${t.otherDone}, ${bytes(x.size)}${seeding}`];
    return ["", t.importing];
  }
  if (x.status === 0) return ["", `${t.paused}, ${Math.floor(x.progress * 100)} %`];
  if (x.status === 1 || x.status === 2) return ["", t.checking];
  if (x.status === 3) return ["", t.queued];
  if (!x.metadata) return ["", `${t.metadata}, ${x.peers} ${t.peers}`];
  const parts = [`${Math.floor(x.progress * 100)} % / ${bytes(x.size)}`, `${bytes(x.down)}/s`, `${x.peers} ${t.peers}`];
  if (x.eta > 0) parts.push(`${duration(x.eta)} ${t.left}`);
  return ["", parts.join(", ")];
}

const rows = new Map();
function render(data) {
  $("disk").textContent = `${bytes(data.free)} ${t.free} ${bytes(data.total)}`;
  $("disk").className = data.low ? "error" : "";
  $("watch").textContent = data.watch;
  $("notices").replaceChildren(...data.notices.map((n) =>
    element("p", { textContent: `${new Date(n.time * 1000).toLocaleTimeString(lang)}  ${n.text}` })));
  $("empty").hidden = data.torrents.length > 0;

  const seen = new Set();
  data.torrents.forEach((x, index) => {
    seen.add(x.id);
    let row = rows.get(x.id);
    if (!row) { row = createRow(x.id); rows.set(x.id, row); }
    row.data = x;
    row.name.textContent = x.name;
    const [state, text] = describe(x);
    row.info.className = "info " + state;
    row.info.textContent = text;
    row.bar.value = x.progress;
    row.bar.hidden = x.metadata && x.progress >= 1;
    row.toggle.textContent = x.status === 0 ? t.resume : t.pause;
    if (document.activeElement !== row.kind) row.kind.value = x.kind;
    if ($("list").children[index] !== row.li) $("list").insertBefore(row.li, $("list").children[index] || null);
  });
  for (const [id, row] of rows) if (!seen.has(id)) { row.li.remove(); rows.delete(id); }
}

function createRow(id) {
  const run = (body) => post("torrents/" + id, body).then(refresh, showError);
  const row = {
    name: element("div", { className: "name" }), info: element("div"),
    bar: element("progress", { max: 1 }), kind: element("select"), toggle: element("button"),
  };
  row.kind.setAttribute("aria-label", t.kind);
  KINDS.forEach((kind) => row.kind.add(new Option(t[kind], kind)));
  row.kind.onchange = () => { run({ action: "kind", kind: row.kind.value }); row.kind.blur(); };
  row.toggle.onclick = () => run({ action: row.data.status === 0 ? "start" : "stop" });
  row.li = element("li", {}, row.name, row.bar, row.info, element("div", { className: "row" }, row.kind, row.toggle,
    element("button", { textContent: t.remove, onclick: () => confirm(t.confirmRemove) && run({ action: "remove" }) }),
    element("button", { textContent: t.removeAll, onclick: () => confirm(t.confirmAll) && run({ action: "remove", media: true }) })));
  return row;
}

function message(text, bad = false) {
  $("message").textContent = text;
  $("message").className = bad ? "error" : "";
}
const showError = (error) => message(error.message, true);

function showLogin() {
  $("main").hidden = true;
  $("login").hidden = false;
}

let timer;
async function refresh() {
  clearTimeout(timer);
  try {
    render(await api("torrents"));
    $("login").hidden = true;
    $("main").hidden = false;
    if ($("message").textContent === t.offline) message("");
  } catch (error) {
    if (error.status === 401) return;
    $("main").hidden = false;
    message(t.offline, true);
  }
  timer = setTimeout(refresh, document.hidden ? 15000 : 2000);
}

async function submit(jobs) {
  const results = [];
  let failed = false;
  for (const [label, job] of jobs) {
    try {
      const reply = await job();
      results.push(`${reply.duplicate ? t.duplicate : t.added}: ${reply.name}`);
    } catch (error) {
      failed = true;
      results.push(`${label}: ${error.message}`);
    }
  }
  message(results.join(" · "), failed);
  refresh();
  return !failed;
}
const sendFiles = (files) => submit([...files].map((file) => [file.name, () => api("torrents?kind=" + $("kind").value, {
  method: "POST", headers: { "Content-Type": "application/x-bittorrent" }, body: file,
})]));

$("login").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target;
  $("login-error").textContent = "";
  try {
    await post("login", { username: form.username.value, password: form.password.value });
    form.password.value = "";
    refresh();
  } catch (error) {
    $("login-error").textContent = { 401: t.badLogin, 429: t.tooMany }[error.status] || t.offline;
  }
};
$("logout").onclick = () => post("logout", {}).finally(() => { clearTimeout(timer); showLogin(); });
$("add").onsubmit = async (event) => {
  event.preventDefault();
  const links = $("magnet").value.split(/\s+/).filter(Boolean);
  if (!links.length) return message(t.invalid, true);
  const kind = $("kind").value;
  if (await submit(links.map((link) => [link.slice(0, 60), () => post("torrents?kind=" + kind, { magnet: link })]))) {
    $("magnet").value = "";
  }
};
$("file").onchange = async (event) => { await sendFiles(event.target.files); event.target.value = ""; };
$("protocol").onclick = () => {
  navigator.registerProtocolHandler("magnet", `${location.origin}${location.pathname}?magnet=%s`);
};
$("protocol").hidden = !navigator.registerProtocolHandler;

addEventListener("dragover", (event) => {
  if (![...event.dataTransfer.types].includes("Files")) return;
  event.preventDefault();
  $("drop").hidden = $("main").hidden;
});
addEventListener("dragleave", (event) => { if (!event.relatedTarget) $("drop").hidden = true; });
addEventListener("drop", (event) => {
  if (!event.dataTransfer.files.length) return;
  event.preventDefault();
  $("drop").hidden = true;
  if (!$("main").hidden) sendFiles(event.dataTransfer.files);
});
document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("main").hidden) refresh(); });

// A clicked magnet link is only filled in; another site must not be able to start a download.
const incoming = new URLSearchParams(location.search).get("magnet");
if (incoming) {
  $("magnet").value = incoming;
  history.replaceState(null, "", location.pathname);
}
refresh();
