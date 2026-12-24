"""Deployment inputs for Plex owner sign-in."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PlexAuthConfig:
    origin: str
    server_id: str = ""


@dataclass(frozen=True)
class PlexIdentity:
    account_id: str
    email: str | None
    username: str
    home: bool = False


@dataclass(frozen=True)
class PlexLogin:
    identity: PlexIdentity
    owns_server: bool
    home_pin: bool = False


@dataclass(frozen=True)
class AccountAccess:
    account_id: int
    role: str
    plex_account_id: str

    @property
    def can_manage_users(self) -> bool:
        return self.role in ("owner", "admin")


@dataclass(frozen=True)
class UserGrant:
    identity: PlexIdentity
    role: str
    enabled: bool



@dataclass(frozen=True)
class PlexConnection:
    server_url: str
    server_token: str = field(repr=False)
    account_token: str = field(repr=False)
