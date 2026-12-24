# syntax=docker/dockerfile:1
# MusicMind for Plex — Dockerfile
#
# Two variants via a build arg, not two separate Dockerfiles (avoids
# drift between them):
#
#   docker build --build-arg VARIANT=slim -t musicmind:slim .   (default)
#   docker build --build-arg VARIANT=full -t musicmind:full .
#
# slim: plain `essentia` only. Synapse's core BPM/key/danceability
#       measurement works immediately. VI (voice/instrumental
#       detection) is unavailable — the app already handles this
#       gracefully (the existing "no_essentia" state), no new error
#       handling needed here.
#
# full: `essentia-tensorflow` (adds real TensorFlow — a genuinely
#       large dependency, hundreds of MB). VI becomes *capable*.
#       The actual VI model file is never baked into this image
#       layer, deliberately — it's a CC BY-NC-SA licensed file, and
#       .gitignore already states the real principle for this repo:
#       "link don't bundle". docker-entrypoint.sh downloads it
#       directly from essentia.upf.edu (the original source) into a
#       persistent volume on first boot, automatically, only for the
#       full variant, so redistributing this image never carries
#       someone else's licensed file along with it.
#
# Runs as root, matching how this app already runs in its existing
# real-world deployment (Synology DSM via pm2) — a conscious choice,
# not an oversight, since getting a non-root user's permissions right
# for arbitrary host-side volume mounts can't be verified without a
# real Docker environment to test against. A hardened non-root setup
# is a reasonable future improvement once this base path is proven.

FROM node:24-slim AS node
FROM ghcr.io/astral-sh/uv:0.9.8 AS uv

FROM python:3.14-slim

COPY --from=node /usr/local/ /usr/local/

ENV REFLEX_USE_NPM=1
ENV REFLEX_DIR=/app/.reflex
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
ENV UV_LINK_MODE=copy
ENV PATH="/opt/venv/bin:${PATH}"

# System dependencies:
#   ffmpeg   — transcode fallback for files fpcalc/essentia can't
#              read directly (proven pattern, recovers most real
#              production failures rather than giving up)
#   sqlite3  — CLI, for direct DB inspection/debugging convenience
#              (the app itself only needs Python's built-in sqlite3
#              module, already part of the base image)
#   curl     — used by docker-entrypoint.sh for the full variant's
#              first-run model download
#   procps   — general container debugging convenience (ps, etc.)
#
# essentia is a compiled C++ library — its own build docs list real
# system dependencies (libfftw3, libyaml, libsamplerate, libtag,
# etc.) for compiling from source. Deliberately NOT added here
# speculatively: guessing at exact package version numbers risks
# breaking this entire apt-get install atomically if even one
# doesn't exist in this specific Debian release, which is a worse
# failure mode than a discoverable Python import error. If essentia
# fails to import at runtime with a "shared library not found"
# error, see DOCKER.md's troubleshooting section for how to diagnose
# and add exactly what's actually missing.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    sqlite3 \
    curl \
    procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Resolve and install third-party packages before copying the application.
# Keep the base layers shared between variants.
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
ARG VARIANT=slim
ENV MUSICMIND_VARIANT=${VARIANT}
RUN --mount=type=cache,target=/root/.cache/uv \
    case "$VARIANT" in slim|full) ;; *) echo "Unknown variant: $VARIANT" >&2; exit 1 ;; esac \
    && uv sync --locked --no-dev --no-install-project --extra "$VARIANT"

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --extra "$VARIANT"

# Build the Reflex frontend while no credentials are present. At runtime the
# entrypoint seeds the database settings before starting the single-port ASGI server.
# Keep npm's download cache off the Docker storage disk during export.
# Reflex production startup also builds the frontend, so retain node_modules.
ARG BUILD_VERSION=development
ARG BUILD_REVISION=unknown
ENV MUSICMIND_BUILD_VERSION=${BUILD_VERSION}
ENV MUSICMIND_BUILD_REVISION=${BUILD_REVISION}
RUN --mount=type=tmpfs,target=/root/.npm \
    reflex export --no-zip --no-ssr

# bin/fpcalc is a real, committed binary (statically-linked x86-64
# Linux, verified — no glibc compatibility concerns on this base
# image) but git doesn't reliably preserve the executable bit across
# clones/COPY operations. Set it explicitly rather than assume.
RUN chmod +x bin/fpcalc docker-entrypoint.sh

# Real, separate volumes for anything that must survive a container
# rebuild: the database, logs, and (full variant only) the
# downloaded VI model. Back up the settings key separately
# when it is mounted outside the data volume.
VOLUME ["/app/data", "/app/models"]

EXPOSE 8787

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python3", "-m", "musicmind_cli", "serve", "--production"]
