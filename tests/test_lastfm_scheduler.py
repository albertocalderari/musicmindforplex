"""Incremental syncing, shared exclusion, and safe API failure recovery."""

import fcntl
import io
import threading
import urllib.error
from unittest.mock import Mock

import pytest

from musicmind.clients.database import Database
from musicmind.db.schema import init_all
from musicmind.lastfm import sync


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "history.db")
    with db.connection() as conn:
        init_all(conn)
        sync.init_tables(conn)
    return db


def run_sync(database, **options):
    return sync.execute_sync(database, "key", "listener", **options)


def mock_workflow(monkeypatch):
    work = Mock()
    for name in ("sync_scrobbles", "sync_loved", "update_play_counts", "update_loved_ratings", "print_stats"):
        monkeypatch.setattr(sync, name, getattr(work, name))
    monkeypatch.setattr(sync, "rematch_unmatched_scrobbles", Mock(return_value=(0, 0, 0)))
    return work


def test_hourly_sync_coalesces_workers_and_includes_manual_success(database, monkeypatch):
    work = mock_workflow(monkeypatch)
    clock = Mock(return_value=7200.0)
    monkeypatch.setattr(sync.time, "time", clock)
    assert run_sync(database) == "completed"
    assert run_sync(database, scheduled=True) == "completed"
    assert work.sync_scrobbles.call_count == 1
    clock.return_value = 10800.0
    assert run_sync(database, scheduled=True) == "completed"
    assert work.sync_scrobbles.call_count == 2


def test_failed_sync_is_not_recorded_as_success_and_releases_lock(database, monkeypatch):
    work = mock_workflow(monkeypatch)
    work.sync_scrobbles.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        run_sync(database, scheduled=True)
    with database.connection() as conn:
        assert conn.execute("SELECT value FROM lastfm_meta WHERE key='last_completed_sync'").fetchone() is None
    work.sync_scrobbles.side_effect = None
    assert run_sync(database, scheduled=True) == "completed"


def test_shared_lock_excludes_other_threads_and_reentrant_calls(database):
    with open(database.path + ".lastfm.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        results = []
        worker = threading.Thread(target=lambda: results.append(run_sync(database, scheduled=True)))
        worker.start()
        worker.join(timeout=2)
        assert results == ["busy"]
        assert run_sync(database, scheduled=True) == "busy"


def test_no_credentials_skip_sync_without_opening_database():
    db = Mock()
    assert sync.execute_sync(db, "", "listener", scheduled=True) == "disabled"
    db.connection.assert_not_called()


def scrobble_page(page, total_pages=2):
    return {"recenttracks": {"track": [{"date": {"uts": str(200 - page)},
        "artist": {"#text": "Artist"}, "name": f"Song {page}", "album": {"#text": "Album"}}],
        "@attr": {"totalPages": str(total_pages), "total": str(total_pages)}}}


def test_pro_required_reports_cause_without_retrying_or_logging_credentials(
    database, monkeypatch, caplog
):
    caplog.set_level("INFO")
    sleep = Mock()
    monkeypatch.setattr(sync.time, "sleep", sleep)

    def forbidden(url, timeout):
        raise urllib.error.HTTPError(
            url,
            403,
            "Forbidden",
            None,
            io.BytesIO(b'{"error":33,"message":"Pro Required"}'),
        )

    request = Mock(side_effect=forbidden)
    monkeypatch.setattr(sync.urllib.request, "urlopen", request)
    with database.connection() as conn:
        sync.set_last_sync(conn, 100)
    assert sync.execute_sync(database, "private-api-key", "listener", scheduled=True) == "skipped"
    with database.connection() as conn:
        assert sync.get_last_sync(conn) == 100
        assert conn.execute(
            "SELECT value FROM lastfm_meta WHERE key='last_completed_sync'"
        ).fetchone() is None

    output = caplog.text
    assert "Last.fm sync skipped" in output
    assert "HTTP 403 (error 33)" in output
    assert "active Last.fm Pro subscription" in output
    assert "private-api-key" not in output
    request.assert_called_once()
    sleep.assert_not_called()


def test_failed_page_keeps_cursor_and_retry_does_not_duplicate_scrobbles(database, monkeypatch):
    monkeypatch.setattr(sync.time, "sleep", Mock())
    api = Mock(side_effect=[scrobble_page(1), None])
    with database.connection() as conn:
        sync.set_last_sync(conn, 100)
        with pytest.raises(RuntimeError, match="cursor unchanged"):
            sync.sync_scrobbles(conn, api, "listener")
        assert sync.get_last_sync(conn) == 100
        assert conn.execute("SELECT COUNT(*) FROM lastfm_scrobbles").fetchone()[0] == 1
        api.side_effect = [scrobble_page(1), scrobble_page(2)]
        sync.sync_scrobbles(conn, api, "listener")
        assert sync.get_last_sync(conn) == 199
        assert conn.execute("SELECT COUNT(*) FROM lastfm_scrobbles").fetchone()[0] == 2


def test_loved_tracks_are_retained_when_a_page_fails(database, monkeypatch):
    api = Mock(return_value=None)
    with database.connection() as conn:
        conn.execute("INSERT INTO lastfm_loved(title,artist) VALUES ('Favourite','Artist')")
        conn.commit()
        with pytest.raises(RuntimeError, match="retained"):
            sync.sync_loved(conn, api, "listener")
        assert conn.execute("SELECT title FROM lastfm_loved").fetchone()[0] == "Favourite"


def test_loved_tracks_replace_only_after_success(database, monkeypatch):
    monkeypatch.setattr(sync.time, "sleep", Mock())
    api = Mock(return_value={"lovedtracks": {
        "track": [{"date": {"uts": "123"}, "artist": {"name": "Artist"}, "name": "New love"}],
        "@attr": {"totalPages": "1"}}})
    with database.connection() as conn:
        conn.execute("INSERT INTO lastfm_loved(title,artist) VALUES ('Old love','Artist')")
        conn.commit()
        sync.sync_loved(conn, api, "listener")
        assert conn.execute("SELECT title FROM lastfm_loved").fetchall() == [("New love",)]
