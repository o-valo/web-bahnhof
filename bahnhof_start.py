#!/usr/bin/env python3
"""Web-Bahnhof ohne systemd starten und steuern.

Aufrufe:
  python3 bahnhof_start.py start [--host 0.0.0.0] [--port 8090]
  python3 bahnhof_start.py stop
  python3 bahnhof_start.py restart
  python3 bahnhof_start.py status
  python3 bahnhof_start.py log [N] [--deploy]
  python3 bahnhof_start.py deploy [Optionen fuer web_bahnhof.py]

start startet im Hintergrund:
  - die Verwaltung (verwaltung.py, CMS) auf dem gewaehlten Port
  - eine Ueberwachung fuer content/, assets/, sites/, .env und sites.json;
    bei Aenderung wird web_bahnhof.py direkt per Python aufgerufen.

Logdateien im Projektordner:
  .bahnhof.log  Start, Stopp, CMS-Ausgaben, Ueberwachung
  .deploy.log   Bau und Versand (auch Fehler von sftp/ssh)
"""
import argparse
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PIDFILE = ROOT / ".bahnhof.pid"
STATEFILE = ROOT / ".bahnhof.state"
LOGFILE = ROOT / ".bahnhof.log"
DEPLOYLOG = ROOT / ".deploy.log"
MAX_LOGFILE = 512 * 1024
WATCH = ("content", "assets", "sites", ".env", "sites.json")
_log_lock = threading.Lock()


