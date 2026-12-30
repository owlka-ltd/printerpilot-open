# PrinterPilot on the desktop

One codebase, a **Mac app and a Windows app**. It is a client of the same hub HTTP API the phone
uses, and it reimplements none of the hub's judgement.

```
npm install
npm run app:dev      # run it on this Mac
npm run test:rust    # the logic tests (77)
npm run check:windows  # prove the Rust compiles for Windows, from a Mac
npm run app:build    # a .app and a .dmg on the Mac; nsis on Windows
```

## Why Tauri and not SwiftUI

The instruction is. SwiftUI shares the most code with the phone and is the better-looking Mac app, but it is Mac-only, so taking
it means writing a second Windows app in a second language and the two drift from day one. Tauri gives both from one tree, and it
is the stack the desktop app already uses — Tauri 2, React 19, Vite 7, TypeScript — which matters twice over: the user's standing
rule is to reuse Owlka's own code across Owlka products, and the signing, notarising and Windows-bundling scripts in
the desktop app's scripts already work with exactly this layout. `hub/installer/build_app.sh` in this very repo already *sources*
those scripts rather than copying them, so this is the established pattern here and not a new one.

The cost is honest: this does not share a single line with the iPhone app. The phone's logic is
Swift and had to be **ported**, not imported — `sort.rs` and `status.rs` are ports of
`PilotFolderLogic` and `PrintersView`'s grouping, and a port can drift. The tests pin the
behaviour that must not (the sort labels, the state words, the undated-sinks rule), which is the
mitigation, not a cure.

## Shape

```
src/                 React. Renders; holds no logic and no credentials.
src-tauri/src/
  hubpaths.rs        Where the hub keeps its config. THE ONLY per-OS code in the app.
  enrol.rs           Pairing with no sign-in. The whole trick is in here.
  hub.rs             The hub over HTTP.
  model.rs           The shapes the hub really sends, decoded tolerantly.
  sort.rs            The folder's five sorts. Port of the phone's.
  status.rs          The printer grouping and wording. Port of the phone's.
  controls.rs        Live print controls: what is offered, the command request, the hub's answer.
  start.rs           Start a file on a printer: the phone's StartFlow + colour screen. Opened from Chat or a printer's files.
  filedetail.rs      A file on a printer in detail (facts, this file's print history, the printer's recent prints). Reads only.
  folderedit.rs      Rename a PrinterPilot-folder file, and move it to the Trash (the bodies, the questions, the hub's words).
  fuse.rs            Fix loose pieces: the check, the fuse, and what may be called "checked".
  make.rs            The Make tab: the phone's two doors, Prepare (inspect, the colour question, prepare with
                     slice:false, copies, an explicit Slice, the queue) and the arrival card. src/Make.tsx draws.
  shapes.rs          Start from a basic shape (Make's "Build something new" door): the hub's shape library and its pictures, the
                     settings screen (ranges, units, what is hidden, Reset), the live preview (a read; nothing is saved), the sketch
                     pad's rules (`shapes/sketch.rs`) and Build it, the one write. src/Shapes.tsx, ShapePreview.tsx, SketchPad.tsx draw.
  pairing.rs         Add printer (the phone's state machine), printer settings, and Remove printer.
  settings.rs        Settings: AI helpers (subscription only), pair a phone, look, legal pages.
  viewer.rs          The 3D viewer and the layer preview: checks the hub's geometry, the plate, the fit, the camera.
  outside.rs         PrinterPilot outside its window, every decision pure: the tray / menu-bar lines (the Printers
                     card's words), the unread badge (Mac dock number; Windows a dot, never a count), what a dropped
                     model does, and `printerpilot://` link routing (the phone's shapes; pairing links refused).
  desktop_shell.rs   The thin shell that carries those out: tray, badge, drop, deep-link, single instance. Untestable
                     by design, so it holds no decisions.
  lib.rs             The Tauri commands the window can call.
