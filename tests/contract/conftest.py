"""Gemeinsame Hilfen der Vertragstests (RFC-180 Phase 1, von Jasnah, schreibgeschützt für den Bau).

Die Fixtures unter ``fixtures/`` sind echte Messungen vom 25.11.2026 (pro): rohe
ffprobe-Ausgaben und Audnexus-Antworten. Synthetische Fälle werden hier aus ihnen
abgeleitet, nicht frei erfunden.
"""

from __future__ import annotations

import copy
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest

from hoerwerk.core.model import AudnexusAntwort, PlanEingabe
from hoerwerk.core.plan import plan
from hoerwerk.core.serialisierung import plan_json

FIXTURES = Path(__file__).parent / "fixtures"
KASSETTEN = FIXTURES / "kassetten"


def ffprobe(name: str) -> dict[str, Any]:
    """Lädt eine rohe ffprobe-Ausgabe aus ``fixtures/ffprobe/<name>.json``."""
    return json.loads((FIXTURES / "ffprobe" / f"{name}.json").read_text())


def audnexus(art: str, asin: str, region: str) -> AudnexusAntwort:
    """Lädt eine aufgezeichnete Audnexus-Antwort aus der Kassette."""
    body = json.loads((KASSETTEN / region / asin / f"{art}.json").read_text())
    return AudnexusAntwort(art=art, asin=asin, region=region, body=body)


def chaptarr_1361() -> dict[str, Any]:
    """Chaptarr-Buchdaten DCC2 (Buch 1361), gemessen 25.11."""
    return json.loads((FIXTURES / "chaptarr-book-1361.json").read_text())


def ms(sekunden: str) -> int:
    """Rechnet eine ffprobe-Sekundenangabe in ganze Millisekunden (Vertrag: ROUND_HALF_UP)."""
    return int((Decimal(sekunden) * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def mit_dauer(probe: dict[str, Any], dauer_ms: int) -> dict[str, Any]:
    """Kopie einer ffprobe-Ausgabe mit neuer Gesamtdauer (Kapitel bleiben)."""
    neu = copy.deepcopy(probe)
    neu["format"]["duration"] = f"{Decimal(dauer_ms) / 1000:.6f}"
    return neu


def mit_tags(probe: dict[str, Any], **tags: str | None) -> dict[str, Any]:
    """Kopie einer ffprobe-Ausgabe mit gesetzten/entfernten Format-Tags (``None`` entfernt)."""
    neu = copy.deepcopy(probe)
    t = neu["format"].setdefault("tags", {})
    for k, v in tags.items():
        for vorhanden in [x for x in t if x.lower() == k.lower()]:
            del t[vorhanden]
        if v is not None:
            t[k] = v
    return neu


def ohne_kapitel(probe: dict[str, Any], behalte: int = 0) -> dict[str, Any]:
    """Kopie einer ffprobe-Ausgabe mit nur den ersten ``behalte`` Kapiteln."""
    neu = copy.deepcopy(probe)
    neu["chapters"] = neu.get("chapters", [])[:behalte]
    return neu


def als_datei(probe: dict[str, Any], dateiname: str, track: str | None = None) -> dict[str, Any]:
    """Kopie einer ffprobe-Ausgabe unter anderem Dateinamen (und optional anderem ``track``)."""
    neu = copy.deepcopy(probe)
    neu["format"]["filename"] = dateiname
    if track is not None:
        neu["format"].setdefault("tags", {})["track"] = track
    return neu


def planen(**kw: Any) -> dict[str, Any]:
    """Plant und gibt die JSON-Form als ``dict`` zurück (prüft nebenbei die Byte-Form)."""
    kw.setdefault("quelle_name", "test")
    roh = plan_json(plan(PlanEingabe(**kw)))
    assert isinstance(roh, bytes)
    assert roh.endswith(b"\n") and roh.count(b"\n") == 1, "genau eine Zeile mit abschließendem \\n"
    return json.loads(roh)


PHM_MS = 58244201  # runtimeLengthMs der Kapitel-Antwort B08G9PRS1K/us


def phm_probe() -> dict[str, Any]:
    """Tschick-Datei mit der Laufzeit von Project Hail Mary: bestätigt die PHM-Ausgabe (Nachtrag 25.11.)."""
    return mit_dauer(ffprobe("tschick"), PHM_MS)


@pytest.fixture
def phm_audnexus() -> tuple[AudnexusAntwort, ...]:
    """Project Hail Mary, us: Buch (english) und 33 Kapitel, runtimeLengthMs 58244201."""
    return (audnexus("book", "B08G9PRS1K", "us"), audnexus("chapters", "B08G9PRS1K", "us"))
