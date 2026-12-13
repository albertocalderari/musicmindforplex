"""Stateless HTTP adapters hosted with the Reflex backend."""

import logging

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
import openai

from musicmind.application.workflows import Application
from musicmind.models.api import Problem
from musicmind.models.errors import IntegrationUnavailable, InvalidInput, NotFound, PlaylistScanFailed
from musicmind_ui.http_policy import PREFIX, RequestBudget, install, problem
from musicmind_ui.routers import catalogue, diagnostics, library, playlists

logger = logging.getLogger(__name__)


def openai_failure(exc: openai.OpenAIError) -> tuple[int, dict, dict]:
    code = getattr(exc, "code", None)
    headers = {}
    if isinstance(exc, openai.RateLimitError):
        status = 429
        if code == "insufficient_quota":
            message = "OpenAI quota exhausted. Check your OpenAI plan and billing."
        else:
            message = "OpenAI is rate limiting requests. Wait a moment and try again."
            code = code or "rate_limited"
        retry_after = exc.response.headers.get("retry-after")
        if retry_after:
            headers["Retry-After"] = retry_after
    elif isinstance(exc, openai.AuthenticationError):
        status, code = 502, "openai_auth"
        message = "OpenAI rejected the API key. Check the key in Settings."
    elif isinstance(exc, openai.APIConnectionError):
        status, code = 504, "openai_unreachable"
        message = "Could not reach OpenAI. Check the server's internet connection."
    else:
        status, code = 502, "openai_error"
        message = "OpenAI returned an error."
    return status, {"error": message, "code": code}, headers


def build(application: Application) -> FastAPI:
    api = FastAPI(title="MusicMind for Plex", version="1.0.0",
                  description="Private library API. Serve behind authenticated HTTPS ingress.")
    install(api, RequestBudget(limit=120, seconds=60))
    routes = APIRouter(prefix=PREFIX, responses={
        status: {"model": Problem} for status in (400, 404, 422, 429, 500, 502, 503, 504)
    })

    @api.exception_handler(openai.OpenAIError)
    async def openai_error(request: Request, exc: openai.OpenAIError):
        status, content, headers = openai_failure(exc)
        return problem(status, content["code"] or "openai_error", content["error"], headers)

    @api.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        error = exc.errors()[0]
        # Unknown JSON property names may contain private data too.
        location = "request" if error["type"] == "extra_forbidden" else ".".join(map(str, error["loc"]))
        return problem(422, "invalid_request", f'{location}: {error["msg"]}')

    @api.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return problem(exc.status_code, "http_error", str(exc.detail), exc.headers)

    @api.exception_handler(InvalidInput)
    async def input_error(request: Request, exc: InvalidInput):
        return problem(400, "invalid_input", str(exc))

    @api.exception_handler(NotFound)
    async def not_found(request: Request, exc: NotFound):
        return problem(404, "not_found", str(exc))

    @api.exception_handler(IntegrationUnavailable)
    async def unavailable(request: Request, exc: IntegrationUnavailable):
        return problem(503, "unavailable", str(exc))

    @api.exception_handler(PlaylistScanFailed)
    async def scan_failed(request: Request, exc: PlaylistScanFailed):
        return problem(502, "scan_failed", str(exc))

    @api.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        logger.error("MusicMind request failed (%s)", type(exc).__name__)
        return problem(500, "internal_error", "MusicMind could not complete the request.")

    feature_routers = (
        playlists.build(application),
        library.build(application),
        catalogue.build(application),
        diagnostics.build(application),
    )
    for router in feature_routers:
        routes.include_router(router)
    api.include_router(routes)

    # Reflex mounts its catch-all ASGI application last. Reserve API misses here
    # so the UI cannot turn a wrong HTTP method into an HTML or plain-text 404.
    @api.api_route(PREFIX + "/{unmatched:path}", include_in_schema=False,
                   methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"])
    async def api_miss(unmatched: str):
        path = f"/{unmatched}"
        allowed = sorted({
            method
            for router in feature_routers
            for route in router.routes
            if route.path_regex.fullmatch(path)
            for method in route.methods
        })
        if allowed:
            return problem(405, "method_not_allowed", "Method not allowed.", {"Allow": ", ".join(allowed)})
        return problem(404, "not_found", "Unknown API resource.")

    return api
