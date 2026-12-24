"""Same-origin owner authentication for HTTP and the Reflex event transport."""

from functools import partial
from http.cookies import CookieError, SimpleCookie
from secrets import token_urlsafe

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse
from starlette.websockets import WebSocket

from musicmind.application.auth import LOGIN_SECONDS, SESSION_SECONDS, OwnerAuth
from musicmind.application.settings import SettingsService
from musicmind.clients.plex_directory import PlexDirectory, PlexDirectoryError
from musicmind.clients.plex_auth import PlexAccessRequired, PlexSignIn, PlexSignInError
from musicmind.models.settings import SettingsError
from musicmind_ui.auth_page import AUTH_HEADERS, render_auth_page, render_profile_picker
from musicmind_ui.http_policy import problem

SESSION = "__Host-musicmind-session"
LOGIN = "__Host-musicmind-login"
HOME = "__Host-musicmind-home"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def session_from_cookie_header(header):
    try:
        cookie = SimpleCookie(header).get(SESSION)
    except CookieError:
        return None
    return cookie.value if cookie else None


def plex_redirect(auth: OwnerAuth, authorization):
    data = dict(authorization)
    url = data.pop("url")
    browser_key = auth.start_login(data)
    response = RedirectResponse(url, status_code=303, headers=AUTH_HEADERS)
    response.set_cookie(LOGIN, browser_key, max_age=LOGIN_SECONDS, secure=True, httponly=True, samesite="lax")
    return response


def sign_in_problem(request: Request, status: int, code: str, message: str, *, connect_error=False):
    if "text/html" in request.headers.get("accept", ""):
        return render_auth_page(message=message, status=status, connect_error=connect_error)
    return problem(status, code, message)


