# The Mac UX sweep

The real Mac app clicked through in headless Chrome against the made-up workshop (`tools/workshop/README.md`), never a
real printer and never the live hub.

```
tools/run_mac_sweep.sh                      # every SweepMac*.mjs, then tools/check_actions.py --covered <out>/covered mac
tools/run_mac_sweep.sh SweepMacPrinters     # only the scripts named
tools/run_mac_sweep.sh --no-check Sweep...  # skip the actions check while working on one script
```

Output is in `$PP_SWEEP_OUT` (default `/tmp/pp-mac-sweep`): `shots/mac-<script>-<NN>-<step>.png` (1440x900 at 2x),
`covered/<row id>`, `logs/` (each script's console and tap latencies, bridge, workshop, builds) and `workshop/`
(`commands.jsonl` is every command the fake printers received). The script kills everything it started when it exits.

## What is real

```
Chrome: the real App (sweep/harness/sweep.tsx = src/main.tsx, with __TAURI_INTERNALS__.invoke -> fetch /invoke/<cmd>)
   -> sweep bridge (src-tauri/src/sweep_bridge.rs; cargo example sweep_bridge, feature `sweep-bridge`)
      the app's OWN command list (`app_commands!`, the same macro run() registers) on Tauri's test runtime,
      a real AppState pointed at the workshop hub, dispatched by tauri::test::get_ipc_response
   -> the workshop's real hub -> fake printers on loopback
```

Everything the screen shows is what the shipped Rust produced from the real hub's answer. The bridge also serves the page,
so the page and the bridge share one origin. It refuses a hub that is not on loopback, and refuses the live hub's 8095.
`HOME` is a scratch folder.

**The live camera is real too.** `camera_live_open` streams on a Tauri `Channel`. The bridge runs the real command with a
Rust channel whose messages queue in the bridge, and the page fetches them from `GET /channel/<id>` and hands them to its
JS `Channel` in order.

## Stubbed, and why (`GET /stubs` on the bridge lists them)

| Command | Answer |
| --- | --- |
| `open_in_browser`, `ask_open_link`, `settings_open_link`, `open_owlka` | ok, and the call is appended to `<out>/bridge/bridge_opened.jsonl` (`s.openedLinks()`), because the real command would open a browser or Owlka on this Mac |
| `site_session_fetch`, `site_sign_in` | refused, because they load MakerWorld in a web page |
| `chat_pick_files` | answered with the files a sweep named by `POST /__sweep/pick {"paths": [...]}`, staged by the real `chat::stage_paths`, because the real command shows the system Open panel |
| `chat_file_open`, `chat_file_reveal`, `chat_file_share`, `chat_file_save` | recorded in `bridge_opened.jsonl`; ok (Save: as if cancelled), because the real commands open an app, Finder, the Share menu or the Save panel on this Mac |
| `plugin:event\ | listen` (answered in the page) | a listener id, kept by the page. It fires only when a sweep calls `s.emit('outside-wake')` (the only event the app listens for: tray, dropped file, `printerpilot://` link, which Rust emits and a browser cannot receive) |

## Writing a script

`desktop/sweep/SweepMac<Area>.mjs`, named in docs/ACTIONS.md's "Proved by". See `lib.mjs` for the full API:

* `click(spec)`, `type(spec, text)`, `key(name)`, `waitFor(spec)`, `waitForText(text)`, `text(spec)`, `count(spec)`
* `shot(step)`
* `tapLatency(spec)` / `tapFast(spec, ms = 100)`: time from the mouse press to the first DOM change
* `reset()`, `commands(since)`, `printerState(id)`, `until(fn, why)`, `openedLinks()`, `pageErrors()`

Specs are `{ testid }`, `{ label }`, `{ text }`, `{ css }`, or a bare string (text), plus optional `within` and `index`.
Call `s.covers('<row id>')` only after the assertions that prove that row.

## Pairing, and the bridge's test-only controls

`pair_with_code` is NOT stubbed: the bridge runs the real `pair_with_code_in` against the workshop's stand-in relay on
loopback (`tools/workshop/fake_relay.py`, `<workshop>/relay_address`), saving the pairing in the bridge's own app folder. The
workshop hub is connected to that relay, so a code from its "Show a code for another phone" pairs the app with the real
workshop hub through it. Relay waits are shortened (`SWEEP_RELAY_TIMING`, 6 s per request) so "three silent answers in a
row" takes seconds.

| Control | What it does |
| --- | --- |
| `POST /__sweep/connection {"mode": "here"\ | "none"\ | "broken", "forget": bool}` (`s.bridgeControl`) | re-points the folder the app reads the hub's token store through: the hub on this computer, no hub here (the app asks for a code), or an unreadable token store (Cannot reach your hub); `forget` removes a saved relay pairing. Every script that changes it puts it back to `here` |
| `POST /__sweep/outside {"link": url}` / `{"drop": [paths]}` | runs the shell's own `on_link` / `on_drop`; then `s.emit('outside-wake')` so the page takes the action |
| `POST /__sweep/delay {"cmd": name, "ms": n}` | holds every later call of that command for n ms (0 removes it): a slow hub, for Back and Close while loading |
| workshop `POST /__relay/mute {"on": bool}` (`s.workshopControl`) | the stand-in relay drops this computer's envelopes to the hub: what a hub that has removed this computer looks like |
