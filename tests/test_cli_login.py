"""Public CLI sign-in with an isolated home, test terminal and simulated Zvuk."""

from __future__ import annotations

import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

from zvuk_client.cli import main


@pytest.fixture
def terminal(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ZVUK_TOKEN", raising=False)
    monkeypatch.delenv("ZVUK_DEVICE_ID", raising=False)
    api = SimpleNamespace(token="private-test-token", user=42, devices=[], revoked=[], requests=[])

    async def serve(self, request):
        api.requests.append(request)
        path = request.url.path
        if path.endswith("/qr/session"):
            api.devices.append(json.loads(request.content)["device_id"])
            result = {
                "device_code": "test-private-code",
                "qr_authorization_url": "https://id.zvuk.com/login?test-private-code",
                "expires_in": 300,
            }
        elif path.endswith("/qr/token"):
            if callback := getattr(api, "during_login", None):
                callback()
            result = {"status": "success", "access_token": api.token}
        elif path.endswith("/logout"):
            api.revoked.append(request.headers["x-auth-token"])
            result = {}
        elif path.endswith("/profile"):
            result = {"id": api.user, "is_registered": bool(api.user)}
        elif "query getPlaylistIds" in request.content.decode():
            return httpx.Response(200, json={"data": {"playlists": []}})
        else:
            raise AssertionError(path)
        return httpx.Response(200, json={"result": result})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", serve)
    return api


def test_login_displays_qr_and_saves_verified_identity(terminal, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    assert main(["login", "--lang", "ru"]) == 0
    out = capsys.readouterr()
    assert "QR" in out.err and "█" in out.err
    assert "test-private-code" not in out.err + out.out
    assert terminal.token not in out.err + out.out
    assert json.loads(out.out) == {"saved": True, "profile": "default"}
    path = tmp_path / "home/zvuk-client/default/session.json"
    assert json.loads(path.read_text()) == {
        "token": terminal.token,
        "device_id": terminal.devices[0],
    }
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
    assert terminal.requests[-1].headers["x-auth-token"] == terminal.token
    assert terminal.requests[-1].headers["x-device-id"] == terminal.devices[0]


def test_local_login_is_isolated_and_reused(terminal, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setenv("ZVUK_DEVICE_ID", "device-selected-for-login")
    assert main(["--local", "login"]) == 0
    assert terminal.devices == ["device-selected-for-login"]
    monkeypatch.delenv("ZVUK_DEVICE_ID")
    local = tmp_path / ".zvuk-client"
    assert (local / ".gitignore").read_text().strip() == "*"
    assert json.loads(capsys.readouterr().out)["profile"] == "local"
    assert main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["source"] == "guest"
    monkeypatch.setenv("ZVUK_TOKEN", "different-token")
    assert main(["query", "getPlaylistIds", "--local"]) == 0
    assert terminal.requests[-1].headers["x-auth-token"] == terminal.token
    assert terminal.requests[-1].headers["x-device-id"] == terminal.devices[0]
    assert main(["logout", "--local"]) == 0
    assert not (local / "session.json").exists()
    assert (local / "device-id").read_text().strip() == terminal.devices[0]
    assert not terminal.revoked and not (tmp_path / "home").exists()


def test_qr_requires_a_terminal_and_help_explains_storage(terminal, capsys):
    assert main(["--lang", "ru", "login"]) == 1
    assert "терминал" in capsys.readouterr().err
    assert not terminal.requests
    with pytest.raises(SystemExit) as result:
        main(["--lang", "ru", "login", "--help"])
    out = capsys.readouterr().out
    assert result.value.code == 0 and all(part in out for part in ("QR", "--local", "--profile"))


def test_profile_survives_failed_replacement(terminal, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    args = ["login", "--profile", "kitchen"]
    assert main(args) == 0
    file = tmp_path / "home/zvuk-client/kitchen/session.json"
    previous = file.read_bytes()
    terminal.token = "rejected-account"
    terminal.user = None
    assert main(args) == 1
    assert file.read_bytes() == previous
    assert terminal.revoked == ["rejected-account"]
    terminal.token, terminal.user = "cannot-save", 43
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert main(args) == 1
    assert file.read_bytes() == previous
    assert terminal.revoked == ["rejected-account", "cannot-save"]
    assert len(set(terminal.devices)) == 1
    assert {p.name for p in file.parent.iterdir()} == {"session.json", "device-id"}
    out = capsys.readouterr()
    assert "cannot-save" not in out.err + out.out


def test_session_selection_and_safe_errors(terminal, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("ZVUK_TOKEN", "token-from-env")
    assert main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["source"] == "environment"
    assert main(["status", "--profile", "../escape", "--lang", "ru"]) == 1
    assert "профил" in capsys.readouterr().err
    assert main(["--profile", "work", "query", "getPlaylistIds"]) == 1
    assert not terminal.requests
    assert not (tmp_path / "home").exists()
    with pytest.raises(SystemExit):
        main(["login", "--local", "--profile", "work"])
    local = tmp_path / ".zvuk-client"
    local.mkdir(mode=0o700)
    path = local / "session.json"
    path.write_text("test-secret")
    path.chmod(0o600)
    assert main(["--local", "status"]) == 1
    assert "test-secret" not in capsys.readouterr().err
    assert main(["--local", "logout"]) == 0
    assert not path.exists()
    assert main(["query", "getPlaylistIds"]) == 0
    assert terminal.requests[-1].headers["x-auth-token"] == "token-from-env"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions and symbolic links")
def test_local_sign_in_rejects_redirects_and_insecure_files(
    terminal, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    root = tmp_path / ".zvuk-client"
    target = tmp_path / "other"
    target.mkdir(mode=0o700)
    root.symlink_to(target)
    assert main(["--local", "login"]) == 1
    assert not terminal.requests and not list(target.iterdir())
    root.unlink()
    root.mkdir(mode=0o700)
    saved = root / "session.json"
    saved.write_text('{"token":"test-secret","device_id":"a"}')
    saved.chmod(0o644)
    assert main(["--local", "query", "getPlaylistIds"]) == 1
    assert not terminal.requests
    assert "test-secret" not in capsys.readouterr().err


def test_migration_uses_saved_session_only_when_chosen(terminal, tmp_path, capsys):
    from zvuk_client.migration import main as migrate

    folder = tmp_path / "home/zvuk-client/default"
    folder.mkdir(mode=0o700, parents=True)
    folder.parent.chmod(0o700)
    path = folder / "session.json"
    path.write_text('{"token":"test-profile-token","device_id":"test-device"}')
    path.chmod(0o600)
    source = tmp_path / "library.json"
    source.write_text('{"likes": [], "playlists": []}')
    assert migrate(["--input", str(source), "--report", "review.json"]) == 0
    assert migrate(["--apply", "review.json", "--confirm"]) == 1
    assert not terminal.requests
    assert migrate(["--apply", "review.json", "--confirm", "--profile", "default"]) == 0
    assert terminal.requests[-1].headers["x-auth-token"] == "test-profile-token"
    assert terminal.requests[-1].headers["x-device-id"] == "test-device"
    assert "test-profile-token" not in capsys.readouterr().out


def test_other_login_completed_while_waiting_is_preserved(terminal, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    path = tmp_path / ".zvuk-client/session.json"

    def finish_other_login():
        path.write_text('{"token": "another-token", "device_id": "id"}')
        path.chmod(0o600)

    terminal.during_login = finish_other_login
    assert main(["login", "--local"]) == 1
    assert json.loads(path.read_text())["token"] == "another-token"
    assert terminal.revoked == [terminal.token]
    assert "another-token" not in capsys.readouterr().err
