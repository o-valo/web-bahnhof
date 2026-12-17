#!/usr/bin/env python3
"""Web-Bahnhof: Validator, Static-Site-Generator und Deployer.

Nur Python-Standardbibliothek. Liest sites.json (mehrere Ziele), prueft
content/*.md je Seite, baut nur Beitraege mit status "published" nach
dist/<seite>/ und gibt sie an das Ziel weiter:

- Plugin "static" (eingebaut): Upload per ssh, sftp oder local_mock
- jedes andere Plugin: Datei plugins/<name>.py mit senden(site, artikel, env, log)
"""
import argparse
import fcntl
import hashlib
import html
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

__version__ = "0.0.3"

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"
DESIGNS = TEMPLATES / "designs"
PLUGINS = ROOT / "plugins"
DIST_ROOT = ROOT / "dist"
SITES_FILE = ROOT / "sites.json"
LOCK_FILE = ROOT / ".web_bahnhof.lock"
DEFAULT_SECRETS = ROOT / ".env"
DEFAULT_KONFIG = {
    "env_datei": ".env",
    "sites_datei": "sites.json",
    "api_freigabe": False,
}

REQUIRED_FIELDS = ("title", "date", "category", "project", "author",
                   "status", "summary")
ALLOWED_STATUS = ("draft", "published")
DEFAULT_MANIFEST = "Web-Bahnhof — Demo-Inhalte für eine statische Seite"
DEFAULT_DESIGN = "standard"
DEFAULT_SITE = {
    "name": "beispiel-web",
    "content": "content",
    "assets": "assets",
    "titel": "beispiel.de",
    "manifest": DEFAULT_MANIFEST,
    "plugin": "static",
    "env_prefix": "STRATO",
    "design": DEFAULT_DESIGN,
}


LOGFILE = ROOT / ".deploy.log"
MAX_LOGFILE = 256 * 1024


