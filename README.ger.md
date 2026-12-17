# Web-Bahnhof

![Web-Bahnhof – Roboter in einer Bahnhofshalle mit Gleisen, Signalen und verschlossenem Server](web-bahnhof.jpg)

**Deutsche Fassung.** English version: [README.md](README.md)

**Version 0.0.3** (17.12.2026) · Lizenz: AGPL-3.0-or-later · Änderungen: [CHANGELOG.md](CHANGELOG.md)

Ein kleiner Generator und Ausspieler für eine statische Blog-Seite. Reines
Python 3 (nur Standardbibliothek), kein CDN, keine Datenbank, kein JavaScript.

## Was das Werkzeug kann

- **Strenge Freigabe:** liest `content/*.md`, prüft das YAML-Frontmatter und
  baut nur Beiträge mit `status: "published"`. Entwürfe (`draft`) und ungültige
  Dateien werden mit Grund geloggt und übersprungen — nie gebaut, nie
  hochgeladen.
- **Statischer Bau:** wandelt Markdown (Überschriften, Listen, fett/kursiv,
  Inline-Code, Codeblöcke, Zitate, Links, Bilder) in HTML um und schreibt
  `dist/index.html` und `dist/beitraege/<slug>.html`. `assets/` wird nach
  `dist/assets/` kopiert.
- **Hash-Prüfung:** berechnet SHA-256 über `dist/` und vergleicht mit
  `.last_deploy_hash`. Hat sich nichts an Inhalt oder Ziel geändert, wird der
  Upload übersprungen (`--force` lädt trotzdem hoch). Zum Ziel zählen die
  nicht-geheimen Werte aus `.env` (Protokoll, Host, Port, Benutzer,
  Zielordner, Schlüsselpfad, URL; bei Passwort-Anmeldung die Anmeldeart, nie
  das Passwort) — eine geänderte `.env` löst also einen neuen Upload aus.
- **Ausspielen:** `ssh`/`rsync --delete`, `sftp` oder `local_mock` (rsync in ein
  lokales Verzeichnis, für Tests). Bei `sftp` mit Passwort wird `BatchMode=no`
  gesetzt; sonst würde `sftp -b` die Passwortabfrage unterdrücken. Die Anrede
  läuft wie in der Shell: `sftp BENUTZER@HOST`.
- **Automatischer Lauf ohne systemd:** `bahnhof_start.py` startet CMS und
  Überwachung per Python im Hintergrund; beobachtet werden `content/`,
  `assets/`, `sites/`, `.env` und `sites.json`. Bei Änderung wird
  `web_bahnhof.py` direkt per Python aufgerufen.
- **Ein Lauf zur Zeit:** ein `flock` auf `.web_bahnhof.lock` verhindert, dass
  zwei Builds gleichzeitig `dist/` anfassen.
- **Dunkles Monospace-Layout:** schlanke, responsive Vorlage mit Inline-CSS,
  ohne externe Schriften oder Skripte. HTML wird durchgängig maskiert.

## Voraussetzungen

- Python 3.8 oder neuer (nur Standardbibliothek)
- `sftp`-Client für `sftp`; `rsync` nur für `ssh` und `local_mock`
- `sshpass` ist für die Passwort-Anmeldung (`PASSWORD`) optional; fehlt es,
  fragt OpenSSH ein temporäres Hilfsskript nach dem Passwort. Schlüssel-Anmeldung
  braucht es nicht
- Kein systemd nötig; Start, Status, Stopp und Log laufen per Python-Aufruf
  (`bahnhof_start.py`)

## Installation

```bash
cd ~/web-bahnhof
bash install_bahnhof.sh
```

Der Installer ist idempotent und

1. legt `content/`, `assets/`, `templates/`, `dist/` im Projektordner an,
2. legt die Vorlage `.env` im Projektordner (Modus `600`) an — eine
   vorhandene Datei bleibt unverändert,
