"""Spracherkennung am Ton, der reine Teil (RFC-180 Phase 4, Vertrag: Stub).

Gemessen 26.11. an 337 Büchern (RFC-180, Phase 4, Ergebnis Schritt 1): zwei Stichproben zu je 30 s bei ⅓ und ⅔ der
Gesamtlaufzeit, eine Sprache gilt nur bei Einigkeit beider und ``p`` ≥ 0,8 in beiden — 0 Fehlentscheidungen.

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
Pattern: Guardrails — docs/practices/llm-architecture.md#6-pattern-katalog-referenz — ARCHITECTURE.md#m9
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping

from hoerwerk.core.analyse import _reihenfolge, parse_ffprobe, strom
from hoerwerk.core.model import ProbenStelle, TonBefund

#: Ergebniszeile von ``whisper-cli -dl`` (gemessen: ``whisper_full_with_state: auto-detected language: en (p = 0.978797)``).
_ERKENNUNG = re.compile(r"auto-detected language:\s*(?P<code>[A-Za-z-]+)\s*\(p\s*=\s*(?P<p>[0-9.]+)\)")

#: Schwelle in ganzen Millionstel (0,8). Konstante im Kern, nie aus der Umgebung (A1).
TON_SCHWELLE_PPM = 800_000

#: Frist für beide Stichproben eines Buchs zusammen (Kriterium 4).
TON_FRIST_S = 60

#: Länge einer Stichprobe.
STICHPROBE_MS = 30_000


def stichproben_stellen(ffprobe: tuple[Mapping[str, Any], ...]) -> tuple[ProbenStelle, ...]:
    """Die zwei Stellen eines Buchs: bei ⅓ und ⅔ der Summe der Laufzeiten.

    Dateien in derselben Reihenfolge wie :func:`hoerwerk.core.analyse.analysiere`, Laufzeiten in ganzen Millisekunden
    wie dort. Ziel ``k`` (k = 1, 2) ist ``gesamt_ms * k // 3``; die Datei ist die, in deren Spanne das Ziel fällt
    (Spanne halboffen ``[start, ende)``, das letzte Ende gehört zur letzten Datei), der Versatz
    ``max(0, min(ziel − start, dauer − STICHPROBE_MS))``.

    Args:
        ffprobe: Wie ``PlanEingabe.ffprobe``.

    Returns:
        Zwei Stellen; leer, wenn die Gesamtlaufzeit 0 ist.
    """
    # Dieselbe Ordnung wie ``analysiere``, aber mit der Probe daneben: ``ProbenStelle`` braucht den vollen Pfad.
    geordnet = sorted(((parse_ffprobe(p), p) for p in ffprobe), key=lambda dp: _reihenfolge(dp[0]))
    gesamt_ms = sum(d.dauer_ms for d, _ in geordnet)
    if gesamt_ms <= 0:
        return ()
    stellen = []
    for k in (1, 2):
        ziel = gesamt_ms * k // 3
        start = 0
        for i, (d, probe) in enumerate(geordnet):
            ende = start + d.dauer_ms
            if start <= ziel < ende or (i == len(geordnet) - 1 and ziel == ende):
                versatz = max(0, min(ziel - start, d.dauer_ms - STICHPROBE_MS))
                stellen.append(ProbenStelle(pfad=strom(probe).pfad, datei=d.name, versatz_ms=versatz))
                break
            start = ende
    return tuple(stellen)


def parse_erkennung(text: str) -> tuple[str | None, int | None]:
    """Liest ``auto-detected language: <code> (p = <zahl>)`` aus der Ausgabe von ``whisper-cli -dl``.

    ``p`` wird exakt in ganze Millionstel umgerechnet (Dezimalarithmetik, kaufmännisch gerundet auf 6 Stellen):
    ``0.978797`` → ``978797``, ``1.000000`` → ``1000000``. Bei mehreren Zeilen gilt die letzte.

    Args:
        text: stdout und stderr zusammen.

    Returns:
        ``(code, p_ppm)``; ``(None, None)``, wenn die Zeile fehlt.
    """
    treffer = list(_ERKENNUNG.finditer(text))
    if not treffer:
        return None, None
    m = treffer[-1]
    try:
        ppm = (Decimal(m.group("p")) * 1_000_000).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None, None
    return m.group("code"), int(ppm)


def entscheide_ton(befund: TonBefund) -> tuple[str | None, str]:
    """Entscheidet über den Befund; erste zutreffende Zeile gilt.

    - ``befund.fehler`` gesetzt → ``(None, "fehler")``
    - nicht genau zwei Stichproben, oder eine ohne ``sprache``/``p_ppm`` → ``(None, "kein-ergebnis")``
    - verschiedene Sprachcodes (ohne Groß-/Kleinschreibung) → ``(None, "uneinig")``
    - ein ``p_ppm`` < ``TON_SCHWELLE_PPM`` → ``(None, "unter-schwelle")``
    - sonst → ``(code, "einig")`` mit dem Code der ersten Stichprobe, klein geschrieben

    Returns:
        ``(Whisper-Code oder None, Grund)``.
    """
    if befund.fehler is not None:
        return None, "fehler"
    proben = befund.stichproben
    if len(proben) != 2 or any(s.sprache is None or s.p_ppm is None for s in proben):
        return None, "kein-ergebnis"
    a, b = proben
    if a.sprache.casefold() != b.sprache.casefold():
        return None, "uneinig"
    if a.p_ppm < TON_SCHWELLE_PPM or b.p_ppm < TON_SCHWELLE_PPM:
        return None, "unter-schwelle"
    return a.sprache.lower(), "einig"


def argumente_whisper(modell: str, wav: str) -> tuple[str, ...]:
    """Argumente für ``whisper-cli`` ohne Programmnamen, wie gemessen; **ohne** ``-np`` (unterdrückt die Ergebniszeile).

    Returns:
        ``("-m", modell, "-l", "auto", "-dl", "-t", "4", "-f", wav)``.
    """
    return ("-m", modell, "-l", "auto", "-dl", "-t", "4", "-f", wav)
