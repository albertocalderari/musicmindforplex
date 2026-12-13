# Remove Flask and the former UI

**Owner:** HTTP and Reflex integration. The application owner supplies shared operations. The Kubernetes owner supplies job operations and moves Full Sync out of Flask.

**Complete when:** The existing Reflex pages and retained HTTP contracts work through direct application calls in the same production process. The repository and installed distribution carry no Flask backend or former UI.

Read [AGENTS.md](../../AGENTS.md), the [UX guidelines](../ux-guidelines.md), the [Admin brief](../admin-ux-redesign.md) and the [Collection brief](../stats-ux-redesign.md). Use [Extract the MusicMind application](06-application.md) for operation boundaries and [Kubernetes](03-kubernetes.md) and [job logs](02-job-logs.md) for job submission, status and logs. Preserve the route and feature work in the current working tree.

## HTTP-1 · Map callers and replace the bridges

Use `LEGACY_API` in `musicmind_ui/musicmind_ui.py` as the baseline HTTP inventory and search `musicmind_ui/state.py`, views, tests, documentation and available deployment or automation configuration for references. The table lists observed repository callers. Record any verified external consumers and the disposition and replacement of each route in the cutover handoff. Preserve contracted methods, parameters, payload fields, statuses and content types unless the cutover includes a corresponding caller migration. Lack of a Reflex caller alone does not establish that a route can be retired.

| Method and route | Current caller or function | Target |
| --- | --- | --- |
| POST `/preview`, `/create` | `UI.preview`, `UI.create_playlist` | Direct application events and stateless FastAPI handlers for preview and save. |
| GET `/based-on-search` | `UI.search_seed` | Pass the search text directly to the application, keeping the HTTP `q` parameter. |
| POST `/based-on`, `/onthisday` | `UI.select_seed`, `UI.find_on_this_day` | Direct application events and HTTP adapters for seed and listening-date searches. |
| GET `/genres`, `/countries`, `/playlists` | `UI.home_load`, and `UI.playlists_load` for playlists | Shared application reads. Preserve counts and Plex deep-link inputs. |
| GET `/stats/data` | `UI.stats_load` | Pass the three limits to the collection application. Preserve collection JSON. |
| GET `/export-csv` | Direct link in `musicmind_ui/views/stats.py` | Keep the URL as a native FastAPI response. Preserve the CSV column contract, UTF-8 data, content type and download filename. The Flask handler declares `Content-Disposition` and the current bridge drops it. Restore the header. |
| POST `/query` | `UI.run_query` on `/db` | Keep the DB console on the read-only application operation. Retain any required HTTP contract within the current admin access boundary. |
| GET `/playlist-audit-data/{playlist_key}` | `UI.audit_load` | Share audit operation. Check the nonnumeric and missing playlist cases and preserve the integer route contract. |
| GET `/scan` | `UI.scan_plex` | Invoke the Plex scan operation through the application. Migrate verified callers with any HTTP method change. |
| GET `/run/assertion/{assertion_id}` | `UI.run_assertion` on `/tests` | Keep the shared read-only assertion operation and its result shape. |
| GET `/synapse-status`, `/synapse-errors` | `UI.jobs_load`, `UI.synapse_load`, `UI.synapse_errors_load` | Shared diagnostics. Obtain runtime status from the job client and counts/errors from the database. |
| GET `/admin/error-counts`, POST `/admin/clear-errors/{source}` | Exposed by the compatibility API. No direct Reflex caller found. | Retain verified contracts with the application diagnostics. Keep source validation and scoped resets. |
| GET `/admin/other-processes-status` | Legacy local process discovery. No direct Reflex caller found. | Use Kubernetes status for managed work. Retire or migrate the HTTP route once caller and status semantics are resolved. |
| GET `/run/fullsync`, `/run/fullsync-tail` | Legacy start and SSE replay. Admin uses `musicmind_ui.jobs`, which imports the Full Sync pipeline from Flask. | Move the pipeline under the jobs owner. Use durable job submission/status and persisted logs. Translate any required SSE contract from the new log source. |
| GET `/run/synapse-full`, `/synapse-full-log`, `/run/synapse-limited`, `/run/synapse-count`, `/run/synapse-estimate` | Legacy Synapse launcher, log and helper routes. Admin dispatches through jobs. | Map every active operation to the agreed job command and logs. Preserve the supported limited-run input range and distinction between counts, estimates and writes. |
| GET `/run/resync`, `/run/gaps`, `/run/test/{test_id}`, `/run/{script}` | Legacy SSE starts. Admin and System tests use jobs and status polling. | Use allowlisted job IDs, explicit resync dry-run/apply, durable submit/status and logs. Retire or translate callers with the agreed jobs interface. Register specific paths ahead of catch-all routes if retained. |
| GET `/check-update`, `/run/update` | Git fetch/status and self-update. No active Reflex page or event found. | Use the existing deployment update workflow for runtime upgrades. Record retirement and caller migration at cutover. |

