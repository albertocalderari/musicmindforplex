# Architecture before the December rework

Reviewed 12 December 2026 before the rework. Some files have since moved or been removed. See the [current architecture](architecture.md). The [repository reference](repository-reference.md) describes the intended package boundaries.

MusicMind runs the browser UI, HTTP compatibility routes and scheduled work in one backend deployment. They share a SQLite database and a Plex library. The main architectural issue is that Flask handlers also serve as the application interface for Reflex. A change to a playlist rule can therefore involve UI state, HTTP payloads, SQL and Plex calls.

## Runtime map

```mermaid
flowchart TD
    Browser[Browser] -->|UI events| UI[Reflex UI state]
    HTTP[HTTP callers] --> API[FastAPI compatibility routes]
    UI -->|internal test client| Flask[Flask handlers]
    API -->|internal test client| Flask
    Flask --> Brain[Search and playlist logic]
    UI -->|direct queries| DB[(SQLite)]
    Flask --> DB
    Brain --> DB
    Brain --> Plex[Plex]
    Brain --> AI[OpenAI]
    UI --> Jobs[Detached Admin jobs]
    Jobs --> Modules[Import and analysis modules]
    Modules --> DB
    Life[Reflex lifespan] --> Sync[Hourly history imports]
    Life --> Daily[Daily For You]
    Sync --> Plex
    Sync --> Last[Last.fm]
    Sync --> DB
    Daily --> DB
    Daily --> Plex
    Daily --> AI
    Daily --> Feeds[BBC News and Wikipedia]
```

Arrows show calls or dependencies. The diagram omits the CLI shortcuts and some Admin routes.

The [container entrypoint](../docker-entrypoint.sh) uses a mounted configuration or generates one from environment variables. The [Dockerfile](../Dockerfile) starts `python3 -m musicmind_cli serve --production`. The [CLI](../musicmind_cli/cli.py) launches Reflex on port 8787 by default. Its other commands can initialise the schema, ingest the library or run For You without starting the web server.

[Backend wiring](../musicmind_ui/musicmind_ui.py) registers pages, installs FastAPI through `api_transformer` and registers three lifespan tasks. The Flask app (`web/app.py`) handles requests inside the backend. This path requires no separate Flask listener.

## How a playlist reaches Plex

1. The [Reflex state class](../musicmind_ui/state.py) holds the browser session's prompt, filters and draft. Its preview event calls `_legacy` on a worker thread. That helper sends an in-process request to Flask's `/preview` route.
2. An HTTP caller can reach the same route through FastAPI. The bridge forwards the method, path, query string, body and content type. It handles event streams separately. It does not forward arbitrary headers or cookies, so any future authentication scheme must account for that boundary.
3. Flask interprets the request and combines detected intent with explicit filters. brain.py (`musicmind/brain.py`) provides classification, SQLite search, query logging and track ordering. Reflex receives the preview and lets the user edit the draft.
4. Saving sends the name, ordered Plex rating keys and prompt to `/create`. The manual creation path resolves tracks, deletes same-name playlists and creates a replacement. The daily publisher updates an existing playlist in place. **Saving a manual draft as For You can therefore replace the playlist ID** even though the scheduler preserves it.

The HTTP handlers can operate independently of `rx.State`. Browser session state belongs to Reflex, while playlist contents and job results live outside the session. Keeping these interfaces in one deployment is compatible with stateless HTTP requests.

## Data ownership

| Data | Current owner and behaviour |
| --- | --- |
| Library and published playlists | Plex holds the live items. [Ingest](../musicmind/application/ingest.py) imports library metadata into SQLite. Search reads the local catalogue, so a preview can reference a track that has since disappeared from Plex. |
| Catalogue and derived features | [Schema initialisation](../musicmind/db/schema.py) defines tracks, tags, artist metadata, audio features, fingerprints, listening relationships and query history. Analysis and enrichment commands populate these tables. |
| Listening history | [Plex history](../musicmind/plex/history.py) deduplicates events by server, account and history key. [Last.fm](../musicmind/lastfm/sync.py) stores scrobbles and loved tracks. [iTunes imports](../musicmind/application/itunes.py) supply additional listening data. [Listening queries](../musicmind/application/listening.py) combine sources for the timeline. |
| Daily decisions | [For You](../musicmind/application/for_you.py) owns the date-keyed `for_you_runs` table. Its payload stores the ordered picks, context, fallback flag and validation diagnostics. |
| Admin execution | [Job management](../musicmind_ui/jobs.py) stores PIDs, status, progress and output under `PROJECT_ROOT/job_logs`. A worker restart can recover status if the files and process remain available. |

