# hoerwerk — Architektur

Prüfung: `python3 ~/jasnah/scripts/coding_brief.py patterns .`

**Schnitt:** headless-core-konform (Ziel, geprüft mit Phase 1). Kern `hoerwerk/core/` (reine Funktionen, ohne I/O, Uhr, Netz),
Adapter CLI (`hoerwerk/cli.py`) und ab Phase 3 Webhook. Service-Klasse Headless-Pipeline/Worker, keine Web-UI
(keine menschliche Interaktionsfläche; RFC-180 §3.4).

## Invarianten

| Nr. | Aussage | Geprüft durch |
|---|---|---|
| I1 | `core/` importiert weder Netz- noch Prozess- noch Dateisystem-Module | `tests/contract/test_a1_determinismus.py::test_kern_importiert_kein_io_kein_netz_kein_modell` (AST) |
| I2 | `plan()` ist deterministisch: gleiche Eingabe, gleiche Bytes | `tests/contract/test_a1_determinismus.py` (gleiche Bytes, Reihenfolge der Eingabe egal) |
| I3 | Kein Schreibzugriff auf Eingabepfade | `tests/contract/test_a5_a6_cli.py::test_schreibfrei_*` (Pfad, Größe, mtime) |
| I4 | Ein Audnexus-Ausfall wird nie zu „nicht verfügbar“ | `tests/contract/test_a5_a6_cli.py::test_kassette_fehlt_ist_laufzeitfehler_exit_3` |
| I5 | Der Kern ruft nie ein Modell auf. Ein Modell läuft nur hinter dem Port `Tonerkenner` (whisper.cpp als Kindprozess, Phase 4) und nur für Regel 4; ein LLM gibt es nicht | `tests/contract/test_a1_determinismus.py` (AST: keine Modell-, Netz-, Prozess-Importe im Kern); `tests/contract_p4/test_d_ton.py` (Kassette und Ersatz-Skript, kein Modell im Test) |
| I6 | `build` schreibt nur unter `--staging`; Quellordner und Bibliotheken bleiben byte-, größen- und mtime-gleich. Liegt `--staging` in oder über einem Eingabepfad, endet der Lauf mit Exit 2. | Test: Baum von Eingabe und Nachbarordnern vorher/nachher. Test: Staging im Eingabeordner → Exit 2. |
| I7 | Bei Status `klaerung` oder `fehler` entsteht keine Datei und kein Arbeitsordner. | Test mit Fake-`Bauer`: kein Aufruf, Staging-Baum leer. |
| I8 | Eine Ausgabe liegt im Staging nur nach bestandener Prüfung, nie als Teildatei. | Test: Fake-`Bauer` schreibt kaputte Datei → Zielpfad fehlt, Exit 3. Test: Abbruch mitten im Bau → kein `.m4b` am Zielpfad. |
| I9 | `argumente_*` sind reine Funktionen und liefern Tupel; kein Aufruf mit `shell=True`. | Golden-Datei je Kodierungsfall. AST-Test auf `shell=True` in `adapters/`. |
| I10 | `build` nutzt kein Netz außer Audnexus; ein Modell nur über `Tonerkenner` mit `--ton live` (I5). | `tests/contract_p2/test_b_bau.py::test_kern_p2_ohne_io` (AST über `core/`); `tests/contract_p4/test_d_ton.py::test_cli_ton_*` |
| I11 | `serve` schreibt nur unter `/bib/*`, Klärungsordner, Zustandsordner, textfile und (Phase 4) einem Temp-Ordner je Buch unter `/tmp` für die zwei WAV-Stichproben, der auch im Fehlerfall entfernt wird; nie in den Chaptarr-Root (Mount `:ro`) | Test mit Baum vorher/nachher; Compose-Mount; `tests/test_p4_adapter.py` (Temp-Ordner nach Fehler leer) |
| I12 | Ein belegter Bibliothekspfad wird nie ersetzt | Test: Ziel vorbelegt → Bytes unverändert, Fall `ziel-belegt` |
| I13 | Chaptarr wird erst nach erfolgreicher Ablage auf „nicht überwacht“ gesetzt | Test mit Fake-`Chaptarr`: kein PUT bei Klärung/Fehler |
| I14 | Auftrag steht im Spool, bevor 202 geantwortet wird | Test: Fake-Worker kippt nach 202, Auftrag ist auf Platte |
| I15 | I6 gilt weiter für `build`; `serve` nutzt ausschließlich `BibliothekAblage` | AST-/Konstruktionstest im Root |
| I16 | Regel 4 (Ton) läuft nur, wenn die Regeln 0–3 nichts liefern (`braucht_ton`), und höchstens einmal je Plan; Plan und Bau sehen dieselbe angereicherte Eingabe | `tests/contract/test_a9_ton.py::test_braucht_ton_*`, `::test_override_schlaegt_ton`; `tests/contract_p4/test_d_ton.py::test_plane_mit_ton_*` |
| I17 | Eine Sprache aus dem Ton gilt nur bei Einigkeit beider Stichproben und `p_ppm ≥ 800 000` in beiden; `p` als ganze Millionstel, nie als Gleitkommazahl im Plan | `tests/contract/test_a9_ton.py::test_entscheidung*`, `::test_plan_mit_ton_verlaesst_klaerung_nur_bei_einigkeit` |
| I18 | 60 s je Buch für beide Stichproben; Überschreitung, Werkzeugfehler oder leere Stichprobe sind Enthaltung (Klärung mit `sprache.ton.fehler`), nie Abbruch des Dienstes | `tests/contract_p4/test_d_ton.py::test_adapter_frist_beendet_kind`, `::test_plane_mit_ton_fehler_ist_enthaltung`, `::test_dienst_legt_mit_ton_ab_und_naechster_auftrag_laeuft` |

