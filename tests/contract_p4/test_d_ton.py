"""Vertrag RFC-180 Phase 4, Shell: Kassette, whisper-Adapter mit Frist, ``plane_mit_ton``, Dienst, CLI (von Jasnah).

Maß sind die Docstrings von ``hoerwerk.adapters.ton_kassette``, ``hoerwerk.adapters.whisper_cli``,
``hoerwerk.service.plane_mit_ton`` und ``hoerwerk.dienst.build_dienst``. Echtes ffmpeg gegen kleine, im Test erzeugte
Dateien; ``whisper-cli`` ist ein Ersatz-Skript (Kriterium 4: Frist), das Modell wird nie geladen.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hoerwerk.adapters.ton_kassette import TonKassette
from hoerwerk.adapters.whisper_cli import WhisperCliErkenner
from hoerwerk.core.errors import Bedienfehler, TonAusfall
from hoerwerk.core.model import PlanEingabe, ProbenStelle, Stichprobe, TonBefund
from hoerwerk.service import plane_mit_ton
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contract_p3"))  # Hilfen aus dem P3-Vertrag
from test_c_dienst import FakeABS, FakeChaptarr, buch, payload, CHAPTARR_ROOT  # noqa: E402
from hoerwerk.dienst import DienstKonfig, build_dienst

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg fehlt")

ERFOLG = "whisper_full_with_state: auto-detected language: {code} (p = {p})\n"
PAKET = Path(__file__).resolve().parents[2]


def ton_m4b(pfad: Path, sekunden: int = 90, titel: str = "Probe", autor: str = "Jemand") -> Path:
    """Sinus-m4b ohne Sprach-Tag (Regel 4 muss greifen)."""
    pfad.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=330:duration={sekunden}",
                    "-metadata", f"title={titel}", "-metadata", f"album_artist={autor}", "-c:a", "aac", "-b:a", "32k",
                    "-f", "mp4", str(pfad)], check=True, timeout=120)
    return pfad


def ersatz_whisper(tmp_path: Path, ausgabe: str, schlaf_s: float = 0.0, exit_code: int = 0) -> str:
    """Ein ``whisper-cli``-Ersatz, der die Argumente protokolliert, optional schläft und ``ausgabe`` auf stderr schreibt."""
    skript = tmp_path / "whisper-ersatz"
    protokoll = tmp_path / "whisper-aufrufe.jsonl"
    skript.write_text(
        f"#!{sys.executable}\nimport json, sys, time\n"
        f"open({str(protokoll)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"time.sleep({schlaf_s})\nsys.stderr.write({ausgabe!r})\nsys.exit({exit_code})\n")
    skript.chmod(0o755)
    return str(skript)


def modell(tmp_path: Path) -> Path:
    m = tmp_path / "ggml-base.bin"
    m.write_bytes(b"kein echtes modell")
    return m


def stellen(pfad: Path, *versaetze: int) -> tuple[ProbenStelle, ...]:
    return tuple(ProbenStelle(pfad=str(pfad), datei=pfad.name, versatz_ms=v) for v in versaetze)


# --- Kassette -----------------------------------------------------------------------------------

def test_kassette_liest_rohe_ausgaben(tmp_path):
    (tmp_path / "x.m4b@30000.txt").write_text(ERFOLG.format(code="en", p="0.978797"))
    (tmp_path / "x.m4b@60000.txt").write_text(ERFOLG.format(code="en", p="0.991062"))
    b = TonKassette(tmp_path).erkenne(stellen(Path("/b/x.m4b"), 30_000, 60_000), 60)
    assert b == TonBefund(stichproben=(Stichprobe("x.m4b", 30_000, "en", 978_797),
                                       Stichprobe("x.m4b", 60_000, "en", 991_062)))


def test_kassette_fehlt(tmp_path):
    with pytest.raises(TonAusfall) as e:
        TonKassette(tmp_path).erkenne(stellen(Path("/b/x.m4b"), 30_000), 60)
    assert e.value.kennung == "kassette-fehlt"


# --- whisper-Adapter ----------------------------------------------------------------------------

def test_adapter_erkennt_mit_echtem_ffmpeg(tmp_path):
    datei = ton_m4b(tmp_path / "buch" / "x.m4b")
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz_whisper(tmp_path, ERFOLG.format(code="de", p="0.993268")))
    b = w.erkenne(stellen(datei, 30_000, 60_000), 60)
    assert [(s.sprache, s.p_ppm, s.versatz_ms) for s in b.stichproben] == [("de", 993_268, 30_000), ("de", 993_268, 60_000)]
    aufrufe = [json.loads(z) for z in (tmp_path / "whisper-aufrufe.jsonl").read_text().splitlines()]
    assert len(aufrufe) == 2 and all("-dl" in a and "-np" not in a for a in aufrufe)


def test_adapter_frist_beendet_kind(tmp_path):
    datei = ton_m4b(tmp_path / "buch" / "x.m4b")
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz_whisper(tmp_path, ERFOLG.format(code="en", p="0.9"), 30))
    t0 = time.monotonic()
    with pytest.raises(TonAusfall) as e:
        w.erkenne(stellen(datei, 30_000, 60_000), 1)
    assert e.value.kennung == "schranke"
    assert time.monotonic() - t0 < 10


def test_adapter_leere_stichprobe_vor_whisper(tmp_path):
    datei = ton_m4b(tmp_path / "buch" / "x.m4b", sekunden=10)
    w = WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz_whisper(tmp_path, ERFOLG.format(code="en", p="0.9")))
    with pytest.raises(TonAusfall) as e:
        w.erkenne(stellen(datei, 500_000), 60)  # hinter dem Ende: ffmpeg Exit 0, WAV ohne Daten
    assert e.value.kennung == "stichprobe-leer"
    assert not (tmp_path / "whisper-aufrufe.jsonl").exists()


def test_adapter_bereit_braucht_programm_und_modell(tmp_path):
    with pytest.raises(Bedienfehler):
        WhisperCliErkenner(modell=tmp_path / "fehlt.bin", whisper=ersatz_whisper(tmp_path, "")).pruefe_bereit()
    with pytest.raises(Bedienfehler):
        WhisperCliErkenner(modell=modell(tmp_path), whisper=str(tmp_path / "gibt-es-nicht")).pruefe_bereit()
    WhisperCliErkenner(modell=modell(tmp_path), whisper=ersatz_whisper(tmp_path, "")).pruefe_bereit()


# --- plane_mit_ton ----------------------------------------------------------------------------------

class ZaehlTon:
    def __init__(self, befund=None, fehler=None):
        self.befund, self.fehler, self.aufrufe = befund, fehler, 0

    def erkenne(self, stellen, frist_s):
        self.aufrufe += 1
        assert frist_s == 60 and len(stellen) == 2
        if self.fehler:
            raise self.fehler
        return self.befund


def _eingabe(tmp_path, **kw):
    from hoerwerk.adapters.ffprobe import FfprobeProber
    datei = ton_m4b(tmp_path / "buch" / "x.m4b")
    return PlanEingabe(quelle_name=str(datei.parent), ffprobe=(FfprobeProber().probe(str(datei)),), **kw)


def test_plane_mit_ton_fragt_einmal_und_plant_neu(tmp_path):
    ton = ZaehlTon(TonBefund(stichproben=(Stichprobe("x.m4b", 30_000, "en", 990_000),
                                          Stichprobe("x.m4b", 60_000, "en", 990_000))))
    zeilen = []
    e, p = plane_mit_ton(_eingabe(tmp_path), ton, zeilen.append)
    assert ton.aufrufe == 1 and e.ton is not None
    assert p.sprache.wert == "english" and p.sprache.quelle == "ton" and p.bibliothek == "audiobook"
    assert any(z.startswith("ton ") for z in zeilen)
    plane_mit_ton(e, ton)  # schon angereichert: kein zweiter Aufruf
    assert ton.aufrufe == 1


def test_plane_mit_ton_ohne_bedarf_fragt_nicht(tmp_path):
    ton = ZaehlTon()
    e, p = plane_mit_ton(_eingabe(tmp_path, overrides={"titel:Jemand/Probe": "german"}), ton)
    assert ton.aufrufe == 0 and e.ton is None and p.sprache.quelle == "override"


@pytest.mark.parametrize("fehler, kennung", [(TonAusfall("schranke"), "schranke"), (RuntimeError("kaputt"), "tonerkenner")])
def test_plane_mit_ton_fehler_ist_enthaltung(tmp_path, fehler, kennung):
    e, p = plane_mit_ton(_eingabe(tmp_path), ZaehlTon(fehler=fehler))
    assert e.ton == TonBefund(stichproben=(), fehler=kennung)
    assert p.status == "klaerung" and "sprache-unbekannt" in p.klaerung


# --- Dienst ---------------------------------------------------------------------------------------

def test_dienst_legt_mit_ton_ab_und_naechster_auftrag_laeuft(tmp_path):
    root = tmp_path / "chaptarr-root"
    bib = {"audiobook": tmp_path / "bib" / "audiobook", "hoerbuecher": tmp_path / "bib" / "hoerbuecher"}
    for p in bib.values():
        p.mkdir(parents=True)
    konfig = DienstKonfig(zustand=tmp_path / "zustand", bibliotheken=bib, klaerung=tmp_path / "klaerung",
                          textfile=tmp_path / "textfile" / "hoerwerk.prom",
                          pfad_abbildung=((CHAPTARR_ROOT, str(root)),), jetzt=lambda: 1_800_000_000.0)
    chaptarr = FakeChaptarr({7: buch("Eins", "Autorin"), 8: buch("Zwei", "Autorin")})
    # Nachtrag 26.11. (Bau-Bericht, Frage 2): Ergebnis je Datei, nicht je Aufrufreihenfolge — der Spool ordnet
    # bei gleichem Eingang nach Schlüssel, die Reihenfolge der Abarbeitung ist kein Vertrag.
    ergebnisse = {"Eins.m4b": TonAusfall("schranke"),
                  "Zwei.m4b": TonBefund(stichproben=(Stichprobe("Zwei.m4b", 30_000, "en", 990_000),
                                                     Stichprobe("Zwei.m4b", 60_000, "en", 990_000)))}

    class Ton:
        def erkenne(self, stellen, frist_s):
            r = ergebnisse[stellen[0].datei]
            if isinstance(r, Exception):
                raise r
            return r

    for n in ("Eins", "Zwei"):
        ton_m4b(root / "Autorin" / n / f"{n}.m4b", titel=n, autor="Autorin")
    d = build_dienst(konfig, buchquelle=chaptarr, rueckmeldung=chaptarr, bibliotheksscan=FakeABS(), tonerkenner=Ton())
    d.nimm_an(payload(7, "Eins", [f"{CHAPTARR_ROOT}/Autorin/Eins/Eins.m4b"]))
    d.nimm_an(payload(8, "Zwei", [f"{CHAPTARR_ROOT}/Autorin/Zwei/Zwei.m4b"]))
    assert sorted(d.arbeite_ab()) == ["abgelegt", "klaerung"]
    assert (bib["audiobook"] / "Autorin" / "Zwei" / "Zwei.m4b").is_file()
    fall = d.faelle()[0]
    assert fall["plan"]["sprache"]["ton"]["fehler"] == "schranke"


# --- CLI ------------------------------------------------------------------------------------------

def hw(*args: str, env: dict | None = None) -> subprocess.CompletedProcess[str]:
    e = {k: v for k, v in os.environ.items() if k != "HOERWERK_TON"}  # nur, was der Test setzt
    e.update(PYTHONPATH=str(PAKET), **(env or {}))
    return subprocess.run([sys.executable, "-m", "hoerwerk", *args], capture_output=True, text=True, env=e, timeout=300)


def test_cli_ton_kassette_gegen_aus(tmp_path):
    datei = ton_m4b(tmp_path / "Jemand" / "Probe" / "Probe.m4b")
    kassette = tmp_path / "kassette"
    kassette.mkdir()
    for v in (30_000, 60_000):
        (kassette / f"Probe.m4b@{v}.txt").write_text(ERFOLG.format(code="en", p="0.990000"))
    an = hw("plan", "--json", "--audnexus", "aus", "--ton", f"kassette:{kassette}", str(datei))
    aus = hw("plan", "--json", "--audnexus", "aus", "--ton", "aus", str(datei))
    assert an.returncode == 0, an.stderr
    assert json.loads(an.stdout)["sprache"]["quelle"] == "ton"
    assert aus.returncode == 1 and "sprache-unbekannt" in json.loads(aus.stdout)["klaerung"]
    assert hw("plan", "--json", "--audnexus", "aus", str(datei), env={"HOERWERK_TON": f"kassette:{kassette}"}).returncode == 0


def test_cli_ton_live_ohne_modell_ist_bedienfehler(tmp_path):
    datei = ton_m4b(tmp_path / "Jemand" / "Probe" / "Probe.m4b", sekunden=5)
    r = hw("plan", "--json", "--audnexus", "aus", "--ton", "live", str(datei), env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 2
