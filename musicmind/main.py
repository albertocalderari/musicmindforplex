"""Compose the application and its clients for the Reflex entry point."""

from dataclasses import dataclass

from openai import OpenAI
from plexapi.server import PlexServer
import requests

from musicmind.application.builder import build as build_application
from musicmind.application.jobs import Jobs
from musicmind.application.settings import SettingsService
from musicmind.application.workflows import Application
from musicmind.clients.database import Database
from musicmind.clients.integrations import LastFmClient, OpenAIClient, PlexClient
from musicmind.config import build as build_settings, guard_legacy_database
from musicmind.db.schema import init_all
from musicmind.job_runtime import build_service
from musicmind.models.settings import BootstrapConfig


@dataclass(frozen=True)
class Runtime:
    database: Database
    settings: SettingsService
    jobs: Jobs
    application: Application

    def initialize_database(self) -> None:
        guard_legacy_database(self.settings.bootstrap)
        with self.database.connection() as connection:
            init_all(connection)


def build(bootstrap: BootstrapConfig) -> Runtime:
    database = Database(bootstrap.db_path)
    settings = build_settings(database, bootstrap)
    jobs = build_service(database, settings)
    application = build_application(
        database,
        PlexClient(settings.runtime, PlexServer),
        OpenAIClient(settings.runtime, OpenAI),
        LastFmClient(settings.runtime, requests.get),
        jobs,
    )
    return Runtime(database, settings, jobs, application)
