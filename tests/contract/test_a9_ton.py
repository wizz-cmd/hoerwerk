"""Vertrag RFC-180 Phase 4, Kern: Sprache am Ton (von Jasnah, vor dem Bau, schreibgeschützt für den Bau).

Maß sind die Docstrings von ``hoerwerk.core.ton``, ``hoerwerk.core.sprache.regel_ton``, ``hoerwerk.core.plan.braucht_ton``
und ``hoerwerk.core.ffmpeg_args.argumente_stichprobe``. Fixtures unter ``fixtures/ton/``: echte Ausgaben von
``whisper-cli -dl`` auf pro (26.11.), einmal mit Ergebnis (Poirot), einmal an einer defekten Stelle (Bogle, leere WAV).
"""

from __future__ import annotations

import json

import pytest

from conftest import FIXTURES, chaptarr_1361, ffprobe, mit_dauer, planen
from hoerwerk.core.ffmpeg_args import argumente_stichprobe
from hoerwerk.core.model import PlanEingabe, Stichprobe, TonBefund
from hoerwerk.core.plan import braucht_ton, plan
from hoerwerk.core.serialisierung import plan_json
from hoerwerk.core.sprache import SPRACH_REGELN, regel_ton
from hoerwerk.core.ton import (TON_SCHWELLE_PPM, argumente_whisper, entscheide_ton, parse_erkennung,
                               stichproben_stellen)

TON = FIXTURES / "ton"


def befund(a=("en", 978_797), b=("en", 991_062), fehler=None) -> TonBefund:
    """Befund für DCC2 (eine Datei) mit zwei Stichproben."""
    name = ffprobe("dcc2")["format"]["filename"].rsplit("/", 1)[-1]
    if fehler:
        return TonBefund(stichproben=(), fehler=fehler)
    return TonBefund(stichproben=(Stichprobe(name, 13_735_122, *a), Stichprobe(name, 27_500_244, *b)))


def dcc2(ton: TonBefund | None, **kw) -> dict:
    return planen(ffprobe=(ffprobe("dcc2"),), chaptarr_buch=chaptarr_1361(), ton=ton, **kw)


# --- Parser und Argumente -------------------------------------------------------------------

def test_parse_echte_ausgabe():
    assert parse_erkennung((TON / "poirot-en.txt").read_text()) == ("en", 978_797)


def test_parse_leere_stichprobe_ist_kein_ergebnis():
    assert parse_erkennung((TON / "leer-fehler.txt").read_text()) == (None, None)


@pytest.mark.parametrize("p, ppm", [("1.000000", 1_000_000), ("0.800000", 800_000), ("0.7999995", 800_000),
                                    ("0.5", 500_000)])
def test_parse_p_exakt_in_millionstel(p, ppm):
    assert parse_erkennung(f"auto-detected language: de (p = {p})\n") == ("de", ppm)


def test_parse_letzte_zeile_gilt():
    text = "auto-detected language: la (p = 0.815718)\nauto-detected language: de (p = 0.996623)\n"
    assert parse_erkennung(text) == ("de", 996_623)


def test_argumente_wie_gemessen():
    assert argumente_whisper("/modell/ggml-base.bin", "/tmp/a.wav") == (
        "-m", "/modell/ggml-base.bin", "-l", "auto", "-dl", "-t", "4", "-f", "/tmp/a.wav")
    assert "-np" not in argumente_whisper("m", "w")
    assert argumente_stichprobe("/b/x.m4b", 66_666, "/tmp/a.wav") == (
        "-nostdin", "-v", "error", "-y", "-ss", "66.666", "-t", "30", "-i", "/b/x.m4b", "-vn", "-ac", "1",
        "-ar", "16000", "-c:a", "pcm_s16le", "/tmp/a.wav")
    assert argumente_stichprobe("-x.m4b", 5, "w")[9] == "./-x.m4b"
    assert argumente_stichprobe("/b/x.m4b", 5, "w")[5] == "0.005"


# --- Stellen ----------------------------------------------------------------------------------

def test_stellen_einzeldatei():
    probe = mit_dauer(ffprobe("dcc2"), 90_000)
    stellen = stichproben_stellen((probe,))
    assert [(s.datei, s.versatz_ms) for s in stellen] == [(probe["format"]["filename"].rsplit("/", 1)[-1], 30_000),
                                                           (probe["format"]["filename"].rsplit("/", 1)[-1], 60_000)]
    assert stellen[0].pfad == probe["format"]["filename"]


def test_stellen_mehrere_dateien_nach_kumulierter_laufzeit():
    eins, zwei = mit_dauer(ffprobe("follett_1"), 100_000), mit_dauer(ffprobe("follett_2"), 100_000)
    stellen = stichproben_stellen((zwei, eins))  # Reihenfolge der Eingabe ist bedeutungslos
    assert [s.pfad for s in stellen] == [eins["format"]["filename"], zwei["format"]["filename"]]
    assert [s.versatz_ms for s in stellen] == [66_666, 33_333]


def test_stellen_kurzes_buch_beginnt_bei_null_und_ohne_laufzeit_keine():
    assert [s.versatz_ms for s in stichproben_stellen((mit_dauer(ffprobe("dcc2"), 6_000),))] == [0, 0]
    assert stichproben_stellen((mit_dauer(ffprobe("dcc2"), 0),)) == ()


# --- Entscheidung (Kriterium 1: keine Fehlentscheidung) ---------------------------------------

