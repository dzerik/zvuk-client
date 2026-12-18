"""Public contracts for optional synchronized lyrics and local vocal alignment."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from zvuk_client.lyrics import Lyrics
from zvuk_client.lyrics_fallback import LyricsFallback

TRACK: dict[str, Any] = dict(
    track_id="9123", artist="Группа", title="Песня", album="Альбом", duration=123.25
)
MATCH = {
    "artistName": "Группа",
    "trackName": "Песня",
    "albumName": "Альбом",
    "duration": 122,
    "instrumental": False,
    "syncedLyrics": "[00:01.00]Первая строка\n[00:03.80]Вторая",
}
PLAIN = Lyrics("Первая строка\nВторая", None, False, "zvuk", None)


async def test_lookup_is_opt_in_and_keeps_native_timing_and_instrumentals():
    def offline(request):
        pytest.fail("No metadata may leave the caller")

    source = LyricsFallback(transport=httpx.MockTransport(offline))
    assert await source.resolve(PLAIN, **TRACK) is PLAIN
    assert await source.resolve(None, **TRACK) is None
    for lyrics in (
        Lyrics(None, None, True, "zvuk", None),
        Lyrics(None, "[00:01.00]Первая", False, "zvuk", [(1.0, "Первая")]),
        Lyrics(None, None, False, "zvuk", None, "[0,1000](0,1000,0)Первая"),
    ):
        assert await source.resolve(lyrics, **TRACK, enabled=True) is lyrics
    await source.aclose()


async def test_lookup_sends_only_signature_and_caches_by_recording(monkeypatch, caplog):
    monkeypatch.setenv("ZVUK_TOKEN", "personal")
    requests = []

    def answer(request):
        requests.append(request)
        return httpx.Response(200, headers={"set-cookie": "id=123"}, json=MATCH)

    source = LyricsFallback(transport=httpx.MockTransport(answer))
    caplog.set_level("INFO")
    result = await source.resolve(PLAIN, **TRACK, enabled=True)
    assert result and result.source == "lrclib"
    assert result.timeline == [(1, "Первая строка"), (3.8, "Вторая")]
    result.timeline.clear()
    cached = await source.resolve(None, **TRACK, enabled=True)
    assert cached and cached.timeline == [(1, "Первая строка"), (3.8, "Вторая")]
    assert await source.resolve(PLAIN, **TRACK) is PLAIN
    other: dict[str, Any] = dict(TRACK, track_id="412")
    await source.resolve(None, **other, enabled=True)
    other = dict(TRACK, duration=123.4)
    await source.resolve(None, **other, enabled=True)
    await source.aclose()
    assert len(requests) == 3
    for request in requests:
        assert request.url.host == "lrclib.net"
        assert request.url.path == "/api/get"
        assert dict(request.url.params) == dict(
            artist_name="Группа", track_name="Песня", album_name="Альбом", duration="123"
        )
        assert not {"authorization", "cookie", "x-auth-token"} & set(request.headers)
    assert "lrclib.net" not in caplog.text


@pytest.mark.parametrize(
    "update",
    [
        {"artistName": "Группа Cover"},
        {"trackName": "Песня (live)"},
        {"duration": 126},
        {"duration": True},
        {"albumName": "Альбом Deluxe"},
        {"instrumental": True},
        {"syncedLyrics": "just text"},
        {"syncedLyrics": "[02:04.99]after end"},
        {"syncedLyrics": "[00:20.00]"},
        {"syncedLyrics": None},
    ],
)
async def test_mismatch_and_unsynced_results_leave_original_intact(update):
    source = LyricsFallback(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=MATCH | update))
    )
    assert await source.resolve(PLAIN, **TRACK, enabled=True) is PLAIN
    await source.aclose()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=MATCH | {"extra": "z" * 550_000}),
        httpx.Response(200, json=MATCH | {"syncedLyrics": "[00:00.01]" * 500 + "x" * 2000}),
        httpx.Response(302, headers={"location": "https://other.invalid"}, json=MATCH),
        httpx.Response(404),
        httpx.Response(503),
        None,
    ],
)
async def test_bad_external_response_degrades_locally(response):
    seen = []

    def answer(request):
        seen.append(request)
        if response is None:
            raise httpx.ReadTimeout("offline")
        return response

    source = LyricsFallback(transport=httpx.MockTransport(answer))
    assert await source.resolve(PLAIN, **TRACK, enabled=True) is PLAIN
    assert len(seen) == 1
    await source.aclose()


@pytest.mark.parametrize(
    "update", [{"duration": 0}, {"duration": float("nan")}, {"title": " "}, {"artist": ""}]
)
async def test_incomplete_signature_stays_local(update):
    source = LyricsFallback(transport=httpx.MockTransport(lambda req: pytest.fail("unsafe lookup")))
    assert await source.resolve(None, **(TRACK | update), enabled=True) is None
    await source.aclose()


def test_karaoke_estimates_use_voiced_frames_and_are_labeled():
    from zvuk_client.lyrics_fallback import karaoke_lines

    # Two distinct bursts of a 1 kHz square wave in a 2 second 16 kHz mono stem.
    silence = b"\x00\x00" * 1600
    burst = (b"\x00\x10" * 8 + b"\x00\xf0" * 8) * 100
    stem = silence * 2 + burst * 4 + silence * 5 + burst * 7 + silence * 2
    lyrics = Lyrics("One two", None, False, "zvuk", [(0.0, "One two")])
    result = karaoke_lines(lyrics, 2, vocals=stem)
    assert result[0]["timing"] == "estimated"
    assert result[0]["words"] == [
        dict(text="One ", start=0.2, end=0.6),
        dict(text="two", start=1.1, end=1.8),
    ]
    reversed_bursts = silence * 2 + burst * 7 + silence * 5 + burst * 4 + silence * 2
    assert karaoke_lines(lyrics, 2, vocals=reversed_bursts)[0]["words"][0]["end"] == 0.9
    for invalid in (None, b"", stem[:100], stem[:-1], silence * 20):
        assert karaoke_lines(lyrics, 2, vocals=invalid) == [
            dict(start=0.0, text="One two", words=[], timing="line")
        ]


def test_karaoke_keeps_native_words_and_plain_lines():
    from zvuk_client.lyrics_fallback import karaoke_lines

    native = Lyrics(None, "[00:00.00]First <00:00.73>word<00:01.50>", False, "zvuk", None)
    audio = b"\x00\x20" * 32000
    assert karaoke_lines(native, 2, vocals=audio) == [
        dict(
            text="First word",
            start=0,
            timing="synced",
            words=[
                dict(text="First ", start=0, end=0.73),
                dict(text="word", start=0.73, end=1.5),
            ],
        )
    ]
    assert [row["timing"] for row in karaoke_lines(PLAIN, 2, vocals=audio)] == ["plain", "plain"]
    lyrics = Lyrics(None, None, False, "zvuk", [(0, "One two"), (1.0, "Next")])
    result = karaoke_lines(lyrics, 2, vocals=audio)
    assert result[0]["words"][-1]["end"] <= 1
    assert result[1]["words"][0]["start"] >= 1
    result[0]["words"].clear()
    assert karaoke_lines(lyrics, 2, vocals=audio)[0]["words"]
    assert karaoke_lines(lyrics, 3, vocals=audio)[0]["timing"] == "line"


def test_estimated_without_vocals_requires_opt_in_and_timed_lines():
    from zvuk_client.lyrics_fallback import karaoke_lines

    lyrics = Lyrics("One two\nEnd", None, False, "zvuk", [(0, "One two"), (2, "End")])
    assert not karaoke_lines(lyrics, 8)[0]["words"]
    assert karaoke_lines(lyrics, 8, estimated=True)[0] == dict(
        start=0,
        text="One two",
        timing="estimated",
        words=[dict(text="One ", start=0, end=1), dict(text="two", start=1, end=2)],
    )
    assert karaoke_lines(PLAIN, 8, estimated=True)[0]["timing"] == "plain"
