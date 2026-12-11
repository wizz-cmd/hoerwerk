"""``scripts/chaptarr_einrichten.py`` gegen ein Ersatz-Chaptarr (kein Netz). Fehlerfälle zuerst."""

from __future__ import annotations

import copy
import importlib.util
import io
import json
from pathlib import Path

import pytest

SKRIPT = Path(__file__).resolve().parents[1] / "scripts" / "chaptarr_einrichten.py"
GEHEIM = "s3cr3t-schluessel"
HOOK = "http://hoerwerk:8080/hook/chaptarr"


def _modul():
    spec = importlib.util.spec_from_file_location("chaptarr_einrichten", SKRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class _Antwort(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


SCHEMA = [{"implementation": "Webhook", "implementationName": "Webhook", "configContract": "WebhookSettings",
           "name": "", "onGrab": False, "onReleaseImport": False, "onUpgrade": False, "onHealthIssue": False,
           "supportsOnGrab": True, "supportsOnReleaseImport": True, "includeHealthWarnings": False, "tags": [],
           "fields": [{"name": "url", "value": None}, {"name": "method", "value": 1},
                      {"name": "username", "value": None}, {"name": "password", "value": None}]},
          {"implementation": "Email", "fields": []}]


class Chaptarr:
    def __init__(self, convert=True, verbindung=None):
        self.profile = [{"id": 1, "name": "eBook", "convertMp3ToM4b": False},
                        {"id": 2, "name": "Audiobook", "convertMp3ToM4b": convert, "items": [{"q": 1}]}]
        self.notifications = [] if verbindung is None else [verbindung]
        self.anfragen = []

    def __call__(self, anfrage, timeout):
        m, url = anfrage.get_method(), anfrage.full_url
        assert anfrage.get_header("X-api-key") == GEHEIM
        pfad = url.split("8789", 1)[1]
        koerper = json.loads(anfrage.data) if anfrage.data else None
        self.anfragen.append((m, pfad, koerper))
        if m == "GET" and pfad == "/api/v1/qualityprofile":
            out = self.profile
        elif m == "GET" and pfad == "/api/v1/notification":
            out = self.notifications
        elif m == "GET" and pfad == "/api/v1/notification/schema":
            out = SCHEMA
        elif m == "PUT" and pfad.startswith("/api/v1/qualityprofile/"):
            self.profile = [koerper if p["id"] == koerper["id"] else p for p in self.profile]
            out = koerper
        elif m == "POST" and pfad.startswith("/api/v1/notification"):
            out = dict(koerper, id=9)
            self.notifications.append(out)
        elif m == "PUT" and pfad.startswith("/api/v1/notification/"):
            self.notifications = [koerper]
            out = koerper
        else:
            raise AssertionError(f"unerwartet {m} {pfad}")
        return _Antwort(json.dumps(out).encode())


def lauf(capsys, chaptarr, *args, env=None):
    code = _modul().main(list(args), env={"CHAPTARR_API_KEY": GEHEIM, "CHAPTARR_URL": "http://127.0.0.1:8789"}
                         if env is None else env, oeffne=chaptarr)
    out = capsys.readouterr()
    assert GEHEIM not in out.out + out.err
    return code, out.out + out.err


def schreibend(c):
    return [(m, p) for m, p, _ in c.anfragen if m != "GET"]


def test_ohne_schluessel_exit_2(capsys):
    c = Chaptarr()
    code, text = lauf(capsys, c, env={})
    assert code == 2 and "CHAPTARR_API_KEY" in text and c.anfragen == []


def test_profil_fehlt_exit_2(capsys):
    c = Chaptarr()
    code, text = lauf(capsys, c, "--profil", "Hörspiel")
    assert code == 2 and "Hörspiel" in text and schreibend(c) == []


def test_feld_fehlt_exit_2(capsys):
    c = Chaptarr()
    del c.profile[1]["convertMp3ToM4b"]
    code, _ = lauf(capsys, c)
    assert code == 2 and schreibend(c) == []


def test_pruefen_schreibt_nie(capsys):
    c = Chaptarr()
    code, text = lauf(capsys, c, "--pruefen")
    assert code == 1 and schreibend(c) == []
    assert "convertMp3ToM4b" in text and "hoerwerk" in text


def test_einrichten_dann_konform(capsys):
    c = Chaptarr()
    assert lauf(capsys, c)[0] == 0
    assert schreibend(c) == [("PUT", "/api/v1/qualityprofile/2"), ("POST", "/api/v1/notification?forceSave=true")]
    profil = c.profile[1]
    assert profil["convertMp3ToM4b"] is False and profil["items"] == [{"q": 1}]
    v = c.notifications[0]
    assert v["name"] == "hoerwerk" and v["implementation"] == "Webhook" and v["onReleaseImport"] is True
    assert v["onGrab"] is False and v["onUpgrade"] is False and v["onHealthIssue"] is False
    assert v["supportsOnGrab"] is True  # Fähigkeiten bleiben, wie Chaptarr sie meldet
    felder = {f["name"]: f["value"] for f in v["fields"]}
    assert felder["url"] == HOOK and felder["method"] == 1
    c.anfragen.clear()
    assert lauf(capsys, c, "--pruefen")[0] == 0
    assert lauf(capsys, c)[0] == 0
    assert schreibend(c) == []


def test_abweichende_verbindung_wird_korrigiert(capsys):
    alt = copy.deepcopy(SCHEMA[0])
    alt.update(id=4, name="hoerwerk", onGrab=True, onReleaseImport=True)
    alt["fields"][0]["value"] = "http://alt:1/x"
    c = Chaptarr(convert=False, verbindung=alt)
    assert lauf(capsys, c)[0] == 0
    assert schreibend(c) == [("PUT", "/api/v1/notification/4?forceSave=true")]
    v = c.notifications[0]
    assert v["onGrab"] is False and {f["name"]: f["value"] for f in v["fields"]}["url"] == HOOK


# --- Nachtrag 25.11. (Messung an Chaptarr 0.9.1000 beim Ausrollen) ---------------------------------

def test_profil_mit_konvertierungsziel_weicht_ab_und_soll_loescht_es():
    m = _modul()
    profil = {"id": 2, "name": "Audiobook", "convertMp3ToM4b": False, "convertToQualityId": 12}
    soll, weicht_ab = m.soll_profil([profil], "Audiobook")
    assert weicht_ab  # false allein reicht nicht, solange ein Ziel gesetzt ist
    assert soll["convertMp3ToM4b"] is False and soll["convertToQualityId"] is None


def test_maskierte_url_ist_keine_abweichung():
    m = _modul()
    soll = m.soll_verbindung(SCHEMA[0], HOOK)
    gemeldet = copy.deepcopy(soll)
    gemeldet["fields"] = [dict(f, value="********") if f["name"] == "url" else f for f in gemeldet["fields"]]
    assert m._ohne_maske(soll) == m._ohne_maske(gemeldet)
    anders = copy.deepcopy(soll)
    anders["onGrab"] = True
    assert m._ohne_maske(soll) != m._ohne_maske(anders)
