"use strict";
const KINDS = { auto: "Detect automatically", movie: "Movie", show: "TV show", other: "Not for Jellyfin" };
const OFFLINE = "The server is not answering. Trying again.";
const SERVICE_NAMES = { jellyfin: "Jellyfin", "transmission-daemon": "Transmission", caddy: "Caddy (HTTPS)" };
const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const response = await fetch("api/" + path, { ...options, headers: { "X-Jellydrop": "1", ...options.headers } });
  const body = await response.json().catch(() => ({}));
  if (response.status === 401 && path !== "login") showLogin();
  if (!response.ok) throw Object.assign(new Error(body.error || response.statusText), { status: response.status });
  return body;
}
const post = (path, body = {}) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

function bytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
  return n.toFixed(n < 10 && i ? 1 : 0) + " " + units[i];
}
function duration(s) {
  if (s < 60) return s + " s";
  if (s < 3600) return Math.round(s / 60) + " min";
  return Math.floor(s / 3600) + " h " + Math.floor((s % 3600) / 60) + " min";
}
const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString("en-GB");
function element(tag, props = {}, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
}
const addKinds = (select) => Object.entries(KINDS).forEach(([value, label]) => select.add(new Option(label, value)));

/* --- Torrent list --- */

function describe(x) {
  if (x.error) return ["error", x.error];
  if (x.import === "failed") return ["error", `Import failed: ${x.message}`];
  if (x.metadata && x.progress >= 1) {
    const seeding = x.status === 6 ? `, seeding at ratio ${Math.max(0, x.ratio).toFixed(1)}` : "";
    if (x.import === "imported") return ["done", `Ready in Jellyfin as ${x.found === "show" ? "TV show" : "movie"}, ${bytes(x.size)}${seeding}`];
    if (x.import === "other") return ["done", `Finished, saved in the downloads folder, ${bytes(x.size)}${seeding}`];
    return ["", "Adding to Jellyfin"];
  }
  if (x.status === 0) return ["", `Paused at ${Math.floor(x.progress * 100)}%`];
  if (x.status === 1 || x.status === 2) return ["", "Checking files"];
  if (x.status === 3) return ["", "Queued"];
  if (!x.metadata) return ["", `Fetching torrent information, ${x.peers} peers`];
  const parts = [`${Math.floor(x.progress * 100)}% of ${bytes(x.size)}`, `${bytes(x.down)}/s`, `${x.peers} peers`];
  if (x.eta > 0) parts.push(`${duration(x.eta)} left`);
  return ["", parts.join(", ")];
}

const rows = new Map();
function render(data) {
  $("disk").textContent = `${bytes(data.free)} free of ${bytes(data.total)}`;
  $("disk").className = data.low ? "error" : "";
  $("watch").textContent = data.watch;
  $("scp").textContent = `scp file.torrent root@${location.hostname}:${data.watch}/`;
  $("version").textContent = `Jellydrop ${data.version}`;
  $("notices").hidden = !data.notices.length;
  $("notice-list").replaceChildren(...data.notices.map((n) => element("p", { textContent: `${clock(n.time)}  ${n.text}` })));
  $("services").replaceChildren(...Object.entries(data.services).flatMap(([name, state]) => [
    element("dt", { textContent: SERVICE_NAMES[name] }),
    element("dd", { textContent: state === "active" ? "Running" : state, className: state === "active" ? "" : "error" })]));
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
    row.toggle.textContent = x.status === 0 ? "Resume" : "Pause";
    if (document.activeElement !== row.kind) row.kind.value = x.kind;
    if ($("list").children[index] !== row.li) $("list").insertBefore(row.li, $("list").children[index] || null);
  });
  for (const [id, row] of rows) if (!seen.has(id)) { row.li.remove(); rows.delete(id); }
}

