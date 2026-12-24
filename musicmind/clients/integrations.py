"""Clients for Plex, OpenAI and Last.fm."""

from collections.abc import Callable
from dataclasses import dataclass
import logging

from openai import OpenAI
from plexapi.exceptions import NotFound as PlexNotFound, PlexApiException
from plexapi.server import PlexServer
import requests

from musicmind.models.errors import IntegrationUnavailable, InvalidInput
from musicmind.models.settings import RuntimeSettings, SettingsError


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishedPlaylist:
    key: str
    count: int
    warning: str = ""


def _delete_replaced_playlist(playlist) -> bool:
    for attempt in range(2):
        try:
            playlist.delete()
        except PlexNotFound:
            # An earlier request may have succeeded before the connection failed.
            return True
        except (requests.ConnectionError, requests.Timeout) as exc:
            if not attempt:
                continue
            logger.warning("Could not remove previous Plex playlist (%s)", type(exc).__name__)
            return False
        except (PlexApiException, requests.RequestException) as exc:
            logger.warning("Could not remove previous Plex playlist (%s)", type(exc).__name__)
            return False
        return True


class PlexClient:
    def __init__(self, settings: Callable[[], RuntimeSettings],
                 connect: Callable[[str, str], PlexServer]):
        self.settings = settings
        self.connect = connect

    def server(self, settings: RuntimeSettings) -> PlexServer:
        if not settings.PLEX_URL or not settings.PLEX_TOKEN:
            raise IntegrationUnavailable("Configure Plex in Settings first.")
        return self.connect(settings.PLEX_URL, settings.PLEX_TOKEN)

    def machine_identifier(self) -> str:
        try:
            return self.server(self.settings()).machineIdentifier
        except (IntegrationUnavailable, PlexApiException, requests.RequestException):
            raise SettingsError(
                "Plex sign-in needs a reachable Plex server and valid credentials in MusicMind Settings."
            ) from None

    def list_playlists(self) -> dict:
        settings = self.settings()
        server = self.server(settings)
        return {
            "machineId": server.machineIdentifier,
            "playlists": [
                {"title": item.title, "key": item.ratingKey,
                 "trackCount": item.leafCount or 0,
                 "addedAt": int(item.addedAt.timestamp()) if item.addedAt else 0}
                for item in server.playlists(playlistType="audio")
            ],
        }

    def scan(self) -> None:
        settings = self.settings()
        self.server(settings).library.section(settings.MUSIC_LIB).update()

    def fetch_playlist(self, key: int):
        return self.server(self.settings()).fetchItem(f"/playlists/{key}")

    def publish_playlist(self, name: str, rating_keys: list, prompt: str | None) -> PublishedPlaylist:
        try:
            server = self.server(self.settings())
            tracks = []
            for key in rating_keys:
                try:
                    track_key = int(key)
                except (TypeError, ValueError):
                    continue
                try:
                    tracks.append(server.fetchItem(track_key))
                except PlexNotFound:
                    continue
            if not tracks:
                raise InvalidInput("No playlist tracks could be found in Plex.")

            existing_playlists = [playlist for playlist in server.playlists() if playlist.title == name]
            playlist = server.createPlaylist(name, items=tracks)
            key = str(playlist.ratingKey)
            if not key.isascii() or not key.isdecimal() or int(key) == 0:
                raise IntegrationUnavailable("Plex did not return a playlist identifier.")
        except (PlexApiException, requests.RequestException) as exc:
            raise IntegrationUnavailable("Plex could not publish the playlist.") from exc

        warning = ""
        for existing in existing_playlists:
            if str(existing.ratingKey) != key and not _delete_replaced_playlist(existing):
                warning = "Plex saved the new playlist. Earlier playlists with the same name may still exist."
        if prompt:
            try:
                playlist.editSummary(prompt)
            except Exception as exc:
                logger.warning("Could not set playlist summary (%s)", type(exc).__name__)
        return PublishedPlaylist(key, len(tracks), warning)


class OpenAIClient:
    def __init__(self, settings: Callable[[], RuntimeSettings], connect: Callable[..., OpenAI]):
        self.settings = settings
        self.connect = connect

    def complete(self, **request):
        key = self.settings().OPENAI_KEY
        if not key:
            raise IntegrationUnavailable("Configure OpenAI in Settings first.")
        with self.connect(api_key=key) as client:
            return client.chat.completions.create(**request)


class LastFmClient:
    def __init__(self, settings: Callable[[], RuntimeSettings], get: Callable[..., requests.Response]):
        self.settings = settings
        self.get = get

    def configured(self) -> bool:
        return bool(self.settings().LASTFM_KEY)

    def similar_artists(self, artist: str, *, limit: int) -> list[str]:
        key = self.settings().LASTFM_KEY
        if not key:
            return []
        params = {"method": "artist.getsimilar", "artist": artist, "api_key": key,
                  "format": "json", "limit": limit}
        try:
            response = self.get("https://ws.audioscrobbler.com/2.0/", params=params, timeout=10)
            response.raise_for_status()
            return [entry["name"] for entry in response.json().get("similarartists", {}).get("artist", [])]
        except (requests.RequestException, KeyError, TypeError, ValueError):
            return []
