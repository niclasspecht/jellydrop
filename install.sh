#!/usr/bin/env bash
# Jellydrop: Jellyfin + HTTPS + torrent drop folder for Debian-based servers.
# Safe to run again: it updates the software and keeps settings and media.
set -Eeuo pipefail

REPO="${JELLYDROP_REPO:-niclasspecht/jellydrop}"
REF="${JELLYDROP_REF:-refs/heads/main}"

CONF_DIR=/etc/jellydrop
CONF="$CONF_DIR/install.conf"
CREDENTIALS="$CONF_DIR/credentials"
APP_DIR=/opt/jellydrop
LOG=/var/log/jellydrop-install.log
PEER_PORT=51413

usage() {
  cat <<'EOF'
Usage: sudo ./install.sh [options]

  --domain NAME       use this domain (its DNS record must point to this server)
  --ip ADDRESS        public IPv4 address (default: detected)
  --email ADDRESS     contact address for the certificate authority (optional)
  --tls auto|internal auto: Let's Encrypt, internal: self-signed (default: auto)
  --admin-user NAME   Jellyfin administrator (default: admin)
  --lang CODE         language for interface and metadata, e.g. de or en (default: en)
  --country CODE      country for metadata, e.g. DE or US (default: US)
  --media-dir PATH    where media is stored (default: /srv/media)
  --replace-caddyfile overwrite an existing Caddy configuration (a backup is kept)
  -h, --help          show this help

Without options the server is set up on its IP address.
EOF
}

