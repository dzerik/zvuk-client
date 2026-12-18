"""HTTP contracts for the subset of Tiny used by the client."""

from dataclasses import dataclass
from typing import Literal, TypedDict

BASE_URL = "https://zvuk.com/api/"
AUTH_HEADER = "X-Auth-Token"
ID_PATTERN = r"[0-9]{1,20}"


class NoParams(TypedDict):
    pass


class SearchParams(TypedDict):
    query: str
    type: str
    limit: int


class LyricsParams(TypedDict):
    track_id: str


DirectQuality = Literal["mid", "high", "flac"]


class StreamParams(TypedDict):
    id: str
    quality: DirectQuality


class StreamResult(TypedDict, total=False):
    stream: str
    quality: str
    duration: int
    expire: str
    expireDelta: int


class StreamResponse(TypedDict):
    result: StreamResult


class Identity(TypedDict, total=False):
    id: str | int | None
    is_anonymous: bool
    is_registered: bool


class Profile(Identity, total=False):
    profile: Identity | None
    token: str


class Search(TypedDict):
    search: dict


class Lyrics(TypedDict, total=False):
    lyrics: str | None
    type: str | None
    translation: str | None


class ProfileResponse(TypedDict):
    result: Profile


class SearchResponse(TypedDict):
    result: Search


class LyricsResponse(TypedDict):
    result: Lyrics | None


@dataclass(frozen=True, slots=True)
class Endpoint:
    """GET endpoint with the query fields sent and response fields consumed."""

    path: str
    params: type
    response: type
    summary: str
    requires_token: bool = True

    @property
    def url(self) -> str:
        return BASE_URL + self.path


PROFILE = Endpoint(
    "tiny/profile",
    NoParams,
    ProfileResponse,
    "Start a guest session or verify a personal profile",
    requires_token=False,
)
SEARCH = Endpoint("tiny/search", SearchParams, SearchResponse, "Search the catalogue by category")
LYRICS = Endpoint(
    "tiny/lyrics", LyricsParams, LyricsResponse, "Get lyrics and an optional translation"
)
STREAM = Endpoint(
    "tiny/track/stream",
    StreamParams,
    StreamResponse,
    "Request an authorized progressive stream link",
)
ENDPOINTS = (PROFILE, SEARCH, LYRICS, STREAM)
