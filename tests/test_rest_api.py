"""Contract coverage for the versioned HTTP adapter, independent of Reflex."""

from inspect import Parameter, signature
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from musicmind.application import builder
from musicmind.clients.integrations import TrackAudio
from musicmind.models.errors import IntegrationUnavailable, NotFound, PlaylistScanFailed
from musicmind_ui import http_api, settings_state, state
from musicmind_ui.http_policy import RequestBudget


def test_track_audio_passes_range_and_keeps_plex_headers_private(client, backend):
    upstream = Mock(status_code=206, headers={
        "Content-Range": "bytes 0-3/10", "Content-Length": "4", "X-Plex-Token": "private",
    })
    upstream.iter_content.return_value = iter([b"test"])
    backend.open_track_audio.return_value = TrackAudio(upstream, "audio/mpeg")

    response = client.get("/api/v1/library/tracks/42/audio", headers={"Range": "bytes=0-3"})

    backend.open_track_audio.assert_called_once_with(42, "bytes=0-3")
    assert response.status_code == 206
    assert response.content == b"test"
    assert response.headers["Content-Range"] == "bytes 0-3/10"
    assert response.headers["Content-Type"] == "audio/mpeg"
    assert response.headers["Cache-Control"] == "no-store"
    assert "X-Plex-Token" not in response.headers
    upstream.close.assert_called()


@pytest.fixture
def backend():
    application = Mock()
    application.genres.return_value = [
        {"tag": "Rock", "count": 20}, {"tag": "Soul", "count": 12}, {"tag": "Jazz", "count": 30},
    ]
    application.countries.return_value = [{"country": "UK", "count": 12}]
    application.playlists.return_value = {"machineId": "fixture", "playlists": [
        {"key": "7", "title": "Road", "trackCount": 3},
        {"key": "8", "title": "Morning", "trackCount": 10},
    ]}
    application.create.return_value = {"key": "7", "name": "Road", "success": True, "count": 3}
    application.playlist_audit_data.return_value = {"title": "Road", "tracks": []}
    application.scan.return_value = {"success": True}
    application.synapse_errors_view.return_value = [{"label": "Track", "type": "vi"}]
    return application


@pytest.fixture
def client(backend):
    with TestClient(http_api.build(backend), raise_server_exceptions=False) as http:
        yield http


def test_builders_require_explicit_dependencies():
    for factory in (builder.build, http_api.build, settings_state.build, state.build):
        params = signature(factory).parameters.values()
        assert params
        assert all(p.default is Parameter.empty for p in params)
        with pytest.raises(TypeError):
            factory()


