"""Library integrity, analysis status and error management."""

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request, Response

from musicmind.application.workflows import Application
from musicmind_ui.http_policy import Page, collection


def build(application: Application) -> APIRouter:
    router = APIRouter(tags=["Diagnostics"])

    @router.get("/library/assertions/{assertion_id}")
    def run_assertion(assertion_id: Annotated[str, Path(pattern=r"^[a-z0-9_]{1,100}$")]):
        return application.run_assertion(assertion_id)

    @router.get("/synapse/status")
    def synapse_status():
        return application.synapse_status()

    @router.get("/synapse/errors")
    def synapse_errors(request: Request, page: Page):
        return collection(request, application.synapse_errors_view(), page, "label")

    @router.get("/errors/counts")
    def error_counts():
        return application.admin_error_counts()

    @router.delete("/errors/{source}", status_code=204)
    def clear_errors(source: Literal["synapse", "vi", "fingerprint", "mbid-no-match"]):
        application.admin_clear_errors(source.replace("-", "_"))
        return Response(status_code=204)

    return router
