"""The Reflex pages and stateless HTTP adapters share direct application calls."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock
import threading

import httpx
from fastapi.testclient import TestClient
from reflex.istate.manager.memory import StateManagerMemory
from reflex.istate.manager.token import BaseStateToken
from reflex.istate.proxy import StateProxy
from reflex.state import MutableProxy
from reflex_base.event.context import EventContext
from reflex_base.registry import RegistrationContext

from musicmind.application.builder import build as build_application
from musicmind.application.job_catalog import schedule_windows
from musicmind.clients.database import Database
from musicmind.clients.database.settings import SETTINGS_TABLE
from musicmind.main import build as build_runtime
from musicmind.models.settings import BootstrapConfig
from musicmind_ui.http_api import build
from musicmind_ui.musicmind_ui import app, build as build_reflex
from musicmind_ui.state import _call, build as build_ui


class ReflexFrontendTests(unittest.IsolatedAsyncioTestCase):
    async def test_playlist_audit_accepts_numeric_plex_playlist_ids(self):
        application = Mock()
        application.playlist_audit_data.return_value = {"title": "For You", "tracks": []}
        with RegistrationContext():
            ui = build_ui(application, Mock(), Mock(), auth_enabled=False)
            state = ui(_reflex_internal_init=True)
            await state.select_playlist(42)
            self.assertEqual(state.playlist_key, "42")
            self.assertEqual(state.audit["title"], "For You")
        application.playlist_audit_data.assert_called_once_with(42)

    async def test_playlist_changes_are_staged_until_saved(self):
        application = Mock()
        application.playlist_audit_data.return_value = {
            "title": "Road", "editable": True,
            "tracks": [{"entry_id": 3, "rating_key": "5", "title": "First"}],
        }
        application.based_on_search.return_value = {
            "results": [{"type": "track", "rating_key": "7", "label": "Second"}],
        }
        with RegistrationContext():
            ui = build_ui(application, Mock(), Mock(), auth_enabled=False)
            state = ui(_reflex_internal_init=True)
            await state.select_playlist(42)
            state.set_playlist_track_query("Second")
            await state.search_playlist_tracks()
            state.queue_playlist_edit("42", "add", "7")
            state.queue_playlist_edit("42", "remove", "3")
            state.queue_playlist_edit("42", "descending", "")
            self.assertTrue(state.playlist_has_changes)
            application.add_playlist_track.assert_not_called()
            application.remove_playlist_track.assert_not_called()
            application.reorder_playlist_by_bpm.assert_not_called()

            async for _ in state.save_playlist_changes("42"):
                pass

            self.assertFalse(state.playlist_has_changes)
            self.assertEqual(state.playlist_feedback, "Playlist saved to Plex.")
        application.add_playlist_track.assert_called_once_with(42, 7)
        application.remove_playlist_track.assert_called_once_with(42, 3)
        application.reorder_playlist_by_bpm.assert_called_once_with(42, descending=True)

    async def test_direct_call_copies_nested_reflex_inputs(self):
        execute = Mock(return_value={})
        proxy = MutableProxy(["Jazz"], object(), "buckets")
        payload = {"filters": {"buckets": proxy}}
        self.assertEqual(await _call(execute, payload), {})
        received = execute.call_args.args[0]["filters"]["buckets"]
        self.assertIs(type(received), list)
        self.assertEqual(received, ["Jazz"])

    async def test_all_page_routes_are_registered(self):
        expected = {"/", "/stats", "/admin", "/logs", "/db", "/gaps",
                    "/playlist-audit", "/tests", "/guide", "/settings"}
        routes = {"/" if route == "index" else "/" + route for route in app._unevaluated_pages}
        self.assertTrue(expected.issubset(routes))
        self.assertFalse({"/update", "/synapse"} & routes)

    async def test_settings_page_reads_saved_values_from_its_own_application(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)

            def installation(name):
                bootstrap = BootstrapConfig(
                    str(root / f"{name}.db"), root, root / f"{name}.key", generate_key=True
                )
                runtime = build_runtime(bootstrap)
                runtime.initialize_database()
                context = RegistrationContext()
                with context:
                    frontend = build_reflex(runtime)
                return runtime, context, frontend

            first, first_context, first_frontend = installation("first")
            second, second_context, second_frontend = installation("second")
            first.settings.update(0, {
                "MUSIC_LIB": "First Library",
                "PLEX_URL": "http://plex.invalid",
            }, {"PLEX_TOKEN": "fixture-plex-token"})
            second.settings.update(0, {"MUSIC_LIB": "Second Library"}, {})

            async def load(frontend):
                ui_load, settings_load = frontend.get_load_events("/settings")
                root_state = ui_load.state.get_root_state()(_reflex_internal_init=True)
                state = await root_state.get_state(settings_load.state)
                async for _ in settings_load.fn(state):
                    pass
                assert state.ready
                return state

            with first_context:
                state = await load(first_frontend)
                assert state.draft["MUSIC_LIB"] == "First Library"
                assert state.ui_state.application is first.application
                assert state.ui_state.job_service is first.jobs
                assert state.toggles["FOR_YOU_ENABLED"]
                assert "for_you" in schedule_windows(first.settings.runtime(), 7200)
                state.edit_toggle("FOR_YOU_ENABLED", False)
                state.edit_toggle("LASTFM_SYNC_ENABLED", False)
                state.add_path()
                async for _ in state.save({
                    "MUSIC_LIB": "Updated Library",
                    "FOR_YOU_TIME": "06:30",
                    "LASTFM_USER": "listener",
                    "LASTFM_KEY": "fixture-key-must-stay-server-side",
                    "path-prefix-0": "/plex/music",
                    "path-destination-0": "/mnt/music",
                }):
                    pass
                assert first.settings.view().values["MUSIC_LIB"] == "Updated Library"
                assert state.revision == 2 and state.ready
                reloaded = await load(first_frontend)
                assert reloaded.revision == 2
                assert reloaded.draft["MUSIC_LIB"] == "Updated Library"
                assert reloaded.draft["FOR_YOU_TIME"] == "06:30"
                assert not reloaded.toggles["LASTFM_SYNC_ENABLED"]
                assert reloaded.toggles["LASTFM_HOURLY_ENABLED"]
                assert not reloaded.toggles["FOR_YOU_ENABLED"]
                windows = schedule_windows(first.settings.runtime(), 7200)
                assert "for_you" not in windows
                assert "plex_history" in windows
                assert not first.settings.view().lastfm_sync
                assert reloaded.paths == [{"prefix": "/plex/music", "destination": "/mnt/music"}]
                assert reloaded.configured["LASTFM_KEY"]
                assert "fixture-key-must-stay-server-side" not in repr(reloaded.dict())

            with second_context:
                state = await load(second_frontend)
                assert state.draft["MUSIC_LIB"] == "Second Library"
                assert state.ui_state.application is second.application
                assert state.ui_state.job_service is second.jobs
                assert not state.configured["LASTFM_KEY"]

    async def test_background_job_poll_resolves_dependencies_through_state_proxy(self):
        result = {
            "execution_id": "run-1", "running": False, "status": "succeeded",
            "exit_code": 0, "log": "Full sync complete",
        }
        job_service = Mock()
        job_service.status_many.return_value = {"fullsync": result}
        job_service.status.return_value = result
        application = Mock()
        application.synapse_status.return_value = {"running": False}
        with RegistrationContext():
            ui = build_ui(application, Mock(), job_service, auth_enabled=False)
            manager = StateManagerMemory()
            token = BaseStateToken(ident="job-poll", cls=ui)
            context = EventContext(token=token.ident, state_manager=manager, enqueue_impl=AsyncMock())
            try:
                with context:
                    root = await manager.get_state(token)
                    proxy = StateProxy(await root.get_state(ui))
                    await ui.poll_jobs.fn(proxy)
                    assert proxy.job_state == "Completed"
                    assert proxy.job_log == result["log"]
                    assert not proxy.message
            finally:
                await manager.close()

        job_service.status_many.assert_called_once()
        job_service.status.assert_called_once_with("fullsync", execution_id=None)
        application.synapse_status.assert_called_once_with()

    async def test_slow_application_call_does_not_block_another_request(self):
        started, release = threading.Event(), threading.Event()

        def genres():
            started.set()
            assert release.wait(3)
            return []

        api = build(SimpleNamespace(genres=genres, countries=lambda: []))
        transport = httpx.ASGITransport(app=api)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            slow = asyncio.create_task(client.get("/api/v1/genres"))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                quick = await asyncio.wait_for(client.get("/api/v1/countries"), timeout=1)
                self.assertEqual(quick.status_code, 200)
            finally:
                release.set()
                self.assertEqual((await slow).status_code, 200)

    def test_preview_takes_inputs_from_each_request(self):
        api = build(SimpleNamespace(preview=lambda data: {"prompt": data.get("prompt")}))
        with TestClient(api) as first, TestClient(api) as second:
            self.assertEqual(first.post("/api/v1/playlist-previews", json={"prompt": "Jazz"}).json(), {"prompt": "Jazz"})
            self.assertEqual(second.post("/api/v1/playlist-previews", json={}).json(), {"prompt": None})

    def test_query_console_cannot_access_private_settings_or_job_rows(self):
        private_tables = (SETTINGS_TABLE, "job_claims", "job_events", "job_runs")
        with TemporaryDirectory() as directory:
            db = Database(Path(directory) / "catalog.db")
            with db.connection() as conn:
                conn.execute("CREATE TABLE tracks (title TEXT)")
                conn.execute("INSERT INTO tracks VALUES ('Track title')")
                for table in private_tables:
                    conn.execute(f"CREATE TABLE {table} (payload TEXT)")
                    conn.execute(f"INSERT INTO {table} VALUES ('private data')")
            api = build(build_application(db, Mock(), Mock(), Mock(), Mock()))
            with TestClient(api) as client:
                allowed = client.post("/api/v1/library/queries", json={"sql": "SELECT title FROM tracks"})
                self.assertEqual(allowed.json()["rows"], [["Track title"]])
                for table in private_tables:
                    denied = client.post("/api/v1/library/queries", json={"sql": f"SELECT payload FROM {table}"})
                    self.assertEqual(denied.status_code, 400)
                    self.assertNotIn("private data", denied.text)

    def test_csv_uses_native_download_headers(self):
        api = build(SimpleNamespace(export_csv=lambda: [("1", "Clair de Lune", "Fauré")]))
        with TestClient(api) as client:
            response = client.get("/api/v1/library/exports/tracks")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["content-type"])
        self.assertEqual(response.headers["content-disposition"],
                         "attachment; filename=musicmind_library_export.csv")
        self.assertIn("rating_key,title,artist", response.text)
        self.assertIn("1,Clair de Lune,Fauré", response.text)


if __name__ == "__main__":
    unittest.main()
