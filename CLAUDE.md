# Calendula

Native GTK 3 calendar for Linux Mint that syncs both ways with Infomaniak kSuite Calendar through
the Infomaniak REST API, works offline, and creates kMeet video meetings. Python, no pip dependencies:
everything comes from Debian/Ubuntu packages, so the app ships as a single `.deb`.

Target: Linux Mint 22 (Ubuntu 24.04 base, Python 3.12, GTK 3.24). Must stay compatible with Python 3.10 (Mint 21).

## Commands

```sh
make test        # unit + sync tests against the mock Infomaniak server (fast, no network)
make run-mock    # run the app against the mock server with throw-away data dirs (safe for UI work)
make run         # run the app from source against the REAL account (uses the saved token)
make ui-check    # drive the real UI under Xvfb, write screenshots to build/shots/ (needs dev-deps)
make lint        # ruff, if installed
make deb         # build build/calendula_<version>_all.deb
make dev-deps    # apt packages needed for development and ui-check (asks for sudo)
```

Always use the system interpreter `/usr/bin/python3`, never a venv or pyenv Python: PyGObject (`gi`)
only exists for the system Python.

## Layout

```
calendula/
  __init__.py      version, APP_ID
  __main__.py      CLI: --background, --probe, --forget-token, --version
  config.py        paths (from system/paths), Settings (JSON), local time zone, API_BASE (env CALENDULA_API_BASE)
  secrets.py       API token via system/keyring; 0600 file fallback; env CALENDULA_TOKEN overrides
  system/          OS services, no GTK: paths, timezone, keyring (libsecret/Keychain/Credential Manager),
                   autostart (.desktop/LaunchAgent/Run key). Groundwork for Windows/macOS; tests/test_system.py
  api.py           InfomaniakAPI (urllib). Errors: NetworkError (offline/5xx/429), AuthError (401/403), NotFound, ApiError
  model.py         Event dataclass, from_api/to_api, attendees, recurrence expansion (dateutil), rrule presets
  store.py         SQLite (WAL): calendars, events (+dirty/deleted/kmeet/error flags), contacts, meta, fired reminders
  sync.py          SyncEngine thread: push dirty rows, pull windows, detect server deletions, 3-way merge
  app.py           Gtk.Application: owns Store/Settings/SyncEngine, reminders (libnotify), actions/shortcuts
  ui/window.py     MainWindow = the "controller" the views call (occurrences, create/edit/move/delete)
  ui/views.py      TimeGridView (day/week) and MonthView, cairo-drawn, drag & drop
  ui/editor.py     EventEditor dialog
  ui/popover.py    event details card
  ui/dialogs.py    AccountDialog (token), PreferencesDialog
  ui/common.py     Theme colours from GTK style context, drawing helpers, CSS
tests/
  mock_server.py   FakeInfomaniak + HTTP server mimicking the API (run directly for a demo dataset)
  test_sync.py     end-to-end sync tests (unittest)
  test_system.py   calendula/system for all three OSes (fakes for winreg, `security`)
  ui_driver.py     scripted UI session under Xvfb that saves screenshots
packaging/         build_deb.sh, calendula.svg
.github/workflows/ci.yml        make test on every branch push (Ubuntu 22.04 + 24.04 containers)
.github/workflows/release.yml   on a pushed tag vX.Y.Z (must equal __version__): test on Ubuntu 22.04 + 24.04,
                   build the .deb, publish a GitHub release with notes from CHANGELOG.md
docs/infomaniak-api.md   what we know (and assume) about the API, keep it updated
```

## Architecture rules

- **Local first.** The UI only reads and writes `Store`. It never calls the API directly (the AccountDialog
  token check is the one exception). A change = `store.save_local(...)` + `engine.request(delay)`.
- **Store.revision** goes up on every write. `MainWindow.occurrences()` caches on it. Call
  `window.data_changed()` after writes from the UI thread.
- **Threads:** SyncEngine runs in its own thread. It reports back only via `GLib.idle_add` (see `app.py`).
  Never touch GTK from the sync thread. Store methods are serialized by an RLock and always fetch inside it.
- **Merging:** `sync.merge(local, base, fresh)` is field-wise three-way (base = `server_raw` stored at the last
  sync). Local-only fields (`reminder`) never go to the server. If you add a field to `Event`, decide whether
  it belongs in `MERGE_FIELDS`, `to_api`, and `Store.apply_server` (which preserves local-only fields).
- **Dates:** timed events are stored as aware datetimes. All-day events are naive midnight, with an exclusive
  end. The API wants wall-clock strings `"Y-m-d H:i:s"` plus `timezone_start/end`, **not** UTC or ISO. Views
  work in naive local time (`to_local_naive`).
- **Preserve unknown server data:** PUT bodies start from the fresh server copy (alarms, attachments, colour,
  bookable_resource_id), so fields we don't model are kept.
- **Recurring events:** one row per series. Occurrences are expanded locally. Editing, moving or deleting a
  series affects all occurrences. "This and later" is implemented by setting UNTIL.
- GTK 3 (not 4/libadwaita) on purpose, so the app follows Mint's Mint-Y/Cinnamon themes. Colours come from
  the theme (`ui/common.Theme`), so light and dark themes both work. Check both.

## Testing rules

- Never let tests or the UI driver talk to the real Infomaniak API. Use `tests/mock_server.py`
  (`CALENDULA_API_BASE`, `CALENDULA_TOKEN=test-token`, temporary `HOME`/XDG dirs).
- When behaviour of the real API is learned (e.g. from a `calendula --probe` file), update in this order:
  `docs/infomaniak-api.md` → `tests/mock_server.py` (make the fake behave like the real thing) → a test that
  fails → the fix.
- UI changes: run `make ui-check` and look at the screenshots in `build/shots/` before calling it done.
- `make test` must pass before committing.

## Gotchas

- The app uses `HANDLES_COMMAND_LINE`, so `do_command_line` calls `do_activate()` directly and the
  `activate` *signal* is never emitted. Don't hook startup logic to that signal.
- `HeaderBar` is not a child of the root box: it needs its own `show_all()`.
- `Gtk.Calendar` takes its first weekday from the locale, not from our `week_start` setting.
- `Gtk.Application` is single-instance (D-Bus id `org.calendula.Calendula`). If an installed Calendula is
  running in the background, `make run` just raises that window. Quit it first (menu → Quit).
- Secrets: never print, log or commit the token. `~/.config/calendula/token` (fallback file) is off limits.

## Known gaps / roadmap

- Single-occurrence exceptions for repeating events (needs probe data on how the API models them).
- Show/edit server-side alarms (format unknown, currently preserved untouched).
- Not yet verified against the live API. See "Unverified" in `docs/infomaniak-api.md`.
