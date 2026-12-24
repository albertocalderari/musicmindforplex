"""Load bootstrap configuration and assemble the database settings service."""

import json
import logging
import os
from pathlib import Path
import re
import runpy
from urllib.parse import urlsplit

from musicmind.application.settings import SettingsService
from musicmind.clients.database import Database
from musicmind.clients.database.settings import SettingsRepository
from musicmind.clients.settings_key import SettingsKey
from musicmind.models.auth import PlexAuthConfig
from musicmind.models.settings import (
    BootstrapConfig,
    PUBLIC_DEFAULTS,
    SECRET_FIELDS,
    SettingsError,
    SettingsValidationError,
)


_log = logging.getLogger(__name__)


SCHEDULER_FIELDS = tuple(
    name for name in PUBLIC_DEFAULTS if name.startswith("FOR_YOU_")
) + ("LASTFM_HOURLY_ENABLED",)


def load_bootstrap(*, legacy_file: Path | None = None) -> BootstrapConfig:
    cwd = Path.cwd()
    base_dir = Path(os.environ.get("MUSICMIND_BASE_DIR") or cwd).expanduser().resolve()
    db_path = Path(
        os.environ.get("MUSICMIND_DB_PATH")
        or os.environ.get("MUSICMIND_DEFAULT_DB_PATH")
        or base_dir / "musicmind.db"
    ).expanduser().resolve()
    _check_legacy_paths(legacy_file or cwd / "config.py", base_dir, db_path)
    key_file = os.environ.get("MUSICMIND_SETTINGS_KEY_FILE")
    key_path = Path(key_file or f"{db_path}.settings.key").expanduser().resolve()
    is_master = os.environ.get("MUSICMIND_IS_MASTER", "").lower() in {"1", "true", "yes", "on"}
    return BootstrapConfig(str(db_path), base_dir, key_path, generate_key=not key_file, is_master=is_master)


def _read_legacy_file(legacy_file):
    try:
        return runpy.run_path(str(legacy_file))
    except (Exception, SystemExit):
        raise SettingsError("The legacy configuration could not be loaded.") from None


def _check_legacy_paths(legacy_file, base_dir, db_path):
    paths = {
        name: (variable, resolved)
        for name, variable, resolved in (
            ("BASE_DIR", "MUSICMIND_BASE_DIR", base_dir),
            ("DB_PATH", "MUSICMIND_DB_PATH", db_path),
        )
        if not os.environ.get(variable)
    }
    if not paths or not legacy_file.is_file():
        return
    source = _read_legacy_file(legacy_file)
    overrides = []
    for name, (variable, resolved) in paths.items():
        if name not in source:
            continue
        try:
            matches = Path(source[name]).expanduser().resolve() == resolved
        except (OSError, TypeError, ValueError):
            matches = False
        if not matches:
            overrides.append(variable)
    if overrides:
        raise SettingsError(
            f"Legacy installation paths differ from the defaults. Set {' and '.join(overrides)} "
            "explicitly before upgrading."
        )


def guard_legacy_database(bootstrap):
    path = Path(bootstrap.db_path)
    old_name = "plex_music_brain.db"
    if (
        path.name == "musicmind.db" and not path.exists() and
        ((path.parent / old_name).exists() or (bootstrap.base_dir / old_name).exists())
    ):
        raise SettingsError("An unmigrated v2 library exists. Migrate it before initializing MusicMind.")


def build(db: Database, bootstrap: BootstrapConfig) -> SettingsService:
    repository = SettingsRepository(db)
    key = SettingsKey(bootstrap.key_file, bootstrap.generate_key)
    return SettingsService(repository, key, bootstrap)


def _legacy_mapping(source, names):
    return {name: source[name] for name in names if name in source}


def _legacy_bool(raw, name):
    normalized = str(raw).strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    raise SettingsValidationError({name: "Enter true or false."})


def _legacy_source(legacy_file, environ):
    source = {
        **_legacy_mapping(environ, (*PUBLIC_DEFAULTS, *SECRET_FIELDS)),
        **(_read_legacy_file(legacy_file) if legacy_file else {}),
        **_legacy_mapping(environ, SCHEDULER_FIELDS),
    }
    if "PATH_MAP" not in source and environ.get("PATH_MAP_JSON"):
        try:
            source["PATH_MAP"] = json.loads(environ["PATH_MAP_JSON"])
        except json.JSONDecodeError:
            raise SettingsValidationError({"PATH_MAP": "Enter valid JSON for legacy path mappings."}) from None
    return source


def import_legacy(settings: SettingsService, legacy_file, environ, *, check=False, if_empty=False):
    """Validate or seed uninitialized settings from a selected legacy source."""
    if if_empty and not check and settings.has_saved_settings():
        return False

    source = _legacy_source(legacy_file, environ)
    values = _legacy_mapping(source, PUBLIC_DEFAULTS)
    for name in SCHEDULER_FIELDS:
        if name in values and isinstance(PUBLIC_DEFAULTS[name], bool):
            values[name] = _legacy_bool(values[name], name)
    if "FOR_YOU_ACCOUNT_ID" in values and type(values["FOR_YOU_ACCOUNT_ID"]) is not bool:
        try:
            values["FOR_YOU_ACCOUNT_ID"] = int(values["FOR_YOU_ACCOUNT_ID"])
        except (TypeError, ValueError):
            raise SettingsValidationError({"FOR_YOU_ACCOUNT_ID": "Enter a positive Plex account ID."}) from None
    if "your_nas_ip" in str(values.get("PLEX_URL", "")).lower():
        values["PLEX_URL"] = ""
    secrets = {}
    for name, value in _legacy_mapping(source, SECRET_FIELDS).items():
        if isinstance(value, str):
            value = value.strip()
        if value and value not in ("YOUR_PLEX_TOKEN", "YOUR_OPENAI_API_KEY"):
            secrets[name] = value
    if not values and not secrets:
        return False
    try:
        return settings.seed(values, secrets, check=check, if_empty=if_empty)
    except SettingsValidationError as exc:
        if check or not if_empty or exc.errors.keys() != {"ACOUSTID_KEY"}:
            raise
        _log.warning("Skipped an invalid legacy AcoustID key. Set a valid key in Settings.")
        del secrets["ACOUSTID_KEY"]
        if not values and not secrets:
            return False
        return settings.seed(values, secrets, check=False, if_empty=True)


def load_plex_auth() -> PlexAuthConfig | None:
    origin = os.environ.get("MUSICMIND_PLEX_AUTH_ORIGIN", "").strip()
    server_id = os.environ.get("MUSICMIND_PLEX_AUTH_SERVER_ID", "").strip()
    if not origin and not server_id:
        return None
    if server_id and not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", server_id):
        raise SettingsError("Set MUSICMIND_PLEX_AUTH_SERVER_ID to the Plex server machine identifier.")
    try:
        parsed = urlsplit(origin)
        valid = (parsed.scheme == "https" and parsed.hostname and parsed.port != 0
                 and parsed.username is None and parsed.path in ("", "/")
                 and "?" not in origin and "#" not in origin and not any(c.isspace() for c in origin))
    except ValueError:
        valid = False
    if not valid:
        raise SettingsError("Set MUSICMIND_PLEX_AUTH_ORIGIN to the browser-facing HTTPS origin of MusicMind.")
    return PlexAuthConfig(origin.rstrip("/"), server_id)
