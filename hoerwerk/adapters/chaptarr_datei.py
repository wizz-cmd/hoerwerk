"""Chaptarr-Buchdaten aus einer JSON-Datei (Form von ``/api/v1/book/{id}``); kein API-Zugriff in Phase 1."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hoerwerk.core.errors import Bedienfehler


def lade_chaptarr_buch(pfad: Path) -> dict[str, Any]:
    """Liest Buchdaten, wie Chaptarr sie liefert.

    Args:
        pfad: JSON-Datei, z. B. ``chaptarr-book-1361.json``.

    Returns:
        Das JSON-Objekt.

    Raises:
        Bedienfehler: Datei fehlt, ist kein JSON oder kein Objekt (Exit 2, vor der Planung).
    """
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Bedienfehler(f"--chaptarr-buch {pfad}: {e}") from e
    if not isinstance(daten, dict):
        raise Bedienfehler(f"--chaptarr-buch {pfad}: kein JSON-Objekt")
    return daten
