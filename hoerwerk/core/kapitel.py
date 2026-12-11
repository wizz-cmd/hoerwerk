"""Kapitelquelle nach RFC-180 §3.2 und OD-3: erste passende Regel gewinnt.

Rangfolge: ``audible`` → ``eingebettet`` → ``je_datei`` → ``keine``.

Pattern: Chain of Responsibility — https://refactoring.guru/design-patterns/chain-of-responsibility — ARCHITECTURE.md#m4
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from hoerwerk.core.analyse import _NUMMER, Datei, Kapitel

#: OD-3: Audible-Laufzeit und Dateilaufzeit dürfen höchstens so weit auseinanderliegen (inklusiv).
TOLERANZ_MS = 60_000


@dataclass(frozen=True)
class KapitelKontext:
    """Eingabe der Kapitelregeln.

    Attributes:
        dateien: Dateien in Abspielreihenfolge.
        audible: ``(Region, Körper)`` der ersten Region mit Kapitel-Treffer, sonst ``None``.
    """

    dateien: tuple[Datei, ...]
    audible: tuple[str, Mapping[str, Any]] | None


@dataclass(frozen=True)
class KapitelWahl:
    """Ergebnis der Kaskade; ``quelle`` ist der Name der Regel, die gegriffen hat."""

    quelle: str
    begruendung: str
    liste: tuple[Kapitel, ...]
    hinweise: tuple[str, ...] = ()
    #: Teilnummern je Kapitel, wenn die Titel aus „(N of M)“ stammen; der Plan benennt sie nach der Sprache.
    teile: tuple[int, ...] = ()


KapitelRegel = Callable[[KapitelKontext], KapitelWahl | None]


def regel_audible(k: KapitelKontext) -> KapitelWahl | None:
    """Regel 1: Audible-Kapitel, wenn die Audible-Laufzeit zur Summe der Dateien passt.

    Maßgeblich ist ``runtimeLengthMs`` der Kapitel-Antwort, nicht ``runtimeLengthMin`` des Buchs
    (nur Minutenauflösung). ``isAccurate: false`` schließt nicht aus, sondern wird Hinweis
    (Entwurf, Antwort 12).
    """
    if k.audible is None:
        return None
    region, body = k.audible
    laufzeit = body.get("runtimeLengthMs")
    kapitel = body.get("chapters")
    if not isinstance(laufzeit, int) or isinstance(laufzeit, bool) or not isinstance(kapitel, list) or not kapitel:
        return None
    summe = sum(d.dauer_ms for d in k.dateien)
    abweichung = abs(laufzeit - summe)
    if abweichung > TOLERANZ_MS:
        return None
    liste = []
    for c in kapitel:
        if not isinstance(c, Mapping):
            return None
        start, laenge = c.get("startOffsetMs"), c.get("lengthMs")
        if not isinstance(start, int) or not isinstance(laenge, int):
            return None
        liste.append(Kapitel(titel=str(c.get("title") or ""), start_ms=start, ende_ms=start + laenge))
    hinweise = ("audible-isaccurate-false",) if body.get("isAccurate") is False else ()
    return KapitelWahl(
        quelle="audible",
        begruendung=f"Audible-Kapitel (Region {region}): Laufzeit weicht {abweichung} ms ab, Toleranz {TOLERANZ_MS} ms",
        liste=tuple(liste),
        hinweise=hinweise,
    )


def regel_eingebettet(k: KapitelKontext) -> KapitelWahl | None:
    """Regel 2: vorhandene Kapitel, wenn die eine Datei mehr als eines trägt.

    Nur für Einzeldateien: §3.2 spricht von „der Datei“; wie Kapitel mehrerer Dateien
    zusammengesetzt würden, legt weder RFC noch Entwurf fest.
    """
    if len(k.dateien) != 1 or len(k.dateien[0].kapitel) <= 1:
        return None
    liste = k.dateien[0].kapitel
    return KapitelWahl(
        quelle="eingebettet",
        begruendung=f"{len(liste)} eingebettete Kapitel in der Datei",
        liste=liste,
    )


def _stamm(name: str) -> str:
    return name.rsplit(".", 1)[0] if "." in name.lstrip(".") else name


def regel_je_datei(k: KapitelKontext) -> KapitelWahl | None:
    """Regel 3: eine Datei = ein Kapitel, wenn das Buch aus mehreren Dateien besteht.

    Titel aus dem Tag ``title`` nur, wenn alle verschieden und nicht leer sind; bei Follett
    trägt jede Datei den Buchtitel (Entwurf, Antwort 3). Sonst Dateiname ohne Endung.
    """
    if len(k.dateien) <= 1:
        return None
    tags = [(d.tag("title") or "").strip() for d in k.dateien]
    aus_tag = all(tags) and len(set(tags)) == len(tags)
    # „(N of M)“-Teile bekommen „Teil N“/„Part N“; die Sprache kennt erst der Plan (Nachtrag 25.11.).
    nummern = [_NUMMER.search(d.name) for d in k.dateien]
    teile = tuple(int(m.group(1)) for m in nummern if m) if not aus_tag and all(nummern) else ()
    titel = tags if aus_tag else [str(n) for n in teile] if teile else [_stamm(d.name) for d in k.dateien]
    liste, start = [], 0
    for t, d in zip(titel, k.dateien):
        liste.append(Kapitel(titel=t, start_ms=start, ende_ms=start + d.dauer_ms))
        start += d.dauer_ms
    herkunft = "Tag title" if aus_tag else "Teilnummer (N of M)" if teile else "Dateiname"
    return KapitelWahl(
        quelle="je_datei",
        begruendung=f"{len(liste)} Dateien, je Datei ein Kapitel, Titel aus {herkunft}",
        liste=tuple(liste),
        teile=teile,
    )


def regel_keine(k: KapitelKontext) -> KapitelWahl:
    """Regel 4: ohne Kapitel; im Bericht markiert, keine Stille-Erkennung (§3.2)."""
    return KapitelWahl(
        quelle="keine",
        begruendung="keine Regel greift: kein passendes Audible, höchstens ein eingebettetes Kapitel, eine Datei",
        liste=(),
        hinweise=("keine-kapitel",),
    )


#: Die Kaskade in RFC-Reihenfolge; eine neue Regel wird eingefügt, keine bestehende geändert.
KAPITEL_REGELN: tuple[KapitelRegel, ...] = (regel_audible, regel_eingebettet, regel_je_datei, regel_keine)


def waehle_kapitel(k: KapitelKontext) -> KapitelWahl:
    """Wendet die Kapitelregeln der Reihe nach an.

    Pattern: Chain of Responsibility — https://refactoring.guru/design-patterns/chain-of-responsibility — ARCHITECTURE.md#m4

    Args:
        k: Dateien und gegebenenfalls Audible-Kapitel.

    Returns:
        Die Wahl der ersten greifenden Regel; ``kapitel-titel-numerisch`` als Hinweis, wenn
        alle Titel nur Ziffern sind (DCC2: „001“…„028“).
    """
    for regel in KAPITEL_REGELN:
        wahl = regel(k)
        if wahl is not None:
            break
    else:  # pragma: no cover - regel_keine greift immer
        raise AssertionError("Kapitelkaskade ohne Ergebnis")
    # Nummerierte Teile benennt der Plan nach der Sprache; sie sind keine „nur Ziffern“-Titel.
    if wahl.liste and not wahl.teile and all(x.titel.strip().isdigit() for x in wahl.liste):
        wahl = dataclasses.replace(wahl, hinweise=wahl.hinweise + ("kapitel-titel-numerisch",))
    return wahl