3. macht `web_bahnhof.py`, `verwaltung.py` und `bahnhof_start.py` ausführbar,
4. führt einen ersten `python3 web_bahnhof.py --dry-run` aus,
5. zeigt die Befehle für Start und Log an (keine systemd-Einheiten).

Start ohne systemd:

```bash
python3 bahnhof_start.py start      # CMS + Überwachung starten, Log läuft live im Terminal
python3 bahnhof_start.py start --kein-log  # nur starten, ohne Live-Log
python3 bahnhof_start.py status     # läuft? CMS-Port? letzte Logzeilen
python3 bahnhof_start.py log        # .bahnhof.log (Steuerung/CMS)
python3 bahnhof_start.py log --deploy  # .deploy.log (Bau/Versand)
python3 bahnhof_start.py stop

### Zugangsdaten

Die Vorlage `.env.example` liegt im Repository. Auf dem Host, der die Seite
hochlädt, als `.env` kopieren, Rechte setzen und ausfüllen:

```bash
cp .env.example .env && chmod 600 .env
```

Adresse und Port des Verwaltungstools (CMS) stehen ebenfalls in der `.env`:

```ini
BAHNHOF_HOST=0.0.0.0
BAHNHOF_PORT=8090
```

`bahnhof_start.py` liest beides beim Start; `--host`/`--port` auf der
Kommandozeile haben Vorrang. Fehlen die Zeilen, gelten `0.0.0.0` und `8090`
(alte `.env` bleiben gültig).

```ini
STRATO_PROTOCOL=sftp
# Ziel wie in der Shell: sftp benutzer@host (oder Host und Benutzer getrennt)
STRATO_HOST=benutzer@example.org
STRATO_PORT=22
STRATO_USER=
STRATO_REMOTE_DIR=/
# Anmeldung: GENAU EINE Art eintragen, die andere Zeile leer lassen.
# A) Passwort-Anmeldung (z. B. Strato, auch das Einmal-Passwort von Strato):
STRATO_PASSWORD='passwort mit sonderzeichen#!'
STRATO_KEY_PATH=
# oder ohne Anführungszeichen: Sonderzeichen wie # $ ! = : ~ sind erlaubt;
# Anfuehrungszeichen gelten nur, wenn sie den ganzen Wert umschliessen.
# B) Schlüssel-Anmeldung (bisherige Form, gilt weiter):
# STRATO_PASSWORD=
# STRATO_KEY_PATH=/pfad/zum/schluessel
```

**Wichtig:** `STRATO_KEY_PATH` ist ein Dateipfad, kein Passwort. Ein Passwort
(auch das Einmal-Passwort von Strato) gehört immer in `STRATO_PASSWORD`.
Nur eine der beiden Zeilen ausfüllen; die andere leer lassen. Sonderzeichen
im Passwort brauchen keine Anführungszeichen.

Das Präfix (`STRATO_`) kommt vom Feld `env_prefix` der Seite in `sites.json`.
Jede weitere Seite nutzt ihr eigenes Präfix (z. B. `SITE_FORUM_URL`).
`PASSWORD` und `KEY_PATH` sind Alternativen: Ist `PASSWORD` gesetzt, wird die
Passwort-Anmeldung benutzt und `KEY_PATH` bleibt ungenutzt. Ist `PASSWORD`
leer oder fehlt es, gilt wie bisher `KEY_PATH` — alte `.env`-Dateien bleiben
ohne Änderung gültig.
`STRATO_HOST` darf `host`, `user@host` oder `sftp://user@host` sein. Steht
`user@host` im Host, bleibt `STRATO_USER` leer. Der Ordner `STRATO_REMOTE_DIR`
ist der Startordner im SFTP-Zugang (bei Strato `/` oder `/htdocs`).
`STRATO_PROTOCOL` ist eines von:

| Wert | Wirkung |
|---|---|
| `ssh` | `rsync -avz --delete` per SSH nach `STRATO_REMOTE_DIR` |
| `sftp` | lädt die gebauten Dateien mit `sftp -b` hoch; vorhandene Ordner werden weiterbenutzt, Dateien überschrieben (bei Strato der richtige Weg) |
| `local_mock` | `rsync -av --delete` in das lokale Verzeichnis `STRATO_REMOTE_DIR` (Tests) |

