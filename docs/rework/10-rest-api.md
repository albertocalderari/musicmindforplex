# 10 · REST contract and final integration

Follow [AGENTS.md](../../AGENTS.md) and [REST API Best Practices](https://restfulapi.net/rest-api-best-practices/). This supersedes the path decisions in 07. Keep Reflex URLs and direct application calls unchanged. Use the following canonical operations under `/api/v1`.

| Old operation | New operation | Success |
| --- | --- | --- |
| POST /preview | POST /playlist-previews | 200 |
| POST /onthisday | POST /listening-date-previews | 200 |
| POST /based-on | POST /similarity-previews | 200 |
| GET /based-on-search | GET /playlist-seeds?q= | 200 |
| POST /create | POST /playlists | 201 with Location |
| GET /playlists | GET /playlists | 200 |
| GET /playlist-audit-data/{key} | GET /playlists/{key} | 200 |
| POST /query | POST /library/queries | 200 |
| GET /genres, /countries | GET /genres, /countries | 200 |
| GET /stats/data | GET /library/statistics | 200 |
| GET /export-csv | GET /library/exports/tracks | 200 CSV |
| GET /scan | POST /library/scans | 202 |
| GET /run/assertion/{id} | GET /library/assertions/{id} | 200 |
| GET /synapse-status, /synapse-errors | GET /synapse/status, /synapse/errors | 200 |
| GET /admin/error-counts | GET /errors/counts | 200 |
| POST /admin/clear-errors/{source} | DELETE /errors/{source} | 204 |

## Parallel ownership

- **Interfaces** supplies a playlist identifier on successful publication, corrects failure semantics, checks the application and client builders, and tests the underlying operations. Own the application workflow, playlist engine, integration clients, and their domain tests. Preserve direct Reflex calls.
- **Configuration** removes any remaining implicit dependency lookups in settings and composition, verifies credential handling and local frontend startup, and tests the settings builder. Own settings, bootstrap, runtime wiring and their tests.
- **Jobs** verifies worker admission, schedule recovery, seven-day pruning and Kubernetes worker templates. Own the jobs modules, tests and deploy patch. Keep release files and live data untouched.
- **Integration** owns HTTP routes, request models, API policy, callers, the API documentation and contract tests. Preserve redirect-compatible paths during migration. Never trigger writes on GET. Cover error shape, validation, methods, rate limits, cache behavior, versioning, pagination and download headers.

Run focused tests in each area and the full suite after merging. Use isolated fixtures and temporary SQLite files. Record outstanding live checks in 09.

## Handoff

The [HTTP adapter](../../musicmind_ui/http_api.py), [request models](../../musicmind/models/api.py) and [HTTP policy](../../musicmind_ui/http_policy.py) implement the versioned contract. See [API usage](../api.md), [route tests](../../tests/test_rest_api.py) and [integration evidence](09-cutover.md). The previous scan and error-clear actions now return 410. Upgrade callers to POST and DELETE respectively. Authentication and TLS remain the responsibility of the ingress.
