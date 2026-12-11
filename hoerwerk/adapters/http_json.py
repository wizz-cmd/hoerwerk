"""Gemeinsamer JSON-über-HTTP-Aufruf der Chaptarr- und ABS-Adapter (``urllib``, keine Laufzeitabhängigkeit).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping

from hoerwerk import __version__
from hoerwerk.core.errors import Laufzeitfehler


class DienstAusfall(Laufzeitfehler):
    """Chaptarr oder ABS nicht erreichbar, Status ≥ 400 oder kein JSON; der Auftrag wird später wiederholt."""


def rufe(oeffne: Callable[..., Any], methode: str, url: str, kopf: Mapping[str, str], koerper: Any = None,
         timeout: float = 30.0, erwarte_json: bool = True) -> Any:
    """Schickt eine Anfrage und liest die Antwort als JSON (leerer Körper: ``None``).

    Die Meldung eines Fehlers nennt Methode, URL und Status, nie die Kopfzeilen: Darin steht der Schlüssel.

    Args:
        oeffne: ``urlopen``-kompatibel; Tests ersetzen es.
        methode: ``GET``, ``POST``, ``PUT``.
        url: Volle URL.
        kopf: Kopfzeilen (Auth).
        koerper: JSON-fähiger Körper oder ``None``.
        timeout: Sekunden.
        erwarte_json: ``False`` für Endpunkte, die nur einen Status senden (ABS-Scan antwortet ``OK``).

    Returns:
        Das JSON der Antwort oder ``None``.

    Raises:
        DienstAusfall: Netz, Timeout, Status ≥ 400, unlesbares JSON.
    """
    daten = None if koerper is None else json.dumps(koerper).encode("utf-8")
    k = {"User-Agent": f"hoerwerk/{__version__}", "Accept": "application/json", **kopf}
    if daten is not None:
        k["Content-Type"] = "application/json"
    anfrage = urllib.request.Request(url, data=daten, method=methode, headers=k)
    try:
        with oeffne(anfrage, timeout=timeout) as r:
            roh = r.read()
    except urllib.error.HTTPError as e:
        raise DienstAusfall(f"{methode} {url}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise DienstAusfall(f"{methode} {url}: {e}") from None
    if not roh.strip() or not erwarte_json:
        return None
    try:
        return json.loads(roh)
    except ValueError:
        raise DienstAusfall(f"{methode} {url}: kein JSON") from None
