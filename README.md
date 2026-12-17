# Web-Bahnhof

![Web-Bahnhof – a robot in a station hall with tracks, signals and a locked server](web-bahnhof.jpg)

German version (the full guide): [README.ger.md](README.ger.md)

**Version 0.0.3** (17 Dec 2026) · License: AGPL-3.0-or-later · Changelog: [CHANGELOG.md](CHANGELOG.md)

A small static-site generator and deployer for a personal blog. Pure Python 3
(standard library only), no CDN, no database, no JavaScript.

## What it does

- **Strict gate:** reads `content/*.md`, checks the YAML frontmatter and builds
  only posts with `status: "published"`. Drafts and invalid files are logged
  and skipped — never built, never uploaded.
- **Static build:** converts Markdown (headings, lists, bold/italic, inline
  code, code blocks, blockquotes, links, images) to HTML and writes
  `dist/index.html` plus `dist/beitraege/<slug>.html`. `assets/` is copied to
  `dist/assets/`.
- **Hash check:** computes a SHA-256 over `dist/` and compares it with
  `.last_deploy_hash`. If neither content nor target changed, the upload is
  skipped (`--force` uploads anyway). The target includes the non-secret
  values from `.env` (protocol, host, port, user, remote directory, key path,
  URL; for password login the auth method, never the password), so a changed
  `.env` triggers a new upload.
- **Deploy:** `ssh`/`rsync --delete`, `sftp`, or `local_mock` (rsync into a
  local directory, for tests). For `sftp` with a password, `BatchMode=no` is
  set; otherwise `sftp -b` would suppress the password prompt. Login works as
  in the shell: `sftp USER@HOST`.
- **Automatic runs without systemd:** `bahnhof_start.py` starts the CMS and
  the watcher in the background with Python. It watches `content/`, `assets/`,
  `sites/`, `.env` and `sites.json` and calls `web_bahnhof.py` by Python when
  something changes.
- **One run at a time:** a `flock` on the hidden file `.web_bahnhof.lock`
  serializes builds so a watcher run and a manual run cannot delete `dist/`
  under each other.
- **Dark monospace layout:** minimal responsive template with inline CSS and no
  external fonts or scripts. All HTML is escaped.

## Requirements

- Python 3.8 or newer (standard library only)
- `sftp` client for `sftp`; `rsync` only for `ssh` and `local_mock`
- `sshpass` is optional for password login (`PASSWORD`); without it, OpenSSH
  asks a temporary helper script for the password. Key login does not need it
- No systemd needed; start, status, stop and logs use `bahnhof_start.py`

## Installation

```bash
cd ~/web-bahnhof
bash install_bahnhof.sh
```

The installer is idempotent and

1. creates `content/`, `assets/`, `templates/`, `dist/` in the project folder,
2. creates the template `.env` in the project folder (mode `600`) — an
   existing file is kept,
3. makes `web_bahnhof.py`, `verwaltung.py` and `bahnhof_start.py` executable,
4. runs an initial `python3 web_bahnhof.py --dry-run`,
5. prints the commands for start and logs (no systemd units).

Start without systemd:

```bash
python3 bahnhof_start.py start      # CMS + watcher; log runs live in the terminal
python3 bahnhof_start.py start --kein-log  # start only, no live log
python3 bahnhof_start.py status     # running? CMS port? recent log lines
python3 bahnhof_start.py log        # .bahnhof.log (control/CMS)
python3 bahnhof_start.py log --deploy  # .deploy.log (build/deploy)
python3 bahnhof_start.py stop

### Secrets

The repository contains the template `.env.example`. On the host that uploads
the site, copy it to `.env`, restrict the permissions and fill it in:

```bash
cp .env.example .env && chmod 600 .env
```

The address and port of the admin tool (CMS) are also kept in `.env`:

```ini
BAHNHOF_HOST=0.0.0.0
BAHNHOF_PORT=8090
```

`bahnhof_start.py` reads both on start; `--host`/`--port` on the command line
take precedence. If the lines are missing, `0.0.0.0` and `8090` are used
(existing `.env` files stay valid).

```ini
STRATO_PROTOCOL=sftp
# Target as in the shell: sftp user@host (or host and user separately)
STRATO_HOST=user@example.org
STRATO_PORT=22
STRATO_USER=
STRATO_REMOTE_DIR=/
# Login: use EXACTLY ONE method, leave the other line empty.
# A) Password login (for example Strato, including Strato's one-time password):
STRATO_PASSWORD='password with special#!chars'
STRATO_KEY_PATH=
# Without quotes, characters such as # $ ! = : ~ are allowed.
# B) Key login (the previous form, still valid):
# STRATO_PASSWORD=
# STRATO_KEY_PATH=/path/to/key
```

**Important:** `STRATO_KEY_PATH` is a file path, not a password. A password
(also Strato's one-time password) always goes into `STRATO_PASSWORD`.
Fill only one of the two lines and leave the other empty. Special characters
in a password do not need quotes.

The prefix (`STRATO_`) is the `env_prefix` of the site in `sites.json`. Each
additional site uses its own prefix (for example `SITE_FORUM_URL`).
`PASSWORD` and `KEY_PATH` are alternatives: if `PASSWORD` is set, password
login is used and `KEY_PATH` is ignored. If `PASSWORD` is empty or absent,
`KEY_PATH` is used as before — existing `.env` files stay valid without changes.
`STRATO_HOST` may be `host`, `user@host` or `sftp://user@host`. If `user@host`
is in the host, leave `STRATO_USER` empty. `STRATO_REMOTE_DIR` is the start
folder of the SFTP access (on Strato usually `/` or `/htdocs`).
`STRATO_PROTOCOL` is one of:

| Value | Effect |
|---|---|
| `ssh` | `rsync -avz --delete` via SSH to `STRATO_REMOTE_DIR` |
| `sftp` | Uploads built files with `sftp -b`; existing folders are reused, files are overwritten (the right way for Strato) |
| `local_mock` | `rsync -av --delete` into the local directory `STRATO_REMOTE_DIR` (tests) |

Note: `ssh` mirrors the remote directory and removes stale files; `sftp` only
creates directories and overwrites files.

Parsing `.env`: spaces around key and value and surrounding quotes (`"…"`/`'…'`)
are removed, `=` inside a value is kept, a UTF-8 BOM and `export KEY=…` are
accepted. Put a password with spaces or `#` in quotes; special characters
(`$`, `!`, `=`, spaces) stay unchanged. Without quotes, ` #` (space and hash)
starts a comment; a hash inside a value stays part of the value. A relative
`KEY_PATH` is resolved from the `.env` folder, then the home directory, then
the project folder. The key must exist and must be readable only by its owner
(`chmod 600`, otherwise the run stops with a clear message).

With `PASSWORD`, `sshpass -e` passes the password through the environment when
`sshpass` is installed. If it is missing, `web_bahnhof.py` uses the normal
OpenSSH `sftp`/`ssh` client with `SSH_ASKPASS`: a temporary helper script
(mode 700, deleted after the run) reads the password from the environment.
The password is never on the command line or in the log. `ssh` and `sftp`
still run non-interactively (`StrictHostKeyChecking=accept-new`,
`ConnectTimeout=15`, `NumberOfPasswordPrompts=1`): a wrong password or
unknown host fails (exit 3).
With `PASSWORD` and `sftp`, `BatchMode=no` is added: `sftp -b` would otherwise
silently set `BatchMode=yes` and ssh would never ask for the password. With
`KEY_PATH`, `BatchMode=yes` and `IdentitiesOnly=yes` remain: a
passphrase-protected key does not hang, but fails (exit 3).

## Log files

- `.deploy.log` in the project folder: every build/deploy line, including the
  command line without a password and the real `sftp`/`ssh` error message.
  Last 256 KB. Show it with `python3 web_bahnhof.py --log 80`.
- `.bahnhof.log` in the project folder: start/stop, CMS output and watcher
  messages from `bahnhof_start.py`. Show it with
  `python3 bahnhof_start.py log 80`.

