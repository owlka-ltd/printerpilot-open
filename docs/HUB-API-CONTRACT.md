# PrinterPilot Hub — API contract v1 (wave 1)

The hub runs on your Mac. The app talks ONLY to the hub (read-only direct fallback
optional). JSON over HTTP on port 8095, bound to the LAN and Tailscale interfaces.
Auth: `Authorization: Bearer <token>`; the phone gets its token by signing in (`POST /v1/pair`, below) and
keeps it in its Keychain. `hub pair-app` still prints one by hand and those keep working. Times are ISO-8601 UTC. All ids are slugs (`sv08-max`, `u1`, `a1`).

## Accounts: signing the phone in

The customer signs in with Apple (Google once the hub has the app's Google client id). They never see a token,
an address or a code. One account owns one hub; that record (`~/.config/printerpilot/owner.json`) is the pairing.

- `POST /v1/pair` `{provider: "apple"|"google", identity_token}` -> `200 {token, hub, claimed}`. The one route that
  needs no Bearer token. The hub verifies the identity token itself (signature against the provider's keys, issuer,
  audience, expiry). A claimed hub answers only its owner. An unclaimed hub is claimed (`claimed: true`) by a caller it
  already trusts (a valid `Authorization: Bearer` on the request, or a phone paired through the relay), or by the first to
  ask while it is open for setup: two hours from starting with no phones yet, from being forgotten or reset, or from
  `python -m printerpilot_hub allow-claim` on the Mac. Otherwise `403` with what to do. A hub whose owner record is damaged
  uses its own copy of it (`owner.json.bak`); with neither readable it refuses new owners (`403`) until `reset-owner`. Errors are `{reason, fix}`: `400` bad request / provider not set up, `401` token refused,
  `403` belongs to a different account, `429` too many failures, `503` the Mac could not reach the provider.
- `POST /v1/pair` `{box, nonce_b64, ciphertext_b64}` -> `200 {hub, claimed, sealed: {nonce_b64, ciphertext_b64}}`: the same,
  tied to ONE phone (newer apps). `box` is the phone's box public key; the ciphertext is
  `{k: "lan-pair", routing, provider, identity_token}` sealed to the hub's `box` key exactly as a relay envelope is, and the
  identity token's `nonce` claim must be `account_directory.bind_nonce(phone routing, phone box, hub routing)`. `sealed` opens
  to `{k: "lan-paired", token, hub, claimed}`. The older shape above still works for older apps, but refuses an identity
  token that carries a `nonce`, and one identity token is good for one device. `python -m printerpilot_hub lan-policy` shows
  when an older app last signed in, and `--require-tied-sign-in on` refuses them.
- `POST /v1/relay/pairing` (Bearer) -> `200 {v, relay, hub, box, secret}`: what a phone needs to pair through the relay.
  `secret` is one-time, valid 15 minutes. A phone already connected at home asks for it and pairs itself, so nothing is
  typed. `404` when `PRINTERPILOT_RELAY_URL` is unset on the hub, `503` when the hub's relay key is unusable.
- `GET /v1/lan/identity?nonce=<8-128 chars>` (NO token) -> `200 {routing, sig, box, box_sig}`: the hub's relay routing public key and an ed25519 signature over `"printerpilot.lan.identity.v1" + nonce`; the hub's box public key and a signature over `"printerpilot.lan.box.v1" + nonce + "\0" + box`. How a phone paired through the relay proves a machine on the Wi-Fi is its Mac before sending it anything.
  Newer hubs also send `tls: {port, sha256}` and `tls_sig`, a signature over
  `"printerpilot.lan.tls.v1" + nonce + "\0" + "<port>:<sha256>"`: the hub's encrypted door on the same address, and the
  SHA-256 (lower-case hex) of the certificate it shows. A hub that could not open that door
  answers `tls: null`, with `tls_sig` over `"printerpilot.lan.tls.v1" + nonce + "\0" + "none"`. Older hubs send neither. The same v1 API is served there. The
  certificate is self-signed, so an app accepts exactly that one and no other. Ask again whenever it does not match: a hub
  that lost its certificate makes a new one, and only the hub's relay key can vouch for it. An app that has once used the
  encrypted door must not go back to the plain one, except while a signed `tls: null` for its own fresh nonce says there is
  none, or when the customer signs in again.
- Older apps on the plain port keep working. The hub records which sign-ins still use it (`home_network` in `/v1/health`,
  and `python -m printerpilot_hub lan-policy`); `plain_unused` turns true after a fortnight without any. `lan-policy
  --require-encryption on` then answers every plain request from another device `426`, except `/v1/lan/identity`, as long as the
  encrypted door is open. If it is not, plain requests are still answered, and `home_network.problem` says so. Programs
  on the hub's own computer are not affected.
- `POST /v1/lan/credential` (relay only) -> `200 {token}`: a home-network token for the calling phone, replacing any earlier one for that phone. `404` from the home network.
- `POST /v1/relay/pairing-code` (Bearer) -> `200 {code: "ABCD-EFGH-JKMN", expires_at_unix}`: a 12-character code, shown on a
  connected phone, that a second phone types. The hub registers it with the relay (`/pair-code/register`, signed with the hub's
  relay key) and the phone resolves it with `/pair-code/lookup`: Owlka's scheme and routes, unchanged. `404` relay not
  configured, `502` the relay was unreachable.
- Finding the hub: it announces `_printerpilot._tcp` on Bonjour. TXT: `v=1`, `host` (its `.local` name), `port`,
  `ip` (IPv4 fallback), `name` (the Mac's name, e.g. "My Mac"). The app browses; no address is typed.
- Bambu printers: the hub remembers the certificate each one first showed, per serial number and service. A different one
  adds the note `printer-certificate-changed` to that printer's `notes`; nothing is refused. Entering the access code again
  accepts it; otherwise the note goes by itself a week after the new one appeared.
- Reset (on the Mac): `python -m printerpilot_hub reset-owner`. Signs out phones that signed in with an account;
  tokens made by `pair-app` keep working.

## Printers

`GET /v1/printers/order` → `{order: [id]}` and `PUT /v1/printers/order` `{order: [id]}` → `{order: [id]}`: the ONE shared
printer order, stored on the hub (in `printers.json`) so the phone, the Mac app and any other device agree. `GET /v1/printers`
and `/v1/overview` already come back in it. PUT takes the full list in the order wanted; unknown ids are dropped, repeats
ignored, and printers it leaves out keep their relative order after the named ones. A newly added printer goes last. `400` if
the body is not `{order: [strings]}`. It is a display order; the one decision it also feeds is "Start next job?" prompts
(`ready_prompts`), which offer a shared queue's next job to free printers in this order.

`GET /v1/printers` → `[Printer]`

```
Printer {
  id, name, colour,                     // user-chosen
  family: "moonraker"|"bambu"|"creality"|"elegoo"|"prusalink"|"flashforge"|"anycubic"|"octoprint"|"snapmaker2",
  brand, model, shape: "bedslinger"|"corexy_enclosed"|"corexy_open"|"idex"|"toolchanger"|"multihead"|"resin",
  tier: "watch"|"control"|"full",
  online: bool,
  state: "idle"|"printing"|"paused"|"complete"|"cancelled"|"error"|"offline",
  job: null | { file, display_name, display_detail|null,   // what to CALL it, see "What a print is called"
                started_at, progress (0-1), layer, total_layers, eta_at, eta_confidence,
                thumbnail_url, plastic_g, tools_used: [int] },
  temps: { nozzles: [{id, current, target, active}], bed: {current,target}, chamber: {current,target}|null },
  materials: [ { slot, tool, colour_hex, type, name, remaining_pct|null, active: bool } ],
  cameras: [ { id, name, live_url, snapshot_url, extra?: true, kind?: "rtsp", note?, keep?: "top", offline?: true } ],   // see "Additional cameras"
  alerts: [ { id, at, level: "info"|"warn"|"error", text,
              job?: string,                     // which print it occurred in; absent if none
              resolved_at?, resolution?, live? } ],   // present only on a resolved alert, see below
  alert_history: [ { ...same shape, always with resolved_at } ],
  klipper_message?: string,          // Klipper's own words while it is shut down or in error; support detail, never a sentence
  last_print?: { outcome: "complete"|"cancelled"|"error"|"unknown", ended_at, file, display_name },
                                        // idle/complete/cancelled printers only: how the newest print ended. Clients label
                                        // EVERY idle printer "Ready" and show this as "Last print finished 2h ago".
  capabilities: [ "status","camera","files","pause","resume","stop","speed","fans","temps",
                  "light","start","calibrate","gcode_console","jog","extrude",
                  "bed_mesh","macros","skip_objects","z_offset" ]
}
```

**A capability is a PROMISE that the driver can serve it, and the app gates every row on one.** A
driver declares a capability only when it overrides the method behind it; `scenarios`-style
enforcement lives in `hub/tests/test_capabilities_are_servable.py`, which walks every driver
against every capability in both directions. The three read-ish ones are the newest:
`bed_mesh` → `bed_mesh()`, `macros` → `macros()`/`config_files()`, `skip_objects` →
`print_objects()` plus the `exclude_object` action. A Bambu declares none of them, so its printer
screen does not offer those rows at all.

### `GET /v1/printers/{id}/objects` -- the objects on the plate (labels added)

```
{ bed: {width, height}, current_object: string|null, excluded: [name],
  objects: [ { name, label, number, center: [x, y], polygon: [[x, y], ...] } ],
  skippable?: bool }            // Bambu only, see below
```

* `name` is unchanged and is what a skip sends back (`exclude_object` action, `names: [name]`). On Klipper it is the
  printer's own upper-cased name (`DRAGON.STL_ID_2_COPY_0`); on a Bambu it is the object's label id as text (`"25"`).
* `label` (string) is what to show: the base name with the slicer's suffixes and extension taken off, title-cased if
  the printer upper-cased it, and the number appended when more than one object shares that base: `"Dragon 3"`.
  `ID_n` (an object the slicer had no name for), a mesh-file hash (MakerWorld's `65e15562...`) or a generic word reads
  as the print's own name from its file name (`PocketCat-U1-21up.gcode` -> `"Pocket Cat 3"`), else `"Object"`.
  A designer-numbered set of separate objects (`D60_01` ... `D60_16`) is ONE base numbered by plate position, so
  `number` is always the plate-order badge; a base that is not a word (`D60`) takes the print's name too
  (`16x_Wyverns_60pct_SV08Max.gcode` -> `"Wyverns 1"`..`"Wyverns 16"`).
* `number` (int or null) is that number; null when the object is the only one with its base name. Numbers follow the
  PLATE, not the file: front row first, left to right (by centre y, then x). Derivation: `hub/printerpilot_hub/object_names.py`.
* **Bambu (A1).** The printer publishes no object list, so the hub reads it from its own kept copy of the job (`print_files.py`; nothing is fetched by this route): `slice_info.config` `<object identify_id>` and `plate_N.json` `bbox_objects`, or the G-code's label markers. `polygon` is the footprint rectangle, `excluded` is the printer's `s_obj`, `current_object` is always null (the A1 does not say). `skippable` is true for 2..64 objects: the user switched the A1's `skip_objects` (`SKIP_ENABLED` in `drivers/bambu.py`; the request has not yet been sent to a real printer). The command goes through the same confirm card as every printer, and the hub waits for the printer's own `s_obj` to list the object: `200` only when it does; `502 {error: "printer_did_not_act", reason}` when the printer refuses or does not skip (a Bambu that refuses because the command was not signed by a Bambu app adds `refusal: "signed_commands_only"` and the Developer Mode `fix`, and, when the refusal is provably of the hub's own command, skip, speed, fans, temperatures,
  light, console and start are withheld for up to 12 hours or until `POST /v1/printers/{id}/controls/retry`; stop, pause and resume never are), with the outcome (`accepted` / `rejected` / `no_effect`) written to the audit log and the print's command timeline. A Bambu can never skip on a plate of more than 64 objects (Orca encodes each object as one bit of a 64-bit mask).
* `404` with a sentence (the hub's usual `Unsupported` refusal) when there is no job, no kept file yet, or the file
  labels no objects.

`z_offset` is served by the `gcode` action: `SET_GCODE_OFFSET Z_ADJUST=<-1..1> MOVE=1`, which passes mid-print without a card
inside +/-1 mm. Klipper machines declare it from the `gcode_move` object; a Bambu does not, and the live offset comes back as the
`z_offset` extra.

### A printer that stops itself mid-print

When a Klipper printer (SV08 Max, U1) goes to `webhooks.state` shutdown/error while printing or paused, or a Bambu stops a print with a
fault, the hub opens ONE incident (`hub/printerpilot_hub/shutdown_incident.py`) and serves an `error` alert with id `printer-shutdown` and
`kind: "printer_shutdown"`. Its `text` is the whole plain-English message ("SV08 Max shut down mid-print, the bed is cooling. The printer
stopped itself at layer 43: its controller ran out of room for queued moves. Its heaters are off, ... Open PrinterPilot to restart it and
reheat the bed."), and a client shows it in place of Klipper's raw alert. A client offers "Restart and reheat the bed" when the alert has
that `kind` and the printer takes `gcode_console`: it sends `gcode {line: "FIRMWARE_RESTART"}` with `expect_state: "error"`, which is the
ordinary `428` confirm card (FIRMWARE_RESTART always needs one). After a restart the person approved, the hub itself sets the bed back to
the print's bed temperature once Klipper is ready (one `temp {heater: "bed"}`, at most three tries, then it gives up and says so). It never
moves anything.

AUTOMATIC RECOVERY (widened). A Klipper printer that shuts down mid-print, OR while the hub is holding its bed warm (a bed set by hand under
`<config dir>/bed_hold/<printer id>`, or the hold after an earlier recovery), is restarted by the hub itself with no card: evidence first,
one `FIRMWARE_RESTART` through the executor's sanctioned door, then the bed back to the print's (or the held) target, never under 50 C,
nozzle left cold, held for days, and a push saying so. It does NOT restart, and alerts instead, after a heater, thermistor or thermal fault
(a dead hotend FAN is not one), an emergency stop or no reason, a printer on hold, a second shutdown within 15 minutes of its last automatic
restart, an unknown bed target, a non-Klipper printer, or while `<config dir>/printer_auto_recovery_off` exists. An idle printer whose bed it
is not holding is never restarted.

The same moment sends a push at `interruption-level: time-sensitive` (the ordinary passive "print failed" is held back) and an
`[INCIDENT]` email to the owner where the private tooling notify path exists. klippy.log, the G-code console and the print state are saved to
`<data dir>/incidents/<printer>-<timestamp>/`.

### Why a printer is paused

While a printer is `paused` the hub adds `pause_reason: { kind, text, at }` to it, and ONE `warn`-level alert with id `pause-reason` or
`pause-reason-<epoch>` carrying the same `text`, in plain English ("Paused by the printer: it thinks the nozzle is clogged (it only
pushed through 255 of the expected filament). Check the nozzle and the camera before resuming."). A client that already shows the newest
non-`info` alert as the paused card's message needs no change. `text` is never empty: unknown is "Paused, the printer didn't say why."
Bambu uses its HMS / `print_error` text (no second alert when that alert is already on the card). When the pause ends the alert resolves
as `pause_over` ("The pause ended 4 min ago. While it was paused: ..."). A printer with the Sovol clog check also carries `clog_check: true`.

### `alerts` IS THE PRINTER'S PRESENT CONDITION. `alert_history` IS WHAT HAPPENED.

`alerts` used to ACCUMULATE: every
non-transient alert was kept until a human pressed Clear, so the list was a history of everything that had ever been true, served
as the printer's condition *now*. Six hours-old Bambu codes decoded into "a jammed filament in AMS lite slot 3" at midnight; the A1 had been printing fine the whole time. Separately, HMS `0300400C` ("The task was canceled") from a print that ended at
19:13:58 was shown beside a different, healthy job that started at 19:32:34.

* **`alerts` carries LIVE conditions, plus resolved ones as notifications.** A live condition is what the printer is reporting
  right now, in the job it is running now. A resolved one carries `resolved_at`, `live: false` and `level: "info"` (changed). **A
  "Needs you" row, a lock-screen card or an urgent push must be built from entries WITHOUT `resolved_at`** (a client that ignores
  the new fields still gets this right, because `info` is not urgent). The bell's list is where the resolved ones belong.
* **`alert_history` carries retired ones**, newest first, capped. Each keeps `at` (first seen),
  `resolved_at`, the `job` it belonged to, and `resolution`. **A client must render it as history
  and must never count it as attention.**
* **`resolution`** is `no_longer_reported` (the printer's status stopped containing it; **the hub
  cannot tell the printer recovering from a person fixing it, so it claims neither**, and older
  rows stored as `recovered` are served under this name), `print_failed` (it killed the print),
  `job_ended` (it belonged to a print that is over), `cleared_by_hand` or `evicted`.
* **A resolved alert stays in `alerts` as a notification.** That is deliberate and is the never-
  lose-a-message rule: nothing is retired until the hub has positive evidence it was served to a
  client, and then not for a week more (or until the customer presses Clear, which moves it to
  `alert_history`). Its `text` has been rewritten into the past tense with its age ("No longer
  reported, 1 hr ago. …"), so it reads as over even on a client that knows nothing about these
  fields.

**A CLIENT SHOULD RENDER `alert_history`, and until one does there is a known soft spot.** Nothing
retires until the hub has evidence the RESOLVED form was served, and the strongest evidence
available on this side of the wire is "it went down the socket" — which proves it reached the relay
or the TCP connection, not the phone. If the app is suspended with its subscription still held, a
fault that appears and clears overnight can be stamped as shown and retired; it is then in
`alert_history` and, until a client draws that list, invisible. The same weakness sits under every
APNs send here (an Apple 200 means accepted, never displayed). Rendering history closes it, which is
why that is the next change rather than inventing an acknowledgement the protocol does not have.

Both lists are server-authored; a v1 client that ignores the new keys gets live conditions plus
resolved notes at level `info`, which its Needs-you strip already ignores and its bell lists. The rules, and which direction each one fails in, are argued in
`hub/printerpilot_hub/alert_state.py` and pinned by `hub/tests/test_alert_staleness.py`.

`GET /v1/printers/{id}` → `Printer` · `GET /v1/printers/{id}/stream` → server-sent events
of partial `Printer` updates (≤1/s).

## The print ledger's list: ETA history thinned, and paging

`GET /v1/ledger/attempts?printer_id=&limit=&before=&full=` -> a bare JSON list of attempts, newest first (unchanged shape).
`GET /v1/ledger/attempts/{id}` and the reply of `POST /v1/ledger/attempts/{id}/usable` carry the same attempt shape.

- **`eta_predictions` is thinned unless `?full=1`.** The recorder writes a prediction every tick, so one long print held
  105,492 of them: 10 MB for one SV08 Max attempt and 52 MB for that printer's list (Bambu A1 66 MB), which the phone
  took over three minutes to read and which cannot cross the relay (1 MiB a frame). By default each attempt now carries
  at most four predictions, in the same shape and in time order: the earliest and latest of all, and the earliest and
  latest whose `predicted_finish` is after the attempt's `started_at`. Those are exactly the ones both clients'
  "First estimate / Last estimate" rows read, so an app that predates this draws the same rows. `?full=1` (list and
  single attempt) returns every prediction; the usable-parts reply is always thinned.
- **`before=<attempt_id>` pages.** The next `limit` attempts after that one, in the order the list walks (own start,
  then id, newest first). Pass the last `attempt_id` of the page you have. `400 {reason, fix}` for an id the ledger
  does not hold. A hub that predates this ignores it and answers the first page again, so a client must stop when a
  page brings nothing new. Without `before` the reply is the first page, as before.
- Measured on a copy of the live ledger, `limit=200`: SV08 Max 52.5 MB -> 110 KB (34 prints), Snapmaker U1 22.0 MB -> 105 KB (41),
  Bambu A1 66.1 MB -> 181 KB (75); the largest single thinned attempt is 16 KB. For every one of those 150 prints the first and
  last estimate from the thinned list equal those from the full one. `hub/tests/test_ledger_list_trim.py` pins the 1 MiB bound on
  a list of 100,000-prediction prints.

## The slicer settings a print was sliced with

`GET /v1/ledger/attempts/{id}/settings` -> `200 {attempt_id, settings: {key: value, ...}, count}`, the settings the hub read from the sliced
file when the print started (the same blob `settings_sha256` points at). `404 {reason, fix, settings_status}` with one plain sentence when the
attempt has none: `settings_status` is `pending`, `unreachable`, `tail_only`, `ambiguous`, `unsupported`, `failed`, `no_block` or `not_recorded`.
Read-only. Reaches the phone over the relay like every other ledger GET.

## The printer page's panels

Six read-only routes behind the printer page's sections (bed mesh profiles, console, macros, temperature graph, System).
Full shapes and the reasoning: `docs/HUB-API-EXTENSIONS.md` section 7. None of them sends anything to the printer. Every one
answers `404 {reason, fix}` with a sentence when the printer does not have the thing (the app hides that section), `404`
for an unknown printer, `502 {reason, fix}` when the printer cannot be reached, and `401` without the app token.

`GET /v1/printers/{id}/console?count=N`

The printer's own console, oldest first, temperature reports removed. `count` 1-500 (default 100).
`{"entries": [{"time": 1747761092.15, "type": "command"|"response", "message": "..."}], "count": 1}`.

`GET /v1/printers/{id}/commands/catalog`

Every command the printer answers to: `{"commands": [{"name", "help", "macro", "hidden", "kind", "asks_first"}], "count",
"z_offset_save": "Z_OFFSET_APPLY_PROBE"|"Z_OFFSET_APPLY_ENDSTOP"|null}`. `asks_first` is the app's cue to ask "Run X?"
before a macro button; it never replaces the hub's own check on `/commands`.

`GET /v1/printers/{id}/temps/history?seconds=N`

The recent past the printer kept (`seconds` 10-1200, default 600), at most 120 points per heater:
`{"seconds", "sensors": [{"id", "label", "kind": "nozzle"|"bed"|"chamber"|"other", "temps": [..], "targets": [..]|null}]}`.

`GET /v1/printers/{id}/system`

Firmware, the printer's computer, its boards, lifetime totals, input shaper, updates, power devices, and whether Klipper is
holding unsaved settings: `{"klipper", "host", "mcus", "totals", "input_shaper", "updates", "power_devices",
"save_config_pending", "spoolman"}`. A part the printer does not have is `null`, never a guess.

`GET /v1/printers/{id}/bed-mesh/profiles`

The saved bed meshes and which one is loaded: `{"active": name|null, "profiles": [{"name", "range_mm", "rows", "cols"}]}`.

`GET /v1/printers/{id}/endstops`

Each endstop read now: `{"endstops": {"x": "open"|"TRIGGERED", ...}, "state"}`. **`409 {reason, fix}` while the printer
is printing or paused**: Klipper answers this by taking its G-code lock, which a running print must not wait for.

## The bed's flatness

`GET /v1/printers/{id}/bed-mesh`

What Klipper measured when it last probed the bed. A bowed or twisted plate is the commonest cause of a
first layer that sticks on one side and not the other, and it is invisible without this.

```json
{"profile": "adaptive-FFFF8C0F01F0",
 "mesh":   [[0.012, -0.004, ...], ...],
 "probed": [[0.010, -0.002, ...], ...],
 "min": [25.93, 24.91], "max": [473.69, 474.59]}
```

Millimetres of deviation from flat, rows outermost, exactly as Klipper reports it. `mesh` is the interpolated grid (169 x 175 on
an SV08 Max); `probed` is the points actually touched (57 x 59). `min`/`max` are bed coordinates in millimetres.

**A printer with no probe, or one that has not run a mesh yet, answers with the hub's usual refusal.**
It does NOT return an empty mesh: "I have not measured" and "it is flat" are opposite claims, and the
second would send someone hunting for a first-layer fault that is really an unmeasured plate.

## The AI failure check, per printer

The phone's Settings > Notifications has "AI failure check" per printer. It is Off/On: a stored `0` is Off; no stored
value, or any non-zero value (60/300/900/3600 from existing phones), is On. "How often" is not honoured by design:
the check costs almost nothing and runs about every 5 s, so only 0 versus non-zero matters. Off means the hub takes no
camera samples for that printer and raises no "plate looks empty" alert; an alert already raised clears.

### `GET /v1/notification-prefs`

`{events: {name: bool}, ai_check_interval_s: {printer_id: seconds}, ai_check_on: {printer_id: bool}}`.
`ai_check_on` is derived, and lists only printers with a stored value (an unlisted printer is On).

### `PUT /v1/notification-prefs/ai-check/{printer_id}`

Body `{"seconds": int}` (old clients; 0 = Off, else 10 to 86400) or `{"on": bool}` (stored as 300 or 0). Sets ONE
printer and touches no other printer and no event switch. Returns the same shape as the GET. `404` with
`No such printer.` for an unknown id; `422` with a plain sentence for a bad body. The whole-copy
`PUT /v1/notification-prefs` now merges `ai_check_interval_s` per printer id over what is stored, so a phone that
does not know a printer never deletes its value.

### `POST /v1/live-activity-start-token` -- the lock-screen card's push-to-start token

Body `{token, device?, apns_environment?}`. `token` is ActivityKit's `pushToStartTokenUpdates` token (hex), `device` the app's
install id (a phone that reissues its token replaces its old one), `apns_environment` `production` or `sandbox`. Answers `{ok,
start_tokens}`. With one registered, the hub STARTS the fleet card itself when a print starts and no card is registered, and again
when it retires a card at 7h45m while a print is still running (`PrintNotices.start_card`). The new card's own token then arrives
through `POST /v1/live-activity-token`, which since the same date also takes an optional `activity_id` (ActivityKit's id for the
card) so a token reissued mid-card keeps the card's age. The body may also carry `reports_channel_cards: true` (the app confirms
channel cards, below).

### Broadcast channel for the lock-screen card

When Apple lets the hub open a broadcast channel (Broadcast switched on for the App ID), every card the hub starts
listens on a NEW channel (`input-push-channel`), and the content state carries `channelId`. The hub then updates,
retires (7h45m after ITS OWN start push) and ends the card through the channel, with no token from the phone. The old
channel's card is always ended before the next one starts, so there is never more than one card. Without a channel
the token route above runs unchanged.

- `POST /v1/live-activity-channel` `{apns_environment?}` -> `{ok, channel_id}`: the channel a card the APP starts
  should listen on (`pushType: .channel`). `channel_id` is null when channels are not available.
- `POST /v1/live-activity-channel-card` `{channel_id, apns_environment?, started_at?}` -> `{ok}`: a card is listening
  on this channel (the app adopted the hub's, or started its own at `started_at`, epoch seconds). `ok: false` means the
  channel is no longer current. A hub-started card not confirmed within 15 minutes is ended and restarted once, but
  only for an app that registered with `reports_channel_cards`.

### `GET /v1/notices/{notice_id}/picture` (wave 3 (c))

The picture frozen when that notification was sent, for the phone's notification extension (it asks by the
`notice_id` in the push, over the LAN or the relay). Read-only. `200` with `image/jpeg` (at most 300 KB) and
`X-Picture-Source: camera` or `model`. `404` JSON `{"reason", "fix", "source": "none"}` with `X-Picture-Source: none`
when there is no picture: older than a week, or neither the camera nor the model picture was available.

## Pairing

- `GET /v1/discover` → `[ {family, brand, model, shape, host, serial|null, name_hint, already_paired} ]`
  (runs SSDP 1990/2021 for Bambu, mDNS `_moonraker._tcp`/`_octoprint._tcp`/HTTP probe 7125,
  UDP 3000 Elegoo, Flashforge/Snapmaker broadcasts; ≤8 s).
- `GET /v1/catalogue` → brands → models with `shape`, `family`, `pairing_steps[]` (plain-English,
  with `image_key` for the step illustration) and the fields needed (`access_code`, `serial`,
  `api_key`, `host`).
- `POST /v1/printers` `{family, host, credentials{...}, name, colour}` → runs the live capability
  check and returns the `Printer` with the tier earned, or `422 {reason, fix}` in plain English.
- `PATCH /v1/printers/{id}` `{name?, colour?}`.
- `DELETE /v1/printers/{id}?keep_history=true|false` → wipes credentials (Keychain) and,
  if asked, recordings and history. Returns what was deleted.

## Commands (state-bound executor)

`POST /v1/printers/{id}/commands` `{action, args, expect_state}`

- `action` ∈ pause, resume, stop, speed{pct 50-150}, flow{pct 80-120}, fan{name, pct},
  light{on}, temp{heater, target}, start{file}, calibrate{kind}, gcode{line}.
- `expect_state` is the state the app showed; if the printer's state differs → `409` (the
  printer changed under you), nothing sent.
- Mid-print (`printing`/`paused`) a command passes unconfirmed ONLY if the exact command form the driver would send is a
  `verified` entry in that printer's safety profile (`hub/printerpilot_hub/safety_profiles.json`: a universal action list shared
  by every printer, mapped by each driver to its family's own command form, plus per-family and per-model entries each carrying a
  `verified:` note or `false`). Universal actions: pause, resume, stop (Klipper: `CANCEL_PRINT_CONFIRMED`), speed 50-150, flow
  80-120, part/aux/exhaust fans, lights, z-offset babystep, display message (`M117`), purifier where present. Anything else,
  including unverified entries and every unknown printer, → `428 {confirm_token, card{title, what_happens, why_risky}}`; never a
  hard refusal. The app shows a card; repeating the call with `confirm_token` (valid 60 s, bound to printer + action + args +
  state) sends it. `FIRMWARE_RESTART`, `RESTART`, `M112` always need a token, in every state, with ONE exception: the app's
  Emergency stop button. The app asks "Are you sure?" itself, at once, and on Yes sends `{action: "gcode", args: {line: "M112"},
  expect_state, confirmed_in_app: "emergency_stop"}`; for exactly that (a lone `M112` with that marker) the hub sends at once with
  no 428 and no card. An `M112` without the marker (console, chat) or bundled with other lines still cards. A profile entry may
  set `card_always` (Snapmaker U1 stop via its own `CANCEL_PRINT`): a card in every state.
- Every command is appended to `~/.local/share/printerpilot/audit.jsonl`.

## Library

What the phone's Make tab lists. The app (`HubClient.swift`) calls these routes; the hub was built to
match it, and the item shape is `docs/HUB-API-EXTENSIONS.md` section 5 (`LibraryItem` in the app).

- `GET /v1/library` -> `200 {items: [LibraryItem]}`. Two sources, one list: models the customer added (stored by
  the hub under `<data>/library/`), and every CAD design (read from the CAD store, never copied; shown as
  `kind: "project"`, id `design-<id>`).
  - **An empty Library is `200 {"items": []}`.** The app says "your Library is empty".
  - **A Library the hub cannot read is an error** (`500 {reason, fix}`), never an empty list. The app says "isn't
    available". The two must never be confused: a damaged index does not read as "no models".
  - `LibraryItem`: `id`, `name`, `kind` (`"model"` / `"project"`), `detail` (plain English), `updated_at` (ISO-8601
    UTC, when it was added), and for models `path`, `bookmark`, `source_url`, `source_site`, `author`, `license`,
    `thumbnail_url`, and `location` (below). **A key is absent when the hub does not know it.** A stored file has no thumbnail and no print
    time here; a size appears only inside `detail`, and only when the file is on disk to measure.
  - A model whose file has gone missing stays in the list with no `path` and a `detail` saying so. It does not
    fail the list.
  - **`location`** says where the model's file lives, and so what removing it from the Library does (absent for a
    bookmark; an older hub never sends it, and means `"stored"`): `"stored"` is the hub's own hidden copy under
    `<data>/library/files`, which `DELETE` removes; `"folder"` is a file in the customer's PrinterPilot folder
    (see "The PrinterPilot folder"); `"in_place"` is a file the customer chose to LEAVE where it was (Desktop,
    Downloads, a cloud drive). **Only `"stored"` is ever deleted by the hub.** `detail` says which it is in words.
- `POST /v1/library/models` -> `201` with the new `LibraryItem`, or `200` with the existing one when `client_id` was
  already added (idempotent). Multipart: `metadata` (JSON) then `file` (absent for a bookmark). Files are
  streamed to disk, **into the customer's PrinterPilot folder** (`location: "folder"`), under a name that is never
  already taken: a file of the same name there is not replaced, the new one is saved as `name 2.ext`. If that
  folder cannot be used the hub's own hidden copy is kept instead (`location: "stored"`) rather than losing the
  download, **and the `detail` says so**: that it is NOT in the PrinterPilot folder, why, and where to allow access
  (System Settings, Privacy & Security, Files and Folders). A new file is recorded in Recent files. Accepted: `.3mf`, `.stl`, `.step`, `.stp`, `.obj`, `.gcode`, `.gco`, `.gc` (the adapt flow still reads only 3MF/STL/G-code); anything else is `422` in plain words.
  A re-send of a file whose copy has gone missing puts the file back. A bookmark needs an `http(s)` `source_url`.
  The file name is reduced to one safe component; it never chooses a path.
- `DELETE /v1/library/models/{id}` -> `204` (no body) after removing the entry AND its stored file. **That is true only
  for `location: "stored"`.** For `"folder"` and `"in_place"` it removes the entry and touches no file: the
  customer's file is deleted by the customer, in Finder, never here. `404
  {reason, fix}` for an unknown id. There is no undo. If the file cannot be moved aside, or the list cannot be saved, the
  hub says so (`500`) and the model stays in the list with its file. If the list is saved but the final deletion
  of the file then fails, the model IS gone from the list and the `500` says "removed from your Library, but the
  hub could not delete its file", with the leftover folder in `fix`. If the list could not be saved AND the file
  could not be put back, the model is still listed but cannot open, and `fix` names the folder holding its file.
  It never reports a plain success while the file is still there. A CAD design id
  (`design-<id>`) is `422`: designs are not stored in the Library, so the reason says to remove them from the
  Design screen. Nothing is deleted.
- `PATCH /v1/library/models/{id}` with `{"name": "New name"}` -> `200` with the updated `LibraryItem` (same shape as
  the list). Changes the DISPLAY name only: the stored file keeps its name, so `path` is unchanged and a model
  adapted before the rename still opens. The name is trimmed; blank, or over 200 characters, is `422 {reason, fix}`.
  `404` for an unknown id. A `design-<id>` id is `422` as above.
- Not reachable through the relay: the relay envelope carries JSON only, so adding a model works on the direct
  connection; `GET /v1/library` works on both. DELETE and PATCH use the relay's ordinary JSON route call; a `204` arrives as status 204 with a null body.

## Model preview

`POST /v1/preview/3mf`. Body: the raw bytes of a 3MF (not multipart). Nothing is stored. Model I/O cannot read 3MF at all
(measured; see `hub/printerpilot_hub/preview3mf.py`), so the hub reads it and hands back geometry plus colour.

- `200 {version: 1, unit: "mm", coloured: bool, colours: ["#RRGGBB"], triangle_count, bounds: {min:[x,y,z],
  max:[x,y,z]}, parts: [{colour: "#RRGGBB" | null, vertex_count, triangle_count, vertices, indices}]}`.
  `vertices` is base64 of little-endian float32 x,y,z triples (build-plate millimetres, Z up); `indices` is base64
  of little-endian uint32, three per triangle, into that part's own vertices. One part per colour.
- `coloured` is true only when the model uses at least two distinct looks. A single-colour or colourless file
  returns one part with `colour: null`, which the phone draws with its ordinary material, as it does an STL.
- `422 {reason, fix}` for an unreadable 3MF or one with no printable shape, or past the hub's memory guard (more
  than 24 million triangles IN THE FILE's meshes or 4 GB of model XML: "too large for the hub to read"); `413` above 300 MB. A
  detailed model is SIMPLIFIED, never refused (see below). The guard counts each mesh ONCE, not once per copy: a plate
  that places one mesh many times (12 slippers, 3.76 M triangles each, 45 M placed; refused until then) is
  simplified per distinct mesh BEFORE its copies are placed, so it is never refused for its copies.
- Direct connection only: the relay envelope carries JSON, not a binary upload.

`POST /v1/preview/model`. Body `{path}` (a 3MF, STL or G-code file already on the hub, same gate as
`/v1/adapt/inspect`) or `{adapt_job}` (the model behind a prepared file: the adapted 3MF the slicer was given, kept
while the hub runs). Optional `max_triangles` (clamped to 5,000..150,000; anything else means 150,000): the phone's
RELAY client sends 30,000, because a 150,000-triangle reply (~2.8 MB) does not fit the relay's 1 MiB frame and would
come back 413. Same reply as above; plain JSON both ways. STL has no colour: one part, `colour: null`.

- **A multi-plate 3MF is answered as plates** (the user's 10-plate MakerWorld nutcracker was measured as one
  1413 x 1035 mm model). A file whose slicer config (`Metadata/model_settings.config`) puts things on TWO OR MORE plates
  adds `plates: [{plate, name, objects, size_mm: [w, d, h]}]` (each plate's own exact size) and `plate` (null = the whole
  file). Optional body field `plate: <n>` (from 1) draws only that plate's build items; its `bounds` are that plate's. A
  plate the file does not have is `422`. A one-plate file carries neither key, exactly as before. Also honoured with `chunk`.

- **A model over 150,000 triangles is simplified** (quadric edge collapse, `fast-simplification`, colours kept; vertex clustering only if
  the library is missing or fails, which the hub logs; a file of 4 MB or more is read and simplified by `printerpilot-mesh` (`hub/mesh`,
  the same collapse in Rust on every core), and in Python when that is missing or cannot, which the hub logs too) and the reply carries
  `decimated_from: <the file's real triangle count>` (every copy counted: 45,129,552 for 12 slippers); `bounds` are always
  the WHOLE model's, so a plate-fit verdict never depends on what was dropped. **A plate of copies** (a mesh placed more
  than once) is simplified once per distinct mesh, each to its share of `max_triangles`, then placed; a part of at most
  2,000 triangles (a hanging loop, a label) is kept whole in its own colour unless such parts would take over half the
  target (`preview3mf._Scene.preview_soup`). Measured on the 12-slipper file: 7.7 s, 124,272 triangles sent, every copy's
  loop intact. Every other mesh over its share is simplified the same way, placed once or many times. A mesh over 750,000 triangles
  is collapsed in slabs with their borders held and then once more whole, so the preview process stays under 2 GB
  (measured: 1.6 GB on a 12.96-million-triangle file). Measured earlier on a real 999,850-triangle coloured 3MF: 23.5 MB and 4.5 s before,
  3.3 MB after. Replies are cached on (path, mtime, size, max_triangles); a SIMPLIFIED reply is also kept on disk
  (`<data dir>/preview-cache`, 300 MB, oldest out first) so it survives a hub restart. The file itself is only read.
  There is no two-million-triangle refusal any more (removed: a 2.3-million-triangle model hit it). Measured on that file on the Mac mini: 10 s and 548 MB peak the first time,
  a 2.8 MB reply of ~127,000 triangles; instant after.
- **Full detail** (`chunk`, what the apps ask for): a model up to 1,000,000 placed triangles is sent as it is, a larger one
  is simplified to that. Measured: about 5 MB, 11 relay chunks, for files of 6 and 26 million triangles.
  Optional `open_plate: true` (only with no `plate`) draws the plate the viewer opens on, the biggest one, and the reply
  says which in `plate`. An older hub ignores the field and answers the whole file.
- **Prepared ahead.** The hub builds the viewer's version of Library files, newly sliced files and kept print files in a
  low-priority child process, under the same cache key the viewer asks with, so opening one is under a second. A file
  never prepared still takes 14 to 21 s the first time at these sizes.
- `422 {reason, fix}`: unreadable file, past the memory guard above ("too large for the hub to read"), or G-code
  ("G-code is a list of printer moves, so there is no model in it"). `404 {reason, fix}` for an `adapt_job` the hub no
  longer keeps.

## Layer preview

`POST /v1/preview/toolpaths`. Body `{job}` (a finished slicer job) **or** `{path}` (a G-code file on the hub, same gate as
`/v1/preview/model`), plus optionally `{from, count, travel, scalars, wait}`. Read-only: the G-code is opened for reading, never written,
and no printer command is sent. Plain JSON, sized for the relay (see "Size" below).

- **Without `from`: the summary.** `{version, source, layer_count, complete, layers: [[z, height] ...], unit, origin, bed,
  bounds, types: [{name, length_mm, share, moves}], tools: [{index, colour, length_mm}], filament_colours, has_travel,
  moves, simplified_from?}`. `layers` is every layer's Z and height (null where the G-code did not say). `bed` is
  `[min x, min y, max x, max y]` from the file's own `printable_area`, or null. `types[].name` is the slicer's own `;TYPE:`
  word as written; **null is a move that came before any `;TYPE:` and is UNKNOWN**. `tools[].index` null means the file
  named no tool. `length_mm` and `share` are exact sums over the moves; time and weight per feature are not sent because
  the G-code does not carry them.
- **With `from` (1-based): a window of layers.** `{version, from, layers: [{n, runs: [[type, tool, width|null, count] ...],
  points, simplified?}], next}`. `type` indexes `types`; `-1` is travel and `-2` a wipe (both omitted unless `travel: true`).
  `tool` is -1 when none was named. `points` is base64 of little-endian uint16 x,y pairs, every run's points in order;
  mm = `origin + step * unit`. `next` is the first layer NOT in this reply, null at the end: loop until it is null.
- **Size.** The relay refuses a frame over 1 MiB and a sealed reply is about a third bigger than its JSON, so a window is
  capped at 400,000 bytes of JSON (and 60 layers). A layer too big alone is thinned (Douglas-Peucker, growing tolerance) and
  marked `simplified: true`. A print over 2,000,000 points is thinned as a whole and the summary says `simplified_from` (the
  file's real move count) against `moves` (what is shown), the same idea as `decimated_from` on the model preview. Measured
  on a real 651-layer print: the summary is 12 KB and the whole print is 11 windows of at most 140 KB.
- **A layer too big for one reply, in parts (`parts: true`).** A dense layer is big in RUNS, not points: each run costs a ~40-byte
  row, so a name-tile layer of 15,000 two-point lines is ~740 KB however far it is thinned, and thinning up to 3.2 mm turned every
  curve of the lettering into straight chords (AB_name_tiles_U1, layers 8 to 10). A client that sends `parts: true` gets such a
  layer WHOLE instead: a reply carrying one layer cut into consecutive pieces of its runs, in file order, each a complete layer
  dict with `part` (0-based) and `parts`, and the retraction markers on part 0. While parts remain `next` is the SAME layer and
  `next_part` says which to ask for (`part` in the next body); after the last, `next` is the following layer and `next_part` is
  absent. A layer that fits is sent as before. A client that does not send `parts` gets the old thinned layer, unchanged.
- **Speed, fan, temperature, flow and layer time (`features: ["scalars"]`).** The summary's `layers` rows are now `[z, height,
  time_s|null, retractions]` (the first two unchanged in place) and it adds `ranges` (`{speed, fan, temp, flow, width, height,
  layer_time}: [lowest, highest]` over printing runs, a key absent when no run carries it), `estimated_time_s` and `time_source`
  (`orca_scaled`: our per-layer split scaled to Orca's own total; `feedrate`: length over feedrate only, reads low; null: no
  feedrate in the file). A window carries them only when the body asks `scalars: true`: each run gains a fifth field indexing the
  layer's `styles: [[speed mm/s, fan %, temp °C, flow mm³/s]]` table (any of them null when unknown; travel has no fan, temp or
  flow). Without `scalars` the window is unchanged.
- **Inside a layer.** With `scalars: true` each run also gains a SIXTH field: the byte offset where it starts, counted from its
  layer's `layer_offsets` entry, so the printer's `file_position` picks the run printing now. A layer with retractions carries
  `retracts`: base64 uint16 x,y pairs (same frame as `points`) where each retraction happened, for markers.
- **Where the printer is.** The summary also carries `file_bytes` (the file's size) and `layer_offsets` (the byte offset where
  each layer starts). With the printer's own `file_position` and `file_size` (on `/v1/printers`), a client can tell which layer is
  printing now and how far into it, as Mainsail's viewer does. Use them only when `file_size` equals `file_bytes`: otherwise it is
  not the same file, byte for byte, and the printer's layer number is the fallback.
- **Big files: `wait: false`.** With it, the hub reads the file in the background, whole and with no time budget, up to 640 MiB (the blocking path keeps its 400 MiB limit and 90 s budget, so an app that does
  not send it is unchanged). The 640 MiB is a memory limit: a 505 MB print peaks at about 1.15 GB while it is read. Until the read finishes the reply is `202 {parsing: true, progress: 0..1, reason, fix}`; ask
  again. Then the same summary or window as above. One big file is read at a time. Measured: the user's 505 MB Borealis, 164 layers, complete, in about 100 s.
- **What is read from the G-code, and what happens without it:** see the docstring of
  `hub/printerpilot_hub/slicer/toolpaths.py` (layers from `;LAYER_CHANGE`, Z from `;Z:`, thickness from `;HEIGHT:`, feature
  from `;TYPE:`, width from `;WIDTH:`, tool from `T<n>`, wipes from `;WIPE_START/END`, bed and filament colours from the
  config block at the end). Each absent comment has a stated fallback and none is guessed.
- `404 {reason, fix}`: the job or its G-code is gone. `422 {reason, fix}`: not G-code, no layers, a layer number past the end.

## The build plate

`GET /v1/printers/{id}/bed` -> `{known, width, depth, source, reason?}`, millimetres. `source` is `printer` (Klipper's
own travel limits, `toolhead.axis_minimum/maximum`, clipped at 0), else `catalogue` (OrcaSlicer's printable area for that printer,
`bed_mm` in `catalogue.json`), else `known: false` with a `reason`. **Unknown is an answer, not a default**: the app
draws no plate when it is unknown. Catalogue figures are each taken from OrcaSlicer's bundled machine profile for that printer (`printable_area`), and
the entry's `bed_source` names the exact profile file; a model with no such profile has no figure (Voron, Snapmaker
A150, Sovol M1D, Bambu H2C, resin printers). A figure first entered from memory was wrong for three printers
(Qidi X-Max 4 325 vs 390, Elegoo Neptune 4 225 vs 230, Kobra 3 250 vs 255) and was replaced.

## Files

Browsing the Mac the hub runs on, so the phone can open a model from Desktop, Downloads, Google Drive and the
rest, like Finder. Code: `hub/printerpilot_hub/filebrowse.py`. All three routes need the Bearer token.

**Threat model.** This must not become "read any file on the Mac". It guards against ordinary mistakes and
overreach (a `..`, a symlink in Downloads pointing at `~/.ssh`, a path outside the customer's folders); it is not
built to resist someone who already controls the Mac.

**Confinement.** A path must be absolute with no `..` segment and no NUL (`400`); it is then resolved with
`realpath`, and the RESOLVED path must sit inside an allowed root (`403` if not): the customer's home folder, a
cloud-sync folder detected on this Mac, or a place added in `<config>/file_places.json` (a JSON list of absolute
folders; `/` is ignored). Relative to its root, no component may start with a dot, and inside the home root the
first component may not be `Library` (any case) (`403`). Cloud folders under `~/Library` are roots of their own,
so they pass. A symlink met while listing that leads outside is left out of the listing.

- `GET /v1/files/places` -> `200 {places: [{id, name, kind: "folder"|"cloud", path}]}`. **The PrinterPilot folder
  (`id: "printerpilot"`) is always first**, above Desktop, Downloads and the cloud drives; the route creates it if it is
  not there yet. Then Desktop, Downloads, Documents, Home, then any of these that EXIST: Google Drive (`~/Library/CloudStorage/GoogleDrive-*`,
  `~/Google Drive`, `/Volumes/GoogleDrive`), Dropbox (`~/Dropbox`, `~/Library/CloudStorage/Dropbox*`), OneDrive
  (`~/OneDrive*`, `~/Library/CloudStorage/OneDrive-*`), iCloud Drive
  (`~/Library/Mobile Documents/com~apple~CloudDocs`), then explicit places. Nothing absent is listed.
- `GET /v1/files/list?path=<absolute path>` -> `200 {path, name, parent, entries, truncated}`. `parent` is null
  at the top of a root. Entry: `name`, `path`, `is_dir`, `modified` (ISO-8601 UTC), `is_model` and, for a model,
  `kind` (`3mf`/`stl`/`gcode`); `size` (bytes) for files only. Folders first, then by name; hidden entries are not
  returned; at most 5000 entries (`truncated: true` beyond that). Errors `{reason, fix}`: `400` bad path, `403`
  not shared (or macOS has not let the hub open it: the fix says where to allow it), `404` gone, `422` no path
  or not a folder.
- `GET /v1/files/content?path=` -> the bytes of a 3MF, STL or G-code file (`422` for any other kind of file,
  so this is not a way to download an arbitrary document). Direct connection only: the relay envelope is JSON,
  so through the relay it answers `501`. To USE a chosen file the app does not need its bytes: it passes the
  `path` from a listing to `/v1/adapt/inspect`, `/v1/adapt/apply` or `/v1/queue`, which read it on the Mac.
- No thumbnail route: nothing here knows what a model looks like without opening it, and a placeholder would be
  a guess.

## The PrinterPilot folder

A real folder on the customer's Mac where everything they open, download or build lives until THEY delete it. Code:
`hub/printerpilot_hub/folder.py` (the question and the record) and `safe_files.py` (the copy that cannot lose a file). All routes
need the Bearer token, are JSON, and work over the relay.

**Where it is: `~/Documents/PrinterPilot`.** A Mac customer looks for their own work in Documents (Finder's
sidebar shows it; Fusion, Final Cut and the like keep projects there). Not the hub's data directory: that is a
hidden folder (`~/.local/share`), and a customer cannot find, back up or edit what lives there. `PRINTERPILOT_FOLDER_DIR`
redirects it. The hub creates it on first use; creating an empty folder moves nothing. Being under Documents, it needs
the same macOS Files-and-Folders permission the file browser already needs; if macOS refuses, the error says where to
allow it.

**Threat model.** Guards against ordinary mistakes: a disk that fills mid-copy, a name already taken, a file edited
while it is copied, a crash between steps, a customer who forgets what they answered. Not built to resist someone
who controls the Mac. Every path still goes through the file browser's confinement (see "Files"), so this is not a
way to reach a file the browser would refuse.

**The rules that protect the customer's work.**

- **Nothing is moved or copied unless the customer chose it.** `open` only reports. Only `choose` moves or copies,
  one file at a time. Files opened before this existed are never tidied.
- **A move is copy, verify, record, then remove the original.** The bytes go to a hidden part file in the folder, are
  read back and compared by SHA-256, and the original must not have changed while it was read. Only then is the part
  file given its name, the answer recorded, and the original removed. Any failure before the last step leaves the
  original exactly where it was, leaves nothing half-written in the folder, records nothing, and says so. If the
  original cannot be removed, the copy is taken back out and the answer is `500` saying the file is still where it was.
  Two cases are decided by whether the original still EXISTS. If it was edited after the copy was verified, it is not
  removed (`500`, "nothing was changed", the edit is kept). If it has already vanished (a cloud-sync client removed it),
  the move SUCCEEDED: the copy in the folder is now the only one and is kept, with its record.
- **Nothing is ever overwritten.** The part file is published with an operation that fails when the name is taken
  (`link`, or an exclusive create where hard links are unavailable). A taken name gets the next free one (`benchy 2.3mf`,
  `benchy 3.3mf`), `renamed` is `true`, and `notes` says "Nothing was replaced".
- **"Leave it where it is" is permanent.** The hub never deletes such a file, including through the Library.
- A moved file's old path still resolves: opening it again returns where the file went (`remembered`), not `404`.
- A shortcut (symlink) cannot be moved (`422`): that would take the file it points at and leave the shortcut broken.
  Copy and leave work.

A part file a crash left behind (`.pp-incoming-*.part`, over an hour old) is deleted the next time the folder is used.

State (the remembered answers and the recents) lives in `<data>/folder_state.json`, not in the customer's folder. A
damaged state file is `500` and is never read as empty (that would forget which files were moved).

- `GET /v1/folder` -> `200 {path, name, exists}`: the folder, created if needed. `500 {reason, fix}` when it cannot be
  created (macOS permission, full disk).
- `POST /v1/folder/open` with `{"path": "<absolute path>"}` -> `200 {decision, path, name, notes, ...}`. NEVER moves
  or copies. `decision` is one of:
  - `"in_folder"`: already in the PrinterPilot folder. Work on `path`.
  - `"in_library"`: a file the hub already holds. Work on `path`.
  - `"remembered"`: the customer answered for this file before. `choice` is that answer and `path` is where to
    work on it (the copy, the moved file, or the original for "leave").
  - `"ask"`: show `options` and send the answer to `choose`. `options` is always three, in this order, each
    `{choice: "move"|"copy"|"leave", title, consequence, result_name}`. **`consequence` is written by the hub and says
    what the answer will do, so it is on screen before the choice.** It names the folder the file is in, says that a
    move out of a cloud drive also removes it from every device syncing it, and forecasts a name clash ("A file called
    benchy.3mf is already in the folder, so this one will be saved as benchy 2.3mf"). `result_name` is the name the
    file will have. When the customer answered before but that file is gone (they deleted their copy), the answer is
    `ask` again with a `note` saying why.
  Opening also records the file in Recent files. `404` the file is not there (and no remembered answer says where it
  went), `403`/`400`/`422` as for "Files". A file whose answer was recorded is looked up BEFORE its existence is
  checked.
- `POST /v1/folder/choose` with `{"path": ..., "choice": "move"|"copy"|"leave"}` -> `200`
  `{decision: "chosen", choice, path, name, renamed, library, notes}`. `path` is where every future edit happens.
  `library` is the Library item the file now has (`location: "folder"` for move and copy, `"in_place"` for leave) or
  `null` if the Library list could not be updated (then `notes` says so; the file is in place regardless).
  Errors, all with `{reason, fix}`: `422` bad choice, a shortcut being moved, or a file already inside the folder;
  `409` this file already has an answer (reset it first); `500` the copy failed, did not match, or the original changed
  while it was copied (the reason says "nothing was moved" and the original is untouched); `403`/`404` as for "Files".
- `POST /v1/folder/forget` with `{"path": ...}` (the original path or where the file lives now) -> `200
  {forgotten: true, origin, path, note}`. Forgets the answer. **Moves and deletes nothing.** The next `open` asks again.
  `404` when there is no remembered answer. This is how the customer changes their mind.
- `GET /v1/folder/choices` -> `200 {choices: [{origin, path, name, choice, chosen_at, exists}]}`, newest first.
- `GET /v1/folder/recents` -> `200 {items: [{path, name, opened_at, in_folder, detail}]}`: **the last 20 files worked
  on that still exist, newest first.** A file counts when it is opened (`open`), chosen, opened from the Library, or
  added to the Library (a download or share). A file that is gone is skipped BEFORE counting, so the list is the last 20
  that exist, not the last 20 events. Each file appears once. CAD designs are not in this record: it holds files.

### The folder itself, and saving into it

**`recents` is NOT the folder, and treating it as one was a bug.** A folder can hold many models in `~/Documents/PrinterPilot`
and the app showed him ONE, because the screen read `recents` — a record of files opened *through PrinterPilot* — and his
`folder_state.json` held a single entry. Files copied in with Finder were never "opened", so they were never recorded, so no
amount of sorting could show them. So:

- `GET /v1/folder/files` -> `200 {path, name, folders, truncated, items: [PilotFile]}` where `PilotFile` is
  `{path, name, kind, kind_word, size, size_text, modified, last_opened, last_printed, has_thumbnail, verdict}`. **A LISTING
  OF THE FOLDER**, so it cannot under-report what the folder holds. Model files only; sub-folders are not listed but
  ARE counted in `folders`, so a customer whose models are one level down is told they are there. Ordering and
  searching are the phone's (`PilotFolderLogic`).
  - **`verdict`: which file is the good one.** `null`, or `{headline, tone: good|warn|bad|info, best, facts: [{kind, text, tone,
    fix?}]}` in plain English, most important fact first. Built ONLY from recorded facts (`file_verdict.py`): the printer the file
    was sliced for and whether he owns one (`wrong_printer`, a bad note with a `fix`), how the last print went from the ledger
    (`printed`: success, failed at layer N, cancelled, or "the app did not see how it ended" for an `offline`/unknown end, which
    is never read as a pass or a fail), a newer version (`vN` in two names AND the higher number the later change; a tie or a
    disagreement gets no claim) or a newer slice (same printer, same typed name, same height, about the same weight, later slicer
    banner), filament only when it will not fit, and the slicer's own grams and time. `null` is "nothing worth saying", never
    "fine". `best` is true for at most the newest of a family and is withheld from a file with a bad note. Nothing is hidden or
    reordered by it; the list is the same list. A failure working it out leaves every `verdict` `null` and the list intact.
  - **Every kind `LIBRARY_ACCEPTED` names**, which is wider than the five `is_model` marks: `.3mf`, `.stl`, `.gcode`, `.gco`,
    `.gc`, **plus `.step`, `.stp` and `.obj`**. Corrected after a review: the Library accepts STEP/STP/OBJ and `_place` puts them
    in THIS folder, so a STEP download from Printables sat in the folder and the listing did not count it — the "one file of
    twenty-four" bug in miniature, and since the Make screen's Library listing collapsed into this one, a model missing from the
    only list of his models. The file BROWSER's narrower `is_model` is deliberately unchanged: it feeds the adapt flow, whose
    `INSPECTABLE` is narrower still, and widening it there would offer to adapt a file the engine refuses. `kind` for the three is
    derived from the suffix, since `list_dir` does not supply one.
  - `modified` is the file's mtime. Present for every file, which is what makes the list useful on day one.
  - `last_opened` is the hub's own record of opening the file (the same record `recents` reads), or `null`. **It is NOT the
    filesystem's access time.** Measured on the user's folder: all 24 files had an access time inside the same three seconds —
    when a bulk copy *read* them — and macOS's own `kMDItemLastUsedDate` was null for every one. Anything that reads a file
    rewrites its access time, this hub included when it makes a thumbnail, so it measures our activity and not the customer's.
  - `last_printed` is from the PRINT LEDGER, matched **by file name**, because `attempts.model_ref` and `gcode_sha256` are NULL on
    every attempt on this host (109 of 109, measured) and `attempt_print.printer_file` is the only record of what was printed.
    `last_printed.py` matches the model's name inside the printer's file name (`Owl_Beacon.3mf` ←
    `10x_Owl_Beacon_U1_5h48m.gcode`), with a minimum length, a longest-wins rule, and a refusal on a tie. It is `null` whenever no
    print can be attributed honestly — a generic slicer plate name (`0.15mm layer, 1 walls, 19% infill.3mf`) is attributed to
    nothing. When the adapt and slice paths start writing `model_ref`, this heuristic should become a fallback for old attempts.
  - `has_thumbnail` is a question about the FORMAT, not the contents, so a listing need not open 24 archives. An
    unsliced 3MF still says `true` and its one request 404s.
- `POST /v1/folder/save` with `{"source": ..., "target": ...}` -> `200 {saved, path, name, renamed: false, notes}`.
  Makes `target` hold the bytes of `source`. `target` MUST already be in the PrinterPilot folder (`422` otherwise,
  pointing at Save as). **This is the only route that replaces a customer's model file.** The bytes go to a hidden
  part file in the folder and are verified by SHA-256 there (`safe_files.stage_copy`), then the target is changed by
  **one atomic rename** (`safe_files.commit_over`): a reader sees every old byte or every new byte, never a mix, and
  an interruption at any point leaves the original exactly as it was. `500 {reason, fix}` on any failure, and the
  reason says the file was not changed.
- `POST /v1/folder/save-as` with `{"source": ..., "name": ...}` -> `200 {saved, path, name, renamed, notes}`.
  **Can never replace anything**: it publishes through `safe_files.publish`, so a taken name gets the next free one,
  `renamed` is `true`, and `notes` says "Nothing was replaced". The name must be a NAME — a separator, a `..`, a
  leading dot or an over-long name is `422`, because `publish` joins it onto the folder. A missing or wrong
  extension is corrected to the source's, so the saved file still opens.
- `POST /v1/folder/rename` with `{"path": ..., "name": ...}` -> `200 {path, name, renamed, notes}`. Renames one file in the
  PrinterPilot folder, **on disk**. Added, when the Make screen's Library listing collapsed into the folder listing:
  long-press-rename was a feature of that listing and of nothing else. It is NOT `PATCH /v1/library/models/{id}`, which changes a
  DISPLAY name and deliberately leaves the file alone because the file's name is part of the `path` an adapt flow was already
  handed; a file in a folder has no separate display name.
  - **Never replaces anything.** A name already taken is `409 {reason, fix}` and nothing moves — checked by
    LOOKING FIRST, because `os.rename` on POSIX silently destroys what is at the destination. That closes the
    accident (two files, one name typed by hand), which is this module's stated threat model, and not a race.
  - **The KIND of file never changes.** `name` may be typed with or without the file's ending; without, the
    original is kept. A DIFFERENT model ending is `422`, because the slicer, the viewer and the adapt flow all
    go by the suffix and a renamed file would lie about its own format.
  - A `name` is a NAME: a separator, a `..`, a leading dot or an over-long name is `422`.
  - Afterwards the hub **follows the file**: the recent-opens record, any remembered move/copy/leave answer and
    the Library entry are all re-pointed. A failure there is a `notes` line and never undoes the rename.
- `POST /v1/folder/delete` with `{"path": ...}` -> `200 {deleted, name, path, trashed, where, note, notes}`.
  **Moves one file in the PrinterPilot folder to the Mac's Trash. It is never unlinked.** A swipe on a row is one
  gesture and a mis-swipe is the ordinary accident; these are files the customer dragged in from Finder and may
  have no other copy of, so the undo is the one every Mac customer already has. `note` says where the file is, in
  words, because "deleted" and "in your Trash" are different promises and only one of them is true.
  - `trashed: false` means the Trash could not be used (another volume, or not writable) and the file was moved
    to the hub's own holding directory instead — still a move, and `where` names it. A delete that could do
    neither is `500` and says the file was NOT deleted.
  - A file of the same name already in the Trash is never replaced: the move picks the next free name.
  - A POST rather than a `DELETE` with the path in the URL: these paths are long, absolute, and contain spaces and `+` (really has
    `Robin+Coloured+17cm.3mf`), which is the shape of every query-encoding bug this app has had.
  - Both routes are confined to the PrinterPilot folder (`FileBrowser.model_file`, plus the folder check): a
    path anywhere else is `422`. `DELETE /v1/library/models/{id}` is still the call for a Library entry, and it
    still never deletes a file in this folder.
- **A design the customer builds lands in this folder too** (no route of its own). — new models included. A CAD design's geometry
  lives in `<data>/cad/designs/<id>/`, under `~/.local/share`, which is hidden, so the one model the customer made themselves was
  the one model missing from the folder they look in. After every successful revision commit, `CadService` mirrors that revision's
  3MF into the folder (`folder.place_design`).
  - **One file per design, not one per revision.** The folder is a list of work and a design with eleven
    versions is one piece of work; every version is still in the CAD store, which is the record. The first build
    publishes (never replacing anything already there) and the hub remembers WHICH FILE it got — path plus
    device and inode, not the name alone, so a file the customer later put at that name by hand is not replaced.
    Later builds change that one file by atomic rename. **Deleting that file through the app forgets the record**
    (`folder._retarget`), so the next revision publishes a fresh file rather than recreating a path the customer
    got rid of — the design's newest build is in the folder again, under a free name. Deleting it in Finder
    leaves the record, which then fails to match (the inode is gone) and does the same thing.
  - **A folder that cannot be written costs the mirror, never the design.** The revision is committed first and
    is immutable by the time the mirror runs; a failure is logged and dropped, and the next build tries again.
  - Meshy already behaved this way (`library.LibraryStore._place`), and so does every model added through
    `POST /v1/library/models`: the folder is the destination and the hub's own hidden copy is only the fallback
    for when that folder cannot be used, which the entry then says in its `detail`.
- `GET /v1/files/thumbnail?path=<abs>&size=small|large&plate=<n>` with `plate`: ONE slicer plate's own picture
  (`Metadata/plate_<n>(_small).png`), or `404` when the file has none for that plate (never another plate's).
- `GET /v1/files/thumbnail?path=<abs>&size=small|large` -> `200` image bytes, or `404 {reason, fix}` when the file carries no picture. **The icon for a
  model file**, from the render a slicer embedded in it: a 3MF's `Metadata/plate_1(_small).png` (or Orca's `Auxiliaries/.thumbnails/`; for a file of TWO
  OR MORE plates the `Auxiliaries/.thumbnails/` project picture comes FIRST, because plate 1 of a project is whatever the designer put first), or a
  base64 block in sliced G-code's header. **For a G-code with no picture of its own** (changed) the answer is, in order: the picture from the 3MF it was
  sliced from, when exactly one 3MF in the same folder has the customer's name for it (`X-Preview-Source: project`); a drawing of its toolpaths shaded by
  height (`drawn`); else `202 {reason, fix, preview:"rendering"}` while the hub draws one in a background process (the file is never read inside the
  request), or `404` with the reason when it cannot (`preview` is `failed`). The picture is cached against path+size+mtime. **A plate of copies** (every
  build item of a 3MF places the same object, `preview3mf.copies_of_one`; added): `size=large` answers ONE copy drawn close up, small parts kept, with
  the slicer's plate picture inset in the corner (`model_preview.render_closeup`, `X-Preview-Source: drawn`, transparent like the slicer's own); `202`
  while it is drawn; the slicer's picture if it cannot be. `size=small` (a list row) is still the slicer's picture. Why: the slicer draws all copies from
  above at 512 px, where a 2.4 mm hanging loop is a few pixels. Confined by `FileBrowser.model_file` exactly as `/v1/files/content` is, so it serves any
  model file the browser can reach and not only one in the folder — files appear on several screens and they all draw the same icon. `404` is an ORDINARY
  answer: every STL carries no picture, and 2 of the user's 24 models carry none either (unsliced project files). `small` is for a list row and matters:
  211 KB against 1,110 KB across his folder, fetched over the relay. Code: `thumbnails.py`, `gcode_preview.py`.
- `GET /v1/files/gcode?path=<abs>` -> `200` **opens a G-code file**: `{name, size_bytes, sliced_for, sliced_for_sentence,
  nozzle_mm, filament_types, grams, time_s, layers, height_mm, sliced_at, preview:{state, source, source_name?, url,
  sentence}, printers:[{printer_id, printer_name, fit: match|mismatch|unknown, sentence, consequence, fix}]}`. `printers`
  is EVERY paired printer, best fit first. `mismatch` is the wrong-printer flag, worded by
  `preflight.check_prepared_for` and never a stop: the file's own header against the printer's brand and model, no
  printer needs to be online and nothing is sent. `unknown` means the file does not say, which is not a problem.
  Asking starts a drawing if one is needed. Code: `gcode_open.py`.
- `GET /v1/files/gcode/check?path=<abs>&printer=<id>` -> `200` a `preflight.Report` (`{blocked, headline, stop, look,
  skipped}`): the whole pre-flight for this file against ONE printer, asked when the printer is picked and before
  anything is queued. Read-only (it asks the printer about itself); reads the whole file, so it is slow on a big one.
  The shape check (`plan_check.py`, its own process, the plan card's saved answer when there is one) is waited for at most
  6 s; after that, or if it could not run or stopped part way, it is in `skipped`, never fine and never a stop. It then goes on
  by itself, so asking again later has the answer. `POST /v1/queue/{id}/start` works the same way, and its transfer is listed
  as `checking` from the start of the pre-flight check, so a second start in that time is `409`.
- `POST /v1/queue` with a raw `path` no longer REQUIRES `prepared_for`: when omitted the file's own header is matched
  against the paired printers and one match is used. When it is given and the file says something else, the entry is
  still queued and carries `note`, a sentence naming both printers.

## What a print is called (`print_name.py`)

A Bambu A1 reports a MakerWorld job by its slicer PROFILE name, so rows were titled "0.15mm layer, 1 walls, 19% infill". Every print row
(`GET /v1/printers/{id}/prints`), the printer's live `job`, and each row of `GET /v1/prints/asks` now carries two fields:

- `display_name` -> what to show as the title. The file name without its extension when the customer chose it (it is NEVER replaced).
  When the file name is only slicer settings (`looks_like_settings`: starts `<n>mm layer`, or has `<n> walls ... <n>% infill`),
  the model's real title, or `"Unnamed model"` when the hub has none.
- `display_detail` -> `null` for a chosen name; for a settings-only name, the settings words (a leading `<n>_` removed), for a subtitle.

The real title is read from the `Title` in the job's 3MF (`3D/3dmodel.model`), downloaded read-only from the printer, once per
recording and only for a settings-only file name, and kept per recording (so eleven prints sharing one file name keep eleven titles).
A continuation segment of the same print reuses it. `/asks` rows can only use the file name, so a settings-only one reads "Unnamed model" there.

## Every print keeps its files (`print_files.py`)

Whoever started a print (the app, a script such as `u1_prep.py`, the printer's own screen), the hub keeps the G-code
that printed (a Bambu: its job 3MF) in the Library's hidden store, and links the model it was made from. The copy is
read-only: a Moonraker file GET, or a Bambu's job over FTPS once it is not printing. One download at a time, with a
20 GB free-disk floor. Kept G-codes are `origin: "printer"` Library entries, left out of `GET /v1/library` unless
`?include=printed`.

The `files` object (on every row of `GET /v1/printers/{id}/prints`, as `kept` on rows of `GET /v1/printers/{id}/files`):

    {"gcode": {"state": "kept|queued|fetching|waiting|failed|gone|unsupported|too_big|no_room", "name", "sentence",
               "library_id"?, "path"?, "size"?, "done"?, "total"?, "title"?, "settings_count"?, "has_picture"?},
     "source": {"library_id", "path", "name", "file", "how": "import|embedded|name|objects", "sentence"} | null,
     "source_sentence": "why no model is known" | null}

`queued`, `fetching` and `waiting` mean the hub is still getting it: a client shows that, never "not available".

`GET /v1/print-files?printer=<id>&file=<name>[&started_at=<iso>]` -- that object for one print; asking queues a copy
when the hub has none and the printer can supply one. 404 for an unknown printer. With no `file`: `{"items": [...],
"backfilled": bool}`, every record with its progress (optionally only `printer=<id>`'s).

`GET /v1/print-files/plate?printer=<id>&file=<name>[&started_at=<iso>]` -- where each COPY of a multi-object print sits on
the plate, so the app can show every copy (a 16-dragon job is sixteen wyverns, not one). Same auth as its siblings and the
same route over the relay. Always 200 for a known print; 404 only for an unknown printer or print. Reads only the first few
MB of the kept G-code; sends the printer nothing. The answer is remembered per file version, so a repeat ask is instant.

    {"available": true, "scale": 0.66667, "height": 21.86,
     "source": {"path": "...", "name": "..."},
     "instances": [{"name": "d60_01.stl_id_0_copy_0", "x": 74.9, "y": 82.4, "rotation_deg": 0, "scale": 0.66667,
                    "skipped": false, "polygon": [[x, y], ...]}, ...]}
    {"available": false, "why": "a plain sentence"}

- `x`, `y`: the CENTRE OF THE COPY'S FOOTPRINT (the centre of its outline's bounding box) in plate millimetres, in the
  printer's own coordinates: origin at the bed's FRONT-LEFT corner, x to the right, y toward the BACK.
- To draw a copy: take the mesh `POST /v1/preview/model` returns for `source.path` (unchanged), move it so the centre of its
  XY bounding box (`bounds`) is the origin and its lowest point is at z = 0, scale it by `scale`, turn it `rotation_deg`
  (0, 90, 180 or 270) anticlockwise about Z seen from above, then move it to (`x`, `y`).
- **`scale` is relative to the mesh the viewer draws, not to the file on disk.** A 3MF can carry its own build scale (the
  Borealis project places its dragon at 0.9), and the preview applies it; `source.scale` in the `files` object (0.6, "the
  original at 60%") is relative to the RAW model. For that job `scale` here is 0.6667 (= 0.6 / 0.9). Never multiply the
  two. `height` is the printed height in mm (the G-code's `max_z_height`).
- `polygon`: that copy's outline (the printer's own, thinned to 64 points), for drawing and for hit-testing.
- `skipped`: true for a copy the printer says it has skipped in THIS print (`job.objects.skipped_names`); only ever true
  for the printer's current job, otherwise false. It changes during a print: ask again, or on a skip, to see it.
  The hub's 2D picture of the plate does NOT mark skipped copies (a tile's picture never changes while a print runs): draw
  the mark yourself from `skipped` and `polygon`.
- `available: false` (with `why`) when the print has fewer than 2 objects, no model is linked, the G-code is not kept or not
  readable yet, the model already holds every copy ("The model already holds every copy in place.": then draw the 3MF as it
  is), or the model's size does not agree with the printed copies to within 12% (the hub never guesses).

The print's picture follows the same rule: for such a print `GET /v1/prints/{id}/picture`,
`GET /v1/printers/{id}/job/picture` and the printer-file thumbnail show every copy in place (`X-Picture-Source: drawn`;
202 "being drawn" while the hub's separate drawing process makes it). A picture the slicer embedded in the G-code still
wins; a one-object print is unchanged. Separately, a slicer plate picture that is mostly empty plate (a multi-part
single-plate project) is cropped to what is drawn, on every route that serves an embedded picture.

`GET /v1/print-elsewhere?printer=<id>&file=<name>[&started_at=<iso>]` -- "Print on a different printer" for one past print
(`print_elsewhere.py`). READ-ONLY: nothing is sliced, written or sent. `{"printed_on": {"id", "name"}, "model": {"path", "name"} |
null, "no_model": str | null, "colours_needed": int | null, "any": bool, "printers": [{"id", "name", "state", "online", "can",
"when": "now" | "queue" | null, "why": str | null, "note": str | null, "colours": [{"tool", "hex", "name", "material"}],
"colours_text"}]}`. `model` is the hub's own link for the print, else the ONE Library model whose name is the print's (its words,
then only printer words, a layer height or a print time); null with `no_model` in words when there is none, and then no row `can`.
Every printer except the one it printed on, those that can take it now first, then those whose queue it would wait in, then those
that cannot, each with `why`. `colours` is what each printer REPORTS loaded. 404 for an unknown printer, 422 without `file`.
Choosing a row opens the model page on that printer, which re-slices the model and checks colours and the 50 C bed floor before
anything prints.

`POST /v1/print-files/backfill` -- 202 `{"queued", "listed", "complete"}`: queue every file each printer holds and every
recorded print. Downloads happen in the background. Runs once by itself at hub start, done only when every printer
answered.

`POST /v1/print-files/find-original` -- `{printer, file, online?}` -> `{"query", "local": [{"path", "name", "where", "size",
"modified", "library_id", "score", "scale", "why"}], "online": [{"site", "title", "url", "thumb_url", "designer"}],
"online_note", "shape_note", "printed_size_mm", "searched"}`. Candidates for the CUSTOMER to choose; nothing is linked.
Local places: the Library, the PrinterPilot folder, Downloads, Desktop, a mounted backup's Downloads/Desktop. A model is
proposed when its name shares a word with the print's, or when its size times one scale is exactly the size of the
printed objects (`scale`, from the G-code's object footprint and height). Online: MakerWorld and Printables searched by
`query`, paced and one search at a time; a site that could not be searched is said in `online_note`.

`GET /v1/print-files/online-picture/{id}` -- the cover picture of an online candidate (each online row of find-original
carries it as `picture_url`). The hub fetches it from the site once and keeps it (64 MB cap); only an id the hub itself
handed out is fetched. 404 in words when the site sends none.

Local candidates' pictures come from `GET /v1/files/thumbnail?path=`, which also accepts a model inside one of the places
"Find the original" searched (a backup volume's Downloads, say), not only the folders the file browser shares.

`POST /v1/print-files/link` -- `{printer, file, path | library_id, scale?}` -> the print's `files` object. The customer's
pick, linked for good (`how: "picked"`, `source.scale`); automatic linking never replaces it. `path` must be a file the
customer may open (the file browser's gate) or a Library file. 422 in words when there is nothing to link.

`GET /v1/files/gcode/settings?path=` -- `{settings, count}`: the slicer settings a G-code carries, read from the file.
Read-only. 404 in words when it carries none.

Handed over at upload time: a JSON note in `<data>/print_files_inbox/` (`hub/scripts/keep_print_files.py` writes it)
links a G-code and its 3MF exactly. A note that cannot be used moves to `failed/` with a `.why.txt`.

## A picture of every print (`print_picture.py`)

Every print and every file is shown with a picture of that thing. One resolver answers for every screen, so the phone and the Mac cannot disagree. **The rule:** a picture of the MODEL, always: the render inside the file,
or one the hub draws. The camera is a separate button on a printing job, and the photo of how a print came out lives in its details. A generic icon only when there is no render at all, with a sentence. A tile never
changes picture between refreshes. All four routes take `?size=small|large` (default `small`), need the bearer token, and answer `200` image bytes (or `202` while the printer's own copy is being fetched; ask again) with
`X-Picture-Source: embedded|project|drawn|printer` (carried as `picture_source` in the relay envelope), or `404 {reason, fix, source: "none"}` whose `reason` is a sentence for the customer. A camera frame is NEVER a
print's picture, at either size: the live-camera routes are the camera feature, not a row picture. A finished print's answer is kept on disk (capped at 48 MiB, oldest first); a running print's is not.

- `GET /v1/prints/{print_id}/picture` -> the picture of what that print made. `print_id` is a print's `print_id`, or any of its recording `job_id`s. Every print row carries it as `picture_url`. Order, running or ended: the thumbnail inside the file found by name (PrinterPilot folder, Library; two files of one name means none), the 3MF a G-code came from, the render in the printer's own copy (Moonraker's G-code thumbnail; for a Bambu the plate picture read from the front of the job's 3MF), a drawing the hub already made, a drawing the hub makes from the printer's copy of a running print's G-code when that copy has no thumbnail (`202` while it is drawn), else the `404` sentence (no picture of the model: its file is no longer on the printer or the hub; `X-Picture-Why` carries it). There is no camera step. Queue items, candidates and files use the render sources only. Pictures kept under an older rule (`rule` below 3, which could be a camera frame) are ignored and replaced.
- `GET /v1/prints/{print_id}/timelapse[?retry=1]` -> `{print_id, state, source, video_url, bytes, seconds, frames, message, note, how_to_enable}`, `state` one of `ready` / `building` / `none` / `failed` / `unknown`. Answers AT ONCE and starts the work (read-only towards every printer: a printer is only listed and read). Order: the printer's OWN video when it made one for this print (SV08 Max: Moonraker's `timelapse` root, matched by G-code name and render time; Bambu A1/H3C: `/timelapse` over FTPS, `video_YYYY-MM-DD_HH-MM-SS.avi` named by the print's start, converted to mp4 with ffmpeg where the Mac has it; Snapmaker U1: no such folder), else a video the hub makes from its own recorded camera pictures (at most 1,200 evenly spaced, HEVC mp4, 24 fps; works for every printer with a camera). `none` carries `message` (plain words: why) and `how_to_enable` (how the customer turns that printer's timelapse on; the hub never changes the setting). A print still running is `none` ("made when it finishes"). Cached on the Mac (3 GB cap, oldest first). Measured: SV08 Max plugin installed but `enabled: false` (newest video March), U1 none, A1 11 old AVIs (newest), H3C folder empty; a 2,983-picture SV08 print became a 50 s, 6.9 MB video in 7.8 s. `404` for an unknown print.
- `GET /v1/prints/{print_id}/timelapse/video` -> the mp4, with `Range`. **Direct connection only** (`not_tunnelled`: the relay carries JSON, so away from home the app says so in words). `404` until `state` is `ready`.
- `GET /v1/prints/{print_id}/timelapse/part?offset=&length=` -> `{offset, total, data_b64}`: the RELAY door for the same video, one piece (at most 384 KB) of the relay-sized copy as JSON, because the relay carries JSON only in frames under 1 MiB. The phone asks piece by piece until it has `total` bytes. Tunnelled on purpose, unlike `/video`. Read-only. `400` when `offset`/`length` are not whole numbers; `404` ("There is no timelapse to send from outside your home network for this print.") until the timelapse is ready.
- `GET /v1/prints/{print_id}/facts` -> `{available, why?, source, filaments: [{slot, grams, colour, type}], total_grams, layer_height_mm, first_layer_height_mm, layers, nozzle_c, nozzle_first_layer_c, bed_c, bed_first_layer_c, bed_plate}`: what the print was made with, READ from the G-code the hub kept (the slicer's own settings, not what the printer measured). Unused filaments are left out; a field the file does not state is absent, never defaulted; `available: false` carries a sentence when the file was not kept or states nothing.
- `GET /v1/printers/{id}/job/picture` -> the same for whatever that printer is printing now, or its newest recorded print when one has just stopped. `404` when the hub has recorded none.
- `GET /v1/queue/{id}/picture` -> the picture inside a queued file. `404` with a sentence when it has none.
- `GET /v1/queue/candidates/{adapt_job}/picture` -> the picture inside a prepared file that is waiting to be queued.

## Queue

A queue is a list of what to print NEXT. **It never starts a print by itself.** A printer cannot know its
bed is clear, so a job started the moment a printer went idle would put a first layer on the last part.
When a printer is free and a job is next, the list says so (`ready`) and the customer starts it with one tap.

```
QueueEntry { id, name, size_bytes,
             target_printer: id|null,                 // null = any printer that can print it
             prepared_for: {printer_id, name, brand, model}|null,
             adapt_job: id|null, added_at,
             problem: {reason, fix, at}|null,         // why the last Start did not happen; cleared by a good Start
             transfer: Transfer|null,
             loaded: Loaded|null,                     // where its file is on its printer (ready means loaded, below)
             printing_now: printer id|null,           // a printer is printing / paused on this job's file right now
             start_on_printer: str|null,              // a free printer PrinterPilot cannot start: what to tap on it
             start_on_printer_steps: str|null,        // the same, just the steps ("On the printer's screen: open Files...")
             start_from_app: str|null }               // how to let PrinterPilot start it instead, when that is why
Transfer   { entry_id, printer_id, printer_name, file_name,
             state: "checking"|"uploading"|"starting"|"started"|"refused"|"failed",
             sent_bytes, total_bytes, free_bytes|null, reason, fix, preflight|null,
             sent_before: bool }                      // true: started from the copy already on the printer, nothing sent
Loaded     { state: "sending"|"on_printer"|"failed", printer_id, printer_name, path|null, size_bytes|null, at,
             sentence,                                // "On the Bambu H3C, ready to print." / "Sending to the Bambu H3C… 40%"
             sent_bytes?, total_bytes? }              // while sending
Preflight  { blocked, headline, stop: [Finding], look: [Finding], skipped: [Finding] }
Finding    { check, severity: "stop"|"look"|"skipped", sentence, fix, measurement }
Ready      { printer_id, printer_name, entry_id, entry_name, message }   // "SV08 Max is free. Start Owl Nightlight?"
```

- `GET /v1/queue` -> `{entries: [QueueEntry] (in print order), ready: [Ready]}`. `ready` has one item per free
  printer (online, able to start prints from the hub, and idle / complete / cancelled; never printing, paused or error) that has a job it can print.
  "Any printer" means the same brand and model the file was prepared for: G-code is written for one machine.
- `POST /v1/queue` `{adapt_job}` or `{path, prepared_for}`, plus optional `{printer, name}` -> `201 QueueEntry`.
  The hub keeps its OWN COPY of the file so the entry survives a restart. `path` must be `.gcode/.gco/.gc`.
  `printer` omitted = any printer that can print it.
- `GET /v1/queue/candidates` -> prepared files that are ready and not yet queued:
  `[{adapt_job, name, printer_id, printer_name, size_bytes}]`. This is what the app's Add button offers.
- `PUT /v1/queue/order` `{order: [id...]}` -> the new list. `order` must be EVERY id once; anything else is `409`
  and nothing changes (a stale phone cannot delete jobs by leaving them out).
- `DELETE /v1/queue/{id}` -> `{removed, printer_copy?: {printer_id, path, sentence}}`. `409` while that job is being
  sent. Deletes the hub's copy only: a copy already put on the printer is his file on his printer and is LEFT THERE,
  and `printer_copy.sentence` says so.
- `POST /v1/queue/{id}/start` `{printer?, send_anyway?}` -> `202 Transfer`. Checks, uploads, then starts through
  the normal command path (`expect_state` and all). Poll `GET /v1/queue/{id}/transfer`; on `started` the job leaves
  the queue. Refused up front with `{reason, fix}`: `404` no such job/printer, `409` the printer is not free (or a
  send is already running), `422` wrong machine / the hub cannot start prints on that printer,
  `502` printer unreachable, `503` kill switch, **`507` the file does not fit**,
  **`412` the pre-flight check found something that will stop the print** (below).
- `GET /v1/queue/{id}/tools` `?printer=<id>` -> BEFORE starting a queued job on a multi-tool Bambu: the colours the file was
  sliced with and the trays loaded now, in the `files/tools` shape (HUB-API-EXTENSIONS §6 and §8): `{file, needs_mapping, heads,
  tools, missing_colours, missing_sentence, bed_c, time_s, grams, ...}`. A printer that has no trays to map answers `{file,
  needs_mapping: false, heads: [], tools: [], ...}` with the same `bed_c`, `time_s`, `grams` (the start sheet's numbers in one
  call, read from the file; null when it does not say). On a multi-tool Bambu EVERY used colour carries a suggestion whenever any
  loaded tray can take it (same material, a tray the start can name, and the tool rule below): the tray chosen when it was sliced
  while that tray is still that colour (`suggestion_basis: "chosen_when_sliced"`), else the nearest colour, paired one-to-one so
  two colours never share a reel while there are reels enough (`"colour_match"`); a colour shares its nearest tray only when it
  has none left (`shares_tray: true`). Per tool: `needs_colour_name` ("light blue"), `grams` (that filament's weight),
  `suggestion_match: {band, phrase}|null` (colour_match bands), `missing: bool` (the suggested tray is not that colour, or nothing
  loaded can take it). Top level: `missing_colours: [name]` and `missing_sentence`, e.g. "Green and red are not loaded. Load them,
  or pick a tray for each." (null when nothing is missing). Each head carries `colour_name` and `colour_confirmed`. THE TOOL RULE:
  Bambu Studio's source said a colour sliced for tool N must come from AMS 3H slot N; the real H3C took filaments from other slots
  (its report's `print.mapping` [8196, 8197, 8195, 8194] for a file sliced for tools 3, 2, 1, 0), so it is OFF. It is ONE switch,
  `bambu_mapping.TRAY_IS_TOOL`, read by both this answer (`tool_ok`) and the start's check. A suggestion is never a choice: a
  start still needs `mapping_confirmed`. **COLOURS ARE ONLY EVIDENCE FOR TAGGED REELS** (raw report of the live H3C: 7 of 8 reels
  were untagged generic spools, and slot 4 said pink while printing light blue). A tray's `colour_confirmed` is true only when the
  printer read the reel's RFID tag (non-zero `tag_uid` or `tray_uuid`). Top level `colours_confirmed` is true only when every
  loaded tray is. A colour is never suggested from an unconfirmed tray (`suggested_head` null unless the slicer chose that tray),
  a row against one is `uncertain: true` with `suggestion_match` null and `missing` false, and when any tray the file could use is
  unconfirmed `missing_sentence` is "PrinterPilot isn't sure what's loaded in slots 1, 2 and 4, so check the printer before you
  start." An unconfirmed colour never refuses a start (the material still does). Read-only. Refusals: `404` the job is not in the
  queue any more, or no printer was named and the job has none.
- `POST /v1/queue/{id}/load` -> `202 QueueEntry`: put this job's file on its printer now, in the background (below).
  Refusals: `404` the job is not in the queue, `422` with `{reason, fix}` when it cannot be put on a printer yet (not a
  prepared file, its queue prints on several printers, the hub cannot send files to that printer). Nothing is started.
- `GET /v1/printers/{id}/trays` -> `{printer, trays: [{slot, ams_id, slot_id, label, ams_kind, mapping_id, tool, type, name,
  colour_hex, filament_id, remaining_pct, colour_confirmed}],
  source: "printer_report", verified_on_device: false}`: the reels loaded on a multi-tool Bambu (the H3C), read from
  the printer's own last report; nothing is sent (HUB-API-EXTENSIONS §8). Refusals: `422` the printer does not
  report trays; `404` / `502` as for any printer route.

**READY MEANS LOADED.** A prepared G-code (`.gcode`, or a sliced Bambu `.gcode.3mf`) added to, or moved into, a queue linked to
exactly ONE printer is put on that printer's own storage in the background, not at Start, when that printer's driver can both send
and list files (Moonraker, Bambu over FTPS). On hub start the same is done for every such job not yet there, one file at a time,
after a short delay. The rules are the queue's own: the bed floor first (a file under 50°C is never sent; its words go on
`problem`), the pre-flight check (a stop holds the send, and `loaded` says so), the free-space rule, and **nothing on the printer
is overwritten or deleted**. A file already on the printer with the same name (or that name with ` (2)`) AND the same size is
ADOPTED, not sent again; the same name at a different size is sent under the usual non-clobbering name. Sending while the printer
prints is allowed; one background send per printer at a time, and none while a Start is sending to it. The kill switch stops
background sends. `loaded` records the outcome on the job; every send, adoption and failure is in the audit log (`queue_upload`,
`preload_*`). A Start of a job that is `on_printer` on that printer checks the copy is still there at the same size and starts it,
SKIPPING ONLY THE UPLOAD: the kill switch, busy, compatibility, tray mapping, bed floor on the hub's copy and pre-flight all still
run. A copy that has gone is sent again as before. A Start pressed while the background send is still going waits for it. A failed
background send carries `retry_after` (epoch seconds) on its `loaded` and is sent again by the first queue read after that time.

A `start` on a Bambu first reads the file back from the printer and refuses (422 `bad_request`, "Nothing was started")
when a plate does not set the bed to 50 C or more, or the file cannot be read. The request stays open while it reads, which
for a large file the hub did not send can be minutes, and after 13 minutes it is refused. A busy printer is refused before
anything is read. A second `start` in that time is refused. A queued job says
`starting` meanwhile. Verdicts are kept by path, size and `MDTM` time.

A Bambu `start` takes a name or the file list's path (`/x.gcode.3mf`, `/cache/x.3mf`). A path in any folder but the one
a start runs from is refused: the same name elsewhere is never swapped in. `start` also accepts `filename` for `file`
(the reprint sheet's spelling).

**A failed bed scan** (422 `needs_restart`, never a card): a start (`start`, or a console line that starts a print) on a
printer whose last bed scan failed is refused until Klipper has been restarted, or the printer itself reports that the bed
sensor has stopped. Body `{error: "needs_restart", reason, fix}`, both plain sentences to show as they are. Nothing was sent.
A pause, a stop, or carrying a paused print on is not refused for this.

**The bed floor on the other routes** (422 `bed_floor`, never a card): a resume (`resume`, or `RESUME`, `RESUME_PRINT`,
`RESUME_BASE`, `M24` in the console) while the bed target is under 50 C; a `PRINT_START` / `START_PRINT` line with a bed
under 50 C, in any state; a quoted bed command, as the unquoted one. The hub does not heat the bed for them. A resume is
judged only on a reported target: a missing one is not refused. On a Bambu the higher of the packed `device` target and the
flat one is judged; a flat 0 with no packed one is not believed while the bed reads 40 C or more. A Bambu refusal says
the print can be resumed on the printer's screen if that shows the bed at 50 C or more. Console
`M23` and `M24` on a Klipper printer are held to the same file checks as `start`.

A bed switched off, or lowered, with plastic still to come is refused. A Klipper start judges the whole file, so the hub
keeps the answer per file (name, size and the printer's date). A file the hub uploads is judged from its own copy then, and
is not read back. Otherwise it is read from the printer once, never while that printer prints. If the whole file cannot be
read within 13 minutes, the head decides as before (under 50 C or unreadable is refused) and a start that goes ahead says
in `result.response` that only the start of the file was checked. A second `start` during a check is refused.

**The running job's own tray map (Bambu).** A printing Bambu's `job.tray_mapping` is `[{filament, slot, label}]`,
decoded from the printer's own `print.mapping` (each entry `(ams_id << 8) | slot`), or null when it reports none; each
material in `materials[]` carries `colour_confirmed` as above.

**Printing now.** A job whose file (compared without `.gcode`/`.gcode.3mf`/`.3mf`, folders, a ` (2)` copy number, case
or `_`/space) is what a printing or paused printer it could print on is running has `printing_now: <printer id>`,
`blocked_reason` "Printing now on the H3C.", and is not offered in `ready`. It is not removed: he decides that.

**The file is checked against the printer before it is sent** (`preflight.py`). Every check compares something in the FILE against
something the PRINTER said about ITSELF, read live: its travel limits, its heater limits, its nozzle, and the list of commands it
answers to. Not a table of models, which goes stale the first time a nozzle is changed.

A `412` carries the whole report as `preflight` alongside `{reason, fix}`, and `reason` is the report's
`headline`. Nothing is sent, nothing on the printer is touched, the job stays in the queue, and the first stop's
words are kept on the entry as `problem`. `POST` again with `{send_anyway: true}` to go ahead regardless -- it is
the customer's printer. **`send_anyway` overrides a pre-flight stop and NOTHING else**: it does not make room on
a full printer (still `507`), reach an offline one (`502`), or start a print on a busy one (`409`).

Three severities, and `skipped` is deliberately not one of them:

- **`stop`** -- the machine's own numbers say it will not print. The start-up G-code calls a command this printer
  does not have AND the file's header names a different printer; or a move lands outside the printer's travel
  limits; or a commanded bed/nozzle temperature is above that printer's `max_temp`; or the start-up macro needs a
  parameter the file does not pass. Blocks until `send_anyway`.
- **`look`** -- likely to go wrong, shown, never blocks: a nozzle size that differs from the fitted one (the
  customer may have changed it), a parameter the macro silently ignores, a different printer named in the header,
  not enough filament left on the reel, and the shape risks from `slicer/plan.py` (small first-layer footprint,
  thin tall walls, long bridges, steep overhangs).
- **`skipped`** -- the check did NOT RUN. **Every check FAILS OPEN and says so by name**, and the send proceeds:
  a printer that will not list its commands (a Bambu), a file whose coordinates cannot be trusted, an unreadable
  header, a timeout. A crash inside the checker also sends the file, as one `skipped` entry. `headline` carries a
  count of what could not run, because "checked and fine" and "could not check" are different answers.

**Whether there is enough filament left IS checked**, by calling `FilamentService.fit` (`filament.py`) with the
lengths from the file's own footer and the slots its tool changes select. Pre-flight does no filament
arithmetic of its own. `fits` -> nothing said, `tight` / `wont_fit` -> `look`, `unknown` -> `skipped` carrying
the service's own sentence. It is **never a stop**, because `fit()` declares `never_blocks` in its own payload
and because a reel can be swapped between queueing a file and printing it. On a Bambu A1 (no per-job filament
figure) and on an SV08 Max (no loaded-reel slots) the honest answer is `unknown`, and that reads as "I could
not check this", never as "you are fine".

A MULTI-FILAMENT file is judged reel by reel: its per-filament lengths go over as `need_mm_per_tool`, so a
two-colour job is told which reel will run out rather than being charged as one total (measured on a real U1
job: "Red PLA ... about 7 g short" with the breakdown, against "I cannot tell whether each reel has enough"
without it). Exactly one of `need_mm` and `need_mm_per_tool` is ever sent -- `fit()` refuses a pair that
disagree, and here both come from the same line of the file. Zero-length entries are dropped first: a slicer
writes one length per filament SLOT ITS PROFILE DECLARES, so a single-colour SV08 Max file reads
`22137.97, 0.0, 0.0, 0.0`. **`fit()` lines the file's filaments up with the slots in order, lowest first, and
the printer does not confirm that order**, so its `notes` saying as much are appended to the advice: a per-reel
figure is never shown as a fact the printer vouched for.

**The bed is never claimed to be clear.** There is no camera check and there is a standing `skipped` entry saying nobody looked.
**Whether the printer is idle and whether the loaded filament TYPE matches are NOT checked**; the separate `409` for a busy
printer is about STARTING a print, not about uploading. The TYPE and the AMOUNT are different questions: the first is the
customer's business, the second is worth telling them.

**Free space is checked before ANY G-code is sent** (`Driver.upload_gcode` does it itself, so no caller can skip it). The file
must fit with 64 MB to spare. If the printer REPORTS its free space and it will not fit, the answer is `507` `{reason:
"Owl_Nightlight.gcode is 412 MB, but SV08 Max has only 380 MB free.", fix, file_bytes, free_bytes}`; nothing is sent, **nothing on
the printer is deleted, truncated or overwritten**, the job stays in the queue, and the same words are kept on the entry as
`problem` so the phone shows them. A printer that CANNOT say how much room it has is not refused (it copes with a file that is too
big, the transfer simply fails): the file is sent, `free_bytes` is `null` on the transfer, and if the send fails the entry's
`problem` says the printer could not tell the hub beforehand. An upload never takes the name of a file already on the printer
(`Owl (2).gcode`). After the upload the stored size is checked against the file.

Families: **Moonraker** (Sovol SV06/07/08, Voron, ...) reports `disk_usage` and takes uploads, so it works end to end
wherever it has the `start` capability. The **Snapmaker U1 has no `start` capability** (its own task setup is
unverified), so it is refused with "PrinterPilot cannot start prints on U1 yet" BEFORE anything is sent, and it is
never offered in `ready` (its files are still put on it when queued, since its driver can send them). **Bambu**: the
hub sends files over FTPS (`Driver.upload_gcode`, the same free-space and non-clobbering rules) and has `start` on the
models where a start has been proven (the H3C); elsewhere (the A1) `start` is not offered and the job is refused for
that reason alone, before anything is sent.

Pushes: the hub sends none (there is no APNs sender yet). `ready` is what a push would say; the app turns it into
a local notification when it sees a printer become free.

### Named queues, adding from anywhere, the plan

Out of the box every printer has its own queue and there is one "All printers" queue, each made ONCE (a default he deletes stays
deleted). His queue ORDER is a priority: a free printer is offered the next job from the first queue linked to it that has one. A
job only ever starts on a printer its queue is linked to AND that its file suits (G-code: the printer it was prepared for, or one
of the same brand and model). Nothing in this section starts a print.

```
GET /v1/queue -> {queues: [Queue], entries: [QueueEntry], ready: [Ready], forecast: Forecast}
Queue      { id, name, printers: [id]|"all", all_printers, entry_ids: [id] (print order), implicit }
QueueEntry + { kind: "file"|"printer_file"|"model"|"link", queue_id, startable,
               target_printer,                   // now DERIVED: the queue's printer when it has exactly one
               library_id?, on_printer?, printer_path?, url?, site?, thumbnail_url?,
               file_path?,                       // a kind "file" job: where the hub keeps its copy (open its layers with POST /v1/preview/toolpaths {path})
               plan: Plan }
Plan       { printer_id, printer_name,           // the printer that would most likely take it
             time_s|null, time_basis, grams|null, starts_at|null, done_at|null,
             bed_c|null,                         // the hottest bed the file sets
             colours: {rows: [{need: {hex, type, grams|null, name}, slot,
                               loaded: {hex, type, name, colour_confirmed}|null, match,
                               uncertain}],      // true: that reel's colour is not evidence (untagged); match is null
                       warning, note}|null,      // note: "PrinterPilot isn't sure what's loaded in slot 5, ..."      // one row per USED filament; a Bambu .gcode.3mf reads its own
                                                 // slice_info.config for every colour, its grams, time and weight
             fit: sentence|null, filament: {verdict: "tight"|"wont_fit", sentence}|null,
             needs: sentence|null,               // a model/link: what has to happen before it can print
             warnings: [sentence] }
Ready      + { queue_id, queue_name }
Forecast   { queues: [{queue_id, done_by|null, timed_done_by|null, unknown, note}], printers: [{printer_id, entry_ids, next_entry_id,
             done_by|null, note}], basis, as_of }
```

`done_by` assumes each job is started as soon as the one before it finishes, and `basis` says so; it is `null`
(with `note`) whenever any job on the way has no known time or a printer's finish is unknown (paused, offline);
`timed_done_by` is then when the jobs that CAN be timed are done, and `note` says what it leaves out.
Times are the slicer's, corrected by that printer's measured pace when it has one (`time_basis` says which).

- `POST /v1/queue` also takes `queue` (a queue id; the older `printer` means that printer's own queue; neither means
  All printers), and, instead of `adapt_job`/`path`: `library_id` (a G-code file is queued ready; any other model as
  `kind: "model"`), `printer_file: {printer, path}` (a file on a printer: started where it is, never uploaded, only
  on that printer; defaults to that printer's queue), or `url` (+ `title`, `thumbnail_url`) for a MakerWorld /
  Printables page (`kind: "link"`). `replaces: <entry id>` puts a just-prepared file in the place and queue of the
  model row it was prepared from. A `model`/`link` is never offered by `ready` and its Start is `409` with Prepare.
- `PATCH /v1/queue/{id}` `{queue?, name?}` -> the whole view. Moving puts the job LAST in that queue. `422`, and
  nothing changes, when none of that queue's printers could print the file.
- `PUT /v1/queue/order` `{queue, order}` reorders ONE queue (`order` = exactly that queue's ids); the other queues'
  jobs keep their places. The older whole-list form still works.
- `POST /v1/queues` `{name, printers}` -> `201` view + `created`. `PATCH /v1/queues/{id}` `{name?, printers?}`.
  `PUT /v1/queues/order` `{order}` (every queue once, else `409`). `DELETE /v1/queues/{id}?move_to={queue id}`: a
  queue with jobs is `409` without `move_to`; with it, its jobs go to the end of that queue. No file is deleted.
- `GET /v1/queue/{id}/picture` also serves a model's picture (from the Library file), a link's site cover (fetched by
  the hub, size-capped, kept), and a printer file's thumbnail from the printer.

## Lists

His own named collections of models to print one day ("To print", "Christmas", "Gifts"). A list never prints; "Queue
this" is a `POST /v1/queue` with the item's `library_id` or `url`. An item is a reference: deleting it, or a list,
deletes no model and no file. There is always a default list, "To print": it can be renamed, not deleted.

```
GET /v1/lists -> {lists: [{id, name, default, items: [Item]}]}
Item { id, kind: "library"|"link", added_at, picture_url, title, detail, missing,
       library_id?, path?, source_url?,           // library: the model's CURRENT name and file
       url?, site? }                              // link
```

- `POST /v1/lists` `{name}` -> `201` + `created`. `PATCH /v1/lists/{id}` `{name}`. `DELETE /v1/lists/{id}` (`409` for
  the default). `PUT /v1/lists/order` `{order}`.
- `POST /v1/lists/{id}/items` `{library_id}` or `{url, title?, thumbnail_url?}` -> `201`, or `200` with
  `created: false` when that model/link is already on that list. A Library bookmark is stored as its link.
- `DELETE /v1/lists/{id}/items/{item}`; `PATCH /v1/lists/{id}/items/{item}` `{list}` moves it (to the end);
  `PUT /v1/lists/{id}/items/order` `{order}`.
- `GET /v1/lists/{id}/items/{item}/picture` -> the model's picture, or the site's cover; `404` + sentence otherwise.
- Every list mutation answers with the whole `{lists}` view. A damaged `lists.json` is `503`, never an empty set.

Chat: `add_to_queue` and `add_to_list` put a Library model (by name) or a site link on a named queue/list. Neither
reaches a printer.

## Filament

How much filament is left on a reel, and will this print finish on it. **Read-only toward the printer**: the hub
reads the printer's job history, its live slot report and a file's slicer estimate, and keeps its own books in
`filament.json` (atomic, mode 0600; a damaged file is a `503` and is left alone, never treated as empty).

**Where each number comes from.** A reel's remaining filament is a starting figure minus what the PRINTER says each print used (`filament_used`, mm, from Moonraker's job history), converted
to grams with THAT REEL's density and diameter. On a Snapmaker U1 the printer's count agreed with the slicer's plan to within 0.009-0.249% across 17 completed jobs (live); the assumed
per-print margin is 1%, several times that. The error that matters is not the per-print one: it is the starting weight (a label figure) and any filament moved by hand, which no printer
counts. A **Bambu does not report filament used**, so a Bambu reel is either the printer's own whole-percent figure (AMS spool with an RFID tag) or the starting weight until weighed.
**Spoolman: PrinterPilot owns the records and interoperates one way.** Spoolman (MIT, ~2.9k stars) is the de facto filament inventory in the Klipper world, so a customer who already runs one
can IMPORT a spool into a reel and retypes nothing. **Nothing is ever written back, and that is a decision rather than an omission:** Moonraker's own `spoolman` component already tracks
extrusion and `PUT`s `use_length` to `/v1/spool/{id}/use` for the active spool, so a second writer would take every print off the customer's real inventory TWICE, and a wrong weight written
into their database cannot be undone from here. The cost is honest drift -- after an import the two keep separate books, the reel says so (`confidence: "spoolman"`), and weighing it settles
PrinterPilot's copy. A customer who has never heard of Spoolman is never asked to install anything: with no Spoolman every call answers "not set up" and the reel lives in PrinterPilot's own
store. The user's three printers do not run it (`/server/spoolman/status` is 404 on each, measured), so that path is tested against Spoolman's documented field names, not against a real one.

**The spool's own RFID tag gives the STARTING weight, where there is one.** Measured on a Snapmaker U1, slot 2 holding an official
Snapmaker SnapSpeed PLA spool: `WEIGHT 500`, `LENGTH 150`, `DIAMETER 175` (hundredths of a mm) and `CARD_UID [0, 185, 80, 2]` --
raw bytes, not a number. So a reel adopted from a tagged slot starts at 500 g, not the 1 kg a reel usually is, and
`start_weight_source` says where the figure came from. The tag's weight and length do not agree with each other (500 g of 1.75 mm
PLA is about 168 m, not 150 m); the gram figure is the one taken, because the reel is counted in grams, and the length is carried
only to be shown.

```
Reel { id, name, state: "active"|"empty"|"retired",
       material, brand|null, colour|null, colour_hex|null, diameter_mm,
       density_g_cm3, density_source,        // "typical for PETG, an estimate" | "given by you"
       start_weight_g, start_weight_source,  // "given by you" | "the spool's own tag" | "assumed: ..." | "Spoolman"
       spool_weight_g|null,
       spoolman_id|null,                     // set only on a reel imported from the customer's Spoolman
       assigned: {printer_id, slot, since}|null,
       remaining: {grams, metres, margin_g, margin_m}|null,   // null whenever it is NOT KNOWN; never 0 for "unknown"
       last_estimate_g|null,                 // what we last thought, shown when remaining is null
       confidence: "weighed"|"label"|"spoolman"|"counted"|"printer_reported"|"empty"|"unknown",
       confidence_text,                      // one plain sentence the app can show as is
       source: "hub_count"|"printer", tracking, margin_basis,
       grams_per_metre, prints_counted, prints_held, used_since_set_g,
       set_by: "label"|"weighed", set_at,
       warnings: [string],                   // e.g. the printer's slot says PETG but this reel is PLA
       question: Question|null, runout: {...}|null, created_at }
Question { kind: "reel_changed"|"count_negative"|"runout_needs_reel"|"unattributed_print", text, answers: [...], ... }
```

**Confidence is never overstated.** `weighed`: the customer weighed it. `label`: a new reel at a stated starting
weight, not a measurement -- and `confidence_text` says WHICH of the three it was, because a 1 kg default nobody
stated must not be described as "the weight on its label". `spoolman`: imported at Spoolman's own figure, somebody
else's count. `counted`: an anchor minus N prints, drifting. `printer_reported`: the printer's own percentage,
unverified. `empty`: the printer ran out. `unknown`: shown with NO figure.
**`margin_g` is an ASSUMED margin, not a measured one** (3% of label weight; 5 g for a weighed reel; 1% of each counted
print; 10% of a print split between reels by the slicer's plan; 5% of the starting weight for a printer percentage).
`margin_basis` says so on the wire.

**A reel change we were not told about is asked about, never decided.** When the printer's own report of a slot
changes (material, colour, RFID id, or the slot was emptied and refilled) the reel gets a `reel_changed` question,
its confidence becomes `unknown`, and prints that finish meanwhile are HELD (not counted). Nothing is reset. Answer
with `same_reel` (held prints are counted now), `replaced` (this reel is retired; the optional `new_reel` takes
the slot; held prints are NOT charged to the new reel), or `empty`; or weigh the reel.

**A runout is recorded as a fact.** When a print's alerts say the filament ran out, the reel in the slot that was
active becomes `empty` (0 g), leaves the slot, and records `runout.we_thought_g`: how much we had believed was left,
which is the honest measure of how wrong the count had drifted. The slot then shows a `runout_needs_reel` question.
A print whose slots the hub did not see (hub down, or a multi-filament file with no per-filament split) becomes an
`unattributed_print` question rather than a guess.

- `GET /v1/filament` -> `{reels: [Reel] (not retired), questions: [Question], densities: {values_g_cm3, note}, margin_basis}`.
  Settles first: any print that finished since the last look is drawn down (once each, by job id).
- `POST /v1/filament/reels` `{material, colour?, brand?, name?, start_weight_g? (default 1000), spool_weight_g?,
  density_g_cm3?, diameter_mm? (1.75), remaining_g? | gross_weight_g?, printer_id?, slot?}` -> `201 Reel`.
  **A fresh reel needs only `material`.** `remaining_g` (filament alone) or `gross_weight_g` (whole reel, needs
  `spool_weight_g`) says it was weighed. A material not in the table (PLA PETG ABS ASA TPU PC PA NYLON PVA HIPS) is
  `422` unless `density_g_cm3` is given. With `printer_id` + `slot` the reel goes into that slot at once.
- `GET /v1/filament/reels/{id}` -> `Reel` (settled).  `DELETE /v1/filament/reels/{id}` -> `Reel` with `state: "retired"`
  (history kept).
- `POST /v1/filament/reels/{id}/weigh` `{remaining_g | gross_weight_g, spool_weight_g?}` -> `Reel`. A measurement:
  new `weighed` anchor, clears any question, prints before now stop counting.
- `POST /v1/filament/reels/{id}/answer` `{answer: "same_reel"|"replaced"|"empty", new_reel?}` -> `Reel`.
- `POST /v1/filament/unattributed` `{key, reel_id|null}` -> the overview. `reel_id` takes that print off that reel;
  `null` dismisses it.
- `GET /v1/printers/{id}/filament` -> `{printer_id, slots: [{slot, loaded: {type,name,brand,colour_hex,remaining_pct,
  spool_id}|null, reel: Reel|null, can_adopt, fullness_ask, fullness_choices}], spoolman: {available, spools, source: "spoolman",
  note?}, questions}`. `fullness_ask` is true exactly when the printer reports a reel in the slot (material or colour) but not how
  much is left on it (an untagged Bambu tray, a U1 head, a Klipper printer) and PrinterPilot keeps no reel for it: the apps then
  show one quiet line, "How full is this reel?", with the four `fullness_choices` (`[{fraction: 1.0, label: "Full"}, {0.75, "¾"},
  {0.5, "½"}, {0.25, "¼"}]`, else `null`). No push, no card. A Bambu reel whose tag reports a percentage is never asked.
- `PUT /v1/printers/{id}/filament/{slot}/fullness` `{fraction: 1.0|0.75|0.5|0.25}` -> `200` with the updated slot row
  (the same shape as one entry of `slots` above). Adopts the slot (material, colour, brand and tag id from the printer)
  as a reel with `fraction` x the reel size left: the size the printer reports (a Bambu tray's `tray_weight`, a U1 tag's
  weight) or 1000 g, said to be assumed. From then the counted-reel forecast applies. If the printer later reports a
  different reel in that slot (material, colour or tag changed on the printer), that reel is retired and taken out of
  the slot with no question, and the slot asks again; reels added by hand keep the "was this reel changed?" question.
  Nothing is sent to the printer. `422` a fraction that is not one of the four; `404` no such printer; `409` the
  printer cannot be read, reports nothing in the slot, already reports how much is left, or the slot already has a
  reel; each with a plain sentence and a fix.
- `PUT /v1/printers/{id}/filament/{slot}` `{reel_id}` -> `Reel`. `409` if another reel is already there. A reel is in
  one place at a time; moving it takes it out of the old slot. `DELETE` the same path -> `204`, or `404` if empty.
- `POST /v1/printers/{id}/filament/{slot}/adopt` `{...create fields?}` -> `201 Reel`, built from what the PRINTER
  reports for that slot (material, vendor, colour, RFID id, and for a Bambu AMS tray its own percentage), so the
  customer retypes nothing. `409` when the printer reports nothing in the slot.
- `GET /v1/printers/{id}/filament/spoolman` -> `{printer_id, available, spools: [{id, material, name, brand, colour_hex,
  remaining_g, remaining_mm, nominal_weight_g, spool_weight_g, density_g_cm3, diameter_mm, archived, extruder_temp_c|null,
  bed_temp_c|null, price|null, imported, make_preset: {eligible, preset_id|null, preset_name|null, why_not?}}], note}`. Read-only.
  `available: false` with an empty list when the printer has no Spoolman -- not an error, because most customers will never have
  one. `extruder_temp_c`/`bed_temp_c` are Spoolman's `Filament.settings_extruder_temp`/`settings_bed_temp` (0 there is `null`
  here); `price` is `Spool.price`, else `Filament.price`, per spool, in the customer's own currency. `make_preset` says whether
  "Make a slicer preset" can be offered for that spool (not when archived or when Spoolman has no material) and names the preset
  already made from it; it is absent if the hub's presets file is damaged. See "A filament preset from a Spoolman spool" under My
  slicer presets.
- `POST /v1/printers/{id}/filament/spoolman/{spool_id}/import` `{slot?, ...create fields?}` -> `201 Reel` with
  `confidence: "spoolman"`. Copies the spool's material, brand, colour, **real density and diameter**, full-spool
  weight and empty-spool weight into a new reel, and takes Spoolman's `remaining_weight` as the starting anchor.
  Anything passed in the body overrides what Spoolman said, field by field; a weight from the scales
  (`remaining_g`/`gross_weight_g`) outranks Spoolman's count and makes the anchor `weighed`. `409` when the printer
  has no Spoolman, when the spool is archived, or when that spool has already been imported (two reels counting one
  physical spool would both be wrong); `404` for an unknown spool id; `422` when Spoolman does not say what material
  it is. **No route writes to Spoolman, and the route contract test is the record of that** -- see the reasoning above.
- `GET /v1/printers/{id}/filament/fit?path=<file on the printer>|need_mm=<n>&tools=0,2` -> a **warning, never a block**:

```
{ "printer_id": "u1", "verdict": "fits"|"tight"|"wont_fit"|"unknown",
  "headline": "Not enough on Yellow PLA: this print needs about 233 g (78 m) and there is about 100 g (34 m) left, give or take 5 g. It is about 133 g short. (Grams use 1.24 g/cm3, typical for PLA, an estimate.)",
  "needed": {"mm": 78109.4, "metres": 78.11, "source": "the slicer's estimate for the file"},
  "reels": [{"slot": 0, "reel_id": "...", "reel": "...", "verdict": "...", "text": "...", "remaining": {...},
             "confidence": "...", "need_mm": 78109.4, "need_g": 233.0, "density_g_cm3": 1.24, "density_source": "..."}],
  "notes": [...], "never_blocks": "This is a warning. PrinterPilot never stops a print because of it." }
```

  `tight` means the reel's margin and the slicer's own 1% overlap: it might finish and it might not. `unknown` is
  said plainly when the reel is unknown, the file carries no estimate, no reel is in the slot, or `tools` is omitted
  on a printer with several reels. With several `tools` the file's per-filament plan is split across them **in tool
  order, an assumption the response states in `notes`**. The slicer's gram figure (236.7 g for 78.1 m on the U1)
  assumes a different density from the typical 1.24 for PLA; both are shown rather than reconciled.
  The app is expected to call this before a print starts. The queue does not call it for the customer yet.

Not built, and not claimed: a tuned density for carbon-fibre or glass-filled filament (the customer gives one), a
per-reel link into the Print Ledger's `materials.spool_id` (the reel records the printer's own spool id when there is
one), and Bambu runout detection from HMS codes (it matches on message text only).

## Slicer

The Mac runs OrcaSlicer itself (`hub/printerpilot_hub/slicer/`); the phone only drives it and shows the result. All
routes are JSON, so they work over the relay (see the size note on `/schema`). This section was missing from the
contract until the phone side was built; it records what the code does.

- `GET /v1/slicer/presets?printer=<id>` → `{printer, matched_models:[{vendor, model}], machine:[{name, vendor,
  printer_variant, nozzle_diameter}], process:[{name, vendor, compatible}], filament:[{name, vendor, compatible}]}`.
  `compatible` is `"yes"` or `"unverified"` (gated by an expression the hub cannot evaluate: listed, never hidden).
  `matched_models: []` means Orca ships no profile for this printer, and the three lists are empty.
- `GET /v1/slicer/preset?machine=&process=&filament=[&printer=][&vendor=]` → `{machine, process, filament:[...], values:{key:
  "string" | ["string",...]}, source:{key: "process"|"filament"|"machine"}}` (each preset is `{name, kind, vendor, chain,
  key_count, renamed, warnings}`) plus, added: `defaults:{key: value}`, `unrecognised:[key]` and, instead of `defaults`,
  `defaults_error: string`. `values` is what the chosen presets hold. A preset lists only what it overrides, so `defaults` is what
  ORCA ITSELF uses for every setting a slice can change that the presets do not mention (read from `--export-settings` after a
  check run of a 20 mm cube, cached per combination), and `source` then also covers them: the preset FILE the runner writes a
  change into. **A key can be changed exactly when it is in `values` or in `defaults`.** On a real Snapmaker U1 preset that is 268
  + 365 = 633 keys, against 268 before. `unrecognised` lists keys a preset holds that this Orca does not define at all (a printer
  maker's own additions; Orca ignores them). `defaults_error` says why Orca could not be asked (the app then offers only
  `values`). A hub older than this sends neither key. One filament only (a GET carries no list). Slow on the first look (about a
  second on a real Mac).
- `GET /v1/slicer/schema` → Orca's own setting definitions, derived from `PrintConfig.cpp`: `{orca_tag, best_effort, coverage, rename_map, conditional_rules, keys:{key: {key, type, label?, tooltip?, category?, level?, min?,
  max?, enum_values?, enum_labels?, sidetext? (the units), readonly?, multiline?, nullable?, scope?, confidence, editable, confident}}}`. `editable` means "may the customer change it by hand". `confident` means "the hub
  fully understands it" and is the only thing that lets the AI helper touch it; a setting whose sole doubt is a missing upstream label is `editable: true, confident: false`. An older hub sends no `confident`, and its
  `editable` was the confidence. `scope` ("process" | "filament" | "machine") is which preset file holds the setting, from upstream's `Preset.cpp` (generator 3; the generator reads the `Preset.cpp` beside `PrintConfig.cpp`,
  or `--preset-source`). No `scope` means the setting is not a preset setting (`arrange`, `datadir`: command-line or per-object options). Without scopes, a setting a preset does not mention cannot be changed, and the preset
  route says so in `defaults_error`. The hub ships a facts-only schema (no Orca wording; `label` is derived from the key by the hub, and there is no `tooltip`), so `404 {reason, fix}` only means a damaged install. About 840
  keys and 350 KB: under the relay's 1 MiB frame cap, but it is the largest answer the app asks for, and a `413` there is the hub's own refusal. **`orca_version_check`** (`slicer/orca_version.py`): `{installed:
  "2.5.1"|null, settings_for: "2.5.1"|null, matches: true|false|null, message, fix}`. Is the OrcaSlicer on this computer the version this settings list was made for? Versions are shown without a leading `v` and compared in
  full (patch and any `-beta` suffix count). `matches: false` means **every slice is refused** until they match (below); `message` and `fix` are the plain-English sentences to show, naming both versions, worded for a Mac or
  a PC. `matches: null` means the version could not be read (or, on Windows, is still being read: the first read can start OrcaSlicer, so this route waits at most 3 s and then says "still checking"); nothing is refused for
  that, and `message` says it could not be checked. A hub older than this sends no `orca_version_check`.
- `POST /v1/slicer/slice` `{model_path, printer?, vendor?, machine, process, filament, overrides?:{key: value}, locks?, proposals?,
  plate?}` → `202 {job_id, state, ...}`. `model_path` is a path on the Mac. A refusal is `422 {reason, fix, rejected?:[{key, reason,
  kind}]}`. **A value the destination printer cannot take is refused at slice time** (`limits.py`): `422 {reason, fix, options:
  ["use_nearest_legal"], limit_issues: [{rule, key, label, value, severity: stop|look, sentence, fix, set_to, elsewhere}]}`, where `fix` is
  the nearest legal value and `elsewhere` names his other printers that would take the value as it is. Send `limits: "fix"` to accept the
  offered fixes; they are recorded on the job as `limit_fixes`. A `look` issue (a chamber temperature on a printer with no chamber heater,
  a negative Z offset on a printer that has been seen to stop on one) never stops the slice and arrives in the job's `limit_issues` and
  `warnings`; the finished G-code is checked against the hard limits too. In `/v1/adapt/apply`, the same refusal is `status: cannot,
  options: ["use_nearest_legal"]`, `option` may be several joined with commas (`one_colour,use_nearest_legal`), and the hub never invents a
  limit: a printer not in `printer_limits.json` is not checked and the report says so. Changing settings makes the hub slice twice (as the
  preset, then with the changes) so the result can say what the changes did. **A different OrcaSlicer is refused**: when the installed Orca
  is not the version the served settings list is for, `POST /v1/slicer/slice`, `POST /v1/ask/slice` (before the AI is asked) and `POST
  /v1/slicer/calibrations/{test}` answer `409 {reason, fix, orca_version_check}` (the shape above), e.g. reason "This Mac has OrcaSlicer
  2.5.0 installed, but PrinterPilot's settings list is for OrcaSlicer 2.4.2. Slicing with a mismatched list could produce a print nobody
  has checked, so PrinterPilot won't slice until they match." Routes that slice for themselves (adapt, the assistant's slice tool, CAD
  print time, fuse's check slice) pass the same `reason` and `fix` on in their own failure shape. The check is repeated just before
  OrcaSlicer starts, so a job queued before an Orca upgrade fails with the same sentence as its `progress.message` (and `result.error.kind:
  "orca_version_mismatch"`), and `GET /v1/slicer/preset` reports it as `defaults_error`. A version that cannot be read is not refused; the
  job carries the "could not tell" sentence in `warnings`. An operator's `PRINTERPILOT_ORCA_SCHEMA` is held to the same rule: a list for
  2.5 slices only with a 2.5 Orca.
- `GET /v1/slicer/jobs/{id}` → `{job_id, state: queued|running|done|done_with_violations|failed, phase, progress:{stage,
  percent|null, message, elapsed_s}, request:{model, machine, process, filament, overrides, locks}, has_plan, result?, baseline?,
  plan_error?, warnings?}`. `result` is `{ok, error:{kind, message, exit_code, recognised, stdout, stderr, log}|null, gcode_path,
  predicted_time_s, filament_g, filament_mm, filament_cost, layer_count, object_height_mm, warnings, plate_count,
  override_effects:{key:{requested, resolved, applied, preset}}, object_labels:{kind: klipper|bambu|none, count, defined, started,
  label_ids, longest_define, define_bytes, expected}|null}`. **Every slice labels its objects** (`slicer/object_labels.py`):
  `gcode_label_objects` is forced on for every printer and `exclude_object` for Klipper machines, after the customer's overrides,
  so it is never listed as his change and an explicit "off" is overruled with a sentence in `warnings`. `object_labels` is what
  the finished file actually carries; fewer labels than objects (`expected`, read from the model; null when it cannot be said) or
  none at all is a plain-English entry in `warnings`, never a failed slice. `error.message` is the hub's own words and
  `recognised` is text Orca itself printed; neither is ever invented.
- `GET /v1/slicer/jobs/{id}/plan` → `{job_id, plan:{ok, changes:[{key, label, old, new, why, unexplained}],
  not_applied, lock_violations, deltas:{time_s, grams, cost, layers}, risks, summary}}`; `409` while running, `404`
  when the job changed nothing. `risks` is `{baseline: null, candidate}`: only the new slice's finished file is checked, in a
  separate low-priority process (`slicer/plan_check.py`). `candidate` is `{flags:[{kind, object, layer, layer_end, z_mm,
  measurement, message}], flag_count, complete, not_checked, layers, objects, error?}`. A check that could not run has `error`,
  `flag_count: null` and one flag of kind `check_failed` whose `message` says so; one that stopped part way has
  `complete: false`, a phrase in `not_checked` for everything skipped, and a last flag of kind `check_incomplete` saying how far it got. Show every `message`; an empty list alone means it found nothing. OrcaSlicer and Bambu Studio files are both read, and a sliced project (`.gcode.3mf`) with one plate; Bambu Studio writes no object names, so its objects are "Object 1", "Object 2".
- `GET /v1/slicer/version` → the pinned slicer tuple, plus `orca_version_check` (shape above; this route waits for the version read instead of
  answering "still checking"). The iPhone app reads it when the slice screen opens: `matches: false` shows `message` and `fix` and turns Slice off;
  `matches: null` is one quiet line. Also carries `orca_choice` (below: `{version, app, normal_version, set_back, flag_file, message}`, which
  OrcaSlicer the hub slices with) and `orca_preview` (below): `{on, app, binary, settings_for: "2.5.0-beta", flag_file, used_for_normal_slicing:
  false, profiles_note, orca_version_check?}` (`orca_version_check` only while it is on: the preview app against the preview list).

### OrcaSlicer 2.5.1, with a way back to 2.4.2

Compare OrcaSlicer 2.5 on his real files and do not switch the hub to 2.5 until 2.5.0 is released stable. 2.5.0 was released stable
and 2.5.1 so the hub slices with **OrcaSlicer 2.5.1**, installed BESIDE 2.4.2 as `/Applications/OrcaSlicer-2.5.1.app` (the official
GitHub release, `OrcaSlicer_Mac_universal_V2.5.1.dmg`, SHA-256 `ddf48a7f34785a4d5b4313e4dc4d7ad01769d48bc4c8d825f809da96593e6f46`,
Developer ID Li Jiang `XQK7C38HH5`, notarized). Code: `slicer/orca_choice.py`, `slicer/orca_opc.py`.

- **Normal: 2.5.1.** The binary, the settings list `orca-schema-v2.5.1.facts.json` (1,000 keys, 761 settable; from
  `PrintConfig.cpp`/`Preset.cpp`/`Tab.cpp` at tag `v2.5.1`), the object-keys file `orca-object-keys-v2.5.1.json`, the
  presets of the 2.5.1 app itself and its own `--datadir` `<data dir>/slicer/orca-data-2.5.1`.
- **The way back: the flag file `<config dir>/orca_use_2_4_2`.** While it exists the hub slices exactly as before the
  switch: `/Applications/OrcaSlicer.app` (2.4.2), `orca-schema-v2.4.2.facts.json`, `orca-object-keys-v2.4.2.json`, 2.4.2's
  JSON presets and the `--datadir` it always used (`orca-data`). Its first non-blank line, if any, is the 2.4.2 app's
  path. Delete it to return to 2.5.1. No restart. The two versions never share a `--datadir` (2.5 writes preset caches
  into it). `GET /v1/slicer/version` reports which is in use as `orca_choice`. The version guard above is unchanged: the
  app that will run must match the list that will be used, so a flag naming an app that is not 2.4.2 is refused in words.
- **A generated settings list in the data folder is used only when it is for the OrcaSlicer in use.** A hub that had generated
  `orca-schema-v2.4.2.json` would otherwise have served the 2.4.2 list to a 2.5.1 Orca and refused every slice. Such a list is
  passed over and named in `ignored_schemas` ("it is for OrcaSlicer 2.4.2, and this hub slices with OrcaSlicer 2.5.1"); with the
  way-back flag it is used again.
- **2.5's presets are compiled `.opc` files, and the hub reads them.** Each vendor in the 2.5 app is one
  `<Vendor>.opc`: a build-time cache Orca's own `generate_system_cache` makes from the same JSON files 2.4.2 shipped
  (`src/libslic3r/PresetCacheFormat.cpp` at `v2.5.1`: a 20-byte header `ZCRO`, format 2, size, CRC-32, then a cereal
  binary body of an option dictionary, the vendor profile and every process, filament and machine preset as its OWN keys
  with `inherits`/`include`). `orca_opc.py` reads that back into the same index and preset files, so `profiles.py`
  flattens 2.5.1 presets exactly as it flattened 2.4.2's. Checked against the JSON at tag `v2.5.1` for all 72 vendors,
  14,280 presets and 403,238 values: no preset missing, and every value either equal or changed only the way Orca's own
  loader changes it (legacy names such as `wall_infill_order` -> `wall_sequence`, `"1"` -> `enabled`, comma text ->
  list). New in 2.5: a preset may `include` others (layered over its parent, under its own keys), and a preset records its
  old names (`renamed_from`, 1,858 of them): asking for an old name (`Snapmaker PLA-CF @U1`) gets the renamed preset
  (`Snapmaker PLA-CF @U1 0.4 nozzle`) with a sentence in the job's notes. `renamed_from` itself is never handed to Orca
  (2.5.1 refuses a filament file carrying it as a list, exit 251).
- **Settings that moved.** 143 new settings, 1 removed (`silent_mode`), 4 renamed (`tpms_adaptive` ->
  `adaptive_infill_mode`, `tpms_adaptive_gradient` -> `adaptive_infill_gradient`, `tpms_interior_density` ->
  `adaptive_infill_interior_density`, `is_ixex` -> `is_imex`), 45 retyped: 43 speeds, accelerations and jerks are now one
  value per extruder and nozzle kind (the U1's `outer_wall_speed` is 8 values, Standard and High Flow for each head), and
  `enable_arc_fitting` is a choice (`disabled`/`enabled`/`sparse_infill`). One number sent for such a setting is used for
  every entry; the U1 start command's `OUTER_WALL_SPEED`/`OUTER_WALL_ACCELERATION` take the first entry. Settings saved
  under a 2.4.2 name are read under the 2.5.1 name; a saved setting 2.5.1 no longer has is left out with a sentence
  (`setting_notes`), never silently.
- **The U1 tuning the hub used to add is now Snapmaker's own in 2.5.1**: the per-filament tool-change retract (all 49
  values in the hub's table are in 2.5.1's presets; the hub's table stands aside and would have written the wrong slot of
  the 8-entry lists) and the top-cover purifier lines (2.5.1's U1 start G-code picks strong cooling / weak cooling / keep
  warm from the filaments' softening temperature, with `ALARM_TEMP=48` where the hub wrote 45). The U1 `0.6` profile now
  has the real U1 G-code; only `0.4+0.6` is still completed from the `0.4`.
- **Every filament gets a bed temperature for the plate** (`plates.fill_filament_temps`, run in `build_preset_files`). 2.4.2
  heated the bed from filament 1 and ignored the rest; 2.5.1 refuses a slice when ANY filament has none for the plate (Silk +
  Snapmaker PLA @U1: "Textured PEI Plate does not support filament 2"; Snapmaker ABS @U1 alone on the U1's Textured PEI Plate:
  exit 195). Each filament with no figure gets, in order, the owner's PLA figure (`pla_bed_temp_c`, a PLA), else its own figure
  for the closest plate (Textured PEI <- High Temp, then Engineering: ABS gets 100 C, capped at the printer's maximum), else
  nothing and a sentence that no safe figure exists. A plate temperature in the customer's overrides is never replaced; the 50 C
  bed floor still checks the finished file. Measured on both versions: Silk+PLA either way round, ABS alone, a real two-colour Owl
  Beacon and a real four-colour Robot with four different Snapmaker filaments all slice at 65 C (ABS 100 C), every head used.
- **Flow calibration**: 2.5.1 writes an object's `; printing object` line before its first `;TYPE:`, with the
  un-retract in between; the per-square check now counts only moves that lay a line, so it reads every square at exactly
  its ratio on both versions (it had refused 3 of the 4 flow tests on 2.5.1).

### The OrcaSlicer preview, behind a flag (retired)

**Retired with the move to 2.5.1**: the 2.5.0-beta list was removed from `slicer/data/preview/`, and with no preview
list shipped the preview is off whatever its flag file says (`orca_preview.on: false, available: false`), so no app
offers it; a request with `orca: "preview"` is `409` "There is no OrcaSlicer preview at the moment...". The machinery
below stays for the next release. What follows describes it as it ran in October.

A newer OrcaSlicer installed BESIDE the normal one, used only when a request asks for it, to compare slices before the hub moves to
it. Compare 2.5 on his real files, and do not switch the hub to 2.5 until 2.5.0 is released stable. Code:
`hub/printerpilot_hub/slicer/orca_preview.py`, `slicer/compare.py`.

- **Off by default, and off means today's behaviour exactly**: the normal Orca, the normal settings list (still
  `orca-schema-v2.4.2.facts.json`; the preview list ships in `slicer/data/preview/`, a folder the normal list picker
  never reads), the normal profile folder and `--datadir`. **On** while the file `<hub config dir>/orca_preview` exists
  (the same convention as `printer_auto_recovery_off`). Its first non-blank line, if any, is the preview app's path;
  empty means `/Applications/OrcaSlicer-2.5.0-beta.app`. Delete the file to switch it off; no restart.
- While off, every preview request is `409 {reason, fix}`: "The OrcaSlicer preview is switched off on this hub, so
  nothing was sliced with it. Normal slicing is not affected." `orca` with any value other than `"preview"`/`"normal"`
  is `422`.
- `GET /v1/slicer/schema?orca=preview` → the preview's settings list in the same shape as the normal one (facts only,
  names from `slicer/text.py` and the intent map, derived names for new settings), plus `preview: {...the
  orca_preview fields, message: "This is the settings list for the OrcaSlicer 2.5.0-beta preview. PrinterPilot does not
  use it for normal slicing; it is here to compare.", differences: {new: [keys], removed: [keys], changed_type: {key:
  [old type, new type]}}}` and `orca_version_check` for the preview app. `?orca=normal` (or no `orca`) is the normal list.
- `POST /v1/slicer/slice` (and `POST /v1/ask/slice`) accept `orca: "preview"`: the slice runs with the preview binary,
  the preview settings list (its renames and scopes) and its own `--datadir` (`<data dir>/slicer/orca-preview-data`),
  BUT the normal 2.4.2 JSON printer/print/filament presets. **OrcaSlicer 2.5 ships its presets as compiled `.opc` files
  the hub cannot read**, so a preview slice is "the 2.5 slicer on today's presets", not "what a 2.5 install gives";
  `profiles_note` says so. The job's `request` carries `orca: "preview", orca_version`, its `warnings` say it was
  sliced with the preview and is not for normal printing, and it is never recorded as last-good. The version guard
  holds on this path too: the preview app must be the version of the preview list (else `409`, the shape above), and the
  normal Orca handed the preview list's binary is refused. Settings a request changes are still checked against the
  NORMAL list (so a setting new in 2.5 cannot yet be changed). The 50°C bed floor applies to every preview slice.
  Calibration prints never use the preview.
- `POST /v1/slicer/compare` `{same body as a slice}` → `202 {compare_id, normal_job, preview_job, state: running,
  ...}`, `Location: /v1/slicer/compare/{id}`. Queues the same request twice (normal, then preview). Refused `409` while
  the preview is off or when either Orca does not match its list. Nothing is sent to any printer.
- `GET /v1/slicer/compare/{id}` → `{compare_id, normal_job, preview_job, state: running|done|failed, message, jobs:
  {normal, preview}, used_for_normal_slicing: false, profiles_note, summary?}`. `summary` (when done) is
  `{normal_orca, preview_orca, print_time_s, filament_g, tool_changes, tools_used, layers, bed_first_layer_c,
  bed_other_layers_c, nozzle_first_c}` each as `{normal, preview, same, change?, change_pct?}`, `grams_per_filament: [same
  shape per filament]`, `settings: {changed: [{key, label, normal, preview}], only_in_preview: [keys], only_in_normal:
  [keys], counts}` read from each file's own config block, and `sentences: [plain English]`. `404` for an unknown id.
- The iPhone app offers the 2.5 list as a second segment of All settings and "Compare with OrcaSlicer 2.5" on the slice screen,
  only while `orca_preview.on`; a phone that never sends `orca` sees no change.

### Compare settings, against the other installed OrcaSlicer

It went with the preview. The hub keeps two real OrcaSlicers side by side (2.5.1, and 2.4.2 for the way-back flag), so **`POST
/v1/slicer/compare` without `orca` now slices the same request on the OrcaSlicer the hub slices with and on THE OTHER ONE**
(`orca_choice.other()`: 2.4.2 normally, 2.5.1 while `orca_use_2_4_2` is set). The second slice uses that version's own program,
its own presets (inside its app), its own settings list (`slicer/data/<its schema_file>`) and its own `--datadir`: what it would
make if the hub were switched to it. Its job carries `request.orca: "other"`, `request.orca_version`, and a warning that it was
made to compare, not to print; it is never recorded as last-good. `"orca": "preview"` still compares with the preview when one
ships (none does now).

- **Whether to offer it: `GET /v1/slicer/version` (and `?printer=<id>`) reports `can_compare`** (bool),
  `can_compare_reason`, `can_compare_fix` (plain English, `null` while true), `compare_with` (`"2.4.2"`),
  `compare_name` (`"OrcaSlicer 2.4.2"`) and `compare_engine` (`"orcaslicer"` | `"bambu_studio"`). False, with the
  reason, when the other OrcaSlicer is not installed, is not the version of its list (the same version guard as every
  slice), on Windows (one Orca), and for a printer only Bambu Studio slices (the H3C: `compare_with: null`, "this printer
  is sliced only by Bambu Studio, so there is no second slicer to compare with"). Reads app versions only; no slicer runs.
  The apps gate their Compare button on `can_compare` (shown disabled with the reason when false), never on
  `orca_preview.on`; a hub without the key shows no Compare.
- The compare status adds `with` (`"other"` | `"preview"`) and `compare_with`. Every other field keeps its name, so the
  second slice is still `preview_job` / `summary.preview_orca` / each row's `preview` on the wire. `profiles_note` says
  each version sliced with its own presets. A failure names the version that failed. Refused: `mix` `422` (2.4.2 cannot
  mix), a Bambu Studio printer `409`, the other Orca missing or mismatched `409` "... Nothing was sliced.".

### Colour mixing (an ordinary slice)

**Since a mix is an ordinary 2.5.1 slice** (no preview, recorded like any other). `orca` may be left out, `"normal"` or
`"preview"` (what an October app sends); while the hub is set back to 2.4.2 a mix is `409` "Colour mixing needs OrcaSlicer 2.5,
and this hub is set back to OrcaSlicer 2.4.2...". `POST /v1/slicer/mix/estimate` says `slicing_available` by the same rule. The
rest of this section describes October's preview-only form.

**Whether to offer mixing at all: `GET /v1/slicer/version` reports `can_mix`** (bool), with `can_mix_reason` and `can_mix_fix`
(plain English, `null` while `can_mix` is true). True on 2.5.1; false while the way-back flag sets the hub to 2.4.2, with the same
words a mixed slice is refused with. It reads only the flag file, no slicer runs. The apps gate "Mix a colour" on `can_mix`, never
on `orca_preview.on` (retired, always off), and show the reason instead of hiding the row. A hub from before this key: the apps
treat `orca_choice.version` 2.5.x as `can_mix`.

**Per printer (the Bambu Lab H3C): `GET /v1/slicer/version?printer=<id>`** answers `can_mix`, `can_mix_reason`, `can_mix_fix` for
THAT printer, plus `mix_engine` (`"orcaslicer"` | `"bambu_studio"`) and `mix_printer: <id>` (`404` for an unknown id). A printer
Bambu Studio slices (catalogue `slicer.engine`, today the H3C) mixes with Bambu Studio 02.09's own CMYKW mixing, whatever the
hub's OrcaSlicer is: true when Bambu Studio 02.09.01.70 or newer is installed, else false with e.g. "Colour mixing on this printer
needs Bambu Studio. Bambu Studio is not installed at ..." and its fix. Without `printer` the answer is the OrcaSlicer one,
unchanged (`mix_engine: "orcaslicer"`). Apps should ask with the chosen printer; an app that does not keeps today's behaviour.

**Mixing on a Bambu Studio printer (the H3C)**, measured (`hub/printerpilot_hub/slicer/bambu_cli.py` module note;
`hub/scripts/prove_h3c_mixing.py` re-runs the end-to-end proof). The request is the same `mix` as below, with the H3C's usual
`trays` (one tray per physical filament). Bambu Studio uses the same mixing keys as OrcaSlicer 2.5. The mixed slot is one more
filament after the trays' filaments, on its first component's tool; a loose model (STL, OBJ, STEP) is pointed at it with
`--load-filament-ids` and so takes ONE whole-model mix (`apply_to` objects on a loose model is `422`); a 3MF must be a project
Bambu Studio or Orca wrote (else `422`) and may give objects or parts their own mix, with the same "project holds N filaments"
rule as Orca. `orca: "preview"` with `mix` is accepted (an older app's form); `orca` without `mix`, painting and per-object
settings are still refused for this printer. The printer's file lists only the physical filaments, so the send (`ams_mapping`) is
unchanged. Tool-change seconds on the H3C: 6.6 whole layers, 7.7 fine layers (Bambu Studio's own estimate). With Bambu Studio
missing a mixed slice is `409` with the reason above. **Every slice of a Bambu Studio mixing job is held by the heavy-slice
guard** (`slicer/heavy_guard.py`): one at a time per computer, started only with at least 30% of memory free (it waits, saying so
in the job's progress, up to 30 minutes), stopped with nothing kept if free memory falls under 15% or cannot be read; the job then
fails with a plain-English reason (`error.kind` `busy` | `memory_low` | `memory_unreadable`). Off:
`PRINTERPILOT_HEAVY_SLICE_GUARD=off`.

Two or three loaded filaments printed as thin alternating layers that read as an in-between colour (OrcaSlicer 2.5's
"mixed colour"; not a mixing hotend, not dithering). Snapmaker U1 first. Code: `hub/printerpilot_hub/slicer/mixing.py`.
Mixing exists only in OrcaSlicer 2.5, so **a mixing slice is always a preview slice** (above), and with the preview off
it is refused `409`: "Colour mixing needs OrcaSlicer 2.5, which PrinterPilot only uses in preview for now, so nothing was
sliced. Normal slicing is not affected. The OrcaSlicer preview is switched off on this hub ..." with the flag-file fix.

- `POST /v1/slicer/slice` accepts, beside the usual body (with `filament` listing the loaded filaments, head 1 first):
  `mix: [{components: [1, 2], ratio: [60, 40], gradient: null | {from: [90, 10], to: [10, 90]}, fine_layers: false,
  apply_to: "model" | [{object: <id>, part?: <id>}]}]` and `mix_compare: false`.
  - `components`: 2 or 3 filament numbers of this slice (1-based), all the same material (else `422`, Orca refuses a mix
    of materials). `ratio`: one share per component, any positive numbers (`[3, 2]` is 60:40); left out = equal. Every
    share is kept between **10% and 90%** (Orca's band, so both heads keep flowing); a share outside it is moved and a
    note says so in `warnings`.
  - `fine_layers`: false = whole layers alternate (Orca prints the nearest simple ratio with a denominator of 10 or less,
    e.g. 65:35 prints as 2:1); true = every layer is split into thin sub-layers of every component (exact ratio, about
    twice the tool changes). It is ONE setting for the whole plate (`enable_mixed_color_sublayer`): if any mix asks for
    it, all get it, with a note.
  - `gradient`: two components only; the first component's share at the bottom (`from`) and at the top (`to`), each kept
    within 10-90%. A gradient needs fine layers and switches them on, with a note (without them Orca ignores it).
  - `apply_to`: `"model"` (every object and every part, the default; at most one mix may cover the model) or the object
    (and optionally part) ids from `POST /v1/slicer/objects`. An object keeps any part that already has its own filament
    (lettering), and a warning says how many did. Each object/part may have one mixed colour. At most 4 mixes per slice.
  - `orca` may be left out or be `"preview"`; `"normal"` with `mix` is `422`. `mix` with colour painting is `422` (not
    combined yet). The mixing settings (`filament_is_mixed`, `filament_mixed_*`) are refused as `overrides` (`422`, the
    fix names `mix`). `POST /v1/slicer/compare` with `mix` is `422` (the normal Orca cannot mix).
  - `mix_compare: true` also slices the same request WITHOUT the mix (physical filaments only), so the job can report
    what mixing really added. Costs one more slice.
  - How it is built (measured on 2.5.0-beta against a Snapmaker U1 owl sign): each mixed colour is one more filament slot, numbered
    after the physical ones (4 loaded → the first mix is filament 5); its preset file is a copy of its first component's preset
    carrying the mix. The hub's own copy of the model has every per-filament list grown to the new count (and the flush matrix to
    N x N) and the object/part pointed at the slot; without that Orca crashes on a project that holds fewer filaments than are
    loaded. The customer's file is only read.
- The job (`GET /v1/slicer/jobs/{id}`) carries `request.mix` and `mix: {slots: [{slot, components, ratio, asked_ratio,
  printed_ratio, gradient, fine_layers, apply_to, colours, predicted_colour | null, predicted_gradient?: {bottom, top}}],
  notes, assumption, filaments, estimate: {per_mix: [estimate shape below], tool_changes, extra_time_s, sentence,
  seconds_per_change, basis} | {error}, project?: {assigned, kept_parts, filaments}, actual?: {tool_changes, time_s,
  layers, tools_used, bed_first_layer_c, bed_other_layers_c, layer_pattern: "T0 | T1 | T0,T1 ...", sentences,
  unmixed?: {tool_changes, time_s}, extra_tool_changes?, extra_time_s?, estimate_error?: {tool_changes, time_s},
  unmixed_error?}}`. `actual` is read from the finished file; the `unmixed`/`extra_*`/`estimate_error` fields only with
  `mix_compare`. Colours come from the printer's loaded filaments (when `printer` is given), else the project's own,
  else the presets'; they only feed the prediction.
- `POST /v1/slicer/mix/suggest` `{target?: "#RRGGBB", filaments: [{slot, colour}], max_components?: 2|3 (3), fine_layers?: false,
  preview?: {components: [slots], ratio: [..]}}` → `{target, fine_layers, assumption, metric, suggestions: [{components, ratio,
  predicted, delta_e, closeness: {delta_e, band, phrase}, sentence}], preview?: {components, ratio, printed_ratio, predicted,
  closeness?, note?, note_printed?}}`. Nearest first by CIEDE2000 in CIE Lab (the same bands as the colour-match screen,
  `colour_match.py`); always includes the best two- and three-filament mix. With whole layers only the ratios Orca can print are
  tried; fine layers try 5% steps. Pure arithmetic, no Orca, no printer. **The prediction is an approximation and says so**
  (`assumption`): the colours are averaged in proportion to the ratio in linear light (black + white 50:50 = `#BCBCBC`, not
  `#808080`). **With `printer: <id>` of a printer Bambu Studio slices (the H3C)** the suggestions come from Bambu's own MEASURED
  colour recipes, read from the installed Bambu Studio (`Contents/Resources/filament_mixing/ standard_color_recipes.json`: CMYKW
  PLA Palette, CMYW and RYBW PLA Basic; never copied into PrinterPilot, Bambu Studio is AGPL). Each loaded reel is paired with the
  recipe colour it is nearest to (CIEDE2000, one reel per colour, within 50); only recipes whose colours are all paired are
  offered. Then `source: "bambu_recipes"`, `basis` saying so, and each suggestion adds `source`, `recipe: {mode, material,
  colours, measured}` and `reel_difference` (how far each reel is from Bambu's, per component); `predicted` is the colour Bambu
  measured. `note` when `fine_layers` is false (Bambu measured with fine layers). When no recipe can be made with the loaded reels
  (or there is no table) the ordinary prediction is returned with `source: "prediction"` and a `basis` saying why. `404` for an
  unknown printer.
- `POST /v1/slicer/mix/estimate` `{mix: [as on a slice], height_mm? | model_path?, layer_height?: 0.2,
  first_layer_height?, filaments?: 4, machine?: <preset name>, printer?: <id>}` → `{per_mix: [{layers, height_mm,
  layer_height_mm, chosen, whole_layers: {tool_changes, extra_time_s, sentence} | null (gradient), fine_layers: {...}}],
  notes, seconds_per_change, basis, slicing_available, slicing_note?}`. Sentences read like "About 18 extra tool changes,
  roughly 8 more minutes." Tool changes follow Orca's own rule for which filament prints each layer; the seconds per
  change are measured on the Snapmaker U1 (28 s whole layers, 35 s fine layers, from 2.5's own estimate) and the Bambu
  Lab H3C (6.6 s / 7.7 s, from Bambu Studio's own estimate); any other printer gets the count and `extra_time_s: null`
  ("has not been measured"). `slicing_available` follows the printer's own `can_mix` when `printer` is given. It counts the mixed part on its own over
  its full height, so where other colours already change tool in the same layers the real number is lower (measured on
  the owl sign: estimate 18, real 12 at 50:50).

Sending the sliced file to the queue is the existing `POST /v1/queue {path: <result.gcode_path>, prepared_for:
<printer id>}`.

### One object's own settings, and height ranges

OrcaSlicer lets one object on the plate have its own settings (100% infill, more walls) and lets an object carry height
ranges ("from 20 mm to 30 mm use these settings"). The hub does it the way Orca does: it writes a temporary copy of the
model whose project file carries those settings in the form Orca's own "Save project" writes, and slices that copy. The
customer's file is never changed. Code: `hub/printerpilot_hub/slicer/object_settings.py`.

- `POST /v1/slicer/objects` `{model_path, plate?}` → `200 {model, kind, project, objects:[{id, index, name, parts:[{id, name, type, overrides}], overrides:{key: value},
  ranges:[{from_mm, to_mm, overrides}], instances, plates, size_mm}], object_keys, range_keys}`. `object_keys` / `range_keys` are the settings one object / one height range
  may carry, the exact lists a slice is checked against. Read-only. `id` is what a slice request names: the object's id in an Orca/Bambu project, `1` for an STL. `overrides`
  are the settings the object already carries (its parts' own settings are listed on the part, never merged in); `ranges` are its existing height ranges. `size_mm` is `[x, y,
  z]` for an STL and `null` for a 3MF. `plate` keeps only the objects on that plate. A file the hub cannot read is `422 {reason, fix}`.
- `POST /v1/slicer/slice` gains `objects?: [{id, overrides?: {key: value|null}, ranges?: [{from_mm, to_mm,
  overrides: {key: value}}]}]`. An object's `overrides` are laid over the settings it already carries; `null` removes
  one. `ranges`, when sent, REPLACE that object's ranges (`[]` removes them all); left out, the file's ranges stay.
  The job's `request.objects` echoes what was asked and `object_settings: {objects, ranges_written, project}` says what
  was written and where. A slice with `objects` always runs the baseline too, so the plan card's deltas show the cost.
- **Which settings one object may carry is Orca's own split**, read from its `PrintConfig.hpp`
  (`slicer/data/orca-object-keys-v2.5.1.json`, or `-v2.4.2.json` while set back to 2.4.2): an object may carry any print setting Orca keeps per object or per
  region (walls, infill, top and bottom shells, supports, brim, seam, speeds of each line type...); a height range may
  carry the per-region ones plus `layer_height`. Whole-plate settings (skirt, prime tower, print order, travel speed),
  printer and filament settings, a locked setting, a value outside Orca's own limits, an unknown id, a range whose
  `to_mm` is not above `from_mm`, overlapping ranges, and a range that changes nothing are all `422 {reason, fix,
  refused?: [{key, where, reason}]}` before anything is queued, each naming the setting and saying why in a sentence.
- **Every height range carries a layer height.** Orca CRASHES on a range without one (exit 139; measured on 2.4.2 and again on
  2.5.1), so the hub adds one when the request does not: the object's own `layer_height`, else the print preset's.
- **An STL (or a 3MF from another program) is first saved as an Orca project by Orca itself**, with the slice's own
  presets (a project exported without them crashes Orca when sliced, measured). The STL's object `1` is then whatever id
  Orca gave it.

Measured on the real Orca 2.4.2 (two 20 mm cubes on a U1): `sparse_infill_density 100%` and `wall_loops 6` on the second cube
raised its inner-wall extrusion from 247 mm to 1,128 mm of filament and its sparse infill fell from 581 mm to 110 mm; the first
cube's walls were unchanged and its infill total unchanged (727 vs 729 mm, Orca relabels a little of it as solid when the plate
carries two configs). A range of 8 to 14 mm at 100% on one cube turned every layer inside it to solid infill (about 27 mm per
layer, no sparse) and left the layers outside it at about 6.3 mm of sparse infill and none solid. Re-measured: 2.4.2 today gives
inner wall 247 -> 1,128 mm, sparse 544 -> 74 mm, cube 1 689 vs 689 mm, range layers 28.6 mm solid, 5.9 mm sparse outside;
**2.5.1** gives 247 -> 1,128 mm, sparse 609 -> 138 mm, cube 1 757 vs 759 mm, 27 range layers at 29.3 mm solid and none sparse, 6.6
mm sparse outside.

### Painting on the model: supports and seam

"Support here", "never support here", "put the seam here", "never put the seam here", as OrcaSlicer's paint tools do.
Orca keeps painting on each triangle of the mesh (`paint_supports`, `paint_seam`: the same hex-encoded subdivision tree
as `paint_color`; state 1 = enforce, 2 = block). The hub writes the strokes onto a temporary copy of the model as an
Orca project and slices that copy; the customer's file is never changed. Code: `hub/printerpilot_hub/slicer/paint.py`.

- `POST /v1/slicer/objects` gains `paint: {kinds: ["supports", "seam"], modes: ["enforce", "block", "erase"],
  radius_mm: [0.2, 100], max_points: 20000, frame: "plate_mm"}`. A client offers painting only when this is present.
- `POST /v1/slicer/slice` gains `paint?: [{kind, mode, radius_mm, points: [[x, y, z], ...] (or centre), object?}]`.
  Points are PLATE MILLIMETRES, the frame `POST /v1/preview/model` draws in (what the phone's tap converts to). Each
  point is a ball of paint of radius `radius_mm`; a drag is a stroke of many points. Later strokes paint over earlier
  ones; `erase` takes painting off (including the file's own). `object` limits a stroke to one object id. Left out, or
  `[]`: the request is exactly as before. A bad stroke is `422 {reason, fix}` before anything is queued.
- A brush over part of a triangle splits it (four ways, again and again near the brush's edge, down to pieces of a
  quarter of the brush radius, 0.2 to 1 mm), so painting follows the brush, not the mesh.
- **Support painting acts only while support is on** (measured: an enforcer with `enable_support` 0 gives no support).
  With support off, painted "support here" switches it on in the MANUAL form of the chosen style (`normal(manual)` /
  `tree(manual)`): only the painted places get support. With an automatic type, enforcers add support and blockers
  remove it. Blockers alone never switch support on. A needed key that is locked is a `422`. What was set is
  `paint.settings` on the job and is in the slice's overrides, so the plan card shows it.
- An STL or plain 3MF is first saved as an Orca project by Orca, which moves the model and may TURN it (measured: 14 and
  90 degrees). The hub reads each object's turn and shift off its triangles, checks every corner lands, and carries the
  strokes with it; a model Orca reshaped is refused rather than painted in the wrong place.
- The job carries `paint: {strokes, triangles_painted: {supports, seam}, triangles_split, strokes_missed, settings,
  notes}`; `request.paint` echoes the strokes. Painting that touches nothing fails the job in a sentence. A painted slice
  runs the baseline too, so the plan card shows what the painting cost.
- One mesh shared by several copies on the plate is painted once, so every copy carries it (as in Orca).

Measured on the real Orca 2.4.2 (`tests/test_slicer_paint.py`, U1 profiles): a T with two 15 mm overhangs, support on: a blocker
over the outer half of the left wing took the support path under it (5.5 mm or more inside the brush edge) from 1,277 mm to 0, and
the other wing was unchanged; support stops about 2.5 mm inside a blocker's edge. "Support here" on the left wing with support off
gave the left wing support and the right wing none. A 64-sided cylinder, seam `aligned`: Orca put every layer's seam at 281
degrees; a seam enforcer up the +Y side moved it to 90 on 49 of 50 layers. Seam `back` (90 degrees) with a blocker there moved it
to 62. On the user's own `Goblet_Base_Meadow_v3.stl` (78,714 triangles, turned 90 degrees by Orca on export): an enforcer strip up
its +Y side put the outer seam there on 233 of 300 layers, against 0 of 300 unpainted. Re-measured on **2.5.1**: the U1's 2.5.1
print preset defaults to TREE supports (`tree(auto)`, 2.4.2's was `normal(auto)`), so with the preset's own supports the left wing
gets 426 mm (2.4.2: 1,277) and "Support here" switches on `tree(manual)` (1,814 mm under the left wing, none on the right); with
`normal(auto)` named, a blocker still takes the support under it to 0 and leaves the other wing unchanged. Seam `aligned` 301
degrees (2.4.2 today: 284), an enforcer moves it to 90 on 50 of 50 layers, `back` with a blocker 67 degrees (2.4.2 today: 64).

### Painting on the model: colour and fuzzy skin

"Print this part in filament 2" and "fuzzy skin here", as OrcaSlicer's colour and fuzzy-skin painting do: the same
strokes, the same tree, on `paint_color` and `paint_fuzzy_skin`. No new route.

- `POST /v1/slicer/objects`: `paint.kinds` is now `["supports", "seam", "colour", "fuzzy_skin"]` and `paint.kind_modes`
  says which modes each takes (`colour` and `fuzzy_skin`: `enforce`, `erase`; there is no "never fuzzy here"). When the
  request also names the slice's presets (`printer?, vendor?, machine, process, filament`), `paint` carries the colour
  picker: `filament_limit` (how many filaments the printer can print with: one per head, 4 on the U1; 16 with a filament
  changer; 1 on a single-head printer) and `filaments: [{number, colour, name, preset}]`, numbered as Orca numbers them,
  `colour` a hex and `name` the colour in words (`colour_names.py`). Each colour is, in order: the customer's own
  project's colour for that filament, else the colour the printer reports loaded in that head now, else the filament
  preset's, else Orca's default (`#F2754E`). A preset that cannot be resolved gives `filaments_error` (a sentence) instead.
- `POST /v1/slicer/slice`: a colour stroke is `{kind: "colour", mode: "enforce", filament: n, radius_mm, points}` (n from
  1 to 16); `mode: "erase"` puts the object's own filament back. A fuzzy-skin stroke is `{kind: "fuzzy_skin", mode:
  "enforce" | "erase", ...}`. A colour stroke with no `filament`, or a mode the kind does not have, is a `422`.
- **Painting with filament n loads n filaments**: a slice naming fewer gets the last filament named again (same material) and
  `paint.notes` says so; `request.filament` lists what was loaded. More than `filament_limit` is a `422` in words ("prints with
  one filament at a time" on a single-head printer). The painted copy carries one `filament_colour` per filament, by the picker's
  rule (Orca 2.4.2 refuses a project with fewer colours than filaments: exit 251, measured; 2.5.1, measured, still refuses MORE
  filaments than colours with 251 but accepts fewer, filling the missing heads from the project's own filament presets without a
  word, which is why the hub still loads exactly as many), and the job's `paint.filaments` says which colour each filament is.
- **Painted fuzzy skin acts only with `fuzzy_skin` set to `none`** (Orca's "Painted only"). Orca's built-in default,
  `disabled_fuzzy`, ignores painting, and the Snapmaker U1's presets keep that default, so the hub sets `none` (in
  `paint.settings` and the overrides) and says so; a locked `fuzzy_skin` is a `422`. With fuzzy skin already on for the
  outside (`external`, `all`, `allwalls`) the whole outside is fuzzy painted or not, and the note says that.

Measured on the real Orca 2.4.2 (`tests/test_slicer_paint.py`, U1 profiles, one filament chosen): a 20 mm cube with its top
painted filament 2 and a 12 mm patch of its +X side (2 to 14 mm up) painted filament 3 sliced with three filaments (910 / 377 /
164 mm of filament, 93 tool changes): head 2 (T1) printed on 28 layers, all from 14.65 mm up (where the brush met the sides); head
3 (T2) on 62 layers from 2.05 to 14.25 mm, only on the +X half and within 6.04 mm of the patch's middle; unpainted, the cube is
head 1 only. A 10 mm cylinder with fuzzy skin painted up its +Y side: that side's outer wall had 2.9 points per mm scattered 0.13
mm about the axis, the -Y side 1.1 per mm and 0.03 mm; unpainted, neither side has a single fuzzy point. With `disabled_fuzzy` the
painting changed nothing, which is why the hub sets `none`.

### My slicer presets

His own named sets of slicer setting changes, per printer ("Alex PETG strong"). Stored in `my_slicer_presets.json` in the hub's data
directory (mode 0600); a damaged file is `503`, never an empty list. A preset: `{id, name, printer, vendor?, machine?, process?,
filament? (string or list), overrides:{orca key: value}, note?, created_at, updated_at}`. Names are 1-60 characters, whitespace
collapsed, unique per printer ignoring case (`409`). At most 200 presets and 900 overrides each. Every override key must be a
`settable` key in `GET /v1/slicer/schema`, else `422` naming up to 5. Values are kept as sent. Errors are `{reason, fix}`.

- `GET /v1/slicer/my-presets[?printer=<id>]` -> `{presets:[...]}`, most recently updated first. Each preset's `overrides` are read
  for the OrcaSlicer the hub slices with now (added, the move to 2.5.1): a setting OrcaSlicer renamed comes back under its new
  name (upstream's own rename table), an on/off value of a setting that became a choice comes back as that choice
  (`enable_arc_fitting` `1` -> `enabled`), and a setting that OrcaSlicer does not have is left out and said in `setting_notes:
  ["OrcaSlicer 2.5.1 has no setting called Silent mode, so that saved change is not used."]` (absent when there is nothing to
  say). The file on the hub is not rewritten, so the 2.4.2 way-back flag reads it as saved.
- `POST /v1/slicer/my-presets` -> `201 {preset}` (the preset itself).
- `PUT /v1/slicer/my-presets/{id}` partial update of name / vendor / machine / process / filament / overrides / note -> `200 {preset}`; `404` unknown id. `overrides` replaces the whole set.
- `DELETE /v1/slicer/my-presets/{id}` -> `200 {deleted: id}`; `404` unknown id.

A preset made by the route below also carries `source: {kind: "spoolman", id, generated_name, managed_keys}`. It is not
editable through `PUT`, and a `PUT` leaves it in place.

#### A filament preset from a Spoolman spool

`POST /v1/slicer/my-presets/from-spool` `{printer, spool_id}` -> `201` (made) or `200` (refreshed) `{preset, created,
parent: {name, vendor, matched: "brand_and_material"|"generic"|"material_only"}, set: [{key, label, value, from}],
inherited: [{key, label, value}], notes: [sentence], spool: {id, brand, material, name, colour_hex}}`.

A native rebuild of the idea in StodgyWaif's MIT OrcaSlicer plugin (Spoolman inventory to filament presets); none of its
code is used. Code: `hub/printerpilot_hub/slicer/spool_preset.py`.

- **Read-only toward Spoolman and the printer.** The spool is read through Moonraker's Spoolman proxy (a GET of
  `/v1/spool`). The only write is the hub's own `my_slicer_presets.json`.
- **The parent** is one of the Orca system filament profiles `GET /v1/slicer/presets` lists for that printer, of the
  SAME material (`filament_type`, ignoring case and punctuation): the spool's brand first, then a generic profile, then
  any of that material. Ties go to the one sharing most words with Spoolman's filament name ("Silk" picks a silk
  profile), then one not tied to a nozzle size, then the shortest name. `preset.filament` is the parent's name and
  `preset.vendor` the printer's Orca vendor, so applying the preset is the ordinary My presets path.
- **What is set**, each only when Spoolman has it: `filament_colour`, `filament_diameter` (1-3.5 mm), `filament_density`
  (0.5-3 g/cm3), `filament_cost` (the spool's price over its net weight, per kg), `nozzle_temperature` and
  `nozzle_temperature_initial_layer` (150-350 C; the profile's recommended range is widened to hold it), and every
  build plate's bed temperature, first layer and the rest, for each plate the parent prints on. A figure outside those
  ranges is not used and a note says so. Everything else is inherited from the parent; `inherited` lists the
  temperatures, colour, cost, density and diameter it kept.
- **THE BED IS NEVER UNDER 50 C**. A Spoolman bed under 50 is set as 50. With no Spoolman bed figure, any plate temperature the
  parent carries between 1 and 49 (Orca's Cool Plate for PLA is 35) is raised to 50. Both are said in `notes`. A plate temperature
  of 0 is Orca's "not for this plate" and is left alone.
- **The brand** is in the name (`filament_vendor` is not a setting a slice may change).
- **Name**: `"<Brand> <Material> <colour> (spool #<id>)"`, the colour being Spoolman's filament name less the brand and
  material words, else the plain colour name of its hex; cut to 60 characters keeping the spool number.
- **Idempotent by spool.** The same printer + spool again refreshes the ONE preset (`200`, `created: false`): the
  settings this route set last time are replaced by this time's, any setting the customer added is kept, the name is
  refreshed only while it is still the generated one (a renamed preset keeps his name), and a machine or print profile
  he added stays.
- Refusals `{reason, fix}`: `422` no printer / no spool id / Spoolman has no material / no profile of that material for
  this printer; `404` unknown printer or spool; `409` the printer has no Spoolman, or the spool is archived; `409` a
  different preset already has the generated name; `503` Spoolman or the profiles could not be read.

#### Filament profile finder

Find any filament profile the installed OrcaSlicer ships, from EVERY vendor (not only the printer's own), and import it
as a My preset. A native rebuild of the idea in tommasobbianchi's MIT OrcaSlicer plugin `printprofiles`; none of its code
is used and no plugin is run. Code: `hub/printerpilot_hub/slicer/profile_finder.py`.

**Offline and read-only.** The source is Orca's bundled profile folder on the hub's computer (the same `ProfileStore` the
slicer uses). Nothing is fetched from the internet, nothing under Orca is written, nothing is sent to a printer.

`GET /v1/slicer/filament-profiles/search?q=<text>[&printer=<id>][&limit=1-50, default 20]` -> `200 {query, total,
searched: {filaments, vendors, source}, printer?, note?, results: [hit]}`, best first. A hit:

```
{name, brand, material, vendor, vendor_name, profile,          // `profile` + `vendor` are what an import names
 nozzle_c: {first_layer, other_layers, range: [low, high]},
 bed_c: {"<plate>": {first_layer, other_layers}},             // only plates the profile heats (0 = not for that plate)
 density_g_cm3, diameter_mm,
 compatible: true|false|null,     // null without ?printer
 importable: true|false|null,     // false: the slicer has no profile of that material for the printer
 made_for: [printer], variants, also_in: [vendor], notes: [sentence], score}
```

- **Matching** is over brand (`filament_vendor`), material, the profile's name less its `@printer` suffix, and the Orca
  vendor's name. Case and word order do not matter, `+` reads as "plus", and a typo in a word of 4+ letters still
  matches ("polymker"). Every word must match; with nothing found, one unmatched word is forgiven in a query of three or
  more. Best first: words matched exactly, then the hit whose OWN name the query covers best ("polymaker pla pro" is
  Polymaker PLA Pro before PolyLite PLA Pro), then compatible, then the shorter name.
- **One hit per filament.** A vendor's nozzle and printer variants ("@BBL X1C", "@BBL A1 0.2 nozzle") and the same
  filament shipped by several vendors are one hit; `variants` counts them, `also_in` names the other vendors. `profile`
  is the variant that fits the printer (Orca's shared `OrcaFilamentLibrary` first), else the plain one.
- **`compatible`** is Orca's own rule: a variant whose `compatible_printers` is empty (offered for every printer) or names
  one of this printer's machine presets. No bundled 2.4.2 filament uses `compatible_printers_condition`.
- **`notes`** say what an import will do in plain words, e.g. "Made for Bambulab printers (Bambu Lab A1). PrinterPilot
  will adapt it to your Snapmaker U1 ...", and name any plate under 50 C it carries.
- Refusals: `422` no words in `q` or a bad `limit`; `404` unknown printer; `503` the profiles could not be read.

`POST /v1/slicer/my-presets/from-profile` `{printer, profile, vendor?}` -> `201` (made) or `200` (refreshed) `{preset,
created, source: {profile, vendor}, parent: {name, vendor, matched: "as_is"|"brand_and_material"|"generic"|
"material_only"}, copied: [{key, label, value}], adapted: [{key, label, value, why}], kept: [{key, label, value, why}],
notes: [sentence]}`.

- **The parent** is a filament profile Orca already accepts for this printer, so the preset slices: the found profile
  itself when it is `compatible` (`as_is`), else the slicer's own profile of the same material for this printer, chosen
  exactly as for a Spoolman spool (the brand's own first, then generic, then any; see above). `preset.filament` is the
  parent's name and `preset.vendor` the printer's Orca vendor: applying it is the ordinary My presets path.
- **`copied`** (re-parented imports only), each only where it differs from the parent: nozzle temperatures and their
  recommended range, softening and chamber temperature, flow ratio, max volumetric speed, cooling (part fan min/max,
  layer-time slow-down, overhang and bridge fans, first layers without fan), density, diameter, cost, colour, shrinkage,
  soluble/support, and every plate temperature the filament names. A multi-extruder value is taken from its first slot.
- **`kept`** from the printer's profile, with the reason: pressure advance (tuned to the extruder of the printer a
  profile is made for); a max volumetric speed HIGHER than the printer's own profile for that material (capped at the
  printer's); start/end G-code and retraction.
- **THE BED IS NEVER UNDER 50 C**. Every plate temperature from 1 to 49 is set to 50, in `adapted` with the figure it replaced,
  and said in `notes` (Orca ships PLA Cool Plates at 35 C). For a plate the filament marks 0 ("not for this plate") the parent's
  figure is kept, raised to 50 if it is under. An `as_is` import changes nothing else.
- **Name**: the profile's name less its `@printer` suffix, with the brand in front when the name does not already carry
  it ("Polymaker PolyTerra PLA"); at most 60 characters.
- **Idempotent by printer + vendor + profile** (`preset.source = {kind: "orca_profile", id: "<vendor>/<profile>"}`), with
  the same refresh rules as a spool: settings this route set last time are replaced, settings the customer added are
  kept, a name he chose is kept.
- Refusals `{reason, fix}`: `422` no printer / no profile / the slicer has no profile of that material (or none at all)
  for the printer; `404` unknown printer or profile; `409` a different preset already has the name; `503` the profiles
  could not be read; `404` no slicer settings list on this install (as for the other My presets routes).
- **Not built, deliberately**: an online source. Orca's bundled library already carries about 1,240 filaments from 60+
  vendors on the customer's own computer; a web catalogue would add licence, privacy and availability questions for
  a long tail. Worth revisiting only if customers search for filaments the bundle lacks.

### Calibration prints (added, PLAN B4)

OrcaSlicer's Calibration menu, from the phone (`hub/printerpilot_hub/slicer/calibration.py`). Each test is Orca's OWN
bundled model, read at run time from the installed app (`OrcaSlicer.app/Contents/Resources/calib/`, never copied into
this repo), cut to the range asked for and sliced by the ordinary slicer job. The value that changes with height goes in
through Orca's own project files: a per-layer custom G-code (`Metadata/custom_gcode_per_layer.xml`, type 4) for a
temperature or pressure-advance command, a height range (`layer_config_ranges.xml`) for a wall speed, a per-object
`print_flow_ratio` for the flow squares. **Nothing here prints.** The result is a G-code file on the hub; printing it is
the customer's own act through the ordinary routes. No brim unless the customer turns `brim` on.

- `GET /v1/slicer/calibrations?printer=<id>[&filament=][&machine=&process=&vendor=]` -> `{calib_models, tests:[{id, name,
  group, what_it_tells_you, how_to_read, available, why_not?, params:[{key, label, unit, kind: number|integer|choice|bool,
  default, min?, max?, step?, multiple_of?, choices?:[{value, label}], help?}]}], not_offered:[{id, name, why_not}]}`.
  Defaults are worked out for the printer (and the filament when named: the temperature tower's range follows the filament
  type as Orca's dialog does). `available: false` carries the sentence (a Bambu printer gets no pressure-advance tower;
  a missing Orca model says so). `422` without `printer`, `404` unknown printer.
- `POST /v1/slicer/calibrations/{test}` `{printer, filament, machine?, process?, vendor?, params?}` -> `202` and the same job
  shape as `POST /v1/slicer/slice` (poll `GET /v1/slicer/jobs/{id}`, preview with `POST /v1/preview/toolpaths {job}`).
  Without `machine`/`process` the printer's own profile is chosen as the adapt engine chooses it, and `warnings` says what
  was assumed. `request.calibration` carries `{test, name, params, how_to_read, height_mm, layer_height,
  first_layer_height, bands:[{from_mm, to_mm, value, unit, gcode?, setting?:{key, value}}], per_object:{square name:
  {print_flow_ratio}}, notes, verified:{ok, message, evidence}}`: the bands are what the phone labels the preview and the
  reading instructions with. **The finished G-code is checked for the steps before the job is `done`** (each command at
  the first layer of its band, each band's wall speed, each square's flow); a file without them is `failed` with the
  sentence, never `done`. Refusals are `422 {reason, fix}` naming the problem (an impossible range, a tower taller than
  the printer, a printer limit), `404` for an unknown test, and a test in `not_offered` is `422` with its reason.

| id | Orca model | what changes with height |
| --- | --- | --- |
| `temperature_tower` | `temperature_tower.drc` | `M104 S..` at the first layer of each 10 mm block (5 °C a block; scaled with the nozzle) |
| `flow_pass1` / `flow_pass2` | `flowrate-test-pass{1,2}.3mf` | per-square `print_flow_ratio` = 1 + n/100 |
| `flow_yolo` / `flow_yolo_fine` | `Orca-LinearFlow{,_fine}.3mf` | per-square `print_flow_ratio` = (current + n) / current |
| `pressure_advance_tower` | `tower_with_seam.drc` | `SET_PRESSURE_ADVANCE` (Klipper), `M900 K` (Marlin), `M572` (RRF) every 1 mm |
| `max_volumetric_speed` | `SpeedTestStructure.drc` | outer wall speed for (start + step x height) mm³/s, per layer |
| `vfa` | `vfa.drc` | outer wall speed every 5 mm |

Not offered, and why (also in `not_offered`): pressure-advance line and pattern (Orca draws them in its own G-code
generator, there is no model); the retraction tower (retraction length is not a height-range setting, and firmware
retraction needs printer configuration the hub cannot see); input shaping and cornering (they re-program the printer's
motion settings, which outlast the print: printer control, not slicing). Two honest differences from Orca's GUI, both said
in `notes`: the speed tests are one ordinary wall per layer, not a spiral vase (Orca's command line refuses a vase whose
speed changes with height: "The spiral vase mode does not work when an object contains more than one materials"), and the
top layer of a stepped test is held at the ending value rather than one step past it.

## Recordings

(Print rows below also carry `display_name` and `display_detail`; see "What a print is called".)

- `GET /v1/printers/{id}/recordings` → `[ {job_id, file, started_at, ended_at, outcome,
  frames, has_video, flags: [{at, layer, kind: "pause"|"error"|"ai"|"state", text}] } ]`
- `GET /v1/printers/{id}/prints` → what a person means by "a print", newest first. Recording rows above are
  SEGMENTS: the hub closes every open recording when it restarts and opens another seconds later, so one
  long print is several. This folds them back: `[ {print_id, file, started_at, ended_at|null, duration_s,
  state, frames, has_video, flags: [...], segments: [ {job_id, started_at, ended_at|null, frames, outcome} ] } ]`.
  `segments` are in time order; playback of a print must span ALL of them (`/index` and `/frame` still take a
  segment's `job_id`). `print_id` is its first segment's `job_id`. `state` is only what was observed:
  `in_progress` (last segment still open; `ended_at` null and `duration_s` runs to now), `complete` /
  `cancelled` / `error` (the printer reported it), or `not_recorded` (the hub never saw the print end; never
  a guess). Segments merge when same printer + same file, the earlier did not end on a reported state, and
  the gap is <= 15 min. A real reprint is its own print. A print's start is its earliest RETAINED segment: retention prunes segments one at a time, so an old row can start later than the print really did. Read-time only: no recording is changed.
- `GET /v1/recordings/{job_id}/index?from&to` → `[ {at, layer, state, thumb_url, frame_url} ]`
- `GET /v1/recordings/{job_id}/frame/{at}` → JPEG · `/thumb/{at}` → small JPEG
- `GET /v1/cameras/{camera_id}/live` → multipart MJPEG (one upstream connection shared by
  all viewers) · `/snapshot` → JPEG
- `GET /v1/cameras/{camera_id}/saved` → `{at, data_b64}`: the newest picture the hub already holds of this camera (from any
  viewer, or the recorder's newest frame) and when it was taken. It never asks the camera, so it answers when `/live` and
  `/snapshot` cannot. `404` when there is none yet. An app must show `at` and never call it live.
- `GET /v1/cameras/{camera_id}/snapshot` → one JPEG (`image/jpeg`). `404` for an id no printer lists; `503
  {reason, fix}` in plain words when the camera cannot answer (`reason` is safe to show verbatim).
- Recorder: 1 frame / 5 s per camera while printing, 1 fps for 60 s around pause/error/state
  change; SQLite index; stops writing and prunes oldest first when free disk < 12 GB.

## Health

`GET /v1/health` → `{version, uptime_s, drivers:{family: ok|error}, recorder:{writing, free_gb,
used_gb}, kill_switch: bool, queue:{ok, entries, error?}, crashes:{total, crashes, last_received,
failed_writes}}` (`queue.ok` is false when the queue file is damaged). Kill switch file: `~/.claude/kill_switch_printerpilot` (also
honours `~/.claude/kill_switch`): drivers keep read-only status; commands → `503`; recorder stops.

## Crash reports from the phone

The app collects its own crashes, hangs and abnormal exits from **MetricKit** and posts them to this hub.
**Nothing goes to a crash service** — no Sentry, no Crashlytics, no SDK. The iPhone binary has zero
third-party code (`docs/POLICY-LICENCES.md`) and the customer's own Mac is the backend, so their crash data
stays on it. `hub/printerpilot_hub/crashes.py`.

`POST /v1/crashes` ← one report. `{id, kind, occurred_at?, app_version?, build?, os_version?, device?, …}`. `id` is the phone's
SHA-256 of the report's own contents and `kind` is one of `crash` · `hang` · `launch_hang` · `cpu_exception` ·
`disk_write_exception` · `exit_counts` · `ignored_tap`. `ignored_tap` is not MetricKit: the app files it itself when a close
button is tapped again more than a second after its first tap with the screen still open (camera X). It carries `ignored_control`
(a fixed name such as `camera.close`), `ignored_for_ms`, and `breadcrumbs: [{event, ms}]` -- fixed event names and monotonic
milliseconds, no customer data. A hub older than this answers `422` and the phone holds the report until the hub is updated. →
`201 {id, stored: true}` for a new report, **`200 {id, stored: false}` for one already held**.

**A duplicate is a SUCCESS, deliberately.** The phone keeps a report until this hub says 2xx, so a delivery
whose answer was lost in transit gets retried. `id` is the primary key, so the retry stores nothing and still
answers 2xx — which is the only thing that lets the phone stop. Answering `409` would make it retry for ever.

`422` means this hub will never accept that report (no `id`, unknown `kind`, over the 512 KB limit); `503`
means the disk is the problem and later is worth trying. The phone treats **everything that is not 2xx** as
"hold and try again", so the distinction is for the reader, not the retry.

Fields this hub does not recognise are **stored whole**: the hub updates on the customer's schedule, so a
newer app will always post more than an older hub knows about, and dropping it would destroy the only copy.

`GET /v1/crashes?limit=50&kind=crash` → `{crashes: [{id, received_at, occurred_at, kind, app_version, build,
os_version, device, summary}]}`, newest first and **without the bodies**. `summary` is built here, not sent
by the phone, so every row reads the same way whichever build sent it ("NSInvalidArgumentException (build 12)").

`GET /v1/crashes/{id}` → the same row plus `report`, the full stored JSON including the call stack tree for
off-device symbolication. `404` when there is no such report.

`/v1/health` carries `crashes: {total, crashes, last_received, failed_writes}`, so "has the app been
crashing?" needs one call and no report opened.

**What the phone strips before sending.** `MXCrashDiagnosticObjectiveCExceptionReason.arguments` holds the
values substituted into an exception message and `composedMessage` holds that message with them in it. Apple
promises only that a reason "may have some pieces redacted". Both are dropped on the phone; the
unsubstituted `formatString` is sent instead, which names the throw site and carries no runtime value.

## Ask for anything

The customer says what they want; the AI PROPOSES typed choices; the hub checks every one and the customer sees what
changed and can undo it. This is the shape in `hub/printerpilot_hub/ask/__init__.py`. The model never writes geometry,
G-code, a config or a command: it can only choose one id from a closed list, give values for named settings with a declared
type and range, or write prose. Anything outside what was offered is **refused with the reason, never clamped**. Menu-driven
control is complete without any of this; no route here is the only way to do anything.

Every answer here uses the standard error shape `{reason, fix}` in the hub's own words. With no AI set up the answer is
`422` ("No AI is set up on this hub...") and the app keeps working from its menus. A provider that cannot answer
(not signed in, unreachable) is `502` with ITS OWN reason and fix, never a made-up answer. The AI is the customer's own
Claude subscription or their own provider; there is no key-based path in this feature.

- `GET /v1/ask` → `{ai_ready, ai_note, design: {can, cannot: [..]}, slice: {can, cannot}, why: {can, cannot, subjects: [..]}, menus_still_complete: true}`.
  What can and cannot be asked, so a refusal can name what is possible.

### A design from a sentence

`POST /v1/ask/design` `{request, printer?}`. Two typed steps through the seam, neither able to say anything the shape
catalogue does not contain: (1) choose ONE shape id from the catalogue, (2) give values for THAT shape's own declared numbers,
each inside its range. The whole part then goes back through the schema parse (every range plus the shape's own rule, such as
"a 20 mm hole leaves no wall"), is built, and is checked exactly like a hand-made design (bed, walls, base, overhang...).

- `201 {created: true, message, can_undo: true, ...Revision}`: `source: "ai"`, `intent` is the customer's words, and
  `ai: {shape, shape_name, rationale, changes: [{key, label, unit, from, to, why}], dropped, refused}`. `changes` is computed
  from the part (what each number was and became), not from the model's own account.
- `200 {created: false, message, ai}`: a refusal, one plain sentence ending "Nothing was made." Nothing is created.
- **Strict:** if the AI asks for any value the seam must drop (out of range, wrong type, unknown name), the WHOLE design is
  refused. Building at the standard sizes instead would quietly make a different part from the one described.
- Never chosen by the AI: the "draw your own" shapes (a drawn outline is the customer's), several shapes joined, lettering,
  pictures, position and rotation.
- Undo: `POST /v1/ask/design/{id}/discard` → `200 {discarded: id}`, ONLY while the design is exactly what the AI made (one
  revision, `source: "ai"`). Otherwise `409` and the design is kept: once the customer has changed it, it is their work.
- Several designs to choose from: `POST /v1/ask/design/options` `{request, printer?, count? (3-5), answers?}` → `200
  {created: false, message, option_set, kind: "generated", request, printer, bed, bed_note, notes: [..], ai: {route,
  questions, spread, ...}, options: [{n, title, approach, pieces, dimensions_mm, volume_cm3, ready, summary, checks,
  print_time}]}`. Each option was written by the AI as a script, built in the sandbox and passed every check; nothing is a
  design yet. `200 {created: false, message, ai}` when none got through. Slow: 144 to 294 s measured.
  - `GET /v1/ask/design/options/{id}/{n}/model` → the option's STL (`model/stl`), the exact bytes that were checked and that
    choosing stores, so a screen can show each one before it is chosen. Read-only. `404` for a set or number that does not exist,
    `409` once the set has been chosen from or discarded.
  - `POST /v1/ask/design/options/{id}/choose` `{option, printer?}` → `201 {created: true, message, ...Revision}`: that option
    becomes a design (`source: "ai"`, its part is `{ops: [], generated: {script, pieces}}`, so it has no steps to edit one by
    one). The rest of the set is thrown away. `409` if the set is already spent.
  - `POST /v1/ask/design/options/{id}/discard` → `{discarded: id}`: throws the whole set away, nothing stored.
- Asking to change a design that exists is the existing `POST /v1/cad/designs/{id}/revisions` with `{instruction}`. Its `ai`
  now carries the same `changes` list. Undo for it:
- `POST /v1/cad/designs/{id}/revert` `{to: revision, printer?}` → `201 Revision`: a NEW revision with the older one's steps.
  Nothing is deleted, the undo can itself be undone, `404` for a revision that does not exist.

### A change to a slice

Settings the AI may touch are **every setting the app's All settings screen can reach**, read from the same slicer schema (`ask/reach.py`; 750 of the
760 editable print settings in Orca 2.5.1, 626 of 636 in 2.4.2, the other 10 being sets of coordinates such as the bed outline). It may also switch the
machine, print or filament **preset** to another one Orca lists for the customer's printer (`preset:machine|process|filament` in the answer's
`changes`/`edits`). The intent map is NOT a whitelist for an ask; it supplies the plain meaning and the usual range of the settings people ask about
most, as guidance.

Each proposal is checked by the seam (offered key, type, the schema's own min/max or choices), then by `Reach.check_proposals`
(the customer's locks, the setting is reachable, the value is valid, and a reason is given), and the setting must exist in the
chosen profile or the schema must name the preset file it belongs to. A refused edit is listed with its reason; the others still
apply (settings are independent, unlike a design).

**Safety confirmations (`needs_confirmation`).** Two kinds of change are HELD, not refused: a G-code script setting
(`printer_commands`, 16 of them) and `post_process` (`host_commands`). A nozzle temperature above the filament's range was a third
and was CUT: a burnt filament is undone by changing the filament, so it fails the card bar (irreversible AND plausibly a mistake). A
held change is not in `edits` and not in the slice. Each carries `{key, label, from, to, why, sentence, gate: {kind, reason}, edit:
{key, value, why}, confirm: {key, value}}`, and a script also `diff: {added, removed}` (the exact lines). To go ahead, send it again
with `confirmed: [{key, value}]` (send back the `confirm` object as it was given; on `POST /v1/ask/slice` or `POST /v1/slicer/slice`
with the edit in `proposals`). **A yes is bound to the value shown**: a different value for the same key is held again, and a bare
key in `confirmed` is refused with `422`. **`POST /v1/slicer/slice` enforces this itself:** a gated proposal without its `{key,
value}` in `confirmed` is `422` with `needs_confirmation`, so no client can skip the question.

**Seeing and undoing it.** Every applied change comes back in `changes` with a plain `sentence` ("Infill density: 15% to 40%.
because ..."), most important first (the model is told to lead with it; the plan card keeps that order, then lists anything else
that moved as `unexplained`). `ai.undo.restores` is `{key: value it had}` for every changed setting. Nothing is saved: dropping the
changes puts every setting back, and a client that merged them into its own "only what I changed" list removes those keys.

- **The adapt flow has no way to take a yes.** A held change there is listed in `ai.asked.needs_confirmation`, left out of the
  slice, and the message says to ask for it on the Ask screen.
- On the adapt flow (what the app uses): `POST /v1/adapt/apply` gains `request` (the customer's words) and `asked`
  (the typed edits an earlier ask was accepted with, `[{key, value, why}]`, replayed with NO model call and checked again).
  The result's `ai.asked` is `{request, rationale, refused, message, changes: [{key, label, unit, from, to, why}],
  refused_edits: [{key, label, proposed, reason}], edits: [{key, value, why}], presets, needs_confirmation, undo}`, and `changes` gains an `asked` row.
  `slice_job_id` names the slice behind it. **Undo is `asked` with an edit left out** (`[]` for all): the same file sliced
  again. Nothing the AI did is saved anywhere except in that slice. A request with no AI is `422`; an AI that fails during the
  job is a failed job carrying its own sentence. An ask run does not re-ask for the model's automatic adjustments, so a
  before-and-after compares like with like.
- **Prepare without slicing.** `POST /v1/adapt/apply` takes `slice` (boolean, default `true` so older clients keep their numbers; the
  app always sends `false`). With `false` the file is converted and the adapted project written, **no Orca run happens**, and the
  finished job's result has `status: "prepared"`, `ok: true`, `numbers: null`, `gcode_path: null`, `slice_job_id: null`, plus
  `slice_setup`: `{vendor, machine, process, filament: [name per colour], overrides: [{key, value}], arrange}` (a LIST of pairs
  because the phone's decoder rewrites object keys). A prepared job is **not queueable** (`/v1/queue` answers 404 for it): there is no
  G-code. The checks that need a real slice (printed height, several plates, a locked-setting violation, the printer-limits check) run
  when it is sliced. `POST /v1/adapt/jobs/{id}/slice` slices that prepared job exactly as prepared (same presets, same overrides, same
  plate decision, no AI asked again) and answers `202` with a NEW job whose result is an ordinary `ready` one; `404` when the hub no
  longer holds the prepared file (restart, pruned). `colour_map_told: true` marks a `colour_map` the customer made by hand (not a
  suggestion he accepted): only that is remembered, in `slot_colours.json`, for tools the printer cannot describe.
- **Copies / fill the plate.** `POST /v1/adapt/copies` puts N copies of a model on one plate, laid out inside the printer's own bed, and
  **slices nothing and touches no printer**. Body: exactly one of `count` (a whole number, 1 to 400) or `fill: true` ("as many as fit");
  optional `gap_mm` (space between copies, default 8, plus a brim's width on both sides when the project asks for a brim); and either
  `adapt_job` (a file shown PREPARED: the file its later `/slice` uses is swapped for the one with the copies, the job keeps its id, `GET
  /v1/adapt/jobs/{id}` then shows `copies` and the new `adapted_path`, `layout.reason == "copies"` and `slice_setup.arrange == false`, and
  `/v1/preview/model {adapt_job}` draws every copy; `count: 1` puts the plate back as prepared) or `path` + `printer` (any 3MF or STL on the
  hub: a NEW 3MF is written and its `path` returned, the original is never touched). Asking again always starts from the prepared/original
  file, so copies are never multiplied. With no `gap_mm` asked for, copies taller than their narrow side stand their own height apart when the plate has room (so one that falls over cannot reach the next; the headline says so), and the written   project's `printable_area` is this printer's plate, so the slicer does not move the layout. `max_fit` is still the closest   packing. The chat's `slice_model` takes the same through `copies` / `fill_plate`. `200 {placed, max_fit, path, set_size_mm, gap_mm, edge_margin_mm, kept_clear: [words],
  objects_per_copy, bed_mm, headline, filled}`. The bed is the printer's Orca machine profile (`printable_area`, `bed_exclude_area`), else
  the size the printer or catalogue reports; the prime tower is kept clear when the project builds one (`enable_prime_tower` with more than
  one filament). Every copy is the SAME object as the original, so colour assignments, supports and per-object settings are unchanged; a
  Bambu project also gets one `<model_instance>` per copy. A plate written here carries `Metadata/printerpilot_copies.json`, and `POST
  /v1/slicer/slice` then defaults `plate.arrange` to false for it (a caller that sends `arrange` is obeyed). `422 {reason, fix}` in plain
  English when it cannot: too many (`"Only 9 of the 12 copies fit on the U1's 270 x 270 mm bed: one copy is 75 x 75 mm, with 8 mm between
  them."`, with `max_fit: 9`), not even one (`max_fit: 0`), several build plates, a file that cannot be measured, G-code. `404 {reason}` for
  a gone job or unknown printer; a 404 without a reason is a hub without this route. Not known: supports and brims spread by an amount only a
  slice reveals (the engine already retries arranged if a kept layout fails to slice), and the prime tower's depth (reserved as a square).
  **Since the copies are PACKED, not gridded** (`adapt/packing.py`: convex footprints, rotations about Z allowed, nested rows, paired
  half-turns for asymmetric shapes, a greedy edge fill), clear of the printer's priming line (read from its own start G-code) and the
  wrap-check corner when wrap detection is on, as well as the excluded area and prime tower. The answer also carries `layout: [{angle, x, y,
  polygon}]` (front row first; the same order the skip-object numbers use) and `bed: {polygon, size_mm, kept_clear: [{what, polygon}]}`.
- **How many fit on each printer.** `POST /v1/adapt/fits` is READ-ONLY: it writes, slices and sends nothing. Body: `path` (a 3MF or STL on the hub), optional `printers` (ids; default every printer), `gap_mm` (0-100), `scale` (a preview factor 0.05-20; the file is not changed). Or `adapt_job` for a prepared file, answered for the one printer it was prepared for.
  `200 {ok, headline, printers: [{printer_id, name, fits, layout: [{angle, x, y, polygon}], bed: {polygon, size_mm, kept_clear: [{what, polygon}]} | null, kept_clear: [words], gap_mm, edge_margin_mm, estimate: {grams, seconds, basis} | null, long, why_long, suggest, reason}], objects_per_copy, set_size_mm, scale, estimates_from: "evidence"|"prepare",
  estimate_note}`. `headline` is the sentence to show as is ("Fits 36 on the SV08 Max · 9 on the Snapmaker U1 · 9 on the Bambu A1"). `fits` is the count `POST /v1/adapt/copies {fill: true}` would place for the same file, gap and printer (one packer serves both). `bed: null` + `reason` when the hub does not know that printer's plate; `fits: 0` + `reason` when not
  even one fits. `estimate` is given ONLY from evidence: a kept print of this Library model whose labelled objects are this file's objects at this size (within 20% of area), divided by its copies; on another printer only the weight carries over (`seconds: null`). The time is taken only from a plate of several copies: one copy alone prints slower per copy
  (measured: Pocket Cat x1 scaled to 21 said 41 h; the real 21-copy slice said 24 h 14 min), so a single-copy print gives the weight only. Otherwise it is null and `estimate_note` says the time and weight come with Prepare (a slice is never run unasked). `long: true` when the full plate's estimate passes 24 hours or 960 g (one 1 kg reel), with `why_long` in
  words and `suggest`, the most copies that stay under both. The first answer for a big model can take ~10 s (a 190 MB 3MF is read once and remembered); later answers for the same file version are quick. `422 {reason, fix}` for a file that cannot be laid out (several plates, unreadable, not a model); `404` for a gone `adapt_job`.
- **Size vs. how many fit.** Two READ-ONLY routes; nothing is sent to a printer and nothing is kept from the slices. `POST /v1/adapt/size-table {path, printer, scales?, scale?, gap_mm?}` counts how many copies fit at
  each size on that printer's plate (the same packer as `/v1/adapt/fits`: rotation allowed, keep-out zones respected), cached by file content + plate + gap + size: `200 {rows: [{scale, fits, footprint_mm, largest_mm,
  height_mm}], gap_mm, insight, scale, size_mm}`. `scales` defaults to 0.5-1.3 in 0.05 steps plus `scale` (the size now); ask a few at a time to fill a table as the answers arrive. `insight` is one line about the rows
  asked ("Shrinking to 90% fits 8 instead of 5. Growing to 110% still fits 5."). `POST /v1/adapt/size-estimate {path, printer, scale, scales?}` answers AT ONCE with what is known and `state: "running"` while a
  background slice of ONE piece (at `scale` and at 70% of it, or 80%/60% when Orca refuses that size, the printer's own standard profile, PLA) runs through the hub's one-slice gate; ask again with the same body until
  `state` is `"done"` or `"failed"` (then `message` says why). `rows: {"<scale>": {scale, grams, seconds, basis, calibrated, from}}` are PER PIECE (`null` = nothing to go on). The curve is the slicer's own numbers
  through the two sizes as a power law (measured on the Borealis dragon: weight ~ size^2.5, time ~ size^1.85, NOT the size^3 of a volume formula, which is why the mesh-volume estimate that was tried first, 106-150 g
  against a real 36 g for the macaroon, was dropped). It is then corrected against kept prints of the same Library model whose size the hub recorded (`source_scale`): `basis` is `history` (a kept print at exactly that
  size), `calibrated` (curve times a correction from a kept print within 30% of that size), `slicer` (the curve), `rough` (no slice; a kept print scaled with generic exponents) or null. A kept print more than 2x off the
  curve was made with other settings and is not used. A `0.00 g` footer is read as `filament used [cm3]` times the filament density. `accuracy` says in words how far off the slicer was against the customer's own prints.
  A refused slice stays `failed` for 10 minutes (later polls get the same words, not another slice). Slice totals are cached on disk (`size_table_slices.json`). `POST /v1/adapt/copies` takes `scale` (0.05-20, default 1)
  and writes the copies at that size, sitting on the bed, so a row is "Prepare 9 at 90%". Separately, footprints for packing now use EVERY vertex of an item (they used to sample every ~40th on a large mesh, so copies
  packed 18 mm apart could be ~15 mm apart).
- **`colours_used`.** `/v1/adapt/inspect` also gives the filament numbers a 3MF really prints in (`[1]` for a project that
  lists four and uses one); null when it cannot be told, which is never "one".
- **The colour question.** `/v1/adapt/inspect`'s per-printer answer carries `colour_mapping` only where there is a real decision:
  the file has two or more colours, is not painted, the printer reports two or more tools, and the file does not use more colours
  than the printer has (that is the shortfall question). It is `{sources, targets: [{slot, name, colour, type, source, told_at?}],
  suggested: {file colour: tool}, reasons: {file colour: sentence}, basis: matched|file_order, basis_sentence, warnings}`. A target's
  `source` is `tag` (RFID), `printer` (a colour set on its screen), `you_said` or `unknown` (opaque white with no identity is NOT a
  white spool). If any tool is `unknown` the suggestion is the file's own order and `basis` is `file_order`.
- On the slicer directly: `POST /v1/ask/slice` `{request, model_path, printer?|vendor, machine, process, filament, locks?, overrides?,
  job_id?}` → `202 {started: true, job, changes, ai}` (a baseline and a candidate slice; the plan card is the diff with time and
  filament), or `200 {started: false, message, ai}` when nothing could be changed. A bad model is refused before the AI is asked.

### A long chat thread over the relay

`GET /v1/chat/threads/{id}` with no parameters is the whole transcript, as it always was. The relay refuses any answer over about 1 MiB sealed, and a thread only grows (one tool result can
be 200 KB; measured by sealing real threads: about four maximum-size file reads, or about forty 20 KB tool results, is over). So a caller that cannot take it all at once asks
`?paged=1&from=<turn>&measured_from=<n>` and walks it: each page is cut by SIZE (500,000 bytes of JSON, at least one turn), carries `transcript_total`, `measured_total`, and `next_from` then
`next_measured_from` (null when there is no more), and the pages joined are exactly the full thread, none dropped or thinned. **The phone reads a thread only through
`HubAPI.chatThread(id:)`** (`ChatThreadPaging`), which sends `paged=1`, walks `next_from` until it is null and joins the turns (it stops at the last turn: the measurements follow the turns
in the pages and the chat sheet shows none of them). It resumes from the turns it already holds, since a thread only gains turns at the end. It does not offer "Try again" on a `413`, which
is the same size next time.

### Why

`POST /v1/ask/why` `{question, subject}` with `subject` one of `{kind: "print", id: attempt}` (the ledger row),
`{kind: "check", id: design, revision?, printer?}` (the design's check results), `{kind: "slice", id: job}` (the plan card),
`{kind: "setting", key, job_id?}` (the slicer's own description). The hub resolves the subject to FACTS first, then asks the AI to
answer using only those facts and to name which one each statement rests on.

- `200 {answered, answer, based_on: [labels], facts: {subject, title, facts: [{label, value}]}}`: the facts are shown with the
  answer so it can be checked. It changes nothing.
- **No facts, no model call:** `answered: false` with "I have nothing recorded about that, so anything I said would be a
  guess." Prose cannot be proven grounded; that is why this operation can only be wrong in words.
- `404` for a subject that does not exist; `422` for a subject of another kind.

## How was this print, and why did it come out like that

**The photo is the cheap part; the join is the product.** Every competitor's "AI" here points a camera at the bed
mid-print and looks for spaghetti, and one iOS app names a defect from a photo alone. For the ONE print being asked
about, the hub already holds the print record, the sliced file's own header, the slicer settings, the printer's own
configuration and macros, what it watched the printer do, the pace against the estimate and how the file has gone
before. So the answer is "this looks like warping, AND your bed was at 55 where this filament wants 60", with the
exact numbers shown.

### Asking, once, ever

The ask is opened by the hub itself when a print ENDS — and only for an end the printer reported (`complete`,
`error`, a cancel). An attempt closed as `unknown` (the hub restarted, or the printer dropped off the network) opens
nothing: the print may still be running, and asking there would spend its one ask on a fragment.

**Once per print, for ever.** Enforced by `asked.print_key PRIMARY KEY` plus `covers.attempt_id UNIQUE`, not by code
remembering: a second open hits the constraint and returns the existing row. Dismissing is an ANSWER (do not ask again
about this one); there is no "ask me later".

`GET /v1/prints/asks[?order=oldest|newest][&limit=N]` -> `{asks: [...], total, photo_promise}`. Every print nobody has answered.
**Oldest first and 50 rows by default** (older phones); the phone asks `order=newest&limit=200`. `limit` is 1-500 and `total` is
how many are waiting whatever the cap. The default order could not serve a list: with 72 waiting on the user's Mac it returned the
oldest 50 and cut exactly the 22 newest, which a client cannot recover by sorting. Each row also carries `printer_name`, `file`
(the printer's own file name, when the ledger has it), `title`, `body` and `options`, so a list can name a print without a request
per row. This is what answerable-later means: a customer asleep when a print finished finds the question waiting.

`POST /v1/prints/asks/dismiss-older` `{older_than_days: 1..365}` -> `{dismissed, remaining}`. Clears the backlog: every unanswered ask opened
more than N days ago (an ask opens when the print ends) is stored as `dismissed`, exactly what the customer's own "No thanks" writes. Print
records are never touched. `422` for N outside 1..365 or not a whole number. Each `asks` row also carries `display_name` / `display_detail` and, when the recorder can be tied to the print (through the ledger attempt's `recording_id`), `print_id` (fetch its render at `/v1/prints/{print_id}/picture`), `started_at`, `ended_at`, `duration_s` and `end_photo_url` (the newest recorded frame still on disk, e.g. `/v1/recordings/{job}/frame/{at}`). A field that cannot be resolved is omitted, never guessed; `display_name` uses the captured model title when there is one.

`GET /v1/prints/{key}/ask` -> the row plus `{title, body, options: [{id, label}], photo_promise}`. Two shapes, chosen
by the PRINTER's own verdict:

- **finished** — "How did it come out?" / `great`, `ok` ("Mostly fine"), `poor`, `failed` ("It failed").
- **stopped** — "SV08 Max stopped this print at layer 47." / "Want me to work out why, and what to change?" with
  `failed` ("Yes, help me fix it") and `dismissed` ("No thanks"). A print the printer reported as failed is **never**
  asked "how was it?" — we already know. A layer is named only if the printer gave one.

`POST /v1/prints/{key}/answer` `{rating, note?}` -> the row, with `wants_help` true for `poor`/`failed` and
`photo_promise` set for those. `422` for a rating outside `great|ok|poor|failed|dismissed`, listing them. A later
answer replaces an earlier one: it is the customer's own opinion and they may correct it.

`GET /v1/prints/ratings[?printer_id=]` -> `{asked, printers: {id: {counts, dismissed, rated, good_rate}}}`. Worth
collecting with no photo at all. `rated` and `asked` are both reported so nobody reads a rate off three replies as
though it were off three hundred; an UNANSWERED ask is never counted as a good print, and `dismissed` is counted
apart from the opinions because it is an instruction, not a verdict on the print.

### The print identity a rating attaches to

`key` is the **printer's own job id** where there is one, in the same format `ledger/one-print-one-record` writes
(`moonraker:<job id>`, `bambu:<task>:<subtask>`), so the keys agree when that branch lands. Where the printer offers
nothing it is `hub:<attempt id>` and `key_source` says `"hub"` — a fallback is never later read as the printer's own
word. A print with no identity at all is REFUSED rather than keyed on a name-plus-timestamp guess, which would
collide for two prints of one file and silently suppress the second prompt.

### The photo, and where it goes

`POST /v1/prints/{key}/photos` — multipart, one or more parts named `file`. **Several are expected**: one angle
rarely shows a print failure. Up to 6 per print, 20 MB each; `413` for a larger one, `422` for a request with no
photo in it, `404` for a print nobody was asked about.

`photo_promise` is returned by the ask, the answer and the photo routes so the phone can show it verbatim **before
the camera opens**: the photos stay on this Mac next to the print, they go to the AI the customer set up on this hub
only when they ask for a diagnosis (together with the print's settings and their printer's configuration), and
nothing is sent until they ask. It does leave the Mac, so it says so.

**A photo is never required.** The diagnosis runs on the file and the machine alone and says which evidence it had.

### The diagnosis

`POST /v1/prints/{key}/diagnose` `{question?, include_secrets?}` ->
`{answered, causes: [...], cannot_tell, next_step, not_shown, evidence}`.

- `evidence` is `{print, title, looked_at, could_not_see: [{source, what, why}], hidden_values, facts: [{ref, source,
  label, value}]}`. Every fact has a `ref` (`E3`), **so a claim can be checked.**
- Each cause is `{cause, confidence, how_sure, evidence: [{ref, label, quote}], what_to_change}`.
- **A cause that cannot show its working never reaches the customer.** The model must cite each fact by `ref` and
  quote the text it relied on; the hub then checks, with no model involved, that the ref exists in the bundle and
  that the quote really occurs in that fact. A cause failing either check is deleted and listed in `not_shown` with
  the reason. This blocks the two inventions that matter: a cited log line that is not there, and a config value that
  was never read. It does NOT judge whether a real quote supports the conclusion drawn from it.
- `confidence` is `likely` / `possible` / `unsure`, shown as **"Most likely" / "Possible" / "Not sure"** — they are
  different claims. A word outside that list becomes `unsure`: an unrecognised confidence claims LESS, never more.
  At most three causes, best first.
- **"I could not tell" plus a next step beats a confident wrong cause**, and is the wanted answer when the evidence
  does not support one: `causes: []`, `cannot_tell` saying what is missing and `next_step` with one concrete thing
  that would settle it ("print the first layer again and photograph a corner").
- **No facts, no model call** (as `/v1/ask/why`). Prose where structure was asked for is NOT repeated as a
  diagnosis, because it cannot be citation-checked.
- A source that could not be read is NAMED in `could_not_see` and is absent from `looked_at`. **Klipper's own `klippy.log` is
  always among them**: `printer_source` refuses logs on purpose (only line-based config can be checked for credentials line by
  line), so what the printer did comes from what the hub recorded while watching. A fact too long to send in full is shortened
  with a visible marker and that is recorded too — the real `printer.cfg` is 47 KB.
- A photo is turned into TYPED verdicts first (a fixed option list plus a confidence), so it becomes a citable fact
  rather than free interpretation. A model that cannot see images says so; the photo is never answered from the text.
- `422` when no AI is set up on the hub, in the hub's own words. `404` for an unknown print.

**G-code headers are read from BOTH ENDS of a sliced file.** Measured on a real OrcaSlicer 2.4.2 file this hub produced (2,323,256 bytes): the settings
block starts 153 bytes from the END. (Re-measured on 20 mm cubes: on 2.4.2 the block ENDS 21 bytes from the end; on **2.5.1** the print statistics (`;
estimated printing time`, `; filament used [g]`, `; total layers count`, same wording) moved AFTER the settings block, which now ends 328 bytes from the
end. Reading the top alone still finds 1 key of 14; both ends find all 14, and every footer the hub parses is still found.) Reading only the top finds one
key of fourteen and no temperatures, which reads as "the settings were not recorded" when they were right there.

## A printer's own configuration and macros (read-only)

A recovery print on the SV08 Max homed Z in the middle of the print, and explaining why meant reading the printer's macros and,
behind them, the firmware. The assistant can now read a printer's OWN configuration. **Everything in this section is read-only: every
route is a `GET`, the hub sends the printer only `GET`s, and nothing writes a config file, uploads one or sends G-code.** The
printer-safety allowlist is untouched.

`GET /v1/printers/{id}/config` -> `{files: [{path, size, readable, why_not}], count}`. Files of the printer's config folder.
`readable` is true for `.cfg`/`.conf`/`.txt` and for backups (`Macro.cfg.bak-...`, `.moonraker.conf.bkp`); JSON and anything
else is `readable: false` with a reason.

`GET /v1/printers/{id}/config/file?path=printer.cfg[&include_secrets=1]` -> `{path, text, redacted, hidden, note}`.
`path` is a name inside the config folder: no `..`, no leading `/` (`422`), a missing file `404`, a binary or over-256 KB file `422`.

`GET /v1/printers/{id}/config/macros[?include_secrets=1]` -> `{macros: [{name, description, gcode, variables, renamed_from}], count,
redacted, hidden, note}`. The full body of every `gcode_macro` from Klipper's `configfile.settings` (62 on an SV08 Max). Names are as
Klipper reports them (lower case; macro names are case-insensitive). `renamed_from` is the built-in the macro replaces: `resume` with
`renamed_from: "RESUME_BASE"` runs INSTEAD of Klipper's resume and does Klipper's own resume only if its body calls `RESUME_BASE`.

**What a printer that cannot tell you says.** A Bambu has no macros and no readable config: all three routes answer `404` with a
sentence ("A Bambu printer has no macros. Its firmware is closed, so PrinterPilot cannot show how it decided what to do."). Other
drivers without support answer `404` the same way. `502` when the hub is not connected to the printer.

### What is hidden, and how it is never silent

A value is hidden ONLY when its option is NAMED like a credential (`password`, `api_key`, `token`, `secret`, `psk`, `webhook`... see
`redact.py`) AND it has a value (an empty `''` or a template reference like `{one_time_passcode}` is not a value). Everything else,
including lines the filter cannot classify, is sent as it is. Measured on an SV08 Max (7,166 lines across 30
`.cfg`/`.conf`/`.txt` files including every backup): **no credential at all**, so nothing was hidden, `[authorization]` included.
That is deliberate: an earlier fail-closed design would have hidden that header and protected nothing.

- A credential can also sit in a VALUE under an innocent option name, so the value is looked at too: `scheme://user:password@host`
  has its password hidden (the address still reads), `user:pw@host` the same under `url`/`address`/`server`/`broker`..., Apprise-style
  notification links (`tgram://`, `discord://`, `slack://`, `pover://`, `mailto://`...) are hidden whole, and EVERY value inside a
  `[notifier ...]` section is hidden (Moonraker notifiers carry bot tokens). All are still named in `hidden`.