def log(msg):
    print(msg, flush=True)
    try:
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
        if LOGFILE.stat().st_size > MAX_LOGFILE:
            rest = LOGFILE.read_text(encoding="utf-8", errors="replace")[-(MAX_LOGFILE // 2):]
            LOGFILE.write_text(rest, encoding="utf-8")
    except OSError:
        pass


# ---------- Konfiguration ----------

def load_konfig(pfad=None):
    """Liest konfig.json (Standard: Projektordner/konfig.json bzw. WEBAHNHOF_KONFIG).

    Relative Pfade in der Konfig gelten ab dem Ordner der Konfigdatei;
    absolute Pfade duerfen ausserhalb des Projektordners liegen.
    """
    if pfad:
        kp = Path(str(pfad)).expanduser()
    elif os.environ.get("WEBAHNHOF_KONFIG"):
        kp = Path(os.environ["WEBAHNHOF_KONFIG"]).expanduser()
    else:
        kp = ROOT / "konfig.json"
    kp = kp.resolve()
    werte = dict(DEFAULT_KONFIG)
    if kp.is_file():
        roh = json.loads(kp.read_text(encoding="utf-8"))
        if isinstance(roh, dict):
            werte.update({k: v for k, v in roh.items()
                          if k in DEFAULT_KONFIG and str(v).strip()})
    basis = kp.parent

    def aufloesen(wert):
        p = Path(str(wert)).expanduser()
        return p if p.is_absolute() else (basis / p).resolve()

    af = werte.get("api_freigabe", False)
    if isinstance(af, str):
        af = af.strip().lower() in ("1", "true", "yes", "ja")
    return {
        "pfad": kp,
        "env_datei": aufloesen(werte["env_datei"]),
        "sites_datei": aufloesen(werte["sites_datei"]),
        "api_freigabe": bool(af),
    }


# ---------- Seiten (Ziele) ----------

def load_sites():
    """Liest sites.json; legt Standardwerte je Seite fest."""
    sites_datei = load_konfig()["sites_datei"]
    if sites_datei.is_file():
        daten = json.loads(sites_datei.read_text(encoding="utf-8"))
        roh = daten.get("sites", []) if isinstance(daten, dict) else daten
    else:
        roh = [dict(DEFAULT_SITE)]
    sites = []
    for s in roh:
        if isinstance(s, str):
            s = {"name": s}
        site = dict(DEFAULT_SITE)
        site.update(s)
        if not site.get("name"):
            continue
        site.setdefault("content", "content")
        site.setdefault("assets", "assets")
        site.setdefault("plugin", "static")
        site["design"] = str(site.get("design") or DEFAULT_DESIGN).strip().lower()
        if not site.get("env_prefix") and site["name"] != DEFAULT_SITE["name"]:
            site["env_prefix"] = "SITE_" + re.sub(
                r"[^A-Za-z0-9]+", "_", site["name"]).upper()
        sites.append(site)
    return sites


def site_env(raw, prefix):
    """Werte aus .env mit Praefix <prefix>_ ohne Praefix."""
    out = {}
    kopf = prefix + "_"
    for k, v in raw.items():
        if k.startswith(kopf):
            out[k[len(kopf):]] = v
    # Alte .env: DEPLOY_PROTOCOL statt STRATO_PROTOCOL.
    if "PROTOCOL" not in out and prefix == "STRATO" and raw.get("DEPLOY_PROTOCOL"):
        out["PROTOCOL"] = raw["DEPLOY_PROTOCOL"]
    return out


def praefixe_aus_env(raw):
    """Praefixe, die in der .env Werte haben (z. B. STRATO, SITE_FORUM)."""
    endungen = ("_PROTOCOL", "_HOST", "_USER", "_PASSWORD", "_KEY_PATH",
                "_REMOTE_DIR", "_URL", "_TOKEN")
    aus = []
    for k, v in raw.items():
        if not str(v).strip():
            continue
        for end in endungen:
            if k.endswith(end):
                p = k[:-len(end)]
                if (p and p != "BAHNHOF" and re.match(r"^[A-Z0-9_]+$", p)
                        and p not in aus):
                    aus.append(p)
                break
    return sorted(aus)


def hash_file_for(site):
    return ROOT / (".last_deploy_hash.%s" % site["name"])


# ---------- Navigation und Seiten ----------

SEITEN_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def seiten_namen(site):
    """Eintraege aus site['navigation']: Seiten ({titel, seite}) und Links ({titel, url})."""
    roh = site.get("navigation") or []
    aus = []
    for e in roh:
        if isinstance(e, str):
            e = {"titel": e, "seite": re.sub(r"[^a-z0-9]+", "-", e.lower()).strip("-")}
        if not isinstance(e, dict):
            continue
        titel = str(e.get("titel", "")).strip()
        url = str(e.get("url", "")).strip()
        seite = str(e.get("seite", "")).strip()
        if url:
            aus.append({"titel": titel or url, "url": url})
        elif SEITEN_NAME.match(seite):
            aus.append({"titel": titel or seite.capitalize(), "seite": seite})
    return aus


def nav_html(site, prefix, aktiv):
    """HTML der Navigation; prefix ist '..' fuer Seiten in Unterordnern."""
    praefix = (prefix + "/") if prefix else ""

    def a(href, text, key, extra=""):
        klasse = ' class="an"' if key == aktiv else ""
        return '<a href="%s"%s%s>%s</a>' % (esc(href), klasse, extra, esc(text))

    teile = [a(praefix + "index.html", "Start", "start"),
             a(praefix + "beitraege/index.html", "Beiträge", "beitraege")]
    for e in seiten_namen(site):
        if e.get("url"):
            teile.append(a(e["url"], e["titel"], "",
                           ' target="_blank" rel="noopener"'))
        else:
            teile.append(a(praefix + "seiten/%s.html" % e["seite"], e["titel"],
                           "seite:" + e["seite"]))
    return "\n      ".join(teile)


def seite_lesen(content_dir, name):
    """Liest <content>/seiten/<name>.md; gibt (titel oder '', body) zurueck."""
    p = Path(content_dir) / "seiten" / (name + ".md")
    if not p.is_file():
        return "", ""
    raw = p.read_text(encoding="utf-8")
    meta, body = parse_frontmatter(raw)
    if meta is not None:
        return str(meta.get("title", "")).strip(), (body or "").strip("\n")
    return "", raw.strip("\n")


# ---------- Frontmatter ----------

def parse_frontmatter(text):
    """Gibt (dict, body) zurueck oder (None, None) bei fehlendem Frontmatter."""
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None, None
    end = text.find("\n---", 4)
    if end == -1:
        return None, None
    head = text[4:end]
    body = text[end + 4:]
    if body.startswith("\n"):
        body = body[1:]
    data = {}
    for line in head.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            return None, None
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        data[key] = val
    return data, body


def validate(meta):
    """Gibt Fehlerliste zurueck (leer = gueltig)."""
    errs = []
    if meta is None:
        return ["kein YAML-Frontmatter"]
    for f in REQUIRED_FIELDS:
        if f not in meta:
            errs.append("Feld fehlt: %s" % f)
        elif not str(meta[f]).strip():
            errs.append("Feld leer: %s" % f)
    if meta.get("status") and meta["status"] not in ALLOWED_STATUS:
        errs.append("status ungueltig: %r" % meta["status"])
    if meta.get("date") and not re.match(r"^\d{4}-\d{2}-\d{2}$", meta["date"]):
        errs.append("date nicht YYYY-MM-DD: %r" % meta["date"])
    return errs


def slug_of(path):
    stem = path.stem
    return re.sub(r"^\d{4}-\d{2}-\d{2}-", "", stem)


# ---------- Markdown ----------

_inline_code = re.compile(r"`([^`]+)`")
_img = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_link = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_bold = re.compile(r"\*\*([^*]+)\*\*")
_ital = re.compile(r"\*([^*]+)\*")


def esc(s):
    return html.escape(s, quote=True)


def inline(text):
    text = html.escape(text, quote=False)
    placeholders = []

    def stash(m):
        placeholders.append(m.group(0))
        return "\x00%d\x00" % (len(placeholders) - 1)

    text = _inline_code.sub(lambda m: "\x00c%d\x00" % (placeholders.append(
        "<code>%s</code>" % html.escape(m.group(1))) or len(placeholders) - 1), text)
    def bild(m):
        src, alt = m.group(2), esc(m.group(1))
        endung = src.rsplit(".", 1)[-1].lower() if "." in src else ""
        if endung in ("mp4", "webm", "ogv", "mov"):
            htmlteil = ('<video controls preload="metadata" src="%s">'
                        '<a href="%s">%s</a></video>' % (esc(src), esc(src), alt))
        elif endung in ("mp3", "ogg", "wav", "m4a"):
            htmlteil = ('<audio controls preload="metadata" src="%s">'
                        '<a href="%s">%s</a></audio>' % (esc(src), esc(src), alt))
        else:
            htmlteil = '<img src="%s" alt="%s">' % (esc(src), alt)
        return "\x00i%d\x00" % (placeholders.append(htmlteil) or len(placeholders) - 1)

    def verweis(m):
        ziel, textteil = m.group(2), m.group(1)
        endung = ziel.rsplit(".", 1)[-1].lower() if "." in ziel else ""
        dl = " download" if endung in (
            "pdf", "zip", "txt", "odt", "docx", "epub") else ""
        return "\x00l%d\x00" % (placeholders.append(
            '<a href="%s"%s>%s</a>' % (esc(ziel), dl, textteil)
        ) or len(placeholders) - 1)

    text = _img.sub(bild, text)
    text = _link.sub(verweis, text)
    text = _bold.sub(r"<strong>\1</strong>", text)
    text = _ital.sub(r"<em>\1</em>", text)
    text = re.sub(r"\x00([cil])(\d+)\x00",
                  lambda m: placeholders[int(m.group(2))], text)
    return text


def markdown_to_html(md):
    lines = md.replace("\r\n", "\n").split("\n")
    out = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        # Codeblock
        if stripped.startswith("```"):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>%s</code></pre>" %
                       html.escape("\n".join(buf)))
            continue
        # Ueberschrift
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            level = len(m.group(1))
            out.append("<h%d>%s</h%d>" % (level, inline(m.group(2)), level))
            i += 1
            continue
        # Horizontale Linie
        if re.match(r"^(-{3,}|\*{3,})$", stripped):
            out.append("<hr>")
            i += 1
            continue
        # Blockquote
        if stripped.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].lstrip())
                i += 1
            out.append("<blockquote><p>%s</p></blockquote>" %
                       inline(" ".join(buf)))
            continue
        # Ungeordnete Liste
        if re.match(r"^[-*+]\s+", stripped):
            items = []
            while i < n and re.match(r"^[-*+]\s+", lines[i].strip()):
                items.append("<li>%s</li>" %
                             inline(re.sub(r"^[-*+]\s+", "", lines[i].strip())))
                i += 1
            out.append("<ul>%s</ul>" % "".join(items))
            continue
        # Geordnete Liste (beginnt nur mit "1.")
        if re.match(r"^1\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append("<li>%s</li>" %
                             inline(re.sub(r"^\d+\.\s+", "", lines[i].strip())))
                i += 1
            out.append("<ol>%s</ol>" % "".join(items))
            continue
        # Absatz
        buf = []
        while (i < n and lines[i].strip() and
               not lines[i].strip().startswith(("```", "#", ">", "- ", "* ",
                                                "+ "))
               and not re.match(r"^1\.\s+", lines[i].strip())):
            buf.append(lines[i].strip())
            i += 1
        out.append("<p>%s</p>" % inline(" ".join(buf)))
    return "\n".join(out)


