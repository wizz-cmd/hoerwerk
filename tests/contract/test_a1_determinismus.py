"""A1 Determinismus, I1 Kern ohne I/O, I5 kein Modell (RFC-180 Phase 1, Vertrag)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from conftest import audnexus, ffprobe, planen
from hoerwerk.core.model import PlanEingabe
from hoerwerk.core.plan import plan
from hoerwerk.core.serialisierung import plan_json

KERN = Path(__file__).resolve().parents[2] / "hoerwerk" / "core"

VERBOTEN = {
    # Netz, Prozesse, Dateisystem, Uhr, Zufall, Umgebung (I1/A1)
    "socket", "ssl", "urllib", "http", "requests", "httpx", "subprocess", "shutil",
    "os", "pathlib", "glob", "io", "time", "datetime", "random", "uuid", "tempfile",
    # Modelle (I5)
    "anthropic", "openai", "mistralai", "litellm", "ollama",
}


def _eingabe() -> PlanEingabe:
    return PlanEingabe(
        quelle_name="Tschick.m4b",
        ffprobe=(ffprobe("tschick"),),
        audnexus=(audnexus("chapters", "B01HCY04HK", "de"), audnexus("book", "B01HCY04HK", "de")),
        asin_override="B01HCY04HK",
    )


def test_gleiche_eingabe_gleiche_bytes():
    a = plan_json(plan(_eingabe()))
    b = plan_json(plan(_eingabe()))
    assert a == b


def test_schluesselreihenfolge_der_eingabe_aendert_nichts():
    probe = ffprobe("tschick")
    umgedreht = json.loads(json.dumps(probe), object_pairs_hook=lambda p: dict(reversed(p)))
    a = plan_json(plan(PlanEingabe(quelle_name="x", ffprobe=(probe,))))
    b = plan_json(plan(PlanEingabe(quelle_name="x", ffprobe=(umgedreht,))))
    assert a == b


def test_dateireihenfolge_der_eingabe_aendert_nichts():
    from conftest import als_datei

    f = ffprobe("follett_1")
    dateien = [als_datei(f, f"Buch ({i} of 3).mp3", track=str(i)) for i in (1, 2, 3)]
    a = plan_json(plan(PlanEingabe(quelle_name="x", ffprobe=tuple(dateien))))
    b = plan_json(plan(PlanEingabe(quelle_name="x", ffprobe=tuple(reversed(dateien)))))
    assert a == b


def test_form_der_bytes():
    roh = plan_json(plan(_eingabe()))
    text = roh.decode("utf-8")
    assert text.endswith("\n") and text.count("\n") == 1
    d = json.loads(text)
    # sort_keys + kompakte Trenner: erneutes Serialisieren ergibt dieselben Bytes
    assert json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n" == text
    assert d["schema"] == 1


def test_laufzeiten_sind_ganzzahlige_millisekunden():
    d = planen(quelle_name="t", ffprobe=(ffprobe("tschick"),))
    for datei in d["quelle"]["dateien"]:
        assert isinstance(datei["dauer_ms"], int)
    assert d["quelle"]["dateien"][0]["dauer_ms"] == 17819045
    for k in d["kapitel"]["liste"]:
        assert isinstance(k["start_ms"], int) and isinstance(k["ende_ms"], int)


def test_kern_importiert_kein_io_kein_netz_kein_modell():
    """I1/I5: AST-Prüfung aller Module unter hoerwerk/core/."""
    funde = []
    for datei in sorted(KERN.rglob("*.py")):
        baum = ast.parse(datei.read_text(), filename=str(datei))
        for knoten in ast.walk(baum):
            if isinstance(knoten, ast.Import):
                namen = [a.name for a in knoten.names]
            elif isinstance(knoten, ast.ImportFrom) and knoten.module and knoten.level == 0:
                namen = [knoten.module]
            else:
                continue
            for n in namen:
                if n.split(".")[0] in VERBOTEN:
                    funde.append(f"{datei.name}: {n}")
        for knoten in ast.walk(baum):
            if isinstance(knoten, ast.Call) and isinstance(knoten.func, ast.Name) and knoten.func.id == "open":
                funde.append(f"{datei.name}: open()")
    assert funde == []
