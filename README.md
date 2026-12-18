# zvuk-client

Async Python client for the [Zvuk](https://zvuk.com/) music service. Search the public catalogue, read playlists in order, manage a personal library, and request lyrics and streams available to a signed-in account. Includes a command-line client with QR sign-in.

[Русская документация](README.ru.md) · [Packaging and release notes](docs/PACKAGING.md)

This is an unofficial client for Python 3.11 and later. The base install uses HTTPX, m3u8 and qrcode. Terminal sign-in works without Pillow. Use the `covers` extra for dominant cover colors.

## Installation

From a source checkout or a downloaded wheel, use either command.

```bash
python -m pip install .
python -m pip install ./dist/zvuk_client-1.0.0-py3-none-any.whl
```

After publication on PyPI, the distribution can be installed with `python -m pip install zvuk-client==1.0.0`. The import name is `zvuk_client`.

## Sign in from a terminal

```bash
zvuk-client login
zvuk-client status
zvuk-client query getPlaylistIds
zvuk-client logout
```

Scan the QR code on your phone and approve the request. The sign-in command displays the short-lived code on an interactive UTF-8 terminal via stderr. Its JSON result on stdout omits the token and sign-in link. Press Ctrl+C to cancel. A new session replaces the old one only after account verification and a successful save.

| Storage | Sign in | Reuse |
| --- | --- | --- |
| User profile | `zvuk-client login` | `zvuk-client query getPlaylistIds` |
| Named profile | `zvuk-client login --profile kitchen` | `zvuk-client --profile kitchen query getPlaylistIds` |
| Working directory | `zvuk-client login --local` | `zvuk-client --local query getPlaylistIds` |

The default path is `~/.local/state/zvuk-client/default/session.json`. A named profile replaces `default`. An absolute `XDG_STATE_HOME` overrides the base path. The CLI also recognizes `LOCALAPPDATA` on Windows. Local storage uses `./.zvuk-client/session.json` with its own Git ignore rule and requires `--local` on each command.

**The file contains a plaintext token** and device ID. POSIX directories use mode `0700` and files use `0600`. Choose a private, trusted directory outside synchronized folders. By default `ZVUK_TOKEN` takes precedence over saved sessions. Explicit `--profile default`, `--profile NAME` and `--local` select only the requested store. Offline `status` reports the source. Local `logout` removes the saved token and retains the device ID. The server session remains valid.

## Public catalogue

```python
import asyncio
from zvuk_client import Client


async def main():
    async with Client() as client:
        results = await client.catalogue.search("AC/DC", limit=5)
        for track in results["tracks"]:
            print(track["id"], track["title"])

        async for track in client.playlist_tracks("8184720"):
            print(", ".join(a.title for a in track.artists), track.title)


asyncio.run(main())
```

The playlist iterator keeps order and duplicates. Zvuk counts unavailable positions in the offset even if the response omits those tracks. The iterator uses the requested page size and the reported track count, so a short page can still be followed by more music. Editing a playlist while reading it can change the result.

## Device login and personalised listening

```python
# Use one stable device ID for sign-in and the new account.
async with Client(device_id=device_id) as guest:
    challenge = await guest.login.start()
    # Open challenge.url in a trusted browser or make a QR code locally.
    # Display it only to the person who requested it.
    token = await guest.login.wait()

async with Client(token=token, device_id=device_id) as client:
    await client.account.validate()
    page = await client.account.flow(
        options={"genres": ["rock"], "language": "foreign", "energy": 0.8},
    )
```

The example assumes your application displays the link before waiting. With an event loop or UI, call `await client.login.poll()` every `challenge.interval` seconds instead. It returns `None` while pending and the token once. Respect `expires_in`, call `client.login.cancel()` to abandon the challenge, and never log the URL or token. Verify and save a new session before replacing an existing one. If storage fails, `await client.login.revoke(token)` signs out that token remotely.

- `await client.catalogue.discover.grid("genres")` returns ordered sections with cards. The other roots are `main`, `new` and `editorial`. Pass a child grid ID to open it. Successful nonempty pages are cached for one minute. Use `related(track_id)`, `stations()` and `station(id)` on the same object. Live station URLs are supplied by broadcasters. Check destinations before playing them.
- `client.playlist_rows(id)` yields the requested offset, index within the response, and an optional track. Explicit gaps remain visible. Missing server-side slots cannot be located exactly. `track.id` identifies the playable version. Use `canonical_id` only as a secondary comparison with title and duration. `await client.account.history_page(offset=0)` counts all media events in the offset even if a page contains no songs.
- `flow` accepts `energy`, `mood` and `popular` between 0 and 1, `vocal` (0 or 1), `language` (`russian` or `foreign`), and up to ten top-level genre slugs. Send a completed listen or skip once using `feedback={"trackId": "42", "trackDuration": 200, "playDuration": 35, "isSkipped": True}`. Durations are in seconds. Use actual listening time.
- Experimental methods depend on account access. `await client.account.gigamix("evening jazz", confirm=True)` creates a mix. Use `remake=True` to regenerate or pass only `cursor=...` to read another page. `await client.account.atlas()` sends the session cookie to `atlas.zvuk.com` in an isolated client. Supply an island ID to read its tracks. Starting its wave requires `wave=True, confirm=True`.
- [Lyrics and optional word timing](docs/LYRICS.md) and [library migration from Yandex Music](docs/MIGRATION.md) are separate opt-in workflows. The migration utility previews a plan before any writes. It does not transfer audio.

## Personal account

```python
import asyncio
import os

from zvuk_client import Client, PersonalAuthError, ZvukError


async def main():
    async with Client(token=os.environ["ZVUK_TOKEN"], language="ru") as client:
        try:
            await client.account.validate()
            library = await client.account.collection()
            print({kind: len(ids) for kind, ids in library.items()})
            text = await client.account.lyrics("125966954")
            print(bool(text["lyrics"]))
        except PersonalAuthError as error:
            if error.code == "token_expired":
                print(error.translate("en"))
            raise
        except ZvukError as error:
            print(error.code, error.message)
            raise


asyncio.run(main())
```

Supply a valid session token from secure storage. The Python `Client` never reads or writes CLI sign-in files. Guest requests run in a separate HTTP session. A rejected personal session raises an error and does not fall back to guest access. Keep tokens, personal responses and signed stream URLs out of logs.

## Streaming audio

Pass an async sink such as a socket writer with backpressure to `play`. Consume the iterator while the client is open.

```python
import asyncio
import os
from contextlib import aclosing
from pathlib import Path

from zvuk_client import Client, load_device_id


async def play(track_id, send):
    device_id = await asyncio.to_thread(load_device_id, Path("state/device-id"))
    async with Client(token=os.environ["ZVUK_TOKEN"], device_id=device_id) as client:
        stream = await client.tracks.stream(track_id, quality="auto")
        async with aclosing(stream.iter_bytes()) as chunks:
            async for chunk in chunks:
                await send(chunk)
```

- `stream.url` is temporary and sensitive. Keep it out of logs, including HTTP tracing. Inspect `quality`, `format`, `is_preview`, `expires_at` and `duration` instead. Duration is the full catalogue duration in seconds, even for previews. Unknown dates and durations are `None`.
- `auto` tries high and mid MP3, plain FLAC, then HLS. Select `high`, `mid`, `flac` or `hls` to require one quality. A preview is only available with `allow_preview=True`. Choose `quality="preview"` with that flag to request a sample. Guest access is limited to previews.
- `stream.iter_bytes(start=0, end=1023, chunk_size=512)` reads exactly the first 1024 bytes of a file. Both offsets are inclusive byte positions. HLS returns initialization data and encoded segments in playlist order. It supports unencrypted on-demand playlists only, without arbitrary byte seeking or transcoding.
- Links are cached in memory per client for at most 60 seconds. Use `client.tracks.clear_cache()` to forget them. A 401, 403 or 410 before the first byte triggers one refresh at the same quality. After output begins, failures propagate to the reader to prevent repeated audio.
- Reuse the same device ID across sessions. The SDK only saves one when you call `load_device_id(path)`. The CLI remembers the device ID of the selected profile. Set `ZVUK_DEVICE_ID` to choose one on first login. A `DeviceLimitExceeded` exception has code `device_limit`. The client never rotates IDs on failure.

Use `info = await stream.probe()` to inspect the actual container, codec, MIME type and available audio properties. Unknown values are `None`. For HLS the result describes the first media segment or initialization section. `await client.tracks.playable(33956259, supported={("flac", "flac"), ("mp3", "mp3")})` selects a compatible authorised stream. Add `("mp4", "flac")` only for players supporting that combination.

## Choosing an interface

| Interface | Use |
| --- | --- |
| `client.catalogue` | Search, artists, releases, playlists, recommendations, radio, links and metadata |
| `client.account` | Profile, listening history, collection, hidden items, playlists, podcasts, personal wave, lyrics and authorized streams |
| `client.tracks.stream` | Signed track URL and encoded audio iterator |
| `client.api` | 155 GraphQL operations with typed parameters, including books, notifications, subscriptions and social features |
| `client.execute` | Dispatch an operation by its registered name with the original GraphQL variable names |
| `ZvukClient` and `PersonalZvuk` | Separate guest and account sessions for applications managing their own lifetime. Call `await client.aclose()` when finished |

The following calls are equivalent inside an async function. Both return the GraphQL `data` object.

```python
await client.api.get_search_autocomplete(query="AC/DC", limit=3)
await client.execute("getSearchAutocomplete", {"query": "AC/DC", "limit": 3})
```

Writes through `client.api` and `client.execute` require a verified account and explicit `confirm=True`. The same guard covers `synthesisPlaylistBuild`, `startOnboarding`, `getGenerativePlaylist` and `remakeGenerativePlaylist` because these queries may have side effects. Write requests are never automatically retried. High-level methods such as `client.account.add_tracks` perform the requested change directly and check playlist editability. Multi-user applications must authorize their callers separately.

## Languages and errors

The SDK defaults to English. Pass `language="ru"` to any client for Russian labels and error messages. Regional forms such as `ru-RU` and `ru_RU.UTF-8` are accepted. Unsupported languages fall back to English. Concurrent clients are independent. Service-provided titles, artist names, JSON keys and operation identifiers stay unchanged.

Catch `ZvukError` for SDK errors. Use the exception type and `error.code` for decisions. Show `error.message` or call `error.translate("ru")` to render the same error in another language without changing it.

| Exception | Typical codes |
| --- | --- |
| `DeviceLimitExceeded` | `device_limit` |
| `PersonalAuthError` | `auth_required`, `token_expired` |
| `PersonalError` | `playlist_not_owned`, `playlist_changed`, `invalid_id` |
| `TrackUnavailable` | `track_unavailable` |
| `OperationError` | `missing_variable`, `invalid_variable`, `confirmation_required` |
| `TransportError` | `timeout`, `connection_failed`, `http_error`. Read `status` for the HTTP status when available. |

## Command line

```bash
zvuk-client operations
zvuk-client stream 33956259 --allow-preview --probe
zvuk-client --lang en search 'AC/DC' --limit 5
python -m zvuk_client query getSearchAutocomplete --variables '{"query":"AC/DC","limit":3}'
```

The CLI selects the first nonempty value of `LANGUAGE`, `LC_ALL`, `LC_MESSAGES` and `LANG`. Override it with `--language ru` or `--lang en`. The `stream` command hides signed URLs unless you pass `--show-url`. The raw `query` output can contain private fields. Both commands use the selected session source. The `query` command accepts read operations only. Search is always public. Listing operations runs locally. Never pass tokens as command-line arguments.

## Contracts and development

The [Tiny HTTP reference](docs/openapi.json) is generated from the [request and response types](src/zvuk_client/_tiny.py) used for profiles, search and lyrics. It describes the fields the client sends and reads. It is not a complete server specification. Run `python tools/openapi.py` after changing those types or the package version. The [GraphQL documents](src/zvuk_client/operations) define 131 queries and 24 mutations. No public complete server schema was available. Low-level responses are dictionaries. The server validates nested inputs and enum values.

```bash
python -m pip install -e '.[test]' build twine
python tools/generate.py --check
python tools/translations.py --check
python tools/openapi.py --check
python -m pytest -q
ruff check . && ruff format --check .
mypy src/zvuk_client
python -m build
python -m twine check --strict dist/*
```

After editing GraphQL documents run `python tools/generate.py`. After editing the [Russian gettext catalog](src/zvuk_client/locale/ru/LC_MESSAGES/zvuk_client.po) run `python tools/translations.py` and include the compiled catalog. Babel is a development dependency. No global translation functions or process locales are installed.

Tests use mock transports to check each operation, session isolation, failures and pagination. They do not establish that every undocumented server operation is live. Use public search for a manual connectivity check. Never run automated writes against a personal profile.

See [the release checklist](docs/PACKAGING.md) for wheel and source installation tests and manual Trusted Publishing from a matching release tag.

## Project information

[Changelog](CHANGELOG.md) · [Support](SUPPORT.md) · [Contributing](CONTRIBUTING.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Legal notices](LEGAL.md)

## Credits and license

[MIT](LICENSE), © 2026 dzerik. [Original copyright notices](LEGAL.md).

128 GraphQL documents are adapted from [korenskoy/zvuk-swift](https://github.com/korenskoy/zvuk-swift/tree/b344dc90b749f474d5222ce9329ac7479fc235dd), © 2026 Anton, [MIT](LICENSE). This package is independent of the Zvuk service.

[22 additional operations](docs/GRAPHQL.md) are adapted from [tayga16/sberzvuk_api](https://github.com/tayga16/sberzvuk_api/tree/95692244426c8385b42683e1a1825efc48a0d748), © 2026 tayga16, [MIT](LICENSE).
