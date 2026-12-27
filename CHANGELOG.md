# Changelog

## Unreleased

## 1.1.5

### Fixed

* Synchronize the generated OpenAPI version with package metadata.

## 1.1.4

### Changed

* Report low and moderate findings in optional or test-only dependencies as
  warnings when no patch is available. Keep runtime and build dependencies
  under strict review, including transitive dependencies.

## 1.1.3

### Fixed

* Support graphql-core 3.3 when generating operations without variable definitions.

## 1.1.2

### Fixed

* Apply the shared rate limit after preparing catalogue, account and QR login
  requests. Slow request preparation could let two requests start back to back.

## 1.1.1

### Security

* Request uncompressed HTTP responses and reject unexpected content encodings
  before reading response bodies. This mitigates CVE-2026-142228 and
  CVE-2026-142229 in HTTPX for requests made by this client.
* Check dependency changes in pull requests and audit resolved Python packages
  on every pull request, push to main, daily schedule and before publishing.

## 1.1.0

### Added

* `SyncClient` for scripts, including all 155 GraphQL operations, device login,
  playlist iterators and audio streaming. Each instance owns one event loop.
* Typed music search and lookup methods for tracks, artists, releases and
  playlists on both clients. Batch track lookup preserves order and duplicates.
* Shortcuts to like, unlike, hide and unhide a track on a signed-in account.
* Optional Tiny audio source for authorized accounts in the SDK and CLI.
  GraphQL remains the default. The OpenAPI reference includes the stream request.
* Optional request pacing shared by catalogue, account and login requests.
  Errors expose a retry delay for HTTP 429 and a separate `access_challenge`
  code for HTTP 418 or unexpected HTML access pages.

## 1.0.0

First packaged version under the name `zvuk-client`. Import `zvuk_client` in Python.

### Added

* Terminal QR login with verified, reusable user profiles and opt-in
  working-directory storage. Offline status and local logout retain the device ID.
* Public catalogue search, ordered playlists, personal libraries, listening history,
  recommendations and 155 named GraphQL operations.
* Signed streams, byte-range reads, audio inspection, synchronized lyrics
  and an optional cover colour extractor.
* A separate migration command for reviewing library imports and explicitly
  confirming writes. Saved profiles must be selected by name or location for writes.
* English and Russian messages, a typed Python interface and an OpenAPI
  reference for the supported Tiny HTTP requests.
