"""Kommandozeile des Dienstes: ``faelle``, ``antwort``, ``neu`` (RFC-180 Phase 3). Fehlerfälle zuerst."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hoerwerk.adapters.klaerung import KlaerungsOrdner

PAKET = Path(__file__).resolve().parents[1]
FALL = "abcdef012345"


@pytest.fixture
def umgebung(tmp_path):
    for b in ("audiobook", "hoerbuecher"):
        (tmp_path / "bib" / b).mkdir(parents=True)
    env = dict(os.environ, PYTHONPATH=str(PAKET), HOERWERK_ZUSTAND=str(tmp_path / "zustand"),
               HOERWERK_BIB_AUDIOBOOK=str(tmp_path / "bib" / "audiobook"),
               HOERWERK_BIB_HOERBUECHER=str(tmp_path / "bib" / "hoerbuecher"),
               HOERWERK_KLAERUNG=str(tmp_path / "klaerung"), HOERWERK_TEXTFILE=str(tmp_path / "tf" / "hoerwerk.prom"))
    for k in ("CHAPTARR_API_KEY", "ABS_API_KEY"):
        env.pop(k, None)
    return tmp_path, env


def _fall(tmp: Path, override: str | None = "titel:A/T") -> None:
    KlaerungsOrdner(tmp / "klaerung").lege_an({
        "fall": FALL, "buch_id": 3, "titel": "T", "art": "klaerung", "gruende": ["sprache-unbekannt"],
        "override_schluessel": override,
        "auftrag": {"schluessel": FALL, "buch_id": 3, "titel": "T", "dateien": ["/q/T.m4b"]},
    }, ("/q/T.m4b",))


def hw(env, *args):
    return subprocess.run([sys.executable, "-m", "hoerwerk", *args], capture_output=True, text=True, env=env,
                          timeout=60)


def test_antwort_unbekannter_fall_exit_2(umgebung):
    _, env = umgebung
    r = hw(env, "antwort", "000000000000", "german")
    assert r.returncode == 2 and "000000000000" in r.stderr


def test_antwort_falsche_sprache_exit_2(umgebung):
    tmp, env = umgebung
    _fall(tmp)
    assert hw(env, "antwort", FALL, "klingonisch").returncode == 2
    assert not (tmp / "zustand" / "overrides.json").exists()


def test_antwort_ohne_override_schluessel_exit_2(umgebung):
    tmp, env = umgebung
    _fall(tmp, override=None)
    r = hw(env, "antwort", FALL, "german")
    assert r.returncode == 2 and "neu" in r.stderr


def test_neu_unbekannter_fall_exit_2(umgebung):
    _, env = umgebung
    assert hw(env, "neu", "zzz").returncode == 2


def test_faelle_leer(umgebung):
    _, env = umgebung
    r = hw(env, "faelle", "--json")
    assert r.returncode == 0 and r.stdout == ""


def test_faelle_antwort_neu(umgebung):
    tmp, env = umgebung
    _fall(tmp)
    r = hw(env, "faelle")
    assert r.returncode == 0 and FALL in r.stdout and "sprache-unbekannt" in r.stdout
    zeile = json.loads(hw(env, "faelle", "--json").stdout)
    assert zeile["fall"] == FALL and zeile["override_schluessel"] == "titel:A/T"
    r = hw(env, "antwort", FALL, "german")
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp / "zustand" / "overrides.json").read_text()) == {"titel:A/T": "german"}
    assert (tmp / "zustand" / "spool" / f"{FALL}.json").is_file()
    assert hw(env, "neu", FALL).returncode == 0
