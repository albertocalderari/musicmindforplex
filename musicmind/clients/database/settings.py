"""Persistence for the installation's versioned settings record."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import sqlite3

from sqlalchemy import bindparam, column, func, select, table, update

from musicmind.clients.database import Database
from musicmind.models.settings import PUBLIC_DEFAULTS, SettingsError, normalize_openai_model


SETTINGS_TABLE = "installation_settings"
_settings = table(
    SETTINGS_TABLE, column("id"), column("revision"), column("values_json"),
    column("encrypted_secrets"), column("updated_at"),
)


def init_settings_schema(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS installation_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version = 1),
            revision INTEGER NOT NULL,
            values_json TEXT NOT NULL,
            encrypted_secrets BLOB,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute(
        "INSERT OR IGNORE INTO installation_settings (id, revision, values_json) VALUES (1, 0, ?)",
        (json.dumps(PUBLIC_DEFAULTS),),
    )


@dataclass(frozen=True)
class SettingsRecord:
    revision: int
    values: dict
    ciphertext: bytes | None = field(repr=False)


class SettingsRepository:
    def __init__(self, db: Database):
        self.db = db

    def initialize(self):
        with self.db.connection() as conn:
            init_settings_schema(conn)

    def _load(self):
        with self.db.connection() as conn:
            row = conn.execute(
                select(_settings.c.revision, _settings.c.values_json, _settings.c.encrypted_secrets)
                .where(_settings.c.id == 1)
            ).fetchone()
        if row is not None:
            values = {**PUBLIC_DEFAULTS, **json.loads(row[1])}
            values["FOR_YOU_MODEL"] = normalize_openai_model(values["FOR_YOU_MODEL"])
            return SettingsRecord(row[0], values, row[2])

    def load(self):
        record = self._load()
        if record is None:
            raise SettingsError("Installation settings have not been initialized.")
        return record

    def load_if_initialized(self):
        """Read older databases without creating a settings table or a new file."""
        if not Path(self.db.path).is_file():
            return None
        try:
            return self._load()
        except sqlite3.OperationalError as exc:
            if str(exc) != f"no such table: {SETTINGS_TABLE}":
                raise
            return None

    def save(self, revision, values, ciphertext):
        statement = (
            update(_settings)
            .where(_settings.c.id == 1, _settings.c.revision == bindparam("expected_revision"))
            .values(
                revision=_settings.c.revision + 1,
                values_json=bindparam("settings_json"),
                encrypted_secrets=bindparam("ciphertext"),
                updated_at=func.current_timestamp(),
            )
        )
        with self.db.connection() as conn:
            result = conn.execute(statement, {
                "expected_revision": revision,
                "settings_json": json.dumps(values, sort_keys=True),
                "ciphertext": ciphertext,
            })
            return result.rowcount == 1
