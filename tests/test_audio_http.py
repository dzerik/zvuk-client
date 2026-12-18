"""End-to-end socket test with an original tone. No credentials or external network."""

import asyncio
import shutil
import subprocess

import httpx
import pytest

from zvuk_client import Client

from .test_api import TOKEN, mock
from .test_audio import URL, collect, source


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="requires FFmpeg"
)
async def test_files_and_segmented_vod_over_http(tmp_path):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=523:duration=2.4",
            "-c:a",
            "mp3",
            "tone.mp3",
            "-c:a",
            "flac",
            "tone.flac",
            "-c:a",
            "aac",
            "-f",
            "hls",
            "-hls_time",
            "1",
            "-hls_list_size",
            "0",
            "tone.m3u8",
        ],
        cwd=tmp_path,
        check=True,
    )
    assets = {"/" + p.name: p.read_bytes() for p in tmp_path.iterdir()}

    async def serve(reader, writer):
        try:
            headers = (await reader.readuntil(b"\r\n\r\n")).decode()
            path = headers.split()[1]
            data = assets[path]
            status = "200 OK"
            extra = ""
            if "Range: bytes=100-199" in headers:
                status = "206 Partial Content"
                extra = f"Content-Range: bytes 100-199/{len(data)}\r\n"
                data = data[100:200]
            writer.write(
                f"HTTP/1.1 {status}\r\nConnection: close\r\n{extra}Content-Length: {len(data)}\r\n\r\n".encode()
            )
            for i in range(0, len(data), 713):
                writer.write(data[i : i + 713])
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]

        class Loopback(httpx.AsyncHTTPTransport):
            async def handle_async_request(self, request):
                assert request.url.host == "cdn66.zvuk.com"
                assert not {"x-device-id", "x-auth-token", "cookie"}.intersection(request.headers)
                request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=port)
                response = await super().handle_async_request(request)
                request.url = request.url.copy_with(
                    scheme="https", host="cdn66.zvuk.com", port=None
                )
                return response

        links = source(
            high=URL + "/../tone.mp3", flac=URL + "/../tone.flac", hls=URL + "/../tone.m3u8"
        )
        async with Client(
            TOKEN, device_id="local", transport=mock([], links), media_transport=Loopback()
        ) as client:
            for quality, extension in [("high", "mp3"), ("flac", "flac"), ("hls", "ts")]:
                stream = await client.tracks.stream(42, quality=quality)
                info = await stream.probe()
                if quality == "high":
                    assert (info.container, info.codec, info.mime_type) == (
                        "mp3",
                        "mp3",
                        "audio/mpeg",
                    )
                elif quality == "hls":
                    assert info.size_bytes is None
                    assert (info.container, info.codec, info.mime_type) == (
                        "mpegts",
                        "aac",
                        "video/mp2t",
                    )
                else:
                    assert (info.container, info.codec, info.mime_type) == (
                        "flac",
                        "flac",
                        "audio/flac",
                    )
                assert (info.channels, info.sample_rate) == (1, 44100)
                received = await collect(stream, chunk_size=997)
                if quality != "hls":
                    assert received == assets[f"/tone.{extension}"]
                    assert await collect(stream, start=100, end=199) == received[100:200]
                else:
                    fragments = sorted(p for p in assets if p.endswith(".ts"))
                    assert len(fragments) >= 2 and received == b"".join(
                        assets[p] for p in fragments
                    )
                path = tmp_path / f"received.{extension}"
                path.write_bytes(received)
                length = subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "csv=p=0",
                        path,
                    ]
                )
                assert 2.3 < float(length) < 2.6