Hinweis: `ssh` spiegelt das Zielverzeichnis und entfernt veraltete Dateien;
`sftp` legt nur Verzeichnisse an und überschreibt Dateien.

Parsing der `.env`: Leerzeichen um Schlüssel und Wert und Anführungszeichen
(`"…"`/`'…'`) am Wert werden entfernt, `=` im Wert bleibt erhalten, ein
UTF-8-BOM und `export KEY=…` sind erlaubt. Ein Passwort mit Leerzeichen oder
`#` in Anführungszeichen setzen; Sonderzeichen (`$`, `!`, `=`, Leerzeichen)
bleiben unverändert. Ohne Anführungszeichen gilt ` #` (Leerzeichen und Raute)
als Kommentar, eine Raute mitten im Wert bleibt Teil des Werts. Ein relativer
`KEY_PATH` gilt ab dem Ordner der `.env`, dann ab dem Heimatverzeichnis, dann
ab dem Projektordner. Der Schlüssel muss existieren und darf nur für den
Besitzer lesbar sein (`chmod 600`, sonst bricht der Lauf mit klarer Meldung ab).

Bei `PASSWORD` übergibt `sshpass -e` das Passwort über die Umgebung, wenn
`sshpass` installiert ist. Fehlt es, benutzt `web_bahnhof.py` den normalen
OpenSSH-Client `sftp`/`ssh` mit `SSH_ASKPASS`: ein temporäres Hilfsskript
(Rechte 700, wird nach dem Lauf gelöscht) liest das Passwort aus der Umgebung.
Das Passwort steht weder in der Kommandozeile noch im Protokoll. `ssh` und
`sftp` laufen auch dann nicht-interaktiv (`StrictHostKeyChecking=accept-new`,
`ConnectTimeout=15`, `NumberOfPasswordPrompts=1`); ein falsches Passwort oder
ein unbekannter Host endet mit Fehler (Exit 3). Bei `sftp` mit Passwort steht zusätzlich
`BatchMode=no`: `sftp -b` würde sonst still `BatchMode=yes` setzen und ssh
nie nach dem Passwort fragen. Mit `KEY_PATH` bleibt `BatchMode=yes` und
`IdentitiesOnly=yes`: ein Schlüssel mit Passphrase bleibt nicht hängen, sondern
endet mit Fehler (Exit 3).

## Logdateien

- `.deploy.log` im Projektordner: jede Bau- und Versandausgabe, inklusive
  Befehlszeile ohne Passwort und der echten `sftp`/`ssh`-Fehlermeldung. Letzte
  256 KB. Anzeigen: `python3 web_bahnhof.py --log 80`.
- `.bahnhof.log` im Projektordner: Start/Stopp, CMS-Ausgaben und Überwachung
  von `bahnhof_start.py`. Anzeigen: `python3 bahnhof_start.py log 80`.
- `bahnhof_start.py start` (und `restart`) zeigt beide Dateien live im
  Terminal; `Strg+C` beendet nur die Anzeige, der Bahnhof läuft weiter.
  `--kein-log` startet ohne Anzeige.

Beide Dateien sind in `.gitignore`.

## Einen Beitrag schreiben

Datei `content/YYYY-MM-DD-slug.md` anlegen:

```markdown
---
title: "Ein Titel"
date: "2026-12-17"
category: "Notizen"
project: "beispiel"
author: "Eigenname"
status: "draft"
summary: "Ein Satz für die Übersicht."
---

Text in Markdown.
```

Pflichtfelder: `title`, `date` (`YYYY-MM-DD`), `category`, `project`, `author`,
`status` (`draft` oder `published`), `summary`. Der Slug in der Adresse ist der
Dateiname ohne das Präfix `YYYY-MM-DD-`. Erst von Hand auf `published` stellen,
wenn der Beitrag fertig ist. Das optionale Feld `homepage: "true"` zeigt den
Text dieses Beitrags auf der Startseite (der erste passende veröffentlichte
Beitrag gewinnt).

