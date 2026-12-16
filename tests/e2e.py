#!/usr/bin/env python3
"""End-to-end check on an installed server. Run as root: python3 tests/e2e.py

Creates two tiny videos, downloads them as torrents from a local web seed and removes them again.
"""
import hashlib
import http.cookiejar
import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

SEED_PORT = 18099
conf = dict(line.strip().split("=", 1) for line in open("/etc/jellydrop/install.conf") if "=" in line)
conf = {key: value.strip('"') for key, value in conf.items()}
MEDIA = conf["MEDIA_DIR"]
HOST = conf["DOMAIN"] or conf["IP"]
USER, PASSWORD = open("/etc/jellydrop/credentials").read().split("\n")[:2]
TAG = str(int(time.time()))

# Many servers cannot reach their own public address, so connect locally.
resolve = socket.getaddrinfo
socket.getaddrinfo = lambda host, *args, **kw: resolve("127.0.0.1" if host == HOST else host, *args, **kw)

# The certificate is checked separately by the installer; the CI uses a self-signed one.
context = ssl.create_default_context()
context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), urllib.request.HTTPCookieProcessor(jar))


def request(path, body=None, headers=None, raw=False):
    data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
    headers = {"Content-Type": "application/json", "X-Jellydrop": "1", **(headers or {})}
    try:
        with opener.open(urllib.request.Request(f"https://{HOST}{path}", data, headers), timeout=30) as response:
            content = response.read()
            return response.status, content if raw else json.loads(content or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def check(label, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + label + ("" if ok else f"  {detail}"), flush=True)
    if not ok:
        sys.exit(1)


def wait(label, probe, seconds=120):
    deadline = time.time() + seconds
    value = None
    while time.time() < deadline:
        value = probe()
        if value:
            return check(label, True)
        time.sleep(2)
    check(label, False, f"timed out: {request('/torrents/api/torrents')}")


def bencode(value):
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    return b"d" + b"".join(bencode(k) + bencode(value[k]) for k in sorted(value)) + b"e"


def make_torrent(folder, name):
    path = os.path.join(folder, name)
    subprocess.run(
        ["/usr/lib/jellyfin-ffmpeg/ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=5:s=320x240:r=10",
         "-metadata", f"comment={TAG}", "-c:v", "libx264", "-pix_fmt", "yuv420p", path], check=True)
    content = open(path, "rb").read()
    size = 16384
    pieces = b"".join(hashlib.sha1(content[i:i + size]).digest() for i in range(0, len(content), size))
    info = {"name": name, "length": len(content), "piece length": size, "pieces": pieces, "private": 1}
    return bencode({"info": info, "url-list": f"http://127.0.0.1:{SEED_PORT}/{name}"})


def torrents():
    return {t["name"]: t for t in (request("/torrents/api/torrents")[1] or {"torrents": []})["torrents"]}


def main():
    movie, show = f"E2E.Film.{TAG}.2020.1080p.WEB.mp4", f"E2E.Show.{TAG}.S01E02.720p.mp4"

    listening = subprocess.run(["ss", "-Hltn"], capture_output=True, text=True, check=True).stdout
    exposed = [line for line in listening.splitlines()
               if any(f":{port} " in line and f"127.0.0.1:{port} " not in line for port in (8096, 8097, 9091))]
    check("internal services are only reachable locally", not exposed, exposed)
    check("Jellyfin answers over HTTPS", request("/health", raw=True) == (200, b"Healthy"))
    check("web interface is served", request("/torrents/", raw=True)[0] == 200)
    check("API needs a login", request("/torrents/api/torrents")[0] == 401)
    check("wrong password is refused", request("/torrents/api/login", {"username": USER, "password": "x"})[0] == 401)
    check("login works", request("/torrents/api/login", {"username": USER, "password": PASSWORD})[0] == 200)
    check("requests without the CSRF header are refused",
          request("/torrents/api/torrents", {"magnet": "x"}, {"X-Jellydrop": ""})[0] == 403)
    check("plain URLs are refused", request("/torrents/api/torrents", {"magnet": "http://127.0.0.1/a"})[0] == 400)

    overview = request("/torrents/api/torrents")[1]
    check("services are reported as active", set(overview["services"].values()) == {"active"}, overview["services"])
    before = request("/torrents/api/settings")[1]
    changed = {"down_kbps": 50000, "ratio": 2.5, "idle_minutes": None, "min_free_gb": 3, "auto_remove": True}
    after = request("/torrents/api/settings", changed)[1]
    check("settings can be changed", after == {**before, **changed}, after)
    check("settings can be restored", request("/torrents/api/settings", before)[1] == before)
    check("bad settings are refused", request("/torrents/api/settings", {"ratio": "x"})[0] == 400)
    check("library scan can be started", request("/torrents/api/scan", {})[0] == 200)
    check("activity is shown", len(request("/torrents/api/activity")[1]) > 0)

    reply = opener.open(urllib.request.Request(
        f"https://{HOST}/Users/AuthenticateByName", json.dumps({"Username": USER, "Pw": PASSWORD}).encode(),
        {"Content-Type": "application/json",
         "Authorization": 'MediaBrowser Client="e2e", Device="e2e", DeviceId="e2e", Version="1"'}))
    token = {"Authorization": f'MediaBrowser Token="{json.load(reply)["AccessToken"]}"'}
    folders = request("/Library/VirtualFolders", headers=token)[1]
    check("libraries exist", {f["CollectionType"] for f in folders} == {"movies", "tvshows"}, folders)

    with tempfile.TemporaryDirectory() as folder:
        os.chmod(folder, 0o755)
        torrent_movie, torrent_show = make_torrent(folder, movie), make_torrent(folder, show)
        seed = subprocess.Popen(["caddy", "file-server", "--root", folder, "--listen", f"127.0.0.1:{SEED_PORT}"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with open(f"{MEDIA}/watch/{TAG}.torrent", "wb") as handle:
                handle.write(torrent_movie)
            with open(f"{MEDIA}/watch/{TAG}-bad.torrent", "wb") as handle:
                handle.write(b"not a torrent")
            check("torrent upload is accepted", request(
                "/torrents/api/torrents?kind=auto", torrent_show, {"Content-Type": "application/x-bittorrent"})[0] == 200)
            for name, kind in ((movie, "movie"), (show, "show")):
                wait(f"{kind} is downloaded and imported", lambda: torrents().get(name, {}).get("import") == "imported")
                check(f"{kind} is recognised", torrents()[name]["found"] == kind, torrents()[name])
        finally:
            seed.terminate()

    bad = f"{MEDIA}/watch/failed/{TAG}-bad.torrent"
    check("broken file was moved to failed/", os.path.exists(bad))
    os.unlink(bad)
    check("watch folder is empty again", not os.path.exists(f"{MEDIA}/watch/{TAG}.torrent"))

    def in_jellyfin(kind, count):
        items = request(f"/Items?Recursive=true&IncludeItemTypes={kind}&Fields=Path", headers=token)[1]["Items"]
        return len([i for i in items if TAG in i.get("Path", "")]) == count

    wait("movie shows up in Jellyfin", lambda: in_jellyfin("Movie", 1))
    wait("episode shows up in Jellyfin", lambda: in_jellyfin("Episode", 1))

    for name in (movie, show):
        item = torrents()[name]
        check("torrent and media can be deleted",
              request(f"/torrents/api/torrents/{item['id']}", {"action": "remove", "media": True})[0] == 200)
        check("files are gone", not any(os.path.exists(f"{MEDIA}/{p}") for p in item["paths"] + [f"downloads/{name}"]))
    wait("movie is gone from Jellyfin", lambda: in_jellyfin("Movie", 0))
    request("/Sessions/Logout", b"", token)
    print("all checks passed")


main()
