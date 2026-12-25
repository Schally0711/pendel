# Changelog

Alle nennenswerten Änderungen pro Version. Format angelehnt an [Keep a Changelog](https://keepachangelog.com/de/1.1.0/).

## [0.9.3] – 2026-12-25 (Beta)

### Behoben

- Das Container-Image für 0.9.2 wurde nie fertig gebaut und fehlt deshalb. Oberfläche und Paketliste entstehen jetzt
  ohne ARM-Emulation; sonst gleicht diese Version 0.9.2

## [0.9.2] – 2026-12-25 (Beta)

### Neu

- **Single Sign-on** über OpenID Connect (Authentik, Keycloak, Pocket ID …): Konto verknüpfen, per Einladung oder
  automatisch anlegen, Gruppen für Zugang und Admin-Rechte, Passwort-Anmeldung abschaltbar
- **E-Mail-Versand** per SMTP: Einladungen, „Passwort vergessen?“, Hinweise zur Registrierung, Testmail
- **Wochenbericht** per E-Mail, montags ab 7 Uhr (*Konto → Berichte & Freigaben*)
- **Selbstregistrierung mit Freigabe** durch einen Admin (*Verwaltung*, standardmäßig aus)
- **Prometheus-Metriken** unter `/metrics` (mit `PENDEL_METRICS_TOKEN`); eigene Zeiten nur nach Freigabe
- **Automatische Pause nur im Homeoffice:** dritte Pausenregel im Arbeitszeitmodell; im Büro zählen weiter nur
  erfasste Pausen
- `python -m pendel.cli password-link <e-mail>` erzeugt auf dem Server einen Link zum Festlegen des Passworts
- Intelligenter Start (`device_active`): Arbeitsgerät aktiv → Homeoffice startet nur an Arbeitstagen ohne Abwesenheit,
  wenn nichts läuft und heute noch nicht gearbeitet wurde; Anleitung für Home Assistant, Windows und macOS
- OwnTracks-Einrichtung: Hinweis für iOS – vor dem Scannen in OwnTracks „Allow external configuration“ einschalten

### Geändert

- Der **Einrichtungscode** steht nicht mehr im Log, sondern in der Datei `setup-code` im Datenverzeichnis
  (`docker exec pendel cat /data/setup-code`)
- Alle Abhängigkeiten sind festgeschrieben (Python und npm per Lockfile mit Hashes, GitHub Actions auf Commits,
  Basis-Images auf Digests)

## [0.9.1] – 2026-10-16 (Beta)

### Neu

- Darstellung manuell wählbar (System, Hell, Dunkel) unter *Konto → Darstellung*, pro Gerät; Drucken immer hell
- Passwort vergessen: Admins erzeugen einen einmaligen Link zum Zurücksetzen (24 Stunden gültig)
- Admin-Rechte geben und entziehen; es bleibt immer mindestens ein Admin
- Eigene Daten als JSON exportieren und das eigene Konto löschen (*Konto → Deine Daten*)
- Instanz-Sicherung in der Verwaltung herunterladen und einspielen, auf einer neuen Instanz direkt auf der Einrichtungsseite
- Orte archivieren (z. B. das Büro eines früheren Arbeitgebers)

### Entfernt

- Der wirkungslose Schalter „Gleitzeit“ im Arbeitszeitmodell

## [0.9.0] – 2026-10-16 (Beta)

Erste öffentliche Version.

### Funktionen

- Stempeln für Homeoffice, Büro, Pausen und Arbeitsweg als installierbare Web-App (PWA), Schnellaktionen am App-Icon
- Versionierte Arbeitszeitmodelle mit Soll pro Wochentag, Pausenregel (manuell oder fester Abzug),
  Prüfung von Pausen und Höchstarbeitszeit nach ArbZG, Anrechnung des Arbeitswegs
- Gleitzeitkonto mit Startsaldo und Korrekturen; Arbeitsverhältnisse mit eigenem Konto und Jobwechsel-Assistent
- Abwesenheiten (Urlaub, halber Urlaubstag, krank, Kind krank, Gleittag, Freistellung, Sonderurlaub, Fortbildung,
  Elternzeit, unbezahlter Urlaub, manueller Feiertag), Urlaubskonto mit Übertrag, Jahreskalender
- Feiertage je Bundesland
- Verlauf mit Tageseditor, Statistik, druckbarer Monatsbericht, CSV-Export, Steuerübersicht, iCal-Abo
- Automatische Erfassung über Home Assistant (eigene Integration), OwnTracks und beliebige HTTP-Automationen
- Mehrere Personen per Einladung, Zwei-Faktor-Anmeldung mit Wiederherstellungscodes, Geräteübersicht
- Deutsch und Englisch, heller und dunkler Modus

### Betrieb

- Container-Image für amd64 und arm64, Installationspaket für Debian/Ubuntu ohne Docker
- Einrichtungscode für das erste Konto, automatische Datenbanksicherung vor jeder Migration, `pendel.cli backup`