```

`src/outside.ts` and `src/Dropped.tsx` are the window's half: it asks Rust (`outside_take`) for what happened outside it
and opens the printer, the Library model, the Prepare flow on a dropped model, or shows the sentence Rust gave. The
webview is granted nothing extra for any of it.

### All the HTTP is in Rust, deliberately

Two measured reasons, not a preference:

1. **The hub sends no CORS headers.** There is no `aiohttp-cors` and no `Access-Control-*` header
   anywhere in `server.py`. A webview's origin is `tauri://localhost` on the Mac and
   `http://tauri.localhost` on Windows, so a `fetch` to `http://127.0.0.1:8095` is cross-origin
   and the browser blocks it. Calling from Rust is not subject to that **and needs no change to
   the hub**, which other agents are working in.
2. **The bearer token never enters the webview.** Nothing in a web context can read it.

## Pairing: nothing to sign in to, and nothing to type

the user's hard rule is *never require a desktop sign-in*. On the machine the hub is installed on this app asks for **nothing at
all** — no account, no e-mail, no code, no browser round trip.

The hub has no loopback exemption: every route but `/v1/pair` needs `Authorization: Bearer
<token>`, checked against the SHA-256 of a token in `~/.config/printerpilot/tokens.json`
(`%LOCALAPPDATA%\PrinterPilot\config\tokens.json` on Windows). That file is mode `0600` and owned
by the customer's own user. So the app **mints its own token straight into the hub's token
store**, in the hub's own format:

```
token    = "pp_" + base64url(32 random bytes)     # auth.py:44
recorded = { label, sha256(token), created_at }   # auth.py:46-50
```

**Being able to write that file is the authentication.** Only the account that owns the hub's
config can; another user on the machine cannot, and another machine cannot at all. Two properties
of the hub make it work without touching the running hub: `TokenStore.verify()` re-reads the file
on every request, so a token minted a moment ago is accepted with no restart; and tokens are
additive and labelled, so minting one cannot disturb the phone's. Both were confirmed against the
live hub before the code was written.

### It cannot clobber the phone, and that is a TEST, not an observation

The phone is the product. A desktop app that invalidated its pairing would be worse than no
desktop app, so this is asserted rather than believed:

`the_phones_pairing_still_works_after_the_desktop_pairs` (`enrol.rs`) mints a phone token exactly
as the hub mints one, records it exactly as the hub records it, runs the desktop's enrolment six
times over the top, and then asks **the hub's own `verify()` logic** — reimplemented in the test,
deliberately not shared with the production code, so the test cannot pass for the same wrong
reason the app would fail for — whether the phone would still be let in. It checks the desktop is
paired too, so the store is not merely unchanged, and that six pairings leave two rows.

Three more hold the edges: `minting_preserves_every_other_token_including_unknown_keys` (an
`account` key this app knows nothing about must survive the rewrite),
`a_corrupt_token_store_is_refused_and_never_overwritten`, and
`a_store_the_app_cannot_parse_leaves_the_phone_paired`. Refusing to "recover" from a store it
cannot read is the thing that keeps the phone paired — an app that wrote a fresh store would take
the phone's row with it.

The review also found the one place this could genuinely have gone wrong: a delete-then-rename on
Windows, added because a comment wrongly claimed Windows' rename will not replace a file. It
does. Had the delete succeeded and the rename failed — antivirus holding the temp file is the
ordinary way that happens — `tokens.json` would have been gone. That branch is deleted.

It mints **once**, not once per launch. The live token store had thirteen rows labelled `app` from
one week of testing because something re-minted each time; `launching_again_reuses_the_token_and_
never_mints_a_second` holds that down. A revoked token is not a lockout — the next launch mints a
new one.

### On a machine that is NOT the hub's, there is no pairing yet — and the obvious fix is banned

This matters, because the user's desktop may well be a different Mac from the one running the hub. Today the app detects that case
by name (`EnrolError::NoHubHere`) and says so; it does not pretend.

