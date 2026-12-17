"""Beispiel-Plugin: veröffentlichte Beiträge automatisch in ein Forum posten.

Schnittstelle jedes Plugins (Datei plugins/<name>.py):
  BESCHREIBUNG = "kurzer Text"
  senden(site, artikel, env, log) -> str | None

  site    : Eintrag aus sites.json (dict)
  artikel : Liste der veröffentlichten Beiträge (dicts mit slug, title, date,
            category, project, author, summary, body, body_html)
  env     : Werte aus .env mit dem Praefix der Seite, ohne Praefix
  log     : Funktion fuer Ausgaben

Plugin in sites.json eintragen: "plugin": "forum".
.env (Praefix der Seite, z. B. SITE_FORUM_...):
  URL      Zieladresse des Forums-API (z. B. https://forum.example/api/posts)
  TOKEN    optional: Bearer-Token fuer den Header Authorization
"""
import json
import urllib.request

BESCHREIBUNG = "Postet veröffentlichte Beiträge per HTTP-JSON in ein Forum."


def senden(site, artikel, env, log):
    url = env.get("URL", "").strip()
    if not url or "CHANGE_ME" in url:
        raise RuntimeError("URL fehlt in .env (Praefix %s_)" % site.get("env_prefix", ""))
    token = env.get("TOKEN", "").strip()
    gesendet = 0
    for a in artikel:
        daten = {
            "site": site.get("name"),
            "slug": a["slug"],
            "title": a["title"],
            "date": a["date"],
            "category": a["category"],
            "summary": a["summary"],
            "body": a["body"],
            "body_html": a["body_html"],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(daten, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        with urllib.request.urlopen(req, timeout=15) as r:
            log("  %s -> HTTP %d" % (a["slug"], r.status))
        gesendet += 1
    return "Forum: %d Beiträge gesendet." % gesendet
