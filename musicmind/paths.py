"""Paths for the installed assets and tools."""

from os import environ
from pathlib import Path


PROJECT_ROOT = Path(
    environ.get("MUSICMIND_BASE_DIR") or Path(__file__).resolve().parent.parent
).expanduser().resolve()
FPCALC = PROJECT_ROOT / "bin" / "fpcalc"
MODELS_DIR = PROJECT_ROOT / "models"