def install_routes(api: FastAPI, auth: OwnerAuth, plex: PlexSignIn, directory: PlexDirectory,
                   settings: SettingsService):
    @api.get("/auth", include_in_schema=False)
    async def account(request: Request):
        account = await run_in_threadpool(auth.account, request.cookies.get(SESSION))
        return render_auth_page(signed_in=account is not None, role=account.role if account else "")

    @api.get("/auth/login", include_in_schema=False)
    async def login(request: Request):
        try:
            authorization = await run_in_threadpool(plex.authorization)
        except PlexSignInError:
            return sign_in_problem(request, 502, "identity_provider_unavailable",
                                   "Plex sign-in is temporarily unavailable. Try again in a moment.")
        return await run_in_threadpool(plex_redirect, auth, authorization)

    @api.post("/auth/connect", include_in_schema=False)
    async def connect(request: Request):
        session = request.cookies.get(SESSION)
        owner = await run_in_threadpool(auth.account, session)
        if owner is None or owner.role != "owner":
            return sign_in_problem(request, 403, "owner_required", "Only the Plex owner can connect background jobs.")
        try:
            saved = await run_in_threadpool(settings.view)
            authorization = await run_in_threadpool(plex.authorization)
        except (PlexSignInError, SettingsError) as exc:
            return sign_in_problem(request, 503, "plex_connection_failed", str(exc), connect_error=True)
        authorization.update(
            connect_session=auth.digest(session), revision=saved.revision, server_url=saved.values["PLEX_URL"],
        )
        return await run_in_threadpool(plex_redirect, auth, authorization)

    async def finish_connection(request, data):
        session = request.cookies.get(SESSION)
        owner = await run_in_threadpool(auth.account, session)
        if owner is None or owner.role != "owner" or auth.digest(session) != data["connect_session"]:
            return sign_in_problem(request, 403, "owner_required", "Start the connection again from the signed-in owner session.")
        try:
            connection = await run_in_threadpool(plex.connection, data, owner.plex_account_id)
            if await run_in_threadpool(auth.account, session) != owner:
                return sign_in_problem(request, 403, "owner_required", "Your owner session ended. Start the connection again.")
            await run_in_threadpool(
                settings.update, data["revision"], {"PLEX_URL": connection.server_url},
                {"PLEX_TOKEN": connection.server_token, "PLEX_ACCOUNT_TOKEN": connection.account_token},
            )
        except PlexAccessRequired as exc:
            return sign_in_problem(request, 403, "owner_required", str(exc), connect_error=True)
        except (PlexSignInError, SettingsError) as exc:
            return sign_in_problem(request, 409, "plex_connection_failed", str(exc), connect_error=True)
        response = RedirectResponse("/settings", status_code=303, headers=AUTH_HEADERS)
        response.delete_cookie(LOGIN, secure=True, httponly=True, samesite="lax")
        return response

    async def finish_sign_in(request, login):
        session, account = await run_in_threadpool(auth.start_session, login, request.cookies.get(SESSION))
        if account is None:
            return sign_in_problem(request, 403, "account_disabled", "Ask a MusicMind administrator to enable your account.")
        response = RedirectResponse("/" if account.can_manage_users else "/auth", status_code=303, headers=AUTH_HEADERS)
        response.delete_cookie(LOGIN, secure=True, httponly=True, samesite="lax")
        response.delete_cookie(HOME, secure=True, httponly=True, samesite="lax")
        response.set_cookie(SESSION, session, max_age=SESSION_SECONDS, secure=True, httponly=True, samesite="lax")
        return response

    @api.post("/auth/profile", include_in_schema=False)
    async def choose_profile(request: Request):
        form = await request.form()
        profile_id, pin, state = (form.get(name, "") for name in ("profile_id", "pin", "state"))
        if not all(isinstance(value, str) for value in (profile_id, pin, state)):
            return sign_in_problem(request, 400, "invalid_profile", "Choose a Plex profile and try again.")
        if pin and (len(pin) != 4 or not pin.isascii() or not pin.isdecimal()):
            return sign_in_problem(request, 400, "invalid_pin", "Enter the four-digit Plex PIN.")
        browser_key = request.cookies.get(HOME)
        data = await run_in_threadpool(auth.consume_login, browser_key, state) if browser_key and state else None
        if not data or profile_id not in data.get("profiles", ()):
            return sign_in_problem(request, 400, "invalid_profile", "The profile selection expired. Sign in again.")
        try:
            token = (await run_in_threadpool(settings.key.open, data["home_token"].encode("ascii"))).decode()
            server_id = await run_in_threadpool(lambda: auth.server_id)
            login = await run_in_threadpool(directory.switch_profile, server_id, token, profile_id, pin)
            if login.identity.account_id != profile_id or login.owns_server != (profile_id == data["owner_id"]):
                raise PlexDirectoryError("Plex returned a different profile. Sign in again.")
        except (PlexDirectoryError, SettingsError) as exc:
            return sign_in_problem(request, 403, "profile_switch_failed", str(exc))
        return await finish_sign_in(request, login)

    @api.get("/auth/callback", include_in_schema=False)
    async def callback(request: Request):
        browser_key = request.cookies.get(LOGIN, "")
        state = request.query_params.get("state", "")
        data = None
        if browser_key and state:
            data = await run_in_threadpool(auth.consume_login, browser_key, state)
        if not data:
            return sign_in_problem(request, 400, "invalid_login",
                                   "Sign-in expired or was cancelled. Try signing in again.")
        if "connect_session" in data:
            return await finish_connection(request, data)
        try:
            login, token = await run_in_threadpool(plex.authenticate, data)
            if login.owns_server:
                try:
                    server_id = await run_in_threadpool(lambda: auth.server_id)
                    users = await run_in_threadpool(directory.users, server_id)
                    home_users = await run_in_threadpool(auth.enabled_home_users, users)
                except (PlexDirectoryError, SettingsError):
                    home_users = []
                if home_users or login.home_pin:
                    profiles = [login.identity, *home_users]
                    profile_state = token_urlsafe(32)
                    sealed = await run_in_threadpool(settings.key.seal, token.encode())
                    browser_key = await run_in_threadpool(auth.start_login, {
                        "state": profile_state, "home_token": sealed.decode("ascii"),
                        "owner_id": login.identity.account_id, "profiles": [user.account_id for user in profiles],
                    })
                    response = render_profile_picker(profiles, profile_state)
                    response.delete_cookie(LOGIN, secure=True, httponly=True, samesite="lax")
                    response.set_cookie(HOME, browser_key, max_age=LOGIN_SECONDS,
                                        secure=True, httponly=True, samesite="lax")
                    return response
            else:
                server_id = await run_in_threadpool(lambda: auth.server_id)
                users = await run_in_threadpool(directory.users, server_id)
                if not any(user.account_id == login.identity.account_id for user in users):
                    raise PlexAccessRequired
        except PlexAccessRequired:
            return sign_in_problem(request, 403, "plex_access_required", "Your Plex account needs access to the music library.")
        except PlexDirectoryError:
            return sign_in_problem(request, 503, "plex_directory_unavailable", "MusicMind could not verify your library access. Try again.")
        except (PlexSignInError, SettingsError):
            return sign_in_problem(request, 400, "invalid_identity",
                                   "MusicMind could not verify your Plex sign-in. Try again.")
        return await finish_sign_in(request, login)

    @api.post("/auth/logout", include_in_schema=False)
    async def logout(request: Request):
        if session := request.cookies.get(SESSION):
            await run_in_threadpool(auth.revoke, session)
        response = RedirectResponse("/auth", status_code=303, headers=AUTH_HEADERS)
        response.delete_cookie(SESSION, secure=True, httponly=True, samesite="lax")
        response.headers["Clear-Site-Data"] = '"storage"'
        return response


