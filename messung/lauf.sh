#!/bin/bash
# RFC-180 Phase 4, Schritt 1 auf pro: Image bauen, Whisper messen, Bedarf per hoerwerk plan. Schreibt nur nach $AUS.
set -u
AUS=/opt/mediarr/hoerwerk-messung/ergebnis
mkdir -p "$AUS"; rm -f "$AUS"/fertig
cd /opt/mediarr/hoerwerk-messung
{ date -Is; docker build -q --no-cache -f Dockerfile.whisper -t hoerwerk-messung:1 . ; } > "$AUS/bau.log" 2>&1 || { echo bau-fehler > "$AUS/fertig"; exit 1; }
B="-v /mnt/storage/audiobook:/bib/audiobook:ro -v /mnt/storage/hoerbuecher:/bib/hoerbuecher:ro -v /mnt/storage/chaptarr-spike/audiobooks:/spike:ro"
docker run --rm --user 1000:1000 $B hoerwerk-messung:1 /bib/audiobook=en /bib/hoerbuecher=de /spike=? --wiederholung 10 \
  > "$AUS/whisper.jsonl" 2> "$AUS/whisper.err"
# Bedarf: Plan je Buch mit dem laufenden Dienst-Image (gleiche Regeln wie im Betrieb), Pfade aus der Messung
python3 -c 'import json,sys;[print(json.loads(l)["buch"]) for l in open(sys.argv[1])]' "$AUS/whisper.jsonl" \
  | sed 's#^/spike#/mnt/storage/chaptarr-spike/audiobooks#' > "$AUS/pfade.txt"
: > "$AUS/plan.jsonl"
while IFS= read -r p; do
  docker exec hoerwerk hoerwerk plan --json "$p" >> "$AUS/plan.jsonl" 2>> "$AUS/plan.err"
done < "$AUS/pfade.txt"
date -Is > "$AUS/fertig"
