"""Chaptarr-API: Buchdaten lesen, Buch auf „nicht überwacht“ setzen (OD-1 = A).

Endpunkte aus dem Chaptarr-Quellcode (``docs/internal/research/README.md``, Fakten für Phase 3):
``GET /api/v1/book/{id}``, ``PUT /api/v1/book/monitor`` mit ``{"bookIds": [id], "monitored": false}``.
Auth per Kopfzeile ``X-Api-Key`` wie bei allen *arr-Diensten.

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import urllib.request
from typing import Any, Callable, Mapping

from hoerwerk.adapters.http_json import DienstAusfall, rufe


class ChaptarrApi:
    """Chaptarr als ``BuchQuelle`` und ``Rueckmeldung``.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1

    Args:
        basis: Basis-URL, etwa ``http://chaptarr:8789``.
        api_schluessel: Chaptarr API Key (aus der Umgebung, nie aus einer Datei im Repo).
        timeout: Sekunden je Anfrage.
        oeffne: ``urlopen``-kompatibel; Tests ersetzen es.
    """

    def __init__(self, basis: str, api_schluessel: str, *, timeout: float = 30.0,
                 oeffne: Callable[..., Any] = urllib.request.urlopen) -> None:
        self.basis = basis.rstrip("/")
        self._kopf = {"X-Api-Key": api_schluessel}
        self.timeout = timeout
        self.oeffne = oeffne

    def hole_buch(self, buch_id: int) -> Mapping[str, Any]:
        """Liefert die Buchdaten.

        Raises:
            DienstAusfall: Chaptarr nicht erreichbar oder Antwort kein Objekt.
        """
        d = rufe(self.oeffne, "GET", f"{self.basis}/api/v1/book/{int(buch_id)}", self._kopf, timeout=self.timeout)
        if not isinstance(d, dict):
            raise DienstAusfall(f"Chaptarr Buch {buch_id}: Antwort ist kein Objekt")
        return d

    def nicht_ueberwachen(self, buch_id: int) -> None:
        """Setzt das Buch auf „nicht überwacht“; wiederholbar (zweimal ``false`` ist ``false``).

        Raises:
            DienstAusfall: Chaptarr nicht erreichbar oder Status ≥ 400.
        """
        rufe(self.oeffne, "PUT", f"{self.basis}/api/v1/book/monitor", self._kopf,
             {"bookIds": [int(buch_id)], "monitored": False}, timeout=self.timeout, erwarte_json=False)
