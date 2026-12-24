"""Read the Music library's shared Plex accounts with the configured owner token."""

from collections.abc import Callable
from xml.etree.ElementTree import ParseError

from plexapi.exceptions import PlexApiException, Unauthorized
from plexapi.myplex import MyPlexUser
from requests import RequestException, Session

from musicmind.models.auth import PlexIdentity, PlexLogin
from musicmind.models.settings import RuntimeSettings


class PlexDirectoryError(ValueError):
    """The Plex roster could not be verified."""


class PlexDirectory:
    def __init__(self, settings: Callable[[], RuntimeSettings], account_factory: Callable,
                 session_factory: Callable[[], Session]):
        self.settings = settings
        self.account_factory = account_factory
        self.session_factory = session_factory

    def users(self, server_id: str) -> list[PlexIdentity]:
        settings = self.settings()
        token = settings.PLEX_ACCOUNT_TOKEN or settings.PLEX_TOKEN
        if not token:
            raise PlexDirectoryError("Set the Plex owner token in Settings to load users and Home profiles.")
        try:
            account = self.account_factory(token=token, timeout=10)
            if not any(resource.clientIdentifier == server_id and resource.owned
                       and "server" in resource.provides for resource in account.resources()):
                raise PlexDirectoryError("The Plex token in Settings must belong to this server’s owner.")
            users = []
            for user in account.users():
                username = user.username or (user.title if user.home else "")
                if not user.id or not username or (not user.email and not user.home):
                    continue
                for share in user.servers:
                    if share.machineIdentifier != server_id or share.pending:
                        continue
                    if share.allLibraries or any(section.title == settings.MUSIC_LIB and section.type == "artist"
                                                 for section in share.sections()):
                        users.append(PlexIdentity(str(user.id), user.email or None, username, bool(user.home)))
                        break
        except Unauthorized:
            raise PlexDirectoryError("Plex rejected the saved credentials. Replace the saved Plex token in Settings.") from None
        except (PlexApiException, RequestException, ParseError):
            raise PlexDirectoryError("MusicMind could not load the Plex users. Try again.") from None
        return sorted(users, key=lambda user: user.username.casefold())


    def switch_profile(self, server_id: str, token: str, profile_id: str, pin: str) -> PlexLogin:
        try:
            with self.session_factory() as session:
                account = self.account_factory(token=token, timeout=10, session=session)
                home = account.findItems(account.query(account.HOMEUSERS), cls=MyPlexUser)
                profile = next((user for user in home if str(user.id) == profile_id), None)
                if profile is None:
                    raise PlexDirectoryError("This profile is no longer in your Plex Home.")
                if profile.protected and not pin:
                    raise PlexDirectoryError("Enter this profile’s Plex PIN.")
                params = {"pin": pin} if pin else {}
                authorization = account.query(f"{account.HOMEUSERS}/{profile.id}/switch",
                                              method=session.post, params=params)
                profile_token = authorization.attrib.get("authenticationToken")
                if not profile_token:
                    raise PlexDirectoryError("Plex did not authorize the profile switch. Sign in again.")
                selected = self.account_factory(token=profile_token, timeout=10, session=session)
                if str(selected.id) != profile_id:
                    raise PlexDirectoryError("Plex returned a different profile. Sign in again.")
                resource = next((item for item in selected.resources()
                                 if item.clientIdentifier == server_id and "server" in item.provides), None)
                if resource is None:
                    raise PlexDirectoryError("This profile does not have access to the configured Plex server.")
        except Unauthorized:
            raise PlexDirectoryError("Plex did not accept the profile switch. Check the PIN and try again.") from None
        except (PlexApiException, RequestException, ParseError):
            raise PlexDirectoryError("Plex could not switch profiles. Sign in again.") from None
        username = selected.username or profile.title
        if not username:
            raise PlexDirectoryError("Plex did not identify the selected profile.")
        return PlexLogin(PlexIdentity(profile_id, selected.email or None, username, True),
                         profile_id == str(account.id) and bool(resource.owned))
