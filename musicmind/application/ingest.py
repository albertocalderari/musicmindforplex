#!/usr/bin/env python3
"""
MusicMind for Plex - Library Ingest
Pulls all tracks from Plex Music library and stores in SQLite.
Run nightly to keep the database fresh.
"""

import logging
from datetime import datetime
from musicmind.db.schema import init_all


_log = logging.getLogger(__name__)


MUSIC_LIBRARY = "Music"


def get_last_ingest(conn):
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='last_ingest'").fetchone()
        return row[0] if row else None
    except:
        return None


def set_last_ingest(conn, ts):
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('last_ingest', ?)", (ts,)
    )
    conn.commit()


def reconcile_removed_tracks(conn, seen_rating_keys):
    """
    Removes tracks (and their tags/orphaned artist_meta) that no longer
    exist in Plex. seen_rating_keys must be the COMPLETE set of rating
    keys observed during a full walk of the Plex library — only call
    this after a successful, uninterrupted ingest loop.
    """
    local_keys = set(
        row[0] for row in conn.execute("SELECT rating_key FROM tracks").fetchall()
    )
    removed_keys = local_keys - seen_rating_keys

    if not removed_keys:
        _log.info("Reconciliation: no removed tracks found.\n")
        return 0

    placeholders = ",".join("?" for _ in removed_keys)
    removed_list = list(removed_keys)

    # Cascade cleanup to every analysis table keyed on rating_key —
    # without this, removed tracks leave orphaned rows behind that
    # silently inflate "already analyzed" counts and deflate real
    # backlog estimates forever (found July, ~230 orphaned Synapse
    # rows on production alone). Defensive existence checks since
    # fingerprinting/VI aren't guaranteed to have run on every install.
    for table in ("track_audio_features", "track_fingerprints", "vi_results"):
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if exists:
            conn.execute(
                f"DELETE FROM {table} WHERE rating_key IN ({placeholders})",
                removed_list,
            )

    conn.execute(
        f"DELETE FROM track_tags WHERE rating_key IN ({placeholders})", removed_list
    )
    conn.execute(
        f"DELETE FROM tracks WHERE rating_key IN ({placeholders})", removed_list
    )

    # Clean up any artist_meta rows for artists with zero tracks remaining
    conn.execute("""
        DELETE FROM artist_meta
        WHERE artist NOT IN (
            SELECT DISTINCT COALESCE(real_artist, artist) FROM tracks
            WHERE COALESCE(real_artist, artist) IS NOT NULL
        )
    """)

    conn.commit()
    _log.info(f"Reconciliation: removed {len(removed_keys)} tracks no longer in Plex.\n")
    return len(removed_keys)


def ingest(conn, plex, library_name=MUSIC_LIBRARY):
    music = plex.library.section(library_name)
    artists = music.searchArtists()
    last_ingest = get_last_ingest(conn)
    if last_ingest:
        _log.info(f"Incremental ingest since {last_ingest}\n")
    else:
        _log.info("No previous ingest found. Running full ingest.\n")
    total_artists = len(artists)
    _log.info(f"Found {total_artists} artists. Starting ingest...\n")

    inserted = 0
    skipped = 0
    now = datetime.now().isoformat()
    seen_rating_keys = set()

    for i, artist in enumerate(artists, 1):
        for album in artist.albums():
            for track in album.tracks():
                seen_rating_keys.add(str(track.ratingKey))

                # Skip tracks with no title AND no artist
                if not track.title and not artist.title:
                    skipped += 1
                    continue

                # Ratings can change long after a track was added. Refresh them
                # before skipping unchanged metadata, preserving fallback ratings
                # only when Plex has no explicit rating.
                if last_ingest and track.addedAt:
                    if track.addedAt.isoformat() <= last_ingest:
                        refreshed = conn.execute(
                            "UPDATE tracks SET user_rating=CASE WHEN ? > 0 THEN ? ELSE user_rating END "
                            "WHERE rating_key=?",
                            (track.userRating, track.userRating, str(track.ratingKey)),
                        )
                        if refreshed.rowcount:
                            skipped += 1
                            continue

                genre = None
                if artist.genres:
                    genre = artist.genres[0].tag

                last_played = None
                if track.lastViewedAt:
                    last_played = track.lastViewedAt.isoformat()

                added_at = None
                if track.addedAt:
                    added_at = track.addedAt.isoformat()

                conn.execute(
                    """
                    INSERT INTO tracks
                        (rating_key, title, artist, album, genre, year,
                         duration_ms, play_count, last_played, user_rating,
                         added_at, updated_at, rating_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(rating_key) DO UPDATE SET
                        title=excluded.title,
                        artist=excluded.artist,
                        album=excluded.album,
                        genre=excluded.genre,
                        year=excluded.year,
                        duration_ms=excluded.duration_ms,
                        play_count=excluded.play_count,
                        last_played=excluded.last_played,
                        user_rating=COALESCE(NULLIF(excluded.user_rating, 0), tracks.user_rating),
                        added_at=excluded.added_at,
                        updated_at=excluded.updated_at,
                        rating_count=excluded.rating_count
                """,
                    (
                        str(track.ratingKey),
                        track.title,
                        artist.title,
                        album.title,
                        genre,
                        album.year,
                        track.duration,
                        track.viewCount or 0,
                        last_played,
                        track.userRating,
                        added_at,
                        now,
                        track.ratingCount,
                    ),
                )
                inserted += 1

                if inserted % 500 == 0:
                    conn.commit()
                    _log.info(
                        f"  {inserted} tracks ingested... (artist {i}/{total_artists})"
                    )

    conn.commit()
    from musicmind.application.itunes import apply_history
    apply_history(conn)
    set_last_ingest(conn, now)
    _log.info(f"\nDone. {inserted} tracks ingested, {skipped} skipped.")

    # Only reconcile after a fully successful walk of the entire library —
    # seen_rating_keys is complete and safe to compare against.
    reconcile_removed_tracks(conn, seen_rating_keys)


def run(conn, plex, library_name):
    _log.info("MusicMind for Plex - Library Ingest")
    _log.info("=" * 40)

    # Initialize the database FIRST, before any network calls — a Plex
    # connection failure should never leave the DB half-set-up and cause
    # every downstream script to fail with a confusing "no such table".
    init_all(conn)

    _log.info(f"Connecting to Plex...")
    _log.info(f"Connected to: {plex.friendlyName}\n")

    ingest(conn, plex, library_name)
