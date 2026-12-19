"""Introduce accounts, grants, linked sessions and per-track user data."""

from alembic import op
from alembic.util import CommandError

from musicmind.clients.database import SQLiteConnection

revision = "accounts_01"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    conn = SQLiteConnection(op.get_bind())
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS auth_logins (
            key TEXT NOT NULL PRIMARY KEY, data TEXT NOT NULL, expires REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS auth_accounts (
            id INTEGER NOT NULL PRIMARY KEY, server_id TEXT NOT NULL, plex_account_id TEXT NOT NULL,
            email TEXT, plex_username TEXT, role TEXT NOT NULL CHECK (role IN ('owner', 'member')),
            UNIQUE (server_id, plex_account_id)
        );
        CREATE TABLE IF NOT EXISTS auth_account_grants (
            account_id INTEGER NOT NULL PRIMARY KEY REFERENCES auth_accounts(id),
            role TEXT NOT NULL CHECK (role IN ('admin', 'member')), enabled BOOLEAN NOT NULL
        );
        CREATE TABLE IF NOT EXISTS auth_sessions (
            key TEXT NOT NULL PRIMARY KEY, server_id TEXT NOT NULL, subject TEXT NOT NULL,
            account_id INTEGER NOT NULL REFERENCES auth_accounts(id), expires REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_auth_logins_expires ON auth_logins (expires);
        CREATE INDEX IF NOT EXISTS ix_auth_sessions_expires ON auth_sessions (expires);
    """)
    columns = {column["name"] for column in conn.execute("PRAGMA table_info(auth_sessions)").mappings()}
    if "account_id" not in columns:
        _link_legacy_sessions(conn)
    _create_track_links(conn)


def _link_legacy_sessions(conn):
    # Pre-account builds issued sessions only after verifying Plex ownership.
    conn.executescript("""
        ALTER TABLE auth_sessions ADD COLUMN account_id INTEGER REFERENCES auth_accounts(id);
        INSERT INTO auth_accounts (server_id, plex_account_id, role)
        SELECT DISTINCT server_id, subject, 'owner' FROM auth_sessions WHERE account_id IS NULL
        ON CONFLICT (server_id, plex_account_id) DO NOTHING;
        UPDATE auth_sessions
        SET account_id = (
            SELECT id FROM auth_accounts
            WHERE server_id = auth_sessions.server_id AND plex_account_id = auth_sessions.subject
        )
        WHERE account_id IS NULL;
    """)


def _create_play_events(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS plex_play_events (
        server_id TEXT NOT NULL, account_id INTEGER NOT NULL, history_key TEXT NOT NULL,
        timestamp INTEGER NOT NULL, rating_key TEXT, artist TEXT, title TEXT,
        PRIMARY KEY(server_id, account_id, history_key))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_plex_play_timestamp ON plex_play_events(timestamp)")


def _create_track_links(conn):
    """Link verified Plex accounts to their imported plays of shared catalogue tracks."""
    _create_play_events(conn)
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_plex_play_account_track
        ON plex_play_events (server_id, account_id, rating_key, timestamp)""")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS account_track_ratings (
            account_id INTEGER NOT NULL REFERENCES auth_accounts(id),
            rating_key TEXT NOT NULL REFERENCES tracks(rating_key) ON DELETE CASCADE,
            rating REAL NOT NULL CHECK (rating > 0 AND rating <= 10),
            PRIMARY KEY (account_id, rating_key)
        )
    """)
    previous = conn.execute("SELECT sql FROM sqlite_schema WHERE type = 'view' AND name = 'account_tracks'").scalar()
    if previous and "account_track_ratings" not in previous:
        conn.execute("DROP VIEW account_tracks")
    conn.execute("""
        CREATE VIEW IF NOT EXISTS account_tracks AS
        WITH listening AS (
            SELECT a.id AS account_id, p.rating_key,
                   COUNT(*) AS play_count, MAX(p.timestamp) AS last_played
            FROM auth_accounts AS a
            JOIN plex_play_events AS p
              ON p.server_id = a.server_id
             AND p.account_id = CASE WHEN a.role = 'owner' THEN 1
                                     ELSE CAST(a.plex_account_id AS INTEGER) END
            WHERE a.role <> 'owner' OR NOT EXISTS (
                SELECT 1 FROM auth_accounts AS other_owner
                WHERE other_owner.server_id = a.server_id
                  AND other_owner.role = 'owner' AND other_owner.id <> a.id
            )
            GROUP BY a.id, p.rating_key
        ), links AS (
            SELECT account_id, rating_key FROM listening
            UNION
            SELECT account_id, rating_key FROM account_track_ratings
        )
        SELECT a.id AS account_id, a.server_id, l.rating_key,
               COALESCE(p.play_count, 0) AS play_count, p.last_played, r.rating
        FROM links AS l
        JOIN auth_accounts AS a ON a.id = l.account_id
        JOIN tracks AS t ON t.rating_key = l.rating_key
        LEFT JOIN listening AS p ON p.account_id = l.account_id AND p.rating_key = l.rating_key
        LEFT JOIN account_track_ratings AS r ON r.account_id = l.account_id AND r.rating_key = l.rating_key
    """)



def downgrade():
    raise CommandError("Restore the SQLite backup to revert the account schema.")
