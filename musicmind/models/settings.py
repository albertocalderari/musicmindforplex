"""Configuration values shared across the application interfaces."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


DEFAULT_OPENAI_MODEL = "gpt-6-luna"


def normalize_openai_model(model: str) -> str:
    if model in {"gpt-4o-mini", "gpt6-luna"}:
        return DEFAULT_OPENAI_MODEL
    return model


PUBLIC_DEFAULTS = {
    "PLEX_URL": "",
    "MUSIC_LIB": "Music",
    "LASTFM_USER": "",
    "LASTFM_SYNC_ENABLED": True,
    "LASTFM_HOURLY_ENABLED": True,
    "FOR_YOU_ENABLED": True,
    "FOR_YOU_TIMEZONE": "Europe/London",
    "FOR_YOU_TIME": "00:00",
    "FOR_YOU_ACCOUNT_ID": 1,
    "FOR_YOU_MODEL": DEFAULT_OPENAI_MODEL,
    "PATH_MAP": {},
}
SECRET_FIELDS = ("PLEX_TOKEN", "OPENAI_KEY", "LASTFM_KEY", "ACOUSTID_KEY", "PLEX_ACCOUNT_TOKEN")


@dataclass(frozen=True)
class BootstrapConfig:
    db_path: str
    base_dir: Path
    key_file: Path = field(repr=False)
    generate_key: bool
    is_master: bool = False


@dataclass(frozen=True)
class RuntimeSettings:
    DB_PATH: str
    BASE_DIR: str
    IS_MASTER: bool
    PLEX_URL: str
    MUSIC_LIB: str
    LASTFM_USER: str
    LASTFM_SYNC_ENABLED: bool
    LASTFM_HOURLY_ENABLED: bool
    FOR_YOU_ENABLED: bool
    FOR_YOU_TIMEZONE: str
    FOR_YOU_TIME: str
    FOR_YOU_ACCOUNT_ID: int
    FOR_YOU_MODEL: str
    PATH_MAP: Mapping[str, str]
    PLEX_TOKEN: str = field(repr=False)
    OPENAI_KEY: str = field(repr=False)
    LASTFM_KEY: str = field(repr=False)
    ACOUSTID_KEY: str = field(repr=False)
    PLEX_ACCOUNT_TOKEN: str = field(default="", repr=False)


@dataclass(frozen=True)
class SettingsView:
    revision: int
    values: dict
    configured: dict[str, bool]

    @property
    def lastfm_sync(self):
        return (self.values["LASTFM_SYNC_ENABLED"] and self.configured["LASTFM_KEY"]
                and bool(self.values["LASTFM_USER"]))


class SettingsError(ValueError):
    """A settings error safe for user-facing adapters."""


class SettingsValidationError(SettingsError):
    def __init__(self, errors):
        super().__init__("Check the highlighted settings.")
        self.errors = errors


class SettingsConflict(SettingsError):
    def __init__(self):
        super().__init__("Saved settings changed. Reload them before saving again.")
