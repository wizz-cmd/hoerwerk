"""Kommandozeile ``hoerwerk`` (RFC-180 Phase 1, Vertrag: Stub).

Vertrag der Kommandozeile (geprüft in ``tests/contract/test_a5_a6_cli.py``)::

    hoerwerk plan PFAD... [--asin ASIN] [--json]
                          [--audnexus live|aus|kassette:DIR]
                          [--ton live|aus|kassette:DIR]
                          [--chaptarr-buch DATEI] [--overrides DATEI]
                          [--region R]...
    hoerwerk serve                        (Dienst, RFC-180 Phase 3; Konfiguration aus der Umgebung)
    hoerwerk faelle [--json]              offene Klärungsfälle
    hoerwerk antwort FALL german|english  Chris' Sprachantwort, Fall neu einreihen
    hoerwerk neu FALL                     Fall ohne Antwort neu einreihen (nach Korrektur)
    hoerwerk --help | --version

- Ein PFAD ist ein Buch: eine Audiodatei oder ein Ordner mit Audiodateien direkt darin.
- ``--json``: je Buch genau eine Zeile, nämlich ``plan_json`` dieses Buchs (JSON Lines).
  Ohne ``--json``: je Buch eine Textzeile, die den PFAD enthält.
- ``--audnexus kassette:DIR`` liest ``DIR/<region>/<asin>/book.json`` und
  ``DIR/<region>/<asin>/chapters.json``. Fehlt eine Datei, die gebraucht wird, ist das
  ein Laufzeitfehler, kein „nicht verfügbar“ (I4). ``aus`` fragt Audnexus nicht.
- ``--overrides DATEI``: JSON-Objekt, Form wie ``PlanEingabe.overrides``.
- Exit: 0 alle geplant · 1 mindestens ein Buch in Klärung · 2 Bedienfehler (bricht vor
  der Planung ab) · 3 Laufzeitfehler (Audnexus/ffprobe) bei mindestens einem Buch,
  übrige Bücher werden trotzdem geplant und ausgegeben; 3 geht vor 1.
- Daten auf stdout, Meldungen auf stderr.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import re
import sys
from pathlib import Path
from typing import Callable

from hoerwerk import __version__
from hoerwerk.adapters.audnexus_http import AudnexusHttp
from hoerwerk.adapters.audnexus_kassette import AudnexusKassette
from hoerwerk.adapters.chaptarr_datei import lade_chaptarr_buch
from hoerwerk.adapters.ffmpeg import FfmpegBauer
from hoerwerk.adapters.ffprobe import FfprobeAusgabeProber, FfprobeProber
from hoerwerk.adapters.staging import StagingDatei, sha256_datei
from hoerwerk.adapters.ton_kassette import TonKassette
from hoerwerk.adapters.whisper_cli import WhisperCliErkenner
from hoerwerk.core.errors import Bedienfehler
from hoerwerk.core.model import REGIONEN_STANDARD
from hoerwerk.core.plan import ASIN_FORM, Plan
from hoerwerk.core.ports import AudnexusQuelle, Tonerkenner
from hoerwerk.core.serialisierung import plan_json
from hoerwerk.service import BauErgebnis, baue_buch, finde_dateien, plan_buch

EXIT_OK, EXIT_KLAERUNG, EXIT_BEDIENUNG, EXIT_LAUFZEIT = 0, 1, 2, 3

#: Ein geplantes Buch: (Pfad wie angegeben, Dateien, ASIN von der Kommandozeile) → Plan.
Planer = Callable[[str, tuple[Path, ...], str | None], Plan]

#: Ein gebautes Buch: (Pfad wie angegeben, Dateien, ASIN von der Kommandozeile) → BauErgebnis.
Bauender = Callable[[str, tuple[Path, ...], str | None], BauErgebnis]


def _planoptionen(p: argparse.ArgumentParser, json_hilfe: str) -> None:
    # ``plan`` und ``build`` teilen die Planoptionen mit gleicher Bedeutung (Vertrag ``_build``).
    p.add_argument("pfade", nargs="+", metavar="PFAD", help="Audiodatei oder Ordner mit Audiodateien direkt darin")
    p.add_argument("--asin", help="ASIN vorgeben (nur mit genau einem PFAD)")
    p.add_argument("--json", action="store_true", help=json_hilfe)
    p.add_argument("--audnexus", default="live", metavar="live|aus|kassette:DIR",
                   help="Audnexus-Quelle (Vorgabe: live)")
    p.add_argument("--chaptarr-buch", type=Path, metavar="DATEI", help="Chaptarr-Buchdaten als JSON")
    p.add_argument("--overrides", type=Path, metavar="DATEI", help="Sprach-Overrides als JSON-Objekt")
    p.add_argument("--ton", default=os.environ.get("HOERWERK_TON", "aus"), metavar="live|aus|kassette:DIR",
                   help="Regel 4, Sprache am Ton (Vorgabe: $HOERWERK_TON, sonst aus)")
    p.add_argument("--region", action="append", metavar="R",
                   help=f"Audnexus-Region, wiederholbar, in Rangfolge (Vorgabe: {' '.join(REGIONEN_STANDARD)})")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hoerwerk", description="Hörbuch-Normalisierung (RFC-180): planen und in ein Staging bauen.")
    p.add_argument("--version", action="version", version=f"hoerwerk {__version__}")
    sub = p.add_subparsers(dest="befehl", required=True, metavar="BEFEHL")
    plan = sub.add_parser("plan", help="Plan je Buch ausgeben (schreibfrei)",
                          description="Plant je PFAD ein Buch: Kapitelquelle, Sprache, Zielpfad. Schreibt nichts.")
    _planoptionen(plan, "je Buch eine JSON-Zeile (schema 1)")
    build = sub.add_parser("build", help="Buch nach Plan in ein Staging bauen (RFC-180 Phase 2)",
                           description="Plant je PFAD ein Buch und baut es, wenn geplant, als .m4b unter --staging. "
                                       "Die Bibliothek wird nie berührt.")
    _planoptionen(build, "je Buch eine JSON-Zeile mit Status, Ausgabe, Schlüssel, Befund")
    build.add_argument("--staging", type=Path, required=True, metavar="DIR",
                       help="Staging-Ordner (Pflicht, keine Vorgabe); darf nicht in oder über einem PFAD liegen")
    sub.add_parser("serve", help="Dienst: Chaptarr-Webhook annehmen, bauen, in die Bibliothek ablegen (Phase 3)",
                   description="Startet Webhook und Worker. Konfiguration aus der Umgebung "
                               "(HOERWERK_*, CHAPTARR_URL/CHAPTARR_API_KEY, ABS_URL/ABS_API_KEY).")
    faelle = sub.add_parser("faelle", help="offene Klärungsfälle des Dienstes")
    faelle.add_argument("--json", action="store_true", help="je Fall eine JSON-Zeile (Inhalt der fall.json)")
    antwort = sub.add_parser("antwort", help="Sprache eines Falls entscheiden; merkt sie sich und reiht neu ein")
    antwort.add_argument("fall", metavar="FALL", help="Fall-ID (12 Hexziffern, aus hoerwerk faelle)")
    antwort.add_argument("sprache", choices=("german", "english"))
    neu = sub.add_parser("neu", help="Fall ohne Antwort neu einreihen, nach einer Korrektur")
    neu.add_argument("fall", metavar="FALL", help="Fall-ID")
    return p


def _audnexus(wahl: str) -> AudnexusQuelle | None:
    if wahl == "live":
        return AudnexusHttp()
    if wahl == "aus":
        return None
    if wahl.startswith("kassette:"):
        wurzel = Path(wahl.removeprefix("kassette:"))
        if not wurzel.is_dir():
            raise Bedienfehler(f"--audnexus {wahl}: kein Verzeichnis")
        return AudnexusKassette(wurzel)
    raise Bedienfehler(f"--audnexus {wahl}: erwartet live, aus oder kassette:DIR")


def _ton(wahl: str) -> Tonerkenner | None:
    """``--ton``: ``live`` prüft Programm und Modell sofort (Exit 2 statt stiller Klärung), ``aus`` = Regel 4 aus."""
    if wahl == "live":
        erkenner = WhisperCliErkenner()
        erkenner.pruefe_bereit()
        return erkenner
    if wahl == "aus":
        return None
    if wahl.startswith("kassette:"):
        wurzel = Path(wahl.removeprefix("kassette:"))
        if not wurzel.is_dir():
            raise Bedienfehler(f"--ton {wahl}: kein Verzeichnis")
        return TonKassette(wurzel)
    raise Bedienfehler(f"--ton {wahl}: erwartet live, aus oder kassette:DIR")


def _lade_overrides(pfad: Path) -> dict[str, str]:
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Bedienfehler(f"--overrides {pfad}: {e}") from e
    if not isinstance(daten, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in daten.items()):
        raise Bedienfehler(f"--overrides {pfad}: erwartet ein JSON-Objekt aus Zeichenketten")
    return daten


def _regionen(werte: list[str] | None) -> tuple[str, ...]:
    if not werte:
        return REGIONEN_STANDARD
    regionen = tuple(w.strip().casefold() for w in werte)
    for r in regionen:
        if not re.fullmatch(r"[a-z]{2}", r):
            raise Bedienfehler(f"--region {r}: erwartet zwei Buchstaben, z. B. de")
    return regionen


def build_service(args: argparse.Namespace) -> Planer | Bauender:
    """Verdrahtet Adapter und Optionen; die einzige Stelle, an der sie gewählt werden.

    Pattern: Composition Root — https://blog.ploeh.dk/2011/07/28/CompositionRoot/ — ARCHITECTURE.md#m3

    Args:
        args: Geparste Optionen von ``hoerwerk plan`` oder ``hoerwerk build``.

    Returns:
        Für ``plan`` eine Funktion (Pfad, Dateien, ASIN) → Plan, für ``build`` (Pfad, Dateien, ASIN) → BauErgebnis.

    Raises:
        Bedienfehler: Option unlesbar (Exit 2, vor der Planung).
    """
    gemeinsam = dict(
        prober=FfprobeProber(),
        audnexus=_audnexus(args.audnexus),
        chaptarr_buch=lade_chaptarr_buch(args.chaptarr_buch) if args.chaptarr_buch else None,
        overrides=_lade_overrides(args.overrides) if args.overrides else {},
        regionen=_regionen(args.region),
        melde=lambda m: print(f"hoerwerk: {m}", file=sys.stderr),
        tonerkenner=_ton(args.ton),
    )
    if args.befehl == "build":
        bau = functools.partial(
            baue_buch,
            **gemeinsam,
            bauer=FfmpegBauer(),
            ausgabe_prober=FfprobeAusgabeProber(),
            ablage=StagingDatei(args.staging),
            pruefsumme=sha256_datei,
            version=__version__,
        )
        return lambda name, dateien, asin: bau(name, dateien, asin_override=asin)
    gebunden = functools.partial(plan_buch, **gemeinsam)
    return lambda name, dateien, asin: gebunden(name, dateien, asin_override=asin)


def _textzeile(p: Plan) -> str:
    return "\t".join((p.status, p.bibliothek, p.relativ or "-", p.kapitel.quelle, p.sprache.wert, p.quelle_name))


def _exit_code(plaene: list[Plan]) -> int:
    status = {p.status for p in plaene}
    if "fehler" in status:
        return EXIT_LAUFZEIT
    return EXIT_KLAERUNG if "klaerung" in status else EXIT_OK


def _buecher(args: argparse.Namespace) -> list[tuple[str, tuple[Path, ...]]]:
    """Prüft ``--asin`` und löst die PFADe in Dateien auf (vor jeder Arbeit).

    Raises:
        Bedienfehler: ``--asin`` ungültig oder ein PFAD unbrauchbar.
    """
    if args.asin is not None:
        if len(args.pfade) != 1:
            raise Bedienfehler("--asin gilt für genau einen PFAD")
        if not ASIN_FORM.match(args.asin):
            raise Bedienfehler(f"--asin {args.asin}: erwartet 10 Buchstaben oder Ziffern")
    return [(p, finde_dateien(Path(p))) for p in args.pfade]


def main(argv: list[str] | None = None) -> int:
    """Einstieg der Kommandozeile.

    Args:
        argv: Argumente ohne Programmnamen; ``None`` = ``sys.argv[1:]``.

    Returns:
        Exit-Code nach dem Vertrag oben.
    """
    if (argv if argv is not None else sys.argv[1:])[:1] == ["build"]:
        return _build((argv if argv is not None else sys.argv[1:])[1:])
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # --help, --version, Bedienfehler von argparse
        return e.code if isinstance(e.code, int) else EXIT_OK if e.code is None else EXIT_BEDIENUNG
    if args.befehl in ("serve", "faelle", "antwort", "neu"):
        return _dienstbefehl(args)
    try:
        buecher = _buecher(args)
        planer = build_service(args)
    except Bedienfehler as e:
        print(f"hoerwerk: {e}", file=sys.stderr)
        return EXIT_BEDIENUNG

    plaene = []
    for name, dateien in buecher:
        p = planer(name, dateien, args.asin)
        plaene.append(p)
        if args.json:
            sys.stdout.buffer.write(plan_json(p))
            sys.stdout.buffer.flush()
        else:
            print(_textzeile(p), flush=True)
    return _exit_code(plaene)


def _build(argv: list[str]) -> int:
    """``hoerwerk build`` (RFC-180 Phase 2, Vertrag: Stub).

    Vertrag (geprüft in ``tests/contract_p2/``)::

        hoerwerk build PFAD... --staging DIR [--json] [--asin ASIN]
                               [--audnexus live|aus|kassette:DIR] [--chaptarr-buch DATEI]
                               [--overrides DATEI] [--region R]...

    - Plant jedes Buch wie ``plan`` (gleiche Optionen, gleiche Bedeutung) und baut nur Bücher mit
      Plan-Status ``geplant``. ``--staging`` ist Pflicht und hat keinen Vorgabewert.
    - Ausgabe: ``DIR/<bibliothek>/<relativ>`` aus dem Plan, erst nach bestandener Prüfung, atomar.
      Sidecar ``DIR/.bau/<schluessel>.json`` mit mindestens ``schema`` (1), ``schluessel``,
      ``ausgabe`` (Pfad relativ zu DIR) und ``ausgabe_sha256``. Sonst bleibt nach dem Lauf nichts unter DIR
      (keine Teildatei, kein Arbeitsordner).
    - ``--json``: je Buch genau eine Zeile, JSON-Objekt mit ``quelle`` (PFAD wie angegeben), ``status``
      (``gebaut`` | ``uebersprungen`` | ``nicht-gebaut`` | ``fehler``), ``ausgabe`` (absoluter Pfad oder null),
      ``schluessel`` (str oder null), ``befund`` (Liste von Kennungen) und ``hinweise`` (Liste, Plan-Hinweise
      plus Bau-Hinweise wie ``kapitel-ende-gekappt``).
    - Exit: 0 alles gebaut oder übersprungen · 1 mindestens ein Buch nicht gebaut (Klärung) · 2 Bedienfehler
      vor jeder Arbeit (auch: DIR liegt in oder über einem PFAD) · 3 Laufzeitfehler (ffprobe, Audnexus, ffmpeg,
      Prüfung) bei mindestens einem Buch; 3 geht vor 1.
    - Tags (``-f ipod -movflags +faststart+use_metadata_tags``): ``title`` und ``album`` = Titel; ``artist`` und
      ``album_artist`` = Autor; ``composer`` = Sprecher (nur Audnexus bestätigt oder Chaptarr ``narratorNames``,
      sonst fehlt das Tag); ``series``, ``series-part`` und ``grouping`` = „Serie #N“ (nur wenn Serie bekannt);
      ``language`` = ``German`` | ``English``; ``asin``. Quelltags werden nicht übernommen.
    - AAC-Quellen (alle Dateien ``aac``, gleiche Abtastrate und Kanalzahl): Audiostrom unverändert kopiert.
      Sonst AAC-Kodierung mit 64 kbit/s, nie über der Bitrate der Quelle (abgerundet auf 8 kbit/s, Nachtrag 25.11.),
      Kanalzahl wie Quelle. Cover nur aus der Quelle, unverändert als
      ``cover.jpg`` bzw. ``cover.png`` neben der Ausgabe, nicht eingebettet (Chris 25.11.: A; mit
      ``use_metadata_tags`` verwirft ffmpeg eingebettete Bilder). Ohne Quellbild keine Bilddatei.
    - Prüfung: Laufzeit Ausgabe = Summe der Quellen ± 1000 ms; Kapitelzahl und -titel = Plan; ``ffprobe -v error``
      ohne Ausgabe. Kapitel hinter dem Dateiende: letztes Ende gekappt (Hinweis ``kapitel-ende-gekappt``);
      beginnt ein Kapitel dahinter: kein Bau, Befund ``kapitel-ausserhalb``, Status ``fehler``.
    - Idempotenz: gleicher Schlüssel und Ausgabe mit passender SHA-256 vorhanden → ``uebersprungen``, nichts neu.

    Args:
        argv: Argumente nach ``build``.

    Returns:
        Exit-Code nach dem Vertrag oben.
    """
    try:
        args = _parser().parse_args(["build", *argv])
    except SystemExit as e:  # --help, Bedienfehler von argparse (auch: --staging fehlt)
        return e.code if isinstance(e.code, int) else EXIT_OK if e.code is None else EXIT_BEDIENUNG
    try:
        buecher = _buecher(args)
        _pruefe_staging(args.staging, buecher)
        bauender = build_service(args)
    except Bedienfehler as e:
        print(f"hoerwerk: {e}", file=sys.stderr)
        return EXIT_BEDIENUNG

    status = set()
    for name, dateien in buecher:
        e = bauender(name, dateien, args.asin)
        status.add(e.status)
        if args.json:
            zeile = {"quelle": e.quelle, "status": e.status, "ausgabe": e.ausgabe, "schluessel": e.schluessel,
                     "befund": list(e.befund), "hinweise": list(e.hinweise)}
            sys.stdout.buffer.write(json.dumps(zeile, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()
        else:
            print("\t".join((e.status, e.ausgabe or "-", ",".join(e.befund) or "-", e.quelle)), flush=True)
    if "fehler" in status:
        return EXIT_LAUFZEIT
    return EXIT_KLAERUNG if "nicht-gebaut" in status else EXIT_OK


def _pruefe_staging(staging: Path, buecher: list[tuple[str, tuple[Path, ...]]]) -> None:
    """Hält das Staging aus den Eingaben heraus (I6), bevor irgendetwas geschrieben wird.

    Maß ist der Ordner des Buchs: der PFAD selbst, wenn er ein Ordner ist, sonst sein Elternordner.
    Ein Staging daneben ist erlaubt, eines darin oder darüber nicht.

    Raises:
        Bedienfehler: Staging in oder über einem Buchordner, oder ein Dateiname mit Zeilenumbruch
            (die Concat-Liste ist zeilenbasiert).
    """
    ziel = staging.resolve()
    for name, dateien in buecher:
        pfad = Path(name)
        ordner = (pfad if pfad.is_dir() else pfad.parent).resolve()
        if ziel == ordner or ziel.is_relative_to(ordner) or ordner.is_relative_to(ziel):
            raise Bedienfehler(f"--staging {staging}: liegt in oder über {name}")
        for d in dateien:
            if "\n" in str(d) or "\r" in str(d):
                raise Bedienfehler(f"{d!r}: Zeilenumbruch im Dateinamen")


def _dienstbefehl(args: argparse.Namespace) -> int:
    """``serve``, ``faelle``, ``antwort``, ``neu`` (RFC-180 Phase 3).

    Die Fall-Befehle laufen neben dem Dienst (``docker exec hoerwerk hoerwerk …``) auf demselben Zustand; sie
    schreiben nur ``overrides.json`` und den Spool, den Rest macht der Worker.

    Returns:
        0 erledigt · 2 Bedienfehler (unbekannter Fall, kein Override-Schlüssel, Konfiguration unvollständig).
    """
    # Spät importiert: ``plan``/``build`` brauchen den Dienst nicht, und I15 bleibt am Import ablesbar.
    from hoerwerk.webhook import dienst_aus_umgebung, serve

    try:
        if args.befehl == "serve":
            return serve()
        dienst = dienst_aus_umgebung(schluessel_pflicht=False)
        if args.befehl == "faelle":
            for f in dienst.faelle():
                if args.json:
                    sys.stdout.buffer.write(json.dumps(f, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n")
                else:
                    print("\t".join((str(f.get("fall")), str(f.get("art", "-")), ",".join(f.get("gruende") or []),
                                     str(f.get("override_schluessel") or "-"), str(f.get("titel", "")))))
            sys.stdout.flush()
        elif args.befehl == "antwort":
            dienst.antwort(args.fall, args.sprache)
        else:
            dienst.neu(args.fall)
    except KeyError as e:
        print(f"hoerwerk: Fall {e.args[0] if e.args else '?'} unbekannt (hoerwerk faelle)", file=sys.stderr)
        return EXIT_BEDIENUNG
    except (Bedienfehler, ValueError) as e:
        print(f"hoerwerk: {e}", file=sys.stderr)
        return EXIT_BEDIENUNG
    return EXIT_OK
