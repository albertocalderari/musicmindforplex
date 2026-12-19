"""Combined history sums labelled sources and excludes matching cross-source plays."""
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace

from musicmind.application.listening import combined_history
from musicmind.plex.history import sync_history


def test_combined_history_deduplicates_sources_but_preserves_repeats():
    with sqlite3.connect(':memory:') as conn:
        conn.executescript('''
            CREATE TABLE lastfm_scrobbles (timestamp INTEGER, artist TEXT, title TEXT, rating_key TEXT);
            CREATE TABLE plex_play_events (timestamp INTEGER, artist TEXT, title TEXT, rating_key TEXT);
            CREATE TABLE itunes_history (library_id TEXT, track_id TEXT, play_count INTEGER,
                last_played TEXT, artist TEXT, title TEXT, rating_key TEXT);
            INSERT INTO lastfm_scrobbles VALUES
                (1577923200,'Artist','Song','1'), (1577923500,'Artist','Song','1');
            INSERT INTO plex_play_events VALUES
                (1577923230,'Artist','Song','1'), (1577923800,'Artist','Song','1'),
                (1577923200,'Other','Song','2');
            INSERT INTO itunes_history VALUES
                ('lib','1',500,'2020-01-02T00:00:00+00:00',' artist ','song',NULL),
                ('lib','3',100,'2010-01-02T00:00:00+00:00','Old','Song',NULL);
        ''')
        result = combined_history(conn)
    assert result['total'] == 5
    assert result['sources'] == {'lastfm': 2, 'plex': 2, 'itunes': 1}
    assert result['duplicates'] == 2
    assert result['year'][0]['year'] == '2010'
    for row in result['month']:
        assert row['plays'] == sum(row[source] for source in ('lastfm', 'plex', 'itunes'))


def test_no_sources_is_successfully_empty():
    with sqlite3.connect(':memory:') as conn:
        assert combined_history(conn)['total'] == 0


def test_plex_sync_filters_account_and_library_and_is_idempotent(tmp_path):
    from unittest.mock import Mock
    plex = Mock(machineIdentifier='server')
    plex.library.section.return_value.key = 7
    def event(key, year, kind='track'):
        return SimpleNamespace(historyKey=key, viewedAt=datetime(year, 1, 2, tzinfo=timezone.utc),
                               type=kind, ratingKey='1', grandparentTitle='Artist', title='Song')
    plex.history.return_value = [event('/history/1', 2010), event('/history/2', 2020),
                                 event('/history/3', 2020, 'movie')]
    database = str(tmp_path / 'history.db')
    assert sync_history(plex, database, 'Music')['added'] == 2
    assert sync_history(plex, database, 'Music')['added'] == 0
    plex.history.assert_called_with(librarySectionID=7, accountID=1)
    with sqlite3.connect(database) as conn:
        result = combined_history(conn)
    assert result['total'] == 2
    assert result['year'][0]['year'] == '2010'


def test_plex_sync_failure_does_not_create_partial_history(tmp_path):
    from unittest.mock import Mock
    import pytest
    plex = Mock()
    plex.history.side_effect = RuntimeError('unavailable')
    database = tmp_path / 'history.db'
    with pytest.raises(RuntimeError):
        sync_history(plex, str(database), 'Music')
    assert not database.exists()


def test_account_tracks_links_shared_catalogue_to_each_users_plays(tmp_path):
    from musicmind.clients.database import Database
    from musicmind.clients.database.auth import AuthStore
    from musicmind.db.schema import init_all
    from musicmind.models.auth import PlexIdentity, PlexLogin

    database = Database(tmp_path / "musicmind.db")
    with database.connection() as conn:
        init_all(conn)
        conn.execute("INSERT INTO tracks (rating_key, title, play_count) VALUES (?, ?, ?)",
                     ("1", "Shared song", 99))
        conn.executemany("""INSERT INTO plex_play_events
            (server_id, account_id, history_key, timestamp, rating_key) VALUES (?, ?, ?, ?, ?)""", [
            ("server", 1, "owner-1", 100, "1"),
            ("server", 1, "owner-2", 110, "1"),
            ("server", 43, "member-1", 120, "1"),
            ("other-server", 43, "foreign-1", 130, "1"),
            ("server", 43, "removed-track", 140, "missing"),
        ])

    store = AuthStore(database)
    store.initialize()
    owner = store.create_session("owner-session", "server",
                                 PlexLogin(PlexIdentity("42", "owner@example.test", "owner"), True),
                                 None, 150, 200)
    member = PlexIdentity("43", "member@example.test", "member")
    assert store.set_user_access("server", owner, member, "member", True)
    account = store.create_session("member-session", "server", PlexLogin(member, False), None, 150, 200)

    with database.connection() as conn:
        tracks = conn.execute("""SELECT account_id, server_id, rating_key, play_count, last_played
                                 FROM account_tracks ORDER BY account_id""").all()
        assert tracks == [
            (owner.account_id, "server", "1", 2, 110),
            (account.account_id, "server", "1", 1, 120),
        ]
        assert conn.execute("SELECT COUNT(*), MAX(play_count) FROM tracks").one() == (1, 99)
        conn.execute("""INSERT INTO plex_play_events
            (server_id, account_id, history_key, timestamp, rating_key) VALUES (?, ?, ?, ?, ?)""",
                     ("server", 43, "member-2", 160, "1"))
        assert conn.execute("""SELECT play_count, last_played FROM account_tracks
                               WHERE account_id = ?""", (account.account_id,)).one() == (2, 160)

    store.create_session("second-owner-session", "server",
                         PlexLogin(PlexIdentity("44", "other-owner@example.test", "other-owner"), True),
                         None, 150, 200)
    with database.connection() as conn:
        # Plex reserves history account 1 for the owner, so reassignment is ambiguous.
        assert conn.execute("SELECT account_id FROM account_tracks").all() == [(account.account_id,)]