## Entwurfsmuster

### <a id="m1"></a>M1 — Ports and Adapters (Hexagonal (Cockburn))

- **Problem:** Der Kern muss ohne Netz und ohne installiertes ffprobe testbar sein (A1). Ein Webhook-Adapter soll in Phase 3 andocken, ohne dass der Kern geändert wird. Audnexus liefert je Region unterschiedliche Antworten und braucht eine austauschbare, abspielbare Quelle.
- **Muster:** Ports and Adapters — https://alistair.cockburn.us/hexagonal-architecture/
- **Einsatz:** `hoerwerk/core/ports.py` (`Prober`, `AudnexusQuelle`; ab Phase 2 `Bauer`, `AusgabeProber`, `Ablage`), `hoerwerk/adapters/audnexus_http.py` (`AudnexusHttp`), `hoerwerk/adapters/audnexus_kassette.py` (`AudnexusKassette`), `hoerwerk/adapters/ffprobe.py` (`FfprobeProber`, `FfprobeAusgabeProber`), `hoerwerk/adapters/ffmpeg.py` (`FfmpegBauer`), `hoerwerk/adapters/staging.py` (`StagingDatei`); ab Phase 3 die Ports `BuchQuelle`, `Rueckmeldung`, `Bibliotheksscan` in `hoerwerk/dienst.py` (vom Vertrag dorthin gelegt, nicht nach core/ports.py), Adapter `hoerwerk/adapters/bibliothek.py` (`BibliothekAblage`), `hoerwerk/adapters/chaptarr_api.py` (`ChaptarrApi`), `hoerwerk/adapters/abs_api.py` (`AbsApi`), `hoerwerk/adapters/http_json.py` (`rufe`), `hoerwerk/adapters/prom_textfile.py` (`PromTextfile`), `hoerwerk/webhook.py` (HTTP-Adapter); ab Phase 4 Port `Tonerkenner` (`hoerwerk/core/ports.py`), `hoerwerk/adapters/whisper_cli.py` (`WhisperCliErkenner`), `hoerwerk/adapters/ton_kassette.py` (`TonKassette`)
- **Warum dieses:** Der Kern importiert nur Protokolle. Die Adapter wechseln je Aufrufer (live, Kassette, später Webhook). Verworfen: Aufruf von `requests` oder `subprocess` direkt in `plan()`, weil A1 dann nur mit Mocks prüfbar wäre.

### <a id="m2"></a>M2 — Functional Core, Imperative Shell (Bernhardt)

