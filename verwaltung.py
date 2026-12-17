#!/usr/bin/env python3
"""Verwaltung (kleines CMS) fuer den Web-Bahnhof.

Nur Python-Standardbibliothek. Zeigt die Seiten aus sites.json, listet
content/*.md je Seite, legt Artikel an und bearbeitet sie. Freigabe per
Kästchen (status "published"); beim Speichern läuft danach
web_bahnhof.py --site <seite> (Bau + Versand an das Ziel/Plugin).

Aufruf: python3 verwaltung.py [--host 0.0.0.0] [--port 8090]
"""
import argparse
import email.parser
import getpass
import hashlib
import hmac
import html
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from datetime import date as _date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import web_bahnhof as wb  # noqa: E402

DATEI_MUSTER = re.compile(r"^[A-Za-z0-9_.-]+\.md$")
MEDIEN_MUSTER = re.compile(r"^[A-Za-z0-9_.-]+$")
ERLAUBTE_MEDIEN = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".mp4", ".webm", ".ogv", ".mov",
    ".mp3", ".ogg", ".wav",
    ".pdf", ".zip", ".txt",
}
MAX_MEDIA_BYTES = 200 * 1024 * 1024
MAX_IMPORT_BYTES = 200 * 1024 * 1024
MAX_IMPORT_ENTRIES = 5000
MAX_IMPORT_TOTAL = 500 * 1024 * 1024
EXPORT_FORMAT = "web-bahnhof-export"
EXPORT_VERSION = 1       # Version, die projekt_export schreibt
EXPORT_MIN_VERSION = 1   # aelteste Version, die projekt_import noch liest
API_KEYS_FILE = ROOT / ".api-keys.json"


def esc(s):
    return html.escape(str(s), quote=True)


def slugify(text):
    s = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "artikel"


def seiten_alle():
    return wb.load_sites()


def seiten():
    user = aktueller_benutzer()
    liste = seiten_alle()
    if user is None or ist_admin(user):
        return liste
    return [s for s in liste if website_erlaubt(user, s["name"])]


def seite_waehlen(name):
    liste = seiten()
    if not liste:
        return None
    if not name:
        return liste[0]
    for s in liste:
        if s["name"] == name:
            return s
    return None


def content_dir(site):
    return ROOT / site["content"]


def assets_dir(site):
    return ROOT / site["assets"]


# ---------- Seiten und Navigation ----------

def sites_datei():
    return wb.load_konfig()["sites_datei"]


def sites_roh_lesen():
    p = sites_datei()
    if not p.is_file():
        return {"sites": []}
    daten = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(daten, list):
        daten = {"sites": daten}
    if not isinstance(daten, dict):
        return {"sites": []}
    if not isinstance(daten.get("sites"), list):
        daten["sites"] = []
    return daten


def sites_roh_schreiben(daten):
    p = sites_datei()
    p.write_text(json.dumps(daten, ensure_ascii=False, indent=2) + "\n",
                 encoding="utf-8")


def nav_liste(site_name):
    daten = sites_roh_lesen()
    for s in daten.get("sites", []):
        if isinstance(s, dict) and s.get("name") == site_name:
            return wb.seiten_namen(s)
    return []


def nav_aendern(site_name, aenderung):
    """Ruft aenderung(nav) mit der Navigationsliste auf und schreibt sites.json."""
    daten = sites_roh_lesen()
    for s in daten.get("sites", []):
        if isinstance(s, dict) and s.get("name") == site_name:
            nav = list(s.get("navigation") or [])
            aenderung(nav)
            if nav:
                s["navigation"] = nav
            else:
                s.pop("navigation", None)
            sites_roh_schreiben(daten)
            return True
    return False


def seiten_datei(site, name):
    return content_dir(site) / "seiten" / (name + ".md")


def seite_speichern(site, name, titel, body):
    if not wb.SEITEN_NAME.match(name):
        return "Seitenname ungl\u00fcltig (nur a-z, 0-9, _ und -)."
    titel = titel.strip()
    if not titel:
        return "Titel fehlt."
    d = content_dir(site) / "seiten"
    d.mkdir(parents=True, exist_ok=True)
    kopf = '---\ntitle: "%s"\n---\n' % titel.replace('"', "'").replace("\n", " ")
    body = body.replace("\r\n", "\n").strip("\n")
    (d / (name + ".md")).write_text(kopf + body + "\n", encoding="utf-8")
    return None


def artikel_ordner(datei):
    """Unterordner in assets/ je Artikel (Artikelname ohne .md)."""
    return datei[:-3] if datei.endswith(".md") else datei


def medien_liste(site, ordner):
    d = assets_dir(site) / ordner
    if not MEDIEN_MUSTER.match(ordner) or not d.is_dir():
        return []
    aus = []
    for p in sorted(d.iterdir()):
        if p.is_file() and MEDIEN_MUSTER.match(p.name):
            aus.append({"name": p.name, "pfad": "%s/%s" % (ordner, p.name),
                        "groesse": p.stat().st_size})
    return aus


def medien_snippet(pfad):
    name = pfad.rsplit("/", 1)[-1]
    endung = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if endung in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"):
        return "![Bild](/assets/%s)" % pfad
    if endung in (".mp4", ".webm", ".ogv", ".mov", ".mp3", ".ogg", ".wav"):
        return "![Video/Audio](/assets/%s)" % pfad
    return "[%s herunterladen](/assets/%s)" % (name, pfad)


def medium_speichern(site, ordner, dateiname, daten):
    """Legt eine Datei im Medienordner des Artikels ab; gibt pfad zurueck."""
    name = Path(dateiname).name.strip()
    if not MEDIEN_MUSTER.match(name):
        return None, "Dateiname ungl\u00fcltig."
    endung = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    if endung not in ERLAUBTE_MEDIEN:
        return None, "Dateityp nicht erlaubt: %s" % (endung or "(keiner)")
    if len(daten) > MAX_MEDIA_BYTES:
        return None, "Datei zu gro\u00df (max. 200 MB)."
    if not MEDIEN_MUSTER.match(ordner):
        return None, "Artikelordner ungl\u00fcltig."
    d = assets_dir(site) / ordner
    d.mkdir(parents=True, exist_ok=True)
    stamm = name[: len(name) - len(endung)]
    ziel = d / name
    n = 2
    while ziel.exists():
        ziel = d / ("%s-%d%s" % (stamm, n, endung))
        n += 1
    ziel.write_bytes(daten)
    return "%s/%s" % (ordner, ziel.name), None


def liste_artikel(site):
    out = []
    d = content_dir(site)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.md"), reverse=True):
        raw = p.read_text(encoding="utf-8")
        meta, body = wb.parse_frontmatter(raw)
        meta = meta or {}
        try:
            stempel = p.stat().st_mtime
        except OSError:
            stempel = 0.0
        out.append({
            "datei": p.name,
            "titel": meta.get("title", "(ohne Titel)"),
            "datum": meta.get("date", ""),
            "stempel": stempel,
            "zeit": time.strftime("%Y-%m-%d %H:%M", time.localtime(stempel)),
            "status": meta.get("status", "draft"),
            "homepage": str(meta.get("homepage", "")).lower() in ("true", "1", "yes"),
            "schutz": str(meta.get("schreibschutz", "")).lower() in ("true", "1", "yes"),
            "medien": len(medien_liste(site, artikel_ordner(p.name))),
        })
    # Entwuerfe oben, danach neueste zuerst (Dateizeit), aeltere unten.
    out.sort(key=lambda a: (0 if a["status"] != "published" else 1,
                            -a["stempel"], a["datei"]))
    return out


def artikel_lesen(site, datei):
    p = content_dir(site) / datei
    if not DATEI_MUSTER.match(datei) or not p.is_file():
        return None
    raw = p.read_text(encoding="utf-8")
    meta, body = wb.parse_frontmatter(raw)
    meta = meta or {}
    return {
        "site": site["name"],
        "datei": datei,
        "title": meta.get("title", ""),
        "date": meta.get("date", ""),
        "category": meta.get("category", ""),
        "project": meta.get("project", ""),
        "author": meta.get("author", ""),
        "summary": meta.get("summary", ""),
        "homepage": str(meta.get("homepage", "")).lower() in ("true", "1", "yes"),
        "schreibschutz": str(meta.get("schreibschutz", "")).lower() in ("true", "1", "yes"),
        "published": meta.get("status", "draft") == "published",
        "zeit": time.strftime("%H:%M", time.localtime(p.stat().st_mtime)),
        "body": (body or "").strip("\n"),
    }


def artikel_schreiben(site, daten, neue_datei):
    d = content_dir(site)
    titel = daten.get("title", "").strip()
    datum = daten.get("date", "").strip() or _date.today().isoformat()
    if not titel:
        return None, "Titel fehlt."
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", datum):
        return None, "Datum muss YYYY-MM-DD sein."
    if neue_datei:
        stamm = "%s-%s" % (datum, slugify(titel))
        name = stamm + ".md"
        n = 2
        while (d / name).exists():
            name = "%s-%d.md" % (stamm, n)
            n += 1
    else:
        name = daten.get("datei", "")
        if not DATEI_MUSTER.match(name) or not (d / name).is_file():
            return None, "Artikeldatei nicht gefunden."
    felder = [
        ("title", titel),
        ("date", datum),
        ("category", daten.get("category", "").strip() or "Allgemein"),
        ("project", daten.get("project", "").strip() or site["name"]),
        ("author", daten.get("author", "").strip() or site["name"]),
        ("status", "published" if daten.get("freigegeben") else "draft"),
        ("summary", daten.get("summary", "").strip()),
    ]
    if daten.get("homepage"):
        felder.append(("homepage", "true"))
    if daten.get("schreibschutz"):
        felder.append(("schreibschutz", "true"))
    kopf = "---\n" + "".join(
        '%s: "%s"\n' % (k, v.replace('"', "'").replace("\n", " "))
        for k, v in felder) + "---\n"
    body = daten.get("body", "").replace("\r\n", "\n").strip("\n")
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(kopf + body + "\n", encoding="utf-8")
    return name, None


def artikel_loeschen(site, datei):
    """Verschiebt einen Artikel ins Archiv, wenn kein Schreibschutz gesetzt ist."""
    d = content_dir(site)
    p = d / datei
    if not DATEI_MUSTER.match(datei) or not p.is_file():
        return None, "Artikel nicht gefunden."
    meta, _ = wb.parse_frontmatter(p.read_text(encoding="utf-8"))
    if meta and str(meta.get("schreibschutz", "")).lower() in ("true", "1", "yes"):
        return None, "Schreibschutz gesetzt – Löschen abgelehnt."
    archiv = d / "archiv"
    archiv.mkdir(exist_ok=True)
    ziel = archiv / datei
    if ziel.exists():
        ziel = archiv / ("%s.%s" % (datei, _date.today().isoformat()))
    p.replace(ziel)
    # Medien des Artikels gehören zum Artikel: mit ins Archiv verschieben,
    # damit sie nicht weiter veröffentlicht werden.
    ordner = artikel_ordner(datei)
    medien = assets_dir(site) / ordner
    if medien.is_dir():
        mziel = archiv / ordner
        n = 2
        while mziel.exists():
            mziel = archiv / ("%s-%d" % (ordner, n))
            n += 1
        medien.replace(mziel)
    return datei, None


VORSCHAU_BANNER = '<p class="meta">Vorschau – Navigation bleibt in der Vorschau.</p>\n'


def vorschau_nav(site, aktiv):
    """Navigation der Vorschau: Start, Beiträge, eigene Seiten bleiben im CMS."""
    basis = "/vorschau?site=%s" % quote(site["name"], safe="")

    def a(href, text, key, extra=""):
        klasse = ' class="an"' if key == aktiv else ""
        return '<a href="%s"%s%s>%s</a>' % (esc(href), klasse, extra, esc(text))

    teile = [a(basis + "&ansicht=start", "Start", "start"),
             a(basis + "&ansicht=beitraege", "Beiträge", "beitraege")]
    for e in wb.seiten_namen(site):
        if e.get("url"):
            teile.append(a(e["url"], e["titel"], "",
                           ' target="_blank" rel="noopener"'))
        else:
            teile.append(a(basis + "&seite=" + quote(e["seite"], safe=""),
                           e["titel"], "seite:" + e["seite"]))
    return "\n      ".join(teile)


def vorschau_posts(site):
    """Veröffentlichte Beiträge für Vorschau-Start und -Liste (wie build)."""
    out = []
    d = content_dir(site)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.md")):
        try:
            raw = p.read_text(encoding="utf-8")
        except OSError:
            continue
        meta, body = wb.parse_frontmatter(raw)
        if wb.validate(meta):
            continue
        if meta.get("status") != "published":
            continue
        meta["_body"] = body
        meta["_slug"] = wb.slug_of(p)
        meta["_datei"] = p.name
        meta["_stempel"] = p.stat().st_mtime
        out.append(meta)
    out.sort(key=lambda m: (m["date"], m["_stempel"], m["_slug"]), reverse=True)
    return out


def vorschau_zeit(m):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(m["_stempel"]))


def vorschau_artikel_link(site, datei):
    return "/vorschau?site=%s&datei=%s" % (
        quote(site["name"], safe=""), quote(datei, safe=""))


def vorschau_seite(site, content_html, aktiv, seiten_titel):
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    return wb.fill(base, {
        "NAV": vorschau_nav(site, aktiv),
        "SITE_TITLE": wb.esc(site["titel"]),
        "MANIFEST": wb.esc(site["manifest"]),
        "TITLE": wb.esc(seiten_titel),
        "CONTENT": VORSCHAU_BANNER + content_html,
        "DESIGN_CSS": wb.design_css(site.get("design")),
    })


