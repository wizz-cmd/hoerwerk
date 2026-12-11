"""RFC-180 Phase 4, Ränder neben dem Vertrag: whisper-Adapter, Kostenzeile, Metrik, Umgebung.

Fehlerauslöser zuerst, danach die Gutfälle. ffmpeg echt, ``whisper-cli`` ein Ersatz-Skript, kein Modell.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from hoerwerk.adapters.prom_textfile import metrik_text
from hoerwerk.adapters.whisper_cli import WhisperCliErkenner
from hoerwerk.core.errors import Bedienfehler, TonAusfall
from hoerwerk.core.model import PlanEingabe, ProbenStelle, Stichprobe, TonBefund
from hoerwerk.core.plan import plan
from hoerwerk.core.serialisierung import plan_json
from hoerwerk.core.ton import parse_erkennung, stichproben_stellen
from hoerwerk.service import plane_mit_ton, ton_ergebnis
from hoerwerk.webhook import dienst_aus_umgebung

mit_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg fehlt")

ERFOLG = "whisper_full_with_state: auto-detected language: en (p = 0.991062)\n"


def ersatz(tmp_path: Path, ausgabe: str = ERFOLG, exit_code: int = 0, name: str = "whisper-ersatz") -> str:
    skript = tmp_path / name
    skript.write_text(f"#!{sys.executable}\nimport sys\nsys.stderr.write({ausgabe!r})\nsys.exit({exit_code})\n")
    skript.chmod(0o755)
    return str(skript)


def modell(tmp_path: Path) -> Path:
    m = tmp_path / "ggml-base.bin"
    m.write_bytes(b"x")
    return m


def sinus(pfad: Path, sekunden: int = 40) -> Path:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=330:duration={sekunden}",
                    "-c:a", "aac", "-b:a", "32k", "-f", "mp4", str(pfad)], check=True, timeout=120)
    return pfad


@pytest.fixture
def eigener_tmp(tmp_path, monkeypatch):
    """Temp-Ordner des Adapters unter ``tmp_path``, damit sein Entfernen prüfbar ist."""
    ort = tmp_path / "tmp"
    ort.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(ort))
    return ort


def _stellen(pfad: Path, *versaetze: int) -> tuple[ProbenStelle, ...]:
    return tuple(ProbenStelle(pfad=str(pfad), datei=pfad.name, versatz_ms=v) for v in versaetze)


# --- Fehlerauslöser: Adapter ---------------------------------------------------------------------

@mit_ffmpeg
def test_ffmpeg_scheitert_und_temp_ordner_ist_weg(tmp_path, eigener_tmp):
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz(tmp_path))
    with pytest.raises(TonAusfall) as e:
        w.erkenne(_stellen(tmp_path / "gibt-es-nicht.m4b", 0), 60)
    assert e.value.kennung == "ffmpeg"
    assert list(eigener_tmp.iterdir()) == []


@mit_ffmpeg
def test_whisper_exit_ohne_zeile(tmp_path, eigener_tmp):
    datei = sinus(tmp_path / "x.m4b")
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz(tmp_path, "error: kaputt\n", exit_code=3))
    with pytest.raises(TonAusfall) as e:
        w.erkenne(_stellen(datei, 0), 60)
    assert e.value.kennung == "whisper"
    assert list(eigener_tmp.iterdir()) == []


def test_modell_fehlt_beim_erkennen(tmp_path):
    w = WhisperCliErkenner(modell=tmp_path / "fehlt.bin", whisper=ersatz(tmp_path))
    with pytest.raises(TonAusfall) as e:
        w.erkenne(_stellen(tmp_path / "x.m4b", 0), 60)
    assert e.value.kennung == "modell-fehlt"


def test_frist_schon_vorbei_startet_kein_kind(tmp_path):
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz(tmp_path), ffmpeg=str(tmp_path / "nie"))
    with pytest.raises(TonAusfall) as e:
        w.erkenne(_stellen(tmp_path / "x.m4b", 0), 0)
    assert e.value.kennung == "schranke"


def test_whisper_programm_fehlt_ist_bedienfehler_mit_hinweis(tmp_path):
    with pytest.raises(Bedienfehler, match="HOERWERK_TON=aus"):
        WhisperCliErkenner(modell=modell(tmp_path), whisper="whisper-cli-gibt-es-nicht").pruefe_bereit()


# --- Fehlerauslöser: Kern-Ränder ----------------------------------------------------------------

def test_parse_ohne_zeile_und_unlesbare_zahl():
    assert parse_erkennung("") == (None, None)
    assert parse_erkennung("auto-detected language: en (p = .)\n") == (None, None)


def test_stellen_datei_ohne_laufzeit_wird_uebersprungen():
    leer = {"format": {"filename": "/b/01.mp3", "duration": "0"}, "streams": []}
    voll = {"format": {"filename": "/b/02.mp3", "duration": "90"}, "streams": []}
    assert [(s.datei, s.versatz_ms) for s in stichproben_stellen((leer, voll))] == [("02.mp3", 30_000),
                                                                                     ("02.mp3", 60_000)]


def test_gleiche_namen_in_teilordnern_bleiben_unterscheidbar():
    a = {"format": {"filename": "/b/CD1/01.mp3", "duration": "100", "tags": {"track": "1"}}, "streams": []}
    b = {"format": {"filename": "/b/CD2/01.mp3", "duration": "100", "tags": {"track": "2"}}, "streams": []}
    assert [s.pfad for s in stichproben_stellen((b, a))] == ["/b/CD1/01.mp3", "/b/CD2/01.mp3"]


# --- Fehlerauslöser: Umgebung --------------------------------------------------------------------

def test_hoerwerk_ton_unbekannt_ist_bedienfehler():
    with pytest.raises(Bedienfehler, match="HOERWERK_TON"):
        dienst_aus_umgebung({"HOERWERK_TON": "an"}, schluessel_pflicht=False)


def test_hoerwerk_ton_live_ohne_modell_ist_bedienfehler(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    env = {"HOERWERK_TON": "live", "HOERWERK_ZUSTAND": str(tmp_path / "z"),
           "HOERWERK_BIB_AUDIOBOOK": str(tmp_path / "bib" / "audiobook"),
           "HOERWERK_BIB_HOERBUECHER": str(tmp_path / "bib" / "hoerbuecher"),
           "HOERWERK_KLAERUNG": str(tmp_path / "k"), "HOERWERK_TEXTFILE": str(tmp_path / "t" / "h.prom")}
    with pytest.raises(Bedienfehler):
        dienst_aus_umgebung(env, schluessel_pflicht=False)


# --- Gutfälle ------------------------------------------------------------------------------------

@mit_ffmpeg
def test_whisper_exit_mit_zeile_gilt_die_zeile(tmp_path, eigener_tmp):
    datei = sinus(tmp_path / "x.m4b")
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz(tmp_path, ERFOLG, exit_code=1))
    assert w.erkenne(_stellen(datei, 0), 60).stichproben == (Stichprobe("x.m4b", 0, "en", 991_062),)
    assert list(eigener_tmp.iterdir()) == []


@mit_ffmpeg
def test_whisper_ohne_zeile_ist_kein_ergebnis(tmp_path):
    datei = sinus(tmp_path / "x.m4b")
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz(tmp_path, "nichts\n"))
    assert w.erkenne(_stellen(datei, 0), 60).stichproben == (Stichprobe("x.m4b", 0, None, None),)


def test_kostenzeile_ohne_inhalt_und_ergebnis():
    class Ton:
        def erkenne(self, stellen, frist_s):
            return TonBefund(stichproben=(Stichprobe("x", 1, "la", 900_000), Stichprobe("x", 2, "de", 900_000)))

    probe = {"format": {"filename": "/b/x.m4b", "duration": "90"}, "streams": []}
    zeilen: list[str] = []
    uhr = iter([10.0, 26.5])
    plane_mit_ton(PlanEingabe(quelle_name="/b", ffprobe=(probe,)), Ton(), zeilen.append, lambda: next(uhr))
    assert zeilen == ["ton /b: 16.5 s, enthalten:uneinig"]


def test_ton_ergebnis():
    einig = TonBefund(stichproben=(Stichprobe("x", 1, "en", 900_000), Stichprobe("x", 2, "en", 900_000)))
    assert ton_ergebnis(einig) == "en"
    assert ton_ergebnis(TonBefund(stichproben=(), fehler="schranke")) == "enthalten:schranke"


def test_plan_ohne_ton_hat_kein_ton_feld():
    probe = {"format": {"filename": "/b/x.m4b", "duration": "90"}, "streams": []}
    assert b'"ton"' not in plan_json(plan(PlanEingabe(quelle_name="/b", ffprobe=(probe,))))


def test_metrik_ton_zaehler():
    text = metrik_text([], {}, 0, 0.0, 33.25, {"schranke": 1, "uneinig": 2})
    assert "hoerwerk_ton_sekunden_total 33.250" in text
    assert 'hoerwerk_ton_enthaltungen_total{grund="schranke"} 1' in text
    assert 'hoerwerk_ton_enthaltungen_total{grund="uneinig"} 2' in text
    assert "hoerwerk_ton_sekunden_total 0.000" in metrik_text([], {}, 0, 0.0)


def test_dienst_zaehlt_ton():
    import collections
    import threading

    from hoerwerk.dienst import Dienst

    d = Dienst.__new__(Dienst)  # nur der Zähler, ohne Adapter
    d._sperre, d._ton_sekunden, d._ton_enthaltungen = threading.RLock(), 0.0, collections.Counter()
    d.zaehle_ton(2.0, TonBefund(stichproben=(), fehler="stichprobe-leer"))
    d.zaehle_ton(3.0, TonBefund(stichproben=(Stichprobe("x", 1, "en", 900_000), Stichprobe("x", 2, "en", 900_000))))
    assert d._ton_sekunden == 5.0 and dict(d._ton_enthaltungen) == {"stichprobe-leer": 1}
