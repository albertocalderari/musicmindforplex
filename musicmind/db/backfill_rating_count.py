#!/usr/bin/env python3.12
"""
One-off backfill: populates rating_count for every existing track.

Why this exists: ingest.py's incremental ingest only ever
touches tracks added to Plex since the last recorded ingest timestamp
— correct and efficient for its normal job, but it means adding a
NEW column (rating_count) to an already-ingested library never gets
backfilled by routine syncing. Every existing track was ingested long
before this column existed, so incremental ingest skips all of them
forever, and rating_count stays NULL indefinitely without this.

Safe to re-run — only ever UPDATEs rating_count for a rating_key
that already exists in tracks; never touches any other column, never
inserts new rows.

Usage:
    python3.12 -m musicmind.db.backfill_rating_count
"""

import logging
from musicmind.clients.database import Database
from musicmind.clients.integrations import PlexClient
from musicmind.config import build as build_settings, guard_legacy_database, load_bootstrap


_log = logging.getLogger(__name__)


def main():
    from plexapi.server import PlexServer

    bootstrap = load_bootstrap()
    guard_legacy_database(bootstrap)
    database = Database(bootstrap.db_path)
    settings = build_settings(database, bootstrap).runtime_for_existing_database()
    plex = PlexClient(lambda: settings, PlexServer).server(settings)
    return run(database, plex, settings.MUSIC_LIB)


def run(db: Database, plex, library_name):
    music = plex.library.section(library_name)

    with db.connection() as conn:
        conn.execute("PRAGMA busy_timeout=60000")

        updated = 0
        checked = 0
        _log.info("Walking library and backfilling rating_count...\n")

        for artist in music.searchArtists():
            for album in artist.albums():
                for track in album.tracks():
                    checked += 1
                    conn.execute(
                        "UPDATE tracks SET rating_count = ? WHERE rating_key = ?",
                        (track.ratingCount, str(track.ratingKey)),
                    )
                    if track.ratingCount is not None:
                        updated += 1
                    if checked % 1000 == 0:
                        conn.commit()
                        _log.info(
                            f"  {checked} checked, {updated} with real rating_count so far..."
                        )

        conn.commit()
    _log.info(f"\nDone. {checked} tracks checked, {updated} had a real rating_count value.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
