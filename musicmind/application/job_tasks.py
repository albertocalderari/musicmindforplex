"""Call registered job operations with one configured set of dependencies."""

import logging
import argparse
import importlib
import time
from datetime import datetime, timezone
from functools import cached_property

from musicmind.application.job_catalog import COMMANDS, MODULES, TEST_COMMANDS
from musicmind.models.errors import NotFound


_log = logging.getLogger(__name__)


class Tasks:
    def __init__(self, db, settings, plex_factory, openai_factory):
        self.db = db
        self.settings = settings
        self.plex_factory = plex_factory
        self.openai_factory = openai_factory

    @cached_property
    def plex(self):
        return self.plex_factory(self.settings.PLEX_URL, self.settings.PLEX_TOKEN)

    @cached_property
    def openai(self):
        return self.openai_factory(self.settings.OPENAI_KEY)

    def close(self):
        if "openai" in self.__dict__:
            self.openai.close()

    def run(self, name, args, *, scheduled=False, started=None):
        if name == "plex_scan":
            self._scan()
            return 0
        if name in {"for_you", "for_you_refresh"}:
            from musicmind.application.for_you import build as build_daily

            if scheduled and not self.settings.FOR_YOU_ENABLED:
                _log.info("For You scheduling was disabled before this execution started.")
                return 1
            now = datetime.now(timezone.utc) if started is None else datetime.fromtimestamp(started, timezone.utc)
            force = name == "for_you_refresh"
            daily = build_daily(self.db, self.settings, self.plex, self.openai_factory, context_first=force)
            result = daily.run(now, force=force)
            _log.info(f"For You · {result['day']} · {result['status']}")
            return 0 if result["status"] in {"completed", "listened", "disabled"} else 1
        if name == "plex_history":
            from musicmind.plex.history import run

            account = int(args[1]) if args else self.settings.FOR_YOU_ACCOUNT_ID
            run(self.plex, self.db, self.settings.MUSIC_LIB, account)
            return 0
        if name == "lastfm":
            from musicmind.lastfm.sync import execute_sync

            if not self.settings.LASTFM_SYNC_ENABLED:
                _log.info("Last.fm sync is disabled. Skipping sync.")
                return 0
            if scheduled and not self.settings.LASTFM_HOURLY_ENABLED:
                _log.info("Last.fm scheduling was disabled before this execution started.")
                return 1
            result = execute_sync(self.db, self.settings.LASTFM_KEY, self.settings.LASTFM_USER,
                                  scheduled=scheduled, force_rematch="--rematch" in args)
            return int(result == "busy" or (scheduled and result == "disabled"))
        if name in TEST_COMMANDS:
            name, args = TEST_COMMANDS[name]
        elif name in {"synapse_full", "synapse_count", "synapse_estimate", "synapse_limited"}:
            args = {"synapse_full": [], "synapse_count": ["--count"], "synapse_estimate": ["--estimate"],
                    "synapse_limited": ["--limit", *args]}[name]
            name = "synapse"

        try:
            with self.db.connection() as conn:
                self._execute(conn, name, args)
        except NotFound as exc:
            _log.error("%s", exc)
            return 1
        return 0

    def _execute(self, conn, name, args):
        settings = self.settings
        parser = argparse.ArgumentParser(prog=name)
        if name in {"mbenrich", "aienrich"}:
            parser.add_argument("--test", dest="test_mode", action="store_true")
        if name in {"mbenrich", "aienrich", "fingerprint", "synapse", "varesolve", "recordingmbid"}:
            parser.add_argument("--limit", type=int)
        if name == "recordingmbid":
            parser.add_argument("--dry-run", action="store_true")
        if name == "synapse":
            modes = parser.add_mutually_exclusive_group()
            modes.add_argument("--count", dest="count_mode", action="store_true")
            modes.add_argument("--estimate", dest="estimate_mode", action="store_true")
        if name == "resync":
            from musicmind.application.resync_item import resync

            return resync(conn, self.plex, settings.MUSIC_LIB, *args[:2], run="--run" in args[2:])

        filename = "enrich_compilations.py" if name == "enrich_compilations" else COMMANDS[name]
        command = importlib.import_module(MODULES[filename]).run
        options = vars(parser.parse_args(args))
        if name in {"varesolve", "recordingmbid"} and not settings.ACOUSTID_KEY:
            _log.info("AcoustID key is unset. Skipping lookup.")
            return
        if name in {"tagger", "aienrich", "gaps"}:
            command(conn, self.openai, **options)
        elif name in {"ingest", "synapse"}:
            media = (settings.PATH_MAP,) if name == "synapse" else ()
            command(conn, self.plex, settings.MUSIC_LIB, *media, **options)
        elif name in {"fingerprint", "enrich_compilations"}:
            command(conn, self.plex, settings.PATH_MAP, **options)
        elif name == "varesolve":
            command(conn, self.plex, settings.PATH_MAP, settings.ACOUSTID_KEY, **options)
        elif name == "recordingmbid":
            command(conn, settings.ACOUSTID_KEY, **options)
        elif name == "context":
            command(conn, self.plex, **options)
        else:
            command(conn, **options)

    def _scan(self):
        music = self.plex.library.section(self.settings.MUSIC_LIB)
        music.update()
        for _ in range(360):
            time.sleep(5)
            try:
                music.reload()
            except Exception:
                continue
            if not music.refreshing:
                _log.info("Plex scan complete.")
                return
        _log.info("Plex scan wait exceeded 30 minutes. Continuing while Plex finishes.")
