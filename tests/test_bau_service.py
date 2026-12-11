"""Shell ``baue_buch`` und Staging-Adapter mit Fakes: I7, I8, Idempotenz, Sperre (Entwurf P2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoerwerk.adapters.staging import StagingDatei, sha256_datei
from hoerwerk.core.errors import BauFehler, ProbeFehler
from hoerwerk.service import baue_buch


def _probe(pfad, sekunden="9.0", kapitel=((0, 3000, "Eins"), (3000, 9000, "Zwei"))):
    return {"format": {"filename": pfad, "duration": sekunden, "tags": {"title": "T", "album_artist": "A"}},
            "streams": [{"index": 0, "codec_type": "audio", "codec_name": "aac", "sample_rate": "44100",
                         "channels": 1}],
            "chapters": [{"start_time": str(s / 1000), "end_time": str(e / 1000), "tags": {"title": t}}
                         for s, e, t in kapitel]}


class _Prober:
    def probe(self, pfad):
        return _probe(pfad)


class _Bauer:
    """Schreibt statt ffmpeg eine Datei an den letzten Pfad der Argumentliste."""

    def __init__(self, abbruch=None, fehler=False):
        self.aufrufe, self.abbruch, self.fehler = 0, abbruch, fehler

    def baue(self, argumente):
        self.aufrufe += 1
        Path(argumente[-1]).write_bytes(b"halb")
        if self.fehler:
            raise BauFehler("ffmpeg: Exit 1", "ffmpeg-fehlgeschlagen")
        if self.abbruch:
            raise self.abbruch
        Path(argumente[-1]).write_bytes(b"fertig")


class _AusgabeProber:
    def __init__(self, sekunden="9.0", stderr="", fehler=False):
        self.sekunden, self.stderr, self.fehler = sekunden, stderr, fehler

    def pruefe(self, pfad):
        if self.fehler:
            raise ProbeFehler("kaputt")
        return _probe(pfad, self.sekunden), self.stderr


@pytest.fixture
def buch(tmp_path):
    quelle = tmp_path / "in" / "T.m4b"
    quelle.parent.mkdir()
    quelle.write_bytes(b"quelle")
    return quelle


def _baue(buch, staging, bauer=None, ausgabe_prober=None, overrides=None, ablage=None):
    melde = []
    e = baue_buch(str(buch), (buch,), prober=_Prober(), audnexus=None, bauer=bauer or _Bauer(),
                  ausgabe_prober=ausgabe_prober or _AusgabeProber(), ablage=ablage or StagingDatei(staging),
                  pruefsumme=sha256_datei, version="0.1.0",
                  overrides={"titel:A/T": "english"} if overrides is None else overrides, melde=melde.append)
    return e, melde


def _dateien(d: Path):
    return sorted(str(p.relative_to(d)) for p in d.rglob("*")) if d.exists() else []


# --- I7 ------------------------------------------------------------------------

def test_klaerung_ruft_keinen_bauer_und_schreibt_nichts(tmp_path, buch):
    bauer = _Bauer()
    e, _ = _baue(buch, tmp_path / "s", bauer=bauer, overrides={})
    assert e.status == "nicht-gebaut" and e.befund == ("sprache-unbekannt",)
    assert bauer.aufrufe == 0 and not (tmp_path / "s").exists()


# --- I8 ------------------------------------------------------------------------

def test_pruefung_scheitert_nichts_am_ziel(tmp_path, buch):
    s = tmp_path / "s"
    e, melde = _baue(buch, s, ausgabe_prober=_AusgabeProber(sekunden="3.0", stderr="moov atom not found"))
    assert e.status == "fehler" and e.befund == ("laufzeit-abweichend", "ffprobe-meldung")
    assert e.ausgabe is None and _dateien(s) == []
    assert any("moov atom not found" in m for m in melde)


def test_abbruch_mitten_im_bau_kein_teilartefakt(tmp_path, buch):
    s = tmp_path / "s"
    with pytest.raises(KeyboardInterrupt):
        _baue(buch, s, bauer=_Bauer(abbruch=KeyboardInterrupt()))
    assert _dateien(s) == []


def test_ffmpeg_fehler_exit_kennung(tmp_path, buch):
    s = tmp_path / "s"
    e, _ = _baue(buch, s, bauer=_Bauer(fehler=True))
    assert e.status == "fehler" and e.befund == ("ffmpeg-fehlgeschlagen",) and e.schluessel
    assert _dateien(s) == []


def test_ausgabe_unlesbar(tmp_path, buch):
    e, _ = _baue(buch, tmp_path / "s", ausgabe_prober=_AusgabeProber(fehler=True))
    assert e.status == "fehler" and e.befund == ("ffprobe-ausgabe",)


def test_bau_laeuft_fremder_arbeitsordner_bleibt(tmp_path, buch):
    s = tmp_path / "s"
    e1, _ = _baue(buch, s)
    Path(e1.ausgabe).unlink()  # erzwingt Neubau mit gleichem Schlüssel
    fremd = s / ".arbeit" / e1.schluessel
    fremd.mkdir(parents=True)
    bauer = _Bauer()
    e2, _ = _baue(buch, s, bauer=bauer)
    assert e2.status == "fehler" and e2.befund == ("bau-laeuft",) and bauer.aufrufe == 0
    assert fremd.is_dir()


# --- Gutfall und Idempotenz ----------------------------------------------------

def test_gebaut_dann_uebersprungen(tmp_path, buch):
    s = tmp_path / "s"
    e1, _ = _baue(buch, s)
    assert e1.status == "gebaut" and Path(e1.ausgabe) == s / "audiobook" / "A" / "T" / "T.m4b"
    assert Path(e1.ausgabe).read_bytes() == b"fertig"
    bauer = _Bauer()
    e2, _ = _baue(buch, s, bauer=bauer)
    assert e2.status == "uebersprungen" and e2.schluessel == e1.schluessel and bauer.aufrufe == 0
    assert _dateien(s) == sorted(["audiobook", "audiobook/A", "audiobook/A/T", "audiobook/A/T/T.m4b", ".bau",
                                  f".bau/{e1.schluessel}.json"])


def test_veraenderte_ausgabe_wird_neu_gebaut(tmp_path, buch):
    s = tmp_path / "s"
    e1, _ = _baue(buch, s)
    Path(e1.ausgabe).write_bytes(b"manipuliert")
    e2, _ = _baue(buch, s)
    assert e2.status == "gebaut" and Path(e2.ausgabe).read_bytes() == b"fertig"


def test_neue_quelle_ersetzt_alten_sidecar(tmp_path, buch):
    s = tmp_path / "s"
    e1, _ = _baue(buch, s)
    buch.write_bytes(b"neue quelle")
    e2, _ = _baue(buch, s)
    assert e2.schluessel != e1.schluessel
    assert sorted(p.name for p in (s / ".bau").iterdir()) == [f"{e2.schluessel}.json"]


def test_sidecar_ohne_schema_zaehlt_nicht(tmp_path, buch):
    s = tmp_path / "s"
    e1, _ = _baue(buch, s)
    sidecar = s / ".bau" / f"{e1.schluessel}.json"
    d = json.loads(sidecar.read_text())
    sidecar.write_text(json.dumps({**d, "schema": 2}))
    assert StagingDatei(s).finde(e1.schluessel) is None


def test_quelle_unlesbar(tmp_path, buch):
    def kaputt(_):
        raise OSError("weg")
    e = baue_buch(str(buch), (buch,), prober=_Prober(), audnexus=None, bauer=_Bauer(),
                  ausgabe_prober=_AusgabeProber(), ablage=StagingDatei(tmp_path / "s"), pruefsumme=kaputt,
                  version="0.1.0", overrides={"titel:A/T": "english"})
    assert e.status == "fehler" and e.befund == ("quelle-unlesbar",)