**The trap worth writing down:** the hub's only unauthenticated route is `POST /v1/pair`, and it takes an Apple or Google
**`identity_token`**. That route *is* a sign-in, so it is precisely what a future change would reach for to "fix" remote pairing —
and taking it would break the user's hard rule while looking like progress. `this_app_never_calls_the_hubs_sign_in_route` fails
the build if any source file reaches for it.

**The permitted route is the 12-character code, and it is BUILT (`src-tauri/src/relay/`).** A phone
already connected shows one (Settings, "Show a code for another phone"); typing it here looks it up
on the relay, seals the one-time secret inside it to the hub, and waits for `pair-ok`. The pairing
is then remembered (`relay_pairing.json`, next to `relay_identity.json`, in the app's state folder),
so the code is typed once.

**The earlier claim that "the gap lives in one file" was wrong.** `enrol.rs` was never the gap: it
is the same-machine door and stays as it was. Off the hub's machine the app has no HTTP route to
the hub at all, so it needed the phone's whole relay transport in Rust: sealing, this computer's
key, the code lookup, the handshake, pairing, request/response envelopes, plus a second transport
inside `Hub` (`Hub::via_relay`, a variant with no address in it) and a code-entry screen. About
1,900 lines, none of them in `enrol.rs`.

**Known limits.** One connection per request (a handshake each time; the phone keeps one socket
open); no pushed updates, so screens poll; if the hub forgets this computer (revoked) the symptom is
"your Mac didn't answer" rather than a pairing prompt, as on the phone; no "forget this hub" button.

## Named queues and lists

Mirrors the phone. The Queue tab is one section per queue in his order (that order is the priority a free printer is
offered jobs in), each saying which printers it feeds and when everything in it is done, with the forecast's assumption
said once. Rows show time and weight for the printer that would take the job, the colours needed against what is loaded,
and the hub's warnings; a model or link says "Needs preparing" and offers Prepare, which opens the Make flow and queues
the sliced file in that row's place (`replaces`). Reorder (arrows or drag) is scoped to one queue; a job can be moved to
another queue or renamed; queues can be added, renamed, relinked to printers or "All printers", reordered and deleted
(a queue with jobs asks where they go). "Add to queue" / "Add to list" (`src/AddTo.tsx`) are on every Library model, a
printer's files, Jobs ("Print again") and search results; Make's finished slice has a queue picker. Lists live on the
Models screen (`src/Lists.tsx`), no new tab. Each Printers card shows "Next up: <job>" from the forecast.

Rust shapes every word and number (`queue.rs`, `lists.rs`); requests are built in `hub/named.rs` and commands are in
`named_cmds.rs`. **Nothing here starts a print.** The one start is the Ready card's Start button; `Hub::new_route` refuses
any path containing `/start`, and `adding_moving_reordering_and_listing_never_start_a_print` records every request the
new commands make and fails on a start. A hub from before named queues is told to "update the hub" and is never drawn as
having no queues. `scripts/render/render-named.sh` takes screenshots of the real components drawing the real Rust output.
The named-queue fixture (`tests/fixtures/queue_named_wire.json`) was written by hand from the contract, not generated
from the hub's code, because the hub branch was not merged; regenerate it once it is.

## What is built, and what is not

Built first: **see the printers**, **see the files**, **start a print**.

Built since (each has its own module under `src-tauri/src/`): the queue, slicing, job history and
job detail, the printer screen with its charts and camera still, the model tools, the assistant,
and **live print controls** (`controls.rs`, `src/LiveControls.tsx`). While a print is running or
paused, the printer screen and the running job's screen offer pause or resume, cancel, speed,
flow, nozzle and bed temperatures, fans, light, Z offset and skipping objects, mirroring the phone.
They go through the hub's state-bound command route, `POST /v1/printers/{id}/commands`, which is the
only write the printer screen makes. The hub decides every safety rule; the app sends the state it is
showing as `expect_state`, shows the hub's confirmation card when it sends one, and asks in its own
words only for cancel and skip objects.

**Add, change and remove printers, and Settings** (`pairing.rs`, `settings.rs`, `src/AddPrinter.tsx`,
`src/PrinterManage.tsx`, `src/Settings.tsx`), mirroring the phone. Add printer uses the HUB's discovery
(`GET /v1/discover`) and the catalogue's per-model steps and fields, and sends the phone's own body; the
printer screen renames, recolours and re-addresses through one PATCH of only what changed; Remove shows what
goes and what stays, sends `keep_history` as chosen, and is refused by Rust without its confirmation.
Settings carries the AI helpers on the **subscription Claude only** -- there is no key field, no command takes
a key, and a key-billed helper the hub already has is read-only and removable -- plus the Claude sign-in by
pasted code, "Pair a phone" (the hub's 12-character code, exactly as given), light or dark and text size, and
the legal pages. Nothing is gated on an account: the phone's Sign in with Apple card is not ported.

**The 3D viewer and the layer preview** (`viewer.rs`, `src/Viewer.tsx`, `src/scene3d.ts`), mirroring the phone's
`ModelViewerView` and `LayerPreviewView`. A model is drawn on the chosen printer's plate at true scale, in its parts'
colours, with orbit, zoom and pan; a sliced file is drawn layer by layer with a slider, Orca's line-type legend (or
filament colours) and optional travel moves. Opened from Files, Models, the queue and a finished slice, each with the
phone's "Slicer settings" / "CAD options" bar (routed to the existing Slice and Models screens). Rendering is WebGL
in the webview via three.js, loaded only when a viewer opens; Rust fetches and checks every buffer, and the webview
draws. Only reads: the two preview POSTs are reads on the hub, pinned by `viewer::ROUTES`.

Not built, and each is scope rather than a bug: CAD; filament; and the live SSE
stream (`/v1/printers/{id}/stream`) — this app polls every 5s instead, which is the first thing to
upgrade.

## Build a live probe. A reviewer reading code cannot find this class of bug

`src-tauri/examples/probe.rs` drives the app's real pairing, real hub client and real sorting
against the real hub, read-only, and prints what a person would see:

```
cargo run --example probe --manifest-path src-tauri/Cargo.toml
```

**It found a bug that both a careful author and an independent reviewer missed, because the bug
was not in the code — it was in the code's agreement with the hub.** `can_start_now` required
`State::Idle`. The hub's `print_queue.FREE_STATES` is `("idle", "complete", "cancelled")`: a
printer that has just finished is free, because the print is over. So the desktop would have
refused to start anything on a printer that had just finished — after every print, for ever —
while the hub would have accepted it happily. It surfaced the moment the Snapmaker U1 completed
a print mid-session and the screen said *"Snapmaker U1 is done."* instead of offering the next
one.

Nothing in the diff looks wrong. `State::Idle` is a sensible thing to require. It is only wrong
relative to a constant in another language in another directory, and the only cheap way to see
that is to point the thing at the real system and read the output.

The probe sends no printer commands and starts no print: `queue_add` and `queue_start` are not
reachable from it, deliberately, because it is run while real prints are on the machines.

## Windows: what is true and what is not

- **Compiles for `x86_64-pc-windows-msvc`**, with its tests, via `npm run check:windows`
  (cargo-xwin). That rules out POSIX-only calls and dependencies with no Windows build.
- **Has never run on Windows.** No window has been opened, WebView2 has not been exercised, and
  none of the Windows file behaviour has been observed: the ACL inheritance that
  `restrict_to_owner` relies on instead of `chmod`, the delete-then-rename in `write_store`, or
  `%LOCALAPPDATA%` being where the hub actually put its config. The Windows hub port is another
  agent's work in progress.
- **No Windows installer has been built.** The NSIS bundle needs `makensis`, which is not on this
  Mac. the desktop app's `build-windows.sh` is the proven path (cargo-xwin + makensis on a
  Linux server) and it has not been pointed at this app.

One more thing learned the hard way: **a path cannot be compared as a string across platforms.**
`PathBuf::join` inserts the host's separator, so a Windows path renders with `/` when the test
runs on a Mac. The `hubpaths` tests assert path *components* for that reason.
