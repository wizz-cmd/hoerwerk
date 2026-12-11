#!/usr/bin/env python3
"""Richtet Chaptarr für hoerwerk ein (RFC-180 Phase 3, OD-2): idempotent, mit Prüfmodus.

Zwei Einstellungen:

1. Qualitätsprofil (Vorgabe „Audiobook“): ``convertMp3ToM4b = false``. Chaptarr wandelt MP3 sonst selbst um, und
   der Webhook nennt dann eine M4B ohne Kapitel statt der rohen MP3-Dateien (OD-2).
2. Webhook-Verbindung „hoerwerk“: nur ``onReleaseImport``, ``POST`` an ``http://hoerwerk:8080/hook/chaptarr``.

Endpunkte wie bei allen *arr-Diensten (Entwurf P3, Antwort 4): ``GET/PUT /api/v1/qualityprofile[/{id}]``,
``GET /api/v1/notification``, ``GET /api/v1/notification/schema``, ``POST``/``PUT /api/v1/notification[/{id}]``.
``forceSave=true`` speichert ohne Testaufruf, damit die Verbindung auch angelegt werden kann, bevor hoerwerk läuft.

Aufruf (auf pro, Chaptarr am Host unter 127.0.0.1:8789)::

    CHAPTARR_API_KEY=… python3 scripts/chaptarr_einrichten.py --pruefen   # nur lesen
    CHAPTARR_API_KEY=… python3 scripts/chaptarr_einrichten.py             # einrichten

Exit: 0 konform (oder eingerichtet) · 1 Abweichung (nur ``--pruefen``) · 2 Bedienfehler (Schlüssel fehlt, Profil
oder Feld unbekannt) · 3 Chaptarr nicht erreichbar. Der Schlüssel kommt nur aus der Umgebung und wird nie ausgegeben.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping

#: Name der Verbindung in Chaptarr; an ihm erkennt ein zweiter Lauf die eigene Verbindung.
VERBINDUNG = "hoerwerk"
#: Feld im Qualitätsprofil (RFC-180 OD-2).
FELD = "convertMp3ToM4b"
#: ``WebhookMethod.POST`` in *arr.
METHODE_POST = 1


class Ausfall(Exception):
    """Chaptarr nicht erreichbar oder Antwort unbrauchbar."""


class Bedienfehler(Exception):
    """Profil, Feld oder Schema fehlt."""


def _rufe(oeffne: Callable[..., Any], basis: str, schluessel: str, methode: str, pfad: str,
          koerper: Any = None) -> Any:
    anfrage = urllib.request.Request(
        f"{basis}{pfad}", method=methode, data=None if koerper is None else json.dumps(koerper).encode("utf-8"),
        headers={"X-Api-Key": schluessel, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with oeffne(anfrage, timeout=30) as r:
            roh = r.read()
    except urllib.error.HTTPError as e:
        raise Ausfall(f"{methode} {pfad}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise Ausfall(f"{methode} {pfad}: {e}") from None
    try:
        return json.loads(roh) if roh.strip() else None
    except ValueError:
        raise Ausfall(f"{methode} {pfad}: kein JSON") from None


def soll_profil(profile: list[Mapping[str, Any]], name: str) -> tuple[dict[str, Any], bool]:
    """Das Profil mit ``convertMp3ToM4b = false``.

    Returns:
        ``(Profil im Sollzustand, ob es abweicht)``.

    Raises:
        Bedienfehler: Profil unbekannt oder ohne das Feld.
    """
    treffer = [p for p in profile if str(p.get("name", "")).casefold() == name.casefold()]
    if len(treffer) != 1:
        raise Bedienfehler(f"Qualitätsprofil {name!r}: {len(treffer)} Treffer "
                           f"(vorhanden: {', '.join(str(p.get('name')) for p in profile)})")
    profil = treffer[0]
    if FELD not in profil:
        raise Bedienfehler(f"Qualitätsprofil {name!r}: Feld {FELD} fehlt (Felder: {', '.join(sorted(profil))})")
    # Gemessen 25.11. an 0.9.1000: ``convertMp3ToM4b=false`` allein nimmt Chaptarr an (202), speichert aber weiter
    # ``true``, solange ``convertToQualityId`` gesetzt ist. Erst beide zusammen wirken.
    soll = dict(profil, **{FELD: False, "convertToQualityId": None})
    return soll, profil[FELD] is not False or profil.get("convertToQualityId") is not None


def _ohne_maske(verbindung: Mapping[str, Any]) -> dict[str, Any]:
    """Vergleichsform: Chaptarr liefert die URL maskiert (``********``, ``PrivacyLevel.ApiKey``), also zählt sie nicht.

    Gemessen 25.11.: Ohne diese Form meldete ``--pruefen`` nach dem Einrichten weiter „angleichen“.
    """
    v = copy.deepcopy(dict(verbindung))
    v["fields"] = [f for f in v.get("fields") or [] if f.get("name") != "url"]
    return v


def soll_verbindung(vorhanden: Mapping[str, Any], hook_url: str) -> dict[str, Any]:
    """Die Verbindung im Sollzustand: Name, nur ``onReleaseImport``, URL, POST.

    ``supports*`` und ``include*`` bleiben, wie Chaptarr sie meldet; sie beschreiben Fähigkeiten, keine Wahl.
    """
    v = copy.deepcopy(dict(vorhanden))
    v["name"] = VERBINDUNG
    for k, wert in list(v.items()):
        if k.startswith("on") and isinstance(wert, bool):
            v[k] = k == "onReleaseImport"
    felder = [dict(f) for f in v.get("fields") or []]
    for f in felder:
        if f.get("name") == "url":
            f["value"] = hook_url
        elif f.get("name") == "method":
            f["value"] = METHODE_POST
    v["fields"] = felder
    return v


def main(argv: list[str] | None = None, *, env: Mapping[str, str] = os.environ,
         oeffne: Callable[..., Any] = urllib.request.urlopen) -> int:
    """Einstieg.

    Args:
        argv: Argumente ohne Programmnamen.
        env: Umgebung (``CHAPTARR_API_KEY``, optional ``CHAPTARR_URL``).
        oeffne: ``urlopen``-kompatibel; Tests ersetzen es.

    Returns:
        Exit-Code (siehe Modul-Doku).
    """
    p = argparse.ArgumentParser(description="Chaptarr für hoerwerk einrichten (OD-2, Webhook).")
    p.add_argument("--pruefen", action="store_true", help="nur lesen und Abweichungen melden")
    p.add_argument("--profil", default="Audiobook", help="Qualitätsprofil (Vorgabe: Audiobook)")
    p.add_argument("--hook-url", default="http://hoerwerk:8080/hook/chaptarr", help="Ziel des Webhooks")
    args = p.parse_args(argv)
    schluessel = env.get("CHAPTARR_API_KEY", "")
    if not schluessel:
        print("chaptarr_einrichten: CHAPTARR_API_KEY fehlt in der Umgebung", file=sys.stderr)
        return 2
    basis = (env.get("CHAPTARR_URL") or "http://127.0.0.1:8789").rstrip("/")

    def rufe(methode: str, pfad: str, koerper: Any = None) -> Any:
        return _rufe(oeffne, basis, schluessel, methode, pfad, koerper)

    try:
        profil, profil_weicht_ab = soll_profil(rufe("GET", "/api/v1/qualityprofile") or [], args.profil)
        eigene = [n for n in rufe("GET", "/api/v1/notification") or [] if n.get("name") == VERBINDUNG]
        if len(eigene) > 1:
            raise Bedienfehler(f"{len(eigene)} Verbindungen namens {VERBINDUNG}; eine von Hand löschen")
        if eigene:
            vorlage = eigene[0]
        else:
            vorlage = next((s for s in rufe("GET", "/api/v1/notification/schema") or []
                            if s.get("implementation") == "Webhook"), None)
            if vorlage is None:
                raise Bedienfehler("Chaptarr meldet kein Schema „Webhook“")
        verbindung = soll_verbindung(vorlage, args.hook_url)
        verbindung_weicht_ab = not eigene or _ohne_maske(verbindung) != _ohne_maske(eigene[0])

        aktion = "angleichen" if eigene else "anlegen"
        for weicht_ab, was in ((profil_weicht_ab, f"Profil {args.profil}: {FELD} → false"),
                               (verbindung_weicht_ab, f"Verbindung {VERBINDUNG}: {aktion} → {args.hook_url}")):
            print(f"{'ABWEICHUNG' if weicht_ab else 'konform'}\t{was}")
        if args.pruefen:
            return 1 if profil_weicht_ab or verbindung_weicht_ab else 0
        if profil_weicht_ab:
            rufe("PUT", f"/api/v1/qualityprofile/{int(profil['id'])}", profil)
        if verbindung_weicht_ab:
            if eigene:
                rufe("PUT", f"/api/v1/notification/{int(eigene[0]['id'])}?forceSave=true", verbindung)
            else:
                rufe("POST", "/api/v1/notification?forceSave=true", verbindung)
    except Bedienfehler as e:
        print(f"chaptarr_einrichten: {e}", file=sys.stderr)
        return 2
    except Ausfall as e:
        print(f"chaptarr_einrichten: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
