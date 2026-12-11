"""Vertrag Nachtrag 26.11. (Chris: „Schönheitsfehler beseitigen“), von Jasnah, schreibgeschützt für den Bau.

Befund am echten Buch (DCC2, 25.11.): eingebettete Kapitel „001“…„028“, Serie fehlt, weil Audnexus die ASIN nicht
kennt — die Quelle trägt sie im Album-Tag („Dungeon Crawler Carl, Book 2 - Carl's Doomsday Scenario“) und im
Dateinamen („(Dungeon Crawler Carl 02)“).

- Kapiteltitel, die nur aus Ziffern bestehen, heißen nach der Sprache „Kapitel N“ (deutsch, unbekannt, andere)
  bzw. „Chapter N“ (englisch), N ohne führende Nullen. Der Hinweis ``kapitel-titel-numerisch`` bleibt.
- Serie, erste passende Quelle gewinnt: Audnexus (bestätigte Ausgabe) → Chaptarr ``seriesTitle`` („Name #N“, erster
  Eintrag vor „;“) → Album-Tag „<Serie>, Book|Band|Teil|Folge|Buch N - <Titel>“, nur wenn <Titel> dem Plan-Titel
  entspricht (ohne Groß-/Kleinschreibung) → Dateiname „(<Serie> N)“ bzw. „(<Serie> #N)“/„(<Serie>, Book N)“ mit 1–3
  Ziffern; ein Name, der mit einer Ziffer beginnt („(12 of 57)“), zählt nicht. Hinweis ``serie-aus-<quelle>``
  (``chaptarr``, ``album``, ``dateiname``), wenn nicht Audnexus.
"""

from __future__ import annotations

import copy

import pytest

from conftest import als_datei, chaptarr_1361, ffprobe, mit_tags, planen

DCC2_SERIE = "Matt Dinniman/Dungeon Crawler Carl/02 - Carl's Doomsday Scenario/02 - Carl's Doomsday Scenario.m4b"
DCC2_FLACH = "Matt Dinniman/Carl's Doomsday Scenario/Carl's Doomsday Scenario.m4b"


def _dcc2(probe=None, buch=None, **kw):
    return planen(ffprobe=(probe or ffprobe("dcc2"),), chaptarr_buch=buch or chaptarr_1361(), **kw)


def _ohne_album(probe):
    return mit_tags(probe, album=None)


def test_ziffern_kapitel_englisch_heissen_chapter_n():
    d = _dcc2(overrides={"asin:B09345T1HY": "english"})
    titel = [k["titel"] for k in d["kapitel"]["liste"]]
    assert titel == [f"Chapter {i}" for i in range(1, 29)]
    assert "kapitel-titel-numerisch" in d["hinweise"]


def test_ziffern_kapitel_deutsch_und_unbekannt_heissen_kapitel_n():
    for overrides in ({"asin:B09345T1HY": "german"}, {}):
        d = _dcc2(overrides=overrides)
        assert [k["titel"] for k in d["kapitel"]["liste"]][:3] == ["Kapitel 1", "Kapitel 2", "Kapitel 3"]


def test_serie_aus_chaptarr_series_title():
    buch = dict(chaptarr_1361(), seriesTitle="Dungeon Crawler Carl #2; Dungeon Crawler Carl Season 1 #9")
    d = _dcc2(probe=als_datei(_ohne_album(ffprobe("dcc2")), "Carls Doomsday Scenario.m4b"), buch=buch,
              overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"] == DCC2_SERIE
    assert "serie-aus-chaptarr" in d["hinweise"]


def test_serie_aus_album_tag():
    d = _dcc2(probe=als_datei(ffprobe("dcc2"), "Carls Doomsday Scenario.m4b"), overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"] == DCC2_SERIE
    assert "serie-aus-album" in d["hinweise"]


def test_album_tag_mit_anderem_titel_zaehlt_nicht():
    probe = als_datei(mit_tags(ffprobe("dcc2"), album="Dungeon Crawler Carl, Book 3 - The Dungeon Anarchist's Cookbook"),
                      "Carls Doomsday Scenario.m4b")
    d = _dcc2(probe=probe, overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"] == DCC2_FLACH


def test_serie_aus_dateiname():
    d = _dcc2(probe=_ohne_album(ffprobe("dcc2")), overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"] == DCC2_SERIE
    assert "serie-aus-dateiname" in d["hinweise"]


def test_chaptarr_vor_album_vor_dateiname():
    buch = dict(chaptarr_1361(), seriesTitle="DCC #7")
    d = _dcc2(buch=buch, overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"].startswith("Matt Dinniman/DCC/07 - ")
    probe = als_datei(mit_tags(ffprobe("dcc2"), album="DCC, Book 5 - Carl's Doomsday Scenario"),
                      "Carls Doomsday Scenario (Dungeon Crawler Carl 02).m4b")
    d = _dcc2(probe=probe, overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"].startswith("Matt Dinniman/DCC/05 - ")


@pytest.mark.parametrize("name", [
    "Fall of Giants (12 of 57).m4b",
    "Carls Doomsday Scenario (Audiobook)(Fiction).m4b",
    "Carls Doomsday Scenario (2021).m4b",
    "Carls Doomsday Scenario.m4b",
])
def test_dateiname_ohne_serie(name):
    d = _dcc2(probe=als_datei(_ohne_album(ffprobe("dcc2")), name), overrides={"asin:B09345T1HY": "english"})
    assert d["ziel"]["relativ"] == DCC2_FLACH
    assert not any(h.startswith("serie-aus-") for h in d["hinweise"])


# --- ASIN: erste bestätigte gilt (Nachtrag 26.11., DCC8 „A Parade of Horribles“) -----------------------------
# Chaptarr nannte ``asin`` B0FXY1HVVW und ``audibleASIN`` B0FXY6DVJS; nur die zweite bestätigte Audible (Laufzeit).
# Regel: Unter den ASIN-Kandidaten in der bisherigen Reihenfolge gilt die erste, deren Audnexus-Antwort die Ausgabe
# bestätigt; bestätigt keine, bleibt es bei der ersten (wie bisher). Die Shell fragt Audnexus für jeden Kandidaten.

def test_zweite_chaptarr_asin_gilt_wenn_nur_sie_bestaetigt(phm_audnexus):
    from conftest import phm_probe
    d = planen(ffprobe=(phm_probe(),), audnexus=phm_audnexus,
               chaptarr_buch={"title": "Project Hail Mary", "asin": "B000000000", "audibleASIN": "B08G9PRS1K"})
    assert d["asin"] == {"wert": "B08G9PRS1K", "herkunft": "chaptarr"}
    assert d["kapitel"]["quelle"] == "audible"
    assert "asin-widerspruch" in d["hinweise"]


def test_ohne_bestaetigung_bleibt_die_erste(phm_audnexus):
    from conftest import phm_probe
    d = planen(ffprobe=(phm_probe(),), audnexus=(),
               chaptarr_buch={"title": "Project Hail Mary", "asin": "B000000000", "audibleASIN": "B08G9PRS1K"})
    assert d["asin"]["wert"] == "B000000000"
