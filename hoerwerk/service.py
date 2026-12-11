"""Imperative Shell: sammelt die Eingaben eines Buchs über die Ports und ruft den reinen Kern.

Phase 3 ruft :func:`plan_buch` und :func:`baue_buch` aus dem Webhook-Adapter auf; der Kern bleibt unberührt.

Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
"""

from __future__ import annotations

import dataclasses
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from hoerwerk.core.bauplan import bauplan
from hoerwerk.core.errors import AudnexusAusfall, BauFehler, Bedienfehler, ProbeFehler, TonAusfall
from hoerwerk.core.ffmpeg_args import argumente_cover, argumente_bau, concat_liste, ffmetadata_text
from hoerwerk.core.model import AUDIO_ENDUNGEN, REGIONEN_STANDARD, AudnexusAntwort, PlanEingabe, TonBefund
from hoerwerk.core.plan import Plan, asin_kandidaten, braucht_ton, plan, plan_fehler
from hoerwerk.core.ports import Ablage, AudnexusQuelle, AusgabeProber, Bauer, Prober, Tonerkenner
from hoerwerk.core.pruefung import pruefe_ausgabe
from hoerwerk.core.schluessel import bau_schluessel
from hoerwerk.core.ton import TON_FRIST_S, entscheide_ton, stichproben_stellen



def _ist_audio(p: Path) -> bool:
    # Versteckte Dateien (etwa „._x.m4b“ von macOS) sind keine Teile des Buchs.
    return p.is_file() and not p.name.startswith(".") and p.suffix.casefold() in AUDIO_ENDUNGEN


def finde_dateien(pfad: Path) -> tuple[Path, ...]:
    """Löst einen Buchpfad in seine Audiodateien auf, ohne etwas zu öffnen.

    Args:
        pfad: Eine Audiodatei oder ein Ordner mit Audiodateien direkt darin.

    Returns:
        Die Audiodateien (Reihenfolge ordnet der Kern).

    Raises:
        Bedienfehler: Pfad fehlt, ist keine Audiodatei oder ein Ordner ohne Audio direkt darin.
    """
    if pfad.is_dir():
        dateien = tuple(sorted(p for p in pfad.iterdir() if _ist_audio(p)))
        if not dateien:
            raise Bedienfehler(f"{pfad}: Ordner ohne Audiodateien direkt darin")
        return dateien
    if not pfad.exists():
        raise Bedienfehler(f"{pfad}: nicht vorhanden")
    if not _ist_audio(pfad):
        raise Bedienfehler(f"{pfad}: keine Audiodatei ({', '.join(sorted(AUDIO_ENDUNGEN))})")
    return (pfad,)


def sammle_eingabe(
    quelle_name: str,
    dateien: tuple[Path, ...],
    *,
    prober: Prober,
    audnexus: AudnexusQuelle | None,
    chaptarr_buch: Mapping[str, Any] | None = None,
    overrides: Mapping[str, str] | None = None,
    asin_override: str | None = None,
    regionen: tuple[str, ...] = REGIONEN_STANDARD,
    melde: Callable[[str], None] = lambda _: None,
) -> tuple[PlanEingabe, str | None]:
    """Sammelt die Eingaben eines Buchs: ffprobe je Datei, Audnexus je Region und Art.

    Getrennt von :func:`plan_buch`, damit der Bau dieselbe ``PlanEingabe`` (mit Rohprobes) hat wie der Plan.

    Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2

    Args: wie :func:`plan_buch`.

    Returns:
        ``(Eingabe, None)`` oder, nach einem Laufzeitfehler, ``(bis dahin Gesammeltes, Kennung)`` mit
        Kennung ``fehler-ffprobe`` oder ``fehler-audnexus``.
    """
    eingabe = PlanEingabe(
        quelle_name=quelle_name,
        ffprobe=(),
        chaptarr_buch=chaptarr_buch,
        overrides=dict(overrides or {}),
        asin_override=asin_override,
        regionen=regionen,
    )
    probes = []
    for d in dateien:
        try:
            probes.append(prober.probe(str(d)))
        except ProbeFehler as e:
            melde(str(e))
            return dataclasses.replace(eingabe, ffprobe=tuple(probes)), "fehler-ffprobe"
    eingabe = dataclasses.replace(eingabe, ffprobe=tuple(probes))

    # Jeder Kandidat wird gefragt; der Plan nimmt den ersten bestätigten (Nachtrag 26.11.).
    kandidaten = [w for _, w in asin_kandidaten(eingabe)]
    if audnexus is not None and kandidaten:
        antworten: list[AudnexusAntwort] = []
        try:
            for asin in kandidaten:
                for region in regionen:
                    for art in ("book", "chapters"):
                        antworten.append(audnexus.hole(art, asin, region))
        except AudnexusAusfall as e:
            melde(str(e))
            return eingabe, "fehler-audnexus"
        eingabe = dataclasses.replace(eingabe, audnexus=tuple(antworten))
    return eingabe, None


