# zvuk-client

[English](README.md) · [Подготовка выпуска](docs/PACKAGING.md)

Клиент музыкального сервиса Zvuk для Python 3.11+ с синхронным и асинхронным интерфейсами. Позволяет искать музыку, читать плейлисты, работать с личной библиотекой, получать тексты и запрашивать доступные аккаунту аудиопотоки. В комплекте есть CLI.

Клиент неофициальный. Публичную полную схему сервиса найти не удалось. Контракты могут меняться.

## Установка

Установите опубликованную версию из PyPI. Имя модуля для импорта — `zvuk_client`.

```bash
python -m pip install zvuk-client
```

Для установки из исходников выполните `python -m pip install .` в корне проекта. Для расчёта основного цвета обложки доступен дополнительный набор `zvuk-client[covers]` с Pillow. В базовый пакет входят HTTPX, m3u8 и qrcode. Для QR-кода в терминале Pillow не требуется.

## Вход из терминала

```bash
zvuk-client login
zvuk-client status
zvuk-client query getPlaylistIds
zvuk-client logout
```

Отсканируйте QR-код телефоном и подтвердите вход. Команда `login` показывает одноразовый код в интерактивном терминале UTF-8 через stderr. В stdout выводится JSON без токена и ссылки входа. Для отмены нажмите Ctrl+C. Сессия заменяется после проверки аккаунта и успешной записи на диск.

| Куда сохранить | Вход | Как использовать повторно |
| --- | --- | --- |
| Профиль пользователя | `zvuk-client login` | `zvuk-client query getPlaylistIds` |
| Именованный профиль | `zvuk-client login --profile kitchen` | `zvuk-client --profile kitchen query getPlaylistIds` |
| Текущий каталог | `zvuk-client login --local` | `zvuk-client --local query getPlaylistIds` |

По умолчанию файл лежит в `~/.local/state/zvuk-client/default/session.json`. Для другого профиля имя заменяет `default`. Базовый путь можно задать абсолютным `XDG_STATE_HOME`. В Windows также учитывается `LOCALAPPDATA`. При выборе `--local` используется `./.zvuk-client/session.json`. Этот каталог нужно выбирать явно при каждом запуске. Для него CLI создаёт собственный `.gitignore`.

**Токен хранится без шифрования** вместе с ID устройства. В POSIX каталог доступен владельцу с правами `0700`, файл создаётся с правами `0600`. Используйте доверенный каталог без синхронизации. По умолчанию `ZVUK_TOKEN` имеет приоритет над сохранённой сессией. Явный `--profile default`, `--profile NAME` или `--local` выбирает только указанную сессию. Команда `status` показывает источник авторизации без обращения к сервису. Команда `logout` удаляет локальный файл, сохраняет ID устройства и оставляет сессию действительной на стороне сервиса.

## Обычный Python-скрипт

С версии 1.1.0 в скрипте можно использовать `SyncClient`. Для поиска достаточно гостевого доступа.

```python
from zvuk_client import SyncClient

with SyncClient(language="ru", rate_limit=5) as client:
    results = client.search("AC/DC", limit=10)
    for track in results.tracks:
        print(track.id, track.title, ", ".join(a.title for a in track.artists))
```

Создавайте и используйте экземпляр в одном потоке. Блок `with` закрывает соединения и цикл событий. Внутри работающего цикла событий используйте `async with Client()` и `await`.

Метод `search` обоих клиентов возвращает `SearchResults`. Поле `items` сохраняет порядок выдачи. Свойства `tracks`, `artists`, `releases` и `playlists` позволяют выбрать тип результата. Подробнее об объекте расскажут `get_track`, `get_artist`, `get_release` и `get_playlist`. Метод `get_tracks` принимает от 1 до 100 идентификаторов, сохраняет повторы и порядок. Если трек отсутствует, клиент вернёт ошибку с кодом `item_not_found`. Для постраничного чтения плейлиста используйте `playlist_tracks` или `playlist_rows`.

После входа методы `like_track` и `unlike_track` добавляют трек в избранное и убирают его оттуда. Методы `hide_track` и `unhide_track` управляют чёрным списком. Вызов сразу меняет библиотеку.

## Асинхронный клиент

```python
import asyncio
from zvuk_client import Client


async def main():
    async with Client(language="ru") as client:
        results = await client.catalogue.search("AC/DC", limit=5)
        for track in results["tracks"]:
            print(track["id"], track["title"])

        async for track in client.playlist_tracks("8184720"):
            print(", ".join(a.title for a in track.artists), track.title)


asyncio.run(main())
```

`playlist_tracks` читает страницы по запросу, сохраняет порядок и повторы. Zvuk учитывает недоступные позиции в смещении и может убрать их из любой страницы. Поэтому смещение увеличивается на размер запрошенного окна, а конец определяется по `trackCount`. Изменения плейлиста во время обхода могут повлиять на результат.

