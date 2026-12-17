---
title: "Willkommen im Web-Bahnhof"
date: "2026-12-17"
category: "Demo"
project: "web-bahnhof"
author: "Web-Bahnhof Demo"
status: "published"
homepage: "true"
summary: "Demo-Startseite: Inhalte in Markdown, fertige Seite ohne Datenbank."
---
# Willkommen im Web-Bahnhof

Dies ist eine Demo-Seite für den **Web-Bahnhof**. Die Inhalte liegen als
Markdown-Dateien im Ordner `content/`. Der Web-Bahnhof baut daraus statische
HTML-Seiten und lädt sie auf den konfigurierten Webspace.

![Web-Bahnhof: Roboter in einer Bahnhofshalle](/assets/web-bahnhof.jpg)

## Was die Demo zeigt

- **Beiträge:** nur Dateien mit `status: "published"` werden gebaut.
- **Entwürfe:** `status: "draft"` bleibt aus dem Webroot heraus.
- **Seiten & Navigation:** Impressum, Datenschutz und Kontakt liegen unter
  `content/seiten/` und werden über `sites.json` eingebunden.
- **Mehrere Websites:** `sites.json` enthält zusätzlich die Demo-Seite
  `zweite-webseite` und das Forum.

## Ausprobieren

```bash
python3 web_bahnhof.py --dry-run
python3 bahnhof_start.py start
```

Das Verwaltungstool läuft danach auf Port `8090`. Ohne eingetragenes
Versandziel baut es nur lokal. Zugangsdaten stehen in `.env` (Vorlage:
`.env.example`).
