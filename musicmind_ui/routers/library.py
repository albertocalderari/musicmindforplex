"""Library queries, statistics, exports and Plex scans."""

import csv
import io
from typing import Annotated

from fastapi import APIRouter, Query, Response

from musicmind.application.workflows import Application
from musicmind.models.api import LibraryQuery


CSV_COLUMNS = (
    "rating_key", "title", "artist", "album", "genre", "year", "play_count",
    "user_rating", "popularity_rating_count", "tags", "bpm", "key", "scale",
    "danceability", "vi_verdict", "vi_p_voice", "vi_p_inst",
)
TileLimit = Annotated[int, Query(ge=1, le=500)]


def build(application: Application) -> APIRouter:
    router = APIRouter(tags=["Library"])

    @router.post("/library/queries")
    def query(data: LibraryQuery, limit: Annotated[int, Query(ge=1, le=1000)] = 100):
        return application.query({**data.inputs(), "limit": limit})

    @router.get("/library/statistics")
    def stats(genre_limit: TileLimit = 10, artist_limit: TileLimit = 10, country_limit: TileLimit = 10):
        return application.stats_data(genre_limit, artist_limit, country_limit)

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
