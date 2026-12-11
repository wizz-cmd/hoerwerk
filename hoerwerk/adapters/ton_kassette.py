"""Aufgezeichnete Whisper-Ausgaben statt Modell und ffmpeg (RFC-180 Phase 4, Vertrag: Stub).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

from pathlib import Path

from hoerwerk.core.errors import TonAusfall
from hoerwerk.core.model import ProbenStelle, Stichprobe, TonBefund
from hoerwerk.core.ton import parse_erkennung


class TonKassette:
    """Liest je Stelle ``<wurzel>/<datei>@<versatz_ms>.txt``: die rohe Ausgabe von ``whisper-cli -dl``.

    Die Datei geht durch :func:`hoerwerk.core.ton.parse_erkennung`; der Parser ist damit mitgetestet. Es läuft weder
    ffmpeg noch Whisper; ``frist_s`` wird nicht geprüft.
    """

    def __init__(self, wurzel: Path) -> None:
        self.wurzel = wurzel

    def erkenne(self, stellen: tuple[ProbenStelle, ...], frist_s: float) -> TonBefund:
        """Befund aus den Kassetten, je Stelle eine ``Stichprobe`` (``datei``, ``versatz_ms`` aus der Stelle).

        Raises:
            TonAusfall: ``kassette-fehlt``, wenn eine Datei fehlt.
        """
        proben = []
        for stelle in stellen:
            datei = self.wurzel / f"{stelle.datei}@{stelle.versatz_ms}.txt"
            try:
                text = datei.read_text(encoding="utf-8")
            except FileNotFoundError as e:
                raise TonAusfall("kassette-fehlt", f"{datei} fehlt") from e
            code, p_ppm = parse_erkennung(text)
            proben.append(Stichprobe(datei=stelle.datei, versatz_ms=stelle.versatz_ms, sprache=code, p_ppm=p_ppm))
        return TonBefund(stichproben=tuple(proben))
