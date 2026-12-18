"""Private, per-user CLI sessions. The library never consults these files."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
import qrcode
from qrcode.exceptions import DataOverflowError

from ._i18n import tr
from .client import Client
from .device import load_device_id
from .errors import OperationError, ZvukError


@dataclass(frozen=True)
class Session:
    """A token and its original device identity, kept together across logins."""

    token: str = field(repr=False)
    device_id: str = field(repr=False)


def _private(path: Path, *, directory: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or (
        os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)
    ):
        raise OperationError("unsafe_session")
    return True


def _state_home() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.environ.get("LOCALAPPDATA")
    if base and Path(base).is_absolute():
        return Path(base)
    return Path.home() / ".local/state"


class Store:
    """Local sign-in state. No file is created by a read-only command."""

    def __init__(self, *, local: bool = False, profile: str | None = None) -> None:
        self.local = local
        self.explicit = local or profile is not None
        if profile is not None and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", profile):
            raise OperationError("invalid_profile")
        self.name = "local" if local else profile or "default"
        self.root = Path.cwd() / ".zvuk-client" if local else _state_home() / "zvuk-client"
        self.folder = self.root if local else self.root / self.name
        self.path = self.folder / "session.json"

    def prepare(self) -> None:
        """Create private directories and refuse redirected paths."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private(self.root, directory=True)
        if self.local:
            ignore = self.folder / ".gitignore"
            if not ignore.exists():
                with ignore.open("x", encoding="utf-8") as file:
                    file.write("*\n")
            if (
                ignore.is_symlink()
                or not ignore.is_file()
                or ignore.stat().st_size > 16
                or ignore.read_bytes().strip() != b"*"
            ):
                raise OperationError("unsafe_session")
            return
        self.folder.mkdir(mode=0o700, exist_ok=True)
        _private(self.folder, directory=True)

    def device(self, initial: str | None = None) -> str:
        """Keep the same device across logout, expiration and retries."""
        self.prepare()
        path = self.folder / "device-id"
        _private(path)
        return load_device_id(path, initial=initial)

    def read(self) -> Session | None:
        """Reject a broken session instead of silently switching accounts."""
        if not (
            _private(self.root, directory=True)
            and _private(self.folder, directory=True)
            and _private(self.path)
        ):
            return None
        try:
            with self.path.open(encoding="utf-8") as file:
                raw = file.read(16385)
            data = json.loads(raw) if len(raw) <= 16384 else None
            if (
                isinstance(data, dict)
                and isinstance(data.get("token"), str)
                and re.fullmatch(r"[!-~]{1,4096}", data["token"])
                and isinstance(data.get("device_id"), str)
                and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", data["device_id"])
            ):
                return Session(data["token"], data["device_id"])
        except (ValueError, RecursionError):
            pass
        raise OperationError("invalid_session")

    def forget(self) -> bool:
        """Remove only the selected local token. Leave the device registered."""
        if not (
            _private(self.root, directory=True)
            and _private(self.folder, directory=True)
            and _private(self.path)
        ):
            return False
        self.path.unlink()
        return True

    def resolve(self) -> tuple[str | None, str | None]:
        """Resolve credentials for a read. Explicit stores override environment tokens."""
        device = os.environ.get("ZVUK_DEVICE_ID")
        if not self.explicit and (token := os.environ.get("ZVUK_TOKEN")):
            return token, device or self.device()
        session = self.read()
        if session is not None:
            return session.token, session.device_id
        if self.explicit:
            raise OperationError("missing_session")
        return None, device

    def save(self, new: Session) -> None:
        """Replace the old session only after flushing a private file alongside it."""
        self.prepare()
        with NamedTemporaryFile("w", dir=self.folder, encoding="utf-8", delete=False) as file:
            tmp = Path(file.name)
            try:
                json.dump({"token": new.token, "device_id": new.device_id}, file)
                file.flush()
                os.fsync(file.fileno())
                file.close()
                tmp.replace(self.path)
            finally:
                tmp.unlink(missing_ok=True)


async def login(store: Store, language: str) -> dict[str, str | bool]:
    """Print a short-lived QR locally, then validate the account before saving."""
    if not sys.stderr.isatty():
        raise OperationError("login_terminal")
    previous = store.read()
    initial = previous.device_id if previous else os.environ.get("ZVUK_DEVICE_ID")
    device = store.device(initial)
    if previous and previous.device_id != device:
        raise OperationError("invalid_session")
    async with Client(language=language, device_id=device) as guest:
        challenge = await guest.login.start()
        qr = qrcode.QRCode(border=4)
        qr.add_data(challenge.url)
        print(tr("Scan this QR code to sign in to Zvuk. Press Ctrl+C to cancel."), file=sys.stderr)
        try:
            qr.print_ascii(out=sys.stderr, tty=True)
        except (UnicodeError, DataOverflowError):
            raise OperationError("login_terminal") from None
        token = await guest.login.wait()
        current = previous
        try:
            async with Client(token=token, device_id=device, language=language) as client:
                await client.account.validate()
            # A different command may have signed out or signed in while the QR was pending.
            current = store.read()
            if current != previous:
                raise OperationError("profile_changed")
            store.save(Session(token, device))
        except BaseException:
            if all(item is None or item.token != token for item in (previous, current)):
                with suppress(ZvukError, httpx.HTTPError, OSError):
                    await guest.login.revoke(token)
            raise
    return {"saved": True, "profile": store.name}
