# Yandex Music to Zvuk / Из Яндекс Музыки в Zvuk

[Русская инструкция](#перенос-медиатеки)

## Review a library

The standalone utility copies **liked tracks and owned playlists**. Export and review are read-only.
No audio is transferred. Use the accounts you are authorized to access. Keep the export, reports
and checkpoint private. They describe your listening history and music preferences.

1. Prepare UTF-8 JSON in the [format below](#json), or install the optional reader and provide
   an existing authorized OAuth token in `YANDEX_MUSIC_TOKEN`. The optional
   [yandex-music package](https://github.com/MarshalX/yandex-music-api) is unofficial.
   Set tokens through your environment or a secret manager. The CLI accepts no token arguments.

   ```sh
   python -m pip install 'zvuk-client[migration]'
   python -m zvuk_client.migration --from-yandex --export library.json
   ```

2. Build the report. This sends track search terms and IDs to the guest Zvuk catalogue.
   This step works without the optional reader and ignores `ZVUK_TOKEN`.

   ```sh
   python -m zvuk_client.migration --input library.json --report review.json
   ```

3. Inspect `tracks` for source metadata, candidates, `status` and `selected`. Compare
   `source_order` with the proposed `likes` and `playlists`. Unresolved tracks are
   **omitted**. A nonempty playlist with no selected tracks goes into `omitted_playlists`.
   Use [overrides](#json) and generate a new report to change a selection.

   ```sh
   python -m zvuk_client.migration --input library.json --overrides map.json --report final.json
   ```

4. **Only after reviewing the report**, set `ZVUK_TOKEN` for the intended destination.
   To use QR login instead, run `zvuk-client login --profile work` and add `--profile work`
   to the apply command. Use `--profile default` for the default saved account or `--local`
   for the working directory. Applying never selects a saved account implicitly.
   This command adds likes and creates playlists. Existing playlists are never replaced.
   New playlists use the service's default visibility. The command keeps a stable device ID
   using `ZVUK_DEVICE_ID` or the same local state file as the main CLI.

   ```sh
   python -m zvuk_client.migration --apply final.json --confirm
   ```

Export and review print JSON to stdout if the output path is omitted. Named outputs must be new
files. `--language ru` selects Russian error messages. The main `zvuk-client query` command accepts only read operations.

### JSON

```json
{
  "likes": [
    {"id":"101:8","artists":["Artist"],"title":"Song","duration_ms":181500,"album":"First","version":"Live"}
  ],
  "playlists": [
    {"id":"50","title":"Weekend","tracks":[
      {"id":"101:8","artists":["Artist"],"title":"Song","duration_ms":181500,"album":"First","version":"Live"},
      {"id":"102","artists":["Artist"],"title":"Next","duration_ms":213000,"explicit":false}
    ]}
  ]
}
```

`likes` or `playlists` may be omitted. Repeated source IDs must have the same metadata.
`album`, `version` and `explicit` are optional. A track with only `id` can be mapped manually.
The optional reader preserves album-qualified IDs and fetches metadata in batches of 100.

Example `map.json` (illustrative IDs only). A Zvuk ID selects that recording even if metadata
differs. `null` skips it. Each manual destination is checked in the catalogue.

```json
{"101:8":"12345","102":null}
```

For `matched` the top 15 hits must contain one recording with the same normalized title
(including version), artist list, album and explicit flag when supplied, and duration within
two seconds. `ambiguous`, `unmatched` and `incomplete` select nothing. Overrides produce
`manual` or `skipped`. Track order and repeats are preserved in playlists. Likes are deduplicated.
The report shows playlist titles limited to 100 characters and parts of up to 2,000 entries.

### Resume safely

Run the same apply command with the same file and destination. The default checkpoint is
`final.json.sqlite`. Use `--checkpoint PATH` consistently to change it. The SQLite database
records a fingerprint of the account and plan and the pending/completed state of each operation.
The report checksum detects accidental edits. Only use locally generated reports you trust.

Existing likes in the collection snapshot (up to 2,000) and owned playlists with identical
titles and ordered track IDs are skipped. A lost server reply is reconciled against the account.
For `migration_pending`, inspect the account and wait for synchronization. Count operations
from one in the saved report, first `likes` and then `playlists`. If the operation
truly did not complete, finish that single missing like or playlist manually before resuming.
The tool does not blindly repeat an uncertain write. Keep the checkpoint even if a playlist
was later renamed. A different destination or report needs a new checkpoint.

### Python

```python
from pathlib import Path
from zvuk_client import Client
from zvuk_client.migration import apply_migration, export_yandex, plan_migration


async def preview(source):
    async with Client() as guest:
        return await plan_migration(source, guest.catalogue, overrides={"102": None})


async def apply_reviewed(report, token, device_id):
    async with Client(token=token, device_id=device_id) as client:
        return await apply_migration(
            report, client.account, checkpoint=Path("import.sqlite"), confirm=True
        )
```

`export_yandex(client)` accepts an initialized synchronous `yandex_music.Client`.
Run the reader in a worker thread in asynchronous applications.

## Перенос медиатеки

Утилита переносит понравившиеся треки и собственные плейлисты. Аудио остаётся на сервисах.
Используйте только доступные Вам аккаунты. Храните выгрузку, отчёт и контрольную точку
в закрытом каталоге. Указывайте токены через окружение или менеджер секретов.

1. Подготовьте UTF-8 JSON по [примеру](#json) либо установите необязательный пакет
   `zvuk-client[migration]`. Для выгрузки через неофициальный SDK Яндекс Музыки задайте
   действующий OAuth-токен `YANDEX_MUSIC_TOKEN` и выполните
   `python -m zvuk_client.migration --from-yandex --export library.json`.
2. Выполните `python -m zvuk_client.migration --input library.json --report review.json --lang ru`.
   Гостевой поиск отправляет в Zvuk имена исполнителей, названия треков и ID. Токен Zvuk
   на этом шаге не используется. Выгрузка и предварительная сверка ничего не меняют в аккаунтах.
   Указывайте новые имена файлов. Без пути результат выводится в терминал.
3. Проверьте `tracks`, `source_order` и итоговые `likes` и `playlists`. Автоматический выбор
   `matched` требует единственного совпадения среди первых 15 результатов. Сравниваются
   название с версией, состав исполнителей, длительность с допуском в две секунды, альбом
   и признак `explicit`, если они заданы. Длительность в выгрузке указывается в миллисекундах.
   Для повторяющихся исходных ID укажите одинаковые данные.
4. Спорные, отсутствующие и неполные записи (`ambiguous`, `unmatched`, `incomplete`)
   пропускаются. Для ручного выбора укажите в `map.json` исходный ID и ID трека Zvuk.
   Значение `null` означает пропуск. Для ручного выбора достаточно исходного ID.
   Пересоберите отчёт командой
   `python -m zvuk_client.migration --input library.json --overrides map.json --report final.json`.
   Выбор `manual` проверяется по наличию трека в Zvuk. Если в непустом плейлисте
   не найдено ни одной песни, его ID попадает в `omitted_playlists`.
5. **Только после проверки отчёта** задайте `ZVUK_TOKEN` нужного аккаунта и выполните
   `python -m zvuk_client.migration --apply final.json --confirm --lang ru`.
   Для входа по QR-коду выполните `zvuk-client login --profile work` и добавьте к команде записи
   `--profile work` вместо использования переменной окружения. Для основного профиля укажите
   `--profile default`, для рабочего каталога — `--local`. Выбирать сохранённую сессию нужно явно.
   Утилита добавит лайки и создаст плейлисты с видимостью по умолчанию в Zvuk.
   Порядок треков и повторы сохраняются. Длинные списки делятся на части по 2 000 записей,
   названия ограничены 100 символами. Итоговые названия видны в отчёте.

Для продолжения повторите команду записи с тем же файлом и аккаунтом. По умолчанию
состояние хранится в `final.json.sqlite`. Если использовали `--checkpoint ПУТЬ`,
сохраните тот же путь. Контрольная сумма защищает от случайного редактирования.
Используйте только свои проверенные отчёты.

Уже выполненные операции пропускаются. Дополнительно сверяются лайки в снимке коллекции
(до 2 000 треков) и собственные плейлисты с тем же названием и порядком ID. При потере
ответа утилита проверяет фактическое состояние. Если показана ошибка `migration_pending`,
дождитесь синхронизации и проверьте аккаунт. Номер операции отсчитывается с единицы
по отчёту, сначала идут элементы `likes`, затем `playlists`. При необходимости вручную завершите
одну неподтверждённую операцию. Затем повторите ту же команду. Для другой учётной записи
или другого отчёта нужен отдельный файл контрольной точки.
