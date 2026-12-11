"""Chaptarr-Webhook → Auftrag, als reine Funktion (RFC-180 Phase 3, Vertrag: Stub).

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping

from hoerwerk.core.plan import Plan

#: Ereignistyp von ``OnReleaseImport`` (``WebhookImportPayload.cs``); alles andere (``Test``, ``Grab``) wird ignoriert.
EREIGNIS_IMPORT = "Download"


@dataclass(frozen=True)
class Auftrag:
    """Ein Bauauftrag aus einem Chaptarr-Import.

    Attributes:
        schluessel: 12 Hex-Zeichen, SHA-256 über ``book.id`` und die sortierten, **abgebildeten** Pfade
            (Idempotenz am Eingang, M5). Zugleich die Fall-ID, falls der Auftrag in die Klärung geht.
        buch_id: ``book.id`` aus dem Payload.
        titel: ``book.title`` aus dem Payload (nur zur Anzeige).
        dateien: Pfade der importierten Dateien, schon auf die Sicht von hoerwerk abgebildet, sortiert.
    """

    schluessel: str
    buch_id: int
    titel: str
    dateien: tuple[str, ...]


def auftrag_aus_payload(
    payload: Mapping[str, Any], pfad_abbildung: tuple[tuple[str, str], ...] = ()
) -> Auftrag | None:
    """Liest einen Chaptarr-Webhook (``OnReleaseImport``).

    Args:
        payload: JSON-Körper des Webhooks (Feldform: ``docs/internal/research/README.md``, „Fakten für Phase 3“).
        pfad_abbildung: ``(Präfix in Chaptarrs Sicht, Präfix in hoerwerks Sicht)``-Paare; das erste passende gilt.

    Returns:
        Den Auftrag, oder ``None`` bei ``eventType`` ≠ ``Download`` (etwa ``Test``) und bei leeren ``bookFiles``.

    Raises:
        ValueError: Payload ohne ``book.id`` oder mit unlesbaren Pfaden.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("Payload ist kein JSON-Objekt")
    if payload.get("eventType") != EREIGNIS_IMPORT:
        return None
    buch = payload.get("book")
    buch_id = buch.get("id") if isinstance(buch, Mapping) else None
    # ``bool`` ist in Python ein ``int``; ``true`` als Buch-ID wäre ein kaputter Payload, kein Buch 1.
    if not isinstance(buch_id, int) or isinstance(buch_id, bool):
        raise ValueError("Payload ohne book.id")
    roh = payload.get("bookFiles")
    if roh is None:
        roh = []
    if not isinstance(roh, list):
        raise ValueError("bookFiles ist keine Liste")
    pfade = []
    for eintrag in roh:
        pfad = eintrag.get("path") if isinstance(eintrag, Mapping) else None
        if not isinstance(pfad, str) or not pfad.startswith("/") or "\x00" in pfad:
            raise ValueError(f"bookFiles: unlesbarer Pfad {pfad!r}")
        pfade.append(bilde_ab(pfad, pfad_abbildung))
    if not pfade:
        return None
    dateien = tuple(sorted(set(pfade)))
    titel = buch.get("title")
    return Auftrag(schluessel=auftrag_schluessel(buch_id, dateien), buch_id=buch_id,
                   titel=titel if isinstance(titel, str) else "", dateien=dateien)


def bilde_ab(pfad: str, pfad_abbildung: tuple[tuple[str, str], ...]) -> str:
    """Bildet einen Pfad aus Chaptarrs Sicht auf hoerwerks Sicht ab; das erste passende Präfix gilt.

    Ein Präfix passt nur an einer Pfadgrenze: ``/a/b`` passt auf ``/a/b/c``, nicht auf ``/a/bc``.

    Args:
        pfad: Absoluter Pfad, wie Chaptarr ihn meldet.
        pfad_abbildung: ``(Chaptarr-Präfix, hoerwerk-Präfix)``-Paare.

    Returns:
        Den abgebildeten Pfad, oder ``pfad`` unverändert, wenn kein Präfix passt.
    """
    for von, nach in pfad_abbildung:
        von = von.rstrip("/")
        if pfad == von or pfad.startswith(von + "/"):
            return nach.rstrip("/") + pfad[len(von):]
    return pfad


def auftrag_schluessel(buch_id: int, dateien: tuple[str, ...]) -> str:
    """Auftragsschlüssel: SHA-256 über Buch-ID und sortierte Pfade, gekürzt auf 12 Hexziffern.

    Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5

    Nicht über ``downloadId`` oder Zeitpunkt: Eine zweite Zustellung desselben Imports trägt dieselben Pfade, und
    nur daran ist sie zu erkennen (RFC §3.1). 12 Hexziffern sind 48 Bit; bei wenigen tausend Aufträgen ist
    eine Kollision vernachlässigbar, und die Fall-ID bleibt tippbar.

    Args:
        buch_id: Chaptarr-Buch-ID.
        dateien: Abgebildete Pfade.

    Returns:
        12 Hexziffern.
    """
    kanonisch = json.dumps({"buch_id": buch_id, "dateien": sorted(dateien)}, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(kanonisch.encode("utf-8")).hexdigest()[:12]


def override_schluessel(p: Plan) -> str | None:
    """Der Schlüssel, unter dem Chris' Sprachantwort in ``overrides.json`` steht.

    Gleiche Rangfolge wie :func:`hoerwerk.core.plan.plan` beim Nachschlagen: ASIN vor Autor/Titel, damit eine
    Antwort beim nächsten Plan desselben Buchs greift (RFC §2: nie zweimal dieselbe Frage).

    Args:
        p: Der Plan des Buchs.

    Returns:
        ``"asin:<ASIN>"``, ``"titel:<Autor>/<Titel>"`` oder ``None``, wenn das Buch weder ASIN noch Autor und Titel hat.
    """
    if p.asin.wert is not None:
        return f"asin:{p.asin.wert}"
    if p.titel is not None and p.autor is not None:
        return f"titel:{p.autor}/{p.titel}"
    return None
