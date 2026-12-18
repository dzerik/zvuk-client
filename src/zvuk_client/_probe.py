"""Read audio metadata from a bounded sample. Never infer a codec from a URL."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace

PROBE_SIZE = 65536


@dataclass(frozen=True, slots=True)
class AudioInfo:
    """Properties of the delivered audio. Unknown values are None.

    Rate is in Hz, bitrate in bits per second and duration in seconds.
    """

    container: str | None = None
    codec: str | None = None
    mime_type: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bits_per_sample: int | None = None
    bitrate: int | None = None
    duration: float | None = None
    size_bytes: int | None = None

    @staticmethod
    def from_bytes(data: bytes) -> AudioInfo:
        """Inspect the first 64 KiB of a local sample. Full size and later boxes are unknown."""
        return identify(data[:PROBE_SIZE], None)


def _flac(block: bytes, info: AudioInfo) -> AudioInfo:
    # RFC 9639 §8.2, STREAMINFO. The same block starts the MP4 dfLa payload.
    if len(block) < 38 or block[0] & 127 or block[1:4] != b"\x00\x00\x22":
        return info
    fields = int.from_bytes(block[14:22])
    rate = fields >> 44
    samples = fields & ((1 << 36) - 1)
    depth = ((fields >> 36) & 31) + 1
    if not rate or depth < 4:
        return info
    return replace(
        info,
        codec="flac",
        sample_rate=rate,
        channels=((fields >> 41) & 7) + 1,
        bits_per_sample=depth,
        duration=samples / rate if samples else None,
    )


def _boxes(data: bytes) -> Iterator[tuple[bytes, bytes, int]]:
    """ISO BMFF boxes. A sample can end inside a large parent (e.g. moov)."""
    start = 0
    while start + 8 <= len(data):
        size = int.from_bytes(data[start : start + 4])
        kind = data[start + 4 : start + 8]
        header = 8
        if size == 1:
            if start + 16 > len(data):
                break
            size = int.from_bytes(data[start + 8 : start + 16])
            header = 16
        elif not size:
            size = len(data) - start
        if size < header:
            break
        yield kind, data[start + header : start + size], start + size
        start += size


def _child(data: bytes, name: bytes) -> bytes:
    return next((body for kind, body, _ in _boxes(data) if kind == name), b"")


def metadata_offset(data: bytes) -> int | None:
    """Skip a large ID3 tag or media box to reach the audio header or MP4 index."""
    if offset := _id3_size(data):
        return offset
    if data[4:8] != b"ftyp":
        return None
    start = 0
    for kind, _, end in _boxes(data):
        if kind == b"moov":
            return start if start and end > len(data) else None
        if end + 8 > len(data):
            return end
        start = end
    return None


def _descriptor(data: bytes, tag: int) -> bytes:
    """MPEG-4 descriptor with a one-to-four-byte, 7-bit size."""
    if not data or data[0] != tag:
        return b""
    length = 0
    for start, n in enumerate(data[1:5], 2):
        length = (length << 7) | (n & 127)
        if not n & 128:
            return data[start : start + length] if start + length <= len(data) else b""
    return b""


def _mp4a(entry: bytes, info: AudioInfo) -> AudioInfo:
    # mp4a alone doesn't identify AAC. Check DecoderConfig and AudioSpecificConfig.
    es = _descriptor(_child(entry[28:], b"esds")[4:], 3)
    if len(es) < 3 or es[2] & 0xE0:
        return info
    config = _descriptor(es[3:], 4)
    if not config or config[0] != 0x40:
        return info
    specific = _descriptor(config[13:], 5)
    if len(specific) < 2 or specific[0] >> 3 not in (1, 2, 3, 4, 5, 6, 17, 23, 29):
        return info
    return replace(
        info,
        codec="aac",
        channels=int.from_bytes(entry[16:18]) or None,
        sample_rate=int.from_bytes(entry[24:26]) or None,
        bitrate=int.from_bytes(config[9:13]) or None,
    )


def _mp4(data: bytes) -> AudioInfo:
    info = AudioInfo(container="mp4", mime_type="audio/mp4")
    for kind, track, _ in _boxes(_child(data, b"moov")):
        if kind != b"trak":
            continue
        description = track
        for step in (b"mdia", b"minf", b"stbl", b"stsd"):
            description = _child(description, step)
        # stsd version/flags and entry count precede AudioSampleEntry boxes.
        for codec, entry, _ in _boxes(description[8:]):
            if codec == b"mp4a":
                return _mp4a(entry, info)
            if codec == b"fLaC":
                config = _child(entry[28:], b"dfLa")
                rate = _child(entry[28:], b"btrt")
                bitrate = int.from_bytes(rate[8:12]) if len(rate) >= 12 else None
                return _flac(config[4:], replace(info, bitrate=bitrate or None))
    return info


def _id3_size(data: bytes) -> int:
    if data.startswith(b"ID3") and len(data) >= 10:
        size = 0
        for n in data[6:10]:
            if n & 128:
                return 0
            size = size * 128 + n
        footer = 10 if data[3] == 4 and data[5] & 16 else 0
        return 10 + size + footer
    return 0


def _mp3(data: bytes) -> AudioInfo:
    if len(data) < 4 or data[0] != 255 or data[1] & 0xE6 != 0xE2:
        return AudioInfo()
    version = (data[1] >> 3) & 3
    rate_index = (data[2] >> 2) & 3
    bitrate_index = data[2] >> 4
    if version == 1 or rate_index == 3 or bitrate_index in (0, 15):
        return AudioInfo()
    rate = (44100, 48000, 32000)[rate_index] // (4, 0, 2, 1)[version]
    kbps = (
        (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
        if version == 3
        else (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
    )
    bitrate = kbps[bitrate_index - 1] * 1000
    samples = 1152 if version == 3 else 576
    frame = samples * bitrate // (8 * rate) + ((data[2] >> 1) & 1)
    if len(data) < frame:
        return AudioInfo()
    channels = 1 if data[3] >> 6 == 3 else 2
    # Xing/Info follows the side information. Its first frame can have a very
    # different bitrate from the music, especially in variable-rate files.
    offset = 4 + ((17, 32) if version == 3 else (9, 17))[channels - 1]
    xing = data[offset : min(frame, offset + 16)]
    duration = None
    if len(xing) == 16 and xing[:4] in (b"Xing", b"Info") and xing[7] & 1:
        frames = int.from_bytes(xing[8:12])
        if frames:
            duration = frames * samples / rate
            length = int.from_bytes(xing[12:16])
            if xing[7] & 2 and length:
                bitrate = round(length * 8 / duration)
    return AudioInfo("mp3", "mp3", "audio/mpeg", rate, channels, bitrate=bitrate, duration=duration)


def _adts(data: bytes, info: AudioInfo) -> AudioInfo:
    if len(data) < 7 or data[0] != 255 or data[1] & 0xF6 != 0xF0:
        return info
    rates = (
        96000,
        88200,
        64000,
        48000,
        44100,
        32000,
        24000,
        22050,
        16000,
        12000,
        11025,
        8000,
        7350,
    )
    index = (data[2] >> 2) & 15
    if index >= len(rates):
        return info
    layout = ((data[2] & 1) << 2) | (data[3] >> 6)
    return replace(
        info, codec="aac", sample_rate=rates[index], channels=(8 if layout == 7 else layout or None)
    )


def _mpegts(data: bytes) -> AudioInfo:
    info = AudioInfo(container="mpegts", mime_type="video/mp2t")
    for start in range(0, len(data) - 187, 188):
        # Check the elementary stream at the start of an audio PES packet.
        packet = data[start : start + 188]
        if packet[0] != 0x47 or not packet[1] & 0x40 or not packet[3] & 0x10:
            continue
        offset = 5 + packet[4] if packet[3] & 0x20 else 4
        pes = packet[offset:]
        if len(pes) >= 9 and pes.startswith(b"\x00\x00\x01") and 0xC0 <= pes[3] <= 0xDF:
            return _adts(pes[9 + pes[8] :], info)
    return info


def identify(data: bytes, size: int | None, *, mp4_index: bool = False) -> AudioInfo:
    data = data[_id3_size(data) :]
    if mp4_index or data[4:8] == b"ftyp":
        info = _mp4(data)
    elif data.startswith(b"fLaC"):
        info = _flac(data[4:], AudioInfo(container="flac", mime_type="audio/flac"))
    elif data[:564:188] == b"GGG":
        info = _mpegts(data)
    else:
        info = _adts(data, AudioInfo())
        info = replace(info, container="aac", mime_type="audio/aac") if info.codec else _mp3(data)
    return replace(info, size_bytes=size)
