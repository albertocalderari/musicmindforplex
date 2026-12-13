#!/usr/bin/env python3
"""
MusicMind for Plex - Connection Test v2
Walks artist -> album -> tracks to get fully loaded metadata.
"""

import logging
from plexapi.server import PlexServer

from musicmind.clients.database import Database
from musicmind.clients.integrations import PlexClient
from musicmind.config import build as build_settings, guard_legacy_database, load_bootstrap


_log = logging.getLogger(__name__)


def main():
    _log.info("Connecting to Plex...")
    bootstrap = load_bootstrap()
    guard_legacy_database(bootstrap)
    database = Database(bootstrap.db_path)
    settings = build_settings(database, bootstrap).runtime_for_existing_database()
    plex = PlexClient(lambda: settings, PlexServer).server(settings)
    _log.info(f"Connected to: {plex.friendlyName}\n")

    music = plex.library.section(settings.MUSIC_LIB)

    _log.info("Fetching artists...")
    artists = music.searchArtists(limit=3)
    _log.info(f"Found {len(artists)} artists (showing first 3)\n")

    count = 0
    for artist in artists:
        for album in artist.albums():
            for track in album.tracks():
                genres = (
                    ", ".join([g.tag for g in artist.genres])
                    if artist.genres
                    else "none"
                )
                _log.info(f"{count + 1}. {track.title}")
                _log.info(f"   Artist : {artist.title}")
                _log.info(f"   Album  : {album.title}")
                _log.info(f"   Genre  : {genres}")
                _log.info(f"   Rating : {track.userRating}")
                _log.info(f"   Plays  : {track.viewCount}")
                _log.info("")
                count += 1
                if count >= 50:
                    break
            if count >= 50:
                break
        if count >= 50:
            break


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    main()
