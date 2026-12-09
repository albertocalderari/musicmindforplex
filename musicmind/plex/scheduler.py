"""Refresh retained Plex music history while the web server is running."""

from contextlib import asynccontextmanager
import logging
import threading
import time

from musicmind.plex.history import sync_history


log = logging.getLogger(__name__)


def hourly_loop(stop):
    import config
    from plexapi.server import PlexServer

    from musicmind.for_you import settings_from_config

    settings = settings_from_config()
    while not stop.is_set():
        try:
            plex = PlexServer(config.PLEX_URL, config.PLEX_TOKEN, timeout=30)
            result = sync_history(plex, settings.db_path, config.MUSIC_LIB, settings.account_id)
            log.info("Hourly Plex history refresh imported %s new plays.", result["added"])
        except Exception as exc:
            # Plex request errors can contain authentication details.
            log.warning("Hourly Plex history refresh failed (%s).", type(exc).__name__)
        stop.wait(3600 - time.time() % 3600)


def start_hourly_history_scheduler():
    import config

    stop = threading.Event()
    if config.PLEX_URL and config.PLEX_TOKEN:
        threading.Thread(target=hourly_loop, args=(stop,), name="plex-history-hourly", daemon=True).start()
    return stop


@asynccontextmanager
async def plex_history_lifespan():
    stop = start_hourly_history_scheduler()
    try:
        yield
    finally:
        stop.set()
