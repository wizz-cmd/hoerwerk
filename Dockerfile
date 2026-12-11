# hoerwerk-Dienst (RFC-180 Phase 3): Webhook, Worker, Ablage in die Bibliothek; Phase 4: Sprache am Ton (whisper.cpp).
# Ubuntu 24.04, weil dessen ffmpeg (6.1.1) das ist, gegen das Phase 2 gemessen und getestet wurde
# (Cover-Befund, ADR-002). Digest gepinnt am 2026-11-25 (Tag 24.04); die einzige Pin-Stelle für beide Stufen.
ARG UBUNTU=ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b

# Stufe whisper (RFC-180 Phase 4, ADR-004): der Bau aus messung/Dockerfile.whisper, mit dessen Pins und CMake-Flags,
# weil nur dieser Bau gemessen ist. Tag und Commit doppelt gepinnt (ein Tag kann wandern), Modell per SHA-256.
FROM ${UBUNTU} AS whisper
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
ARG WHISPER_TAG=v1.8.3
ARG WHISPER_COMMIT=2eeeba56e9edd762b4b38467bab96c2517163158
RUN git clone --depth 1 --branch ${WHISPER_TAG} https://github.com/ggml-org/whisper.cpp /src \
 && test "$(git -C /src rev-parse HEAD)" = "${WHISPER_COMMIT}" \
 && cmake -S /src -B /src/build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
 && cmake --build /src/build -j4 --target whisper-cli
ARG MODELL_SHA256=60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe
RUN curl -fsSL -o /ggml-base.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin \
 && echo "${MODELL_SHA256}  /ggml-base.bin" | sha256sum -c -

FROM ${UBUNTU}

# Kein pip, keine Laufzeitabhängigkeit: Standardbibliothek plus ffmpeg/ffprobe aus dem Paketmanager.
# Der Build bricht ab, wenn das Archiv ein anderes ffmpeg als 6.1 liefert; dann erst neu messen.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && ffmpeg -hide_banner -version | head -n 1 | grep -q '^ffmpeg version 6\.1\.' \
 && printf '#!/bin/sh\nexec python3 -m hoerwerk "$@"\n' > /usr/local/bin/hoerwerk \
 && chmod 0755 /usr/local/bin/hoerwerk

# Vor dem Code, damit eine Code-Änderung die Whisper-Stufe nicht neu baut. Fehlt eine Laufzeitbibliothek, bricht der
# Bau hier ab statt beim ersten Buch (die Messung lief mit denselben Paketen).
COPY --from=whisper /src/build/bin/whisper-cli /usr/local/bin/whisper-cli
COPY --from=whisper /ggml-base.bin /modell/ggml-base.bin
RUN ! ldd /usr/local/bin/whisper-cli | grep -q 'not found'

WORKDIR /app
COPY hoerwerk/ /app/hoerwerk/
# HOERWERK_TON=live: serve und plan prüfen whisper-cli und Modell beim Start (Exit 2, wenn eins fehlt).
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOERWERK_TON=live

EXPOSE 8080
ENTRYPOINT ["hoerwerk"]
CMD ["serve"]
