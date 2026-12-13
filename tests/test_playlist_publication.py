from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import requests
from plexapi.exceptions import BadRequest, NotFound as PlexNotFound

from musicmind.application.builder import build
from musicmind.clients.database import Database
from musicmind.clients.integrations import PlexClient
from musicmind.models.errors import IntegrationUnavailable, InvalidInput, NotFound


@pytest.fixture
def publication(tmp_path):
    server = Mock()
    settings = SimpleNamespace(PLEX_URL="https://plex.example", PLEX_TOKEN="test-token")
    plex = PlexClient(lambda: settings, Mock(return_value=server))
    application = build(Database(tmp_path / "library.db"), plex, Mock(), Mock(), Mock())
    return application, server


def test_create_returns_plex_key_and_preserves_resolved_track_order(publication):
    application, server = publication
    first, third = object(), object()
    server.fetchItem.side_effect = [first, PlexNotFound("missing"), third]
    previous = Mock(title="Mix", ratingKey=41)
    unrelated = Mock(title="Other", ratingKey=40)
    server.playlists.return_value = [previous, unrelated]
    server.createPlaylist.return_value = Mock(ratingKey=42)

    result = application.create({"name": " Mix ", "rating_keys": ["3", "2", 1], "prompt": " Mood "})

    assert result == {"success": True, "count": 2, "name": "Mix", "key": "42"}
    assert server.fetchItem.call_args_list == [call(3), call(2), call(1)]
    server.createPlaylist.assert_called_once_with("Mix", items=[first, third])
    previous.delete.assert_called_once_with()
    unrelated.delete.assert_not_called()
    server.createPlaylist.return_value.editSummary.assert_called_once_with("Mood")


def test_create_with_no_resolved_tracks_does_not_change_playlists(publication):
    application, server = publication
    server.fetchItem.side_effect = PlexNotFound("missing")

    with pytest.raises(InvalidInput, match="No playlist tracks could be found in Plex"):
        application.create({"name": "Mix", "rating_keys": ["invalid", "2"]})

    server.playlists.assert_not_called()
    server.createPlaylist.assert_not_called()


def test_create_failure_leaves_existing_playlist_available(publication):
    application, server = publication
    previous = Mock(title="Mix", ratingKey=41)
    server.playlists.return_value = [previous]
    server.createPlaylist.side_effect = requests.Timeout("private provider detail")

    with pytest.raises(IntegrationUnavailable, match=r"^Plex could not publish the playlist\.$"):
        application.create({"name": "Mix", "rating_keys": ["2"]})

    previous.delete.assert_not_called()


def test_cleanup_failure_reports_playlist_created_and_continues_removing_duplicates(publication, caplog):
    application, server = publication
    previous = Mock(title="Mix", ratingKey=41)
    previous.delete.side_effect = BadRequest("private provider detail")
    duplicate = Mock(title="Mix", ratingKey=42)
    server.playlists.return_value = [previous, duplicate]
    replacement = Mock(ratingKey=43)
    server.createPlaylist.return_value = replacement

    result = application.create({"name": "Mix", "rating_keys": ["2"], "prompt": "Mood"})

    assert result == {
        "success": True, "count": 1, "name": "Mix", "key": "43",
        "warning": "Plex saved the new playlist. Earlier playlists with the same name may still exist.",
    }
    previous.delete.assert_called_once_with()
    duplicate.delete.assert_called_once_with()
    replacement.delete.assert_not_called()
    replacement.editSummary.assert_called_once_with("Mood")
    assert "Could not remove previous Plex playlist (BadRequest)" in caplog.text
    assert "private provider detail" not in caplog.text


@pytest.mark.parametrize("retry_error", [None, PlexNotFound("already removed")])
def test_cleanup_retries_delete_without_creating_another_playlist(publication, retry_error):
    application, server = publication
    previous = Mock(title="Mix", ratingKey=41)
    previous.delete.side_effect = [requests.Timeout("uncertain delete"), retry_error]
    server.playlists.return_value = [previous]
    server.createPlaylist.return_value = Mock(ratingKey=42)

    result = application.create({"name": "Mix", "rating_keys": ["2"]})

    assert result == {"success": True, "count": 1, "name": "Mix", "key": "42"}
    assert previous.delete.call_args_list == [call(), call()]
    server.createPlaylist.assert_called_once()


def test_summary_failure_still_returns_created_playlist(publication, caplog):
    application, server = publication
    server.playlists.return_value = []
    server.createPlaylist.return_value = Mock(ratingKey=42)
    server.createPlaylist.return_value.editSummary.side_effect = RuntimeError("private provider detail")

    result = application.create({"name": "Mix", "rating_keys": ["2"], "prompt": "Mood"})

    assert result == {"success": True, "count": 1, "name": "Mix", "key": "42"}
    assert "Could not set playlist summary (RuntimeError)" in caplog.text
    assert "private provider detail" not in caplog.text


def test_unknown_assertion_has_not_found_semantics(publication):
    application, _ = publication

    with pytest.raises(NotFound, match="Unknown assertion"):
        application.run_assertion("unknown-assertion")