# ---------- Build ----------

def read_template(name):
    p = TEMPLATES / name
    return p.read_text(encoding="utf-8")


def design_liste():
    """Namen der Design-Vorlagen (templates/designs/*.css), Standard zuerst."""
    if not DESIGNS.is_dir():
        return [DEFAULT_DESIGN]
    namen = sorted(p.stem for p in DESIGNS.glob("*.css") if p.is_file())
    if DEFAULT_DESIGN in namen:
        namen.remove(DEFAULT_DESIGN)
        namen.insert(0, DEFAULT_DESIGN)
    return namen or [DEFAULT_DESIGN]


def design_css(name):
    """Liefert das CSS der Vorlage; unbekannter Name nutzt den Standard."""
    name = str(name or "").strip().lower()
    if not re.match(r"^[a-z0-9_-]+$", name):
        name = DEFAULT_DESIGN
    p = DESIGNS / (name + ".css")
    if not p.is_file():
        p = DESIGNS / (DEFAULT_DESIGN + ".css")
    if not p.is_file():
        return ""
    return p.read_text(encoding="utf-8")


def fill(tpl, mapping):
    for k, v in mapping.items():
        tpl = tpl.replace("{{%s}}" % k, v)
    return tpl


def collect_posts(content_dir):
    published, skipped = [], []
    if not content_dir.is_dir():
        return published, skipped
    for p in sorted(content_dir.glob("*.md")):
        try:
            raw = p.read_text(encoding="utf-8")
        except OSError as e:
            skipped.append((p.name, "nicht lesbar: %s" % e))
            continue
        meta, body = parse_frontmatter(raw)
        errs = validate(meta)
        if errs:
            skipped.append((p.name, "; ".join(errs)))
            continue
        meta["_body"] = body
        meta["_slug"] = slug_of(p)
        meta["_mtime"] = p.stat().st_mtime
        if meta["status"] != "published":
            skipped.append((p.name, "status=draft (nicht gebaut)"))
            continue
        published.append(meta)
    return published, skipped


