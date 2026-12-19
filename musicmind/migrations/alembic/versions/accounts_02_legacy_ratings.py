"""Backfill legacy personal ratings for the verified Plex owner."""

from alembic import context, op
from alembic.util import CommandError

from musicmind.clients.database import SQLiteConnection
from musicmind.clients.database.account_migration import backfill_legacy_ratings, inspect_catalogue

revision = "accounts_02"
down_revision = "accounts_01"
branch_labels = None
depends_on = None


def upgrade():
    options = {**context.get_x_argument(as_dictionary=True), **context.config.attributes}
    server_id, owner_plex_id = options.get("server_id"), options.get("owner_plex_id")
    if not server_id or not owner_plex_id:
        raise CommandError("Set server_id and owner_plex_id explicitly to assign legacy ratings.")
    conn = SQLiteConnection(op.get_bind())
    inspect_catalogue(conn)
    context.config.attributes["legacy_ratings_copied"] = backfill_legacy_ratings(
        conn, server_id, owner_plex_id, dry_run=False,
    )


def downgrade():
    raise CommandError("Restore the SQLite backup to revert this data migration.")
