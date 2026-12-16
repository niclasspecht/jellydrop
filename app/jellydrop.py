#!/usr/bin/env python3
"""Jellydrop: watch folder, web interface and Jellyfin import for Transmission.

Uses only the Python standard library. Listens on localhost; Caddy adds HTTPS.
"""
from __future__ import annotations

import base64
import collections
import json
import logging
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import library

VERSION = "1.0.0"
PREFIX = "/torrents"
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/srv/media")
STATE_FILE = os.environ.get("STATE_FILE", "/var/lib/jellydrop/state.json")
TRANSMISSION_URL = os.environ.get("TRANSMISSION_URL", "http://127.0.0.1:9091/transmission/rpc")
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096")
JELLYFIN_API_KEY = os.environ.get("JELLYFIN_API_KEY", "")
PORT = int(os.environ.get("PORT", "8097"))
SETTINGS_FILE = os.path.join(os.path.dirname(STATE_FILE), "settings.json")
SERVICES = ("jellyfin", "transmission-daemon", "caddy")

WATCH_DIR = os.path.join(MEDIA_DIR, "watch")
FAILED_DIR = os.path.join(WATCH_DIR, "failed")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
MAX_BODY = 10 * 1024 * 1024
SESSION_SECONDS = 7 * 24 * 3600
MAGNET = re.compile(r"magnet:\?[^\s\"'<>]*xt=urn:bt(?:ih|mh):[^\s\"'<>]+", re.I)
HASH = re.compile(r"[0-9a-f]{40}")
CLIENT = 'MediaBrowser Client="Jellydrop", Device="Server", DeviceId="jellydrop", Version="1.0"'

# Setting -> (Transmission value, Transmission switch, type, minimum, maximum). None turns the limit off.
LIMITS = {
    "down_kbps": ("speed-limit-down", "speed-limit-down-enabled", int, 1, 10_000_000),
    "up_kbps": ("speed-limit-up", "speed-limit-up-enabled", int, 1, 10_000_000),
    "ratio": ("seedRatioLimit", "seedRatioLimited", float, 0, 1000),
    "idle_minutes": ("idle-seeding-limit", "idle-seeding-limit-enabled", int, 1, 60_000),
    "active_downloads": ("download-queue-size", "download-queue-enabled", int, 1, 100),
}

log = logging.getLogger("jellydrop")
activity: collections.deque = collections.deque(maxlen=200)
REPLIED = object()  # the handler has already sent its answer


class ActivityHandler(logging.Handler):
    """Keeps recent messages in memory for the web interface."""

    def emit(self, record):
        activity.append({"time": int(record.created), "level": record.levelname, "text": record.getMessage()})


class Rejected(Exception):
    """The input is bad; retrying will not help."""


class Unavailable(Exception):
    """A local service is not answering right now."""


# --- Transmission -----------------------------------------------------------

