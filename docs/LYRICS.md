# Synchronized lyrics / Синхронный текст

[По-русски](#синхронный-текст-и-караоке)

## Optional LRCLIB lookup

The caller must obtain consent before setting `enabled=True`. The default makes no request
and does not use a previous external result. A lookup sends the artist, title, optional album
and rounded duration to [LRCLIB](https://lrclib.net/docs). Its transport has no Zvuk account,
cookies or redirects. The track ID is only a local cache key. Native synchronized lyrics and
instrumental tracks bypass the lookup.

```python
from zvuk_client.lyrics import Lyrics
from zvuk_client.lyrics_fallback import LyricsFallback, karaoke_lines


async def show_track(track, native: Lyrics | None, *, consent=False):
    lookup = LyricsFallback()
    try:
        lyrics = await lookup.resolve(
            native,
            track_id=str(track["id"]),
            artist=", ".join(a["title"] for a in track["artists"]),
            title=track["title"],
            album=track["album"]["title"],
            duration=track["duration"],
            enabled=consent,
        )
        return karaoke_lines(lyrics, track["duration"])
    finally:
        await lookup.aclose()
```

The example uses a normalized track from `client.catalogue.get_tracks`. Reuse an instance
per profile for a bounded, in-memory cache of 64 lookups. The key includes track ID,
artist, title, album and actual duration. Hits last six hours. Negative results last five
minutes. `aclose()` clears the cache and closes the transport. An existing TLS context
can be passed as `LyricsFallback(ssl_context=context)`.

An external result has `source="lrclib"`. Its title (including edition markers), artist and
supplied album must match after case and separator normalization. Duration must be within
two seconds and the synchronized text must have usable timestamps within the track.
Timeouts, invalid results and mismatched versions preserve the original `Lyrics` or `None`.

## Karaoke

`karaoke_lines` returns `start`, `text`, `words` and a `timing` label for each line.
Times are seconds. A word has `start`, `end` and `text`. Native Enhanced LRC or YRC word
boundaries take priority. The labels are `synced` for supplied words, `line` for timed
lines, `plain` for unsynchronized text and `estimated` for approximate words.

For an isolated vocal stem that you are authorized to use, provide headerless mono,
signed little-endian 16-bit PCM from the same recording, starting at time zero. Supply
the sample rate in Hz (default 16,000). The local algorithm compares vocal energy in
20 ms windows. It uses pauses as boundaries where possible and weights the remaining
voiced frames by word length. This is a timing estimate, with no speech recognition
or automatic stem separation. It never uploads audio. Silence, unsupported input and
a duration mismatch of more than half a second leave the line unchanged.

```python
import asyncio
from zvuk_client.lyrics_fallback import karaoke_lines


async def highlight(lyrics, duration, pcm_bytes):
    return await asyncio.to_thread(
        karaoke_lines, lyrics, duration, vocals=pcm_bytes, sample_rate=16000
    )
```

The bounded word cache keys include the audio fingerprint, sample rate, duration, parsed
text, line timestamps and algorithm version. Without a stem, `estimated=True` explicitly
enables a coarser split of timed lines by word count. Both modes return `timing="estimated"`.
Plain text alone never creates word timestamps.

## Синхронный текст и караоке

Перед `enabled=True` получите согласие на передачу метаданных в LRCLIB. По умолчанию
сетевых запросов нет. При явном согласии отправляются исполнитель, название, альбом
при наличии и округлённая длительность. ID трека остаётся локальным. У внешнего
транспорта нет токена Zvuk и общих cookies. Переходы по редиректам отключены.

Метод `LyricsFallback.resolve` сохраняет встроенную синхронизацию и пропускает
инструментальные треки. Для внешнего текста проверяются исполнитель, название
с признаками версии, альбом при наличии и длительность с допуском в две секунды.
Метки времени должны укладываться в запись. Если проверка не пройдена или сервис
недоступен, метод возвращает исходный `Lyrics` или `None`. У внешнего текста
`source="lrclib"`.

Используйте экземпляр на профиль. В памяти хранится до 64 результатов с ключом
по ID, исполнителю, названию, альбому и фактической длительности. Срок для найденного
текста составляет шесть часов, для отсутствующего — пять минут. После работы вызовите
`await lookup.aclose()`. Пример выше использует карточку `client.catalogue.get_tracks`.

Метод `karaoke_lines` возвращает начало строки `start`, текст `text`, слова `words`
и качество разметки `timing`. Время указано в секундах. Слова содержат `start`,
`end` и `text`. Исходные метки Enhanced LRC и YRC имеют приоритет.

- `synced` означает исходные границы слов.
- `line` означает метку начала строки, `plain` — текст без меток.
- `estimated` означает приблизительные границы слов. Отображайте их с этой пометкой.

Для локальной оценки передайте разрешённую вокальную дорожку той же записи с нулевой
позиции в виде моно PCM16LE без заголовка. Частота по умолчанию составляет 16 000 Гц.
Алгоритм оценивает активность вокала каждые 20 мс, учитывает паузы и длину слов.
Он не выделяет голос из микса, не распознаёт речь и не загружает аудио в сеть.
При тишине, неподдерживаемом формате или расхождении длительности больше половины
секунды сохраняется разметка строк. Для длинных записей используйте `asyncio.to_thread`.

Ключ кеша оценки учитывает отпечаток аудио, частоту, длительность, текст, метки строк
и версию алгоритма. Без дорожки параметр `estimated=True` позволяет грубо разделить
время строки по количеству слов. Для обычного текста без временных меток синхронизация
не создаётся.
