"""Run account revisions against the injected SQLite connection."""

from pathlib import Path

from alembic import context
from alembic.util import CommandError

from musicmind.clients.database import Database
from musicmind.clients.database.account_migration import AccountMigrationError, inspect_catalogue
from musicmind.config import guard_legacy_database, load_bootstrap


def run(connection):
    context.configure(connection=connection, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise CommandError("Account migrations require an online SQLite connection.")

injected = context.config.attributes.get("connection")
try:
    if injected is not None:
        run(injected)
    else:
        bootstrap = load_bootstrap()
        guard_legacy_database(bootstrap)
        if not Path(bootstrap.db_path).is_file():
            raise CommandError("The MusicMind database file does not exist.")
        with Database(bootstrap.db_path).connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            inspect_catalogue(conn)
            run(conn.sqlalchemy_connection)
except AccountMigrationError as exc:
    if injected is not None:
        raise
    raise CommandError(str(exc)) from None
