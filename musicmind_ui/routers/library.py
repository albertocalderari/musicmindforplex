"""Library queries, statistics, exports and Plex scans."""

import csv
import io
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from musicmind.application.workflows import Application
from musicmind.models.api import LibraryQuery


CSV_COLUMNS = (
    "rating_key", "title", "artist", "album", "genre", "year", "play_count",
    "user_rating", "popularity_rating_count", "tags", "bpm", "key", "scale",
    "danceability", "vi_verdict", "vi_p_voice", "vi_p_inst",
)
TileLimit = Annotated[int, Query(ge=1, le=500)]
AudioContent = {"audio/*": {"schema": {"type": "string", "format": "binary"}}}


def build(application: Application) -> APIRouter:
    router = APIRouter(tags=["Library"])

    @router.post("/library/queries")
    def query(data: LibraryQuery, limit: Annotated[int, Query(ge=1, le=1000)] = 100):
        return application.query({**data.inputs(), "limit": limit})

    @router.get("/library/statistics")
    def stats(genre_limit: TileLimit = 10, artist_limit: TileLimit = 10, country_limit: TileLimit = 10):
        return application.stats_data(genre_limit, artist_limit, country_limit)

    @router.get("/library/tracks/{track_key}/audio", response_class=StreamingResponse,
                responses={200: {"content": AudioContent},
                           206: {"description": "Requested audio bytes", "content": AudioContent},
                           416: {"description": "Invalid byte range"}})
    def track_audio(track_key: Annotated[int, Path(gt=0, le=2**63 - 1)], request: Request):
        audio = application.open_track_audio(track_key, request.headers.get("range", ""))
        upstream = audio.response
        headers = {name: upstream.headers[name] for name in ("Accept-Ranges", "Content-Range")
                   if name in upstream.headers}
        if upstream.status_code == 416:
            upstream.close()
            return Response(status_code=416, headers=headers)
        if "Content-Length" in upstream.headers:
            headers["Content-Length"] = upstream.headers["Content-Length"]
        return StreamingResponse(audio.iter_bytes(), status_code=upstream.status_code,
                                 media_type=audio.media_type, headers=headers,
                                 background=BackgroundTask(upstream.close))

    @router.get("/library/exports/tracks", response_class=Response,
                responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}})
    def export_csv():
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(CSV_COLUMNS)
        writer.writerows(application.export_csv())
        return Response(output.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=musicmind_library_export.csv"})

    @router.post("/library/scans", status_code=202)
    def scan():
        return application.scan()

    return router
