#!/usr/bin/env python3
"""
MusicMind for Plex - Targeted Resync
Re-pulls one artist/album's metadata from Plex into SQLite without a
full incremental or full-library ingest. For fixing a single corrected
album/track without waiting on the next scheduled sync.

Usage:
    python3.12 -m musicmind.resync_item --artist "Some Artist" --album "Some Album" --test
    python3.12 -m musicmind.resync_item --artist "Some Artist" --album "Some Album" --run
"""

import logging

from plexapi.exceptions import NotFound as PlexNotFound

from musicmind.models.errors import NotFound


_log = logging.getLogger(__name__)


def resync(conn, server, library_name, artist_name, album_name, run=False):
    music = server.library.section(library_name)

    matches = music.search(artist_name, libtype="artist")
    if not matches:
        raise NotFound("No artist matched in Plex. Check the artist name and try again.")

    artist = matches[0]
    if len(matches) > 1:
        _log.info(f"Multiple artists matched '{artist_name}', using: {artist.title}")

    try:
        album = artist.album(album_name)
    except PlexNotFound:
        raise NotFound("No album matched for that artist in Plex. Check the album name and try again.") from None

    genre = None
    if artist.genres:
        genre = artist.genres[0].tag

    tracks = album.tracks()
    if not tracks:
        raise NotFound("The matched Plex album has no tracks to refresh.")
    _log.info(f"Found {len(tracks)} track(s) in '{artist.title} — {album.title}'")

    rows = []
    for track in tracks:
        last_played = track.lastViewedAt.isoformat() if track.lastViewedAt else None
        added_at = track.addedAt.isoformat() if track.addedAt else None
        updated_at = track.updatedAt.isoformat() if track.updatedAt else None

        row = (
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
            updated_at,
        )
        rows.append(row)
        _log.info(
            f"  [{track.ratingKey}] {track.title!r}  artist={artist.title!r}  album={album.title!r}  year={album.year}"
        )

    if not run:
        _log.info("\n--test mode: no changes written. Re-run with --run to apply.")
        return

    conn.executemany(
        """
        INSERT OR REPLACE INTO tracks
            (rating_key, title, artist, album, genre, year,
             duration_ms, play_count, last_played, user_rating,
             added_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    _log.info(f"\nUpdated {len(rows)} row(s)")
