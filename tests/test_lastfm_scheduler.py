"""Hourly in-process syncing, shared exclusion, and safe API failure recovery."""

import asyncio
import io
import sqlite3
import threading
import urllib.error
from unittest.mock import Mock

import pytest

from musicmind.db.schema import init_all
from musicmind.lastfm import scheduler, sync


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = str(tmp_path / "history.db")
    monkeypatch.setattr(sync, "DB_PATH", path)
    monkeypatch.setattr(sync, "LOCK_FILE", path + ".lastfm.lock")
    monkeypatch.setattr(sync, "LASTFM_KEY", "key")
    monkeypatch.setattr(sync, "LASTFM_USER", "listener")
    with sqlite3.connect(path) as conn:
        init_all(conn)
        sync.init_tables(conn)
    return path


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
    assert sync.run_sync() == "completed"
    assert sync.run_sync(scheduled=True) == "completed"
    assert work.sync_scrobbles.call_count == 1
    clock.return_value = 10800.0
    assert sync.run_sync(scheduled=True) == "completed"
    assert work.sync_scrobbles.call_count == 2


def test_failed_sync_is_not_recorded_as_success_and_releases_lock(database, monkeypatch):
    work = mock_workflow(monkeypatch)
    work.sync_scrobbles.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError):
        sync.run_sync(scheduled=True)
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT value FROM lastfm_meta WHERE key='last_completed_sync'").fetchone() is None
    assert sync.acquire_lock()
    sync.release_lock()


def test_shared_lock_excludes_other_threads_and_reentrant_calls(database):
    assert sync.acquire_lock()
    try:
        assert not sync.acquire_lock()
        results = []
        worker = threading.Thread(target=lambda: results.append(sync.acquire_lock()))
        worker.start()
        worker.join(timeout=2)
        assert results == [False]
        assert sync.run_sync(scheduled=True) == "busy"
    finally:
        sync.release_lock()
    assert sync.acquire_lock()
    sync.release_lock()


def test_no_credentials_skip_sync_without_opening_database(database, monkeypatch):
    monkeypatch.setattr(sync, "LASTFM_KEY", "")
    connect = Mock()
    monkeypatch.setattr(sync.sqlite3, "connect", connect)
    assert sync.run_sync(scheduled=True) == "disabled"
    connect.assert_not_called()


def scrobble_page(page, total_pages=2):
    return {"recenttracks": {"track": [{"date": {"uts": str(200 - page)},
        "artist": {"#text": "Artist"}, "name": f"Song {page}", "album": {"#text": "Album"}}],
        "@attr": {"totalPages": str(total_pages), "total": str(total_pages)}}}


def test_pro_required_reports_cause_without_retrying_or_logging_credentials(
    database, monkeypatch, capsys
):
    monkeypatch.setattr(sync, "API_KEY", "private-api-key")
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
    with sqlite3.connect(database) as conn:
        sync.set_last_sync(conn, 100)
        with pytest.raises(RuntimeError, match="cursor unchanged"):
            sync.sync_scrobbles(conn)
        assert sync.get_last_sync(conn) == 100

    output = capsys.readouterr().out
    assert "HTTP 403 (error 33)" in output
    assert "active Last.fm Pro subscription" in output
    assert "private-api-key" not in output
    request.assert_called_once()
    sleep.assert_not_called()


def test_failed_page_keeps_cursor_and_retry_does_not_duplicate_scrobbles(database, monkeypatch):
    monkeypatch.setattr(sync.time, "sleep", Mock())
    api = Mock(side_effect=[scrobble_page(1), None])
    monkeypatch.setattr(sync, "api_call", api)
    with sqlite3.connect(database) as conn:
        sync.set_last_sync(conn, 100)
        with pytest.raises(RuntimeError, match="cursor unchanged"):
            sync.sync_scrobbles(conn)
        assert sync.get_last_sync(conn) == 100
        assert conn.execute("SELECT COUNT(*) FROM lastfm_scrobbles").fetchone()[0] == 1
        api.side_effect = [scrobble_page(1), scrobble_page(2)]
        sync.sync_scrobbles(conn)
        assert sync.get_last_sync(conn) == 199
        assert conn.execute("SELECT COUNT(*) FROM lastfm_scrobbles").fetchone()[0] == 2


def test_loved_tracks_are_retained_when_a_page_fails(database, monkeypatch):
    monkeypatch.setattr(sync, "api_call", Mock(return_value=None))
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO lastfm_loved(title,artist) VALUES ('Favourite','Artist')")
        conn.commit()
        with pytest.raises(RuntimeError, match="retained"):
            sync.sync_loved(conn)
        assert conn.execute("SELECT title FROM lastfm_loved").fetchone()[0] == "Favourite"


def test_loved_tracks_replace_only_after_success(database, monkeypatch):
    monkeypatch.setattr(sync.time, "sleep", Mock())
    monkeypatch.setattr(sync, "api_call", Mock(return_value={"lovedtracks": {
        "track": [{"date": {"uts": "123"}, "artist": {"name": "Artist"}, "name": "New love"}],
        "@attr": {"totalPages": "1"}}}))
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO lastfm_loved(title,artist) VALUES ('Old love','Artist')")
        conn.commit()
        sync.sync_loved(conn)
        assert conn.execute("SELECT title FROM lastfm_loved").fetchall() == [("New love",)]


def test_hourly_schedule_and_five_minute_failure_retry(monkeypatch):
    run = Mock(side_effect=[RuntimeError("offline"), "busy", "completed"])
    monkeypatch.setattr(sync, "run_sync", run)
    monkeypatch.setattr(scheduler.time, "time", lambda: 7260)
    stop = Mock()
    stop.is_set.side_effect = [False, False, False, True]
    scheduler.hourly_loop(stop)
    assert [call.args[0] for call in stop.wait.call_args_list] == [300, 300, 3540]
    assert all(call.kwargs == {"scheduled": True} for call in run.call_args_list)


@pytest.mark.parametrize("configured,enabled", [(False, "true"), (True, "false")])
def test_disabled_scheduler_does_not_start_a_thread(monkeypatch, configured, enabled):
    import config
    monkeypatch.setattr(config, "LASTFM_KEY", "key" if configured else "")
    monkeypatch.setattr(config, "LASTFM_USER", "listener")
    monkeypatch.setenv("LASTFM_HOURLY_ENABLED", enabled)
    thread = Mock()
    monkeypatch.setattr(scheduler.threading, "Thread", thread)
    scheduler.start_hourly_scheduler()
    thread.assert_not_called()


def test_hourly_lifespan_stops_on_shutdown(monkeypatch):
    stop = Mock()
    monkeypatch.setattr(scheduler, "start_hourly_scheduler", Mock(return_value=stop))
    async def serve():
        async with scheduler.lastfm_lifespan():
            stop.set.assert_not_called()
    asyncio.run(serve())
    stop.set.assert_called_once_with()