The Reflex pages `/`, `/stats`, `/admin`, `/logs`, `/db`, `/gaps`, `/playlist-audit`, `/tests` and `/guide` all remain. Integrate the settings page through its own [work file](05-settings-page.md).

## HTTP-2 · Wire native adapters

1. Register explicit FastAPI handlers on the API composed with `rx.App` through `api_transformer`. Validate and translate incoming inputs at the adapter. Use the existing accepted types and defaults for retained paths, including browser form values serialized as strings. Keep blocking application work off the event loop. Build a response from the result, mapping error types to compatible status/payload and keeping sensitive provider details out of responses.
2. Give each retained request its inputs and any access context from that request. Use persisted application or job state through injected clients. Use no Reflex state, prior requests or browser event dependencies in the HTTP handlers.
3. Switch `UI` events to direct application operations. Convert Reflex mutable values to plain inputs, including nested lists/dicts, before handing them off. Keep numeric/display formatting, draft edits, loading indicators, `asyncio.to_thread` for blocking I/O, current stats request guards and Admin pending/polling behavior. Update `UI`'s direct database/Plex call sites as agreed in APP-3.
4. For any retained streaming caller, read the persisted job log through the new client, preserve framing and completion semantics, and close the stream on disconnect without terminating the job. A reconnect must read an existing run without submitting another job. Job submission/status/progress live outside the web process.

## HTTP-3 · Remove the former runtime and assets

1. Once the direct adapters and Full Sync move are in place, remove `_dispatch_legacy`, `legacy_api`, `LEGACY_API` and `UI._legacy` (the module-level `_legacy` helper in `state.py`). Remove `web/app.py`, `web/__init__.py`, and any remaining former UI templates and static files. The working tree already marks the former templates and several assets for deletion. The API currently mounts `web/static`, and its remaining manifest references icons under `/static`. Check references before dropping that mount. Place any assets still used by Reflex under its asset pipeline, preserving any URL with a confirmed caller. Keep `assets/reflex.css` and existing Reflex theme behavior.
2. Delete Flask from `pyproject.toml` and refresh `uv.lock`. Remove the `web` setuptools include and package data, and update coverage sources for migrated files. Check container builds, the console script, local startup, Compose/docs and package layout tests for references. Update current instructions to reflect the new runtime. Keep historical release notes and record route retirements in the cutover.
3. Keep the single-port production entry point `musicmind serve --production`. Remove obsolete scheduler imports/lifespan registrations in coordination with Kubernetes and For You. Verify that the web process can restart while Kubernetes-owned work is in flight.

## Verify and hand off

- Move tests using `web.app` and `app.test_client()` to application fixtures and FastAPI ASGI tests. In `tests/test_reflex_frontend.py`, keep page registration, nested Reflex input conversion and concurrency coverage. Prove one slow request leaves another responsive and use separate clients to prove no UI session or prior request supplies inputs.
- Test every retained endpoint through ASGI with fake dependencies, using baseline success/error cases and checking CSV headers, attachment filename, body and Unicode. For retained SSE, cover framing, end-of-stream, disconnect and reconnection to the same job. Verify retired routes reach the intended removal response, including those previously matched by `/run/{script}`.
- Run `uv run --extra test pytest -q` and `uv run --extra test reflex export --no-zip --no-ssr` in a credential-free test checkout. Build the Docker image locally using the relevant variant and check that its production startup serves a Reflex page, an HTTP route and its assets on the same port. Use disposable DB/config fixtures and mocked services. Verify key flows in a browser, including Collection CSV and the Admin jobs UI, using the Admin and Collection briefs. Record any unavailable check.
- Search active Python, packaging/locks, container configuration and current user/developer guides for Flask and obsolete bridge imports. Check the installed wheel and runtime environment for the former package and Flask dependency. Send the route inventory, caller changes, deployment effects and test evidence to the [cutover owner](09-cutover.md).

## Route handoff

[Work item 10](10-rest-api.md) supersedes the URL and HTTP method choices in the earlier inventory. See the [API contract](../api.md).

The native API retains 18 routes for playlists, searches, filters, Collection, export, Plex scan, SQL, integrity assertions and diagnostics. The 14 former local job and Git update routes are retired. Their observed UI equivalents use job submission and polling through Kubernetes, and updates go through the deployment workflow. The repository inventory found no direct caller of the retired HTTP paths. Check the deployment and external callers at cutover.

The former static mount is removed. The README's cover image was moved to `assets/og-image.jpg`, and the browser's existing Reflex styles remain under `assets/`.
