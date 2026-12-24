import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from musicmind import main
from musicmind.clients.database import Database
from musicmind.config import build as build_settings, import_legacy, load_bootstrap
from musicmind.main import build as build_runtime
from musicmind_cli.cli import main as cli_main
from musicmind.models.errors import IntegrationUnavailable, InvalidInput
from musicmind.models.settings import BootstrapConfig, SettingsConflict, SettingsError, SettingsValidationError


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSICMIND_DB_PATH", str(tmp_path / "musicmind.db"))
    monkeypatch.setenv("MUSICMIND_BASE_DIR", str(tmp_path))
    monkeypatch.delenv("MUSICMIND_SETTINGS_KEY_FILE", raising=False)
    bootstrap = load_bootstrap()
    database = Database(bootstrap.db_path)
    service = build_settings(database, bootstrap)
    service.initialize()
    return service, database, bootstrap


def test_seedless_install_and_atomic_credential_changes(settings):
    service, database, bootstrap = settings
    initial = service.view()
    assert initial.revision == 0
    assert initial.values["MUSIC_LIB"] == "Music"
    assert not any(initial.configured.values())
    assert not bootstrap.key_file.exists()

    credential = "private-token-from-settings-test"
    view = service.update(0, {"PLEX_URL": "http://plex.local:32400"}, {"PLEX_TOKEN": credential})
    assert view.configured["PLEX_TOKEN"]
    assert credential not in repr(view)
    assert credential not in repr(service.runtime())
    assert os.stat(bootstrap.key_file).st_mode & 0o777 == 0o600
    with database.connection() as conn:
        ciphertext = conn.execute("SELECT encrypted_secrets FROM installation_settings").fetchone()[0]
    assert credential.encode() not in ciphertext
    assert credential.encode() not in Path(bootstrap.db_path).read_bytes()

    reader = build_settings(Database(bootstrap.db_path), bootstrap)
    with pytest.raises(SettingsConflict):
        service.update(0, {"MUSIC_LIB": "Other"}, {"PLEX_TOKEN": None})
    snapshot = reader.runtime()
    updated = service.update(1, {"MUSIC_LIB": "Favorites"}, {})
    assert updated.configured["PLEX_TOKEN"]
    assert reader.runtime().MUSIC_LIB == "Favorites"
    assert snapshot.MUSIC_LIB == "Music"
    assert reader.runtime().PLEX_TOKEN == credential

    updated = service.update(2, {}, {"PLEX_TOKEN": None})
    assert not updated.configured["PLEX_TOKEN"]
    assert reader.runtime().PLEX_TOKEN == ""


def test_invalid_updates_leave_last_good_revision(settings):
    service, _, _ = settings
    service.update(0, {"PLEX_URL": "http://plex.local"}, {"PLEX_TOKEN": "fixture-key"})
    with pytest.raises(SettingsValidationError) as exc:
        service.update(1, {
            "PLEX_URL": "https://second-plex.local",
            "FOR_YOU_TIMEZONE": "No/Such_Zone",
            "FOR_YOU_TIME": "24:00",
            "FOR_YOU_ACCOUNT_ID": True,
            "PATH_MAP": {"X:\\Music": "/music", "X:/Music": "/other"},
        }, {})
    assert set(exc.value.errors) == {
        "PLEX_TOKEN", "FOR_YOU_TIMEZONE", "FOR_YOU_TIME", "FOR_YOU_ACCOUNT_ID", "PATH_MAP",
    }
    assert service.view().revision == 1
    assert service.runtime().PLEX_URL == "http://plex.local"
    updated = service.update(1, {"PLEX_URL": "https://second-plex.local"}, {"PLEX_TOKEN": None})
    assert updated.values["PLEX_URL"] == "https://second-plex.local"


def test_missing_key_preserves_saved_credentials(settings):
    service, _, bootstrap = settings
    service.update(0, {}, {"OPENAI_KEY": "test-secret"})
    key_bytes = bootstrap.key_file.read_bytes()
    bootstrap.key_file.unlink()
    with pytest.raises(SettingsError):
        service.runtime()
    with pytest.raises(SettingsError):
        service.update(1, {}, {"OPENAI_KEY": "replacement"})
    assert not bootstrap.key_file.exists()
    bootstrap.key_file.write_bytes(key_bytes)
    assert service.view().revision == 1
    assert service.runtime().OPENAI_KEY == "test-secret"


def test_legacy_validation_and_import_once(settings, tmp_path):
    service, _, _ = settings
    legacy = tmp_path / "legacy.py"
    legacy.write_text(
        "PLEX_URL = 'http://plex.local'\nPLEX_TOKEN = 'legacy-fixture-key'\n"
        "MUSIC_LIB = 'Music library'\nFOR_YOU_ENABLED = True\n",
        encoding="utf-8",
    )
    environ = {"FOR_YOU_ENABLED": "false"}
    assert import_legacy(service, legacy, environ, check=True)
    assert service.view().revision == 0
    assert import_legacy(service, legacy, environ)
    assert not service.runtime().FOR_YOU_ENABLED
    assert service.runtime().PLEX_TOKEN == "legacy-fixture-key"

    service.update(1, {}, {"PLEX_TOKEN": None})
    assert not import_legacy(service, legacy, environ, if_empty=True)
    assert service.runtime().PLEX_TOKEN == ""
    with pytest.raises(SettingsConflict):
        import_legacy(service, legacy, environ)


