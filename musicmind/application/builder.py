"""Assemble the application from required clients."""

from musicmind.application.jobs import Jobs
from musicmind.application.playlist import PlaylistEngine
from musicmind.application.workflows import Application
from musicmind.clients.database import Database
from musicmind.clients.integrations import LastFmClient, OpenAIClient, PlexClient


def build(db: Database, plex: PlexClient, openai: OpenAIClient, lastfm: LastFmClient,
          jobs: Jobs) -> Application:
    return Application(db, plex, PlaylistEngine(db, openai, lastfm), jobs)
