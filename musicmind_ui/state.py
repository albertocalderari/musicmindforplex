"""Reflex state and data loading for MusicMind pages."""

import asyncio
import copy
import os
import logging
from typing import ClassVar

import openai
import reflex as rx
from musicmind.application.settings import SettingsService
from musicmind.application.workflows import Application
from musicmind.models.errors import IntegrationUnavailable, NotFound
from musicmind.models.settings import SettingsError
from musicmind.paths import PROJECT_ROOT
from musicmind_ui import jobs
from musicmind_ui.collection import ranked_rows, combined_timeline_rows
from musicmind_ui.job_definitions import JOB_GROUPS, _job_label
from musicmind_ui.http_api import openai_failure

logger = logging.getLogger(__name__)


async def _call(method, *args, **kwargs):
    # MutableProxy can be nested inside ordinary state-derived dicts.
    return await asyncio.to_thread(method, *copy.deepcopy(args), **copy.deepcopy(kwargs))


def _error_message(exc: Exception) -> str:
    if isinstance(exc, openai.OpenAIError):
        return openai_failure(exc)[1]["error"]
    if isinstance(exc, (ValueError, NotFound, IntegrationUnavailable)):
        return str(exc)
    logger.warning("UI application request failed (%s)", type(exc).__name__)
    return "MusicMind could not complete the request."


def format_bpm(value) -> str:
    return str(round(value)) if value is not None else "—"


def tracks_for_display(tracks: list[dict]) -> list[dict]:
    return [{**track, "rating_key": str(track.get("rating_key") or ""),
             "bpm": round(track["bpm"]) if track.get("bpm") is not None else None}
            for track in tracks]


def _guide() -> str:
    return (PROJECT_ROOT / "USER-MANUAL.md").read_text()


