# Calendula

Native Qt 6 calendar that syncs both ways with Infomaniak kSuite Calendar through the Infomaniak REST API,
works offline, and creates kMeet video meetings. Python. On Linux there are no pip dependencies: everything
comes from Debian/Ubuntu packages (PyQt6 from apt), so the app ships as a single `.deb`. Windows and macOS
builds (not packaged yet) bundle Python with PySide6.

Target: Linux Mint 22 or newer (Ubuntu 24.04 base, Python 3.12, PyQt6 6.6). Mint 21 / Ubuntu 22.04 is not
supported: it has no python3-pyqt6 (its users stay on the GTK 0.1.x releases from main).
Windows and macOS: Python 3.12 + PySide6.

## Commands

```sh
make test        # unit + sync tests against the mock Infomaniak server (fast, no network)
make run-mock    # run the app against the mock server with throw-away data dirs (safe for UI work)
make run         # run the app from source against the REAL account (uses the saved token)
make ui-check    # drive the real UI offscreen (no display needed), write screenshots to build/shots/
make lint        # ruff, if installed
make deb         # build build/calendula_<version>_all.deb
make dev-deps    # apt packages needed for development and ui-check (asks for sudo)
```

Always use the system interpreter `/usr/bin/python3` for Linux work: PyQt6 and PyGObject (`gi`, for
libsecret and libnotify) come from apt. To try the PySide6 path, use a throw-away venv with
`--system-site-packages` plus `pip install PySide6-Essentials`, and `CALENDULA_QT=pyside6`.

## Layout

```
calendula/
  __init__.py      version, APP_ID
  __main__.py      CLI: --background, --probe, --forget-token, --version
  qt.py            the only Qt import point: PyQt6 or PySide6 (env CALENDULA_QT), Signal, flag()
  config.py        paths (from system/paths), Settings (JSON), local time zone, API_BASE (env CALENDULA_API_BASE)
  secrets.py       API token via system/keyring; 0600 file fallback; env CALENDULA_TOKEN overrides
  system/          OS services, no UI toolkit: paths, timezone, keyring (libsecret/Keychain/Credential Manager),
                   autostart (.desktop/LaunchAgent/Run key). Groundwork for Windows/macOS; tests/test_system.py
  api.py           InfomaniakAPI (urllib). Errors: NetworkError (offline/5xx/429), AuthError (401/403), NotFound, ApiError
  model.py         Event dataclass, from_api/to_api, attendees, recurrence expansion (dateutil), rrule presets
  store.py         SQLite (WAL): calendars, events (+dirty/deleted/kmeet/error flags), contacts, meta, fired reminders
  sync.py          SyncEngine thread: push dirty rows, pull windows, detect server deletions, 3-way merge
  app.py           CalendulaApp (QApplication owner): Store/Settings/SyncEngine, single instance (QLocalServer),
                   reminders, tray (Windows/macOS), actions/shortcuts
  ui/window.py     MainWindow = the "controller" the views call (occurrences, create/edit/move/delete)
  ui/views.py      TimeGridView (day/week) and MonthView, QPainter-drawn, drag & drop
  ui/editor.py     EventEditor dialog
  ui/popover.py    event details card (a Qt.Popup frame)
  ui/notify.py     reminders: libnotify via gi on Linux (with action buttons), tray messages elsewhere
  ui/dialogs.py    AccountDialog (token), PreferencesDialog
  ui/common.py     Theme colours from the Qt palette, drawing helpers, dim(), date formats
tests/
  mock_server.py   FakeInfomaniak + HTTP server mimicking the API (run directly for a demo dataset)
  test_sync.py     end-to-end sync tests (unittest)
  test_system.py   calendula/system for all three OSes (fakes for winreg, `security`)
  ui_driver.py     scripted UI session (offscreen) with real mouse events; saves screenshots, exits 1 on errors
packaging/         build_deb.sh, calendula.svg
.github/workflows/ci.yml        every branch push: make test + ui-check on Ubuntu 24.04 (PyQt6 from apt),
                   unit tests + UI run on Windows/macOS (PySide6)
.github/workflows/release.yml   on a pushed tag vX.Y.Z (must equal __version__): run ci.yml,
                   build the .deb, publish a GitHub release with notes from CHANGELOG.md
docs/infomaniak-api.md   what we know (and assume) about the API, keep it updated
```

## Architecture rules

- **Local first.** The UI only reads and writes `Store`. It never calls the API directly (the AccountDialog
  token check is the one exception). A change = `store.save_local(...)` + `engine.request(delay)`.
- **Store.revision** goes up on every write. `MainWindow.occurrences()` caches on it. Call
  `window.data_changed()` after writes from the UI thread.
- **Threads:** SyncEngine runs in its own thread. It reports back only by emitting Qt signals that are
  connected to methods of a QObject living on the UI thread (see `CalendulaApp._status`), so Qt queues them.
  Never touch widgets from the sync thread. Connect cross-thread signals to bound methods of QObjects, not to
  lambdas (PySide6 may run a lambda in the emitting thread). Store methods are serialized by an RLock and always fetch inside it.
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
- **Qt binding:** UI code imports only from `calendula/qt.py`. Things that differ between PyQt6 and PySide6
  go there (e.g. `flag()`: PyQt6 refuses to OR different Qt enum types). Run ui-check on both bindings.
- Native look: Qt draws native widgets on Windows/macOS. On GTK desktops `app._follow_gtk_theme` selects the
  gtk3 platform theme (qt6-gtk-platformtheme), so Mint-Y colours, fonts and dark mode apply. Colours in the
  views come from the palette (`ui/common.Theme`), so light and dark themes both work. Check both.
- Dates: use `fmt_date` instead of `%-d` in strftime: Windows' strftime does not know `%-d`.

## Testing rules

- Never let tests or the UI driver talk to the real Infomaniak API. Use `tests/mock_server.py`
  (`CALENDULA_API_BASE`, `CALENDULA_TOKEN=test-token`, temporary `HOME`/XDG dirs).
- When behaviour of the real API is learned (e.g. from a `calendula --probe` file), update in this order:
  `docs/infomaniak-api.md` → `tests/mock_server.py` (make the fake behave like the real thing) → a test that
  fails → the fix.
- UI changes: run `make ui-check` and look at the screenshots in `build/shots/` before calling it done.
- `make test` must pass before committing.

## Gotchas

- Single instance: a second `calendula` sends "activate" to the running one over a QLocalServer whose name
  includes the user and a hash of the data folder. So `make run-mock` and the UI driver (own XDG dirs) don't
  collide with an installed Calendula, but `make run` does: quit the installed one first (menu → Quit).
- `QApplication.setQuitOnLastWindowClosed(False)`: closing the window hides it when "Keep running when closed"
  is on; `MainWindow.closeEvent` quits otherwise.
- `QDialog.result()` is a Qt method: the editor's output is `EventEditor.result_event()`.
- `dim()` uses an opacity effect, not a palette copy: a copied palette freezes when the theme changes.
- Secrets: never print, log or commit the token. `~/.config/calendula/token` (fallback file) is off limits.

## Known gaps / roadmap

- Single-occurrence exceptions for repeating events (needs probe data on how the API models them).
- Show/edit server-side alarms (format unknown, currently preserved untouched).
- Not yet verified against the live API. See "Unverified" in `docs/infomaniak-api.md`.
