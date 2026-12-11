"""Spool und Erledigt-Vermerke des Dienstes: je Auftrag eine JSON-Datei, atomar geschrieben.

Pattern: Guaranteed Delivery — https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html — ARCHITECTURE.md#m6
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Iterator

#: Version des Spool- und Vermerk-Formats.
SPOOL_SCHEMA = 1

#: Form eines Auftragsschlüssels; alles andere ist kein Dateiname, den der Dienst anlegt (kein ``../``).
SCHLUESSEL_FORM = re.compile(r"^[0-9a-f]{12}$")


def schreibe_json_atomar(pfad: Path, daten: Any) -> None:
    """Schreibt JSON über Temp-Datei, ``fsync`` und ``os.replace``: Wer liest, sieht alt oder neu, nie halb.

    Der Temp-Name beginnt mit einem Punkt und endet auf ``.tmp``, damit Leser ihn übergehen.

    Args:
        pfad: Zieldatei; der Ordner muss existieren.
        daten: JSON-fähiges Objekt.

    Raises:
        OSError: Ordner nicht beschreibbar.
    """
    tmp = pfad.with_name(f".{pfad.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(daten, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, pfad)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _fsync_ordner(pfad.parent)


def _fsync_ordner(ordner: Path) -> None:
    # Erst der fsync des Ordners macht den ``rename`` selbst dauerhaft; NFS und manche FUSE-Systeme
    # lehnen ihn ab, dann bleibt es beim fsync der Datei.
    try:
        fd = os.open(ordner, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _lies(pfad: Path) -> dict[str, Any] | None:
    try:
        d = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


class JsonOrdner:
    """Ordner mit je Schlüssel einer Datei ``<schlüssel>.json``.

    Args:
        ordner: Der Ordner; er entsteht beim ersten Schreiben.
    """

    def __init__(self, ordner: Path) -> None:
        self.ordner = ordner

    def _pfad(self, schluessel: str) -> Path:
        if not SCHLUESSEL_FORM.match(schluessel):
            raise KeyError(schluessel)
        return self.ordner / f"{schluessel}.json"

    def hat(self, schluessel: str) -> bool:
        """Ob eine Datei zum Schlüssel existiert (ungültiger Schlüssel: nein)."""
        try:
            return self._pfad(schluessel).is_file()
        except KeyError:
            return False

    def lade(self, schluessel: str) -> dict[str, Any]:
        """Liest den Eintrag.

        Raises:
            KeyError: unbekannt, ungültig oder unlesbar.
        """
        d = _lies(self._pfad(schluessel))
        if d is None:
            raise KeyError(schluessel)
        return d

    def schreibe(self, schluessel: str, eintrag: dict[str, Any]) -> None:
        """Schreibt den Eintrag atomar.

        Raises:
            OSError: nicht beschreibbar.
        """
        pfad = self._pfad(schluessel)
        self.ordner.mkdir(parents=True, exist_ok=True)
        schreibe_json_atomar(pfad, eintrag)

    def entferne(self, schluessel: str) -> None:
        """Entfernt den Eintrag; fehlt er, geschieht nichts."""
        try:
            self._pfad(schluessel).unlink(missing_ok=True)
        except KeyError:
            pass

    def eintraege(self) -> Iterator[dict[str, Any]]:
        """Alle lesbaren Einträge, ohne Temp-Dateien, in Dateinamen-Reihenfolge."""
        try:
            pfade = sorted(self.ordner.glob("*.json"))
        except OSError:
            return
        for p in pfade:
            if p.name.startswith("."):
                continue
            if (d := _lies(p)) is not None:
                yield d


class Spool(JsonOrdner):
    """Die Warteschlange: ein Auftrag ist erst angenommen, wenn seine Datei liegt (I14).

    Pattern: Guaranteed Delivery — https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html — ARCHITECTURE.md#m6

    Ein Eintrag trägt ``auftrag``, ``eingang`` (FIFO-Ordnung), ``versuche``, ``naechster`` (frühester nächster
    Versuch) und ``stufe`` (``neu`` → ``abgelegt`` → ``gescannt``), damit ein Neustart nach der Ablage nicht
    neu baut, sondern nur Scan und Rückmeldung nachholt.
    """

    def faellige(self, jetzt: float) -> list[dict[str, Any]]:
        """Einträge, deren ``naechster`` erreicht ist, FIFO nach ``eingang``.

        Args:
            jetzt: Uhrzeit in epoch-Sekunden.
        """
        alle = [e for e in self.eintraege() if isinstance(e.get("auftrag"), dict)]
        alle.sort(key=lambda e: (float(e.get("eingang", 0)), str(e["auftrag"].get("schluessel", ""))))
        return [e for e in alle if float(e.get("naechster", 0)) <= jetzt]

    def anzahl(self) -> int:
        """Zahl der Einträge (für die Metrik)."""
        return sum(1 for _ in self.eintraege())
