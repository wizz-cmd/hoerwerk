"""Spracherkennung mit whisper.cpp und ffmpeg als Kindprozesse (RFC-180 Phase 4, Vertrag: Stub).

Pattern: Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/ — ARCHITECTURE.md#m1
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Callable

from hoerwerk.core.errors import Bedienfehler, TonAusfall
from hoerwerk.core.ffmpeg_args import argumente_stichprobe
from hoerwerk.core.model import ProbenStelle, Stichprobe, TonBefund
from hoerwerk.core.ton import argumente_whisper, parse_erkennung

#: Ort des Modells im Image (``Dockerfile``, Stufe ``whisper``).
MODELL_STANDARD = Path("/modell/ggml-base.bin")


class WhisperCliErkenner:
    """Je Stelle: ffmpeg schreibt die Stichprobe als WAV in einen Temp-Ordner, dann ``whisper-cli``.

    Beides ohne Shell, als Argumentliste (:func:`hoerwerk.core.ffmpeg_args.argumente_stichprobe`,
    :func:`hoerwerk.core.ton.argumente_whisper`). Die Frist gilt für alle Stellen zusammen: ``ende = uhr() + frist_s``,
    jeder Kindprozess läuft mit dem Rest als Timeout und wird bei Überschreitung beendet. Der Temp-Ordner wird auch im
    Fehlerfall entfernt.

    Args:
        modell: Pfad des ggml-Modells.
        whisper: Programm ``whisper-cli``.
        ffmpeg: Programm ``ffmpeg``.
        uhr: Monotone Uhr in Sekunden.
    """

    def __init__(self, modell: Path = MODELL_STANDARD, whisper: str = "whisper-cli", ffmpeg: str = "ffmpeg",
                 uhr: Callable[[], float] = time.monotonic) -> None:
        self.modell = modell
        self.whisper = whisper
        self.ffmpeg = ffmpeg
        self.uhr = uhr

    def pruefe_bereit(self) -> None:
        """Prüft, dass ``whisper`` ausführbar und ``modell`` lesbar ist.

        Raises:
            Bedienfehler: sonst (``serve`` und ``--ton live`` enden dann mit Exit 2).
        """
        if shutil.which(self.whisper) is None:
            raise Bedienfehler(f"Regel 4 (Ton): {self.whisper} nicht ausführbar; HOERWERK_TON=aus schaltet sie ab")
        if not (self.modell.is_file() and os.access(self.modell, os.R_OK)):
            raise Bedienfehler(f"Regel 4 (Ton): Modell {self.modell} fehlt oder ist unlesbar; "
                               "HOERWERK_TON=aus schaltet sie ab")

    def erkenne(self, stellen: tuple[ProbenStelle, ...], frist_s: float) -> TonBefund:
        """Rohwerte je Stelle über :func:`hoerwerk.core.ton.parse_erkennung`; keine Erkennungszeile → ``sprache=None``.

        Raises:
            TonAusfall: ``schranke`` (Frist vorbei, Kind beendet), ``ffmpeg`` (Exit ≠ 0), ``stichprobe-leer`` (WAV ohne
                Audiodaten, also höchstens 44 Bytes; vor dem Whisper-Aufruf geprüft), ``whisper`` (Exit ≠ 0 ohne
                Erkennungszeile).
        """
        # Pattern: Guardrails — docs/practices/llm-architecture.md#6-pattern-katalog-referenz — ARCHITECTURE.md#m9
        ende = self.uhr() + frist_s
        if not self.modell.is_file():
            raise TonAusfall("modell-fehlt", f"{self.modell} fehlt")
        proben = []
        # Je Buch ein Ordner unter /tmp (I11); ``TemporaryDirectory`` entfernt ihn auch bei einer Ausnahme.
        with tempfile.TemporaryDirectory(prefix="hoerwerk-ton-") as ordner:
            for i, stelle in enumerate(stellen):
                wav = os.path.join(ordner, f"{i}.wav")
                r = self._kind("ffmpeg", [self.ffmpeg, *argumente_stichprobe(stelle.pfad, stelle.versatz_ms, wav)],
                               ende)
                if r.returncode != 0:
                    raise TonAusfall("ffmpeg", f"ffmpeg: Exit {r.returncode}: {_ende(r)}")
                if _leer(wav):
                    raise TonAusfall("stichprobe-leer", f"{stelle.datei}@{stelle.versatz_ms}: keine Audiodaten")
                r = self._kind("whisper", [self.whisper, *argumente_whisper(str(self.modell), wav)], ende)
                code, p_ppm = parse_erkennung(r.stdout + "\n" + r.stderr)
                if r.returncode != 0 and code is None:
                    raise TonAusfall("whisper", f"{self.whisper}: Exit {r.returncode}: {_ende(r)}")
                proben.append(Stichprobe(datei=stelle.datei, versatz_ms=stelle.versatz_ms, sprache=code,
                                         p_ppm=p_ppm))
        return TonBefund(stichproben=tuple(proben))

    def _kind(self, kennung: str, argv: list[str], ende: float) -> subprocess.CompletedProcess[str]:
        """Ein Kindprozess mit dem Rest der Frist als Timeout; ``subprocess.run`` beendet ihn bei Überschreitung."""
        rest = ende - self.uhr()
        if rest <= 0:
            raise TonAusfall("schranke", "Frist vorbei")
        try:
            return subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=rest, check=False,
                                  stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            raise TonAusfall("schranke", f"{argv[0]}: Frist überschritten") from e
        except OSError as e:
            raise TonAusfall(kennung, f"{argv[0]}: {e}") from e


def _ende(r: subprocess.CompletedProcess[str]) -> str:
    return " | ".join((r.stderr or "").strip().splitlines()[-3:])


def _leer(wav: str) -> bool:
    """Ob die Stichprobe keine Audiodaten trägt (gemessen: defekte Quellstelle, ffmpeg Exit 0, nur der WAV-Kopf)."""
    try:
        with wave.open(wav, "rb") as w:
            return w.getnframes() == 0
    except (OSError, EOFError, wave.Error):
        # Fehlt die Datei oder ist der Kopf unvollständig, gibt es erst recht nichts zu hören.
        return True
