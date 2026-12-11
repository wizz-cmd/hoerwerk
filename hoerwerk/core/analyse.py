"""Analyse: rohe ffprobe-Ausgaben → unveränderliche Dateibeschreibungen (RFC-180 §3.1, Schritt 1).

Laufzeiten werden als ganze Millisekunden geführt (``Decimal``, ``ROUND_HALF_UP``), damit die
60-s-Grenze aus OD-3 exakt prüfbar ist; ``float`` käme an der Grenze ins Schwimmen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping

#: „(N of M)“ im Dateinamen, wie bei Folletts 57-teiligem Hörbuch gemessen.
_NUMMER = re.compile(r"\((\d+)\s+of\s+(\d+)\)", re.IGNORECASE)
_ZIFFERN = re.compile(r"(\d+)")
_TRACK = re.compile(r"^\s*(\d+)")


@dataclass(frozen=True)
class Kapitel:
    """Ein Kapitel mit Titel und Grenzen in ganzen Millisekunden."""

    titel: str
    start_ms: int
    ende_ms: int


@dataclass(frozen=True)
class Datei:
    """Eine Audiodatei, wie der Plan sie sieht.

    Attributes:
        name: Letzter Pfadteil von ``format.filename``.
        dauer_ms: ``format.duration`` in ganzen Millisekunden (0, wenn ffprobe keine nennt).
        codec: ``codec_name`` des ersten Audio-Streams, sonst ``""``.
        tags: Format-Tags als nach Schlüssel sortierte Paare (Stream-Tags zählen nicht:
            ``mdhd`` meldet dort meist ``und`` oder ein falsches ``eng``).
        kapitel: Eingebettete Kapitel, nach Start sortiert.
    """

    name: str
    dauer_ms: int
    codec: str
    tags: tuple[tuple[str, str], ...]
    kapitel: tuple[Kapitel, ...]

    def tag(self, schluessel: str) -> str | None:
        """Liest ein Format-Tag ohne Beachtung der Groß-/Kleinschreibung.

        Args:
            schluessel: Tag-Name, z. B. ``"language"`` (passt auch auf ``LANGUAGE``).

        Returns:
            Den Wert oder ``None``. Bei mehreren Schreibweisen gewinnt die in Sortierfolge erste.
        """
        return _suche_tag(self.tags, schluessel)


def _suche_tag(tags: tuple[tuple[str, str], ...], schluessel: str) -> str | None:
    gesucht = schluessel.casefold()
    for k, v in tags:
        if k.casefold() == gesucht:
            return v
    return None


def sekunden_zu_ms(wert: Any) -> int | None:
    """Rechnet eine ffprobe-Sekundenangabe in ganze Millisekunden (``ROUND_HALF_UP``).

    Args:
        wert: Zeichenkette oder Zahl in Sekunden, z. B. ``"17819.045011"``.

    Returns:
        Millisekunden oder ``None``, wenn der Wert fehlt oder unlesbar ist.
    """
    if wert is None or isinstance(wert, bool):
        return None
    try:
        d = Decimal(str(wert)) * 1000
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _letzter_pfadteil(dateiname: str) -> str:
    return dateiname.replace("\\", "/").rsplit("/", 1)[-1]


def _tags(roh: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(roh, Mapping):
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in roh.items() if v is not None))


def _kapitel(roh: Any) -> tuple[Kapitel, ...]:
    if not isinstance(roh, list):
        return ()
    liste = []
    for k in roh:
        if not isinstance(k, Mapping):
            continue
        start = sekunden_zu_ms(k.get("start_time"))
        ende = sekunden_zu_ms(k.get("end_time"))
        if start is None or ende is None:
            continue
        titel = _suche_tag(_tags(k.get("tags")), "title") or ""
        liste.append(Kapitel(titel=titel, start_ms=start, ende_ms=ende))
    return tuple(sorted(liste, key=lambda x: (x.start_ms, x.ende_ms, x.titel)))


def parse_ffprobe(probe: Mapping[str, Any]) -> Datei:
    """Liest eine rohe ffprobe-Ausgabe.

    Args:
        probe: JSON von ``ffprobe -show_format -show_streams -show_chapters``.

    Returns:
        Die Datei; die Schlüsselreihenfolge der Eingabe hat keinen Einfluss.
    """
    fmt = probe.get("format") or {}
    codec = ""
    for s in probe.get("streams") or ():
        if isinstance(s, Mapping) and s.get("codec_type") == "audio":
            codec = str(s.get("codec_name") or "")
            break
    return Datei(
        name=_letzter_pfadteil(str(fmt.get("filename") or "")),
        dauer_ms=sekunden_zu_ms(fmt.get("duration")) or 0,
        codec=codec,
        tags=_tags(fmt.get("tags")),
        kapitel=_kapitel(probe.get("chapters")),
    )


def natuerlicher_schluessel(name: str) -> tuple[tuple[int, int, str], ...]:
    """Sortierschlüssel, der „(2 of 57)“ vor „(10 of 57)“ stellt.

    Args:
        name: Dateiname.

    Returns:
        Tupel aus Zahl- und Textteilen; Zahlen vergleichen numerisch.
    """
    teile = []
    for i, t in enumerate(_ZIFFERN.split(name.casefold())):
        teile.append((0, int(t), "") if i % 2 else (1, 0, t))
    return tuple(teile)


def _reihenfolge(d: Datei) -> tuple[Any, ...]:
    track = d.tag("track")
    m = _TRACK.match(track) if track else None
    # Dateien mit track-Tag vor solchen ohne; der Name entscheidet bei Gleichstand.
    return (0, int(m.group(1))) if m else (1, 0), natuerlicher_schluessel(d.name), d.name


def analysiere(probes: tuple[Mapping[str, Any], ...]) -> tuple[Datei, ...]:
    """Liest alle Dateien eines Buchs und ordnet sie.

    Reihenfolge: Tag ``track`` (numerisch), sonst natürliche Namenssortierung. Die
    Reihenfolge der Eingabe ist bedeutungslos (A1).

    Args:
        probes: Je Audiodatei eine rohe ffprobe-Ausgabe.

    Returns:
        Die Dateien in Abspielreihenfolge.
    """
    return tuple(sorted((parse_ffprobe(p) for p in probes), key=_reihenfolge))


def pruefe_nummernfolge(dateien: tuple[Datei, ...]) -> str | None:
    """Erkennt Ordner, die laut „(N of M)“ nicht genau ein vollständiges Buch sind.

    Follett: 197 Dateien bei „of 57“, also mehrere Bücher in einem Ordner (Entwurf, Antwort 4).

    Args:
        dateien: Die Dateien eines Buchs.

    Returns:
        Eine Klärungs-Kennung mit Präfix ``nummernfolge`` oder ``None``, wenn kein Name
        „(N of M)“ trägt oder die Folge genau 1…M ist.
    """
    treffer = [_NUMMER.search(d.name) for d in dateien]
    if not any(treffer):
        return None
    if not all(treffer):
        return "nummernfolge-gemischt"
    paare = [(int(m.group(1)), int(m.group(2))) for m in treffer if m]
    gesamt = {m for _, m in paare}
    nummern = sorted(n for n, _ in paare)
    if len(gesamt) != 1 or nummern != list(range(1, gesamt.pop() + 1)):
        return "nummernfolge-lueckenhaft"
    return None


@dataclass(frozen=True)
class Strom:
    """Was der Bau über eine Quelldatei wissen muss und :class:`Datei` nicht trägt (RFC-180 Phase 2).

    ``Datei`` bleibt unverändert, weil sie über ``plan_json`` Vertrag ist.

    Attributes:
        pfad: ``format.filename`` wie an ffprobe übergeben.
        codec: ``codec_name`` des ersten Audio-Streams, sonst ``""``.
        abtastrate: ``sample_rate`` dieses Streams in Hz, ``0`` wenn unlesbar.
        kanaele: ``channels`` dieses Streams, ``0`` wenn unlesbar.
        bild_index: Absoluter Index des ersten Streams mit ``disposition.attached_pic == 1``, sonst ``None``.
        bild_codec: ``codec_name`` dieses Bildstreams (``mjpeg``, ``png`` …), sonst ``None``.
        bitrate: ``bit_rate`` des Audio-Streams in bit/s, sonst die des Formats, ``0`` wenn unlesbar.
    """

    pfad: str
    codec: str
    abtastrate: int
    kanaele: int
    bild_index: int | None
    bild_codec: str | None = None
    bitrate: int = 0


def _ganzzahl(wert: Any) -> int:
    try:
        return int(str(wert))
    except ValueError:
        return 0


def strom(probe: Mapping[str, Any]) -> Strom:
    """Liest Audio-Eigenschaften und Bildstream aus einer rohen ffprobe-Ausgabe.

    Args:
        probe: JSON von ``ffprobe -show_format -show_streams -show_chapters``.

    Returns:
        Die Eigenschaften; fehlende Angaben als ``""``, ``0`` oder ``None``.
    """
    audio: Mapping[str, Any] = {}
    bild = None
    bild_codec = None
    for i, s in enumerate(probe.get("streams") or ()):
        if not isinstance(s, Mapping):
            continue
        if not audio and s.get("codec_type") == "audio":
            audio = s
        dispo = s.get("disposition")
        if bild is None and isinstance(dispo, Mapping) and dispo.get("attached_pic") == 1:
            bild = s.get("index") if isinstance(s.get("index"), int) else i
            bild_codec = str(s.get("codec_name") or "") or None
    fmt = probe.get("format") or {}
    return Strom(
        pfad=str(fmt.get("filename") or ""),
        codec=str(audio.get("codec_name") or ""),
        abtastrate=_ganzzahl(audio.get("sample_rate")),
        kanaele=_ganzzahl(audio.get("channels")),
        bild_index=bild,
        bild_codec=bild_codec,
        bitrate=_ganzzahl(audio.get("bit_rate")) or _ganzzahl(fmt.get("bit_rate")),
    )