The database path comes from configuration. The generated container configuration uses `/app/data/musicmind.db`. Schema creation is distributed. For example, the Plex importer creates `plex_play_events` and the daily job creates `for_you_runs`. A fresh `db init` alone does not establish every feature table.

## Scheduled work and recovery

Reflex starts each enabled scheduler in a daemon thread and signals it to stop on shutdown. These jobs run inside the backend process. Each backend instance can start its own schedulers.

| Task | Timing and failure handling |
| --- | --- |
| Plex history (`musicmind/plex/scheduler.py`) | Runs at startup and on the hour with configured credentials. A failure waits until the next hour. The importer ignores duplicate event keys. |
| Last.fm (`musicmind/lastfm/scheduler.py`) | Runs at startup and on the hour when enabled and configured. A file lock coordinates sync attempts. Busy or failed attempts retry after five minutes. |
| [For You](../musicmind/application/for_you.py) | Checks at startup and at local midnight, defaulting to Europe/London. Busy or failed runs retry after five minutes. A database-adjacent file lock guards the daily run. |

### For You publication

1. Check for a completed 30-track run for the local date. If one exists, return its saved payload without checking Plex for later edits.
2. Check live Plex history for plays of current playlist tracks by the configured account since publication. A qualifying play keeps the mix. The same check runs again just before writing.
3. Reuse pending picks when available. Otherwise refresh Plex history, build a candidate pool from the catalogue and listening data, and collect dated BBC headlines and Wikipedia events. OpenAI selects from the pool using structured output. Transient failures get bounded retries, and invalid selections get one correction attempt. Personal picks provide a fallback. The final order accounts for recent opening artists.
4. Commit the payload as `pending`, publish to Plex, verify membership and exact order, then commit `completed` with a timestamp. A failed Plex write leaves the day's choices available for retry without another model call.

**A single play can keep a mix indefinitely.** Plex supplies track plays, so listening elsewhere can count. When the track set still matches the last completed run, each check uses that run's publication time. Skipping a day leaves that time unchanged. The same play can qualify again while Plex retains it. This matters when diagnosing a playlist that appears stuck.

### Admin work

The [Admin runner](../musicmind_ui/jobs.py) starts detached processes using the command registry (`musicmind/commands.py` at the time). Full sync calls `_run_fullsync_pipeline` in web/app.py (`web/app.py`). Ingest gates the remaining stages. A thread pool schedules up to six independent stages, each running a module in a subprocess. Failed prerequisites cause dependent stages to be skipped. This execution model is separate from the three scheduled threads.

## Review and recommended order of work

| Priority | Finding | Recommended change and verification |
| --- | --- | --- |
| 1 | Database connections and configuration reads appear in UI state, Flask, search and jobs. Each caller makes its own decisions about connection lifetime and transactions. | Start with playlist preview. Introduce a required database client that owns connections and expose a search operation. Preserve filter behaviour and ordering with [playlist tests](../tests/test_playlist_order.py). |
| 2 | Reflex and FastAPI both depend on Flask request and response shapes. Full sync also depends on a web module. | Extract preview and creation into application functions. Have both adapters call them directly. Compare the same inputs through UI and HTTP, including errors. Move full-sync orchestration out of Flask independently and check [job groups](../tests/test_job_groups.py). |
| 3 | Daily selection, external requests, SQL and publication share one module. `run_daily` creates missing clients internally. | Supply required database, Plex, context and OpenAI clients through `application/builder.py`. Keep retry and publication rules in the application. Preserve [pending-run recovery, listening checks and ordering](../tests/test_for_you.py). |
| 4 | Scheduler ownership follows backend startup. File locks only coordinate processes that share the same lock files and filesystem locking semantics. | Before scaling backend replicas, define one scheduler owner or shared coordination. Test simultaneous startup and a restart between publication and the completion commit. |

Follow [AGENTS.md](../AGENTS.md) for each extraction. Keep packages at the repository root. Let `main.py` load configuration, construct clients, call `application.builder.build(...)` and run the app. Keep shared data in the application package's `models/` and client-specific types beside their client. The existing root `models/` holds downloaded audio model assets through [musicmind.paths](../musicmind/paths.py).

The first useful milestone is a preview that both interfaces can execute with the same inputs and injected clients, without starting a browser or constructing a Flask request in the UI. A separate API deployment can wait until there is a concrete need for independent scaling or releases.
