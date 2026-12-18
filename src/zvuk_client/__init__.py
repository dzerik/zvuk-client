"""Async clients for the Zvuk music service."""

from ._generated import operations
from .audio import AudioInfo, AudioStream, Quality, RequestedQuality, Tracks
from .client import Artist, Client, PlaylistRow, Track
from .device import DeviceLimitExceeded, load_device_id
from .errors import OperationError, TransportError, ZvukError
from .login import DeviceLogin, LoginChallenge
from .zvuk_client import ZvukClient
from .zvuk_personal import PersonalAuthError, PersonalError, PersonalZvuk, TrackUnavailable

__all__ = [
    "Artist",
    "AudioInfo",
    "AudioStream",
    "Tracks",
    "Quality",
    "RequestedQuality",
    "Client",
    "DeviceLogin",
    "LoginChallenge",
    "DeviceLimitExceeded",
    "load_device_id",
    "OperationError",
    "Track",
    "PlaylistRow",
    "TransportError",
    "operations",
    "PersonalAuthError",
    "PersonalError",
    "PersonalZvuk",
    "TrackUnavailable",
    "ZvukClient",
    "ZvukError",
]
