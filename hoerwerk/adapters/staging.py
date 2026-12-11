"""Staging-Ordner als Ablage (ADR-002): ``DIR/<bibliothek>/<relativ>``, Sidecar ``DIR/.bau/<schlüssel>.json``.

Gebaut wird in ``DIR/.arbeit/<schlüssel>/``; der Ordner liegt im Staging, damit das Veröffentlichen ein
``rename`` auf demselben Dateisystem ist und nie eine Teildatei am Ziel steht (I8).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from hoerwerk.core.errors import BauFehler

#: Version des Sidecar-Formats (Freigabe Chris 25.11., Kriterium 1).
SIDECAR_SCHEMA = 1


def sha256_datei(pfad: str | Path) -> str:
    """SHA-256 einer Datei, gestreamt.

    Args:
        pfad: Die Datei.

    Returns:
        64 Hexziffern.

    Raises:
        OSError: Datei unlesbar.
    """
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class StagingDatei:
    """Ablage in einem Staging-Ordner im Dateisystem.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def __init__(self, wurzel: Path) -> None:
        """Args:
        wurzel: Der Staging-Ordner (``--staging``); er entsteht erst beim ersten Bau.
        """
        self.wurzel = wurzel.resolve()

    def _sidecar(self, schluessel: str) -> Path:
        return self.wurzel / ".bau" / f"{schluessel}.json"

    def _arbeit(self, schluessel: str) -> Path:
        return self.wurzel / ".arbeit" / schluessel

    def finde(self, schluessel: str) -> str | None:
        """Sucht einen früheren Bau; ein Sidecar ohne passende Datei zählt nicht.

        Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5

        Args:
            schluessel: Bau-Schlüssel.

        Returns:
            Absoluten Pfad der Ausgabe oder ``None``.
        """
        try:
            d = json.loads(self._sidecar(schluessel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict) or d.get("schema") != SIDECAR_SCHEMA or d.get("schluessel") != schluessel:
            return None
        ausgabe = self.wurzel / str(d.get("ausgabe"))
        try:
            return str(ausgabe) if ausgabe.is_file() and sha256_datei(ausgabe) == d.get("ausgabe_sha256") else None
        except OSError:
            return None

    def beginne(self, schluessel: str, bibliothek: str = "") -> str:
        """Legt ``DIR/.arbeit/<schlüssel>/`` an; ``mkdir`` ohne ``exist_ok`` ist die Sperre.

        Args:
            schluessel: Bau-Schlüssel.
            bibliothek: Ungenutzt; das Staging ist ein Dateisystem für alle Bibliotheken.

        Returns:
            Pfad des Arbeitsordners.

        Raises:
            BauFehler: ``bau-laeuft`` bei vorhandenem Ordner, ``staging-fehler`` sonst.
        """
        arbeit = self._arbeit(schluessel)
        try:
            arbeit.parent.mkdir(parents=True, exist_ok=True)
            arbeit.mkdir()
        except FileExistsError as e:
            raise BauFehler(f"{arbeit}: Bau mit diesem Schlüssel läuft schon", "bau-laeuft") from e
        except OSError as e:
            raise BauFehler(f"{arbeit}: {e}", "staging-fehler") from e
        return str(arbeit)

    def schreibe(self, arbeit: str, name: str, inhalt: str) -> str:
        """Schreibt eine Hilfsdatei UTF-8 in den Arbeitsordner.

        Returns:
            Pfad der Datei.

        Raises:
            BauFehler: ``staging-fehler``.
        """
        ziel = Path(arbeit) / name
        try:
            ziel.write_text(inhalt, encoding="utf-8")
        except OSError as e:
            raise BauFehler(f"{ziel}: {e}", "staging-fehler") from e
        return str(ziel)

    def veroeffentliche(
        self, schluessel: str, teil: str, ziel: str, beilagen: tuple[tuple[str, str], ...] = ()
    ) -> str:
        """Verschiebt Beilagen und die geprüfte Ausgabe per ``rename`` ans Ziel, dann den Sidecar.

        Beilagen (das Cover) kommen zuerst, damit eine sichtbare Ausgabe nie ohne ihr Cover dasteht.

        Ältere Sidecars, die auf dasselbe Ziel zeigen, werden entfernt: Ihre Ausgabe ist gerade ersetzt
        worden, und ein Sidecar ohne passende Datei hätte ohnehin nicht gezählt.

        Args:
            schluessel: Bau-Schlüssel.
            teil: Fertige Datei im Arbeitsordner.
            ziel: Pfad relativ zum Staging.
            beilagen: ``(Teil, Ziel relativ zum Staging)``-Paare.

        Returns:
            Absoluten Pfad der Ausgabe.

        Raises:
            BauFehler: ``staging-fehler``.
        """
        ausgabe = self.wurzel / ziel
        sidecar = self._sidecar(schluessel)
        try:
            sha = sha256_datei(teil)
            ausgabe.parent.mkdir(parents=True, exist_ok=True)
            sidecar.parent.mkdir(parents=True, exist_ok=True)
            for b_teil, b_ziel in beilagen:
                (self.wurzel / b_ziel).parent.mkdir(parents=True, exist_ok=True)
                os.replace(b_teil, self.wurzel / b_ziel)
            os.replace(teil, ausgabe)
            for alt in sidecar.parent.glob("*.json"):
                if alt != sidecar and _zeigt_auf(alt, ziel):
                    alt.unlink(missing_ok=True)
            tmp = Path(teil).with_name("sidecar.json")
            tmp.write_text(json.dumps({"schema": SIDECAR_SCHEMA, "schluessel": schluessel, "ausgabe": ziel,
                                       "ausgabe_sha256": sha, "beilagen": [z for _, z in beilagen]},
                                      ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
            os.replace(tmp, sidecar)
        except OSError as e:
            raise BauFehler(f"{ausgabe}: {e}", "staging-fehler") from e
        return str(ausgabe)

    def verwerfe(self, schluessel: str) -> None:
        """Entfernt den Arbeitsordner und, wenn leer, ``DIR/.arbeit``."""
        arbeit = self._arbeit(schluessel)
        shutil.rmtree(arbeit, ignore_errors=True)
        try:
            arbeit.parent.rmdir()
        except OSError:
            pass  # nicht leer (anderer Bau läuft) oder schon weg


def _zeigt_auf(sidecar: Path, ziel: str) -> bool:
    try:
        d = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and d.get("ausgabe") == ziel
