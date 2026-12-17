#!/usr/bin/env bash
# Web-Bahnhof: idempotentes Ausrollen auf dem Ziel-Host.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SECRETS="$PROJECT_DIR/.env"

echo "Web-Bahnhof installieren in: $PROJECT_DIR"

# 1) Verzeichnisse
mkdir -p "$PROJECT_DIR/content" "$PROJECT_DIR/assets" \
         "$PROJECT_DIR/templates" "$PROJECT_DIR/dist"

# 2) Vorlage .env im Projektordner (nicht ueberschreiben)
# Quelle ist .env.example, damit Vorlage und Code nicht auseinanderlaufen.
if [ ! -f "$SECRETS" ]; then
  if [ -f "$PROJECT_DIR/.env.example" ]; then
    cp "$PROJECT_DIR/.env.example" "$SECRETS"
    echo "Vorlage aus .env.example angelegt: $SECRETS"
  else
    cat > "$SECRETS" <<'EOF'
# Web-Bahnhof Zugangsdaten (nur auf dem Publish-Host ausfuellen)
# Bahnhof (CMS/Verwaltung): Adresse und Port
BAHNHOF_HOST=0.0.0.0
BAHNHOF_PORT=8090
# Praefix je Seite aus sites.json (env_prefix), Beispiel: STRATO
# Protokoll: sftp (Strato), ssh oder local_mock
STRATO_PROTOCOL=sftp
# Ziel: host allein ODER user@host (wie in der Shell: sftp user@host)
STRATO_HOST=CHANGE_ME
STRATO_PORT=22
STRATO_USER=
# Anmeldung: GENAU EINE Art eintragen, die andere Zeile leer lassen.
# Passwort (auch Einmal-Passwort von Strato) in STRATO_PASSWORD, ohne ''.
# STRATO_KEY_PATH ist der Pfad zu einer Schluesseldatei, kein Passwort.
# Beispiel Passwort:   STRATO_PASSWORD=Abc#123!xyz
# Beispiel Schluessel: STRATO_KEY_PATH=/pfad/zum/schluessel
STRATO_PASSWORD=
STRATO_KEY_PATH=
STRATO_REMOTE_DIR=CHANGE_ME
EOF
    echo "Vorlage angelegt: $SECRETS"
  fi
else
  echo "Vorhanden, bleibt unveraendert: $SECRETS"
fi
chmod 600 "$SECRETS"

# 3) Skripte ausfuehrbar
chmod +x "$PROJECT_DIR/web_bahnhof.py" "$PROJECT_DIR/verwaltung.py" "$PROJECT_DIR/admin-reset.py" "$PROJECT_DIR/admin-reset.sh" "$PROJECT_DIR/install_bahnhof.sh" "$PROJECT_DIR/bahnhof_start.py"

# 4) Initialer Probelauf (kein systemd notwendig)
echo
python3 "$PROJECT_DIR/web_bahnhof.py" --dry-run || true
echo
echo "Zugangsdaten eintragen in: $SECRETS"
echo "Protokoll: $SECRETS und Bau/Versand: $PROJECT_DIR/.deploy.log"
echo
if [ -f "$PROJECT_DIR/bahnhof_start.py" ]; then
  echo "Start ohne systemd (CMS + Ueberwachung):"
  echo "  python3 $PROJECT_DIR/bahnhof_start.py start"
  echo "  python3 $PROJECT_DIR/bahnhof_start.py status"
  echo "  python3 $PROJECT_DIR/bahnhof_start.py log"
  echo "  python3 $PROJECT_DIR/bahnhof_start.py stop"
  echo "Direkt bauen und senden:"
  echo "  python3 $PROJECT_DIR/web_bahnhof.py --force"
  echo "Log ansehen:"
  echo "  python3 $PROJECT_DIR/web_bahnhof.py --log 80"
fi