class UIState(rx.State, mixin=True):
    # Background events receive a StateProxy. Access dependencies through self
    # so Reflex forwards the lookup to the underlying state instance.
    application: ClassVar[Application]
    settings_service: ClassVar[SettingsService]
    auth_configured: ClassVar[bool] = False
    job_service: ClassVar[jobs.Jobs]

    @rx.var
    def auth_enabled(self) -> bool:
        return self.auth_configured

    build_version: str = os.environ.get("MUSICMIND_BUILD_VERSION", "development")
    itunes_importing: bool = False
    itunes_result: str = ""
    ratings_syncing: bool = False
    ratings_result: str = ""

    async def sync_musicmind_ratings(self):
        self.ratings_syncing = True
        self.ratings_result = "Syncing ratings with Plex; existing Plex ratings take priority…"
        yield
        try:
            result = await _call(self.application.sync_ratings)
            self.ratings_result = (
                f"Plex ratings: {result['refreshed']} imported from Plex, {result['synced']} filled in Plex, "
                f"{result['unchanged']} already up to date, {result['failed']} failed."
            )
        except Exception as exc:
            self.ratings_result = f"Rating sync failed: {_error_message(exc)}"
        finally:
            self.ratings_syncing = False

    async def import_itunes(self, files: list[rx.UploadFile]):
        from musicmind.application.itunes import MAX_UPLOAD_BYTES

        self.itunes_importing = True
        self.itunes_result = "Importing iTunes library…"
        yield
        try:
            if len(files) != 1:
                raise ValueError("Select one library XML export.")
            if not (files[0].filename or "").lower().endswith(".xml"):
                raise ValueError("Select an XML library export.")
            data = await files[0].read(MAX_UPLOAD_BYTES + 1)
            result = await _call(self.application.import_itunes, data)
            self.itunes_result = (
                f"Imported {result['imported']} tracks; {result['matched']} stored tracks matched to Plex; "
                f"{result['skipped']} skipped. Reimporting does not add duplicate plays."
            )
            yield rx.clear_selected_files("itunes-library")
        except Exception as exc:
            self.itunes_result = f"Import failed: {_error_message(exc)}"
        finally:
            for file in files:
                await file.close()
            self.itunes_importing = False

    lastfm_available: bool = False
    lastfm_sync_available: bool = False

    async def refresh_capabilities(self):
        try:
            settings = await asyncio.to_thread(self.settings_service.view)
        except SettingsError:
            self.lastfm_available = self.lastfm_sync_available = False
            return
        self.lastfm_available = settings.configured["LASTFM_KEY"]
        self.lastfm_sync_available = settings.lastfm_sync

    theme: str = rx.LocalStorage("light", name="musicmind-theme", sync=True)
    filters_open: bool = False
    filter_section: str = "Sound"
    genre_families_open: bool = False
    busy: bool = False
    message: str = ""
    prompt: str = ""
    playlist_name: str = ""
    has_searched: bool = False
    show_all_playlists: bool = False
    tracks: list[dict] = []
    tags: list[str] = []
    playlists: list[dict] = []
    home_stats: dict[str, int] = {"tracks": 0, "artists": 0, "plays": 0, "playlists": 0}
    home_stats_display: dict[str, str] = {"tracks": "0", "artists": "0", "plays": "0", "playlists": "0"}
    plex_machine_id: str = ""
    for_you_last_refreshed: str = ""
    genres: list[dict] = []
    countries: list[dict] = []
    filters: dict[str, str] = {"limit": "30", "max_per_artist": "1", "order": "BPM flow"}
    unplayed: bool = False
    instrumental: bool = False
    buckets: list[str] = []
    based_on_query: str = ""
    suggestions: list[dict] = []
    selected_seed: dict = {}
    on_this_day: str = ""
    resync_artist: str = ""
    resync_album: str = ""
    resync_apply: bool = False
    synapse_limit: str = "10"
    missing: list[dict] = []
    stats: dict = {}
    stats_summary: dict[str, int] = {"total_tracks": 0, "total_artists": 0,
                                     "total_scrobbles": 0, "total_instrumental": 0}
    stats_display: dict[str, str] = {"total_tracks": "0", "total_artists": "0",
                                     "total_scrobbles": "0", "total_instrumental": "0"}
    stats_loading: bool = False
    stats_loaded: bool = False
    stats_error: str = ""
    stats_request: int = 0
    stats_pages: dict[str, int] = {"artist": 0, "genre": 0, "country": 0}
    stats_rankings: dict[str, list[dict]] = {"artist": [], "genre": [], "country": []}
    @rx.var
    def listening_rows(self) -> list[dict]:
        years = self.stats.get("combined_listening_by_year", [])
        granularity = "month" if len(years) < 4 else "year"
        return combined_timeline_rows(self.stats.get(f"combined_listening_by_{granularity}", []), granularity)

    @rx.var
    def listening_total(self) -> str:
        return f"{self.stats.get('total_known_dated_plays', 0):,}"

    era_rows: list[dict] = []
    gender_rows: list[dict] = []

    @rx.var
    def stats_visible(self) -> dict[str, list[dict]]:
        return {kind: rows[self.stats_pages[kind] * 10:(self.stats_pages[kind] + 1) * 10]
                for kind, rows in self.stats_rankings.items()}

    @rx.var
    def stats_ranges(self) -> dict[str, str]:
        return {kind: (f"{self.stats_pages[kind] * 10 + 1}–"
                       f"{min((self.stats_pages[kind] + 1) * 10, len(rows))} of {len(rows)} loaded"
                       if rows else "0 loaded") for kind, rows in self.stats_rankings.items()}

    def stats_turn_page(self, kind: str, direction: int):
        if kind not in self.stats_pages:
            return
        last = max(0, (len(self.stats_rankings[kind]) - 1) // 10)
        self.stats_pages[kind] = max(0, min(last, self.stats_pages[kind] + direction))

    artist_limit: str = "10"
    genre_limit: str = "10"
    country_limit: str = "10"
    top_artists: list[dict] = []
    top_genres: list[dict] = []
    genre_source: str = "tags"
    by_country: list[dict] = []
    by_era: list[dict] = []
    by_gender: list[dict] = []
    listening_by_year: list[dict] = []
    listening_by_month: list[dict] = []
    listening_granularity: str = "year"
    logs: list[dict] = []
    sql: str = "SELECT * FROM tracks LIMIT 20"
    query_columns: list[str] = []
    query_rows: list[list[str]] = []
    gaps: list[dict] = []
    gap_buckets: list[dict] = []
    selected_job_execution_id: str = ""
    resync_preview_execution_id: str = ""
    selected_job: str = "fullsync"
    selected_job_label: str = "Full sync"
    job_log: str = ""
    job_running: bool = False
    job_state: str = "Loading status"
    job_states: dict[str, str] = {}
    job_errors: dict[str, str] = {}
    pending_jobs: list[str] = []
    resync_preview_requested: bool = False
    resync_preview_ready: bool = False
    job_dialog_open: bool = False
    fullsync_phase: str = "Waiting to start"
    fullsync_progress: int = 0
    fullsync_step: int = 0
    running_jobs: list[str] = []
    open_job_groups: list[str] = []
    synapse: dict = {}
    synapse_errors: list[dict] = []
    playlist_key: str = ""
    audit: dict = {}
    audit_tracks: list[dict[str, str]] = []
    loaded_playlist_key: str = ""
    playlist_track_query: str = ""
    playlist_track_matches: list[dict[str, str]] = []
    playlist_showing_suggestions: bool = False
    playlist_additions: list[dict[str, str]] = []
    playlist_removals: list[str] = []
    playlist_bpm_order: str = ""
    playlist_pending: bool = False
    playlist_feedback: str = ""
    playlist_error: str = ""
    guide_text: str = ""

    def set_prompt(self, value: str):
        self.prompt = value

    def set_theme(self, value: str):
        if value in {"light", "parchment", "midnight", "ocean", "forest"}:
            self.theme = value
            return rx.call_script(f"window.applyMusicMindTheme('{value}')")

    def toggle_filters(self):
        self.filters_open = not self.filters_open

    def set_filter_section(self, value: str):
        if value in {"Sound", "Context", "Limits"}:
            self.filter_section = value

    def toggle_genre_families(self):
        self.genre_families_open = not self.genre_families_open

    def set_playlist_name(self, value: str):
        self.playlist_name = value

    def set_based_on_query(self, value: str):
        self.based_on_query = value

    def set_on_this_day(self, value: str):
        self.on_this_day = value

    def set_sql(self, value: str):
        self.sql = value

    def set_playlist_key(self, value: str):
        self.playlist_key = value

    def set_playlist_track_query(self, value: str):
        self.playlist_track_query = value
        self.playlist_track_matches = []
        self.playlist_showing_suggestions = False

    def set_resync_artist(self, value: str):
        self.resync_artist = value
        self.resync_preview_ready = False
        self.resync_preview_requested = False

    def set_resync_album(self, value: str):
        self.resync_album = value
        self.resync_preview_ready = False
        self.resync_preview_requested = False

    def set_resync_apply(self, value: bool):
        self.resync_apply = value

    def set_synapse_limit(self, value: str):
        self.synapse_limit = value

    def set_unplayed(self, value: bool):
        self.unplayed = value

    def set_instrumental(self, value: bool):
        self.instrumental = value

    @rx.var
    def genre_names(self) -> list[str]:
        return [item.get("tag", "") for item in self.genres]

    @rx.var
    def country_names(self) -> list[str]:
        return [item.get("country", "") for item in self.countries]

    PLAYLIST_PREVIEW_LIMIT: ClassVar[int] = 12

    @rx.var
    def visible_playlists(self) -> list[dict]:
        return self.playlists if self.show_all_playlists else self.playlists[:self.PLAYLIST_PREVIEW_LIMIT]

    @rx.var
    def has_more_playlists(self) -> bool:
        return len(self.playlists) > self.PLAYLIST_PREVIEW_LIMIT

    @rx.var
    def for_you_playlist_url(self) -> str:
        return next((item["url"] for item in self.playlists if item["title"] == "For You"), "")

    def toggle_all_playlists(self):
        self.show_all_playlists = not self.show_all_playlists

    def set_filter(self, key: str, value: str):
        self.filters = {**self.filters, key: value}

    def clear_message(self):
        self.message = ""
        if self.theme not in {"light", "parchment", "midnight", "ocean", "forest"}:
            self.theme = "light"

    def toggle_bucket(self, bucket: str, enabled: bool):
        self.buckets = ([*self.buckets, bucket] if enabled else [b for b in self.buckets if b != bucket])

    async def home_load(self):
        self.genre_families_open = False
        self.filters_open = False
        self.show_all_playlists = False
        try:
            genres, countries, playlists, home_stats = await asyncio.gather(
                _call(self.application.genres),
                _call(self.application.countries),
                _call(self.application.playlists),
                _call(self.application.home_stats),
            )
            self.genres = sorted(genres, key=lambda x: x.get("tag", ""))
            self.countries = sorted(countries, key=lambda x: x.get("country", ""))
            self.plex_machine_id = playlists.get("machineId", "")
            self.playlists = [
                {**item, "url": f"https://app.plex.tv/desktop/#!/server/{self.plex_machine_id}/playlist?key=%2Fplaylists%2F{item['key']}"}
                for item in playlists.get("playlists", [])
            ]
            self.home_stats = {**home_stats, "playlists": len(self.playlists)}
            self.home_stats_display = {key: "0" for key in self.home_stats}
            yield
            for step in range(1, 25):
                progress = 1 - (1 - step / 24) ** 3
                self.home_stats_display = {
                    key: f"{round(value * progress):,}"
                    for key, value in self.home_stats.items()
                }
                yield
                await asyncio.sleep(0.025)
        except Exception as exc:
            self.message = _error_message(exc)
        await self.jobs_load()
        yield self.__class__.poll_jobs

    async def preview(self):
        self.busy = True
        self.message = ""
        yield rx.toast("Finding tracks…", id="playlist-result", duration=60000)
        try:
            payload = {**self.filters, "prompt": self.prompt, "buckets": self.buckets,
                       "unplayed": self.unplayed, "instrumental": self.instrumental}
            result = await _call(self.application.preview, payload)
            self.tracks = tracks_for_display(result.get("tracks", []))
            self.has_searched = True
            self.tags = result.get("tags", [])
            self.missing = []
            self.playlist_name = self.prompt or "My Playlist"
            self.message = result.get("warning") or ""
            yield rx.toast(f"{len(self.tracks)} tracks matched", id="playlist-result", duration=4000)
        except Exception as exc:
            self.message = _error_message(exc)
            yield rx.toast.dismiss("playlist-result")
        finally:
            self.busy = False

    async def search_seed(self):
        if len(self.based_on_query.strip()) < 2:
            self.suggestions = []
            return
        try:
            result = await _call(self.application.based_on_search, self.based_on_query)
            self.suggestions = result.get("results", [])
        except Exception as exc:
            self.message = _error_message(exc)

    async def select_seed(self, seed: dict):
        self.selected_seed = seed
        self.based_on_query = seed.get("label", "")
        self.suggestions = []
        self.busy = True
        self.message = ""
        yield rx.toast("Finding tracks…", id="playlist-result", duration=60000)
        try:
            payload = {**seed, "limit": self.filters.get("limit", "30"),
                       "max_per_artist": self.filters.get("max_per_artist", "1"),
                       "order": self.filters.get("order", "BPM flow")}
            result = await _call(self.application.based_on, payload)
            self.tracks = tracks_for_display(result.get("tracks", []))
            self.has_searched = True
            self.tags = [f"Based on: {seed.get('label', '')}"]
            yield rx.toast(f"{len(self.tracks)} similar tracks", id="playlist-result", duration=4000)
            self.playlist_name = f"Based on {seed.get('label', '')}"
        except Exception as exc:
            self.message = _error_message(exc)
            yield rx.toast.dismiss("playlist-result")
        finally:
            self.busy = False

    async def find_on_this_day(self):
        self.busy = True
        self.message = ""
        yield rx.toast("Finding tracks…", id="playlist-result", duration=60000)
        try:
            result = await _call(self.application.onthisday, {
                "date": self.on_this_day, "limit": self.filters.get("limit", "30"),
                "max_per_artist": self.filters.get("max_per_artist", "1"),
                "order": self.filters.get("order", "BPM flow")})
            self.tracks = tracks_for_display(result.get("tracks", []))
            self.has_searched = True
            self.missing = result.get("missing", [])
            self.tags = [result.get("search_term", "")]
            yield rx.toast(f"{len(self.tracks)} tracks matched", id="playlist-result", duration=4000)
            self.playlist_name = f"On this day {self.on_this_day}"
        except Exception as exc:
            self.message = _error_message(exc)
            yield rx.toast.dismiss("playlist-result")
        finally:
            self.busy = False

    async def create_playlist(self):
        self.busy = True
        yield
        try:
            result = await _call(self.application.create, {
                "name": self.playlist_name, "rating_keys": [t["rating_key"] for t in self.tracks],
                "prompt": self.prompt})
            self.message = f"Created {result.get('name')} with {result.get('count')} tracks in Plex"
            if warning := result.get("warning"):
                self.message += f". {warning}"
            async for _ in self.home_load():
                yield
        except Exception as exc:
            self.message = _error_message(exc)
        finally:
            self.busy = False

    async def stats_load(self):
        self.stats_request += 1
        request = self.stats_request
        self.stats_loading = True
        self.stats_error = ""
        yield
        try:
            data = await _call(self.application.stats_data, genre_limit=int(self.genre_limit),
                               artist_limit=int(self.artist_limit), country_limit=int(self.country_limit))
            if request != self.stats_request:
                return
            summary = data["stats"]
            rankings = {
                "artist": ranked_rows(data["top_artists"], "artist", "plays"),
                "genre": ranked_rows(data["top_genres"], "tag", "cnt"),
                "country": ranked_rows(data["by_country"], "country", "cnt"),
            }
            granularity = data.get("listening_granularity", "year")
            self.stats = data
            self.stats_summary = summary
            self.stats_display = {key: "0" for key in summary}
            self.stats_rankings = rankings
            for kind, rows in rankings.items():
                self.stats_pages[kind] = min(self.stats_pages[kind], max(0, (len(rows) - 1) // 10))
            self.genre_source = data.get("genre_source", "tags")
            self.by_era = data["by_era"]
            self.era_rows = ranked_rows(data["by_era"], "era", "cnt")
            self.gender_rows = ranked_rows(data["by_gender"], "gender", "cnt")
            self.listening_granularity = granularity
            self.stats_loaded = True
            self.stats_loading = False
            yield
            for step in range(1, 25):
                if request != self.stats_request:
                    return
                progress = 1 - (1 - step / 24) ** 3
                self.stats_display = {
                    key: f"{round(value * progress):,}"
                    for key, value in summary.items()
                }
                yield
                await asyncio.sleep(0.025)
        except Exception as exc:
            if request == self.stats_request:
                self.stats_error = f"Could not load collection data: {_error_message(exc)}"
        finally:
            if request == self.stats_request:
                self.stats_loading = False
                yield

    async def set_stats_limit(self, kind: str, value: str):
        if kind not in {"artist", "genre", "country"} or value not in {"10", "25", "50", "100"}:
            return
        setattr(self, f"{kind}_limit", value)
        self.stats_pages[kind] = 0
        async for event in self.stats_load():
            yield event

    async def logs_load(self):
        try:
            self.logs = await _call(self.application.query_logs)
        except Exception as exc:
            self.message = _error_message(exc)

    async def run_query(self):
        self.busy = True
        yield
        try:
            result = await _call(self.application.query, {"sql": self.sql})
            self.query_columns = result.get("columns", [])
            self.query_rows = [[str(v) for v in row] for row in result.get("rows", [])]
            self.message = f"{len(self.query_rows)} rows"
        except Exception as exc:
            self.message = _error_message(exc)
        finally:
            self.busy = False

    async def gaps_load(self):
        try:
            self.gaps = await _call(self.application.gaps)
            categories = [("worth_acquiring", "Worth acquiring", "Frequently played artists to add to your collection.", "music"),
                          ("classical", "Classical", "Composers and performers missing from your library.", "piano"),
                          ("ambient_meditation", "Ambient / Meditation", "Atmospheric and meditative listening to revisit.", "waves"),
                          ("unknown", "Unknown", "Artists whose category has not been identified.", "circle-help")]
            self.gap_buckets = [
                {"key": key, "label": label, "description": description,
                 "artists": [dict(row) for row in self.gaps if (row["category"] or "unknown") == key],
                 "count": sum(1 for row in self.gaps if (row["category"] or "unknown") == key)}
                for key, label, description, icon in categories
            ]
        except Exception as exc:
            self.message = _error_message(exc)

    async def job_load(self):
        try:
            execution_id = self.selected_job_execution_id if self.job_dialog_open else ""
            result = await _call(self.job_service.status, self.selected_job, execution_id=execution_id or None)
            if self.job_dialog_open and not self.selected_job_execution_id:
                self.selected_job_execution_id = result["execution_id"] or ""
            self.job_log = result["log"]
            self.job_running = result["running"]
            self.job_state = self._job_result_state(result)
            self.job_states[self.selected_job] = self.job_state
            if self.selected_job == "fullsync":
                self.fullsync_phase = result.get("phase", "Waiting to start")
                self.fullsync_progress = result.get("progress", 0)
                self.fullsync_step = result.get("step", 0)
        except Exception as exc:
            self.job_state = "Status unavailable (last result may be stale)"
            self.message = str(exc)

    @staticmethod
    def _job_result_state(result: dict) -> str:
        state = result.get("status")
        if state == "unavailable":
            return "Status unavailable (last result may be stale)"
        if state == "pending":
            return "Queued"
        if state == "cancelling":
            return "Stopping"
        if state == "interrupted":
            return "Interrupted"
        if result.get("running"):
            return "Running"
        if result.get("stopped"):
            return "Stopped"
        if result.get("exit_code") == 0:
            return "Completed"
        if result.get("exit_code") is not None:
            return "Failed"
        return "No recorded result / interrupted"

    async def jobs_load(self):
        names = ["fullsync"]
        names.extend(name for group, _, entries in JOB_GROUPS for name, _, _ in entries)
        names.extend(["synapse_full", "synapse_limited", "synapse_count", "synapse_estimate", "resync",
                      "for_you", "for_you_refresh"])
        names.extend(jobs.GROUP_COMMANDS)
        names.extend(jobs.TEST_COMMANDS)
        try:
            results = await _call(self.job_service.status_many, names)
        except Exception as exc:
            results = {}
            self.message = str(exc)
        fullsync_result = results.get("fullsync")
        if fullsync_result:
            self.fullsync_phase = fullsync_result.get("phase", "Waiting to start")
            self.fullsync_progress = fullsync_result.get("progress", 0)
            self.fullsync_step = fullsync_result.get("step", 0)
        for name in names:
            result = results.get(name)
            self.job_states[name] = (self._job_result_state(result) if result else
                                     "Status unavailable (last result may be stale)")
        if self.resync_preview_requested and self.resync_preview_execution_id:
            preview = results.get("resync")
            if preview and preview.get("execution_id") == self.resync_preview_execution_id and not preview["running"]:
                self.resync_preview_ready = preview["status"] == "succeeded"
                self.resync_preview_requested = False
        self.running_jobs = [name for name, result in results.items() if result["running"]]
        try:
            self.for_you_last_refreshed = await _call(self.application.for_you_last_refreshed)
            self.synapse = await _call(self.application.synapse_status)
        except Exception as exc:
            self.message = str(exc)
        await self.job_load()

    async def admin_load(self):
        self.job_dialog_open = False
        await self.jobs_load()
        return self.__class__.poll_jobs

    @rx.event(background=True)
    async def poll_jobs(self):
        while True:
            await asyncio.sleep(1.5)
            async with self:
                await self.jobs_load()
                active = bool(self.running_jobs)
            if not active:
                break

    async def watch_job(self):
        # Queue polling as a background task, releasing the event queue so
        # Status, Close, and other controls respond during long jobs.
        yield self.__class__.poll_jobs

    async def select_job(self, name: str):
        self.selected_job = name
        self.selected_job_execution_id = ""
        self.selected_job_label = _job_label(name)
        self.job_dialog_open = True
        yield
        await self.job_load()
        async for _ in self.watch_job():
            yield

    def set_job_dialog_open(self, is_open: bool):
        self.job_dialog_open = is_open

    def toggle_job_group(self, group: str):
        self.open_job_groups = ([name for name in self.open_job_groups if name != group]
                                if group in self.open_job_groups
                                else [*self.open_job_groups, group])

    async def start_job(self, name: str):
        if name in self.pending_jobs:
            return
        self.pending_jobs = [*self.pending_jobs, name]
        self.job_errors[name] = ""
        yield
        try:
            result = await _call(self.job_service.start, name)
            if name in jobs.TEST_COMMANDS:
                self.selected_job = name
                self.selected_job_execution_id = result["execution_id"] or ""
            await self.jobs_load()
            yield self.__class__.poll_jobs
        except Exception as exc:
            self.job_errors[name] = str(exc)
        finally:
            self.pending_jobs = [item for item in self.pending_jobs if item != name]

    async def stop_job(self, name: str):
        if name in self.pending_jobs:
            return
        self.pending_jobs = [*self.pending_jobs, name]
        yield
        try:
            execution_id = self.selected_job_execution_id if self.job_dialog_open and name == self.selected_job else ""
            await _call(self.job_service.stop, name, execution_id=execution_id or None)
            await self.jobs_load()
        except Exception as exc:
            self.job_errors[name] = str(exc)
            self.message = str(exc)
        finally:
            self.pending_jobs = [item for item in self.pending_jobs if item != name]

    async def start_resync(self, apply: bool = False):
        name = "resync"
        if name in self.pending_jobs or name in self.running_jobs:
            return
        artist, album = self.resync_artist.strip(), self.resync_album.strip()
        if not artist or not album:
            self.job_errors[name] = "Enter both an artist and an album."
            return
        if apply and not self.resync_preview_ready:
            self.job_errors[name] = "Preview these inputs before applying changes."
            return
        self.pending_jobs = [*self.pending_jobs, name]
        self.job_errors[name] = ""
        self.resync_preview_ready = False
        self.resync_preview_requested = not apply
        yield
        try:
            result = await _call(self.job_service.start, name, [artist, album] + (["--run"] if apply else []))
            self.resync_preview_execution_id = "" if apply else result["execution_id"]
            await self.jobs_load()
            yield self.__class__.poll_jobs
        except Exception as exc:
            self.resync_preview_requested = False
            self.job_errors[name] = str(exc)
        finally:
            self.pending_jobs = [item for item in self.pending_jobs if item != name]

    async def start_synapse_limited(self):
        self.selected_job = "synapse_limited"
        self.selected_job_execution_id = ""
        self.selected_job_label = _job_label("synapse_limited")
        self.job_dialog_open = True
        yield
        try:
            result = await _call(self.job_service.start, "synapse_limited", [self.synapse_limit])
            self.selected_job_execution_id = result["execution_id"] or ""
            self.message = "Limited Synapse run started"
            await self.job_load()
            async for _ in self.watch_job():
                yield
        except Exception as exc:
            self.message = str(exc)

    async def scan_plex(self):
        try:
            result = await _call(self.application.scan)
            self.message = result.get("message", "Scan requested")
        except Exception as exc:
            self.message = _error_message(exc)

    async def synapse_load(self):
        try:
            self.synapse = await _call(self.application.synapse_status)
        except Exception as exc:
            self.message = _error_message(exc)

    async def synapse_errors_load(self):
        try:
            self.synapse_errors = await _call(self.application.synapse_errors_view)
        except Exception as exc:
            self.message = _error_message(exc)

    async def playlists_load(self):
        try:
            result = await _call(self.application.playlists)
            self.plex_machine_id = result.get("machineId", "")
            self.playlists = [
                {**item, "url": f"https://app.plex.tv/desktop/#!/server/{self.plex_machine_id}/playlist?key=%2Fplaylists%2F{item['key']}"}
                for item in result.get("playlists", [])
            ]
        except Exception as exc:
            self.message = _error_message(exc)

    async def _load_playlist_audit(self, key: int):
        self.audit = {}
        self.audit_tracks = []
        self.loaded_playlist_key = ""
        try:
            self.audit = await _call(self.application.playlist_audit_data, key)
            self.loaded_playlist_key = str(key)
            self.audit_tracks = [
                {"number": str(index), "title": track.get("title") or "Untitled",
                 "artist": track.get("artist") or "Unknown artist",
                 "bpm": format_bpm(track.get("bpm")),
                 "rating_key": str(track.get("rating_key") or ""),
                 "entry_id": str(track["entry_id"]) if track.get("entry_id") is not None else "",
                 "danceability": str(track["danceability"]) if track.get("danceability") is not None else "—",
                 "voice": f'{track["p_voice"]:.0%}' if track.get("p_voice") is not None else "—",
                 "verdict": track.get("vi_verdict") or "Not analyzed"}
                for index, track in enumerate(self.audit.get("tracks", []), 1)
            ]
        except Exception as exc:
            self.playlist_error = self.playlist_error or _error_message(exc)

    async def audit_load(self):
        if self.playlist_has_changes:
            return
        key = str(self.playlist_key).strip()
        self.playlist_feedback = ""
        self.playlist_error = ""
        self.playlist_track_query = ""
        self.playlist_track_matches = []
        self.playlist_showing_suggestions = False
        if not key.isascii() or not key.isdecimal() or len(key) > 19 or not 0 < int(key) <= 2**63 - 1:
            self.playlist_error = "Select a playlist or enter its numeric Plex playlist ID."
            return
        await self._load_playlist_audit(int(key))

    async def select_playlist(self, key: str | int):
        if self.playlist_has_changes:
            return
        self.playlist_key = str(key)
        await self.audit_load()

    async def search_playlist_tracks(self):
        query = self.playlist_track_query.strip()
        self.playlist_error = ""
        self.playlist_feedback = ""
        self.playlist_track_matches = []
        self.playlist_showing_suggestions = False
        if len(query) < 2:
            self.playlist_error = "Enter at least two characters from the track title."
            return
        try:
            results = await _call(self.application.based_on_search, query[:256])
            self.playlist_track_matches = [
                {"key": str(track["rating_key"]), "label": track["label"]}
                for track in results["results"] if track["type"] == "track"
            ]
            if not self.playlist_track_matches:
                self.playlist_feedback = "No matching tracks found."
        except Exception as exc:
            self.playlist_error = _error_message(exc)

    async def suggest_playlist_tracks(self, key: str):
        if not key or key != self.loaded_playlist_key or self.playlist_pending:
            return
        self.playlist_error = ""
        self.playlist_feedback = ""
        self.playlist_track_query = ""
        self.playlist_track_matches = []
        self.playlist_showing_suggestions = True
        try:
            tracks = await _call(self.application.suggest_playlist_tracks, int(key))
            self.playlist_track_matches = [
                {"key": str(track["rating_key"]),
                 "label": f"{track['title']} — {track['artist'] or 'Unknown artist'}"}
                for track in tracks if str(track["rating_key"]) not in self.playlist_rating_keys
            ]
            if not self.playlist_track_matches:
                self.playlist_feedback = "No additional matches found. Try searching by track title."
        except Exception as exc:
            self.playlist_error = _error_message(exc)

    def queue_playlist_edit(self, key: str, action: str, entry: str):
        if self.playlist_pending or key != self.loaded_playlist_key or not self.audit.get("editable"):
            return
        self.playlist_error = ""
        self.playlist_feedback = ""
        if action == "add" and entry not in self.playlist_rating_keys:
            self.playlist_additions = [
                *self.playlist_additions, *[match for match in self.playlist_track_matches if match["key"] == entry]
            ]
        elif action == "undo_add":
            self.playlist_additions = [match for match in self.playlist_additions if match["key"] != entry]
        elif action == "remove" and entry not in self.playlist_removals:
            if any(track["entry_id"] == entry and entry for track in self.audit_tracks):
                self.playlist_removals = [*self.playlist_removals, entry]
        elif action == "undo_remove":
            self.playlist_removals = [removed for removed in self.playlist_removals if removed != entry]
        elif action in ("ascending", "descending"):
            self.playlist_bpm_order = "" if self.playlist_bpm_order == action else action

    def _clear_playlist_changes(self):
        self.playlist_additions = []
        self.playlist_removals = []
        self.playlist_bpm_order = ""

    async def discard_playlist_changes(self):
        if self.playlist_pending or not self.playlist_has_changes:
            return
        self._clear_playlist_changes()
        self.playlist_feedback = ""
        self.playlist_error = ""
        await self._load_playlist_audit(int(self.loaded_playlist_key))

    async def save_playlist_changes(self, key: str):
        if (self.playlist_pending or key != self.loaded_playlist_key or not self.audit.get("editable")
                or not self.playlist_has_changes):
            return
        self.playlist_pending = True
        self.playlist_error = ""
        self.playlist_feedback = ""
        yield
        try:
            for match in self.playlist_additions:
                await _call(self.application.add_playlist_track, int(key), int(match["key"]))
            for entry in self.playlist_removals:
                await _call(self.application.remove_playlist_track, int(key), int(entry))
            if self.playlist_bpm_order:
                await _call(self.application.reorder_playlist_by_bpm, int(key),
                            descending=self.playlist_bpm_order == "descending")
        except Exception as exc:
            self.playlist_error = f"{_error_message(exc)} Some changes may have reached Plex. Retry to finish saving."
        else:
            self._clear_playlist_changes()
            self.playlist_feedback = "Playlist saved to Plex."
            await self._load_playlist_audit(int(key))
        finally:
            self.playlist_pending = False

    @rx.var
    def playlist_has_changes(self) -> bool:
        return bool(self.playlist_additions or self.playlist_removals or self.playlist_bpm_order)

    @rx.var
    def playlist_rating_keys(self) -> list[str]:
        return [str(track["rating_key"]) for track in self.audit.get("tracks", [])] + self.playlist_added_keys

    @rx.var
    def playlist_added_keys(self) -> list[str]:
        return [match["key"] for match in self.playlist_additions]

    async def guide_load(self):
        self.guide_text = await asyncio.to_thread(_guide)

    async def run_assertion(self, key: str):
        try:
            self.audit = await _call(self.application.run_assertion, key)
        except Exception as exc:
            self.message = _error_message(exc)




def build(application: Application, settings: SettingsService, job_service: jobs.Jobs,
          *, auth_enabled: bool) -> type[UIState]:
    class BoundUI(UIState, rx.State):
        pass

    BoundUI.application = application
    BoundUI.settings_service = settings
    BoundUI.job_service = job_service
    BoundUI.auth_configured = auth_enabled
    return BoundUI
