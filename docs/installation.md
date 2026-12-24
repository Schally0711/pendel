# Installation

Pendel besteht aus einem einzigen Dienst (Web-App + API) und speichert alles in einer SQLite-Datenbank.
Empfohlen ist der Betrieb als Docker-Container; ohne Docker geht es auf Debian/Ubuntu mit dem Installationspaket.

- [Docker Compose](#docker-compose) (empfohlen)
- [Erster Start: Einrichtungscode](#erster-start-einrichtungscode)
- [Zugriff von außen: Reverse Proxy und Tunnel](#zugriff-von-außen-reverse-proxy-und-tunnel)
- [Ohne Docker (Debian/Ubuntu, LXC)](#ohne-docker-debianubuntu-lxc)
- [E-Mail-Versand](#e-mail-versand)
- [Single Sign-on (OpenID Connect)](#single-sign-on-openid-connect)
- [Prometheus-Metriken](#prometheus-metriken)
- [Einstellungen (Umgebungsvariablen)](#einstellungen-umgebungsvariablen)
- [App auf dem Handy installieren](#app-auf-dem-handy-installieren)

## Docker Compose

Voraussetzung: Docker mit Compose-Plugin (oder Podman). Das Image gibt es für `amd64` und `arm64` (z. B. Raspberry Pi 4/5).

```yaml
# compose.yaml
services:
  pendel:
    image: ghcr.io/schally0711/pendel:0.9
    container_name: pendel
    restart: unless-stopped
    ports:
      - "8000:8000"
    volumes:
      - ./data:/data
    environment:
      TZ: Europe/Berlin
```

```bash
docker compose up -d
```

- Die Daten liegen in `./data` neben der `compose.yaml` (Datenbank `pendel.db`, Sicherungen in `backups/`).
- Image-Tags: `0.9` bekommt alle Fehlerbehebungen der Version 0.9 (empfohlen), `0.9.0` bleibt fest, `latest` folgt
  immer der neuesten Version.
- Der Container startet als root, passt bei Bedarf die Rechte von `/data` an und läuft dann als Benutzer `1000:1000`.
  Andere IDs über `PUID`/`PGID`; mit `--user` bzw. rootless Podman startet er direkt als dieser Benutzer.

Ohne Compose:

```bash
docker run -d --name pendel --restart unless-stopped -p 8000:8000 -v ./data:/data -e TZ=Europe/Berlin \
  ghcr.io/schally0711/pendel:0.9
```

## Erster Start: Einrichtungscode

Solange noch kein Konto existiert, legt Pendel beim Start einen einmaligen **Einrichtungscode** in der Datei
`setup-code` im Datenverzeichnis ab (nur für den Pendel-Benutzer lesbar, nicht im Log):

```bash
docker exec pendel cat /data/setup-code      # Docker; „pendel“ ist der Containername
sudo cat /var/lib/pendel/setup-code          # ohne Docker
```

Öffne `http://<server>:8000`, gib den Code ein und lege das erste Konto an – es wird Admin. Ohne den Code kann
niemand eine frisch gestartete Instanz übernehmen. Der Code ändert sich bei jedem Neustart, bis das Konto angelegt ist;
danach löscht Pendel die Datei. Kann die Datei nicht geschrieben werden, steht der Code ausnahmsweise im Log. Für automatisierte Installationen kannst du ihn mit `PENDEL_SETUP_TOKEN` selbst festlegen.

Danach:

1. **Einstellungen → Region & Zeitzone:** Bundesland (für die Feiertage) prüfen.
2. **Einstellungen → Arbeitszeitmodell:** Soll pro Wochentag, Gleitzeit, Pausenregel und „gültig ab“ einstellen.
3. **Einstellungen → Arbeitsverhältnisse:** Arbeitgeber und Eintrittsdatum eintragen (optional).
4. **Verwaltung:** Einladungslinks für weitere Personen erstellen oder die Selbstregistrierung einschalten
   (neue Konten warten dann auf deine Freigabe).

Ziehst du mit einer bestehenden Instanz um, wähle stattdessen *Stattdessen eine Sicherung einspielen* – siehe
[Update & Backup](update-und-backup.md#sicherung-über-die-oberfläche).

Mehr zur Bedienung in [bedienung.md](bedienung.md).

## Zugriff von außen: Reverse Proxy und Tunnel

Pendel selbst spricht nur HTTP. Für den Zugriff übers Internet gehört es hinter einen Reverse Proxy mit HTTPS
(Nginx Proxy Manager, Caddy, Traefik, nginx) oder einen Tunnel (Cloudflare Tunnel, Tailscale Funnel …).

1. Proxy/Tunnel auf `http://<pendel-host>:8000` zeigen lassen.
2. **`PENDEL_FORWARDED_ALLOW_IPS`** auf die Adresse(n) des Proxys bzw. von `cloudflared` setzen (kommagetrennt,
   CIDR erlaubt, z. B. `172.18.0.0/16` für ein Docker-Netz). Nur dann sieht Pendel die echte Client-IP
   (wichtig für die Begrenzung von Anmeldeversuchen) und erkennt HTTPS (für das `Secure`-Cookie).
3. Die externe Adresse unter **Verwaltung → Instanz → Öffentliche Adresse** eintragen (oder `PENDEL_PUBLIC_URL`).
   Sie wird für Einladungslinks, das Kalender-Abo und die Einrichtung der Integrationen verwendet.

Beispiel Caddy (gleicher Host, Compose-Netz):

```
pendel.example.com {
    reverse_proxy pendel:8000
}
```

Beispiel nginx:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

**Cloudflare Access:** Browser können sich über Access anmelden, Home Assistant, OwnTracks und Kalender-Apps
aber nicht. Wer Access vor Pendel schaltet, braucht eine *Bypass*-Regel für `/api/*` – die API ist durch Pendels
eigene Anmeldung bzw. API-Tokens geschützt.

## Ohne Docker (Debian/Ubuntu, LXC)

Jede Version gibt es auf der [Release-Seite](https://github.com/Schally0711/pendel/releases) auch als
Installationspaket `pendel-<version>.tar.gz` (Web-App + Python-Paket + Installer). Benötigt wird Python ≥ 3.13
(Debian 13, Ubuntu 25.04 oder neuer).

```bash
# als root
tar -xzf pendel-0.9.0.tar.gz
pendel-0.9.0/install.sh
```

Der Installer legt den Benutzer `pendel` und den systemd-Dienst `pendel` an:

| Pfad | Inhalt |
|---|---|
| `/opt/pendel` | Programm (venv, Web-App) |
| `/var/lib/pendel` | Daten (`pendel.db`, `backups/`) |
| `/etc/pendel/pendel.env` | Einstellungen (bleiben bei Updates erhalten) |

Den Einrichtungscode zeigt der Installer beim ersten Start an (sonst: `sudo cat /var/lib/pendel/setup-code`).
Ein Update ist dasselbe mit dem neuen Paket: entpacken, `install.sh` ausführen.

Selbst bauen statt herunterladen: `deploy/build-release.sh` (braucht Node 24 und Python ≥ 3.13) erzeugt das Paket in `dist/`.

## E-Mail-Versand

Optional. Mit einem SMTP-Zugang verschickt Pendel Einladungen, Links zum Zurücksetzen des Passworts, Hinweise zur
Selbstregistrierung und auf Wunsch einen Wochenbericht.

| Variable | Standard | Bedeutung |
|---|---|---|
| `PENDEL_SMTP_HOST` | – | Server, z. B. `smtp.example.com` |
| `PENDEL_SMTP_FROM` | – | Absender, z. B. `Pendel <pendel@example.com>` |
| `PENDEL_SMTP_SECURITY` | `starttls` | `starttls`, `tls` oder `none` (nur für Server im eigenen Netz) |
| `PENDEL_SMTP_PORT` | 587 / 465 / 25 | je nach Verschlüsselung |
| `PENDEL_SMTP_USER`, `PENDEL_SMTP_PASSWORD` | – | Zugangsdaten, falls nötig |

Aktiv ist der Versand, sobald Host und Absender gesetzt sind. **Verwaltung → Dienste → Testmail senden** prüft ihn und
zeigt bei Problemen die Antwort des Servers. Links in E-Mails brauchen außerdem die **öffentliche Adresse**
(*Verwaltung → Instanz*); ohne sie verschickt Pendel nur Testmails und Wochenberichte.

Alle Geheimnisse (`PENDEL_SMTP_PASSWORD`, `PENDEL_OIDC_CLIENT_SECRET`, `PENDEL_METRICS_TOKEN`) lassen sich auch aus einer
Datei lesen, z. B. `PENDEL_SMTP_PASSWORD_FILE=/run/secrets/smtp`.

## Single Sign-on (OpenID Connect)

Optional. Pendel meldet sich an jedem Anbieter mit OpenID Connect an, z. B. Authentik, Keycloak, Authelia, Pocket ID.

1. Beim Anbieter eine Anwendung anlegen: *vertraulicher Client*, Ablauf *Authorization Code* (PKCE wird benutzt),
   **asymmetrischer Signaturschlüssel** (RS256, ES256 …; HS256 lehnt Pendel ab), Scopes `openid email profile`.
2. Weiterleitungs-URI: `https://pendel.example.com/api/auth/oidc/callback`. Ist Pendel unter mehreren Adressen
   erreichbar, jede eintragen – es gilt immer die, die man gerade benutzt.
3. In Pendel setzen:

```yaml
PENDEL_OIDC_ISSUER: https://auth.example.com/application/o/pendel/
PENDEL_OIDC_CLIENT_ID: …
PENDEL_OIDC_CLIENT_SECRET: …
PENDEL_OIDC_NAME: Authentik        # Beschriftung des Knopfs
```

| Variable | Standard | Bedeutung |
|---|---|---|
| `PENDEL_OIDC_AUTO_PROVISION` | `false` | Wer sich beim Anbieter anmelden darf, bekommt automatisch ein Konto |
| `PENDEL_OIDC_ALLOWED_GROUP` | – | Nur Mitglieder dieser Gruppe dürfen sich per SSO anmelden |
| `PENDEL_OIDC_ADMIN_GROUP` | – | Bei jeder SSO-Anmeldung entscheidet diese Gruppe über Admin-Rechte (der letzte Admin bleibt es) |
| `PENDEL_OIDC_GROUPS_CLAIM` | `groups` | Name des Claims mit den Gruppen |
| `PENDEL_OIDC_SCOPES` | `openid email profile` | Angeforderte Scopes |
| `PENDEL_PASSWORD_LOGIN` | `true` | `false` schaltet die Anmeldung mit Passwort ab (wirkt nur, solange SSO eingerichtet ist) |

- **Bestehendes Konto verknüpfen:** mit Passwort anmelden, dann *Konto → Konto verknüpfen*. Pendel ordnet nie
  automatisch über die E-Mail-Adresse zu.
- **Neue Personen** brauchen eine Einladung, `PENDEL_OIDC_AUTO_PROVISION` oder die Selbstregistrierung mit Freigabe.
- Die Zwei-Faktor-Anmeldung von Pendel gilt nur für die Anmeldung mit Passwort; bei SSO ist der Anbieter zuständig.
- **Anbieter ausgefallen?** `PENDEL_PASSWORD_LOGIN` wieder einschalten. Fehlt ein Passwort, erzeugt
  `python -m pendel.cli password-link <e-mail>` (im Container bzw. venv) einen Link, um eines festzulegen.

## Prometheus-Metriken

Optional. Mit `PENDEL_METRICS_TOKEN` (lang und zufällig, z. B. `openssl rand -hex 32`) liefert Pendel unter `/metrics`
Metriken; ohne Token gibt es die Adresse nicht.

```yaml
scrape_configs:
  - job_name: pendel
    scrape_interval: 60s
    authorization:
      credentials: <token>
    static_configs:
      - targets: ["pendel.example.lan:8000"]
```

Enthalten sind Konten, Sitzungen, Anmeldungen, E-Mails, Automatik-Ereignisse und Datenbankgröße. Die Zeiten einer
Person (`pendel_user_*`: arbeitet gerade, heute, Soll, Gleitzeitkonto, Resturlaub) erscheinen nur, wenn sie das unter
*Konto → Berichte & Freigaben* selbst einschaltet.

## Einstellungen (Umgebungsvariablen)

Alle Einstellungen sind optional. Bei Docker im `environment:`-Block, ohne Docker in `/etc/pendel/pendel.env`
(danach `systemctl restart pendel`).

| Variable | Standard | Bedeutung |
|---|---|---|
| `TZ` | `Europe/Berlin` | Zeitzone des Containers (nur für Logs; jede Person stellt ihre Zeitzone selbst ein) |
| `PENDEL_PUBLIC_URL` | – | Externe Adresse, z. B. `https://pendel.example.com` (in der Verwaltung überschreibbar) |
| `PENDEL_FORWARDED_ALLOW_IPS` | `127.0.0.1` | Vertrauenswürdige Proxys, deren `X-Forwarded-*`-Header gelten |
| `PENDEL_SECURE_COOKIES` | automatisch | `true`/`false` erzwingt das `Secure`-Flag des Sitzungs-Cookies; automatisch = bei HTTPS-Anfragen |
| `PENDEL_SETUP_TOKEN` | zufällig | Eigener Einrichtungscode für das erste Konto |
| `PENDEL_SMTP_*` | – | [E-Mail-Versand](#e-mail-versand) |
| `PENDEL_OIDC_*`, `PENDEL_PASSWORD_LOGIN` | – | [Single Sign-on](#single-sign-on-openid-connect) |
| `PENDEL_METRICS_TOKEN` | – | [Prometheus-Metriken](#prometheus-metriken) |
| `PENDEL_PORT` | `8000` | Port im Container bzw. des Dienstes |
| `PENDEL_DATA_DIR` | `/data` (Docker) | Datenverzeichnis |
| `PENDEL_DATABASE_URL` | – | Andere Datenbank-URL (SQLAlchemy); getestet ist nur SQLite |
| `PUID` / `PGID` | `1000` | Nur Docker: Benutzer, dem `/data` gehört und unter dem Pendel läuft |

## App auf dem Handy installieren

Pendel ist eine Progressive Web App:

- **Android (Chrome):** Pendel öffnen → Menü → *App installieren*. Langes Drücken auf das Icon zeigt Schnellaktionen
  (Homeoffice starten, Im Büro starten, Feierabend).
- **iOS (Safari):** Teilen → *Zum Home-Bildschirm*.

Die App braucht eine HTTPS-Adresse (oder `localhost`), damit sie sich installieren lässt.
