"""Daily playlist policy shared by scheduled jobs and the CLI."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from zoneinfo import ZoneInfo

from plexapi.server import PlexServer

from musicmind.application import for_you
from musicmind.clients.database import Database, daily
from musicmind.models.daily import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DailyPlaylist:
    db: Database
    store: daily.DailyStore
    settings: Settings
    plex: PlexServer
    sync_history: Callable
    fetch_context: Callable
    recommend: Callable
    publish: Callable

    def current(self):
        matches = [p for p in self.plex.playlists() if p.title == "For You"]
        if not matches:
            return None, []
        if len(matches) != 1 or matches[0].smart or matches[0].playlistType != "audio":
            raise ValueError("Expected one regular For You music playlist.")
        return matches[0], [str(track.ratingKey) for track in matches[0].items()]

    def refresh_due(self, playlist, order):
        if not order:
            return True
        keys = set(order)
        since = self.store.publication(keys) or playlist.updatedAt or playlist.addedAt
        if not isinstance(since, datetime):
            raise ValueError("The current For You mix has no publication timestamp.")
        cutoff = int(since.timestamp())
        history = self.plex.history(
            accountID=self.settings.account_id,
            librarySectionID=self.plex.library.section(self.settings.library).key,
            mindate=datetime.fromtimestamp(cutoff - 1, timezone.utc))
        played = {
            str(item.ratingKey) for item in history
            if item.type == "track" and str(item.ratingKey) in keys
            and isinstance(item.viewedAt, datetime) and int(item.viewedAt.timestamp()) >= cutoff
        }
        return len(played) * 5 > len(keys)

    def choose(self, now, day, dry_run):
        if not dry_run:
            try:
                self.sync_history(self.plex, self.db, self.settings.library, self.settings.account_id)
            except Exception as exc:
                log.warning("For You history refresh unavailable (%s). Using imported history.", type(exc).__name__)
        with self.db.connection() as conn:
            pool, profile = for_you.candidates(conn, now, self.settings.account_id, self.plex.machineIdentifier)
        context = self.fetch_context(now)
        tracks, fallback, errors = self.recommend(pool, profile, context)
        with self.db.connection() as conn:
            tracks = for_you.vary_opening_artists(conn, day, tracks)
        return {"day": day, "timezone": self.settings.timezone, "tracks": tracks,
                "context": context, "fallback": fallback, "selection_errors": errors}

    def run(self, now: datetime, *, dry_run=False, force=False):
        now = now.astimezone(ZoneInfo(self.settings.timezone))
        day = now.date().isoformat()
        with for_you.daily_lock(self.db.path) as acquired:
            if not acquired:
                return {"status": "busy", "day": day}
            if force:
                self.current()  # Validate the existing Plex playlist before choosing tracks.
                payload = self.choose(now, day, dry_run)
                if dry_run:
                    return {"status": "preview", **payload}
                self.publish(self.plex, payload, self.settings.library)
                self.store.replace_completed(day, payload, datetime.now(timezone.utc))
                log.info("For You force refreshed for %s (%s songs).", day, for_you.TRACK_COUNT)
                return {"status": "completed", **payload}
            status, payload = self.store.load(day)
            if len(payload.get("tracks", [])) != for_you.TRACK_COUNT:
                payload = {}
            playlist, order = self.current()
            if payload and status == "completed" and order == [str(t["rating_key"]) for t in payload["tracks"]]:
                return {"status": "completed", **payload}
            if not payload:
                if not self.refresh_due(playlist, order):
                    log.info("For You kept for %s because at most 20%% of the mix was played.", day)
                    return {"status": "kept", "day": day}
                payload = self.choose(now, day, dry_run)
                # The current mix may have changed during selection.
                if not dry_run and not self.refresh_due(*self.current()):
                    log.info("For You kept for %s after the mix changed during selection.", day)
                    return {"status": "kept", "day": day}
            if dry_run:
                return {"status": "preview", **payload}
            self.store.pending(day, payload)
            self.publish(self.plex, payload, self.settings.library)
            self.store.complete(day, datetime.now(timezone.utc))
            log.info("For You refreshed for %s (%s songs).", day, for_you.TRACK_COUNT)
            return {"status": "completed", **payload}


def build(db: Database, settings: Settings, plex: PlexServer, sync_history: Callable,
          fetch_context: Callable, recommend: Callable, publish: Callable) -> DailyPlaylist:
    return DailyPlaylist(db, daily.DailyStore(db), settings, plex, sync_history, fetch_context, recommend, publish)
