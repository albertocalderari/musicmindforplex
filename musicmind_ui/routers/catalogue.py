"""Browse genres and countries in the catalogue."""

from fastapi import APIRouter, Request

from musicmind.application.workflows import Application
from musicmind_ui.http_policy import Page, collection


def build(application: Application) -> APIRouter:
    router = APIRouter(tags=["Catalogue"])

    @router.get("/genres")
    def genres(request: Request, page: Page):
        return collection(request, application.genres(), page, "tag")

    @router.get("/countries")
    def countries(request: Request, page: Page):
        return collection(request, application.countries(), page, "country")

    return router
