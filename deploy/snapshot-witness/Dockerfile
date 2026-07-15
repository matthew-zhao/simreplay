# syntax=docker/dockerfile:1.7

ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SIMREPLAY_WITNESS_LISTEN_HOST=0.0.0.0 \
    SIMREPLAY_WITNESS_LISTEN_PORT=8080 \
    SIMREPLAY_WITNESS_REPLAY_DATABASE=/var/lib/simreplay-witness/replay.sqlite3 \
    SIMREPLAY_WITNESS_OPENSSL=/usr/bin/openssl

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates openssl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 65532 witness \
    && useradd --uid 65532 --gid 65532 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin witness

WORKDIR /opt/simreplay
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --no-cache-dir . \
    && mkdir -p /var/lib/simreplay-witness \
    && chown 65532:65532 /var/lib/simreplay-witness

USER 65532:65532
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-m", "simreplay.snapshot_witness_service", "healthcheck"]

ENTRYPOINT ["python", "-m", "simreplay.snapshot_witness_service"]
CMD ["serve"]
