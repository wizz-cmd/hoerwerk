"""Plan eines Hörbuchs als reine Funktion (RFC-180 Phase 1, Vertrag: Stub).

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from typing import Any, Mapping

from hoerwerk.core.analyse import Datei, analysiere, pruefe_nummernfolge
from hoerwerk.core.kapitel import TOLERANZ_MS, KapitelKontext, KapitelWahl, waehle_kapitel
from hoerwerk.core.model import AudnexusAntwort, PlanEingabe
from hoerwerk.core.sprache import BIBLIOTHEK, SprachKontext, SprachWahl, waehle_sprache
from hoerwerk.core.ziel import zielpfad

#: ASIN-Form (Entwurf): 10 alphanumerische Zeichen, ohne Präfixzwang.
ASIN_FORM = re.compile(r"^[A-Za-z0-9]{10}$")

#: Wort für nummerierte Teile je Sprache; unbekannt und andere bekommen „Teil“ (Nachtrag 25.11.).
TEIL_WORT: dict[str, str] = {"german": "Teil", "english": "Part"}

#: Wort für Kapitel, deren Titel nur Ziffern sind (DCC2: „001“…); wie bei ``TEIL_WORT`` (Nachtrag 26.11.).
KAPITEL_WORT: dict[str, str] = {"german": "Kapitel", "english": "Chapter"}

#: Chaptarr ``seriesTitle``: „Name #N“, mehrere Serien durch „;“ getrennt; der erste Eintrag gilt.
_SERIE_CHAPTARR = re.compile(r"^\s*(?P<name>[^;#]*?[^\s;#])\s*#\s*(?P<nr>\d{1,3}(?:\.\d+)?)\s*(?:;|$)")

#: Album-Tag nach inAudible/Libation: „<Serie>, Book N - <Titel>“.
_SERIE_ALBUM = re.compile(r"^(?P<name>.+?),\s*(?:Book|Band|Teil|Folge|Buch)\s+(?P<nr>\d{1,3}(?:\.\d+)?)\s+-\s+(?P<titel>.+)$",
                          re.IGNORECASE)

#: Dateiname: „(<Serie> 02)“, „(<Serie> #2)“, „(<Serie>, Book 2)“; der Name beginnt nicht mit einer Ziffer.
_SERIE_DATEI = re.compile(r"\((?P<name>[^\d()][^()]*?)(?:,\s*(?:Book|Band|Teil|Folge|Buch))?\s+#?(?P<nr>\d{1,3})\)",
                          re.IGNORECASE)

#: Buchlaufzeit hat nur Minutenauflösung: Toleranz plus eine Minute Rundung (Vertrag A7).
TOLERANZ_BUCH_MS = TOLERANZ_MS + 60_000


@dataclass(frozen=True)
class AsinWahl:
    """Gewählte ASIN; ``herkunft`` ist ``override``, ``chaptarr``, ``tag`` oder ``keine``."""

    wert: str | None
    herkunft: str
    hinweise: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    """Der Plan eines Buchs; seine Form nach außen ist :func:`hoerwerk.core.serialisierung.plan_json`.

    Phase 2 liest daraus Dateireihenfolge, Kapitelliste und Zielpfad; Phase 3 die Bibliothek.

    Die Felder ab ``titel`` trägt Phase 2 nach (Entwurf P2, Antwort 3): ``plan()`` hat Titel, Autor und
    Serie schon nach Vorrang bestimmt, und der Bau soll diese Regeln nicht ein zweites Mal ableiten.
    ``plan_json`` liest sie nicht; ``schema: 1`` bleibt byte-gleich.

    Attributes:
        titel: Titel nach Vorrang (Chaptarr, Audnexus, Tag ``title``).
        autor: Autor nach Vorrang (Chaptarr, Audnexus, Tag ``album_artist``).
        sprecher: Audnexus ``narrators`` (nur bestätigte Ausgabe), sonst Chaptarr ``narratorNames``; nie aus Quelltags.
        serie: Nach :func:`waehle_serie` (Audnexus, Chaptarr, Album-Tag, Dateiname).
        serie_position: Position wie geliefert, nur wenn ``serie`` bekannt ist.
    """

    status: str
    quelle_name: str
    dateien: tuple[Datei, ...]
    asin: AsinWahl
    kapitel: KapitelWahl
    sprache: SprachWahl
    bibliothek: str
    relativ: str | None
    klaerung: tuple[str, ...]
    hinweise: tuple[str, ...]
    titel: str | None = None
    autor: str | None = None
    sprecher: str | None = None
    serie: str | None = None
    serie_position: str | None = None


def plan(eingabe: PlanEingabe) -> Any:
    """Erstellt den Plan für ein Buch: Kapitelquelle, Sprache, Zielpfad.

    Args:
        eingabe: Alle Eingaben; der Kern liest nichts anderes.

    Returns:
        Den Plan. Seine Serialisierung über
        :func:`hoerwerk.core.serialisierung.plan_json` ist der Vertrag (``schema: 1``).
    """
    dateien = analysiere(eingabe.ffprobe)
    dauer_ms = sum(d.dauer_ms for d in dateien)
    asin = waehle_asin(eingabe)
    # Unter den Kandidaten gilt die erste bestätigte ASIN (Nachtrag 26.11.: Chaptarr ``asin`` ≠ ``audibleASIN``,
    # DCC8); bestätigt keine, bleibt die erste.
    for herkunft, wert in asin_kandidaten(eingabe):
        if ausgabe_bestaetigt(_treffer(eingabe, "book", wert), _treffer(eingabe, "chapters", wert), dauer_ms):
            asin = dataclasses.replace(asin, wert=wert, herkunft=herkunft)
            break
    buch_an = _treffer(eingabe, "book", asin.wert)
    kapitel_an = _treffer(eingabe, "chapters", asin.wert)
    # Audnexus-Buchdaten nur für dieselbe Ausgabe: eine falsche ASIN im Tag (QualityLand → 2.0)
    # brächte sonst Titel, Serie und Sprache eines anderen Buchs (Vertrag A7, Live-Lauf 25.11.).
    bestaetigt = ausgabe_bestaetigt(buch_an, kapitel_an, dauer_ms)
    audible = buch_an[1] if buch_an and bestaetigt else {}
    ausgabe_hinweis = ("audible-ausgabe-abweichend",) if (buch_an or kapitel_an) and not bestaetigt else ()
    chaptarr = eingabe.chaptarr_buch or {}

    kapitel = waehle_kapitel(KapitelKontext(dateien=dateien, audible=kapitel_an))

    # Vorrang Titel/Autor: Chaptarr, Audnexus, Tags (Antwort 5); ``artist`` ist bei Audible der Sprecher.
    titel = _erster(chaptarr.get("title"), audible.get("title"), _erster_tag(dateien, "title"))
    autor = _erster(_autor_chaptarr(chaptarr), _autor_audnexus(audible), _erster_tag(dateien, "album_artist"))

    override = None
    if asin.wert is not None:
        override = eingabe.overrides.get(f"asin:{asin.wert}")
    if override is None and titel is not None and autor is not None:
        override = eingabe.overrides.get(f"titel:{autor}/{titel}")
    sprache = waehle_sprache(
        SprachKontext(
            override=override,
            audible=audible.get("language"),
            tag=_erster_tag(dateien, "language"),
            chaptarr=chaptarr.get("language"),
            ton=eingabe.ton,
        )
    )

    if kapitel.teile:
        wort = TEIL_WORT.get(sprache.wert, TEIL_WORT["german"])
        kapitel = dataclasses.replace(kapitel, liste=tuple(
            dataclasses.replace(k, titel=f"{wort} {n}") for k, n in zip(kapitel.liste, kapitel.teile)))
    elif "kapitel-titel-numerisch" in kapitel.hinweise:
        wort = KAPITEL_WORT.get(sprache.wert, KAPITEL_WORT["german"])
        kapitel = dataclasses.replace(kapitel, liste=tuple(
            dataclasses.replace(k, titel=f"{wort} {int(k.titel)}") for k in kapitel.liste))

    serie_name, serie_position, serie_hinweis = waehle_serie(audible, chaptarr, dateien, titel)
    ziel = zielpfad(autor, titel, serie_name, serie_position)

    klaerung = list(ziel.klaerung)
    if nummern := pruefe_nummernfolge(dateien):
        klaerung.append(nummern)
    if sprache.wert == "unbekannt":
        klaerung.append("sprache-unbekannt")
    elif sprache.wert == "andere":
        klaerung.append("sprache-andere")
    klaerung_t = _sortiert(tuple(klaerung))

    return Plan(
        status="klaerung" if klaerung_t else "geplant",
        quelle_name=eingabe.quelle_name,
        dateien=dateien,
        asin=asin,
        kapitel=kapitel,
        sprache=sprache,
        bibliothek="klaerung" if klaerung_t else BIBLIOTHEK[sprache.wert],
        relativ=ziel.relativ,
        klaerung=klaerung_t,
        hinweise=_sortiert(asin.hinweise, kapitel.hinweise, ziel.hinweise, ausgabe_hinweis, serie_hinweis,
                           ("sprache-aus-ton",) if sprache.quelle == "ton" else ()),
        titel=titel,
        autor=autor,
        sprecher=_erster(_sprecher_audnexus(audible), _sprecher_chaptarr(chaptarr)),
        serie=serie_name,
        serie_position=serie_position,
    )


def waehle_serie(
    audible: Mapping[str, Any], chaptarr: Mapping[str, Any], dateien: tuple[Datei, ...], titel: str | None
) -> tuple[str | None, str | None, tuple[str, ...]]:
    """Serie und Position, erste passende Quelle gewinnt (Nachtrag 26.11.).

    Audnexus (nur bestätigte Ausgabe) → Chaptarr ``seriesTitle`` → Album-Tag, wenn sein Titelteil dem Plan-Titel
    entspricht → Dateiname der ersten Datei. Die drei Rückfälle tragen DCC2: Audnexus kennt die ASIN nicht, Album-Tag
    und Dateiname nennen die Serie.

    Args:
        audible: Audnexus-Buchdaten der bestätigten Ausgabe oder ``{}``.
        chaptarr: Chaptarr-Buchdaten oder ``{}``.
        dateien: Die analysierten Dateien.
        titel: Titel nach Vorrang; ohne ihn zählt der Album-Tag nicht.

    Returns:
        ``(Name, Position, Hinweise)``; ``(None, None, ())`` ohne Serie. Hinweis ``serie-aus-<quelle>`` außer bei
        Audnexus.
    """
    serie = audible.get("seriesPrimary")
    if isinstance(serie, Mapping) and (name := _text(serie.get("name"))):
        pos = serie.get("position")
        return name, _text(str(pos)) if pos is not None else None, ()
    if isinstance(st := chaptarr.get("seriesTitle"), str) and (m := _SERIE_CHAPTARR.match(st)):
        return m.group("name").strip(), m.group("nr"), ("serie-aus-chaptarr",)
    album = _erster_tag(dateien, "album")
    if album and titel and (m := _SERIE_ALBUM.match(album.strip())) \
            and m.group("titel").strip().casefold() == titel.casefold():
        return m.group("name").strip(), m.group("nr"), ("serie-aus-album",)
    if dateien and (m := _SERIE_DATEI.search(dateien[0].name)):
        return m.group("name").strip(), m.group("nr"), ("serie-aus-dateiname",)
    return None, None, ()


def _text(wert: Any) -> str | None:
    return wert.strip() if isinstance(wert, str) and wert.strip() else None


def _gueltige_asin(wert: Any) -> str | None:
    w = _text(wert)
    return w if w and ASIN_FORM.match(w) else None


def waehle_asin(eingabe: PlanEingabe) -> AsinWahl:
    """Bestimmt die ASIN: ``--asin``, dann Chaptarr (``asin``/``audibleASIN``), dann Tag ``asin``.

    Die Shell ruft das vor der Audnexus-Abfrage auf, damit der Vorrang nur hier steht.

    Args:
        eingabe: Die Planeingabe; ``audnexus`` wird nicht gelesen.

    Returns:
        Die ASIN mit Herkunft; ``asin-widerspruch`` als Hinweis, wenn Quellen verschiedene nennen.
    """
    kandidaten = _alle_kandidaten(eingabe)
    if not kandidaten:
        return AsinWahl(wert=None, herkunft="keine")
    hinweise = ("asin-widerspruch",) if len({w.upper() for _, w in kandidaten}) > 1 else ()
    herkunft, wert = kandidaten[0]
    return AsinWahl(wert=wert, herkunft=herkunft, hinweise=hinweise)


def _alle_kandidaten(eingabe: PlanEingabe) -> list[tuple[str, str]]:
    buch = eingabe.chaptarr_buch or {}
    kandidaten: list[tuple[str, str]] = []
    if _text(eingabe.asin_override):
        kandidaten.append(("override", eingabe.asin_override.strip()))
    for feld in ("asin", "audibleASIN"):
        if w := _gueltige_asin(buch.get(feld)):
            kandidaten.append(("chaptarr", w))
    for d in analysiere(eingabe.ffprobe):
        if w := _gueltige_asin(d.tag("asin")):
            kandidaten.append(("tag", w))
    return kandidaten


def asin_kandidaten(eingabe: PlanEingabe) -> tuple[tuple[str, str], ...]:
    """Alle ASIN-Kandidaten als ``(Herkunft, ASIN)`` in Vorrang-Reihenfolge, je ASIN nur der erste Eintrag.

    Die Shell fragt Audnexus für jeden; :func:`plan` nimmt den ersten, den Audnexus bestätigt.

    Args:
        eingabe: Die Planeingabe; ``audnexus`` wird nicht gelesen.

    Returns:
        Die Kandidaten, leer ohne jede ASIN.
    """
    gesehen: set[str] = set()
    aus: list[tuple[str, str]] = []
    for herkunft, wert in _alle_kandidaten(eingabe):
        if wert.upper() not in gesehen:
            gesehen.add(wert.upper())
            aus.append((herkunft, wert))
    return tuple(aus)


def ausgabe_bestaetigt(
    buch_an: tuple[str, Mapping[str, Any]] | None,
    kapitel_an: tuple[str, Mapping[str, Any]] | None,
    dauer_ms: int,
) -> bool:
    """Prüft, ob die Audnexus-Antworten zur selben Ausgabe gehören wie die Datei (Vertrag A7).

    Vorrang hat die Kapitel-Antwort (``runtimeLengthMs``, Toleranz wie OD-3); nur ohne sie zählt die
    Buchlaufzeit (``runtimeLengthMin``, Toleranz plus eine Minute Rundung).

    Args:
        buch_an: ``(Region, Körper)`` der Buch-Antwort oder ``None``.
        kapitel_an: ``(Region, Körper)`` der Kapitel-Antwort oder ``None``.
        dauer_ms: Summe der Dateilaufzeiten.

    Returns:
        ``True`` nur, wenn eine Laufzeit vorliegt und passt.
    """
    if kapitel_an is not None:
        lz = kapitel_an[1].get("runtimeLengthMs")
        if isinstance(lz, int) and not isinstance(lz, bool):
            return abs(lz - dauer_ms) <= TOLERANZ_MS
    if buch_an is not None:
        minuten = buch_an[1].get("runtimeLengthMin")
        if isinstance(minuten, int) and not isinstance(minuten, bool):
            return abs(minuten * 60_000 - dauer_ms) <= TOLERANZ_BUCH_MS
    return False


def _treffer(eingabe: PlanEingabe, art: str, asin: str | None) -> tuple[str, Mapping[str, Any]] | None:
    """Erste Region (in ``eingabe.regionen``) mit einer Antwort ohne ``error``."""
    if asin is None:
        return None
    index: dict[tuple[str, str, str], AudnexusAntwort] = {}
    for a in eingabe.audnexus:
        index.setdefault((a.art, a.asin, a.region), a)
    for region in eingabe.regionen:
        a = index.get((art, asin, region))
        if a is not None and isinstance(a.body, Mapping) and not a.body.get("error"):
            return region, a.body
    return None


def _erster(*werte: Any) -> str | None:
    for w in werte:
        if t := _text(w):
            return t
    return None


def _erster_tag(dateien: tuple[Datei, ...], schluessel: str) -> str | None:
    for d in dateien:
        if (w := d.tag(schluessel)) is not None:
            return w
    return None


def _autor_audnexus(buch: Mapping[str, Any]) -> Any:
    autoren = buch.get("authors")
    if isinstance(autoren, list) and autoren and isinstance(autoren[0], Mapping):
        return autoren[0].get("name")
    return None


def _sprecher_audnexus(buch: Mapping[str, Any]) -> str | None:
    namen = buch.get("narrators")
    if not isinstance(namen, list):
        return None
    return _erster(", ".join(t for n in namen if isinstance(n, Mapping) and (t := _text(n.get("name")))))


def _sprecher_chaptarr(buch: Mapping[str, Any]) -> str | None:
    # Chaptarr liefert ``narratorNames`` als Liste; eine Zeichenkette wird ebenso angenommen.
    namen = buch.get("narratorNames")
    if isinstance(namen, list):
        return _erster(", ".join(t for n in namen if (t := _text(n))))
    return _text(namen)


def _autor_chaptarr(buch: Mapping[str, Any]) -> Any:
    autor = buch.get("author")
    return autor.get("authorName") if isinstance(autor, Mapping) else None


def _sortiert(*gruppen: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({x for g in gruppen for x in g}))


def plan_fehler(eingabe: PlanEingabe, grund: str) -> Plan:
    """Plan mit Status ``fehler`` für ein Buch, dessen Eingaben unvollständig blieben.

    Die Shell ruft das bei einem Laufzeitfehler (ffprobe, Audnexus) auf. Nichts wird
    entschieden: keine Kapitel, Sprache unbekannt, kein Zielpfad.

    Args:
        eingabe: Was bis zum Fehler gesammelt war.
        grund: Kennung wie ``fehler-audnexus`` oder ``fehler-ffprobe``, landet in ``hinweise``.

    Returns:
        Den Fehlerplan.
    """
    return Plan(
        status="fehler",
        quelle_name=eingabe.quelle_name,
        dateien=analysiere(eingabe.ffprobe),
        asin=waehle_asin(eingabe),
        kapitel=KapitelWahl(quelle="keine", begruendung=grund, liste=()),
        sprache=SprachWahl(wert="unbekannt", quelle="keine", roh=None),
        bibliothek="klaerung",
        relativ=None,
        klaerung=(),
        hinweise=(grund,),
    )


def braucht_ton(eingabe: PlanEingabe) -> bool:
    """Ob die Shell hineinhören soll (RFC-180 Phase 4, Vertrag: Stub).

    Wahr genau dann, wenn ``eingabe.ton is None``, ``plan(eingabe).sprache.quelle == "keine"`` (Regeln 0–3 lieferten
    nichts) und die Gesamtlaufzeit größer 0 ist. Mit gesetztem ``ton`` immer falsch, auch bei Enthaltung: Die Shell
    reichert höchstens einmal an.
    """
    # Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
    if eingabe.ton is not None:
        return False
    p = plan(eingabe)
    return p.sprache.quelle == "keine" and sum(d.dauer_ms for d in p.dateien) > 0
