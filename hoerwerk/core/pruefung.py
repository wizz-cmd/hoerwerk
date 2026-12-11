"""Prüfung der fertigen Ausgabe gegen den Bauplan (RFC-180 §3.1 Schritt 4, Akzeptanzkriterium 1).

Alle Prüfungen laufen, keine bricht früh ab, damit der Befund vollständig ist.

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
"""

from __future__ import annotations

from typing import Any, Mapping

from hoerwerk.core.analyse import parse_ffprobe
from hoerwerk.core.bauplan import Bauplan

#: Erlaubte Abweichung der Laufzeit Ausgabe gegen Summe der Quellen (Kriterium 1: ± 1 s, inklusiv).
LAUFZEIT_TOLERANZ_MS = 1000

#: Ein Befund ist ein Tupel von Kennungen; leer = bestanden.
Befund = tuple[str, ...]


def pruefe_ausgabe(b: Bauplan, probe_aus: Mapping[str, Any], stderr: str) -> Befund:
    """Prüft Laufzeit, Kapitel und Diagnose von ``ffprobe -v error``.

    Args:
        b: Der Bauplan, nach dem gebaut wurde.
        probe_aus: ffprobe-JSON der Ausgabe.
        stderr: Ausgabe von ``ffprobe -v error`` auf stderr.

    Returns:
        Kennungen ``laufzeit-abweichend``, ``kapitel-anzahl``, ``kapitel-titel``, ``ffprobe-meldung``.
    """
    aus = parse_ffprobe(probe_aus)
    befund = []
    if abs(aus.dauer_ms - b.dauer_ms) > LAUFZEIT_TOLERANZ_MS:
        befund.append("laufzeit-abweichend")
    if len(aus.kapitel) != len(b.kapitel):
        befund.append("kapitel-anzahl")
    elif [k.titel for k in aus.kapitel] != [k.titel for k in b.kapitel]:
        befund.append("kapitel-titel")
    if stderr.strip():
        befund.append("ffprobe-meldung")
    return tuple(befund)
