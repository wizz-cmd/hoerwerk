"""Klärungsordner: je Fall ``<klaerung>/<fall>/`` mit ``fall.json`` und Symlinks auf die Quellen.

Symlinks statt Kopien: Ein 30-Stunden-Buch hat 750 MB, und der Fall braucht nur einen Weg zum Anhören.

Pattern: Dead Letter Channel — https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html — ARCHITECTURE.md#m7
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from hoerwerk.adapters.spool import SCHLUESSEL_FORM, _lies, schreibe_json_atomar

#: Version des ``fall.json``-Formats.
FALL_SCHEMA = 1


class KlaerungsOrdner:
    """Ablage der Fälle, die ein Mensch entscheiden muss.

    Pattern: Dead Letter Channel — https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html — ARCHITECTURE.md#m7

    Args:
        ordner: Der Klärungsordner; er entsteht beim ersten Fall.
    """

    def __init__(self, ordner: Path) -> None:
        self.ordner = ordner

    def _fall(self, fall: str) -> Path:
        if not SCHLUESSEL_FORM.match(fall):
            raise KeyError(fall)
        return self.ordner / fall

    def hat(self, fall: str) -> bool:
        """Ob der Fall offen ist."""
        try:
            return (self._fall(fall) / "fall.json").is_file()
        except KeyError:
            return False

    def lege_an(self, fall: dict[str, Any], quellen: tuple[str, ...]) -> Path:
        """Legt den Fall an oder schreibt ihn neu (gleicher Fall, neuer Befund); ``fall.json`` zuletzt.

        Erst mit ``fall.json`` ist der Fall sichtbar (für :meth:`liste` und die Metrik); die Symlinks davor
        sind ohne sie nur ein unvollständiger Ordner.

        Args:
            fall: Inhalt der ``fall.json``; ``fall["fall"]`` ist die Fall-ID.
            quellen: Pfade der Quelldateien in der Sicht des Dienstes.

        Returns:
            Den Fallordner.

        Raises:
            OSError: Klärungsordner nicht beschreibbar.
        """
        ordner = self._fall(str(fall["fall"]))
        ordner.mkdir(parents=True, exist_ok=True)
        breite = len(str(len(quellen)))
        for alt in ordner.glob("quelle-*"):
            if alt.is_symlink():
                alt.unlink()
        for n, q in enumerate(quellen, start=1):
            os.symlink(q, ordner / f"quelle-{n:0{breite}d}{Path(q).suffix}")
        schreibe_json_atomar(ordner / "fall.json", {"schema": FALL_SCHEMA, **fall})
        return ordner

    def lade(self, fall: str) -> dict[str, Any]:
        """Liest ``fall.json``.

        Raises:
            KeyError: Fall unbekannt oder unlesbar.
        """
        d = _lies(self._fall(fall) / "fall.json")
        if d is None:
            raise KeyError(fall)
        return d

    def liste(self) -> list[dict[str, Any]]:
        """Alle offenen Fälle, nach Fall-ID sortiert."""
        try:
            ordner = sorted(p for p in self.ordner.iterdir() if p.is_dir() and SCHLUESSEL_FORM.match(p.name))
        except OSError:
            return []
        return [d for p in ordner if (d := _lies(p / "fall.json")) is not None]

    def entferne(self, fall: str) -> None:
        """Räumt den Fall weg: ``fall.json`` zuerst (dann ist er nicht mehr offen), danach der Ordner.

        Die Symlinks zeigen in den Chaptarr-Root; ``rmtree`` folgt ihnen nicht.
        """
        try:
            ordner = self._fall(fall)
        except KeyError:
            return
        (ordner / "fall.json").unlink(missing_ok=True)
        shutil.rmtree(ordner, ignore_errors=True)
