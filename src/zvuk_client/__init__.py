"""Async and synchronous clients for the Zvuk music service."""

from ._generated import operations
from ._rate import RateLimit
from ._tiny import DirectQuality
from .audio import AudioInfo, AudioStream, Quality, RequestedQuality, StreamSource, Tracks
from .client import Artist, Client, Playlist, PlaylistRow, Release, SearchResults, Track
from .device import DeviceLimitExceeded, load_device_id
from .errors import OperationError, RateLimitError, TransportError, ZvukError
from .login import DeviceLogin, LoginChallenge
from .sync import SyncAudioStream, SyncClient
from .zvuk_client import ZvukClient
from .zvuk_personal import PersonalAuthError, PersonalError, PersonalZvuk, TrackUnavailable

__all__ = [
    "Artist",
    "AudioInfo",
    "AudioStream",
    "Tracks",
    "Quality",
    "DirectQuality",
    "StreamSource",
    "RequestedQuality",
    "Client",
    "SyncClient",
    "SyncAudioStream",
    "DeviceLogin",
    "LoginChallenge",
    "DeviceLimitExceeded",
    "load_device_id",
    "OperationError",
    "Track",
    "PlaylistRow",
    "Playlist",
    "Release",
    "SearchResults",
    "TransportError",
    "RateLimitError",
    "RateLimit",
    "operations",
    "PersonalAuthError",
    "PersonalError",
    "PersonalZvuk",
    "TrackUnavailable",
    "ZvukClient",
    "ZvukError",
]
