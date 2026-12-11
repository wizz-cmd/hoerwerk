"""Bauplan → ffmpeg-Argumentliste, FFMETADATA-Text und Concat-Liste, als reine Funktionen (I9).

Nie ein Shell-String: Die Argumentliste geht als Liste an ``subprocess``, Dateinamen werden nicht gequotet.

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
"""

from __future__ import annotations

from hoerwerk.core.bauplan import Bauplan

#: Zeichen, die FFMETADATA1 mit ``\`` maskiert (ffmpeg-formats, Abschnitt Metadata); ``\`` zuerst.
_FFMETA_SONDER = ("\\", "=", ";", "#", "\n")


def _ffmeta_escape(text: str) -> str:
    for z in _FFMETA_SONDER:
        text = text.replace(z, "\\" + z)
    return text


def ffmetadata_text(b: Bauplan) -> str:
    """Schreibt Tags und Kapitel des Bauplans im Format FFMETADATA1.

    Args:
        b: Der Bauplan.

    Returns:
        Den Dateiinhalt: globale Tags, dann je Kapitel ``[CHAPTER]`` mit ``TIMEBASE=1/1000``.
    """
    zeilen = [";FFMETADATA1"]
    zeilen += [f"{_ffmeta_escape(k)}={_ffmeta_escape(v)}" for k, v in b.tags]
    for k in b.kapitel:
        zeilen += ["", "[CHAPTER]", "TIMEBASE=1/1000", f"START={k.start_ms}", f"END={k.ende_ms}",
                   f"title={_ffmeta_escape(k.titel)}"]
    return "\n".join(zeilen) + "\n"


def concat_liste(pfade: tuple[str, ...]) -> str:
    """Schreibt die Eingabeliste des Concat-Demuxers.

    Args:
        pfade: Absolute Pfade in Abspielreihenfolge.

    Returns:
        Den Dateiinhalt, je Pfad ``file '…'``; ein ``'`` wird als ``'\\''`` geschrieben.

    Raises:
        ValueError: Ein Pfad enthält einen Zeilenumbruch (die Liste ist zeilenbasiert).
    """
    zeilen = []
    for p in pfade:
        if "\n" in p or "\r" in p:
            raise ValueError(f"concat_liste: Zeilenumbruch im Pfad {p!r}")
        zeilen.append("file '" + p.replace("'", "'\\''") + "'")
    return "\n".join(zeilen) + "\n"


def _als_eingabe(pfad: str) -> str:
    # Ein Pfad mit führendem „-“ wäre sonst eine Option (wie FfprobeProber).
    return f"./{pfad}" if pfad.startswith("-") else pfad


def argumente_bau(b: Bauplan, liste: str, meta: str, ausgabe: str) -> tuple[str, ...]:
    """Argumente für ffmpeg (ohne Programmnamen), die den Bauplan ausführen.

    Eingang 0 ist Audio (eine Datei direkt, mehrere über den Concat-Demuxer), Eingang 1 die
    FFMETADATA-Datei. Kein Bild: das Cover entsteht getrennt (:func:`argumente_cover`).
    Quelltags werden nicht übernommen (``-map_metadata 1``).

    Args:
        b: Der Bauplan.
        liste: Pfad der Concat-Liste (nur gelesen, wenn mehr als eine Quelle).
        meta: Pfad der FFMETADATA-Datei.
        ausgabe: Pfad der Ausgabe.

    Returns:
        Die Argumentliste als Tupel.
    """
    args: list[str] = ["-nostdin", "-v", "error", "-n"]
    if len(b.quellen) == 1:
        args += ["-i", _als_eingabe(b.quellen[0])]
    else:
        args += ["-f", "concat", "-safe", "0", "-i", _als_eingabe(liste)]
    args += ["-f", "ffmetadata", "-i", _als_eingabe(meta)]
    args += ["-map", "0:a:0"]
    args += ["-map_metadata", "1", "-map_chapters", "1"]
    if b.kodierung == "kopie":
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", "aac", "-b:a", f"{b.bitrate // 1000}k"]
    args += ["-fflags", "+bitexact", "-flags", "+bitexact",
             "-f", "ipod", "-movflags", "+faststart+use_metadata_tags", _als_eingabe(ausgabe)]
    return tuple(args)


def argumente_cover(b: Bauplan, ausgabe: str) -> tuple[str, ...]:
    """Argumente für ffmpeg, die das Quellbild unverändert (``-c copy``) als Bilddatei schreiben.

    Args:
        b: Der Bauplan; ``b.cover`` darf nicht ``None`` sein.
        ausgabe: Pfad der Bilddatei (Endung aus ``b.cover``).

    Returns:
        Die Argumentliste als Tupel.

    Raises:
        ValueError: Der Bauplan hat kein Cover.
    """
    if b.cover is None:
        raise ValueError("argumente_cover: Bauplan ohne Cover")
    pfad, index, _ = b.cover
    return ("-nostdin", "-v", "error", "-n", "-i", _als_eingabe(pfad), "-map", f"0:{index}", "-c", "copy",
            "-f", "image2", _als_eingabe(ausgabe))


def argumente_stichprobe(pfad: str, versatz_ms: int, wav: str) -> tuple[str, ...]:
    """ffmpeg-Argumente (ohne Programmnamen) für eine 30-s-Stichprobe als 16-kHz-Mono-WAV (RFC-180 Phase 4, Vertrag: Stub).

    Wie gemessen; ``-vn``, weil Bücher mit Coverbild-Stream sonst scheitern. Der Versatz wird ohne Gleitkomma als
    ``<s>.<mmm>`` geschrieben (``66666`` → ``"66.666"``), der Pfad durch ``_als_eingabe``.

    Returns:
        ``("-nostdin", "-v", "error", "-y", "-ss", "<s>.<mmm>", "-t", "30", "-i", <pfad>, "-vn", "-ac", "1",
        "-ar", "16000", "-c:a", "pcm_s16le", wav)``.
    """
    sekunden, millis = divmod(versatz_ms, 1000)
    return ("-nostdin", "-v", "error", "-y", "-ss", f"{sekunden}.{millis:03d}", "-t", "30", "-i", _als_eingabe(pfad),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav)
