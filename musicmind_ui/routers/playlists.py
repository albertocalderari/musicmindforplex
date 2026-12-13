"""Playlist creation, previews and lookup."""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response

from musicmind.application.workflows import Application
from musicmind.models.api import CreatedPlaylist, DatePreview, Playlist, PromptPreview, SeedPreview
from musicmind_ui.http_policy import PREFIX, Page, collection


def build(application: Application) -> APIRouter:
    router = APIRouter(tags=["Playlists"])

    @router.post("/playlist-previews")
    def preview(data: PromptPreview):
        return application.preview(data.inputs())

    @router.post("/playlists", status_code=201, response_model=CreatedPlaylist,
                 response_model_exclude_none=True, responses={201: {"headers": {
                     "Location": {"schema": {"type": "string"}, "description": "Created Plex playlist"}
                 }}})
    def create(data: Playlist, response: Response):
        created = application.create(data.inputs())
        response.headers["Location"] = f"{PREFIX}/playlists/{int(created['key'])}"
        return created

    @router.post("/listening-date-previews")
    def on_this_day(data: DatePreview):
        return application.onthisday(data.inputs())

    @router.post("/similarity-previews")
    def based_on(data: SeedPreview):
        return application.based_on(data.inputs())

    @router.get("/playlist-seeds")
    def based_on_search(q: Annotated[str, Query(min_length=2, max_length=256)]):
        return application.based_on_search(q)

    @router.get("/playlists")
    def playlists(request: Request, page: Page):
        payload = application.playlists()
        return collection(request, payload["playlists"], page, "title", envelope="playlists",
                          metadata={"machineId": payload["machineId"]})

    @router.get("/playlists/{playlist_key}")
    def playlist_audit(playlist_key: Annotated[int, Path(gt=0, le=2**63 - 1)]):
        return application.playlist_audit_data(playlist_key)

    return router