def plan_buch(
    quelle_name: str,
    dateien: tuple[Path, ...],
    *,
    prober: Prober,
    audnexus: AudnexusQuelle | None,
    chaptarr_buch: Mapping[str, Any] | None = None,
    overrides: Mapping[str, str] | None = None,
    asin_override: str | None = None,
    regionen: tuple[str, ...] = REGIONEN_STANDARD,
    melde: Callable[[str], None] = lambda _: None,
    tonerkenner: Tonerkenner | None = None,
) -> Plan:
    """Plant ein Buch: ffprobe je Datei, Audnexus je Region und Art, dann :func:`plan`.

    Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2

    Ein Laufzeitfehler bricht nur dieses Buch ab: Es bekommt einen Plan mit Status ``fehler``.

    Args:
        quelle_name: Name im Plan (Pfad wie angegeben).
        dateien: Audiodateien des Buchs.
        prober: ffprobe-Port.
        audnexus: Audnexus-Port oder ``None`` (``--audnexus aus``).
        chaptarr_buch: Chaptarr-Buchdaten oder ``None``.
        overrides: Sprach-Overrides.
        asin_override: ASIN von der Kommandozeile.
        regionen: Audnexus-Regionen in Rangfolge; alle werden abgefragt, der Kern wählt.
        melde: Nimmt Fehlermeldungen für stderr entgegen.
        tonerkenner: Regel 4 (Phase 4) oder ``None`` (``--ton aus``); gefragt über :func:`plane_mit_ton`.

    Returns:
        Den Plan.
    """
    eingabe, fehler = sammle_eingabe(
        quelle_name, dateien, prober=prober, audnexus=audnexus, chaptarr_buch=chaptarr_buch, overrides=overrides,
        asin_override=asin_override, regionen=regionen, melde=melde,
    )
    if fehler:
        return plan_fehler(eingabe, fehler)
    return plane_mit_ton(eingabe, tonerkenner, melde)[1]


@dataclasses.dataclass(frozen=True)
class BauErgebnis:
    """Ergebnis von :func:`baue_buch`; die CLI schreibt daraus die JSON-Zeile.

    Attributes:
        quelle: Pfad wie angegeben.
        status: ``gebaut``, ``uebersprungen``, ``nicht-gebaut`` oder ``fehler``.
        ausgabe: Absoluter Pfad der Ausgabe oder ``None``.
        schluessel: Bau-Schlüssel oder ``None`` (nicht so weit gekommen).
        befund: Kennungen: Klärungsgründe, Laufzeitfehler oder Prüfbefund.
        hinweise: Plan-Hinweise plus Bau-Hinweise.
        plan: Der Plan, aus dem gebaut wurde; der Dienst liest daraus Bibliothek und Override-Schlüssel
            (Phase 3). Die JSON-Zeile der CLI enthält ihn nicht.
    """

    quelle: str
    status: str
    ausgabe: str | None
    schluessel: str | None
    befund: tuple[str, ...]
    hinweise: tuple[str, ...]
    plan: Plan | None = dataclasses.field(default=None, compare=False, repr=False)


