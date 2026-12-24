"""Plex's hosted PIN sign-in for the owner of a specific server."""

from collections.abc import Callable
from secrets import token_urlsafe
from urllib.parse import urlencode, urlsplit

from requests import RequestException, Session

from musicmind.models.auth import PlexConnection, PlexIdentity, PlexLogin

PLEX_API = "https://plex.tv/api/v2"


class PlexSignInError(ValueError):
    """Plex could not complete sign-in."""


class PlexAccessRequired(PlexSignInError):
    """The Plex account does not have access to the configured server."""


class PlexSignIn:
    def __init__(self, origin: str, server_id: Callable[[], str], session_factory: Callable[[], Session]):
        self.origin = origin
        self.server_id = server_id
        self.session_factory = session_factory

    @staticmethod
    def request(session, method, url, client_id, *, token=None, params=None):
        headers = {
            "Accept": "application/json",
            "X-Plex-Product": "MusicMind",
            "X-Plex-Client-Identifier": client_id,
        }
        if token:
            headers["X-Plex-Token"] = token
        response = session.request(method, url, headers=headers, params=params, timeout=10, allow_redirects=False)
        if response.status_code not in (200, 201):
            raise PlexSignInError("Plex did not accept the sign-in request.")
        return response.json()

    def authorization(self):
        state, client_id = token_urlsafe(32), token_urlsafe(24)
        try:
            with self.session_factory() as session:
                pin = self.request(session, "POST", f"{PLEX_API}/pins", client_id, params={"strong": "true"})
            pin_id, code = pin["id"], pin["code"]
            if type(pin_id) is not int or pin_id <= 0 or not isinstance(code, str) or not code:
                raise PlexSignInError("Plex returned an invalid sign-in PIN.")
        except (RequestException, ValueError, TypeError, KeyError):
            raise PlexSignInError("MusicMind could not start Plex sign-in.") from None
        forward = f"{self.origin}/auth/callback?{urlencode({'state': state})}"
        params = {
            "clientID": client_id, "code": code, "forwardUrl": forward,
            "context[device][product]": "MusicMind",
        }
        return {"url": f"https://app.plex.tv/auth/#!?{urlencode(params)}",
                "state": state, "pin_id": pin_id, "client_id": client_id}

    def authenticate(self, data) -> tuple[PlexLogin, str]:
        login, account_token = self._exchange(data)
        return login, account_token

    def owner_connection(self, account_token: str, client_id: str, saved_url: str) -> PlexConnection:
        server_id = self.server_id()
        try:
            with self.session_factory() as session:
                resources = self.request(session, "GET", "https://clients.plex.tv/api/v2/resources",
                                         client_id, token=account_token, params={"includeHttps": 1})
            resource = next((r for r in resources if r.get("clientIdentifier") == server_id
                             and r.get("owned") is True and "server" in r.get("provides", "").split(",")), None)
        except (RequestException, ValueError, AttributeError, TypeError):
            raise PlexSignInError("Plex credential refresh could not verify server ownership.") from None
        if resource is None:
            raise PlexSignInError("Plex credential refresh could not verify server ownership.")
        server_token = resource.get("accessToken")
        if not isinstance(server_token, str) or not server_token:
            raise PlexSignInError("Plex did not grant access to the configured media server.")
        server_url = self._server_url(resource.get("connections") or (), saved_url)
        try:
            with self.session_factory() as session:
                server = self.request(session, "GET", f"{server_url}/", client_id, token=server_token)
            if server["MediaContainer"]["machineIdentifier"] != server_id:
                raise PlexSignInError("MusicMind reached a different Plex server.")
        except (RequestException, KeyError, TypeError):
            raise PlexSignInError("MusicMind could not verify the Plex server at that address.") from None
        return PlexConnection(server_url, server_token, account_token)

    @staticmethod
    def _server_url(connections, saved_url):
        approved = []
        for connection in connections:
            if not isinstance(connection, dict):
                continue
            uri = connection.get("uri")
            if not isinstance(uri, str):
                continue
            try:
                address = urlsplit(uri)
                if (address.scheme in ("http", "https") and address.hostname and address.port != 0
                        and address.username is None and "?" not in uri and "#" not in uri
                        and address.path in ("", "/") and not any(c.isspace() for c in uri)):
                    approved.append((uri.rstrip("/"), address.scheme == "https", bool(connection.get("local"))))
            except ValueError:
                continue
        if saved_url:
            if any(uri == saved_url for uri, _, _ in approved):
                return saved_url
        https = [(uri, local) for uri, secure, local in approved if secure]
        if https:
            return max(https, key=lambda item: item[1])[0]
        raise PlexSignInError("Plex did not advertise a usable server address.")

    def _exchange(self, data):
        pin_id, client_id = data["pin_id"], data["client_id"]
        try:
            with self.session_factory() as session:
                pin = self.request(session, "GET", f"{PLEX_API}/pins/{pin_id}", client_id)
                if pin.get("id") != pin_id or not isinstance(pin.get("authToken"), str) or not pin["authToken"]:
                    raise PlexSignInError("The Plex sign-in request was never approved.")
                token = pin["authToken"]
                account = self.request(session, "GET", f"{PLEX_API}/user", client_id, token=token)
                resources = self.request(session, "GET", "https://clients.plex.tv/api/v2/resources",
                                         client_id, token=token, params={"includeHttps": 1})
            account_id = account["id"]
            email, username = account["email"], account["username"]
            if (type(account_id) is not int or account_id <= 0
                    or not isinstance(email, str) or not email.strip()
                    or not isinstance(username, str) or not username.strip()):
                raise PlexSignInError("Plex did not identify the signed-in account.")
            server_id = self.server_id()
            resource = next((item for item in resources
                             if item["clientIdentifier"] == server_id
                             and "server" in item.get("provides", "").split(",")), None)
        except (RequestException, ValueError, TypeError, KeyError, AttributeError):
            raise PlexSignInError("MusicMind could not verify your Plex sign-in.") from None
        if resource is None:
            raise PlexAccessRequired("Your Plex account does not have access to this server.")
        login = PlexLogin(PlexIdentity(str(account_id), email.strip(), username.strip()),
                          resource.get("owned") is True, account.get("protected") in (True, "1"))
        return login, token
