"""Reflex settings events. Stored and draft credentials never enter state."""

import asyncio
from typing import ClassVar

import reflex as rx

from musicmind.application.auth import OwnerAuth
from musicmind.application.settings import SettingsService
from musicmind.models.settings import (
    SECRET_FIELDS,
    SettingsConflict,
    SettingsError,
    SettingsValidationError,
)
from musicmind_ui.auth import session_from_cookie_header
from musicmind_ui.state import UIState


PUBLIC_FIELDS = (
    "PLEX_URL", "MUSIC_LIB", "LASTFM_USER", "FOR_YOU_TIMEZONE", "FOR_YOU_TIME",
    "FOR_YOU_ACCOUNT_ID", "FOR_YOU_MODEL"
)
TOGGLE_FIELDS = ("LASTFM_SYNC_ENABLED", "LASTFM_HOURLY_ENABLED", "FOR_YOU_ENABLED")
FORM_SECRETS = tuple(name for name in SECRET_FIELDS if name != "PLEX_ACCOUNT_TOKEN")
_CLEAR_CREDENTIALS = """
document.querySelectorAll('#installation-settings input[type="password"]').forEach(input => {
    input.value = '';
});
"""


def _patch(draft, toggles, paths):
    values = {**draft, **toggles}
    try:
        values["FOR_YOU_ACCOUNT_ID"] = int(values["FOR_YOU_ACCOUNT_ID"])
    except ValueError:
        raise SettingsValidationError({"FOR_YOU_ACCOUNT_ID": "Enter a positive Plex account ID."}) from None
    mappings = {}
    for path in paths:
        prefix, destination = path["prefix"], path["destination"]
        if prefix in mappings:
            raise SettingsValidationError({"PATH_MAP": "Use each Plex path prefix only once."})
        mappings[prefix] = destination
    return {**values, "PATH_MAP": mappings}


class SettingsState(rx.State, mixin=True):
    settings_service: ClassVar[SettingsService]
    auth: ClassVar[OwnerAuth]
    ui_state: ClassVar[type[UIState]]

    draft: dict[str, str] = {name: "" for name in PUBLIC_FIELDS}
    toggles: dict[str, bool] = {name: False for name in TOGGLE_FIELDS}
    configured: dict[str, bool] = {name: False for name in SECRET_FIELDS}
    removals: dict[str, bool] = {name: False for name in SECRET_FIELDS}
    paths: list[dict[str, str]] = []
    revision: int = 0
    loading: bool = True
    ready: bool = False
    saving: bool = False
    plex_owner: bool = False
    conflict: bool = False
    message: str = ""
    errors: dict[str, str] = {}

    def _apply_view(self, view):
        self.draft = {name: str(view.values[name]) for name in PUBLIC_FIELDS}
        self.toggles = {name: view.values[name] for name in TOGGLE_FIELDS}
        self.configured = view.configured
        self.removals = {name: False for name in SECRET_FIELDS}
        self.paths = [
            {"prefix": prefix, "destination": destination}
            for prefix, destination in view.values["PATH_MAP"].items()
        ]
        self.revision = view.revision
        self.ready = True
        self.conflict = False

    async def _read_saved_settings(self):
        view = await asyncio.to_thread(self.settings_service.view)
        ui = await self.get_state(self.ui_state)
        self._apply_view(view)
        session = session_from_cookie_header(self.router.headers.cookie)
        account = await asyncio.to_thread(self.auth.account, session)
        self.plex_owner = bool(account and account.role == "owner")
        ui.lastfm_available = view.configured["LASTFM_KEY"]
        ui.lastfm_sync_available = view.lastfm_sync

    async def load(self):
        self.loading = True
        self.ready = False
        self.errors = {}
        self.message = ""
        yield
        try:
            await self._read_saved_settings()
        except SettingsError as exc:
            self.message = str(exc)
        except Exception:
            self.message = "Settings are unavailable. Try again."
        finally:
            self.loading = False

    def edit_text(self, field: str, value: str):
        if field in PUBLIC_FIELDS:
            self.draft[field] = value

    def edit_toggle(self, field: str, value: bool):
        if field in TOGGLE_FIELDS:
            self.toggles[field] = value

    def edit_path(self, index: int, field: str, value: str):
        if 0 <= index < len(self.paths) and field in {"prefix", "destination"}:
            self.paths[index][field] = value

    def add_path(self):
        if len(self.paths) < 100:
            self.paths.append({"prefix": "", "destination": ""})

    def remove_path(self, index: int):
        if 0 <= index < len(self.paths):
            self.paths.pop(index)

    def toggle_remove(self, field: str):
        if field in FORM_SECRETS and self.configured[field]:
            self.removals[field] = not self.removals[field]

    async def save(self, form_data: dict):
        if self.saving or not self.ready or self.conflict:
            return
        self.saving = True
        self.message = ""
        self.errors = {}
        keys = {
            name: None if self.removals[name] else form_data.get(name, "")
            for name in FORM_SECRETS
            if self.removals[name] or form_data.get(name)
        }
        yield rx.call_script(_CLEAR_CREDENTIALS)
        try:
            for name in PUBLIC_FIELDS:
                if name in form_data:
                    self.draft[name] = form_data[name]
            for index, path in enumerate(self.paths):
                path["prefix"] = form_data.get(f"path-prefix-{index}", path["prefix"])
                path["destination"] = form_data.get(f"path-destination-{index}", path["destination"])
            values = _patch(self.draft, self.toggles, self.paths)
            await asyncio.to_thread(self.settings_service.update, self.revision, values, keys)
        except SettingsValidationError as exc:
            self.errors = exc.errors
            self.message = str(exc)
            if any(value is not None for value in keys.values()):
                self.message += " Enter replacement credentials again before saving."
        except SettingsConflict as exc:
            self.conflict = True
            self.message = str(exc)
        except SettingsError as exc:
            self.message = str(exc)
        except Exception:
            self.message = "Settings could not be saved. Try again."
        else:
            self.ready = False
            try:
                await self._read_saved_settings()
            except Exception:
                self.message = "Settings saved. Reload to read the saved values."
            else:
                self.message = "Settings saved. New requests and jobs use these values."
        finally:
            self.saving = False
        if self.errors:
            yield rx.call_script("""
                document.querySelector('#installation-settings [aria-invalid="true"]')?.focus();
            """)


def build(settings: SettingsService, ui_state: type[UIState], auth: OwnerAuth) -> type[SettingsState]:
    class BoundSettings(SettingsState, rx.State):
        pass

    BoundSettings.settings_service = settings
    BoundSettings.ui_state = ui_state
    BoundSettings.auth = auth
    return BoundSettings
