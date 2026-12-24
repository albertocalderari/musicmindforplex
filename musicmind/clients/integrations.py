"""Clients for Plex, OpenAI and Last.fm."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
import logging
import re
from threading import Lock

from openai import OpenAI
from plexapi.audio import Track
from plexapi.exceptions import NotFound as PlexNotFound, PlexApiException
from plexapi.playlist import Playlist
from plexapi.server import PlexServer
import requests

from musicmind.models.errors import IntegrationUnavailable, InvalidInput, NotFound
from musicmind.models.settings import DEFAULT_OPENAI_MODEL, RuntimeSettings, SettingsError


logger = logging.getLogger(__name__)


def playlist_editable(playlist: Playlist) -> bool:
    return playlist.isAudio and not playlist.smart


@dataclass(frozen=True)
class PublishedPlaylist:
    key: str
    count: int
    warning: str = ""


@dataclass(frozen=True)
class TrackAudio:
    response: requests.Response
    media_type: str

    def iter_bytes(self):
        try:
            yield from self.response.iter_content(chunk_size=32_768)
        finally:
            self.response.close()


_AUDIO_TYPES = {
    "aac": "audio/aac", "flac": "audio/flac", "m4a": "audio/mp4", "mp4": "audio/mp4",
    "mp3": "audio/mpeg", "ogg": "audio/ogg", "opus": "audio/ogg", "wav": "audio/wav",
    "webm": "audio/webm",
}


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
        self._playlist_edit_lock = Lock()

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
        playlist = self.server(self.settings()).fetchItem(f"/playlists/{key}")
        if not isinstance(playlist, Playlist):
            raise NotFound("Could not load playlist.")
        return playlist

    def open_track_audio(self, key: int, byte_range: str) -> TrackAudio:
        if byte_range and not re.fullmatch(r"bytes=(?:[0-9]{1,19}-[0-9]{0,19}|-[0-9]{1,19})", byte_range):
            raise InvalidInput("Use a single audio byte range.")
        settings = self.settings()
        try:
            server = self.server(settings)
            track = server.fetchItem(key)
            if not isinstance(track, Track) or track.librarySectionID != server.library.section(settings.MUSIC_LIB).key:
                raise NotFound("Track not found in the configured music library.")
            for media in track.media:
                for part in media.parts:
                    media_type = _AUDIO_TYPES.get(part.container or media.container)
                    if media_type and re.fullmatch(r"/library/parts/[0-9]+/[0-9]+/file\.[A-Za-z0-9]+", part.key or ""):
                        headers = server._headers(**{"Accept-Encoding": "identity"})
                        if byte_range:
                            headers["Range"] = byte_range
                        response = server._session.get(
                            settings.PLEX_URL.rstrip("/") + part.key, headers=headers, stream=True,
                            timeout=(5, 15), allow_redirects=False,
                        )
                        if (response.status_code in (200, 206, 416)
                                and response.headers.get("Content-Encoding", "identity") == "identity"):
                            return TrackAudio(response, media_type)
                        response.close()
                        raise IntegrationUnavailable("Plex could not stream this track.")
        except PlexNotFound:
            raise NotFound("Track not found in the configured music library.") from None
        except (PlexApiException, requests.RequestException):
            raise IntegrationUnavailable("Plex could not stream this track.") from None
        raise NotFound("No browser-compatible audio is available for this track.")

    @contextmanager
    def edit_playlist(self, key: int):
        with self._playlist_edit_lock:
            try:
                playlist = self.fetch_playlist(key)
                if not playlist_editable(playlist):
                    raise InvalidInput("Only music playlists with a fixed track list can be edited.")
                yield playlist
            except PlexNotFound:
                raise NotFound("Plex could not find the playlist or track. Refresh the playlist and try again.") from None
            except (PlexApiException, requests.RequestException):
                raise IntegrationUnavailable("Plex could not complete the edit.") from None

    @staticmethod
    def add_playlist_track(playlist: Playlist, rating_key: int):
        if any(track.ratingKey == rating_key for track in playlist.items()):
            return
        track = playlist._server.fetchItem(rating_key)
        if not isinstance(track, Track):
            raise InvalidInput("Select a music track to add.")
        playlist.addItems([track])

    @staticmethod
    def remove_playlist_entry(playlist: Playlist, entry_id: int):
        if any(track.playlistItemID == entry_id for track in playlist.items()):
            # PlexAPI resolves by rating key, which can match the wrong duplicate.
            server = playlist._server
            server.query(f"{playlist.key}/items/{entry_id}", method=server._session.delete)

    @staticmethod
    def move_playlist_entry(playlist: Playlist, entry_id: int, after: int | None):
        server = playlist._server
        suffix = f"?after={after}" if after is not None else ""
        server.query(f"{playlist.key}/items/{entry_id}/move{suffix}", method=server._session.put)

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


def generate_openai_response(client: OpenAI, *, model: str = DEFAULT_OPENAI_MODEL, **request):
    return client.responses.create(model=model, reasoning={"effort": "low"}, store=False, **request)


class OpenAIClient:
    def __init__(self, settings: Callable[[], RuntimeSettings], connect: Callable[..., OpenAI]):
        self.settings = settings
        self.connect = connect

    def respond(self, **request):
        key = self.settings().OPENAI_KEY
        if not key:
            raise IntegrationUnavailable("Configure OpenAI in Settings first.")
        with self.connect(api_key=key) as client:
            return generate_openai_response(client, **request)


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