def protect(app, *, auth: OwnerAuth, origin: str):
    async def guarded(scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            await app(scope, receive, send)
            return

        request = Request(scope) if kind == "http" else None
        if request and request.method == "GET" and request.url.path in (
            "/auth", "/auth/login", "/auth/callback", "/ping",
        ):
            await app(scope, receive, send)
            return

        if kind == "websocket":
            socket = WebSocket(scope, receive, send)
            valid = partial(run_in_threadpool, auth.valid, socket.cookies.get(SESSION))
            if socket.headers.get("origin") != origin or not await valid():
                await socket.close(code=1008)
                return

            async def checked_receive():
                message = await receive()
                if message["type"] == "websocket.receive" and not await valid():
                    await send({"type": "websocket.close", "code": 1008})
                    return {"type": "websocket.disconnect", "code": 1008}
                return message

            async def checked_send(message):
                if message["type"] != "websocket.send" or await valid():
                    await send(message)

            await app(scope, checked_receive, checked_send)
            return

        if request.method == "POST" and request.url.path in ("/auth/logout", "/auth/profile"):
            if request.headers.get("origin") == origin:
                await app(scope, receive, send)
            else:
                await problem(403, "invalid_origin", "This request must come from MusicMind.")(scope, receive, send)
            return

        account = await run_in_threadpool(auth.account, request.cookies.get(SESSION))
        if account is None:
            if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
                response = RedirectResponse("/auth", status_code=303, headers=AUTH_HEADERS)
            else:
                response = problem(401, "authentication_required", "Sign in to MusicMind first.")
        elif not account.can_manage_users:
            if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
                response = RedirectResponse("/auth", status_code=303, headers=AUTH_HEADERS)
            else:
                response = problem(403, "admin_required", "A MusicMind administrator session is required.")
        elif request.headers.get("origin", origin if request.method in SAFE_METHODS else "") != origin:
            response = problem(403, "invalid_origin", "This request must come from MusicMind.")
        else:
            await app(scope, receive, send)
            return
        await response(scope, receive, send)

    return guarded
