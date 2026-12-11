"""A4 Zielpfad nach OD-4 und Entwurf P1, Antworten 5, 6, 10 (Vertrag).

- Titel: Chaptarr ``title`` → Audnexus ``title`` → Tag ``title``.
- Autor: Chaptarr ``author.authorName`` → Audnexus ``authors[0].name`` → Tag ``album_artist``.
  Tag ``artist`` ist nie der Autor (bei Audible-Dateien der Sprecher).
- Serie nur aus Audnexus ``seriesPrimary`` (Chaptarr-Serien sind ungemessen): ``Autor/Serie/NN - Titel/NN - Titel.m4b``.
- Zeichen: ``/`` und ``\\`` → ``-``, ``:`` → `` -``, Steuerzeichen und führende Punkte weg, NFC,
  jeder Pfadteil höchstens 255 Byte UTF-8 (an Zeichengrenze gekürzt). Der Apostroph bleibt.
- Kein Autor → Klärung ``autor-unbekannt``; ungültiger Titel → Klärung ``titel-ungueltig``;
  in beiden Fällen ``relativ`` = null. Sonst wird ``relativ`` auch bei Klärung berechnet.
"""

from __future__ import annotations

import unicodedata

import pytest

from conftest import phm_probe, chaptarr_1361, ffprobe, mit_tags, planen
from hoerwerk.core.model import AudnexusAntwort


def _ziel(**kw):
    return planen(**kw)["ziel"]


def test_dcc2_mit_chaptarr():
    z = _ziel(ffprobe=(ffprobe("dcc2"),), chaptarr_buch=chaptarr_1361(), regionen=())
    # Nachtrag 26.11. (test_a8): Serie aus dem Album-Tag, Audnexus kennt die ASIN nicht.
    assert z["relativ"] == ("Matt Dinniman/Dungeon Crawler Carl/02 - Carl's Doomsday Scenario/"
                            "02 - Carl's Doomsday Scenario.m4b")
    assert z["bibliothek"] == "klaerung"  # Sprache unbekannt, Pfad trotzdem berechnet


def test_autor_aus_album_artist_nicht_artist():
    z = _ziel(ffprobe=(ffprobe("tress"),))
    assert z["relativ"].startswith("Brandon Sanderson/")
    assert "Michael Kramer" not in z["relativ"]


def test_nur_artist_ist_kein_autor():
    d = planen(ffprobe=(ffprobe("dcc2"),), regionen=())
    assert d["ziel"]["relativ"] is None
    assert "autor-unbekannt" in d["klaerung"]


def _phm_mit(phm_audnexus, **buchfelder):
    buch = dict(phm_audnexus[0].body, **buchfelder)
    return (AudnexusAntwort("book", "B08G9PRS1K", "us", buch), phm_audnexus[1])


def test_audnexus_titel_und_autor_vor_tags(phm_audnexus):
    z = _ziel(ffprobe=(phm_probe(),), audnexus=phm_audnexus, asin_override="B08G9PRS1K", regionen=("us",))
    assert z["relativ"] == "Andy Weir/Project Hail Mary/Project Hail Mary.m4b"
    assert z["bibliothek"] == "audiobook"


@pytest.mark.parametrize(
    "position,teil",
    [("2", "02 - Project Hail Mary"), ("1.5", "01.5 - Project Hail Mary"), ("102", "102 - Project Hail Mary")],
)
def test_serie_mit_position(position, teil, phm_audnexus):
    an = _phm_mit(phm_audnexus, seriesPrimary={"asin": "X", "name": "Hail Series", "position": position})
    z = _ziel(ffprobe=(phm_probe(),), audnexus=an, asin_override="B08G9PRS1K", regionen=("us",))
    assert z["relativ"] == f"Andy Weir/Hail Series/{teil}/{teil}.m4b"


def test_serie_ohne_position(phm_audnexus):
    an = _phm_mit(phm_audnexus, seriesPrimary={"asin": "X", "name": "Hail Series"})
    z = _ziel(ffprobe=(phm_probe(),), audnexus=an, asin_override="B08G9PRS1K", regionen=("us",))
    assert z["relativ"] == "Andy Weir/Hail Series/Project Hail Mary/Project Hail Mary.m4b"


def _tress_titel(titel):
    return _ziel(ffprobe=(mit_tags(ffprobe("tress"), title=titel),))


def test_doppelpunkt():
    assert _tress_titel("Fall of Giants: The Century Trilogy, Book 1")["relativ"] == (
        "Brandon Sanderson/Fall of Giants - The Century Trilogy, Book 1/Fall of Giants - The Century Trilogy, Book 1.m4b"
    )


def test_schraegstrich_und_backslash():
    assert _tress_titel("AC/DC Story")["relativ"].split("/")[1] == "AC-DC Story"
    assert _tress_titel("A\\B")["relativ"].split("/")[1] == "A-B"


def test_fuehrender_punkt_und_steuerzeichen():
    assert _tress_titel(".Versteckt")["relativ"].split("/")[1] == "Versteckt"
    assert _tress_titel("Glo\x07cke")["relativ"].split("/")[1] == "Glocke"


def test_nfc():
    teil = _tress_titel("Die Bücherdiebin")["relativ"].split("/")[1]
    assert teil == "Die Bücherdiebin"
    assert unicodedata.is_normalized("NFC", teil)


def test_apostroph_bleibt():
    assert _tress_titel("Carl's Doomsday Scenario")["relativ"].split("/")[1] == "Carl's Doomsday Scenario"


def test_laenge_255_byte_an_zeichengrenze():
    rel = _tress_titel("ä" * 300)["relativ"]
    for teil in rel.split("/"):
        b = teil.encode("utf-8")
        assert len(b) <= 255
        b.decode("utf-8")  # keine zerschnittenen Zeichen
    assert rel.endswith(".m4b")


@pytest.mark.parametrize("titel", ["..", ".", "...", "", "\x01\x02"])
def test_ungueltiger_titel_ist_klaerung(titel):
    d = planen(ffprobe=(mit_tags(ffprobe("tress"), title=titel),))
    assert d["ziel"]["relativ"] is None
    assert d["ziel"]["bibliothek"] == "klaerung"
    assert "titel-ungueltig" in d["klaerung"]
