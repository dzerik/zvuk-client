"""Conservative recording comparison shared by optional catalogue lookups."""

from __future__ import annotations

import re
from unicodedata import normalize


def normalized(value: object) -> str:
    """Fold case and common typographic separators, preserving all version words."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\s()\[\]–—-]+", " ", normalize("NFKC", value).casefold()).strip()


def same_duration(seconds: float, other: object) -> bool:
    """Compare actual durations within two seconds, excluding missing data."""
    return (
        isinstance(other, (int, float))
        and not isinstance(other, bool)
        and 0 < other < 10**8
        and abs(seconds - other) <= 2
    )
