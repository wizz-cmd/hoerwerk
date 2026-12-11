"""Vertrag RFC-180 Phase 2: ``hoerwerk build`` (von Jasnah, vor dem Bau, für den Executor schreibgeschützt).

Maß ist der Docstring von ``hoerwerk.cli._build``. Alle Fälle laufen als eigener Prozess mit echtem
ffmpeg/ffprobe gegen wenige Sekunden lange, im Test erzeugte Dateien. Sprachen werden über eine
Override-Datei entschieden, damit die Pläne ``geplant`` sind; Audnexus über Kassetten (strikt).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PAKET = Path(__file__).resolve().parents[2]
KERN = PAKET / "hoerwerk" / "core"

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg fehlt")


# --- Hilfen -----------------------------------------------------------------

def hw(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=str(PAKET))
    return subprocess.run([sys.executable, "-m", "hoerwerk", *args], capture_output=True, text=True, env=env,
                          timeout=600)


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, timeout=120)


def probe(pfad: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                        "-show_chapters", str(pfad)], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(r.stdout)


def tags(pfad: Path) -> dict[str, str]:
    return {k.lower(): v for k, v in probe(pfad)["format"].get("tags", {}).items()}


def dauer_ms(pfad: Path) -> int:
    return round(float(probe(pfad)["format"]["duration"]) * 1000)


def audio_md5(pfad: Path) -> str:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(pfad), "-map", "0:a", "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, text=True, check=True, timeout=120)
    return r.stdout.strip()


def sha256(pfad: Path) -> str:
    return hashlib.sha256(pfad.read_bytes()).hexdigest()


def m4b_mit_kapiteln(pfad: Path, titel: str, autor: str, kapitel: list[tuple[int, int, str]], sekunden: int,
                     extra: dict[str, str] | None = None) -> Path:
    """AAC-m4b mit eingebetteten Kapiteln (ms) und Tags ``title``/``album_artist`` (+ ``extra``)."""
    pfad.parent.mkdir(parents=True, exist_ok=True)
    meta = pfad.with_suffix(".ffmeta")
    zeilen = [";FFMETADATA1", f"title={titel}", f"album_artist={autor}"]
    zeilen += [f"{k}={v}" for k, v in (extra or {}).items()]
    for s, e, t in kapitel:
        zeilen += ["", "[CHAPTER]", "TIMEBASE=1/1000", f"START={s}", f"END={e}", f"title={t}"]
    meta.write_text("\n".join(zeilen) + "\n")
    ff("-f", "lavfi", "-i", f"sine=frequency=330:duration={sekunden}", "-i", str(meta), "-map", "0:a",
       "-map_metadata", "1", "-map_chapters", "1", "-c:a", "aac", "-b:a", "48k", "-f", "mp4", str(pfad))
    meta.unlink()
    return pfad


def mp3_buch(ordner: Path, titel: str, autor: str, teile: int = 3, sekunden: int = 5, cover: bool = True) -> Path:
    """``teile`` mono-mp3 „Titel (i of n).mp3“ mit ``track``-Tag, gleichem ``title``; Cover in der ersten."""
    ordner.mkdir(parents=True, exist_ok=True)
    bild = ordner.parent / "cover.jpg"
    if cover:
        ff("-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", str(bild))
    for i in range(1, teile + 1):
        ziel = ordner / f"{titel} ({i} of {teile}).mp3"
        args = ["-f", "lavfi", "-i", f"sine=frequency={200 + 50 * i}:duration={sekunden}"]
        if cover and i == 1:
            args += ["-i", str(bild), "-map", "0:a", "-map", "1:v", "-c:v", "copy", "-disposition:v", "attached_pic",
                     "-id3v2_version", "3"]
        args += ["-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", "-metadata", f"title={titel}",
                 "-metadata", f"album_artist={autor}", "-metadata", f"track={i}", str(ziel)]
        ff(*args)
    if cover:
        bild.unlink()
    return ordner


def overrides(tmp: Path, eintraege: dict[str, str]) -> Path:
    f = tmp / "overrides.json"
    f.write_text(json.dumps(eintraege))
    return f


def baue(*args: str) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
    r = hw("build", *args, "--json")
    zeilen = [json.loads(z) for z in r.stdout.splitlines() if z.strip()]
    return r, zeilen


def schnappschuss(*wurzeln: Path) -> list[tuple[str, int, int]]:
    out = []
    for w in wurzeln:
        for p in ([w] + sorted(w.rglob("*"))) if w.is_dir() else [w]:
            st = p.stat()
            out.append((str(p), st.st_size, st.st_mtime_ns))
    return out


def dateien_unter(d: Path) -> list[str]:
    return sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())


KAP3 = [(0, 3000, "Eins"), (3000, 6000, "Zwei"), (6000, 9000, "Drei")]


@pytest.fixture
def aac_buch(tmp_path):
    quelle = m4b_mit_kapiteln(tmp_path / "in" / "Probe.m4b", "Probe", "Testautor", KAP3, 9)
    ov = overrides(tmp_path, {"titel:Testautor/Probe": "english"})
    return quelle, ov


# --- 1 Laufzeit, Kapitel, ffprobe; 3 Stream-Copy ------------------------------

def test_aac_einzeldatei_gebaut_kopiert_und_geprueft(tmp_path, aac_buch):
    quelle, ov = aac_buch
    staging = tmp_path / "staging"
    r, z = baue(str(quelle), "--staging", str(staging), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    assert len(z) == 1 and z[0]["status"] == "gebaut" and z[0]["quelle"] == str(quelle)
    aus = staging / "audiobook" / "Testautor" / "Probe" / "Probe.m4b"
    assert Path(z[0]["ausgabe"]) == aus and aus.is_file()
    assert abs(dauer_ms(aus) - dauer_ms(quelle)) <= 1000
    p = probe(aus)
    assert [c["tags"]["title"] for c in p["chapters"]] == ["Eins", "Zwei", "Drei"]
    stderr = subprocess.run(["ffprobe", "-v", "error", str(aus)], capture_output=True, text=True).stderr
    assert stderr == ""
    assert audio_md5(aus) == audio_md5(quelle)  # Stream-Copy, keine Neukodierung


def test_tags_nach_zuordnung(tmp_path, aac_buch):
    quelle, ov = aac_buch
    staging = tmp_path / "staging"
    r, z = baue(str(quelle), "--staging", str(staging), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    t = tags(Path(z[0]["ausgabe"]))
    assert t["title"] == "Probe" and t["album"] == "Probe"
    assert t["artist"] == "Testautor" and t["album_artist"] == "Testautor"
    assert t["language"] == "English"
    assert "composer" not in t  # kein Sprecher bekannt → kein Tag, nichts geraten
    assert "series" not in t and "grouping" not in t


def test_quelltags_werden_nicht_uebernommen(tmp_path):
    quelle = m4b_mit_kapiteln(tmp_path / "in" / "Q.m4b", "Q", "Autorin", KAP3, 9,
                              extra={"artist": "Ein Sprecher", "composer": "Falsch", "comment": "Müll"})
    ov = overrides(tmp_path, {"titel:Autorin/Q": "german"})
    r, z = baue(str(quelle), "--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    t = tags(Path(z[0]["ausgabe"]))
    assert t["artist"] == "Autorin"
    assert "composer" not in t and "comment" not in t
    assert t["language"] == "German"
    assert Path(z[0]["ausgabe"]).parts[-4] == "hoerbuecher"


def test_mp3_mehrteilig_kodiert_mit_cover(tmp_path):
    ordner = mp3_buch(tmp_path / "in" / "Mehrteilig", "Mehrteilig", "Mp3autor")
    ov = overrides(tmp_path, {"titel:Mp3autor/Mehrteilig": "german"})
    r, z = baue(str(ordner), "--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    aus = Path(z[0]["ausgabe"])
    p = probe(aus)
    audio = [s for s in p["streams"] if s["codec_type"] == "audio"]
    assert len(audio) == 1 and audio[0]["codec_name"] == "aac" and audio[0]["channels"] == 1
    # Cover nicht eingebettet (use_metadata_tags verwirft es, ffmpeg movenc), sondern als Datei daneben (Chris 25.11.: A)
    assert [s for s in p["streams"] if s["codec_type"] == "video"] == []
    cover = aus.parent / "cover.jpg"
    quellbild = subprocess.run(["ffmpeg", "-v", "error", "-i", str(ordner / "Mehrteilig (1 of 3).mp3"), "-map", "0:v",
                                "-c", "copy", "-f", "image2", "-"], capture_output=True, check=True, timeout=60).stdout
    assert cover.is_file() and cover.read_bytes() == quellbild and quellbild[:2] == b"\xff\xd8"
    assert abs(dauer_ms(aus) - 15000) <= 1000
    assert [c["tags"]["title"] for c in p["chapters"]] == ["Teil 1", "Teil 2", "Teil 3"]
    assert audio[0]["bit_rate"] and int(audio[0]["bit_rate"]) <= 72000  # Quelle 64k: nie darüber (Nachtrag 25.11.)


def test_bitrate_nie_ueber_der_quelle(tmp_path):
    """Nachtrag 25.11.: Kodiert wird mit höchstens 64 kbit/s und nie über der Bitrate der Quelle."""
    ordner = tmp_path / "in" / "Leise"
    ordner.mkdir(parents=True)
    for i in (1, 2):
        ff("-f", "lavfi", "-i", f"sine=frequency={300 + i * 40}:duration=6", "-ac", "1", "-c:a", "libmp3lame",
           "-b:a", "32k", "-metadata", "title=Leise", "-metadata", "album_artist=Mp3autor", "-metadata", f"track={i}",
           str(ordner / f"Leise ({i} of 2).mp3"))
    ov = overrides(tmp_path, {"titel:Mp3autor/Leise": "german"})
    r, z = baue(str(ordner), "--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    audio = [s for s in probe(Path(z[0]["ausgabe"]))["streams"] if s["codec_type"] == "audio"][0]
    assert int(audio["bit_rate"]) <= 40000


def test_ohne_cover_kein_bildstream(tmp_path):
    ordner = mp3_buch(tmp_path / "in" / "Ohne", "Ohne", "Mp3autor", cover=False)
    ov = overrides(tmp_path, {"titel:Mp3autor/Ohne": "german"})
    r, z = baue(str(ordner), "--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    p = probe(Path(z[0]["ausgabe"]))
    assert [s for s in p["streams"] if s["codec_type"] == "video"] == []
    assert [x.name for x in Path(z[0]["ausgabe"]).parent.iterdir()] == ["Ohne.m4b"]


# --- Serie, Sprecher, Audible-Kapitel über Kassette --------------------------

def kassette(tmp: Path, asin: str, laufzeit_ms: int, kapitel: list[tuple[int, int, str]]) -> Path:
    k = tmp / "kassette" / "de" / asin
    k.mkdir(parents=True)
    (k / "book.json").write_text(json.dumps({
        "asin": asin, "title": "Kassettentitel", "language": "german", "runtimeLengthMin": round(laufzeit_ms / 60000),
        "authors": [{"name": "Kassettenautor"}], "narrators": [{"name": "Sprecher Eins"}],
        "seriesPrimary": {"asin": "X", "name": "Testserie", "position": "3"}}))
    (k / "chapters.json").write_text(json.dumps({
        "asin": asin, "runtimeLengthMs": laufzeit_ms, "isAccurate": True, "brandIntroDurationMs": 0,
        "brandOutroDurationMs": 0,
        "chapters": [{"title": t, "startOffsetMs": s, "lengthMs": e - s, "startOffsetSec": s // 1000}
                     for s, e, t in kapitel]}))
    return tmp / "kassette"


def test_serie_sprecher_und_audible_kapitel(tmp_path):
    quelle = m4b_mit_kapiteln(tmp_path / "in" / "K.m4b", "K", "Irgendwer", KAP3, 12)
    kas = kassette(tmp_path, "B0KASSET01", 12000, [(0, 5000, "A-Eins"), (5000, 12000, "A-Zwei")])
    r, z = baue(str(quelle), "--staging", str(tmp_path / "s"), "--audnexus", f"kassette:{kas}", "--region", "de",
                "--asin", "B0KASSET01")
    assert r.returncode == 0, r.stderr
    aus = Path(z[0]["ausgabe"])
    assert aus == tmp_path / "s" / "hoerbuecher" / "Kassettenautor" / "Testserie" / "03 - Kassettentitel" / \
        "03 - Kassettentitel.m4b"
    t = tags(aus)
    assert t["composer"] == "Sprecher Eins"
    assert t["series"] == "Testserie" and t["series-part"] == "3" and t["grouping"] == "Testserie #3"
    assert t["language"] == "German" and t["asin"] == "B0KASSET01"
    assert t["title"] == "Kassettentitel" and t["artist"] == "Kassettenautor"
    assert [c["tags"]["title"] for c in probe(aus)["chapters"]] == ["A-Eins", "A-Zwei"]


def test_letztes_kapitel_hinter_dateiende_wird_gekappt(tmp_path):
    quelle = m4b_mit_kapiteln(tmp_path / "in" / "K.m4b", "K", "Irgendwer", KAP3, 12)
    kas = kassette(tmp_path, "B0KASSET02", 50000, [(0, 6000, "A"), (6000, 50000, "B")])
    r, z = baue(str(quelle), "--staging", str(tmp_path / "s"), "--audnexus", f"kassette:{kas}", "--region", "de",
                "--asin", "B0KASSET02")
    assert r.returncode == 0, r.stderr
    assert "kapitel-ende-gekappt" in z[0]["hinweise"]
    aus = Path(z[0]["ausgabe"])
    kap = probe(aus)["chapters"]
    assert [c["tags"]["title"] for c in kap] == ["A", "B"]
    assert float(kap[-1]["end_time"]) * 1000 <= dauer_ms(aus) + 1000


def test_kapitel_beginnt_hinter_dateiende_kein_bau(tmp_path):
    quelle = m4b_mit_kapiteln(tmp_path / "in" / "K.m4b", "K", "Irgendwer", KAP3, 12)
    kas = kassette(tmp_path, "B0KASSET03", 50000, [(0, 6000, "A"), (6000, 20000, "B"), (20000, 50000, "C")])
    staging = tmp_path / "s"
    r, z = baue(str(quelle), "--staging", str(staging), "--audnexus", f"kassette:{kas}", "--region", "de",
                "--asin", "B0KASSET03")
    assert r.returncode == 3
    assert z[0]["status"] == "fehler" and "kapitel-ausserhalb" in z[0]["befund"] and z[0]["ausgabe"] is None
    assert not staging.exists() or dateien_unter(staging) == []


# --- 4 Idempotenz, Sidecar, keine Reste ---------------------------------------

def test_sidecar_und_keine_reste(tmp_path, aac_buch):
    quelle, ov = aac_buch
    staging = tmp_path / "staging"
    r, z = baue(str(quelle), "--staging", str(staging), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    aus = Path(z[0]["ausgabe"])
    sidecar = staging / ".bau" / f"{z[0]['schluessel']}.json"
    d = json.loads(sidecar.read_text())
    assert d["schema"] == 1 and d["schluessel"] == z[0]["schluessel"]
    assert d["ausgabe"] == str(aus.relative_to(staging)) and d["ausgabe_sha256"] == sha256(aus)
    assert dateien_unter(staging) == sorted([str(aus.relative_to(staging)), str(sidecar.relative_to(staging))])


def test_zweiter_lauf_uebersprungen(tmp_path, aac_buch):
    quelle, ov = aac_buch
    staging = tmp_path / "staging"
    a = ["--staging", str(staging), "--audnexus", "aus", "--overrides", str(ov)]
    r1, z1 = baue(str(quelle), *a)
    assert r1.returncode == 0, r1.stderr
    aus = Path(z1[0]["ausgabe"])
    vorher = (sha256(aus), aus.stat().st_mtime_ns)
    r2, z2 = baue(str(quelle), *a)
    assert r2.returncode == 0
    assert z2[0]["status"] == "uebersprungen" and z2[0]["schluessel"] == z1[0]["schluessel"]
    assert (sha256(aus), aus.stat().st_mtime_ns) == vorher


def test_nur_mtime_geaendert_bleibt_uebersprungen(tmp_path, aac_buch):
    quelle, ov = aac_buch
    a = ["--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov)]
    baue(str(quelle), *a)
    os.utime(quelle, ns=(1_000_000_000, 1_000_000_000))
    r, z = baue(str(quelle), *a)
    assert z[0]["status"] == "uebersprungen"


def test_geaenderter_inhalt_neuer_schluessel(tmp_path, aac_buch):
    quelle, ov = aac_buch
    a = ["--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov)]
    _, z1 = baue(str(quelle), *a)
    m4b_mit_kapiteln(quelle, "Probe", "Testautor", KAP3, 9, extra={"comment": "anders"})  # neuer Inhalt
    r, z2 = baue(str(quelle), *a)
    assert r.returncode == 0, r.stderr
    assert z2[0]["status"] == "gebaut" and z2[0]["schluessel"] != z1[0]["schluessel"]


def test_geloeschte_ausgabe_wird_neu_gebaut(tmp_path, aac_buch):
    quelle, ov = aac_buch
    a = ["--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov)]
    _, z1 = baue(str(quelle), *a)
    Path(z1[0]["ausgabe"]).unlink()
    r, z2 = baue(str(quelle), *a)
    assert z2[0]["status"] == "gebaut" and Path(z2[0]["ausgabe"]).is_file()


# --- I6/I7: Schreibgrenzen -------------------------------------------------------

def test_klaerung_wird_nicht_gebaut(tmp_path):
    quelle = m4b_mit_kapiteln(tmp_path / "in" / "X.m4b", "X", "Y", KAP3, 9)
    staging = tmp_path / "s"
    r, z = baue(str(quelle), "--staging", str(staging), "--audnexus", "aus")
    assert r.returncode == 1
    assert z[0]["status"] == "nicht-gebaut" and z[0]["ausgabe"] is None and z[0]["schluessel"] is None
    assert not staging.exists() or dateien_unter(staging) == []


def test_eingabe_bleibt_unveraendert(tmp_path, aac_buch):
    quelle, ov = aac_buch
    vorher = schnappschuss(quelle.parent)
    r, _ = baue(str(quelle), "--staging", str(tmp_path / "s"), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 0, r.stderr
    assert schnappschuss(quelle.parent) == vorher


@pytest.mark.parametrize("wo", ["drin", "darueber"])
def test_staging_in_oder_ueber_eingabe_ist_bedienfehler(tmp_path, aac_buch, wo):
    quelle, ov = aac_buch
    staging = quelle.parent / "s" if wo == "drin" else tmp_path
    vorher = schnappschuss(tmp_path)
    r, z = baue(str(quelle), "--staging", str(staging), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 2 and z == []
    assert schnappschuss(tmp_path) == vorher


def test_staging_pflicht(tmp_path, aac_buch):
    quelle, ov = aac_buch
    r, z = baue(str(quelle), "--audnexus", "aus", "--overrides", str(ov))
    assert r.returncode == 2 and z == []


# --- I10: Kern bleibt ohne I/O ---------------------------------------------------

VERBOTEN = {"socket", "ssl", "urllib", "http", "requests", "httpx", "subprocess", "shutil", "os", "pathlib",
            "glob", "io", "time", "datetime", "random", "uuid", "tempfile",
            "anthropic", "openai", "mistralai", "litellm", "ollama"}


def test_kern_p2_ohne_io():
    funde = []
    for datei in sorted(KERN.rglob("*.py")):
        baum = ast.parse(datei.read_text(), filename=str(datei))
        for k in ast.walk(baum):
            namen = [a.name for a in k.names] if isinstance(k, ast.Import) else (
                [k.module] if isinstance(k, ast.ImportFrom) and k.module and k.level == 0 else [])
            funde += [f"{datei.name}: {n}" for n in namen if n.split(".")[0] in VERBOTEN]
            if isinstance(k, ast.Call) and isinstance(k.func, ast.Name) and k.func.id == "open":
                funde.append(f"{datei.name}: open()")
    assert funde == []


def test_adapter_ohne_shell_true():
    for datei in sorted((PAKET / "hoerwerk").rglob("*.py")):
        baum = ast.parse(datei.read_text())
        for k in ast.walk(baum):
            if isinstance(k, ast.keyword) and k.arg == "shell":
                assert not (isinstance(k.value, ast.Constant) and k.value.value is True), datei.name