class Transmission:
    def __init__(self, url: str):
        self.url = url
        self.session = ""

    def call(self, method: str, **arguments):
        body = json.dumps({"method": method, "arguments": arguments}).encode()
        for _ in range(2):
            request = urllib.request.Request(
                self.url, body, {"Content-Type": "application/json", "X-Transmission-Session-Id": self.session}
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    reply = json.load(response)
                if reply.get("result") != "success":
                    raise Rejected(str(reply.get("result")))
                return reply.get("arguments", {})
            except urllib.error.HTTPError as exc:
                if exc.code != 409:  # 409 hands out a new session id
                    raise Unavailable(f"Transmission: HTTP {exc.code}") from exc
                self.session = exc.headers.get("X-Transmission-Session-Id", "")
            except (OSError, ValueError) as exc:
                raise Unavailable(f"Transmission: {exc}") from exc
        raise Unavailable("Transmission: no session")

    def torrents(self):
        fields = [
            "hashString", "name", "status", "percentDone", "metadataPercentComplete", "rateDownload", "rateUpload",
            "eta", "sizeWhenDone", "leftUntilDone", "errorString", "downloadDir", "files", "addedDate", "uploadRatio",
            "peersConnected", "isFinished",
        ]
        return self.call("torrent-get", fields=fields).get("torrents", [])


# --- Jellyfin ---------------------------------------------------------------

def jellyfin(method: str, path: str, body=None, token: str = ""):
    header = CLIENT + (f', Token="{token}"' if token else "")
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    request = urllib.request.Request(
        JELLYFIN_URL + path, data, {"Authorization": header, "Content-Type": "application/json"}, method=method
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def check_login(username: str, password: str) -> bool:
    """Only Jellyfin administrators may add or delete torrents."""
    try:
        reply = jellyfin("POST", "/Users/AuthenticateByName", {"Username": username, "Pw": password})
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):
            return False
        raise Unavailable(f"Jellyfin: HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise Unavailable(f"Jellyfin: {exc}") from exc
    try:
        jellyfin("POST", "/Sessions/Logout", token=reply["AccessToken"])
    except (OSError, ValueError):
        pass
    return bool(reply["User"]["Policy"]["IsAdministrator"])


# --- Core -------------------------------------------------------------------

class Jellydrop:
    def __init__(self):
        self.transmission = Transmission(TRANSMISSION_URL)
        self.lock = threading.RLock()
        self.sizes: dict[str, int] = {}
        self.notices: list[dict] = []
        self.low_space = False
        self.refresh_pending = False
        self.services: dict[str, str] = {}
        self.services_checked = 0.0
        self.state: dict[str, dict] = self.read(STATE_FILE)
        self.settings = {"min_free_gb": 2.0, "auto_remove": False, **self.read(SETTINGS_FILE)}

    @staticmethod
    def read(path: str) -> dict:
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            return {}

    @staticmethod
    def write(path: str, data: dict):
        with open(path + ".part", "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=1)
        os.replace(path + ".part", path)

    def save(self):
        self.write(STATE_FILE, self.state)

    def notice(self, text: str):
        log.warning("%s", text)
        self.notices = (self.notices + [{"time": int(time.time()), "text": text}])[-5:]

    def add(self, kind: str = "auto", magnet: str = "", torrent: bytes = b""):
        if kind not in library.KINDS:
            raise Rejected("unknown kind")
        if magnet:
            match = MAGNET.fullmatch(magnet.strip())
            if not match:
                raise Rejected("not a valid magnet link")
            arguments = {"filename": match.group(0)}
        else:
            if not torrent.startswith(b"d"):
                raise Rejected("not a valid torrent file")
            arguments = {"metainfo": base64.b64encode(torrent).decode()}
        with self.lock:
            reply = self.transmission.call("torrent-add", **arguments)
            added = reply.get("torrent-added")
            info = added or reply.get("torrent-duplicate")
            if not info:
                raise Rejected("Transmission did not accept the torrent")
            if added:
                self.state[info["hashString"]] = {"kind": kind, "status": "pending", "paths": []}
                self.save()
        log.info("%s: %s", "added" if added else "already present", info.get("name"))
        return {"name": info.get("name"), "duplicate": not added}

    def scan_watch_dir(self):
        seen = {}
        for entry in os.scandir(WATCH_DIR):
            ext = os.path.splitext(entry.name)[1].lower()
            if ext not in (".torrent", ".magnet", ".txt") or entry.name.startswith("."):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            seen[entry.path] = info.st_size
            # Wait until an upload has stopped growing.
            if self.sizes.get(entry.path) != info.st_size:
                continue
            try:
                if info.st_size > MAX_BODY:
                    raise Rejected("file is too large")
                with open(entry.path, "rb") as handle:
                    content = handle.read()
                if ext == ".torrent":
                    self.add(torrent=content)
                else:
                    magnets = MAGNET.findall(content.decode("utf-8", "replace"))
                    if not magnets:
                        raise Rejected("no magnet link found")
                    for magnet in magnets:
                        self.add(magnet=magnet)
                os.unlink(entry.path)
            except Unavailable:
                raise
            except (Rejected, OSError) as exc:
                self.notice(f"{entry.name}: {exc}")
                os.makedirs(FAILED_DIR, exist_ok=True)
                os.replace(entry.path, os.path.join(FAILED_DIR, entry.name))
            seen.pop(entry.path, None)
        self.sizes = seen

    def import_finished(self, torrents):
        for torrent in torrents:
            if torrent["metadataPercentComplete"] < 1 or torrent["leftUntilDone"] or not torrent["sizeWhenDone"]:
                continue
            if torrent["status"] in (1, 2):  # still verifying
                continue
            key = torrent["hashString"]
            with self.lock:
                entry = dict(self.state.get(key) or {"kind": "auto", "status": "pending", "paths": []})
            if entry["status"] != "pending":
                continue
            base = torrent["downloadDir"]
            files = [(f["name"], f["length"]) for f in torrent["files"] if f["bytesCompleted"] >= f["length"]]
            if not all(os.path.lexists(os.path.join(base, path)) for path, _ in files):
                continue  # still being moved out of incomplete/
            try:
                found, targets = library.plan(torrent["name"], files, entry["kind"])
                paths = library.place(base, MEDIA_DIR, targets)
                result = {"status": "imported" if paths else "other", "found": found, "paths": paths}
                self.refresh_pending = self.refresh_pending or bool(paths)
                log.info("finished: %s -> %s (%d files)", torrent["name"], found, len(paths))
            except (OSError, ValueError) as exc:
                result = {"status": "failed", "message": str(exc)}
                self.notice(f"{torrent['name']}: {exc}")
            with self.lock:
                self.state[key] = {**entry, **result}
                self.save()

    def guard_disk(self, torrents):
        """A full disk corrupts the Jellyfin database, so stop downloads before that happens."""
        self.low_space = shutil.disk_usage(MEDIA_DIR).free < self.settings["min_free_gb"] * 1024**3
        active = [t["hashString"] for t in torrents if t["status"] in (3, 4)]
        if self.low_space and active:
            self.transmission.call("torrent-stop", ids=active)
            self.notice("Low disk space: downloads were paused")

    def remove_finished(self, torrents):
        """Optionally drop torrents that reached their seeding limit; the library keeps the media."""
        if not self.settings["auto_remove"]:
            return
        for torrent in torrents:
            with self.lock:
                imported = (self.state.get(torrent["hashString"]) or {}).get("status") == "imported"
            if torrent["isFinished"] and torrent["status"] == 0 and imported:
                self.action(torrent["hashString"], {"action": "remove"})
                log.info("removed after seeding: %s", torrent["name"])

    def refresh_jellyfin(self):
        if self.refresh_pending:
            try:
                jellyfin("POST", "/Library/Refresh", token=JELLYFIN_API_KEY)
                self.refresh_pending = False
            except OSError as exc:  # includes HTTPError; retried on the next round
                log.warning("Jellyfin refresh failed: %s", exc)

    def run(self):
        while True:
            try:
                self.scan_watch_dir()
                torrents = self.transmission.torrents()
                self.guard_disk(torrents)
                self.import_finished(torrents)
                self.remove_finished(torrents)
                self.refresh_jellyfin()
            except Unavailable as exc:
                log.warning("%s", exc)
            except Exception:  # the loop must survive anything
                log.exception("unexpected error")
            time.sleep(3)

    def get_settings(self):
        session = self.transmission.call("session-get")
        limits = {name: session[value] if session[switch] else None for name, (value, switch, *_) in LIMITS.items()}
        return {**limits, **self.settings}

    def set_settings(self, body: dict):
        arguments, own = {}, {}
        for name, value in body.items():
            if name == "auto_remove" and isinstance(value, bool):
                own[name] = value
            elif name == "min_free_gb" and self.is_number(value, 1, 10_000):
                own[name] = float(value)
            elif name in LIMITS and value is None:
                arguments[LIMITS[name][1]] = False
            elif name in LIMITS and self.is_number(value, *LIMITS[name][3:]):
                key, switch, convert = LIMITS[name][:3]
                arguments.update({key: convert(value), switch: True})
            else:
                raise Rejected(f"invalid value for {name}")
        if arguments:
            self.transmission.call("session-set", **arguments)
        with self.lock:
            self.settings.update(own)
            self.write(SETTINGS_FILE, self.settings)
        log.info("settings changed")
        return self.get_settings()

    @staticmethod
    def is_number(value, low, high) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high

    def scan_library(self):
        self.refresh_pending = True
        log.info("library scan requested")

    def service_states(self) -> dict:
        if time.time() - self.services_checked > 10:
            self.services_checked = time.time()
            try:
                result = subprocess.run(["systemctl", "is-active", *SERVICES], capture_output=True, text=True, timeout=5)
                states = result.stdout.split()
            except (OSError, subprocess.TimeoutExpired):
                states = []
            self.services = dict(zip(SERVICES, states)) if len(states) == len(SERVICES) else {}
        return self.services

    def overview(self):
        torrents = []
        for t in self.transmission.torrents():
            with self.lock:
                entry = self.state.get(t["hashString"]) or {}
            torrents.append({
                "id": t["hashString"], "name": t["name"], "status": t["status"],
                "progress": t["percentDone"] if t["metadataPercentComplete"] >= 1 else 0,
                "metadata": t["metadataPercentComplete"] >= 1,
                "down": t["rateDownload"], "up": t["rateUpload"], "eta": t["eta"], "size": t["sizeWhenDone"],
                "peers": t["peersConnected"], "ratio": t["uploadRatio"], "error": t["errorString"],
                "added": t["addedDate"], "kind": entry.get("kind", "auto"), "found": entry.get("found"),
                "import": entry.get("status", "pending"), "paths": entry.get("paths", []),
                "message": entry.get("message", ""),
            })
        torrents.sort(key=lambda t: -t["added"])
        disk = shutil.disk_usage(MEDIA_DIR)
        return {
            "torrents": torrents, "free": disk.free, "total": disk.total, "low": self.low_space,
            "notices": self.notices, "watch": WATCH_DIR, "services": self.service_states(), "version": VERSION,
        }

    def action(self, key: str, body: dict):
        name = body.get("action")
        if name in ("start", "stop"):
            self.transmission.call(f"torrent-{name}", ids=[key])
        elif name == "kind":
            if body.get("kind") not in library.KINDS:
                raise Rejected("unknown kind")
            with self.lock:
                library.remove(MEDIA_DIR, (self.state.get(key) or {}).get("paths", []))
                self.state[key] = {"kind": body["kind"], "status": "pending", "paths": []}
                self.save()
            self.refresh_pending = True
        elif name == "remove":
            # The library keeps its own hard links unless the media is to be deleted too.
            with self.lock:
                entry = self.state.get(key) or {}
                keep = entry.get("status") in ("other", "failed") and not body.get("media")
                self.transmission.call("torrent-remove", ids=[key], **{"delete-local-data": not keep})
                if body.get("media"):
                    library.remove(MEDIA_DIR, entry.get("paths", []))
                    self.refresh_pending = True
                self.state.pop(key, None)
                self.save()
        else:
            raise Rejected("unknown action")


# --- Web --------------------------------------------------------------------

class Sessions:
    MAX_FAILURES, WINDOW = 8, 600

    def __init__(self):
        self.lock = threading.Lock()
        self.tokens: dict[str, float] = {}
        self.failures: dict[str, list[float]] = {}

    def create(self) -> str:
        now = time.time()
        with self.lock:
            self.tokens = {t: e for t, e in self.tokens.items() if e > now}
            token = secrets.token_urlsafe(32)
            self.tokens[token] = now + SESSION_SECONDS
        return token

    def valid(self, token: str) -> bool:
        with self.lock:
            return self.tokens.get(token, 0) > time.time()

    def drop(self, token: str):
        with self.lock:
            self.tokens.pop(token, None)

    def attempt(self, address: str) -> bool:
        """Count a login attempt; False once there were too many."""
        now = time.time()
        with self.lock:
            self.failures = {
                a: recent for a, times in self.failures.items()
                if (recent := [t for t in times if t > now - self.WINDOW])
            }
            times = self.failures.setdefault(address, [])
            if len(times) >= self.MAX_FAILURES:
                return False
            times.append(now)
            return True

    def forgive(self, address: str):
        with self.lock:
            self.failures.pop(address, None)


class Handler(BaseHTTPRequestHandler):
    server_version = "jellydrop"
    sys_version = ""
    timeout = 60
    core: Jellydrop
    sessions: Sessions

    def log_message(self, *args):
        pass

    def reply(self, code: int, body=None, content_type="application/json", headers=()):
        data = body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if content_type != "application/json" else "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def token(self) -> str:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            return cookie["jellydrop"].value if "jellydrop" in cookie else ""
        except Exception:
            return ""

    def cookie(self, value: str, age: int):
        return ("Set-Cookie", f"jellydrop={value}; Path={PREFIX}; Max-Age={age}; HttpOnly; Secure; SameSite=Strict")

    def route(self) -> tuple[str, dict]:
        url = urllib.parse.urlsplit(self.path)
        path = url.path[len(PREFIX):] if url.path.startswith(PREFIX + "/") else ""
        return path, dict(urllib.parse.parse_qsl(url.query))

    def do_GET(self):
        path, _ = self.route()
        if path in STATIC:
            name, content_type = STATIC[path]
            with open(os.path.join(STATIC_DIR, name), "rb") as handle:
                return self.reply(200, handle.read(), content_type)
        views = {
            "/api/torrents": self.core.overview,
            "/api/settings": self.core.get_settings,
            "/api/activity": lambda: list(activity),
        }
        if path not in views:
            return self.reply(404, {"error": "not found"})
        if not self.sessions.valid(self.token()):
            return self.reply(401, {"error": "login required"})
        self.guarded(views[path])

    do_HEAD = do_GET

    def do_POST(self):
        path, query = self.route()
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True
            return self.reply(413, {"error": "bad request size"})
        raw = self.rfile.read(length)
        # Browsers do not let other sites send this header, which rules out CSRF.
        if not self.headers.get("X-Jellydrop"):
            return self.reply(403, {"error": "missing header"})
        if path == "/api/login":
            return self.guarded(lambda: self.login(self.json_body(raw)))
        if not self.sessions.valid(self.token()):
            return self.reply(401, {"error": "login required"})
        if path == "/api/logout":
            self.sessions.drop(self.token())
            return self.reply(200, headers=[self.cookie("", 0)])
        if path == "/api/torrents":
            kind = query.get("kind", "auto")
            if self.headers.get("Content-Type") == "application/x-bittorrent":
                return self.guarded(lambda: self.core.add(kind, torrent=raw))
            return self.guarded(lambda: self.core.add(kind, magnet=str(self.json_body(raw).get("magnet") or "-")))
        if path == "/api/settings":
            return self.guarded(lambda: self.core.set_settings(self.json_body(raw)))
        if path == "/api/scan":
            return self.guarded(self.core.scan_library)
        if path == "/api/notices/clear":
            return self.guarded(self.core.notices.clear)
        key = path[len("/api/torrents/"):] if path.startswith("/api/torrents/") else ""
        if HASH.fullmatch(key):
            return self.guarded(lambda: self.core.action(key, self.json_body(raw)))
        self.reply(404, {"error": "not found"})

    @staticmethod
    def json_body(raw: bytes) -> dict:
        try:
            body = json.loads(raw)
        except ValueError as exc:
            raise Rejected("invalid JSON") from exc
        if not isinstance(body, dict):
            raise Rejected("invalid JSON")
        return body

    def login(self, body: dict):
        # Caddy overwrites this header, so it cannot be forged from outside.
        address = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip() or self.client_address[0]
        if not self.sessions.attempt(address):
            self.reply(429, {"error": "too many attempts"})
            return REPLIED
        if not check_login(str(body.get("username", "")), str(body.get("password", ""))):
            log.warning("failed login from %s", address)
            self.reply(401, {"error": "wrong username or password"})
            return REPLIED
        self.sessions.forgive(address)
        self.reply(200, headers=[self.cookie(self.sessions.create(), SESSION_SECONDS)])
        return REPLIED

    def guarded(self, function):
        try:
            result = function()
            if result is not REPLIED:
                self.reply(200, result)
        except Rejected as exc:
            self.reply(400, {"error": str(exc)})
        except Unavailable as exc:
            log.warning("%s", exc)
            self.reply(503, {"error": str(exc)})


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    log.addHandler(ActivityHandler())
    os.umask(0o002)
    core = Jellydrop()
    Handler.core, Handler.sessions = core, Sessions()
    threading.Thread(target=core.run, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    log.info("watching %s, web interface on 127.0.0.1:%d%s/", WATCH_DIR, PORT, PREFIX)
    server.serve_forever()


if __name__ == "__main__":
    main()
