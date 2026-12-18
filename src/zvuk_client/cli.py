"""Small read-only command line client. Tokens are never accepted as arguments."""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import asdict
from typing import Any, NoReturn, get_args

import httpx

from . import Client, OperationError, RequestedQuality, ZvukError, operations
from ._cli_auth import Store, login
from ._i18n import normalize, tr, using_language
from .audio import StreamSource


async def run(args: argparse.Namespace) -> Any:
    if args.command == "operations":
        return {
            name: {
                "kind": op.kind,
                "method": op.method,
                "write": op.write,
                "variables": {v.name: v.type for v in op.variables},
            }
            for name, op in operations.items()
        }
    device_id = os.environ.get("ZVUK_DEVICE_ID")
    if args.command == "search":
        async with Client(language=args.language, device_id=device_id) as client:
            return await client.catalogue.search(args.text, limit=args.limit)
    if args.command == "query":
        op = operations.get(args.name)
        if op is None or op.write:
            raise OperationError("read_only_cli")
        variables = json.loads(args.variables)
        if not isinstance(variables, dict):
            raise OperationError("invalid_variables")
    store = Store(local=args.local, profile=args.profile)
    if args.command == "login":
        return await login(store, args.language)
    if args.command == "logout":
        return {"removed": store.forget(), "profile": store.name}
    if args.command == "status":
        saved = store.read() is not None
        source = (
            "environment"
            if not store.explicit and os.environ.get("ZVUK_TOKEN")
            else ("file" if saved else "guest")
        )
        return {"source": source, "profile": store.name, "saved": saved}
    token, device_id = store.resolve()
    async with Client(token=token, language=args.language, device_id=device_id) as client:
        if args.command == "query":
            return await client.execute(args.name, variables)
        stream = await client.tracks.stream(
            args.id, quality=args.quality, allow_preview=args.allow_preview, source=args.source
        )
        data: dict[str, Any] = {
            "track_id": stream.track_id,
            "format": stream.format,
            "quality": stream.quality,
            "duration": stream.duration,
            "is_preview": stream.is_preview,
            "expires_at": stream.expires_at.isoformat() if stream.expires_at else None,
        }
        if args.probe:
            data["audio"] = asdict(await stream.probe())
        if args.show_url:
            data["url"] = stream.url
        return data


def _language() -> str:
    for key in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        if value := os.environ.get(key):
            return normalize(value.split(":")[0])
    return "en"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse can echo untrusted input, including a mistyped credential.
        self.exit(2, tr("Invalid arguments. Run zvuk-client --help.") + "\n")

    def format_help(self) -> str:
        items = {
            "login": tr("Sign in by QR code and save a verified session"),
            "status": tr("Show the session source without contacting Zvuk"),
            "logout": tr("Remove the saved token locally and keep the device ID"),
            "operations": tr("List operations and variable types"),
            "stream ID [--source {graphql,tiny}] [--quality LEVEL] [--allow-preview] [--probe] [--show-url]": tr(
                "Inspect a track. Signed links are hidden unless you pass --show-url."
            ),
            "search TEXT [--limit 1..50]": tr("Guest search"),
            "query NAME [--variables JSON]": tr(
                "Read a named operation with the selected account or as a guest."
            ),
        }
        lines = [tr("Usage") + "  zvuk-client [--language {auto,en,ru}] ...", ""]
        for usage, description in items.items():
            if self.prog == "zvuk-client" or self.prog.endswith(" " + usage.split()[0]):
                lines.append(f"  {usage:<32} {description}")
        lines.extend(
            [
                "",
                "  --local               " + tr("Use .zvuk-client in the current directory"),
                "  --profile NAME        " + tr("Select a user profile (default: default)"),
                "  --lang, --language    "
                + tr("Choose the interface language. The default follows your environment."),
                "  -h, --help            " + tr("Show this help and exit"),
            ]
        )
        return "\n".join(lines) + "\n"


def _parse(argv: list[str] | None) -> argparse.Namespace:
    options = _Parser(add_help=False, allow_abbrev=False)
    options.add_argument(
        "--lang", "--language", dest="language", choices=("auto", "en", "ru"), default="auto"
    )
    location = options.add_mutually_exclusive_group()
    location.add_argument("--local", action="store_true")
    location.add_argument("--profile", metavar="NAME")
    with using_language(_language()):
        selected, rest = options.parse_known_args(argv)
    language = _language() if selected.language == "auto" else selected.language
    with using_language(language):
        parser = _Parser(prog="zvuk-client", allow_abbrev=False)
        commands = parser.add_subparsers(dest="command", required=True)
        commands.add_parser("operations")
        commands.add_parser("login")
        commands.add_parser("status")
        commands.add_parser("logout")
        search = commands.add_parser("search", allow_abbrev=False)
        search.add_argument("text")
        search.add_argument("--limit", type=int, choices=range(1, 51), default=8)
        stream = commands.add_parser("stream", allow_abbrev=False)
        stream.add_argument("id")
        stream.add_argument("--source", choices=get_args(StreamSource), default="graphql")
        stream.add_argument("--quality", choices=get_args(RequestedQuality), default="auto")
        stream.add_argument("--allow-preview", action="store_true")
        stream.add_argument("--probe", action="store_true")
        stream.add_argument("--show-url", action="store_true")
        query = commands.add_parser("query", allow_abbrev=False)
        query.add_argument("name")
        query.add_argument("--variables", default="{}", metavar="JSON")
        selected.language = language
        return parser.parse_args(rest, namespace=selected)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    with using_language(args.language):
        try:
            result = asyncio.run(run(args))
            print(json.dumps(result, ensure_ascii=False, indent=2))
        except KeyboardInterrupt:
            print(tr("Cancelled."), file=sys.stderr)
            return 130
        except ZvukError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        except (TimeoutError, httpx.HTTPError, ValueError, RecursionError):
            print(tr("Check the JSON arguments and your connection to Zvuk."), file=sys.stderr)
            return 1
        except OSError:
            print(
                tr("Cannot access the session files. Check folder permissions and free space."),
                file=sys.stderr,
            )
            return 1
        return 0
