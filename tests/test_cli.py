"""Regression tests for the installed CLI."""

import contextlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from musicmind_cli import cli


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def test_db_init_creates_schema_without_importing_plex(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "musicmind.db"

            old_path = list(sys.path)
            try:
                with patch.dict(os.environ, {"MUSICMIND_DB_PATH": str(database)}), patch.dict(sys.modules, {"plexapi": None}):
                    with self.assertLogs("musicmind.db.schema", level="INFO") as logs:
                        cli.main(["db", "init"])
                        cli.main(["db", "init"])
            finally:
                sys.path[:] = old_path

            self.assertTrue(database.is_file())
            self.assertIn("Database ready", " ".join(logs.output))
            with contextlib.closing(sqlite3.connect(database)) as conn:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            self.assertTrue(
                {"tracks", "track_tags", "artist_meta", "track_audio_features", "query_log"}
                <= tables
            )

    def test_installed_paths_use_the_bootstrap_base_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_root = Path(temp_dir)
            env = os.environ.copy()
            env["MUSICMIND_BASE_DIR"] = str(config_root)
            env["PYTHONPATH"] = str(PROJECT_ROOT)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from musicmind.paths import PROJECT_ROOT, FPCALC, MODELS_DIR; "
                    "assert PROJECT_ROOT == __import__('pathlib').Path.cwd(); "
                    "assert FPCALC == PROJECT_ROOT / 'bin' / 'fpcalc'; "
                    "assert MODELS_DIR == PROJECT_ROOT / 'models'",
                ],
                cwd=config_root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)



if __name__ == "__main__":
    unittest.main()
