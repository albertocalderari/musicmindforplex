"""The Reflex pages and stateless HTTP adapters share direct application calls."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import threading

import httpx
from fastapi.testclient import TestClient
from reflex.state import MutableProxy

from musicmind.application.builder import build as build_application
from musicmind.clients.database import Database
from musicmind.clients.database.settings import SETTINGS_TABLE
from musicmind_ui.http_api import build
from musicmind_ui.musicmind_ui import app
from musicmind_ui.state import _call


class ReflexFrontendTests(unittest.IsolatedAsyncioTestCase):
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
