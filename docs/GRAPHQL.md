# GraphQL operation notes

The 22 additions below were reviewed against the [source operation list](https://github.com/tayga16/sberzvuk_api/blob/95692244426c8385b42683e1a1825efc48a0d748/zvuk_api/operations.json) under the [MIT license](../LICENSE). Each operation has a [document](../src/zvuk_client/operations) and a generated method on `client.api`. Run `zvuk-client operations` offline to see the exact variables and write flags. There are 131 queries and 24 mutations in total.

## Проверка 22 новых операций

В гостевом режиме проверены 16 запросов чтения. Для остальных шести проверены формирование запросов, параметры и защита записи на тестовом транспорте. Личный аккаунт не использовался. Опция `confirm=True` обязательна для всех мутаций и для `startOnboarding`. Сервис объявляет последнюю операцию запросом, но её влияние на персонализацию неизвестно.

| GraphQL | Python method | Input and purpose | Verification |
| --- | --- | --- | --- |
| getSearchAll | get_search_all | Combined search with per-section flags and cursors | Guest |
| getSearchTracks | get_search_tracks | Query, limit, track_cursor | Guest |
| getSearchArtists | get_search_artists | Query, limit, artists_cursor | Guest |
| getSearchReleaseas | get_search_releases | Query, limit, releases_cursor. The wire name preserves the original spelling. | Guest |
| getSearchPlaylists | get_search_playlists | Query, limit, playlists_cursor | Guest |
| getSearchPodcasts | get_search_podcasts | Query, limit, podcasts_cursor | Guest |
| getSearchEpisodes | get_search_episodes | Query, limit, episodes_cursor | Guest |
| getSearchBooks | get_search_books | Query, limit, books_cursor | Guest |
| getSearchBookAuthors | get_search_book_authors | Query, limit, book_authors_cursor | Guest |
| getAvailableWaves | get_available_waves | List wave presets, no arguments | Guest |
| getRadioByArtistTracks | get_radio_by_artist_tracks | Artist ID, type ARTIST, limit, cursor | Guest |
| getRadioByPlaylist | get_radio_by_playlist | Playlist ID, type PLAYLIST, limit, cursor | Guest |
| getRadioByRelease | get_radio_by_release | Release ID, type RELEASE, limit, cursor | Guest |
| getRadioByTrack | get_radio_by_track | Track ID, type TRACK, limit, cursor | Guest |
| getReleasesByGenre | get_releases_by_genre | Genre IDs, excluded release, optional artists and limit | Guest |
| showOnboarding | show_onboarding | Read recommendations by item, first and skip | Guest |
| getHiddenCollectionIds | get_hidden_collection_ids | Personal hidden items, no arguments | Mock |
| startOnboarding | start_onboarding | Start personalization by genre, first and skip | Mock, guarded query |
| addItemsFromEntity | add_items_from_entity | Add a collection by ID and type | Mock, mutation |
| addItemToHiddenCollection | add_item_to_hidden_collection | Hide an item by ID and type | Mock, mutation |
| removeItemFromHiddenCollection | remove_item_from_hidden_collection | Restore a hidden item by ID and type | Mock, mutation |
| reorderPlaylist | reorder_playlist | Playlist ID and ordered items | Mock, mutation |

Guest means a read-only request also returned a successful GraphQL response on 2026-12-18. Mock means only the local request contract was exercised. The server may change availability or require an account. No live writes were performed.

The existing `getStream` document now also requests track metadata, preview URL and optional HLS information. Its raw response can contain signed links. Prefer `client.tracks.stream` when you need audio, quality selection and preview checks.