say()  { printf '\n\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }
quiet() {
  if ! "$@" >>"$LOG" 2>&1; then
    tail -n 25 "$LOG" >&2
    die "command failed: $* (full log: $LOG)"
  fi
}

read_options() {
  # Values from an earlier run are the defaults.
  DOMAIN="" IP="" EMAIL="" TLS=auto ADMIN_USER=admin LANGUAGE=en COUNTRY=US MEDIA_DIR=/srv/media
  REPLACE_CADDYFILE=0
  # shellcheck disable=SC1090
  if [[ -f "$CONF" ]]; then . "$CONF"; fi
  local installed_media="" option
  if [[ -f "$CONF" ]]; then installed_media="$MEDIA_DIR"; fi

  while (($#)); do
    option="$1"
    case "$option" in
      -h|--help) usage; exit 0 ;;
      --replace-caddyfile) REPLACE_CADDYFILE=1; shift; continue ;;
      --domain|--ip|--email|--tls|--admin-user|--lang|--country|--media-dir) ;;
      *) usage >&2; die "unknown option: $option" ;;
    esac
    (($# >= 2)) || die "$option needs a value"
    case "$option" in
      --domain) DOMAIN="$2" ;;
      --ip) IP="$2"; DOMAIN="" ;;
      --email) EMAIL="$2" ;;
      --tls) TLS="$2" ;;
      --admin-user) ADMIN_USER="$2" ;;
      --lang) LANGUAGE="$2" ;;
      --country) COUNTRY="$2" ;;
      --media-dir) MEDIA_DIR="$2" ;;
    esac
    shift 2
  done

  # These values end up in configuration files, so only allow harmless characters.
  [[ -z "$DOMAIN" || "$DOMAIN" =~ ^([A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]([A-Za-z0-9-]*[A-Za-z0-9])$ ]] || die "invalid domain: $DOMAIN"
  [[ -z "$IP" || "$IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "invalid IPv4 address: $IP"
  [[ -z "$EMAIL" || "$EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]] || die "invalid e-mail address: $EMAIL"
  [[ "$TLS" == auto || "$TLS" == internal ]] || die "--tls must be auto or internal"
  [[ "$ADMIN_USER" =~ ^[A-Za-z0-9._-]+$ ]] || die "invalid user name: $ADMIN_USER"
  [[ "$LANGUAGE" =~ ^[a-z]{2}$ ]] || die "invalid language: $LANGUAGE"
  [[ "$COUNTRY" =~ ^[A-Z]{2}$ ]] || die "invalid country: $COUNTRY"
  [[ "$MEDIA_DIR" =~ ^/[A-Za-z0-9._/-]+$ && "$MEDIA_DIR" != *..* ]] || die "invalid media path: $MEDIA_DIR"
  [[ ! "$MEDIA_DIR" =~ ^/(home|root|tmp|run|proc|sys|dev|etc|usr|boot)(/|$) ]] || die "choose a media path outside of system and home folders, e.g. /srv/media"
  [[ -z "$installed_media" || "$installed_media" == "$MEDIA_DIR" ]] || die "the media path cannot be changed after the installation (currently $installed_media)"
}

check_system() {
  if [[ ! -r /etc/os-release ]] || ! command -v apt-get >/dev/null; then die "this needs a Debian-based system with apt"; fi
  [[ -d /run/systemd/system ]] || die "this needs a system running systemd (plain containers do not work)"

  local value
  os() { (. /etc/os-release; printf '%s' "${!1:-}"); }
  if value="$(os DEBIAN_CODENAME)"; [[ -n "$value" && "$(os ID)" != ubuntu ]]; then
    OS=debian RELEASE="$value"
  elif value="$(os UBUNTU_CODENAME)"; [[ -n "$value" ]]; then
    OS=ubuntu RELEASE="$value"
  else
    OS=debian RELEASE="$(os VERSION_CODENAME)"
  fi
  ARCH="$(dpkg --print-architecture)"
  [[ "$ARCH" == amd64 || "$ARCH" == arm64 ]] || die "Jellyfin has no packages for $ARCH"
  case "$RELEASE" in
    bookworm|trixie|jammy|noble|resolute) ;;
    *) warn "release '$RELEASE' is untested, trying anyway" ;;
  esac

  local free
  free="$(df --output=avail -BG / | tail -n 1 | tr -dc 0-9)"
  ((free >= 4)) || die "at least 4 GB of free disk space is needed, found ${free} GB"
}

wait_for_apt() {
  # Fresh servers often run unattended upgrades right after booting.
  local i
  for ((i = 0; i < 60; i++)); do
    if ! fuser /var/lib/dpkg/lock-frontend /var/lib/apt/lists/lock >/dev/null 2>&1; then return; fi
    ((i)) || echo "Waiting for another package installation to finish..."
    sleep 5
  done
  die "another process keeps the package manager locked"
}

apt_install() { quiet apt-get install -y -o Acquire::Retries=3 -o Dpkg::Options::=--force-confold "$@"; }

check_ports() {
  local port owner
  for port in 80 443; do
    owner="$(ss -Hltnp "sport = :$port" | sed -n 's/.*users:(("\([^"]*\)".*/\1/p' | head -n 1)"
    [[ -z "$owner" || "$owner" == caddy ]] || die "port $port is already used by $owner. Stop it first; Jellydrop needs ports 80 and 443."
  done
}

check_caddyfile() {
  if [[ -f /etc/caddy/Caddyfile && $REPLACE_CADDYFILE == 0 ]] && ! grep -q '^# Managed by Jellydrop' /etc/caddy/Caddyfile; then
    die "Caddy is already configured on this server. Use --replace-caddyfile to overwrite it (a backup is kept)."
  fi
}

check_existing() {
  if [[ -f "$CONF" ]]; then return; fi
  local package
  for package in jellyfin-server transmission-daemon; do
    if dpkg -s "$package" >/dev/null 2>&1; then
      die "$package is already installed. Jellydrop would change its settings and is meant for servers without it."
    fi
  done
}

detect_address() {
  if [[ -n "$DOMAIN" ]]; then HOST="$DOMAIN"; return; fi
  if [[ -z "$IP" ]]; then
    IP="$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')"
    if [[ -z "$IP" || "$IP" =~ ^(10|127)\.|^192\.168\.|^169\.254\.|^172\.(1[6-9]|2[0-9]|3[01])\.|^100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\. ]]; then
      # Behind NAT: ask an outside service for the public address.
      IP="$(curl -4fsS --max-time 10 https://api.ipify.org || true)"
    fi
    [[ "$IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "could not detect the public IPv4 address, please pass --ip"
  fi
  HOST="$IP"
}

add_repositories() {
  install -d -m 755 /etc/apt/keyrings
  local temp
  temp="$(mktemp)"
  curl -fsSL --retry 3 https://repo.jellyfin.org/jellyfin_team.gpg.key -o "$temp"
  gpg --dearmor --yes -o /etc/apt/keyrings/jellyfin.gpg "$temp" 2>>"$LOG"
  curl -fsSL --retry 3 https://dl.cloudsmith.io/public/caddy/stable/gpg.key -o "$temp"
  gpg --dearmor --yes -o /etc/apt/keyrings/caddy-stable.gpg "$temp" 2>>"$LOG"
  rm -f "$temp"
  chmod 644 /etc/apt/keyrings/{jellyfin,caddy-stable}.gpg
  echo "deb [arch=$ARCH signed-by=/etc/apt/keyrings/jellyfin.gpg] https://repo.jellyfin.org/$OS $RELEASE main" \
    >/etc/apt/sources.list.d/jellyfin.list
  echo "deb [signed-by=/etc/apt/keyrings/caddy-stable.gpg] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main" \
    >/etc/apt/sources.list.d/caddy-stable.list
  # ffmpeg and transmission dependencies live in universe on Ubuntu.
  if [[ "$OS" == ubuntu ]] && command -v add-apt-repository >/dev/null; then quiet add-apt-repository -y universe; fi
  quiet apt-get -o Acquire::Retries=3 update
}

prepare_jellyfin() {
  # Until the wizard is done anyone could claim the server, so Jellyfin only ever listens on localhost.
  if [[ ! -f /etc/jellyfin/network.xml ]]; then
    install -d -m 755 /etc/jellyfin
    cat >/etc/jellyfin/network.xml <<'EOF'
<?xml version="1.0" encoding="utf-8"?>
<NetworkConfiguration xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <AutoDiscovery>false</AutoDiscovery>
  <EnableUPnP>false</EnableUPnP>
  <EnableIPv4>true</EnableIPv4>
  <EnableIPv6>false</EnableIPv6>
  <EnableRemoteAccess>true</EnableRemoteAccess>
  <LocalNetworkAddresses>
    <string>127.0.0.1</string>
  </LocalNetworkAddresses>
  <KnownProxies>
    <string>127.0.0.1</string>
  </KnownProxies>
</NetworkConfiguration>
EOF
  fi
}

create_folders() {
  getent group media >/dev/null || groupadd --system media
  id jellydrop >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin jellydrop
  local user
  for user in jellydrop jellyfin debian-transmission; do usermod -aG media "$user"; done
  install -d -m 755 "$MEDIA_DIR"
  # The set-group-id bit keeps everything in these folders in the media group.
  install -d -o jellydrop -g media -m 2775 "$MEDIA_DIR"/{watch,watch/failed,movies,shows}
  install -d -o debian-transmission -g media -m 2775 "$MEDIA_DIR"/{downloads,incomplete}
  # Jellyfin skips empty library folders, so the last deleted movie would stay listed forever.
  local folder
  for folder in movies shows; do
    echo "Keep this file: Jellyfin does not notice deleted media in an empty folder." >"$MEDIA_DIR/$folder/README.txt"
  done
}

configure_transmission() {
  systemctl stop transmission-daemon
  MEDIA_DIR="$MEDIA_DIR" PEER_PORT="$PEER_PORT" python3 - <<'EOF'
import json, os
path = "/etc/transmission-daemon/settings.json"
with open(path, encoding="utf-8") as handle:
    settings = json.load(handle)
media = os.environ["MEDIA_DIR"]
first_run = not os.path.exists("/etc/jellydrop/jellydrop.env")
wanted = {
    "download-dir": media + "/downloads", "incomplete-dir": media + "/incomplete", "incomplete-dir-enabled": True,
    "umask": 2, "rpc-enabled": True, "rpc-bind-address": "127.0.0.1", "rpc-port": 9091,
    "rpc-authentication-required": False, "rpc-whitelist": "127.0.0.1", "rpc-whitelist-enabled": True,
    "peer-port": int(os.environ["PEER_PORT"]), "port-forwarding-enabled": False, "encryption": 1,
    "watch-dir-enabled": False,
}
if first_run:  # later on these belong to the settings in the web interface
    wanted.update({
        "ratio-limit": 1, "ratio-limit-enabled": True, "idle-seeding-limit": 60, "idle-seeding-limit-enabled": True,
    })
# Newer releases may write some names with underscores; drop those so that only one spelling remains.
for key in wanted:
    settings.pop(key.replace("-", "_"), None) if "-" in key else None
settings.update(wanted)
with open(path, "r+", encoding="utf-8") as handle:
    json.dump(settings, handle, indent=4, sort_keys=True)
    handle.truncate()
EOF
  install -d /etc/systemd/system/transmission-daemon.service.d
  cat >/etc/systemd/system/transmission-daemon.service.d/jellydrop.conf <<EOF
[Service]
UMask=0002
ReadWritePaths=$MEDIA_DIR
EOF
  # Some Ubuntu releases confine Transmission to a few folders.
  local profile
  for profile in /etc/apparmor.d/transmission /etc/apparmor.d/usr.bin.transmission-daemon; do
    if [[ -f "$profile" ]] && command -v apparmor_parser >/dev/null; then
      install -d /etc/apparmor.d/local
      local extra="/etc/apparmor.d/local/${profile##*/}"
      touch "$extra"
      sed -i '/# jellydrop$/d' "$extra"
      printf '%s\n' "$MEDIA_DIR/ r, # jellydrop" "$MEDIA_DIR/** rwkl, # jellydrop" >>"$extra"
      apparmor_parser -r "$profile" >>"$LOG" 2>&1 || warn "could not update the AppArmor profile $profile"
    fi
  done
  systemctl daemon-reload
  quiet systemctl enable transmission-daemon
  quiet systemctl restart transmission-daemon
}

configure_jellyfin() {
  quiet systemctl enable jellyfin
  quiet systemctl restart jellyfin
  local i
  for ((i = 0; i < 120; i++)); do
    if [[ "$(curl -s --max-time 5 http://127.0.0.1:8096/health || true)" == Healthy ]]; then break; fi
    sleep 2
  done
  ((i < 120)) || die "Jellyfin did not start in time, see: journalctl -u jellyfin"
  if [[ -f "$CONF_DIR/jellydrop.env" ]]; then return; fi

  if [[ ! -f "$CREDENTIALS" ]]; then
    (umask 077; printf '%s\n%s\n' "$ADMIN_USER" "$(python3 -c 'import secrets; print(secrets.token_urlsafe(15))')" >"$CREDENTIALS")
  fi
  local user password key
  { read -r user; read -r password; } <"$CREDENTIALS"
  key="$(ADMIN_USER="$user" ADMIN_PASSWORD="$password" LANGUAGE="$LANGUAGE" COUNTRY="$COUNTRY" MEDIA_DIR="$MEDIA_DIR" \
    python3 "$APP_DIR/provision.py")" || die "setting up Jellyfin failed"
  [[ "$key" =~ ^[0-9a-f]+$ ]] || die "Jellyfin did not return an API key"
  (umask 077; cat >"$CONF_DIR/jellydrop.env" <<EOF
MEDIA_DIR=$MEDIA_DIR
JELLYFIN_API_KEY=$key
EOF
  )
}

install_app() {
  install -d "$APP_DIR/static"
  install -m 644 "$SOURCE"/app/*.py "$APP_DIR/"
  install -m 644 "$SOURCE"/app/static/* "$APP_DIR/static/"
  install -m 755 "$SOURCE/uninstall.sh" "$APP_DIR/uninstall.sh"
  install -m 755 "$SOURCE/jellydrop" /usr/local/bin/jellydrop
}

start_app() {
  cat >/etc/systemd/system/jellydrop.service <<EOF
[Unit]
Description=Jellydrop watch folder and web interface
After=network.target transmission-daemon.service jellyfin.service

[Service]
User=jellydrop
Group=media
UMask=0002
EnvironmentFile=$CONF_DIR/jellydrop.env
ExecStart=/usr/bin/python3 $APP_DIR/jellydrop.py
StateDirectory=jellydrop
Restart=always
RestartSec=3
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$MEDIA_DIR
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
CapabilityBoundingSet=

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  quiet systemctl enable jellydrop
  quiet systemctl restart jellydrop
}

configure_caddy() {
  if [[ -f /etc/caddy/Caddyfile ]] && ! grep -q '^# Managed by Jellydrop' /etc/caddy/Caddyfile; then
    cp -a /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.before-jellydrop"
  fi
  local tls global=""
  if [[ "$TLS" == internal ]]; then
    tls=$'\ttls internal'
  elif [[ -n "$DOMAIN" ]]; then
    tls=$'\ttls {\n\t\tissuer acme\n\t\tissuer internal\n\t}'
  else
    # Let's Encrypt issues certificates for IP addresses only with the short-lived profile (about 6 days).
    tls=$'\ttls {\n\t\tissuer acme {\n\t\t\tprofile shortlived\n\t\t}\n\t\tissuer internal\n\t}'
  fi
  if [[ -n "$EMAIL" ]]; then global+=$'\n\temail '"$EMAIL"; fi
  # Browsers send no server name when they open a bare IP address.
  if [[ -z "$DOMAIN" ]]; then global+=$'\n\tdefault_sni '"$HOST"; fi
  cat >/etc/caddy/Caddyfile <<EOF
# Managed by Jellydrop: changes are overwritten when install.sh runs again.
{
	skip_install_trust$global
}

https://$HOST {
$tls

	redir /torrents /torrents/
	handle /torrents/* {
		reverse_proxy 127.0.0.1:8097
	}
	handle {
		reverse_proxy 127.0.0.1:8096
	}
}
EOF
  quiet caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  # Caddy would keep using a stored self-signed certificate for hours before it asks Let's Encrypt again.
  if [[ "$TLS" == auto ]]; then rm -rf "/var/lib/caddy/.local/share/caddy/certificates/local/${HOST,,}"; fi
  quiet systemctl enable caddy
  quiet systemctl restart caddy
}

open_firewall() {
  if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    quiet ufw allow 80/tcp
    quiet ufw allow 443/tcp
    quiet ufw allow "$PEER_PORT"
  fi
}

check_result() {
  local i
  CERT=none
  for ((i = 0; i < 45; i++)); do
    # --resolve also works for servers that cannot reach their own public address.
    if curl -fsS -o /dev/null --max-time 5 --connect-to "::127.0.0.1:" "https://$HOST/health" 2>/dev/null; then CERT=trusted; return; fi
    if ((i >= 20)) || [[ "$TLS" == internal ]]; then
      if curl -kfsS -o /dev/null --max-time 5 --connect-to "::127.0.0.1:" "https://$HOST/health" 2>/dev/null; then CERT=self-signed; return; fi
    fi
    sleep 2
  done
}

main() {
  read_options "$@"
  ((EUID == 0)) || die "please run this as root (sudo)"
  check_system
  umask 022
  (umask 077; : >"$LOG")
  export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a

  # When piped from curl the other files are missing, so fetch the repository.
  SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
  local download=""
  if [[ ! -f "$SOURCE/app/jellydrop.py" ]]; then
    download="$(mktemp -d)"
    # shellcheck disable=SC2064
    trap "rm -rf '$download'" EXIT
  fi

  check_existing
  say "Installing basic tools"
  command -v fuser >/dev/null && wait_for_apt
  quiet apt-get -o Acquire::Retries=3 update
  apt_install ca-certificates curl gnupg iproute2 psmisc python3
  check_ports
  if dpkg -s caddy >/dev/null 2>&1; then check_caddyfile; fi
  if [[ -n "$download" ]]; then
    curl -fsSL "https://github.com/$REPO/archive/$REF.tar.gz" | tar -xz -C "$download" --strip-components=1 \
      || die "could not download $REPO from GitHub"
    SOURCE="$download"
  fi
  detect_address
  install -d -m 700 "$CONF_DIR"

  say "Adding the package sources of Jellyfin and Caddy"
  add_repositories
  say "Installing Jellyfin, Transmission and Caddy (this takes a few minutes)"
  (umask 077; declare -p DOMAIN IP EMAIL TLS ADMIN_USER LANGUAGE COUNTRY MEDIA_DIR | sed 's/^declare -- //' >"$CONF")
  prepare_jellyfin
  wait_for_apt
  apt_install jellyfin transmission-daemon caddy
  chown jellyfin /etc/jellyfin /etc/jellyfin/network.xml
  create_folders
  install_app

  say "Configuring Transmission"
  configure_transmission
  say "Configuring Jellyfin"
  configure_jellyfin
  start_app
  say "Configuring HTTPS for $HOST"
  open_firewall
  configure_caddy
  check_result

  say "Done"
  case "$CERT" in
    trusted) ;;
    self-signed)
      [[ "$TLS" == internal ]] || warn "no public certificate yet (is port 80 reachable from the internet?). A self-signed one is used, so browsers show a warning. After fixing the cause, run the installer again. Details: journalctl -u caddy"
      ;;
    none) warn "HTTPS is not answering yet, see: journalctl -u caddy" ;;
  esac
  jellydrop info
}

# The braces make bash read the whole file first, which matters for "curl | bash".
{ main "$@"; exit; }