function createRow(id) {
  const run = (body) => post("torrents/" + id, body).then(refresh, showError);
  const row = {
    name: element("div", { className: "name" }), info: element("div"), bar: element("progress", { max: 1 }),
    kind: element("select", { ariaLabel: "Type" }), toggle: element("button"),
  };
  addKinds(row.kind);
  row.kind.onchange = () => { run({ action: "kind", kind: row.kind.value }); row.kind.blur(); };
  row.toggle.onclick = () => run({ action: row.data.status === 0 ? "start" : "stop" });
  const remove = element("button", { textContent: "Remove, keep media" });
  remove.onclick = () => confirm("Stop this torrent and remove it from the list?") && run({ action: "remove" });
  const erase = element("button", { textContent: "Delete with media" });
  erase.onclick = () => confirm("Delete this torrent and all of its media files?") && run({ action: "remove", media: true });
  row.li = element("li", {}, row.name, row.bar, row.info,
    element("div", { className: "row" }, row.kind, row.toggle, remove, erase));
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
    if ($("status").open) showActivity(await api("activity"));
    $("login").hidden = true;
    $("main").hidden = false;
    if ($("message").textContent === OFFLINE) message("");
  } catch (error) {
    if (error.status === 401) return;
    if ($("login").hidden) $("main").hidden = false;
    message(OFFLINE, true);
  }
  clearTimeout(timer);
  timer = setTimeout(refresh, document.hidden ? 15000 : 2000);
}

/* --- Adding --- */

async function submit(jobs) {
  const results = [];
  let failed = false;
  for (const [label, job] of jobs) {
    try {
      const reply = await job();
      results.push(`${reply.duplicate ? "Already in the list" : "Added"}: ${reply.name}`);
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

$("add").onsubmit = async (event) => {
  event.preventDefault();
  const links = $("magnet").value.split(/\s+/).filter(Boolean);
  if (!links.length) return message("Paste a magnet link or choose a .torrent file.", true);
  const kind = $("kind").value;
  if (await submit(links.map((link) => [link.slice(0, 60), () => post("torrents?kind=" + kind, { magnet: link })]))) {
    $("magnet").value = "";
  }
};
$("file").onchange = async (event) => { await sendFiles(event.target.files); event.target.value = ""; };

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

/* --- Settings, status, session --- */

const form = $("settings-form");
function fillSettings(settings) {
  for (const [name, value] of Object.entries(settings)) {
    if (name === "auto_remove") form[name].checked = value;
    else form[name].value = value ?? "";
  }
}
$("settings").ontoggle = async () => {
  if (!$("settings").open) return;
  $("settings-message").textContent = "";
  try { fillSettings(await api("settings")); } catch (error) { $("settings-message").textContent = error.message; }
};
form.onsubmit = async (event) => {
  event.preventDefault();
  const settings = {};
  for (const input of form.querySelectorAll("input")) {
    settings[input.name] = input.type === "checkbox" ? input.checked : input.value === "" ? null : Number(input.value);
  }
  try {
    fillSettings(await post("settings", settings));
    $("settings-message").textContent = "Saved";
  } catch (error) {
    $("settings-message").textContent = error.message;
  }
};

function showActivity(entries) {
  $("activity").replaceChildren(...entries.reverse().map((entry) => element("li", {
    textContent: `${clock(entry.time)}  ${entry.text}`, className: entry.level === "INFO" ? "" : "error",
  })));
}
$("status").ontoggle = () => { if ($("status").open) refresh(); };
$("scan").onclick = () => post("scan").then(refresh, showError);
$("dismiss").onclick = () => post("notices/clear").then(refresh, showError);

$("login").onsubmit = async (event) => {
  event.preventDefault();
  const { username, password } = event.target;
  $("login-error").textContent = "";
  try {
    await post("login", { username: username.value, password: password.value });
    password.value = "";
    refresh();
  } catch (error) {
    $("login-error").textContent = {
      401: "Wrong username or password, or not an administrator.", 429: "Too many attempts. Try again in 10 minutes.",
    }[error.status] || OFFLINE;
  }
};
$("logout").onclick = () => post("logout").finally(() => { clearTimeout(timer); showLogin(); });

$("protocol").onclick = () => {
  navigator.registerProtocolHandler("magnet", `${location.origin}${location.pathname}?magnet=%s`);
};
$("protocol").hidden = !navigator.registerProtocolHandler;
document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("main").hidden) refresh(); });

addKinds($("kind"));
// A clicked magnet link is only filled in; another site must not be able to start a download.
const incoming = new URLSearchParams(location.search).get("magnet");
if (incoming) {
  $("magnet").value = incoming;
  history.replaceState(null, "", location.pathname);
}
refresh();
