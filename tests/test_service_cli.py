"""Shell und Kommandozeile: Laufzeitfehler je Buch, Bedienfehler, ASIN aus dem Tag für Audnexus."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hoerwerk.core.errors import AudnexusAusfall, ProbeFehler
from hoerwerk.core.model import AudnexusAntwort
from hoerwerk.service import plan_buch

FIXTURES = Path(__file__).parent / "contract" / "fixtures"
PAKET = Path(__file__).resolve().parents[1]


class _Prober:
    def __init__(self, *probes, fehler_ab=None):
        self.probes, self.fehler_ab, self.n = list(probes), fehler_ab, 0

    def probe(self, pfad):
        if self.fehler_ab is not None and self.n >= self.fehler_ab:
            raise ProbeFehler(f"{pfad}: kaputt")
        self.n += 1
        return self.probes[self.n - 1]


class _Audnexus:
    def __init__(self, ausfall=False):
        self.ausfall, self.fragen = ausfall, []

    def hole(self, art, asin, region):
        self.fragen.append((art, asin, region))
        if self.ausfall:
            raise AudnexusAusfall("weg")
        p = FIXTURES / "kassetten" / region / asin / f"{art}.json"
        body = json.loads(p.read_text()) if p.exists() else {"error": {"code": "REGION_UNAVAILABLE"}}
        return AudnexusAntwort(art, asin, region, body)


def _probe(name):
    return json.loads((FIXTURES / "ffprobe" / f"{name}.json").read_text())


def hw(*args):
    env = dict(os.environ, PYTHONPATH=str(PAKET))
    return subprocess.run([sys.executable, "-m", "hoerwerk", *args], capture_output=True, text=True, env=env,
                          timeout=120)


# --- Fehlerfälle zuerst -----------------------------------------------------

def test_ffprobe_ausfall_gibt_fehlerplan():
    meldungen = []
    p = plan_buch("x", (Path("a.mp3"), Path("b.mp3")), prober=_Prober(_probe("follett_1"), fehler_ab=1),
                  audnexus=None, melde=meldungen.append)
    assert p.status == "fehler" and p.hinweise == ("fehler-ffprobe",)
    assert meldungen


def test_audnexus_ausfall_gibt_fehlerplan():
    p = plan_buch("x", (Path("t.m4b"),), prober=_Prober(_probe("tschick")), audnexus=_Audnexus(ausfall=True))
    assert p.status == "fehler" and p.hinweise == ("fehler-audnexus",)


@pytest.mark.parametrize("args", [
    ("plan", "x.m4b", "--audnexus", "irgendwas"),
    ("plan", "x.m4b", "--region", "deutschland", "--audnexus", "aus"),
    ("plan", "x.m4b", "--asin", "kurz", "--audnexus", "aus"),
    ("plan", "x.m4b", "--audnexus", "kassette:/gibt/es/nicht"),
    ("frei",),
])
def test_bedienfehler(args, tmp_path):
    r = hw(*[a.replace("x.m4b", str(tmp_path)) for a in args])
    assert r.returncode == 2 and r.stdout == "" and r.stderr.strip()


def test_keine_audiodatei_ist_bedienfehler(tmp_path):
    f = tmp_path / "notiz.txt"
    f.write_text("x")
    r = hw("plan", str(f), "--audnexus", "aus")
    assert r.returncode == 2 and r.stdout == ""


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="ffprobe fehlt")
def test_kaputte_datei_exit_3_uebrige_werden_geplant(tmp_path):
    kaputt = tmp_path / "kaputt.m4b"
    kaputt.write_bytes(b"kein audio")
    gut = tmp_path / "gut"
    gut.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono", "-t", "1",
                    "-c:a", "aac", "-f", "mp4", str(gut / "a.m4b")], check=True, timeout=60)
    r = hw("plan", str(kaputt), str(gut), "--json", "--audnexus", "aus")
    assert r.returncode == 3
    zeilen = [json.loads(z) for z in r.stdout.splitlines()]
    assert [z["status"] for z in zeilen] == ["fehler", "klaerung"]
    assert "kaputt.m4b" in r.stderr


# --- Gutfälle ---------------------------------------------------------------

def test_asin_aus_tag_fragt_alle_regionen_in_rangfolge():
    a = _Audnexus()
    p = plan_buch("t", (Path("t.m4b"),), prober=_Prober(_probe("tschick")), audnexus=a)
    assert p.asin.herkunft == "tag"
    assert a.fragen == [(art, "B01HCYNGZ2", r) for r in ("de", "us", "uk") for art in ("book", "chapters")]


def test_ohne_asin_kein_audnexus():
    a = _Audnexus()
    plan_buch("t", (Path("t.m4b"),), prober=_Prober(_probe("dcc2")), audnexus=a)
    assert a.fragen == []