## Bauen und ausspielen

```bash
python3 web_bahnhof.py                 # bauen, nur bei geändertem Hash hochladen
python3 web_bahnhof.py --dry-run       # nur bauen, kein Upload, kein Hash schreiben
python3 web_bahnhof.py --force         # auch bei gleichem Hash hochladen
python3 web_bahnhof.py --secrets PFAD  # andere Zugangsdaten-Datei benutzen
```

Die Datei `.last_deploy_hash.<seite>` im Projektordner merkt sich Inhalt und
Ziel des letzten Uploads. Das Protokoll zeigt veröffentlichte Beiträge,
übersprungene Dateien (mit Grund), den Build-Hash, das Ziel (ohne Passwort)
und die Ausgabe des Uploads; es steht in `.deploy.log` im Projektordner
(letzte 256 KB). Im CMS erscheint das Protokoll direkt nach einer Aktion, die
einen Bau auslöst. Exit-Codes: `0` OK, `2` Zugangsdaten fehlen/leer, `3`
Upload fehlgeschlagen.

Direkt per Python:

```bash
python3 bahnhof_start.py deploy --site NAME --force  # web_bahnhof.py direkt
python3 web_bahnhof.py --log 80                      # Protokoll ansehen
```

Läuft `bahnhof_start.py start`, löst jedes Speichern in `content/`, `assets/`,
`sites/`, `.env` oder `sites.json` einen Bau- und Uploadlauf aus:

```bash
python3 bahnhof_start.py status
python3 bahnhof_start.py log 80
python3 bahnhof_start.py log 80 --deploy
```

## Mehrere Seiten und Plugins

`sites.json` listet die Ziele. Ein Eintrag hat `name`, `content`, optional
`assets`, `titel`, `manifest`, `plugin` (Vorgabe `static`), `env_prefix` und
`design` (Vorgabe `standard`, siehe Abschnitt „Design-Vorlagen“).
`python3 web_bahnhof.py --site NAME` bearbeitet eine Seite; ohne `--site`
laufen alle. Die Ausgabe geht nach `dist/<name>/`, die Hash-Datei heißt
`.last_deploy_hash.<name>`.

`plugin: "static"` ist eingebaut (ssh, sftp, local_mock). Jeder andere Wert
lädt `plugins/<name>.py`; das Modul braucht `BESCHREIBUNG` und
`senden(site, artikel, env, log)`. `artikel` ist die Liste der veröffentlichten
Beiträge (Dicts mit `slug`, `title`, `date`, `category`, `project`, `author`,
`summary`, `body`, `body_html`), `env` enthält die `.env`-Werte ohne das
Präfix der Seite. Beispiel: `plugins/forum.py` postet jeden Beitrag als JSON
an `PREFIX_URL` (optional `PREFIX_TOKEN`).

Version: **0.0.3** (siehe `CHANGELOG.md`; `web_bahnhof.py --version`).

## Konfiguration

`konfig.json` im Projektordner legt fest, wo die Einstellungen liegen:

```json
{ "env_datei": ".env", "sites_datei": "sites.json", "api_freigabe": false }
```

- `api_freigabe` (Standard `false`): Schalter für die API-Freigabe. Nur wenn
  `true`, darf `POST /api/artikel` mit `"published": true` einen Artikel
  freigeben; sonst wird `published` ignoriert und neue Artikel sind Entwürfe.
- Relative Pfade gelten ab dem Ordner der Konfigdatei.
- Absolute Pfade dürfen außerhalb des Projektordners liegen (z. B.
  `/etc/web-bahnhof/geheim.env`).
- `WEBAHNHOF_KONFIG=/pfad/konfig.json` oder `--konfig /pfad/konfig.json` nutzt
  eine andere Konfigdatei (in `web_bahnhof.py` und `verwaltung.py`).
- `web_bahnhof.py --secrets /pfad/datei` überschreibt weiter die .env.

## Zugang und Benutzer

