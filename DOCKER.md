# Running MusicMind for Plex with Docker

## Choosing slim vs. full

**Slim** (default): plain `essentia`. Synapse's core measurement —
real BPM, key, and danceability from the actual audio — works
immediately. Voice/Instrumental detection (VI) is unavailable.

**Full**: adds `essentia-tensorflow` (a genuinely large dependency —
real TensorFlow, hundreds of MB) so VI becomes capable. The actual
VI model file is _not_ baked into either image — it's a CC BY-NC-SA
licensed file, downloaded automatically on first boot directly from
essentia.upf.edu (the original source) into a persistent volume,
never redistributed as part of this image.

If you're not sure, start with slim. Each variant is its own
independent Portainer stack with its own data volume, so testing
both side by side never risks cross-contaminating either one. If you
later want to move from slim to full and carry your existing
database over instead of starting fresh, that's a manual step (stop
the slim stack, point the full stack's `musicmind_full_data` volume
at the same underlying data) — not automatic with this setup, since
keeping the two fully isolated by default is safer for real testing.

## Quick start — Portainer

**Use the Repository method, not Web editor.** This compose file
builds its own image from the Dockerfile in this repo (`build:
context: .`) — that build needs the actual `Dockerfile`,
`pyproject.toml`, and `docker-entrypoint.sh` files on disk, not
just the compose YAML's text. Pasting the compose file into
Portainer's Web editor gives Portainer only that text, with none of
the files the build actually needs — it'll fail with an error like
`failed to read dockerfile: ... no such file or directory`. The
Repository method has Portainer clone the whole repo itself, so
every file the build needs is actually present.

1. In Portainer: **Stacks** (left sidebar) → **Add stack**.
2. Name it (e.g. `musicmind-slim` or `musicmind-full`).
3. Under **Build method**, choose **Repository** (not Web editor).
   Fill in:
   - **Repository URL:**
     `https://github.com/earthmonkey419/musicmindforplex.git`
   - **Repository reference:** `refs/heads/main`
   - **Compose path:** `docker-compose.slim.yml` **or**
     `docker-compose.full.yml` (not both — they're separate stacks
     by design, not one combined file, so you can run either
     independently and switch later without conflict)
4. Open **Advanced Mode** and set `MUSIC_PATH` to the actual music directory on the Docker host. Set `MUSICMIND_PORT` if you need a port other than 8787. Enter changes as plain `KEY=VALUE` lines.

   If Plex runs in a separate container, its reported path may use a different mount name. Check the Plex container's mount source and destination. Mount the host media path in MusicMind, then map the Plex-reported prefix to MusicMind's local path under **Settings → Audio analysis**. For example, map `/music` to `/volume1/music`.

5. **Deploy the stack.** The app prepares the SQLite schema at startup. The full image also downloads the VI model if its volume is empty.
6. Open **Admin → Settings** and save your Plex connection and OpenAI key. Add Last.fm and AcoustID credentials as needed. Set the Plex library name to match its section name in Plex.
7. Run the initial ingestion from the container. The Docker Compose stack serves the web app and runs standalone commands. In-browser background jobs and the schedule dispatcher require the [Kubernetes deployment](docs/rework/03-kubernetes.md).

   ```bash
   docker exec -it musicmind-slim python3 -m musicmind_cli ingest
   ```

   For the full stack, use `musicmind-full` as the container name.

## Quick start — command line

```bash
export MUSIC_PATH=/path/to/your/real/music/folder
docker compose -f docker-compose.slim.yml up -d --build
docker compose -f docker-compose.slim.yml logs -f
```

Open `http://YOUR_HOST:8787/settings` to configure the installation. Swap in `docker-compose.full.yml` for the full variant.

## Build and publish an image

