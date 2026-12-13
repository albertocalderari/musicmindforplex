#!/bin/bash
# MusicMind for Plex container bootstrap.
set -e

export MUSICMIND_DEFAULT_DB_PATH=/app/data/musicmind.db
MODELS_DIR="/app/models"
mkdir -p "$(dirname "${MUSICMIND_DB_PATH:-$MUSICMIND_DEFAULT_DB_PATH}")" "$MODELS_DIR"

# Import the previous container configuration once before the web server starts.
# Worker pods and maintenance commands read settings without seeding anything.
server_args=("$@")
if [ "${server_args[1]}" = "/app/musicmind-start.py" ]; then
    server_args=("${server_args[0]}" "${server_args[@]:2}")
fi
if [ "${server_args[0]}" = "python3" ] && [ "${server_args[1]}" = "-m" ] &&
   [ "${server_args[2]}" = "musicmind_cli" ] && [ "${server_args[3]}" = "serve" ]; then
    legacy_args=()
    if [ -f /app/config.py ]; then
        legacy_args=(--legacy-file /app/config.py)
    fi
    python3 -m musicmind_cli settings import --if-empty "${legacy_args[@]}"
fi

# --- Job 2: download the VI model, full variant only ---
VI_MODEL_PATH="$MODELS_DIR/voice_instrumental-musicnn-msd-1.pb"
VI_MODEL_URL="https://essentia.upf.edu/models/classifiers/voice_instrumental/voice_instrumental-musicnn-msd-1.pb"

if [ "$MUSICMIND_VARIANT" = "full" ] && [ ! -f "$VI_MODEL_PATH" ]; then
    echo "Full variant, VI model not found — downloading from essentia.upf.edu..."
    if curl -fsSL "$VI_MODEL_URL" -o "$VI_MODEL_PATH.tmp"; then
        mv "$VI_MODEL_PATH.tmp" "$VI_MODEL_PATH"
        echo "VI model downloaded successfully."
    else
        echo "WARNING: VI model download failed — VI will be unavailable"
        echo "until this succeeds on a future restart. Synapse's core"
        echo "BPM/key/danceability measurement is unaffected."
        rm -f "$VI_MODEL_PATH.tmp"
    fi
fi

exec "$@"