def test_openapi_only_advertises_versioned_operations(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert all(path.startswith("/api/v1/") for path in paths)
    assert sum(len(methods) for methods in paths.values()) == 19
    assert "get" in paths["/api/v1/library/tracks/{track_key}/audio"]
    assert set(paths["/api/v1/playlists"]) == {"get", "post"}
    assert set(paths["/api/v1/library/scans"]) == {"post"}
    assert set(paths["/api/v1/errors/{source}"]) == {"delete"}
    assert "text/csv" in paths["/api/v1/library/exports/tracks"]["get"]["responses"]["200"]["content"]


def test_publish_returns_followable_location(client, backend):
    response = client.post("/api/v1/playlists", json={"name": "Road", "rating_keys": ["1", "2", "3"]})
    assert response.status_code == 201
    assert response.headers["location"] == "/api/v1/playlists/7"
    assert response.headers["cache-control"] == "no-store"
    assert "warning" not in response.json()
    assert client.get(response.headers["location"]).json()["title"] == "Road"
    backend.playlist_audit_data.assert_called_once_with(7)


def test_publish_with_cleanup_warning_still_returns_created_resource(client, backend):
    warning = "Earlier playlists with the same name may still exist."
    backend.create.return_value["warning"] = warning

    response = client.post("/api/v1/playlists", json={"name": "Road", "rating_keys": ["1"]})

    assert response.status_code == 201
    assert response.headers["location"] == "/api/v1/playlists/7"
    assert response.json()["warning"] == warning
    schema = client.get("/openapi.json").json()
    assert "warning" in schema["components"]["schemas"]["CreatedPlaylist"]["properties"]


def test_get_never_starts_work_or_clears_errors(client, backend):
    assert client.get("/scan").status_code == 410
    assert client.get("/api/v1/library/scans").status_code == 405
    assert client.get("/api/v1/errors/synapse").status_code == 405
    assert client.post("/admin/clear-errors/vi").status_code == 410
    backend.scan.assert_not_called()
    backend.admin_clear_errors.assert_not_called()
    assert client.post("/api/v1/library/scans").status_code == 202
    backend.scan.assert_called_once_with()
    for _ in range(2):
        response = client.delete("/api/v1/errors/mbid-no-match")
        assert response.status_code == 204 and not response.content
    backend.admin_clear_errors.assert_called_with("mbid_no_match")


def test_page_links_filters_sorting_and_revalidation(client, backend):
    first = client.get("/api/v1/genres?sort=-count&limit=1")
    assert first.json()[0]["tag"] == "Jazz"
    assert first.headers["x-total-count"] == "3"
    assert 'rel="next"' in first.headers["link"]
    next_page = first.headers["link"].split("<")[1].split(">")[0]
    second = client.get(next_page)
    assert second.json()[0]["tag"] == "Rock"
    assert 'rel="prev"' in second.headers["link"]
    assert client.get("/api/v1/genres?q=ou").json() == [{"tag": "Soul", "count": 12}]
    assert client.get("/api/v1/playlists?sort=-count&limit=1").json()["playlists"][0]["key"] == "8"
    assert client.get("/api/v1/countries?q=uk").json()[0]["count"] == 12
    assert client.get("/api/v1/synapse/errors?q=tr").json()[0]["type"] == "vi"
    headers = {"If-None-Match": first.headers["etag"]}
    assert client.get(first.url, headers=headers).status_code == 304
    backend.genres.return_value[2]["count"] += 1
    assert client.get(first.url, headers=headers).status_code == 200


@pytest.mark.parametrize("path,operation", [
    ("library/statistics", "stats_data"), ("synapse/status", "synapse_status"),
    ("library/assertions/mbid_has_country", "run_assertion"), ("errors/counts", "admin_error_counts"),
    ("playlist-seeds?q=Ambient", "based_on_search"),
])
def test_status_and_resource_reads(client, backend, path, operation):
    getattr(backend, operation).return_value = {"ok": True}
    assert client.get("/api/v1/" + path).json() == {"ok": True}


@pytest.mark.parametrize("path", [
    "genres?limit=-1", "countries?offset=-5", "library/statistics?artist_limit=501",
    "playlist-seeds?q=x", "playlists/0", "genres?sort=unsupported", "synapse/errors?limit=201",
])
def test_bounded_inputs(client, path):
    response = client.get("/api/v1/" + path)
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_request"


def test_validation_and_provider_failures_hide_private_input(client, backend):
    secret = "private-example-do-not-log"
    invalid = client.post("/api/v1/playlist-previews", json={"limit": secret})
    assert invalid.status_code == 422 and secret not in invalid.text
    backend.preview.assert_not_called()
    backend.preview.side_effect = RuntimeError(secret)
    error = client.post("/api/v1/playlist-previews", json={"prompt": secret})
    assert error.status_code == 500 and secret not in error.text
    backend.scan.side_effect = PlaylistScanFailed("Plex refused scan")
    assert client.post("/api/v1/library/scans").status_code == 502
    backend.playlists.side_effect = IntegrationUnavailable("Configure Plex")
    assert client.get("/api/v1/playlists").status_code == 503
    backend.playlist_audit_data.side_effect = NotFound("Missing playlist")
    assert client.get("/api/v1/playlists/15").status_code == 404


def test_migration_preserves_query_and_method(client, backend):
    backend.based_on_search.return_value = {"results": []}
    response = client.get("/based-on-search?q=soul%20music")
    assert response.history[0].status_code == 307
    assert "deprecation" in response.history[0].headers
    backend.based_on_search.assert_called_once_with("soul music")
    backend.preview.return_value = {"tracks": []}
    assert client.post("/preview", json={"prompt": "Jazz"}).status_code == 200
    backend.preview.assert_called_once_with({"prompt": "Jazz"})


def test_budget_expires_and_isolated_clients_have_independent_windows():
    budget = RequestBudget(limit=1, seconds=60)
    assert budget.retry_after("a", 10) == 0
    assert budget.retry_after("a", 11) == 59
    assert budget.retry_after("b", 12) == 0
    assert budget.retry_after("a", 70) == 0


def test_rate_limit_returns_retry_after_and_does_not_execute(client, backend):
    for _ in range(120):
        assert client.get("/api/v1/genres").status_code == 200
    limited = client.get("/api/v1/genres")
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["retry-after"]) <= 60
    assert backend.genres.call_count == 120


def test_readonly_query_is_bounded(tmp_path):
    from musicmind.clients.database import Database

    db = Database(tmp_path / "query.db")
    application = builder.build(db, Mock(), Mock(), Mock(), Mock())
    with TestClient(http_api.build(application)) as client:
        response = client.post("/api/v1/library/queries?limit=1", json={"sql": "SELECT 1 AS n UNION ALL SELECT 2"})
    assert response.json() == {"columns": ["n"], "rows": [[1]], "count": 1, "truncated": True}


def test_legacy_read_path_cannot_publish_a_playlist(client, backend):
    assert client.post("/playlists", json={"name": "Oops", "rating_keys": ["1"]}).status_code == 405
    backend.create.assert_not_called()


def test_api_errors_take_precedence_over_reflex_fallback(backend):
    from starlette.applications import Starlette

    api = http_api.build(backend)
    api.mount("", Starlette())
    with TestClient(api) as client:
        missing = client.get("/api/v1/nonexistent")
        assert missing.status_code == 404 and missing.json()["code"] == "not_found"
        rejected = client.get("/api/v1/library/scans")
        assert rejected.status_code == 405 and rejected.headers["allow"] == "POST"
        assert rejected.json()["code"] == "method_not_allowed"
        assert client.put("/api/v1/playlists").headers["allow"] == "GET, POST"
        assert client.post("/api/v1/playlists/16").headers["allow"] == "GET"
        assert client.get("/outside-the-api").headers["content-type"].startswith("text/plain")
    backend.scan.assert_not_called()
