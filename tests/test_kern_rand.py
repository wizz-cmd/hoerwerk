"""Kern: Randfälle außerhalb des Vertrags (Nummernfolge, ASIN-Vorrang, Serie, Fehlerplan, Kapitel mehrerer Dateien)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "contract"))

from conftest import als_datei, ffprobe, mit_dauer, mit_tags, planen  # noqa: E402
from hoerwerk.core.model import AudnexusAntwort, PlanEingabe  # noqa: E402
from hoerwerk.core.plan import plan_fehler, waehle_asin  # noqa: E402
from hoerwerk.core.serialisierung import plan_json  # noqa: E402
from hoerwerk.core.ziel import bereinige, kuerze, serien_nummer  # noqa: E402

KASSETTEN = Path(__file__).parent / "contract" / "fixtures" / "kassetten"


def _phm(art):
    body = json.loads((KASSETTEN / "us" / "B08G9PRS1K" / f"{art}.json").read_text())
    return AudnexusAntwort(art, "B08G9PRS1K", "us", body)


# --- Fehlerfälle zuerst -----------------------------------------------------

def test_nummernfolge_doppelt_ist_klaerung():
    f = ffprobe("follett_1")
    d = planen(ffprobe=(als_datei(f, "B (1 of 2).mp3"), als_datei(f, "B (1 of 2) kopie.mp3")))
    assert "nummernfolge-lueckenhaft" in d["klaerung"]


def test_nummernfolge_gemischt_ist_klaerung():
    f = ffprobe("follett_1")
    d = planen(ffprobe=(als_datei(f, "B (1 of 1).mp3"), als_datei(f, "Bonus.mp3")))
    assert "nummernfolge-gemischt" in d["klaerung"]
    assert d["status"] == "klaerung"


def test_mehrere_dateien_mit_kapiteln_sind_je_datei():
    """Regel 2 nur für Einzeldateien: wie Kapitel mehrerer Dateien zu verketten wären, ist offen."""
    t = ffprobe("tschick")
    d = planen(ffprobe=(als_datei(t, "a.m4b", track="1"), als_datei(t, "b.m4b", track="2")))
    assert d["kapitel"]["quelle"] == "je_datei"


def test_asin_widerspruch_ist_hinweis():
    d = planen(ffprobe=(ffprobe("tschick"),), asin_override="B01HCY04HK")
    assert d["asin"] == {"wert": "B01HCY04HK", "herkunft": "override"}
    assert "asin-widerspruch" in d["hinweise"]


def test_ungueltige_tag_asin_wird_ignoriert():
    d = planen(ffprobe=(mit_tags(ffprobe("tschick"), asin="kurz"),))
    assert d["asin"] == {"wert": None, "herkunft": "keine"}


def test_serie_position_unlesbar_ist_hinweis():
    buch = dict(_phm("book").body, seriesPrimary={"name": "S", "position": "Band zwei"})
    d = planen(
        ffprobe=(mit_dauer(ffprobe("tschick"), 58244201),),  # bestätigte Ausgabe (Vertrag A7)
        audnexus=(AudnexusAntwort("book", "B08G9PRS1K", "us", buch), _phm("chapters")),
        asin_override="B08G9PRS1K",
        regionen=("us",),
    )
    assert d["ziel"]["relativ"] == "Andy Weir/S/Project Hail Mary/Project Hail Mary.m4b"
    assert "serie-position-unlesbar" in d["hinweise"]


def test_fehlerplan_entscheidet_nichts():
    e = PlanEingabe(quelle_name="x", ffprobe=(ffprobe("tress"),))
    d = json.loads(plan_json(plan_fehler(e, "fehler-audnexus")))
    assert d["status"] == "fehler"
    assert d["ziel"] == {"bibliothek": "klaerung", "relativ": None}
    assert d["kapitel"]["liste"] == []
    assert d["hinweise"] == ["fehler-audnexus"]
    assert d["quelle"]["dateien"][0]["name"] == "Tress of the Emerald Sea - A Cosmere Novel.m4b"


def test_bereinige_nur_punkte_und_leerraum_wird_leer():
    assert bereinige(" . . ") == ""
    assert bereinige("Ä") == "Ä"  # NFC


# --- Gutfälle ---------------------------------------------------------------

def test_waehle_asin_vorrang_chaptarr_vor_tag():
    e = PlanEingabe(quelle_name="x", ffprobe=(ffprobe("tschick"),), chaptarr_buch={"asin": "B09345T1HY"})
    a = waehle_asin(e)
    assert (a.wert, a.herkunft) == ("B09345T1HY", "chaptarr")


def test_serien_nummer():
    assert [serien_nummer(x) for x in ("2", 2, "1.5", "102", "02", None, "x")] == [
        "02", "02", "01.5", "102", "02", None, None]


def test_kuerze_laesst_kurze_namen():
    assert kuerze("Tschick") == "Tschick"


def test_lange_titel_ordner_gleich_dateistamm():
    rel = planen(ffprobe=(mit_tags(ffprobe("tress"), title="ä" * 300),))["ziel"]["relativ"]
    _, ordner, datei = rel.split("/")
    assert datei == ordner + ".m4b"
