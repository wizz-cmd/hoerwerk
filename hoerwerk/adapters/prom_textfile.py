"""Metrik für den node_exporter-textfile-Collector; der Weg zum Ops-Raum ohne eigenes Matrix-Geheimnis.

Prometheus liest ``hoerwerk.prom``, die Regel ``HoerwerkKlaerung`` (``deploy/observability/``) meldet über
Alertmanager und matrix-notifier eine Nachricht je offenem Fall (ADR-003).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping


def _wert(s: Any) -> str:
    # Label-Werte im Textformat: Backslash, Anführungszeichen und Zeilenumbruch maskiert.
    return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def metrik_text(faelle: list[Mapping[str, Any]], ergebnisse: Mapping[str, int], spool: int,
                letzter_lauf: float, ton_sekunden: float = 0.0,
                ton_enthaltungen: Mapping[str, int] | None = None) -> str:
    """Der Inhalt der ``.prom``-Datei.

    Args:
        faelle: Offene Fälle (``fall.json``-Inhalte).
        ergebnisse: Erledigte Aufträge je Ergebnis.
        spool: Wartende Aufträge.
        letzter_lauf: Zeit der letzten Abarbeitung (epoch-Sekunden).
        ton_sekunden: Summe der Sekunden in Regel 4 seit Prozessstart (RFC-180 Phase 4).
        ton_enthaltungen: Enthaltungen von Regel 4 je Grund seit Prozessstart.

    Returns:
        Text im Prometheus-Textformat, mit abschließendem Zeilenumbruch.
    """
    z = ["# HELP hoerwerk_klaerung_offen Offener Klärungsfall (1 je Fall).",
         "# TYPE hoerwerk_klaerung_offen gauge"]
    for f in sorted(faelle, key=lambda f: str(f.get("fall"))):
        grund = ",".join(str(g) for g in f.get("gruende") or []) or "unbekannt"
        z.append(f'hoerwerk_klaerung_offen{{fall="{_wert(f.get("fall"))}",grund="{_wert(grund)}",'
                 f'art="{_wert(f.get("art", "klaerung"))}"}} 1')
    z += ["# HELP hoerwerk_auftraege_total Erledigte Aufträge je Ergebnis.",
          "# TYPE hoerwerk_auftraege_total counter"]
    for ergebnis in sorted(ergebnisse):
        z.append(f'hoerwerk_auftraege_total{{ergebnis="{_wert(ergebnis)}"}} {int(ergebnisse[ergebnis])}')
    z += ["# HELP hoerwerk_spool_auftraege Wartende Aufträge im Spool.",
          "# TYPE hoerwerk_spool_auftraege gauge",
          f"hoerwerk_spool_auftraege {int(spool)}",
          "# HELP hoerwerk_letzter_lauf_timestamp_seconds Letzte Abarbeitung des Spools.",
          "# TYPE hoerwerk_letzter_lauf_timestamp_seconds gauge",
          f"hoerwerk_letzter_lauf_timestamp_seconds {letzter_lauf:.0f}",
          "# HELP hoerwerk_ton_sekunden_total Sekunden in Regel 4 (Sprache am Ton) seit Prozessstart.",
          "# TYPE hoerwerk_ton_sekunden_total counter",
          f"hoerwerk_ton_sekunden_total {ton_sekunden:.3f}",
          "# HELP hoerwerk_ton_enthaltungen_total Enthaltungen von Regel 4 je Grund seit Prozessstart.",
          "# TYPE hoerwerk_ton_enthaltungen_total counter"]
    for grund in sorted(ton_enthaltungen or {}):
        z.append(f'hoerwerk_ton_enthaltungen_total{{grund="{_wert(grund)}"}} {int((ton_enthaltungen or {})[grund])}')
    return "\n".join(z) + "\n"


class PromTextfile:
    """Schreibt die Metrik atomar (Temp-Datei ohne ``.prom``-Endung, dann ``os.replace``).

    Der Collector liest nur ``*.prom``; die Temp-Datei sieht er nie.

    Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1

    Args:
        pfad: Zieldatei, etwa ``/textfile/hoerwerk.prom``.
    """

    def __init__(self, pfad: Path) -> None:
        self.pfad = pfad

    def schreibe(self, text: str) -> None:
        """Schreibt den Text.

        Raises:
            OSError: Ordner nicht beschreibbar.
        """
        self.pfad.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.pfad.with_name(f".{self.pfad.name}.{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        # node_exporter läuft als anderer Benutzer und muss lesen können.
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.pfad)
