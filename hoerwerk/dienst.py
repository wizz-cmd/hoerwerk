"""Der Dienst von hoerwerk: Annahme, Abarbeitung, Klärung (RFC-180 Phase 3, Vertrag: Stub).

Vertrag (geprüft in ``tests/contract_p3/``):

- :func:`build_dienst` verdrahtet echte Datei-Adapter (Spool, Bibliotheks-Ablage, Klärungsordner, textfile-Metrik)
  mit den übergebenen HTTP-Ports (Chaptarr, ABS) und Audnexus. Der HTTP-Server (``hoerwerk serve``) ist ein dünner
  Adapter um :meth:`Dienst.nimm_an`; der Worker ruft :meth:`Dienst.arbeite_ab`.
- Zustand unter ``konfig.zustand``: Spool, Erledigt-Vermerke, ``overrides.json`` (JSON-Objekt, Form wie
  ``PlanEingabe.overrides``). Ein neuer :class:`Dienst` auf demselben Zustand sieht alle gespoolten Aufträge (I14).
- Ablage nur unter ``konfig.bibliotheken[<bibliothek>]``; Arbeitsordner ``<bibliothek>/.hoerwerk-arbeit/<schlüssel>/``
  mit ``lock.json`` = ``{"start": <epoch-Sekunden>}``. Belegtes Ziel wird nie ersetzt (I12) → Klärung ``ziel-belegt``.
- Klärungsfall: Ordner ``konfig.klaerung/<fall>/`` mit ``fall.json``, mindestens ``fall``, ``buch_id``, ``gruende``
  (Liste) und ``override_schluessel`` (``"asin:…"``/``"titel:…/…"`` oder null). Fall-ID = ``Auftrag.schluessel``.
- textfile ``konfig.textfile``: je offenem Fall eine Zeile ``hoerwerk_klaerung_offen{fall="<id>",…} 1``; ohne offene
  Fälle keine solche Zeile mit Wert 1. Atomar geschrieben.
- Rückmeldung an Chaptarr (``nicht_ueberwachen``) nur nach erfolgreicher Ablage (I13), danach oder davor der
  Scan der betroffenen ABS-Bibliothek (``scanne("audiobook"|"hoerbuecher")``).
"""

from __future__ import annotations

import collections
import contextlib
import fcntl
import functools
import json
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Protocol

from hoerwerk import __version__
from hoerwerk.adapters.bibliothek import BibliothekAblage
from hoerwerk.adapters.ffmpeg import FfmpegBauer
from hoerwerk.adapters.ffprobe import FfprobeAusgabeProber, FfprobeProber
from hoerwerk.adapters.klaerung import KlaerungsOrdner
from hoerwerk.adapters.prom_textfile import PromTextfile, metrik_text
from hoerwerk.adapters.spool import SPOOL_SCHEMA, JsonOrdner, Spool, schreibe_json_atomar
from hoerwerk.adapters.staging import sha256_datei
from hoerwerk.core.auftrag import Auftrag, auftrag_aus_payload, override_schluessel
from hoerwerk.core.model import TonBefund
from hoerwerk.core.plan import Plan
from hoerwerk.core.serialisierung import plan_json
from hoerwerk.core.ton import entscheide_ton
from hoerwerk.service import AUDIO_ENDUNGEN, BauErgebnis, baue_buch

#: Sprachen, die eine Antwort setzen darf; sie sind genau die Schlüssel von ``core.sprache.BIBLIOTHEK``.
ANTWORT_SPRACHEN = ("german", "english")

#: Befunde, nach denen ein späterer Versuch gelingen kann (Netz, Platte, Werkzeug). Alle anderen Befunde sind
#: Eigenschaften des Buchs (Prüfung, Kapitel hinter dem Ende) und gehen ohne Wiederholung in die Klärung.
VORUEBERGEHEND = frozenset({
    "fehler-audnexus", "fehler-ffprobe", "fehler-chaptarr", "ffmpeg-fehlgeschlagen", "ffprobe-ausgabe",
    "bibliothek-fehler", "quelle-unlesbar", "overrides-unlesbar",
})

#: Versuche je Auftrag bis zur Klärung mit Art ``fehler`` (Entwurf P3, Ablauf Schritt 5).
MAX_VERSUCHE = 3

