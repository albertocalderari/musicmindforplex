# Extract the MusicMind application

**Owner:** Application. Coordinate with the database, configuration, HTTP/Reflex, Kubernetes and For You owners.

**Complete when:** Playlist, collection, diagnostics and integration workflows have framework-independent entry points. Reflex events and FastAPI handlers call the same application, and the application receives every external client explicitly.

Read [AGENTS.md](../../AGENTS.md), the [architecture review](../architecture.md), the [repository reference](../repository-reference.md) and the [UX guidelines](../ux-guidelines.md). Use the [Admin brief](../admin-ux-redesign.md) and [Collection brief](../stats-ux-redesign.md) for affected pages.

## Boundaries and handoffs

| Dependency | Agree on before editing shared files |
| --- | --- |
| [Database](01-database.md) | Use the injected client under `musicmind/clients/database/`. It owns `db.connection()` and transaction lifetime. Put domain-specific database operations beside the client and preserve read-only operation for diagnostics. Agree on the API and on ownership of query moves before editing `brain.py`. |
| [Configuration](04-configuration.md) and [Settings](05-settings-page.md) | Use the shared configuration loader and its runtime settings contract. Where a capability can be disabled, represent that in the settings and operation result. Keep the client dependency required and non-nullable. Keep credential access and exception redaction at the boundary. |
| [Kubernetes](03-kubernetes.md) and [job logs](02-job-logs.md) | The jobs owner moves the Full Sync pipeline out of `web/app.py` and supplies job submission, status, cancellation and log access. Agree on the shape for live Synapse status and log consumption. |
| [Flask removal](07-flask-removal.md) | The HTTP/Reflex owner owns the API handlers, event adapters and bridge removal. Deliver operation signatures and results one slice at a time. Coordinate edits to `web/app.py` while any handler or Full Sync code remains there. |
| [For You](08-for-you.md) | The For You owner owns selection, publication, persistence, scheduling and direct command wiring. Share client operations where the semantics align. Coordinate any changes to writes targeting the For You playlist before changing the manual publisher. |

## APP-1 · Establish composition

1. Add `musicmind/application/builder.py` with `build(db, plex, …)` using named, typed, required collaborators. Place workflow logic in `musicmind/application/`, shared inputs/results in `musicmind/models/`, and external adapters and their types in `musicmind/clients/`. Export the operations used by real callers. Give the builder fake clients in tests.
2. Wire runtime construction through `musicmind/main.py`. Coordinate the existing `musicmind_cli/cli.py` console script and the Reflex startup in `musicmind_ui/musicmind_ui.py` so they load the right runtime config and build the same application for the active process. Build the clients during runtime startup. Reflex page registration and `reflex export --no-zip --no-ssr` must succeed before the Docker entrypoint supplies config or credentials.
3. Retain one production process serving Reflex and the HTTP routes. Keep per-request and per-session inputs local to their adapters. Create connections through the database client within the calling thread, and scope them around database work. Release them before external requests or long waits unless a workflow has a documented reason to hold a transaction. Handle parallel requests and background work with the clients' supported threading model.

## APP-2 · Migrate playlist generation and publishing

1. Establish operations for prompt preview, seed search, seed-based playlist, listening around a date, and publishing. Start with `preview`, `based_on_search`, `based_on`, `onthisday` and `create` in `web/app.py` and their collaborators in `musicmind/brain.py`. Accept normal Python inputs and return serializable results or application errors. Define request coercion and HTTP error translation in the HTTP adapter.
2. Split routing decisions and ranking from I/O. Use the OpenAI client for classification and expansion, the listening and catalogue reads from the database client for candidates, and Last.fm and OpenAI clients for similar-artist lookups. Move the import-time OpenAI object and the Plex server construction to runtime composition. Keep the existing order, including BPM flow, BPM ascending, BPM descending and Best match, for preview, historical and seed results. Account for string-valued UI numeric inputs, default order, manual filter precedence, strict genre buckets, explicit `lastfm:` ranges, the single-artist cap exception and the unavailable instrumental-analysis warning.
3. Keep query logging and cost accounting tied to a logical query. Classification and expansion contribute to the same row and the final result count updates it. Verify that the date picker uses no OpenAI call and that explicit Last.fm text uses the dedicated date parser and still logs. Keep provider exception details safe to display and preserve actionable error cases.
4. Use the Plex adapter for live metadata and ordered publication. Characterize the manual save path with partially missing rating keys, all missing keys, an existing same-name playlist and a summary-edit failure. Preserve outcomes agreed with the For You owner. Match track ordering at the Plex boundary, even when inputs or preview results have been formatted for display.

