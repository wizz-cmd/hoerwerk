"""A2 Kapitelquelle nach RFC-180 §3.2 und OD-3 (Vertrag).

Rangfolge: audible (Δ Laufzeit ≤ 60 000 ms, inklusiv) → eingebettet (> 1 Kapitel)
→ je_datei (mehrere Dateien) → keine. Hinweis-Kennungen sind Vertrag:
``kapitel-titel-numerisch``, ``keine-kapitel``, ``audible-isaccurate-false``.
Klärungs-Kennung mit Präfix ``nummernfolge`` für lückenhafte „(N of M)“-Ordner.
"""

from __future__ import annotations

import copy

import pytest

from conftest import (
    als_datei,
    audnexus,
    chaptarr_1361,
    ffprobe,
    mit_dauer,
    mit_tags,
    ohne_kapitel,
    planen,
)
from hoerwerk.core.model import AudnexusAntwort

PHM_MS = 58244201  # runtimeLengthMs der Kapitel-Antwort B08G9PRS1K/us


def _phm(dauer_ms, phm_audnexus, **kw):
    return planen(
        ffprobe=(mit_dauer(ffprobe("tschick"), dauer_ms),),
        audnexus=phm_audnexus,
        asin_override="B08G9PRS1K",
        regionen=("us",),
        **kw,
    )


def test_audible_bei_passender_laufzeit(phm_audnexus):
    d = _phm(PHM_MS, phm_audnexus)
    k = d["kapitel"]
    assert k["quelle"] == "audible"
    assert len(k["liste"]) == 33
    assert k["liste"][0] == {"titel": "Opening Credits", "start_ms": 0, "ende_ms": 11264}
    assert k["liste"][-1]["titel"] == "End Credits"
    assert k["liste"][-1]["ende_ms"] == 58206218 + 37983


@pytest.mark.parametrize("delta", [60000, -60000, 0, 1])
def test_grenze_inklusiv_audible(delta, phm_audnexus):
    assert _phm(PHM_MS + delta, phm_audnexus)["kapitel"]["quelle"] == "audible"


@pytest.mark.parametrize("delta", [60001, -60001, 61000])
def test_jenseits_der_grenze_eingebettet(delta, phm_audnexus):
    d = _phm(PHM_MS + delta, phm_audnexus)
    assert d["kapitel"]["quelle"] == "eingebettet"
    assert len(d["kapitel"]["liste"]) == 49


def test_tschick_andere_ausgabe_wird_abgewiesen():
    """Datei 17 819 s / 49 Kapitel, Audnexus 22 732 s / 97 Kapitel: verschiedene Ausgaben."""
    d = planen(
        ffprobe=(ffprobe("tschick"),),
        audnexus=(audnexus("chapters", "B01HCY04HK", "de"), audnexus("book", "B01HCY04HK", "de")),
        asin_override="B01HCY04HK",
    )
    assert d["kapitel"]["quelle"] == "eingebettet"
    liste = d["kapitel"]["liste"]
    assert len(liste) == 49
    assert liste[0] == {"titel": "Kapitel 1", "start_ms": 0, "ende_ms": 393160}
    assert liste[-1]["ende_ms"] == 17819045


def test_region_unavailable_loest_audible_nie_aus():
    d = planen(
        ffprobe=(ffprobe("dcc2"),),
        audnexus=(audnexus("chapters", "B09345T1HY", "us"), audnexus("book", "B09345T1HY", "us")),
        chaptarr_buch=chaptarr_1361(),
        regionen=("us",),
    )
    assert d["asin"] == {"wert": "B09345T1HY", "herkunft": "chaptarr"}
    assert d["kapitel"]["quelle"] == "eingebettet"
    assert "kapitel-titel-numerisch" in d["hinweise"]


def test_erste_region_mit_kapiteln_gewinnt(phm_audnexus):
    de = copy.deepcopy(dict(phm_audnexus[1].body))
    de["chapters"] = [dict(c, title=f"DE {i}") for i, c in enumerate(de["chapters"])]
    d = planen(
        ffprobe=(mit_dauer(ffprobe("tschick"), PHM_MS),),
        audnexus=phm_audnexus + (AudnexusAntwort("chapters", "B08G9PRS1K", "de", de),),
        asin_override="B08G9PRS1K",
        regionen=("de", "us"),
    )
    assert d["kapitel"]["quelle"] == "audible"
    assert d["kapitel"]["liste"][0]["titel"] == "DE 0"


def test_isaccurate_false_nur_hinweis(phm_audnexus):
    kap = dict(phm_audnexus[1].body, isAccurate=False)
    d = planen(
        ffprobe=(mit_dauer(ffprobe("tschick"), PHM_MS),),
        audnexus=(phm_audnexus[0], AudnexusAntwort("chapters", "B08G9PRS1K", "us", kap)),
        asin_override="B08G9PRS1K",
        regionen=("us",),
    )
    assert d["kapitel"]["quelle"] == "audible"
    assert "audible-isaccurate-false" in d["hinweise"]