@pytest.mark.parametrize("a, b, erwartet", [
    (("en", 978_797), ("en", 991_062), ("en", "einig")),
    (("EN", 900_000), ("en", 900_000), ("en", "einig")),
    (("en", 800_000), ("en", 800_000), ("en", "einig")),
    (("en", 799_999), ("en", 999_000), (None, "unter-schwelle")),
    (("la", 815_718), ("de", 996_623), (None, "uneinig")),
    ((None, None), ("en", 999_842), (None, "kein-ergebnis")),
])
def test_entscheidung(a, b, erwartet):
    assert entscheide_ton(befund(a, b)) == erwartet


def test_entscheidung_bei_fehler_und_falscher_zahl():
    assert entscheide_ton(befund(fehler="schranke")) == (None, "fehler")
    assert entscheide_ton(TonBefund(stichproben=befund().stichproben[:1])) == (None, "kein-ergebnis")


def test_regel_ton_ist_letztes_glied():
    assert SPRACH_REGELN[-1] is regel_ton
    assert len(SPRACH_REGELN) == 5


@pytest.mark.parametrize("a, b, bibliothek, klaerung", [
    (("en", 978_797), ("en", 991_062), "audiobook", []),
    (("de", 989_897), ("de", 993_268), "hoerbuecher", []),
    (("ja", 999_164), ("ja", 928_311), "klaerung", ["sprache-andere"]),
    (("la", 815_718), ("de", 996_623), "klaerung", ["sprache-unbekannt"]),
    (("en", 799_999), ("en", 999_000), "klaerung", ["sprache-unbekannt"]),
    ((None, None), ("en", 999_842), "klaerung", ["sprache-unbekannt"]),
])
def test_plan_mit_ton_verlaesst_klaerung_nur_bei_einigkeit(a, b, bibliothek, klaerung):
    d = dcc2(befund(a, b))
    assert d["ziel"]["bibliothek"] == bibliothek
    assert d["klaerung"] == klaerung


def test_plan_mit_ton_quelle_roh_und_befund_im_json():
    d = dcc2(befund())
    assert d["sprache"]["wert"] == "english" and d["sprache"]["quelle"] == "ton" and d["sprache"]["roh"] == "en"
    assert "sprache-aus-ton" in d["hinweise"]
    assert d["sprache"]["ton"] == {"fehler": None, "grund": "einig", "stichproben": [
        {"datei": befund().stichproben[0].datei, "versatz_ms": 13_735_122, "sprache": "en", "p_ppm": 978_797},
        {"datei": befund().stichproben[0].datei, "versatz_ms": 27_500_244, "sprache": "en", "p_ppm": 991_062}]}


def test_enthaltung_traegt_befund_und_grund():
    d = dcc2(befund(fehler="stichprobe-leer"))
    assert d["sprache"]["quelle"] == "keine" and d["sprache"]["wert"] == "unbekannt"
    assert d["sprache"]["ton"] == {"fehler": "stichprobe-leer", "grund": "fehler", "stichproben": []}
    assert "sprache-aus-ton" not in d["hinweise"]


def test_override_schlaegt_ton():
    d = dcc2(befund(("de", 999_000), ("de", 999_000)), overrides={"asin:B09345T1HY": "english"})
    assert d["sprache"]["quelle"] == "override" and d["sprache"]["wert"] == "english"


# --- Kriterium 2: braucht_ton -----------------------------------------------------------------

def test_braucht_ton_nur_ohne_sprache_und_ohne_befund():
    e = PlanEingabe(quelle_name="x", ffprobe=(ffprobe("dcc2"),), chaptarr_buch=chaptarr_1361())
    assert braucht_ton(e) is True
    assert braucht_ton(PlanEingabe(**{**e.__dict__, "ton": befund(fehler="schranke")})) is False
    assert braucht_ton(PlanEingabe(**{**e.__dict__, "overrides": {"asin:B09345T1HY": "german"}})) is False
    assert braucht_ton(PlanEingabe(**{**e.__dict__, "ffprobe": (mit_dauer(ffprobe("dcc2"), 0),)})) is False


def test_ohne_ton_bleibt_dcc2_in_klaerung():
    d = dcc2(None)
    assert d["klaerung"] == ["sprache-unbekannt"]
    assert "ton" not in d["sprache"]


# --- Kriterium 3: byte-gleich, ohne Gleitkomma -------------------------------------------------

def test_byte_gleich_und_ohne_float():
    e = PlanEingabe(quelle_name="x", ffprobe=(ffprobe("dcc2"),), chaptarr_buch=chaptarr_1361(), ton=befund())
    a, b = plan_json(plan(e)), plan_json(plan(e))
    assert a == b
    ton = json.loads(a)["sprache"]["ton"]
    assert all(isinstance(s["p_ppm"], int) for s in ton["stichproben"])

    # Nachtrag 26.11. (Bau-Bericht, Frage 1): „kein Gleitkomma“ heißt keine Zahl vom Typ float im Objekt;
    # der frühere Test auf ``.`` traf auch den Dateinamen ``….m4b``.
    def zahlen(x):
        if isinstance(x, dict):
            for v in x.values():
                yield from zahlen(v)
        elif isinstance(x, list):
            for v in x:
                yield from zahlen(v)
        else:
            yield x
    assert not any(isinstance(v, float) for v in zahlen(ton))
