# Changelog

## Unreleased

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
