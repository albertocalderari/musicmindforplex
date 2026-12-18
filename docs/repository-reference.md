# MusicMind repository reference

See the [current architecture review](architecture.md) for runtime flows, data ownership and refactoring priorities.

Use this guide to find the code, configuration, and checks for common MusicMind tasks. The [README](../README.md) covers setup, the [User Manual](../USER-MANUAL.md) covers everyday use, and the [Docker guide](../DOCKER.md) covers container operation.

## Package layout and dependency injection

Keep Python packages at the repository root. Use a flat package layout without a `src/` directory. Inside an application package, use these boundaries:

| Path | Responsibility |
| --- | --- |
| `application/` | Business logic, with clients supplied as dependencies. |
| `application/builder.py` | Assemble the application through `build(dep1, dep2, ...)`. |
| `config.py` | Application configuration and settings loading. |
| `models/` | Shared application data models. |
| `clients/` | Adapters for external systems, including database access. Each client owns its own models, such as request and response types for an external API. |
| `main.py` | Load configuration, build the clients, pass them to `application.builder.build`, then run the resulting application. |

The database is a required, injected client. The database client owns connection handling. Application code calls the injected client for persistence, and `main.py` supplies the concrete client when building the application.

Use constructors for direct initialization and reserve `build(dep1, dep2, ...)` for wiring or adapting collaborators. The database client uses SQLAlchemy. Use Core expressions and bind data values in SQL. The caller supplies concrete dependencies at the point of construction. Declare dependencies as required parameters with non-nullable types and no `None` defaults. A dependency may be nullable only when the user explicitly requests it. See the [repository instructions](../AGENTS.md). The code links below document the current tree as it is being mapped.

## Reflex state and HTTP routes

Reflex event handlers use `rx.State` to track each browser session. Keep business logic in `application/` so it can run independently of Reflex. UI handlers pass the inputs from the session to the application and update the session with the result.

HTTP routes can run alongside Reflex and remain stateless. Each request supplies its own inputs and authentication context. The handler calls the same application with injected clients for persistence, without reading or writing `rx.State`. This lets MusicMind serve the UI and HTTP routes from one process. A separate API process is useful if external callers need an independent deployment or scaling lifecycle.

The [runtime](../musicmind/main.py) provides the required dependencies to the [application builder](../musicmind/application/builder.py). [Reflex state](../musicmind_ui/state.py) and [FastAPI routes](../musicmind_ui/http_api.py) receive them through their builders. The API builder registers the playlist, library, catalogue and diagnostics routers from [musicmind_ui/routers/](../musicmind_ui/routers/). The [API contract](api.md) lists the versioned routes and migration rules.

## Commands and their effects

Run these from the repository root. Use Settings for integrations and `MUSICMIND_DB_PATH` for the SQLite location.

| Command | What it does |
| --- | --- |
| `uv run musicmind serve` | Starts the Reflex application and HTTP routes. The Kubernetes dispatcher owns scheduling. |
| `uv run musicmind db init` | Creates or updates the SQLite schema without contacting Plex. |
| `uv run musicmind ingest` | Imports the Plex music library into the local database. |
| `uv run musicmind for-you --dry-run` | Previews eligible picks without replacing the playlist or saving picks. A preview may call OpenAI. |
| `uv run musicmind for-you` | Runs the daily playlist job with its normal checks for an existing completed run and recent plays of the current mix. |
| `uv run python -m musicmind.plex.history` | Imports dated Plex plays for the server owner by default. Use `--account-id` to select another local Plex account. |
| `uv run python -m musicmind.lastfm.sync` | Imports Last.fm listening history and loved tracks for the configured user. |
| `uv run --extra test pytest -q` | Runs the Python test suite. |
| `make build` | Builds **and pushes** a container using the registry, variant, platform, and tag settings in the [Makefile](../Makefile). |

The [CLI source](../musicmind_cli/cli.py) defines the supported top-level commands. The [command registry](../musicmind/application/job_catalog.py) resolves Admin job names to Python modules.

## Where to investigate

| Task | Start here | Useful checks |
| --- | --- | --- |
| Redesign the For You refresh experience | [Homepage refresh handoff](for-you-ux-redesign.md) | [Shared UX guidelines](ux-guidelines.md) |
| Change or debug the daily “For You” mix | [Selection and publication](../musicmind/application/for_you.py) | [Daily playlist tests](../tests/test_for_you.py) |
| Diagnose Plex or Last.fm history | [Plex history](../musicmind/plex/history.py), [Last.fm sync](../musicmind/lastfm/sync.py) and [dispatcher](../musicmind/application/jobs.py) | [Listening history tests](../tests/test_listening_history.py) and [Last.fm scheduler tests](../tests/test_lastfm_scheduler.py) |
| Change playlist search or ordering | [Search and ranking](../musicmind/application/playlist.py) and [UI state](../musicmind_ui/state.py) | [Playlist ordering tests](../tests/test_playlist_order.py) |
| Change an Admin job or its status | [Job definitions](../musicmind_ui/job_definitions.py), [job worker](../musicmind/application/job_worker.py) and [job management](../musicmind/application/jobs.py) | [Job group tests](../tests/test_job_groups.py) |
| Change the UI or API wiring | [Reflex application](../musicmind_ui/musicmind_ui.py) and [UX guidelines](ux-guidelines.md) | [Reflex frontend tests](../tests/test_reflex_frontend.py) |
| Change SQLite tables or migrations | [Database initialization](../musicmind/db/schema.py) | [Schema initialization tests](../tests/test_db_init.py) |

## “For You” troubleshooting

The scheduler checks the mix at `FOR_YOU_TIME` in `FOR_YOU_TIMEZONE`, which default to midnight and Europe/London. To refresh a 30-track mix, the account configured by `FOR_YOU_ACCOUNT_ID` must have played at least seven distinct tracks from the mix since publication. Plays from elsewhere in Plex count. At six tracks or fewer, the scheduler keeps the mix.

If the daily check keeps the mix, look for the corresponding message in application logs. If a new mix was generated, inspect the date, status, and `completed_at` in the SQLite `for_you_runs` table. The saved payload records the tracks in order, whether the fallback was used, and any safe recommendation validation diagnostics. Compare the saved track order with Plex’s playlist order when diagnosing a publication issue.

## Release verification

The [Docker guide](../DOCKER.md) documents build and publish settings. A pushed image and a running release are separate checks. Verify the published image digest, then compare it with the image reference on the running deployment. For a digest-pinned Helm deployment, the digest determines which image is pulled. Check readiness after the rollout and use the build ID in the UI footer to confirm which build the browser is serving.
