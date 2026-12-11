"""Eingabetypen des Plan-Kerns (RFC-180 Phase 1, Vertrag).

Diese Datei gehört zum Vertrag: Die Felder von ``PlanEingabe`` und
``AudnexusAntwort`` sind die Schnittstelle zwischen Shell und Kern. Der Kern
liest nur diese Werte; er öffnet keine Datei, fragt kein Netz und keine Uhr
(ARCHITECTURE.md, I1/I2).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Mapping

#: Standard-Reihenfolge der Audnexus-Regionen (Entwurf P1, Antwort 8).
REGIONEN_STANDARD: tuple[str, ...] = ("de", "us", "uk")

#: Endungen, die als Audiodatei eines Buchs zählen.
AUDIO_ENDUNGEN = frozenset({".m4b", ".m4a", ".mp4", ".mp3", ".aac", ".flac", ".ogg", ".opus"})


@dataclass(frozen=True)
class AudnexusAntwort:
    """Eine aufgezeichnete oder live geholte Audnexus-Antwort.

    Attributes:
        art: ``"book"`` (``/books/{asin}``) oder ``"chapters"`` (``/books/{asin}/chapters``).
        asin: Die angefragte ASIN.
        region: Die **angefragte** Region. Das Feld ``region`` im Körper ist nicht
            verlässlich (Messung 25.11.) und wird nicht gelesen.
        body: Der JSON-Körper, unverändert; Fehler stehen als ``{"error": {"code": …}}`` darin.
    """

    art: Literal["book", "chapters"]
    asin: str
    region: str
    body: Mapping[str, Any]


@dataclass(frozen=True)
class ProbenStelle:
    """Eine Stelle, an der Regel 4 hineinhört (RFC-180 Phase 4, Vertrag).

    Attributes:
        pfad: Voller Pfad der Datei, wie in ``format.filename`` der ffprobe-Ausgabe.
        datei: Letzter Pfadteil von ``pfad`` (so erscheint die Datei im Plan).
        versatz_ms: Start der 30-s-Stichprobe in der Datei, ganze Millisekunden.
    """

    pfad: str
    datei: str
    versatz_ms: int


@dataclass(frozen=True)
class Stichprobe:
    """Rohergebnis einer Stichprobe: Whisper-Sprachcode und Wahrscheinlichkeit in ganzen Millionstel.

    ``sprache``/``p_ppm`` sind ``None``, wenn Whisper für diese Stelle nichts erkannt hat. Keine Sekunden, keine
    Gleitkommazahl: gleiche Eingabe → gleiche Bytes (A1).
    """

    datei: str
    versatz_ms: int
    sprache: str | None
    p_ppm: int | None


@dataclass(frozen=True)
class TonBefund:
    """Was die Shell über den Ton eines Buchs gesammelt hat; ``fehler`` = Kennung eines ``TonAusfall`` oder ``None``."""

    stichproben: tuple[Stichprobe, ...]
    fehler: str | None = None


@dataclass(frozen=True)
class PlanEingabe:
    """Alles, wovon ein Plan abhängt. Gleiche ``PlanEingabe`` → byte-gleicher Plan (A1).

    Attributes:
        quelle_name: Name des Buchs, wie er im Plan unter ``quelle.name`` erscheint
            (Pfad, wie auf der Kommandozeile angegeben).
        ffprobe: Je Audiodatei die rohe Ausgabe von
            ``ffprobe -print_format json -show_format -show_streams -show_chapters``.
            Die Reihenfolge der Tupel-Elemente ist bedeutungslos; der Kern ordnet selbst.
            ``format.filename`` wird nur mit seinem letzten Pfadteil gelesen.
        audnexus: Vorliegende Audnexus-Antworten. Fehlt eine Kombination aus
            (art, asin, region), gilt sie als nicht abgefragt, nicht als Fehler.
        chaptarr_buch: Buchdaten aus Chaptarr (``/api/v1/book/{id}``) oder ``None``.
            Gelesen werden ``title``, ``asin``/``audibleASIN``, ``author.authorName``
            und, falls vorhanden, ``language``.
        overrides: Von Chris entschiedene Sprachen. Schlüssel ``"asin:<ASIN>"`` oder
            ``"titel:<Autor>/<Titel>"`` (Autor und Titel nach Vorrang, vor der
            Zeichenersetzung), Wert eine Sprachangabe wie ``"german"``.
        asin_override: ASIN von der Kommandozeile (``--asin``); hat Vorrang.
        regionen: Reihenfolge, in der Audnexus-Regionen ausgewertet werden.
        ton: Befund der Spracherkennung am Ton (Phase 4) oder ``None``, wenn nicht hineingehört wurde. Die Shell setzt
            ihn höchstens einmal, und nur wenn :func:`hoerwerk.core.plan.braucht_ton` es verlangt.
    """

    quelle_name: str
    ffprobe: tuple[Mapping[str, Any], ...]
    audnexus: tuple[AudnexusAntwort, ...] = ()
    chaptarr_buch: Mapping[str, Any] | None = None
    overrides: Mapping[str, str] = field(default_factory=dict)
    asin_override: str | None = None
    regionen: tuple[str, ...] = REGIONEN_STANDARD
    ton: TonBefund | None = None
