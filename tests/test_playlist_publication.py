from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import requests
from plexapi.audio import Track
from plexapi.exceptions import BadRequest, NotFound as PlexNotFound
from plexapi.playlist import Playlist

from musicmind.application.builder import build
from musicmind.clients.database import Database
from musicmind.clients.integrations import PlexClient
from musicmind.db.schema import init_all
from musicmind.models.errors import IntegrationUnavailable, InvalidInput, NotFound


@pytest.fixture
def publication(tmp_path):
    server = Mock()
    settings = SimpleNamespace(PLEX_URL="https://plex.example", PLEX_TOKEN="test-token")
    plex = PlexClient(lambda: settings, Mock(return_value=server))
    application = build(Database(tmp_path / "library.db"), plex, Mock(), Mock(), Mock())
    return application, server


def test_playlist_order_and_removal_use_entry_ids_for_duplicate_tracks(publication):
    application, server = publication
    with application.db.connection() as conn:
        init_all(conn)
        conn.executemany("INSERT INTO tracks (rating_key) VALUES (?)", [("1",), ("2",)])
        conn.executemany("INSERT INTO track_audio_features (rating_key, bpm) VALUES (?, ?)", [("1", 140), ("2", 95)])
    entries = [
        SimpleNamespace(playlistItemID=10, ratingKey=1, title="Fast", grandparentTitle="Artist"),
        SimpleNamespace(playlistItemID=11, ratingKey=3, title="Unknown", grandparentTitle="Artist"),
        SimpleNamespace(playlistItemID=12, ratingKey=2, title="Slow", grandparentTitle="Artist"),
        SimpleNamespace(playlistItemID=13, ratingKey=1, title="Fast", grandparentTitle="Artist"),
    ]
    playlist = Mock(spec=Playlist, key="/playlists/42", isAudio=True, smart=False, _server=server)
    playlist.items.return_value = entries
    server.fetchItem.return_value = playlist

    application.reorder_playlist_by_bpm(42, descending=False)
    assert server.query.call_args_list == [
        call("/playlists/42/items/12/move", method=server._session.put),
        call("/playlists/42/items/13/move?after=10", method=server._session.put),
    ]
    server.query.reset_mock()

    application.remove_playlist_track(42, 13)
    server.query.assert_called_once_with("/playlists/42/items/13", method=server._session.delete)


def test_add_playlist_track_is_idempotent_and_smart_playlist_is_read_only(publication):
    application, server = publication
    playlist = Mock(spec=Playlist, isAudio=True, smart=False, _server=server)
    track = Mock(spec=Track, ratingKey=8)
    playlist.items.side_effect = [[], [track]]
    server.fetchItem.side_effect = [playlist, track, playlist, playlist]

    application.add_playlist_track(42, 8)
    application.add_playlist_track(42, 8)
    playlist.addItems.assert_called_once_with([track])

    playlist.smart = True
    with pytest.raises(InvalidInput, match="fixed track list"):
        application.remove_playlist_track(42, 13)
    server.query.assert_not_called()


def test_playlist_suggestions_use_library_tags_and_exclude_existing_tracks(publication):
    application, server = publication
    with application.db.connection() as conn:
        init_all(conn)
        conn.executemany("INSERT INTO tracks (rating_key, title, artist) VALUES (?, ?, ?)", [
            ("1", "First", "One"), ("2", "Second", "Two"), ("3", "Match", "Three"), ("4", "Different", "Four"),
        ])
        conn.executemany("INSERT INTO track_tags (rating_key, tag) VALUES (?, ?)", [
            ("1", "jazz"), ("2", "jazz"), ("3", "jazz"), ("4", "pop"),
        ])
    playlist = Mock(spec=Playlist, title="Road", summary="", isAudio=True, smart=False)
    playlist.items.return_value = [
        SimpleNamespace(playlistItemID=10, ratingKey=1, title="First", grandparentTitle="One"),
        SimpleNamespace(playlistItemID=11, ratingKey=2, title="Second", grandparentTitle="Two"),
    ]
    server.fetchItem.return_value = playlist

    assert [track["rating_key"] for track in application.suggest_playlist_tracks(42)] == ["3"]
    server.query.assert_not_called()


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