def build(site):
    """Baut eine Seite nach dist/<name>/ und gibt (published, skipped) zurueck."""
    content_dir = ROOT / site["content"]
    assets_dir = ROOT / site["assets"]
    dist = DIST_ROOT / site["name"]
    site_title = site["titel"]
    manifest = site["manifest"]

    published, skipped = collect_posts(content_dir)
    if dist.exists():
        shutil.rmtree(dist)
    dist.mkdir(parents=True)
    base = read_template("base.html")
    post_tpl = read_template("post.html")
    design_css_text = design_css(site.get("design"))

    posts_dir = dist / "beitraege"
    if published:
        posts_dir.mkdir(parents=True)

    # Chronologisch absteigend (Datum, Uhrzeit der Datei, Slug)
    published.sort(key=lambda m: (m["date"], m["_mtime"], m["_slug"]), reverse=True)

    def zeit_text(m):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(m["_mtime"]))

    for m in published:
        body_html = markdown_to_html(m["_body"])
        content_html = fill(post_tpl, {
            "TITLE": esc(m["title"]),
            "DATE": esc(zeit_text(m)),
            "CATEGORY": esc(m["category"]),
            "PROJECT": esc(m["project"]),
            "AUTHOR": esc(m["author"]),
            "SUMMARY": esc(m["summary"]),
            "BODY": body_html,
        })
        page = fill(base, {
            "NAV": nav_html(site, "..", "beitraege"),
            "SITE_TITLE": site_title,
            "MANIFEST": esc(manifest),
            "TITLE": esc(m["title"]),
            "CONTENT": content_html,
            "DESIGN_CSS": design_css_text,
        })
        (posts_dir / ("%s.html" % m["_slug"])).write_text(page, encoding="utf-8")

    section_items = []
    for m in published:
        section_items.append(
            '<li><a href="%s.html">%s</a> '
            '<span class="meta">%s · %s</span><br>'
            '<span class="meta">%s</span></li>' % (
                m["_slug"], esc(m["title"]), esc(zeit_text(m)),
                esc(m["category"]), esc(m["summary"])))
    if not section_items:
        section_items.append("<li><em>Noch keine veröffentlichten Beiträge.</em></li>")
    section_content = (
        "<h1>Beiträge</h1>\n"
        "<ul class=\"posts\">\n%s\n</ul>" % "\n".join(section_items))
    section_page = fill(base, {
        "NAV": nav_html(site, "..", "beitraege"),
        "SITE_TITLE": site_title,
        "MANIFEST": esc(manifest),
        "TITLE": "Beiträge",
        "CONTENT": section_content,
        "DESIGN_CSS": design_css_text,
    })
    posts_dir.mkdir(parents=True, exist_ok=True)
    (posts_dir / "index.html").write_text(section_page, encoding="utf-8")

    items = []
    for m in published:
        items.append(
            '<li><a href="beitraege/%s.html">%s</a> '
            '<span class="meta">%s · %s</span><br>'
            '<span class="meta">%s</span></li>' % (
                m["_slug"], esc(m["title"]), esc(zeit_text(m)),
                esc(m["category"]), esc(m["summary"])))
    if not items:
        items.append("<li><em>Noch keine veröffentlichten Beiträge.</em></li>")
    home_body = None
    for m in published:
        if str(m.get("homepage", "")).strip().lower() in ("true", "1", "yes"):
            home_body = (
                "<h1>%s</h1>\n<p class=\"subtitle\">%s</p>\n%s" % (
                    esc(m["title"]), esc(m["summary"]),
                    markdown_to_html(m["_body"])))
            break
    if home_body is not None:
        lead = "<article class=\"homepage\">\n%s\n</article>" % home_body
    else:
        lead = "<section class=\"manifest\"><p>%s</p></section>" % esc(manifest)
    index_content = (
        "%s\n"
        "<h2>Beiträge</h2>\n"
        "<ul class=\"posts\">\n%s\n</ul>" %
        (lead, "\n".join(items)))
    index = fill(base, {
        "NAV": nav_html(site, "", "start"),
        "SITE_TITLE": site_title,
        "MANIFEST": esc(manifest),
        "TITLE": "Manifest",
        "CONTENT": index_content,
        "DESIGN_CSS": design_css_text,
    })
    (dist / "index.html").write_text(index, encoding="utf-8")

    # Eigene Seiten aus der Navigation (<content>/seiten/<name>.md -> /seiten/<name>.html)
    for e in seiten_namen(site):
        if "seite" not in e:
            continue
        datei_titel, body = seite_lesen(content_dir, e["seite"])
        titel = datei_titel or e["titel"]
        inhalt = ('<article class="seite">\n<h1>%s</h1>\n%s\n</article>' % (
            esc(titel), markdown_to_html(body)))
        page = fill(base, {
            "NAV": nav_html(site, "..", "seite:" + e["seite"]),
            "SITE_TITLE": site_title,
            "MANIFEST": esc(manifest),
            "TITLE": esc(titel),
            "CONTENT": inhalt,
            "DESIGN_CSS": design_css_text,
        })
        (dist / "seiten").mkdir(parents=True, exist_ok=True)
        (dist / "seiten" / ("%s.html" % e["seite"])).write_text(page, encoding="utf-8")

    if assets_dir.is_dir():
        shutil.copytree(assets_dir, dist / "assets", dirs_exist_ok=True)
    return published, skipped


