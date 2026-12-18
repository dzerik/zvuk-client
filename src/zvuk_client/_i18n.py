"""Per-client translations. No process locale or built-in names are modified."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from gettext import GNUTranslations, NullTranslations
from importlib.resources import files

_DEFAULT = "en"
_current = ContextVar("zvuk_language", default=_DEFAULT)
_catalogs: dict[str, NullTranslations] = {"en": NullTranslations()}
# Load once alongside the module, avoiding filesystem access in async requests.
with (
    files("zvuk_client")
    .joinpath("locale", "ru", "LC_MESSAGES", "zvuk_client.mo")
    .open("rb") as _file
):
    _catalogs["ru"] = GNUTranslations(_file)


def normalize(language: str) -> str:
    """Map common BCP 47 and POSIX locale names to available catalogs."""
    if not isinstance(language, str):
        raise TypeError("language must be a string")
    key = language.strip().lower().split(".")[0].split("@")[0].replace("_", "-").split("-")[0]
    return key if key in _catalogs else _DEFAULT


def tr(message: str, language: str | None = None) -> str:
    key = _current.get() if language is None else normalize(language)
    return _catalogs[key].gettext(message)


@contextmanager
def using_language(language: str) -> Iterator[None]:
    token = _current.set(normalize(language))
    try:
        yield
    finally:
        _current.reset(token)


class Localized:
    def __init__(self, language: str):
        self._language = normalize(language)

    @property
    def language(self) -> str:
        """The normalized language for client-generated messages."""
        return self._language


def playlist_label(count: object) -> str:
    label = tr("Playlist")
    if type(count) is not int or count < 1:
        return label
    words = _catalogs[_current.get()].ngettext("{count} track", "{count} tracks", count)
    return f"{label} · {words.format(count=count)}"
