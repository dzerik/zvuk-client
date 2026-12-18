"""Language isolation and stable error codes at the public API boundary."""

import asyncio
import builtins
import locale

import httpx
import pytest

from zvuk_client import Client, PersonalAuthError


async def test_two_clients_can_translate_the_same_error_independently():
    before = (locale.setlocale(locale.LC_ALL), getattr(builtins, "_", None))

    async def reply(request):
        await asyncio.sleep(0)
        if "x-auth-token" in request.headers:
            return httpx.Response(401, text="never-echo-token")
        return httpx.Response(200, json={"result": {"is_anonymous": True}})

    async def request(language):
        async with Client(
            "never-echo-token", language=language, transport=httpx.MockTransport(reply)
        ) as client:
            with pytest.raises(PersonalAuthError) as error:
                await client.account.validate()
            return error.value

    ru, en = await asyncio.gather(request("ru_RU.UTF-8"), request("en-US"))
    assert en.code == ru.code == "token_expired"
    assert en.message == str(en) == ru.translate("en") == "Your Zvuk session has expired."
    assert ru.message == str(ru) == en.translate("ru") == "Срок действия токена истёк."
    assert en.translate("de") == en.message
    assert "never-echo-token" not in repr(en)
    assert before == (locale.setlocale(locale.LC_ALL), getattr(builtins, "_", None))


async def test_error_codes_and_placeholders_survive_translation():
    from zvuk_client import OperationError, PersonalError, ZvukError

    async with Client("mock-token", language="ru") as client:
        with pytest.raises(OperationError) as info:
            await client.api.get_playlist_tracks(id="8", limit="secret-value")
        assert isinstance(info.value, ZvukError)
        assert info.value.code == "invalid_variable"
        assert info.value.message == "Неверное значение limit, ожидается Int."
        assert info.value.translate("en") == "Invalid value for limit. Expected Int."
        assert "secret-value" not in repr(info.value)
        with pytest.raises(PersonalError) as bad_id:
            await client.account.lyrics("private-value")
        assert bad_id.value.code == "invalid_id"
        assert "идентификатор" in bad_id.value.message
        with pytest.raises(OperationError) as args:
            await anext(client.playlist_tracks(1, page_size=0))
        assert args.value.code == "invalid_pagination"
        assert args.value.message.startswith("Размер")
    async with Client() as guest:
        with pytest.raises(PersonalAuthError) as missing:
            _ = guest.account
        assert missing.value.code == "auth_required"
        assert missing.value.message.isascii()


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("ru", ["1 трек", "2 трека", "5 треков", "11 треков", "21 трек"]),
        ("en", ["1 track", "2 tracks", "5 tracks", "11 tracks", "21 tracks"]),
    ],
)
async def test_search_keeps_source_titles_and_translates_counts(language, expected):
    def reply(request):
        if request.url.path.endswith("profile"):
            return httpx.Response(200, json={"result": {"token": "public"}})
        content = [
            {"id": i, "__typename": "Playlist", "title": "Хиты", "tracks_number": i}
            for i in [1, 2, 5, 11, 21]
        ]
        return httpx.Response(200, json={"data": {"quickSearch": {"content": content}}})

    async with Client(language=language, transport=httpx.MockTransport(reply)) as client:
        rows = (await client.catalogue.quick_search("Хиты"))["playlists"]
        assert [x["title"] for x in rows] == ["Хиты"] * 5
        assert [x["subtitle"].split(" · ")[-1] for x in rows] == expected


@pytest.mark.parametrize("language", ["ru", "en"])
async def test_guest_transport_error_is_safe_and_translatable(language):
    from zvuk_client import ZvukError

    def reply(request):
        if request.url.path.endswith("profile"):
            return httpx.Response(200, json={"result": {"token": "public"}})
        raise httpx.ReadTimeout("private-server-value")

    async with Client(language=language, transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(ZvukError) as err:
            await client.api.get_search_autocomplete(query="private-search")
        assert err.value.code == "timeout"
        assert err.value.message == err.value.translate(language)
        assert err.value.translate("ru") != err.value.translate("en")
        assert err.value.__context__ is None
        assert "private" not in repr(err.value)


async def test_spoken_request_supports_named_client_without_sharing_language():
    from zvuk_client import OperationError
    from zvuk_client.spoken_catalogue import spoken_request

    async with Client(language="ru") as client:
        with pytest.raises(OperationError) as err:
            await spoken_request(
                client=client.catalogue, msg={"action": "book", "content_id": "bad"}
            )
        assert err.value.code == "missing_spoken_id"
        assert err.value.message.startswith("Нужен")
    assert OperationError("missing_spoken_id").message.startswith("Provide")


async def test_guest_status_error_omits_response_details():
    from zvuk_client import TransportError

    def reply(request):
        return httpx.Response(403, text="private-server-value")

    async with Client(language="ru", transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(TransportError) as err:
            await client.catalogue.get_token()
        assert err.value.status == 403
        assert err.value.code == "http_error"
        assert "403" in err.value.message
        assert "private" not in repr(err.value)