## APP-3 · Migrate collection, diagnostics and integration operations

| Operations | Existing code and acceptance cases |
| --- | --- |
| Collection filters, totals, stats and export | Move `genres`, `countries`, `stats_data` and the export data query from `web/app.py`, and `_home_stats` from `musicmind_ui/state.py`. Reuse `musicmind/application/listening.py` and existing iTunes counts. Preserve per-tile limits, country canonicalization before ranking, Plex genre fallback, distinct current-library artists, and source deduplication and date semantics. Keep CSV formatting and attachment headers at the adapter. |
| Plex playlists, playlist audit and scan | Move `playlists`, `playlist_audit_data` and `scan` behind the injected Plex and database clients. Preserve machine ID and audio-only results, playlist order and summary, optional analysis fields, and scan result reporting. |
| DB console, log list, collection gaps and integrity assertions | Move `query` and `run_assertion` plus the assertion definitions and schema probes from `web/app.py`. Move `_query_logs` and the SQL in `UI.gaps_load`. Keep the database console and assertions on a database-enforced read-only connection. Preserve the assertion IDs, sample, breakdown and display-only repair guidance. Preserve the existing query log order/limit and gap classifications. |
| Synapse and analysis diagnostics | Move the database reads from `synapse_status`, `synapse_errors_view` and `admin_error_counts` and the scoped write in `admin_clear_errors`. Accept live execution state from the job client agreed with the Kubernetes owner. Preserve optional older tables/columns, stall timing and the distinction between clearing retry metadata and deleting valid results. |
| iTunes and ratings | Migrate `UI.import_itunes` and `UI.sync_musicmind_ratings` off direct access to `DB_PATH` and `PlexServer`. Keep XML file selection, read/close and rendering in Reflex. Preserve upload limits, idempotent import, and Plex-first rating sync. Use a bounded read, including the existing limit check, before invoking the application. |

Remove the migrated UI path's direct SQLite connections and config imports. Keep view formatting, toasts, selection and stale-response guards in Reflex. Update callers of moved functions, including `musicmind/view_logs.py` and `tests/test_db_init.py`. Coordinate CLI wiring with the database owner. Keep schema and job pipeline changes within their owning work files.

## Verify and hand off

- Characterize the existing behavior as each slice moves. Replace Flask-specific fixtures in `tests/test_playlist_order.py` and `tests/test_collection.py` with application-level fakes or temporary databases where appropriate. Keep HTTP contract and Reflex event coverage in the Flask-removal work.
- Run `uv run --extra test pytest -q tests/test_db_init.py tests/test_playlist_order.py tests/test_collection.py tests/test_listening_history.py tests/test_itunes.py tests/test_admin_ux.py tests/test_reflex_frontend.py tests/test_cli.py tests/test_package_layout.py`, then the full suite. Run the credential-free frontend export and exercise application construction with fake clients. Validate DB write rollback and read-only restrictions against a temporary SQLite database.
- Report the operation signatures, required clients, result fields, caller migrations and test evidence to the HTTP/Reflex owner. Include any intentionally changed contract and what needs to be checked at [cutover](09-cutover.md).

## Application handoff

- Runtime composition lives in `musicmind/main.py`. The schema initializer runs in the backend lifespan. Frontend export constructs only the adapters.
- The application builder receives the database, Plex, OpenAI, Last.fm and jobs services. The state and HTTP builders receive the composed application. Both entry points share its operations.
- The former engine moved to `musicmind/application/playlist.py`. A manual save of any case or spacing variant of the name `For You` returns a validation error and leaves publication with the daily job.
- The read-only console allows catalogue queries. Settings and job storage tables are accessed through their owning services.