Das Verwaltungstool verlangt eine Anmeldung mit Benutzer und Passwort. Ohne
Benutzer ist der Zugang gesperrt; den ersten Admin legt man auf dem Host an
(Passwort wird im Terminal abgefragt oder kommt über stdin):

```bash
python3 verwaltung.py --benutzer-anlegen olav        # erster Benutzer wird admin
python3 verwaltung.py --benutzer-anlegen mira --rolle mitarbeiter \
    --websites meine-seite --websites-anlegen        # optional --websites-loeschen
python3 verwaltung.py --benutzer-passwort olav
python3 verwaltung.py --benutzer-loeschen mira
```

Passwörter liegen nur als PBKDF2-Hash in `.cms-benutzer.json` (Modus 600, in
`.gitignore`). Sitzungen leben im Speicher (12 h, Cookie `wb_session`,
HttpOnly, SameSite=Lax; ein Neustart meldet ab).

Admin zurück setzen (nur per CLI auf dem Host, nicht im CMS):

```bash
./admin-reset.sh [NAME]           # neues Passwort abfragen (min. 8 Zeichen)
printf 'neues-passwort' | ./admin-reset.sh [NAME]
```

`admin-reset.sh` ist ein Bash-Skript und ruft `admin-reset.py` auf (beide liegen
im Projektordner; `admin-reset.py` geht auch direkt mit `python3`).

Ohne `NAME` nimmt das Skript den ersten Admin, sonst `admin` (wird angelegt).
Ein vorhandener Benutzer wird auf Rolle `admin` gesetzt und bekommt ein neues
Passwort; danach startet der Web-Bahnhof per `bahnhof_start.py restart` neu,
damit alte Sitzungen abgemeldet sind.

Rollen:

- **admin**: darf alles – Benutzer verwalten, API-Keys, Websites anlegen und
  löschen, alle Websites benutzen.
- **mitarbeiter**: benutzt die zugewiesenen Websites (`websites`, `*` = alle):
  Artikel, Medien, Seiten & Navigation. Websites anlegen/löschen nur mit Haken
  `websites_anlegen` / `websites_loeschen`. Benutzer und API-Keys bleiben Admin.

Im CMS legt die Seite **Benutzer** (nur Admin) Benutzer an, ändert Rolle,
Websites und Haken, setzt Passwörter und entfernt Benutzer (der eigene
Benutzer und der letzte Admin bleiben). Die Seite **Websites** listet
`sites.json`, legt neue Websites an (Pfade `sites/<name>/content` und
`sites/<name>/assets`, Präfix z. B. `SITE_NAME`) und entfernt Einträge
(Dateien bleiben liegen; `.env`-Werte mit dem Präfix eintragen). Der Schalter
`api_freigabe` ist nur in der `konfig.json` änderbar, nicht per API.

**Export / Import:** Auf der Seite **Websites** packt **Export** eine Website
(Eintrag aus `sites.json` mit Titel, Manifest, Plugin, Präfix und Navigation
sowie `content/` und `assets/`) als ZIP `NAME-export.zip`; `.env`/Geheimnisse
sind nicht enthalten. Das `manifest.json` trägt `format` (`web-bahnhof-export`)
und `version` (aktuell `1`, siehe „Abwärtskompatibilität und Update“).
**Website importieren** liest ein solches ZIP und legt es entweder als neue
Website unter `sites/NAME/content` und `sites/NAME/assets` an (Feld „Neuer
Name“ überschreibt den Namen; der Name muss neu sein) oder in eine bestehende
Website (Auswahl „In bestehende Website“): dann landen `content/` und
`assets/` im Ordner dieser Website, Eintrag, Präfix und Design bleiben.
Bei neuer Website wird das Präfix automatisch so gewählt, dass es passt:
Werte aus dem Export, wenn sie in der `.env` stehen, sonst ein vorhandenes
Präfix aus der `.env` (z. B. `STRATO`), sonst `SITE_NAME`; im Formular ist
auch eine eigene Auswahl möglich. Fehlt ein Plugin, wird `static` genutzt
(Hinweis in der Meldung). Präfixe lassen sich auf der Seite **Websites**
jederzeit ändern. Grenzen: ZIP max. 200 MB, 5000 Dateien, entpackt 500 MB;
unsichere Pfade/Symlinks werden abgelehnt. Export und Import brauchen
`websites_anlegen` oder `websites_loeschen` (bzw. Admin).

