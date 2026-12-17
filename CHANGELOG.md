# Änderungen

## 0.0.3 — 2026-12-17

Erste öffentliche Fassung.

- **Navigation bearbeiten:** Links in „Seiten & Navigation“ lassen sich jetzt
  bearbeiten (Titel und Adresse). Seitennamen werden aus der Eingabe
  normalisiert (auch Großbuchstaben/Umlaute); ein vorhandener Seitenname
  öffnet die Bearbeitung, statt HTTP 400 zu liefern. Ohne Versandziel in
  `.env` baut die Verwaltung nur lokal (`--dry-run`) statt Fehler zu melden. Versionsanzeige: `web_bahnhof.py --version` und
Kopfzeile des Verwaltungstools.

- **SFTP mit Passwort ohne `sshpass`:** Fehlt `sshpass`, bricht der Versand
  nicht mehr mit „sshpass fehlt“ ab. Stattdessen läuft der normale OpenSSH-Client
  (`sftp`/`ssh`) mit `SSH_ASKPASS`: ein temporäres Hilfsskript (Rechte 700,
  wird nach dem Lauf gelöscht) liest das Passwort aus der Umgebung. Das
  Passwort bleibt aus Kommandozeile und Protokoll heraus. Mit einem Test-`sftp`
  in leerem `PATH` geprüft; kein echter Strato-Upload.
- **Import:** „Website importieren“ kann ein Export-ZIP entweder als neue
  Website anlegen oder in eine bestehende Website importieren (Auswahl
  „In bestehende Website“; `content/` und `assets/` werden in deren Ordner
  übernommen, Eintrag/Präfix/Design bleiben). Bei neuer Website wird das
  Präfix automatisch passend gewählt: Export-Präfix, wenn Werte in der
  `.env` stehen, sonst vorhandenes Präfix aus der `.env` (z. B. `STRATO`),
  sonst `SITE_NAME`; eigene Auswahl im Formular möglich. Präfix jeder Website
  ist auf der Seite **Websites** änderbar.
- **`.env`/Ziel:** `STRATO_HOST` darf auch `sftp user@host` (wie in der Shell)
  heißen. Passwörter mit Sonderzeichen (`#`, `$`, `!`, `=`, führende
  Anführungszeichen) werden nicht mehr abgeschnitten oder als Kommentar
  gelesen; Anführungszeichen gelten nur, wenn sie den ganzen Wert umschließen.
  Fehlt das Seiten-Präfix, nennt die Meldung jetzt zusätzlich die in der
  `.env` vorhandenen Präfixe (z. B. `vorhanden: STRATO_*`). `.env.example` und
  Installer-Vorlage zeigen jetzt klar zwei Anmeldearten: Passwort (auch
  Einmal-Passwort von Strato) in `STRATO_PASSWORD`, `STRATO_KEY_PATH` nur als
  Dateipfad, keine Passphrase; genau eine Zeile ausfüllen, die andere leer
  lassen.
- **Live-Log beim Start:** `bahnhof_start.py start` und `restart` zeigen
  `.bahnhof.log` und `.deploy.log` live im Terminal (auch wenn der Bahnhof
  schon läuft); `Strg+C` beendet nur die Anzeige. `--kein-log` startet ohne
  Anzeige.

- Deploy: Passwort-Anmeldung für `ssh` und `sftp` über `<PREFIX>_PASSWORD`
  (z. B. `STRATO_PASSWORD`), auch mit Sonderzeichen und Leerzeichen; das
  Passwort geht per `sshpass -e` über die Umgebung und erscheint weder in der
  Kommandozeile noch im Protokoll. `KEY_PATH` bleibt als Alternative gültig:
  ohne `PASSWORD` gilt die bisherige Schlüssel-Anmeldung, bestehende `.env`
  und deren Ziel-Fingerprint bleiben unverändert.
