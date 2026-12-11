#!/usr/bin/env python3
"""Messung RFC-180 Phase 4, Schritt 1: Whisper-Spracherkennung gegen Bibliotheken mit bekannter Sprache.

Je Buch zwei Stichproben zu 30 s bei 1/3 und 2/3 der Laufzeit, ``whisper-cli -l auto -dl``. Schreibt je Buch
eine JSON-Zeile nach stdout. Liest nur; Stichproben liegen in einem temporären Ordner im Container.

Usage: messe_sprache.py WURZEL=SPRACHE... [--wiederholung N]
       (z. B. /bib/audiobook=en /bib/hoerbuecher=de; --wiederholung: die ersten N Bücher zweimal messen)
"""
import json, os, re, subprocess, sys, tempfile, time

AUDIO = (".m4b", ".m4a", ".mp3", ".flac", ".ogg", ".opus", ".aac")
MODELL = "/modell/ggml-base.bin"
ERKANNT = re.compile(r"auto-detected language: (\w+) \(p = ([0-9.]+)\)")


def buecher(wurzel):
    """Ein Buch = eine Audiodatei direkt unter einem Ordner ohne Unterbücher, oder ein Ordner mit Audiodateien."""
    for ordner, unter, dateien in os.walk(wurzel):
        unter[:] = sorted(u for u in unter if not u.startswith("."))
        audio = sorted(f for f in dateien if f.lower().endswith(AUDIO) and not f.startswith("."))
        if not audio:
            continue
        if ordner == wurzel:
            for f in audio:  # flache Ablage: jede Datei ein Buch
                yield os.path.join(ordner, f), [os.path.join(ordner, f)]
        else:
            yield ordner, [os.path.join(ordner, f) for f in audio]


def dauer(pfad):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", pfad],
                       capture_output=True, text=True, timeout=120)
    return float(r.stdout.strip() or 0)


def stichprobe(dateien, anteil, tmp):
    """Datei und Versatz für ``anteil`` der Gesamtlaufzeit; 30 s als 16-kHz-Mono-WAV."""
    laengen = [dauer(d) for d in dateien]
    ziel = sum(laengen) * anteil
    for d, l in zip(dateien, laengen):
        if ziel < l or d == dateien[-1]:
            start = max(0.0, min(ziel, l - 30))
            break
        ziel -= l
    wav = os.path.join(tmp, f"s{int(anteil * 100)}.wav")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", "30", "-i", d, "-vn",
                    "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav], check=True, timeout=300)
    return wav


def erkenne(wav):
    r = subprocess.run(["whisper-cli", "-m", MODELL, "-l", "auto", "-dl", "-t", "4", "-f", wav],
                       capture_output=True, text=True, timeout=300)
    m = ERKANNT.search(r.stdout + r.stderr)
    return (m.group(1), float(m.group(2))) if m else (None, None)


def miss(pfad, dateien, wahr):
    t0 = time.monotonic()
    zeile = {"buch": pfad, "wahr": wahr, "dateien": len(dateien)}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for anteil, name in ((1 / 3, "a"), (2 / 3, "b")):
                sprache, p = erkenne(stichprobe(dateien, anteil, tmp))
                zeile[name] = sprache
                zeile[f"p_{name}"] = p
    except Exception as e:  # Messung: ein kaputtes Buch soll den Lauf nicht beenden
        zeile["fehler"] = f"{type(e).__name__}: {e}"[:300]
    zeile["sekunden"] = round(time.monotonic() - t0, 1)
    return zeile


def main(argv):
    wiederholung = 0
    if "--wiederholung" in argv:
        i = argv.index("--wiederholung")
        wiederholung = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    n = 0
    for arg in argv:
        wurzel, wahr = arg.rsplit("=", 1)
        for pfad, dateien in buecher(wurzel):
            zeile = miss(pfad, dateien, wahr)
            if n < wiederholung:
                zweit = miss(pfad, dateien, wahr)
                zeile["wiederholt_gleich"] = all(zeile.get(k) == zweit.get(k) for k in ("a", "b", "p_a", "p_b"))
            n += 1
            print(json.dumps(zeile, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
