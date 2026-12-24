"""Validate settings and handle credential persistence."""

import json
import re
from types import MappingProxyType
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from musicmind.models.settings import (
    PUBLIC_DEFAULTS,
    normalize_openai_model,
    SECRET_FIELDS,
    RuntimeSettings,
    SettingsConflict,
    SettingsError,
    SettingsValidationError,
    SettingsView,
)


def _plex_origin(url):
    if not url:
        return None
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"} or not parts.hostname or
        parts.username is not None or parts.password is not None or
        "?" in url or "#" in url or any(character.isspace() for character in url)
    ):
        raise ValueError("Invalid Plex URL")
    port = parts.port
    if port == 0:
        raise ValueError("Invalid Plex URL")
    return parts.scheme, parts.hostname, port if port is not None else (443 if parts.scheme == "https" else 80)


def _validate_values(values):
    errors = {}
    validated = {}
    for name, value in values.items():
        if name not in PUBLIC_DEFAULTS:
            errors["settings"] = "An unrecognized setting was submitted."
            continue
        default = PUBLIC_DEFAULTS[name]
        if type(value) is not type(default):
            errors[name] = "Enter a value of the required type."
            continue
        if isinstance(value, str):
            value = value.strip()
            if len(value) > 2048:
                errors[name] = "Enter at most 2048 characters."
        if name == "PLEX_URL":
            try:
                if "your_nas_ip" in value.lower():
                    raise ValueError
                _plex_origin(value)
            except ValueError:
                errors[name] = "Enter an HTTP or HTTPS Plex server URL without credentials or a query."
            value = value.rstrip("/")
        if name == "FOR_YOU_MODEL":
            value = normalize_openai_model(value)
        if name in {"MUSIC_LIB", "FOR_YOU_MODEL"} and not value:
            errors[name] = "Enter a value."
        if name == "FOR_YOU_TIME" and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            errors[name] = "Enter a valid time in HH:MM format."
        if name == "FOR_YOU_TIMEZONE":
            try:
                ZoneInfo(value)
            except (ValueError, ZoneInfoNotFoundError):
                errors[name] = "Enter an IANA timezone such as Europe/London."
        if name == "FOR_YOU_ACCOUNT_ID" and not 0 < value <= 2**63 - 1:
            errors[name] = "Enter a positive Plex account ID."
        if name == "PATH_MAP":
            valid = len(value) <= 100 and all(
                isinstance(prefix, str) and isinstance(destination, str) and
                0 < len(prefix) <= 2048 and 0 < len(destination) <= 2048 and
                prefix.strip() and destination.strip() and
                "\0" not in prefix and "\0" not in destination
                for prefix, destination in value.items()
            )
            if not valid or len({prefix.replace("\\", "/") for prefix in value}) != len(value):
                errors[name] = "Use up to 100 unique, nonempty path mappings."
        validated[name] = value
    return validated, errors


def _apply_secrets(saved, patch, errors):
    updated = saved.copy()
    for name, value in patch.items():
        if name not in SECRET_FIELDS:
            errors["settings"] = "An unrecognized credential was submitted."
        elif value is None:
            updated.pop(name, None)
        elif (
            not isinstance(value, str) or not value.strip() or len(value) > 4096 or
            any(character.isspace() for character in value) or
            value.upper() in {"YOUR_PLEX_TOKEN", "YOUR_OPENAI_API_KEY"}
        ):
            errors[name] = "Enter a valid replacement credential."
        else:
            updated[name] = value
    return updated


class SettingsService:
    def __init__(self, repository, key, bootstrap):
        self.repository = repository
        self.key = key
        self.bootstrap = bootstrap

    def _secrets(self, record):
        if record.ciphertext is None:
            return {}
        plaintext = self.key.open(record.ciphertext)
        try:
            secrets = json.loads(plaintext)
        except ValueError:
            raise SettingsError("Stored credentials are unreadable.") from None
        if not isinstance(secrets, dict) or any(
            name not in SECRET_FIELDS or not isinstance(value, str)
            for name, value in secrets.items()
        ):
            raise SettingsError("Stored credentials are unreadable.")
        return secrets

    def initialize(self):
        self.repository.initialize()

    def has_saved_settings(self):
        record = self.repository.load_if_initialized()
        return record is not None and record.revision != 0

    def _view(self, revision, values, secrets):
        return SettingsView(revision, values, {name: bool(secrets.get(name)) for name in SECRET_FIELDS})

    def view(self):
        record = self.repository.load()
        return self._view(record.revision, record.values, self._secrets(record))

    def runtime(self):
        record = self.repository.load()
        return runtime_from_values(self.bootstrap, record.values, self._secrets(record))

    def runtime_for_existing_database(self):
        record = self.repository.load_if_initialized()
        if record is None:
            return runtime_from_values(self.bootstrap, {}, {})
        return runtime_from_values(self.bootstrap, record.values, self._secrets(record))

    def seed(self, values, secrets, *, check, if_empty):
        _, errors = _validate_values(values)
        _apply_secrets({}, secrets, errors)
        if errors:
            raise SettingsValidationError(errors)
        if check:
            return True
        self.initialize()
        try:
            self.update(0, values, secrets)
        except SettingsConflict:
            if if_empty:
                return False
            raise
        return True

    def update(self, expected_revision, values, secrets):
        """Use omission for keep, None for clear, and a nonempty string for replace."""
        record = self.repository.load()
        if record.revision != expected_revision:
            raise SettingsConflict()
        validated, errors = _validate_values(values)
        saved = self._secrets(record)
        if "PLEX_TOKEN" in secrets and "PLEX_ACCOUNT_TOKEN" not in secrets:
            secrets = {**secrets, "PLEX_ACCOUNT_TOKEN": None}
        updated_secrets = _apply_secrets(saved, secrets, errors)
        updated = {**record.values, **validated}
        if (
            "PLEX_URL" in validated and "PLEX_URL" not in errors and saved.get("PLEX_TOKEN") and
            "PLEX_TOKEN" not in secrets and _plex_origin(record.values["PLEX_URL"]) != _plex_origin(updated["PLEX_URL"])
        ):
            errors["PLEX_TOKEN"] = "Replace or remove the saved token when changing the Plex server."
        if errors:
            raise SettingsValidationError(errors)
        ciphertext = record.ciphertext
        if updated_secrets != saved:
            ciphertext = self.key.seal(json.dumps(updated_secrets).encode()) if updated_secrets else None
        if not self.repository.save(expected_revision, updated, ciphertext):
            raise SettingsConflict()
        return self._view(expected_revision + 1, updated, updated_secrets)


def runtime_from_values(bootstrap, values, secrets):
    public = {**PUBLIC_DEFAULTS, **values}
    public["PATH_MAP"] = MappingProxyType(dict(public["PATH_MAP"]))
    return RuntimeSettings(
        DB_PATH=bootstrap.db_path,
        BASE_DIR=str(bootstrap.base_dir),
        IS_MASTER=bootstrap.is_master,
        **public,
        **{name: secrets.get(name, "") for name in SECRET_FIELDS},
    )
