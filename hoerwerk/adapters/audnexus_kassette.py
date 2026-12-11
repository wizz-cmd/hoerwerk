"""Audnexus aus aufgezeichneten Antworten: ``DIR/<region>/<asin>/{book,chapters}.json``.

Strikt: Eine fehlende Kassette ist ein Ausfall, nie „nicht verfügbar“ (I4). Aufgezeichnet
wird hier nicht; das würde schreiben (Entwurf, verworfene Alternativen).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from hoerwerk.core.errors import AudnexusAusfall
from hoerwerk.core.model import AudnexusAntwort


class AudnexusKassette:
    """Spielt Audnexus-Antworten aus einem Verzeichnis ab.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def __init__(self, wurzel: Path) -> None:
        """Args:
        wurzel: Kassettenverzeichnis.
        """
        self.wurzel = wurzel

    def hole(self, art: Literal["book", "chapters"], asin: str, region: str) -> AudnexusAntwort:
        """Liest eine aufgezeichnete Antwort.

        Raises:
            AudnexusAusfall: Datei fehlt, ist unlesbar oder kein JSON-Objekt.
        """
        datei = self.wurzel / region / asin / f"{art}.json"
        try:
            body = json.loads(datei.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise AudnexusAusfall(f"Kassette {datei}: {e}") from e
        if not isinstance(body, dict):
            raise AudnexusAusfall(f"Kassette {datei}: JSON ist kein Objekt")
        return AudnexusAntwort(art=art, asin=asin, region=region, body=body)
