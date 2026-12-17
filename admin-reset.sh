#!/usr/bin/env bash
# Admin des Web-Bahnhof-CMS zurücksetzen – nur per CLI auf dem Host.
# Ruft admin-reset.py auf:  ./admin-reset.sh [NAME]
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$DIR/admin-reset.py" "$@"