def dir_hash(path):
    h = hashlib.sha256()
    if not path.is_dir():
        return h.hexdigest()
    for p in sorted(path.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(path)).encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


# ---------- Secrets / Deploy ----------

def _env_wert(roh, schluessel=""):
    """Wert aus einer .env-Zeile: Anfuehrungszeichen, Kommentar, Escapes."""
    v = roh.strip()
    if not v:
        return ""
    # Anfuehrungszeichen gelten nur, wenn sie den ganzen Wert umschliessen
    # (danach nur Leerzeichen oder Kommentar). Sonst ist ein Passwort, das
    # mit " oder ' beginnt, ein normales Zeichen.
    if v[0] in "\"'":
        q = v[0]
        aus = []
        i = 1
        ende = None
        while i < len(v):
            c = v[i]
            if q == '"' and c == "\\" and i + 1 < len(v) and v[i + 1] in ('"', "\\"):
                aus.append(v[i + 1])
                i += 2
                continue
            if c == q:
                ende = i
                break
            aus.append(c)
            i += 1
        if ende is not None:
            rest = v[ende + 1:].strip()
            if not rest or rest.startswith("#"):
                return "".join(aus)
    # Passwoerter/Tokens bleiben unveraendert (auch mit Leerzeichen oder #).
    if schluessel and any(t in schluessel.upper()
                          for t in ("PASSWORD", "TOKEN", "SECRET", "PASS")):
        return v
    # Ohne Anfuehrungszeichen: " #" beginnt einen Kommentar, "#" im Wert bleibt.
    v = re.split(r"\s+#", v, maxsplit=1)[0]
    return v.rstrip()


def load_secrets(path):
    data = {}
    p = Path(path).expanduser()
    if not p.is_file():
        return data
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.startswith("export "):
            k = k[7:].strip()
        data[k] = _env_wert(v, k)
    return data


def run(cmd, cwd=None, env=None, geheim=None):
    anzeige = " ".join(str(c) for c in cmd)
    log("  $ %s" % anzeige)
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, start_new_session=True)
    except FileNotFoundError:
        raise RuntimeError("Befehl nicht gefunden: %s" % cmd[0])
    aus = (r.stdout or "") + (r.stderr or "")
    if geheim:
        aus = aus.replace(geheim, "<geheim>")
    for zeile in aus.splitlines():
        if zeile.strip():
            log("    " + zeile.rstrip())
    if r.returncode != 0:
        letzte = [z.strip() for z in aus.splitlines() if z.strip()][-3:]
        detail = " | ".join(letzte) if letzte else "keine Ausgabe"
        raise RuntimeError("Befehl fehlgeschlagen (rc %d): %s" % (r.returncode, detail))
    return aus


def schluessel_pfad(wert, basis=None):
    """KEY_PATH: relativer Pfad gilt ab .env-Ordner, dann Heimat, dann Projekt."""
    p = Path(wert).expanduser()
    if not p.is_absolute():
        kandidaten = []
        if basis:
            kandidaten.append(Path(basis) / p)
        kandidaten.append(Path.home() / p)
        kandidaten.append(ROOT / p)
        for k in kandidaten:
            if k.is_file():
                p = k
                break
        else:
            p = kandidaten[0]
    if not p.is_file():
        hinweis = ""
        if ":" in p.name:
            hinweis = (" (Hinweis: KEY_PATH ist nur der Pfad zur "
                       "Schluesseldatei, kein Passwort; ein Passwort "
                       "gehoert in ..._PASSWORD)")
        raise RuntimeError("KEY_PATH nicht gefunden: %s%s" % (p, hinweis))
    if p.stat().st_mode & 0o077:
        raise RuntimeError(
            "KEY_PATH hat zu offene Rechte (%s): chmod 600 %s"
            % (oct(p.stat().st_mode & 0o777), p))
    return p


