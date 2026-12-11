"""Ablage in der echten Bibliothek (RFC-180 Phase 3, Vertrag: Stub).

Gleicher Port wie ``StagingDatei`` (``hoerwerk.core.ports.Ablage``), andere Regeln: Arbeitsordner in der Bibliothek
(``.hoerwerk-arbeit/``), Veröffentlichen per ``os.link`` statt ``os.replace`` (belegtes Ziel → ``BauFehler`` mit
Kennung ``ziel-belegt``, nie ersetzt; I12), verwaiste Sperren nach Alter übernehmen.

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Callable

from hoerwerk.adapters.staging import SIDECAR_SCHEMA, sha256_datei
from hoerwerk.core.errors import BauFehler
from hoerwerk.core.model import AUDIO_ENDUNGEN

#: Arbeitsordner je Bibliothek; der führende Punkt hält ihn aus dem ABS-Scan (``fileUtils.js``, ``shouldIgnoreFile``).
ARBEIT = ".hoerwerk-arbeit"

#: Sidecars je Bibliothek, aus demselben Grund versteckt. Sie liegen neben den Ausgaben, nicht im Zustandsordner:
#: Wer die Bibliothek aus der Sicherung zurückholt, bekommt die Nachweise dazu.
BAU = ".hoerwerk-bau"


class BibliothekAblage:
    """Ablage unter einer Bibliothekswurzel.

    Args:
        wurzel: Wurzel, unter der ``<bibliothek>/<relativ>`` liegt (das ``ziel`` des Bauplans).
        jetzt: Uhr in epoch-Sekunden.
        sperre_max_alter_s: Ab diesem Alter (laut ``lock.json`` ``{"start": …}``) gilt eine Sperre als verwaist.
    """

    def __init__(self, wurzel: Path, *, jetzt: Callable[[], float], sperre_max_alter_s: float = 7 * 3600) -> None:
        self.wurzel = wurzel.resolve()
        self.jetzt = jetzt
        self.sperre_max_alter_s = sperre_max_alter_s

    def _bibliotheken(self) -> list[Path]:
        try:
            return sorted(p for p in self.wurzel.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return []

    def _arbeit(self, schluessel: str, bibliothek: str) -> Path:
        return self.wurzel / bibliothek / ARBEIT / schluessel

    def _finde_arbeit(self, schluessel: str) -> Path | None:
        # ``schreibe``/``verwerfe`` kennen die Bibliothek nicht (Port ``Ablage``); der Schlüssel ist eindeutig.
        for b in self._bibliotheken():
            if (b / ARBEIT / schluessel).is_dir():
                return b / ARBEIT / schluessel
        return None

    def finde(self, schluessel: str) -> str | None:
        """Sucht einen früheren Bau in allen Bibliotheken; ein Sidecar ohne passende Datei zählt nicht.

        Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5

        Args:
            schluessel: Bau-Schlüssel.

        Returns:
            Absoluten Pfad der Ausgabe oder ``None``.
        """
        for b in self._bibliotheken():
            try:
                d = json.loads((b / BAU / f"{schluessel}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(d, dict) or d.get("schema") != SIDECAR_SCHEMA or d.get("schluessel") != schluessel:
                continue
            ausgabe = self.wurzel / str(d.get("ausgabe"))
            try:
                if ausgabe.is_file() and sha256_datei(ausgabe) == d.get("ausgabe_sha256"):
                    return str(ausgabe)
            except OSError:
                continue
        return None

    def beginne(self, schluessel: str, bibliothek: str) -> str:
        """Legt ``<wurzel>/<bibliothek>/.hoerwerk-arbeit/<schlüssel>/`` mit ``lock.json`` an.

        Eine vorhandene Sperre, deren ``start`` mindestens ``sperre_max_alter_s`` zurückliegt, wird übernommen
        (Ordner ersetzt, neues ``lock.json``). Eine jüngere: ``BauFehler`` mit Kennung ``bau-laeuft``.

        Returns:
            Pfad des Arbeitsordners.
        """
        # ``bibliothek-fehler`` (unbekannte oder nicht beschreibbare Bibliothek) neben ``bau-laeuft``.
        if not (self.wurzel / bibliothek).is_dir() or "/" in bibliothek or bibliothek.startswith("."):
            raise BauFehler(f"{self.wurzel / bibliothek}: keine Bibliothek", "bibliothek-fehler")
        arbeit = self._arbeit(schluessel, bibliothek)
        try:
            arbeit.parent.mkdir(exist_ok=True)
            try:
                arbeit.mkdir()
            except FileExistsError:
                self._uebernimm_oder_wirf(arbeit)
            tmp = arbeit / "lock.json.tmp"
            tmp.write_text(json.dumps({"start": self.jetzt()}) + "\n", encoding="utf-8")
            os.replace(tmp, arbeit / "lock.json")
        except BauFehler:
            raise
        except OSError as e:
            raise BauFehler(f"{arbeit}: {e}", "bibliothek-fehler") from e
        return str(arbeit)

    def _uebernimm_oder_wirf(self, arbeit: Path) -> None:
        """Übernimmt eine verwaiste Sperre oder meldet den laufenden Bau.

        Eine Sperre ohne lesbares ``lock.json`` zählt mit der mtime des Ordners: Ein Abbruch zwischen ``mkdir``
        und dem Schreiben des Vermerks darf den Schlüssel nicht für immer sperren.

        Raises:
            BauFehler: ``bau-laeuft``, wenn die Sperre jünger als ``sperre_max_alter_s`` ist.
        """
        try:
            start = float(json.loads((arbeit / "lock.json").read_text(encoding="utf-8"))["start"])
        except (OSError, ValueError, KeyError, TypeError):
            start = arbeit.stat().st_mtime
        if self.jetzt() - start < self.sperre_max_alter_s:
            raise BauFehler(f"{arbeit}: Bau mit diesem Schlüssel läuft schon", "bau-laeuft")
        # Erst umbenennen, dann löschen: Ein Abbruch mitten im Löschen hinterlässt einen Ordner unter fremdem
        # Namen, nie eine halbe Sperre unter dem eigenen.
        verwaist = arbeit.with_name(f"{arbeit.name}.verwaist-{int(self.jetzt())}")
        os.rename(arbeit, verwaist)
        shutil.rmtree(verwaist, ignore_errors=True)
        arbeit.mkdir()

    def schreibe(self, arbeit: str, name: str, inhalt: str) -> str:
        """Schreibt eine Hilfsdatei UTF-8 in den Arbeitsordner.

        Returns:
            Pfad der Datei.

        Raises:
            BauFehler: ``bibliothek-fehler``.
        """
        ziel = Path(arbeit) / name
        try:
            ziel.write_text(inhalt, encoding="utf-8")
        except OSError as e:
            raise BauFehler(f"{ziel}: {e}", "bibliothek-fehler") from e
        return str(ziel)

    def veroeffentliche(
        self, schluessel: str, teil: str, ziel: str, beilagen: tuple[tuple[str, str], ...] = ()
    ) -> str:
        """Setzt Beilagen und Ausgabe per ``os.link`` ans Ziel, dann den Sidecar; ein belegtes Ziel bleibt (I12).

        ``os.link`` scheitert atomar mit ``EEXIST``, wo ``os.replace`` still ersetzen würde (Messung auf
        ``/mnt/storage/audiobook``, Entwurf P3 Antwort 5). Scheitert ein Teil, werden die schon gesetzten
        Beilagen dieses Aufrufs wieder entfernt; fremde Dateien werden nie angefasst.

        Args:
            schluessel: Bau-Schlüssel.
            teil: Fertige Datei im Arbeitsordner.
            ziel: ``<bibliothek>/<relativ>``.
            beilagen: ``(Teil, Ziel relativ zur Wurzel)``-Paare (Cover), vor der Ausgabe gesetzt.

        Returns:
            Absoluten Pfad der Ausgabe.

        Raises:
            BauFehler: ``ziel-belegt``, wenn Ausgabe oder eine Beilage schon existiert; sonst ``bibliothek-fehler``.
        """
        ausgabe = self.wurzel / ziel
        bibliothek = ziel.split("/", 1)[0]
        sidecar = self.wurzel / bibliothek / BAU / f"{schluessel}.json"
        gesetzt: list[Path] = []
        try:
            if os.path.lexists(ausgabe):
                raise BauFehler(f"{ausgabe}: Ziel belegt, nicht ersetzt", "ziel-belegt")
            if lose := self._lose_audiodatei(bibliothek, ausgabe.parent):
                raise BauFehler(f"{lose}: Audiodatei über dem Ziel; ABS läse die Ablage als Teil dieses Buchs",
                                "ordner-konflikt")
            sha = sha256_datei(teil)
            ausgabe.parent.mkdir(parents=True, exist_ok=True)
            for b_teil, b_ziel in (*beilagen, (teil, ziel)):
                pfad = self.wurzel / b_ziel
                pfad.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(b_teil, pfad)
                except FileExistsError as e:
                    raise BauFehler(f"{pfad}: Ziel belegt, nicht ersetzt", "ziel-belegt") from e
                gesetzt.append(pfad)
            sidecar.parent.mkdir(exist_ok=True)
            tmp = Path(teil).with_name("sidecar.json")
            tmp.write_text(json.dumps({"schema": SIDECAR_SCHEMA, "schluessel": schluessel, "ausgabe": ziel,
                                       "ausgabe_sha256": sha, "beilagen": [z for _, z in beilagen]},
                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, sidecar)
        except BauFehler:
            _entferne(gesetzt)
            raise
        except OSError as e:
            _entferne(gesetzt)
            raise BauFehler(f"{ausgabe}: {e}", "bibliothek-fehler") from e
        return str(ausgabe)

    def _lose_audiodatei(self, bibliothek: str, zielordner: Path) -> Path | None:
        """Erste Audiodatei in einem Ordner zwischen Bibliothekswurzel und Zielordner (beide ausgenommen).

        ABS liest einen Ordner mit Audiodateien als ein Buch und zieht alle Unterordner hinein (Befund 25.11.,
        ``Matt Dinniman/``). Die Wurzel selbst zählt nicht: Die deutsche Bibliothek ist flach.
        """
        wurzel = self.wurzel / bibliothek
        ordner = zielordner.parent
        while ordner != wurzel and ordner.is_relative_to(wurzel):
            try:
                for f in sorted(ordner.iterdir()):
                    if f.suffix.casefold() in AUDIO_ENDUNGEN and f.is_file():
                        return f
            except FileNotFoundError:
                pass  # Ordner entsteht erst mit der Ablage
            ordner = ordner.parent
        return None

    def verwerfe(self, schluessel: str) -> None:
        """Entfernt den Arbeitsordner (samt Teildateien; die Ausgabe hängt per Link am Ziel) und, wenn leer,
        ``.hoerwerk-arbeit``."""
        arbeit = self._finde_arbeit(schluessel)
        if arbeit is None:
            return
        shutil.rmtree(arbeit, ignore_errors=True)
        try:
            arbeit.parent.rmdir()
        except OSError:
            pass  # nicht leer (verwaister Rest eines anderen Schlüssels) oder schon weg


def _entferne(pfade: list[Path]) -> None:
    # Nur, was dieser Aufruf selbst per ``link`` gesetzt hat; rückwärts, damit die Ausgabe vor dem Cover geht.
    for p in reversed(pfade):
        try:
            p.unlink()
        except OSError:
            pass
