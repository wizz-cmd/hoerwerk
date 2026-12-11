"""ffprobe als Prober: liest nur, schreibt nichts.

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import json
import subprocess
from typing import Any, Mapping

from hoerwerk.core.errors import ProbeFehler


class FfprobeProber:
    """Ruft ``ffprobe`` als externes Programm auf.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def __init__(self, programm: str = "ffprobe", timeout: float = 120.0) -> None:
        """Args:
        programm: Name oder Pfad von ffprobe.
        timeout: Sekunden je Datei.
        """
        self.programm = programm
        self.timeout = timeout

    def probe(self, pfad: str) -> Mapping[str, Any]:
        """Untersucht eine Datei.

        Args:
            pfad: Pfad der Audiodatei.

        Returns:
            Rohes ffprobe-JSON mit ``format``, ``streams``, ``chapters``.

        Raises:
            ProbeFehler: ffprobe fehlt, scheitert, läuft zu lange oder liefert kein JSON-Objekt.
        """
        # Ein Pfad mit führendem „-“ wäre sonst eine Option.
        ziel = f"./{pfad}" if pfad.startswith("-") else pfad
        befehl = [self.programm, "-v", "error", "-print_format", "json",
                  "-show_format", "-show_streams", "-show_chapters", ziel]
        try:
            r = subprocess.run(befehl, capture_output=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ProbeFehler(f"ffprobe {pfad}: {e}") from e
        if r.returncode != 0:
            meldung = r.stderr.decode("utf-8", errors="replace").strip().splitlines()
            raise ProbeFehler(f"ffprobe {pfad}: Exit {r.returncode}: {meldung[-1] if meldung else ''}")
        try:
            daten = json.loads(r.stdout)
        except ValueError as e:
            raise ProbeFehler(f"ffprobe {pfad}: kein JSON: {e}") from e
        if not isinstance(daten, dict) or "format" not in daten:
            raise ProbeFehler(f"ffprobe {pfad}: Ausgabe ohne format")
        return daten


class FfprobeAusgabeProber:
    """Untersucht die fertige Ausgabe mit ``ffprobe -v error`` und gibt stderr mit zurück.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def __init__(self, programm: str = "ffprobe", timeout: float = 120.0) -> None:
        """Args:
        programm: Name oder Pfad von ffprobe.
        timeout: Sekunden je Datei.
        """
        self.programm = programm
        self.timeout = timeout

    def pruefe(self, pfad: str) -> tuple[Mapping[str, Any], str]:
        """Untersucht eine Datei.

        Args:
            pfad: Pfad der Ausgabe.

        Returns:
            ``(ffprobe-JSON, stderr)``; stderr leer heißt: ``ffprobe -v error`` hat nichts gemeldet.

        Raises:
            ProbeFehler: ffprobe fehlt, endet mit Exit ≠ 0, läuft zu lange oder liefert kein JSON-Objekt.
        """
        ziel = f"./{pfad}" if pfad.startswith("-") else pfad
        befehl = [self.programm, "-v", "error", "-print_format", "json",
                  "-show_format", "-show_streams", "-show_chapters", ziel]
        try:
            r = subprocess.run(befehl, capture_output=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ProbeFehler(f"ffprobe {pfad}: {e}") from e
        stderr = r.stderr.decode("utf-8", errors="replace")
        if r.returncode != 0:
            raise ProbeFehler(f"ffprobe {pfad}: Exit {r.returncode}: {stderr.strip()}")
        try:
            daten = json.loads(r.stdout)
        except ValueError as e:
            raise ProbeFehler(f"ffprobe {pfad}: kein JSON: {e}") from e
        if not isinstance(daten, dict) or "format" not in daten:
            raise ProbeFehler(f"ffprobe {pfad}: Ausgabe ohne format")
        return daten, stderr
