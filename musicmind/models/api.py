"""Request and error contracts for the stateless MusicMind API."""

from datetime import date as CalendarDate
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
Prompt = Annotated[str, StringConstraints(max_length=4096)]
Count = Annotated[int, Field(ge=1, le=500)]
NonNegative = Annotated[int, Field(ge=0, le=2_147_483_647)]


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def inputs(self) -> dict:
        return self.model_dump(mode="json", exclude_none=True, exclude_unset=True)


class Playlist(RequestBody):
    name: Label
    rating_keys: list[Label] = Field(min_length=1, max_length=5000)
    prompt: Prompt = ""


class CreatedPlaylist(BaseModel):
    success: Literal[True]
    name: str
    count: int
    key: str
    warning: str | None = Field(
        default=None, description="Earlier playlists with the same name may still exist."
    )


class Preview(RequestBody):
    order: Literal["BPM flow", "BPM ascending", "BPM descending", "Best match"] = "BPM flow"
    limit: Count = 30
    max_per_artist: Count = 3


class DatePreview(Preview):
    date: CalendarDate
    max_per_artist: Count = 1


class SeedPreview(Preview):
    type: Literal["artist", "track"]
    rating_key: Label | None = None
    value: Label | None = None
    seed_label: Label | None = None


class PromptPreview(Preview):
    prompt: Prompt = ""
    buckets: list[Label] = Field(default_factory=list, max_length=100)
    unplayed: bool = False
    genre: Label | None = None
    min_year: int | None = Field(default=None, ge=1, le=9999)
    max_year: int | None = Field(default=None, ge=1, le=9999)
    min_plays: NonNegative | None = None
    max_plays: NonNegative | None = None
    popularity_min: NonNegative | None = None
    min_rating: float | None = Field(default=None, ge=0, le=10)
    gender: Label | None = None
    country: Label | None = None
    era: Label | None = None
    instrumental: bool = False
    vocal_tolerance: float | None = Field(default=None, ge=0, le=1)
    bpm_min: NonNegative | None = None
    bpm_max: NonNegative | None = None
    danceability: Literal["low", "medium", "high"] | None = None


class LibraryQuery(RequestBody):
    sql: str = Field(min_length=1, max_length=16384)


class Problem(BaseModel):
    status: int
    code: str
    detail: str


class CollectionPage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    limit: int = Field(default=100, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=2_147_483_647)
    q: str = Field(default="", max_length=256)
    sort: Literal["name", "-name", "count", "-count"] | None = None