#: Wartezeit nach dem n-ten gescheiterten Versuch.
WARTEZEITEN_S = (300.0, 1800.0)

#: Wartezeit bei ``bau-laeuft``. Zählt nicht als Versuch: Die Sperre wird nach ``sperre_max_alter_s`` übernommen,
#: drei schnelle Versuche davor würden einen Neustart nach hartem Abbruch in die Klärung schicken.
WARTEZEIT_SPERRE_S = 1800.0

#: Obergrenze der Wartezeit für ABS-Scan und Chaptarr-Rückmeldung. Die Ablage ist schon geschehen; diese
#: Schritte werden ohne Höchstzahl wiederholt, der Spool-Zähler der Metrik zeigt, dass etwas hängt.
WARTEZEIT_RUECKMELDUNG_MAX_S = 3600.0


def _stderr(meldung: str) -> None:
    print(f"hoerwerk: {meldung}", file=sys.stderr, flush=True)


# Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
class BuchQuelle(Protocol):
    """Chaptarr-Buchdaten (``GET /api/v1/book/{id}``)."""

    def hole_buch(self, buch_id: int) -> Mapping[str, Any]:
        """Liefert die Buchdaten; Feldform wie ``tests/contract/fixtures/chaptarr-book-1361.json``."""
        ...


class Rueckmeldung(Protocol):
    """Chaptarr-Rückmeldung (``PUT /api/v1/book/monitor`` mit ``monitored: false``)."""

    def nicht_ueberwachen(self, buch_id: int) -> None:
        """Setzt das Buch in Chaptarr auf „nicht überwacht“ (OD-1 = A)."""
        ...


class Bibliotheksscan(Protocol):
    """ABS-Scan (``POST /api/libraries/{id}/scan``)."""

    def scanne(self, bibliothek: str) -> None:
        """Lässt ABS die Bibliothek ``audiobook`` oder ``hoerbuecher`` neu einlesen."""
        ...


@dataclass(frozen=True)
class DienstKonfig:
    """Orte und Regeln des Dienstes.

    Attributes:
        zustand: Zustandsordner (Spool, Erledigt, ``overrides.json``).
        bibliotheken: ``{"audiobook": Pfad, "hoerbuecher": Pfad}``.
        klaerung: Klärungsordner.
        textfile: Pfad der ``.prom``-Datei für node_exporter.
        pfad_abbildung: wie bei :func:`hoerwerk.core.auftrag.auftrag_aus_payload`.
        sperre_max_alter_s: Ab diesem Alter wird eine Sperre übernommen (7 h: 6 h Bau-Timeout + 1 h).
        jetzt: Uhr (epoch-Sekunden); Tests setzen sie.
        regionen: Audnexus-Regionen.
    """

    zustand: Path
    bibliotheken: Mapping[str, Path]
    klaerung: Path
    textfile: Path
    pfad_abbildung: tuple[tuple[str, str], ...] = ()
    sperre_max_alter_s: float = 7 * 3600
    jetzt: Callable[[], float] = field(default=lambda: 0.0)
    regionen: tuple[str, ...] = ("de", "us", "uk")