- **Problem:** A1 verlangt gleiche Eingabe gleich byte-gleiche Ausgabe. Jede Uhr, jede Umgebungsvariable und jeder Dateizugriff im Plan würde das brechen. Phase 2 braucht denselben Plan als Eingabe, ohne ihn neu zu berechnen.
- **Muster:** Functional Core, Imperative Shell — https://www.destroyallsoftware.com/screencasts/catalog/functional-core-imperative-shell
- **Einsatz:** `hoerwerk/core/plan.py` (`plan`), `hoerwerk/core/bauplan.py` (`bauplan`, `waehle_kodierung`), `hoerwerk/core/ffmpeg_args.py` (`ffmetadata_text`, `argumente_bau`), `hoerwerk/core/pruefung.py` (`pruefe_ausgabe`), `hoerwerk/service.py` (`plan_buch`, `sammle_eingabe`, `baue_buch`); ab Phase 3 `hoerwerk/core/auftrag.py` (`auftrag_aus_payload`, `override_schluessel`); ab Phase 4 `hoerwerk/core/ton.py` (`stichproben_stellen`, `entscheide_ton`, `parse_erkennung`), `hoerwerk/core/plan.py` (`braucht_ton`), `hoerwerk/service.py` (`plane_mit_ton`)
- **Warum dieses:** Die Shell (`service.plan_buch`) sammelt Eingaben und ruft die reine Funktion auf. Alle Entscheidungen stehen in `plan()`. Verworfen: eine `Planer`-Klasse mit gehaltenem Zustand (Cache, Region), weil Zustand die Reproduzierbarkeit schwächt.

### <a id="m3"></a>M3 — Composition Root (Seemann)

- **Problem:** Dieselbe Planlogik läuft live, gegen Kassetten und mit Chaptarr-Datei. Die Wahl muss an genau einer Stelle stehen. Sonst sickert sie in den Kern, etwa über Umgebungsvariablen, und bricht A1.
- **Muster:** Composition Root — https://blog.ploeh.dk/2011/07/28/CompositionRoot/
- **Einsatz:** `hoerwerk/cli.py` (`build_service`, für `plan` und ab Phase 2 für `build`); ab Phase 3 `hoerwerk/dienst.py` (`build_dienst`) und `hoerwerk/webhook.py` (`dienst_aus_umgebung`, Umgebung → Konfiguration und HTTP-Ports; ab Phase 4 `HOERWERK_TON` und `--ton`)
- **Warum dieses:** Die Verdrahtung steht in der CLI. Phase 3 bekommt ihren eigenen Root im Webhook-Adapter. Verworfen: globale Konfiguration im Kern (ein Import-Test hielte das nicht fest).

### <a id="m4"></a>M4 — Chain of Responsibility (GoF)

- **Problem:** Kapitelquelle (4 Regeln) und Sprache (4 Regeln) sind „erste passende gewinnt“. A2 und A3 verlangen je Regel einen Test, und Phase 2/3 brauchen die Herkunft der Entscheidung (`kapitel.quelle`, `sprache.quelle`). Eine neue Regel darf keine bestehende anfassen.
- **Muster:** Chain of Responsibility — https://refactoring.guru/design-patterns/chain-of-responsibility
- **Einsatz:** `hoerwerk/core/kapitel.py` (`KAPITEL_REGELN`, `waehle_kapitel`), `hoerwerk/core/sprache.py` (`SPRACH_REGELN`, `waehle_sprache`; ab Phase 4 `regel_ton`)
- **Warum dieses:** Jede Regel ist eine Funktion `(Eingabe) -> Treffer | None`, die Kaskade ist ein Tupel in RFC-Reihenfolge, und der Treffer trägt den Regelnamen. Verworfen: Strategy (Katalog), weil hier nicht eine Variante gewählt wird, sondern der Reihe nach geprüft. Verworfen auch: eine `if/elif`-Kette, weil sie die Provenienz mischt und A2/A3 nicht je Regel einzeln erzwingt.
- **Katalog-Nachtrag nötig:** Chain of Responsibility — https://refactoring.guru/design-patterns/chain-of-responsibility (Seit: hoerwerk, RFC-180 Phase 1)

### <a id="m5"></a>M5 — Idempotent Receiver (Enterprise Integration Patterns)