def log_line(msg):
    zeile = time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n"
    with _log_lock:
        try:
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write(zeile)
            if LOGFILE.stat().st_size > MAX_LOGFILE:
                rest = LOGFILE.read_text(encoding="utf-8", errors="replace")[-(MAX_LOGFILE // 2):]
                LOGFILE.write_text(rest, encoding="utf-8")
        except OSError:
            pass


def _pid_lebt(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def lauf_lesen():
    """PID und Zustand der laufenden Instanz oder None."""
    if not PIDFILE.is_file():
        return None
    try:
        pid = int(PIDFILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if not _pid_lebt(pid):
        return None
    daten = {"pid": pid, "host": "0.0.0.0", "port": 8090}
    try:
        roh = json.loads(STATEFILE.read_text(encoding="utf-8"))
        if isinstance(roh, dict):
            daten.update(roh)
    except (OSError, ValueError):
        pass
    return daten


def _port_belegt(port):
    s = socket.socket()
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", int(port))) == 0
    finally:
        s.close()


def _letzte_zeilen(datei, n=10):
    try:
        zeilen = Path(datei).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return zeilen[-n:]


def _watch_state():
    h = hashlib.sha256()
    for name in WATCH:
        p = ROOT / name
        if p.is_file():
            try:
                st = p.stat()
            except OSError:
                continue
            h.update(("%s|%d|%d\n" % (name, st.st_mtime_ns, st.st_size)).encode("utf-8"))
        elif p.is_dir():
            for f in sorted(p.rglob("*")):
                if not f.is_file():
                    continue
                try:
                    st = f.stat()
                except OSError:
                    continue
                rel = f.relative_to(ROOT).as_posix()
                h.update(("%s|%d|%d\n" % (rel, st.st_mtime_ns, st.st_size)).encode("utf-8"))
    return h.hexdigest()


def _cms_starten(host, port):
    return subprocess.Popen(
        [sys.executable, str(ROOT / "verwaltung.py"), "--host", str(host), "--port", str(port)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1)


def _cms_leser(proc):
    try:
        for zeile in proc.stdout:
            zeile = zeile.rstrip("\r\n")
            if zeile:
                log_line("cms | " + zeile)
    except (OSError, ValueError):
        pass


def daemon_loop(host, port):
    pid = os.getpid()
    PIDFILE.write_text("%d\n" % pid, encoding="utf-8")
    STATEFILE.write_text(json.dumps({
        "pid": pid, "host": str(host), "port": int(port),
        "start": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "script": str(Path(__file__).resolve()),
    }), encoding="utf-8")
    stop = {"ja": False}

    def beenden(signum, frame):
        stop["ja"] = True

    signal.signal(signal.SIGTERM, beenden)
    signal.signal(signal.SIGINT, beenden)
    log_line("Start: CMS http://%s:%s, Ueberwachung %s" % (host, port, ", ".join(WATCH)))
    cms = _cms_starten(host, port)
    threading.Thread(target=_cms_leser, args=(cms,), daemon=True).start()
    stand = _watch_state()
    try:
        while not stop["ja"]:
            if cms.poll() is not None:
                log_line("CMS beendet (rc %s), Neustart in 2s" % cms.returncode)
                for _ in range(4):
                    if stop["ja"]:
                        break
                    time.sleep(0.5)
                if stop["ja"]:
                    break
                cms = _cms_starten(host, port)
                threading.Thread(target=_cms_leser, args=(cms,), daemon=True).start()
            neu = _watch_state()
            if neu != stand:
                time.sleep(0.8)
                stand = _watch_state()
                log_line("Aenderung erkannt, baue und sende ...")
                r = subprocess.run([sys.executable, str(ROOT / "web_bahnhof.py")],
                                   cwd=str(ROOT), capture_output=True, text=True)
                for zeile in ((r.stdout or "") + (r.stderr or "")).splitlines():
                    if zeile.strip():
                        log_line("deploy | " + zeile.rstrip())
                log_line("Bau/Versand beendet (rc %d)" % r.returncode)
                stand = _watch_state()
            for _ in range(2):
                if stop["ja"]:
                    break
                time.sleep(0.5)
    finally:
        if cms.poll() is None:
            cms.terminate()
            try:
                cms.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cms.kill()
        log_line("Stopp: Web-Bahnhof beendet")
        try:
            if PIDFILE.is_file() and PIDFILE.read_text(encoding="utf-8").strip() == str(pid):
                PIDFILE.unlink()
        except OSError:
            pass
        try:
            if STATEFILE.is_file():
                STATEFILE.unlink()
        except OSError:
            pass


def env_host_port():
    """BAHNHOF_HOST und BAHNHOF_PORT aus .env lesen (sonst Vorgaben)."""
    host = os.environ.get("BAHNHOF_HOST", "").strip() or "0.0.0.0"
    port_roh = os.environ.get("BAHNHOF_PORT", "").strip() or "8090"
    try:
        from web_bahnhof import load_secrets
        daten = load_secrets(ROOT / ".env")
    except Exception:
        daten = {}
    host = str(daten.get("BAHNHOF_HOST", "")).strip() or host
    port_roh = str(daten.get("BAHNHOF_PORT", "")).strip() or port_roh
    try:
        port = int(port_roh)
    except ValueError:
        port = 8090
    return host, port


def _folge_logs(dateien, start_zeilen=10):
    """Zeigt Logdateien live im Terminal, bis Strg+C (Dienst laeuft weiter)."""
    pos = {}
    for datei in dateien:
        datei = Path(datei)
        try:
            daten = datei.read_bytes()
        except OSError:
            pos[datei] = 0
            continue
        pos[datei] = len(daten)
        text = daten.decode("utf-8", errors="replace")
        for z in text.splitlines()[-start_zeilen:]:
            print("%s | %s" % (datei.name, z))
    sys.stdout.flush()
    print("--- Live-Log laeuft (Strg+C beendet nur die Anzeige; Bahnhof laeuft weiter) ---")
    sys.stdout.flush()
    try:
        while True:
            for datei in dateien:
                datei = Path(datei)
                try:
                    daten = datei.read_bytes()
                except OSError:
                    continue
                alt = pos.get(datei, 0)
                if len(daten) < alt:
                    alt = 0
                if len(daten) > alt:
                    neu = daten[alt:].decode("utf-8", errors="replace")
                    pos[datei] = len(daten)
                    for z in neu.splitlines():
                        print("%s | %s" % (datei.name, z))
                    sys.stdout.flush()
            time.sleep(0.3)
    except KeyboardInterrupt:
        print("\n--- Log-Anzeige beendet; Bahnhof laeuft im Hintergrund weiter ---")
        print("Stoppen: python3 %s stop" % Path(__file__).resolve())
        return 0


def cmd_start(args):
    lauf = lauf_lesen()
    if lauf:
        print("Web-Bahnhof laeuft bereits (PID %d, Port %s)." % (lauf["pid"], lauf.get("port")))
        if not getattr(args, "kein_log", False):
            return _folge_logs([LOGFILE, DEPLOYLOG])
        return 0
    host, port = env_host_port()
    if args.host:
        host = args.host
    if args.port:
        port = int(args.port)
    if _port_belegt(port):
        print("FEHLER: Port %d ist schon belegt. Anderen Port nehmen: --port 8091" % port)
        return 1
    if not (ROOT / "verwaltung.py").is_file():
        print("FEHLER: verwaltung.py fehlt in %s" % ROOT)
        return 1
    env = dict(os.environ)
    if not env.get("HOME"):
        try:
            import pwd
            env["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
        except Exception:
            pass
    subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "_daemon",
         "--host", str(host), "--port", str(port)],
        cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    for _ in range(50):
        time.sleep(0.1)
        lauf = lauf_lesen()
        if lauf:
            time.sleep(0.3)
            print("Web-Bahnhof gestartet (PID %d)." % lauf["pid"])
            print("CMS: http://%s:%s" % (host, port))
            print("Logs: %s (Steuerung), %s (Bau/Versand)" % (LOGFILE, DEPLOYLOG))
            print("Status: python3 %s status" % Path(__file__).resolve())
            if not getattr(args, "kein_log", False):
                return _folge_logs([LOGFILE, DEPLOYLOG])
            return 0
    print("FEHLER: Start fehlgeschlagen. Letzte Zeilen aus %s:" % LOGFILE)
    for z in _letzte_zeilen(LOGFILE, 15):
        print("  " + z)
    return 1


def cmd_stop(args):
    lauf = lauf_lesen()
    if not lauf:
        try:
            if PIDFILE.exists():
                PIDFILE.unlink()
        except OSError:
            pass
        print("Web-Bahnhof laeuft nicht.")
        return 0
    pid = lauf["pid"]
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(100):
        time.sleep(0.1)
        if not _pid_lebt(pid):
            break
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
        time.sleep(0.2)
    try:
        if PIDFILE.exists():
            PIDFILE.unlink()
    except OSError:
        pass
    print("Web-Bahnhof gestoppt (PID %d)." % pid)
    return 0


def cmd_restart(args):
    cmd_stop(args)
    return cmd_start(args)


def cmd_status(args):
    lauf = lauf_lesen()
    if not lauf:
        print("Status: laeuft nicht.")
    else:
        print("Status: laeuft (PID %d)" % lauf["pid"])
        print("CMS: http://%s:%s" % (lauf.get("host"), lauf.get("port")))
        try:
            url = "http://127.0.0.1:%s/login" % lauf.get("port")
            with urllib.request.urlopen(url, timeout=2) as r:
                print("CMS /login: HTTP %s" % r.status)
        except Exception as e:
            print("CMS /login: nicht erreichbar (%s)" % e)
        try:
            print("Gestartet: %s" % lauf.get("start", "?"))
        except Exception:
            pass
    print("Logdateien: %s | %s" % (LOGFILE, DEPLOYLOG))
    print("--- letzte Zeilen %s ---" % LOGFILE)
    for z in _letzte_zeilen(LOGFILE, 10):
        print(z)
    print("--- letzte Zeilen %s ---" % DEPLOYLOG)
    for z in _letzte_zeilen(DEPLOYLOG, 10):
        print(z)
    return 0 if lauf else 1


def cmd_log(args):
    datei = DEPLOYLOG if args.deploy else LOGFILE
    if not datei.is_file():
        print("Keine Logdatei: %s" % datei)
        return 0
    print("Logdatei: %s" % datei)
    for z in _letzte_zeilen(datei, max(1, args.anzahl)):
        print(z)
    return 0


def cmd_deploy(args):
    cmd = [sys.executable, str(ROOT / "web_bahnhof.py")] + list(args.rest)
    print("Aufruf: %s" % " ".join(cmd))
    return subprocess.run(cmd, cwd=str(ROOT)).returncode


def main(argv=None):
    ap = argparse.ArgumentParser(description="Web-Bahnhof ohne systemd starten und steuern")
    sub = ap.add_subparsers(dest="befehl")
    p = sub.add_parser("start", help="CMS und Ueberwachung starten, Log live anzeigen")
    p.add_argument("--host", default=None, help="Standard: BAHNHOF_HOST aus .env oder 0.0.0.0")
    p.add_argument("--port", type=int, default=None, help="Standard: BAHNHOF_PORT aus .env oder 8090")
    p.add_argument("--kein-log", action="store_true", help="ohne Live-Log starten und sofort zurueckkehren")
    p.set_defaults(func=cmd_start)
    p = sub.add_parser("stop", help="Web-Bahnhof stoppen")
    p.set_defaults(func=cmd_stop)
    p = sub.add_parser("restart", help="Web-Bahnhof neu starten, Log live anzeigen")
    p.add_argument("--host", default=None, help="Standard: BAHNHOF_HOST aus .env oder 0.0.0.0")
    p.add_argument("--port", type=int, default=None, help="Standard: BAHNHOF_PORT aus .env oder 8090")
    p.add_argument("--kein-log", action="store_true", help="ohne Live-Log neu starten")
    p.set_defaults(func=cmd_restart)
    p = sub.add_parser("status", help="Status und letzte Logzeilen zeigen")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("log", help="Logdatei anzeigen")
    p.add_argument("anzahl", nargs="?", type=int, default=40)
    p.add_argument("--deploy", action="store_true", help=".deploy.log statt .bahnhof.log")
    p.set_defaults(func=cmd_log)
    p = sub.add_parser("deploy", help="web_bahnhof.py direkt aufrufen (Bau/Versand)")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_deploy)
    p = sub.add_parser("_daemon", help=argparse.SUPPRESS)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8090)
    args = ap.parse_args(argv)
    if args.befehl == "_daemon":
        daemon_loop(args.host, args.port)
        return 0
    if not getattr(args, "func", None):
        ap.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
