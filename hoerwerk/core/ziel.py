"""Zielpfad nach OD-4 und Zeichenersetzung (Entwurf, Antworten 6 und 10).

``Autor/Titel/Titel.m4b``, mit Serie ``Autor/Serie/NN - Titel/NN - Titel.m4b``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

#: Höchstlänge eines Pfadteils in Byte UTF-8 (ext4, xfs, NFS).
MAX_BYTES = 255
ENDUNG = ".m4b"

_FUEHREND = re.compile(r"^[\s.]+")
_POSITION = re.compile(r"^\s*(\d+)(?:\.(\d+))?\s*$")


@dataclass(frozen=True)
class ZielPfad:
    """Ergebnis der Pfadbildung; ``relativ`` ist ``None``, wenn ``klaerung`` Autor oder Titel nennt."""

    relativ: str | None
    klaerung: tuple[str, ...] = ()
    hinweise: tuple[str, ...] = ()


def bereinige(teil: str) -> str:
    """Macht einen Namen als Pfadteil tauglich, deterministisch.

    NFC; Steuerzeichen weg; ``/`` und ``\\`` → ``-``; ``:`` → `` -``; Leerraum an den Rändern
    und führende Punkte weg. Der Apostroph bleibt (Antwort 10).

    Args:
        teil: Titel, Autor oder Serie.

    Returns:
        Den bereinigten Namen, möglicherweise leer.
    """
    s = unicodedata.normalize("NFC", teil)
    s = "".join(c for c in s if unicodedata.category(c) != "Cc")
    s = s.replace("/", "-").replace("\\", "-").replace(":", " -")
    # Punkte und Leerraum im Wechsel („ . . “) dürfen keinen Teil „.“ übrig lassen.
    return _FUEHREND.sub("", s).strip()


def kuerze(teil: str, max_bytes: int = MAX_BYTES) -> str:
    """Kürzt auf höchstens ``max_bytes`` Byte UTF-8, an einer Zeichengrenze.

    Args:
        teil: Ein bereinigter Name.
        max_bytes: Obergrenze.

    Returns:
        Den gekürzten Namen ohne Leerraum am Ende.
    """
    roh = teil.encode("utf-8")
    if len(roh) <= max_bytes:
        return teil
    return roh[:max_bytes].decode("utf-8", errors="ignore").rstrip()


def serien_nummer(position: Any) -> str | None:
    """Formatiert eine Serienposition: ``2`` → ``02``, ``1.5`` → ``01.5``, ``102`` → ``102``.

    Args:
        position: Wert aus Audnexus ``seriesPrimary.position``.

    Returns:
        Die Nummer oder ``None``, wenn die Position fehlt oder keine Zahl ist.
    """
    if position is None or isinstance(position, bool):
        return None
    m = _POSITION.match(str(position))
    if not m:
        return None
    nummer = f"{int(m.group(1)):02d}"
    return f"{nummer}.{m.group(2)}" if m.group(2) else nummer


def _mit_datei(eltern: str, name: str) -> str:
    # Ordner und Dateistamm gleich lang kürzen, damit „Titel/Titel.m4b“ auch bei Überlänge gilt.
    stamm = kuerze(name, MAX_BYTES - len(ENDUNG))
    return f"{eltern}/{stamm}/{stamm}{ENDUNG}"


def zielpfad(autor: str | None, titel: str | None, serie: str | None, position: Any) -> ZielPfad:
    """Bildet den relativen Zielpfad (OD-4).

    Args:
        autor: Autor nach Vorrang (Chaptarr, Audnexus, Tag ``album_artist``).
        titel: Titel nach Vorrang (Chaptarr, Audnexus, Tag ``title``).
        serie: Serienname aus Audnexus ``seriesPrimary.name`` oder ``None``.
        position: Serienposition oder ``None``.

    Returns:
        Pfad oder Klärung ``autor-unbekannt`` / ``titel-ungueltig``.
    """
    a = kuerze(bereinige(autor or ""))
    t = bereinige(titel or "")
    klaerung = tuple(k for k, leer in (("autor-unbekannt", not a), ("titel-ungueltig", not t)) if leer)
    if klaerung:
        return ZielPfad(relativ=None, klaerung=klaerung)
    s = kuerze(bereinige(serie or ""))
    if not s:
        return ZielPfad(relativ=_mit_datei(a, t))
    nummer = serien_nummer(position)
    hinweise = ("serie-position-unlesbar",) if nummer is None and position not in (None, "") else ()
    teil = f"{nummer} - {t}" if nummer else t
    return ZielPfad(
        relativ=_mit_datei(f"{a}/{s}", teil),
        hinweise=hinweise,
    )