def test_partial_legacy_file_imports_missing_environment_settings(settings, tmp_path):
    service, _, _ = settings
    legacy = tmp_path / "legacy.py"
    legacy.write_text("ACOUSTID_KEY = 'fixture-acoustid\\n'\nMUSIC_LIB = 'My library'\n")
    assert import_legacy(service, legacy, {
        "PLEX_URL": "http://plex.local",
        "PLEX_TOKEN": "fixture-token",
        "MUSIC_LIB": "Env library",
        "PATH_MAP_JSON": '{"/plex/music":"/media/music"}',
        "LASTFM_HOURLY_ENABLED": "false",
    }, if_empty=True)

    runtime = service.runtime()
    assert runtime.PLEX_TOKEN == "fixture-token"
    assert runtime.ACOUSTID_KEY == "fixture-acoustid"
    assert runtime.MUSIC_LIB == "My library"
    assert runtime.PATH_MAP == {"/plex/music": "/media/music"}
    assert runtime.LASTFM_HOURLY_ENABLED is False


def test_startup_import_skips_invalid_optional_acoustid(settings):
    service, *_ = settings
    legacy = {"ACOUSTID_KEY": "invalid key", "MUSIC_LIB": "My library"}
    with pytest.raises(SettingsValidationError) as exc:
        import_legacy(service, None, legacy, check=True)
    assert set(exc.value.errors) == {"ACOUSTID_KEY"}
    assert import_legacy(service, None, legacy, if_empty=True)
    assert service.runtime().MUSIC_LIB == "My library"
    assert service.runtime().ACOUSTID_KEY == ""


def test_legacy_database_guard_prevents_empty_database_creation(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSICMIND_DB_PATH", str(tmp_path / "musicmind.db"))
    monkeypatch.setenv("MUSICMIND_BASE_DIR", str(tmp_path))
    (tmp_path / "plex_music_brain.db").touch()
    with pytest.raises(SystemExit, match="1"):
        cli_main(["settings", "import"])
    assert not (tmp_path / "musicmind.db").exists()


def test_legacy_validation_leaves_database_unmodified(tmp_path):
    db_path = tmp_path / "legacy.db"
    bootstrap = BootstrapConfig(str(db_path), tmp_path, tmp_path / "settings.key", generate_key=True)
    database = Database(db_path)
    service = build_settings(database, bootstrap)

    assert service.runtime_for_existing_database().MUSIC_LIB == "Music"
    assert not db_path.exists()
    with database.connection() as conn:
        conn.execute("CREATE TABLE tracks (title TEXT)")
        conn.execute("INSERT INTO tracks (title) VALUES ('Fixture track')")

    variable = "OPENAI_KEY"
    credential = "legacy-fixture-key"
    assert import_legacy(service, None, {variable: credential}, check=True)
    with pytest.raises(SettingsValidationError) as exc:
        import_legacy(service, None, {variable: credential, "FOR_YOU_ENABLED": "invalid"}, if_empty=True)
    assert exc.value.errors == {"FOR_YOU_ENABLED": "Enter true or false."}
    assert credential not in str(exc.value)
    with database.connection() as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall() == [("tracks",)]
        assert conn.execute("SELECT title FROM tracks").fetchone()[0] == "Fixture track"
    assert not bootstrap.key_file.exists()


def test_application_observes_settings_changes_without_rebuilding(settings, monkeypatch):
    writer, _, bootstrap = settings
    plex = Mock()
    connect = Mock(return_value=plex)
    monkeypatch.setattr(main, "PlexServer", connect)
    application = build_runtime(bootstrap).application

    with pytest.raises(IntegrationUnavailable, match="Configure Plex in Settings"):
        application.scan()
    connect.assert_not_called()

    url = "http://plex.local"
    writer.update(0, {"PLEX_URL": url, "MUSIC_LIB": "Music archive"}, {"PLEX_TOKEN": "fixture-token"})
    application.scan()
    connect.assert_called_once_with(url, "fixture-token")
    plex.library.section.assert_called_once_with("Music archive")
    plex.library.section.return_value.update.assert_called_once_with()


def test_database_console_keeps_settings_private(settings):
    service, _, bootstrap = settings
    service.update(0, {"MUSIC_LIB": "Original library"}, {"PLEX_TOKEN": "console-fixture"})
    application = build_runtime(bootstrap).application

    assert application.query({"sql": "SELECT 1"})["rows"] == [[1]]
    with pytest.raises(InvalidInput):
        application.query({"sql": "SELECT encrypted_secrets FROM installation_settings"})
    with pytest.raises(InvalidInput, match="Only SELECT"):
        application.query({"sql": "UPDATE installation_settings SET encrypted_secrets = NULL"})
    assert service.runtime().PLEX_TOKEN == "console-fixture"


def test_existing_linked_plex_credentials_stay_until_token_is_replaced(settings):
    service, _, _ = settings
    service.update(0, {"PLEX_URL": "http://plex.local"}, {
        "PLEX_TOKEN": "server-fixture", "PLEX_ACCOUNT_TOKEN": "account-fixture",
    })
    service.update(1, {"MUSIC_LIB": "Music"}, {})
    assert service.runtime().PLEX_ACCOUNT_TOKEN == "account-fixture"
    service.update(2, {}, {"PLEX_TOKEN": "replacement-fixture"})
    assert service.runtime().PLEX_TOKEN == "replacement-fixture"
    assert not service.runtime().PLEX_ACCOUNT_TOKEN
