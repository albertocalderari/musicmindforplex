"""Session admission and role assignments for Plex accounts."""

from collections.abc import Callable
from hashlib import sha256
import re
from secrets import token_urlsafe

from musicmind.clients.database.auth import AuthStore
from musicmind.models.auth import PlexLogin, PlexIdentity
from musicmind.models.settings import SettingsError

LOGIN_SECONDS = 300
SESSION_SECONDS = 8 * 60 * 60


def initialize_server_binding(store: AuthStore, legacy_id: str, discover: Callable[[], str]):
    store.initialize()
    server_id = store.bound_server_id()
    if server_id is None:
        legacy_ids = store.legacy_server_ids()
        if len(legacy_ids) > 1:
            raise SettingsError("Plex sign-in requires a database associated with one Plex server.")
        existing_id = next(iter(legacy_ids), "")
        if legacy_id and existing_id and legacy_id != existing_id:
            raise SettingsError("The configured Plex server does not match the existing accounts.")
        candidate = existing_id or legacy_id or discover()
        if not isinstance(candidate, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", candidate):
            raise SettingsError("MusicMind could not verify the Plex server machine identifier.")
        server_id = store.bind_server(candidate)
        if server_id != candidate:
            raise SettingsError("The database was already bound to another Plex server.")
    if legacy_id and server_id != legacy_id:
        raise SettingsError("The configured Plex server does not match the database binding.")


class OwnerAuth:
    def __init__(self, store: AuthStore, server_id: Callable[[], str], clock: Callable[[], float]):
        self.store = store
        self._server_id = server_id
        self.clock = clock

    @property
    def server_id(self):
        return self._server_id()

    @staticmethod
    def digest(value):
        return sha256(value.encode()).hexdigest()

    def start_login(self, data):
        browser_key = token_urlsafe(32)
        now = self.clock()
        key = self.digest(f"{self.server_id}:{browser_key}:{data['state']}")
        self.store.start_login(key, data, now, now + LOGIN_SECONDS)
        return browser_key

    def consume_login(self, browser_key, state):
        key = self.digest(f"{self.server_id}:{browser_key}:{state}")
        return self.store.consume_login(key, self.clock())

    def start_session(self, login: PlexLogin, previous_session):
        session = token_urlsafe(32)
        now = self.clock()
        previous_key = self.digest(previous_session) if previous_session else None
        account = self.store.create_session(
            self.digest(session), self.server_id, login, previous_key, now, now + SESSION_SECONDS,
        )
        return (session, account) if account else (None, None)

    def account(self, session):
        if session and self.server_id:
            return self.store.session_account(self.digest(session), self.server_id, self.clock())
        return None

    def valid(self, session):
        account = self.account(session)
        return bool(account and account.can_manage_users)

    def enabled_home_users(self, users):
        grants = self.store.user_grants(self.server_id)
        return [user for user in users if user.home and user.account_id in grants and grants[user.account_id].enabled]

    def user_grants(self, session):
        actor = self.account(session)
        if not actor or not actor.can_manage_users:
            raise PermissionError("An administrator session is required.")
        return actor, self.store.user_grants(self.server_id)

    def set_user_access(self, session, user: PlexIdentity, role, enabled):
        actor = self.account(session)
        if role not in ("admin", "member") or not actor or not actor.can_manage_users:
            raise PermissionError("You cannot assign this role.")
        if not self.store.set_user_access(self.server_id, actor, user, role, enabled):
            raise PermissionError("Only the Plex owner can change administrator access.")

    def revoke(self, session):
        self.store.revoke_session(self.digest(session))