def _sftp_join(basis, rel):
    basis = basis.rstrip("/") or "/"
    if not rel:
        return basis
    return ("/" if basis == "/" else basis + "/") + rel


def _sftp_quote(wert):
    return '"' + str(wert).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _askpass_helfer():
    """Hilfsskript fuer ssh, wenn sshpass fehlt: liest das Passwort aus SSHPASS."""
    fd, name = tempfile.mkstemp(prefix=".wb-askpass-", suffix=".sh")
    try:
        os.fchmod(fd, 0o700)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\nprintf '%s\\n' \"$SSHPASS\"\n")
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(name)
        except OSError:
            pass
        raise
    return Path(name)


def ziel_fingerprint(env):
    """Nicht-geheime Zielwerte, damit eine geaenderte .env neu sendet."""
    felder = ("PROTOCOL", "HOST", "PORT", "USER", "REMOTE_DIR", "KEY_PATH", "URL")
    teile = ["%s=%s" % (k, str(env.get(k, "")).strip()) for k in felder
             if k in env]
    # Nur die Anmeldeart, nie Passwort oder Schluesselinhalt.
    # Ohne PASSWORD bleibt der bisherige Fingerprint (alte .env unverändert).
    if env.get("PASSWORD", "").strip():
        teile.append("AUTH=PASSWORD")
    return hashlib.sha256("\n".join(teile).encode("utf-8")).hexdigest()


def ziel_adresse(env):
    """HOST, USER und PORT lesen; user@host und sftp://host sind erlaubt."""
    host = str(env.get("HOST", "")).strip()
    user = str(env.get("USER", "")).strip()
    port_roh = str(env.get("PORT", "")).strip()
    port = port_roh or "22"
    host = re.sub(r"^(?:sftp|ssh)(?://|\s+)", "", host, flags=re.I).rstrip("/")
    if "@" in host:
        links, rechts = host.split("@", 1)
        if links and (not user or "CHANGE_ME" in user):
            user = links
        host = rechts
    if not port_roh and re.match(r"^[^:]+:\d+$", host):
        host, port = host.rsplit(":", 1)
    if "CHANGE_ME" in user:
        user = ""
    if "CHANGE_ME" in host:
        host = ""
    return host, user, port


def ziel_text(env):
    """Kurze Zielbeschreibung fuers Protokoll (ohne Geheimnisse)."""
    proto = str(env.get("PROTOCOL", "?")).strip() or "?"
    host, user, port = ziel_adresse(env)
    passwort = str(env.get("PASSWORD", ""))
    if passwort.strip() == "CHANGE_ME":
        passwort = ""
    auth = "Passwort" if passwort else "Schluessel"
    return "%s %s@%s Port %s -> %s (Anmeldung: %s)" % (
        proto, user or "?", host or "?", port,
        env.get("REMOTE_DIR", "?") or "?", auth)


