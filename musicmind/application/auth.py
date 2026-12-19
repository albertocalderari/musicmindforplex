"""Session admission and role assignments for Plex accounts."""

from collections.abc import Callable
from hashlib import sha256
from secrets import token_urlsafe

from musicmind.clients.database.auth import AuthStore
from musicmind.models.auth import PlexLogin, PlexIdentity

LOGIN_SECONDS = 300
SESSION_SECONDS = 8 * 60 * 60


class OwnerAuth:
    def __init__(self, store: AuthStore, server_id: str, clock: Callable[[], float]):
        self.store = store
        self.server_id = server_id
        self.clock = clock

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
