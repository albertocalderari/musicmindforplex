#!/usr/bin/env python3.12
"""
restore_real_artist_from_va_results.py

Restores tracks.real_artist from va_results.chosen_artist for tracks that
were previously resolved (HIGH confidence, real chosen_artist) but have
since regressed to an empty real_artist — the same failure shape as the
2026-09-06 is_instrumental mass-reset (a re-ingest upsert that didn't
carry forward previously-computed columns).

Safe to re-run: only touches rows where real_artist IS NULL OR ''.
Only restores HIGH-confidence va_results rows with a non-empty
chosen_artist (REVIEW/no-match rows are intentionally left alone).

Usage:
    python3.12 -m musicmind.enrichment.restore_real_artist_from_va_results --test   # dry run, no writes
    python3.12 -m musicmind.enrichment.restore_real_artist_from_va_results --run    # actually writes
"""

import logging
from musicmind.clients.database import Database
import sys
import argparse
from datetime import datetime

from musicmind.config import load_bootstrap, guard_legacy_database


_log = logging.getLogger(__name__)


def main():
    bootstrap = load_bootstrap()
    guard_legacy_database(bootstrap)
    return run(Database(bootstrap.db_path))


def run(db: Database):
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", action="store_true", help="Preview only, no writes")
    mode.add_argument("--run", action="store_true", help="Actually write changes")
    args = parser.parse_args()

    dry_run = args.test

    if not dry_run:
        backup_path = f"{db.path}.bak-real_artist"
        _log.info(f"Backing up DB to {backup_path} ...")
        with db.connection() as source, Database(backup_path).connection() as target:
            source.backup(target)
        _log.info("Backup complete.")

    with db.connection(timeout=60) as conn:
        conn.execute("PRAGMA busy_timeout=60000")

        # Candidates: HIGH confidence, real chosen_artist, tracks row still empty
        candidates = conn.execute(
            """
            SELECT t.rating_key, t.title, v.chosen_artist, v.analyzed_at
            FROM va_results v
            JOIN tracks t ON t.rating_key = v.rating_key
            WHERE v.confidence = 'HIGH'
              AND v.chosen_artist IS NOT NULL
              AND v.chosen_artist != ''
              AND (t.real_artist IS NULL OR t.real_artist = '')
            """
        ).fetchall()

        _log.info(f"Found {len(candidates)} regressed rows to restore.")

        if dry_run:
            _log.info("\n--- DRY RUN: first 20 rows that would be restored ---")
            for rating_key, title, chosen_artist, analyzed_at in candidates[:20]:
                _log.info(
                    f"  {rating_key} | {title!r} -> real_artist = {chosen_artist!r} (resolved {analyzed_at})"
                )
            if len(candidates) > 20:
                _log.info(f"  ... and {len(candidates) - 20} more")
            _log.info("\nNo changes written. Re-run with --run to apply.")
            return

        updated = 0
        skipped = 0
        for rating_key, title, chosen_artist, analyzed_at in candidates:
            updated_row = conn.execute(
                """
                UPDATE tracks
                SET real_artist = ?
                WHERE rating_key = ?
                  AND (real_artist IS NULL OR real_artist = '')
                """,
                (chosen_artist, rating_key),
            )
            if updated_row.rowcount > 0:
                updated += 1
            else:
                skipped += 1
            conn.commit()


    _log.info(f"\nDone at {datetime.now().isoformat(timespec='seconds')}")
    _log.info(f"  Matched in va_results: {len(candidates)}")
    _log.info(f"  Actually updated:      {updated}")
    _log.info(f"  Skipped (already set): {skipped}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
