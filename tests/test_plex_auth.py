"""Plex PIN exchange, server-owner admission, and application transport protection."""

from time import time
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from musicmind.application.auth import LOGIN_SECONDS, OwnerAuth, initialize_server_binding
from musicmind.clients.database import Database
from musicmind.clients.database.auth import AuthStore
from musicmind.clients.plex_auth import PlexSignIn
from musicmind.config import build as build_settings, load_plex_auth
from musicmind.models.auth import PlexAuthConfig, PlexIdentity, PlexLogin
from musicmind.models.settings import BootstrapConfig, SettingsError
from musicmind_ui.auth import SESSION, install_routes, protect

ORIGIN = "https://musicmind.example.test"
SERVER = "test-plex-server"
SERVER_URL = "https://plex.example.test"


@pytest.fixture
def installation(tmp_path):
    config = PlexAuthConfig(ORIGIN, SERVER)
    store = AuthStore(Database(tmp_path / "musicmind.sqlite"))
    store.initialize()
    settings = build_settings(store.database, BootstrapConfig(
        store.database.path, tmp_path, tmp_path / "settings.key", generate_key=True,
    ))
    settings.initialize()
    now = [time()]
    auth = OwnerAuth(store, lambda: SERVER, lambda: now[0])
    provider = {"settings": settings, "server_calls": 0, "client_id": None, "exchanges": 0, "token": "fixture-plex-token",
                "profile": {"id": 42, "email": "owner@example.test", "username": "plex-owner"},
                "resources": [{"clientIdentifier": SERVER, "owned": True, "provides": "server",
                               "accessToken": "fixture-server-token",
                               "connections": [{"uri": SERVER_URL, "local": True}]}]}
    upstream = Mock()
    upstream.__enter__ = Mock(return_value=upstream)
    upstream.__exit__ = Mock(return_value=False)

    def request(method, url, *, headers, params, timeout, allow_redirects):
        assert timeout == 10 and not allow_redirects
        assert headers["Accept"] == "application/json"
        client_id = headers["X-Plex-Client-Identifier"]
        if method == "POST":
            assert url == "https://plex.tv/api/v2/pins"
            assert params == {"strong": "true"}
            provider["client_id"] = client_id
            payload = {"id": 123, "code": "fixture-plex-pin"}
        else:
            assert client_id == provider["client_id"]
            if url == "https://plex.tv/api/v2/pins/123":
                provider["exchanges"] += 1
                assert "X-Plex-Token" not in headers
                payload = {"id": 123, "authToken": provider["token"]}
            elif url == f"{SERVER_URL}/":
                assert headers["X-Plex-Token"] == "fixture-server-token"
                provider["server_calls"] += 1
                payload = {"MediaContainer": {"machineIdentifier": provider.get("server_identifier", SERVER)}}
            else:
                assert headers["X-Plex-Token"] == provider["token"]
                if url == "https://plex.tv/api/v2/user":
                    payload = provider["profile"]
                else:
                    assert url == "https://clients.plex.tv/api/v2/resources"
                    payload = provider["resources"]
        return Mock(status_code=200, json=Mock(return_value=payload))

    upstream.request.side_effect = request
    plex = PlexSignIn(config.origin, lambda: config.server_id, lambda: upstream)
    app = FastAPI()
    directory = Mock(users=lambda _server: provider.get("shared_users", []))
    provider["directory"] = directory
    install_routes(app, auth, plex, directory, settings)

    @app.get("/api/v1/library")
    def library():
        return {"authenticated": True}

    @app.post("/api/v1/library")
    def update():
        return {"updated": True}

    @app.websocket("/_event")
    async def events(socket: WebSocket):
        await socket.accept()
        try:
            while True:
                await socket.send_text(await socket.receive_text())
        except WebSocketDisconnect:
            pass

    guarded = protect(app, auth=auth, origin=ORIGIN)
    with TestClient(guarded, base_url=ORIGIN, follow_redirects=False) as client:
        yield client, auth, now, provider