def deploy(dist, env, basis=None):
    proto = env.get("PROTOCOL", "").strip()
    remote_dir = env.get("REMOTE_DIR", "").strip()
    log("  Ziel: %s" % ziel_text(env))
    if proto == "local_mock":
        if not remote_dir or "CHANGE_ME" in remote_dir:
            raise RuntimeError("REMOTE_DIR fehlt in .env")
        target = Path(remote_dir).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        run(["rsync", "-av", "--delete", str(dist) + "/", str(target) + "/"])
        return
    if proto in ("ssh", "sftp"):
        host, user, port = ziel_adresse(env)
        passwort = env.get("PASSWORD", "")
        if passwort.strip() == "CHANGE_ME":
            passwort = ""
        key_wert = env.get("KEY_PATH", "").strip()
        for name, val in (("HOST", host), ("USER", user),
                          ("REMOTE_DIR", remote_dir)):
            if not val or "CHANGE_ME" in val:
                raise RuntimeError("%s fehlt in .env" % name)
        lauf_env = dict(os.environ)
        if not lauf_env.get("HOME"):
            try:
                import pwd
                lauf_env["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
            except Exception:
                pass
        prefix = []
        key = None
        askpass = None
        if passwort:
            lauf_env["SSHPASS"] = passwort
            sshpass = shutil.which("sshpass")
            if sshpass:
                prefix = [sshpass, "-e"]
            else:
                # Ohne sshpass: OpenSSH ruft dieses Hilfsskript auf und
                # holt das Passwort aus der Umgebung (SSHPASS).
                askpass = _askpass_helfer()
                lauf_env["SSH_ASKPASS"] = str(askpass)
                lauf_env["SSH_ASKPASS_REQUIRE"] = "force"
                lauf_env.setdefault("DISPLAY", ":0")
            # BatchMode=no ist wichtig: sftp -b setzt sonst implizit
            # BatchMode=yes, und ssh fragt dann nie nach dem Passwort.
            ssh_opts = ["-o", "StrictHostKeyChecking=accept-new",
                        "-o", "ConnectTimeout=15",
                        "-o", "BatchMode=no",
                        "-o", "PreferredAuthentications=password,keyboard-interactive",
                        "-o", "NumberOfPasswordPrompts=1"]
        else:
            if not key_wert or "CHANGE_ME" in key_wert:
                raise RuntimeError("PASSWORD oder KEY_PATH fehlt in .env")
            key = str(schluessel_pfad(key_wert, basis))
            ssh_opts = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
                        "-o", "ConnectTimeout=15", "-o", "IdentitiesOnly=yes"]
        if proto == "ssh":
            ssh_befehl = "ssh %s -p %s" % (" ".join(ssh_opts), shlex.quote(port))
            if key:
                ssh_befehl += " -i %s" % shlex.quote(key)
            try:
                run(prefix + ["rsync", "-avz", "--delete", "-e", ssh_befehl,
                              str(dist) + "/", "%s@%s:%s/" % (user, host, remote_dir)],
                    env=lauf_env, geheim=passwort or None)
            finally:
                if askpass:
                    askpass.unlink(missing_ok=True)
            return
        # Batchfile: entfernte Verzeichnisse anlegen (Fehler ignorieren,
        # falls vorhanden), dann alle Dateien per put legen/ueberschreiben.
        lines = ["-mkdir %s" % _sftp_quote(remote_dir)]
        for p in sorted(dist.rglob("*")):
            rel = p.relative_to(dist).as_posix()
            if p.is_dir():
                d = _sftp_join(remote_dir, rel)
                parent = os.path.dirname(d) or "/"
                lines.append("-mkdir %s" % _sftp_quote(parent))
                lines.append("-mkdir %s" % _sftp_quote(d))
        for p in sorted(dist.rglob("*")):
            if p.is_file():
                rel = p.relative_to(dist).as_posix()
                lines.append("put %s %s" % (_sftp_quote(p),
                                            _sftp_quote(_sftp_join(remote_dir, rel))))
        with tempfile.NamedTemporaryFile("w", suffix=".sftp",
                                         delete=False, newline="\n") as tf:
            tf.write("\n".join(lines) + "\n")
            batch = tf.name
        try:
            sftp_cmd = prefix + ["sftp", "-P", port] + ssh_opts
            if key:
                sftp_cmd += ["-i", key]
            sftp_cmd += ["-b", batch, "%s@%s" % (user, host)]
            run(sftp_cmd, env=lauf_env, geheim=passwort or None)
        finally:
            os.unlink(batch)
            if askpass:
                askpass.unlink(missing_ok=True)
        return
    raise RuntimeError("PROTOCOL unbekannt: %r (erlaubt: ssh, sftp, "
                       "local_mock)" % proto)


# ---------- Plugins ----------

def load_plugin(name):
    """Laedt plugins/<name>.py und prueft die Schnittstelle."""
    p = PLUGINS / ("%s.py" % name)
    if not p.is_file():
        raise RuntimeError("Plugin fehlt: %s" % p)
    spec = importlib.util.spec_from_file_location("wb_plugin_" + name, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "senden") or not callable(mod.senden):
        raise RuntimeError("Plugin %s hat keine Funktion senden()" % name)
    return mod


def artikel_liste(site):
    """Veröffentlichte Beitraege als einfache Dicts (für Plugins)."""
    content_dir = ROOT / site["content"]
    published, _ = collect_posts(content_dir)
    published.sort(key=lambda m: (m["date"], m["_mtime"], m["_slug"]), reverse=True)
    out = []
    for m in published:
        out.append({
            "slug": m["_slug"],
            "title": m["title"],
            "date": m["date"],
            "category": m["category"],
            "project": m["project"],
            "author": m["author"],
            "summary": m["summary"],
            "homepage": str(m.get("homepage", "")).lower() in ("true", "1", "yes"),
            "body": m["_body"],
            "body_html": markdown_to_html(m["_body"]),
        })
    return out


