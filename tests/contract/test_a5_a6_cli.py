"""A5 Schreibfreiheit, A6 Kommandozeile nach GNU-Art, I4 Audnexus-Ausfall (Vertrag).

Läuft die Kommandozeile als eigenen Prozess (``python -m hoerwerk``) gegen kleine,
im Test mit ffmpeg erzeugte Dateien. Braucht ``ffmpeg``/``ffprobe`` im PATH.
Der Integrationstest gegen die 21 Spike-Hörbücher läuft nur, wo
``/mnt/storage/chaptarr-spike/audiobooks`` gemountet ist.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PAKET = Path(__file__).resolve().parents[2]
RESEARCH = PAKET / "docs" / "internal" / "research"
SPIKE = Path("/mnt/storage/chaptarr-spike/audiobooks")

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg fehlt")


def hw(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=str(PAKET))
    return subprocess.run(
        [sys.executable, "-m", "hoerwerk", *args], capture_output=True, text=True, env=env, cwd=cwd, timeout=300
    )


def erzeuge(pfad: Path, titel: str = "Probe", autor: str | None = "Testautor", sekunden: int = 2) -> Path:
    """Kleine m4b mit Titel- und album_artist-Tag."""
    pfad.parent.mkdir(parents=True, exist_ok=True)
    meta = ["-metadata", f"title={titel}"]
    if autor:
        meta += ["-metadata", f"album_artist={autor}"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono", "-t", str(sekunden),
         "-c:a", "aac", *meta, "-f", "mp4", str(pfad)],
        check=True, timeout=60,
    )
    return pfad


def schnappschuss(*wurzeln: Path) -> list[tuple[str, int, int]]:
    """(Pfad, Größe, mtime_ns) aller Dateien und Ordner unter den Wurzeln."""
    out = []
    for w in wurzeln:
        teile = [w] + sorted(w.rglob("*")) if w.is_dir() else [w]
        for p in teile:
            st = p.stat()
            out.append((str(p), st.st_size, st.st_mtime_ns))
    return out


@pytest.fixture
def buch(tmp_path):
    return erzeuge(tmp_path / "in" / "Probe.m4b")


@pytest.fixture
def override_englisch(tmp_path):
    f = tmp_path / "overrides.json"
    f.write_text(json.dumps({"titel:Testautor/Probe": "english"}))
    return f


# --- A6: Bedienung ---------------------------------------------------------

def test_help_und_version():
    h = hw("--help")
    assert h.returncode == 0 and "plan" in h.stdout
    v = hw("--version")
    assert v.returncode == 0 and "0.1.0" in v.stdout


def test_ohne_pfad_ist_bedienfehler():
    r = hw("plan")
    assert r.returncode == 2
    assert r.stdout == "" and r.stderr.strip()


def test_nicht_vorhandener_pfad(tmp_path):
    r = hw("plan", str(tmp_path / "gibtsnicht.m4b"))
    assert r.returncode == 2 and r.stdout == ""


def test_ordner_ohne_audio_direkt_darin(tmp_path):
    erzeuge(tmp_path / "leer" / "unter" / "x.m4b")
    r = hw("plan", str(tmp_path / "leer"), "--audnexus", "aus")
    assert r.returncode == 2 and r.stdout == ""


def test_asin_mit_zwei_pfaden(tmp_path, buch):
    zwei = erzeuge(tmp_path / "in2" / "Zwei.m4b")
    r = hw("plan", str(buch), str(zwei), "--asin", "B08G9PRS1K", "--audnexus", "aus")
    assert r.returncode == 2 and r.stdout == ""


def test_alles_geplant_exit_0_json(buch, override_englisch):
    r = hw("plan", str(buch), "--json", "--audnexus", "aus", "--overrides", str(override_englisch))
    assert r.returncode == 0, r.stderr
    zeilen = r.stdout.splitlines()
    assert len(zeilen) == 1
    d = json.loads(zeilen[0])
    assert d["schema"] == 1 and d["status"] == "geplant"
    assert d["ziel"] == {"bibliothek": "audiobook", "relativ": "Testautor/Probe/Probe.m4b"}
    assert d["quelle"]["name"] == str(buch)


def test_klaerung_exit_1_ausgabe_trotzdem_da(buch):
    r = hw("plan", str(buch), "--json", "--audnexus", "aus")
    assert r.returncode == 1
    d = json.loads(r.stdout.splitlines()[0])
    assert d["status"] == "klaerung"


def test_textausgabe_enthaelt_pfad(buch, override_englisch):
    r = hw("plan", str(buch), "--audnexus", "aus", "--overrides", str(override_englisch))
    assert r.returncode == 0
    assert len(r.stdout.splitlines()) == 1 and str(buch) in r.stdout


def test_ordner_mit_mehreren_dateien_ist_ein_buch(tmp_path):
    ordner = tmp_path / "Mehrteilig"
    for i in (1, 2, 3):
        erzeuge(ordner / f"Teil ({i} of 3).m4b", titel="Mehrteilig")
    r = hw("plan", str(ordner), "--json", "--audnexus", "aus")
    assert r.returncode in (0, 1)
    d = json.loads(r.stdout.splitlines()[0])
    assert len(d["quelle"]["dateien"]) == 3
    assert d["kapitel"]["quelle"] == "je_datei"


# --- I4: Audnexus-Ausfall ist Fehler, nicht „nicht verfügbar“ --------------

def test_kassette_fehlt_ist_laufzeitfehler_exit_3(tmp_path, buch):
    leer = tmp_path / "kassette"
    leer.mkdir()
    r = hw("plan", str(buch), "--json", "--asin", "B000000000", "--audnexus", f"kassette:{leer}")
    assert r.returncode == 3
    d = json.loads(r.stdout.splitlines()[0])
    assert d["status"] == "fehler"


def test_kassette_mit_antworten(tmp_path):
    kassetten = Path(__file__).parent / "fixtures" / "kassetten"
    buch = erzeuge(tmp_path / "phm" / "Irgendwas.m4b", titel="Irgendwas", autor="Irgendwer")
    r = hw("plan", str(buch), "--json", "--asin", "B08G9PRS1K", "--audnexus", f"kassette:{kassetten}",
           "--region", "us")
    assert r.returncode == 1, r.stderr
    d = json.loads(r.stdout.splitlines()[0])
    # 2-s-Datei gegen 970-min-Ausgabe: Audnexus gelesen, aber nicht bestätigt (Nachtrag 25.11.)
    assert "audible-ausgabe-abweichend" in d["hinweise"]
    assert d["sprache"]["wert"] == "unbekannt"
    assert d["ziel"]["relativ"] == "Irgendwer/Irgendwas/Irgendwas.m4b"


# --- A5: Schreibfreiheit ---------------------------------------------------

def test_schreibfrei_lokal(tmp_path, buch, override_englisch):
    vorher = schnappschuss(tmp_path)
    r = hw("plan", str(buch), "--json", "--audnexus", "aus", "--overrides", str(override_englisch), cwd=tmp_path)
    assert r.returncode == 0
    assert schnappschuss(tmp_path) == vorher


@pytest.mark.integration
@pytest.mark.skipif(not SPIKE.is_dir(), reason="chaptarr-spike nicht gemountet")
@pytest.mark.skipif(not (RESEARCH / "bestand-2026-11-25.json").is_file(), reason="Bestandsliste nur im privaten Repo")
def test_schreibfrei_21_spike_hoerbuecher():
    buecher = [SPIKE / b["book"] for b in json.loads((RESEARCH / "bestand-2026-11-25.json").read_text())]
    assert len(buecher) == 21
    vorher = schnappschuss(*buecher)
    r = hw("plan", *map(str, buecher), "--json", "--audnexus", "aus")
    assert r.returncode in (0, 1), r.stderr
    zeilen = r.stdout.splitlines()
    assert len(zeilen) == 21
    assert {json.loads(z)["quelle"]["name"] for z in zeilen} == set(map(str, buecher))
    assert schnappschuss(*buecher) == vorher