- A credential can also sit in a VALUE under an innocent option name, so the value is looked at too: `scheme://user:password@host`
  has its password hidden (the address still reads), `user:pw@host` the same under `url`/`address`/`server`/`broker`..., Apprise-style
  notification links (`tgram://`, `discord://`, `slack://`, `pover://`, `mailto://`...) are hidden whole, and EVERY value inside a
  `[notifier ...]` section is hidden (Moonraker notifiers carry bot tokens). All are still named in `hidden`.
- `hidden: [{option, where}]` names each hidden option and where it was (`[spoolman]`, `in macro notify`), NEVER the value.
  `note` is the same in a sentence ("I hid the value of 1 setting that looks like a password or key: api_key [spoolman]. ...").
  `null` when nothing was hidden.
- `include_secrets=1` shows them: it is the customer's printer and their choice. The assistant is sent them only if the ask says so
  (`include_secrets: true`). The app keeps these two apart: one switch shows values on screen, a second, separate switch (off whenever display is off) lets the assistant see them. The app keeps these two apart: one switch shows values on screen, a second, separate switch (off whenever display is off) lets the assistant see them.
- If the filter itself fails (a bug), NOTHING is returned: `502` "The password filter failed on that file, so PrinterPilot did not
  read it. Nothing was sent anywhere." No raw text appears in any error or log.

