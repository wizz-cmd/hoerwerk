"""ffmpeg als Bauer: führt die Argumentliste des Kerns aus, entscheidet nichts.

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import subprocess

from hoerwerk.core.errors import BauFehler


class FfmpegBauer:
    """Ruft ``ffmpeg`` als externes Programm auf, mit Liste und Timeout, nie über eine Shell.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def __init__(self, programm: str = "ffmpeg", timeout: float = 6 * 3600.0) -> None:
        """Args:
        programm: Name oder Pfad von ffmpeg.
        timeout: Sekunden je Buch; ein 50-Stunden-Buch mit AAC-Kodierung braucht Zeit.
        """
        self.programm = programm
        self.timeout = timeout

    def baue(self, argumente: tuple[str, ...]) -> None:
        """Führt ffmpeg aus.

        Args:
            argumente: Argumente ohne Programmnamen.

        Raises:
            BauFehler: ``ffmpeg-fehlgeschlagen`` (fehlt, Exit ≠ 0, Timeout); die Meldung trägt das Ende von stderr.
        """
        try:
            r = subprocess.run([self.programm, *argumente], capture_output=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise BauFehler(f"ffmpeg: {e}", "ffmpeg-fehlgeschlagen") from e
        if r.returncode != 0:
            ende = r.stderr.decode("utf-8", errors="replace").strip().splitlines()[-5:]
            raise BauFehler(f"ffmpeg: Exit {r.returncode}: {' | '.join(ende)}", "ffmpeg-fehlgeschlagen")
