"""A7 Ausgabe-Bestätigung (Nachtrag zum Vertrag, Jasnah 25.11., nach dem ersten Live-Lauf).

Befund: „QualityLand.m4b“ (506 min) trägt im Tag ``asin`` die ASIN von „QualityLand 2.0“ (586 min).
Die Kapitel lehnte der Plan richtig ab, übernahm aber Titel, Serie und Sprache des falschen Buchs.

Regel: Audnexus-Buchdaten (Titel, Autor, Serie, Sprache) gelten nur, wenn die Ausgabe bestätigt ist:
- Kapitel-Antwort vorhanden und |runtimeLengthMs − Dateidauer| ≤ 60 000 ms, oder
- ohne Kapitel-Antwort: |runtimeLengthMin · 60 000 − Dateidauer| ≤ 120 000 ms
  (60 s Toleranz plus 60 s Minutenrundung).
Liegt eine Audnexus-Antwort vor, ist die Ausgabe aber nicht bestätigt: Hinweis
``audible-ausgabe-abweichend``, und Audnexus zählt für nichts.
"""

from __future__ import annotations

from conftest import PHM_MS, ffprobe, mit_dauer, phm_probe, planen


def test_falsche_asin_uebernimmt_keine_buchdaten(phm_audnexus):
    d = planen(ffprobe=(ffprobe("tschick"),), audnexus=phm_audnexus, asin_override="B08G9PRS1K", regionen=("us",))
    assert "audible-ausgabe-abweichend" in d["hinweise"]
    assert d["kapitel"]["quelle"] == "eingebettet"
    assert d["sprache"]["wert"] == "unbekannt"  # nicht „english“ aus dem fremden Buch
    assert d["ziel"]["relativ"] == "Wolfgang Herrndorf/Tschick/Tschick.m4b"  # Tags, nicht „Project Hail Mary“


def test_bestaetigt_ueber_kapitel(phm_audnexus):
    d = planen(ffprobe=(phm_probe(),), audnexus=phm_audnexus, asin_override="B08G9PRS1K", regionen=("us",))
    assert "audible-ausgabe-abweichend" not in d["hinweise"]
    assert d["sprache"]["quelle"] == "audible"
    assert d["ziel"]["relativ"] == "Andy Weir/Project Hail Mary/Project Hail Mary.m4b"


def test_bestaetigt_ueber_buchlaufzeit_ohne_kapitel(phm_audnexus):
    # Buch: runtimeLengthMin 970 → 58 200 000 ms; Grenze 120 000 ms
    for dauer, bestaetigt in ((58200000 + 120000, True), (58200000 - 120000, True), (58200000 + 120001, False)):
        d = planen(
            ffprobe=(mit_dauer(ffprobe("tschick"), dauer),),
            audnexus=(phm_audnexus[0],),
            asin_override="B08G9PRS1K",
            regionen=("us",),
        )
        assert (d["sprache"]["quelle"] == "audible") is bestaetigt, dauer
        assert ("audible-ausgabe-abweichend" in d["hinweise"]) is (not bestaetigt), dauer


def test_kapitel_vorrangig_vor_buchlaufzeit(phm_audnexus):
    # Kapitel-Antwort passt nicht (Δ > 60 s), Buchminuten würden passen (Δ ≤ 120 s): nicht bestätigt.
    d = planen(
        ffprobe=(mit_dauer(ffprobe("tschick"), PHM_MS + 90000),),
        audnexus=phm_audnexus,
        asin_override="B08G9PRS1K",
        regionen=("us",),
    )
    assert "audible-ausgabe-abweichend" in d["hinweise"]
    assert d["sprache"]["wert"] == "unbekannt"
