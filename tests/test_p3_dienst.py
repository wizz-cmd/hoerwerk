"""Dienst RFC-180 Phase 3 über den Vertrag hinaus: Wiederholung, Rückmeldung, Konflikt, I11, I13, I15.

Fehlerfälle zuerst, dann die Gutfälle. Echte Datei-Adapter und echtes ffmpeg, Chaptarr und ABS als Ersatz.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from hoerwerk.adapters.bibliothek import BibliothekAblage
from hoerwerk.adapters.prom_textfile import metrik_text
from hoerwerk.core.errors import BauFehler
from hoerwerk.dienst import MAX_VERSUCHE, WARTEZEIT_SPERRE_S, DienstKonfig, bibliothekswurzel, build_dienst

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg fehlt")

PAKET = Path(__file__).resolve().parents[1]
ROOT = "/chaptarr/audiobooks"


def m4b(pfad: Path, titel: str, autor: str, sekunden: int = 4, frequenz: int = 330) -> Path:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    quelle = f"sine=frequency={frequenz}:duration={sekunden}"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", quelle,
                    "-metadata", f"title={titel}", "-metadata", f"album_artist={autor}", "-c:a", "aac", "-b:a", "48k",
                    "-f", "mp4", str(pfad)], check=True, timeout=60)
    return pfad


class Chaptarr:
    def __init__(self):
        self.buecher, self.nicht_ueberwacht, self.ausfall_lesen, self.ausfall_melden = {}, [], 0, 0

    def hole_buch(self, buch_id):
        if self.ausfall_lesen:
            self.ausfall_lesen -= 1
            raise OSError("chaptarr weg")
        return self.buecher[buch_id]

    def nicht_ueberwachen(self, buch_id):
        if self.ausfall_melden:
            self.ausfall_melden -= 1
            raise OSError("chaptarr weg")
        self.nicht_ueberwacht.append(buch_id)


class Abs:
    def __init__(self):
        self.scans, self.ausfall = [], 0

    def scanne(self, bibliothek):
        if self.ausfall:
            self.ausfall -= 1
            raise OSError("abs weg")
        self.scans.append(bibliothek)


class Uhr:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def welt(tmp_path):
    root = tmp_path / "root"
    bib = {"audiobook": tmp_path / "bib" / "audiobook", "hoerbuecher": tmp_path / "bib" / "hoerbuecher"}
    for p in bib.values():
        p.mkdir(parents=True)
    uhr = Uhr()
    konfig = DienstKonfig(zustand=tmp_path / "zustand", bibliotheken=bib, klaerung=tmp_path / "klaerung",
                          textfile=tmp_path / "tf" / "hoerwerk.prom", pfad_abbildung=((ROOT, str(root)),), jetzt=uhr)
    c, a = Chaptarr(), Abs()
    w = {"root": root, "bib": bib, "konfig": konfig, "chaptarr": c, "abs": a, "uhr": uhr, "tmp": tmp_path}
    w["dienst"] = lambda: build_dienst(konfig, buchquelle=c, rueckmeldung=c, bibliotheksscan=a)
    return w


def payload(buch_id, titel, pfade):
    return {"eventType": "Download", "book": {"id": buch_id, "title": titel},
            "bookFiles": [{"id": i, "path": p} for i, p in enumerate(pfade)]}


def buch(welt, buch_id=7, titel="Probe", autor="Autorin", sprache="German", unterordner=None):
    rel = f"{autor}/{unterordner or titel}/{titel}.m4b"
    m4b(welt["root"] / rel, titel, autor)
    welt["chaptarr"].buecher[buch_id] = {"id": buch_id, "title": titel, "author": {"authorName": autor},
                                         "language": sprache}
    return payload(buch_id, titel, [f"{ROOT}/{rel}"])


def baum(*wurzeln):
    return [(str(p), p.lstat().st_size, p.lstat().st_mtime_ns) for w in wurzeln for p in [w, *sorted(w.rglob("*"))]]


# --- Fehlerfälle ----------------------------------------------------------------

def test_abs_ausfall_haelt_rueckmeldung_zurueck_bis_scan_gelingt(welt):
    """I13: Chaptarr wird erst angefasst, wenn die Ablage steht; ein ABS-Ausfall baut nicht neu."""
    d = welt["dienst"]()
    d.nimm_an(buch(welt))
    welt["abs"].ausfall = 1
    assert d.arbeite_ab() == ["fehler"]
    ziel = welt["bib"]["hoerbuecher"] / "Autorin" / "Probe" / "Probe.m4b"
    assert ziel.is_file() and welt["chaptarr"].nicht_ueberwacht == []
    assert d.arbeite_ab() == []  # Wartezeit läuft
    welt["uhr"].t += 3600
    vorher = ziel.stat().st_ino
    assert d.arbeite_ab() == ["abgelegt"]
    assert ziel.stat().st_ino == vorher  # nicht neu gebaut
    assert welt["abs"].scans == ["hoerbuecher"] and welt["chaptarr"].nicht_ueberwacht == [7]


def test_chaptarr_rueckmeldung_scheitert_scan_wird_nicht_wiederholt(welt):
    d = welt["dienst"]()
    d.nimm_an(buch(welt))
    welt["chaptarr"].ausfall_melden = 1
    assert d.arbeite_ab() == ["fehler"]
    welt["uhr"].t += 3600
    assert d.arbeite_ab() == ["abgelegt"]
    assert welt["abs"].scans == ["hoerbuecher"] and welt["chaptarr"].nicht_ueberwacht == [7]


def test_chaptarr_ausfall_dreimal_wird_klaerung_fehler(welt):
    d = welt["dienst"]()
    p = buch(welt)
    d.nimm_an(p)
    welt["chaptarr"].ausfall_lesen = MAX_VERSUCHE
    ergebnisse = []
    for _ in range(MAX_VERSUCHE):
        ergebnisse += d.arbeite_ab()
        welt["uhr"].t += 3 * 3600
    assert ergebnisse == ["fehler"] * (MAX_VERSUCHE - 1) + ["klaerung"]
    f = d.faelle()[0]
    assert f["art"] == "fehler" and f["gruende"] == ["fehler-chaptarr"] and f["override_schluessel"] is None
    assert welt["chaptarr"].nicht_ueberwacht == [] and welt["abs"].scans == []
    assert d.nimm_an(p) == (200, "bekannt")


def test_junge_sperre_zaehlt_nicht_als_versuch(welt):
    """Ein Neustart nach hartem Abbruch hinterlässt eine junge Sperre; sie schickt den Auftrag nicht in die Klärung."""
    d = welt["dienst"]()
    d.nimm_an(buch(welt))
    arbeit = welt["bib"]["hoerbuecher"] / ".hoerwerk-arbeit"
    original = d.baue.keywords["ablage"].beginne

    def gesperrt(schluessel, bibliothek):
        (arbeit / schluessel).mkdir(parents=True)
        (arbeit / schluessel / "lock.json").write_text(json.dumps({"start": welt["uhr"].t}))
        d.baue.keywords["ablage"].beginne = original
        return original(schluessel, bibliothek)

    d.baue.keywords["ablage"].beginne = gesperrt
    for _ in range(MAX_VERSUCHE + 1):
        assert d.arbeite_ab() == ["fehler"]
        welt["uhr"].t += WARTEZEIT_SPERRE_S
    assert d.faelle() == []
    welt["uhr"].t += 7 * 3600
    assert d.arbeite_ab() == ["abgelegt"]


def test_beilage_belegt_ist_konflikt_ohne_spur(tmp_path):
    """I12 auch für das Cover: belegt → nichts ersetzt, und die eigene Ausgabe bleibt nicht halb stehen."""
    (tmp_path / "hoerbuecher" / "A" / "T").mkdir(parents=True)
    fremd = tmp_path / "hoerbuecher" / "A" / "T" / "cover.jpg"
    fremd.write_bytes(b"fremdes cover")
    ablage = BibliothekAblage(tmp_path, jetzt=lambda: 1.0)
    arbeit = Path(ablage.beginne("s" * 64, "hoerbuecher"))
    (arbeit / "a.part").write_bytes(b"audio")
    (arbeit / "c.jpg").write_bytes(b"neu")
    with pytest.raises(BauFehler) as e:
        ablage.veroeffentliche("s" * 64, str(arbeit / "a.part"), "hoerbuecher/A/T/T.m4b",
                               ((str(arbeit / "c.jpg"), "hoerbuecher/A/T/cover.jpg"),))
    assert e.value.kennung == "ziel-belegt"
    assert fremd.read_bytes() == b"fremdes cover"
    assert not (tmp_path / "hoerbuecher" / "A" / "T" / "T.m4b").exists()
    assert not (tmp_path / "hoerbuecher" / ".hoerwerk-bau").exists()


def test_ausgabe_belegt_entfernt_schon_gesetztes_cover(tmp_path):
    ablage = BibliothekAblage(tmp_path, jetzt=lambda: 1.0)
    (tmp_path / "hoerbuecher").mkdir()
    arbeit = Path(ablage.beginne("s" * 64, "hoerbuecher"))
    (arbeit / "a.part").write_bytes(b"audio")
    (arbeit / "c.jpg").write_bytes(b"neu")
    ziel = tmp_path / "hoerbuecher" / "A" / "T" / "T.m4b"
    # zwischen Vorprüfung und link belegt (Chris' Handablage): os.link scheitert mit EEXIST
    echt = os.link

    def link(q, z):
        if Path(z) == ziel:
            ziel.write_bytes(b"fremd")
        return echt(q, z)

    os.link = link
    try:
        with pytest.raises(BauFehler) as e:
            ablage.veroeffentliche("s" * 64, str(arbeit / "a.part"), "hoerbuecher/A/T/T.m4b",
                                   ((str(arbeit / "c.jpg"), "hoerbuecher/A/T/cover.jpg"),))
    finally:
        os.link = echt
    assert e.value.kennung == "ziel-belegt" and ziel.read_bytes() == b"fremd"
    assert not (tmp_path / "hoerbuecher" / "A" / "T" / "cover.jpg").exists()


def test_sperre_ohne_vermerk_zaehlt_nach_ordnerzeit(tmp_path):
    a = tmp_path / "hoerbuecher" / ".hoerwerk-arbeit" / ("k" * 12)
    a.mkdir(parents=True)
    alt = 1_800_000_000.0 - 8 * 3600
    os.utime(a, (alt, alt))
    ablage = BibliothekAblage(tmp_path, jetzt=lambda: 1_800_000_000.0)
    assert Path(ablage.beginne("k" * 12, "hoerbuecher")) == a
    assert not [p for p in a.parent.iterdir() if "verwaist" in p.name]


def test_unbekannte_bibliothek_ist_fehler(tmp_path):
    with pytest.raises(BauFehler) as e:
        BibliothekAblage(tmp_path, jetzt=lambda: 1.0).beginne("k" * 12, "../etc")
    assert e.value.kennung == "bibliothek-fehler"


def test_quelle_in_bibliothek_wird_nicht_gebaut(welt):
    ziel = welt["bib"]["hoerbuecher"] / "Autorin" / "Probe" / "Probe.m4b"
    m4b(ziel, "Probe", "Autorin")
    welt["chaptarr"].buecher[7] = {"id": 7, "title": "Probe", "author": {"authorName": "Autorin"}, "language": "German"}
    d = welt["dienst"]()
    d.nimm_an(payload(7, "Probe", [str(ziel)]))
    assert d.arbeite_ab() == ["klaerung"]
    assert d.faelle()[0]["gruende"] == ["quelle-in-bibliothek"]


def test_bibliotheken_muessen_nebeneinander_liegen(tmp_path):
    with pytest.raises(ValueError):
        bibliothekswurzel({"audiobook": tmp_path / "a" / "audiobook", "hoerbuecher": tmp_path / "b" / "hoerbuecher"})
    with pytest.raises(ValueError):
        bibliothekswurzel({"audiobook": tmp_path / "englisch", "hoerbuecher": tmp_path / "hoerbuecher"})


def test_spool_nicht_beschreibbar_wirft(welt):
    welt["konfig"].zustand.mkdir()
    (welt["konfig"].zustand / "spool").write_text("kein Ordner")
    with pytest.raises(OSError):
        welt["dienst"]().nimm_an(buch(welt))


def test_klaerung_laesst_chaptarr_root_unberuehrt(welt):
    """I11 im Klärungsweg: Symlinks im Klärungsordner, keine Spur im Chaptarr-Root."""
    p = buch(welt, sprache=None)
    vorher = baum(welt["root"])
    d = welt["dienst"]()
    d.nimm_an(p)
    assert d.arbeite_ab() == ["klaerung"]
    assert baum(welt["root"]) == vorher
    fall = d.faelle()[0]["fall"]
    link = welt["konfig"].klaerung / fall / "quelle-1.m4b"
    assert link.is_symlink() and link.resolve() == (welt["root"] / "Autorin" / "Probe" / "Probe.m4b").resolve()


def test_metrik_maskiert_labelwerte():
    text = metrik_text([{"fall": 'a"b', "gruende": ["x\\y", "z\nw"], "art": "klaerung"}], {"abgelegt": 2}, 1, 5.0)
    assert 'fall="a\\"b"' in text and 'grund="x\\\\y,z\\nw"' in text
    assert 'hoerwerk_auftraege_total{ergebnis="abgelegt"} 2' in text and "hoerwerk_spool_auftraege 1" in text


def test_dienst_nutzt_nur_bibliothek_ablage():
    """I15: ``serve`` legt ausschließlich über ``BibliothekAblage`` ab; ``StagingDatei`` ist dort nicht importiert."""
    for datei in ("dienst.py", "webhook.py"):
        baum_ = ast.parse((PAKET / "hoerwerk" / datei).read_text())
        namen = {a.name for n in ast.walk(baum_) if isinstance(n, ast.ImportFrom) for a in n.names}
        assert "StagingDatei" not in namen, datei


# --- Gutfälle ---------------------------------------------------------------------

def test_dienst_verdrahtet_bibliothek_ablage(welt):
    d = welt["dienst"]()
    assert isinstance(d.baue.keywords["ablage"], BibliothekAblage)


def test_nur_die_dateien_des_payloads_werden_gebaut(welt):
    """Ein Quellordner mit mehreren Büchern (Follett-Fall): gebaut wird, was der Payload nennt."""
    p = buch(welt, titel="Eins", unterordner="Sammlung")
    m4b(welt["root"] / "Autorin" / "Sammlung" / "Zwei.m4b", "Zwei", "Autorin", sekunden=9)
    d = welt["dienst"]()
    gesehen = []
    echt = d.baue

    def spion(name, dateien, **kw):
        gesehen.append(tuple(Path(x).name for x in dateien))
        return echt(name, dateien, **kw)

    d.baue = spion
    d.nimm_an(p)
    assert d.arbeite_ab() == ["abgelegt"]
    assert gesehen == [("Eins.m4b",)]


def test_gleicher_inhalt_neuer_pfad_wird_uebersprungen(welt):
    """Zweite Stufe von M5: anderer Auftragsschlüssel, gleicher Bau-Schlüssel → keine zweite Datei."""
    p = buch(welt)
    d = welt["dienst"]()
    d.nimm_an(p)
    assert d.arbeite_ab() == ["abgelegt"]
    kopie = welt["root"] / "Kopie" / "Probe.m4b"
    kopie.parent.mkdir()
    shutil.copy2(welt["root"] / "Autorin" / "Probe" / "Probe.m4b", kopie)
    assert d.nimm_an(payload(7, "Probe", [f"{ROOT}/Kopie/Probe.m4b"]))[0] == 202
    assert d.arbeite_ab() == ["uebersprungen"]
    m4bs = [x for x in welt["bib"]["hoerbuecher"].rglob("*.m4b") if ".hoerwerk" not in str(x)]
    assert len(m4bs) == 1
    assert welt["chaptarr"].nicht_ueberwacht == [7, 7]


def test_nach_antwort_keine_zweite_frage(welt):
    """RFC §2: Ein neuer Import desselben Buchs nach der Antwort fragt nicht noch einmal."""
    p = buch(welt, sprache=None)
    d = welt["dienst"]()
    d.nimm_an(p)
    d.arbeite_ab()
    d.antwort(d.faelle()[0]["fall"], "german")
    assert d.arbeite_ab() == ["abgelegt"]
    neu = welt["root"] / "Neu" / "Probe.m4b"
    m4b(neu, "Probe", "Autorin", frequenz=440)  # anderer Inhalt, gleiches Buch
    d.nimm_an(payload(7, "Probe", [f"{ROOT}/Neu/Probe.m4b"]))
    assert d.arbeite_ab() == ["klaerung"]  # Ziel belegt durch den ersten Bau ...
    assert d.faelle()[0]["gruende"] == ["ziel-belegt"]  # ... aber keine Sprachfrage


def test_metrik_nach_ablage(welt):
    d = welt["dienst"]()
    d.nimm_an(buch(welt))
    d.arbeite_ab()
    text = welt["konfig"].textfile.read_text()
    assert 'hoerwerk_auftraege_total{ergebnis="abgelegt"} 1' in text
    assert "hoerwerk_spool_auftraege 0" in text and "hoerwerk_letzter_lauf_timestamp_seconds 1800000000" in text
    assert oct(welt["konfig"].textfile.stat().st_mode & 0o777) == "0o644"