def baue_buch(
    quelle_name: str,
    dateien: tuple[Path, ...],
    *,
    prober: Prober,
    audnexus: AudnexusQuelle | None,
    bauer: Bauer,
    ausgabe_prober: AusgabeProber,
    ablage: Ablage,
    pruefsumme: Callable[[str], str],
    version: str,
    chaptarr_buch: Mapping[str, Any] | None = None,
    overrides: Mapping[str, str] | None = None,
    asin_override: str | None = None,
    regionen: tuple[str, ...] = REGIONEN_STANDARD,
    melde: Callable[[str], None] = lambda _: None,
    tonerkenner: Tonerkenner | None = None,
    zaehle_ton: Callable[[float, TonBefund], None] = lambda _s, _b: None,
) -> BauErgebnis:
    """Plant ein Buch und baut es, wenn es ``geplant`` ist, in die Ablage (Staging, Phase 2; Bibliothek, Phase 3).

    Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2
    Pattern: Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html — ARCHITECTURE.md#m5

    Bei ``klaerung`` oder ``fehler`` wird nichts geschrieben (I7). Gebaut wird im Arbeitsordner; die Ausgabe
    erreicht ihr Ziel nur nach bestandener Prüfung (I8), der Arbeitsordner verschwindet in jedem Fall.

    Args:
        quelle_name, dateien, prober, audnexus, chaptarr_buch, overrides, asin_override, regionen, melde, tonerkenner:
            wie :func:`plan_buch`; der Bau nutzt dieselbe angereicherte Eingabe wie der Plan.
        zaehle_ton: Bekommt Sekunden und Befund, wenn Regel 4 hineingehört hat (Metrik des Dienstes).
        bauer: ffmpeg-Port.
        ausgabe_prober: ffprobe-Port für die Ausgabe.
        ablage: Ablage-Port (``StagingDatei`` für ``build``, ``BibliothekAblage`` für den Dienst).
        pruefsumme: SHA-256 einer Quelldatei (wirft ``OSError``).
        version: Programmversion, geht in den Schlüssel.

    Returns:
        Das Ergebnis.
    """
    # Absolut, weil der Concat-Demuxer relative Pfade zur Liste im Arbeitsordner auflöst; nicht
    # ``resolve()``, weil ein Symlink-Name die Reihenfolge im Plan bestimmen darf.
    dateien = tuple(d.absolute() for d in dateien)
    eingabe, fehler = sammle_eingabe(
        quelle_name, dateien, prober=prober, audnexus=audnexus, chaptarr_buch=chaptarr_buch, overrides=overrides,
        asin_override=asin_override, regionen=regionen, melde=melde,
    )
    if fehler:
        p = plan_fehler(eingabe, fehler)
    else:
        t0 = time.monotonic()
        eingabe, p = plane_mit_ton(eingabe, tonerkenner, melde)
        if eingabe.ton is not None:  # ``sammle_eingabe`` setzt nie ``ton``: hier wurde eben hineingehört
            zaehle_ton(time.monotonic() - t0, eingabe.ton)

    def ergebnis(status: str, befund: tuple[str, ...] = (), hinweise: tuple[str, ...] = (),
                 ausgabe: str | None = None, schluessel: str | None = None) -> BauErgebnis:
        return BauErgebnis(quelle_name, status, ausgabe, schluessel, befund,
                           tuple(sorted(set(p.hinweise) | set(hinweise))), plan=p)

    if p.status == "fehler":
        return ergebnis("fehler", befund=(fehler or "fehler",))
    if p.status != "geplant":
        return ergebnis("nicht-gebaut", befund=p.klaerung)
    b = bauplan(eingabe, p)
    if b.befund:
        melde(f"{quelle_name}: nicht gebaut: {', '.join(b.befund)}")
        return ergebnis("fehler", befund=b.befund, hinweise=b.hinweise)
    try:
        summen = tuple(pruefsumme(q) for q in b.quellen)
    except OSError as e:
        melde(f"{quelle_name}: {e}")
        return ergebnis("fehler", befund=("quelle-unlesbar",), hinweise=b.hinweise)
    schluessel = bau_schluessel(b, summen, version)

    if (vorhanden := ablage.finde(schluessel)) is not None:
        return ergebnis("uebersprungen", hinweise=b.hinweise, ausgabe=vorhanden, schluessel=schluessel)

    try:
        arbeit = ablage.beginne(schluessel, p.bibliothek)
    except BauFehler as e:  # bau-laeuft: der Ordner gehört dem anderen Lauf, nicht verwerfen
        melde(f"{quelle_name}: {e}")
        return ergebnis("fehler", befund=(e.kennung,), hinweise=b.hinweise, schluessel=schluessel)
    try:
        liste = ablage.schreibe(arbeit, "liste.txt", concat_liste(b.quellen)) if len(b.quellen) > 1 else ""
        meta = ablage.schreibe(arbeit, "meta.ffmeta", ffmetadata_text(b))
        teil = str(Path(arbeit) / "ausgabe.m4b.part")
        bauer.baue(argumente_bau(b, liste, meta, teil))
        probe_aus, stderr = ausgabe_prober.pruefe(teil)
        befund = pruefe_ausgabe(b, probe_aus, stderr)
        if befund:
            ende = " | ".join(stderr.strip().splitlines()[-5:])
            melde(f"{quelle_name}: Prüfung: {', '.join(befund)}" + (f"; ffprobe: {ende}" if ende else ""))
            return ergebnis("fehler", befund=befund, hinweise=b.hinweise, schluessel=schluessel)
        beilagen: tuple[tuple[str, str], ...] = ()
        if b.cover is not None:
            # Cover als Datei neben der Ausgabe, nicht eingebettet (Chris 25.11.: A; ADR-002).
            cover_teil = str(Path(arbeit) / f"cover{b.cover[2]}")
            bauer.baue(argumente_cover(b, cover_teil))
            beilagen = ((cover_teil, f"{Path(b.ziel).parent}/cover{b.cover[2]}"),)
        ausgabe = ablage.veroeffentliche(schluessel, teil, b.ziel, beilagen)
    except BauFehler as e:
        melde(f"{quelle_name}: {e}")
        return ergebnis("fehler", befund=(e.kennung,), hinweise=b.hinweise, schluessel=schluessel)
    except ProbeFehler as e:
        melde(f"{quelle_name}: {e}")
        return ergebnis("fehler", befund=("ffprobe-ausgabe",), hinweise=b.hinweise, schluessel=schluessel)
    finally:
        ablage.verwerfe(schluessel)
    return ergebnis("gebaut", hinweise=b.hinweise, ausgabe=ausgabe, schluessel=schluessel)


