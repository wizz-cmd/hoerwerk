"""Byte-stabile JSON-Form des Plans (RFC-180 Phase 1, Vertrag: Stub).

Format ``schema: 1`` (Vertrag, geprüft in ``tests/contract``)::

    {
      "schema": 1,
      "status": "geplant" | "klaerung" | "fehler",
      "quelle": {"name": str, "dateien": [{"name": str, "dauer_ms": int, "codec": str}]},
      "asin": {"wert": str | null, "herkunft": "override" | "chaptarr" | "tag" | "keine"},
      "kapitel": {"quelle": "audible" | "eingebettet" | "je_datei" | "keine",
                  "begruendung": str,
                  "liste": [{"titel": str, "start_ms": int, "ende_ms": int}]},
      "sprache": {"wert": "german" | "english" | "andere" | "unbekannt",
                  "quelle": "override" | "audible" | "tag" | "chaptarr" | "ton" | "keine",
                  "roh": str | null,
                  "ton": {"fehler": str | null, "grund": str,          (nur, wenn Regel 4 hineingehört hat;
                          "stichproben": [{"datei": str, "versatz_ms": int, RFC-180 Phase 4, additiv)
                                           "sprache": str | null, "p_ppm": int | null}]}},
      "ziel": {"bibliothek": "hoerbuecher" | "audiobook" | "klaerung", "relativ": str | null},
      "klaerung": [str],
      "hinweise": [str]
    }

Regeln der Form: ``sort_keys``, ``ensure_ascii=False``, Trenner ``(",", ":")``,
genau ein abschließender Zeilenumbruch, Laufzeiten als ganze Millisekunden,
keine Zeitstempel.
"""

from __future__ import annotations

import json
from typing import Any

from hoerwerk.core.plan import Plan
from hoerwerk.core.ton import entscheide_ton


def plan_json(plan: Any) -> bytes:
    """Serialisiert einen Plan byte-stabil (UTF-8, eine Zeile, ``\\n`` am Ende).

    Args:
        plan: Rückgabe von :func:`hoerwerk.core.plan.plan`.

    Returns:
        UTF-8-Bytes eines JSON-Objekts nach ``schema: 1``.
    """
    return (json.dumps(plan_dict(plan), sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )


def plan_dict(plan: Plan) -> dict[str, Any]:
    """Die JSON-Form ``schema: 1`` als ``dict`` (siehe Modul-Docstring).

    Args:
        plan: Ein Plan.

    Returns:
        Nur JSON-Grundtypen; Listen in Planreihenfolge.
    """
    return {
        "schema": 1,
        "status": plan.status,
        "quelle": {
            "name": plan.quelle_name,
            "dateien": [{"name": d.name, "dauer_ms": d.dauer_ms, "codec": d.codec} for d in plan.dateien],
        },
        "asin": {"wert": plan.asin.wert, "herkunft": plan.asin.herkunft},
        "kapitel": {
            "quelle": plan.kapitel.quelle,
            "begruendung": plan.kapitel.begruendung,
            "liste": [{"titel": k.titel, "start_ms": k.start_ms, "ende_ms": k.ende_ms} for k in plan.kapitel.liste],
        },
        "sprache": _sprache_dict(plan),
        "ziel": {"bibliothek": plan.bibliothek, "relativ": plan.relativ},
        "klaerung": list(plan.klaerung),
        "hinweise": list(plan.hinweise),
    }


def _sprache_dict(plan: Plan) -> dict[str, Any]:
    """``sprache``; ``ton`` nur, wenn ein Befund vorliegt, damit Pläne ohne Regel 4 byte-gleich bleiben."""
    s = plan.sprache
    d: dict[str, Any] = {"wert": s.wert, "quelle": s.quelle, "roh": s.roh}
    if s.ton is not None:
        d["ton"] = {
            "fehler": s.ton.fehler,
            "grund": entscheide_ton(s.ton)[1],
            "stichproben": [{"datei": p.datei, "versatz_ms": p.versatz_ms, "sprache": p.sprache, "p_ppm": p.p_ppm}
                            for p in s.ton.stichproben],
        }
    return d