## A maker's open-source firmware, on the customer's permission

Snapmaker's `u1-klipper` and `u1-moonraker` and Sovol's `Sovol3d/klipper` are GPL-3.0 and public (checked on GitHub). **Nothing is
fetched automatically and nothing is bundled.** The assistant says which repository and file it would want, the customer allows
it, and then the hub downloads that one file.

`GET /v1/printers/{id}/source` -> `{repos: [{id, name, url, license, what}], downloaded: [{repo, revision, path}], note}`. The
repositories that bear on this printer, chosen by its make (none for a Bambu). Downloads NOTHING.

`GET /v1/printers/{id}/source/file?repo=&path=[&ref=]` -> the file, ONLY if already downloaded; otherwise `404` "That file has not
been downloaded." Never downloads.

`POST /v1/printers/{id}/source/fetch` `{repo, path, ref?}` -> `{repo, repository, revision, path, text, license, url, downloaded_now}`.
This call IS the customer's permission. One file, from a repository that belongs to THIS printer (`422` otherwise), a plain path
(no `..`), text under 512 KB. The branch is resolved to a commit and the file is fetched at that commit, so the answer can name "a
file in a repository at a revision". Cached by repository, revision and path under the hub's data folder; a second request for the
same file makes no download (the branch lookup is remembered for 24 h). Only `api.github.com` and `raw.githubusercontent.com`.
Not verified: that the head of a branch is the revision running on a given printer, nor that `Sovol3d/klipper` is the fork a given Sovol runs (the repository's description says so, and the assistant is told); the answer says which revision it read.

### Asking about it

`POST /v1/ask/why` accepts `subject: {kind: "printer", printer: id, source?: [{repo, path}], include_secrets?: true}`. The hub
reads the macros (through the filter), selects the ones that bear on the question (named in it; the pause / resume / cancel /
recovery family for a stopping-or-restarting question; whatever the print's recorded commands or an optional `gcode` called; and
what those call, to depth 2; at most 12), and puts only those in front of the model. The facts list says which were used
(`macros read from the printer ...` with why each was picked, then one `macro NAME` fact per body), what was hidden by name, any
macro selected but too long to send, a note for each macro that replaces a Klipper built-in (which was NOT read), and which vendor
files were read (`vendor source Repo@abc1234 path`). The model is told to cite each macro by exact name and each file by
repository, path and revision, to say when something was not read rather than reason from how Klipper usually behaves, and to name
the repository and file it would want from the downloadable list. `source` names only files ALREADY downloaded; a question never
downloads anything. A `print` subject adds the macros only when its question is about stopping or restarting (or an optional
`gcode` is supplied). When the macros cannot be read, `answered: false` and the hub's own sentence says so and the model is not
asked.

## AI sign-in (which Claude, and signing in from the phone)

Ported from Owlka's `claude_login.rs`; the hub-side code is `llm/claude_login.py`. Identity comes from
`claude auth status --json` and nothing else, so it is an email and a plan, never a hash. A Mac can hold several
Claude sign-ins (one per config directory) and the hub uses the first that answers, so the app must be able to
say which one, and say so plainly when it is not the Mac's standard one. No terminal command is ever needed.

- `GET /v1/llm/claude/accounts` -> `{installed, in_use, headline, notice, sign_in_pending, sign_ins:[...]}`.
  `headline` is ready to show ("Signed in as alex@example.org (Max plan)"). `notice` is non-null when something needs
  saying in words: the hub is using a sign-in that is not the standard one, or none works. `in_use` is a sign-in
  `id` or null. Each sign-in: `{id, where, folder, is_standard, in_use, signed_in, readable, email, plan,
  auth_method, label}`. `id` is `"default"` (the hub environment's own) or a folder path from this list. `email` and
  `plan` are null when signed out or when the CLI reports none (a Console account has no email; `label` says so).
  `readable: false` means the CLI could not be asked, which is NOT the same as signed out.
- `POST /v1/llm/claude/login/start` `{sign_in?}` (omitted = `"default"`) -> `{status:"started", url}` where `url` is
  the Claude sign-in page to open on the phone, or `{status:"already_signed_in", account:{signed_in,email,plan,
  auth_method}}`. The customer approves in the phone's browser, which shows a code. `422` unknown sign-in,
  `409` Claude not installed, `503` the CLI would not start.
- `POST /v1/llm/claude/login/complete` `{code}` -> `200 {ok:true, account, ...accounts payload}` or
  `422 {ok:false, error}` (`error` is plain English). The code goes to the same process that made the link, so a
  hub restart between the two steps means starting again. One sign-in is parked at a time; a new start replaces it.
- `POST /v1/llm/claude/use` `{sign_in}` -> the accounts payload, with that sign-in now in use. `409` if it is
  signed out, `422` if it is not one of the listed sign-ins. The choice is saved (`claude_signin.json` in the hub's config
  folder, as the account's email plus the folder it was in) and survives a hub restart. Signing in from the phone
  also saves it. If the chosen account is later signed out or gone, the hub falls back to the first sign-in that
  works and `notice` says so, naming WHICH of the two happened: "that sign-in is signed out", or "that sign-in is no
  longer in that place" when the folder has since been taken by a different, signed-in account. It does NOT forget the
  choice, so signing back in returns the hub to it.
- The link and the code are the only secrets here. Neither is logged or echoed in an error. `claude_signin.json` holds
  an email and a folder path, nothing else, and is written `0600`.

## Meshy (make a model on the customer's OWN Meshy subscription)

The key is the customer's, the credits are the customer's, and the hub only carries the request. Hub code: `meshy.py` (the job and the
Keychain key) and `meshcheck.py` (will the model print). The app: Settings > Meshy to paste the key, and the Make tab's "Use your
Meshy account" row, which is tappable only while `GET /v1/meshy/key` says `stored: true`.

**What the hub does with Meshy** (read from docs.meshy.ai; **not yet run against the real service**, because no key was available
when this was built): `GET /openapi/v1/balance` to check a key (spends nothing), `POST /openapi/v2/text-to-3d`
`{"mode":"preview","prompt":...,"target_formats":["stl","3mf"],"auto_size":true}` to start (answer `{"result": "<task id>"}`), then
`GET /openapi/v2/text-to-3d/{id}` until `status` is `SUCCEEDED`, `FAILED` or `CANCELED`. **Preview only, no refine step:** a refine
adds colour and texture, which a print cannot use, and it costs more credits. `auto_size` asks Meshy for a real-world height and a
flat bottom, which is what a print needs. The key goes to `api.meshy.ai` only, never to the signed download link.

- **The key.** Stored in the Mac's Keychain (service `printerpilot-meshy`). It is entered on the phone and arrives over the hub's
  authenticated connection; it is never written to a file, a log, a job record, an error or a response. Nothing returns it.
  - `GET /v1/meshy/key` -> `200 {"stored": false}` (or `true`).
  - `PUT /v1/meshy/key` `{"key": "..."}` -> `200 {"stored": true, "credits": 1000}` (`credits` is Meshy's own balance, or `null`
    if Meshy did not say). **The key is stored only if Meshy accepts it.** Meshy refusing it is `422
    {"reason": "Meshy did not accept your API key.", "fix": "...", "meshy_said": "Unauthorized"}`; nothing is stored. Blank or
    malformed is `422`. Meshy unreachable is `502`.
  - `DELETE /v1/meshy/key` -> `200 {"stored": false}` (also when there was none).
- **Making a model.** The hub drives the whole job so the phone can be closed.
  - `POST /v1/meshy/generate` `{"prompt": "...", "printer": "<id>"?}` -> `202` with the job and `Location: /v1/meshy/jobs/{id}`.
    The prompt is trimmed; blank, or over 800 characters (Meshy's limit), is `422`. `printer` is optional and names the printer
    whose bed the model is checked against; an unknown one is `404`. **No key stored is `409`.** A prompt that is already
    being made returns THAT job with `200` instead of starting (and paying for) a second.
  - `GET /v1/meshy/jobs/{id}` -> `200` job, or `404 {reason, fix, meshy_said}` for an unknown id.
  - `GET /v1/meshy/jobs` -> `200 {"jobs": [job]}`, newest first, the last 50. The app uses it to find a job still running when
    the sheet is opened again.
  - **Job:** `{id, state, stage, message, prompt, progress, credits, elapsed_s, created_at, updated_at, meshy_task_id,
    library_id, printability, error}`.
    - `state`: `running` | `done` | `failed`. `stage`: `starting` | `queued` | `generating` | `downloading` | `checking` | `done`
      | `failed`. `message` is a sentence for the screen as it stands (it changes as Meshy reports, e.g. "Waiting in Meshy's 
      queue (2 ahead of yours)." and "Meshy is building the 3D shape, 40% done. This takes a few minutes; you can leave this
      screen."). `progress` is Meshy's own percentage, or `null`. `credits` is what Meshy says the task cost, once known.
    - `meshy_task_id` is saved the moment Meshy returns it, because from then on the customer has paid and the id is the way
      back. **Job records are kept on disk** (`<data>/meshy/jobs.json`, no key in them): a hub restart mid-job resumes polling the
      same task rather than creating another. A job saved before Meshy confirmed a task is failed with where to look.
    - `printability` (when `done`): the CAD engine's shape, `{ready, checks: [{check, status, sentence, measurement}], summary,
      measured: {size_mm, triangles, volume_cm3} | null, bed: {...} | null, bed_note?}`. `status` is `pass` | `warn` | `fail` |
      `unknown`. Checks: `watertight` (or `solid`), `facing`, `one_piece`, `scale`, `bed`, `walls`, `base`, `overhang`.
      **`walls` is ALWAYS `unknown`**: the CAD engine measures thickness with its kernel, and an imported mesh has none, so
      the hub says it cannot measure it, and `summary` never says "it should print well". `ready` is true only when no check
      failed AND the bed was known; `ready: false` with no `fail` means "could not fit the bed" (no printer named), not
      "broken". When the file could not be read at all the model is STILL added to the Library and `printability` is
      `{ready: false, checks: [], summary: "I could not check whether this will print. <why>", ...}`.
    - `error` (when `failed`): `{reason, fix, meshy_said}`. `reason` and `fix` are the hub's sentences; **`meshy_said` is Meshy's
      own words, unchanged** (the HTTP error body's `message`, or a failed task's `task_error.message`), `""` when Meshy said
      nothing. The hub never rewrites it and never writes a sentence for Meshy. **402 is "Insufficient credits on your Meshy
      account."** with Meshy's own line in `meshy_said`. An HTTP status the hub does not know is "Meshy answered with something
      the hub did not expect (HTTP n)." with `meshy_said` as Meshy gave it or empty.
    - A job gives up after 30 minutes, naming the Meshy task id. A dropped connection or a 5xx while polling is retried (six in a
      row); a 401, 402 or 404 from Meshy ends the job at once.
  - **Library.** A finished model is added through `LibraryStore.add`, the one implementation behind `POST /v1/library/models`,
    so de-duplication and attribution are the same: `client_id` is `meshy-<task id>`, `source_site` is `"Meshy"`, the title is
    the prompt (trimmed to 60 characters), and the file is the STL (the 3MF if no STL came back). `library_id` is the Library
    `id`. It is added even when the check says it will not print: the customer paid for it.
- **Statuses.** The hub never answers `401` for something Meshy refused (a `401` from the hub means the phone is not paired, and
  the app would send the customer to re-pair); Meshy's 401 is `422`, its 400 is `422`, its 402 is `402` (a failed job says it in `error`), its 429 is `429` with the wait in `fix`, and its 5xx or an unreadable reply is `502`.
- **Relay.** Every call is small JSON, so all of them work over the relay; the key travels inside its end-to-end envelope.

## Design (CAD)

Drawing a part is driven by chat, and the model never writes code we run. It (or the app's chat layer) produces a
**part description**: a typed list of steps from a fixed vocabulary, each field ranged. The hub's own code builds it
with a pinned CAD kernel (build123d 0.13.0, in a worker process), checks it against a printer and the slicer, and
stores every change as a new immutable revision (the bundle in `SPEC-PROJECT-DOCUMENT.md`). Nothing here talks to a
printer. Errors have the usual shape `{reason, fix, ...}` in plain English; a refusal that has several causes adds
`problems: [{path, reason}]`.

Without the kernel set up every route that builds returns `503 {reason, fix}` in plain words (never a command): "The design
tools are not set up on this Mac yet. Opening the PrinterPilot Hub app again finishes setting them up." The kernel arrives WITH
the Mac installer (`docs/KERNEL-PACK.md`): nothing is fetched at run time, so there is no progress to report. A kernel
of another version is refused the same way (it is pinned, not tracked). `GET /v1/health` carries
`cad: {ok, kernel, pinned, designs, install}` where `install` is the object below.

- `GET /v1/cad/kernel` -> `{ready, state, message, source}`. `state` is one of `ready` (`source` `pack` = placed by the installer,
  or `hand`), `missing`, `outdated`, `damaged`, `unsupported` (not an Apple-silicon Mac) or `blocked` (a hand-made engine that will
  not start; never touched). `message` is a sentence for a customer. There is no install route: the hub has nothing to install
  from, and the installer app repairs a missing or damaged kernel when it is opened again.

### The part description

```
{ schema: 1, name, description?, ops: [ Step ], ...unknown keys are kept verbatim }
Step = { id: "lower_case_slug", op, ...fields }   // an unknown op, or an unknown field, is refused
```

Millimetres and degrees. X is left to right, Y is front to back, Z is up. `at` is where a shape's **bottom centre**
sits. "front" is the side facing you, "back" the far side. Steps run in order; `mode: "cut"` takes material away; the
first step must add. `GET /v1/cad/vocabulary` serves every step with its fields, ranges and plain-English names.

| op | what | fields (required first) |
| --- | --- | --- |
| `box` | a box | size[3], at, rotate_z, corner_radius, mode |
| `cylinder` | a cylinder | diameter, height, at, mode |
| `prism` | a flat outline stood up | profile {polygon points / regular_polygon sides+diameter / rounded_rect width+depth+radius}, height, at, rotate_z, mode |
| `tray` | walled box, open top | size[3], wall, floor, corner_radius, at, rotate_z |
| `pot` | tube with a floor (floor 0 = open) | outer_diameter, height, wall, floor, sides (0 round, 3-12), at, rotate_z |
| `divider` | a wall | length, thickness, height, at, rotate_z |
| `fillet` / `chamfer` | round / bevel | edges (vertical, top, bottom, all), radius / length |
| `emboss_text` | raised or engraved lettering | text (60 characters), size, depth, face, mode (raised, engraved), offset[2] |
| `emboss_image` | a raised or engraved picture | asset (sha256 from the assets route), width, depth, face, mode, offset[2], threshold, invert |
| `shape` | any entry of the shape catalogue (below) | kind (a catalogue id), params {that entry's own settings}, at, rotate_z, mode |
| `repeat_row` | copies in a row | copies (2-100, counting the first), step[3] (distance from one copy to the next) |
| `repeat_circle` | copies around a circle | copies (2-100, counting the first), centre_x, centre_y (the circle is the one the first copy sits on; each copy turns with it) |
| `mirror` | a mirrored copy, joined to the part | across (left and right, front and back, top and bottom), position (0 is the middle) |
| `hollow` | the part hollowed to a wall | wall, open_side (top, bottom, front, back, left, right: the largest flat face looking that way) |
| `mesh` | a model you already have (FIRST step only) | model (sha256 of an STL/3MF stored with the design), name (its name, a label), at, rotate_z, scale (0.05-20, about its bottom centre) |
| `hole` | a standard screw hole drilled in from a side | size (M2, M2.5, M3, M4, M5, M6, M8), fit (screw passes through, screw cuts its own thread, heat-set insert, nut trap, printed thread), head (none, socket-cap counterbore, countersunk (90°)), depth (0 = right through; for an insert, its own depth), face, offset[2] |
| `logo` | a multicolour logo, one part per colour (the ONLY step) | asset (an SVG, or a PNG of a few flat colours), width (10-300), base (backing thickness 0-10, default 1.2; 0 = none), height (colour layer 0.2-10, default 0.6), mode (inlay, raised; default inlay), max_colours (1-16, default 4), merge (0-50, default 10), base_colour (1-16, default 1), heads (text: `auto` or head numbers in colour order, `2,1,4`) |

**Starting from a model (`mesh`).** Made by `POST /v1/cad/designs {from_model}` (below), which copies the Library file into the
design. The kernel cannot hold a customer's mesh as a solid in useful time, so from that step on the part is a MESH and each later
step is done to it with manifold3d (`builder._build_on_mesh`): shapes (box, cylinder, prism, tray, pot, divider, `shape`) are
drawn by the kernel as usual and then joined or cut, so a hole is a cylinder with `mode: "cut"`; `repeat_row`/`repeat_circle`
repeat that shape; `mirror` mirrors the whole mesh; `emboss_text`/`emboss_image` go on the named side, at the middle of the
model's bounding box on that side shifted by `offset`, on the surface found by looking straight in (raised lettering has a flat
top `depth` above that point and reaches down into the model; at least 98.5% of it must be over the model, within 3 mm of the
point's level, with 0.6 mm of solid behind it, or the step is refused in words). `fillet`, `chamfer` and `hollow` after a `mesh`
are REFUSED by the schema ("a mesh has no edges or faces to pick"). The vocabulary marks the step `starts_from_model: true,
first_only: true, not_after: [...]`. A model over 600,000 triangles is refused. A 3MF's parts are joined and its colours are NOT
kept (a design is one colour); the revision's `notes` says so. Such a revision has `stl`, `3mf` and `glb` but no `step`
(`export?format=step` is `404` with the reason in words). Without the mesh tools in the CAD environment the build is `503` "not
set up".

**A multicolour logo (`logo`).** A native rebuild of the idea in opoeta's MIT OrcaSlicer plugin (split a multicolour SVG into
aligned parts); none of its code is used or run. The picture becomes ONE PART PER COLOUR, all in one frame (the logo's middle at x
= y = 0, y up as the picture is seen), in one 3MF object whose parts each carry their own extruder, so it slices as it is on a
multi-head printer (the Snapmaker U1 has four).
- **Colours.** An SVG's fills and line strokes (a line becomes the band its `stroke-width` draws; see-through colours are
  taken as they look on white), or a PNG reduced to flat colours: transparent pixels are no material; a colour must cover
  0.2% of the picture to count; anti-aliased edge pixels take their neighbours' colour, and a one-pixel line or dot is
  given its neighbours' colour too, so an edge never prints as a hairline of a third colour. Shades within `merge`
  (CIEDE2000) are one colour, represented by the commonest shade, never an average. Past `max_colours` the smallest are
  printed in the nearest kept colour and `notes` says so. Colours are numbered by area, largest first.
- **Overlap.** What a later SVG shape paints over is taken out of the earlier one, as the picture is drawn; neighbouring
  PNG colours give a shared sliver to the smaller colour. The kernel then refuses (422, in words) any two parts sharing
  more than 0.001 mm³, so no part is ever written inside another.
- **Smallest feature.** A 0.4 mm nozzle cannot print anything narrower than about 0.8 mm (two lines). A patch narrower
  than that everywhere, or smaller than a 0.8 mm square, is dropped and counted; `notes` always states the 0.8 mm limit.
- **Shape.** `base` > 0: a backing in colour `base_colour` covering the logo's whole outline. `mode: "inlay"`: the other
  colours are let into the top, `height` deep, flush (the backing is `base + height` thick with them subtracted).
  `mode: "raised"`: they stand `height` above a `base`-thick backing. `base: 0`: every colour is a part `height` thick, side by
  side (`logo.mode` reads `side by side`); with no backing, colours that do not touch are separate pieces, which the
  `one_piece` check reports.
- **Heads.** `heads: "auto"` puts each colour on the head whose loaded reel is nearest (CIEDE2000), one colour per head where
  there are enough, choosing the assignment with the least total distance WEIGHTED BY AREA (a backing's near miss shows more
  than a stripe's). The reels are the named printer's `materials` as it last reported them (read only; nothing is sent to
  the printer) and are kept on the revision record as `heads_seen`. No printer: colour 1 on head 1 and so on, said in words.
  `heads: "2,1,4"` (one number per colour, in colour order) is the customer's own choice and wins. Changing it is a new
  revision: `{change: {type: "set", values: {"logo.heads": "2,1,4"}}}`.
- **The step is the whole design**: `first_only: true, only_step: true` in the vocabulary, and any other step beside it is
  refused in words. An app with only the generic step form makes a logo by creating a design, uploading the picture to it
  (`POST .../assets`), then `{change: {type: "replace", ops: [{id: "logo", op: "logo", asset, width}]}}`.
- **Files.** `3mf` is Orca's own project layout (parts in `3D/Objects/logo_parts.model`, a `<plate>`, and a minimal `Metadata/project_settings.config` naming one filament colour
  per extruder): measured on the Orca 2.4.2 command line, a plain multi-part 3MF is read as "another vendor's" and EVERY part prints from filament 1; as a project without those
  six settings it crashes (2.5.1, measured: no crash without those settings, and a plain 3MF that names each part's extruder keeps them; the hub's own project form slices the same
  on both). It declares as many filaments as the printer has heads (when one was named), else as many as the logo has colours; a head the logo does not use carries the colour of
  the reel on it (else the logo's last colour), so the print-start colour check does not warn about it. Sliced DIRECTLY by the runner, the slice must load exactly as many
  filaments as the file declares (Orca exits 251 otherwise); the Make / adapt flow maps a project's filaments to the printer itself, so that is only a concern for a hand-made
  slice. `stl` is all colours joined (a single-colour print of the outline); `step` and `glb` keep the parts, coloured. Every `Revision` of a logo carries `logo: {source, mode,
  min_feature_mm, dropped: {count, area_mm2}, colours: [LogoColour], parts: [{name, colour, hex, role, extruder, volume_mm3}], notes}`.

```
LogoColour { colour (1 = most area), hex, extruder (= head, counted from 1), head, area_mm2, role: "backing"|"colour", far,
             reel: {hex, type, name} | null, match: {delta_e, band, phrase} | null,
             how: "nearest loaded"|"shared"|"chosen"|"unchecked", words }
```

`far` is true when the reel a colour is put on is a visibly different colour (CIEDE2000 over 25), and `words` then says so
("which is a different colour (nothing loaded is close)") instead of `colour_match`'s band phrase, which was written for a
slicer's nominal colour against a reel of that colour and would call pink on a blue reel "a different shade".

- `GET /v1/cad/designs/{id}/revisions/{rev}/colours?printer=` → `{design, revision, colours: [LogoColour], parts, notes,
  min_feature_mm, change_with}`; with `printer`, also `now: [LogoColour]` (where each colour would go on that printer's reels
  NOW), `differs` (true when that is not what the file was built with) and `now_note` (why `now` is null: the printer has not
  said what is loaded). `422` for a design that is not a logo, `404` for an unknown printer.

**A printed thread (`hole` with `fit: "printed thread"`).** A real ISO metric thread modelled into the hole, so a steel bolt or a
printed `threaded_post` (below) screws straight in with no insert and no tap. M5, M6 and M8 only, at ISO coarse pitch (0.8, 1.0,
1.25 mm); M4 and below are refused in words naming "screw cuts its own thread" and "heat-set insert", because a 0.4 mm nozzle
cannot form a finer pitch reliably. The groove is the catalogue bolt's own 60 degree thread grown 0.2 mm all round (the catalogue
nut's fit), with a 45 degree lead-in at the mouth from one thread depth outside the groove down to the crests. `head` must be
`none`. `depth` 0 threads right through the part, measured along the hole's line (a line that crosses a gap is refused: give a
depth); otherwise the thread is that deep, with a flat floor. Refused in words: fewer than three full turns below the lead-in (M5
3.4 mm, M6 4.3 mm, M8 5.3 mm minimum), and more thread than the kernel builds in seconds (40 turns, or turns x size over 500: M5
29.2 mm, M6 37 mm, M8 46.7 mm maximum). The groove's volume lies between the self-tap pilot's and the clearance hole's. Works on a
design that starts from a `mesh` too, and "copies" repeat it.

`repeat_row` / `repeat_circle` copy **the step directly before them**, which must be a shape step (box, cylinder, prism, tray,
pot, divider, shape), with its mode: copies of a cut cut, copies of an add add. A cut copy that misses the part is refused
by number rather than dropped. `mirror` and `hollow` act on everything built so far. None of the four can be the first step.
Adding these steps did not change `schema` (still 1): a hub that does not know a step refuses it by name.

`face` is front, back, left, right or top: the largest flat face looking that way (a side turned up to 60 degrees
counts). Lettering must sit wholly on that face; if part of it would hang over an edge the step is refused with the
share that would be supported. Words and pictures come from the customer and are never edited by the AI.

### The shape catalogue (starting points)

A structured library of things to start from: 90 entries in ten categories (basic solids, draw your own, flat shapes,
polyhedra and gems, vases and bowls, containers, everyday and decorative, mechanical parts, electronics and enclosures,
bars and rails). It is DATA, declared in `hub/printerpilot_hub/cad/shapes/` with a builder behind each entry, and the app
draws its picker and its settings screens from it and from nothing else, so adding a shape on the hub needs no app change.

- `GET /v1/cad/shapes` (needs no kernel) →
  `{version, units, categories: [{id, name, blurb, symbol, count}], shapes: [Shape]}` in the order a beginner should see them.
  `version` changes whenever anything in the catalogue does; the app keys its cache to it.
  ```
  Shape = { id, name, category, blurb, keywords, params: [Param] }
  Param = { name, kind: "num"|"int"|"bool"|"choice"|"points", label, unit: "mm"|"degrees"|"%"|"", default,
            min, max, step,                                  // num and int
            choices: [{value, label}],                       // choice
            min_points, max_points, extent, drawing,         // points: drawing is closed | smooth | open | profile
            help?, group?, when?: {param, equals} }          // `when`: only matters while that setting has that value
  ```
  Every default builds a part that passes the checks (the one exception, a thread's crest and a cone's rim, is named in
  `test_cad_shapes_build.py`), and every entry is built at its defaults and at the extremes of its ranges by the same test.
- `threaded_post` (mechanical) is the male half of a printed thread: `size` (`m5`, `m6`, `m8`), `thread_length`, and an optional
  round base (`base_diameter`, `base_height`, 0 for none). Its thread is the catalogue's own at nominal size with a 45 degree
  chamfer at the tip, so it turns in a `hole` step's "printed thread" of the same size with 0.2 mm all round.
- The step: `{id, op: "shape", kind, params: {...}, at?, rotate_z?, mode?}`. Missing settings take their defaults. A
  setting out of range, an unknown setting, or a combination the shape cannot take (`"a 20 mm hole leaves no wall"`) is
  refused with a plain sentence naming the shape and the number; nothing is clamped. `params` are editable by name:
  `{"type": "set", "values": {"body.params.teeth": 30}}`. Which shape a step is cannot be changed.
- `POST /v1/cad/preview` `{kind, params}` → `200 model/stl` (binary, at most 300 KB, with `X-Size-Mm` and `X-Volume-Cm3` headers)
  or the refusal above (`422 {reason, problems}`), `404` for an unknown shape. A light mesh for the live view while a number is
  dragged: nothing is saved or measured, so it is a picture, not a verdict. Over the relay the body arrives wrapped as
  `{content_type, data_b64}` like a camera picture and carries no headers, so a client measures the mesh itself. **A whole step
  list:** `{part: {schema, name, ops}, design?}` previews every step at once, built but not saved, for the live view while a
  design's steps are edited. `design` lends that design's uploaded pictures to an emboss-a-picture step (`404` if there is no such
  design). A step that cannot be built is `422 {reason, step}` naming the step's id; a step that fails its checks is `422 {reason,
  problems: [{path: "ops[i].field", reason}]}`.
- `POST /v1/cad/mesh` `{op: "cut"|"add", base: {model: <Library id>}, tool, at?, rest_on?, base_scale?, tool_scale?, name?}`
  -> `201 {model, summary, notes, editable: false, kind: "mesh", mesh_note, measured}`. Cuts into, or adds onto, a model the
  customer already has as an STL or 3MF. `tool` is a shape `{shape: "cylinder"|"box"|"sphere", diameter_mm | width_mm,
  depth_mm, height_mm, through?, axis?}` or another model `{model: <id>}` or a CAD design `{design: <id>, revision?}`. `at` is
  `{x,y,z}` mm from the MIDDLE of the base model's bounding box; `rest_on: "top"` stands the tool on the base's top face (an
  `add` sinks 0.4 mm in so the two print as one piece). The result is a NEW Library model beside the original, which is never
  opened for writing. It is a MESH: `mesh_note` says in words that it prints and can be cut or joined again but its sizes can
  not be edited the way a PrinterPilot design's can; show it. `notes` are plain sentences about what the hub did on the way
  (a 3MF's several objects were joined and its colours/settings dropped; small gaps were closed; the new shape floats free).
  Refusals are `422 {reason, fix, kind}` in words a person acts on: `not_solid` (gaps/pinched surface), `overlapping` (copies
  stacked on one spot), `too_detailed` (over 1,500,000 triangles), `nothing_changed` (the cutter missed), `nothing_left`,
  `timeout`/`memory` (stopped at 120 s / 4 GB), `unreadable`, `empty`. `503 kind: unavailable` when the mesh tools are not
  installed in the design engine's environment, `PRINTERPILOT_CAD_PYTHON` names an interpreter that is not there, or the macOS
  sandbox is missing; its `reason` says the feature is not set up on this Mac and its `fix` says that only whoever set the hub
  up can change it. Neither carries a command or "try again" (a customer cannot run one, and retrying cannot help). One job runs at a time. Runs in the same
  operating-system sandbox as a generated design (`cad/mesh_sandbox.py`); no customer or model code is executed.
- `POST /v1/cad/model/inspect` `{base: {model: <Library id>}, frame?: "plate"|"object"}` -> `200 {report, summary, frame}`. What is
  inside a multi-part STL or 3MF (a painted MakerWorld model): every part with its size, triangles, colours used (area per
  colour), watertightness, and the file's warnings. Reads only; nothing is written. Lengths, areas and volumes carry the frame
  in their names (`bbox_plate_mm`).
- `POST /v1/cad/model/edit` `{base: {model: <Library id of an STL or 3MF>}, steps: [...], frame?, name?}` -> `201 {model, summary,
  steps, report, frame, warnings, notes}`. Applies up to 8 steps in order and saves the result as a NEW Library model with its
  parts and colours kept; the original is never opened for writing. A step is one of:
  - `{op: "scale", part, axis, factor | to_size_mm, stretch_extruder?, zone?, frame?, attach_tolerance_mm?}`: stretch one part
    along one axis; parts attached to its top surface are carried along unscaled.
  - `{op: "hole", part, axis, at: [u, v], size_mm, shape?: "hex"|"round", depth_mm | end_mm, direction?, rotation_deg?,
    wall_extruder?, frame?}`: a blind hole.
  - `{op: "rotate", axis: "x"|"y"|"z", degrees}`: turn the WHOLE model (every part, modifiers too) about the plate's axis,
    right-handed, about the middle of its bounding box. A whole number of turns is refused (nothing would change).
  - `{op: "mirror", axis}`: mirror the whole model across the plane through its middle square to `axis` (`x`: left becomes
    right). A part with brushed (split-painted) colours is REFUSED, because re-coding those colours for a mirrored triangle is
    not established; turning it is fine.
  - `{op: "lay_flat", point: [x, y, z], normal: [x, y, z]}`: the point the phone tapped on the surface and that surface's
    outward direction, plate mm. The triangle within 1 mm of the point that faces most nearly along `normal` is turned to face
    straight down. Refused when nothing is within 1 mm, or when `normal` is more than 45 degrees from the face there. When
    another part of the model is lower, the face does not reach the bed: a `warnings` entry says how high it sits, and the
    step reports `face_height_plate_mm`.
  - `{op: "split"}`, LAST only: every printing part's separate pieces (triangles sharing a corner, corners at the same place
    counted as shared), each becomes its OWN OBJECT in one new 3MF (`<part name>`, or `<part name> piece k` when the part came
    apart), keeping its extruder and each triangle's paint text; the source's `Metadata/project_settings.config` is copied in
    for the filament colours. Each piece keeps its place across the bed and is lowered onto it; `warnings` says when pieces now
    overlap (use the slicer's Arrange). Modifiers and supports are left out (said in `warnings`). Refused when the model is
    already one piece, or comes apart into more than 256. ONE 3MF rather than several Library models: the pieces stay one
    Library entry, and a slicer opens a multi-object 3MF as objects it can arrange and colour separately. Written fresh, NOT
    as the source file with edits (its plate layout and per-object slicer settings are not carried); not opened in a slicer.
  - `{op: "emboss", point: [x, y, z], normal: [x, y, z], text, size_mm (3-100), depth_mm? (0.2-10, 0.8), mode?: "raised"| "engraved", extruder? (1-18), turn_deg?}`: lettering where the phone TAPPED, on the part under the point (the triangle within 1 mm facing most nearly along `normal`, as `lay_flat`). It lies in the plane through the surface there, square to that face's direction, reading
    left to right from outside (on a level face along the plate's X), turned by `turn_deg`. Raised: a flat top `depth_mm` above the face, reaching into the part so it joins everywhere; engraved: cut `depth_mm` in. Refused in words when under 98.5% of it would sit on the part (an edge, a gap), when the surface under it rises or falls too far (over 3 mm, or so far that it would barely stand
    out or cut in), when less than 0.6 mm of solid would stay behind it, or when it would leave a loose piece. COLOURS: every triangle it does not touch keeps its paint text byte for byte; a cut one keeps its colour, a split-painted one that is cut takes the colour covering most of it (counted in `warnings`); the lettering's own faces take the colour of the tapped surface, or `extruder`.
    Works on an STL (which stays an STL) and a 3MF (other parts untouched). A plain 3MF with no slicer part list may change its triangle count; one carrying PrusaSlicer's `Metadata/Slic3r_PE_model.config` (parts recorded by triangle number) is refused for any change that adds or removes triangles, as one carrying Bambu's part list already was. Lettering only, not pictures: a picture has no
    place to be uploaded to a Library model, so pictures go through a design that starts from the model (`mesh` + `emboss_image`). Needs the CAD kernel's fonts and the mesh tools, so a job with an `emboss` step runs on the CAD interpreter (still in the same sandbox, memory cap 1.8 GB, models up to 700,000 triangles); without them `503 kind: unavailable`. Its step summary carries
    `volume_change_plate_mm3` (positive raised, negative engraved), `point_plate_mm` (on the surface) and `colour_state`.
  `part` is the part's name or 1-based number from `inspect`. A later step sees the result of the earlier one. `scale` and
  `hole` change one PART and need a 3MF (an STL with either is refused: no parts to keep). `rotate`, `mirror` and `lay_flat`
  work on an STL too, and an STL stays an STL; on a 3MF they rewrite only each part's corners (and, for a mirror, each
  triangle's corner order), so colours, names and every other member are kept and a `scale` or `hole` can follow. After each
  of the three the model is settled: lowest printing point on the bed, footprint middle where it was. They always work in the
  plate frame and take no `frame`. Each returns `{op, ..., settle_plate_mm, warnings}` in `steps`. `report` is read back from
  the FILE THAT WAS SAVED, not from the in-memory edit. Refusals are `422 {reason, fix, kind}` (`kind: "refused"` when the verb
  could not do what was asked, in its own plain sentence; shape mistakes in the request are `422` before anything runs);
  `timeout`/`memory` stop at 120 s / 4 GB. Same lock, work directory, Library and operating-system sandbox as `/v1/cad/mesh`,
  but the program is `cad/model_child.py` and needs only the hub's own Python (no CAD kernel). Nothing here addresses a printer.
- `POST /v1/cad/model/measure` `{base: {model: <Library id>}, a: [x, y, z], b: [x, y, z], snap?: false, frame?: "plate"|"object"}`
  -> `200 {distance_mm, dx_mm, dy_mm, dz_mm, a, b, snapped, frame, file, summary}`. The straight-line distance between two
  points and the signed difference along each axis (`b - a`). With `snap: true` each point is first moved to the nearest corner
  of any printing part (read in the sandbox) and `snapped` is `{a: {point, part, part_name, moved_mm}, b: {...}}`; `a`/`b` are
  then the snapped points. Without it the answer is arithmetic on the two points and `snapped` is `null` (the model id is still
  checked, `404` if gone). Reads only; no file is written.
- `POST /v1/cad/model/from-step` `{base: {model: <Library id of a .step/.stp>}, name?}` -> `201 {model, summary, notes,
  editable: false, kind: "mesh", mesh_note, measured: {size_mm, volume_mm3, triangles, solids, accuracy_mm}}`. Turns a STEP
  file already in the Library into a printable STL, saved as a NEW Library model beside it (the STEP is untouched). Every solid
  is included (an assembly becomes one STL of several pieces; `notes` says so and that `split` makes them separate objects);
  surfaces that do not close into a solid are left out (said in `notes`). Triangles are within 0.01 mm of the true surface,
  coarsened to 0.05 then 0.2 mm if the finer result would exceed 1,500,000 triangles. Needs the CAD kernel (build123d / OCCT,
  `cad/step_child.py` in the same sandbox): without it `503 kind: unavailable` with the same plain `fix` as `/v1/cad/mesh`.
  Refusals: `422` `unreadable` (damaged file), `no_solid` (only surfaces or lines), `too_detailed`, a non-STEP model.
- `GET /v1/cad/shapes/thumbnails?ids=a,b,c` → `{version, pending, failed: [{id, reason}], thumbs: [{id, stl}], more: [id]}`.
  Each shape at its defaults as a base64 binary STL, built once per catalogue and kernel version in the background and cached
  on the hub. `pending` is how many have no picture yet anywhere; ask again. An answer is capped at 450 KB of text because the
  relay closes a connection on a message over 1 MB, and `more` names pictures that are ready but did not fit. These are lists
  of `{id, ...}`, never objects keyed by shape id: a client that converts snake_case keys would rewrite `spur_gear`.
- Drawn shapes take `points` ([across, back] in mm). A closed outline that crosses itself, two points in the same place, or
  a profile left of its middle line is refused before the kernel is asked, in the same words the app's sketch pad uses.

### Designs and revisions

- `POST /v1/cad/designs` `{option_set, option}` (a set from `POST /v1/ask/design/options`) or `{part}`, `+ printer?, intent?` → `201 Revision` (revision 1).
- `POST /v1/cad/designs` `{from_model: <Library id of an STL or 3MF>, name?, printer?}` → `201 Revision` with `from_model`
  ("Change this model"): a NEW design whose only step is `{id: "model", op: "mesh", model: <sha256>, name: <file name without
  extension>, at: [0,0,0], rotate_z: 0, scale: 1}`. The Library file is COPIED into the design's originals (up to 150 MB) and only
  ever read, so the design keeps building if the file later moves. `404` for a model not in the Library, `422` for a file that is
  not an STL or 3MF. Every `Revision` now carries `notes`: what the customer should be told about the build (a 3MF's colours not
  kept, parts joined), `[]` for most.
- `GET /v1/cad/designs` → `[{id, name, head, revisions}]` · `GET /v1/cad/designs/{id}` → `{id, name, head, head_note, revisions: [{id, seq, parent, created_at, source, intent, ...}]}`
- `POST /v1/cad/designs/{id}/revisions` → `201 Revision` with `previous` (the parent, which is untouched). One of:
  - `{change: {type: "add", ops: [Step]}}` · `{change: {type: "set", values: {"pot.height": 110}}}` · `{change: {type: "remove",
    ids: [..]}}` · `{change: {type: "replace", ops: [Step], name?}}` (the WHOLE new step list: insert in the middle, reorder,
    change a step's kind; the history sentence says what was added, removed, reordered, changed), optionally `parent` (default:
    head; building on an older revision branches), `printer`, `intent`;
  - `{instruction: "make the pot taller"}`: the AI changes **numbers** that already exist, each inside its range
    (`source: "ai"`, with its rationale). `200 {changed: false, message}` when it declines. No AI configured: `422`.
  An invalid change, or one the kernel cannot build, returns `422` and saves nothing.
- `GET /v1/cad/designs/{id}/revisions/{rev}` (`rev` may be `head`; `?printer=` re-checks it for another printer) → `Revision`
- `POST /v1/cad/designs/{id}/assets` raw PNG, JPEG or SVG body up to 1 MB → `201 {asset, kind, bytes}`. Stored byte for byte, named by hash.
- `GET /v1/cad/designs/{id}/revisions/{rev}/export?format=step|stl|3mf|glb` → the file frozen with that revision, byte-identical for the same part.
- `GET /v1/cad/designs/{id}/revisions/{rev}/colours?printer=` → a logo's colour -> head list (see "A multicolour logo" above).

```
Revision { design, revision, seq, parent, created_at, source: "generator"|"customer"|"ai", intent, is_head, name, part,
           dimensions_mm, volume_cm3, ready, summary, checks: [Check], printer, bed, files: {format: url}, stamp,
           variables: [Variable] }
Variable { name, value, formula: string|null, problem: string|null }
Check    { check: "solid"|"one_piece"|"watertight"|"bed"|"walls"|"base"|"overhang",
           status: "pass"|"warn"|"fail"|"unknown", sentence, measurement }
```

`ready` is true only when nothing failed and the bed, wall thickness and sealed-surface checks could actually be run;
an unknown is never counted as a pass.

### Variables and formulas (additive)

One number drives the whole part. Two optional TOP-LEVEL keys of a part description (never a step field):

```
"variables": [{"name": "wall", "value": 2}, {"name": "width", "formula": "pen_d*3 + 2*wall"}],
"links": {"tray1.wall": "wall", "tray1.size.0": "width", "base.sketch.d1": "width/2", "pot.params.height": "h"}
```

- A variable is a plain number (`value`) or a `formula` over other variables. A name is like a step id (`^[a-z][a-z0-9_]{0,31}$`)
  and may not be `pi` or a function name. At most 40 variables, 200 links; every result within ±100000.
- A link key is the name a number already has in `editable_values` / `set` (`<step>.<field>`, `<step>.<field>.<index>`,
  `<step>.params.<name>`), or `<step>.<sketch field>.<rule id>` for a sketch measurement (a rule that carries `value`). Only
  numbers can be linked. The value is a formula.
- Formulas: numbers, variable names, `+ - * / ^ ( ) ,`, the functions `min max abs round floor ceil sqrt sin cos tan`
  (angles in degrees) and `pi`. Up to 120 characters, nested at most 20 deep. Read by a closed tokenizer and parser and
  worked out by the hub's own evaluator (`hub/printerpilot_hub/cad/formula.py`); nothing is executed. The same grammar and
  limits are in `GET /v1/cad/vocabulary` under `variables`.
- **Every step field still holds a NUMBER.** On every parse (create, revise, preview, build) the hub works the variables
  out, writes each linked number into its field (a sketch measurement re-solves the sketch), and only then checks every
  range, so the builder, an older phone and the Mac read numbers exactly as before. A formula variable is stored with the
  `value` it works out to. A linked number out of range is refused naming its source: "the wall thickness (from 'wall' =
  0.3) must be between 0.4 and 30 mm, not 0.3." A cycle is refused in a sentence ("'a' depends on 'b', which depends on
  'a'"), as are division by zero and an answer that is not a finite number. Problems carry `path` `variables.<name>` or
  `links.<key>`.
- **Changing a variable:** `{change: {type: "set", values: {"var.width": 90}}}` (a number replaces a formula). An editor
  that knows about variables sends them, and the links, whole with its steps: `{change: {type: "replace", ops, variables?,
  links?}}` (a key left out keeps what the design had). The AI
  route may change `var.<name>` too. `var` is therefore not allowed as a step id in a design that has variables.
- **An older app's edit is never silently undone.** If a change alters a linked number directly (an app that does not know
  about links), and leaves that link's formula as it was, the link is DROPPED and the history sentence says so: "The wall
  thickness of 'tray1' no longer follows 'wall'." A link whose step was removed is dropped the same way. A number the change
  set to exactly what its formula now gives keeps its link.
- **Replies:** every `Revision` carries `variables: [{name, value, formula, problem}]` (`[]` when there are none). A
  whole-step-list preview carries an `X-Variables` header with the same list as compact JSON. A `422` refusal of a part that
  has variables carries `variables` with the sentence about each one in `problem`.

### Print time

`POST /v1/cad/designs/{id}/revisions/{rev}/print-time` `{printer?, max_print_hours?}` → `202` + `Location: /v1/cad/jobs/{id}`.
`GET /v1/cad/jobs/{id}` → `{job_id, state: queued|running|done|failed, items: [{label, n?|revision?, profile, print_time}]}` with

```
PrintTime { status: "pass"|"fail"|"unknown", seconds, hours, within_limit, sentence, source?, filament_g? }
```

The number is the slicer's, for the printer's own 0.4 mm profile at 0.20 mm standard quality in PLA (named in
`profile`). There is no formula: with no slicer, no profile for the printer, or a failed slice, `status` is `unknown`
and the sentence says "I cannot tell you the print time without the slicer." (or why).

### Sketches (constrained drawing, solved on the hub)

`POST /v1/cad/sketch/solve` `{sketch: Sketch}` -> `200 {points: {id: [x, y]}, radii: {circle_id: r}, dof, state, free: [id],
conflicts: [id], words}`. Moves the sketch's points until every rule and measurement holds. Pure numpy in the hub
(`cad/sketch.py`): no CAD kernel, nothing is written, no printer is addressed. Additive; no other reply changed.

```
Sketch = { plane?: "flat", points: { id: [x, y] }, entities: [Entity], constraints: [Rule] }
Entity = { id, type: "line", a, b } | { id, type: "arc", centre, a, b }   // an arc runs ANTICLOCKWISE from a to b
       | { id, type: "circle", centre, r }
Rule   = { id, type, a?, b?, on?, value? }
```

Millimetres, angles in degrees. Point positions are the LAST SOLVED positions and are the solver's starting guess, so
write `points` and each circle's `r` (from `radii`) back after a solve and the next solve stays where it was. Rules and
the fields each takes (`a`/`b` are points unless said; `on` is the entity the rule is about):

| type | fields |
| --- | --- |
| `coincident` | a, b (points) |
| `fixed` | a (point), held where it is now |
| `horizontal`, `vertical` | on (line), or a, b (points) |
| `parallel`, `perpendicular` | a, b (lines) |
| `equal` | a, b (two lines: same length; or two arcs/circles: same radius) |
| `tangent` | a, b (a line and an arc/circle, or two arcs/circles). Sharing an end point: same direction there |
| `point_on` | a (point), on (line, arc or circle) |
| `symmetric` | a, b (points), on (line): mirror images across it |
| `midpoint` | a (point), on (line) |
| `distance` | a, b (points) or on (line); value 0..5000 |
| `distance_x`, `distance_y` | a, b (points) or on (line); value is SIGNED, b minus a |
| `radius`, `diameter` | on (arc or circle); value > 0 |
| `angle` | a, b (lines); value 0..180, the nearer of the two meanings to the drawing |

**Steps drawn as a sketch (`extrude`, `revolve`, additive).** A design step can carry a Sketch in a field of kind `sketch`.
`extrude` {sketch, height, at, rotate_z, mode} stands the sketch's closed outlines straight up, its (0, 0) on `at`; an outline
inside another is a hole, one inside a hole is solid again. `revolve` {sketch, angle 30..360, at, rotate_z, mode} spins a half
cross-section round the upright line through `at`: across is outward (never below 0), back is up. `parse` solves the sketch: a
sketch whose rules disagree is refused, the rule named with what it does ("the rule d9, which makes l3 30 mm long, cannot be true
together with the others"); a sketch that still has freedom is accepted and built as drawn; the stored step carries the SOLVED
points and radii. Outlines must be closed, not cross themselves or each other, and stay within 600 mm of the sketch's middle. The
vocabulary's `sketch` field publishes `sketch: {drawn_on: "flat"|"side", axes, entities, constraints: [{type, what, takes:
[{operand: kind}], value, min?, max?, unit?}], operand_kinds, limits}` so an app builds its editor from it, and its `default` is a
fully defined 40 x 20 mm rectangle (10 x 20 for `revolve`), so an app that shows the field as "needs a newer PrinterPilot" still
adds a step that builds.

**`loft` and `sweep` (additive).** `loft` {bottom, top (sketches), height 0.4..600 (default 30), at, rotate_z, mode} joins the
bottom outline at z = 0 to the top one at z = height, both seen from above with their (0, 0) on `at`; defaults a 40 mm square and
a 20 mm square. There is no smooth/ruled switch: with only two outlines the kernel's two joins are the same surface, so it comes
back with middle outlines. `sweep` {profile, path (sketches), at, mode} carries the profile along the path: the path is drawn seen
from the front (across left to right, back up, its (0, 0) on `at`); the profile is put on the path's start, square to it (seen
from above when the path starts straight up); defaults a 3 mm radius circle and an L (20 up, a 10 mm bend, 20 across). Each loft
end and the profile must be exactly ONE closed outline; the path must be ONE open chain of lines and arcs (no circles, no
branches, not closed, not crossing itself, at least 1 mm). A sweep that would fold into itself is refused in words at `parse`: a
bend whose radius is not more than the profile's reach from its (0, 0); a corner turning more than 135 degrees, or with too little
path either side for its mitre (reach x tan(turn / 2) per corner); the path coming back nearer than twice the reach further on.
The vocabulary's sketch doc gains `draws`: `outlines` (holes allowed; `holes` text), `outline` (`one` text) or `path` (`path`
text), and `drawn_on` gains `across` (the profile). Links reach these sketches by field name: `<step>.bottom.<rule id>`,
`<step>.path.<rule id>`.

`state`: `exact` (fully defined, `dof` 0), `under` (`dof` more measurements or rules would fix it; `free` names the points,
and circles whose radius, that can still move), `over` (`conflicts` names the rules that cannot all be true together:
each is one whose removal alone lets the sketch solve, tried for at most 2 s, newest-looking first), `failed` (the solver
could not make the rules fit from this drawing; drag the points nearer and solve again). On `over` and `failed`, `points`
and `radii` are the ones sent, unchanged. `words` is one plain sentence for the customer, e.g. "2 more measurements or
rules would fix this sketch completely."

Limits, refused as `422 {reason, fix}` in plain sentences, as are unknown ids, wrong entity kinds, duplicate names, unknown fields
and out-of-range values: 64 points, 64 lines/arcs/circles, 200 rules. Measured on the Mac mini: a 64-point outline with 127 rules
solves in about 15 ms; a deliberately hard 63-sided polygon on a circle in about 150 ms.

## Chat (full Claude, with tools)

A conversation with the assistant that can read the printers, their logs, history and files, and propose (never approve)
printer actions. Code: `hub/printerpilot_hub/chat/`, routes in `server.py` (`chat_*`). Unlike the `/v1/ask/*` routes it is
not one question with a fixed menu: a turn is a loop of model calls with printer reads between them, which can run for
minutes, so **a turn is a job**: `POST .../turns` answers `202` at once and the caller polls `GET /v1/chat/jobs/{id}`.
Every route needs the Bearer token (or the relay peer), like the rest of `/v1`. Errors are `{reason, fix}` as everywhere.

Every route that takes `{id}` answers `404 "That conversation is no longer on this hub."` for a conversation that does
not exist (including a malformed id).

**A conversation is a TAB, like an Owlka tab (`chat/session.py`, plan `printerpilot-chat-owlka-parity`).** With the local Claude
CLI and Owlka's safety check installed, each conversation is one long-lived Claude Code session on the hub: it keeps working while
the app is closed, it takes a follow-up while it is busy (the follow-up joins the job already running, which ends only when every
message is answered), it remembers across messages and hub restarts (`--resume`), and a conversation that was mid-task when the
hub restarted carries on by itself. While it works, the transcript grows as it goes: a `tool` turn per step, and `assistant` turns
with `payload.kind == "progress"` for what it says between steps. Other AI providers keep the one-loop-per-message behaviour and
its `409`.

- Summaries and full threads also carry `job_id` while `status == "running"` (re-attach to it after coming back) and, for a
  tab, `session_id`, `session_started` and `session: "live"|"resting"` (a resting tab's process has been closed and is
  resumed by the next message).
- `GET /v1/chat/quiet` -> `{quiet, busy: [{thread_id, title, why}]}`: whether the hub can restart now without cutting a tab's
  work off. devd's release waits for `quiet` before restarting the hub.
- `POST /v1/chat/threads/{id}/stop` (body ignored) -> `202 {stopping: true, job_id}`: the reference app's Stop. The job then ends
  `done` with an answer saying it stopped (or what it had by then). `409 "Nothing is running in this conversation."`

- `GET /v1/chat/threads` → `200 {threads: [Thread]}`, newest activity first. `Thread` here is the summary:
  `{thread_id, created, updated, title, status, turns, measurements, pending_question?}`. No transcript. A conversation with a
  turn running reads `running`, truthfully; one whose turn was cut off by a hub restart reads `interrupted`. `status` is
  `idle | running | interrupted | needs_answer`.
- `POST /v1/chat/threads` (no body is read) → `201` the new thread: the summary above plus `transcript: []` and
  `measured: []`. Creating one also prunes the oldest conversations beyond the newest 40, and any older than 30 days.
- `GET /v1/chat/threads/{id}` → `200` the summary plus `transcript: [Turn]` and `measured: [Observation]`. With no query
  parameters this is the WHOLE thread. For a caller behind the relay see "A long chat thread over the relay" under
  "Ask for anything": `?paged=1&from=<turn>&measured_from=<n>`, `400` when `from` or `measured_from` is not a whole number
  of 0 or more. Passing `from` or `measured_from` alone also selects paging.
  - `Turn {role: "customer"|"assistant"|"tool", at, text?, tool?, payload?}`. A customer turn that carried a file has
    `payload: {attached_file: {...}}` (see "What a turn's `file` becomes", below). An assistant turn's `payload` is the
    job `result`.
- `DELETE /v1/chat/threads/{id}` → `200 {deleted: id}`. Also deletes every attachment of that conversation. `409 "I am still
  working on your last message in this conversation."` while a turn is running: deleting the file would not stop the loop,
  and its next save would bring the conversation back.
- `PATCH /v1/chat/threads/{id}` `{title}` → `200` the summary above. The person names the tab, and the name is theirs for
  good: Owlka's Haiku tab names (from the person's messages, renamed every third message) never replace it. An empty
  `title` (after trimming) hands the name back to Haiku from the next message. `422 "Say what to call this conversation."`
  when `title` is missing or not a string; `404` when the conversation is gone. A scratch caller can rename its own.
- **No card routes.** `GET /v1/chat/cards`, `POST /v1/chat/cards/{card}/answer`, the turn route's
  `approval` field and `waiting_card` are gone: every card goes to the user through Owlka's own card server, and he answers it in
  Owlka. An `approval` sent by an older app is ignored. What the chat shows instead:
  - `activity.owlka_waiting` (thread summary, thread, job): `[{id, title, delivered}]`, every card of this conversation still waiting
    for the user in Owlka; `delivered: false` = not sent to Owlka yet (it was closed), retried until it is. Absent when nothing is
    waiting.
  - Assistant turns with `payload.kind == "owlka"` and `payload.event` one of `approved` (running it now), `declined`,
    `approved_not_run` (with `payload.retry_text`, which the app sends as an ordinary message when the person taps Retry),
    `paused` (Owlka's kill switch), `cards_off`, `lapsed`; plus `ask_id` and `step`.

### What the assistant remembers (across conversations)

The assistant keeps short notes about this customer's printing (a printer's quirk, a filament, a preference, a decision) and
uses them in later, separate conversations. It writes a note itself with the `remember` tool, when the customer asks or tells
it something they would hate to repeat; it tries not to keep a password, access code or key (the obvious wordings and key shapes are refused with a sentence; it
cannot catch every wording) and is told not to keep the live state of a print. The notes are one SQLite file, `assistant_memory.db`, mode 0600, in the hub's own data folder on the
customer's Mac. Nothing is uploaded. Notes are written by the assistant from conversations, which can include a file or photo the customer
asked it to look at; no other file is read into it.

- `GET /v1/chat/memory` -> `200 {notes: [{id, text, topic, saved, from_conversation}], count, promise}`, newest first. `saved` is
  a Unix time; `from_conversation` is the thread id it was said in, or null. `promise` is the exact wording to show.
- `DELETE /v1/chat/memory/{id}` -> `200 {deleted: id}`, or `404` when there is no such note. Deleted for good.
- `DELETE /v1/chat/memory` -> `200 {deleted: n}`: forget everything.

Deleting a conversation does NOT delete the notes taken in it; they are the customer's, listed above, and deleted here. Nor
does deleting a note remove its words from the conversation where they were said. There is
no route to add a note by hand. The words of a note go to the AI the customer set up on the hub with each question, so it can use
them; `promise` says so. Capped at 1,000 notes of 500 characters; when full the assistant is told to ask which to forget.

A hub starts with no notes.

### A turn

`POST /v1/chat/threads/{id}/turns` `{message, file?, approval?}` → `202` a job (below), with `Location: /v1/chat/jobs/{job_id}`.

- `message`: required, a string with something in it. **At most 4000 characters** (counted before trimming); the stored
  message is trimmed.
- `file`: optional, one of
  - `{"attachment_id": "<id>"}`: a photo or file the PHONE uploaded to THIS conversation (next section). The id must name an
    attachment that has been completed.
  - `{"path": "/full/path"}` (a bare string is read as the path): a file on the Mac, resolved by the same gate every file
    read uses (real path first, then it must sit in a shared place; no hidden or system folders). Only the path and a
    description travel, never the contents.
- `approval`: optional, `{"card_id": "<id>", "approve": true|false}`: the customer's answer to a safety-check card
  (`proposals[].kind == "approval"`, below). `message` is still the customer's own words ("Yes, go ahead." / "No."). The
  answer is recorded BEFORE the turn starts, once per card: `approve: true` writes a single-use yes for exactly that step,
  for 15 minutes, which Owlka's safety check claims when the assistant runs it again; the next turn is told the exact step.
  `422` not an object or no boolean `approve`; `404 "That card is no longer in this conversation."`; `409 "That card was
  already answered."` These come after the `409` busy check and the AI checks, so a refused answer starts nothing.
- Checks run in this order, and the first to fail answers:
  `404` no such conversation → `400` body is not a JSON object → `422` no `message` (or blank), "Say something first." →
  `422` message over 4000 characters → the `file` refusals → `409` a turn is already running in this conversation →
  `422` no AI set up on this hub (in the hub's own words) → `422` the AI's own reason, when the default one cannot be built.
  - `file` refusals: `422` `{path}` missing or empty, or `file` not a path or attachment; `404` the attachment is not on this
    hub ("Attach it again."); `409` the attachment has not finished uploading; and for a Mac path, whatever the file browser
    refuses with (its own status, reason and fix) or `404 "That file is not there any more."` for a path that is not a file.
- `409` on a busy conversation is also what a double tap or a retry after a slow `202` gets. It is raced safely: the
  conversation is claimed atomically when the job starts. **Not for a tab** (above): a message to a busy tab is saved,
  written into its running session, and answered `202` with the job already running.

### The job

`GET /v1/chat/jobs/{id}` → `200`
`{job_id, thread_id, state, note, elapsed_s, steps: [{tool, state: "running"|"done"|"refused"|"asked", note, message?, needs_the_customer?}], result?, live_text?}`.
`live_text` (a tab, while running): the reply as it is being written.
`state` is `queued | running | done | failed | needs_answer`. `result` appears once the job has ended:

| `state` | `result.kind` | `result` carries |
| --- | --- | --- |
| `done` | `answer` | `text` (at most 6000 characters), `findings`, `budgets`, `proposals` |
| `needs_answer` | `question` | `question`, `why_i_need_it`, `options` (up to 6), `proposals`. The next turn is the answer. |
| `failed` | `refusal` | `text` (the reason), `fix`, `findings: []`, `proposals` |

Each also carries `measured`, every measurement made in that turn. `proposals` are cards the assistant raised for the customer to decide; the customer answers them through
the ordinary commands route, and the chat holds no confirm token, so it cannot approve one itself. **Except `kind: "approval"`** (full-power chat only, behind Owlka's
safety check): `{kind: "approval", card_id, money, title, what_happens, why_risky, recommendation, why_asked, step}`, written from Owlka's own card writer, for a step the
safety check stopped. In a tab the card is HELD OPEN like an Owlka card: it arrives mid-job on an assistant `progress` turn's `proposals`, a push (`event: "chat_card"`,
`thread_id`) puts it on the phone, and the step waits until the customer answers; an `approval` sent while it waits is recorded and goes straight back to the waiting step
(their words are added to the conversation; the job already running is returned). It is answered with `approval` on the next turn (above), never through the commands route.
`money: true` is a step that spends money (always shown); otherwise the assistant chose to put a refused step to the customer, and `why_asked` is its one sentence on why.
An app that does not know the kind drops it; the assistant's text says the card exists. **A `failed` job is still a `200`**: failure is in the body, not the status. A
step-loop turn (other AI providers) is limited to 12 tool rounds, and one that runs out ends `failed`; a tab has no limit on steps or time, as an Owlka tab has none. A
tab's job ends `failed` if its Claude process dies or says nothing for 20 minutes with no step in flight; the next message resumes the same session.

- `404 "That answer is no longer on this hub."` Jobs are held in memory only: the 30 newest are kept (finished ones are
  evicted first), and all are lost when the hub restarts. The conversation itself is still there, and its transcript has the
  answer, so a caller that gets this `404` reads `GET /v1/chat/threads/{id}` rather than asking again.

### Attachments: a photo or file from the phone

Chunked base64 inside JSON, not multipart. Multipart only works on the home network; through the relay a request is one
sealed JSON body. These three routes are the same on both transports.

**The order is: declare, then chunks in order, then complete.** A file is not usable until `complete` has answered.

1. `POST /v1/chat/threads/{id}/attachments` `{name, size_bytes}` → `201 {attachment_id, chunk_bytes, max_bytes, name, promise}`.
   `size_bytes` is the exact size of the file in bytes, a whole number above 0. `name` is cleaned (directory part, leading
   dots and unprintable characters dropped, at most 120 characters, `"attachment"` if nothing is left). Refusals:
   `422` `size_bytes` missing, not a whole number, or 0; `413` over **8 MB per file** (refused here, before a byte is sent);
   `422` this conversation already holds **8 attachments**; `507` fewer than 1 GiB would be left free on the Mac after
   storing it; `503` the file could not be written (disk). An upload nobody finished still counts toward the 8 until it is
   swept, which happens on the next declare, an hour after it started.
2. `POST /v1/chat/threads/{id}/attachments/{aid}/chunks` `{index, data_b64}` → `200 {received_bytes}`. `index` counts
   from 0 and the chunks must arrive **in order**. Each carries at most **384 KiB of raw bytes**, as standard base64.
   Refusals: `422` `index` not a whole number of 0 or more, `data_b64` missing, or not valid base64; `413` a piece over
   384 KiB (or empty), or more bytes than the declared `size_bytes` in total; `409` a piece was skipped (the reply says which to send
   next), or the attachment is already complete; `404` no such attachment (including one swept as unfinished).
   - **A retried chunk is a no-op**: an `index` the hub already has answers `200 {received_bytes, repeat: true}` and stores
     nothing. The hub does not compare the bytes with the first copy, so a retry is safe only if it resends the same piece.
     Once the attachment is complete, resending its last chunk is a `409`, not a no-op.
3. `POST /v1/chat/threads/{id}/attachments/{aid}/complete` → `200 {attachment_id, name, kind: "image"|"text", size_bytes, promise}`.
   Calling it again on a finished attachment returns the same answer. Refusals: `409` fewer bytes arrived than declared
   (it says how many; send the rest or attach it again); `415` the file is neither a picture (JPEG, PNG, GIF, WebP) nor
   plain text, decided from the bytes and not from the name or type the phone gave (the upload is deleted); `404`.

**Why 384 KiB.** The relay closes the socket on any frame over 1 MiB, and sealing inflates a body by about 1.8x: base64
adds a third, and the sealed envelope adds a third again. 384 KiB of raw bytes is about 512 KB of JSON and about 700 KB
sealed, inside the frame with room to spare. Do not raise it, and a client must send `chunk_bytes` as returned by step 1
rather than a number of its own.

Then name the attachment on a turn: `POST .../turns {message, file: {attachment_id}}`.

**All of these refusals come back as `{reason, fix}`**, and the `reason` is already a plain sentence for the customer to read.

#### What a turn's `file` becomes, and where an attachment goes

The app shows the customer `promise` from steps 1 and 3 verbatim: *"Your photo or file stays on this Mac. Its name is sent
with your question to the AI you set up on this hub; the photo or file itself is only sent when the assistant looks at it to
answer you. Nothing goes anywhere else."* The phone carries its own copy of this sentence (`ChatAttachmentLimits.promise`
in `HubModelsAsk.swift`) and shows that, not the `promise` field; a hub test fails if the two differ, so a change to the
wording reaches a customer with the next app build, not when the hub restarts. Checked against the code, the data flow is:

- **At rest.** The bytes are stored under the hub's own data folder (`chat_attachments/<conversation>/`), one folder per
  conversation, outside any folder the file browser lists. They are deleted with the conversation (`DELETE`), and an
  unfinished upload is swept after an hour. Nothing is sent anywhere on upload.
- **The name travels with the question, even if the assistant never opens the file.** A turn naming a file is stored as
  `payload.attached_file = {attachment_id, name, kind, size_bytes, from_phone: true}` on the customer turn (for a Mac path:
  `{path, name, kind, size_bytes}`, with the real path). That turn is part of the conversation the hub sends to the
  customer's AI on every step of the turn that carries it, and again on every step of later turns for as long as it is
  among the **last 40 turns** of the conversation (`Thread.transcript()`; every tool call and every reply is a turn, so a
  long investigation pushes it out sooner than 40 customer messages). The assistant is told it may open the file. So **the
  file name, kind and size reach the AI whether or not the file is ever looked at**, which is why the promise says the name
  is sent and the contents only on a look. The attachment id is also in the conversation but is only
  meaningful to this hub.
- **When the assistant looks.** Only the `look_at_attachment` tool reads the bytes, only in this conversation's folder, by
  the id the hub put on the customer's turn. A picture is handed to the AI's vision (`describe_image`) together with a
  question the assistant wrote; an AI with no vision gives a plain refusal, not a guess from the name. A text file is
  returned as text, at most 200,000 bytes. Either way, **the result is saved in the conversation** (the description, or the
  text) and replayed to the AI on later steps (the eight most recent tool results whole), so that content can reach the AI
  again after the first look, and it is shown by `GET /v1/chat/threads/{id}`.
- **Which AI.** The one the hub's AI settings have as default. If that is a cloud AI the picture does leave the Mac, to it
  and to nothing else: no other code path in the hub reads an attachment (`AttachmentStore` is used only by these routes and
  by `look_at_attachment`).
- **A file on the Mac (`path`) is a different route to the same place.** Its contents are read by the assistant's
  `read_text_file` tool, and a 3MF or STL is refused as binary.
- **Not the print-photo promise.** `PHOTO_PROMISE` (see "The photo, and where it goes") belongs to photos of a finished print
  uploaded to `POST /v1/prints/{key}/photos` and is sent to the AI only when the customer asks for a diagnosis. The two
  have different wording, different routes and different triggers: attachments to a chat go to the AI when the assistant
  chooses to look; print photos go when the customer asks for a diagnosis. Do not show one promise on the other's screen.

### Notes from devd (PrinterPilot developing itself)

- `POST /v1/chat/threads/{id}/notes` `{text, kind?, job_id?, question?, push?}` → `201 {ok, thread_id, pushed}`.
  **devd only**: the request must come from `127.0.0.1`/`::1` and carry `X-PrinterPilot-Devd: <token>` (the token is
  `~/.claude/printerpilot-devd/token`, written by devd). Anyone else: `401` (no token) or `403` (a normal token).
  The note is an assistant turn with `payload.kind` `progress` or `question` and `payload.source: "devd"`.
  `question` `{question, options, devd_kind: release|answer|retry, devd_job, devd_jobs}` becomes the thread's
  `pending_question` and the thread reads `needs_answer`: the app shows it like any question. `push` is a one-line app
  push sent with the note. `404` if the conversation was deleted (devd then stops retrying).
- devd's token also opens every `GET` route from loopback (its post-deploy live checks), and nothing else.
- **A reply to a devd question is routed in plain code, never by the model**, and only for a developer caller
  (developer mode on, the hub's owner): "Release" / "Not yet" to the release question, any text to a developer's question.
  Anything else goes to the model as a normal turn.
- A note may carry `image: {path, name}` (a picture on this Mac, e.g. a simulator screenshot): the hub files it as a
  picture in the conversation (it does not count towards the 8-attachment limit) and the turn's payload gets
  `image: {attachment_id, name, kind: "image"}`.
- `GET /v1/chat/threads/{id}/attachments/{aid}?offset=0&length=393216` → `200 {attachment_id, name, kind, size_bytes,
  offset, length, data_b64, done}`: a picture in the conversation, in pieces small enough for the relay. Repeat with
  `offset += length` until `done`. Pictures only (`404` for anything else). Same auth as every chat route.
- Videos: for the hub's owner with developer mode on, `POST .../attachments` also accepts a video (mp4/mov/Matroska) up to 200 MB,
  and `begin` answers `max_bytes: 209715200`. For everyone else nothing changes (images and text, 8 MB). A video is for a change
  to PrinterPilot: the chat passes it with `hand_to_owlka` (the shared engine's tool), whose
  the reference app tab can look at it; the chat's `look_at_attachment` says it cannot watch it.
- devd's own API is a different server (loopback port 8096, same token) and is described in `devd/printerpilot_devd/api.py` and not part of this repository, not here: its paths are not hub routes.

## AI search (describe a model; the AI curates from the Mac's search index)

Two stages, opposite jobs. The AI judges; nothing is scored by a formula. It can only choose entries that exist in the index: it
answers with ids, and a made-up or repeated id is dropped. Title, link and figures are the index's.

- `POST /v1/ask/ai-search` `{description}` (stage 1, **spread**) → `200 {stage: 1, curated, picks: [Item], overview, question, terms, index: {items, updated_at, sources, stale}, reason}`.
  `curated` is true only when the AI chose the picks. `curated: false` has no picks and a plain `reason` (the index is empty,
  nothing matched, the AI chose nothing valid, or the file was written by another schema version and `index.stale` is true); the phone then shows the plain two-site results with that reason. `overview` names
  how the picks differ; `question` is the AI asking, at most once, which reading of an ambiguous request was meant (else `""`).
  No AI set up: `422` in the hub's own words. The AI failing: `502`. An empty index returns `curated: false` without asking the AI.
- `POST /v1/ask/ai-search/similar` `{description, id}` (stage 2, **tight**) → `200 {stage: 2, curated, picks: [Item], overview, reason}`,
  `id` being an `Item.id` from stage 1. `overview` says what "close" meant for that pick. `404` when the id is not in the index. Results of the streamed search are in the index too (a bounded cache of what each search
  already fetched, 3,000 rows, oldest evicted first), so a result the customer was shown can be tapped; the 404 text is plain English ("I can't find that one any more.").
- `Item { id: "makerworld:<id>" | "printables:<id>" | "thingiverse:<id>" | "myminifactory:<id>", site, title, url, thumb_url, summary, category, designer, likes, downloads,
  listed_hours, listed_for, time_note, profiles: [Profile], reason, direction?, profile? }`
  - `direction`: how it differs from the others (stage 1 only). `profile`: the `pid` of the one profile the AI named as the best
    fit, only when it named a real one; then `time_note` is THAT profile's sentence.
  - `listed_hours` / `listed_for`: the print time of the first profile that has one and the printer it was measured on
    (`null` / `""` when none). `time_note` is always present and never blank: "Listed as 9.8 h for MK3S ...", "No print time
    listed. It is known once sliced for your printer.", or "Print time not read yet ..." for a design the detail pass has not
    reached. A listed time is the DESIGNER's figure on the designer's printer; it is never used to leave a design out.
  - `Profile { pid, title, hours, grams, printer, colours, needs_ams, note }`, one per print variant (with/without AMS, sizes).

### AI search, as one answer (agentic; for the relay)

`POST /v1/ask/ai-search/run` `{description}` → `200 {"events": [...]}`. The SAME search as the stream below (it drains
`ask_agentic.search`, the same generator), run to the end, with every event collected in order and in the stream's own wire form
(`started` ... `find` ... `summary`, `done`, or a lone `error`). Used by the phone when it is away from the Mac's network, because the
relay carries one answer per request and cannot stream. Same refusals as the stream (`422` no AI, `429` a search is already running:
ONE lock covers both routes), same courtesy toward the sites (one shared helper builds the sites and the busy-printer budget). The
lock is released on every path. A phone that gives up does not stop the run; it is bounded by the loop's own `max_seconds`.

### AI search history

An AI search sheet closed by mistake must not lose its results, so the hub writes every run of `/run` and `/stream`
down when it ends, on ANY path (finished, the phone dropped, cancelled), in `<data dir>/ai-search-history.sqlite` (`ask/history.py`,
newest 200 kept, local only). A history failure never breaks the search or skips the lock release.

- `GET /v1/ask/ai-search/history` → `200 {searches: [{id, description, started_at, find_count, finished}]}`, newest first,
  without events. `finished` is false when the run was cut short (the phone shows "so far").
- `GET /v1/ask/ai-search/history/{id}` → `200 {id, description, started_at, find_count, finished, events}`: the run's own
  wire events, in order, so the phone rebuilds the results screen by replaying them through its live-stream parser.
  `404 {reason, fix}` when it is gone.
- `DELETE /v1/ask/ai-search/history/{id}` → `200 {deleted: true}`, or `404` when it is already gone.

The iPhone shows them as "Recent searches" under the AI search box. The Mac app has no agentic AI search yet (it uses the
two-stage routes above), so it has no history list either.

### AI search, streamed (agentic; searches the sites live)

`POST /v1/ask/ai-search/stream` `{description}` → `200 text/event-stream`. The AI
plans a few searches, the hub runs them against each switched-on site's own search (paced, one request at a time per site,
robots.txt honoured, rate-limit backoff remembered across restarts, a bot check waited out by a person and never worked around),
judges the listings, **streams each good find as it is judged**, then picks the best 5 to 10 of everything. Nothing is indexed and
no design's detail page is ever fetched. **No AI set up means no search:** `422` in the hub's words BEFORE the stream starts.
`429` when another search is already running (one at a time on a hub). Bearer token like every `/v1` route.

Framing: one `data: {json}\n\n` per event, each with a `type`; a `: keep-alive` comment every 15 s of silence (ignore it).
Every event carries `still_looking`: **true until `concluding`**, then false. The phone should say "still looking" while true.

| `type` | when | fields |
| --- | --- | --- |
| `started` | first | `sites` (the ones attempted), `limits {max_searches, max_seconds, target_good}` |
| `plan` | each round | `round`, `queries` (what the model chose to search; never the customer's sentence) |
| `find` | **as each is judged** | `item` (`Item` below, listing facts only, plus `reason`, `score` 3-5, `query`), `n` (finds so far) |
| `searched` | after each (query, site) request | `query`, `site`, `returned`, `new`, `good`, `searches_done`, `finds` |
| `site_unavailable` | a site cannot be searched | `site`, `reason` (plain sentence), `kind` (`no_key` the hub has no API key for it, `absent` no Chrome for MakerWorld, `challenge`, `rate`, `outage`, `shape`, `robots`, `cap`, `browser`) |
| `warning` | one set of results could not be judged | `reason` |
| `ai_exhausted` | **the AI's allowance ran out while judging** (new; older phones ignore it). The run STOPS here: no more searches are made. Finds already streamed stand | `reason` and `fix` (the provider's OWN words, verbatim; `fix` carries the reset time when the CLI gave one, e.g. "It will work again tomorrow at 2am."), `reset_at` (ISO 8601 or `null`), `finds` (judged so far) |
| `warning` (above) | is for ONE failed judging call (a flaky model). It does not end the run. Exhaustion is never a `warning` | |
| `error` | the AI could not even plan | `reason`, `fix` (new, may be `""`: the provider's second sentence, which holds the reset time); the stream ends, no `done` |
| `concluding` | searching is over | `finds`, `reason` (why it stopped) |
| `summary` | the answer | `picks` (up to 10, best first, **ranked across all searches and sites**: `Item` plus `rank`, `score` (3-5, the judge's), `reason`), `overview`, `ranked_by` (`ai`; `judge_score` when the AI could not make the final pick, said in `overview`; or `none` when there are no picks), `of` (how many finds it chose from) |
| `done` | last | `stopped_because`, `searches`, `requests_claimed`, `seconds`, `finds` (EVERY id streamed), `site_notes`, `judge_failures`, `ai_exhausted` (new: `null`, or `{reason, fix, reset_at}` as in the event) |

- `stopped_because`: `enough` (14 good finds), `exhausted` (the AI had no further queries, or 3 rounds), `budget` (24 requests over all sites together, or 180 s;
  **8 requests while any printer is printing**), `no_sites` (no site could be searched), `ai_exhausted` (new: the AI's allowance
  ran out while judging; `concluding.reason` says the same).
- **When the allowance runs out mid-run** the order is `ai_exhausted`, `concluding` (`reason: ai_exhausted`), `summary`, `done`. The summary
  keeps every find already judged (`ranked_by: judge_score`, best score first, no further model call) and its `overview` begins with the
  provider's own `reason` and `fix`. If nothing had been judged yet, `picks` is `[]`, `ranked_by` is `none` and the `overview` says the
  results could not be checked. **`overview` never says "nothing I found was a good match" unless judging succeeded and found nothing.**
  The sentence "I searched and nothing I found was a good match for what you described." is reserved for exactly that case.
- **The stream is not replaced by the summary.** Every streamed `find` stays; `done.finds` lists them all, and each `summary` pick
  is also one of them. A summary is never padded: three worth showing is three, and none is `picks: []` with an `overview` that says so.
- `Item` here has `id, site, title, url, thumb_url, summary, category, designer, likes, downloads, time_note`. There are no
  `profiles`/`listed_hours`: a listing does not carry them, and `time_note` says "Print time not read yet..." so a missing time never
  reads as a short one.
- **Without the person's own Chrome** (below) MakerWorld is not searched (`site_unavailable` kind `absent`, zero requests made to it)
  and the others still are. A Chrome that goes silent mid-search is `browser`, and is not held against MakerWorld.
- Client disconnect cancels the search; the one browser tab it opened is closed.

The index is a SQLite file (`search-index.sqlite` in the hub's data directory, stamped with a schema version: any other version, or
none, reads as stale and is rebuilt on the next write) behind the `SearchIndex` interface. **Nothing crawls a site to fill it**: it
holds only the listings live searches already fetched, 3,000 rows at most, oldest out first.

## Model sites, native

The hub does the fetching, caching and courtesy; the iPhone and the Mac render.

| Site | How it is reached |
| --- | --- |
| Thingiverse | `https://api.thingiverse.com/...`, its published REST API, with an app key you apply for (`Authorization: Bearer`) |
| MyMiniFactory | `https://www.myminifactory.com/api/v2/...`, its published API, with a key you apply for |
| Printables | `POST https://api.printables.com/graphql/`, the queries its own website sends, from a plain client that says what it is (User-Agent `PrinterPilot/1.0`). Not a published API: it may change or stop working. Files download without a sign-in |
| MakerWorld | The calls its own website makes, also not a published API. One model's detail answers a plain client with the same honest User-Agent. Everything else (search, browse, comments, designers, lists) goes only through a browser a PERSON opened and cleared: their own Chrome on the hub's computer, started with DevTools on 127.0.0.1:9222, or the app's own web session (`fetch_via_client`, below). Files need the person's own sign-in |

Keys go in the Keychain with `python -m printerpilot_hub site-key <site>`, read from standard input. With no key a site is listed
with `needs_key: true` and the apps leave it out of the native screens.

**Courtesy**, on every live request including robots.txt and downloads: one request at a time per site, 1 s from the end of one to
the start of the next, 2,000 a day per site, an honest User-Agent, 429/5xx backing off 15 min doubling to 24 h (`Retry-After` is a
floor), a bot check 24 h. One request answers one thing a person did; nothing crawls. robots.txt is read before the first request of a day, except for MyMiniFactory's API, which it issues a key
for. A check is never solved or worked around.

**Refusals** carry `{"error", "reason", "fix", "fallback_url", "kind"?}`, `fallback_url` being the site's own page for what was asked,
so the app opens that instead of a dead end.

**Switching a site off.** A file named `model_sites_off` in the hub's config folder, one site id per line (`makerworld`, `printables`,
`thingiverse`, `myminifactory`; `#` starts a comment), read on every call, so no restart. A site named there is missing from
`GET /v1/sites`, answers `404` on every route, and is skipped by AI search and the chat. The apps show only the sites the hub lists.
A file that is there but cannot be read switches every site off.

**The client can be the browser.** When the hub has no cleared browser, when a site has shown the HUB a bot check, or when a call
needs the person's own sign-in (a MakerWorld download, either site's likes and collections), the hub answers `409` with
`{"fetch_via_client": {"site", "origin", "method", "path", "body"?}, "kind": "<what to normalise as>", "context": {}}`. The app makes that
ONE call in its own web session for that site and posts the raw answer to `POST /v1/sites/{site}/normalise`
`{"kind": "cards"|"collections"|"model"|"comments"|"designer"|"download", "payload": <raw site JSON>, "context": {}}`, which answers in the
shapes below. A 401, a 403 or an answer that is not JSON means a sign-in or a bot check: the app SHOWS the site's own page for the
person to complete, then asks once more. Nothing is solved, evaded or retried automatically.

`GET /v1/sites`:
```json
{"sites": [{"site": "makerworld", "title": "MakerWorld", "native": true, "needs_key": false, "why_not": null,
            "signed_in": null, "web_url": "https://makerworld.com/en"}],
 "my_printers": [{"id": "sv08-max", "name": "SV08 Max", "nozzle_mm": 0.4, "makerworld": null, "printables": "<id>"}], "my_filaments": [{"material", "colour", "printer_id"}]}
```
`makerworld` and `printables` in `my_printers` are that site's own code for the printer, null when it does not list it.

`GET /v1/sites/{site}/browse` -> `{"chips":[Chip],"sorts":[Sort],"search_sorts":[Sort],"filters":FilterSchema}`. `Chip = {"id", "title",
"kind": "feed"|"category"}`, `Sort = {"id", "title"}`. A filter a site cannot do is absent, never faked: Thingiverse
and MyMiniFactory offer only `tag=featured`. `FilterSchema` is `[{"id","title","kind":"chips"|"single"|"range"|"printers"|"filament"|"toggle",
"options":[{"id","title"}],"min"?,"max"?,"unit"?}]`. It also starts fetching the default first page, which the app's own request then shares.

`GET /v1/sites/{site}/models?q=&chip=&sort=&cursor=&<filters>` -> `{"items":[Card],"cursor","total","stale","notes"}`.
Filters as query parameters: `printers=<id>,<id>` (ids from `/v1/sites`), `nozzle=0.4,0.6`, `colour=single|multi`, `time_min`/`time_max`
(minutes), `weight_min`/`weight_max` (grams), `licence=CC0,BY,...`, `tag=featured,...`, `my_filament=material|colour|both`, `free=1`,
`ready_file=1`. `notes` carries one sentence for each filter that was approximated or not applied, so nothing is dropped silently:
  * MakerWorld lists Bambu printers only, so another make becomes "has a print profile with your nozzle".
  * Printables' own printer filter matches only models carrying a G-code sliced for that exact printer, so it is not offered; `/fits`
    works the fit out instead. Its time and weight filters are G-code properties too, and its filament filter knows material, not colour.

`Card = {"site","id","title","url","image","designer":{"id","name","avatar"},"likes","downloads","prints"|null,
"rating"|null,"multicolour"|null,"paid": false,"badges":["featured"],"fits":[printer_id...]|null}`. `fits` is the list
of printers the model is already KNOWN to fit; null when not yet known. A listing never measures anything.

`GET /v1/sites/{site}/models/{id}` -> `ModelPage`:
```json
{"site","id","title","url","images":[{"url","thumb"}],"designer":{"id","name","avatar","url"},
 "description":[{"type":"p"|"h"|"li"|"img","text"?,"url"?}],
 "licence":{"code":"BY-NC","name":"...","commercial_ok":false,"remix_ok":true,"note":"Not for commercial use."},
 "stats":{"likes","downloads","prints","makes","rating","ratings","comments"},
 "profiles":[{"id","title","printer","nozzle_mm","seconds","grams","plates","colours":[{"material","colour"}],"needs_ams",
              "matches":{"printer_id"|null,"filament":true|false|null,"fits"?:[printer_id...]},"photo"?,"photo_by"?}],
 "files":[{"id","name","kind":"stl"|"3mf"|"gcode"|"step"|"other","size"}],
 "comments_preview":[Comment],"tags":[...],"paid":false,"stale":false,"source":{"site","url","id"}}
```
Profiles are MakerWorld's print profiles and Printables' sliced G-codes; the two API sites have none (`[]`). `photo` is the picture's
address, a string. File ids are `file:<id>`, `profile:<id>` (MakerWorld, with `needs_sign_in: true`), or `stl:`/`gcode:`/`sla:`/`other:<id>`
(Printables).
Description is SAFE TEXT BLOCKS made by the hub from the site's HTML: no HTML, no script. Images inside it are kept only from the
site's own https image hosts. `licence.commercial_ok=false` must be shown prominently and again on the Print-this confirm.
`Comment = {"id","author":{"name","avatar"},"text","rating"|null,"is_make":bool,"images":[url],"created"}`. A page seen before is
served from the hub's copy, `stale: true`, when the site cannot be asked.

`GET /v1/sites/{site}/models/{id}/comments?cursor=` -> `{"items":[Comment],"cursor"}`.
`GET /v1/sites/{site}/designers/{id}?cursor=` -> `{"designer":{...,"followers","models_count"},"items":[Card],"cursor"}`.
`GET /v1/sites/recent` -> `{"items":[Card]}` (offline recently viewed).
`GET /v1/sites/{site}/mine/{likes|collections|downloads}?cursor=` -> the person's own lists on MakerWorld and Printables, one page per tap.
The session is the app's, so this is usually the `409` above. MakerWorld collections come as folders first (`{"items":[],"collections":[{"id",
"title","count","image"?,"private"?}]}`), then `?collection=<id>` for one folder. Printables keeps no list of downloads (`404` with
`fallback_url`), and neither API site has any (`404`).

`GET /v1/sites/{site}/models/{id}/fits` -> `{"printers":[{"printer_id","name","verdict":"fits"|"too_big"|"unknown","copies":int|null,
"basis":"one plain sentence"}],"headline":"Fits your SV08 Max · U1 · A1","source":{"file_id","name"}|null}`. The model's best STL (else
3MF, at most 60 MB) is downloaded once, kept (about 200 files / 2 GB) and measured by the same `adapt/fits.answer` as Library models:
copies from the footprint, then its height against the printer's printable height. An unknown printer height is `unknown` with the
copy count, NEVER `fits`. Nothing is sent to a printer. A MakerWorld file needs a sign-in, so there the answer comes from each profile's source
printer: a profile made for a bed no bigger than yours `fits`; anything else is `unknown`, NEVER `too_big`, because a big bed says
nothing about a small model. `copies` is then null and `source` is `"profiles"`.

`POST /v1/sites/{site}/models/{id}/measure` `{"file_id"?|"profile_id"?, "download_url"?}` -> `{"path","name","file_id"}`: the hub path of ONE readable model file of a
site model that is not in the Library, so the app can ask `POST /v1/adapt/fits` and show the same summary on the site's model page. It
adds nothing to the Library, slices nothing and touches no printer. `422` in plain words when nothing can be measured.

`POST /v1/sites/{site}/models/{id}/add` `{"file_id"?|"profile_id"?, "download_url"?}` -> downloads the chosen file (else the first STL/3MF) and imports it through the
SAME `LibraryStore.add` the share sheet uses, with origin `{source_site, source_url, title, author, license, thumbnail_url}`: `201
{"item": LibraryItem}`, `200` when that file was already added. **It never slices.** Files are streamed to disk and capped at 500 MB
(`413`); a link off the site's own file hosts is refused. MyMiniFactory gives files only to a signed-in person, so it answers `403
kind: "sign_in"` with the page to open. MakerWorld needs a
named `profile_id` (`422` without one) and the signed `download_url` the app fetched in the person's own session; without it the answer
is `409 fetch_via_client`, `kind: "download"`. `/measure` takes the same two.

**The chat's hand-over.** The chat assistant has no screen to answer a `409`, so when a person asks it to add a MakerWorld model it hands
the hub's own `fetch_via_client` instruction to a connected app. `GET /v1/sites/client-fetch/next?sites=makerworld&wait=25` is the app's
long poll -> `200 {"id", "fetch_via_client"}` (make that ONE request in your own signed-in session) or `204` after `wait` seconds (at most
30). `POST /v1/sites/client-fetch/{id}` `{"status","type","text"}`, or `{"status": 0, "error"}` -> `{"ok": true}`, or `404` when the chat has
stopped waiting. An app counts as reachable for 60 s after its last poll; with none, the chat says so. A sign-in or a check comes back to
the chat in words; nothing answers or retries it.

## Additional cameras (a printer can have more than one view)

A printer can have extra cameras beyond the one its own firmware offers (the first user is a Reolink on the SV08 Max,
read over RTSP). **There is no new route and no new query parameter.** An extra camera is served by exactly the routes
above, and it is listed in the printer's `cameras` array, which every client already reads.

**What a client does, in order:**

1. Read `Printer.cameras` (from `GET /v1/printers` or `GET /v1/printers/{id}`). It is an ordered list.
2. `cameras[0]` is always what it was before (the printer's own camera when it has one). **An app that knows nothing of
   extra cameras keeps showing `cameras[0]` and is unchanged.** Extras are appended AFTER the printer's own cameras.
   **This holds while the printer is disconnected too** (the first seconds after a hub restart): the printer's own camera,
   as last seen while it was connected (the hub remembers it on disk), is still listed first, with `"offline": true` and a
   `note`; its `live_url`/`snapshot_url` answer `503 {reason, fix}` until the printer reconnects. A printer the hub has
   never seen with a camera lists none of its own, and then extras may be first.
   **And while a connected printer's own camera is silent**: if it was not found and the printer did not clearly
   say it has none (a 404, or a page that is not a picture), the remembered entry keeps its place in the same way, with a
   `note` saying the camera is not answering, and the hub keeps looking (15 s, doubling to 5 minutes) until it answers.

**`keep: "top"`**: which part of this camera's picture must stay when a box is a different shape and has to crop
it. Sent for the Bambu A1 and A1 mini, whose camera sits low: the nozzle, bed and print are in the top half. Absent means
keep the middle, as every client did before. A client that shows the whole picture ignores it.
3. An entry with `"extra": true` is an additional camera: `{id, name, live_url, snapshot_url, extra: true, kind: "rtsp"}`.
   `id` is `<printer_id>-xcam-<slug of the name>`, stable across restarts. `name` is what the customer called it (for a
   switcher label). `live_url` and `snapshot_url` are paths on the hub, used exactly like the printer's own camera's.
4. A switcher is shown when `cameras.count > 1`, one button per entry, labelled with `name`. The row's picture is still the
   model render: cameras are only ever reached by that button, never as a row's picture.
5. Per camera: `GET <live_url>` (multipart MJPEG, about 3 pictures a second for an extra camera) and
   `GET <snapshot_url>` (one JPEG). Same bearer token as every other route.

`/v1/cameras/{camera_id}/live` and `/snapshot` answer `404` for an id that is not in any printer's list and `503
{reason, fix}` when the camera is listed but cannot answer. Reasons an extra camera can give, all plain English: the camera
could not be reached; it refused the user name or password; the hub could not read the camera's password from the
Keychain; there is no password saved; this Mac has no video decoder installed (ffmpeg). **The password never appears in a
response, a list entry or a log line.**

An extra camera is listed whether or not its printer is connected (it is a separate device). A printer with no extra
cameras has exactly the same `cameras` as before and no `extra` field anywhere.

**Never recorded.** The recorder and the timelapse keep their one camera per printer; extra cameras are for looking at.

**The relay (a phone away from home).** `camera:<id>` topics work for an extra camera because they go through the same
camera hub; nothing changes on the wire.

### Configuring one (hub config, `printers.json`, never an API)

In the printer's entry, next to `options`:

```json
"extra_cameras": [
  {"name": "Front", "kind": "rtsp", "host": "192.168.50.22", "mac": "02:00:5e:10:00:01", "port": 554,
   "path": "/h264Preview_01_sub", "user": "admin",
   "credential": {"keychain": {"service": "printer-credentials", "account": "side-camera-password"}}}
]
```

`kind` is `"rtsp"` (the only kind). `mac` is optional: when the address stops answering the hub looks the MAC up in the
Mac's ARP table and uses the new address (logged without any secret). `port` defaults to 554. `credential` is a Keychain
reference and nothing else, the Keychain item holding the password as plain text; a password, token or URL written into
the file is refused in words and that printer gets no extra cameras (the printer itself still connects). Use the camera's
small stream (`/h264Preview_01_sub` on a Reolink) for the live view.

## Overview, model page and action cards

- `GET /v1/overview` (read-only): the verdict line with its freshness thresholds, every printer's group and `heard_at`, and
  every action card with its buttons, worst first. Both apps draw this answer; neither works it out.
- `GET /v1/model-page?key=<model key>`: the open model page as it was left (`{key, state, updated_at}`); 404 (with words)
  when nothing is kept, and the app starts at step 1. 400 for a key that cannot be named.
- `PUT /v1/model-page` with `{"key", "state"}`: keeps the page's state (the app's own JSON, at most 64 KB, `step` one of
  `model|settings|preview`). 422 in words for anything else. The hub decides nothing from it. Forgotten after 7 days untouched.
- `DELETE /v1/model-page?key=<model key>`: forgets it; answers `{"deleted": true|false}`.
- `POST /v1/chat/threads/{id}/owlka-jobs/{job}/resend`: "Send again" on a chat job card. Asks about the SAME request (Owlka
  dedupes on its id), never a second job.
- `DELETE /v1/printers/{id}/alerts?scope=live&id=<alert id>`: the optional `id` clears that ONE alert (an action card's
  Dismiss or "It's fine"), leaving the printer's other alerts as they are. Answers `{"cleared": n}`.
- `POST /v1/printers/{id}/controls/retry`: "Try the controls again". A Bambu that refused one of the hub's own unsigned commands has skip, speed, fans, temperatures, light, console and start withheld for up to 12 hours (never stop, pause or resume; the note `bambu-signed-commands-only` carries `retry: true` while this applies). This forgets it now; the next refusal of the hub's own command is learned again. Sends nothing to the printer. `{forgotten: bool, capabilities: [..]}`; `404` for an unknown printer. The app shows a **Try the controls again** button under that note (`PrinterNote.retry`) which calls this and reloads the printer.
- A Bambu control command (stop, pause, speed, ...) that gets NO answer while the verify HMS was ALREADY showing before it was sent is `502 {error: "printer_did_not_confirm", reason, fix}` (audit decision `sent_unconfirmed`, outcome `unconfirmed`): "No confirmation from the printer ... check its screen". It is not a refusal: nothing is learned and no `refusal` key is set, because an old HMS cannot show that THIS command (for instance a Stop that worked) was refused. Only a reply carrying the hub's own sequence id, or the HMS newly appearing, counts as a refusal.
- `POST /v1/printers/{id}/alerts/{alert}/restore`: Undo for that Dismiss / "It's fine". Lifts the alert's suppression so it is
  shown again IF the printer is still reporting it; nothing is invented. Answers `{"restored": true|false}` (false: the
  printer no longer reports it, or it was never dismissed); 404 for an unknown printer.
- `POST /v1/slicer/jobs/{id}/cancel`: stop a running slice (the model page's "Cancel slicing"). The OrcaSlicer process group
  is killed and the job reports `state: "cancelled"` with NO `result`, so nothing from it can be queued. 404 for a job the
  hub does not know; 409 in words ("That slice had already finished") for one that was not queued or running.

## Truth of state (robustness round, workstream B; all additive, an older app ignores every key)

**Printer payload** (`/v1/printers`, `/v1/printers/{id}`):
- `job.paused`: `null` unless paused, else `{since (ISO, from the printer's own log when it pins the pause), kind, text, nozzle_hot, bed_hot}`.
  `kind` is `colour_change | runout | user | error | door | unknown`. `colour_change` when the file position sits at a planned
  pause (the slicer's M600 / M0) or the pause landed inside the last forecast's window, and the printer gave no cause of its own
  (`pause_reason.kind` is then `colour_change` too). `door` / `runout` / `colour_change` also come from `job.stage` when the
  Bambu driver supplies it (read defensively). A heater is "hot" at 50 C or over, or with a target above zero.
- `job.finish_confidence`: `measured | header | unknown`, on a printing or paused job. `unknown` with `eta_at`, `eta_str`,
  `remaining_s` all `null` (and `eta_confidence` 0) when the file header contradicts the file (name says 30 layers / 1 h 20, header says
  722 layers / 23 h) and no live pace has been measured; apps show "Working it out".
- `job.elapsed_s`: filled from `job.started_at` for a printing or paused job whose printer did not say. `job.started_at` falls
  back to the hub's own print record (the one Jobs history uses) when the printer reports none.
- `plate`: `{state: "occupied" | "clear" | "unknown", since, file}`. A print that ends (any way) sets occupied; one that starts
  sets clear; kept on disk, so it survives a hub restart. An idle printer the hub never saw print is `unknown`.
- `POST /v1/printers/{id}/plate_cleared`: sets the plate clear. Hub bookkeeping only; nothing is sent to the printer, so it
  works while the printer is off. Answers `{plate: {...}}`; 404 for an unknown printer.

**Overview** (`GET /v1/overview`):
- `printers[].group` gains `done` (print over, plate occupied); it counts in the headline ("1 needs you: Bambu A1 is done, take the
  part off") with no card. `printers[].plate` is the same object as above; `printers[].short` carries the words.
- `cards[].placement`: `beside` while the printer is printing or paused, else `replace`. `cards[].printer_only`: true when no
  button can act and the body says what to do on the printer ("On the printer or in Bambu Handy: use filament from another slot, then tap Resume.").
- A card's buttons are only those the printer's `capabilities` allow (pause, resume, stop, load filament, skip).
- Recorder faults are a card of `kind: "recording_fault"`, `severity: "info"`: never part of "N need you". Their minute counts
  are said in hours and days ("about 35 hours"), counted from when the fault began.
- A planned pause has its own card, `kind: "paused_colour"`.

**Cameras**: an unreachable camera is remembered (2 s, doubling to 60 s); `/v1/cameras/{id}/live` and `/snapshot` then answer
`503` at once with `Retry-After: <seconds>` and `{retry_after_s}` without touching the printer.

**Notices**: a pause notice for a pause that is over is past tense and carries no instruction ("It paused at 00:33 for a colour change.").
