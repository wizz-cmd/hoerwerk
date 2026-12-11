"""Idempotenz-Schlüssel eines Baus (ADR-002).

Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5
"""

from __future__ import annotations

import hashlib
import json

from hoerwerk.core.bauplan import Bauplan, bauplan_dict


def bau_schluessel(b: Bauplan, quell_pruefsummen: tuple[str, ...], version: str) -> str:
    """SHA-256 über Bauplan, Quellinhalt und Programmversion.

    Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5

    Nicht über Name oder mtime: Eine Kopie (Handablage, Syncthing) ändert die mtime, nicht den Inhalt.

    Args:
        b: Der Bauplan.
        quell_pruefsummen: SHA-256 je Quelldatei, in der Reihenfolge von ``b.quellen``.
        version: Programmversion von hoerwerk.

    Returns:
        64 Hexziffern.

    Raises:
        ValueError: Zahl der Prüfsummen passt nicht zu den Quellen.
    """
    if len(quell_pruefsummen) != len(b.quellen):
        raise ValueError("bau_schluessel: je Quelle genau eine Prüfsumme")
    kanonisch = json.dumps(
        {"schema": 1, "version": version, "quellen": list(quell_pruefsummen), "bauplan": bauplan_dict(b)},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(kanonisch.encode("utf-8")).hexdigest()