### Язык и ошибки

У клиента английский язык по умолчанию. Параметр `language="ru"` включает русские сообщения, подписи и склонения. Поддерживаются также варианты `ru-RU` и `ru_RU.UTF-8`. Для неизвестного языка используется английский. Каждый экземпляр хранит свой язык. Названия из каталога и ключи JSON сохраняются в исходном виде.

Для обработки ошибок используйте тип исключения и поле `code`. Поле `message` содержит текст на языке клиента. Метод `translate("en")` возвращает перевод без изменения исходного исключения.

```python
from zvuk_client import PersonalAuthError, ZvukError


async def check_profile(client):
    try:
        return await client.account.validate()
    except PersonalAuthError as error:
        if error.code == "token_expired":
            print(error.translate("ru"))
        raise
    except ZvukError as error:
        print(error.code, error.message)
        raise
```

Параметр `rate_limit=5` задаёт интервал между запросами API в 0,2 секунды. Лимит общий для гостевых запросов, личной сессии и входа по QR-коду. По умолчанию клиент не задаёт частоту. При ответе HTTP 429 у исключения `RateLimitError` доступно поле `retry_after` в секундах или `None`. Следующие запросы учитывают паузу сервера. Если после HTTP 429 осталось ждать дольше 12 секунд, клиент сразу выбросит `RateLimitError` с оставшимся временем ожидания. Запрос к серверу при этом не отправляется. Код `access_challenge` означает, что сервис вернул HTTP 418 или страницу проверки доступа. Истечению срока токена соответствует `token_expired`.

При недоступности гостевого API `TransportError` содержит безопасный код, например `timeout` или `connection_failed`. Для `http_error` доступен `status`. Некорректные параметры вызывают `OperationError`. Переводы хранятся в `src/zvuk_client/locale/ru/LC_MESSAGES/zvuk_client.po`. После изменения обновите двоичный каталог командой `python tools/translations.py`. Babel нужен только для разработки.

### Вход по коду устройства и рекомендации

```python
# Используйте один device_id при входе и в последующих сессиях.
async with Client(device_id=device_id) as guest:
    challenge = await guest.login.start()
    # Здесь покажите challenge.url владельцу или локально соберите QR-код.
    token = await guest.login.wait()

async with Client(token=token, device_id=device_id) as client:
    await client.account.validate()
    page = await client.account.flow(
        options={"genres": ["rock"], "language": "foreign", "energy": 0.8},
    )
```

Приложение должно показать ссылку до начала ожидания. Для интерфейса можно вызывать `await client.login.poll()` раз в `challenge.interval` секунд. До подтверждения метод возвращает `None`, затем однократно выдаёт токен. Учитывайте `expires_in`, для отмены вызовите `client.login.cancel()`. Не записывайте ссылку и токен в журнал. Перед заменой старой сессии проверьте и сохраните новую. Если запись сорвалась, отозвать новый токен в сервисе можно через `await client.login.revoke(token)`.

- `await client.catalogue.discover.grid("genres")` возвращает упорядоченные разделы с карточками. Другие витрины открываются по ключам `main`, `new`, `editorial`. Для перехода внутрь жанра используйте ID его карточки. Непустые страницы кешируются на минуту. На том же объекте есть `related(track_id)`, `stations()` и `station(id)`. Адреса эфира принадлежат вещателям, проверяйте их перед запуском.
- `client.playlist_rows(id)` возвращает смещение страницы, индекс внутри ответа и трек, если он доступен. Явные пропуски сохраняются. Удалённые сервером строки нельзя точно расположить. Для воспроизведения используйте `track.id`. При сравнении записей вместе с `canonical_id` сверяйте название и длительность. В `await client.account.history_page(offset=0)` следующее смещение учитывает все события, даже если на странице нет песен.
- `flow` принимает `energy`, `mood` и `popular` от 0 до 1, `vocal` (0 или 1), `language` (`russian` или `foreign`) и до десяти жанров верхнего уровня. Однократно передайте событие прослушивания или пропуска через `feedback={"trackId": "42", "trackDuration": 200, "playDuration": 35, "isSkipped": True}`. Длительности указываются в секундах. Считайте фактическое время прослушивания.
- Экспериментальные методы зависят от доступа профиля. `await client.account.gigamix("вечерний джаз", confirm=True)` создаёт подборку. Для пересборки добавьте `remake=True`, для следующей страницы передайте только `cursor=...`. `await client.account.atlas()` отправляет сессионный cookie на `atlas.zvuk.com` через отдельный клиент. По ID острова можно прочитать его треки. Запуск волны требует `wave=True, confirm=True`.
- [Запасной источник текстов и подсветка слов](docs/LYRICS.md) и [перенос медиатеки из Яндекс Музыки](docs/MIGRATION.md) включаются отдельно. Утилита переноса сначала составляет отчёт для проверки. Аудиофайлы не копируются.

