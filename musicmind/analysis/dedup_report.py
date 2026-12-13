
#!/usr/bin/env python3.12
"""
MusicMind for Plex - Duplicate Detection via Acoustic Fingerprint

Read-only report. Two tracks sharing an identical Chromaprint
fingerprint are the same recording, regardless of filename, path,
bitrate, or metadata spelling differences — a measured answer to the
duplicates problem instead of fuzzy title/artist matching.

Requires fingerprint_tracks.py to have been run first (reads from
track_fingerprints; does not compute anything itself).

Usage:
    python3.12 -m musicmind.analysis.dedup_report
"""

import logging


_log = logging.getLogger(__name__)



def run(conn):
    conn.execute("PRAGMA busy_timeout=60000")

    total_fp = conn.execute(
        "SELECT COUNT(*) FROM track_fingerprints WHERE error IS NULL"
    ).fetchone()[0]

    dupe_groups = conn.execute("""
        SELECT fingerprint, COUNT(*) as cnt
        FROM track_fingerprints
        WHERE error IS NULL
        GROUP BY fingerprint
        HAVING COUNT(*) > 1
        ORDER BY cnt DESC
    """).fetchall()

    _log.info("MusicMind for Plex - Duplicate Detection Report")
    _log.info("=" * 50)
    _log.info(f"Fingerprinted tracks: {total_fp}")
    _log.info(f"Duplicate groups found: {len(dupe_groups)}\n")

    if not dupe_groups:
        _log.info("No duplicates found among fingerprinted tracks.")
        return

    total_dupe_tracks = 0
    total_wasted = 0

    for fingerprint, cnt in dupe_groups:
        rows = conn.execute(
            """
            SELECT tf.rating_key, t.title, t.artist, t.album, tf.fp_duration
            FROM track_fingerprints tf
            JOIN tracks t ON t.rating_key = tf.rating_key
            WHERE tf.fingerprint = ?
            ORDER BY t.title
        """,
            (fingerprint,),
        ).fetchall()

        _log.info(f"--- {cnt} copies (fingerprint {fingerprint[:20]}...) ---")
        for rk, title, artist, album, dur in rows:
            _log.info(f"  [{rk}] {title} — {artist}  ({album})  {dur:.1f}s")
        _log.info("")

        total_dupe_tracks += cnt
        total_wasted += cnt - 1  # cnt-1 are the "extra" copies per group

    _log.info("=" * 50)
    _log.info(f"Total tracks involved in duplicates: {total_dupe_tracks}")
    _log.info(f"Extra copies (cnt-1 per group): {total_wasted}")
    _log.info("=" * 50)


def main():
    from musicmind.job_runtime import run_local

    return run_local("dedup")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
