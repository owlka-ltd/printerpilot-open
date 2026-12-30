# Hub API extensions required by PrinterPilot 2 (parity with the old app)

`HUB-API-CONTRACT.md` v1 does not carry everything the old direct-to-printer app did. The app already calls each endpoint below through a named
`HubAPI` method and the built-in `MockHub` serves fixture data for it, so the hub side can
implement against working client code. Every field is optional on the wire: a v1 hub still
works, and the matching screen simply shows "not available".

All keys are snake_case, all times ISO-8601 UTC, auth is the same bearer token.

## 1. Extra fields on `Printer`

| Field | Type | Used for |
| --- | --- | --- |
| `host` | string | Printer settings page |
| `connection` | string | Connection label ("hub"); the app adds its own route (home / Tailscale) |
| `speed_factor` | number, 1.0 = 100 % | Status, speed slider start value |
| `live_velocity` | number, mm/s | Status |
| `z_offset` | number, mm | Klipper `gcode_move.homing_origin[2]`: the live Z offset. Shown beside the nudge buttons on the live print screen (only where the printer declares the `z_offset` capability) |
| `flow_factor` | number, 1.0 = 100 % | Klipper `gcode_move.extrude_factor`: the live flow. The live print controls offer flow ONLY when this is present (a Bambu has no flow command and never sends it). Added |
| `light_on` | bool | The work light as the printer reports it: SV08 Max `output_pin main_led.value`, U1 `led cavity_led.color_data`, Bambu `lights_report` `chamber_light` (flashing counts as on). Absent when the printer reports no light we know. Added |
| `mcu_temp`, `host_temp` | number, deg C | Status (SV08); orange above 70 / 75 |
| `speed_level` | string | Bambu A1: Silent / Standard / Sport / Ludicrous |
| `alpha` | number | Alpha (EMA) readout from the current speed-graph entry |
| `fans` | `[{name, label, pct, controllable}]` | Fan sliders (controllable) and read-only fans |
| `image_url` | string | A real photograph of that printer in its configuration, served by the hub. Optional: the app falls back to its line-art illustration per family shape, and **never asks the customer to photograph their printer** |

