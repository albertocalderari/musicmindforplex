"""Reflex events for granting MusicMind access to Plex users."""

import asyncio
from typing import ClassVar, TypedDict

import reflex as rx

from musicmind.application.auth import OwnerAuth
from musicmind.clients.plex_directory import PlexDirectory, PlexDirectoryError
from musicmind_ui.auth import session_from_cookie_header


class UserRow(TypedDict):
    account_id: str
    email: str
    username: str
    role: str
    enabled: bool
    editable: bool
    shared: bool


class UsersState(rx.State, mixin=True):
    auth: ClassVar[OwnerAuth]
    directory: ClassVar[PlexDirectory]

    users: list[UserRow] = []
    message: str = ""
    error: str = ""
    loading: bool = False
    roster_loaded: bool = False
    saving: str = ""
    owner: bool = False

    def _session(self):
        return session_from_cookie_header(self.router.headers.cookie)

    @rx.event
    async def load(self):
        self.users = []
        self.error = ""
        self.message = ""
        self.loading = True
        self.roster_loaded = False
        yield
        try:
            actor, grants = await asyncio.to_thread(self.auth.user_grants, self._session())
            self.owner = actor.role == "owner"
            plex_users = {}
            try:
                server_id = await asyncio.to_thread(lambda: self.auth.server_id)
                eligible_users = await asyncio.to_thread(self.directory.users, server_id)
                plex_users = {user.account_id: user for user in eligible_users}
                self.roster_loaded = True
            except PlexDirectoryError as exc:
                self.error = str(exc)
            identities = {**{key: grant.identity for key, grant in grants.items()}, **plex_users}
            for account_id, user in sorted(identities.items(), key=lambda item: item[1].username.casefold()):
                grant = grants.get(account_id)
                role = grant.role if grant else "member"
                self.users.append({
                    "account_id": account_id, "email": user.email or "Managed Plex profile", "username": user.username, "role": role,
                    "enabled": bool(grant and grant.enabled), "editable": self.owner or role != "admin",
                    "shared": account_id in plex_users,
                })
        except (PermissionError, PlexDirectoryError) as exc:
            self.error = str(exc)
        finally:
            self.loading = False

    @rx.event
    async def set_role(self, account_id: str, role: str):
        for user in self.users:
            if user["account_id"] == account_id:
                user["role"] = role
                break

    @rx.event
    async def set_enabled(self, account_id: str, enabled: bool):
        for user in self.users:
            if user["account_id"] == account_id:
                user["enabled"] = enabled
                break

    @rx.event
    async def save(self, account_id: str):
        if self.saving:
            return
        row = next((user for user in self.users if user["account_id"] == account_id), None)
        if row is None:
            return
        self.error = ""
        self.message = ""
        self.saving = account_id
        yield
        try:
            session = self._session()
            _, grants = await asyncio.to_thread(self.auth.user_grants, session)
            grant = grants.get(account_id)
            if grant and not row["enabled"]:
                user = grant.identity
            else:
                server_id = await asyncio.to_thread(lambda: self.auth.server_id)
                users = await asyncio.to_thread(self.directory.users, server_id)
                user = next((candidate for candidate in users if candidate.account_id == account_id), None)
                if user is None:
                    raise PlexDirectoryError("This account no longer has access to the music library.")
            await asyncio.to_thread(self.auth.set_user_access, session, user, row["role"], row["enabled"])
            self.message = f"Saved access for {user.username}."
        except (PermissionError, PlexDirectoryError) as exc:
            self.error = str(exc)
        finally:
            self.saving = ""


def build(auth: OwnerAuth, directory: PlexDirectory) -> type[UsersState]:
    class BoundUsers(UsersState, rx.State):
        pass

    BoundUsers.auth = auth
    BoundUsers.directory = directory
    return BoundUsers
