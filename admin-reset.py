#!/usr/bin/env python3
"""Admin-Benutzer des Web-Bahnhof-CMS zurücksetzen – nur per CLI auf dem Host.

Aufruf:
  python3 admin-reset.py [NAME]
  printf 'neues-passwort' | python3 admin-reset.py [NAME]

Ohne NAME wird der erste Admin zurückgesetzt; gibt es keinen, wird "admin"
angelegt. Ein vorhandener Benutzer wird auf Rolle admin gesetzt und bekommt
ein neues Passwort (mindestens 8 Zeichen). Danach wird der Web-Bahnhof per
Python-Aufruf (bahnhof_start.py restart) neu gestartet, damit alte Sitzungen
abgemeldet sind.

Dieses Skript ist absichtlich ein eigenes CLI-Programm und im Verwaltungstool
(CMS) nicht aufrufbar.
"""
import getpass
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import verwaltung as vw  # noqa: E402



def passwort_lesen(name):
    if sys.stdin.isatty():
        p1 = getpass.getpass("Neues Admin-Passwort für %s: " % name)
        p2 = getpass.getpass("Wiederholen: ")
        if p1 != p2:
            print("Passwörter stimmen nicht überein.", file=sys.stderr)
            return None
        return p1
    return sys.stdin.readline().rstrip("\r\n")


def main(argv):
    name = (argv[1] if len(argv) > 1 else "").strip()
    if not name:
        admins = [b.get("name", "") for b in vw.benutzer_lesen()
                  if b.get("rolle") == "admin"]
        name = admins[0] if admins else "admin"
    passwort = passwort_lesen(name)
    if passwort is None:
        return 1
    if len(passwort) < 8:
        print("Passwort zu kurz (mindestens 8 Zeichen).", file=sys.stderr)
        return 1
    vorhanden = vw.benutzer_finden(name)
    if vorhanden is None:
        fehler = vw.benutzer_anlegen(name, passwort, "admin")
        if fehler:
            print(fehler, file=sys.stderr)
            return 1
        print("Admin angelegt: %s" % name)
    else:
        fehler = vw.benutzer_passwort_setzen(name, passwort)
        if fehler:
            print(fehler, file=sys.stderr)
            return 1
        fehler = vw.benutzer_rechte_setzen(name, "admin")
        if fehler:
            print(fehler, file=sys.stderr)
            return 1
        print("Admin zurückgesetzt: %s" % name)
    launcher = ROOT / "bahnhof_start.py"
    if launcher.is_file():
        r = subprocess.run([sys.executable, str(launcher), "restart"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            print("Web-Bahnhof neu gestartet – alte Sitzungen sind abgemeldet.")
        else:
            print("Hinweis: Neustart nicht moeglich (%s). Alte Sitzungen laufen "
                  "sonst bis zum Neustart weiter."
                  % ((r.stderr or r.stdout).strip() or "kein Start moeglich"),
                  file=sys.stderr)
    else:
        print("Hinweis: bahnhof_start.py fehlt – bitte CMS von Hand neu starten.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
