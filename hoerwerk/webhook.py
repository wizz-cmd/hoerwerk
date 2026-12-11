"""HTTP-Adapter des Dienstes: Chaptarr-Webhook, ``/healthz``, Worker-Thread, Konfiguration aus der Umgebung.

Dünn um :class:`hoerwerk.dienst.Dienst`: Hier wird nichts entschieden, nur angenommen, geweckt und gemeldet.
Standardbibliothek (``http.server``), keine Laufzeitabhängigkeit. Erreichbar nur im Docker-Netz ``mediarr``,
ohne veröffentlichten Port; das Netz ist die Auth (Entwurf P3, Form des Dienstes).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Mapping

from hoerwerk.adapters.abs_api import ORDNER_STANDARD, AbsApi
from hoerwerk.adapters.audnexus_http import AudnexusHttp
from hoerwerk.adapters.chaptarr_api import ChaptarrApi
from hoerwerk.adapters.whisper_cli import WhisperCliErkenner
from hoerwerk.core.errors import Bedienfehler
from hoerwerk.dienst import Dienst, DienstKonfig, build_dienst

#: Pfad, unter dem Chaptarr den Webhook schickt (Verbindung „hoerwerk“, ``scripts/chaptarr_einrichten.py``).
HOOK_PFAD = "/hook/chaptarr"

#: Obergrenze des Körpers. Ein Payload mit hundert ``bookFiles`` hat wenige zehn KB.
MAX_KOERPER = 1 << 20

#: Vorgaben für den Container (``docker-compose.hoerwerk.yml``); jede ist per Umgebungsvariable änderbar.
VORGABEN: Mapping[str, str] = {
    "HOERWERK_ZUSTAND": "/zustand",
    "HOERWERK_BIB_AUDIOBOOK": "/bib/audiobook",
    "HOERWERK_BIB_HOERBUECHER": "/bib/hoerbuecher",
    "HOERWERK_KLAERUNG": "/klaerung",
    "HOERWERK_TEXTFILE": "/textfile/hoerwerk.prom",
    "HOERWERK_PFAD_ABBILDUNG": "",
    "HOERWERK_ADRESSE": "0.0.0.0:8080",
    "HOERWERK_AUDNEXUS": "live",
    # Im Code aus, im Image live (``Dockerfile``): Wer außerhalb des Containers plant, bekommt den alten Plan.
    "HOERWERK_TON": "aus",
    "HOERWERK_ABS_ORDNER": ";".join(f"{k}={v}" for k, v in ORDNER_STANDARD.items()),
    "CHAPTARR_URL": "http://chaptarr:8789",
    "ABS_URL": "http://ts-audiobookshelf:80",
}


def _paare(text: str, name: str) -> tuple[tuple[str, str], ...]:
    """Liest ``a=b;c=d``.

    Raises:
        ValueError: ein Teil ohne ``=`` oder mit leerer Seite.
    """
    paare = []
    for teil in (t.strip() for t in text.split(";")):
        if not teil:
            continue
        von, gleich, nach = teil.partition("=")
        if not gleich or not von.strip() or not nach.strip():
            raise ValueError(f"{name}: {teil!r} ist kein Paar VON=NACH")
        paare.append((von.strip(), nach.strip()))
    return tuple(paare)


def _wert(env: Mapping[str, str], name: str) -> str:
    return env.get(name) or VORGABEN[name]


def konfig_aus_umgebung(env: Mapping[str, str] = os.environ) -> DienstKonfig:
    """Baut die Konfiguration aus Umgebungsvariablen (Vorgaben: :data:`VORGABEN`).

    Args:
        env: Die Umgebung.

    Returns:
        Die Konfiguration mit echter Uhr.

    Raises:
        ValueError: ``HOERWERK_PFAD_ABBILDUNG`` unlesbar.
    """
    return DienstKonfig(
        zustand=Path(_wert(env, "HOERWERK_ZUSTAND")),
        bibliotheken={"audiobook": Path(_wert(env, "HOERWERK_BIB_AUDIOBOOK")),
                      "hoerbuecher": Path(_wert(env, "HOERWERK_BIB_HOERBUECHER"))},
        klaerung=Path(_wert(env, "HOERWERK_KLAERUNG")),
        textfile=Path(_wert(env, "HOERWERK_TEXTFILE")),
        pfad_abbildung=_paare(env.get("HOERWERK_PFAD_ABBILDUNG", ""), "HOERWERK_PFAD_ABBILDUNG"),
        jetzt=time.time,
    )


def dienst_aus_umgebung(env: Mapping[str, str] = os.environ, *, schluessel_pflicht: bool = True) -> Dienst:
    """Composition Root für ``serve`` und die Fall-Befehle: Konfiguration, HTTP-Ports, Audnexus.

    Pattern: Composition Root — https://blog.ploeh.dk/2011/07/28/CompositionRoot/ — ARCHITECTURE.md#m3

    Die API-Schlüssel kommen nur aus der Umgebung (``env_file`` im Compose), nie aus einer Datei im Repo.

    Args:
        env: Die Umgebung.
        schluessel_pflicht: ``serve`` braucht beide Schlüssel; ``faelle``/``antwort``/``neu`` rufen weder
            Chaptarr noch ABS und laufen auch ohne.

    Returns:
        Den Dienst.

    Raises:
        Bedienfehler: Schlüssel fehlt (nur mit ``schluessel_pflicht``), Konfiguration unlesbar.
    """
    try:
        konfig = konfig_aus_umgebung(env)
        abs_ordner = dict(_paare(_wert(env, "HOERWERK_ABS_ORDNER"), "HOERWERK_ABS_ORDNER"))
    except ValueError as e:
        raise Bedienfehler(str(e)) from e
    fehlend = [n for n in ("CHAPTARR_API_KEY", "ABS_API_KEY") if not env.get(n)]
    if schluessel_pflicht and fehlend:
        raise Bedienfehler(f"Umgebung: {', '.join(fehlend)} fehlt")
    wahl = _wert(env, "HOERWERK_AUDNEXUS")
    if wahl not in ("live", "aus"):
        raise Bedienfehler(f"HOERWERK_AUDNEXUS={wahl}: erwartet live oder aus")
    ton = _wert(env, "HOERWERK_TON")
    if ton not in ("live", "aus"):
        raise Bedienfehler(f"HOERWERK_TON={ton}: erwartet live oder aus")
    tonerkenner = None
    if ton == "live":
        tonerkenner = WhisperCliErkenner()
        tonerkenner.pruefe_bereit()  # fehlt Modell oder Programm: Exit 2, nie still Klärung
    chaptarr = ChaptarrApi(_wert(env, "CHAPTARR_URL"), env.get("CHAPTARR_API_KEY", ""))
    try:
        return build_dienst(
            konfig, buchquelle=chaptarr, rueckmeldung=chaptarr,
            bibliotheksscan=AbsApi(_wert(env, "ABS_URL"), env.get("ABS_API_KEY", ""), ordner=abs_ordner),
            audnexus=AudnexusHttp() if wahl == "live" else None, tonerkenner=tonerkenner,
        )
    except ValueError as e:
        raise Bedienfehler(str(e)) from e


class Worker(threading.Thread):
    """Der eine Worker: ruft :meth:`Dienst.arbeite_ab` beim Start, nach jedem Webhook und alle ``intervall_s``.

    Ein einziger Worker heißt: nie zwei Bauten zugleich, und die Reihenfolge ist die des Spools.

    Args:
        dienst: Der Dienst.
        intervall_s: Längste Pause zwischen zwei Läufen; fällige Wiederholungen warten höchstens so lange.
    """

    def __init__(self, dienst: Any, *, intervall_s: float = 30.0) -> None:
        super().__init__(name="hoerwerk-worker", daemon=True)
        self.dienst = dienst
        self.intervall_s = intervall_s
        self._halt = threading.Event()
        #: ``time.monotonic()`` des letzten Lebenszeichens.
        self.puls = 0.0
        #: Beginn des laufenden ``arbeite_ab`` oder ``None``, wenn der Worker wartet.
        self.beschaeftigt_seit: float | None = None
        #: Letzte Ausnahme aus ``arbeite_ab`` oder ``None``.
        self.letzter_fehler: str | None = None

    def run(self) -> None:
        """Die Schleife; eine Ausnahme beendet sie nicht, sie steht in :attr:`letzter_fehler`."""
        while not self._halt.is_set():
            self.puls = time.monotonic()
            self.beschaeftigt_seit = self.puls
            try:
                self.dienst.arbeite_ab()
                self.letzter_fehler = None
            except Exception as e:  # Worker-Grenze: ein kaputter Lauf darf den Dienst nicht beenden
                self.letzter_fehler = f"{type(e).__name__}: {e}"
                print(f"hoerwerk: Worker: {self.letzter_fehler}", file=sys.stderr, flush=True)
            self.beschaeftigt_seit = None
            self.puls = time.monotonic()
            self.dienst.eingereiht.wait(self.intervall_s)
            self.dienst.eingereiht.clear()

    def halt(self) -> None:
        """Beendet die Schleife nach dem laufenden Auftrag; wartet darauf höchstens 10 s."""
        self._halt.set()
        self.dienst.eingereiht.set()
        if self.is_alive():
            self.join(timeout=10)

    def lebt(self, max_bau_s: float) -> str | None:
        """Prüft das Lebenszeichen.

        Ein Bau darf so lange dauern wie eine Sperre gilt (``max_bau_s``); im Leerlauf muss der Puls jünger
        sein als drei Intervalle.

        Returns:
            ``None`` wenn gesund, sonst den Grund.
        """
        if not self.is_alive():
            return "worker-tot"
        jetzt = time.monotonic()
        if self.beschaeftigt_seit is not None:
            return "worker-haengt" if jetzt - self.beschaeftigt_seit > max_bau_s else None
        if jetzt - self.puls > 3 * self.intervall_s + 5:
            return "worker-ohne-puls"
        if self.letzter_fehler:
            return f"worker-fehler: {self.letzter_fehler}"
        return None


def gesundheit(dienst: Any, worker: Worker | None) -> tuple[int, dict[str, Any]]:
    """Was ``GET /healthz`` meldet: Spool beschreibbar, Worker lebt, Metrik geschrieben.

    Pattern: Health Check API — https://microservices.io/patterns/observability/health-check-api.html — ARCHITECTURE.md#m8

    Returns:
        ``(200, {"ok": True})`` oder ``(503, {"ok": False, "grund": …})``.
    """
    gruende = []
    ordner = Path(dienst.spool.ordner)
    probe = ordner / f".healthz.{os.getpid()}.{threading.get_ident()}"
    try:
        ordner.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as e:
        gruende.append(f"spool: {e}")
    if worker is None:
        gruende.append("worker-fehlt")
    elif (grund := worker.lebt(float(dienst.konfig.sperre_max_alter_s))) is not None:
        gruende.append(grund)
    if dienst.metrik_fehler:
        gruende.append(f"metrik: {dienst.metrik_fehler}")
    if gruende:
        return HTTPStatus.SERVICE_UNAVAILABLE, {"ok": False, "grund": "; ".join(gruende)}
    return HTTPStatus.OK, {"ok": True}


class _Handler(BaseHTTPRequestHandler):
    server: "_Server"
    server_version = "hoerwerk"

    def _antworte(self, status: int, daten: Mapping[str, Any]) -> None:
        koerper = json.dumps(daten, ensure_ascii=False).encode("utf-8") + b"\n"
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(koerper)))
        self.end_headers()
        self.wfile.write(koerper)

    def do_GET(self) -> None:  # noqa: N802 (Name von http.server vorgegeben)
        if self.path.split("?", 1)[0] != "/healthz":
            return self._antworte(HTTPStatus.NOT_FOUND, {"status": "unbekannt"})
        status, befund = gesundheit(self.server.dienst, self.server.worker)
        self._antworte(status, befund)

    def do_POST(self) -> None:  # noqa: N802
        """Pattern: Guaranteed Delivery — https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html — ARCHITECTURE.md#m6

        Die Antwort geht erst hinaus, wenn ``nimm_an`` den Auftrag in den Spool geschrieben hat (I14).
        """
        if self.path.split("?", 1)[0] != HOOK_PFAD:
            return self._antworte(HTTPStatus.NOT_FOUND, {"status": "unbekannt"})
        try:
            laenge = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._antworte(HTTPStatus.BAD_REQUEST, {"status": "laenge-unlesbar"})
        if laenge > MAX_KOERPER:
            self.close_connection = True
            return self._antworte(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"status": "zu-gross"})
        try:
            payload = json.loads(self.rfile.read(laenge))
        except ValueError:
            return self._antworte(HTTPStatus.BAD_REQUEST, {"status": "kein-json"})
        if not isinstance(payload, dict):
            return self._antworte(HTTPStatus.BAD_REQUEST, {"status": "kein-objekt"})
        try:
            status, text = self.server.dienst.nimm_an(payload)
        except OSError as e:
            print(f"hoerwerk: Spool: {e}", file=sys.stderr, flush=True)
            return self._antworte(HTTPStatus.SERVICE_UNAVAILABLE, {"status": "spool-fehler"})
        self._antworte(status, {"status": text})

    do_PUT = do_POST  # Chaptarr bietet POST und PUT an (WebhookMethod)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (Signatur von http.server)
        # Healthchecks alle 30 s würden das Log füllen; Webhooks meldet der Dienst selbst.
        if self.path.split("?", 1)[0] != "/healthz":
            print(f"hoerwerk: http {self.address_string()} {format % args}", file=sys.stderr, flush=True)


class _Server(HTTPServer):
    def __init__(self, adresse: tuple[str, int], dienst: Any, worker: Worker | None) -> None:
        super().__init__(adresse, _Handler)
        self.dienst = dienst
        self.worker = worker


def erstelle_server(dienst: Any, worker: Worker | None, adresse: tuple[str, int]) -> HTTPServer:
    """Der HTTP-Server; ein Thread, eine Anfrage nach der anderen (``nimm_an`` ist kurz).

    Args:
        dienst: Der Dienst.
        worker: Der Worker für ``/healthz``.
        adresse: ``(Host, Port)``; Port 0 wählt einen freien (Tests).

    Returns:
        Den Server, noch nicht laufend.
    """
    return _Server(adresse, dienst, worker)


def serve(env: Mapping[str, str] = os.environ) -> int:
    """``hoerwerk serve``: Worker starten, HTTP bedienen, bei SIGTERM sauber enden.

    Returns:
        Exit-Code 0 nach SIGTERM/SIGINT.

    Raises:
        Bedienfehler: Konfiguration unvollständig.
    """
    dienst = dienst_aus_umgebung(env)
    host, _, port = _wert(env, "HOERWERK_ADRESSE").rpartition(":")
    try:
        adresse = (host or "0.0.0.0", int(port))
    except ValueError as e:
        raise Bedienfehler(f"HOERWERK_ADRESSE: {e}") from e
    worker = Worker(dienst)
    server = erstelle_server(dienst, worker, adresse)

    def ende(_sig: int, _frame: Any) -> None:
        # ``shutdown`` wartet auf ``serve_forever``; aus dem Signal-Handler im selben Thread hinge es.
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, ende)
    signal.signal(signal.SIGINT, ende)
    worker.start()
    print(f"hoerwerk: bereit auf {adresse[0]}:{adresse[1]}{HOOK_PFAD}", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        # Ein laufender Bau wird nicht abgewartet: Sein Arbeitsordner bleibt, die Sperre wird nach Alter
        # übernommen (Pflichtpunkt a), der Auftrag steht weiter im Spool.
        worker.halt()
    return 0