`Printer.job` gains optional `elapsed_s`, `remaining_s`, `eta_method`, `eta_basis`, `eta_sources` and `eta_str` (the hub's formatted finish, e.g. "Fri
04:04"). `eta_confidence` may be a label (`high` / `medium` / `low`) or a number 0-1; the app maps numbers (>= 0.75 high, >= 0.4 medium). If the hub
sends no ETA at all the app falls back to pace: `elapsed / progress - elapsed` once progress >= 5 % (`EtaInfo.paceFloor`, mirroring
`eta_blend.PACE_ONLY_FLOOR`; it was 1 % until then, which turned the hub's honest silence into a 128-hour finish time) and elapsed > 30 s.
`job.slicer_estimate_s` (optional, additive) is the file's own claim about its length; the hub uses it to fence every early estimate
(`eta_blend.within_the_files_claim`) and the app does not read it. `temps.chamber` carries the U1 cavity sensor and the A1 chamber.

Capability strings added: `jog`, `extrude` (idle-only moves and extrusion). `home` rides with `jog`.

### `eta_method` — every token, and who emits it

| `eta_method` | Emitted by | What the number rests on |
| --- | --- | --- |
| `prior` | Moonraker (`eta_blend`) | this printer's own completed runs of this exact file |
| `slicer` | Moonraker (`eta_blend`) | the slicer's estimate from the file's metadata, calibrated by this printer's measured bias where there is one |
| `prior+slicer` | Moonraker (`eta_blend`) | both, weighted by how far they disagree. **Not a claim that they agree** — `eta_blend` uses both whenever both exist and states the disagreement in `eta_basis` |
| `blend` | Moonraker (`eta_blend`) | a baseline (any of the three rows above) handing over to the observed pace across the first third of the print |
| `pace` | Moonraker (`eta_blend`); Bambu (`layer_pace`); also the APP's own client-side fallback | how fast the print has actually gone. On a Klipper printer `print_duration / progress`; on a Bambu, the time each measured layer really took against the time the hub's kept copy of the file gave it (`M73 R` at each `M73 L`), recent layers at the current speed mode weighted most, applied to the file's time still to go. A Bambu `pace` job also carries `printer_remaining_s`, the printer's own countdown it replaced |
| `gcode` | Bambu | the printer's own estimate from the sliced file. Only while `layer_pace` cannot do better: no kept file or its layer scan not finished, a file whose layer count is not this print's, under 5% (or 20 min) of the file done, or an implausible ratio |
| `daemon` | the speed-daemon overlay (`analytics.overlay`), **only for a print the hub itself could not estimate** (since; before that it replaced whichever of the above produced the number, which is why 77 % of published finish times were the daemon's), and only after the same 5 % floor and file-claim fence the hub's own answer faces | the daemon's own profile |

**The app must have a sentence for each.** Previously, `EtaInfo.methodSentence` knew `daemon`, `gcode` and `pace` only, so the
five `eta_blend` tokens — i.e. every printer the user owns, the SV08 Max, the Snapmaker U1 and the K1 Max — landed on the generic
"Estimated by the app." The finish time was right and the line underneath it was a shrug. Pinned by
`ParityTests.testEveryMethodTheHubCanSendHasItsOwnSentence`.

### `eta_basis` — THE HUB OWNS THE SENTENCE

A string, already in plain English, that the phone shows under the finish time verbatim:

> "Based on your last 3 runs of this file (82%) and how the print is actually going (18%). The layer
> count (the last 20 layers) agrees with it."

`eta_sources` is the same answer in tokens — a subset of `prior` / `slicer` / `pace` — and is **for
the chat tools and for debugging, not for the phone**. The app decodes `eta_basis` and deliberately
does not decode `eta_sources`: a second field saying the same thing in tokens is a second thing to
keep in step.

**Why the hub and not the app.** `eta_method` is one token and cannot carry a weight ("82% / 18%"),
a corroborating instrument ("the layer count agrees with it"), or a caveat ("running at 300% speed,
which your history does not record" / "your history and the slicer do not agree about this file").
The component that computes the weights is the only one that can describe them, and two owners of
one sentence is how they drift. So the app never builds, merges into, appends to or summarises this
string. Built in `eta_blend.Blend.basis`; there is exactly one author.

**The bar the wording is held to.** It may never claim more than the method earned. A lone basis is
capped at `CONF_LONE_BASIS_CAP` = 0.60 confidence precisely so that "Reliable" means two instruments
agreeing, so a one-basis sentence that read as corroborated would hand back the confidence the cap
had just taken away. Measured instrument errors, against 229 real mid-print instants, are in §3d
("Every number names its instrument and that instrument's measured error") — the slicer's raw
remaining-minutes at 0.27% median, byte position 1.92%, layer count 9.30%. Those figures are why
the layer count is a CORROBORATOR and never moves the finish time.

**When it is absent, and the app's fallback.** Three honest cases, all of which fall back to
`methodSentence(eta_method)` — plus a fourth, below, where the app refuses it even though it arrived:

1. A hub too old to send it.
2. A driver that does not build one — **Bambu does not**; only Moonraker does.
3. `eta_method == "daemon"`. The overlay replaces `eta_at` / `eta_str` / `remaining_s` with the
   daemon's and **deletes `eta_basis` and `eta_sources`**, because they describe the arithmetic that
   produced the number it just threw away. Leaving them would print a paragraph of `eta_blend`
   weights under a finish time `eta_blend` did not produce. Deleted rather than reworded: the
   daemon's own computation is not described anywhere the hub can read, and inventing a sentence
   there would make the overlay a second author. Same reasoning, and the same code path, as the
   `eta_note` rewrite beside it. Pinned by
   `test_eta_consistency.test_the_basis_sentence_never_outlives_the_number_it_describes`.

An empty or whitespace-only `eta_basis` is treated as absent, so a blank line never reaches the
screen.

**The fourth case: the app ignores `eta_basis` unless the hub also supplied the number.** When the
hub sends neither `eta_at` nor `remaining_s` the app computes its own pace estimate
(`elapsed / progress - elapsed`), and a sentence describing the hub's arithmetic must not be printed
under a number the app worked out. No live hub can reach this — the drivers set `eta_basis` only
inside the branch that sets `eta_at` — and the guard is in `EtaInfo.basisSentence` anyway, because
the guarantee belongs beside the words it governs rather than in a driver invariant two
repositories away. Pinned by
`ParityTests.testTheAppsOwnPaceEstimateNeverBorrowsTheHubsSentence`.

## 2. Read endpoints

- `GET /v1/printers/{id}/analytics` -> `{speed_graph:[{layer, alpha, optimal_pct, status}], eta_history:[{elapsed_h, finish_str, finish_ts, progress, remaining_h}]}` `status` is `past` / `current` /
  `future`; `finish_ts` is Unix seconds; `elapsed_h` and `remaining_h` are hours; `progress` is a percentage (0-100), not a fraction. `speed_graph` is the Mac mini daemon's G-code speed profile, else the
  printer's own (where its driver has one), else the hub's own reading of its kept copy of the job file (`layer_profile.py`), so every printer has it, Bambu included. `alpha` is the daemon's per-layer `(v^2
  - jv^2) / (accel x mean extrusion segment)` and `optimal_pct` its `100 / sqrt(alpha)`; a file that sets no acceleration gets no graph rather than an invented one, and the graph is empty for the first poll
  or two of a print the hub has not read before. `eta_history` has two sources, and **the daemon's series wins whenever it has one**; the two are never merged, because a chart stitched from two estimators
  misstates how the prediction moved. When the daemon supplies none (no daemon, or one that cannot see this printer) the hub serves **its own samples**: one point each time it refreshes a printer's status
  and the predicted finish or progress has moved (at most one a minute), taken after the daemon overlay so it is the ETA the app was shown. Every printer the hub can see has them, so a customer with no
  daemon still gets the chart. Only the newest print's points are returned. Kept for the 10 newest prints per printer and for 14 days after a print's last point, at most 2,000 points a print. A history the
  hub cannot read returns 503, never an empty list; write failures and the point cap are counted in `GET /v1/health` under `eta_history`.
- `GET /v1/printers/{id}/objects` ->
  `{bed:{width,height}, current_object, excluded:[name], objects:[{name, center:[x,y], polygon:[[x,y]]}]}`
  Bed size is per printer (SV08 500 x 500, U1 271 x 335). Empty `objects` when EXCLUDE_OBJECT is off.
- `GET /v1/printers/{id}/files` -> `[{path, name, size, modified}]`
- `GET /v1/printers/{id}/files/metadata?path=` ->
  `{estimated_time_s, filament_total_mm, filament_weight_g, layer_height, object_height, slicer, thumbnail_url}`
- `GET /v1/printers/{id}/jobs` -> `[{job_id, file, status, started_at, ended_at, duration_s}]`
  (`status`: completed / cancelled / error). The app shows the newest 20 as "Recent prints".
- `DELETE /v1/printers/{id}/alerts[?scope=live|resolved|all]` -> clears the persisted alerts for that printer; cleared
  rows move to `alert_history`, they are not destroyed. `scope=live` clears only conditions still standing (the
  "Needs you" Clear), `scope=resolved` only resolved notes, `all` (the default, and what a build without the
  parameter gets) both. Any other value is a 400. Returns `{"cleared": n}`.
- `PUT /v1/notification-prefs` -> `{events:{print_started, print_complete, print_paused, print_error, print_cancelled, custom_watches, ai_failure, eta_method_change, connection: bool},
  ai_check_interval_s:{printer_id: seconds}}` The hub must apply these when it generates pushes (they work with the app closed). Each push should carry `event` in its payload (`print_started`,
  `print_complete`, `print_paused`, `print_resumed`, `print_error`, `print_cancelled`, `watch_triggered`, `ai_failure`, `eta_method_change`, `connection_lost`, `connection_restored`); the app
  applies the same switches to a push that lands while it is open. **`plate_empty`** is one more event name, deliberately WITHOUT a switch: the hub looked at the camera frames it records and the
  build plate looks empty while the printer says it is printing. It rides on the alert `id: "plate-empty"` (level `error`, in `alerts` while the print is live) and its text claims only what the
  camera showed. Alert only: the hub never pauses or cancels anything because of it. Switch the detector off with `PRINTERPILOT_PLATE_WATCH=0` in the hub's environment. Design and measurements:
  `hub/printerpilot_hub/plate_watch.py`.
- `GET /v1/library` -> `{items: [{id, name, kind: "project"|"model", detail?, thumbnail_url?, updated_at?}]}` Backs the **Make**
  tab. Added with the four-tab reshape; the app shipped the client before the hub implemented it (it now does: see
  `HUB-API-CONTRACT.md`, "Library"), and because **a hub that answers 404 is handled**: Make then shows an honest empty state
  rather than an error or a blank screen. A bare JSON array is also accepted. Every field except `id`, `name` and `kind` is
  optional. The full Library contract (projects, models, lists, auto-adapt readiness) is specified separately in
  `SPEC-MODEL-LIBRARY.md`; this endpoint is the read-only slice the Make tab needs today.
- `POST /register-device` `{device_token, bundle_id}` (bearer auth) - APNs registration against the
  configured hub host. Not in v1; the old conversation server had it.
- `PATCH /v1/printers/{id}` additionally accepts `host`, `camera_port`, `credentials{serial, access_code, ...}`
  and reconnects the driver ("Apply and reconnect").

## 3. Command actions (`POST /v1/printers/{id}/commands`)

New or specified-further actions. All go through the same `expect_state` / 409 / 428 rules.

| action | args | Notes |
| --- | --- | --- |
| `jog` | `{axis: "X"/"Y"/"Z", distance: mm}` | Idle only; mid-print = 428 card |
| `home` | `{axes: "XY" / "Z" / "ALL"}` | Idle only |
| `extrude` | `{length: mm (negative = retract), speed: mm/s}` | Idle only |
| `calibrate` | `{kind: "qgl" / "bed_mesh"}` | Idle only; app asks first |
| `exclude_object` | `{names: [string]}` | One call for the whole selection so the user sees ONE card. It is not on the printer-safety allowlist, so mid-print it returns 428 |
| `light` | `{on: bool}` or `{on: true, mode: "flashing"}` | Bambu: map to the real MQTT `system` command `ledctrl` with `led_node: "chamber_light"`, `led_mode: "on"/"off"/"flashing"` (flashing: `led_on_time` / `led_off_time` 500, `loop_times` 0, `interval_time` 0). The old app sent a wrong command |
| `speed` / `flow` | `{pct}` | Inside 50-150 / 80-120 passes; outside returns 428 (the old slider allowed 50-250) |
| `temp` | `{heater: "nozzle"/"bed", tool?: "1", target}` | Mid-print = 428 |
| `gcode` | `{line}` | Console. The 2xx body should be `{"response": "<the printer's reply text>"}` so the console can show it |
| `gcode` `M112`, `FIRMWARE_RESTART`, `RESTART` | | Always 428 (the emergency-stop button and the console quick buttons rely on this) |
| `start` | `{file}` | The app confirms ("Start print?") before sending |
| `stop` | | Klipper SV08: `CANCEL_PRINT_CONFIRMED`; U1: its own `CANCEL_PRINT` through a card; A1: MQTT stop |

## 5. Model import and adapt inspection (share sheet route)

Added with the share extension (`SPEC-MODEL-LIBRARY.md` section 1.1). Both are optional: a hub that
answers **404** is handled. On a 404 from import the app keeps the model on the phone and says the hub
cannot take models yet; on a 404 from inspect it silently shows just the Library add.

- `POST /v1/library/models` -> the new `LibraryItem` (200 or 201). **`multipart/form-data`**, chosen over
  base64 because a 3MF can be tens of MB and base64 adds a third and forces the whole body into memory;
  the app streams the file from disk. Two parts:
  - `metadata` (`application/json`, snake_case):
    `{client_id, kind: "file"|"bookmark", filename?, source_url?, source_site?, title?, author?, license?, thumbnail_url?}`
  - `file` (`application/octet-stream`, with `filename=`): present for `kind: "file"`, **absent for a bookmark**.
  `client_id` is an **idempotency key** (the app's inbox item id). The app re-sends after a crash or a lost
  connection, so a second POST with the same `client_id` MUST return the existing entry, not add another.
  A bookmark stores `source_url`, `source_site`, `title`, `author`, `license`, `thumbnail_url` and nothing
  else: never a copy of the page (`SPEC-MODEL-LIBRARY.md` section 1.2). The filename has already been
  reduced to a single safe component, but the hub must still not use it as a path.
- `GET /v1/library` items gain optional `path` (hub-side path of the stored file, the argument to
  inspect; absent for a bookmark), `bookmark` (bool), `source_url`, `source_site`, `author`, `license`.
- `POST /v1/adapt/inspect` `{path}` -> the adapt engine's answer, of which the app reads only `sentence`
  (one plain sentence, e.g. "Made for a Bambu Lab A1 ... You have a Snapmaker U1."). **Optional.** Called
  right after a successful import of a file. If `sentence` is absent the app falls back to the older
  `{summary?, source_printer?}` shape, else shows nothing. Any error, a 404 above all, is ignored. Other
  fields (`origin`, `printers`, ...) are ignored.

## 3b. AI helpers (`/v1/llm/*`)

These routes shipped before this document existed and were never written down here. Recorded now
because the `GET` response grew fields that the app's behaviour depends on, and a field whose meaning
lives only in two codebases is a field that drifts.

`GET /v1/llm/providers` -> `{default, providers: [Provider], claude_on_this_mac}`

| Field on `Provider` | Type | What it means |
| --- | --- | --- |
| `id`, `kind`, `model`, `base_url`, `enabled`, `is_default` | | as before |
| `has_key` | bool | a key IS saved for this provider |
| `needs_key` | bool | this route needs a key AT ALL. **The app must not infer this.** It used to work it out as "no key saved and not a local model, therefore it needs one" -- true of every route that existed then, and wrong the moment the subscription route arrived: that route has no key and is not local, so a working AI read as "Needs a key" and the customer was sent to buy one |
| `needs_endpoint` | bool | the route has a web address at all. False for the subscription route, whose `base_url` is the empty string rather than a plausible URL nothing ever fetches |
| `models` | [string] | the models to OFFER, best first. Real model ids, not the prefix strings the capability table matches on |
| `default_model` | string | what the hub uses when none is chosen; `""` for a kind with no sensible default (`openai_compatible` points at anything from Ollama to Groq) |

`claude_on_this_mac` -> `{usable: bool, reason: string, fix: string}`. Whether the Mac running the hub
has a Claude Code that answers with no key. **Absent on an older hub, and absent means "we did not
ask", NOT "no"** -- telling someone there is no Claude when we never looked sends them off to buy a key
they do not need.

`needs_key` and `needs_endpoint` are **absent on an older hub, and the app defaults both to `true`**, so
such a hub behaves exactly as it does today.

The `claude_cli` kind needs no key and no address: it runs the `claude` command already signed in on
that Mac. The hub configures it by itself when it finds one and nothing else is set up -- it never
overwrites a choice, never resurrects a provider that was switched off, and never writes a key.
`PRINTERPILOT_NO_AI_AUTOSETUP` switches that off entirely.

`PUT /v1/llm/providers/{id}` takes `{kind?, model?, base_url?, key?, enabled?, default?}`. **`model` is
now optional**: omitted, the hub uses `DEFAULT_MODEL` for the kind and only refuses when that kind has
none.

## 3c. Generation should be a job, not a held request (written down, NOT built)

`POST /v1/ask/design` and `POST /v1/ask/design/options` both answer synchronously, and since the
generator was wired in they are slow: **19-69 s for one design and 144-294 s for three to five**,
measured on four and three real briefs with `hub/scripts/measure_variants.py`. The phone therefore
holds one HTTP request open for up to ten minutes (`AskTimeouts` in `HubClient.swift`).

**That shape is wrong, and the timeout is a stopgap, not the fix.** Three things are wrong with it:

- it does not survive the app being backgrounded, which on a five-minute wait is the normal case, not
  the edge case;
- there is nothing to show the customer while it runs beyond a spinner, because the hub reports
  nothing until it is finished — and it knows plenty worth saying ("writing the fourth design",
  "two of four have passed their checks");
- a dropped connection throws away work that completed on the Mac.

**The shape that is right already exists in this hub for the slicer.** `POST
/v1/cad/options/{id}/print-time` returns `202` with a job, and `GET /v1/cad/jobs/{id}` is polled. The
same applies here: return `202` with a `job_id` at once, let the job carry per-design progress
(`designs: [{title, state: writing|building|checking|passed|dropped}]`), and keep the finished option
set reachable at `GET /v1/cad/options/{id}` as it already is. The one new thing needed is progress
*within* a job, which `CadJob.items` is close to carrying already.

Deliberately not built for build 12: it is a route change plus a screen that polls plus a job model,
which is more than that build should carry. Whoever picks it up should also delete the raised
`AskTimeouts` limits in the same change, because once generation is a job no request is held open and
a 600-second ceiling would only mean waiting ten minutes to be told a poll failed.

## 3d. `/v1/chat` — full Claude with tools (HUB SIDE BUILT; the app side is NOT)

The chat is a full Claude session, not a scoped one.
This is not another `/v1/ask/*`: there is no fixed menu. The model has tools, a loop, and the printer's
live state, its own config and macros, the G-code it is printing now, the print history and the
customer's files within reach, and it can ask a question BACK.

Code: `hub/printerpilot_hub/chat/`. Read `printer_tools.py`'s docstring for the enumeration of what is
exposed and why each one is safe, and `facts.py` for measured-versus-inferred.

**The full-power engine (shell, web, files) and Owlka's safety check.** `chat/agent_engine.py` runs one `claude -p` per turn only
where the owner's `chat_engine.json` or `CUSTOMER_AGENT_CHAT` (ON) turns it on, AND `printerpilot-gate` (`hub/gate`, Owlka's own
classifier and reviewer at a pinned rev) is installed and passes its self-test. Every built-in step goes through it; the hub's own
`mcp__pp__*` tools carry their own gate. A step Owlka will not pass goes back to the agent with the concern. The agent may then
call `ask_customer_to_approve` (refusal id + one sentence of why), which ends the turn with a proposal of `kind: "approval"`. A
money step is always put to the customer the same way. The customer answers with `approval: {card_id, approve}` on the next turn
(`docs/HUB-API-CONTRACT.md`); a yes lets exactly that step run once, for 15 minutes.

### The routes

| Route | Shape |
| --- | --- |
| `POST /v1/chat/threads` | `201 {thread_id, ...}` |
| `GET /v1/chat/threads` | `{threads: [{thread_id, title, status, updated, turns, measurements, pending_question?}]}` |
| `GET /v1/chat/threads/{id}` | the above plus `transcript` and `measured` |
| | **A PHONE CLIENT MUST WALK IT IN PAGES** (`?paged=1&from=&measured_from=`, follow `next_from` then `next_measured_from` until both are null). The full answer can exceed the relay's 1 MiB limit (measured: four 200 KB tool results do), the hub then answers `413`, and a `413` is the same size next time: never offer "Try again" for it. Pinned by `hub/tests/test_chat_thread_paging.py::test_no_phone_code_reads_a_chat_thread_without_paging`. |
| `DELETE /v1/chat/threads/{id}` | `{deleted}` |
| `POST /v1/chat/threads/{id}/turns` | `{message}` → **`202`** `{job_id, state, note, steps}` + `Location` |
| `GET /v1/chat/jobs/{id}` | the job, with `result` once it is finished |

**It is a job from the first line, deliberately, for the reasons in §3c above.** A turn is a loop of
model calls with printer reads between them, and `measure_progress` alone can legitimately run for
fifteen minutes. Poll `jobs/{id}`; `steps` carries `[{tool, state, note, message}]` so there is
something true to show — "searched the running file" — instead of a spinner.

### Three result shapes, and `kind` says which

```
{"kind": "answer",   "text": …, "findings": […], "proposals": […], "measured": […], "budgets": […]}
{"kind": "question", "question": …, "why_i_need_it": …, "options": […], "proposals": […]}
{"kind": "refusal",  "text": …, "fix": …}
```

Job `state` is `queued | running | done | failed | needs_answer`. **`needs_answer` is not an error.**
The assistant has asked something; the thread holds it in `pending_question`; answering is just another
`POST …/turns` with the answer as the message.

### `findings` — what it MEASURED, what it WORKED OUT, and what is IMPOSSIBLE

Every finding is `{claim, basis, from: [refs], note?}`. **`basis` has THREE values, not two:**

| `basis` | What it means | How the phone should read it |
| --- | --- | --- |
| `measured` | the hub measured it, and the `from` refs resolve to real measurements | may carry a badge; it is a fact |
| `inferred` | worked out, or demoted from `measured` — `note` says which and why | a view, not a fact; never badged |
| `impossible` | it contradicts a measured quantity that cannot be exceeded; `note` names the quantity | **the claim is wrong**, however it was reasoned |

`measured` (the top-level key) is the list of `{ref, what, value, how, at, watched_for_s?}` rows the
refs point at. `budgets` is the list of `{name, remaining, unit, how, at}` the `impossible` verdicts
were tested against.

Four demotions, all performed by the hub and never by the model: a claim calling itself measured that
cites nothing; one citing a measurement that never happened; one about a **rate or a finish time** with
no watched window behind it; and one about a rate or a finish time whose longest watched window is
**under 120 seconds**. The last two are the direct answer to six different ETAs for one print in one
night (`a-hypothesis-relayed-to-a-user-is-a-claim`) — a two-minute sample of that print said 06:06 and a
four-minute sample said 08:10, so a stamp alone is not enough and the window has to be long enough to
mean something.

**`impossible` outranks `measured`**, deliberately: on the night this was written the
measured-looking answers were the wrong ones, and what settled it was arithmetic rather than judgement
— about a quarter of the file remained and twenty-nine layers at 1.8% each needs twice that. A finding
may state `implies: {budget, amount}`, what its answer would have to spend; the hub compares that
against what it measured. A finding that states nothing is left exactly as it was — silence is not a
verdict, because an over-eager impossibility claim would be the same disease in a new coat.

A finding that states an implication the hub held **no budget for** keeps its basis and gains a `note`
saying it could not be checked, so "checked and fine" and "not checked" are distinguishable on the
phone. That matters because `budgets` is often empty: there is no automatic budget unless **exactly
one** printer is printing, since `file_remaining_pct` names no printer and a budget measured on the
wrong machine could refute a correct claim. With two running, the assistant must use the
printer-scoped check instead.

**The budget used is the ROOMIER of the reading the model was given and the reading at answer time.**
A turn can run for minutes, so the figure moves while the model reasons; comparing against the newer,
smaller one would mark "the remaining 25%" impossible because the print reached 24% in the meantime.
Calling a right answer impossible is the worst thing this check can do, so it is built to refute less.

**The phone must render all three differently and must never collapse them.** An enum over two cases
will not decode `impossible`.

### Every number names its instrument and that instrument's measured error

A figure on its own cannot be audited. So each row in `measured` carries `source`, `source_is`,
`typical_error_pct`, `worst_error_pct`, `error_measured_over_n_instants` and, where one applies,
`source_caveat`; and a finding built on them carries `sources` plus `from_what`, a ready-made phrase
("the slicer's own remaining-time figure, typically within 0.27% (worst 0.38% over 229 readings)").

**Measured on 229 real mid-print instants against each run's own `print_duration`:**

| source | median error | p90 |
| --- | --- | --- |
| the slicer's raw remaining-minutes | **0.27%** | **0.38%** |
| the slicer's M73 time-percent (what the hub uses) | 1.35% | 3.24% |
| byte position | 1.92% | 2.97% |
| layer count, recent rate | 9.30% | 12.63% |

That table exists because the opposite conclusion was nearly relayed to the user: byte position was judged the better instrument,
and it is not. **Two measures of position agreeing with each other says nothing about which of them tracks time.**

**One honest ambiguity is reported rather than hidden.** With no M73 marker in the file, Klipper mirrors
the byte position into the same field, and nothing distinguishes the two from outside — so the hub says
so in `source_caveat` instead of quoting the better of the two figures. The phone must show that caveat.

**A claim about a rate or a finish time that names no instrument is demoted to `inferred`**, the same
way one with no watched window is. Non-rate claims are not held to this.

### `proposals` — a command the customer has to confirm

The model has **no confirm token and cannot approve its own card**. When the safety gate requires
confirmation, the tool returns the card and it arrives on the result as
`[{printer_id, action, args, state, title, what_happens, why_risky}]`. The phone offers it and, if the
customer accepts, sends it to **the command route it already uses** — `POST /v1/printers/{id}/commands`
with `expect_state`, taking the `428` + `confirm_token` round trip exactly as it does today. There is no
new approval path and nothing here needs one.

### What the iPhone app needs built (NOT built; needs Swift)

1. **`HubClient`**: the six calls above, plus a poller for `jobs/{id}`. Reuse the `CadJob` polling the
   slicer print-time screen already has; the shape is the same. **Do not add a chat entry to
   `AskTimeouts`** — nothing is held open on this route, and a long ceiling would only mean waiting to
   be told a poll failed.
2. **Codable models**: `ChatThread`, `ChatJob`, `ChatResult` as an enum over `kind`, `Finding` with
   `basis` **over three cases** (`measured` / `inferred` / `impossible`), `Observation`, `Budget`,
   `CommandProposal`. Decode an unknown `basis` or `kind` as the most cautious case rather than
   throwing: an older app meeting a newer hub must still show the conversation.
3. **A conversation screen**: transcript, composer, and a live step list while a job runs.
4. **A question card** for `needs_answer`: the question, `why_i_need_it`, the options as taps, and a
   free-text fallback. It must look like a question, not like an answer that failed.
5. **Finding rendering**: the three bases visibly different, with the measurement reachable (what, how,
   when, how long it watched) and, for an `impossible` finding, the budget it contradicts. A `measured`
   finding must render `from_what` beside the number, and `source_caveat` where present — a figure shown
   without its instrument is exactly what this shape exists to prevent.
6. **Proposal rendering**: `what_happens` and `why_risky` verbatim, then the existing command +
   confirm-token flow on accept.
7. **Resuming**: a thread whose `status` is `interrupted` shows what was measured and an "ask again to
   carry on" affordance, rather than a spinner for a job that no longer exists.
8. **`MockHubFixtures`**: fixtures for all three shapes. Per ledger U3, a fixture must not claim a
   capability the hub lacks — so no fixture may show a `measured` finding whose refs are absent.

### Not built here, and not guessed at

**Superseded for the hub's own executor:** the band ledger W asked for is now in `safety_profiles.json` (`temp`): mid-print, a
nozzle target of 170-300 and a bed target of 40-110 pass without a card, and OFF or anything colder still cards -- the exact
"parse the S value, a safe band, never zero" shape ledger W describes. Pinned by `hub/tests/test_live_controls.py`. This is the
APP's command route; Claude's own `printer-safety-check.sh` hook is a different gate and is untouched. A temperature change
proposed by the assistant goes through the same route, so inside the band it is one round trip.

### The self-development tools (devd)

Present in a conversation ONLY when developer mode is on (`<config>/developer.json` `{"developer_mode": true}`) and the
caller is the hub's owner (`server._is_developer`). A customer's hub has no such file, so they do not exist there.
`chat/dev_tools.py`:

| Tool | What it does |
| --- | --- |
| `hand_to_owlka(request, attachments?, title?)` | Replaces `request_change` / `follow_up_change` (retired). The shared engine's tool, not a `dev_tools` one: one `POST /task` to Owlka's card server, which opens a visible Owlka tab working in `~/code/PrinterPilot`; the outcome is posted back into this conversation. The hub deploy waits for the user's release card in Owlka. devd answers `POST /v1/jobs` with 410. |
| `answer_change(job_id, text)` | Passes the user's answer to the job's developer. (A direct reply to the question does the same without the model.) |
| `change_status(job_id?)` | One job with its last messages, or the recent jobs plus the kill switch and deploy-block state. |
| `release_change()` | Releases every merged change waiting (one release per round). Same as answering "Release". |
| `stop_dev()` / `start_dev()` | Writes / removes `~/.claude/kill_switch_printerpilot_devd`. |

## 6. Colours and the tool map — which head prints which of a file's tools

**Built hub-side. The screen is NOT built and is not specified here beyond the fields.**

### What went wrong, measured

`10x_Owl_Beacon_U1_5h48m.gcode` was started on the Snapmaker U1 with a bare `POST /printer/print/start`, which carries a filename
and nothing else. A multi-tool G-code file addresses its colours as `T0`, `T1`, … — **indices into a mapping, not head numbers**.
With no mapping the printer fell back to the identity, so the file's `T0` went to head 0, which held black. The file wanted
yellow. It printed **2 h 49 m in the wrong colour** before the user cancelled it.

Read back from the printer, read-only, while it was mid-print on the correctly-started run:

```
print_task_config.extruders_used     = [false, true, false, true]
print_task_config.extruder_map_table = [3, 1, 2, 3, 0, 0, …]   # file tool -> physical head
```

So `T0` belongs on head 3 and `T1` on head 1. Every figure below is from the same session; the raw
captures are committed at `hub/tests/fixtures/u1_tool_map_measured.json`.

### Three things that are NOT true, and were believed

1. **`SET_PRINT_TASK_PARAMETERS` is not in this firmware's command list.** All 220 entries of `/printer/gcode/help` were read and
   it is not among them. was once noted as the setup command.
   **`SDCARD_PRINT_FILE_WITH_PARAMETERS` is the command that is listed, and the one that worked.** (An earlier version of this
   line said the other "does not exist". That overreached: Klipper's help lists only commands registered with a description, and
   Snapmaker's source `print_task_config.py` registers `SET_PRINT_TASK_PARAMETERS`. Whether the installed firmware accepts it bare
   was not tested, because sending it to a printer is not ours to try.)
2. **`/server/history/list` carries no `print_task_config`.** A job's every key is
   `auxiliary_data, end_time, exists, filament_used, filename, job_id, metadata, print_duration,
   start_time, status, total_duration, user`. There is **no stored setup to replay from history**.
   Only `print_task_config.reprint_info` holds one, and only ever for the last job run.
3. **The slicer's nominal colour is not the reel's colour.** The file asks for `#FCEF01`; the reel on
   the head correctly serving it is `#F8F81C`. Both are yellow and the mapping is right. So **an
   equality check between the two would flag every correctly-mapped tool.** The hub therefore ships
   both values and computes no verdict — the comparison, with whatever tolerance an eye needs, is the
   screen's.

### The U1 `start` gate: HISTORY (the capability is now declared; see the proof below)

> **Update.** `start` is declared for the U1 (`MoonrakerDriver._compute_caps` removes only `calibrate`). The hardware step this
section asked for ran against an idle U1 during a real run (source: the printer's own job history,
`/server/history/list`, job `owl_sign_x13_U1_3h41.gcode`): `SDCARD_PRINT_FILE_WITH_PARAMETERS` with a mapping, then the **live**
`print_task_config` read back `extruder_map_table[:4] = [3, 1, 0, 3]` and `extruders_used = [True, True, False, True]`. Those
live fields had been reset when the previous print finished, so their matching what was sent is a real check. The mapping pairs
were taken from the previous > run's `reprint_info`, read before the start while the printer was idle; `reprint_info` is rewritten
at the > start of every run, so that pre-start read **cannot be re-checked now** and rests on the word of whoever > ran the start.
It was a three-filament plate. One file, one printer, one mapping: the path works; that is > not proof that every mapping does. It
was started by hand with the line `tool_map.start_with_parameters` > builds, not through the app's colour screen. Three plates of
that file ran that day (00:00:12 to 04:04:29, > 06:38:22 to 10:40:09, and this one from 11:04:39); the first two were not started
through this path, > which is an inference (the coordinator issued no start command before 11:04:39, so the user or the
touchscreen > must have; nobody observed how), and are not evidence for it. > **`print_task_config` is reset when a print
finishes**; a finished run's mapping survives only in > `print_task_config.reprint_info`, so read it from there. The text below is
the position, > kept as the record of what was believed then.

**Everything below is built, tested and currently unreachable on a real Snapmaker U1.**
`_compute_caps` removes the `start` capability from any printer reporting `print_task_config`, which
is exactly what identifies the U1, and `MoonrakerDriver.send` checks the capability as its **first**
statement. So `send("start", …)` raises `Unsupported` before `_mapped_start` is reached. Measured
against the live printer: `start` absent from its sixteen capabilities. The app gates its start
button on `can("start")` too, so the colour screen does not dead-end — it simply never appears.

That exclusion predates this work (it is in the original wave-1 commit) and its stated reason was that the U1's own task setup,
"filament mapping etc.", was unverified. **This change is that verification, except for one step that needs the hardware:** the
write path has never executed against the firmware, because both of the user's Klipper printers were busy throughout and the
firmware refuses the task-parameters handler (`cmd_SET_PRINT_TASK_PARAMETERS`, reached through
`SDCARD_PRINT_FILE_WITH_PARAMETERS`) while printing or paused (error code 16).

**To switch the feature on**, when the U1 is genuinely idle: start the smallest two-colour file with
a mapping, then read `print_task_config` back and confirm `extruder_map_table` and `extruders_used`
match what was sent. If they do, delete the `caps -= {"start"}` line and
`test_the_u1_start_capability_is_deliberately_withheld` in the same change. Declaring the capability
on the strength of tests against a fake is forbidden by `test_capabilities_are_servable.py` in
spirit and by the measured history of this project in fact — fourteen tests and two reviews once
passed a U1 payload the firmware rejected.

`calibrate` is excluded separately, for the unrelated and unchanged reason that the U1's calibration
macros are vendor-specific and unexamined. It must not be restored alongside `start`.

**A side effect worth knowing:** the refusal gate was unreachable through the `start` action for the same reason, on the same
printer it was written for. The G-code console door (`gcode_console`, which *is* declared) was the only live route into it.

### What the hub does now — IT STARTS THE PRINT

**Superseding the refusal below.** The user, the same day the refusal shipped:

He is right, and it was a rule already written down: **it is their printer, and the app must never
say "computer says no."** A refusal whose fix is "go and use the printer's own touchscreen" is
exactly that. The diagnosis below was correct; the product was not.

So the hub now **sends the mapping**. `POST /v1/printers/{id}/command` with `action: "start"` takes
one new argument:

| Arg | Type | Meaning |
| --- | --- | --- |
| `mapping` | `[int]` | One physical head per **row of `files/tools`**, in the order that endpoint returned them. Absent on the single-colour path, and then the key is not sent at all |
| `tools` | `[int]` | The tool numbers of those rows, naming back what the screen asked about. **Corroboration, not a requirement**: an older client omitting it is still served. When present, the hub refuses if the rows it recomputes differ — which is what catches a file **replaced under the same name** between the read and the start (the print queue uploads files, so this is ordinary use). Without it, stale answers would be paired against new rows silently, which is the original defect reached through the fix |

Given it, the driver issues the real `SDCARD_PRINT_FILE_WITH_PARAMETERS` line (below). Without it, a
multi-tool start is still refused — the HTTP door is still open and must never silently become the
identity mapping — but the refusal now names the app's own head picker rather than the touchscreen.

**`mapping` is positional against `files/tools`, NOT against tool numbers.** The measured twelve-tool
paddle file uses tools 1, 4 and 8, so the hub asks three questions and pairs the three answers back
with those tool numbers itself. Reading them as tools 0, 1, 2 would send every colour to a head
nobody chose.

**Four things the firmware source settled** (`Snapmaker/u1-klipper`, `klippy/extras/print_task_config.py`
and `klippy/gcode.py`), each of which the captured line alone could not:

1. **`SDCARD_PRINT_FILE_WITH_PARAMETERS` *is* `SET_PRINT_TASK_PARAMETERS` + `SDCARD_PRINT_FILE`.** Its
   handler calls `print_task_config.cmd_SET_PRINT_TASK_PARAMETERS(gcmd)` and then the ordinary
   load-and-resume. So point 1 below is right about the name and wrong about the conclusion: the
   capability is not missing, only the separate command registration.
2. **Every argument except `FILENAME` is optional** — each is `gcmd.get(NAME, None)`, applied only
   `if ... is not None`. The touchscreen's 24 arguments are thoroughness, not a demand. **The
   "assembling a 24-argument command" objection was measuring the wrong thing.**
3. **A partial `MAP_TABLE` re-creates the original defect.** The handler resets `extruder_map_table`
   to `DEFAULT_PRINT_TASK_CONFIG`'s `[0, 1, 2, 3, 0, …]` — the **identity** — before applying the
   pairs, so any tool the map omits silently goes to the head of its own number. The map must name
   every tool in use, and a short one is refused.
4. **`extruders_used` is derived, not sent**, from `FILAMENT_USED_G`/`FILAMENT_USED_MM` indexed
   *through* the map. Omit those two and it comes back all-false — which is the field a hardware
   proof reads to confirm the mapping took.

Also measured, and guarded: Klipper's extended-command regex ends the argument list at `#`, `*` or
`;`, and `_split_gcode_params` has no escape for a quote inside a quoted value. A filename carrying
one of those does not make a bad print, it makes a **different, truncated command**, so the hub
refuses to assemble the line rather than mangle it. Spaces are fine — the quotes are honoured.

### The new pre-start read

`GET /v1/printers/{id}/files/tools?path=<file>` — read-only, and the thing the mapping screen runs
on. `job.tools` only exists once a job is **loaded**, which is after the customer has committed hours
to a plate; this asks the same question in time to answer it.

| Field | Type | Meaning |
| --- | --- | --- |
| `needs_mapping` | bool | **The only flag the app branches on.** False for a one-head printer, and for a single-colour file — those reach the printer with no extra screen and no extra tap |
| `tool_count` / `head_count` | int | Declared tools (may exceed the rows below) and physical heads |
| `heads[]` | `{head, colour_hex, type, name, empty, sku, official}` | **Every** head, positionally, including the empty ones. `empty` is a property, never an absence — unlike `materials`, which omits an empty slot and so makes "head 2 is empty" invisible. `empty: null` means the printer did not say, which is not the same as "fine" |
| `tools[]` | `{tool, needs_colour_hex, needs_type, suggested_head, suggestion_match, suggestion_exact, heads[]}` | One row **per tool that actually extrudes**, carrying its real `tool` index. `heads[]` gives the comparison for *every* head, so the picker can say how near the option being considered is, not only the one we guessed |

`suggestion_exact` is false only when the file needs more colours than the printer has heads, so one
head must serve two — the screen's cue to call the suggestion a starting point.

**What is already known beats a fresh guess (`prepared_maps.py`).** The route re-suggests, best first, and says which in
`suggestion_basis` (top level) and `suggestion_note` (per row, plain English): `your_answer` — the head the user chose for this
file in Make, recorded when the queue sent it to this printer; `you_said` — colours he told us are in heads the printer cannot
describe (`adapt/slot_memory.py`), matched by colour; `file_order` — every loadable head reads as untagged opaque white, so tool N
-> head N (the adapted file's tools ARE heads), never a tie broken by position. Absent: the colour match above stands. The same
recorded answer is what a **queue start** now sends as `mapping` + `tools`; with no record a multi-colour queue start is refused,
as before.

### Only the tools that put plastic down are asked about

Measured on a live print: `Blocky Paddle_PLA_5h35m.gcode` declares **twelve** tools and twelve colours and extrudes through
**three** of them (`filament_used_mm` is zero for the other nine). Mapping all twelve would ask the user to assign twelve heads
for a three-colour print and — twelve being more than four — would label its own suggestion as not one-to-one when it comfortably
is. The test for "in use" is **the firmware's own** (`> 0.0001` on either usage figure), so a tool the hub calls unused is one the
printer also treats as unused.

A file stating no usage figures at all falls back to every declared tool: "it said nothing" is not
evidence of zero.

### How the suggestion is computed, and why not the obvious way

`colour_match.propose` — **CIEDE2000 distance, minimised globally over a one-to-one assignment.**
Both halves of that are measured choices, and the two obvious implementations are both wrong:

* **Copying the printer's own metric fails.** Snapmaker's firmware matches colours with Rec. 601 luma
  weights (`_weighted_rgb_distance`), which weight green at 0.587, so a saturated blue reads as dark
  rather than blue: the file's `#012BF2` comes out **nearer to the black reel (37.4) than to the blue
  one (55.3) that was actually serving it.** Copying the printer would have proposed printing the
  blue parts in black — the original defect, re-created by the thing meant to prevent it.
* **Picking each tool's nearest head fails.** The four-colour file's light purple `#D4B1DD` is nearer
  to the *white* reel than to the purple one it belongs on, so greedy steals white from the tool that
  needs it exactly. Minimising the total is what agrees with the printer.

**Validated against four mappings the hub did not produce**, each read off a real printer:

| Capture | File | Printer's own mapping | Proposed |
| --- | --- | --- | --- |
|  | two-colour owl | `T0→3, T1→1` | same |
|  | four-colour Borealis | `T0→3, T1→0, T2→2, T3→1` | same |
|  | twelve-tool paddle | `T1→1, T4→3, T8→2` | same |
|  | the same paddle, after **the user moved a reel and re-mapped by hand** to clear a load fault on head 2 | `T1→1, T4→3, T8→0` | same |

The last is the strongest: a human solved a real problem with his own hands and the proposal
reproduced his answer from the colours alone, having been told nothing about the fault or the move.

**No band ever reads as "wrong."** Correctly-mapped pairs measured at ΔE2000 **28.7, 38.8, 26.3 and
39.8** — a threshold tight enough to call those wrong would cry wolf on real prints, which is how a
customer learns to ignore the one that matters. The worst band says "worth a look before you start".
A colour nobody can parse yields `null`, which must render as "can't compare" and never as a tick.

**An empty head is never suggested** — a suggestion that cannot be carried out is worse than none —
but it stays visible with its own note. A head holding the wrong material is pushed to the back of
the queue, never made ineligible: it is their printer.

### The refusal that remains, and the original reasoning (historical)

What follows is the analysis. It is kept because its measurements are the foundation of everything above; its *conclusion* —
refuse and name the touchscreen — was overruled the same day.

**An unreadable tool count on a multi-head printer still fails closed**, on both the mapless and the
mapped path: `validate_mapping` can only prove a map covers every tool when it knows how many there
are. Single-tool files and every one-head printer remain untouched.

**WHAT IS STILL NOT COVERED, and must not be read as covered** (raised in review). A **single-colour** file on a four-head printer
still starts bare, so its one tool goes to head 0. If head 0 holds black and the file wanted yellow, that prints in the wrong
colour too — the same harm, through a case this gate deliberately lets through. It is a different problem: there is no *mapping*
to be unknown, only a *filament* that does not match, and matching loaded filament against the file is explicitly the user's call
and explicitly unchecked (see the list in `preflight.py`). `job.tools` carries both colours for exactly this case, so the screen
can show it even where the hub will not refuse it.

Refusing was chosen over repairing, deliberately. Replaying the setup is impossible (point 2) and
assembling the 24-argument `SDCARD_PRINT_FILE_WITH_PARAMETERS` line would mean shipping a write path
that has never been executed against the firmware — the stub-the-device-refuses mistake that has
already cost this project a day. The printer is mid-print, so it cannot be tried today.

The refusal reads, for the real file:

> 10x_Owl_Beacon_U1_5h48m.gcode prints in 2 colours, and nothing has said which head holds which.
> Started like this the file's first colour goes to the first head, whatever is loaded there, so it
> could print hours in the wrong colour. Nothing was sent.
>
> The file asks for #FCEF01, #012BF2. Your heads are holding, in order, #000000, #1E88E5, #E72F1D,
> #F8F81C. Start it from the printer's own screen, which asks you which head gets which colour.

**The route that does work today**, and the one the app should eventually drive, is the line the
touchscreen itself issues — read verbatim out of the printer's console store, so it is known-accepted
rather than inferred:

```
SDCARD_PRINT_FILE_WITH_PARAMETERS FILENAME="10x_Owl_Beacon_U1_5h48m.gcode" MAP_TABLE="[[0, 3], [1, 1]]"
  BED_LEVEL="1" TIME_LAPSE_CAMERA="0" FLOW_CALIBRATE="0" FLOW_CALIBRATE_EXTRUDERS="[]"
  END_UNLOAD_FILAMENT="[0, 0, 0, 0]" LINE_WIDTH="0.42" LAYER_HEIGHT="0.28" OUTER_WALL_SPEED="150.0"
  NOZZLE_DIAMETER_LIST="[0.4, 0.4, 0.4, 0.4]" NOZZLE_TEMP="[220.0, 220.0]"
  FILAMENT_TYPE="['PLA', 'PLA']" FILAMENT_FLOW_RATIO="[0.98, 0.98]" FILAMENT_DIAMETER="[1.75, 1.75]"
  FILAMENT_MAX_VOLUMETRIC_SPEED="[21.0, 21.0]" FILAMENT_USED_G="[224.93, 11.79]"
  FILAMENT_USED_MM="[74218.5, 3890.88]" OUTER_WALL_ACCELERATION="3000.0" PRINT_SEQUENCE="by layer"
  OUTER_WALL_SPEED_LIST="[150.0]" OUTER_WALL_ACCELERATION_LIST="[3000.0]" SLICER="OrcaSlicer"
  SLICER_VERSION="2.4.2"
```

`MAP_TABLE` is the only argument that is not already in Moonraker's own
`/server/files/metadata` for the file. Every other one maps one-to-one, verified field by field:
`LINE_WIDTH`←`line_width`, `NOZZLE_TEMP`←`nozzle_temp`, `FILAMENT_USED_G`←`filament_weight`,
`FILAMENT_USED_MM`←`filament_used_mm`, and so on. The five that are not from the file
(`BED_LEVEL`, `TIME_LAPSE_CAMERA`, `FLOW_CALIBRATE`, `FLOW_CALIBRATE_EXTRUDERS`,
`END_UNLOAD_FILAMENT`) are customer preferences and are in `print_task_config` already.

**NOW WIRED.** `tool_map.start_with_parameters` assembles this line, and
`test_the_assembled_line_matches_the_captured_touchscreen_start_argument_for_argument` holds all 19 file-derived arguments to the
capture above byte for byte.

**The five preference arguments are deliberately NOT sent.** The firmware overwrites a preference
only when it is given one, so omitting them leaves whatever the customer last chose on their own
machine; echoing them back would risk changing a setting on their printer to serve our fidelity to a
capture. It is their printer.

**Still unproven on hardware at the time of writing:** both of the user's Klipper printers were mid-print through this work, and
the firmware's task-parameters handler (`cmd_SET_PRINT_TASK_PARAMETERS`) refuses while the state is `printing` or `paused` (error
code 16), so the write path had not been executed against a real U1 *at the time of writing; it was, see the update at the head of
the gate section*. The read-only half *is* verified against the live printer — see the four captures above. Anyone picking this
up: start the smallest two-colour file with a mapping and confirm `print_task_config` returns `extruders_used` and
`extruder_map_table` matching what was sent.

### Fields now on the wire

On `Printer`, only when the printer reports a tool map (the U1 does; the SV08 Max answers
`print_task_config` with `{}` and gains nothing):

| Field | Type | Meaning |
| --- | --- | --- |
| `tool_map.file_tool_to_head` | `[int]` | Index = the file's tool number, value = the physical head. Cut to the file's declared tool count — the printer sends 32 entries, 30 of them padding zeros |
| `tool_map.heads_used` | `[int]` | Physical heads this job uses (`extruders_used`) |

On `Printer.job`, while a job is loaded:

| Field | Type | Meaning |
| --- | --- | --- |
| `job.tools` | `[{tool, needs_colour_hex, needs_type, head, head_colour_hex}]` | Per **file tool**: the colour and material the file asks for, the head serving it, and what that head is actually holding. Any value the file or printer did not state is `null`, never a stand-in |
| `job.tools_used` | `[int]` | Unchanged, and still **physical heads**. Conflating these two numberings is the defect itself |

On each `Printer.materials[]` entry (additions; existing keys unchanged):

| Field | Type | Meaning |
| --- | --- | --- |
| `sku` | string | The vendor's SKU for the reel in that slot. Measured: slot 2's official Snapmaker SnapSpeed reel reports `900002`; a hand-entered reel reports `0`, which is "not said" and is **omitted**, not sent as `"0"` |
| `official` | bool | Whether the printer counts the reel as an official spool |
| `colours_hex` | `[string]` | Only for a genuinely multi-colour reel. A plain reel reports `{"nums": 1, "colors": ["F8F81C"]}`, which adds nothing to `colour_hex`, so the key is absent |

### What the phone needs — all three items now BUILT

The question to answer is **"this file needs yellow and blue; your heads hold black, yellow, white,
blue"** — shown *before* the customer commits hours to a plate. All three things this section listed
as missing exist:

1. **A pre-start read** — `GET /v1/printers/{id}/files/tools?path=` (specified above). `job.tools`
   only existing once a job is loaded was the gap; this closes it.
2. **Swatches, not hex codes** — `ColourMapSheet` renders the file's colour and the head's colour as
   two squares per row, with the hub's `phrase` beside them. The app computes **no** colour
   comparison of its own: `band`/`phrase`/`delta_e` come from the hub and are drawn as given.
3. **The head picker that assembles a `MAP_TABLE`** — `ColourMapSheet` +
   `PrinterPilot/Features/Print/StartFlow.swift`, which is the single place all three start routes
   (the file list, "Print again", and the reprint sheet) consult. It is pre-selected to the hub's
   suggestion and **never starts on its own**: the customer presses the button, because the whole
   incident was a wrong guess running for 2 h 49 m.

Anything that goes wrong in asking — an older hub, a printer that is not Moonraker, a dropped
connection, an unreadable payload — means "start as before", never a refusal.

## 4. Not provided by the hub, by design

Power-loss resume (`ResumeSheetView`) stays dropped. Delete / rename / upload of files belong to the
Workbench wave.

## 6. Fusing loose pieces (Wave 3, item 1) -- BUILT, not yet in the apps

A model built from many small pieces that stand edge to edge (a pixel-art keychain is 32 of them) slices to dozens of separate
patches of plastic per layer and tends to split along the lines between them. The hub finds that class of model and offers to fuse
the pieces. It was done by hand (a Blocky paddle printed four times, every copy broken in a child's hands); this is that,
automatic and measured.

- `POST /v1/fuse/inspect` `{path}` (3MF or STL) -> `{ok, needed, measured_all, headline, details[], offer, findings}`.
  `headline`, `details` and `offer` are plain English and are what the app shows. `needed:false` carries a sentence saying
  there is nothing to fuse; `measured_all:false` says part of the model could not be measured and the answer is NOT "fine".
- `POST /v1/fuse/apply` `{path, slice?}` (3MF only) -> `{ok, changed, lines[], file, verified, measured?, methods[]}`.
  Writes a NEW 3MF under the hub's data directory (`fuse/out/<name>-fused.3mf`); the original is never touched. `lines` is
  what to show the customer. With `slice` (the body of a `/v1/slicer/slice` request without `model_path`) both files are
  sliced and the patches of plastic on a typical layer are counted before and after (`measured: {before, after, layer}`);
  without it `verified` is false and `lines` says it was not checked.
- Nothing here touches a printer. The apps do not call it yet: this is the hub half.

**What it does.** Pieces are grouped by colour (the part's extruder). Inside each colour, a small bridge is built across every
place two pieces nearly meet, and the pieces and bridges are fused into solids by the CAD kernel in a child process. It never
fuses across colours (that turned a three-colour plate into a one-colour plate), and it leaves a negative part (the keyring
hole) and any painted piece alone. If the kernel cannot do an object it falls back to the slicer's outline adjustment
(`xy_contour_compensation` 0.2 AND `xy_hole_compensation` 0, written per object), and says so.

**Measured on the real paddle.** Detector: 1 hit in 27 of the user's 3MF files, 0 in 3 STLs. Fix: 128 separate patches of plastic on a
typical layer before, 16 after (the least possible: 4 solid shapes in each of 4 swords), with the same tool changes and a 0.15 cm3
increase in the pixel colour's plastic. The compensation fallback gave 30.

## 7. Printer page panels -- BUILT in the hub; used by the iPhone printer page and the Mac mirror

The user, on build 32: the printer page (a card's "Printing >") is the controls screen; it needed a prominent way in and bed mesh,
files, console and macros in it. Mainsail is the reference for what else is worth having. Shapes are produced by
`printerpilot_hub/printer_panel.py` (pure) from Moonraker replies; tests in `hub/tests/test_printer_panel.py` run on the real SV08
Max and U1 replies (`fixtures/moonraker_panel.json`, read-only GETs). Every route is a GET and sends nothing to the printer; a
printer without the feature answers 404 with a sentence (the app hides that section).

| Route | Shape |
| --- | --- |
| `GET /v1/printers/{id}/console?count=N` (1-500, default 100) | `{"entries": [{"time": epoch_s, "type": "command"\ | "response", "message"}], "count"}` oldest first; temperature reports removed. Poll it while the console is open. |
| `GET /v1/printers/{id}/commands/catalog` | `{"commands": [{"name", "help", "macro": bool, "hidden": bool, "kind": "filament\ | calibration\ | light\ | nozzle\ | print\ | motion\ | other\ | builtin", "asks_first": bool}], "count", "z_offset_save": "Z_OFFSET_APPLY_PROBE"\ | "Z_OFFSET_APPLY_ENDSTOP"\ | null}`. `hidden` = name starts `_` (Mainsail's helper convention). `asks_first` false only for `printer_panel.QUIET_COMMANDS` and this printer's verified profile forms: the app asks "Run X?" before any other macro button. Typed console lines do not ask in the app; the hub's 428 card still applies mid-print. |
| `GET /v1/printers/{id}/temps/history?seconds=N` (10-1200) | `{"seconds", "sensors": [{"id", "label", "kind": "nozzle\ | bed\ | chamber\ | other", "temps": [float\ | null], "targets": [..]\ | null}]}`, at most 120 points each, oldest first. Bambu: 404 (the app samples its own). |
| `GET /v1/printers/{id}/system` | `{"save_config_pending": bool\ | null, "klipper": {state, message, version, hostname}\ | null, "host": {cpu_temp_c, cpu_usage_pct, memory_used_pct, memory_total_mb, uptime_s, cpus, os, throttled}\ | null, "mcus": [{name, version, load_pct, task_avg_us}], "totals": {jobs, print_time_s, total_time_s, filament_m, longest_print_s}\ | null, "input_shaper": {"x": {type, freq_hz, damping}, "y": ..}\ | null, "updates": [{name, version, remote_version, update_available}]\ | null, "power_devices": [{device, status, locked_while_printing}]\ | Null, "spoolman": bool}`. Null = the printer does not have it (neither of the user's has an update manager or power devices). Read-only: no update or power action is offered. |
| `GET /v1/printers/{id}/bed-mesh/profiles` | `{"active": name\ | null, "profiles": [{name, range_mm, rows, cols}]}`. Loading one is `gcode BED_MESH_PROFILE LOAD=<name>` through /commands. |
| `GET /v1/printers/{id}/endstops` | `{"endstops": {name: "open"\ | "TRIGGERED"}, "state"}`. **409 while printing or paused**, with a sentence: Klipper takes its G-code lock to answer. |

**Delete a file on the printer** is a command, not a route: `POST /commands` with `{"action": "delete_file", "args":
{"path": <path exactly as /files lists it>}}`. Capability `delete_files` (Moonraker: always; Bambu: FTPS `DELE`, not yet
fired on hardware). It is in `executor.ALWAYS_CARD_ACTIONS`: **428 in every state**, then the confirmed resend deletes
exactly that file. The file being printed is refused in words (502 `printer_error`) and nothing is sent. The hub's own
copy (the PrinterPilot folder) is never touched by this.

## 8. Per-tool status on a multi-tool Bambu (H3C) -- BUILT in the hub, NOT yet in the apps, NOT yet seen on a real H3C

`GET /v1/printers/{id}` gains `tools[]` on a Bambu with more than one nozzle (the H3C by its model's layout; an H2D /
H2C when its report carries a `device.nozzle` block). **Absent on every one-nozzle Bambu**: the A1's output is unchanged.

| Field | Type | Meaning |
| --- | --- | --- |
| `index` | int | 0-based tool number. The H3C has 0-8; Bambu's screen calls them PrintTool 1-9 |
| `label` | string | `"PrintTool N"` (index + 1) |
| `filament_mm` | float\ | null | 1.75, or 2.85 for the H3C's TPU tool (index 7) |
| `purpose` | string\ | null | `"TPU"` for that tool |
| `reported` | bool | the printer's own report named this tool; false = every reading below is null |
| `mounted` | bool\ | null | in the toolhead (true) or parked in the dock (false) |
| `present` | bool\ | null | the printer says a nozzle is fitted |
| `current`, `target` | float\ | null | C. **null when not reported, never 0** |
| `nozzle_mm`, `nozzle_type` | float\ | null, string\ | null | as the printer reports them |
| `colour_hex`, `filament_id` | string\ | null | the filament in this tool, as the printer reports it |
| `ams_slot` | `{unit, tray}`\ | null | the AMS tray feeding this tool |

`temps.nozzles` carries one row per tool (`id` `tool0`..`tool8`) **only when every tool reported a temperature**; the apps title
rows by position, so a gap would put one tool's reading under another's name. Otherwise it is the single head row. A `temp`
command naming a `tool` on a multi-tool Bambu is refused (422) until the mounted tool can be read for certain. `start` on one is a
MAPPED start (below) and is refused (422) without a confirmed tray mapping.

`materials[]` on every Bambu gains `ams_unit` and `ams_tray`. `slot` stays `unit * 4 + tray` unless any unit reports a
tray numbered 4 or more (the nine-spool AMS 3H), when it is `unit * 16 + tray` so nothing collides. On a multi-tool Bambu
`tool` is the tool that tray feeds, or **null** when the printer did not say.

While the catalogue marks the model `awaiting_first_connection`, the printer carries an info alert
`awaiting-first-connection`, and the driver keeps the first full report (and the first while printing) under
`<data dir>/first_contact/<model>-<last 4 of serial>-{first,printing}.json` (0600) so the fields above can be checked
against what the printer really sent. A serial whose prefix names a different model raises `bambu-model-mismatch`.

**The bed floor on a live command.** `POST /commands` that would set the bed to above 0 and under 50 C while the printer
is printing or paused is refused, 422 `bed_floor`, with no card: `bed_floor.cold_bed_in` (any printer).

### 8b. Slicing with Bambu Studio, filament sync, the mapped start, skip object (H3C) -- BUILT in the hub, NOT in the apps, NOT yet seen on a real H3C

**The second slicer engine.** A catalogue model with `"slicer": {"engine": "bambu_studio", ...}` (catalogue.json; today
only the H3C) is sliced by Bambu Studio's command line (`hub/printerpilot_hub/slicer/bambu_cli.py`), everything else by
Orca, unchanged. It needs Bambu Studio 02.09.01.70 or newer at `~/Applications/BambuStudio-2.09.app`
(`PRINTERPILOT_BAMBU_STUDIO_APP` overrides); an older or missing one is refused (409), never tried.
`GET /v1/slicer/presets?printer=<h3c>` lists Bambu Studio's H3C presets (`engine: "bambu_studio"`); `POST
/v1/slicer/slice` and the adapt flow route to it by themselves. Colour mixing, the Orca preview, per-object settings and
painting are refused for this printer in words (422). The plate is always written (default Textured PEI; Cool Plate and
Smooth PEI are refused, the H3C does not support them); brim defaults to none. The 50 C floor is asserted on the produced
G-code, and a slice whose G-code states no bed temperature is refused too. A slice result carries `engine`,
`project_path` (the `.gcode.3mf` the printer prints), and `filaments[]` `{id, type, colour_hex, tray_info_idx, tool,
used_g, used_m}`; `gcode_path` stays the plain plate G-code every other part of the hub reads.

**Filament sync.**

| Route | What it returns |
| --- | --- |
| `GET /v1/printers/{id}/trays` | `trays[]`: `{slot, ams_id, slot_id, ams_kind, mapping_id, tool, type, name, colour_hex, filament_id, remaining_pct}`, from the printer's own report (read-only, `verified_on_device: false`) |
| `materials[]` | gains `filament_id` (Bambu's reel code, e.g. `GFA00`); on an AMS 3H `tool` is the tray's slot |

`POST /v1/slicer/slice` with `printer` and `trays: [slot, slot, ...]` (one loaded tray per filament of the slice, in
filament order) slices each filament with a preset MATCHING its tray (Bambu's own preset for the reel's code, else the
Generic preset of its material; a material Bambu Studio has no H3C preset for is refused), in the reel's colour, on the
PrintTool the tray feeds (Bambu Studio's `Nozzle Manual` filament map). The adapt flow sends `trays` from its own colour
mapping. The finished project is filed by its plate's MD5 with the chosen trays, so a renamed or queued copy of the
G-code still finds it.

**Before starting a queued job:** `GET /v1/queue/{entry}/tools?printer=<id>` -- the `files/tools` shape (§6) with
`mapping_kind: "bambu_trays"`: `heads[]` are the loaded trays (`head` = tray `slot`), `tools[]` one row per filament the
file uses with `suggested_head` = the tray chosen when slicing and, per tray, `colour_band`, `type_ok`, `tool_ok`.
`GET /v1/printers/{id}/files/tools?path=` answers the same for a file the hub sent.

**The start.** `POST /v1/queue/{entry}/start` takes `mapping_confirmed: true` (required on this printer; without it 422 with `needs_tray_confirmation:
true`), optional `trays: {"1": 2, "2": 5}` (filament -> tray slot; default the trays chosen when slicing) and `allow_colour_mismatch: true`. Checked
BEFORE the upload and again at the start: every used filament has a tray; the tray is loaded and its AMS kind is known; the tray's material equals the
sliced one (never overridable); the tray feeds the PrintTool the file was sliced for; the colour is close (`identical`..`near`), or the customer said to
use it anyway. The printer receives Bambu Studio's own project (not the hub's one-filament wrapper), and `project_file` with `ams_mapping` (`ams_id*4 +
slot` on an AMS 3H, MEASURED -- see below; -1 unused) and `ams_mapping2` (`{ams_id, slot_id}`, `{255,255}` unused), `file`, `md5`, `bed_type: "auto"`.
Sources: Bambu Studio v02.09.01.70 (56a57d00) `SelectMachine.cpp:1655-1712` (both arrays), `DevMapping.cpp:150-174` and `DevFilaSystem.cpp:613-638`
(flat index), `DevFilaSystem.cpp:1435-1437` (AMS kind = info bits 0-3), `ExtruderHelpers.cpp:78-79` (an AMS 3H slot is its nozzle's address),
`SelectMachine.cpp:3744` (bed_type auto), `SelectMachine.cpp:3710-3722` (no `nozzle_mapping` unless dynamic mapping, which the slice turns off). The
request itself is built in Bambu's CLOSED network plugin; its field set is from ClusterM/open-bamboo-networking `src/print_job.cpp:338-450` and a
captured P2S start. **`start` is declared on the H3C by the user's decision (`bambu.START_ENABLED_MODELS`)**, and on no other Bambu
(`START_FIRED_ON_HARDWARE` is still False: no hub start has run on a Bambu yet). While the printer demands signed commands (`fun` bit 0x20000000, i.e.
not in LAN Only + Developer Mode) it stays withheld and the queue's 422 names that setting instead of "cannot start yet".

**A sliced Bambu project can be queued directly**: `POST /v1/queue {"path": "<...>.gcode.3mf", "prepared_for": "<bambu id>"}`. An
unsliced `.3mf` is refused (422, Prepare it); a project starts only on a Bambu printer. A project the hub did not slice records no
tray choice, so its start must carry `trays` (filament -> hub tray slot).

#### Measured on the real H3C

* **No `/cache` folder.** `CWD cache` answers 550 and every job sits in the FTP root, so H3C jobs are sent to the root
  (`bambu.UPLOAD_DIR_BY_MODEL`) and `project_file`'s `url` is `ftp:///<name>`. (`LIST /cache` "listing" was vsFTPd answering an
  empty list for a missing folder.)
* **`ams_mapping` for an AMS 3H tray is `ams_id*4 + slot`.** The first-contact capture of a print the printer ran from
  rack 32, slot 4 carries `ams_mapping: [132]`, `ams_mapping2: [{"ams_id": 32, "slot_id": 4}]`
  (`hub/tests/fixtures/h3c_real_mapping.json`). Bambu Studio's `28 + slot` would have sent 32. The second rack (kind 7)
  is not addressed until measured.

**Skip object.** Unchanged command, now fed by the real project: `skip_objects` `{"obj_list": [identify_id]}`
(`DeviceManager.cpp:1455-1462`), confirmed by the printer's `s_obj` (`DeviceManager.cpp:2797-2803`). The ids and names come
from the filed project's `slice_info.config`; Bambu sets `label_object_enabled` itself, true for 2..64 objects
(`GCode.cpp:2581-2624`), false for one (correct, not a fault). The skip itself needs a confirm card mid-print, as before.

#### Measured on the real H3C

* **FTPS needs TLS session reuse on the data connection.** Its vsFTPd 3.0.5 refuses a fresh data session with
  `522 SSL connection failed: session reuse required`, so no listing or job file was ever read (no picture, no title,
  no copy). `ImplicitFTPS.ntransfercmd` now resumes the control session; root and `/cache` both list, a 4.9 MB job
  copies in under 2 s. PASV (never EPSV) to the control connection's host, which `ftplib` already did.
* **The AMS 3H reports `ams_id` 32**, trays by slot number, so slot 4 is hub slot `32*16+4 = 516`. `materials[]`,
  `GET /trays` and the filament card's `slots[]` now carry **`label`** ("AMS 1, slot 5", "External spool"): units numbered
  1.. in the order of their ids (`bambu_mapping.unit_numbers`), slots from 1. Clients show `label` when present.
* **A finished job's elapsed stops at its end.** A Bambu reports no elapsed and keeps the FINISHED job until the next
  print; the hub now sets `job.elapsed_s` (end minus start) and `job.ended_at` from its own recording of that print
  (`Manager._stop_elapsed_at_end`), so the apps' `now - started_at` fallback is not reached.

#### Day one with the real H3C -- what the first prints must settle

1. **The tray report.** Read the kept `<data dir>/first_contact/h3c-*-first.json`: does each AMS 3H unit carry `info`
   with low nibble 6? Do `ams[].id`, `tray[].id` (0-8) and `tray_info_idx` read as assumed? If `info` is absent every
   tray reads `mapping_id: null` and every start is refused -- fix `bambu_mapping.ams_kind` from the real report.
2. **`printer_model_id` N10 accepted.** Bambu Studio refuses a mismatch before sending; whether the firmware checks is
   unknown. The first start shows it.
3. **Flip `START_FIRED_ON_HARDWARE` locally, with the user's yes, printer idle**, and start the smallest two-colour plate with two
   different trays through the queue. Watch the MQTT report: a refused `project_file` arrives as `print_error` with `gcode_state`
   staying IDLE. If refused with the file present, try `url` `ftp://<name>` (no `/cache/`) first, then whether firmware wants `md5`
   as `"from_sd_card"`. LAN Only + Developer Mode must be on (unsigned commands).
4. **The mapping is honoured.** Each colour must print from the chosen tray and the PrintTool of that slot. Unknown from
   source: which physical tool a sliced nozzle group lands on when no `nozzle_mapping` is sent. If the tools differ,
   that is the field to add.
5. **Skip works.** On a 2+ object plate, skip one: the printer's `s_obj` must list its `identify_id` and the object
   must stop printing. Check also whether the printer wants `Metadata/pick_1.png` (Bambu Studio's skip dialog reads it;
   the CLI writes it).
6. **The TPU tool (PrintTool 8, 2.85 mm).** Whether an AMS 3H slot 7 feeds it at all, or it is fed externally (`vt_tray`,
   which a start does not map yet).
