"""A3 Sprache nach RFC-180 §3.3, mit Override (Entwurf P1, Antwort 1) als Regel 0 (Vertrag).

Rangfolge: override → audible (Buch-``language``, erste Region mit Treffer) → tag
(``language`` ohne Beachtung der Groß-/Kleinschreibung) → chaptarr (``language``) → keine.
Ein vorhandener, nicht abgebildeter Wert entscheidet sofort auf ``andere``; leer,
``und``, ``unknown`` fallen durch. Klärungs-Kennungen: ``sprache-unbekannt``, ``sprache-andere``.
"""

from __future__ import annotations

import pytest

from conftest import phm_probe, audnexus, chaptarr_1361, ffprobe, mit_tags, planen
from hoerwerk.core.model import AudnexusAntwort


def test_override_asin_schlaegt_audible(phm_audnexus):
    d = planen(
        ffprobe=(phm_probe(),),
        audnexus=phm_audnexus,
        asin_override="B08G9PRS1K",
        regionen=("us",),
        overrides={"asin:B08G9PRS1K": "german"},
    )
    assert d["sprache"]["wert"] == "german"
    assert d["sprache"]["quelle"] == "override"
    assert d["ziel"]["bibliothek"] == "hoerbuecher"


def test_override_titel_ohne_asin():
    d = planen(
        ffprobe=(ffprobe("tress"),),
        overrides={"titel:Brandon Sanderson/Tress of the Emerald Sea - A Cosmere Novel": "german"},
    )
    assert (d["sprache"]["wert"], d["sprache"]["quelle"]) == ("german", "override")


def test_audible_english(phm_audnexus):
    d = planen(ffprobe=(phm_probe(),), audnexus=phm_audnexus, asin_override="B08G9PRS1K", regionen=("us",))
    assert d["sprache"] == {"wert": "english", "quelle": "audible", "roh": "english"}
    assert d["ziel"]["bibliothek"] == "audiobook"


def test_audible_erste_region_mit_buchdaten(phm_audnexus):
    weg = AudnexusAntwort("book", "B08G9PRS1K", "de", {"error": {"code": "REGION_UNAVAILABLE"}})
    d = planen(
        ffprobe=(phm_probe(),),
        audnexus=(weg,) + phm_audnexus,
        asin_override="B08G9PRS1K",
        regionen=("de", "us"),
    )
    assert (d["sprache"]["wert"], d["sprache"]["quelle"]) == ("english", "audible")


def test_tag_grossgeschrieben_tress():
    d = planen(ffprobe=(ffprobe("tress"),))
    assert d["sprache"] == {"wert": "english", "quelle": "tag", "roh": "English"}
    assert d["ziel"]["bibliothek"] == "audiobook"


def test_chaptarr_sprache():
    buch = dict(chaptarr_1361(), language="German")
    d = planen(ffprobe=(ffprobe("dcc2"),), chaptarr_buch=buch, regionen=())
    assert (d["sprache"]["wert"], d["sprache"]["quelle"]) == ("german", "chaptarr")
    assert d["ziel"]["bibliothek"] == "hoerbuecher"


def test_keine_quelle_ist_klaerung():
    d = planen(
        ffprobe=(ffprobe("dcc2"),),
        audnexus=(audnexus("book", "B09345T1HY", "us"), audnexus("chapters", "B09345T1HY", "us")),
        chaptarr_buch=chaptarr_1361(),
        regionen=("us",),
    )
    assert d["sprache"]["wert"] == "unbekannt"
    assert d["sprache"]["quelle"] == "keine"
    assert d["ziel"]["bibliothek"] == "klaerung"
    assert d["status"] == "klaerung"
    assert "sprache-unbekannt" in d["klaerung"]


def test_andere_sprache_entscheidet_sofort(phm_audnexus):
    buch = dict(phm_audnexus[0].body, language="polish")
    d = planen(
        ffprobe=(mit_tags(phm_probe(), language="German"),),
        audnexus=(AudnexusAntwort("book", "B08G9PRS1K", "us", buch), phm_audnexus[1]),
        asin_override="B08G9PRS1K",
        regionen=("us",),
    )
    assert d["sprache"]["wert"] == "andere"
    assert d["sprache"]["roh"] == "polish"
    assert d["ziel"]["bibliothek"] == "klaerung"
    assert "sprache-andere" in d["klaerung"]


@pytest.mark.parametrize("leer", ["und", "unknown", ""])
def test_unbestimmt_faellt_durch(leer):
    buch = dict(chaptarr_1361(), language="english")
    d = planen(ffprobe=(mit_tags(ffprobe("dcc2"), language=leer),), chaptarr_buch=buch, regionen=())
    assert (d["sprache"]["wert"], d["sprache"]["quelle"]) == ("english", "chaptarr")


@pytest.mark.parametrize("roh", ["German", "german", "deutsch", "Deutsch", "de", "de-DE", "deu", "ger"])
def test_normalisierung_deutsch(roh):
    d = planen(ffprobe=(mit_tags(ffprobe("tress"), LANGUAGE=roh),))
    assert d["sprache"]["wert"] == "german"
    assert d["sprache"]["roh"] == roh


@pytest.mark.parametrize("roh", ["English", "english", "en", "eng", "en-US", "en-GB", "Englisch"])
def test_normalisierung_englisch(roh):
    d = planen(ffprobe=(mit_tags(ffprobe("tress"), LANGUAGE=roh),))
    assert d["sprache"]["wert"] == "english"
