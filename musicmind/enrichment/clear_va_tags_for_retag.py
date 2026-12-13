#!/usr/bin/env python3.12
"""
One-off cleanup: clears existing tags on VA-resolved tracks, so they
get re-tagged correctly with real artist context on the next
tag_tracks.py run.

Why this exists: every track that was "Various Artists" at the time
AI tagging ran got tagged completely blind to its real artist — the
tagger only had the song title and compilation album name to work
with. Confirmed real and not rare: 4,363 tracks (~19% of the library)
fall into this category, some with genuinely wrong tags (The Sisters
of Mercy, a gothic rock band, tagged "jazz, r&b, soul" purely because
its track happened to be titled "Body and Soul").

Safe: only ever DELETEs from track_tags for tracks where real_artist
IS NOT NULL — never touches tracks, never touches any track that
hasn't actually been VA-resolved. Re-running is harmless (a
second run just finds nothing left to clear).

After running this, tag_tracks.py's normal "untagged tracks"
query will naturally pick these tracks back up — and thanks to the
same-day fix to get_untagged_tracks(), will correctly use the
resolved real_artist this time instead of "Various Artists".

Usage:
    python3.12 -m musicmind.enrichment.clear_va_tags_for_retag           # actually clear
    python3.12 -m musicmind.enrichment.clear_va_tags_for_retag --dry-run  # just report the count
"""

import logging
import sys

from musicmind.clients.database import Database
from musicmind.config import load_bootstrap, guard_legacy_database


_log = logging.getLogger(__name__)


def main():
    bootstrap = load_bootstrap()
    guard_legacy_database(bootstrap)
    return run(Database(bootstrap.db_path))


def run(db: Database):
    dry_run = "--dry-run" in sys.argv

    with db.connection() as conn:
        conn.execute("PRAGMA busy_timeout=60000")

        affected = conn.execute("""
            SELECT COUNT(DISTINCT tt.rating_key)
            FROM track_tags tt
            JOIN tracks t ON t.rating_key = tt.rating_key
            WHERE t.real_artist IS NOT NULL
        """).fetchone()[0]

        total_resolved = conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE real_artist IS NOT NULL"
        ).fetchone()[0]

        _log.info(f"VA-resolved tracks total: {total_resolved}")
        _log.info(f"Of those, currently tagged (will be cleared): {affected}")

        if dry_run:
            _log.info("\nDRY RUN — nothing changed.")
            return

        if affected == 0:
            _log.info("\nNothing to clear.")
            return

        conn.execute("""
            DELETE FROM track_tags
            WHERE rating_key IN (
                SELECT rating_key FROM tracks WHERE real_artist IS NOT NULL
            )
        """)
        conn.commit()

    _log.info(f"\nDone. Cleared tags for {affected} tracks.")
    _log.info("They'll be picked up and correctly re-tagged (using the real")
    _log.info("artist name) the next time tag_tracks.py runs — either")
    _log.info("via the admin button or the next Full Sync.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