### Личная библиотека

```python
import asyncio
import os
from zvuk_client import Client


async def main():
    async with Client(token=os.environ["ZVUK_TOKEN"], language="ru") as client:
        await client.account.validate()
        library = await client.account.collection()
        print({kind: len(ids) for kind, ids in library.items()})
        text = await client.account.lyrics("125966954")
        print(bool(text["lyrics"]))


asyncio.run(main())
```

Передайте действующий токен своей сессии из защищённого хранилища. Класс `Client` не читает и не записывает файлы авторизации CLI. Гостевой каталог использует отдельную HTTP-сессию. Личные запросы проверяют профиль и при ошибке авторизации завершаются с `PersonalAuthError`. Другие ошибки личного API поднимают `PersonalError`, недоступная запись — `TrackUnavailable`. Не записывайте в логи токены, ответы личного API и подписанные ссылки.

### Аудиопоток

Передайте в `play` асинхронную функцию `send`, которая принимает очередную порцию байтов. Читайте поток до закрытия клиента.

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

- Подписанная ссылка `stream.url` временная. Не пишите её в журнал, в том числе при трассировке HTTP. Для отображения используйте `quality`, `format`, `is_preview`, `expires_at` и `duration`. Длительность в секундах относится к полной записи даже у превью. Если дата истечения или длительность неизвестна, соответствующее поле равно `None`.
- В режиме `auto` клиент по порядку проверяет MP3 высокого и среднего качества, обычный FLAC и HLS. Для выбора одного варианта укажите `high`, `mid`, `flac` или `hls`. Превью разрешается только параметром `allow_preview=True`. Для явного запроса фрагмента добавьте `quality="preview"`. Гостю доступны только превью.
- `stream.iter_bytes(start=0, end=1023, chunk_size=512)` читает первые 1024 байта файла. Обе границы входят в диапазон. Для незашифрованной записи HLS клиент отдаёт данные инициализации и сегменты по порядку, без перекодирования. Произвольный диапазон байтов для HLS не поддерживается.
- Клиент хранит ссылки в памяти до 60 секунд. Метод `client.tracks.clear_cache()` очищает кеш. Если до первого байта сервер вернул 401, 403 или 410, клиент один раз обновит ссылку с сохранением качества. После начала передачи ошибка прерывает чтение, чтобы не повторить уже проигранный фрагмент.
- Используйте постоянный `device_id`. В SDK файл создаётся только при вызове `load_device_id(path)`. Для входа CLI запоминает ID устройства выбранного профиля. При первом входе его можно задать через `ZVUK_DEVICE_ID`. При достижении лимита клиент возвращает `DeviceLimitExceeded` с кодом `device_limit` и сохраняет прежний ID.

`info = await stream.probe()` определяет контейнер, кодек, MIME и доступные параметры аудио по содержимому. Неизвестные значения остаются `None`. Для HLS проверяется заголовок инициализации или первый сегмент. `await client.tracks.playable(33956259, supported={("flac", "flac"), ("mp3", "mp3")})` выбирает доступный совместимый поток. Добавляйте `("mp4", "flac")`, если плеер поддерживает такую комбинацию.

С версии 1.1.0 для авторизованного аккаунта можно явно выбрать прямой поток через Tiny. По умолчанию клиент по-прежнему использует GraphQL.

```python
stream = await client.tracks.stream(33956259, source="tiny", quality="high")
info = await stream.probe()
```

Tiny поддерживает `high`, `mid` и `flac`. Значение `auto` выбирает `high`. Предпрослушивание, HLS и автоматический переход на другой источник при ошибке отключены. Если нужна только временная ссылка, вызовите `await client.get_direct_stream_url(33956259)`. У `SyncClient` те же вызовы выполняются без `await`. Для проверки через CLI после входа выполните `zvuk-client stream 33956259 --source tiny --quality high --probe`. Доступ зависит от прав аккаунта.

### Как выбрать метод

| Интерфейс | Что доступно |
| --- | --- |
| `client.catalogue` | Поиск, артисты, релизы, плейлисты, рекомендации, радио, ссылки и метаданные |
| `client.account` | Профиль, история, коллекция, скрытые записи, плейлисты, подкасты, персональная волна, тексты и потоки при наличии прав |
| `client.tracks.stream` | Подписанная ссылка на трек и чтение аудио по частям |
| `client.api` | 155 методов с типизированными аргументами по документам GraphQL, включая книги, уведомления, подписки и социальные функции |
| `client.execute` | Та же операция по имени из реестра, словарь переменных в исходном регистре GraphQL |
| `ZvukClient` и `PersonalZvuk` | Отдельные клиенты для приложений с собственным управлением жизненным циклом. Вызывайте `await client.aclose()` при завершении |

