"""Apply the packaged Alembic revisions through the database client."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

ACCOUNT_SCHEMA = "accounts_01"
LEGACY_RATINGS = "accounts_02"


def configuration(conn):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "alembic"))
    config.attributes["connection"] = conn.sqlalchemy_connection
    return config


def upgrade_account_schema(conn):
    config = configuration(conn)
    migration = MigrationContext.configure(conn.sqlalchemy_connection)
    heads = migration.get_current_heads()
    if not heads:
        command.upgrade(config, ACCOUNT_SCHEMA)
    else:
        ScriptDirectory.from_config(config).get_revisions(heads)


def upgrade_legacy_ratings(conn, server_id, owner_plex_id):
    config = configuration(conn)
    config.attributes.update(server_id=server_id, owner_plex_id=owner_plex_id)
    command.upgrade(config, LEGACY_RATINGS)
    return config.attributes.get("legacy_ratings_copied", 0)
