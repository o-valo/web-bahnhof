# AGENTS.example.md — Redaktion (Beispiel)

Beispiel für Regeln an Agentenläufe in einem Web-Bahnhof-Projekt. Kopieren nach
`AGENTS.md` und die Projektliste an die eigene Sammlung anpassen.

## Status

- Agenten setzen `status` **niemals** auf `"published"`. Immer `"draft"`.
- Der Mensch setzt `published`. Nur `published` wird nach `dist/` gebaut und
  hochgeladen.
- Bestehende veröffentlichte Beiträge nicht ändern oder löschen.

## Themen

- Agenten schlagen selbstständig und abwechslungsreich Themen aus der eigenen
  Projektliste vor, zum Beispiel `Projekt-A`, `Projekt-B`, `Projekt-C`.
- Nicht immer dasselbe Projekt. Jüngste Beiträge in `content/` beachten.

## Ideen und Entwürfe

- `IDEAS.md` pflegen: jeweils 3 konkrete Artikel-Vorschläge, mit Titel, These
  und Projekt.
- Entwürfe anlegen als `content/YYYY-MM-DD-slug.md` (Datum = geplantes Datum).
- Frontmatter-Pflichtfelder: `title`, `date`, `category`, `project`, `author`,
  `status` (`draft`), `summary`.
- Offene Stellen im Text mit `[TODO Mensch: ...]` markieren, nicht selbst
  erfinden.
- Keine Fakten erfinden. Nur belegte Dinge aus der eigenen Doku verwenden.

## Prüfen

- Vorhandene Entwürfe nicht still überschreiben. Neuen Slug verwenden.
- Kein `commit`/`push`/Deploy durch Agenten.
- Keine Geheimnisse in Texte oder Dateien.