def artikel_hash(artikel):
    h = hashlib.sha256()
    h.update(json.dumps(artikel, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return h.hexdigest()


# ---------- Lauf je Seite ----------

def lauf_seite(site, raw_cfg, args, basis=None):
    name = site["name"]
    plugin = site.get("plugin") or "static"
    log("")
    log("=== Seite: %s (Plugin: %s) ===" % (name, plugin))
    hf = hash_file_for(site)

    if plugin == "static":
        published, skipped = build(site)
        log("Beitraege veroeffentlicht: %d" % len(published))
        for fname, reason in skipped:
            log("  uebersprungen: %s (%s)" % (fname, reason))
        h = dir_hash(DIST_ROOT / name)
    else:
        try:
            mod = load_plugin(plugin)
        except Exception as e:
            log("FEHLER beim Laden des Plugins: %s" % e)
            return 3
        artikel = artikel_liste(site)
        log("Beitraege veroeffentlicht: %d" % len(artikel))
        h = artikel_hash(artikel)

    log("Build-Hash: %s" % h)
    env = site_env(raw_cfg, site["env_prefix"])
    stand = "%s\n%s" % (h, ziel_fingerprint(env))

    if args.dry_run:
        log("DRY-RUN: kein Versand, kein Hash-Lauf.")
        if plugin == "static":
            log("Zugangsdaten-Datei: %s" % (args.secrets or "(aus konfig.json)"))
            log("Ziel: %s" % ziel_text(env))
        return 0

    if not args.force and hf.is_file():
        if hf.read_text(encoding="utf-8").strip() == stand:
            log("Nichts geaendert (Inhalt und Ziel gleich) - Versand uebersprungen.")
            log("Mit --force senden.")
            return 0

    try:
        if plugin == "static":
            if not env:
                env_pfad = getattr(args, "secrets_pfad", None) or args.secrets or "?"
                vorhanden = praefixe_aus_env(raw_cfg)
                zusatz = ""
                if vorhanden:
                    zusatz = " (vorhanden: %s)" % ", ".join(
                        p + "_*" for p in vorhanden)
                log("FEHLER: keine Werte mit Praefix %s_ in %s%s" % (
                    site["env_prefix"], env_pfad, zusatz))
                log("  Praefix der Website in der Verwaltung aendern oder "
                    "%s_*-Werte in .env eintragen." % site["env_prefix"])
                return 2
            log("Deploy per %s ..." % env.get("PROTOCOL", "?"))
            deploy(DIST_ROOT / name, env, basis)
        else:
            log("Plugin %s sendet %d Beitraege ..." % (plugin, len(artikel)))
            ergebnis = mod.senden(site, artikel, env, log)
            if ergebnis:
                log(str(ergebnis))
    except Exception as e:
        log("FEHLER beim Versand: %s" % e)
        return 3
    hf.write_text(stand + "\n", encoding="utf-8")
    log("FERTIG: versendet, Hash gespeichert in %s" % hf)
    return 0


# ---------- Main ----------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Web-Bahnhof Generator/Deployer")
    ap.add_argument("--version", action="version",
                    version="web-bahnhof %s" % __version__)
    ap.add_argument("--site", default="",
                    help="Name der Seite aus sites.json (Standard: alle)")
    ap.add_argument("--dry-run", action="store_true",
                    help="bauen und pruefen, aber nicht senden")
    ap.add_argument("--force", action="store_true",
                    help="Versand auch ohne Aenderung")
    ap.add_argument("--secrets", default="",
                    help="Pfad zur .env (Standard: env_datei aus konfig.json)")
    ap.add_argument("--konfig", default="",
                    help="Pfad zur konfig.json (Standard: Projektordner/konfig.json "
                         "oder Umgebungsvariable WEBAHNHOF_KONFIG)")
    ap.add_argument("--log", nargs="?", const=80, type=int, default=0,
                    metavar="N",
                    help="letzte N Zeilen aus .deploy.log zeigen und beenden")
    args = ap.parse_args(argv)

    if args.log:
        if LOGFILE.is_file():
            zeilen = LOGFILE.read_text(encoding="utf-8", errors="replace").splitlines()
            print("\n".join(zeilen[-max(1, args.log):]))
        else:
            print("Keine Logdatei: %s" % LOGFILE)
        return 0

    konfig = load_konfig(args.konfig or None)
    if args.konfig:
        os.environ["WEBAHNHOF_KONFIG"] = args.konfig
        konfig = load_konfig()
    sites = load_sites()
    if args.site:
        sites = [s for s in sites if s["name"] == args.site]
        if not sites:
            log("FEHLER: Seite %r nicht in %s" % (args.site, konfig["sites_datei"]))
            return 2
    if not sites:
        log("FEHLER: keine Seiten in %s" % konfig["sites_datei"])
        return 2

    # Ein Lauf zur Zeit: sonst loescht ein paralleler Build dist/ unter dem anderen.
    lock_fh = open(LOCK_FILE, "w")
    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
    log("Web-Bahnhof: Projekt %s" % ROOT)
    log("Logdatei: %s" % LOGFILE)
    log("Konfig: %s · .env: %s · Seiten: %s" % (
        konfig["pfad"], konfig["env_datei"], konfig["sites_datei"]))
    env_pfad = Path(args.secrets).expanduser() if args.secrets else konfig["env_datei"]
    args.secrets_pfad = env_pfad
    raw_cfg = load_secrets(env_pfad)

    basis = env_pfad.expanduser().resolve().parent
    rc = 0
    for site in sites:
        try:
            r = lauf_seite(site, raw_cfg, args, basis)
        except Exception as e:
            log("FEHLER: %s" % e)
            r = 3
        if r > rc:
            rc = r
    if not args.dry_run and not raw_cfg:
        log("Hinweis: %s nicht gefunden oder leer." % env_pfad)
    return rc


if __name__ == "__main__":
    sys.exit(main())