**Design-Vorlagen:** Jede Website hat ein eigenes Design aus
`templates/designs/NAME.css`: `standard` (dunkel, Monospace), `hell` (hell,
serifenlos), `zeitung` (Papierfarbe, Serifenschrift) und `kontrast` (schwarz,
gelb). Das Design steht als `design` in `sites.json` und wird im CMS auf der
Seite **Websites** je Website gewählt (Admin oder `websites_anlegen`; wirkt
beim nächsten Bau, die Vorschau zeigt es sofort). Der Export nimmt die
Vorlage als `design/NAME.css` mit; der Import übernimmt sie, auch wenn sie
lokal fehlt (`templates/designs/NAME.css` wird dann angelegt). Fehlt die
Vorlage ganz, wird `standard` genutzt (Hinweis in der Meldung). Eigene
Vorlage: neue CSS-Datei mit den Klassen aus `standard.css` unter
`templates/designs/NAME.css` ablegen – der Name erscheint dann im CMS.

## API-Keys

Im Verwaltungstool erzeugt **API-Keys** zufällige Schlüssel (gespeichert nur als
SHA-256-Hash in `.api-keys.json`, Rechte 600). Ein Schlüssel wird einmal
angezeigt und lässt sich dort löschen. `POST /api/deploy` am Verwaltungs-Port
baut und versendet die Seiten, mit `Authorization: Bearer <schlüssel>` oder
`X-API-Key: <schlüssel>`. Ein optionaler JSON-Text `{"site": "name"}`
beschränkt den Lauf auf eine Seite. Beim Erzeugen kann ein Ablauf gewählt
werden (unbefristet, 7/30/90 Tage, 1 Jahr); abgelaufene Schlüssel werden
abgewiesen. Ohne gültigen Schlüssel kommt 401.

`POST /api/artikel` am Verwaltungs-Port legt mit demselben Schlüssel einen
Artikel an (`Content-Type: application/json`) und stößt danach den Bau/Versand
an. Nötig: `site` und `title`; optional `body` (Markdown), `date`
(`YYYY-MM-DD`, sonst heute), `category`, `project`, `author`, `summary`,
`homepage`, `schreibschutz` und `datei` (Name einer vorhandenen `.md`; nur
genannte Felder ändern sich). **Neue Artikel sind Entwürfe**; freigegeben wird
im CMS oder per API nur, wenn der Schalter `api_freigabe` in der `konfig.json`
auf `true` steht. Solange er aus ist, wird `published` ignoriert und der
Status einer vorhandenen Datei bleibt unverändert (Antwort dann mit
`"hinweis"`). Fehlt `summary`, gilt die erste Zeile von `body` (ohne `#`); ohne
beides kommt 400.
Antwort:
`{"ok": true, "gespeichert": true, "datei": "…", "site": "…", "rc": 0,
"log": "…"}`; Fehler als `{"ok": false, "fehler": "…"}` mit 400/401/413/415.

## Medien

Medien gehören zu einem Artikel. Artikel im Verwaltungstool öffnen, einmal
speichern, dann unter **Medien zu diesem Artikel** Bilder, Videos, Audio, PDF,
ZIP oder TXT hochladen (max. 200 MB). Die Dateien landen in
`assets/<Artikelname>/` und werden beim Bau nach `/assets/<Artikelname>/`
kopiert. **Hochladen und einfügen** hängt den Markdown-Baustein an den Text an;
**Einfügen** nimmt eine vorhandene Datei erneut. Die Bausteine:

- Bild: `![Alt](/assets/bild.png)`
- Video (`.mp4`, `.webm`, `.ogv`, `.mov`) oder Audio:
  `![Text](/assets/clip.mp4)` wird zum Abspieler mit Steuerung
- Datei: `[herunterladen](/assets/doc.pdf)` bekommt `download` für PDF, ZIP,
  TXT, ODT, DOCX und EPUB

`POST /api/medien` am Verwaltungs-Port lädt Medien mit dem API-Key hoch
(`Content-Type: multipart/form-data`, `Authorization: Bearer <schlüssel>` oder
`X-API-Key: <schlüssel>`). Felder: `site`, `artikel` (Dateiname eines
vorhandenen Artikels, z. B. `2026-12-17-titel.md`) oder stattdessen `ordner`
(eigener Medienordner unter `assets/`), und die Datei im Feld `medium`.
Erlaubte Typen wie im CMS, max. 200 MB; doppelte Namen werden zu `name-2.ext`.
Antwort: `{"ok": true, "site": "…", "pfad": "<artikel>/bild.png",
"url": "/assets/<artikel>/bild.png", "snippet": "![Bild](/assets/…)",
"groesse": 12345, "key": "…"}`; Fehler mit 400/401/413/415. Ein Bau wird
nicht ausgelöst – dafür `POST /api/deploy` aufrufen. Beispiel:

```bash
curl -H "Authorization: Bearer $KEY" \
  -F site=meine-seite -F artikel=2026-12-17-titel.md \
  -F medium=@bild.png http://cms-host:8090/api/medien
```

## Navigation und eigene Seiten

`Start` und `Beiträge` stehen fest. Je Seite in `sites.json` lassen sich weitere
Einträge unter `navigation` anlegen:

- eine Seite: `{ "titel": "Impressum", "seite": "impressum" }` → Text aus
  `<content>/seiten/impressum.md` (Frontmatter `title` optional), gebaut nach
  `/seiten/impressum.html`
- ein externer Link: `{ "titel": "GitHub", "url": "https://…" }` (öffnet in
  neuem Tab)

Im Verwaltungstool bearbeitet **Seiten & Navigation** diese Seiten, legt neue
Seiten oder Links an, bearbeitet Links (Titel und Adresse), verschiebt Einträge
nach oben/unten und entfernt sie. Seitennamen werden dabei normalisiert (auch
Großbuchstaben und Umlaute); ein bereits vorhandener Seitenname öffnet direkt
die Bearbeitung.

## Verwaltung (CMS)

`verwaltung.py` ist ein kleines Werkzeug im Browser (nur Standardbibliothek) zum
Schreiben und Freigeben von Beiträgen:

```bash
python3 verwaltung.py            # http://0.0.0.0:8090/
python3 verwaltung.py --port 8090
```

Es zeigt je Seite aus `sites.json` einen Reiter, legt Beiträge an und
bearbeitet sie; der Knopf **Vorschau** öffnet die fertige Beitragsseite, ohne
zu speichern (in der Artikel-Liste und im Formular). Die Navigation der
Vorschau bleibt in der Vorschau: `Start`, `Beiträge` und eigene Seiten öffnen
ihre Vorschau-Seiten direkt im CMS. Die Artikel-Liste zeigt Datum und Uhrzeit
der Datei (neueste zuerst); Entwürfe stehen oben, ältere Beiträge unten.
Das Kästchen **Freigegeben (published)** gibt einen Beitrag frei.
Speichern schreibt die Datei und ruft danach `web_bahnhof.py` auf; Entwürfe
bleiben aus dem Bau heraus. Fehlt in `.env` ein Versandziel (alle
`<PRAEFIX>_*`-Werte leer), baut die Verwaltung nur lokal (`--dry-run`) und
meldet keinen Fehler. Jeder
Artikel kann gelöscht werden (die Datei und die Medien des Artikels wandern
nach `content/archiv/`); das Kästchen **Schreibschutz** schützt vor dem
Löschen. Der Installer legt keine systemd-Einheiten mehr an; CMS und
Überwachung starten mit `python3 bahnhof_start.py start`.