def start_login(client, provider, *, connect=False):
    response = (client.post("/auth/connect", headers={"Origin": ORIGIN}) if connect
                else client.get("/auth/login"))
    assert response.status_code == 303
    redirect = urlsplit(response.headers["location"])
    assert redirect.hostname == "app.plex.tv"
    query = parse_qs(redirect.fragment.removeprefix("!?"))
    assert query["clientID"] == [provider["client_id"]]
    forward = urlsplit(query["forwardUrl"][0])
    assert f"{forward.scheme}://{forward.netloc}" == ORIGIN
    assert forward.path == "/auth/callback"
    return parse_qs(forward.query)["state"][0]


def test_owner_login_and_logout_revoke_http_and_existing_socket(installation):
    client, auth, _, provider = installation
    assert "Sign in with Plex" in client.get("/auth").text
    assert client.get("/api/v1/library").status_code == 401
    assert client.get("/settings", headers={"Accept": "text/html"}).headers["location"] == "/auth"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("wss://musicmind.example.test/_event", headers={"Origin": ORIGIN}):
            pass

    state = start_login(client, provider)
    params = {"state": state}
    response = client.get("/auth/callback", params=params)
    assert response.status_code == 303
    cookie = str(response.headers.get_list("set-cookie")[-1]).lower()
    assert all(attribute in cookie for attribute in ("secure", "httponly", "samesite=lax", "path=/"))
    assert client.get("/api/v1/library").status_code == 200
    assert 'method="post" action="/auth/logout"' in client.get("/auth").text
    assert client.post("/auth/logout", headers={"Origin": "https://untrusted.example"}).status_code == 403
    assert client.get("/auth/callback", params=params).status_code == 400
    assert client.post("/api/v1/library").status_code == 403
    assert client.post("/api/v1/library", headers={"Origin": ORIGIN}).status_code == 200
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("wss://musicmind.example.test/_event", headers={"Origin": "https://other.example.test"}):
            pass

    session = client.cookies[SESSION]
    with client.websocket_connect("wss://musicmind.example.test/_event", headers={"Origin": ORIGIN}) as socket:
        socket.send_text("echo")
        assert socket.receive_text() == "echo"
        response = client.post("/auth/logout", headers={"Origin": ORIGIN})
        assert response.status_code == 303
        assert response.headers["location"] == "/auth"
        assert "Sign in with Plex" in client.get(response.headers["location"]).text
        assert not auth.valid(session)
        socket.send_text("no longer authorized")
        with pytest.raises(WebSocketDisconnect):
            socket.receive_text()
    assert client.get("/api/v1/library").status_code == 401
    assert client.post("/auth/logout", headers={"Origin": ORIGIN}).headers["location"] == "/auth"
    failed = client.get("/auth/callback", headers={"Accept": "text/html"})
    assert failed.status_code == 400
    assert "Try signing in again." in failed.text and 'href="/auth/login"' in failed.text


@pytest.mark.parametrize(("resources", "token", "status"), [
    ([{"clientIdentifier": SERVER, "owned": False, "provides": "server"}], "token", 403),
    ([{"clientIdentifier": "another-server", "owned": True, "provides": "server"}], "token", 403),
    ([{"clientIdentifier": SERVER, "owned": True, "provides": "client"}], "token", 403),
    ([], None, 400),
])
def test_reject_shared_users_and_unclaimed_pins(installation, resources, token, status):
    client, _, _, provider = installation
    provider.update(resources=resources, token=token)
    state = start_login(client, provider)
    assert client.get("/auth/callback", params={"state": state}).status_code == status
    assert client.get("/auth/callback", params={"state": state}).status_code == 400
    assert provider["exchanges"] == 1
    assert client.get("/api/v1/library").status_code == 401


def test_expired_and_wrong_browser_transactions_do_not_contact_plex(installation):
    client, _, now, provider = installation
    state = start_login(client, provider)
    login_cookie = client.cookies["__Host-musicmind-login"]
    client.cookies.clear()
    params = {"state": state}
    assert client.get("/auth/callback", params=params).status_code == 400
    client.cookies.set("__Host-musicmind-login", login_cookie)
    now[0] += LOGIN_SECONDS
    assert client.get("/auth/callback", params=params).status_code == 400
    assert provider["exchanges"] == 0


