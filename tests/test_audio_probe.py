"""Identify the bytes delivered by AudioStream without relying on link names or server MIME."""

import json
import shutil
import subprocess

import httpx
import pytest

from zvuk_client import Client, OperationError, PersonalAuthError, TrackUnavailable, TransportError

from .test_api import TOKEN, mock
from .test_audio import URL, collect, source


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires FFmpeg"
)
@pytest.mark.parametrize("duration", [1.5, 8])
async def test_flac_in_mp4_matches_ffprobe(tmp_path, duration):
    path = tmp_path / "tone.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=sample_rate=48000:duration={duration}",
            "-ac",
            "2",
            "-c:a",
            "flac",
            "-strict",
            "experimental",
            path,
        ],
        check=True,
    )
    reference = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path]
        )
    )
    audio = reference["streams"][0]
    assert audio["codec_name"] == "flac"
    assert "mp4" in reference["format"]["format_name"].split(",")
    data = path.read_bytes()
    assert data[4:8] == b"ftyp" and b"dfLa" in data
    if duration == 8:
        assert data.index(b"moov") > 65536

    def cdn(request):
        if request.url.path.endswith(".mp3"):
            return httpx.Response(200, content=MP3)
        if span := request.headers.get("Range"):
            start, end = span.removeprefix("bytes=").split("-")
            first = int(start)
            last = min(int(end) if end else len(data), len(data) - 1)
            return httpx.Response(
                206,
                content=data[first : last + 1],
                headers={"Content-Range": f"bytes {first}-{last}/{len(data)}"},
            )
        return httpx.Response(200, content=data, headers={"Content-Type": "audio/flac"})

    async with Client(
        TOKEN,
        transport=mock([], source(flac=URL + ".flac", high=URL + ".mp3")),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        stream = await client.tracks.stream(42, quality="flac")
        info = await stream.probe()
        assert stream.format == "flac"
        assert (info.container, info.codec, info.mime_type) == ("mp4", "flac", "audio/mp4")
        assert info.sample_rate == int(audio["sample_rate"])
        assert info.channels == audio["channels"]
        assert info.bits_per_sample == int(audio["bits_per_raw_sample"])
        assert info.duration == pytest.approx(float(audio["duration"]))
        assert info.size_bytes == len(data)
        assert await collect(stream) == data
        compatible = await client.tracks.playable(42, supported={("mp4", "flac"), ("mp3", "mp3")})
        assert compatible.quality == "flac" and await compatible.probe() == info
        fallback = await client.tracks.playable(42, supported={("flac", "flac"), ("mp3", "mp3")})
        assert fallback.quality == "high" and await collect(fallback) == MP3


# STREAMINFO from a 48 kHz stereo tone. The byte counts need no external tools.
RAW_FLAC = bytes.fromhex(
    "664c6143 80000022 12001200 00034a00 05170bb8 02f00001 1940efbd5035 957d4bf9 3d0ef18e ced50905"
)


async def test_raw_flac_and_bounded_probe_close_response():
    class Body(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield RAW_FLAC
            yield bytes(65536)
            pytest.fail("probe continued reading audio after the header")

        async def aclose(self):
            self.closed = True

    body = Body()
    async with Client(
        TOKEN,
        transport=mock([], source(flac=URL + ".mp4")),
        media_transport=httpx.MockTransport(
            lambda req: httpx.Response(200, stream=body, headers={"Content-Type": "audio/mp4"})
        ),
    ) as client:
        stream = await client.tracks.stream(42, quality="flac")
        info = await stream.probe()
        assert body.closed
        assert (info.container, info.codec, info.mime_type) == ("flac", "flac", "audio/flac")
        assert (info.sample_rate, info.channels, info.bits_per_sample) == (48000, 2, 16)
        assert info.duration == 1.5
        assert info.size_bytes is None


MP3 = b"\xff\xfb\x90\x64" + bytes(413)  # MPEG-1 Layer III, 128 kbit/s, 44.1 kHz.


@pytest.mark.parametrize(
    ("supported", "quality"),
    [
        ({("flac", "flac"), ("mp3", "mp3")}, "flac"),
        ({("mp4", "flac"), ("mp3", "mp3")}, "high"),
    ],
)
async def test_playable_prefers_compatible_lossless_then_mp3(supported, quality):
    def cdn(request):
        assert not {"x-device-id", "x-auth-token", "cookie"}.intersection(request.headers)
        return httpx.Response(200, content=RAW_FLAC if request.url.path.endswith("flac") else MP3)

    async with Client(
        TOKEN,
        transport=mock([], source(flac=URL + "/flac", high=URL + "/high", mid=URL + "/mid")),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        stream = await client.tracks.playable(42, supported=supported)
        assert stream.quality == quality
        info = await stream.probe()
        assert (info.container, info.codec) in supported
        assert await collect(stream) == (RAW_FLAC if quality == "flac" else MP3)


@pytest.mark.parametrize("expired", [True, False])
async def test_probe_refreshes_expired_or_denied_link_before_returning_source(expired):
    calls: list = []

    async def api(req):
        if calls:
            item = source(high=URL + "/fresh")
        else:
            item = source(high=URL + "/expired", expireDelta=0 if expired else 120)
        return await mock(calls, item).handle_async_request(req)

    def cdn(request):
        if request.url.path.endswith("expired"):
            assert not expired
            return httpx.Response(410)
        return httpx.Response(200, content=MP3)

    async with Client(
        TOKEN, transport=httpx.MockTransport(api), media_transport=httpx.MockTransport(cdn)
    ) as client:
        stream = await client.tracks.playable(42, supported={("mp3", "mp3")})
        assert stream.url.endswith("fresh")
        assert (await stream.probe()).bitrate == 128000
        assert await collect(stream) == MP3


async def test_playable_skips_missing_lossless_and_bogus_mp3():
    def cdn(request):
        if request.url.path.endswith("flac"):
            return httpx.Response(404)
        if request.url.path.endswith("high"):
            return httpx.Response(
                200, content=b"ID3" + bytes(10), headers={"Content-Type": "audio/mpeg"}
            )
        assert request.url.path.endswith("mid")
        return httpx.Response(200, content=MP3)

    async with Client(
        TOKEN,
        transport=mock([], source(flac=URL + "/flac", high=URL + "/high", mid=URL + "/mid")),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        stream = await client.tracks.playable(42, supported={("flac", "flac"), ("mp3", "mp3")})
        assert stream.quality == "mid"


async def test_guest_opt_in_and_closed_client_never_fetch_another_link():
    async def cdn(request):
        assert request.url.path.endswith("sample")
        return httpx.Response(200, content=MP3)

    pairs = {("mp3", "mp3")}
    async with Client(
        transport=mock([], source(flac=URL, preview=URL + "/sample", high=URL)),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        with pytest.raises(PersonalAuthError):
            await client.tracks.playable(42, supported=pairs)
        sample = await client.tracks.playable(42, supported=pairs, allow_preview=True)
        assert sample.is_preview
        assert (await sample.probe()).duration is None
    with pytest.raises(OperationError, match="closed"):
        await sample.probe()
    with pytest.raises(OperationError, match="closed"):
        await client.tracks.playable(42, supported=pairs, allow_preview=True)


@pytest.mark.parametrize("unsupported", [None, "mp3", {"mp3"}, {(None, None)}, set()])
async def test_invalid_pairs_cannot_trigger_requests(unsupported):
    def unexpected(request):
        pytest.fail("invalid options should fail before sending any requests")

    async with Client(TOKEN, transport=httpx.MockTransport(unexpected)) as client:
        with pytest.raises(OperationError):
            await client.tracks.playable(42, supported=unsupported)


@pytest.mark.parametrize("error", [OSError, httpx.InvalidURL, httpx.ReadTimeout])
async def test_probe_redacts_signed_links_and_preserves_language(error):
    def cdn(request):
        raise error("private")

    async with Client(
        TOKEN,
        language="ru",
        transport=mock([], source(high=URL + "?sig=private")),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        stream = await client.tracks.stream(42)
        with pytest.raises(TransportError) as caught:
            await stream.probe()
        assert caught.value.__context__ is None
        assert str(caught.value) == caught.value.translate("ru")
        assert "private" not in str(caught.value)


async def test_refreshed_playable_cannot_change_container_or_expose_preview():
    calls: list = []

    async def api(req):
        item = source(flac=URL + "/new" if calls else URL, preview=URL + "/sample")
        return await mock(calls, item).handle_async_request(req)

    probes = []

    def cdn(request):
        assert not request.url.path.endswith("sample")
        if request.url.path.endswith("new"):
            return httpx.Response(200, content=MP3)
        if probes:
            return httpx.Response(403)
        probes.append(1)
        return httpx.Response(200, content=RAW_FLAC)

    async with Client(
        TOKEN, transport=httpx.MockTransport(api), media_transport=httpx.MockTransport(cdn)
    ) as client:
        stream = await client.tracks.playable(42, supported={("flac", "flac")})
        with pytest.raises(TrackUnavailable):
            await collect(stream)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires FFmpeg")
@pytest.mark.parametrize(("extension", "mime"), [("aac", "audio/aac"), ("mp4", "audio/mp4")])
async def test_hls_probes_aac_segment_or_fragmented_mp4_init(tmp_path, extension, mime):
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=duration=0.25",
        "-c:a",
        "aac",
    ]
    playlist = "#EXTM3U\n#EXT-X-VERSION:7\n"
    if extension == "mp4":
        command += ["-movflags", "empty_moov+frag_keyframe"]
        playlist += '#EXT-X-MAP:URI="init"\n'
    path = tmp_path / f"tone.{extension}"
    subprocess.run([*command, path], check=True)
    data = path.read_bytes()
    if extension == "mp4":
        data = data[: data.index(b"moof") - 4]
    playlist += "#EXTINF:0.25,\nsegment\n#EXT-X-ENDLIST"

    def cdn(request):
        if request.url.path.endswith("manifest"):
            return httpx.Response(200, content=playlist)
        assert request.url.path.endswith("init" if extension == "mp4" else "segment")
        return httpx.Response(200, content=data)

    async with Client(
        TOKEN,
        transport=mock([], source(hls=URL + "/manifest")),
        media_transport=httpx.MockTransport(cdn),
    ) as client:
        stream = await client.tracks.stream(42, quality="hls")
        info = await stream.probe()
        assert stream.format == "hls"
        assert (info.container, info.codec, info.mime_type) == (extension, "aac", mime)
        assert (info.channels, info.sample_rate, info.size_bytes) == (1, 44100, None)


@pytest.mark.parametrize(
    "headers",
    [{"Content-Type": "text/html"}, {"Content-Length": "5000"}],
)
async def test_probe_rejects_responses_the_reader_would_refuse(headers):
    async with Client(
        TOKEN,
        transport=mock([], source(high=URL)),
        media_transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=MP3, headers=headers)
        ),
    ) as client:
        stream = await client.tracks.stream(42)
        with pytest.raises(OperationError):
            await stream.probe()
        with pytest.raises(TrackUnavailable):
            await client.tracks.playable(42, supported={("mp3", "mp3")})


def test_local_bytes_do_not_mistake_id3_for_mp3_or_payload_for_mp4_metadata():
    from zvuk_client.audio import AudioInfo

    assert AudioInfo.from_bytes(b"ID3" + bytes(7) + MP3).codec == "mp3"
    assert AudioInfo.from_bytes(b"ID3" + bytes(7)).codec is None
    assert AudioInfo.from_bytes(RAW_FLAC).sample_rate == 48000
    payload = b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00\x00\x00\x00\x00mdatfLaCdfLa" + RAW_FLAC
    info = AudioInfo.from_bytes(payload)
    assert info.container == "mp4" and info.codec is None


def test_xing_mp3_uses_vbr_duration_and_average_bitrate():
    from zvuk_client import AudioInfo

    data = bytearray(MP3)
    # MPEG-1 stereo Xing, flags for frame and byte counts.
    data[36:52] = b"Xing" + bytes.fromhex("00000003 000003e8 000c3500")
    info = AudioInfo.from_bytes(bytes(data))
    assert info.duration == pytest.approx(26.122449)
    assert info.bitrate == 245000


async def test_probe_can_skip_large_id3_artwork_without_treating_it_as_audio():
    # 65,536 bytes in synchsafe notation. The cover contains misleading signatures.
    data = b"ID3\x04\x00\x00\x00\x04\x00\x00" + RAW_FLAC.ljust(65536, b"\x00") + MP3

    def cdn(request):
        if request.headers.get("Range"):
            assert request.headers["Range"] == f"bytes=65546-{len(data) - 1}"
            return httpx.Response(
                206,
                content=MP3,
                headers={"Content-Range": f"bytes 65546-{len(data) - 1}/{len(data)}"},
            )
        return httpx.Response(200, content=data)

    async with Client(
        TOKEN, transport=mock([], source(high=URL)), media_transport=httpx.MockTransport(cdn)
    ) as client:
        stream = await client.tracks.stream(42, quality="high")
        info = await stream.probe()
        assert info.codec == "mp3" and info.size_bytes == len(data)