`bahnhof_start.py start` (and `restart`) shows both files live in the
terminal; `Ctrl+C` stops only the display, the station keeps running.
`--kein-log` starts without the display.

Both files are in `.gitignore`.

## Writing a post

Create `content/YYYY-MM-DD-slug.md`:

```markdown
---
title: "A title"
date: "2026-12-17"
category: "Notes"
project: "example"
author: "Your Name"
status: "draft"
summary: "One sentence for the index."
---

Body text in Markdown.
```

Required fields: `title`, `date` (`YYYY-MM-DD`), `category`, `project`, `author`,
`status` (`draft` or `published`), `summary`. The URL slug is the file name
without the `YYYY-MM-DD-` prefix. Change `status` to `published` by hand when
the post is ready. Optional field `homepage: "true"` shows that post's body
on the start page (first matching published post wins).

## Building and deploying

```bash
python3 web_bahnhof.py                 # build, deploy if the hash changed
python3 web_bahnhof.py --dry-run       # build only, no upload, no hash write
python3 web_bahnhof.py --force         # upload even if the hash is unchanged
python3 web_bahnhof.py --secrets PATH  # use another secrets file
```

The file `.last_deploy_hash.<site>` in the project folder stores content and
target of the last upload. Logs show published posts, skipped files (with
reason), the build hash, the target (without password) and the output of the
upload; they are written to `.deploy.log` in the project folder (last
256 KB). In the CMS the log appears right after an action that triggers a
build. Exit codes: `0` OK, `2` secrets missing/empty, `3` deploy failed.

Directly with Python:

```bash
python3 bahnhof_start.py deploy --site NAME --force  # call web_bahnhof.py
python3 web_bahnhof.py --log 80                      # show the log
```

When `bahnhof_start.py start` is running, saving a file in `content/`,
`assets/`, `sites/`, `.env` or `sites.json` triggers a build/deploy:

```bash
python3 bahnhof_start.py status
python3 bahnhof_start.py log 80
python3 bahnhof_start.py log 80 --deploy
```

## Several sites and plugins

`sites.json` lists the targets. Each entry has `name`, `content`, optional
`assets`, `titel`, `manifest`, `plugin` (default `static`), `env_prefix` and
`design` (default `standard`, see “Design templates”).
`python3 web_bahnhof.py --site NAME` handles one site; without `--site` all
sites run. Dist output goes to `dist/<name>/`, the hash file is
`.last_deploy_hash.<name>`.

`plugin: "static"` is built in (ssh, sftp, local_mock). Any other value loads
`plugins/<name>.py`; the module needs `BESCHREIBUNG` and
`senden(site, artikel, env, log)`. `artikel` is the list of published posts
(dicts with `slug`, `title`, `date`, `category`, `project`, `author`,
`summary`, `body`, `body_html`), `env` holds the `.env` values with the site's
`env_prefix` removed. Example: `plugins/forum.py` posts each article as JSON
to `PREFIX_URL` (optional `PREFIX_TOKEN`).

Version: **0.0.3** (see `CHANGELOG.md`; `web_bahnhof.py --version`).

## Configuration

`konfig.json` in the project folder sets where config lives:

```json
{ "env_datei": ".env", "sites_datei": "sites.json", "api_freigabe": false }
```

- `api_freigabe` (default `false`): switch for API publishing. Only when `true`
  may `POST /api/artikel` publish an article with `"published": true`;
  otherwise `published` is ignored and new articles are drafts.
- Relative paths are relative to the folder of the config file.
- Absolute paths may point outside the project folder (for example
  `/etc/web-bahnhof/geheim.env`).
- `WEBAHNHOF_KONFIG=/path/konfig.json` or `--konfig /path/konfig.json` uses a
  different config file (both `web_bahnhof.py` and `verwaltung.py`).
- `web_bahnhof.py --secrets /path/file` still overrides the env file.

## Access and users

The admin tool requires a login with user name and password. Without users
the access is locked; the first admin is created on the host (the password is
asked in the terminal or read from stdin):

