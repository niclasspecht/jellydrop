#!/usr/bin/env python3
"""Completes the Jellyfin first-run wizard and prints an API key for Jellydrop.

Reads ADMIN_USER, ADMIN_PASSWORD, LANGUAGE, COUNTRY and MEDIA_DIR from the environment.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("JELLYFIN_URL", "http://127.0.0.1:8096")
CLIENT = 'MediaBrowser Client="Jellydrop Setup", Device="Server", DeviceId="jellydrop-setup", Version="1.0"'
APP = "Jellydrop"


def call(method: str, path: str, body=None, token: str = ""):
    header = CLIENT + (f', Token="{token}"' if token else "")
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    request = urllib.request.Request(
        URL + path, data, {"Authorization": header, "Content-Type": "application/json"}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300].decode("utf-8", "replace")
        sys.exit(f"Jellyfin: {method} {path} -> HTTP {exc.code} {detail}")
    return json.loads(raw) if raw else None


def wait_until_ready(seconds: int = 240) -> dict:
    """Return the public system info once the server has really finished starting."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(URL + "/health", timeout=5) as response:
                healthy = response.read().strip() == b"Healthy"
            if healthy:
                with urllib.request.urlopen(URL + "/System/Info/Public", timeout=5) as response:
                    return json.load(response)
        except (OSError, ValueError):
            pass
        time.sleep(2)
    sys.exit("Jellyfin did not start in time, see: journalctl -u jellyfin")


def main():
    user, password = os.environ["ADMIN_USER"], os.environ["ADMIN_PASSWORD"]
    language, media = os.environ["LANGUAGE"], os.environ["MEDIA_DIR"]

    if not wait_until_ready().get("StartupWizardCompleted"):
        call("POST", "/Startup/Configuration", {
            "ServerName": os.environ.get("SERVER_NAME", "Jellydrop"),
            "UICulture": {"en": "en-US"}.get(language, language),
            "MetadataCountryCode": os.environ["COUNTRY"],
            "PreferredMetadataLanguage": language,
        })
        call("GET", "/Startup/User")  # creates the first user
        call("POST", "/Startup/User", {"Name": user, "Password": password})
        existing = {folder["Name"] for folder in call("GET", "/Library/VirtualFolders") or []}
        names = ("Filme", "Serien") if language == "de" else ("Movies", "Shows")
        for name, kind, folder in ((names[0], "movies", "movies"), (names[1], "tvshows", "shows")):
            if name not in existing:
                query = urllib.parse.urlencode({"name": name, "collectionType": kind, "refreshLibrary": "false"})
                call("POST", f"/Library/VirtualFolders?{query}", {"LibraryOptions": {
                    "EnableRealtimeMonitor": True,
                    "PathInfos": [{"Path": os.path.join(media, folder)}],
                    "PreferredMetadataLanguage": language,
                    "MetadataCountryCode": os.environ["COUNTRY"],
                }})
        call("POST", "/Startup/RemoteAccess", {"EnableRemoteAccess": True})
        call("POST", "/Startup/Complete")

    token = call("POST", "/Users/AuthenticateByName", {"Username": user, "Pw": password})["AccessToken"]

    def key():
        items = call("GET", "/Auth/Keys", token=token)["Items"]
        return next((item["AccessToken"] for item in items if item.get("AppName") == APP), None)

    if not key():
        call("POST", f"/Auth/Keys?app={APP}", token=token)
    print(key())
    call("POST", "/Sessions/Logout", token=token)


if __name__ == "__main__":
    main()
