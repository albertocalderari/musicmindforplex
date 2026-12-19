"""Operator entry point for the account and legacy rating migration."""

import logging
from pathlib import Path

from musicmind.clients.database import Database
from musicmind.clients.database.account_migration import AccountMigrationError
from musicmind.clients.database.auth import AuthStore

log = logging.getLogger(__name__)


def run(db: Database, server_id, owner_plex_id, *, schema_only, dry_run):
    try:
        if not Path(db.path).is_file():
            raise AccountMigrationError("The MusicMind database file does not exist.")
        count = AuthStore(db).migrate_accounts(server_id=server_id, owner_plex_id=owner_plex_id,
                                               schema_only=schema_only, dry_run=dry_run)
    except AccountMigrationError as exc:
        log.error("%s", exc)
        return 1

    if schema_only:
        log.info("Catalogue schema validated." if dry_run else "Account schema ready.")
    elif dry_run:
        log.info("Legacy ratings to copy for the verified owner: %d", count)
    else:
        log.info("Legacy ratings copied for the verified owner: %d", count)
    return 0
