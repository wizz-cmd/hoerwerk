"""Sprache nach RFC-180 §3.3, mit Override als Regel 0 (Entwurf, Antwort 1): erste passende Regel gewinnt.

Rangfolge: ``override`` → ``audible`` → ``tag`` → ``chaptarr`` → ``ton`` (Phase 4) → ``keine``. Ein vorhandener,
nicht abgebildeter Wert (``polish``) entscheidet sofort auf ``andere``; leer, ``und`` und
``unknown`` fallen zur nächsten Regel durch.

Pattern: Chain of Responsibility — https://refactoring.guru/design-patterns/chain-of-responsibility — ARCHITECTURE.md#m4
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Callable

from hoerwerk.core.model import TonBefund
from hoerwerk.core.ton import entscheide_ton

#: Normalisierungstabelle; geprüft wird der ganze Wert und das Primär-Subtag (``de-DE`` → ``de``).
SPRACHEN: dict[str, frozenset[str]] = {
    "german": frozenset({"german", "deutsch", "de", "deu", "ger"}),
    "english": frozenset({"english", "englisch", "en", "eng"}),
}
UNBESTIMMT = frozenset({"", "und", "unknown"})

#: Sprache → Bibliothek (§3.3); alles andere → Klärung.
BIBLIOTHEK = {"german": "hoerbuecher", "english": "audiobook"}


@dataclass(frozen=True)
class SprachKontext:
    """Rohwerte je Quelle; ``None`` = Quelle liefert nichts."""

    override: str | None
    audible: str | None
    tag: str | None
    chaptarr: str | None
    ton: TonBefund | None = None


@dataclass(frozen=True)
class SprachWahl:
    """Ergebnis: ``wert`` normalisiert, ``quelle`` = greifende Regel, ``roh`` = Wert vor der Normalisierung.

    ``ton`` trägt den Ton-Befund, sobald einer vorlag — auch bei Enthaltung, damit der Klärungsfall den Grund zeigt.
    """

    wert: str
    quelle: str
    roh: str | None
    ton: TonBefund | None = None


SprachRegel = Callable[[SprachKontext], SprachWahl | None]


def normalisiere(roh: str) -> str | None:
    """Bildet eine Sprachangabe auf ``german``, ``english`` oder ``andere`` ab.

    Args:
        roh: z. B. ``"German"``, ``"de-DE"``, ``"Englisch"``.

    Returns:
        Den normalisierten Wert, oder ``None`` für unbestimmte Angaben (fällt durch).
    """
    s = roh.strip().casefold()
    if s in UNBESTIMMT:
        return None
    primaer = re.split(r"[-_]", s, maxsplit=1)[0]
    for wert, namen in SPRACHEN.items():
        if s in namen or primaer in namen:
            return wert
    return "andere"


def _regel(quelle: str, roh: str | None) -> SprachWahl | None:
    if not isinstance(roh, str):
        return None
    wert = normalisiere(roh)
    return None if wert is None else SprachWahl(wert=wert, quelle=quelle, roh=roh)


def regel_override(k: SprachKontext) -> SprachWahl | None:
    """Regel 0: Chris' Entscheidung aus der Override-Datei."""
    return _regel("override", k.override)


def regel_audible(k: SprachKontext) -> SprachWahl | None:
    """Regel 1: Audnexus-Buchfeld ``language`` der ersten Region mit Buchdaten."""
    return _regel("audible", k.audible)


def regel_tag(k: SprachKontext) -> SprachWahl | None:
    """Regel 2: Format-Tag ``language`` (Groß-/Kleinschreibung egal, Tress trägt ``LANGUAGE``)."""
    return _regel("tag", k.tag)


def regel_chaptarr(k: SprachKontext) -> SprachWahl | None:
    """Regel 3: Feld ``language`` der Chaptarr-Buchdaten."""
    return _regel("chaptarr", k.chaptarr)


def regel_ton(k: SprachKontext) -> SprachWahl | None:
    """Regel 4 (RFC-180 Phase 4): Sprache am Ton, nur über :func:`hoerwerk.core.ton.entscheide_ton`.

    Greift, wenn ``k.ton`` gesetzt ist und ``entscheide_ton`` einen Code liefert: ``SprachWahl(wert=normalisiere(code),
    quelle="ton", roh=code, ton=k.ton)`` (``en`` → ``english``, ``de`` → ``german``, sonst ``andere``). Sonst ``None``.
    Sie ist das letzte Glied von ``SPRACH_REGELN``; ``waehle_sprache`` gibt bei Enthaltung
    ``SprachWahl("unbekannt", "keine", None, ton=k.ton)`` zurück.
    """
    if k.ton is None:
        return None
    code, _ = entscheide_ton(k.ton)
    if code is None:
        return None
    wahl = _regel("ton", code)
    return dataclasses.replace(wahl, ton=k.ton) if wahl is not None else None


#: Die Kaskade in Rangfolge; eine neue Regel wird eingefügt, keine bestehende geändert.
SPRACH_REGELN: tuple[SprachRegel, ...] = (regel_override, regel_audible, regel_tag, regel_chaptarr, regel_ton)


def waehle_sprache(k: SprachKontext) -> SprachWahl:
    """Wendet die Sprachregeln der Reihe nach an.

    Pattern: Chain of Responsibility — https://refactoring.guru/design-patterns/chain-of-responsibility — ARCHITECTURE.md#m4

    Args:
        k: Rohwerte je Quelle.

    Returns:
        Die Wahl der ersten greifenden Regel, sonst ``unbekannt`` aus Quelle ``keine`` (Klärung), mit dem Ton-Befund, falls einer vorlag.
    """
    for regel in SPRACH_REGELN:
        wahl = regel(k)
        if wahl is not None:
            return wahl
    return SprachWahl(wert="unbekannt", quelle="keine", roh=None, ton=k.ton)
