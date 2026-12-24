# MusicMind REST API v1

The canonical base path is `/api/v1`. Use the backend origin on port 8788 for local development and the same origin as the web app in production. See `/docs` for interactive documentation and `/openapi.json` for the schema. The design follows [REST API Best Practices](https://restfulapi.net/rest-api-best-practices/).

Authenticate at the deployment's HTTPS ingress. Keep direct backend access restricted to trusted operators. The app does not issue API tokens or enforce separate user roles. Access to the backend includes the ability to submit read-only SQL queries, publish Plex playlists and clear analysis errors. No route requires a Reflex browser session.

## Operations

Paths below are relative to `/api/v1`. JSON is the default representation.

| Method and path | Result |
| --- | --- |
| `GET /playlists` | Plex server identifier and a page of audio playlists |
| `POST /playlists` | 201 with the new playlist key, resolved count and a `Location` header. For You is reserved. Publishing an existing name creates the new playlist before removing earlier copies. If removal could not be confirmed, the response still identifies the new playlist and includes a `warning`. |
| `GET /playlists/{playlist_key}` | Title, summary, editability and ordered tracks with Plex track and playlist-entry IDs and analysis |
| `POST /playlist-previews` | Preview tracks selected by prompt and filters |
| `POST /listening-date-previews` | Preview based on an ISO calendar date |
| `POST /similarity-previews` | Preview based on an artist or track |
| `GET /playlist-seeds?q=...` | Matching artist and track suggestions, up to eight of each |
| `GET /genres`, `GET /countries` | Catalogue facets and counts |
| `GET /library/statistics` | Collection totals and rankings. Each of `genre_limit`, `artist_limit` and `country_limit` accepts 1–500 and defaults to 10. |
| `GET /library/exports/tracks` | UTF-8 CSV download of the complete library |
| `GET /library/tracks/{track_key}/audio` | Private audio from the configured Plex music library. Supports single byte ranges. MusicMind's player stops playback after 20 seconds. |
| `POST /library/queries` | Read-only SELECT results. The query parameter `limit` defaults to 100 and accepts 1–1000. Check `truncated` before requesting another page with an ordered SQL query and OFFSET. Configuration and job tables are private. |
| `POST /library/scans` | 202 after Plex accepts a library scan. Completion is asynchronous. |
| `GET /library/assertions/{assertion_id}` | Result of a named integrity check |
| `GET /synapse/status`, `GET /synapse/errors` | Analysis status and recent failures |
| `GET /errors/counts` | Error counts by source |
| `DELETE /errors/{source}` | 204 with an empty body. Supported sources are `synapse`, `vi`, `fingerprint` and `mbid-no-match`. Repeating the request is safe. |

### Examples

Use an authenticated client against your deployment. These examples use a local development backend and do not publish anything.

```sh
curl 'http://localhost:8788/api/v1/genres?q=soul&sort=-count&limit=10'
curl -H 'Content-Type: application/json' \
  -d '{"prompt":"Late night jazz","limit":15,"max_per_artist":2}' \
  http://localhost:8788/api/v1/playlist-previews
```

Prompt previews may incur provider charges. To publish, post a body like `{"name":"Evening","rating_keys":["101","102"]}` to `/api/v1/playlists` using real Plex track identifiers. A successful creation returns a response like `{"success":true,"name":"Evening","count":2,"key":"37"}` and `Location: /api/v1/playlists/37`. Check the count because missing tracks may have been skipped.

### Collection reads

Playlists, genres, countries and Synapse errors support `limit` (1–200, default 100), `offset` (default 0), a case-insensitive `q` substring, and `sort=name` or `sort=-name`. Playlists and facets also support `count` and `-count`. Native result order is preserved if sorting is omitted. Genre and error feeds expose up to 200 source records. The response includes `X-Total-Count` for the filtered set and `Link` headers when adjacent pages exist.

Collection responses use private revalidation. Send the returned ETag in `If-None-Match` to receive 304 when unchanged. Other API responses use `Cache-Control: no-store`. Requests are limited to 120 per minute per client address per backend worker. Configure trusted proxy handling at ingress. Rate-limited responses include `Retry-After` when available. API logs contain the route template, method, status and elapsed time.

### Errors and migration

Errors have a stable JSON shape such as `{"status":404,"code":"not_found","detail":"Unknown assertion"}`. Domain input errors return 400. Model validation returns 422. Missing resources return 404. Provider failures may return 429, 502, 503 or 504. A 500 response hides internal exception details.

The [route migration table](rework/10-rest-api.md) maps the previous unversioned URLs. Starting 13 December 2026, compatible paths return a method-preserving 307 redirect with a Deprecation header. Clients should switch directly to the canonical paths. Redirects are retained throughout v1. Two unsafe migrations require explicit client changes. `GET /scan` and `POST /admin/clear-errors/{source}` return 410 without side effects. Use `POST /api/v1/library/scans` and `DELETE /api/v1/errors/{source}`. The previous local process and Git update endpoints remain retired.