## Vorlagen und Layout

- `templates/base.html` — Seitengerüst mit dunklem Monospace-Inline-CSS und Fuß
- `templates/post.html` — Kopf und Text eines einzelnen Beitrags

Platzhalter sind `{{SITE_TITLE}}`, `{{MANIFEST}}`, `{{TITLE}}`, `{{CONTENT}}`,
`{{DATE}}`, `{{CATEGORY}}`, `{{PROJECT}}`, `{{AUTHOR}}`, `{{SUMMARY}}`,
`{{BODY}}`.

## Redaktionsregeln

`AGENTS.example.md` und `IDEAS.example.md` enthalten Beispielregeln und
Themenvorschläge für Agentenläufe, die Entwürfe vorbereiten. Grundregel: Ein
Agent setzt nur `status: "draft"`; veröffentlichen ist immer eine
menschliche Entscheidung.

## Sicherheit

- Nur Dateien mit `status: "published"` verlassen den Build.
- Markdown-Text wird HTML-maskiert; rohes HTML in einem Beitrag erscheint als
  Text.
- Zugangsdaten liegen in `.env` im Projektordner (`600`). Die Datei ist von
  git ausgenommen. Sie gehören weder ins Repository noch in Chats.
- Die erzeugten Seiten stellen keine externen Anfragen.

## Abwärtskompatibilität und Update

Neuere Versionen müssen ältere Daten und Exporte weiter lesen können:

- **Update:** Nur die Programmdateien ersetzen (`web_bahnhof.py`,
  `bahnhof_start.py`, `verwaltung.py`, `templates/`, `plugins/`,
  `admin-reset.py`, `admin-reset.sh`, `install_bahnhof.sh`). Daten bleiben
  unverändert: `sites.json`, `konfig.json`, `.env`, `content/`, `assets/`,
  `sites/`, `.cms-benutzer.json`, `.api-keys.json`, `.last_deploy_hash.*`.
  `install_bahnhof.sh` ist idempotent, überschreibt die `.env` nicht und legt
  keine systemd-Einheiten mehr an. Danach `python3 bahnhof_start.py restart`
  (oder direkt `python3 web_bahnhof.py --force`).
- **Exportformat:** `manifest.json` hat `format` und `version`
  (`EXPORT_VERSION`, derzeit `1`). Der Import liest jede Version von
  `EXPORT_MIN_VERSION` (derzeit `1`) bis `EXPORT_VERSION`; eine fehlende
  Versionsangabe gilt als `1`. Unbekannte Felder werden ignoriert, fehlende
  Felder mit Standardwerten gefüllt (Design `standard`, Plugin `static`,
  Präfix `SITE_NAME`, Navigation auch als einfache Namen). Ein Export mit
  höherer Version als das laufende Programm wird mit dem Hinweis „Bitte den
  Web-Bahnhof aktualisieren“ abgewiesen, nicht halb importiert.
- **Regel für neue Formate:** Wird das Exportformat geändert, `EXPORT_VERSION`
  erhöhen und die Import-Leser für alle älteren Versionen behalten;
  `EXPORT_MIN_VERSION` nur mit Begründung anheben. Alte `sites.json`-Formate
  (Liste oder `{"sites": [...]}`), fehlende Felder und alte `.env`-Namen
  (`DEPLOY_PROTOCOL` bei Präfix `STRATO`) bleiben lesbar; alte API-Keys ohne
  `ablauf` gelten als unbefristet.

## Lizenz

Copyright (C) 2026 Olav Surawski (o-valo).

AGPL-3.0-or-later — see [LICENSE](LICENSE). Powered by AI

This project was developed with the support of AI-assisted tools for the code
changes and the documentation. The code, the tests and the architecture
decisions come from a human being who is responsible for them; remaining
defects are the responsibility of the project.

The models used are not named. The tools used have no influence on the licence:
the project remains under AGPL-3.0-or-later (see [LICENSE](LICENSE)).

![Web-Bahnhof – Verwaltung (CMS) mit der Artikelliste](foto.jpg)