def test_plex_auth_can_start_with_only_an_origin(monkeypatch):
    monkeypatch.setenv("MUSICMIND_PLEX_AUTH_ORIGIN", ORIGIN)
    monkeypatch.delenv("MUSICMIND_PLEX_AUTH_SERVER_ID", raising=False)
    assert load_plex_auth() == PlexAuthConfig(ORIGIN)


def test_server_binding_survives_restart_and_rejects_another_server(tmp_path):
    path = tmp_path / "musicmind.sqlite"
    discover = Mock(return_value=SERVER)
    initialize_server_binding(AuthStore(Database(path)), "", discover)

    reopened = AuthStore(Database(path))
    initialize_server_binding(reopened, "", discover)
    assert reopened.bound_server_id() == SERVER
    discover.assert_called_once_with()
    with pytest.raises(SettingsError, match="database binding"):
        initialize_server_binding(reopened, "another-server", discover)


def test_server_binding_reuses_existing_accounts(tmp_path):
    store = AuthStore(Database(tmp_path / "musicmind.sqlite"))
    store.initialize()
    auth = OwnerAuth(store, lambda: SERVER, time)
    auth.start_session(PlexLogin(PlexIdentity("42", "owner@example.test", "plex-owner"), True), None)

    discover = Mock()
    initialize_server_binding(store, "", discover)
    assert store.bound_server_id() == SERVER
    discover.assert_not_called()


def test_reflex_builder_protects_api_legacy_download_and_event_transport(tmp_path, monkeypatch):
    from reflex_base.registry import RegistrationContext

    from musicmind.clients.integrations import PlexClient
    from musicmind.main import build as build_runtime
    from musicmind.models.settings import BootstrapConfig
    from musicmind_ui.musicmind_ui import build as build_reflex

    config = PlexAuthConfig(ORIGIN)
    monkeypatch.setattr(PlexClient, "machine_identifier", lambda self: SERVER)
    runtime = build_runtime(BootstrapConfig(
        str(tmp_path / "musicmind.sqlite"), tmp_path, tmp_path / "settings.key", generate_key=True,
    ))
    with RegistrationContext():
        frontend = build_reflex(runtime, plex_auth_config=config)
        monkeypatch.setattr(type(frontend), "_compile", lambda *args, **kwargs: None)
        backend = frontend()
    with TestClient(backend, base_url=ORIGIN, follow_redirects=False) as client:
        assert client.get("/api/v1/genres").status_code == 401
        assert client.get("/export-csv").status_code == 401
        event_url = "wss://musicmind.example.test/_event/?EIO=4&transport=websocket"
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(event_url, headers={"Origin": ORIGIN, "Upgrade": "websocket"}):
                pass
        store = AuthStore(runtime.database)
        assert store.bound_server_id() == SERVER
        auth = OwnerAuth(store, store.bound_server_id, time)
        session, _ = auth.start_session(PlexLogin(PlexIdentity("42", "owner@example.test", "plex-owner"), True), None)
        client.cookies.set(SESSION, session)
        assert client.get("/api/v1/genres").status_code == 200
        with client.websocket_connect(event_url, headers={"Origin": ORIGIN, "Upgrade": "websocket"}) as socket:
            assert socket.receive_text().startswith('0{"sid":')


def test_sign_in_updates_profile_under_the_same_account_id(installation):
    client, auth, _, provider = installation
    for profile in (
        {"id": 42, "email": "owner@example.test", "username": "plex-owner"},
        {"id": 42, "email": "new@example.test", "username": "renamed"},
    ):
        provider["profile"] = profile
        state = start_login(client, provider)
        assert client.get("/auth/callback", params={"state": state}).status_code == 303
        with auth.store.database.connection() as conn:
            rows = conn.execute("""
                SELECT a.id, a.plex_account_id, a.email, a.plex_username
                FROM auth_accounts a JOIN auth_sessions s ON a.id = s.account_id
            """).all()
        assert rows == [(1, "42", profile["email"], profile["username"])]

    from musicmind.clients.database.console import query_catalogue
    from musicmind.models.errors import InvalidInput

    with pytest.raises(InvalidInput):
        query_catalogue(auth.store.database, "SELECT email FROM auth_accounts", 10)