def vorschau_start_html(site):
    posts = vorschau_posts(site)
    items = []
    for m in posts:
        items.append(
            '<li><a href="%s">%s</a> '
            '<span class="meta">%s · %s</span><br>'
            '<span class="meta">%s</span></li>' % (
                vorschau_artikel_link(site, m["_datei"]), esc(m["title"]),
                esc(vorschau_zeit(m)), esc(m["category"]), esc(m["summary"])))
    if not items:
        items.append("<li><em>Noch keine veröffentlichten Beiträge.</em></li>")
    home_body = None
    for m in posts:
        if str(m.get("homepage", "")).strip().lower() in ("true", "1", "yes"):
            home_body = (
                "<h1>%s</h1>\n<p class=\"subtitle\">%s</p>\n%s" % (
                    esc(m["title"]), esc(m["summary"]),
                    wb.markdown_to_html(m["_body"])))
            break
    if home_body is not None:
        lead = "<article class=\"homepage\">\n%s\n</article>" % home_body
    else:
        lead = "<section class=\"manifest\"><p>%s</p></section>" % esc(site["manifest"])
    content = ("%s\n<h2>Beiträge</h2>\n<ul class=\"posts\">\n%s\n</ul>"
               % (lead, "\n".join(items)))
    return vorschau_seite(site, content, "start", "Manifest")


def vorschau_beitraege_html(site):
    posts = vorschau_posts(site)
    items = []
    for m in posts:
        items.append(
            '<li><a href="%s">%s</a> '
            '<span class="meta">%s · %s</span><br>'
            '<span class="meta">%s</span></li>' % (
                vorschau_artikel_link(site, m["_datei"]), esc(m["title"]),
                esc(vorschau_zeit(m)), esc(m["category"]), esc(m["summary"])))
    if not items:
        items.append("<li><em>Noch keine veröffentlichten Beiträge.</em></li>")
    content = "<h1>Beiträge</h1>\n<ul class=\"posts\">\n%s\n</ul>" % "\n".join(items)
    return vorschau_seite(site, content, "beitraege", "Beiträge")


def vorschau_seite_html(site, name):
    titel, body = wb.seite_lesen(content_dir(site), name)
    if not titel:
        for e in wb.seiten_namen(site):
            if e.get("seite") == name:
                titel = e["titel"]
                break
    titel = titel or name
    content = ('<article class="seite">\n<h1>%s</h1>\n%s\n</article>' % (
        esc(titel), wb.markdown_to_html(body)))
    return vorschau_seite(site, content, "seite:" + name, titel)


def vorschau_html(site, daten):
    """Baut die Beitragsseite wie web_bahnhof.py, ohne zu speichern."""
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    post_tpl = (ROOT / "templates" / "post.html").read_text(encoding="utf-8")
    titel = daten.get("title", "").strip() or "(ohne Titel)"
    datum = daten.get("date", "").strip() or _date.today().isoformat()
    if daten.get("zeit"):
        datum = "%s %s" % (datum, daten["zeit"])
    summary = daten.get("summary", "").strip()
    content_html = wb.fill(post_tpl, {
        "TITLE": wb.esc(titel),
        "DATE": wb.esc(datum),
        "CATEGORY": wb.esc(daten.get("category", "").strip() or "Allgemein"),
        "PROJECT": wb.esc(daten.get("project", "").strip() or site["name"]),
        "AUTHOR": wb.esc(daten.get("author", "").strip() or site["name"]),
        "SUMMARY": wb.esc(summary),
        "BODY": wb.markdown_to_html(daten.get("body", "")),
    })
    return wb.fill(base, {
        "NAV": vorschau_nav(site, "beitraege"),
        "SITE_TITLE": wb.esc(site["titel"]),
        "MANIFEST": wb.esc(site["manifest"]),
        "TITLE": wb.esc(titel) + " (Vorschau)",
        "CONTENT": VORSCHAU_BANNER + content_html,
        "DESIGN_CSS": wb.design_css(site.get("design")),
    })


def bahnhof_lauf(site_name):
    """Baut die Seite. Ohne Versandziel nur lokaler Bau (--dry-run), damit
    Speichern im CMS ohne Strato-Zugang nicht als Fehler erscheint."""
    args = [sys.executable, str(ROOT / "web_bahnhof.py"), "--site", site_name]
    try:
        konfig = wb.load_konfig()
        roh = wb.load_secrets(konfig["env_datei"])
        site = next((s for s in wb.load_sites()
                     if s.get("name") == site_name), None)
        if site is not None and site.get("plugin", "static") == "static":
            env = wb.site_env(roh, site["env_prefix"])
            if not any(str(env.get(k, "")).strip()
                       for k in ("PROTOCOL", "HOST", "REMOTE_DIR", "URL")):
                args.append("--dry-run")
    except Exception:
        pass
    r = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


# ---------- API-Schluessel ----------

