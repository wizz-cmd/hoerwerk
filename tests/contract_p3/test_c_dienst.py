"""Vertrag RFC-180 Phase 3: Dienst, Ablage in der Bibliothek, Klärung (von Jasnah, vor dem Bau, schreibgeschützt).

Maß sind die Docstrings von ``hoerwerk.dienst``, ``hoerwerk.core.auftrag`` und ``hoerwerk.adapters.bibliothek``.
Echte Datei-Adapter und echtes ffmpeg gegen kleine, im Test erzeugte Dateien; Chaptarr und ABS als Ersatz-Objekte.
Audnexus ist aus (``audnexus=None``); die Sprache kommt aus Chaptarr-``language`` oder aus einer Antwort.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from hoerwerk.adapters.bibliothek import BibliothekAblage
from hoerwerk.core.auftrag import Auftrag, auftrag_aus_payload
from hoerwerk.core.errors import BauFehler
from hoerwerk.dienst import DienstKonfig, build_dienst

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg fehlt")

CHAPTARR_ROOT = "/mnt/storage/chaptarr-spike/audiobooks"  # Pfade im Payload, wie Chaptarr sie meldet


# --- Hilfen -----------------------------------------------------------------

def m4b(pfad: Path, titel: str, autor: str, sekunden: int = 6) -> Path:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    meta = pfad.with_suffix(".ffmeta")
    meta.write_text(";FFMETADATA1\n" + f"title={titel}\nalbum_artist={autor}\n"
                    "\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=3000\ntitle=Eins\n"
                    f"\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=3000\nEND={sekunden * 1000}\ntitle=Zwei\n")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=330:duration={sekunden}",
                    "-i", str(meta), "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1", "-c:a", "aac",
                    "-b:a", "48k", "-f", "mp4", str(pfad)], check=True, timeout=60)
    meta.unlink()
    return pfad


class FakeChaptarr:
    def __init__(self, buecher: dict[int, dict]):
        self.buecher = buecher
        self.nicht_ueberwacht: list[int] = []

    def hole_buch(self, buch_id: int) -> dict:
        return self.buecher[buch_id]

    def nicht_ueberwachen(self, buch_id: int) -> None:
        self.nicht_ueberwacht.append(buch_id)


class FakeABS:
    def __init__(self):
        self.scans: list[str] = []

    def scanne(self, bibliothek: str) -> None:
        self.scans.append(bibliothek)


def payload(buch_id: int, titel: str, dateien: list[str], event: str = "Download") -> dict:
    return {"eventType": event, "instanceName": "Chaptarr", "author": {"name": "x"},
            "book": {"id": buch_id, "title": titel},
            "bookFiles": [{"id": i, "path": p, "quality": "M4B", "size": 1} for i, p in enumerate(dateien)],
            "isUpgrade": False, "downloadClient": "qBittorrent", "downloadId": "ABC"}


def buch(titel: str, autor: str, sprache: str | None = None) -> dict:
    d = {"id": 1, "title": titel, "author": {"authorName": autor}, "asin": None, "audibleASIN": None}
    if sprache:
        d["language"] = sprache
    return d


@pytest.fixture
def welt(tmp_path):
    """Chaptarr-Root (lokal), zwei Bibliotheken, Klärung, Zustand, textfile, Dienst-Fabrik."""
    root = tmp_path / "chaptarr-root"
    bib = {"audiobook": tmp_path / "bib" / "audiobook", "hoerbuecher": tmp_path / "bib" / "hoerbuecher"}
    for p in bib.values():
        p.mkdir(parents=True)
    konfig = DienstKonfig(zustand=tmp_path / "zustand", bibliotheken=bib, klaerung=tmp_path / "klaerung",
                          textfile=tmp_path / "textfile" / "hoerwerk.prom",
                          pfad_abbildung=((CHAPTARR_ROOT, str(root)),), jetzt=lambda: 1_800_000_000.0)
    chaptarr, abs_ = FakeChaptarr({}), FakeABS()

    def dienst():
        return build_dienst(konfig, buchquelle=chaptarr, rueckmeldung=chaptarr, bibliotheksscan=abs_)

    return {"root": root, "bib": bib, "konfig": konfig, "chaptarr": chaptarr, "abs": abs_, "dienst": dienst}


def baum(*wurzeln: Path) -> list[tuple[str, int, int]]:
    out = []
    for w in wurzeln:
        for p in [w] + sorted(w.rglob("*")):
            st = p.stat()
            out.append((str(p), st.st_size, st.st_mtime_ns))
    return out


def dateien(d: Path) -> list[str]:
    return sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()) if d.exists() else []


def deutsches_buch(welt, buch_id=7, titel="Probe", autor="Autorin"):
    m4b(welt["root"] / autor / titel / f"{titel}.m4b", titel, autor)
    welt["chaptarr"].buecher[buch_id] = buch(titel, autor, "German")
    return payload(buch_id, titel, [f"{CHAPTARR_ROOT}/{autor}/{titel}/{titel}.m4b"])


# --- Kern: Payload → Auftrag --------------------------------------------------

def test_auftrag_aus_payload_bildet_pfade_ab_und_ist_stabil():
    p = payload(5, "T", [f"{CHAPTARR_ROOT}/b.m4b", f"{CHAPTARR_ROOT}/a.m4b"])
    a = auftrag_aus_payload(p, ((CHAPTARR_ROOT, "/lokal"),))
    assert isinstance(a, Auftrag)
    assert a.buch_id == 5 and a.titel == "T"
    assert a.dateien == ("/lokal/a.m4b", "/lokal/b.m4b")
    assert len(a.schluessel) == 12 and all(c in "0123456789abcdef" for c in a.schluessel)
    umgedreht = dict(p, bookFiles=list(reversed(p["bookFiles"])), downloadId="ANDERS")
    assert auftrag_aus_payload(umgedreht, ((CHAPTARR_ROOT, "/lokal"),)).schluessel == a.schluessel


def test_auftrag_test_ereignis_und_leer_sind_none():
    assert auftrag_aus_payload(payload(5, "T", ["/x.m4b"], event="Test")) is None
    assert auftrag_aus_payload(payload(5, "T", [])) is None


def test_auftrag_ohne_buch_id_ist_fehler():
    with pytest.raises(ValueError):
        auftrag_aus_payload({"eventType": "Download", "book": {}, "bookFiles": [{"path": "/x.m4b"}]})


# --- 1 Echter Download landet in der Bibliothek --------------------------------

def test_download_wird_abgelegt_gescannt_und_zurueckgemeldet(welt):
    p = deutsches_buch(welt)
    quelle_vorher = baum(welt["root"])
    d = welt["dienst"]()
    assert d.nimm_an(p) == (202, "angenommen")
    assert d.arbeite_ab() == ["abgelegt"]
    ziel = welt["bib"]["hoerbuecher"] / "Autorin" / "Probe" / "Probe.m4b"
    assert ziel.is_file()
    assert welt["abs"].scans == ["hoerbuecher"]
    assert welt["chaptarr"].nicht_ueberwacht == [7]
    assert baum(welt["root"]) == quelle_vorher  # Chaptarr-Root unberührt (I11)
    assert not any(".hoerwerk-arbeit" in x and x.endswith((".part", ".m4b")) for x in dateien(welt["bib"]["hoerbuecher"]))


def test_test_ereignis_wird_ignoriert(welt):
    d = welt["dienst"]()
    assert d.nimm_an(payload(9, "T", ["/x"], event="Test")) == (200, "ignoriert")
    assert d.arbeite_ab() == []


def test_unlesbarer_payload_ist_400(welt):
    status, _ = welt["dienst"]().nimm_an({"eventType": "Download", "book": {}, "bookFiles": [{"path": "/x"}]})
    assert status == 400


# --- 3 Doppelte Zustellung -------------------------------------------------------

def test_doppelte_zustellung_vor_abarbeitung(welt):
    p = deutsches_buch(welt)
    d = welt["dienst"]()
    assert d.nimm_an(p) == (202, "angenommen")
    assert d.nimm_an(p) == (200, "bekannt")
    assert d.arbeite_ab() == ["abgelegt"]
    assert welt["chaptarr"].nicht_ueberwacht == [7]


def test_doppelte_zustellung_nach_erledigung(welt):
    p = deutsches_buch(welt)
    d = welt["dienst"]()
    d.nimm_an(p)
    d.arbeite_ab()
    vorher = baum(welt["bib"]["hoerbuecher"])
    assert d.nimm_an(p) == (200, "bekannt")
    assert d.arbeite_ab() == []
    assert baum(welt["bib"]["hoerbuecher"]) == vorher
    assert welt["chaptarr"].nicht_ueberwacht == [7]


def test_spool_ueberlebt_neustart(welt):
    p = deutsches_buch(welt)
    assert welt["dienst"]().nimm_an(p) == (202, "angenommen")
    neu = welt["dienst"]()  # neuer Prozess, gleicher Zustand (I14)
    assert neu.arbeite_ab() == ["abgelegt"]


# --- 2 Klärung, Antwort ------------------------------------------------------------

def _klaerfall(welt, buch_id=8, titel="Unklar", autor="Jemand"):
    m4b(welt["root"] / autor / titel / f"{titel}.m4b", titel, autor)
    welt["chaptarr"].buecher[buch_id] = buch(titel, autor)  # keine Sprache
    return payload(buch_id, titel, [f"{CHAPTARR_ROOT}/{autor}/{titel}/{titel}.m4b"])


def _offene_metrik(welt) -> list[str]:
    tf = welt["konfig"].textfile
    if not tf.exists():
        return []
    return [z for z in tf.read_text().splitlines()
            if z.startswith("hoerwerk_klaerung_offen{") and z.rstrip().endswith(" 1")]


def test_klaerung_ohne_sprache(welt):
    p = _klaerfall(welt)
    d = welt["dienst"]()
    d.nimm_an(p)
    assert d.arbeite_ab() == ["klaerung"]
    assert dateien(welt["bib"]["audiobook"]) == [] and not any(
        x.endswith(".m4b") for x in dateien(welt["bib"]["hoerbuecher"]))
    faelle = d.faelle()
    assert len(faelle) == 1
    f = faelle[0]
    assert "sprache-unbekannt" in f["gruende"] and f["buch_id"] == 8
    assert f["override_schluessel"] == "titel:Jemand/Unklar"
    assert (welt["konfig"].klaerung / f["fall"] / "fall.json").is_file()
    assert len(_offene_metrik(welt)) == 1 and f'fall="{f["fall"]}"' in _offene_metrik(welt)[0]
    assert welt["chaptarr"].nicht_ueberwacht == [] and welt["abs"].scans == []


def test_antwort_loest_fall_und_merkt_sich_die_sprache(welt):
    p = _klaerfall(welt)
    d = welt["dienst"]()
    d.nimm_an(p)
    d.arbeite_ab()
    fall = d.faelle()[0]["fall"]
    d.antwort(fall, "english")
    ov = json.loads((welt["konfig"].zustand / "overrides.json").read_text())
    assert ov["titel:Jemand/Unklar"] == "english"
    assert d.arbeite_ab() == ["abgelegt"]
    assert (welt["bib"]["audiobook"] / "Jemand" / "Unklar" / "Unklar.m4b").is_file()
    assert d.faelle() == [] and not (welt["konfig"].klaerung / fall).exists()
    assert _offene_metrik(welt) == []
    assert welt["chaptarr"].nicht_ueberwacht == [8] and welt["abs"].scans == ["audiobook"]


def test_antwort_mit_falscher_sprache(welt):
    d = welt["dienst"]()
    d.nimm_an(_klaerfall(welt))
    d.arbeite_ab()
    with pytest.raises(ValueError):
        d.antwort(d.faelle()[0]["fall"], "klingonisch")
    with pytest.raises(KeyError):
        d.antwort("000000000000", "german")


def test_belegtes_ziel_wird_nie_ersetzt(welt):
    p = deutsches_buch(welt)
    ziel = welt["bib"]["hoerbuecher"] / "Autorin" / "Probe" / "Probe.m4b"
    ziel.parent.mkdir(parents=True)
    ziel.write_bytes(b"fremd")
    d = welt["dienst"]()
    d.nimm_an(p)
    assert d.arbeite_ab() == ["klaerung"]
    assert ziel.read_bytes() == b"fremd"
    assert "ziel-belegt" in d.faelle()[0]["gruende"]
    assert welt["chaptarr"].nicht_ueberwacht == []


def test_neu_nach_korrektur(welt):
    p = deutsches_buch(welt)
    ziel = welt["bib"]["hoerbuecher"] / "Autorin" / "Probe" / "Probe.m4b"
    ziel.parent.mkdir(parents=True)
    ziel.write_bytes(b"fremd")
    d = welt["dienst"]()
    d.nimm_an(p)
    d.arbeite_ab()
    fall = d.faelle()[0]["fall"]
    ziel.unlink()  # Chris räumt auf
    d.neu(fall)
    assert d.arbeite_ab() == ["abgelegt"]
    assert ziel.is_file() and d.faelle() == []


# --- Pflichtpunkt a: verwaiste Sperre ------------------------------------------

def _sperre(wurzel: Path, schluessel: str, start: float) -> Path:
    a = wurzel / "hoerbuecher" / ".hoerwerk-arbeit" / schluessel
    a.mkdir(parents=True)
    (a / "lock.json").write_text(json.dumps({"start": start}))
    return a


def test_alte_sperre_wird_uebernommen(tmp_path):
    jetzt = 1_800_000_000.0
    _sperre(tmp_path, "k" * 12, jetzt - 7 * 3600 - 1)
    ablage = BibliothekAblage(tmp_path, jetzt=lambda: jetzt, sperre_max_alter_s=7 * 3600)
    arbeit = Path(ablage.beginne("k" * 12, "hoerbuecher"))
    assert json.loads((arbeit / "lock.json").read_text())["start"] == jetzt


def test_junge_sperre_bleibt(tmp_path):
    jetzt = 1_800_000_000.0
    _sperre(tmp_path, "k" * 12, jetzt - 7 * 3600 + 60)
    ablage = BibliothekAblage(tmp_path, jetzt=lambda: jetzt, sperre_max_alter_s=7 * 3600)
    with pytest.raises(BauFehler) as e:
        ablage.beginne("k" * 12, "hoerbuecher")
    assert e.value.kennung == "bau-laeuft"
