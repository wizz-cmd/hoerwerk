"""Audnexus live über HTTPS (``api.audnex.us``), lesend, ohne Zugangsdaten.

Klassifiziert nach ``error.code`` im Körper, nicht nach dem HTTP-Status: Der Status der
Fehlerfälle ist ungemessen (Entwurf, Antwort 8). Ein Ausfall wird nie zu „nicht verfügbar“ (I4).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Literal

from hoerwerk import __version__
from hoerwerk.core.errors import AudnexusAusfall
from hoerwerk.core.model import AudnexusAntwort

BASIS = "https://api.audnex.us"


class AudnexusHttp:
    """Audnexus-Quelle über ``urllib``.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def __init__(self, basis: str = BASIS, timeout: float = 30.0,
                 oeffne: Callable[..., Any] = urllib.request.urlopen) -> None:
        """Args:
        basis: Basis-URL ohne abschließenden Schrägstrich.
        timeout: Sekunden je Anfrage.
        oeffne: ``urlopen``-kompatibel; in Tests ersetzt, damit kein Netz nötig ist.
        """
        self.basis = basis.rstrip("/")
        self.timeout = timeout
        self.oeffne = oeffne

    def url(self, art: Literal["book", "chapters"], asin: str, region: str) -> str:
        """Baut die Anfrage-URL, z. B. ``…/books/B08G9PRS1K/chapters?region=us``."""
        pfad = f"/books/{urllib.parse.quote(asin, safe='')}" + ("/chapters" if art == "chapters" else "")
        return f"{self.basis}{pfad}?{urllib.parse.urlencode({'region': region})}"

    def hole(self, art: Literal["book", "chapters"], asin: str, region: str) -> AudnexusAntwort:
        """Holt eine Antwort.

        Raises:
            AudnexusAusfall: Netz, Timeout, 5xx, oder ein Körper, der weder Daten noch ``error.code`` trägt.
        """
        url = self.url(art, asin, region)
        anfrage = urllib.request.Request(url, headers={"User-Agent": f"hoerwerk/{__version__}",
                                                       "Accept": "application/json"})
        try:
            with self.oeffne(anfrage, timeout=self.timeout) as r:
                roh = r.read()
        except urllib.error.HTTPError as e:
            if e.code >= 500:
                raise AudnexusAusfall(f"Audnexus {url}: HTTP {e.code}") from e
            roh = e.read()
            body = _json(roh, url)
            if not _fehlercode(body):
                raise AudnexusAusfall(f"Audnexus {url}: HTTP {e.code} ohne error.code") from e
            return AudnexusAntwort(art=art, asin=asin, region=region, body=body)
        except (urllib.error.URLError, OSError) as e:
            raise AudnexusAusfall(f"Audnexus {url}: {e}") from e
        return AudnexusAntwort(art=art, asin=asin, region=region, body=_json(roh, url))


def _json(roh: bytes, url: str) -> dict[str, Any]:
    try:
        body = json.loads(roh)
    except ValueError as e:
        raise AudnexusAusfall(f"Audnexus {url}: kein JSON") from e
    if not isinstance(body, dict):
        raise AudnexusAusfall(f"Audnexus {url}: JSON ist kein Objekt")
    return body


def _fehlercode(body: dict[str, Any]) -> bool:
    fehler = body.get("error")
    return isinstance(fehler, dict) and bool(fehler.get("code"))
