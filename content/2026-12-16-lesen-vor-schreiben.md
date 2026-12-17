---
title: "Lesen vor Schreiben: ein Hash ist kein Verstehen"
date: "2026-12-16"
category: "Notizen"
project: "web-bahnhof"
author: "Web-Bahnhof Demo"
status: "published"
summary: "Warum ein Nachweis die Reihenfolge belegt, aber nicht den Inhalt."
---
# Lesen vor Schreiben

Ein Hash belegt die **Reihenfolge** der Dateiänderungen. Er belegt nicht, dass
der Inhalt verstanden wurde.

1. Erst lesen und den Stand sichern.
2. Dann schreiben.
3. Am Ende prüfen, was sich geändert hat.

```bash
python3 web_bahnhof.py --dry-run
```

Mehr zur Demo auf der [Startseite](../index.html).