Например, эти вызовы отправляют одинаковый запрос и возвращают содержимое поля `data`.

```python
await client.api.get_search_autocomplete(query="AC/DC", limit=3)
await client.execute("getSearchAutocomplete", {"query": "AC/DC", "limit": 3})
```

Операции записи в `client.api` и `client.execute` требуют личной сессии и явного `confirm=True`. Защита действует также для запросов `synthesisPlaylistBuild`, `startOnboarding`, `getGenerativePlaylist` и `remakeGenerativePlaylist`, которые могут менять состояние профиля. Автоматического повтора записи нет. Методы более высокого уровня, например `client.account.add_tracks`, выполняют запрошенное изменение при вызове и проверяют доступность редактирования плейлиста. В приложениях с несколькими пользователями проверяйте права вызывающего отдельно.

Клиент запрашивает HTTP-ответы без сжатия. Если сервер или прокси всё же сжимает ответ, клиент отклоняет его до чтения тела.

### Командная строка

```bash
zvuk-client operations
zvuk-client stream 33956259 --allow-preview --probe
zvuk-client --lang ru search 'AC/DC' --limit 5
python -m zvuk_client query getSearchAutocomplete --variables '{"query":"AC/DC","limit":3}'
```

Команда `query` разрешает только операции чтения. Язык берётся из первой непустой переменной в порядке `LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, `LANG`. Флаг `--language ru` или `--lang en` имеет приоритет. Команда `stream` показывает ссылку только с параметром `--show-url`. Ответ `query` может содержать личные данные. Команды `stream` и `query` используют выбранный источник авторизации. Команда `search` всегда работает в гостевом режиме. Список операций выводится локально. Не передавайте токен через аргументы командной строки.

## Контракты и проверка

[Справочник Tiny HTTP в формате OpenAPI 3.1](docs/openapi.json) генерируется из [типов запросов и ответов](src/zvuk_client/_tiny.py) для профиля, поиска, текстов и прямых аудиопотоков. Он описывает только поля, которые клиент отправляет и читает. После изменения типов или версии пакета выполните `python tools/openapi.py`. В [каталоге GraphQL](src/zvuk_client/operations) находятся 131 запрос и 24 мутации. Это набор клиентских документов. Ответы низкого уровня остаются словарями, а поля вложенных входных объектов и значения перечислений проверяет сервер.

Тесты проверяют синтаксис документов, переменные и фрагменты, отправку каждого запроса, изоляцию сессий, ошибки и пагинацию на тестовом транспорте. Они не гарантируют доступность каждого метода на действующем сервере. Для проверки реального сервиса используйте гостевой поиск. Не запускайте мутации на рабочем профиле в автоматических тестах.

```bash
python -m pip install -e '.[test]' build twine
python tools/generate.py --check
python tools/translations.py --check
python tools/openapi.py --check
python -m pytest -q
ruff check . && ruff format --check .
mypy src/zvuk_client
python -m mypy --strict tools/check_types.py
python -m build
python -m twine check --strict dist/*
```

После изменения `.graphql` обновите методы командой `python tools/generate.py`. Проверяйте установку с помощью `python tools/check_install.py` в чистом окружении с установленным wheel или sdist.

## Выпуск

Поднимите версию в `pyproject.toml`, соберите и проверьте дистрибутивы. Для ручного выпуска из GitHub Actions настройте [Trusted Publishing](https://docs.pypi.org/trusted-publishers/) для `zvuk-client`, файла `publish.yml` и окружения `pypi`. Workflow запускается вручную на теге `vX.Y.Z` и сверяет тег с версией. Обычный push и запуск тестов ничего не публикуют.

## Участие в проекте

[История изменений](CHANGELOG.md) · [Помощь](SUPPORT.md) · [Правила участия](CONTRIBUTING.md) · [Кодекс поведения](CODE_OF_CONDUCT.md) · [Безопасность](SECURITY.md) · [Правовая информация](LEGAL.md)

## Происхождение

Основная лицензия [MIT](LICENSE), © 2026 dzerik. [Уведомления авторов исходного кода](LEGAL.md).

128 документов GraphQL адаптированы из [korenskoy/zvuk-swift](https://github.com/korenskoy/zvuk-swift/tree/b344dc90b749f474d5222ce9329ac7479fc235dd) под [лицензией MIT](LICENSE), © 2026 Anton. Пакет не аффилирован с сервисом Zvuk.

[Ещё 22 операции](docs/GRAPHQL.md) адаптированы из [tayga16/sberzvuk_api](https://github.com/tayga16/sberzvuk_api/tree/95692244426c8385b42683e1a1825efc48a0d748) под [лицензией MIT](LICENSE), © 2026 tayga16.
