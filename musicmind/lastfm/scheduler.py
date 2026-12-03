"""Hourly Last.fm updates inside the MusicMind server process."""

from contextlib import asynccontextmanager
import logging
import os
import threading
import time


log = logging.getLogger(__name__)


def hourly_loop(stop):
    from musicmind.lastfm.sync import run_sync

    while not stop.is_set():
        try:
            status = run_sync(scheduled=True)
            if status == "disabled":
                return
            delay = 3600 - time.time() % 3600 if status == "completed" else 300
        except Exception as exc:
            log.error("Hourly Last.fm sync failed (%s); retrying in five minutes.", type(exc).__name__)
            delay = 300
        stop.wait(delay)


def start_hourly_scheduler():
    import config

    stop = threading.Event()
    enabled = os.environ.get("LASTFM_HOURLY_ENABLED", getattr(config, "LASTFM_HOURLY_ENABLED", True))
    if str(enabled).lower() not in {"0", "false", "no", "off"} and config.LASTFM_KEY and config.LASTFM_USER:
        threading.Thread(target=hourly_loop, args=(stop,), name="lastfm-hourly", daemon=True).start()
        log.info("Hourly Last.fm sync enabled; runs at startup and on the hour.")
    return stop


@asynccontextmanager
async def lastfm_lifespan():
    stop = start_hourly_scheduler()
    try:
        yield
    finally:
        stop.set()