def plane_mit_ton(
    eingabe: PlanEingabe,
    tonerkenner: Tonerkenner | None,
    melde: Callable[[str], None] = lambda _: None,
    uhr: Callable[[], float] = time.monotonic,
) -> tuple[PlanEingabe, Plan]:
    """Plant; fragt den Tonerkenner höchstens einmal, wenn :func:`braucht_ton` es verlangt (RFC-180 Phase 4, Vertrag: Stub).

    ``TonAusfall`` und jeder andere Fehler am Port werden zu ``TonBefund(stichproben=(), fehler=<kennung>)``
    (``TonAusfall.kennung``, sonst ``"tonerkenner"``) — Enthaltung, nie Abbruch. Danach wird mit der angereicherten
    Eingabe neu geplant. Kostenzeile über ``melde``: ``ton <quelle_name>: <s> s, <code|enthalten:grund>``.

    Pattern: Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell — ARCHITECTURE.md#m2

    Returns:
        ``(Eingabe mit ton oder unverändert, Plan dieser Eingabe)``. ``plan_buch`` und ``baue_buch`` nutzen sie, damit
        Plan und Bau dieselbe Eingabe sehen.
    """
    p = plan(eingabe)
    if tonerkenner is None or not braucht_ton(eingabe):
        return eingabe, p
    t0 = uhr()
    try:
        befund = tonerkenner.erkenne(stichproben_stellen(eingabe.ffprobe), TON_FRIST_S)
    except TonAusfall as e:
        befund = TonBefund(stichproben=(), fehler=e.kennung)
    except Exception:  # Port-Grenze: ein kaputter Erkenner ist eine Enthaltung, kein Abbruch (I18)
        befund = TonBefund(stichproben=(), fehler="tonerkenner")
    sekunden = uhr() - t0
    melde(f"ton {eingabe.quelle_name}: {sekunden:.1f} s, {ton_ergebnis(befund)}")
    eingabe = dataclasses.replace(eingabe, ton=befund)
    return eingabe, plan(eingabe)


def ton_ergebnis(befund: TonBefund) -> str:
    """Ergebnis eines Befunds für die Kostenzeile: der Code oder ``enthalten:<grund>``.

    Der Grund ist die Kennung des Ausfalls, sonst der Grund aus :func:`entscheide_ton` (``uneinig`` …).
    """
    code, grund = entscheide_ton(befund)
    if code is not None:
        return code
    return f"enthalten:{befund.fehler or grund}"