```bash
python3 verwaltung.py --benutzer-anlegen olav        # first user becomes admin
python3 verwaltung.py --benutzer-anlegen mira --rolle mitarbeiter \
    --websites my-site --websites-anlegen           # optional --websites-loeschen
python3 verwaltung.py --benutzer-passwort olav
python3 verwaltung.py --benutzer-loeschen mira
```

Passwords are stored only as PBKDF2 hashes in `.cms-benutzer.json` (mode 600,
in `.gitignore`). Sessions live in memory (12 h, cookie `wb_session`,
HttpOnly, SameSite=Lax; a restart logs everyone out).

Reset the admin (CLI on the host only, never in the CMS):

```bash
./admin-reset.sh [NAME]           # ask for a new password (min. 8 chars)
printf 'new-password' | ./admin-reset.sh [NAME]
```

`admin-reset.sh` is a bash script that calls `admin-reset.py` (both live in
the project folder; `admin-reset.py` also works directly with `python3`).

Without `NAME` the script picks the first admin, otherwise `admin` (created if
missing). An existing user is set to role `admin` and gets a new password;
then the Web-Bahnhof restarts via `bahnhof_start.py restart` so old sessions
are logged out.

Roles:

- **admin**: may do everything – manage users, API keys, create and delete
  websites, use every website.
- **mitarbeiter**: uses the assigned websites (`websites`, `*` = all): posts,
  media, pages & navigation. Creating/deleting websites only with the switches
  `websites_anlegen` / `websites_loeschen`. Users and API keys stay admin-only.

In the CMS, the **Benutzer** page (admin only) creates users, changes role,
websites and switches, sets passwords and removes users (your own user and the
last admin stay). The **Websites** page lists `sites.json`, creates new
websites (paths `sites/<name>/content` and `sites/<name>/assets`, prefix e. g.
`SITE_NAME`) and removes entries (files stay on disk; add `.env` values with
the prefix). The `api_freigabe` switch can only be changed in `konfig.json`,
never via API.

**Export / import:** On the **Websites** page, **Export** packs a website
(entry from `sites.json` with title, manifest, plugin, prefix and navigation,
plus `content/` and `assets/`) as `NAME-export.zip`; `.env`/secrets are not
included. `manifest.json` carries `format` (`web-bahnhof-export`) and
`version` (currently `1`, see “Backwards compatibility and updates”).
**Website importieren** reads such a ZIP and either creates a new website
at `sites/NAME/content` and `sites/NAME/assets` (field “Neuer Name” overrides
the name; the name must be new) or imports into an existing website (choice
“In bestehende Website”): then `content/` and `assets/` go into that
website's folders; entry, prefix and design stay unchanged. For a new
website the prefix is chosen so it works: values from the export if present
in `.env`, otherwise an existing prefix from `.env` (e.g. `STRATO`),
otherwise `SITE_NAME`; the form also allows an explicit choice. If a plugin
is missing, `static` is used (note in the message). Prefixes can be changed
on the **Websites** page at any time. Limits: ZIP max. 200 MB, 5000 files,
500 MB unpacked; unsafe paths/symlinks are rejected. Export and import need
`websites_anlegen` or `websites_loeschen` (or admin).

**Design templates:** Every website has its own design from
`templates/designs/NAME.css`: `standard` (dark, monospace), `hell` (light,
sans-serif), `zeitung` (paper colour, serif) and `kontrast` (black, yellow).
The design is stored as `design` in `sites.json` and chosen per website in
the CMS on the **Websites** page (admin or `websites_anlegen`; applies on the
next build, the preview shows it at once). Export includes the template as
`design/NAME.css`; import restores it, even when it is missing locally
(`templates/designs/NAME.css` is created then). If the template is missing
completely, `standard` is used (note in the message). Own template: add a CSS
file with the classes from `standard.css` at `templates/designs/NAME.css` –
the name then appears in the CMS.

## API keys

