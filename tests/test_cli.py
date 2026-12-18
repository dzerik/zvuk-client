import json

import pytest

from zvuk_client.cli import main


def test_cli_lists_operations_without_login(capsys, monkeypatch):
    monkeypatch.setenv("ZVUK_TOKEN", "intentionally invalid token")
    assert main(["operations"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["getSearchAutocomplete"]["variables"]["query"] == "String!"
    assert data["synthesisPlaylistBuild"]["write"]


@pytest.mark.parametrize("name", ["readAllNotifications", "synthesisPlaylistBuild", "bogus"])
def test_query_cli_never_writes_or_echoes_token(capsys, monkeypatch, name):
    monkeypatch.setenv("ZVUK_TOKEN", "secret-do-not-print")
    assert main(["query", name]) == 1
    out = capsys.readouterr()
    assert out.err and "secret-do-not-print" not in out.err and not out.out


def test_language_autodetection_and_explicit_override(monkeypatch, capsys):
    monkeypatch.setenv("LANGUAGE", "ru_RU.UTF-8:en")
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
    assert "Гостевой поиск" in capsys.readouterr().out
    assert main(["--language", "en", "query", "readAllNotifications"]) == 1
    assert "read operations" in capsys.readouterr().err
    assert main(["query", "readAllNotifications", "--lang", "ru"]) == 1
    assert "чтения" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["search", "test", "--limit", "bogus-sensitive-value"])
    err = capsys.readouterr().err
    assert "аргумент" in err and "bogus-sensitive-value" not in err


def test_cli_operations_json_is_locale_independent(capsys):
    assert main(["--language", "ru", "operations"]) == 0
    ru = capsys.readouterr().out
    assert main(["--language", "en", "operations"]) == 0
    assert ru == capsys.readouterr().out


def test_migration_has_localized_help(capsys):
    from zvuk_client.migration import main as migration

    with pytest.raises(SystemExit) as result:
        migration(["--lang", "ru", "--help"])
    assert result.value.code == 0 and "Перенести проверенные записи" in capsys.readouterr().out


def test_cli_probe_reports_bytes_without_the_link(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from zvuk_client import AudioInfo, Tracks

    monkeypatch.delenv("ZVUK_TOKEN", raising=False)
    stream = SimpleNamespace(
        track_id="32",
        format="flac",
        quality="flac",
        duration=12,
        is_preview=False,
        expires_at=None,
        url="private",
        probe=AsyncMock(
            return_value=AudioInfo(container="mp4", codec="flac", mime_type="audio/mp4")
        ),
    )
    monkeypatch.setattr(Tracks, "stream", AsyncMock(return_value=stream))
    assert main(["stream", "32", "--probe"]) == 0
    response = capsys.readouterr().out
    assert "private" not in response
    assert json.loads(response)["audio"]["container"] == "mp4"
