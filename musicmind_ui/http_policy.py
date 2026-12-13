"""HTTP concerns specific to MusicMind. Leave Reflex events and assets alone."""

from collections import OrderedDict
from hashlib import sha256
import logging
import math
from threading import Lock
from typing import Annotated
from time import monotonic
from urllib.parse import urlencode

from fastapi import Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from musicmind.models.api import CollectionPage, Problem

PREFIX = "/api/v1"
Page = Annotated[CollectionPage, Query()]
logger = logging.getLogger(__name__)

# Redirects preserve the request method and never turn a read into a write.
_REDIRECTS = {
    "/preview": "/playlist-previews", "/create": "/playlists",
    "/onthisday": "/listening-date-previews", "/based-on": "/similarity-previews",
    "/based-on-search": "/playlist-seeds", "/query": "/library/queries",
    "/playlists": "/playlists", "/genres": "/genres", "/countries": "/countries",
    "/stats/data": "/library/statistics", "/export-csv": "/library/exports/tracks",
    "/synapse-status": "/synapse/status", "/synapse-errors": "/synapse/errors",
    "/admin/error-counts": "/errors/counts",
}


def problem(status, code, detail, headers=None):
    content = Problem(status=status, code=code, detail=detail)
    return JSONResponse(content.model_dump(), status_code=status,
                        headers={"Cache-Control": "no-store", **(headers or {})})


def migration(request):
    path = request.url.path
    if path == "/scan" or path.startswith("/admin/clear-errors/"):
        target = "POST /api/v1/library/scans" if path == "/scan" else "DELETE /api/v1/errors/{source}"
        return problem(410, "operation_retired", f"Use {target}.")
    expected_method = "POST" if path in {"/preview", "/create", "/onthisday", "/based-on", "/query"} else "GET"
    target = _REDIRECTS.get(path)
    for old, new in (("/playlist-audit-data/", "/playlists/"), ("/run/assertion/", "/library/assertions/")):
        if path.startswith(old):
            identifier = path[len(old):]
            if identifier.replace("_", "").isalnum():
                target = new + identifier
    if target:
        if request.method != expected_method:
            return problem(405, "method_not_allowed", f"Use {expected_method}.", {"Allow": expected_method})
        query = urlencode(request.query_params.multi_items())
        return RedirectResponse(PREFIX + target + ("?" + query if query else ""), status_code=307,
                                headers={"Deprecation": "@1797120000", "Cache-Control": "no-store"})


class RequestBudget:
    """Bound per-worker request bursts and the number of stored client addresses."""

    def __init__(self, limit: int, seconds: int):
        self.limit = limit
        self.seconds = seconds
        self.windows = OrderedDict()
        self.lock = Lock()

    def retry_after(self, address, now):
        with self.lock:
            start, count = self.windows.pop(address, (now, 0))
            if now >= start + self.seconds:
                start, count = now, 0
            self.windows[address] = (start, count + 1)
            if len(self.windows) > 4096:
                self.windows.popitem(last=False)
            return math.ceil(start + self.seconds - now) if count >= self.limit else 0


def install(api, budget: RequestBudget):
    @api.middleware("http")
    async def api_policy(request: Request, call_next):
        if not request.url.path.startswith(PREFIX + "/"):
            return migration(request) or await call_next(request)
        start = monotonic()
        retry = budget.retry_after(request.client.host if request.client else "unknown", start)
        if retry:
            result = problem(429, "rate_limited", "Request limit reached.", {"Retry-After": str(retry)})
        else:
            result = await call_next(request)
        result.headers.setdefault("Cache-Control", "no-store")
        result.headers["X-Content-Type-Options"] = "nosniff"
        route = request.scope.get("route")
        logger.info("API %s %s %d %.1fms", request.method, getattr(route, "path", "unmatched"),
                    result.status_code, (monotonic() - start) * 1000)
        return result


def collection(request: Request, rows, page, field, *, envelope="", metadata=None):
    """Paginate existing catalogue results without touching the Reflex representation."""
    if page.q:
        needle = page.q.casefold()
        rows = [row for row in rows if needle in str(row.get(field) or "").casefold()]
    if page.sort:
        key = field if page.sort.lstrip("-") == "name" else "count"
        if key == "count" and field not in ("tag", "country", "title"):
            return problem(400, "invalid_sort", "This collection supports name sorting only.")
        if key == "count" and field == "title":
            key = "trackCount"
        def sort_key(row):
            return (row.get(key) or 0) if key in ("count", "trackCount") else str(row.get(key) or "").casefold()
        rows = sorted(rows, key=sort_key, reverse=page.sort.startswith("-"))
    items = rows[page.offset:page.offset + page.limit]
    data = {**(metadata or {}), envelope: items} if envelope else items
    response = JSONResponse(data)
    headers = {"X-Total-Count": str(len(rows)), "Cache-Control": "private, no-cache",
               "ETag": '"' + sha256(response.body).hexdigest() + '"'}
    links = []
    for rel, offset in (("prev", max(0, page.offset - page.limit)), ("next", page.offset + page.limit)):
        if (rel == "prev" and page.offset) or (rel == "next" and offset < len(rows)):
            params = urlencode({**request.query_params, "offset": offset})
            links.append(f'<{request.url.path}?{params}>; rel="{rel}"')
    if links:
        headers["Link"] = ", ".join(links)
    validators = [tag.strip().removeprefix("W/") for tag in request.headers.get("if-none-match", "").split(",")]
    if "*" in validators or headers["ETag"] in validators:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return response