def test_existing_owner_sessions_are_linked_during_idempotent_migration(tmp_path):
    database = Database(tmp_path / "musicmind.sqlite")
    store = AuthStore(database)
    auth = OwnerAuth(store, lambda: SERVER, lambda: 50)
    with database.connection() as conn:
        conn.execute("""CREATE TABLE auth_sessions (
            key TEXT PRIMARY KEY, server_id TEXT NOT NULL, subject TEXT NOT NULL, expires REAL NOT NULL)""")
        conn.execute("INSERT INTO auth_sessions VALUES (?, ?, ?, ?)",
                     (auth.digest("legacy-session"), SERVER, "42", 100))

    store.initialize()
    store.initialize()
    assert auth.valid("legacy-session")
    assert not OwnerAuth(store, lambda: "another-server", lambda: 50).valid("legacy-session")
    with database.connection() as conn:
        migrated = conn.execute("SELECT id, email, plex_username FROM auth_accounts").one()
        assert tuple(migrated) == (1, None, None)
        conn.execute("UPDATE auth_accounts SET role = ? WHERE id = ?", ("member", migrated.id))
    assert not auth.valid("legacy-session")


def test_shared_account_requires_enablement_and_members_cannot_use_admin_routes(installation):
    client, auth, _, provider = installation
    owner, _ = auth.start_session(PlexLogin(PlexIdentity("42", "owner@example.test", "owner"), True), None)
    user = PlexIdentity("43", "friend@example.test", "friend")
    provider.update(
        profile={"id": 43, "email": user.email, "username": user.username},
        resources=[{"clientIdentifier": SERVER, "owned": False, "provides": "server"}],
        shared_users=[user],
    )

    state = start_login(client, provider)
    denied = client.get("/auth/callback", params={"state": state})
    assert denied.status_code == 403
    assert denied.json()["code"] == "account_disabled"

    auth.set_user_access(owner, user, "member", True)
    state = start_login(client, provider)
    signed_in = client.get("/auth/callback", params={"state": state})
    assert signed_in.headers["location"] == "/auth"
    assert "signed in with Plex as member" in client.get("/auth").text
    assert client.get("/api/v1/library").status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("wss://musicmind.example.test/_event", headers={"Origin": ORIGIN}):
            pass

    auth.set_user_access(owner, user, "member", False)
    assert client.get("/api/v1/library").status_code == 401

    auth.set_user_access(owner, user, "admin", True)
    state = start_login(client, provider)
    assert client.get("/auth/callback", params={"state": state}).headers["location"] == "/"
    assert client.get("/api/v1/library").status_code == 200

    admin = client.cookies[SESSION]
    assert client.post("/auth/connect", headers={"Origin": ORIGIN}).status_code == 403
    unrelated = PlexIdentity("44", "other@example.test", "other")
    with pytest.raises(PermissionError):
        auth.set_user_access(admin, unrelated, "admin", True)
    auth.set_user_access(admin, unrelated, "member", True)
    assert auth.user_grants(admin)[1]["44"].role == "member"
    assert auth.user_grants(admin)[1]["44"].enabled
    with pytest.raises(PermissionError):
        auth.set_user_access(admin, user, "member", False)
    auth.set_user_access(owner, user, "member", True)
    assert client.get("/api/v1/library").status_code == 401