def test_eingebettet_nur_bei_mehr_als_einem_kapitel():
    zwei = planen(ffprobe=(ohne_kapitel(ffprobe("tschick"), behalte=2),))
    assert zwei["kapitel"]["quelle"] == "eingebettet"
    eins = planen(ffprobe=(ohne_kapitel(ffprobe("tschick"), behalte=1),))
    assert eins["kapitel"]["quelle"] == "keine"
    assert eins["kapitel"]["liste"] == []
    assert "keine-kapitel" in eins["hinweise"]


def test_keine_kapitel_ohne_jede_quelle():
    d = planen(ffprobe=(ohne_kapitel(ffprobe("tschick")),))
    assert d["kapitel"]["quelle"] == "keine"
    assert "keine-kapitel" in d["hinweise"]


def _drei_dateien(titel_gleich=True):
    f = ffprobe("follett_1")
    dateien = []
    for i in (1, 2, 3):
        x = als_datei(f, f"Buch ({i} of 3).mp3", track=str(i))
        if not titel_gleich:
            x = mit_tags(x, title=f"Teil {i}")
        dateien.append(x)
    return dateien


def test_je_datei_nummerierte_teile_heissen_teil_n():
    """Nachtrag 25.11. (Chris: „Setz deinen Vorschlag um“): „(N of M)“-Teile heißen „Teil N“ (deutsch/unbekannt)."""
    a, b, c = _drei_dateien()
    d = planen(ffprobe=(c, a, b))
    k = d["kapitel"]
    assert k["quelle"] == "je_datei"
    assert [x["titel"] for x in k["liste"]] == ["Teil 1", "Teil 2", "Teil 3"]
    assert [x["start_ms"] for x in k["liste"]] == [0, 1925687, 3851374]
    assert k["liste"][-1]["ende_ms"] == 5777061
    assert [x["name"] for x in d["quelle"]["dateien"]] == [
        "Buch (1 of 3).mp3", "Buch (2 of 3).mp3", "Buch (3 of 3).mp3"]
    assert d["quelle"]["dateien"][0]["codec"] == "mp3"


def test_je_datei_nummerierte_teile_englisch_heissen_part_n():
    d = planen(ffprobe=tuple(_drei_dateien()), overrides={"titel:Ken Follett/Fall of Giants: The Century Trilogy, Book 1": "english"})
    assert [x["titel"] for x in d["kapitel"]["liste"]] == ["Part 1", "Part 2", "Part 3"]


def test_je_datei_ohne_nummer_titel_aus_dateiname():
    f = ffprobe("follett_1")
    dateien = [als_datei(f, f"{n}.mp3", track=str(i)) for i, n in enumerate(("Anfang", "Mitte", "Schluss"), 1)]
    d = planen(ffprobe=tuple(dateien))
    assert [x["titel"] for x in d["kapitel"]["liste"]] == ["Anfang", "Mitte", "Schluss"]


def test_je_datei_titel_aus_tag_wenn_alle_verschieden():
    d = planen(ffprobe=tuple(_drei_dateien(titel_gleich=False)))
    assert [x["titel"] for x in d["kapitel"]["liste"]] == ["Teil 1", "Teil 2", "Teil 3"]


def test_natuerliche_sortierung_ohne_track_tag():
    f = mit_tags(ffprobe("follett_1"), track=None)
    dateien = [als_datei(f, f"Buch ({i} of 10).mp3") for i in range(1, 11)]
    d = planen(ffprobe=tuple(reversed(dateien)))
    assert [x["titel"] for x in d["kapitel"]["liste"]] == [f"Teil {i}" for i in range(1, 11)]
    assert [x["name"] for x in d["quelle"]["dateien"]] == [f"Buch ({i} of 10).mp3" for i in range(1, 11)]


def test_track_tag_vor_dateiname():
    f = ffprobe("follett_1")
    # Dateinamen absichtlich gegen die track-Reihenfolge
    dateien = [als_datei(f, f"{n}.mp3", track=t) for n, t in (("a", "3"), ("b", "1"), ("c", "2"))]
    d = planen(ffprobe=tuple(dateien))
    assert [x["name"] for x in d["quelle"]["dateien"]] == ["b.mp3", "c.mp3", "a.mp3"]


def test_follett_luecke_in_nummernfolge_ist_klaerung():
    d = planen(ffprobe=(ffprobe("follett_10"), ffprobe("follett_1"), ffprobe("follett_2")))
    assert d["status"] == "klaerung"
    assert d["ziel"]["bibliothek"] == "klaerung"
    assert any(g.startswith("nummernfolge") for g in d["klaerung"])
