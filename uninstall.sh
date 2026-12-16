#!/usr/bin/env bash
# Removes Jellydrop. With --purge also Jellyfin, Transmission, Caddy, their data and all media.
set -euo pipefail

((EUID == 0)) || { echo "Please run this as root (sudo)." >&2; exit 1; }
[[ -f /etc/jellydrop/install.conf ]] || { echo "Jellydrop is not installed." >&2; exit 1; }
MEDIA_DIR=""
. /etc/jellydrop/install.conf

purge=0 yes=0
for option in "$@"; do
  case "$option" in
    --purge) purge=1 ;;
    --yes) yes=1 ;;
    *) echo "Usage: uninstall.sh [--purge] [--yes]" >&2; exit 1 ;;
  esac
done

if ((purge && !yes)); then
  echo "This permanently deletes Jellyfin, Transmission, Caddy and everything Jellydrop stored in $MEDIA_DIR."
  read -r -p "Type DELETE to continue: " answer </dev/tty
  [[ "$answer" == DELETE ]] || { echo "Cancelled."; exit 1; }
fi

systemctl disable --now jellydrop 2>/dev/null || true
rm -f /etc/systemd/system/jellydrop.service /usr/local/bin/jellydrop
rm -rf /opt/jellydrop /var/lib/jellydrop

if ((purge)); then
  export DEBIAN_FRONTEND=noninteractive
  systemctl stop jellyfin transmission-daemon caddy 2>/dev/null || true
  # No autoremove here: it could also take unrelated packages, even sudo.
  apt-get purge -y 'jellyfin*' transmission-daemon transmission-common caddy
  rm -rf /etc/systemd/system/transmission-daemon.service.d/jellydrop.conf
  rm -rf /etc/jellyfin /var/lib/jellyfin /var/cache/jellyfin /var/log/jellyfin
  rm -rf /etc/transmission-daemon /var/lib/transmission-daemon /etc/caddy /var/lib/caddy
  rm -f /etc/apt/sources.list.d/{jellyfin,caddy-stable}.list /etc/apt/keyrings/{jellyfin,caddy-stable}.gpg
  if [[ -n "$MEDIA_DIR" ]]; then
    rm -rf "${MEDIA_DIR:?}"/{watch,movies,shows,downloads,incomplete}
    rmdir "$MEDIA_DIR" 2>/dev/null || true
  fi
  echo "Everything was removed. Unused libraries can be cleaned up with: apt autoremove (check its list first)."
else
  echo "Jellydrop was removed. Jellyfin, Transmission, Caddy and $MEDIA_DIR are still there (use --purge to remove them too)."
fi
userdel jellydrop 2>/dev/null || true
rm -rf /etc/jellydrop
systemctl daemon-reload