def test_plex_directory_filters_pending_shares_other_servers_and_libraries():
    from types import SimpleNamespace

    from musicmind.clients.plex_directory import PlexDirectory

    def share(server=SERVER, *, pending=False, library="Music"):
        return SimpleNamespace(machineIdentifier=server, pending=pending, allLibraries=False,
                               sections=lambda: [SimpleNamespace(title=library, type="artist")])

    def user(account_id, shared, *, home=False):
        return SimpleNamespace(id=account_id, email=None if home else f"user{account_id}@example.test",
                               username="" if home else f"plex{account_id}", title=f"profile{account_id}",
                               home=home, servers=[shared])

    account = Mock()
    account.resources.return_value = [SimpleNamespace(clientIdentifier=SERVER, provides=["server"], owned=True)]
    account.users.return_value = [
        user(1, share()), user(2, share("different-server")),
        user(3, share(pending=True)), user(4, share(library="Other")), user(5, share(), home=True),
    ]
    directory = PlexDirectory(lambda: SimpleNamespace(PLEX_TOKEN="fixture-token", PLEX_ACCOUNT_TOKEN="", MUSIC_LIB="Music"),
                              Mock(return_value=account), Mock())
    assert directory.users(SERVER) == [
        PlexIdentity("1", "user1@example.test", "plex1"), PlexIdentity("5", None, "profile5", True),
    ]


def test_connect_uses_separate_credentials_and_normal_sign_in_does_not_store_them(installation):
    client, auth, _, provider = installation
    settings = provider["settings"]
    assert client.post("/auth/connect", headers={"Origin": ORIGIN}).status_code == 401
    state = start_login(client, provider)
    assert client.get("/auth/callback", params={"state": state}).status_code == 303
    assert not settings.view().configured["PLEX_TOKEN"]
    assert 'action="/auth/connect"' not in client.get("/auth").text
    assert provider["server_calls"] == 0
    assert client.post("/auth/connect", headers={"Origin": "https://elsewhere.example.test"}).status_code == 403

    state = start_login(client, provider, connect=True)
    response = client.get("/auth/callback", params={"state": state})
    assert response.headers["location"] == "/settings"
    assert provider["server_calls"] == 1
    runtime = settings.runtime()
    assert runtime.PLEX_URL == SERVER_URL
    assert runtime.PLEX_TOKEN == "fixture-server-token"
    assert runtime.PLEX_ACCOUNT_TOKEN == "fixture-plex-token"
    assert "fixture-server-token" not in urlsplit(response.headers["location"]).geturl()
    with auth.store.database.connection() as conn:
        values = conn.execute("SELECT values_json, encrypted_secrets FROM installation_settings").one()
    for secret in (b"fixture-server-token", b"fixture-plex-token"):
        assert secret not in values[0].encode()
        assert secret not in values[1]
    assert client.post("/auth/logout", headers={"Origin": ORIGIN}).status_code == 303
    assert settings.runtime().PLEX_TOKEN == "fixture-server-token"
    settings.update(settings.view().revision, {}, {"PLEX_TOKEN": None})
    assert not settings.runtime().PLEX_ACCOUNT_TOKEN


@pytest.mark.parametrize("changed", ["owner", "origin", "server", "revision", "session"])
def test_connect_refuses_changed_owner_server_settings_or_session(installation, changed):
    client, auth, _, provider = installation
    settings = provider["settings"]
    state = start_login(client, provider)
    assert client.get("/auth/callback", params={"state": state}).status_code == 303
    if changed == "origin":
        settings.update(settings.view().revision, {"PLEX_URL": "https://unadvertised.example.test"}, {})
    state = start_login(client, provider, connect=True)
    if changed == "owner":
        provider["profile"]["id"] = 101
    elif changed == "server":
        provider["server_identifier"] = "different-server"
    elif changed == "revision":
        settings.update(settings.view().revision, {"MUSIC_LIB": "New library"}, {})
    elif changed == "session":
        auth.revoke(client.cookies[SESSION])
    assert client.get("/auth/callback", params={"state": state}).status_code in (403, 409)
    assert not settings.view().configured["PLEX_TOKEN"]
    if changed in ("owner", "origin", "session"):
        assert provider["server_calls"] == 0


