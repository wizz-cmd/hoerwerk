"""Audiobookshelf-API: Bibliothek neu einlesen lassen.

``GET /api/libraries`` liefert die Bibliotheken mit ihren Ordnern, ``POST /api/libraries/{id}/scan`` startet den
Scan (Bearer-Token, Tresor ``Audiobookshelf API Key``). Die Bibliothek wird über ihren Ordner in ABS' Sicht
gefunden, nicht über den Namen: Den Namen ändert man in der Oberfläche, den Ordner nicht.

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

from hoerwerk.adapters.http_json import DienstAusfall, rufe

#: hoerwerks Bibliotheksname → Ordner in ABS' Sicht (Dossier audiobookshelf: ``/audiobooks``, ``/hoerbuecher``).
ORDNER_STANDARD: Mapping[str, str] = {"audiobook": "/audiobooks", "hoerbuecher": "/hoerbuecher"}


class AbsApi:
    """ABS als ``Bibliotheksscan``.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1

    Args:
        basis: Basis-URL, etwa ``http://ts-audiobookshelf:80``.
        token: ABS API Key (aus der Umgebung).
        ordner: hoerwerks Bibliotheksname → Ordner in ABS.
        timeout: Sekunden je Anfrage.
        oeffne: ``urlopen``-kompatibel; Tests ersetzen es.
    """

    def __init__(self, basis: str, token: str, *, ordner: Mapping[str, str] = ORDNER_STANDARD,
                 timeout: float = 30.0, oeffne: Callable[..., Any] = urllib.request.urlopen) -> None:
        self.basis = basis.rstrip("/")
        self._kopf = {"Authorization": f"Bearer {token}"}
        self.ordner = dict(ordner)
        self.timeout = timeout
        self.oeffne = oeffne

    def bibliothek_id(self, bibliothek: str) -> str:
        """Sucht die ABS-Bibliothek, deren Ordner zu ``bibliothek`` passt.

        Raises:
            DienstAusfall: ABS nicht erreichbar, oder keine bzw. mehr als eine Bibliothek mit diesem Ordner.
        """
        ordner = self.ordner.get(bibliothek)
        if ordner is None:
            raise DienstAusfall(f"ABS: keine Ordnerzuordnung für {bibliothek}")
        d = rufe(self.oeffne, "GET", f"{self.basis}/api/libraries", self._kopf, timeout=self.timeout)
        libs = d.get("libraries") if isinstance(d, dict) else d
        treffer = [lib.get("id") for lib in libs or [] if isinstance(lib, dict) and any(
            isinstance(f, dict) and str(f.get("fullPath", "")).rstrip("/") == ordner.rstrip("/")
            for f in lib.get("folders") or [])]
        if len(treffer) != 1 or not isinstance(treffer[0], str):
            raise DienstAusfall(f"ABS: {len(treffer)} Bibliotheken mit Ordner {ordner}")
        return treffer[0]

    def scanne(self, bibliothek: str) -> None:
        """Startet den Scan; ABS arbeitet ihn selbst ab, der Aufruf wartet nicht auf das Ende.

        Raises:
            DienstAusfall: ABS nicht erreichbar oder Bibliothek nicht eindeutig.
        """
        lib = urllib.parse.quote(self.bibliothek_id(bibliothek), safe="")
        rufe(self.oeffne, "POST", f"{self.basis}/api/libraries/{lib}/scan", self._kopf, timeout=self.timeout,
             erwarte_json=False)