In the admin tool, **API-Keys** creates random keys (stored as SHA-256 hash in
`.api-keys.json`, mode 600). A key is shown once and can be deleted there.
`POST /api/deploy` on the admin port builds and sends the sites, with
`Authorization: Bearer <key>` or `X-API-Key: <key>`. An optional JSON body
`{"site": "name"}` limits the run to one site. When creating a key you can
choose an expiry (unlimited, 7/30/90 days, 1 year); expired keys are rejected.
Without a valid key the answer is 401.

`POST /api/artikel` on the admin port creates an article with the same key
(`Content-Type: application/json`) and then starts the build/deploy. Required:
`site` and `title`; optional `body` (Markdown), `date` (`YYYY-MM-DD`, default
today), `category`, `project`, `author`, `summary`, `published` (default
`homepage`, `schreibschutz` and `datei` (name of an existing `.md` file; only
the fields you send change). **New articles are drafts**; publishing happens
in the CMS or via API only when the `api_freigabe` switch in `konfig.json` is
`true`. While it is off, `published` is ignored and the status of an existing
file never changes (the answer then carries `"hinweis"`). If `summary` is
missing, the first line of `body` (without `#`) is used; without either the
answer is 400.
Answer: `{"ok": true, "gespeichert": true,
"datei": "…", "site": "…", "rc": 0, "log": "…"}`; errors as
`{"ok": false, "fehler": "…"}` with 400/401/413/415.

## Media

Media belongs to an article. Open an article in the admin tool, save it once,
then use **Medien zu diesem Artikel** to upload images, video, audio, PDF, ZIP
or TXT files (max. 200 MB). Files go to `assets/<article-name>/` and are copied
to `/assets/<article-name>/` by the build. **Hochladen und einfügen** adds the
Markdown snippet to the text; **Einfügen** adds an existing file again. The
snippets are:

- image: `![Alt](/assets/pic.png)`
- video (`.mp4`, `.webm`, `.ogv`, `.mov`) or audio: `![Text](/assets/clip.mp4)`
  becomes a player with controls
- file: `[download](/assets/doc.pdf)` gets a `download` attribute for PDF, ZIP,
  TXT, ODT, DOCX and EPUB

`POST /api/medien` on the admin port uploads media with the API key
(`Content-Type: multipart/form-data`, `Authorization: Bearer <key>` or
`X-API-Key: <key>`). Fields: `site`, `artikel` (file name of an existing
article, e. g. `2026-12-17-title.md`) or instead `ordner` (own media folder
under `assets/`), and the file in field `medium`. Allowed types as in the
CMS, max. 200 MB; duplicate names become `name-2.ext`. Answer:
`{"ok": true, "site": "…", "pfad": "<article>/pic.png",
"url": "/assets/<article>/pic.png", "snippet": "![Bild](/assets/…)",
"groesse": 12345, "key": "…"}`; errors with 400/401/413/415. No build is
triggered – call `POST /api/deploy` for that. Example:

```bash
curl -H "Authorization: Bearer $KEY" \
  -F site=my-site -F artikel=2026-12-17-title.md \
  -F medium=@pic.png http://cms-host:8090/api/medien
```

## Navigation and pages

`Start` and `Beiträge` are fixed. Each site in `sites.json` can add entries in
`navigation`:

- a page: `{ "titel": "Impressum", "seite": "impressum" }` → text from
  `<content>/seiten/impressum.md` (optional frontmatter `title`), built to
  `/seiten/impressum.html`
- an external link: `{ "titel": "GitHub", "url": "https://…" }` (opens in a
  new tab)

In the admin tool, **Seiten & Navigation** edits these pages, adds new pages or
links, edits links (title and address), moves entries up/down and removes them.
Page names are normalized (including uppercase letters and umlauts); an
existing page name opens the editor directly.

## Admin tool (CMS)

`verwaltung.py` is a small browser tool (standard library only) for writing and
releasing posts:

```bash
python3 verwaltung.py            # http://0.0.0.0:8090/
python3 verwaltung.py --port 8090
```

It shows one tab per site from `sites.json`, creates and edits posts, and
has a **Vorschau** button that opens the rendered article page without saving
(in the article list and in the form). The preview navigation stays inside
the preview: `Start`, `Beiträge` and custom pages open their preview pages
directly in the CMS. The article list shows date and time of the file (newest
first); drafts are at the top, older posts at the bottom.
The checkbox **Freigegeben (published)** releases a post. Saving writes the
file and then runs `web_bahnhof.py`; drafts stay out of the build. If `.env`
has no deploy target (all `<PREFIX>_*` values empty), the admin tool only
builds locally (`--dry-run`) and reports no error. Each
article can be deleted
(the file and the article's media move to `content/archiv/`); the checkbox
**Schreibschutz** protects it from deletion. The installer no longer creates
systemd units; start the CMS and watcher with `python3 bahnhof_start.py start`.

## Templates and layout

- `templates/base.html` — page shell with inline dark monospace CSS and footer
- `templates/post.html` — single post header and body

Placeholders are `{{SITE_TITLE}}`, `{{MANIFEST}}`, `{{TITLE}}`, `{{CONTENT}}`,
`{{HOME}}`, `{{BEITRAEGE}}`, `{{HOME_AN}}`, `{{BEITRAEGE_AN}}`, `{{DATE}}`,
`{{CATEGORY}}`, `{{PROJECT}}`, `{{AUTHOR}}`, `{{SUMMARY}}`, `{{BODY}}`.

## Editorial rules

`AGENTS.example.md` and `IDEAS.example.md` contain example rules and topic
ideas for AI agents that prepare drafts. Rule of thumb: an agent sets
`status: "draft"` only; publishing is always a human decision.

## Security notes

- Only `status: "published"` files leave the build step.
- Markdown text is HTML-escaped; raw HTML in a post is shown as text.
- Secrets live in `.env` in the project folder (`600`). The file is ignored
  by git. Keep it out of the repository and out of chats.
- No external requests from the generated pages.

## Backwards compatibility and updates

Newer versions must keep reading older data and exports:

- **Update:** Replace only the program files (`web_bahnhof.py`,
  `bahnhof_start.py`, `verwaltung.py`, `templates/`, `plugins/`,
  `admin-reset.py`, `admin-reset.sh`, `install_bahnhof.sh`). Data stays
  untouched: `sites.json`, `konfig.json`, `.env`, `content/`, `assets/`,
  `sites/`, `.cms-benutzer.json`, `.api-keys.json`, `.last_deploy_hash.*`.
  `install_bahnhof.sh` is idempotent, does not overwrite `.env` and no longer
  writes systemd units. Then run `python3 bahnhof_start.py restart` (or
  directly `python3 web_bahnhof.py --force`).
- **Export format:** `manifest.json` has `format` and `version`
  (`EXPORT_VERSION`, currently `1`). Import reads every version from
  `EXPORT_MIN_VERSION` (currently `1`) to `EXPORT_VERSION`; a missing version
  counts as `1`. Unknown fields are ignored, missing fields get defaults
  (design `standard`, plugin `static`, prefix `SITE_NAME`, navigation also
  as plain names). An export with a higher version than the running program
  is rejected with “Bitte den Web-Bahnhof aktualisieren” instead of a partial
  import.
- **Rule for new formats:** When the export format changes, raise
  `EXPORT_VERSION` and keep the import readers for all older versions; raise
  `EXPORT_MIN_VERSION` only with a reason. Old `sites.json` shapes (list or
  `{"sites": [...]}`), missing fields and old `.env` names
  (`DEPLOY_PROTOCOL` with prefix `STRATO`) stay readable; old API keys
  without `ablauf` count as unlimited.

## License

Copyright (C) 2026 Olav Surawski (o-valo).

AGPL-3.0-or-later — see [LICENSE](LICENSE). Powered by AI

This project was developed with the support of AI-assisted tools for the code
changes and the documentation. The code, the tests and the architecture
decisions come from a human being who is responsible for them; remaining
defects are the responsibility of the project.

The models used are not named. The tools used have no influence on the licence:
the project remains under AGPL-3.0-or-later (see [LICENSE](LICENSE)).

![Web-Bahnhof – Verwaltung (CMS) with the list of articles](foto.jpg)
