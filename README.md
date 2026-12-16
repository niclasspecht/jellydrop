# Jellydrop

Richtet auf einem frischen Debian- oder Ubuntu-Server mit einem Befehl einen fertigen Medienserver ein. Gedacht für VPS und Server, die nur eine Zeit lang laufen.

- **Jellyfin**, fertig eingerichtet mit Administratorkonto und Bibliotheken für Filme und Serien
- **HTTPS** mit Zertifikat von Let's Encrypt, mit Domain oder nur mit der IP-Adresse
- **Watch-Ordner**: Torrent-Datei hineinlegen, der Download startet von selbst
- **Webinterface** für Magnet-Links und Torrent-Dateien, mit Fortschritt und Speicherplatz
- **Automatischer Import**: Fertige Filme und Serien werden erkannt, sortiert und erscheinen in Jellyfin

> Lade nur Inhalte herunter, die du herunterladen darfst, zum Beispiel gemeinfreie oder frei lizenzierte Werke.

## Installation

Voraussetzungen: ein frischer Server mit Debian 12 oder 13 oder Ubuntu 22.04 bis 26.04 (oder einem Ableger davon), 64 Bit (amd64 oder arm64), root-Zugriff. Die Ports 80 und 443 müssen aus dem Internet erreichbar sein.

```bash
git clone https://github.com/niclasspecht/jellydrop.git
cd jellydrop
sudo ./install.sh
```

Solange das Repo privat ist, braucht `git clone` einen GitHub-Login. Alternativ kopierst du den Ordner mit `scp -r jellydrop root@SERVER:` auf den Server. Ist das Repo öffentlich, reicht ein Befehl:

```bash
curl -fsSL https://raw.githubusercontent.com/niclasspecht/jellydrop/main/install.sh | sudo bash
```

Am Ende zeigt das Skript die Adressen und das erzeugte Passwort. `jellydrop info` zeigt beides später noch einmal.

### Optionen

| Option | Bedeutung | Standard |
| --- | --- | --- |
| `--domain NAME` | Domain statt IP-Adresse, der DNS-Eintrag muss auf den Server zeigen | keine |
| `--ip ADRESSE` | öffentliche IPv4-Adresse | wird erkannt |
| `--email ADRESSE` | Kontaktadresse für Let's Encrypt | keine |
| `--tls internal` | selbstsigniertes Zertifikat, etwa im Heimnetz | Let's Encrypt |
| `--admin-user NAME` | Name des Administratorkontos | `admin` |
| `--lang de --country DE` | Sprache und Land für Oberfläche und Metadaten | `de`, `DE` |
| `--media-dir PFAD` | Speicherort der Medien | `/srv/media` |

Mit `curl` werden Optionen so übergeben: `... | sudo bash -s -- --domain filme.example.org`

Zum Aktualisieren oder für eine andere Domain startest du `install.sh` einfach noch einmal. Einstellungen und Medien bleiben erhalten.

## Benutzung

**Webinterface:** `https://SERVER/torrents/`, Anmeldung mit dem Jellyfin-Administratorkonto. Magnet-Link einfügen oder Torrent-Dateien ins Fenster ziehen. Wird ein Titel falsch eingeordnet, änderst du dort die Art (Film, Serie, nicht für Jellyfin).

**Watch-Ordner:** `/srv/media/watch`, zum Beispiel per SFTP (WinSCP, FileZilla) oder:

```bash
scp film.torrent root@SERVER:/srv/media/watch/
```

Erkannt werden `.torrent` sowie `.magnet` und `.txt` mit Magnet-Links. Nicht lesbare Dateien landen in `watch/failed`.

**Auf dem Server:**

```bash
jellydrop info            # Adressen und Zugangsdaten
jellydrop status          # Zustand der Dienste und Speicherplatz
jellydrop logs            # letzte Meldungen
jellydrop add 'magnet:?…' # Magnet-Link oder Torrent-Datei hinzufügen
```

## Gut zu wissen

- **Zertifikat für IP-Adressen:** Let's Encrypt stellt sie nur mit rund 6 Tagen Laufzeit aus. Caddy erneuert sie selbst. Klappt die Ausstellung nicht, etwa weil Port 80 gesperrt ist, gilt vorübergehend ein selbstsigniertes Zertifikat und der Browser warnt.
- **Speicherplatz:** Der Import legt Hardlinks an, Dateien belegen also nur einmal Platz. Sind weniger als 2 GB frei, pausieren alle Downloads.
- **Verteilen:** Fertige Torrents werden bis Ratio 1 weiter verteilt, höchstens aber 60 Minuten ohne Abnehmer.
- **Archive:** RAR-Dateien werden nicht entpackt.
- **Sicherheit:** Von außen erreichbar sind nur Caddy (80, 443) und der BitTorrent-Port (51413). Jellyfin, Transmission und das Webinterface lauschen nur lokal.

## Deinstallation

```bash
sudo jellydrop uninstall          # nur Jellydrop, Jellyfin und Medien bleiben
sudo jellydrop uninstall --purge  # alles, auch sämtliche Medien
```

## Aufbau

`install.sh` richtet [Jellyfin](https://jellyfin.org), [Transmission](https://transmissionbt.com) und [Caddy](https://caddyserver.com) aus ihren Paketquellen ein. `app/` enthält den Dienst für Watch-Ordner, Webinterface und Import, geschrieben in Python ohne weitere Abhängigkeiten. `tests/e2e.py` prüft einen fertigen Server von der Torrent-Datei bis zum Eintrag in Jellyfin.
