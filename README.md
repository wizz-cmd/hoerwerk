# hoerwerk

A deterministic post-processor for audiobooks. It sits between [Chaptarr](https://github.com/chaptarr) and your
library: after every import it builds one M4B per book with proper chapters, files it by author and series, and
routes it to the library for its language. Anything it cannot decide safely goes to a review folder instead of being
guessed.

> **Status:** 0.1.0, built for one setup and running there since November 2026: Chaptarr webhook as the only source,
> two languages (English and German), Audiobookshelf as the library. The code, CLI output and design docs are in
> German; this README is the English entry point. Generalizing it (more sources, naming templates, more libraries) is
> planned, depending on interest.

## What it does

For each imported book:

- **One M4B.** MP3s are re-encoded to AAC, never above the source bitrate; AAC is copied as is. The cover is saved as
  `cover.jpg` next to the file.
- **Chapters**, first match wins:
  1. Audible chapters via [Audnexus](https://github.com/laxamentumtech/audnexus), but only if the Audible runtime
     matches the file within 60 s (a wrong ASIN otherwise brings the chapters of a different edition),
  2. the chapters embedded in the file,
  3. one chapter per file. Numbered parts become "Part 12" instead of "Book Title (12 of 57)".
- **Series** from Audible, Chaptarr, the album tag or the file name.
- **Language**, and with it the library, first match wins: your earlier answer → Audible → file tag → Chaptarr →
  [whisper.cpp](https://github.com/ggml-org/whisper.cpp) on two 30-second samples. Whisper only counts if both samples
  agree with p ≥ 0.8.
- **Filing:** `Author/Title/Title.m4b`, with a series `Author/Series/02 - Title/02 - Title.m4b`.
- **Afterwards** it asks Audiobookshelf to rescan that library and sets the book to unmonitored in Chaptarr.

Guarantees, each backed by a test (see `ARCHITECTURE.md`, table "Invarianten"):

- never overwrites an existing file and never writes into Chaptarr's folder (mounted read-only),
- an output appears only after it passed a check, never as a partial file,
- idempotent and restart-safe: a job is on disk before the webhook gets its `202`,
- the core is pure functions without I/O; no LLM anywhere. The only model is Whisper, and only for rule 5 above.

From my library: Whisper decided 315 of 336 books with 0 errors, and found four German books in the English library.

## Review cases

If hoerwerk cannot decide (unknown language, unknown author or title, target path already taken), it creates a folder in the
review directory with a `fall.json` and symlinks to the source files, and exposes the metric
`hoerwerk_klaerung_offen` for alerting (Prometheus textfile format). You answer on the command line:

```sh
docker exec hoerwerk hoerwerk faelle                 # list open cases
docker exec hoerwerk hoerwerk antwort <case> english  # or german; remembered for every later delivery
docker exec hoerwerk hoerwerk neu <case>              # retry after you fixed something by hand
```

## Install

Requirements: Docker, Chaptarr, Audiobookshelf. The image (Ubuntu 24.04, ffmpeg 6.1, whisper.cpp with the `base`
model) is about 350 MB.

1. Copy [`docker-compose.example.yml`](docker-compose.example.yml) into your Compose project and adjust the paths. Mount
   Chaptarr's audiobook root read-only **under the same path Chaptarr uses**, so the paths in the webhook payload
   resolve.
2. Set `CHAPTARR_API_KEY` and `ABS_API_KEY` (an Audiobookshelf API token), e.g. in an `.env` file.
3. Point Chaptarr at hoerwerk. The script sets up the webhook (on import, `POST http://hoerwerk:8080/hook/chaptarr`)
   and turns off Chaptarr's own MP3-to-M4B conversion, which would otherwise drop the chapters:

   ```sh
   CHAPTARR_URL=http://localhost:8789 CHAPTARR_API_KEY=... python3 scripts/chaptarr_einrichten.py --pruefen  # check only
   CHAPTARR_URL=http://localhost:8789 CHAPTARR_API_KEY=... python3 scripts/chaptarr_einrichten.py            # apply
   ```

### Configuration

| Variable | Default | Meaning |
|---|---|---|
| `CHAPTARR_URL`, `CHAPTARR_API_KEY` | `http://chaptarr:8789`, — | Chaptarr API |
| `ABS_URL`, `ABS_API_KEY` | `http://ts-audiobookshelf:80`, — | Audiobookshelf API |
| `HOERWERK_BIB_AUDIOBOOK` | `/bib/audiobook` | English library |
| `HOERWERK_BIB_HOERBUECHER` | `/bib/hoerbuecher` | German library |
| `HOERWERK_ABS_ORDNER` | `audiobook=/audiobooks;hoerbuecher=/hoerbuecher` | each library's folder as Audiobookshelf sees it |
| `HOERWERK_KLAERUNG` | `/klaerung` | review cases |
| `HOERWERK_ZUSTAND` | `/zustand` | spool, answers (`overrides.json`), state |
| `HOERWERK_TEXTFILE` | `/textfile/hoerwerk.prom` | metric file; must be writable, or the health check fails |
| `HOERWERK_PFAD_ABBILDUNG` | empty | `FROM=TO;...` if Chaptarr's paths differ from the container's |
| `HOERWERK_AUDNEXUS` | `live` | `live` or `aus` (off) |
| `HOERWERK_TON` | `live` in the image | Whisper language detection, `live` or `aus` (off) |
| `HOERWERK_ADRESSE` | `0.0.0.0:8080` | listen address |

There is no authentication on the webhook. Do not publish the port; keep it on the Docker network with Chaptarr.

## Dry run without the service

`hoerwerk plan` shows what would happen to a book, without writing anything:

```sh
docker run --rm -v /path/to/books:/books:ro ghcr.io/wizz-cmd/hoerwerk plan --json "/books/Some Book"
```

## Development

Python 3.12, standard library only; tests need `pytest` and `ffmpeg`/`ffprobe`:

```sh
python3 -m pytest -q
```

Network calls are replaced by recorded responses (`tests/contract/fixtures/kassetten/`), so the tests run offline.

## AI involvement

Extensive. The code and the tests were written by AI coding agents (Claude Code), in a fixed order: a design first,
then contract tests, then the code against those tests. I set the requirements, made the design decisions and checked
the results against my own library.

## License

[AGPL-3.0-or-later](LICENSE)
