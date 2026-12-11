"""Chaptarr- und ABS-Adapter mit ersetztem ``urlopen`` (kein Netz). Fehlerfälle zuerst."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from hoerwerk.adapters.abs_api import AbsApi
from hoerwerk.adapters.chaptarr_api import ChaptarrApi
from hoerwerk.adapters.http_json import DienstAusfall

GEHEIM = "s3cr3t-schluessel"


class _Antwort(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Netz:
    def __init__(self, *antworten):
        self.antworten, self.anfragen = list(antworten), []

    def __call__(self, anfrage, timeout):
        self.anfragen.append(anfrage)
        a = self.antworten.pop(0)
        if isinstance(a, Exception):
            raise a
        return _Antwort(a if isinstance(a, bytes) else json.dumps(a).encode())


LIBS = {"libraries": [
    {"id": "lib-en", "name": "Audiobooks", "folders": [{"fullPath": "/audiobooks"}]},
    {"id": "lib-de", "name": "Hörbücher", "folders": [{"fullPath": "/hoerbuecher/"}]},
]}


def test_chaptarr_http_fehler_nennt_keinen_schluessel():
    netz = Netz(urllib.error.HTTPError("http://c/api/v1/book/1", 401, "nein", {}, None))
    with pytest.raises(DienstAusfall) as e:
        ChaptarrApi("http://c", GEHEIM, oeffne=netz).hole_buch(1)
    assert "401" in str(e.value) and GEHEIM not in str(e.value)


def test_chaptarr_netzfehler():
    with pytest.raises(DienstAusfall):
        ChaptarrApi("http://c", GEHEIM, oeffne=Netz(urllib.error.URLError("weg"))).hole_buch(1)


def test_chaptarr_buch_kein_objekt():
    with pytest.raises(DienstAusfall):
        ChaptarrApi("http://c", GEHEIM, oeffne=Netz([1, 2])).hole_buch(1)


def test_abs_bibliothek_nicht_eindeutig():
    doppelt = {"libraries": LIBS["libraries"] + [{"id": "x", "folders": [{"fullPath": "/audiobooks"}]}]}
    with pytest.raises(DienstAusfall):
        AbsApi("http://a", GEHEIM, oeffne=Netz(doppelt)).scanne("audiobook")


def test_abs_unbekannte_bibliothek():
    with pytest.raises(DienstAusfall):
        AbsApi("http://a", GEHEIM, oeffne=Netz(LIBS)).scanne("klaerung")


def test_chaptarr_liest_und_meldet_zurueck():
    netz = Netz({"id": 5, "title": "T"}, b"")
    c = ChaptarrApi("http://chaptarr:8789/", GEHEIM, oeffne=netz)
    assert c.hole_buch(5)["title"] == "T"
    c.nicht_ueberwachen(5)
    lesen, melden = netz.anfragen
    assert lesen.get_method() == "GET" and lesen.full_url == "http://chaptarr:8789/api/v1/book/5"
    assert lesen.get_header("X-api-key") == GEHEIM
    assert melden.get_method() == "PUT" and melden.full_url == "http://chaptarr:8789/api/v1/book/monitor"
    assert json.loads(melden.data) == {"bookIds": [5], "monitored": False}


def test_abs_scannt_die_bibliothek_mit_dem_ordner():
    netz = Netz(LIBS, b"OK")
    AbsApi("http://ts-audiobookshelf:80", GEHEIM, oeffne=netz).scanne("hoerbuecher")
    liste, scan = netz.anfragen
    assert liste.full_url == "http://ts-audiobookshelf:80/api/libraries"
    assert scan.get_method() == "POST" and scan.full_url == "http://ts-audiobookshelf:80/api/libraries/lib-de/scan"
    assert scan.get_header("Authorization") == f"Bearer {GEHEIM}"