- **Wichtig für SFTP mit Passwort:** `sftp -b` setzt von sich aus
  `BatchMode=yes`; ssh fragt dann nie nach dem Passwort, und `sshpass` konnte
  nicht greifen („Permission denied (password)"). Mit `PASSWORD` steht jetzt
  `-o BatchMode=no` in den Optionen. Getestet mit einem echten SFTP-Server
  (Passwort mit Leerzeichen, `$ # ! = '` und Umlaut), auch mit vorhandenen
  Ordnern und `STRATO_REMOTE_DIR=/`.
- Deploy: `STRATO_HOST` darf `user@host` oder `sftp://user@host` sein (wie in
  der Shell: `sftp user@host`); `STRATO_USER` bleibt dann leer. `host:port`
  wird ebenfalls erkannt.
- `.env`-Parsing: ` #` (Leerzeichen und Raute) beginnt ohne Anführungszeichen
  einen Kommentar; eine Raute mitten im Passwort bleibt Teil des Werts.
  Doppelte Anführungszeichen mit `\"`/`\\` werden sauber gelesen.
- **Logdatei:** `.deploy.log` enthält jetzt die komplette Ausgabe von
  `sftp`/`ssh` (stdout und stderr) und die Fehlermeldung bei Exit ungleich 0;
  `python3 web_bahnhof.py --log 80` zeigt die letzten Zeilen. Das Passwort
  wird im Protokoll nie genannt.
- **Ohne systemd:** neuer Python-Starter `bahnhof_start.py` mit
  `start`, `stop`, `restart`, `status`, `log` und `deploy` (CMS plus
  Python-Überwachung im Hintergrund, Logs `.bahnhof.log` und `.deploy.log`).
  Adresse und Port stehen in der `.env` (`BAHNHOF_HOST`, `BAHNHOF_PORT`);
  `--host`/`--port` haben Vorrang, fehlende Zeilen fallen auf `0.0.0.0`/`8090`
  zurück.
  `install_bahnhof.sh` legt keine systemd-Einheiten mehr an;
  `systemd-entfernen.sh` entfernt alte Benutzereinheiten (Stopp, Löschen,
  `daemon-reload`); `admin-reset.py` startet per `bahnhof_start.py restart`
  neu. `web_bahnhof.py` bleibt direkt per Python aufrufbar; alte `.env`-Dateien
  gelten unverändert weiter.
- Deploy: Die Hash-Prüfung schließt das nicht-geheime Ziel aus `.env` ein
  (Protokoll, Host, Port, Benutzer, Zielordner, Schlüsselpfad, URL; bei
  Passwort-Anmeldung die Anmeldeart, nie das Passwort). Eine geänderte `.env`
  löst damit einen neuen Upload aus (`--force` weiterhin möglich). Die
  Python-Überwachung in `bahnhof_start.py` beobachtet zusätzlich `.env`.
- Deploy robuster: `.env`-Parsing mit UTF-8-BOM, `export`, Anführungszeichen,
  `=` im Wert; relativer `KEY_PATH` gilt ab `.env`-Ordner/Heimat/Projekt;
  fehlender Schlüssel oder zu offene Rechte (nicht `600`) ergeben eine klare
  Meldung; `ssh`/`sftp` nicht-interaktiv mit Timeout, Host-Aufnahme
  (`accept-new`) und `IdentitiesOnly`; `sftp`-Batch quotet Pfade mit
  Leerzeichen.
- Protokoll zusätzlich in `.deploy.log` im Projektordner (letzte 256 KB)
  neben stdout. Fehlt einer Seite das `.env`-Präfix, nennt die Meldung jetzt
  den tatsächlichen Pfad der `.env` (vorher blieb er bei Aufruf ohne
  `--secrets` leer).
- Export/Import abwärtskompatibel: `manifest.json` trägt `version`
  (`EXPORT_VERSION = 1`); der Import liest fehlende Versionen (gilt als 1) und
  alle Versionen ab `EXPORT_MIN_VERSION = 1`, ignoriert unbekannte Felder,
  füllt fehlende Felder mit Standardwerten und normalisiert alte Navigation
  (auch als einfache Namen). Exporte mit höherer Version als das laufende
  Programm werden mit Hinweis auf ein Update abgewiesen. Update-Regeln und
  welche Dateien Daten sind, stehen im Abschnitt „Abwärtskompatibilität und
  Update“ der README.
- Artikel-Liste und gebaute Seiten zeigen Datum und Uhrzeit (aus der Datei);
  Entwürfe stehen oben, dann neuere Beiträge, ältere unten; gebaute Beiträge
  sind nach Datum und Uhrzeit sortiert.
- API-Keys mit optionalem Ablauf (unbefristet, 7/30/90 Tage, 1 Jahr); das
  Ablaufdatum steht in der Liste, abgelaufene Schlüssel werden abgewiesen.
- Vorschau im CMS: Knopf **Vorschau** auch in der Artikel-Liste und GET-fähige
Vorschau-Links (`/vorschau?site=…&datei=…`, `&ansicht=start|beitraege`,
`&seite=…`). Die Navigation bleibt in der Vorschau statt auf CMS-Pfade (404)
zu zeigen.
- Design-Vorlagen je Website: `templates/designs/*.css` (`standard`, `hell`,
  `zeitung`, `kontrast`), Feld `design` in `sites.json`, Auswahl im CMS unter
  **Websites** (Admin oder `websites_anlegen`; Vorschau sofort, Bau beim
  nächsten Lauf); Export nimmt die Vorlage als `design/NAME.css` mit, Import
  legt sie bei Bedarf unter `templates/designs/` an (sonst `standard` mit
  Hinweis).
- Export/Import für Projekte: Seite **Websites** im CMS; **Export** lädt ein
  ZIP mit `manifest.json` (Eintrag aus `sites.json` inkl. Navigation) sowie
  `content/` und `assets/`; **Website importieren** legt daraus eine neue
  Website unter `sites/NAME/content` und `sites/NAME/assets` an (Name
  überschreibbar, Präfix bei Konflikt `SITE_NAME`, Plugin fehlt → `static`).
  Schutz gegen Zip-Slip/Symlinks, Grenzen 200 MB / 5000 Dateien / 500 MB
  entpackt; Rechte `websites_anlegen`/`websites_loeschen` bzw. Admin.
- Medien-Upload per API: `POST /api/medien` (multipart/form-data: `site`,
  `artikel` oder `ordner`, Datei im Feld `medium`) mit API-Key; speichert in
  `assets/<Artikel>/` bzw. `assets/<Ordner>/`, antwortet mit `pfad`, `url`,
  `snippet` und `groesse` (max. 200 MB, erlaubte Typen wie im CMS).
- Navigation und eigene Seiten: `navigation` je Seite in `sites.json`
  (Seiten aus `<content>/seiten/<name>.md` → `/seiten/<name>.html`, externe
  Links mit `url`); CMS-Bereich **Seiten & Navigation** (Bearbeiten, neue
  Seite, neuer Link, verschieben, entfernen).
- Mehrere Ziele: `sites.json` (Name, Inhalt, Titel, Manifest, Plugin,
  `env_prefix`), `--site NAME` bzw. alle Seiten, `dist/<name>/`, Hash je Seite.
- Plugin-Schnittstelle `plugins/<name>.py` mit `senden(site, artikel, env, log)`;
  Beispiel `plugins/forum.py` (HTTP-JSON-Post mit optionalem Bearer-Token).
- Konfiguration: `konfig.json` (`env_datei`, `sites_datei`) mit relativen Pfaden
  ab Konfigordner oder absoluten Pfaden außerhalb des Projekts;
  `WEBAHNHOF_KONFIG` und `--konfig`; Vorlage `.env.example` im Repository
  (Kopie als `.env`, Werte mit dem `env_prefix` der Seite, z. B. `STRATO_`).
- Zugang und Rollen: Das Verwaltungstool verlangt eine Anmeldung (Benutzer +
  Passwort, PBKDF2-Hash in `.cms-benutzer.json`, Sitzungs-Cookie `wb_session`).
  **Admin** darf alles (Benutzer, API-Keys, Websites anlegen/löschen/benutzen);
  **Mitarbeiter** benutzen die zugewiesenen Websites (Artikel, Medien, Seiten &
  Navigation) und brauchen Haken `websites_anlegen`/`websites_loeschen` für
  Websites. CMS-Seiten **Benutzer** und **Websites**; CLI `--benutzer-anlegen`,
  `--benutzer-passwort`, `--benutzer-loeschen` (mit `--rolle`, `--websites`,
  `--websites-anlegen`, `--websites-loeschen`). Der Schalter `api_freigabe` ist
  nur in `konfig.json` änderbar, nie per API. `admin-reset.sh` (Bash, ruft
  `admin-reset.py` auf): setzt den Admin per CLI zurück (neues Passwort, Rolle
  admin, Neustart des CMS-Dienstes; im CMS nicht aufrufbar).
- API-Keys: Generator im Verwaltungstool (nur Hash in `.api-keys.json`),
  `POST /api/deploy` mit `Authorization: Bearer` oder `X-API-Key`;
  `POST /api/artikel` legt per JSON und API-Key einen Artikel an (Pflicht
  `site`, `title`; optional `body`, `date`, `category`, `project`, `author`,
  `summary`, `homepage`, `schreibschutz`, `datei`) und stößt den Bau/Versand
  an. Neue Artikel sind Entwürfe; Freigabe per API nur, wenn der Schalter
  `api_freigabe` in `konfig.json` auf `true` steht (Standard `false`: `published`
  wird ignoriert, vorhandene Dateien behalten ihren Status).
- Medien: Upload im CMS **je Artikel** (Bild, Video, Audio, PDF, ZIP, TXT;
  max. 200 MB) nach `assets/<Artikelname>/`, Baustein per „Hochladen und
  einfügen“ oder „Einfügen“; Markdown rendert Video/Audio als Abspieler und
  Datei-Links mit `download`; CMS liefert `/assets/…` für die Vorschau aus.
- CMS: Reiter je Seite, Knopf **Vorschau** (Beitragsseite ohne Speichern),
  **Löschen** verschiebt in `content/archiv/` samt den Medien des Artikels
  (`assets/<Artikelname>/` → `content/archiv/<Artikelname>/`), Kästchen
  **Schreibschutz** (`schreibschutz: "true"`) lehnt Löschen ab.
- Layout an das Ziel-Design angeglichen (dunkle Palette `#0f1115`/`#58a6ff`,
  Blockzitat mit Hintergrund, 720 px Breite) und Navigation `Start`/`Beiträge`
  in `base.html`; `{{MANIFEST}}` in der Fußzeile.
- `web_bahnhof.py`: Validator (YAML-Frontmatter), Freigabe-Filter
  (`draft`/`published`), Markdown-zu-HTML, Hash-Prüfung mit
  `.last_deploy_hash`, Ausspielen per `ssh`, `sftp` oder `local_mock` sowie
  `--dry-run`, `--force`, `--secrets`.
- Schutz vor parallelen Läufen: `flock` auf `.web_bahnhof.lock` (geprüft mit
  gleichzeitigem Watcher- und Handlauf).
- `install_bahnhof.sh`: legt Ordner und die Vorlage `.env` im Projektordner
  (Modus `600`) an; idempotent, ohne systemd-Einheiten. `systemd-entfernen.sh`
  entfernt alte systemd-Benutzereinheiten des Web-Bahnhofs.
- `templates/base.html` und `templates/post.html`: dunkles
  Monospace-Layout, Inline-CSS, keine externen Quellen. Der Kopf-Link nutzt
  `{{HOME}}`, damit Beitragsseiten zurück auf die Startseite zeigen.
- `beitraege/index.html`: eigene Übersichtsseite der veröffentlichten
  Beiträge (vorher 403/404 unter `/beitraege/`).
- Startseite: optionales Frontmatter-Feld `homepage: "true"` zeigt Beitrag
  (Titel, Zusammenfassung, Text) auf der Startseite statt der Manifest-Zeile.
- Markdown: eine geordnete Liste beginnt nur mit `1.`; andere Zahlen wie
  „4. Dezember 2026“ bleiben Text (vorher wurde daraus Punkt 1 einer Liste).
- `verwaltung.py`: kleines CMS im Browser (Liste, Neu, Bearbeiten,
  Kästchen „Freigegeben“); Speichern ruft den Web-Bahnhof per Python auf.
- `AGENTS.example.md`, `IDEAS.example.md`: Beispielregeln und
  Themenvorschläge für Agentenläufe.
- Getestet auf einem zweiten Rechner: Installer, Watcher (`bahnhof_start.py`),
  alle drei Protokolle, Hash-Sperre und Auslieferung über HTTP.
