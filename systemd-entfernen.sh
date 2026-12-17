#!/usr/bin/env bash
# Entfernt die früheren systemd-Benutzereinheiten des Web-Bahnhofs.
# Der Web-Bahnhof läuft danach per Python (ohne systemd):
#   python3 bahnhof_start.py start
set -u

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
WANTS_DIR="$UNIT_DIR/default.target.wants"
UNITS=(
    web-bahnhof.path
    web-bahnhof.service
    web-bahnhof-verwaltung.service
)

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now web-bahnhof.path web-bahnhof-verwaltung.service 2>/dev/null || true
    systemctl --user stop web-bahnhof.service 2>/dev/null || true
fi

for unit in "${UNITS[@]}"; do
    for datei in "$UNIT_DIR/$unit" "$WANTS_DIR/$unit"; do
        if [ -f "$datei" ] || [ -L "$datei" ]; then
            rm -f "$datei"
            echo "Entfernt: $datei"
        fi
    done
done

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload 2>/dev/null || true
    systemctl --user reset-failed 2>/dev/null || true
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "Fertig: keine systemd-Einheiten für den Web-Bahnhof mehr."
echo "Weiter ohne systemd:"
echo "  python3 \"$PROJECT_DIR/bahnhof_start.py\" start"
echo "  python3 \"$PROJECT_DIR/bahnhof_start.py\" status"