def test_fresh_owner_login_selects_only_enabled_home_profiles_and_respects_the_pin(installation):
    import re

    from musicmind.clients.plex_directory import PlexDirectoryError

    client, auth, _, provider = installation
    owner, _ = auth.start_session(PlexLogin(PlexIdentity("42", "owner@example.test", "plex-owner"), True), None)
    managed = PlexIdentity("43", None, "Child profile", True)
    disabled = PlexIdentity("44", None, "Disabled profile", True)
    friend = PlexIdentity("45", "friend@example.test", "Shared friend")
    auth.set_user_access(owner, managed, "member", True)
    auth.set_user_access(owner, friend, "member", True)
    provider["shared_users"] = [managed, disabled, friend]
    directory = provider["directory"]

    def switch(server_id, token, profile_id, pin):
        assert (server_id, token, profile_id) == (SERVER, "fixture-plex-token", managed.account_id)
        if pin != "2468":
            raise PlexDirectoryError("Plex rejected the profile PIN.")
        return PlexLogin(managed, False)

    directory.switch_profile.side_effect = switch

    def picker():
        state = start_login(client, provider)
        result = client.get("/auth/callback", params={"state": state})
        assert result.status_code == 200
        assert "Choose a Plex profile" in result.text
        assert "Child profile" in result.text and "plex-owner" in result.text
        assert "Disabled profile" not in result.text and "Shared friend" not in result.text
        assert "fixture-plex-token" not in result.text
        assert SESSION not in client.cookies
        return re.search(r'name="state" value="([^"]+)"', result.text).group(1)

    data = {"profile_id": "43", "pin": "0000", "state": picker()}
    assert client.post("/auth/profile", headers={"Origin": "https://other.example.test"}, data=data).status_code == 403
    directory.switch_profile.assert_not_called()
    assert client.post("/auth/profile", headers={"Origin": ORIGIN}, data=data).status_code == 403
    assert client.post("/auth/profile", headers={"Origin": ORIGIN}, data=data).status_code == 400

    data.update(pin="2468", state=picker())
    assert client.post("/auth/profile", headers={"Origin": ORIGIN}, data=data).headers["location"] == "/auth"
    assert auth.account(client.cookies[SESSION]).plex_account_id == "43"
    assert client.get("/api/v1/library").status_code == 403


def test_owner_pin_still_requires_profile_selection_without_an_available_roster(installation):
    client, _, _, provider = installation
    provider["profile"]["protected"] = True
    state = start_login(client, provider)
    result = client.get("/auth/callback", params={"state": state})
    assert "Choose a Plex profile" in result.text
    assert SESSION not in client.cookies


def test_home_switch_requires_a_token_from_plex_before_accepting_the_profile():
    from types import SimpleNamespace
    from xml.etree.ElementTree import Element

    from musicmind.clients.plex_directory import PlexDirectory, PlexDirectoryError

    owner, media_server, selected = Mock(), Mock(), Mock()
    owner.id = 42
    owner.HOMEUSERS = "https://plex.tv/api/home/users"
    owner.findItems.return_value = [SimpleNamespace(id=43, title="Child profile", protected=True)]
    owner.query.side_effect = [Element("MediaContainer"), Element("User")]
    upstream = Mock()
    upstream.__enter__ = Mock(return_value=upstream)
    upstream.__exit__ = Mock(return_value=False)
    factory = Mock(side_effect=[owner, owner, selected])
    directory = PlexDirectory(Mock(), factory, lambda: upstream)
    with pytest.raises(PlexDirectoryError, match="did not authorize"):
        directory.switch_profile(SERVER, "fresh-owner-token", "43", "2468")
    assert factory.call_count == 1

    owner.query.side_effect = [Element("MediaContainer"), Element("User", {"authenticationToken": "profile-token"})]
    media_server.clientIdentifier, media_server.owned, media_server.provides = SERVER, False, ["server"]
    selected.id, selected.email, selected.username = 43, None, ""
    selected.resources.return_value = [media_server]
    assert directory.switch_profile(SERVER, "fresh-owner-token", "43", "2468") == PlexLogin(
        PlexIdentity("43", None, "Child profile", True), False,
    )
    owner.query.assert_called_with("https://plex.tv/api/home/users/43/switch",
                                   method=upstream.post, params={"pin": "2468"})
