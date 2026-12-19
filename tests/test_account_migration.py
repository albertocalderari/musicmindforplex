"""Exercise the operator migration against existing SQLite data."""

import sqlite3

import pytest

from musicmind.clients.database import Database
from musicmind.clients.database.account_migration import AccountMigrationError
from musicmind.clients.database.auth import AuthStore
from musicmind.db.schema import init_all
from musicmind.models.auth import PlexIdentity, PlexLogin
from musicmind_cli.cli import main


@pytest.fixture
def installation(tmp_path):
    db = Database(tmp_path / "musicmind.db")
    with db.connection() as conn:
        init_all(conn)
        conn.executemany("INSERT INTO tracks (rating_key, title, user_rating) VALUES (?, ?, ?)", [
            ("1", "Played song", 5),
            ("2", "Rated without a play", 7.5),
            ("3", "Unrated song", 0),
            ("4", "Invalid rating", 12),
        ])
        conn.execute("""INSERT INTO plex_play_events
                     (server_id, account_id, history_key, timestamp, rating_key) VALUES (?, ?, ?, ?, ?)""",
                     ("server", 1, "owner-play", 100, "1"))
    store = AuthStore(db)
    store.initialize()
    owner, member = PlexIdentity("42", "owner@example.test", "owner"), PlexIdentity("43", "member@example.test", "member")
    account = store.create_session("owner-session", "server", PlexLogin(owner, True), None, 1, 500)
    assert store.set_user_access("server", account, member, "member", True)
    member_account = store.create_session("member-session", "server", PlexLogin(member, False), None, 1, 500)
    with db.connection() as conn:
        conn.executemany("INSERT INTO account_track_ratings VALUES (?, ?, ?)",
                         [(account.account_id, "1", 9), (member_account.account_id, "1", 3)])
    return db, store, account, member_account


def test_cli_migrates_only_missing_owner_ratings_and_is_repeatable(installation, monkeypatch, caplog):
    db, store, owner, member = installation
    monkeypatch.setenv("MUSICMIND_DB_PATH", db.path)
    command = ["db", "migrate-accounts", "--server-id", "server", "--owner-plex-id", "42"]
    with caplog.at_level("INFO"):
        with pytest.raises(SystemExit) as result:
            main([*command, "--dry-run"])
        assert result.value.code == 0
        assert "ratings to copy for the verified owner: 1" in caplog.text
        with db.connection() as conn:
            assert conn.execute("SELECT COUNT(*) FROM account_track_ratings").scalar_one() == 2
        for _ in range(2):
            with pytest.raises(SystemExit) as result:
                main(command)
            assert result.value.code == 0

    assert "ratings copied for the verified owner: 1" in caplog.text
    assert "ratings copied for the verified owner: 0" in caplog.text
    assert store.session_account("owner-session", "server", 150) == owner
    assert store.session_account("member-session", "server", 150) == member
    with db.connection() as conn:
        assert conn.execute("SELECT rating_key, play_count, rating FROM account_tracks WHERE account_id = ? "
                            "ORDER BY rating_key", (owner.account_id,)).all() == [("1", 1, 9), ("2", 0, 7.5)]
        assert conn.execute("SELECT rating_key, play_count, rating FROM account_tracks WHERE account_id = ?",
                            (member.account_id,)).all() == [("1", 0, 3)]
        assert conn.execute("SELECT COUNT(*) FROM tracks").scalar_one() == 4
        assert conn.execute("SELECT version_num FROM alembic_version").scalar_one() == "accounts_02"


def test_schema_only_upgrades_existing_view_and_keeps_previous_ratings(installation):
    db, store, _, _ = installation
    with db.connection() as conn:
        conn.execute("DROP TABLE alembic_version")
        conn.execute("DROP VIEW account_tracks")
        conn.execute("CREATE VIEW account_tracks AS SELECT rating_key FROM tracks")
    store.migrate_accounts(server_id=None, owner_plex_id=None, schema_only=True, dry_run=True)
    with sqlite3.connect(db.path) as conn:
        assert conn.execute("SELECT sql FROM sqlite_schema WHERE name = 'account_tracks'").fetchone()[0].endswith(
            "SELECT rating_key FROM tracks"
        )
    store.migrate_accounts(server_id=None, owner_plex_id=None, schema_only=True, dry_run=False)
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(rating) FROM account_tracks").scalar_one() == 2
        assert conn.execute("SELECT version_num FROM alembic_version").scalar_one() == "accounts_01"


@pytest.mark.parametrize("scenario", ["wrong_owner", "mixed_servers"])
def test_backfill_rejects_ambiguous_ownership(installation, scenario):
    db, store, _, _ = installation
    owner_id = "42"
    if scenario == "mixed_servers":
        with db.connection() as conn:
            conn.execute("""INSERT INTO plex_play_events
                (server_id, account_id, history_key, timestamp, rating_key) VALUES (?, ?, ?, ?, ?)""",
                         ("different-server", 1, "another", 100, "1"))
    else:
        owner_id = "43"
    with pytest.raises(AccountMigrationError):
        store.migrate_accounts(server_id="server", owner_plex_id=owner_id, schema_only=False, dry_run=False)
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM account_track_ratings").scalar_one() == 2
        assert conn.execute("SELECT COUNT(*) FROM meta").scalar_one() == 0
        assert conn.execute("SELECT version_num FROM alembic_version").scalar_one() == "accounts_01"


def test_standalone_alembic_upgrade_runs_the_same_backfill(installation, monkeypatch):
    from alembic.config import main as alembic_main

    db, _, owner, _ = installation
    monkeypatch.setenv("MUSICMIND_DB_PATH", db.path)
    alembic_main(argv=["-x", "server_id=server", "-x", "owner_plex_id=42", "upgrade", "accounts_02"])
    with db.connection() as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").scalar_one() == "accounts_02"
        assert conn.execute("SELECT rating FROM account_track_ratings WHERE account_id = ? AND rating_key = ?",
                            (owner.account_id, "2")).scalar_one() == 7.5
