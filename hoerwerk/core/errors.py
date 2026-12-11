"""Fehlerarten von hoerwerk, getrennt nach Exit-Code (cli.py, Vertrag).

Der Kern selbst wirft keine davon; sie stehen hier, damit Ports, Adapter und Shell
dieselben Typen teilen, ohne dass der Kern einen Adapter importiert.
"""

from __future__ import annotations


class HoerwerkFehler(Exception):
    """Basis aller hoerwerk-Fehler."""


class Bedienfehler(HoerwerkFehler):
    """Falscher Aufruf, erkannt vor der Planung (Exit 2)."""


class Laufzeitfehler(HoerwerkFehler):
    """Ein Werkzeug oder Dienst ist ausgefallen; betrifft ein Buch (Exit 3)."""


class ProbeFehler(Laufzeitfehler):
    """ffprobe fehlt, scheitert oder liefert kein JSON."""


class AudnexusAusfall(Laufzeitfehler):
    """Audnexus nicht erreichbar, 5xx, Timeout oder fehlende Kassette.

    Nie gleichbedeutend mit „nicht verfügbar“: Das ist eine Antwort mit
    ``error.code`` im Körper (ARCHITECTURE.md, I4).
    """


class BauFehler(Laufzeitfehler):
    """ffmpeg fehlt, scheitert oder läuft zu lange; oder das Staging ist nicht beschreibbar (Exit 3).

    Attributes:
        kennung: Befund-Kennung für die JSON-Zeile, z. B. ``ffmpeg-fehlgeschlagen``.
    """

    def __init__(self, meldung: str, kennung: str = "bau-fehlgeschlagen") -> None:
        super().__init__(meldung)
        self.kennung = kennung


class TonAusfall(Laufzeitfehler):
    """Die Spracherkennung am Ton lieferte keinen Befund (RFC-180 Phase 4, Vertrag).

    Kennungen: ``schranke`` (Frist überschritten), ``ffmpeg``, ``stichprobe-leer`` (Ausschnitt ohne Audiodaten, gemessen
    an defekten Quelldateien), ``whisper``, ``modell-fehlt``, ``kassette-fehlt``. Die Shell macht daraus eine Enthaltung
    (``TonBefund(stichproben=(), fehler=kennung)``), nie einen Abbruch.
    """

    def __init__(self, kennung: str, meldung: str = "") -> None:
        super().__init__(meldung or kennung)
        self.kennung = kennung