class Dienst:
    """Annahme, Abarbeitung und Klärung; eine Instanz je Prozess, ein Worker."""

    # Pattern: Guaranteed Delivery — https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html — ARCHITECTURE.md#m6
    # Pattern: Dead Letter Channel — https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html — ARCHITECTURE.md#m7
    # Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5

    def __init__(self, konfig: DienstKonfig, *, spool: Spool, erledigt: JsonOrdner, klaerung: KlaerungsOrdner,
                 metrik: PromTextfile, buchquelle: BuchQuelle, rueckmeldung: Rueckmeldung,
                 bibliotheksscan: Bibliotheksscan, baue: Callable[..., BauErgebnis],
                 melde: Callable[[str], None] = _stderr) -> None:
        """Verdrahtet die Adapter; :func:`build_dienst` ist der übliche Weg.

        Jeder Zustandswechsel schreibt zuerst das neue Ziel (Klärungsfall, Erledigt-Vermerk) und entfernt dann den
        Spool-Eintrag. Wer dazwischen fragt, findet den Auftrag deshalb immer an mindestens einer Stelle
        (:meth:`nimm_an` antwortet ``bekannt``), und ein Abbruch dazwischen wiederholt höchstens einen Schritt.

        Args:
            konfig: Orte und Regeln.
            spool: Warteschlange.
            erledigt: Erledigt-Vermerke je Auftragsschlüssel.
            klaerung: Klärungsordner.
            metrik: textfile für node_exporter.
            buchquelle: Chaptarr lesen.
            rueckmeldung: Chaptarr zurückmelden.
            bibliotheksscan: ABS-Scan.
            baue: :func:`hoerwerk.service.baue_buch` mit gebundenen Adaptern; Aufruf
                ``baue(quelle_name, dateien, chaptarr_buch=…, overrides=…)``.
            melde: Nimmt Betriebsmeldungen entgegen (stderr → ``docker logs``).
        """
        self.konfig = konfig
        self.spool = spool
        self.erledigt = erledigt
        self.klaerung = klaerung
        self.metrik = metrik
        self.buchquelle = buchquelle
        self.rueckmeldung = rueckmeldung
        self.bibliotheksscan = bibliotheksscan
        self.baue = baue
        self.melde = melde
        #: Wird bei jedem neuen Auftrag gesetzt; der Worker wartet darauf statt auf das nächste Intervall.
        self.eingereiht = threading.Event()
        #: Letzter Fehler beim Schreiben der Metrik oder ``None``; ``/healthz`` meldet ihn.
        self.metrik_fehler: str | None = None
        self._sperre = threading.RLock()
        self._zaehler: collections.Counter[str] | None = None
        self._letzter_lauf = 0.0
        #: Regel 4 seit Prozessstart (RFC-180 Phase 4): Sekunden und Enthaltungen je Grund, für die Metrik.
        self._ton_sekunden = 0.0
        self._ton_enthaltungen: collections.Counter[str] = collections.Counter()

    @property
    def _overrides_pfad(self) -> Path:
        return self.konfig.zustand / "overrides.json"

    def nimm_an(self, payload: Mapping[str, Any]) -> tuple[int, str]:
        """Nimmt einen Webhook an; der Auftrag liegt im Spool, **bevor** geantwortet wird (I14).

        Returns:
            ``(202, "angenommen")`` für einen neuen Auftrag; ``(200, "bekannt")``, wenn derselbe Auftragsschlüssel
            schon im Spool, erledigt oder in Klärung ist; ``(200, "ignoriert")`` für andere Ereignisse;
            ``(400, <Grund>)`` für unlesbare Payloads.
        """
        # Spool nicht beschreibbar: ``OSError`` geht durch, der HTTP-Adapter antwortet 503 und Chaptarr sieht es.
        try:
            a = auftrag_aus_payload(payload, self.konfig.pfad_abbildung)
        except ValueError as e:
            return 400, str(e)
        if a is None:
            return 200, "ignoriert"
        with self._sperre:
            if self._bekannt(a.schluessel):
                return 200, "bekannt"
            self._reihe_ein(a)
        self.melde(f"{a.schluessel} angenommen: Buch {a.buch_id} {a.titel!r}, {len(a.dateien)} Datei(en)")
        return 202, "angenommen"

    def _bekannt(self, schluessel: str) -> bool:
        # Reihenfolge wie die Zustandswechsel (Spool zuletzt entfernt): Wer den Spool leer findet,
        # findet danach Klärung oder Vermerk.
        return self.spool.hat(schluessel) or self.klaerung.hat(schluessel) or self.erledigt.hat(schluessel)

    def _reihe_ein(self, a: Auftrag) -> None:
        jetzt = self.konfig.jetzt()
        self.spool.schreibe(a.schluessel, {
            "schema": SPOOL_SCHEMA, "auftrag": _auftrag_dict(a), "eingang": jetzt, "naechster": jetzt,
            "versuche": 0, "stufe": "neu",
        })
        self.eingereiht.set()
        self._schreibe_metrik()

    def arbeite_ab(self) -> list[str]:
        """Arbeitet alle gespoolten Aufträge ab (FIFO), synchron.

        Returns:
            Je Auftrag ein Ergebnis: ``abgelegt`` | ``uebersprungen`` | ``klaerung`` | ``fehler``.
        """
        # ``fehler`` heißt: Der Auftrag bleibt im Spool und wird nach einer Wartezeit wiederholt.
        ergebnisse = []
        for eintrag in self.spool.faellige(self.konfig.jetzt()):
            try:
                a = _auftrag(eintrag["auftrag"])
            except (KeyError, TypeError, ValueError) as e:
                self.melde(f"Spool-Eintrag unlesbar, übergangen: {e}")
                continue
            ergebnis = self._verarbeite(a, eintrag)
            self.melde(f"{a.schluessel} {a.titel!r}: {ergebnis}")
            ergebnisse.append(ergebnis)
        self._letzter_lauf = self.konfig.jetzt()
        self._schreibe_metrik()
        return ergebnisse

    def _verarbeite(self, a: Auftrag, eintrag: dict[str, Any]) -> str:
        """Ein Auftrag, ab der Stufe, die sein Spool-Eintrag nennt.

        Pattern: Dead Letter Channel — https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html — ARCHITECTURE.md#m7
        """
        if eintrag.get("stufe", "neu") != "neu":
            return self._melde_zurueck(a, eintrag)
        quellen = tuple(Path(d) for d in a.dateien)
        if befund := self._pruefe_quellen(quellen):
            return self._zur_klaerung(a, "fehler", befund, None)
        try:
            buch = self.buchquelle.hole_buch(a.buch_id)
        except Exception as e:  # Port-Grenze: jeder Ausfall von Chaptarr ist ein späterer Versuch
            self.melde(f"{a.schluessel}: Chaptarr: {e}")
            return self._spaeter(a, eintrag, ("fehler-chaptarr",), None)
        try:
            overrides = self._lade_overrides()
        except (OSError, ValueError) as e:
            # Ohne die Antworten käme eine schon beantwortete Frage zurück (RFC §2); lieber warten.
            self.melde(f"{self._overrides_pfad}: {e}")
            return self._spaeter(a, eintrag, ("overrides-unlesbar",), None)

        audio = tuple(q for q in quellen if q.suffix.casefold() in AUDIO_ENDUNGEN)
        e = self.baue(os.path.commonpath([str(q.parent) for q in audio]), audio, chaptarr_buch=buch,
                      overrides=overrides)
        if e.status in ("gebaut", "uebersprungen") and e.plan is not None:
            eintrag = {**eintrag, "stufe": "abgelegt", "ergebnis": "abgelegt" if e.status == "gebaut" else
                       "uebersprungen", "bibliothek": e.plan.bibliothek, "ausgabe": e.ausgabe,
                       "bau_schluessel": e.schluessel, "versuche": 0}
            self.spool.schreibe(a.schluessel, eintrag)
            return self._melde_zurueck(a, eintrag)
        if e.status == "nicht-gebaut":
            return self._zur_klaerung(a, "klaerung", e.befund, e.plan)
        if {"ziel-belegt", "ordner-konflikt"} & set(e.befund):
            return self._zur_klaerung(a, "konflikt", e.befund, e.plan)
        if "bau-laeuft" in e.befund:
            return self._spaeter(a, eintrag, e.befund, e.plan, zaehlt=False)
        if set(e.befund) & VORUEBERGEHEND:
            return self._spaeter(a, eintrag, e.befund, e.plan)
        return self._zur_klaerung(a, "fehler", e.befund, e.plan)

    def _pruefe_quellen(self, quellen: tuple[Path, ...]) -> tuple[str, ...]:
        """Befunde, die vor jedem Zugriff feststehen; leer, wenn gebaut werden darf."""
        if any("\n" in str(q) or "\r" in str(q) for q in quellen):
            return ("dateiname-zeilenumbruch",)  # die Concat-Liste ist zeilenbasiert
        geschuetzt = [Path(p).absolute() for p in (*self.konfig.bibliotheken.values(), self.konfig.klaerung)]
        if any(q.absolute().is_relative_to(g) for q in quellen for g in geschuetzt):
            return ("quelle-in-bibliothek",)  # wie I6: nie aus dem Ort bauen, in den abgelegt wird
        if not any(q.suffix.casefold() in AUDIO_ENDUNGEN for q in quellen):
            return ("keine-audiodatei",)
        return ()

    def _spaeter(self, a: Auftrag, eintrag: dict[str, Any], befund: tuple[str, ...], plan: Plan | None, *,
                 zaehlt: bool = True) -> str:
        versuche = int(eintrag.get("versuche", 0)) + (1 if zaehlt else 0)
        if zaehlt and versuche >= MAX_VERSUCHE:
            return self._zur_klaerung(a, "fehler", befund, plan)
        warte = WARTEZEITEN_S[min(versuche, len(WARTEZEITEN_S)) - 1] if zaehlt else WARTEZEIT_SPERRE_S
        self.spool.schreibe(a.schluessel, {**eintrag, "versuche": versuche, "letzter_befund": list(befund),
                                           "naechster": self.konfig.jetzt() + warte})
        return "fehler"

    def _zur_klaerung(self, a: Auftrag, art: str, gruende: tuple[str, ...], plan: Plan | None) -> str:
        """Legt den Fall an, dann erst verlässt der Auftrag den Spool. Chaptarr bleibt überwacht (I13)."""
        fall = {
            "fall": a.schluessel, "buch_id": a.buch_id, "titel": a.titel, "art": art,
            "gruende": sorted(set(gruende)), "override_schluessel": override_schluessel(plan) if plan else None,
            "auftrag": _auftrag_dict(a), "plan": json.loads(plan_json(plan)) if plan else None,
            "angelegt": self.konfig.jetzt(),
            "antwort": {"sprache": f"hoerwerk antwort {a.schluessel} german|english",
                        "neu": f"hoerwerk neu {a.schluessel}"},
        }
        self.klaerung.lege_an(fall, a.dateien)
        self.spool.entferne(a.schluessel)
        return "klaerung"

    def _melde_zurueck(self, a: Auftrag, eintrag: dict[str, Any]) -> str:
        """Nach der Ablage: ABS-Scan, dann Chaptarr „nicht überwacht“ (I13), dann der Vermerk."""
        if eintrag.get("stufe") == "abgelegt":
            try:
                self.bibliotheksscan.scanne(str(eintrag["bibliothek"]))
            except Exception as e:  # Port-Grenze: ABS-Ausfall macht die Ablage nicht ungültig
                self.melde(f"{a.schluessel}: ABS-Scan: {e}")
                return self._rueckmeldung_spaeter(a, eintrag)
            eintrag = {**eintrag, "stufe": "gescannt", "versuche": 0}
            self.spool.schreibe(a.schluessel, eintrag)
        try:
            self.rueckmeldung.nicht_ueberwachen(a.buch_id)
        except Exception as e:  # Port-Grenze
            self.melde(f"{a.schluessel}: Chaptarr-Rückmeldung: {e}")
            return self._rueckmeldung_spaeter(a, eintrag)
        ergebnis = str(eintrag.get("ergebnis", "abgelegt"))
        self.erledigt.schreibe(a.schluessel, {
            "schema": SPOOL_SCHEMA, "auftrag": _auftrag_dict(a), "ergebnis": ergebnis,
            "bibliothek": eintrag.get("bibliothek"), "ausgabe": eintrag.get("ausgabe"),
            "bau_schluessel": eintrag.get("bau_schluessel"), "erledigt": self.konfig.jetzt(),
        })
        self._zaehle(ergebnis)
        self.klaerung.entferne(a.schluessel)
        self.spool.entferne(a.schluessel)
        return ergebnis

    def _rueckmeldung_spaeter(self, a: Auftrag, eintrag: dict[str, Any]) -> str:
        versuche = int(eintrag.get("versuche", 0)) + 1
        warte = min(WARTEZEITEN_S[0] * 2 ** (versuche - 1), WARTEZEIT_RUECKMELDUNG_MAX_S)
        self.spool.schreibe(a.schluessel, {**eintrag, "versuche": versuche,
                                           "naechster": self.konfig.jetzt() + warte})
        return "fehler"

    def faelle(self) -> list[dict[str, Any]]:
        """Offene Klärungsfälle (Inhalt der ``fall.json``), nach Fall-ID sortiert."""
        return sorted(self.klaerung.liste(), key=lambda f: str(f.get("fall")))

    def antwort(self, fall: str, sprache: str) -> None:
        """Chris' Antwort: schreibt den Override des Falls nach ``overrides.json`` und reiht den Fall neu ein.

        Raises:
            ValueError: ``sprache`` nicht ``german``/``english``, oder der Fall hat keinen Override-Schlüssel.
            KeyError: unbekannter Fall.
        """
        if sprache not in ANTWORT_SPRACHEN:
            raise ValueError(f"Sprache {sprache!r}: erwartet {' oder '.join(ANTWORT_SPRACHEN)}")
        f = self.klaerung.lade(fall)
        schluessel = f.get("override_schluessel")
        if not isinstance(schluessel, str) or not schluessel:
            raise ValueError(f"Fall {fall}: kein Override-Schlüssel (weder ASIN noch Autor und Titel); "
                             f"nach Korrektur in Chaptarr: hoerwerk neu {fall}")
        with self._overrides_gesperrt():
            overrides = self._lade_overrides()
            overrides[schluessel] = sprache
            self.konfig.zustand.mkdir(parents=True, exist_ok=True)
            schreibe_json_atomar(self._overrides_pfad, overrides)
        self.melde(f"{fall}: Antwort {schluessel} = {sprache}")
        self._reihe_ein(_auftrag(f["auftrag"]))

    def neu(self, fall: str) -> None:
        """Reiht einen Fall ohne Override neu ein (nach einer Korrektur durch Chris).

        Raises:
            KeyError: unbekannter Fall.
        """
        f = self.klaerung.lade(fall)
        self.melde(f"{fall}: neu eingereiht")
        self._reihe_ein(_auftrag(f["auftrag"]))

    def _lade_overrides(self) -> dict[str, str]:
        """Liest ``overrides.json``; fehlt sie, gibt es noch keine Antworten.

        Raises:
            OSError: unlesbar.
            ValueError: kein JSON-Objekt aus Zeichenketten.
        """
        try:
            text = self._overrides_pfad.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        d = json.loads(text)
        if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
            raise ValueError("overrides.json: erwartet ein JSON-Objekt aus Zeichenketten")
        return d

    @contextlib.contextmanager
    def _overrides_gesperrt(self) -> Iterator[None]:
        # ``antwort`` läuft als eigener CLI-Prozess neben dem Dienst; zwei Antworten zugleich dürfen sich
        # nicht gegenseitig überschreiben (lesen, ändern, schreiben).
        self.konfig.zustand.mkdir(parents=True, exist_ok=True)
        with open(self.konfig.zustand / ".overrides.lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def _zaehle(self, ergebnis: str) -> None:
        with self._sperre:
            self._zaehler_laden()[ergebnis] += 1

    def zaehle_ton(self, sekunden: float, befund: TonBefund) -> None:
        """Verbucht einen Lauf von Regel 4 für die Metrik (``baue_buch(zaehle_ton=…)``).

        Args:
            sekunden: Dauer der Erkennung.
            befund: Ihr Befund; eine Enthaltung zählt unter der Ausfall-Kennung, sonst dem Grund der Entscheidung.
        """
        code, grund = entscheide_ton(befund)
        with self._sperre:
            self._ton_sekunden += sekunden
            if code is None:
                self._ton_enthaltungen[befund.fehler or grund] += 1

    def _zaehler_laden(self) -> collections.Counter[str]:
        # Einmal je Prozess aus den Vermerken, danach im Speicher: Der Worker schreibt die Metrik alle paar
        # Sekunden, und die Vermerke wachsen mit jedem Buch.
        if self._zaehler is None:
            self._zaehler = collections.Counter(str(v.get("ergebnis")) for v in self.erledigt.eintraege())
        return self._zaehler

    def _schreibe_metrik(self) -> None:
        """Schreibt die textfile-Metrik aus dem Zustand.

        Ein Fehler bricht keinen Auftrag ab; ``/healthz`` meldet ihn.
        """
        with self._sperre:
            try:
                self.metrik.schreibe(metrik_text(self.klaerung.liste(), self._zaehler_laden(), self.spool.anzahl(),
                                                 self._letzter_lauf, self._ton_sekunden, self._ton_enthaltungen))
                self.metrik_fehler = None
            except OSError as e:
                self.metrik_fehler = str(e)
                self.melde(f"Metrik {self.metrik.pfad}: {e}")


def _auftrag_dict(a: Auftrag) -> dict[str, Any]:
    return {"schluessel": a.schluessel, "buch_id": a.buch_id, "titel": a.titel, "dateien": list(a.dateien)}


def _auftrag(d: Mapping[str, Any]) -> Auftrag:
    return Auftrag(schluessel=str(d["schluessel"]), buch_id=int(d["buch_id"]), titel=str(d.get("titel", "")),
                   dateien=tuple(str(x) for x in d["dateien"]))


def bibliothekswurzel(bibliotheken: Mapping[str, Path]) -> Path:
    """Die gemeinsame Wurzel der Bibliotheken; ``BibliothekAblage`` legt unter ``<wurzel>/<bibliothek>/`` ab.

    Args:
        bibliotheken: ``{"audiobook": Pfad, "hoerbuecher": Pfad}``.

    Returns:
        Den gemeinsamen Elternordner.

    Raises:
        ValueError: Ein Ordner heißt nicht wie seine Bibliothek, oder die Ordner haben verschiedene Eltern.
    """
    if not bibliotheken:
        raise ValueError("keine Bibliotheken konfiguriert")
    eltern = set()
    for name, pfad in bibliotheken.items():
        if Path(pfad).name != name:
            raise ValueError(f"Bibliothek {name}: Ordner {pfad} muss {name} heißen")
        eltern.add(Path(pfad).parent)
    if len(eltern) != 1:
        raise ValueError(f"Bibliotheken müssen nebeneinander liegen: {sorted(map(str, eltern))}")
    return eltern.pop()


def build_dienst(
    konfig: DienstKonfig,
    *,
    buchquelle: BuchQuelle,
    rueckmeldung: Rueckmeldung,
    bibliotheksscan: Bibliotheksscan,
    audnexus: Any = None,
    tonerkenner: Any = None,
) -> Dienst:
    """Composition Root des Dienstes (M3): echte Datei-Adapter, übergebene HTTP-Ports.

    Args:
        konfig: Orte und Regeln.
        buchquelle: Chaptarr lesen.
        rueckmeldung: Chaptarr zurückmelden.
        bibliotheksscan: ABS-Scan.
        audnexus: ``AudnexusQuelle`` oder ``None`` (keine Audnexus-Abfrage).
        tonerkenner: ``Tonerkenner`` oder ``None`` (Regel 4 aus; RFC-180 Phase 4). Gereicht an ``baue_buch``.

    Returns:
        Den Dienst.
    """
    # Pattern: Composition Root — https://blog.ploeh.dk/2011/07/28/CompositionRoot/ — ARCHITECTURE.md#m3
    # ``ValueError`` aus ``bibliothekswurzel``, wenn die Bibliotheken nicht nebeneinander liegen.
    # Der Dienst legt nur über ``BibliothekAblage`` ab, nie über ``StagingDatei`` (I15).
    ablage = BibliothekAblage(bibliothekswurzel(konfig.bibliotheken), jetzt=konfig.jetzt,
                              sperre_max_alter_s=konfig.sperre_max_alter_s)
    dienst: Dienst | None = None

    def zaehle_ton(sekunden: float, befund: TonBefund) -> None:
        # Spät gebunden: ``baue`` entsteht vor dem Dienst, gerufen wird es erst aus ``arbeite_ab``.
        if dienst is not None:
            dienst.zaehle_ton(sekunden, befund)

    baue = functools.partial(
        baue_buch, prober=FfprobeProber(), audnexus=audnexus, bauer=FfmpegBauer(),
        ausgabe_prober=FfprobeAusgabeProber(), ablage=ablage, pruefsumme=sha256_datei, version=__version__,
        regionen=konfig.regionen, melde=_stderr, tonerkenner=tonerkenner, zaehle_ton=zaehle_ton,
    )
    dienst = Dienst(
        konfig, spool=Spool(konfig.zustand / "spool"), erledigt=JsonOrdner(konfig.zustand / "erledigt"),
        klaerung=KlaerungsOrdner(konfig.klaerung), metrik=PromTextfile(konfig.textfile), buchquelle=buchquelle,
        rueckmeldung=rueckmeldung, bibliotheksscan=bibliotheksscan, baue=baue,
    )
    return dienst
