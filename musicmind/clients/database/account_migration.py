"""Database operations for moving legacy personal ratings to an explicit Plex owner."""

from sqlalchemy import text

MIGRATION = "account_ratings_owner_v1"


class AccountMigrationError(ValueError):
    """An account migration cannot safely assign the source data."""


def inspect_catalogue(conn):
    columns = {column["name"] for column in conn.execute("PRAGMA table_info(tracks)").mappings()}
    if not {"rating_key", "user_rating"} <= columns:
        raise AccountMigrationError("The database must already contain the MusicMind track catalogue.")


def backfill_legacy_ratings(conn, server_id, owner_plex_id, *, dry_run):
    tables = set(conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").scalars())
    if "meta" not in tables or "auth_accounts" not in tables:
        raise AccountMigrationError("Initialize the account schema and sign in as the Plex owner first.")
    owners = conn.execute(text("""
        SELECT id, plex_account_id, email, plex_username FROM auth_accounts
        WHERE server_id = :server_id AND role = 'owner'
    """), {"server_id": server_id}).all()
    if (len(owners) != 1 or owners[0].plex_account_id != owner_plex_id
            or not owners[0].email or not owners[0].plex_username):
        raise AccountMigrationError("A single verified Plex owner must match the supplied server and account IDs.")

    owner_id = owners[0].id
    applied_owner = conn.execute(text("SELECT value FROM meta WHERE key = :key"),
                                 {"key": MIGRATION}).scalar_one_or_none()
    if applied_owner is not None:
        if applied_owner != str(owner_id):
            raise AccountMigrationError("Legacy ratings have already been assigned to a different account.")
        return 0

    if "plex_play_events" in tables and conn.execute(text("""
        SELECT 1 FROM plex_play_events WHERE server_id <> :server_id LIMIT 1
    """), {"server_id": server_id}).first():
        raise AccountMigrationError("This database contains history from another Plex server.")

    if dry_run:
        if "account_track_ratings" not in tables:
            return conn.execute("""
                SELECT COUNT(*) FROM tracks WHERE user_rating > 0 AND user_rating <= 10
            """).scalar_one()
        return conn.execute(text("""
            SELECT COUNT(*) FROM tracks AS t
            WHERE t.user_rating > 0 AND t.user_rating <= 10 AND NOT EXISTS (
                SELECT 1 FROM account_track_ratings AS r
                WHERE r.account_id = :owner_id AND r.rating_key = t.rating_key
            )
        """), {"owner_id": owner_id}).scalar_one()

    copied = conn.execute(text("""
        INSERT INTO account_track_ratings (account_id, rating_key, rating)
        SELECT :owner_id, rating_key, user_rating FROM tracks
        WHERE user_rating > 0 AND user_rating <= 10
        ON CONFLICT (account_id, rating_key) DO NOTHING
    """), {"owner_id": owner_id}).rowcount
    conn.execute(text("INSERT INTO meta (key, value) VALUES (:key, :owner_id)"),
                 {"key": MIGRATION, "owner_id": str(owner_id)})
    return copied
