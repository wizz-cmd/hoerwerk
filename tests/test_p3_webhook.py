"""HTTP-Adapter und Worker des Dienstes (RFC-180 Phase 3): Fehlerfälle zuerst, dann der Gutfall."""

from __future__ import annotations

import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from hoerwerk.webhook import MAX_KOERPER, Worker, erstelle_server, gesundheit, konfig_aus_umgebung


class _Dienst:
    """Ersatz-Dienst: zeichnet Aufrufe auf; ``spool`` muss nur ``ordner`` haben."""

    def __init__(self, tmp: Path, antwort=(202, "angenommen"), fehler: Exception | None = None):
        self.antwort, self.fehler, self.payloads, self.laeufe = antwort, fehler, [], 0
        self.spool = type("S", (), {"ordner": tmp / "spool"})()
        self.metrik_fehler = None
        self.eingereiht = threading.Event()
        self.konfig = type("K", (), {"sperre_max_alter_s": 7 * 3600})()

    def nimm_an(self, payload):
        if self.fehler:
            raise self.fehler
        self.payloads.append(payload)
        if self.antwort[0] == 202:
            self.eingereiht.set()  # wie Dienst._reihe_ein
        return self.antwort

    def arbeite_ab(self):
        self.laeufe += 1
        return []


@pytest.fixture
def server(tmp_path):
    laufend = []

    def starte(dienst, worker=None):
        srv = erstelle_server(dienst, worker, ("127.0.0.1", 0))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        laufend.append(srv)
        return srv.server_address[1]

    yield starte
    for srv in laufend:
        srv.shutdown()
        srv.server_close()


def _anfrage(port, methode, pfad, koerper: bytes | None = None, kopf=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(methode, pfad, body=koerper, headers=kopf or {"Content-Type": "application/json"})
    r = c.getresponse()
    daten = r.read()
    c.close()
    return r.status, daten


# --- Fehlerfälle --------------------------------------------------------------

def test_kein_json_ist_400(server, tmp_path):
    d = _Dienst(tmp_path)
    status, _ = _anfrage(server(d), "POST", "/hook/chaptarr", b"{kaputt")
    assert status == 400 and d.payloads == []


def test_json_ohne_objekt_ist_400(server, tmp_path):
    d = _Dienst(tmp_path)
    status, _ = _anfrage(server(d), "POST", "/hook/chaptarr", b"[1, 2]")
    assert status == 400 and d.payloads == []


def test_zu_grosser_koerper_ist_413(server, tmp_path):
    d = _Dienst(tmp_path)
    c = http.client.HTTPConnection("127.0.0.1", server(d), timeout=10)
    c.putrequest("POST", "/hook/chaptarr")
    c.putheader("Content-Length", str(MAX_KOERPER + 1))  # angekündigt; der Server liest den Körper nicht
    c.endheaders()
    r = c.getresponse()
    assert r.status == 413 and d.payloads == []
    c.close()


def test_falscher_pfad_ist_404(server, tmp_path):
    d = _Dienst(tmp_path)
    assert _anfrage(server(d), "POST", "/hook/anders", b"{}")[0] == 404
    assert _anfrage(server(d), "GET", "/", None)[0] == 404


def test_spool_nicht_beschreibbar_ist_503(server, tmp_path):
    d = _Dienst(tmp_path, fehler=PermissionError("schreibgeschützt"))
    status, daten = _anfrage(server(d), "POST", "/hook/chaptarr", b"{}")
    assert status == 503 and json.loads(daten)["status"] == "spool-fehler"


def test_healthz_ohne_lebenden_worker_ist_503(server, tmp_path):
    d = _Dienst(tmp_path)
    w = Worker(d, intervall_s=0.05)  # nie gestartet
    status, daten = _anfrage(server(d, w), "GET", "/healthz")
    assert status == 503 and json.loads(daten)["ok"] is False


def test_healthz_bei_nicht_beschreibbarem_spool_ist_503(tmp_path):
    d = _Dienst(tmp_path)
    d.spool.ordner.parent.mkdir(exist_ok=True)
    d.spool.ordner.write_text("keine Ordner")  # mkdir/Probe scheitern
    w = Worker(d, intervall_s=0.05)
    w.start()
    try:
        status, befund = gesundheit(d, w)
    finally:
        w.halt()
    assert status == 503 and "spool" in befund["grund"]


def test_healthz_bei_metrikfehler_ist_503(tmp_path):
    d = _Dienst(tmp_path)
    d.metrik_fehler = "Platte voll"
    w = Worker(d, intervall_s=0.05)
    w.start()
    try:
        status, befund = gesundheit(d, w)
    finally:
        w.halt()
    assert status == 503 and "metrik" in befund["grund"]


def test_worker_ueberlebt_ausnahme(tmp_path):
    d = _Dienst(tmp_path)
    n = {"x": 0}

    def kippt():
        n["x"] += 1
        if n["x"] == 1:
            raise OSError("einmal kaputt")
        return []

    d.arbeite_ab = kippt
    w = Worker(d, intervall_s=0.01)
    w.start()
    try:
        ende = time.monotonic() + 5
        while n["x"] < 3 and time.monotonic() < ende:
            time.sleep(0.01)
    finally:
        w.halt()
    assert n["x"] >= 3


def test_konfig_aus_umgebung_liest_abbildung_und_orte(tmp_path):
    k = konfig_aus_umgebung({"HOERWERK_ZUSTAND": str(tmp_path / "z"),
                             "HOERWERK_PFAD_ABBILDUNG": "/chaptarr/audiobooks=/quelle;/a=/b"})
    assert k.zustand == tmp_path / "z"
    assert k.pfad_abbildung == (("/chaptarr/audiobooks", "/quelle"), ("/a", "/b"))
    assert set(k.bibliotheken) == {"audiobook", "hoerbuecher"}
    assert k.jetzt() > 1_700_000_000


def test_konfig_aus_umgebung_lehnt_kaputte_abbildung_ab():
    with pytest.raises(ValueError):
        konfig_aus_umgebung({"HOERWERK_PFAD_ABBILDUNG": "ohne-gleichheitszeichen"})


# --- Gutfall ------------------------------------------------------------------

def test_webhook_reicht_payload_durch_und_weckt_den_worker(server, tmp_path):
    d = _Dienst(tmp_path)
    w = Worker(d, intervall_s=60)
    w.start()
    try:
        status, daten = _anfrage(server(d, w), "POST", "/hook/chaptarr", json.dumps({"eventType": "Test"}).encode())
        ende = time.monotonic() + 5
        while d.laeufe < 2 and time.monotonic() < ende:  # Lauf 1 beim Start, Lauf 2 nach dem Wecken
            time.sleep(0.01)
    finally:
        w.halt()
    assert status == 202 and json.loads(daten) == {"status": "angenommen"}
    assert d.payloads == [{"eventType": "Test"}]
    assert d.laeufe >= 2


def test_put_wie_post(server, tmp_path):
    d = _Dienst(tmp_path, antwort=(200, "bekannt"))
    status, daten = _anfrage(server(d), "PUT", "/hook/chaptarr", b"{}")
    assert status == 200 and json.loads(daten)["status"] == "bekannt"


def test_healthz_gesund(server, tmp_path):
    d = _Dienst(tmp_path)
    w = Worker(d, intervall_s=0.05)
    w.start()
    try:
        status, daten = _anfrage(server(d, w), "GET", "/healthz")
    finally:
        w.halt()
    assert status == 200 and json.loads(daten)["ok"] is True
    assert not any(p.name.startswith(".healthz") for p in d.spool.ordner.iterdir())
