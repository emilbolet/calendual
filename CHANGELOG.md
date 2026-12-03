# Changelog

## 0.1.1 — 2026-12-03

- Sync works against the real Infomaniak API: the event list is fetched in 28-day chunks (the API refuses
  longer ranges), and attendees are kept (the list answer leaves them out, so changed events are fetched one by one).
- `calendula --probe` saves the server's error details and tries other range sizes and date formats.
- New work week view (Monday–Friday), with the X shortcut.
- New app icon in a kSuite-like style; the icon also shows when running from source.

## 0.1.0

- First version.
