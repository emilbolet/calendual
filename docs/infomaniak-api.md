# Infomaniak API notes

Base URL: `https://api.infomaniak.com` (override with env `CALENDULA_API_BASE`).
Auth: `Authorization: Bearer <token>`. Token scopes: `workspace:calendar`, `user_info`, `kmeet`.
Token guide: https://faq.infomaniak.com/2582

Sources: Infomaniak's own calendar client (github.com/Infomaniak/mcp-server-calendar,
`src/calendar-client.ts`), the kMeet "Plan a conference" docs
(developer.infomaniak.com/docs/api/post/1/kmeet/rooms), and notes in github.com/nikube/kmeet.

Responses are wrapped: `{"result": "success", "data": ...}`. Errors:
`{"result": "error", "error": {"code", "description"}}`.

## Endpoints used

| Method | Path | Notes |
|---|---|---|
| GET | `/2/profile` | `data.email`, `data.display_name`, `data.preferences.timezone.name` |
| GET | `/1/calendar/pim/calendar` | `data.calendars[]` with `id`, `default`, … |
| GET | `/1/calendar/pim/event?calendar_id=&from=&to=` | from/to = wall clock in profile tz, `Y-m-d H:i:s` |
| GET | `/1/calendar/pim/event/{id}` | single event |
| POST | `/1/calendar/pim/event` | create, returns `data.id` |
| PUT | `/1/calendar/pim/event/{id}` | full update (send all fields, see `Event.to_api`) |
| DELETE | `/1/calendar/pim/event/{id}?calendar_id=` | body `{"notifyAttendees": true, "imip_request": true}` to notify |
| GET | `/1/calendar/pim/contact/all?with=emails` | `data[]` with `id`, `name`, `emails[]` |
| POST | `/1/kmeet/rooms` | creates room + calendar event. Returns `hostname`, `name` (room URL = `https://{hostname}/{name}`), `event_id` |

There is no DELETE for kMeet rooms: delete the calendar event instead.

## Event fields (create/update body)

`calendar_id` (int), `title`, `description`, `start`, `end` (`Y-m-d H:i:s` wall clock),
`timezone_start`, `timezone_end`, `fullday` (bool, all-day uses `00:00:00` and an exclusive end), `freebusy` (`busy`),
`type` (`event`), `rrule` (RFC 5545 without `RRULE:`; `""` removes it), `location`, `meet_room_url`,
`attendees[]` (`className: "Attendee"`, `address`, `name`, `state`, `organizer`, optional `contactId`),
`notifyAttendees`. Update only: `id`, `private`, `color`, `alarms`, `attachments`,
`bookable_resource_id`, `parent_updated: false`, `imip_request: false`.

Attendee `state`: `ACCEPTED`, `DECLINED`, `TENTATIVE`, `NEEDS-ACTION`. The organizer is added automatically
(like the web app does).

## kMeet room body

`calendar_id`, `starting_at`, `ending_at` (wall clock in `timezone`, **not** UTC), `timezone`, `hostname`
(`kmeet.infomaniak.com`), `title`, `options{subject, start_audio_muted, enable_recording,
enable_moderator_video, start_audio_only, lobby_enabled, password_enabled, e2ee_enabled}`.
A room can also be just a URL: `https://kmeet.infomaniak.com/<unique-id>` (no API call, no options).

## Unverified (assumptions in the code, confirm with `calendula --probe`)

- Date format in responses: the code accepts `Y-m-d H:i:s` and ISO 8601 with/without offset.
- Whether the list endpoint expands recurring events (same `id` repeated) or returns the master once.
  Both are handled: recurring items are re-fetched with GET for the master.
- How single-occurrence exceptions / EXDATE are represented (`exdates`? `recurrence_id`?).
- `alarms` format (preserved as-is, not interpreted).
- Calendar fields for name/colour/read-only (`normalize_calendar` tries several names).
- Whether the list response includes `attendees`/`description` (the 3-way merge protects against missing fields).
