# 09 · Integration and cutover

**Owner** Integration. Check [01–08](README.md) together. Keep existing user changes. Record remaining gaps before a release.

1. Check that the command registry, Admin actions, schedules and supported HTTP routes resolve. Confirm the container can compile Reflex without runtime secrets and start with an existing database. Run the full suite and check links and diffs.
2. In a test namespace use an isolated local claim and fake upstreams. Exercise manual and scheduled overlap, cancellation, pod loss, an expired log and a settings update. Verify one worker pod per execution, stable run identity, ordered database logs and no credential leakage. Verify that ordinary workers have no Kubernetes API token.
3. Inspect Settings and Admin at narrow and desktop widths, with keyboard navigation and all themes. Compare preview, save, statistics, query, CSV and job outcomes with the baseline. Verify a skipped day followed by an idle day using a fake clock.
4. Before production cutover, save a consistent SQLite backup and the current image and chart revisions. Drain old jobs. Disable old scheduling before enabling the dispatcher. Apply migrations once, start the backend and verify health, settings, storage and RBAC before enabling schedules.
5. If checks fail, suspend the dispatcher, drain workers, capture redacted diagnostics and roll back the image and chart. Restore a backup only if required for schema compatibility and after accounting for writes since backup. Never run both scheduler generations together.

**Handoff** Include exact test results, unverified infrastructure and UI checks, rollout ownership and rollback constraints. Building, pushing, applying a chart or altering live data requires a release request.

## Local verification on 13 December 2026

- The full Python suite passed with 193 tests and 16 subtests. Ruff found no undefined or redefined names in the application, CLI, UI or tests. Git whitespace checks passed.
- A production Reflex export succeeded from a credential-free temporary checkout using cached frontend dependencies. The build included Settings and the versioned CSV link. Export did not create a database or key.
- A separate ASGI smoke test started the combined Reflex and FastAPI backend against a temporary database. Genres, CSV and OpenAPI returned 200. A GET on the scan resource returned JSON 405 with Allow set to POST. A missing API resource returned JSON 404. The retired scan URL returned 410.
- The [Helm patch](../../deploy/musicmind-jobs.patch) passed an application check against the sibling chart. A temporary copy passed Helm lint and rendering with jobs disabled, enabled but suspended, and enabled with an external key. The sibling checkout and live release were left unchanged.
- Live Kubernetes admission, PVC locking, audio model startup, Plex publication and a browser walkthrough remain unverified. No image was pushed and no release was deployed.
