"""Adapter: Audnexus live (ohne Netz, mit ersetztem ``urlopen``), Kassette, ffprobe, Chaptarr-Datei (I4)."""

from __future__ import annotations

import io
import json
import shutil
import urllib.error
from pathlib import Path

import pytest

from hoerwerk.adapters.audnexus_http import AudnexusHttp
from hoerwerk.adapters.audnexus_kassette import AudnexusKassette
from hoerwerk.adapters.chaptarr_datei import lade_chaptarr_buch
from hoerwerk.adapters.ffprobe import FfprobeProber
from hoerwerk.core.errors import AudnexusAusfall, Bedienfehler, ProbeFehler

KASSETTEN = Path(__file__).parent / "contract" / "fixtures" / "kassetten"


class _Antwort(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_fehler(code: int, body: bytes) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, "x", {}, io.BytesIO(body))


def _oeffne(ergebnis):
    gesehen = []

    def oeffne(anfrage, timeout):
        gesehen.append(anfrage.full_url)
        if isinstance(ergebnis, BaseException):
            raise ergebnis
        return _Antwort(ergebnis)

    return oeffne, gesehen


# --- Fehlerfälle zuerst -----------------------------------------------------

def test_http_5xx_ist_ausfall_auch_mit_fehlerkoerper():
    body = json.dumps({"error": {"code": "REGION_UNAVAILABLE"}}).encode()
    oeffne, _ = _oeffne(_http_fehler(503, body))
    with pytest.raises(AudnexusAusfall):
        AudnexusHttp(oeffne=oeffne).hole("book", "B08G9PRS1K", "us")


def test_http_4xx_ohne_error_code_ist_ausfall():
    oeffne, _ = _oeffne(_http_fehler(404, b"<html>not found</html>"))
    with pytest.raises(AudnexusAusfall):
        AudnexusHttp(oeffne=oeffne).hole("book", "B08G9PRS1K", "us")


def test_http_netzfehler_ist_ausfall():
    oeffne, _ = _oeffne(urllib.error.URLError("timed out"))
    with pytest.raises(AudnexusAusfall):
        AudnexusHttp(oeffne=oeffne).hole("chapters", "B08G9PRS1K", "us")


def test_http_kein_json_ist_ausfall():
    oeffne, _ = _oeffne(b"nicht json")
    with pytest.raises(AudnexusAusfall):
        AudnexusHttp(oeffne=oeffne).hole("book", "B08G9PRS1K", "us")


def test_kassette_fehlt_ist_ausfall(tmp_path):
    with pytest.raises(AudnexusAusfall):
        AudnexusKassette(tmp_path).hole("book", "B08G9PRS1K", "us")


def test_kassette_kein_objekt_ist_ausfall(tmp_path):
    (tmp_path / "us" / "B08G9PRS1K").mkdir(parents=True)
    (tmp_path / "us" / "B08G9PRS1K" / "book.json").write_text("[1]")
    with pytest.raises(AudnexusAusfall):
        AudnexusKassette(tmp_path).hole("book", "B08G9PRS1K", "us")


def test_ffprobe_fehlt_ist_probefehler(tmp_path):
    with pytest.raises(ProbeFehler):
        FfprobeProber(programm=str(tmp_path / "kein-ffprobe")).probe(str(tmp_path / "x.m4b"))


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="ffprobe fehlt")
def test_ffprobe_kaputte_datei_ist_probefehler(tmp_path):
    kaputt = tmp_path / "kaputt.m4b"
    kaputt.write_bytes(b"kein audio")
    with pytest.raises(ProbeFehler):
        FfprobeProber().probe(str(kaputt))


def test_chaptarr_datei_kein_objekt_ist_bedienfehler(tmp_path):
    f = tmp_path / "b.json"
    f.write_text("[]")
    with pytest.raises(Bedienfehler):
        lade_chaptarr_buch(f)


# --- Gutfälle ---------------------------------------------------------------

def test_http_url_und_antwort():
    body = (KASSETTEN / "us" / "B08G9PRS1K" / "chapters.json").read_bytes()
    oeffne, gesehen = _oeffne(body)
    a = AudnexusHttp(oeffne=oeffne).hole("chapters", "B08G9PRS1K", "us")
    assert gesehen == ["https://api.audnex.us/books/B08G9PRS1K/chapters?region=us"]
    assert (a.art, a.asin, a.region) == ("chapters", "B08G9PRS1K", "us")
    assert a.body["runtimeLengthMs"] == 58244201


def test_http_4xx_mit_error_code_ist_antwort():
    body = json.dumps({"error": {"code": "REGION_UNAVAILABLE"}}).encode()
    oeffne, gesehen = _oeffne(_http_fehler(404, body))
    a = AudnexusHttp(oeffne=oeffne).hole("book", "B09345T1HY", "de")
    assert gesehen == ["https://api.audnex.us/books/B09345T1HY?region=de"]
    assert a.body["error"]["code"] == "REGION_UNAVAILABLE"


def test_kassette_liest_angefragte_region():
    a = AudnexusKassette(KASSETTEN).hole("chapters", "B01HCY04HK", "de")
    assert a.region == "de"  # der Körper sagt "us"; maßgeblich ist die Anfrage
    assert a.body["region"] == "us"
