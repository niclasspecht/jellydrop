<div align="center">

<img src="app/static/icon.svg" alt="" width="88">

# Jellydrop

**Drag and drop torrents into your own Jellyfin.**<br>
One command turns a fresh Debian or Ubuntu server into a media server with HTTPS, even without a domain.

[![CI](https://github.com/niclasspecht/jellydrop/actions/workflows/ci.yml/badge.svg)](https://github.com/niclasspecht/jellydrop/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-5fd0c5)](LICENSE)
[![Last commit](https://img.shields.io/github/last-commit/niclasspecht/jellydrop?color=5fd0c5)](https://github.com/niclasspecht/jellydrop/commits/main)
[![Stars](https://img.shields.io/github/stars/niclasspecht/jellydrop?style=flat&color=5fd0c5)](https://github.com/niclasspecht/jellydrop/stargazers)<br>
![Debian 12 | 13](https://img.shields.io/badge/Debian-12%20%7C%2013-A81D33?logo=debian&logoColor=white)
![Ubuntu 22.04 | 24.04 | 26.04](https://img.shields.io/badge/Ubuntu-22.04%20%7C%2024.04%20%7C%2026.04-E95420?logo=ubuntu&logoColor=white)
![Jellyfin](https://img.shields.io/badge/Jellyfin-included-00A4DC?logo=jellyfin&logoColor=white)
![Let's Encrypt](https://img.shields.io/badge/HTTPS-Let's%20Encrypt-003A70?logo=letsencrypt&logoColor=white)

[Quick start](#quick-start) · [Features](#features) · [Web interface](#web-interface) · [Options](#installer-options) · [FAQ](#faq)

<img src="docs/torrents.png" alt="The Jellydrop web interface with a running download and finished titles" width="760">

</div>

## Why

Renting a VPS for a weekend, a trip or a movie night should not mean an evening of setup. Jellydrop installs Jellyfin, a torrent client and a web server, connects them and creates the accounts. You drop a torrent, and the finished movie or show appears in Jellyfin. When you are done, one command removes everything, or you just delete the server.

It works on permanent servers too. It is simply built for the quick and temporary ones.

## Quick start

You need a **fresh** server with root access, running Debian 12 or 13 or Ubuntu 22.04, 24.04 or 26.04 (amd64 or arm64). Ports 80 and 443 must be reachable from the internet.

Run this as root:

```bash
apt-get update && apt-get install -y curl
curl -fsSL https://raw.githubusercontent.com/niclasspecht/jellydrop/main/install.sh | bash
```

After a few minutes the installer prints everything you need:

```text
  Jellyfin:      https://203.0.113.10/
  Torrents:      https://203.0.113.10/torrents/
  User:          admin
  Password:      (generated for you)
  Drop folder:   /srv/media/watch
```

If you have a domain, point it to the server first and pass it along:

```bash
curl -fsSL https://raw.githubusercontent.com/niclasspecht/jellydrop/main/install.sh | bash -s -- --domain media.example.org
```

<details>
<summary>Prefer to read the code before running it?</summary>

```bash
git clone https://github.com/niclasspecht/jellydrop.git
cd jellydrop
less install.sh
sudo ./install.sh
```

</details>

## Features

- **Drag and drop:** drop one or many `.torrent` files anywhere on the page, or paste magnet links.
- **Drop folder:** files copied to a folder on the server start on their own, so SFTP clients and scripts work too.
- **Automatic import:** movies, shows, seasons, extras and subtitles are recognised, renamed and added to Jellyfin.
- **Jellyfin, ready to use:** administrator account, libraries and reverse proxy are configured. No setup wizard.
- **HTTPS without a domain:** a trusted Let's Encrypt certificate for the bare IP address, renewed automatically.
- **One login:** the web interface uses your Jellyfin administrator account.
- **No double disk usage:** imports are hard links, so a torrent can keep seeding while you watch.
- **Safe on small disks:** downloads pause before the disk is full.
- **Clean exit:** one command removes everything again.

## Web interface

Open `https://YOUR-SERVER/torrents/` and sign in with your Jellyfin administrator account. Everyday tasks do not need a terminal:

| Area | What you can do |
| --- | --- |
| Add | Drop or choose `.torrent` files, paste several magnet links at once, set the type if you want to |
| Torrents | See progress, speed, peers and remaining time; pause, resume, remove or delete with media |
| Type | Correct a title that was detected wrongly (movie, TV show, not for Jellyfin); it is sorted again right away |
| Settings | Speed limits, parallel downloads, seeding limits, free space reserve, automatic removal after seeding |
| Status and activity | State of all services, recent events, start a Jellyfin library scan |
| Magnet links | Register Jellydrop in your browser so that clicking a magnet link opens it |

<div align="center">
<img src="docs/settings.png" alt="Settings, service status and recent activity" width="640">
</div>

Users, passwords, languages and playback are managed in Jellyfin itself.

## Drop folder

Copy files to `/srv/media/watch` with any SFTP client (WinSCP, FileZilla, Cyberduck) or with `scp`:

```bash
scp movie.torrent root@YOUR-SERVER:/srv/media/watch/
```

| File | What happens |
| --- | --- |
| `.torrent` | The download starts and the file is removed from the folder |
| `.magnet`, `.txt` | Every magnet link in the file is started |
| Unreadable files | They are moved to `watch/failed` and reported in the web interface |

## How it works

```mermaid
flowchart LR
    A[Web interface] --> J[Jellydrop]
    B[Drop folder] --> J
    J --> T[Transmission]
    T -->|finished| J
    J -->|sort and hard link| L[Movies and shows]
    L --> F[Jellyfin]
    C[Caddy with HTTPS] --> F
    C --> A
```

| Folder | Content |
| --- | --- |
| `/srv/media/watch` | Drop folder |
| `/srv/media/movies`, `/srv/media/shows` | Jellyfin libraries |
| `/srv/media/downloads` | Finished downloads, including files that are not for Jellyfin |
| `/srv/media/incomplete` | Running downloads |

## Installer options

| Option | Meaning | Default |
| --- | --- | --- |
| `--domain NAME` | Use a domain; its DNS record must point to the server | none |
| `--ip ADDRESS` | Public IPv4 address | detected |
| `--email ADDRESS` | Contact address for Let's Encrypt | none |
| `--tls internal` | Self-signed certificate, for example in a home network | Let's Encrypt |
| `--admin-user NAME` | Name of the Jellyfin administrator | `admin` |
| `--lang CODE` | Language of Jellyfin and its metadata, such as `en` or `de` | `en` |
| `--country CODE` | Country for metadata, such as `US` or `DE` | `US` |
| `--media-dir PATH` | Where media is stored; fixed after the installation | `/srv/media` |
| `--replace-caddyfile` | Overwrite an existing Caddy configuration and keep a backup | off |

**Update** or change the domain by running the installer again. Settings, accounts and media are kept.

## Command line

Optional, if you are on the server anyway:

```bash
jellydrop info              # addresses and login
jellydrop status            # services and disk space
jellydrop logs              # recent log messages
jellydrop add 'magnet:?…'   # add a magnet link or a .torrent file
jellydrop uninstall         # remove Jellydrop, keep Jellyfin and all media
jellydrop uninstall --purge # remove everything, including all media
```

## Security

- Only Caddy (ports 80 and 443) and the BitTorrent port (51413) are reachable from outside, plus your own SSH. Jellyfin, Transmission and the web interface listen on localhost.
- Jellyfin is never reachable before its administrator account exists.
- The web interface accepts Jellyfin administrators only and limits failed logins. Its service runs without root rights and can write to the media folder and its own state only.
- The generated password is stored in `/etc/jellydrop/credentials`, readable by root only.

Found a security problem? Please [report it privately](https://github.com/niclasspecht/jellydrop/security/advisories/new).

## FAQ

<details>
<summary>The browser warns about the certificate</summary>

Let's Encrypt could not verify the server, so a self-signed certificate is used for now. Usually port 80 is blocked by a firewall at your hosting provider. Open it and run the installer again to get a trusted certificate right away. Without that, Caddy tries again by itself after about eight hours. `journalctl -u caddy` shows the reason.

</details>

<details>
<summary>How can an IP address have a trusted certificate?</summary>

Let's Encrypt issues them since January 2026 with a lifetime of about six days. Caddy renews them in time, so there is nothing to do.

</details>

<details>
<summary>A title ended up in the wrong place</summary>

Change its type in the web interface. The wrong entry is removed and the files are sorted again. If only the artwork or description is wrong, use "Identify" in Jellyfin.

</details>

<details>
<summary>Downloads stay at "Fetching torrent information"</summary>

The magnet link has no reachable peers right now. Try a `.torrent` file or a link with more seeders. If your provider has a firewall, open port 51413 (TCP and UDP) for better connections.

</details>

<details>
<summary>Can I use it next to an existing Jellyfin or web server?</summary>

No. The installer stops if Jellyfin, Transmission or another web server is already there, so it does not break anything.

</details>

<details>
<summary>What is not supported?</summary>

RAR archives are not unpacked, only IPv4 works without a domain, and plain Docker containers without systemd cannot run the installer.

</details>

## Contributing

Bug reports and pull requests are welcome. The service uses only the Python standard library and lives in `app/`.

```bash
python3 tests/test_library.py   # naming rules, runs anywhere
sudo python3 tests/e2e.py       # from torrent to Jellyfin, on an installed test server
```

Every push installs Jellydrop on all supported releases and runs the end-to-end test there.

## Legal

Jellydrop is a tool for content that you are allowed to download and share, such as public domain and Creative Commons works. You are responsible for how you use it.

Released under the [MIT License](LICENSE). Built on [Jellyfin](https://jellyfin.org), [Transmission](https://transmissionbt.com) and [Caddy](https://caddyserver.com), but not affiliated with these projects.