- **Problem:** Das Kriterium „zweiter Lauf auf dieselbe Quelle erzeugt nichts Neues“ gilt in Phase 3 für doppelt zugestellte Webhooks (Phase-3-Kriterium „doppelte Zustellung erzeugt keine zweite Datei“). Es braucht einen Schlüssel, der Gleiches erkennt, und ein Protokoll, das der zweite Lauf prüft.
- **Muster:** Idempotent Receiver — https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html
- **Einsatz:** `hoerwerk/core/schluessel.py` (`bau_schluessel`), `hoerwerk/adapters/staging.py` (`StagingDatei`, Methode `finde`), `hoerwerk/service.py` (`baue_buch`); ab Phase 3 zwei Stufen: Auftragsschlüssel am Eingang `hoerwerk/core/auftrag.py` (`auftrag_schluessel`) und `hoerwerk/dienst.py` (`Dienst`, `nimm_an`), Bau-Schlüssel in der Bibliothek `hoerwerk/adapters/bibliothek.py` (`BibliothekAblage`, Methode `finde`)
- **Warum dieses:** Der Schlüssel ist ein SHA-256 über Quellinhalt, Bauplan und Programmversion, nicht über Name oder mtime. Der Sidecar `DIR/.bau/<schluessel>.json` hält Schlüssel und Ausgabe-SHA-256. Ein zweiter Lauf mit gleichem Schlüssel und passender Ausgabe überspringt. Verworfen: Größe plus mtime als Schlüssel, weil ein Kopiervorgang (Chris' Handablage, Syncthing) die mtime ändert und Gleiches dann als neu gilt. Verworfen auch: Byte-Gleichheit der Ausgabe als Nachweis, weil ffmpeg-Version und Container-Zeitstempel sie nicht garantieren. Sie wird gemessen, aber nicht verlangt.

### <a id="m6"></a>M6 — Guaranteed Delivery (Enterprise Integration Patterns)

- **Problem:** Chaptarr sendet den Webhook einmal. Stürzt der Dienst nach der Antwort ab und bevor der Bau eines 30-h-Buchs startet, wäre das Buch nie normalisiert und niemand merkt es.
- **Muster:** Guaranteed Delivery — https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html
- **Einsatz:** `hoerwerk/adapters/spool.py` (`Spool`, `schreibe_json_atomar`), `hoerwerk/dienst.py` (`Dienst`, `nimm_an`), `hoerwerk/webhook.py` (`do_POST`: Antwort erst nach `nimm_an`)
- **Warum dieses:** Der Auftrag ist zuerst eine Datei (tmp + `rename`, dann 202), der Worker liest den Spool beim Start neu. Verworfen: eine In-Memory-Queue, denn ein Neustart verlöre Aufträge. SQLite wäre mit einem Worker überdimensioniert.

### <a id="m7"></a>M7 — Dead Letter Channel (Enterprise Integration Patterns)

- **Problem:** Ein Auftrag, den die Regeln nicht entscheiden können (11 von 21 Spike-Büchern) oder dessen Ziel belegt ist, darf weder die Warteschlange blockieren noch verschwinden. Er muss mit Grund und Antwortweg sichtbar bleiben.
- **Muster:** Dead Letter Channel — https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html
- **Einsatz:** `hoerwerk/adapters/klaerung.py` (`KlaerungsOrdner`), `hoerwerk/dienst.py` (`Dienst`, `_verarbeite`; der Vertrag legt den Dienst nach dienst.py, ein service_dienst.py gibt es nicht)
- **Warum dieses:** Der Fall wird aus dem Spool genommen und als Ordner mit `fall.json` abgelegt, der Zustand daraus erzeugt die Metrik. Verworfen: Wiederholen in der Schleife, denn eine Sprache entscheidet sich nicht von selbst. Verworfen auch: nur eine Meldung ohne Ordner, denn dann fehlt der Override-Schlüssel.

### <a id="m8"></a>M8 — Health Check API (Microservices)

- **Problem:** Der Dienst hat keine Oberfläche. Hängt der Worker oder ist der Spool nicht mehr beschreibbar, merkt es niemand, und Chaptarrs Webhooks laufen ins Leere.
- **Muster:** Health Check API — https://microservices.io/patterns/observability/health-check-api.html
- **Einsatz:** `hoerwerk/webhook.py` (`gesundheit`, `GET /healthz`; Worker-Puls in Worker.lebt)
- **Warum dieses:** `/healthz` prüft Spool-Schreibbarkeit und Worker-Lebenszeichen. Der Compose-Healthcheck plus Label `autoheal=true` (Betriebsreife) hängen daran. Verworfen: Prozess-Liveness allein, denn ein Worker-Deadlock ließe den Prozess leben.

### <a id="m9"></a>M9 — Guardrails (KI-Architektur P11)

- **Problem:** Regel 4 übernimmt eine Modellausgabe (Whisper-Spracherkennung). Eine falsche Ablage ist schlimmer als eine Frage, und eine Störung des Modells darf keine Ablage erzwingen.
- **Muster:** Guardrails — docs/practices/llm-architecture.md#6-pattern-katalog-referenz
- **Einsatz:** `hoerwerk/core/ton.py` (`entscheide_ton`, `TON_SCHWELLE_PPM`), `hoerwerk/adapters/whisper_cli.py` (Frist)
- **Warum dieses:** Die Prüfung steht zwischen Modell und Entscheidung: Einigkeit zweier Stichproben, Schwelle 0,8, Frist 60 s, im Zweifel Enthaltung (gemessen: 0 Fehlentscheidungen an 337 Büchern). Verworfen: der Rohwert der ersten Stichprobe, weil das Messergebnis nur mit beiden Stichproben und der Schwelle belegt ist.

## Entscheidungen

### ADR-001 — Plan als reine Funktion mit versioniertem JSON-Format

- **Status:** angenommen (2026-11-25, Freigabe Chris)
- **Kontext:** Phase 2 (Umwandeln) und Phase 3 (Ablage) müssen dieselbe Entscheidung ausführen, die Phase 1 trifft, und sie muss
  reproduzierbar sein (RFC-180 A1).
- **Entscheidung:** `plan()` ist eine reine Funktion der Eingaben (ffprobe-JSON, Audnexus-Antworten je Region, Chaptarr-Buchdaten,
  Override-Tabelle, Regionsreihenfolge). Ausgabe JSON `schema: 1`, byte-stabil. Laufzeiten in ganzzahligen Millisekunden.
- **Einsatz:** `hoerwerk/core/plan.py`, `hoerwerk/core/serialisierung.py`
- Entwurf: `data/executor/rfc-180-p1-entwurf-brief-entwurf.md` (mit Antworten zu den 12 offenen Punkten)

### ADR-002 — Bau in Staging mit Idempotenz-Schlüssel und Sidecar

- **Status:** angenommen (2026-11-25, Freigabe Chris)
- **Kontext:** Phase 2 baut aus einem Plan eine `.m4b`; Phase 3 legt ab und muss doppelte Zustellung erkennen.
- **Entscheidung:** Schlüssel = SHA-256 über Quellinhalt, Bauplan und Programmversion. Ausgabe nach Prüfung atomar nach
  `<staging>/<bibliothek>/<relativ>`, Sidecar `<staging>/.bau/<schlüssel>.json` (`schema 1`) mit Schlüssel und Ausgabe-SHA-256.
  Tags im `keys`/`mdta`-Schema (`-movflags +use_metadata_tags`, wie der deutsche Bestand), Zuordnung nach ABS v2.38.0.
  Cover **nicht eingebettet** (ffmpeg schreibt mit `use_metadata_tags` kein `covr`, movenc master), sondern unverändert
  als `cover.jpg`/`cover.png` neben der Ausgabe; ABS bevorzugt `cover.*` im Buchordner (`BookScanner.js`). Chris 25.11.: A.
- **Einsatz:** `hoerwerk/core/schluessel.py`, `hoerwerk/adapters/staging.py`, `hoerwerk/service.py`
- Entwurf: `data/executor/rfc-180-p2-entwurf-brief-entwurf.md`

### ADR-003 — Dienst mit Spool, Ablage in der Bibliothek, Klärung über Alertmanager

- **Status:** angenommen (2026-11-25, Freigabe Chris)
- **Kontext:** Phase 3 legt nach einem Chaptarr-Import ohne Handgriff in `audiobook`/`hoerbuecher` ab; etwa 60 % der Spike-Bücher brauchen Klärung.
- **Entscheidung:** Container im Stack `mediarr` (Netze `mediarr` und `mediarr_default`), Webhook schreibt den Auftrag in einen Spool
  vor 202 (M6). Arbeitsordner in der Zielbibliothek (`.hoerwerk-arbeit/`), Ablage per `os.link` (belegt → Klärung, nie ersetzen).
  Sperre älter als 7 h wird übernommen. Klärungsfälle als Ordner mit `fall.json` (M7), sichtbar über textfile-Metrik → Alertmanager
  (eigene Route, keine Auto-Remediation) → Ops-Raum. Chris' Antwort wird dauerhafte Override-Zeile.
- **Einsatz:** `hoerwerk/dienst.py`, `hoerwerk/webhook.py`, `hoerwerk/adapters/{spool,bibliothek,klaerung,chaptarr_api,abs_api,http_json,prom_textfile}.py`, `scripts/chaptarr_einrichten.py`, `Dockerfile`, `docker-compose.hoerwerk.yml`
- **Bau-Abweichungen:** Sidecars liegen in der Bibliothek (`<bibliothek>/.hoerwerk-bau/`), nicht im Zustandsordner, weil `BibliothekAblage` laut Vertrag nur die Wurzel kennt. `bau-laeuft` zählt nicht als Versuch (sonst ginge ein Neustart nach hartem Abbruch in die Klärung, bevor die Sperre nach 7 h übernommen wird). Klärungsarten: `klaerung` (Plan), `konflikt` (`ziel-belegt`; `ordner-konflikt`, wenn über dem Ziel lose Audiodateien liegen, die ABS die Ablage verschlucken ließen, Nachtrag 26.11.), `fehler` (Laufzeitfehler nach drei Versuchen oder Befund des Baus).
- Entwurf: `data/executor/rfc-180-p3-entwurf-brief-entwurf.md`

### ADR-004 — Sprache am Ton mit whisper.cpp im Image, Enthaltung im Zweifel

- **Status:** angenommen (2026-11-26, Chris: „Ja“ auf whisper.cpp und Modell fest im Image; Entwurf freigegeben von Jasnah)
- **Kontext:** 16 der 25 Spike-Bücher gingen wegen `sprache-unbekannt` in die Klärung: Audnexus, Datei-Tag und Chaptarr nennen
  keine Sprache. Gemessen an 337 Büchern (Phase 4, Schritt 1): zwei Stichproben bei ⅓ und ⅔, Einigkeit und `p ≥ 0,8` → 0 Fehlentscheidungen.
- **Entscheidung:** Regel 4 als letztes Glied der Sprachkette (M4), nur wenn 0–3 nichts liefern. Die Shell fragt den Port
  `Tonerkenner` höchstens einmal und reicht den Befund als `PlanEingabe.ton` zurück (M2); `plan()` bleibt rein. Adapter
  `WhisperCliErkenner`: ffmpeg schneidet je Stelle 30 s als 16-kHz-Mono-WAV in einen Temp-Ordner, dann `whisper-cli -l auto -dl`
  (whisper.cpp v1.8.3 = `2eeeba56…`, `ggml-base`, CPU, `-t 4`). Frist 60 s je Buch am Adapter, jeder Kindprozess mit dem Rest als
  Timeout. Eine leere Stichprobe (defekte Quellstelle, gemessen an drei Büchern) wird vor Whisper erkannt (`stichprobe-leer`), ohne
  zweiten Versuch. `sprache.ton` erscheint additiv in `schema: 1`, nur wenn Regel 4 lief; ohne sie sind Pläne byte-gleich zu vorher.
  Schalter `HOERWERK_TON` (`live|aus`, im Code `aus`, im Image `live`) und `--ton live|aus|kassette:DIR`; bei `live` ohne Modell
  oder Programm Exit 2 statt stiller Klärung. Kostenzeile `ton <quelle>: <s> s, <code|enthalten:grund>` auf stderr, Zähler
  `hoerwerk_ton_sekunden_total` und `hoerwerk_ton_enthaltungen_total{grund}` im textfile.
- **Verworfen:** Detektor vor jedem Plan (≈ 90 min für 337 Bücher), Callback in `plan()`, Ergebnis-Cache, Schwelle oder Frist aus
  der Umgebung (A1), `p` als Gleitkommazahl, Netzdienst für Whisper.
- **Einsatz:** `hoerwerk/core/ton.py`, `hoerwerk/core/sprache.py` (`regel_ton`), `hoerwerk/core/plan.py` (`braucht_ton`),
  `hoerwerk/service.py` (`plane_mit_ton`), `hoerwerk/adapters/{whisper_cli,ton_kassette}.py`, `hoerwerk/cli.py`, `hoerwerk/webhook.py`,
  `hoerwerk/dienst.py`, `Dockerfile` (Stufe `whisper`), `docker-compose.hoerwerk.yml`
- Entwurf: `data/executor/rfc-180-p4-entwurf-brief-entwurf.md` (mit Antworten Jasnah 1–10)
