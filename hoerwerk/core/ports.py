"""Ports des Kerns: was die Shell von außen braucht (RFC-180 Phase 1, Bau ab Phase 2).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

from typing import Any, Literal, Mapping, Protocol

from hoerwerk.core.model import AudnexusAntwort, ProbenStelle, TonBefund


class Prober(Protocol):
    """Liefert die rohe ffprobe-Ausgabe einer Audiodatei.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def probe(self, pfad: str) -> Mapping[str, Any]:
        """Untersucht eine Datei, ohne sie zu verändern.

        Args:
            pfad: Pfad der Audiodatei.

        Returns:
            JSON von ``ffprobe -show_format -show_streams -show_chapters``.

        Raises:
            ProbeFehler: ffprobe fehlt, scheitert oder liefert kein JSON.
        """
        ...


class AudnexusQuelle(Protocol):
    """Liefert eine Audnexus-Antwort je (Art, ASIN, Region).

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def hole(self, art: Literal["book", "chapters"], asin: str, region: str) -> AudnexusAntwort:
        """Holt eine Antwort.

        Args:
            art: ``"book"`` oder ``"chapters"``.
            asin: Die ASIN.
            region: Die angefragte Region.

        Returns:
            Die Antwort; „nicht verfügbar“ steht als ``error.code`` im Körper.

        Raises:
            AudnexusAusfall: Dienst oder Kassette liefert keine verwertbare Antwort (I4).
        """
        ...


class Bauer(Protocol):
    """Führt eine ffmpeg-Argumentliste aus, die der Kern gebildet hat.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def baue(self, argumente: tuple[str, ...]) -> None:
        """Ruft ffmpeg mit der Liste auf, nie über eine Shell.

        Args:
            argumente: Argumente ohne Programmnamen (:func:`hoerwerk.core.ffmpeg_args.argumente_bau`).

        Raises:
            BauFehler: ffmpeg fehlt, endet mit Exit ≠ 0 oder läuft zu lange.
        """
        ...


class AusgabeProber(Protocol):
    """Untersucht die fertige Ausgabe und liefert auch die Diagnose von ``ffprobe -v error``.

    ``Prober.probe`` verwirft stderr bei Exit 0; das Kriterium „``ffprobe -v error`` ohne Ausgabe“
    braucht sie aber.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def pruefe(self, pfad: str) -> tuple[Mapping[str, Any], str]:
        """Untersucht eine Datei, ohne sie zu verändern.

        Args:
            pfad: Pfad der Ausgabe.

        Returns:
            ``(ffprobe-JSON, stderr)``.

        Raises:
            ProbeFehler: ffprobe fehlt, scheitert oder liefert kein JSON.
        """
        ...


class Ablage(Protocol):
    """Das Staging: Schlüssel nachschlagen, Arbeitsordner, atomar veröffentlichen, Sidecar (ADR-002).

    Phase 3 setzt hier die echte Ablage in die Bibliothek ein (``adapters/bibliothek.py``).

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def finde(self, schluessel: str) -> str | None:
        """Sucht einen früheren Bau mit diesem Schlüssel (Idempotenz, ARCHITECTURE.md M5).

        Returns:
            Absoluten Pfad der Ausgabe, wenn Sidecar und Datei vorhanden sind und die SHA-256 passt; sonst ``None``.
        """
        ...

    def beginne(self, schluessel: str, bibliothek: str) -> str:
        """Legt den Arbeitsordner an; sein Anlegen ist zugleich die Sperre.

        Args:
            schluessel: Bau-Schlüssel.
            bibliothek: ``audiobook`` oder ``hoerbuecher``; die Bibliotheks-Ablage baut darin, damit das
                Veröffentlichen auf demselben Dateisystem bleibt (I8). Das Staging braucht sie nicht.

        Returns:
            Pfad des Arbeitsordners.

        Raises:
            BauFehler: Kennung ``bau-laeuft``, wenn ein Bau mit diesem Schlüssel schon läuft;
                sonst Staging nicht beschreibbar.
        """
        ...

    def schreibe(self, arbeit: str, name: str, inhalt: str) -> str:
        """Schreibt eine Hilfsdatei (Concat-Liste, FFMETADATA) in den Arbeitsordner.

        Returns:
            Pfad der Datei.
        """
        ...

    def veroeffentliche(
        self, schluessel: str, teil: str, ziel: str, beilagen: tuple[tuple[str, str], ...] = ()
    ) -> str:
        """Verschiebt eine geprüfte Ausgabe atomar an ihr Ziel und schreibt den Sidecar.

        Args:
            schluessel: Bau-Schlüssel.
            teil: Pfad der fertigen Datei im Arbeitsordner.
            ziel: Zielpfad relativ zum Staging (``<bibliothek>/<relativ>``).
            beilagen: ``(Teil, Ziel)``-Paare, die vor der Ausgabe ans Ziel kommen (Cover).

        Returns:
            Absoluten Pfad der Ausgabe.
        """
        ...

    def verwerfe(self, schluessel: str) -> None:
        """Entfernt den Arbeitsordner samt Inhalt; fehlt er, geschieht nichts."""
        ...


class Tonerkenner(Protocol):
    """Port: Sprache an Stichproben erkennen (RFC-180 Phase 4, Vertrag).

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
    """

    def erkenne(self, stellen: tuple[ProbenStelle, ...], frist_s: float) -> TonBefund:
        """Hört an jeder Stelle 30 s hinein und gibt die Rohwerte zurück, in der Reihenfolge von ``stellen``.

        Entscheidet nichts (das tut :func:`hoerwerk.core.ton.entscheide_ton`).

        Args:
            stellen: Aus :func:`hoerwerk.core.ton.stichproben_stellen`.
            frist_s: Obergrenze für alle Stellen zusammen.

        Returns:
            Den Befund mit ``fehler=None`` und je Stelle einer ``Stichprobe``.

        Raises:
            TonAusfall: Frist überschritten, Werkzeug gescheitert, Stichprobe leer, Kassette fehlt.
        """
        ...
