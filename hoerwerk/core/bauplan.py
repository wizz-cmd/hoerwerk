"""Bauplan: aus Plan und Rohprobes wird, was ffmpeg tun soll (RFC-180 Phase 2, §3.1 Schritte 2–3).

Hier fallen alle Entscheidungen des Baus — Kopie oder Kodierung, Tags, Kapitelgrenzen, Cover —, damit sie
ohne ffmpeg prüfbar sind. Der Adapter führt nur aus.

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from hoerwerk.core.analyse import Kapitel, Strom, strom
from hoerwerk.core.model import PlanEingabe
from hoerwerk.core.plan import Plan

#: Bitrate der AAC-Kodierung (Entwurf P2, Antwort 2): Sprache, mp3-Quellen haben ohnehin weniger.
#: Fest im Code, nicht aus Umgebung oder Option (Akzeptanzkriterium 3).
AAC_BITRATE = "64k"

#: Obergrenze in bit/s, abgeleitet aus :data:`AAC_BITRATE`; Raster für das Abrunden (Nachtrag 25.11.).
AAC_BITRATE_BPS = int(AAC_BITRATE.removesuffix("k")) * 1000
BITRATE_RASTER = 8_000
BITRATE_MIN = 16_000

#: Plan-Sprache → Wert des Tags ``language``, wie ABS v2.38.0 ihn anzeigt (Entwurf P2, Antwort 1).
SPRACHE_TAG = {"german": "German", "english": "English"}

#: Inhalt → Tag-Schlüssel in der Ausgabe, nach ABS v2.38.0 gemessen (Entwurf P2, Antwort 1).
#: Als Daten, damit eine neue Messung nur diese Tabelle ändert. Reihenfolge = Reihenfolge im FFMETADATA-Text.
TAG_ZUORDNUNG: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("titel", ("title", "album")),
    ("autor", ("artist", "album_artist")),
    ("sprecher", ("composer",)),
    ("serie", ("series",)),
    ("serie_position", ("series-part",)),
    ("serie_gruppe", ("grouping",)),
    ("sprache", ("language",)),
    ("asin", ("asin",)),
)


#: Bild-Codec der Quelle → Endung der Cover-Datei; andere Formate werden nicht übernommen (Hinweis).
COVER_ENDUNG: dict[str, str] = {"mjpeg": ".jpg", "png": ".png"}

@dataclass(frozen=True)
class Bauplan:
    """Alles, was der Bau eines Buchs braucht; gleiche Eingabe → gleicher Bauplan.

    Attributes:
        quellen: Pfade der Quelldateien in Abspielreihenfolge (``format.filename`` der Probes).
        kodierung: ``kopie`` (Audiostrom unverändert) oder ``aac_kodieren``.
        tags: ``(Schlüssel, Wert)`` in der Reihenfolge von :data:`TAG_ZUORDNUNG`; fehlende Werte fehlen ganz.
        kapitel: Kapitel nach dem Plan, letztes Ende gegebenenfalls gekappt.
        cover: ``(Pfad, Stream-Index, Endung)`` des ersten eingebetteten Bilds in Abspielreihenfolge, sonst ``None``.
            Es wird unverändert als ``cover<Endung>`` neben die Ausgabe gelegt, nicht eingebettet
            (``use_metadata_tags`` verwirft eingebettete Bilder; Chris 25.11.: A).
        ziel: ``<bibliothek>/<relativ>`` relativ zum Staging.
        dauer_ms: Summe der Quelllaufzeiten; Maß der Laufzeitprüfung.
        bitrate: Ziel-Bitrate der AAC-Kodierung in bit/s (bei ``kopie`` ohne Bedeutung), siehe :func:`ziel_bitrate`.
        hinweise: Bau-Hinweise, z. B. ``kapitel-ende-gekappt``.
        befund: Gründe, nicht zu bauen, z. B. ``kapitel-ausserhalb``; leer = bauen.
    """

    quellen: tuple[str, ...]
    kodierung: str
    tags: tuple[tuple[str, str], ...]
    kapitel: tuple[Kapitel, ...]
    cover: tuple[str, int, str] | None
    ziel: str
    dauer_ms: int
    bitrate: int = 64_000
    hinweise: tuple[str, ...] = ()
    befund: tuple[str, ...] = ()


def waehle_kodierung(stroeme: tuple[Strom, ...]) -> str:
    """Entscheidet zwischen Stream-Copy und AAC-Kodierung.

    Kopie nur, wenn alle Dateien AAC tragen und Abtastrate und Kanalzahl übereinstimmen; der
    Concat-Demuxer setzt sonst Ströme zusammen, die kein Spieler sauber liest.

    Args:
        stroeme: Je Quelldatei die Audio-Eigenschaften.

    Returns:
        ``kopie`` oder ``aac_kodieren``.
    """
    if stroeme and all(s.codec == "aac" for s in stroeme):
        if len({(s.abtastrate, s.kanaele) for s in stroeme}) == 1:
            return "kopie"
    return "aac_kodieren"


def ziel_bitrate(stroeme: tuple[Strom, ...]) -> int:
    """Bitrate der AAC-Kodierung: höchstens :data:`AAC_BITRATE`, nie über der Quelle (Nachtrag 25.11.).

    Fall of Giants (MP3 56 kbit/s) wurde mit 64 kbit/s größer als das Original, ohne besser zu klingen.
    Maß ist die kleinste lesbare Quell-Bitrate, abgerundet auf 8 kbit/s, mindestens 16 kbit/s.

    Args:
        stroeme: Je Quelldatei die Audio-Eigenschaften.

    Returns:
        Die Bitrate in bit/s; ohne lesbare Quell-Bitrate die Obergrenze.
    """
    bekannt = [s.bitrate for s in stroeme if s.bitrate > 0]
    if not bekannt:
        return AAC_BITRATE_BPS
    abgerundet = min(bekannt) // BITRATE_RASTER * BITRATE_RASTER
    return max(BITRATE_MIN, min(AAC_BITRATE_BPS, abgerundet))


def tag_werte(plan: Plan) -> tuple[tuple[str, str], ...]:
    """Bildet die Tags der Ausgabe aus dem Plan; Quelltags spielen keine Rolle.

    Args:
        plan: Ein Plan mit Status ``geplant``.

    Returns:
        ``(Schlüssel, Wert)`` nach :data:`TAG_ZUORDNUNG`; ohne Wert kein Tag (nichts geraten).
    """
    gruppe = None
    if plan.serie:
        gruppe = f"{plan.serie} #{plan.serie_position}" if plan.serie_position else plan.serie
    inhalte: dict[str, str | None] = {
        "titel": plan.titel,
        "autor": plan.autor,
        "sprecher": plan.sprecher,
        "serie": plan.serie,
        "serie_position": plan.serie_position if plan.serie else None,
        "serie_gruppe": gruppe,
        "sprache": SPRACHE_TAG.get(plan.sprache.wert),
        "asin": plan.asin.wert,
    }
    return tuple((k, w) for inhalt, schluessel in TAG_ZUORDNUNG if (w := inhalte[inhalt]) for k in schluessel)


def kapitel_fuer_bau(
    liste: tuple[Kapitel, ...], dauer_ms: int
) -> tuple[tuple[Kapitel, ...], tuple[str, ...], tuple[str, ...]]:
    """Passt Kapitelgrenzen an die Dateisumme an, ohne die Kapitelzahl zu ändern (Entwurf P2, Antwort 8).

    Audible-Kapitel dürfen laut OD-3 bis 60 s von der Datei abweichen. Endet das letzte Kapitel hinter
    der Datei, wird sein Ende gekappt. Beginnt ein Kapitel an oder hinter dem Dateiende, wird nicht gebaut:
    Es hätte keine Länge, und es zu streichen änderte die Zahl still.

    Args:
        liste: Kapitel aus dem Plan.
        dauer_ms: Summe der Quelllaufzeiten.

    Returns:
        ``(Kapitel, Hinweise, Befund)``.
    """
    if any(k.start_ms >= dauer_ms for k in liste):
        return liste, (), ("kapitel-ausserhalb",)
    if liste and liste[-1].ende_ms > dauer_ms:
        letztes = liste[-1]
        return liste[:-1] + (Kapitel(letztes.titel, letztes.start_ms, dauer_ms),), ("kapitel-ende-gekappt",), ()
    return liste, (), ()


def bauplan(eingabe: PlanEingabe, plan: Plan) -> Bauplan:
    """Leitet aus Plan und Rohprobes den Bauplan ab.

    Args:
        eingabe: Die Planeingabe, aus der ``plan`` entstand; gelesen werden nur die Rohprobes.
        plan: Der Plan.

    Returns:
        Den Bauplan. Steht etwas in ``befund``, wird nicht gebaut.

    Raises:
        ValueError: Plan nicht ``geplant`` oder Probes passen nicht zu den Dateien des Plans.
    """
    if plan.status != "geplant" or plan.relativ is None:
        raise ValueError(f"bauplan: Status {plan.status}, nur 'geplant' wird gebaut")
    nach_name: dict[str, Strom] = {}
    for p in eingabe.ffprobe:
        s = strom(p)
        nach_name[_letzter_teil(s.pfad)] = s
    try:
        stroeme = tuple(nach_name[d.name] for d in plan.dateien)
    except KeyError as e:
        raise ValueError(f"bauplan: keine Probe für {e}") from e
    if len(stroeme) != len(eingabe.ffprobe):
        raise ValueError("bauplan: Dateinamen nicht eindeutig")
    dauer = sum(d.dauer_ms for d in plan.dateien)
    kapitel, hinweise, befund = kapitel_fuer_bau(plan.kapitel.liste, dauer)
    cover = None
    bild = next((s for s in stroeme if s.bild_index is not None), None)
    if bild is not None:
        endung = COVER_ENDUNG.get(bild.bild_codec or "")
        if endung is None:
            hinweise = tuple(sorted(set(hinweise) | {"cover-format-unbekannt"}))
        else:
            cover = (bild.pfad, bild.bild_index, endung)
    return Bauplan(
        quellen=tuple(s.pfad for s in stroeme),
        kodierung=waehle_kodierung(stroeme),
        tags=tag_werte(plan),
        kapitel=kapitel,
        cover=cover,
        ziel=f"{plan.bibliothek}/{plan.relativ}",
        dauer_ms=dauer,
        bitrate=ziel_bitrate(stroeme),
        hinweise=hinweise,
        befund=befund,
    )


def bauplan_dict(b: Bauplan) -> dict[str, Any]:
    """Kanonische Form des Bauplans ohne Quellpfade, für den Idempotenz-Schlüssel.

    Quellpfade fehlen absichtlich: Ein verschobenes oder kopiertes Buch mit gleichem Inhalt soll
    denselben Schlüssel haben (M5). Ihr Inhalt steht über die Prüfsummen im Schlüssel.

    Args:
        b: Der Bauplan.

    Returns:
        Ein JSON-fähiges Objekt.
    """
    return {
        "anzahl_quellen": len(b.quellen),
        "kodierung": b.kodierung,
        "aac_bitrate": b.bitrate if b.kodierung == "aac_kodieren" else None,
        "tags": [list(t) for t in b.tags],
        "kapitel": [[k.titel, k.start_ms, k.ende_ms] for k in b.kapitel],
        "cover": None if b.cover is None else [b.quellen.index(b.cover[0]), b.cover[1], b.cover[2]],
        "ziel": b.ziel,
        "dauer_ms": b.dauer_ms,
    }


def _letzter_teil(pfad: str) -> str:
    return pfad.replace("\\", "/").rsplit("/", 1)[-1]

