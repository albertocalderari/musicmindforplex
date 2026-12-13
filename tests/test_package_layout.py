"""Checks for the application package and supported worker module paths."""

import importlib.util
import unittest

from musicmind.application.job_catalog import MODULES
from musicmind.paths import FPCALC, PROJECT_ROOT


class PackageLayoutTests(unittest.TestCase):
    def test_registered_commands_are_importable_modules(self):
        for name, module in MODULES.items():
            with self.subTest(command=name):
                self.assertIsNotNone(importlib.util.find_spec(module))

    def test_application_and_http_entry_points_are_importable(self):
        for name in ("musicmind.application.builder", "musicmind_ui.http_api"):
            self.assertIsNotNone(importlib.util.find_spec(name))
        self.assertFalse((PROJECT_ROOT / "web" / "app.py").exists())

    def test_shared_assets_resolve_from_repository_root(self):
        self.assertEqual(PROJECT_ROOT / "bin" / "fpcalc", FPCALC)
        self.assertTrue(FPCALC.is_file())
        self.assertTrue((PROJECT_ROOT / "config.example.py").is_file())


if __name__ == "__main__":
    unittest.main()