def _key_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def api_keys_lesen():
    if not API_KEYS_FILE.is_file():
        return []
    try:
        daten = json.loads(API_KEYS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    return daten if isinstance(daten, list) else []


def api_keys_schreiben(liste):
    API_KEYS_FILE.write_text(json.dumps(liste, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    try:
        os.chmod(API_KEYS_FILE, 0o600)
    except OSError:
        pass


def api_key_neu(label, tage=None):
    token = "wb_" + secrets.token_urlsafe(24)
    eintrag = {
        "id": secrets.token_hex(4),
        "label": (label or "").strip()[:60] or "ohne Namen",
        "prefix": token[:11],
        "hash": _key_hash(token),
        "erstellt": _date.today().isoformat(),
    }
    if tage:
        try:
            tage = int(tage)
        except (TypeError, ValueError):
            tage = 0
        if tage > 0:
            eintrag["ablauf"] = (_date.today() + timedelta(days=tage)).isoformat()
    liste = api_keys_lesen()
    liste.append(eintrag)
    api_keys_schreiben(liste)
    return eintrag, token


def api_key_abgelaufen(k):
    ablauf = str(k.get("ablauf", "")).strip()
    if not ablauf:
        return False
    try:
        return _date.fromisoformat(ablauf) < _date.today()
    except ValueError:
        return True


def api_key_pruefen(token):
    if not token:
        return None
    h = _key_hash(token.strip())
    for k in api_keys_lesen():
        if hmac.compare_digest(h, str(k.get("hash", ""))):
            if api_key_abgelaufen(k):
                return None
            return k
    return None


def api_key_entfernen(kid):
    liste = api_keys_lesen()
    neu = [k for k in liste if k.get("id") != kid]
    if len(neu) == len(liste):
        return False
    api_keys_schreiben(neu)
    return True


# ---------- Zugang (Benutzer und Sitzung) ----------

BENUTZER_FILE = ROOT / ".cms-benutzer.json"
PASSWORT_ITER = 200_000
SESSION_TTL = 12 * 3600
SESSIONS = {}
SESSIONS_LOCK = threading.Lock()
BENUTZER_MUSTER = re.compile(r"^[A-Za-z0-9_.-]{2,32}$")


def _passwort_ableiten(passwort, salt, iter_):
    return hashlib.pbkdf2_hmac("sha256", passwort.encode("utf-8"),
                                salt, int(iter_))


def benutzer_lesen():
    if not BENUTZER_FILE.is_file():
        return []
    try:
        daten = json.loads(BENUTZER_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(daten, dict):
        daten = daten.get("benutzer", [])
    if not isinstance(daten, list):
        return []
    return [b for b in daten if isinstance(b, dict) and b.get("name")]


def benutzer_schreiben(liste):
    BENUTZER_FILE.write_text(json.dumps(liste, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    try:
        os.chmod(BENUTZER_FILE, 0o600)
    except OSError:
        pass


def benutzer_finden(name):
    name = (name or "").strip()
    for b in benutzer_lesen():
        if str(b.get("name", "")).lower() == name.lower():
            return b
    return None


def _passwort_satz(passwort):
    salt = secrets.token_bytes(16)
    h = _passwort_ableiten(passwort, salt, PASSWORT_ITER)
    return {"salt": salt.hex(), "hash": h.hex(), "iter": PASSWORT_ITER}


def _rechte_felder(rolle, websites=None, anlegen=False, loeschen=False):
    if rolle == "admin":
        return {"rolle": "admin", "websites": ["*"],
                "websites_anlegen": True, "websites_loeschen": True}
    if websites is None:
        websites = ["*"]
    if isinstance(websites, str):
        websites = [w.strip() for w in websites.split(",") if w.strip()]
    return {"rolle": "mitarbeiter", "websites": list(websites),
            "websites_anlegen": bool(anlegen), "websites_loeschen": bool(loeschen)}


def benutzer_anlegen(name, passwort, rolle="mitarbeiter", websites=None,
                     anlegen=False, loeschen=False):
    name = (name or "").strip()
    if not BENUTZER_MUSTER.match(name):
        return "Name ungueltig (2-32 Zeichen: a-z, A-Z, 0-9, _ . -)."
    if len(passwort or "") < 8:
        return "Passwort zu kurz (mindestens 8 Zeichen)."
    if benutzer_finden(name) is not None:
        return "Name schon vergeben: %s" % name
    liste = benutzer_lesen()
    eintrag = {"name": name, "erstellt": _date.today().isoformat()}
    eintrag.update(_rechte_felder(rolle, websites, anlegen, loeschen))
    eintrag.update(_passwort_satz(passwort))
    liste.append(eintrag)
    benutzer_schreiben(liste)
    return None


def benutzer_rechte_setzen(name, rolle="mitarbeiter", websites=None,
                            anlegen=False, loeschen=False):
    liste = benutzer_lesen()
    for b in liste:
        if str(b.get("name", "")).lower() == (name or "").strip().lower():
            if b.get("rolle") == "admin" and rolle != "admin":
                if sum(1 for x in liste if x.get("rolle") == "admin") <= 1:
                    return "Mindestens ein Admin muss bleiben."
            b.update(_rechte_felder(rolle, websites, anlegen, loeschen))
            benutzer_schreiben(liste)
            return None
    return "Benutzer nicht gefunden: %s" % name


def benutzer_passwort_setzen(name, passwort):
    name = (name or "").strip()
    if len(passwort or "") < 8:
        return "Passwort zu kurz (mindestens 8 Zeichen)."
    liste = benutzer_lesen()
    for b in liste:
        if str(b.get("name", "")).lower() == name.lower():
            b.update(_passwort_satz(passwort))
            benutzer_schreiben(liste)
            return None
    return "Benutzer nicht gefunden: %s" % name


def benutzer_entfernen(name):
    name = (name or "").strip().lower()
    liste = benutzer_lesen()
    neu = [b for b in liste if str(b.get("name", "")).lower() != name]
    if len(neu) == len(liste):
        return False
    benutzer_schreiben(neu)
    return True


def benutzer_pruefen(name, passwort):
    b = benutzer_finden(name)
    if b is None or not passwort:
        return None
    try:
        salt = bytes.fromhex(b["salt"])
        soll = bytes.fromhex(b["hash"])
        it = int(b.get("iter", PASSWORT_ITER))
    except Exception:
        return None
    ist = _passwort_ableiten(passwort, salt, it)
    if hmac.compare_digest(ist, soll):
        return b
    return None


def session_neu(name):
    token = secrets.token_urlsafe(32)
    jetzt = time.time()
    with SESSIONS_LOCK:
        for t in [t for t, w in SESSIONS.items() if w[0] <= jetzt]:
            SESSIONS.pop(t, None)
        SESSIONS[token] = (jetzt + SESSION_TTL, name)
    return token


def session_name(token):
    if not token:
        return ""
    with SESSIONS_LOCK:
        wert = SESSIONS.get(token)
        if wert is None:
            return ""
        if wert[0] <= time.time():
            SESSIONS.pop(token, None)
            return ""
        return wert[1]


def session_ende(token):
    if token:
        with SESSIONS_LOCK:
            SESSIONS.pop(token, None)


_ANFRAGE = threading.local()


def aktueller_benutzer():
    return getattr(_ANFRAGE, "benutzer", None)


def ist_admin(b):
    return bool(b) and b.get("rolle") == "admin"


def website_erlaubt(b, name):
    if ist_admin(b):
        return True
    if not b:
        return False
    wl = b.get("websites") or []
    return "*" in wl or name in wl


def darf_anlegen(b):
    return ist_admin(b) or bool(b and b.get("websites_anlegen"))


def darf_loeschen(b):
    return ist_admin(b) or bool(b and b.get("websites_loeschen"))


SEITE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Web-Bahnhof – Verwaltung</title>
<style>
  :root { color-scheme: dark; }
  body { font: 15px/1.45 system-ui, sans-serif; margin: 0; background: #14161a; color: #e6e6e6; }
  header { padding: 16px 24px; border-bottom: 1px solid #2b2f36; background: #191c21; }
  header h1 { font-size: 18px; margin: 0 0 3px; }
  header small { color: #8b929c; }
  main { padding: 16px 24px 60px; max-width: 980px; }
  a { color: #4b8bff; }
  .reiter { display: flex; gap: 6px; margin: 0 0 14px; flex-wrap: wrap; align-items: center; }
  .reiter a { padding: 7px 14px; border-radius: 8px; border: 1px solid #2b2f36;
              background: #1a1d23; color: #b5bcc6; text-decoration: none; font-size: 14px; }
  .reiter a.an { background: #4b8bff; border-color: #4b8bff; color: #fff; }
  .reiter .klein { color: #8b929c; font-size: 12px; margin-left: 4px; }
  .knopf { display: inline-block; padding: 8px 14px; border-radius: 6px; border: 1px solid #2b2f36;
           background: #23272e; color: #e6e6e6; text-decoration: none; font: inherit; cursor: pointer; }
  .knopf.an { background: #4b8bff; border-color: #4b8bff; color: #fff; }
  .zeile { display: flex; justify-content: space-between; align-items: center; gap: 12px;
           border: 1px solid #2b2f36; border-radius: 8px; padding: 10px 14px; margin-bottom: 8px; background: #1a1d23; }
  .titel { font-weight: 600; }
  .meta { color: #8b929c; font-size: 12px; }
  .frei { color: #8fd18f; border: 1px solid #3d6b3d; border-radius: 4px; padding: 1px 6px; font-size: 12px; }
  .entwurf { color: #d1b98f; border: 1px solid #6b5a3d; border-radius: 4px; padding: 1px 6px; font-size: 12px; }
  form.editor label { display: block; margin: 10px 0 3px; color: #b5bcc6; font-size: 13px; }
  form.editor input[type=text], form.editor input[type=date], form.editor textarea {
    width: 100%; box-sizing: border-box; background: #101215; color: #e6e6e6;
    border: 1px solid #333941; border-radius: 6px; padding: 8px 10px; font: inherit; }
  form.editor textarea { min-height: 280px; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; }
  .feld { display: flex; gap: 20px; align-items: center; flex-wrap: wrap; margin: 12px 0; }
  .feld label { display: inline-flex; gap: 7px; align-items: center; margin: 0; color: #e6e6e6; font-size: 14px; }
  .feld input[type=checkbox] { width: 17px; height: 17px; }
  pre.log { background: #101215; border: 1px solid #2b2f36; padding: 10px 12px; border-radius: 6px;
            white-space: pre-wrap; font-size: 12px; color: #b5bcc6; }
  .fehler { border-left: 3px solid #c66; padding: 6px 10px; margin: 10px 0; }
  h3 { font-size: 15px; margin: 22px 0 8px; color: #b5bcc6; }
  code.snippet { background: #101215; padding: 2px 6px; border-radius: 4px; font-size: 12px; color: #8fd18f; }
  .hinweis { border-left: 3px solid #4b8bff; padding: 6px 10px; margin: 10px 0; }
  .feldtext { background: #101215; color: #e6e6e6; border: 1px solid #333941;
              border-radius: 6px; padding: 6px 8px; font: inherit; }
  header .abmelden { float: right; text-align: right; color: #8b929c; font-size: 12px; }
</style>
</head>
<body>
<header>
  <form method="post" action="/logout" class="abmelden"><span>__BENUTZER__</span> <button class="knopf" type="submit">Abmelden</button></form>
  <h1>Web-Bahnhof – Verwaltung <span style="font-size:12px;color:#8b929c;font-weight:400">v__VERSION__</span></h1>
  <small>Artikel schreiben, Freigabe per Kästchen, Abgabe an den Web-Bahnhof</small>
</header>
<main>
__INHALT__
</main>
</body>
</html>
"""


def seite(inhalt):
    user = aktueller_benutzer()
    name = esc(user.get("name", "")) if user else ""
    return (SEITE.replace("__VERSION__", wb.__version__)
            .replace("__BENUTZER__", name)
            .replace("__INHALT__", inhalt))


ANMELDUNG = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Web-Bahnhof – Anmeldung</title>
<style>
  :root { color-scheme: dark; }
  body { font: 15px/1.45 system-ui, sans-serif; margin: 0; background: #14161a; color: #e6e6e6; }
  main { max-width: 420px; margin: 12vh auto 0; padding: 0 20px; }
  h1 { font-size: 18px; margin: 0 0 14px; }
  label { display: block; margin: 0 0 4px; color: #b5bcc6; font-size: 13px; }
  input[type=password], input[type=text] { width: 100%; box-sizing: border-box; background: #101215; color: #e6e6e6;
    border: 1px solid #333941; border-radius: 6px; padding: 9px 10px; font: inherit; }
  .knopf { display: inline-block; padding: 8px 14px; border-radius: 6px; border: 1px solid #2b2f36;
           background: #4b8bff; color: #fff; font: inherit; cursor: pointer; margin-top: 12px; }
  .fehler { border-left: 3px solid #c66; padding: 6px 10px; margin: 10px 0; }
  .meta { color: #8b929c; font-size: 12px; margin-top: 16px; }
  code { background: #101215; padding: 1px 5px; border-radius: 4px; }
</style>
</head>
<body>
<main>
<h1>Web-Bahnhof – Verwaltung</h1>
__INHALT__
</main>
</body>
</html>
"""


def login_html(next_pfad="/", fehler=""):
    if not next_pfad.startswith("/") or next_pfad.startswith("//"):
        next_pfad = "/"
    if not benutzer_lesen():
        innen = ('<div class="fehler">Kein Zugang eingerichtet. Auf dem Host '
                 '<code>python3 verwaltung.py --benutzer-anlegen NAME</code> '
                 'ausführen.</div>')
        return ANMELDUNG.replace("__INHALT__", innen)
    teile = []
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    teile.append(
        '<form method="post" action="/login">'
        '<input type="hidden" name="next" value="%s">'
        '<label for="bn">Benutzer</label>'
        '<input type="text" id="bn" name="name" autofocus autocomplete="username">'
        '<label for="pw" style="margin-top:10px">Passwort</label>'
        '<input type="password" id="pw" name="passwort" autocomplete="current-password">'
        '<br><button class="knopf" type="submit">Anmelden</button>'
        '</form>' % esc(next_pfad))
    teile.append('<p class="meta">Zugang nur für die Redaktion.</p>')
    return ANMELDUNG.replace("__INHALT__", "\n".join(teile))


def _rechte_formular(b=None):
    b = b or {}
    rolle = b.get("rolle", "mitarbeiter")
    wl = b.get("websites", ["*"])
    teile = ['<label>Rolle <select name="rolle" class="feldtext">'
             '<option value="mitarbeiter"%s>Mitarbeiter</option>'
             '<option value="admin"%s>Admin</option></select></label>'
             % (" selected" if rolle != "admin" else "",
                " selected" if rolle == "admin" else "")]
    for s in seiten_alle():
        w = s["name"]
        teile.append('<label><input type="checkbox" name="websites" value="%s"%s> %s</label>'
                     % (esc(w), " checked" if ("*" in wl or w in wl) else "", esc(w)))
    teile.append('<label><input type="checkbox" name="websites_alle" value="1"%s> alle Websites (auch neue)</label>'
                 % (" checked" if "*" in wl else ""))
    teile.append('<label><input type="checkbox" name="websites_anlegen" value="1"%s> Websites anlegen</label>'
                 % (" checked" if b.get("websites_anlegen") else ""))
    teile.append('<label><input type="checkbox" name="websites_loeschen" value="1"%s> Websites löschen</label>'
                 % (" checked" if b.get("websites_loeschen") else ""))
    return "".join(teile)


def _rechte_aus_formular(q):
    rolle = (q.get("rolle") or ["mitarbeiter"])[0]
    if rolle not in ("admin", "mitarbeiter"):
        rolle = "mitarbeiter"
    websites = q.get("websites", [])
    if (q.get("websites_alle") or [""])[0]:
        websites = ["*"]
    return (rolle, websites,
            bool((q.get("websites_anlegen") or [""])[0]),
            bool((q.get("websites_loeschen") or [""])[0]))


def _rechte_text(b):
    if ist_admin(b):
        return "Admin"
    wl = b.get("websites") or []
    web = "alle" if "*" in wl else (", ".join(wl) or "keine")
    extra = []
    if b.get("websites_anlegen"):
        extra.append("darf Websites anlegen")
    if b.get("websites_loeschen"):
        extra.append("darf Websites löschen")
    return "Mitarbeiter · Websites: %s%s" % (web, (" · " + ", ".join(extra)) if extra else "")


def benutzer_html(angemeldet, meldung="", fehler=""):
    teile = ['<h2>Benutzer</h2>']
    teile.append('<p class="meta">Angemeldet als <strong>%s</strong>. Admin darf alles; '
                 'Mitarbeiter dürfen die zugewiesenen Websites benutzen (Artikel, Medien, '
                 'Seiten &amp; Navigation) und nur mit Haken Websites anlegen oder löschen. '
                 'Passwörter liegen nur als Hash in <code>.cms-benutzer.json</code> (600).</p>'
                 % esc(angemeldet))
    teile.append('<p><a class="knopf" href="/">Zurück</a></p>')
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    for b in benutzer_lesen():
        name = b.get("name", "")
        teile.append('<div class="zeile"><div style="flex:1">'
                     '<div><span class="titel">%s</span> <span class="meta">%s · angelegt %s</span></div>'
                     '<form method="post" action="/benutzer-rechte" class="feld">'
                     '<input type="hidden" name="name" value="%s">%s'
                     '<button class="knopf" type="submit">Rechte speichern</button></form>'
                     '<form method="post" action="/benutzer-passwort" class="feld">'
                     '<input type="hidden" name="name" value="%s">'
                     '<input class="feldtext" type="password" name="passwort" '
                     'placeholder="Neues Passwort (min. 8)"> '
                     '<button class="knopf" type="submit">Passwort setzen</button></form>'
                     '<form method="post" action="/benutzer-loeschen" style="display:inline" '
                     'onsubmit="return confirm(\'Benutzer wirklich löschen?\')">'
                     '<input type="hidden" name="name" value="%s">'
                     '<button class="knopf" type="submit">Entfernen</button></form>'
                     '</div></div>'
                     % (esc(name), esc(_rechte_text(b)), esc(b.get("erstellt", "")),
                        esc(name), _rechte_formular(b), esc(name), esc(name)))
    teile.append('<h3>Neuer Benutzer</h3>'
                 '<form method="post" action="/benutzer-neu">'
                 '<div class="feld">'
                 '<input class="feldtext" type="text" name="name" placeholder="Name">'
                 '<input class="feldtext" type="password" name="passwort" placeholder="Passwort (min. 8)">'
                 '</div><div class="feld">%s'
                 '<button class="knopf an" type="submit">Anlegen</button></div></form>'
                 % _rechte_formular({"rolle": "mitarbeiter", "websites": ["*"]}))
    return seite("\n".join(teile))


def website_anlegen(daten):
    name = (daten.get("name") or "").strip().lower()
    titel = (daten.get("titel") or "").strip()
    if not wb.SEITEN_NAME.match(name):
        return "Name ungueltig (nur a-z, 0-9, _ und -).", None
    if any(s["name"] == name for s in seiten_alle()):
        return "Website gibt es schon: %s" % name, None
    if not titel:
        return "Titel fehlt.", None
    content = (daten.get("content") or "").strip() or ("sites/%s/content" % name)
    assets = (daten.get("assets") or "").strip() or ("sites/%s/assets" % name)
    for pfad in (content, assets):
        if ".." in pfad or not re.match(r"^[A-Za-z0-9_./-]+$", pfad):
            return "Pfad ungueltig: %s" % pfad, None
    plugin = (daten.get("plugin") or "static").strip() or "static"
    if not re.match(r"^[a-z0-9_]+$", plugin):
        return "Plugin-Name ungueltig.", None
    prefix = ((daten.get("env_prefix") or "").strip().upper()
              or "SITE_" + name.upper().replace("-", "_"))
    if not re.match(r"^[A-Z0-9_]+$", prefix):
        return "Praefix ungueltig.", None
    manifest = (daten.get("manifest") or "").strip()
    design = (daten.get("design") or wb.DEFAULT_DESIGN).strip().lower()
    if design not in wb.design_liste():
        return "Design ungueltig: %s" % design, None
    (ROOT / content).mkdir(parents=True, exist_ok=True)
    (ROOT / assets).mkdir(parents=True, exist_ok=True)
    roh = sites_roh_lesen()
    roh.setdefault("sites", []).append({
        "name": name, "content": content, "assets": assets, "titel": titel,
        "manifest": manifest, "plugin": plugin, "env_prefix": prefix,
        "design": design,
    })
    sites_roh_schreiben(roh)
    return None, {"name": name, "env_prefix": prefix}


def website_design_setzen(name, design):
    """Setzt das Design (Vorlage aus templates/designs/) einer Website."""
    design = (design or "").strip().lower()
    if design not in wb.design_liste():
        return "Design unbekannt: %s" % (design or "(leer)")
    roh = sites_roh_lesen()
    for s in roh.get("sites", []):
        if isinstance(s, dict) and s.get("name") == name:
            s["design"] = design
            sites_roh_schreiben(roh)
            return None
    return "Website nicht gefunden: %s" % name


def website_loeschen(name):
    name = (name or "").strip()
    roh = sites_roh_lesen()
    liste = roh.get("sites", [])
    neu = [s for s in liste if not (isinstance(s, dict) and s.get("name") == name)]
    if len(neu) == len(liste):
        return "Website nicht gefunden: %s" % name
    if not neu:
        return "Die letzte Website kann nicht gelöscht werden."
    roh["sites"] = neu
    sites_roh_schreiben(roh)
    return None


def _sichere_komponente(name):
    return bool(name) and name not in (".", "..") and bool(MEDIEN_MUSTER.match(name))


def projekt_export(name):
    """Packt eine Website (Eintrag, content, assets) als ZIP; (bytes, fehler)."""
    roh = sites_roh_lesen()
    eintrag = None
    for s in roh.get("sites", []):
        if isinstance(s, dict) and s.get("name") == name:
            eintrag = s
            break
    site = next((s for s in seiten_alle() if s["name"] == name), None)
    if eintrag is None or site is None:
        return None, "Website nicht gefunden: %s" % name
    meta = {k: v for k, v in eintrag.items()
            if k in ("name", "titel", "manifest", "plugin", "env_prefix",
                     "navigation", "design")}
    design = str(site.get("design") or wb.DEFAULT_DESIGN).strip().lower()
    meta["design"] = design
    manifest = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION,
                "site": meta}
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False,
                                                 indent=2) + "\n")
        # Design-Vorlage mitnehmen, damit der Import auch ohne lokale Kopie klappt.
        if re.match(r"^[a-z0-9_-]+$", design):
            dcss = wb.DESIGNS / (design + ".css")
            if dcss.is_file():
                zf.write(dcss, "design/%s.css" % design)
        for ordner, ziel in ((content_dir(site), "content"),
                             (assets_dir(site), "assets")):
            if not ordner.is_dir():
                continue
            for p in sorted(ordner.rglob("*")):
                if p.is_symlink() or not p.is_file():
                    continue
                rel = p.relative_to(ordner)
                if not all(_sichere_komponente(t) and not t.startswith(".")
                           for t in rel.parts):
                    continue
                zf.write(p, ziel + "/" + "/".join(rel.parts))
    return puffer.getvalue(), None


def env_praefixe():
    """Praefixe mit Werten in der .env (z. B. STRATO, SITE_FORUM)."""
    try:
        return wb.praefixe_aus_env(wb.load_secrets(wb.load_konfig()["env_datei"]))
    except Exception:
        return []


def website_praefix_setzen(name, prefix):
    """Setzt das .env-Praefix (env_prefix) einer Website."""
    prefix = (prefix or "").strip().upper()
    if not re.match(r"^[A-Z0-9_]+$", prefix):
        return "Praefix ungueltig (nur A-Z, 0-9, _)."
    roh = sites_roh_lesen()
    for s in roh.get("sites", []):
        if isinstance(s, dict) and s.get("name") == name:
            s["env_prefix"] = prefix
            sites_roh_schreiben(roh)
            return None
    return "Website nicht gefunden: %s" % name


def projekt_import(daten, wunschname="", praefix_wahl="", ziel_site=""):
    """Importiert ein Export-ZIP als neue Website oder in eine bestehende; (fehler, info)."""
    if len(daten) > MAX_IMPORT_BYTES:
        return "Archiv zu groß (max. 200 MB).", None
    try:
        zf = zipfile.ZipFile(io.BytesIO(daten))
    except Exception:
        return "Datei ist kein gültiges ZIP-Archiv.", None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_IMPORT_ENTRIES:
            return "Archiv hat zu viele Dateien (max. %d)." % MAX_IMPORT_ENTRIES, None
        if sum(i.file_size for i in infos) > MAX_IMPORT_TOTAL:
            return "Archiv ist entpackt zu groß (max. 500 MB).", None
        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except KeyError:
            return "Kein Web-Bahnhof-Export: manifest.json fehlt.", None
        except Exception:
            return "manifest.json ist ungültig.", None
        if (not isinstance(manifest, dict)
                or manifest.get("format") != EXPORT_FORMAT
                or not isinstance(manifest.get("site"), dict)):
            return "Kein Web-Bahnhof-Export (Format unbekannt).", None
        # Abwaertskompatibilitaet: fehlende Version gilt als 1, aeltere
        # Exporte bleiben lesbar; nur Zukunftsformate werden abgewiesen.
        version = manifest.get("version", 1)
        if isinstance(version, str) and version.strip().isdigit():
            version = int(version.strip())
        if isinstance(version, bool) or not isinstance(version, int):
            return "manifest.json hat keine gültige Versionsnummer.", None
        if version < EXPORT_MIN_VERSION:
            return ("Export-Version %d wird nicht mehr unterstützt "
                    "(mindestens %d)." % (version, EXPORT_MIN_VERSION)), None
        if version > EXPORT_VERSION:
            return ("Export-Version %d ist neuer als diese Fassung (%d). "
                    "Bitte den Web-Bahnhof aktualisieren."
                    % (version, EXPORT_VERSION)), None
        msite = manifest["site"]
        try:
            raw_env = wb.load_secrets(wb.load_konfig()["env_datei"])
        except Exception:
            raw_env = {}
        ziel_name = str(ziel_site or "").strip()
        ziel = None
        if ziel_name:
            ziel = next((s for s in seiten_alle() if s["name"] == ziel_name), None)
            if ziel is None:
                return "Website nicht gefunden: %s" % ziel_name, None
        name = (wunschname or str(msite.get("name") or "")).strip().lower()
        if ziel is not None:
            name = ziel["name"]
        else:
            if not wb.SEITEN_NAME.match(name):
                return "Name ungueltig (nur a-z, 0-9, _ und -).", None
            if any(s["name"] == name for s in seiten_alle()):
                return "Website gibt es schon: %s – anderen Namen angeben." % name, None
        plugin = str(msite.get("plugin") or "static").strip() or "static"
        plugin_hinweis = ""
        if not re.match(r"^[a-z0-9_]+$", plugin):
            plugin = "static"
        if plugin != "static" and not (ROOT / "plugins" / (plugin + ".py")).is_file():
            plugin_hinweis = "Plugin %s fehlt hier – static genutzt." % plugin
            plugin = "static"
        # Praefix fuer die .env: gewaehlt, aus dem Export (wenn dort Werte
        # stehen) oder ein vorhandener Praefix (z. B. STRATO) – so klappt
        # der Import ohne .env-Aenderung.
        import_prefix = str(msite.get("env_prefix") or "").strip().upper()
        vorhanden = wb.praefixe_aus_env(raw_env)
        if ziel is not None:
            prefix = str(ziel.get("env_prefix") or "").strip().upper()
            plugin = str(ziel.get("plugin") or "static")
        elif str(praefix_wahl or "").strip():
            prefix = str(praefix_wahl).strip().upper()
            if not re.match(r"^[A-Z0-9_]+$", prefix):
                return "Praefix ungueltig (nur A-Z, 0-9, _).", None
        elif (re.match(r"^[A-Z0-9_]+$", import_prefix)
              and wb.site_env(raw_env, import_prefix)):
            prefix = import_prefix
        elif "STRATO" in vorhanden:
            prefix = "STRATO"
        elif vorhanden:
            prefix = vorhanden[0]
        elif re.match(r"^[A-Z0-9_]+$", import_prefix):
            prefix = import_prefix
        else:
            prefix = "SITE_" + name.upper().replace("-", "_")
        werte_da = bool(wb.site_env(raw_env, prefix))
        eintrag = {
            "name": name, "content": "sites/%s/content" % name,
            "assets": "sites/%s/assets" % name,
            "titel": str(msite.get("titel") or "").strip() or name,
            "manifest": str(msite.get("manifest") or "").strip(),
            "plugin": plugin, "env_prefix": prefix,
        }
        nav = msite.get("navigation")
        if isinstance(nav, list):
            # Auch alte Exporte mit einfachen Namen (Strings) normalisieren.
            sauber = wb.seiten_namen({"navigation": nav})[:50]
            if sauber:
                eintrag["navigation"] = sauber
        design = str(msite.get("design") or wb.DEFAULT_DESIGN).strip().lower()
        if not re.match(r"^[a-z0-9_-]+$", design):
            design = wb.DEFAULT_DESIGN
        dateien = []
        design_datei = None
        for info in infos:
            if info.is_dir():
                continue
            pname = info.filename.replace("\\", "/")
            if pname == "manifest.json" or pname.startswith("__MACOSX/"):
                continue
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                return "Archiv enthält einen Verweis (Symlink): %s" % info.filename, None
            teile = pname.split("/")
            if not pname or pname.startswith("/") or not all(_sichere_komponente(t) for t in teile):
                return "Archiv enthält ungültigen Dateinamen: %s" % info.filename, None
            if teile[0] == "design":
                if len(teile) == 2 and teile[1] == design + ".css":
                    design_datei = info
                continue
            if teile[0] not in ("content", "assets"):
                continue
            if len(teile) < 2:
                continue
            dateien.append((info, teile))
        if ziel is not None:
            try:
                c_dir = content_dir(ziel)
                a_dir = assets_dir(ziel)
                c_dir.mkdir(parents=True, exist_ok=True)
                a_dir.mkdir(parents=True, exist_ok=True)
                for info, teile in dateien:
                    basis = c_dir if teile[0] == "content" else a_dir
                    ziel_pfad = basis.joinpath(*teile[1:])
                    ziel_pfad.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as q, open(ziel_pfad, "wb") as f:
                        shutil.copyfileobj(q, f)
            except Exception as e:
                return "Import fehlgeschlagen: %s" % e, None
            return None, {"name": name, "env_prefix": prefix, "plugin": plugin,
                          "design": str(ziel.get("design") or wb.DEFAULT_DESIGN),
                          "design_hinweis": "", "dateien": len(dateien),
                          "plugin_hinweis": "", "werte_da": werte_da,
                          "in_bestehend": True}
        design_hinweis = ""
        if design not in wb.design_liste():
            if design_datei is not None and design_datei.file_size <= 1024 * 1024:
                try:
                    wb.DESIGNS.mkdir(parents=True, exist_ok=True)
                    (wb.DESIGNS / (design + ".css")).write_bytes(zf.read(design_datei))
                except Exception:
                    design_hinweis = "Design %s nicht uebernommen – standard genutzt." % design
                    design = wb.DEFAULT_DESIGN
            else:
                design_hinweis = "Design %s fehlt hier – standard genutzt." % design
                design = wb.DEFAULT_DESIGN
        eintrag["design"] = design
        site_dir = ROOT / "sites" / name
        if site_dir.exists() and any(site_dir.iterdir()):
            return ("Ordner sites/%s gibt es schon – bitte umbenennen oder "
                    "wegräumen." % name), None
        try:
            (site_dir / "content").mkdir(parents=True, exist_ok=True)
            (site_dir / "assets").mkdir(parents=True, exist_ok=True)
            for info, teile in dateien:
                ziel = site_dir.joinpath(*teile)
                ziel.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as q, open(ziel, "wb") as f:
                    shutil.copyfileobj(q, f)
            roh = sites_roh_lesen()
            roh.setdefault("sites", []).append(eintrag)
            sites_roh_schreiben(roh)
        except Exception as e:
            shutil.rmtree(site_dir, ignore_errors=True)
            return "Import fehlgeschlagen: %s" % e, None
        return None, {"name": name, "env_prefix": prefix, "plugin": plugin,
                      "design": design, "design_hinweis": design_hinweis,
                      "dateien": len(dateien), "plugin_hinweis": plugin_hinweis,
                      "werte_da": werte_da}


def websites_html(user, meldung="", fehler=""):
    teile = ['<h2>Websites</h2>']
    teile.append('<p class="meta">Einträge aus <code>sites.json</code>. Beim Löschen wird nur der '
                 'Eintrag entfernt; Dateien unter <code>content/</code> bleiben liegen. '
                 'Export packt Eintrag, <code>content/</code>, <code>assets/</code> und die '
                 'Design-Vorlage als ZIP; Import legt daraus eine neue Website unter '
                 '<code>sites/NAME/</code> an. Design-Vorlagen liegen unter '
                 '<code>templates/designs/NAME.css</code>.</p>')
    teile.append('<p><a class="knopf" href="/">Zurück</a></p>')
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    export_erlaubt = ist_admin(user) or darf_anlegen(user) or darf_loeschen(user)
    praefixe = env_praefixe()
    for s in seiten_alle():
        knoepfe = []
        if export_erlaubt:
            knoepfe.append('<a class="knopf" href="/website-export?name=%s">Export</a>'
                           % esc(s["name"]))
        if darf_loeschen(user):
            knoepfe.append('<form method="post" action="/website-loeschen" style="display:inline" '
                           'onsubmit="return confirm(\'Website wirklich aus sites.json entfernen?\')">'
                           '<input type="hidden" name="name" value="%s">'
                           '<button class="knopf" type="submit">Löschen</button></form>'
                           % esc(s["name"]))
        design_aktuell = str(s.get("design") or wb.DEFAULT_DESIGN)
        teile.append('<div class="zeile"><div><span class="titel">%s</span> '
                     '<span class="meta">%s · %s · Plugin %s · Präfix %s · Design %s</span></div>'
                     '<div>%s</div></div>'
                     % (esc(s["name"]), esc(s["titel"]), esc(s.get("content", "")),
                        esc(s.get("plugin", "static")), esc(s.get("env_prefix", "")),
                        esc(design_aktuell), " ".join(knoepfe)))
        if ist_admin(user) or darf_anlegen(user):
            optionen = "".join(
                '<option value="%s"%s>%s</option>' % (
                    esc(d), ' selected' if d == design_aktuell else "", esc(d))
                for d in wb.design_liste())
            teile.append(
                '<form method="post" action="/website-design" class="feld">'
                '<input type="hidden" name="name" value="%s">'
                '<select name="design">%s</select> '
                '<button class="knopf" type="submit">Design speichern</button>'
                '<span class="meta">wirkt beim nächsten Bau</span></form>'
                % (esc(s["name"]), optionen))
            akt_p = str(s.get("env_prefix") or "")
            p_liste = sorted({p for p in praefixe + [akt_p] if p})
            p_optionen = "".join(
                '<option value="%s"%s>%s%s</option>' % (
                    esc(p), ' selected' if p == akt_p else "", esc(p),
                    "" if p in praefixe or p == akt_p else " (keine Werte in .env)")
                for p in p_liste)
            teile.append(
                '<form method="post" action="/website-praefix" class="feld">'
                '<input type="hidden" name="name" value="%s">'
                '<select name="env_prefix">%s</select> '
                '<button class="knopf" type="submit">Präfix speichern</button>'
                '<span class="meta">welche Werte aus der .env diese Website nutzt</span></form>'
                % (esc(s["name"]), p_optionen))
    if darf_anlegen(user):
        p_optionen = "".join(
            '<option value="%s">%s</option>' % (esc(p), esc(p + "_*"))
            for p in praefixe)
        teile.append(
            '<h3>Website importieren</h3>'
            '<form method="post" action="/website-import" enctype="multipart/form-data" class="feld">'
            '<input type="file" name="datei" accept=".zip,application/zip">'
            '<input class="feldtext" type="text" name="name" placeholder="Neuer Name (leer = Name aus Export)">'
            '<select name="ziel"><option value="">Neu: Website aus Export anlegen</option>%s</select>'
            '<select name="env_prefix"><option value="">Präfix automatisch (Werte aus .env)</option>%s</select>'
            '<button class="knopf an" type="submit">Archiv importieren</button></form>'
            '<p class="meta">Erwartet ein Export-ZIP mit <code>manifest.json</code>, '
            '<code>content/</code> und <code>assets/</code> (max. 200 MB). Der Name muss neu sein. '
            'Bei „In bestehende Website“ landen content/ und assets/ im Ordner dieser Website; '
            'Eintrag, Präfix und Design bleiben. Sonst: Automatisch = vorhandenes Präfix aus der '
            '.env (z. B. STRATO), sonst das Präfix aus dem Export.'
            % ("".join('<option value="%s">In bestehende Website: %s</option>' % (esc(s["name"]), esc(s["name"])) for s in seiten_alle()), p_optionen))
        teile.append(
            '<h3>Neue Website</h3>'
            '<form method="post" action="/website-neu">'
            '<div class="feld">'
            '<input class="feldtext" type="text" name="name" placeholder="Name (a-z, 0-9, -)">'
            '<input class="feldtext" type="text" name="titel" placeholder="Titel (z. B. meine-seite.de)">'
            '<input class="feldtext" type="text" name="manifest" placeholder="Manifest / Fußzeile">'
            '<input class="feldtext" type="text" name="plugin" placeholder="Plugin (static)" value="static">'
            '<input class="feldtext" type="text" name="env_prefix" placeholder="Präfix (.env), z. B. SITE_MEINE">'
            '<select name="design">%s</select>'
            '</div><div class="feld">'
            '<input class="feldtext" type="text" name="content" placeholder="Inhalt (sites/NAME/content)">'
            '<input class="feldtext" type="text" name="assets" placeholder="Medien (sites/NAME/assets)">'
            '<button class="knopf an" type="submit">Website anlegen</button></div></form>'
            '<p class="meta">Danach in der <code>.env</code> die Werte mit dem Präfix eintragen '
            'und die Seite einmal bauen.</p>'
            % "".join('<option value="%s">%s</option>' % (esc(d), esc(d))
                      for d in wb.design_liste()))
    return seite("\n".join(teile))


def reiter_html(aktiv):
    teile = ['<div class="reiter">']
    for s in seiten():
        klasse = ' class="an"' if s["name"] == aktiv["name"] else ""
        teile.append('<a href="/?site=%s"%s>%s</a>' % (
            esc(s["name"]), klasse, esc(s["titel"])))
    plugin = aktiv.get("plugin", "static")
    teile.append('<span class="klein">Ziel: %s · Plugin: %s</span></div>' % (
        esc(aktiv["name"]), esc(plugin)))
    return "\n".join(teile)


def startseite_html(site, meldung="", log=""):
    teile = [reiter_html(site)]
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if log:
        teile.append('<pre class="log">%s</pre>' % esc(log))
    knoepfe = ['<a class="knopf an" href="/neu?site=%s">+ Neuer Artikel</a>' % esc(site["name"]),
               '<a class="knopf" href="/seiten?site=%s">Seiten &amp; Navigation</a>' % esc(site["name"])]
    user = aktueller_benutzer()
    if ist_admin(user):
        knoepfe.append('<a class="knopf" href="/api-keys?site=%s">API-Keys</a>' % esc(site["name"]))
        knoepfe.append('<a class="knopf" href="/benutzer">Benutzer</a>')
    if darf_anlegen(user) or darf_loeschen(user):
        knoepfe.append('<a class="knopf" href="/websites">Websites</a>')
    teile.append('<p>%s</p>' % " ".join(knoepfe))
    artikel = liste_artikel(site)
    if not artikel:
        teile.append("<p>Noch keine Artikel auf dieser Seite.</p>")
    for a in artikel:
        if a["status"] == "published":
            marke = '<span class="frei">freigegeben</span>'
        else:
            marke = '<span class="entwurf">Entwurf</span>'
        extra = " · Startseite" if a["homepage"] else ""
        if a.get("medien"):
            extra += " · %d Medium/Medien" % a["medien"]
        if a["schutz"]:
            loeschen = '<span class="meta">🔒 geschützt</span>'
        else:
            loeschen = (
                '<form method="post" action="/loeschen" style="display:inline" '
                'onsubmit="return confirm(\'Artikel wirklich löschen?\')">'
                '<input type="hidden" name="site" value="%s">'
                '<input type="hidden" name="datei" value="%s">'
                '<button class="knopf" type="submit">Löschen</button></form>'
                % (esc(site["name"]), esc(a["datei"])))
        vorschau = (
            '<form method="post" action="/vorschau" target="_blank" style="display:inline">'
            '<input type="hidden" name="site" value="%s">'
            '<input type="hidden" name="datei" value="%s">'
            '<button class="knopf" type="submit">Vorschau</button></form>'
            % (esc(site["name"]), esc(a["datei"])))
        teile.append(
            '<div class="zeile"><div><div class="titel">%s</div>'
            '<div class="meta">%s · %s%s</div></div>'
            '<div>%s &nbsp; %s &nbsp; <a class="knopf" href="/bearbeiten?site=%s&datei=%s">Bearbeiten</a> &nbsp; %s</div></div>'
            % (esc(a["titel"]), esc(a["zeit"]), esc(a["datei"]), extra,
               marke, vorschau, esc(site["name"]), esc(a["datei"]), loeschen))
    return seite("\n".join(teile))


def api_keys_html(site, meldung="", token_neu="", label_neu=""):
    teile = [reiter_html(site), "<h2>API-Keys – %s</h2>" % esc(site["titel"])]
    teile.append(
        '<p class="meta">Ein Schlüssel erlaubt <code>POST /api/deploy</code> mit '
        'Kopfzeile <code>Authorization: Bearer &lt;schlüssel&gt;</code> oder '
        '<code>X-API-Key: &lt;schlüssel&gt;</code> und baut/versendet die Seiten '
        '(Feld <code>site</code> optional, leer = alle). Mit demselben Schlüssel '
        'legt <code>POST /api/artikel</code> einen Artikel an (JSON: '
        '<code>site</code>, <code>title</code>, <code>body</code> nötig/dazu '
        '<code>date</code>, <code>category</code>, <code>project</code>, '
        '<code>author</code>, <code>summary</code>, <code>homepage</code>, '
        '<code>schreibschutz</code>, optional <code>datei</code> zum Überschreiben). '
        'Neue Artikel sind Entwürfe; freigegeben wird im CMS oder per API nur, '
        'wenn <code>api_freigabe</code> in der <code>konfig.json</code> an ist. '
        'Mit <code>POST /api/medien</code> (multipart/form-data: '
        '<code>site</code>, <code>artikel</code> oder <code>ordner</code>, Datei '
        'im Feld <code>medium</code>) lädt man Medien hoch und bekommt '
        '<code>pfad</code> und <code>snippet</code> zurück. '
        'Gespeichert wird nur ein '
        'Hash – der Schlüssel ist nur einmal sichtbar. Ablauf optional wählbar; '
        'abgelaufene Schlüssel werden abgewiesen.</p>')
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if token_neu:
        teile.append(
            '<div class="hinweis"><strong>Neuer Schlüssel%s – jetzt kopieren, '
            'später nicht mehr sichtbar:</strong><br>'
            '<code class="snippet">%s</code></div>'
            % ((" (%s)" % esc(label_neu)) if label_neu else "", esc(token_neu)))
    ablauf_optionen = [
        ("", "unbefristet"), ("7", "7 Tage"), ("30", "30 Tage"),
        ("90", "90 Tage"), ("365", "1 Jahr"),
    ]
    auswahl = "".join(
        '<option value="%s">%s</option>' % (esc(w), esc(t))
        for w, t in ablauf_optionen)
    teile.append(
        '<form method="post" action="/api-keys/neu" class="feld">'
        '<input type="hidden" name="site" value="%s">'
        '<input type="text" name="label" placeholder="Name (z. B. Redaktion)" '
        'style="background:#101215;color:#e6e6e6;border:1px solid #333941;'
        'border-radius:6px;padding:8px 10px;font:inherit;width:220px">'
        '<select name="ablauf" style="background:#101215;color:#e6e6e6;'
        'border:1px solid #333941;border-radius:6px;padding:8px 10px;font:inherit">'
        '%s</select>'
        '<button class="knopf an" type="submit">Neuen Schlüssel erzeugen</button>'
        '</form>' % (esc(site["name"]), auswahl))
    keys = api_keys_lesen()
    if not keys:
        teile.append('<p class="meta">Noch keine API-Keys.</p>')
    for k in keys:
        ablauf = str(k.get("ablauf", "")).strip()
        if ablauf and api_key_abgelaufen(k):
            ablauf_text = "abgelaufen %s" % ablauf
        elif ablauf:
            ablauf_text = "gültig bis %s" % ablauf
        else:
            ablauf_text = "unbefristet"
        teile.append(
            '<div class="zeile"><div><span class="titel">%s</span> '
            '<span class="meta">%s… · erstellt %s · %s</span></div>'
            '<form method="post" action="/api-keys/loeschen" style="display:inline" '
            'onsubmit="return confirm(\'Schlüssel wirklich löschen?\')">'
            '<input type="hidden" name="site" value="%s">'
            '<input type="hidden" name="id" value="%s">'
            '<button class="knopf" type="submit">Löschen</button></form></div>'
            % (esc(k.get("label", "")), esc(k.get("prefix", "")),
               esc(k.get("erstellt", "")), esc(ablauf_text), esc(site["name"]),
               esc(k.get("id", ""))))
    teile.append('<p><a class="knopf" href="/?site=%s">Zurück</a></p>'
                 % esc(site["name"]))
    return seite("\n".join(teile))


def seiten_html(site, meldung="", fehler=""):
    teile = [reiter_html(site), "<h2>Seiten &amp; Navigation – %s</h2>" % esc(site["titel"])]
    teile.append('<p class="meta">„Start“ und „Beiträge“ stehen fest. Weitere Seiten liegen als '
                 'Markdown unter <code>content/seiten/&lt;name&gt;.md</code>, Links zeigen nach außen.</p>')
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    nav = nav_liste(site["name"])
    if not nav:
        teile.append('<p class="meta">Noch keine eigenen Seiten oder Links.</p>')
    for i, e in enumerate(nav):
        if e.get("url"):
            art = "Link: %s" % e["url"]
            bearbeiten = (' <a class="knopf" href="/link-bearbeiten?site=%s&index=%d">Bearbeiten</a>'
                         % (esc(site["name"]), i))
        else:
            art = "Seite: /seiten/%s.html" % e["seite"]
            bearbeiten = (' <a class="knopf" href="/seite-bearbeiten?site=%s&name=%s">Bearbeiten</a>'
                         % (esc(site["name"]), esc(e["seite"])))
        knopf = lambda ziel, text: (
            '<form method="post" action="/nav-verschieben" style="display:inline">'
            '<input type="hidden" name="site" value="%s">'
            '<input type="hidden" name="index" value="%d">'
            '<input type="hidden" name="richtung" value="%s">'
            '<button class="knopf" type="submit">%s</button></form>'
            % (esc(site["name"]), i, ziel, text))
        entfernen = (
            '<form method="post" action="/nav-entfernen" style="display:inline" '
            'onsubmit="return confirm(\'Eintrag aus der Navigation entfernen?\')">'
            '<input type="hidden" name="site" value="%s">'
            '<input type="hidden" name="index" value="%d">'
            '<button class="knopf" type="submit">Entfernen</button></form>'
            % (esc(site["name"]), i))
        teile.append(
            '<div class="zeile"><div><span class="titel">%s</span> '
            '<span class="meta">%s</span></div><div>%s%s %s %s %s</div></div>'
            % (esc(e["titel"]), esc(art), bearbeiten, knopf("up", "↑"),
               knopf("down", "↓"), entfernen, ""))
    teile.append(
        '<h3>Neue Seite</h3>'
        '<form class="editor" method="post" action="/seite-neu">'
        '<input type="hidden" name="site" value="%s">'
        '<label>Titel (erscheint in der Navigation)</label>'
        '<input type="text" name="titel" required>'
        '<label>Name in der Adresse (a-z, 0-9, -; leer = aus dem Titel)</label>'
        '<input type="text" name="name">'
        '<label>Text (Markdown)</label>'
        '<textarea name="body"></textarea>'
        '<p><button class="knopf an" type="submit">Seite anlegen</button></p>'
        '</form>' % esc(site["name"]))
    teile.append(
        '<h3>Neuer Link</h3>'
        '<form class="editor" method="post" action="/link-neu">'
        '<input type="hidden" name="site" value="%s">'
        '<label>Titel</label>'
        '<input type="text" name="titel" required>'
        '<label>Adresse (https://…, mailto:… oder /pfad)</label>'
        '<input type="text" name="url" required>'
        '<p><button class="knopf an" type="submit">Link hinzufügen</button></p>'
        '</form>' % esc(site["name"]))
    teile.append('<p><a class="knopf" href="/?site=%s">Zurück</a></p>'
                 % esc(site["name"]))
    return seite("\n".join(teile))


def seite_formular_html(site, name, titel, body, meldung="", fehler=""):
    teile = [reiter_html(site), "<h2>Seite bearbeiten: %s</h2>" % esc(name)]
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    teile.append(
        '<form class="editor" method="post" action="/seite-speichern">'
        '<input type="hidden" name="site" value="%s">'
        '<input type="hidden" name="name" value="%s">'
        '<label>Titel (auch in der Navigation)</label>'
        '<input type="text" name="title" value="%s" required>'
        '<label>Text (Markdown)</label>'
        '<textarea name="body">%s</textarea>'
        '<p><button class="knopf an" type="submit">Speichern und an den Web-Bahnhof</button> '
        '<a class="knopf" href="/seiten?site=%s">Zurück</a></p>'
        '</form>' % (esc(site["name"]), esc(name), esc(titel), esc(body),
                     esc(site["name"])))
    return seite("\n".join(teile))


def link_formular_html(site, index, titel, url, fehler=""):
    teile = [reiter_html(site), "<h2>Link bearbeiten</h2>"]
    teile.append('<p class="meta">Eintrag %d der Navigation.</p>' % (index + 1))
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    teile.append(
        '<form class="editor" method="post" action="/link-speichern">'
        '<input type="hidden" name="site" value="%s">'
        '<input type="hidden" name="index" value="%d">'
        '<label>Titel (erscheint in der Navigation)</label>'
        '<input type="text" name="titel" value="%s" required>'
        '<label>Adresse (https://…, mailto:… oder /pfad)</label>'
        '<input type="text" name="url" value="%s" required>'
        '<p><button class="knopf an" type="submit">Speichern und an den Web-Bahnhof</button> '
        '<a class="knopf" href="/seiten?site=%s">Zurück</a></p>'
        '</form>' % (esc(site["name"]), index, esc(titel), esc(url),
                     esc(site["name"])))
    return seite("\n".join(teile))


def formular_html(site, daten, neu, meldung="", fehler=""):
    if neu:
        titelzeile = "Neuer Artikel – %s" % site["titel"]
    else:
        titelzeile = "Artikel bearbeiten: %s" % daten["datei"]
    teile = [reiter_html(site), "<h2>%s</h2>" % esc(titelzeile)]
    if meldung:
        teile.append('<div class="hinweis">%s</div>' % esc(meldung))
    if fehler:
        teile.append('<div class="fehler">%s</div>' % esc(fehler))
    versteckt = '<input type="hidden" name="site" value="%s">' % esc(site["name"])
    if not neu:
        versteckt += '<input type="hidden" name="datei" value="%s">' % esc(daten["datei"])
    teile.append("""
<form class="editor" method="post" action="/speichern">
%s
<label>Titel</label>
<input type="text" name="title" value="%s" required>
<label>Datum</label>
<input type="date" name="date" value="%s" required>
<label>Kategorie</label>
<input type="text" name="category" value="%s">
<label>Projekt</label>
<input type="text" name="project" value="%s">
<label>Autor</label>
<input type="text" name="author" value="%s">
<label>Zusammenfassung (eine Zeile für die Übersicht)</label>
<input type="text" name="summary" value="%s">
<label>Text (Markdown)</label>
<textarea name="body">%s</textarea>
<div class="feld">
  <label><input type="checkbox" name="freigegeben" value="1"%s> Freigegeben (published)</label>
  <label><input type="checkbox" name="homepage" value="1"%s> Text auf der Startseite (homepage)</label>
  <label><input type="checkbox" name="schreibschutz" value="1"%s> Schreibschutz (vor Löschen schützen)</label>
</div>
<p><button class="knopf an" type="submit">Speichern und an den Web-Bahnhof</button>
<button class="knopf" type="submit" formaction="/vorschau" formtarget="_blank">Vorschau</button>
<a class="knopf" href="/?site=%s">Zurück</a></p>
</form>""" % (
        versteckt, esc(daten["title"]), esc(daten["date"]),
        esc(daten["category"]), esc(daten["project"]), esc(daten["author"]),
        esc(daten["summary"]), esc(daten["body"]),
        " checked" if daten["published"] else "",
        " checked" if daten["homepage"] else "",
        " checked" if daten.get("schreibschutz") else "",
        esc(site["name"])))
    if neu:
        teile.append(
            '<h3>Medien</h3><p class="meta">Bitte den Artikel zuerst speichern – '
            'danach lassen sich Bilder, Videos und Dateien hochladen und in den '
            'Text einfügen.</p>')
    else:
        ordner = artikel_ordner(daten["datei"])
        medien = medien_liste(site, ordner)
        mzeilen = []
        for m in medien:
            kb = m["groesse"] / 1024.0
            groesse = "%.0f KB" % kb if kb < 1024 else "%.1f MB" % (kb / 1024.0)
            schnipsel = medien_snippet(m["pfad"])
            mzeilen.append(
                '<div class="zeile"><div><span class="titel">%s</span> '
                '<span class="meta">%s</span><br><code class="snippet">%s</code></div>'
                '<div><button class="knopf" type="button" data-snippet="%s" '
                'onclick="einfuegen(this.dataset.snippet)">Einfügen</button> '
                '<a class="knopf" href="/assets/%s" target="_blank">Öffnen</a></div></div>'
                % (esc(m["name"]), esc(groesse), esc(schnipsel), esc(schnipsel),
                   esc(m["pfad"])))
        if not mzeilen:
            mzeilen.append('<p class="meta">Noch keine Medien zu diesem Artikel.</p>')
        teile.append(
            '<h3>Medien zu diesem Artikel</h3>'
            '<div class="feld">'
            '<input type="file" id="medium-datei">'
            '<button class="knopf an" type="button" onclick="mediumHochladen()">'
            'Hochladen und einfügen</button>'
            '<span class="meta" id="medium-status">Bild, Video, Audio, PDF, ZIP, TXT (max. 200 MB)</span>'
            '</div>' + "\n".join(mzeilen) +
            '<script>\n'
            'var SITE = %s;\n'
            'var ARTIKEL = %s;\n'
            'function einfuegen(text) {\n'
            '  var t = document.querySelector(\'form.editor textarea[name="body"]\');\n'
            '  var v = t.value.replace(/\\s+$/, "");\n'
            '  t.value = (v ? v + "\\n\\n" : "") + text + "\\n";\n'
            '  t.focus();\n'
            '}\n'
            'function mediumHochladen() {\n'
            '  var f = document.getElementById("medium-datei").files[0];\n'
            '  var st = document.getElementById("medium-status");\n'
            '  if (!f) { st.textContent = "Keine Datei gewählt."; return; }\n'
            '  st.textContent = "Lade hoch …";\n'
            '  var fd = new FormData();\n'
            '  fd.append("site", SITE); fd.append("datei", ARTIKEL); fd.append("medium", f);\n'
            '  fetch("/hochladen?json=1", { method: "POST", body: fd })\n'
            '    .then(function(r) { return r.json(); })\n'
            '    .then(function(j) {\n'
            '      if (!j.ok) { st.textContent = "Fehler: " + (j.fehler || "unbekannt"); return; }\n'
            '      einfuegen(j.snippet);\n'
            '      st.textContent = "Hochgeladen und eingefügt: " + j.pfad;\n'
            '      document.getElementById("medium-datei").value = "";\n'
            '    })\n'
            '    .catch(function(e) { st.textContent = "Fehler beim Hochladen: " + e; });\n'
            '}\n'
            '</script>\n'
            % (json.dumps(site["name"]), json.dumps(daten["datei"])))
    return seite("\n".join(teile))


class Handler(BaseHTTPRequestHandler):
    def _senden(self, text, status=200):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _cookie_token(self):
        for teil in self.headers.get("Cookie", "").split(";"):
            k, _, v = teil.strip().partition("=")
            if k == "wb_session":
                return v.strip()
        return ""

    def _angemeldet(self):
        return session_name(self._cookie_token())

    def _weiterleiten(self, ziel, cookie=None):
        self.send_response(303)
        self.send_header("Location", ziel)
        if cookie is not None:
            if cookie:
                self.send_header("Set-Cookie",
                                 "wb_session=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d"
                                 % (cookie, SESSION_TTL))
            else:
                self.send_header("Set-Cookie",
                                 "wb_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        _ANFRAGE.benutzer = None
        pfad, _, qs = self.path.partition("?")
        q = parse_qs(qs)
        if pfad == "/login":
            ziel = (q.get("next") or ["/"])[0]
            self._senden(login_html(ziel))
            return
        name = self._angemeldet()
        user = benutzer_finden(name) if name else None
        if user is None:
            if not benutzer_lesen():
                self._senden(login_html(), 403)
                return
            ziel = self.path if self.path.startswith("/") else "/"
            self._weiterleiten("/login?next=" + quote(ziel, safe=""))
            return
        _ANFRAGE.benutzer = user
        if pfad == "/benutzer":
            if not ist_admin(user):
                self._senden(seite("<p>Kein Zugriff: nur Admin.</p>"), 403)
                return
            self._senden(benutzer_html(user["name"]))
            return
        if pfad == "/websites":
            if not (ist_admin(user) or darf_anlegen(user) or darf_loeschen(user)):
                self._senden(seite("<p>Kein Zugriff.</p>"), 403)
                return
            self._senden(websites_html(user))
            return
        if pfad == "/website-export":
            if not (ist_admin(user) or darf_anlegen(user) or darf_loeschen(user)):
                self._senden(seite("<p>Kein Zugriff.</p>"), 403)
                return
            ziel = (q.get("name") or [""])[0].strip()
            daten, fehler = projekt_export(ziel)
            if fehler:
                self._senden(websites_html(user, fehler=fehler), 400)
                return
            dateiname = (re.sub(r"[^A-Za-z0-9_.-]+", "-", ziel) or "website") + "-export.zip"
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % dateiname)
            self.send_header("Content-Length", str(len(daten)))
            self.end_headers()
            self.wfile.write(daten)
            return
        site = seite_waehlen((q.get("site") or [""])[0])
        if site is None:
            self._senden(seite("<p>Keine Seiten gefunden oder kein Zugriff.</p>"), 403)
            return
        if pfad in ("/", "/index.html"):
            self._senden(startseite_html(site))
            return
        if pfad == "/vorschau":
            datei = (q.get("datei") or [""])[0]
            ansicht = (q.get("ansicht") or [""])[0]
            seitenname = (q.get("seite") or [""])[0]
            if datei:
                daten = artikel_lesen(site, datei)
                if daten is None:
                    self._senden(seite("<p>Artikel nicht gefunden.</p>"), 404)
                    return
                self._senden(vorschau_html(site, daten))
                return
            if ansicht == "beitraege":
                self._senden(vorschau_beitraege_html(site))
                return
            if seitenname:
                if not wb.SEITEN_NAME.match(seitenname) or not seiten_datei(site, seitenname).is_file():
                    self._senden(seite("<p>Seite nicht gefunden.</p>"), 404)
                    return
                self._senden(vorschau_seite_html(site, seitenname))
                return
            self._senden(vorschau_start_html(site))
            return
        if pfad == "/neu":
            daten = {"datei": "", "title": "", "date": _date.today().isoformat(),
                     "category": "", "project": site["name"],
                     "author": site["name"], "summary": "",
                     "homepage": False, "published": False, "body": ""}
            self._senden(formular_html(site, daten, True))
            return
        if pfad.startswith("/assets/"):
            name = pfad[len("/assets/"):]
            teile = name.split("/")
            if not 0 < len(teile) <= 2 or not all(MEDIEN_MUSTER.match(t) for t in teile):
                self._senden("nicht gefunden", 404)
                return
            for s in seiten():
                p = assets_dir(s).joinpath(*teile)
                if p.is_file():
                    typ = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    daten = p.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", typ)
                    self.send_header("Content-Length", str(len(daten)))
                    self.end_headers()
                    self.wfile.write(daten)
                    return
            self._senden("nicht gefunden", 404)
            return
        if pfad == "/seiten":
            self._senden(seiten_html(site))
            return
        if pfad == "/seite-bearbeiten":
            name = (q.get("name") or [""])[0]
            if not wb.SEITEN_NAME.match(name):
                self._senden(seiten_html(site, fehler="Seitenname unglültig."), 400)
                return
            titel, body = wb.seite_lesen(content_dir(site), name)
            if not titel:
                for e in nav_liste(site["name"]):
                    if e.get("seite") == name:
                        titel = e["titel"]
            if not titel and not seiten_datei(site, name).is_file():
                self._senden(seiten_html(site, fehler="Seite nicht gefunden."), 404)
                return
            self._senden(seite_formular_html(site, name, titel or name, body))
            return
        if pfad == "/link-bearbeiten":
            try:
                index = int((q.get("index") or ["-1"])[0])
            except ValueError:
                index = -1
            nav = nav_liste(site["name"])
            if not (0 <= index < len(nav)) or not nav[index].get("url"):
                self._senden(seiten_html(site, fehler="Link nicht gefunden."), 404)
                return
            eintrag = nav[index]
            self._senden(link_formular_html(site, index, eintrag.get("titel", ""),
                                           eintrag.get("url", "")))
            return
        if pfad == "/api-keys":
            if not ist_admin(user):
                self._senden(seite("<p>Kein Zugriff: API-Keys nur für Admin.</p>"), 403)
                return
            self._senden(api_keys_html(site))
            return
        if pfad == "/bearbeiten":
            datei = (q.get("datei") or [""])[0]
            daten = artikel_lesen(site, datei)
            if daten is None:
                self._senden(seite(reiter_html(site) +
                                   '<div class="fehler">Artikel nicht gefunden.</div>'), 404)
                return
            self._senden(formular_html(site, daten, False))
            return
        self._senden(seite("<p>Nicht gefunden.</p>"), 404)

    def _multipart(self):
        """Parst multipart/form-data; gibt Liste (name, dateiname, bytes)."""
        laenge = int(self.headers.get("Content-Length", "0") or "0")
        roh = self.rfile.read(laenge)
        typ = self.headers.get("Content-Type", "")
        nachricht = email.parser.BytesParser().parsebytes(
            b"Content-Type: " + typ.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + roh)
        felder = []
        if nachricht.is_multipart():
            for teil in nachricht.get_payload():
                name = teil.get_param("name", header="content-disposition")
                dateiname = teil.get_filename()
                daten = teil.get_payload(decode=True) or b""
                felder.append((name, dateiname, daten))
        return felder

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _api_key(self):
        token = ""
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        if not token:
            token = self.headers.get("X-API-Key", "").strip()
        return api_key_pruefen(token)

    def do_POST(self):
        _ANFRAGE.benutzer = None
        pfad = self.path.partition("?")[0]
        if pfad == "/login":
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
            q = parse_qs(roh, keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            ziel = daten.get("next", "/")
            if not ziel.startswith("/") or ziel.startswith("//"):
                ziel = "/"
            if not benutzer_lesen():
                self._senden(login_html(ziel), 403)
                return
            b = benutzer_pruefen(daten.get("name", ""), daten.get("passwort", ""))
            if b is not None:
                _ANFRAGE.benutzer = b
                token = session_neu(b["name"])
                self._weiterleiten(ziel, cookie=token)
                return
            time.sleep(0.4)
            self._senden(login_html(ziel, fehler="Name oder Passwort stimmt nicht."), 401)
            return
        if pfad == "/logout":
            session_ende(self._cookie_token())
            self._weiterleiten("/login", cookie="")
            return
        name = self._angemeldet()
        user = benutzer_finden(name) if name else None
        if user is None and not pfad.startswith("/api/"):
            if "json=1" in self.path:
                self._json({"ok": False, "fehler": "nicht angemeldet"}, 401)
            else:
                self._weiterleiten("/login")
            return
        if user is not None:
            _ANFRAGE.benutzer = user
        if pfad.startswith("/benutzer-"):
            angemeldet = user["name"] if user else ""
            if not ist_admin(user):
                self._senden(seite("<p>Kein Zugriff: nur Admin.</p>"), 403)
                return
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
            q = parse_qs(roh, keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            ziel_name = daten.get("name", "").strip()
            if pfad == "/benutzer-neu":
                rolle, websites, anlegen, loeschen = _rechte_aus_formular(q)
                fehler = benutzer_anlegen(ziel_name, daten.get("passwort", ""),
                                          rolle, websites, anlegen, loeschen)
                if fehler:
                    self._senden(benutzer_html(angemeldet, fehler=fehler), 400)
                else:
                    self._senden(benutzer_html(angemeldet, meldung="Benutzer angelegt: %s" % ziel_name))
                return
            if pfad == "/benutzer-rechte":
                rolle, websites, anlegen, loeschen = _rechte_aus_formular(q)
                fehler = benutzer_rechte_setzen(ziel_name, rolle, websites, anlegen, loeschen)
                if fehler:
                    self._senden(benutzer_html(angemeldet, fehler=fehler), 400)
                else:
                    self._senden(benutzer_html(angemeldet, meldung="Rechte gespeichert: %s" % ziel_name))
                return
            if pfad == "/benutzer-passwort":
                fehler = benutzer_passwort_setzen(ziel_name, daten.get("passwort", ""))
                if fehler:
                    self._senden(benutzer_html(angemeldet, fehler=fehler), 400)
                else:
                    self._senden(benutzer_html(angemeldet, meldung="Passwort gesetzt: %s" % ziel_name))
                return
            if pfad == "/benutzer-loeschen":
                if ziel_name.lower() == angemeldet.lower():
                    self._senden(benutzer_html(angemeldet, fehler="Der eigene Benutzer kann nicht entfernt werden."), 400)
                    return
                ziel_b = benutzer_finden(ziel_name)
                if ziel_b and ziel_b.get("rolle") == "admin" and sum(
                        1 for x in benutzer_lesen() if x.get("rolle") == "admin") <= 1:
                    self._senden(benutzer_html(angemeldet, fehler="Mindestens ein Admin muss bleiben."), 400)
                    return
                if not benutzer_entfernen(ziel_name):
                    self._senden(benutzer_html(angemeldet, fehler="Benutzer nicht gefunden: %s" % ziel_name), 400)
                    return
                self._senden(benutzer_html(angemeldet, meldung="Benutzer entfernt: %s" % ziel_name))
                return
            self._senden(benutzer_html(angemeldet, fehler="Unbekannte Aktion."), 404)
            return
        if pfad == "/website-import":
            if not darf_anlegen(user):
                self._senden(seite("<p>Kein Zugriff: Websites anlegen nicht erlaubt.</p>"), 403)
                return
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            if laenge > MAX_IMPORT_BYTES + 2 * 1024 * 1024:
                self._senden(websites_html(user, fehler="Archiv zu groß (max. 200 MB)."), 413)
                return
            wunschname, praefix_wahl, ziel_site, daten = "", "", "", b""
            for feldname, fname, bytes_ in self._multipart():
                if feldname == "name" and not fname:
                    wunschname = bytes_.decode("utf-8", errors="replace").strip()
                elif feldname == "env_prefix" and not fname:
                    praefix_wahl = bytes_.decode("utf-8", errors="replace").strip()
                elif feldname == "ziel" and not fname:
                    ziel_site = bytes_.decode("utf-8", errors="replace").strip()
                elif fname and not daten:
                    daten = bytes_
            if not daten:
                self._senden(websites_html(user, fehler="Keine ZIP-Datei gewählt."), 400)
                return
            fehler, info = projekt_import(daten, wunschname, praefix_wahl, ziel_site)
            if fehler:
                self._senden(websites_html(user, fehler=fehler), 400)
                return
            if info.get("in_bestehend"):
                meldung = ("Daten in Website %s importiert: %d Dateien (Präfix %s). "
                           "Die Seite wird beim nächsten Bau gesendet."
                           % (info["name"], info["dateien"], info["env_prefix"]))
            elif info.get("werte_da"):
                meldung = ("Website importiert: %s (%d Dateien, Plugin %s, Präfix %s). "
                           "Die Werte %s_* stehen in der .env; Seite wird beim nächsten Bau gesendet."
                           % (info["name"], info["dateien"], info["plugin"],
                              info["env_prefix"], info["env_prefix"]))
            else:
                meldung = ("Website importiert: %s (%d Dateien, Plugin %s, Präfix %s). "
                           "Achtung: in der .env fehlen Werte mit Präfix %s_ – unten "
                           "Präfix wählen oder Werte eintragen."
                           % (info["name"], info["dateien"], info["plugin"],
                              info["env_prefix"], info["env_prefix"]))
            if info.get("plugin_hinweis"):
                meldung += " " + info["plugin_hinweis"]
            if info.get("design_hinweis"):
                meldung += " " + info["design_hinweis"]
            meldung += " Design: %s." % info.get("design", wb.DEFAULT_DESIGN)
            self._senden(websites_html(user, meldung=meldung))
            return
        if pfad in ("/website-neu", "/website-loeschen", "/website-design", "/website-praefix"):
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
            q = parse_qs(roh, keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            if pfad == "/website-neu":
                if not darf_anlegen(user):
                    self._senden(seite("<p>Kein Zugriff: Websites anlegen nicht erlaubt.</p>"), 403)
                    return
                fehler, info = website_anlegen(daten)
                if fehler:
                    self._senden(websites_html(user, fehler=fehler), 400)
                else:
                    self._senden(websites_html(user, meldung=(
                        "Website angelegt: %s – Präfix %s_ in der .env eintragen"
                        % (info["name"], info["env_prefix"]))))
                return
            if pfad == "/website-praefix":
                if not (ist_admin(user) or darf_anlegen(user)):
                    self._senden(seite("<p>Kein Zugriff: Präfix ändern nicht erlaubt.</p>"), 403)
                    return
                fehler = website_praefix_setzen(daten.get("name", ""), daten.get("env_prefix", ""))
                if fehler:
                    self._senden(websites_html(user, fehler=fehler), 400)
                else:
                    self._senden(websites_html(user, meldung=(
                        "Präfix für %s: %s_* – wirkt beim nächsten Bau"
                        % (daten.get("name", ""), daten.get("env_prefix", "").strip().upper()))))
                return
            if pfad == "/website-design":
                if not (ist_admin(user) or darf_anlegen(user)):
                    self._senden(seite("<p>Kein Zugriff: Design ändern nicht erlaubt.</p>"), 403)
                    return
                fehler = website_design_setzen(daten.get("name", ""), daten.get("design", ""))
                if fehler:
                    self._senden(websites_html(user, fehler=fehler), 400)
                else:
                    self._senden(websites_html(user, meldung=(
                        "Design für %s: %s – wirkt beim nächsten Bau"
                        % (daten.get("name", ""), daten.get("design", "")))))
                return
            if not darf_loeschen(user):
                self._senden(seite("<p>Kein Zugriff: Websites löschen nicht erlaubt.</p>"), 403)
                return
            fehler = website_loeschen(daten.get("name", ""))
            if fehler:
                self._senden(websites_html(user, fehler=fehler), 400)
            else:
                self._senden(websites_html(user, meldung=(
                    "Website entfernt: %s – Dateien bleiben liegen" % daten.get("name", ""))))
            return
        if self.path.startswith("/hochladen"):
            als_json = "json=1" in self.path
            site, artikel = None, ("")
            dateiname, daten = None, b""
            for name, fname, bytes_ in self._multipart():
                if name == "site":
                    site = seite_waehlen(bytes_.decode("utf-8", errors="replace"))
                elif name == "datei":
                    artikel = bytes_.decode("utf-8", errors="replace").strip()
                elif name == "medium" and fname:
                    dateiname, daten = fname, bytes_
            if site is None:
                self._json({"ok": False, "fehler": "Seite nicht gefunden."}, 400) if als_json else self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
                return
            if not DATEI_MUSTER.match(artikel) or not (content_dir(site) / artikel).is_file():
                fehler = "Artikel nicht gefunden – Medien bitte im Artikel hochladen."
                self._json({"ok": False, "fehler": fehler}, 400) if als_json else self._senden(startseite_html(site, meldung="Hochladen: " + fehler), 400)
                return
            if not dateiname:
                fehler = "keine Datei gewählt."
                self._json({"ok": False, "fehler": fehler}, 400) if als_json else self._senden(startseite_html(site, meldung="Hochladen: " + fehler), 400)
                return
            pfad, fehler = medium_speichern(site, artikel_ordner(artikel), dateiname, daten)
            if fehler:
                self._json({"ok": False, "fehler": fehler}, 400) if als_json else self._senden(startseite_html(site, meldung="Hochladen: " + fehler), 400)
                return
            schnipsel = medien_snippet(pfad)
            if als_json:
                self._json({"ok": True, "pfad": pfad, "snippet": schnipsel})
                return
            # Ohne JavaScript: Baustein an den Artikel anhängen und neu laden.
            p = content_dir(site) / artikel
            raw = p.read_text(encoding="utf-8")
            if not raw.endswith("\n"):
                raw += "\n"
            p.write_text(raw + "\n" + schnipsel + "\n", encoding="utf-8")
            self.send_response(303)
            self.send_header("Location", "/bearbeiten?site=%s&datei=%s" % (site["name"], artikel))
            self.end_headers()
            return
        if self.path == "/loeschen":
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
            q = parse_qs(roh, keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            site = seite_waehlen(daten.get("site", ""))
            if site is None:
                self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
                return
            name, fehler = artikel_loeschen(site, daten.get("datei", ""))
            if fehler:
                self._senden(startseite_html(site, meldung="Löschen: " + fehler), 400)
                return
            rc, log = bahnhof_lauf(site["name"])
            if rc == 0:
                meldung = "Gelöscht: %s (ins Archiv verschoben) – Web-Bahnhof-Lauf für %s ok." % (
                    name, site["name"])
            else:
                meldung = "Gelöscht: %s – Web-Bahnhof endete mit Fehler (rc %d)." % (name, rc)
            self._senden(startseite_html(site, meldung, log))
            return
        if self.path in ("/seite-speichern", "/seite-neu", "/link-neu",
                         "/link-speichern", "/nav-entfernen", "/nav-verschieben"):
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            q = parse_qs(self.rfile.read(laenge).decode("utf-8", errors="replace"),
                         keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            site = seite_waehlen(daten.get("site", ""))
            if site is None:
                self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
                return
            pfad = self.path
            if pfad == "/seite-neu":
                titel = daten.get("titel", "").strip()
                if not titel:
                    self._senden(seiten_html(site, fehler="Titel fehlt."), 400)
                    return
                roh_name = daten.get("name", "").strip()
                name = slugify(roh_name) if roh_name else slugify(titel)
                if seiten_datei(site, name).is_file():
                    self._weiterleiten("/seite-bearbeiten?site=%s&name=%s"
                                       % (quote(site["name"], safe=""),
                                          quote(name, safe="")))
                    return
                fehler = seite_speichern(site, name, titel, daten.get("body", ""))
                if fehler:
                    self._senden(seiten_html(site, fehler=fehler), 400)
                    return
                def nav_setzen(nav):
                    for e in nav:
                        if isinstance(e, dict) and e.get("seite") == name:
                            e["titel"] = titel
                            return
                    nav.append({"titel": titel, "seite": name})
                nav_aendern(site["name"], nav_setzen)
                rc, log = bahnhof_lauf(site["name"])
                meldung = "Seite angelegt: /seiten/%s.html" % name
                if rc != 0:
                    meldung += " – Web-Bahnhof endete mit Fehler (rc %d)" % rc
                self._senden(seiten_html(site, meldung=meldung,
                                         fehler="" if rc == 0 else log))
                return
            if pfad == "/seite-speichern":
                name = daten.get("name", "").strip()
                titel = daten.get("title", "").strip()
                fehler = seite_speichern(site, name, titel, daten.get("body", ""))
                if fehler:
                    self._senden(seite_formular_html(site, name, titel,
                                                     daten.get("body", ""),
                                                     fehler=fehler), 400)
                    return
                def titel_setzen(nav):
                    for e in nav:
                        if isinstance(e, dict) and e.get("seite") == name:
                            e["titel"] = titel
                nav_aendern(site["name"], titel_setzen)
                rc, log = bahnhof_lauf(site["name"])
                meldung = "Gespeichert: Seite %s" % name
                if rc != 0:
                    meldung += " – Web-Bahnhof endete mit Fehler (rc %d)" % rc
                self._senden(seiten_html(site, meldung=meldung,
                                         fehler="" if rc == 0 else log))
                return
            if pfad == "/link-neu":
                titel = daten.get("titel", "").strip()
                url = daten.get("url", "").strip()
                if not titel or not re.match(r"^(https?://|mailto:|/)", url):
                    self._senden(seiten_html(site, fehler="Titel und Adresse "
                                             "(https://, mailto: oder /…) nötig."), 400)
                    return
                nav_aendern(site["name"], lambda nav: nav.append(
                    {"titel": titel, "url": url}))
                rc, log = bahnhof_lauf(site["name"])
                meldung = "Link hinzugefügt: %s → %s" % (titel, url)
                if rc != 0:
                    meldung += " – Web-Bahnhof endete mit Fehler (rc %d)" % rc
                self._senden(seiten_html(site, meldung=meldung,
                                         fehler="" if rc == 0 else log))
                return
            if pfad == "/link-speichern":
                try:
                    index = int(daten.get("index", "-1"))
                except ValueError:
                    index = -1
                titel = daten.get("titel", "").strip()
                url = daten.get("url", "").strip()
                nav = nav_liste(site["name"])
                if not (0 <= index < len(nav)) or not nav[index].get("url"):
                    self._senden(seiten_html(site, fehler="Link nicht gefunden."), 404)
                    return
                if not titel or not re.match(r"^(https?://|mailto:|/)", url):
                    self._senden(link_formular_html(site, index, titel, url,
                        fehler="Titel und Adresse (https://, mailto: oder /…) nötig."), 400)
                    return
                def link_aendern(nav):
                    if (0 <= index < len(nav) and isinstance(nav[index], dict)
                            and nav[index].get("url")):
                        nav[index] = {"titel": titel, "url": url}
                nav_aendern(site["name"], link_aendern)
                rc, log = bahnhof_lauf(site["name"])
                meldung = "Link gespeichert: %s → %s" % (titel, url)
                if rc != 0:
                    meldung += " – Web-Bahnhof endete mit Fehler (rc %d)" % rc
                self._senden(seiten_html(site, meldung=meldung,
                                         fehler="" if rc == 0 else log))
                return
            if pfad in ("/nav-entfernen", "/nav-verschieben"):
                try:
                    idx = int(daten.get("index", "-1"))
                except ValueError:
                    idx = -1
                def aendern(nav):
                    if not (0 <= idx < len(nav)):
                        return
                    if pfad == "/nav-entfernen":
                        del nav[idx]
                    else:
                        ziel = idx - 1 if daten.get("richtung") == "up" else idx + 1
                        if 0 <= ziel < len(nav):
                            nav[idx], nav[ziel] = nav[ziel], nav[idx]
                nav_aendern(site["name"], aendern)
                rc, log = bahnhof_lauf(site["name"])
                meldung = "Navigation geändert."
                if rc != 0:
                    meldung += " Web-Bahnhof endete mit Fehler (rc %d)" % rc
                self._senden(seiten_html(site, meldung=meldung,
                                         fehler="" if rc == 0 else log))
                return
        if self.path == "/api-keys/neu":
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            q = parse_qs(self.rfile.read(laenge).decode("utf-8", errors="replace"),
                         keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            site = seite_waehlen(daten.get("site", ""))
            if site is None:
                self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
                return
            eintrag, token = api_key_neu(daten.get("label", ""), daten.get("ablauf", ""))
            meldung = "API-Key erzeugt: %s" % eintrag["label"]
            if eintrag.get("ablauf"):
                meldung += " (gültig bis %s)" % eintrag["ablauf"]
            self._senden(api_keys_html(site, meldung=meldung,
                token_neu=token, label_neu=eintrag["label"]))
            return
        if self.path == "/api-keys/loeschen":
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            q = parse_qs(self.rfile.read(laenge).decode("utf-8", errors="replace"),
                         keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            site = seite_waehlen(daten.get("site", ""))
            if site is None:
                self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
                return
            weg = api_key_entfernen(daten.get("id", ""))
            meldung = "API-Key gelöscht." if weg else "API-Key nicht gefunden."
            self._senden(api_keys_html(site, meldung=meldung))
            return
        if self.path.split("?", 1)[0] == "/api/medien":
            key = self._api_key()
            if key is None:
                self._json({"ok": False, "fehler": "ungueltiger oder fehlender API-Key"}, 401)
                return
            typ = self.headers.get("Content-Type", "")
            if not typ.lower().startswith("multipart/form-data"):
                self._json({"ok": False, "fehler": "Content-Type muss multipart/form-data sein."}, 415)
                return
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            if laenge > MAX_MEDIA_BYTES + 2 * 1024 * 1024:
                self._json({"ok": False, "fehler": "Datei zu gross (max. 200 MB)."}, 413)
                return
            site_name, artikel, ordner = "", "", ""
            dateiname, daten = "", b""
            for feldname, fname, bytes_ in self._multipart():
                if fname:
                    if not dateiname:
                        dateiname, daten = fname, bytes_
                elif feldname == "site":
                    site_name = bytes_.decode("utf-8", errors="replace").strip()
                elif feldname == "artikel":
                    artikel = bytes_.decode("utf-8", errors="replace").strip()
                elif feldname == "ordner":
                    ordner = bytes_.decode("utf-8", errors="replace").strip()
            if not site_name:
                self._json({"ok": False, "fehler": "site fehlt (moeglich: %s)"
                            % ", ".join(s["name"] for s in seiten())}, 400)
                return
            site = next((s for s in seiten() if s["name"] == site_name), None)
            if site is None:
                self._json({"ok": False, "fehler": "Seite nicht gefunden: %s" % site_name}, 400)
                return
            if artikel:
                if not DATEI_MUSTER.match(artikel) or not (content_dir(site) / artikel).is_file():
                    self._json({"ok": False, "fehler": "Artikel nicht gefunden: %s" % artikel}, 400)
                    return
                ordner = artikel_ordner(artikel)
            elif ordner:
                if not _sichere_komponente(ordner):
                    self._json({"ok": False, "fehler": "ordner ungueltig."}, 400)
                    return
            else:
                self._json({"ok": False, "fehler": "artikel (Artikeldatei) oder ordner fehlt."}, 400)
                return
            if not dateiname:
                self._json({"ok": False, "fehler": "Keine Datei im Feld medium."}, 400)
                return
            pfad, fehler = medium_speichern(site, ordner, dateiname, daten)
            if fehler:
                self._json({"ok": False, "fehler": fehler}, 400)
                return
            self._json({"ok": True, "site": site["name"], "pfad": pfad,
                        "url": "/assets/" + pfad, "snippet": medien_snippet(pfad),
                        "groesse": len(daten), "key": key.get("label", "")})
            return
        if self.path.split("?", 1)[0] == "/api/artikel":
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            if laenge > 2 * 1024 * 1024:
                self._json({"ok": False, "fehler": "Anfrage zu gross (max. 2 MB)."}, 413)
                return
            roh = self.rfile.read(laenge) if laenge > 0 else b""
            key = self._api_key()
            if key is None:
                self._json({"ok": False, "fehler": "ungueltiger oder fehlender API-Key"}, 401)
                return
            if "application/json" not in self.headers.get("Content-Type", ""):
                self._json({"ok": False, "fehler": "Content-Type muss application/json sein."}, 415)
                return
            try:
                body = json.loads(roh.decode("utf-8") or "{}")
            except Exception:
                self._json({"ok": False, "fehler": "ungueltiges JSON"}, 400)
                return
            if not isinstance(body, dict):
                self._json({"ok": False, "fehler": "JSON-Objekt erwartet."}, 400)
                return
            daten = {"site": "", "datei": ""}
            for feld in ("site", "datei", "title", "date", "category", "project",
                         "author", "summary", "body"):
                if feld not in body:
                    continue
                wert = body.get(feld)
                if wert is None:
                    wert = ""
                if not isinstance(wert, str):
                    self._json({"ok": False, "fehler": "Feld %s muss Text sein." % feld}, 400)
                    return
                daten[feld] = wert
            namen = [s["name"] for s in seiten()]
            if not daten["site"]:
                self._json({"ok": False, "fehler": "site fehlt (moeglich: %s)" % ", ".join(namen)}, 400)
                return
            if daten["site"] not in namen:
                self._json({"ok": False, "fehler": "Seite nicht gefunden: %s" % daten["site"]}, 400)
                return
            site = seite_waehlen(daten["site"])
            neu = not daten["datei"]
            # Freigabe nur von Hand im CMS: die API legt Entwuerfe an und
            # aendert den Status einer vorhandenen Datei nur, wenn der Schalter
            # api_freigabe in konfig.json ausdruecklich an ist.
            freigabe_erlaubt = bool(wb.load_konfig().get("api_freigabe"))
            basis = {"title": "", "date": "", "category": "", "project": "",
                     "author": "", "summary": "", "body": "",
                     "freigegeben": "", "homepage": False, "schreibschutz": False}
            if not neu:
                alt = artikel_lesen(site, daten["datei"])
                if alt is None:
                    self._json({"ok": False, "fehler": "Artikel nicht gefunden: %s" % daten["datei"]}, 400)
                    return
                for feld in ("title", "date", "category", "project", "author",
                             "summary", "body", "homepage", "schreibschutz"):
                    basis[feld] = alt[feld]
                basis["freigegeben"] = "1" if alt["published"] else ""
            for feld in ("title", "date", "category", "project", "author",
                         "summary", "body"):
                if feld in daten:
                    basis[feld] = daten[feld]
            if freigabe_erlaubt and "published" in body:
                wert = body.get("published")
                if isinstance(wert, str):
                    wert = wert.strip().lower() in ("1", "true", "yes", "ja")
                basis["freigegeben"] = "1" if wert else ""
            for feld in ("homepage", "schreibschutz"):
                if feld in body:
                    wert = body.get(feld)
                    if isinstance(wert, str):
                        wert = wert.strip().lower() in ("1", "true", "yes", "ja")
                    basis[feld] = bool(wert)
            if not basis["summary"].strip():
                for zeile in basis["body"].splitlines():
                    z = zeile.strip().lstrip("#").strip()
                    if z:
                        basis["summary"] = z[:200]
                        break
            if not basis["summary"].strip():
                self._json({"ok": False, "fehler": "Feld summary fehlt (eine Zeile fuer die Uebersicht)."}, 400)
                return
            daten.update(basis)
            daten["homepage"] = "1" if daten["homepage"] else ""
            daten["schreibschutz"] = "1" if daten["schreibschutz"] else ""
            name, fehler = artikel_schreiben(site, daten, neu)
            if fehler:
                self._json({"ok": False, "fehler": fehler}, 400)
                return
            rc, log = bahnhof_lauf(site["name"])
            antwort = {"ok": rc == 0, "gespeichert": True, "datei": name,
                       "site": site["name"], "rc": rc,
                       "log": log.strip()[-4000:]}
            if not freigabe_erlaubt and "published" in body:
                antwort["hinweis"] = "published ignoriert: api_freigabe ist aus."
            self._json(antwort, 200 if rc == 0 else 502)
            return
        if self.path.split("?", 1)[0] == "/api/deploy":
            roh = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
            key = self._api_key()
            if key is None:
                self._json({"ok": False, "fehler": "ungueltiger oder fehlender API-Key"}, 401)
                return
            site_name = ""
            typ = self.headers.get("Content-Type", "")
            if "application/json" in typ:
                try:
                    body = json.loads(roh.decode("utf-8") or "{}")
                    if isinstance(body, dict):
                        site_name = str(body.get("site", "") or "")
                except Exception:
                    self._json({"ok": False, "fehler": "ungueltiges JSON"}, 400)
                    return
            else:
                q = parse_qs(roh.decode("utf-8", errors="replace"))
                site_name = (q.get("site") or [""])[0]
            if site_name and not any(s["name"] == site_name for s in seiten()):
                self._json({"ok": False, "fehler": "Seite nicht gefunden: %s" % site_name}, 400)
                return
            cmd = [sys.executable, str(ROOT / "web_bahnhof.py")]
            if site_name:
                cmd += ["--site", site_name]
            r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
            self._json({"ok": r.returncode == 0, "rc": r.returncode,
                        "key": key.get("label", ""), "site": site_name or "alle",
                        "log": (r.stdout + r.stderr).strip()[-4000:]},
                       200 if r.returncode == 0 else 500)
            return
        if self.path == "/vorschau":
            laenge = int(self.headers.get("Content-Length", "0") or "0")
            roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
            q = parse_qs(roh, keep_blank_values=True)
            daten = {k: (v[0] if v else "") for k, v in q.items()}
            site = seite_waehlen(daten.get("site", ""))
            if site is None:
                self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
                return
            if not daten.get("title") and daten.get("datei"):
                alt = artikel_lesen(site, daten["datei"])
                if alt is None:
                    self._senden(seite("<p>Artikel nicht gefunden.</p>"), 404)
                    return
                daten = alt
            self._senden(vorschau_html(site, daten))
            return
        if self.path != "/speichern":
            self._senden(seite("<p>Nicht gefunden.</p>"), 404)
            return
        laenge = int(self.headers.get("Content-Length", "0") or "0")
        roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
        q = parse_qs(roh, keep_blank_values=True)
        daten = {k: (v[0] if v else "") for k, v in q.items()}
        site = seite_waehlen(daten.get("site", ""))
        if site is None:
            self._senden(seite("<p>Seite nicht gefunden.</p>"), 400)
            return
        neu = not daten.get("datei")
        name, fehler = artikel_schreiben(site, daten, neu)
        if fehler:
            ansicht = {k: daten.get(k, "") for k in (
                "datei", "title", "date", "category", "project", "author",
                "summary", "body")}
            ansicht["published"] = bool(daten.get("freigegeben"))
            ansicht["homepage"] = bool(daten.get("homepage"))
            ansicht["schreibschutz"] = bool(daten.get("schreibschutz"))
            self._senden(formular_html(site, ansicht, neu, fehler=fehler), 400)
            return
        rc, log = bahnhof_lauf(site["name"])
        if rc == 0:
            meldung = "Gespeichert: %s – Web-Bahnhof-Lauf für %s ok." % (
                name, site["name"])
        else:
            meldung = "Gespeichert: %s – Web-Bahnhof endete mit Fehler (rc %d)." % (
                name, rc)
        self._senden(startseite_html(site, meldung, log))

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def _passwort_einlesen(name):
    if sys.stdin.isatty():
        p1 = getpass.getpass("Passwort fuer %s: " % name)
        p2 = getpass.getpass("Wiederholen: ")
        if p1 != p2:
            print("Passwoerter stimmen nicht ueberein.", file=sys.stderr)
            return None
        return p1
    return sys.stdin.readline().rstrip("\r\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Web-Bahnhof Verwaltung (CMS)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--konfig", default="",
                    help="Pfad zur konfig.json (Standard: Projektordner/konfig.json "
                         "oder WEBAHNHOF_KONFIG)")
    ap.add_argument("--benutzer-anlegen", metavar="NAME", default="",
                    help="CMS-Benutzer anlegen (Passwort per stdin oder Abfrage)")
    ap.add_argument("--benutzer-passwort", metavar="NAME", default="",
                    help="Passwort eines CMS-Benutzers setzen")
    ap.add_argument("--benutzer-loeschen", metavar="NAME", default="",
                    help="CMS-Benutzer entfernen")
    ap.add_argument("--rolle", choices=("admin", "mitarbeiter"), default="",
                    help="Rolle fuer --benutzer-anlegen (Standard: erster Benutzer admin, sonst mitarbeiter)")
    ap.add_argument("--websites", default="",
                    help="Erlaubte Websites (Namen, Komma-getrennt; * = alle)")
    ap.add_argument("--websites-anlegen", action="store_true",
                    help="Mitarbeiter darf Websites anlegen")
    ap.add_argument("--websites-loeschen", action="store_true",
                    help="Mitarbeiter darf Websites loeschen")
    args = ap.parse_args(argv)
    if args.konfig:
        os.environ["WEBAHNHOF_KONFIG"] = args.konfig
    if args.benutzer_anlegen:
        if not args.rolle:
            args.rolle = "admin" if not benutzer_lesen() else "mitarbeiter"
        websites = (None if not args.websites
                    else [w.strip() for w in args.websites.split(",") if w.strip()])
        passwort = _passwort_einlesen(args.benutzer_anlegen)
        if passwort is None:
            return 1
        fehler = benutzer_anlegen(args.benutzer_anlegen, passwort, args.rolle,
                                  websites, args.websites_anlegen,
                                  args.websites_loeschen)
        if fehler:
            print(fehler, file=sys.stderr)
            return 1
        print("OK: Benutzer %s (%s) gespeichert in %s" % (
            args.benutzer_anlegen, args.rolle, BENUTZER_FILE))
        return 0
    if args.benutzer_passwort:
        passwort = _passwort_einlesen(args.benutzer_passwort)
        if passwort is None:
            return 1
        fehler = benutzer_passwort_setzen(args.benutzer_passwort, passwort)
        if fehler:
            print(fehler, file=sys.stderr)
            return 1
        print("OK: Passwort gesetzt fuer %s" % args.benutzer_passwort)
        return 0
    if args.benutzer_loeschen:
        if not benutzer_entfernen(args.benutzer_loeschen):
            print("Benutzer nicht gefunden: %s" % args.benutzer_loeschen, file=sys.stderr)
            return 1
        print("OK: Benutzer entfernt: %s" % args.benutzer_loeschen)
        return 0
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print("Verwaltung: http://%s:%d/ (Seiten: %s)" % (
        args.host, args.port,
        ", ".join(s["name"] for s in seiten())), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