Run `make build` to build and push the full `linux/amd64` image to
`containers.calderari.uk/musicmindforplex`. Docker must already be logged into
the registry. It publishes both a commit-based tag (with `-dirty` when tracked
files have uncommitted changes) and the `full` variant tag.
The image tag is also shown as the build ID in the UI footer.

Override the destination, variant, platform, or tag when needed:

```bash
make build CONTAINER_VARIANT=slim
make build CONTAINER_IMAGE=your-registry/musicmind CONTAINER_TAG=your-release
```

`CONTAINER_PLATFORM` defaults to `linux/amd64`. This target builds and publishes
the image; update your deployment separately to run it.

## Getting your Plex token

See the main README for the standard way to find your Plex token
(via any existing media file's "Get Info" → "View XML" in the Plex
web app, or Plex's own support article on the subject).

## Installation environment and upgrades

| Variable | Purpose |
| --- | --- |
| `MUSIC_PATH` | Required by the Compose media mount. Set it to the real directory on the Docker host. |
| `MUSICMIND_PORT` | Host port. Defaults to 8787. |
| `MUSICMIND_DB_PATH` | SQLite file inside the container. Defaults to `/app/data/musicmind.db`. Keep any custom path on persistent storage. |
| `MUSICMIND_SETTINGS_KEY_FILE` | Readable Fernet key file mounted into the container. By default the app creates a restricted key file alongside the database on the first credential save. Preserve this file if you restore the database. |

On upgrade, preserve the existing database volume and set `MUSICMIND_DB_PATH` explicitly if the old install used a different file. The web-server entrypoint can seed SQLite once from a mounted `/app/config.py` or legacy integration environment. On later starts, saved settings take precedence. After checking the import in Settings, remove the old integration values from the container environment and retire the legacy file. The [configuration work file](docs/rework/04-configuration.md) lists the imported values.

Protect the installation with authentication at the ingress if users outside your trusted network can reach it. Apply that protection to the browser pages, Reflex event transport and HTTP routes.

## Volumes

- `musicmind_slim_data` / `musicmind_full_data` — the real database,
  survives rebuilds and upgrades. Back it up with its settings key. If
  you mounted the key separately, back it up separately. Named separately per variant since they're now
  independent stacks — see the note above about switching variants
  later if you want one to carry over the other's data instead.
- `musicmind_full_models` — full variant only. The downloaded VI
  model. Deleting this volume just means it re-downloads on the
  next start.
- Your music library — mounted **read-only**. This app never writes
  to your music files.

## Running scripts manually inside the container

Everything documented in the Guide's CLI Commands section works the
same way here, just prefixed with `docker exec` (container name is
`musicmind-slim` or `musicmind-full`, matching whichever you deployed):

```bash
docker exec -it musicmind-slim python3 -m musicmind.enrichment.resolve_recording_mbids --dry-run
docker exec -it musicmind-slim python3 -m musicmind.lastfm.sync --rematch
```

## Troubleshooting

**"No module named 'essentia'" or a shared library error on first
Synapse/VI run** — essentia is a compiled C++ library, and its own
build documentation lists real system dependencies (`libfftw3`,
`libyaml`, `libsamplerate`, `libtag`, `libsndfile`, and similar).
The Dockerfile deliberately doesn't guess at these package names up
front, since a wrong version number would break the entire build.
If you hit this:

```bash
docker exec -it musicmind-full python3 -c "import essentia"
```

Whatever the real error names as missing, install the runtime
package for it (not the `-dev` version) in the Dockerfile's
`apt-get install` line and rebuild. Worth reporting back what was
actually needed, so the Dockerfile can be updated for everyone.

## A few honest things worth knowing

- This container runs as `root`, so files it creates on disk (the
  database, the downloaded VI model) will be owned by root. Worth
  knowing if you ever inspect or back up those files directly on
  the host filesystem.
- The Reflex frontend and FastAPI compatibility API run on a single
  production ASGI server at port 8787. The compatibility handlers still
  delegate to the existing Flask backend until that migration is complete.
