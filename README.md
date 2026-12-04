# Calendula

[![CI](https://github.com/emilbolet/calendual/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/emilbolet/calendual/actions/workflows/ci.yml)

A native calendar for Linux Mint that syncs both ways with your Infomaniak kSuite calendar
and creates kMeet video meetings. Everything is kept in a local database, so it works offline;
changes are sent to Infomaniak when you're back online.

## Install

Calendula needs Linux Mint 22 or newer (Ubuntu 24.04 or newer). On Mint 21, use version 0.1.x.

Download `calendula_<version>_all.deb` from the
[latest release](https://github.com/emilbolet/calendual/releases/latest), then double-click it
and click **Install Package**. Or install it from a terminal, in the folder you saved it to:

    sudo apt install ./calendula_*_all.deb

Then open **Calendula** from the Mint menu (Office → Calendula).

To upgrade, quit Calendula (menu → Quit) and install the newer `.deb` the same way. Your account,
events and settings are kept.

To uninstall: `sudo apt remove calendula`. Your local data is in `~/.local/share/calendula`,
and your settings are in `~/.config/calendula`.

## First start: connect your Infomaniak account

Calendula uses the Infomaniak API with a personal API token:

1. Open the Infomaniak Manager → **API tokens** (Infomaniak's guide: https://faq.infomaniak.com/2582).
2. Click **Create a token** and tick the scopes **workspace:calendar**, **user_info** and **kmeet**.
3. Copy the token and paste it into Calendula's "Connect Infomaniak" window.

The token is stored in your desktop keyring.

## Using it

| Action | How |
|---|---|
| New event | **+ Event** button, Ctrl+N, double-click an empty slot, or drag across empty time |
| New video meeting | **Meeting** button or Ctrl+M (creates a kMeet room with the options you pick) |
| Move / resize | Drag an event; drag its bottom edge to change the end time; in month view, drag it to another day |
| Event details | Click an event: join kMeet, copy the link, see who accepted, edit or delete |
| Views | Day / Week / Month (D, W, M), ← → to page, T for today |
| Show/hide calendars | Tick boxes in the sidebar |
| Sync now | The sync button or Ctrl+R (it also syncs every 3 minutes and when the network returns) |

**Reminders** are desktop notifications on this PC. Set a default in Preferences, or choose one
per event. If a meeting has a kMeet link, the notification has a **Join kMeet** button. Turn on
"Keep running when closed" and "Start at login" in Preferences so reminders arrive even when
the window is closed.

## How sync works

* Every change is saved to the local database immediately, then pushed to Infomaniak.
* Changes are merged field by field: if you change the title offline while someone else changes
  the location on the web, both changes are kept. If both sides change the same field, this PC wins.
* If Infomaniak rejects a change, the event is outlined in red. Its details card shows the reason
  and a **Discard my change** button.
* Calendula syncs events from 6 months back to 18 months ahead, plus any other months you browse to.

## Limitations in this version

* Editing or moving a repeating event changes **all** its occurrences. Deleting one offers
  "this and all later ones" or "all occurrences", but you can't change a single occurrence.
* Reminders are local to this PC. Reminders set in Infomaniak's web calendar are kept but not shown.
* kMeet room options (waiting room, password, …) are applied when a *new* meeting is created.
  Adding kMeet to an existing event adds a plain kMeet link.
* This version was tested against a simulated Infomaniak server. If something looks wrong with
  your real account, run `calendula --probe`. It writes `~/calendula-probe.json` with the API's
  answers, with titles, names and e-mail addresses removed, so the problem can be diagnosed.

## Command line

    calendula                 open the window
    calendula --background    start hidden (reminders only)
    calendula --probe         write an anonymised diagnostic file
    calendula --forget-token  remove the saved token
    calendula --version

Logs: `~/.local/share/calendula/calendula.log`
