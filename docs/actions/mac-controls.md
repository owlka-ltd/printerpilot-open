# Every Mac control, and the row of docs/ACTIONS.md that covers it

One line per control (button, swipe, menu item, toggle, field, sheet). The last column is the row whose test proves it.
 fails if a control names a row that does not exist.

| ID | Screen | Element | Gesture | What it must do | Row in docs/ACTIONS.md |
| --- | --- | --- | --- | --- | --- |
| mac.pairing.loading | Pairing | "Finding your hub…" spinner (no id) | look | While the app asks for the hub it shows a spinner and that sentence, then moves on by itself. | mac.pairing.code-entry |
| mac.pairing.code-type | Pairing | Pairing code box `aria-label="Pairing code"` | type | Typing or pasting a code keeps only letters and numbers, upper-cases them, caps at 12 and shows them as ABCD-EFGH-JKMN. | mac.pairing.code-entry |
| mac.pairing.connect | Pairing | Connect button `button[type=submit]` "Connect" | click | Disabled until all 12 characters are in; then reads "Connecting…" and, on a good code, replaces the screen with the app (Printers). | mac.pairing.connect |
| mac.pairing.submit-enter | Pairing | Pairing code box `aria-label="Pairing code"` | key (Enter) | Enter submits exactly like Connect, and does nothing while fewer than 12 characters are typed or a try is in flight. | mac.pairing.connect |
| mac.pairing.bad-code | Pairing | Red message under the box `role=alert` | look | A wrong, used or expired code shows the hub's sentence under the box, keeps the typed code, and Connect works again. | mac.pairing.bad-code |
| mac.pairing.try-again | Pairing | "Try again" button `button.primary` "Try again" | click | Shown instead of the code box when the hub cannot be reached ("Cannot reach your hub"); asks again and moves on if the hub now answers. | mac.pairing.unreachable |
| mac.pairing.instructions | Pairing | Heading "Connect to your hub" and the phone steps (no id) | look | Says to open PrinterPilot on the phone, Settings, "Show a code for another phone", and that the code works once for fifteen minutes. | mac.pairing.code-entry |
| mac.pairing.fatal | Pairing | "PrinterPilot could not start" screen (no id) | look | If the first connection attempt throws, this screen names the reason; see Dead ends (no button). | mac.pairing.unreachable |
| mac.shell.nav-place | Shell | Sidebar items Printers / Make / Jobs / Chat `data-testid=nav-printers | nav-make | nav-jobs | nav-chat` | click | Opens that place and lights it (`aria-current`); Printers always returns to the printer list, even from a printer page. | mac.shell.places |
| mac.shell.nav-need-count | Shell | Number on the Printers item `aria-label="Printers, N need you"` | look | Shows how many printers need him (max 99) and disappears at zero. | mac.shell.places |
| mac.shell.nav-settings | Shell | Settings at the foot of the sidebar `data-testid=nav-settings` | click | Opens Settings and lights it. | mac.shell.places |
| mac.shell.connection-note | Shell | Small note under Settings (no id) | look | Reads "Paired with the hub on this computer." or, through the relay, "Connected to your hub through PrinterPilot." | mac.shell.connection |
| mac.shell.top-bar | Shell | Top bar `data-testid=top-bar` with the bell | look | On every place except Printers the top bar carries the bell at the right; on Printers the bell sits in the list's own top row and on a printer page's top row. | mac.shell.connection |
| mac.shell.bell-count | Shell | Bell badge `data-testid=bell`, `aria-label="Alerts, N"` | look | Shows the unread count (max 99) from the 10-second alert read, and none at zero. | mac.bell.open |
| mac.shell.notice-ok | Shell | Notice banner `data-testid=outside-notice`, its "OK" button | click | Dismisses the banner (green "Adding X to your Library..." or red refusal such as "not a model file"). | mac.shell.notice |
| mac.shell.notice-cleared-by-action | Shell | Notice banner `data-testid=outside-notice` | look | A new tray click, drop or link clears the old banner before acting. | mac.shell.notice |
| mac.shell.relay-lost | Shell | Whole window (no id) | look | If the hub removes this computer while connected through the relay, within about 5 seconds the code screen comes back by itself. | mac.shell.connection |
| mac.shell.tab-change-closes-bell | Shell | Bell popover `data-testid=bell-popover` | click (any sidebar item) | Changing place closes the bell and drops one-off state (printer jump, Make dropped sheet, picked model). | mac.shell.places |
| mac.shell.paste-link | Shell | Anywhere outside a text box (no id) | key (Cmd/Ctrl+V of one https address) | Opens the link-import sheet on that address; pasting inside a text box or a non-link does nothing special. | mac.link.import |
| mac.shell.ask-about | Shell | "Ask about..." buttons anywhere (e.g. "Ask about this printer") (no id) | click | Opens Chat on a new conversation with the subject on its chip (chip missing only if Rust cannot name the subject). | mac.shell.notice |
| mac.printers.verdict | Printers | One-line verdict bar `data-testid=verdict`, `data-tone` | click | When a printer needs him, opens that printer's page; when nothing does, does nothing. | mac.printers.verdict |
| mac.printers.verdict-words | Printers | Verdict headline/detail/freshness `verdict-headline`, `verdict-detail`, `verdict-fresh` | look | Shows the hub's sentence and a counting "Updated N s ago" that turns amber, then stale, as the fake hub goes quiet. | mac.printers.verdict |
| mac.printers.verdict-try-again | Printers | "Try again" chip inside the verdict (role=button, no id) | click | Shown when the hub cannot be reached ("Can't reach your Mac. Showing 21:38."); re-reads the printers without opening anything. | mac.printers.verdict |
| mac.printers.loading | Printers | "Asking your hub what the printers are doing…" (no id) | look | Spinner until the first read returns. | mac.printers.verdict |
| mac.printers.add | Printers | "Add a printer" button `data-testid=add-printer` | click | Opens the Add a printer screen in place of the list; its Close returns to the list. | mac.printers.add |
| mac.printers.empty-add | Printers | "No printers yet" card `data-testid=no-printers`, its "Add a printer" button | click | Opens Add a printer; shown only when the hub has zero printers and is reachable. | mac.printers.add |
| mac.printers.lead-header | Printers | Big card header (name, print, state pill) `data-testid=lead-<id>` | click | Opens that printer's page. | mac.printers.open-page |
| mac.printers.lead-camera | Printers | Camera box `data-testid=rd-camera`, `aria-label="Open the camera"` (lead, printing and page) | click | Opens the full camera screen for that printer; stale news shows the last frame greyed "Last frame · 21:41". | mac.printers.camera |
| mac.printers.camera-none | Printers | "No camera" box `data-testid=rd-camera-none` | look | Says in the hub's words that the printer has no camera; not clickable. | mac.printers.camera |
| mac.printers.render | Printers | Model picture `data-testid=hero-render`, `aria-label="Open this model in Make"` | click | Opens the model the print was made from in Make; if the hub is still fetching the file shows a spinner sentence and retries; keeps-only-G-code opens the kept print. | mac.printers.render |
| mac.printers.render-fetching | Printers | Fetching line `data-testid=render-fetching` | look | Spinner and the hub's sentence while the file is being fetched; settles to open or unsure. | mac.printers.render |
| mac.printers.render-unsure | Printers | Unsure line `data-testid=render-unsure` | look | Says why no model matched instead of a dead click. | mac.printers.render |
| mac.printers.open-make-anyway | Printers | "Open Make anyway" button `data-testid=open-make-anyway` | click | Opens the Models library with nothing picked. | mac.printers.render |
| mac.printers.photo | Printers | Printer photo `data-testid=rd-photo` | look | Shows that printer's own photo, or its name on a plain tile; never another printer's picture. | mac.printers.facts |
| mac.printers.timeline-scrub | Printers | Timeline slider `aria-label="Timeline. Drag to rewind the camera"`, `data-testid=rd-timeline` | drag | Dragging rewinds the camera box to the recorded frame and says its time and layer; letting go (or Tab away) returns to live. | mac.printers.timeline |
| mac.printers.progress-bar | Printers | Plain bar `data-testid=rd-progress`, `aria-label="N% done"` | look | Used when there is no recorded camera timeline; width matches percent. | mac.printers.facts |
| mac.printers.stats | Printers | Percent / layer / finish time / time left / bed readouts (no id) | look | Match the fake printer; stale printers show "at 21:41" and "if still going" instead of live words. | mac.printers.facts |
| mac.printers.state-pill | Printers | State pill `data-testid=rd-pill` | look | Says On track / Paused / Ready / Off / "Check needed" / "<state> · needs you" / the hub's own words when it sends them ("Restarted for you · bed held at 65°C" for a printer it restarted) / the stale age, with matching tone. | mac.printers.facts |
| mac.printers.controls-button | Printers | "Controls" button `data-testid=<printerId>-controls-button` | click | Opens that printer's page scrolled to Control. | mac.printers.light-controls |
| mac.printers.pause (sends) | Printers | "Pause" button, `div[data-testid=print-buttons]` | click | Shows "Sending…" in the same moment, sends Pause once, then ends as Done / Refused / Can't tell; the button becomes Resume when paused. No confirmation. | mac.printers.pause-resume |
| mac.printers.resume (sends) | Printers | "Resume" button, `div[data-testid=print-buttons]` | click | Shown only while paused; sends Resume and ends as Done / Refused / Can't tell. | mac.printers.pause-resume |
| mac.printers.stop (sends) | Printers | "Stop" button, `div[data-testid=print-buttons]` | click | Always opens the Stop question first (names what is lost); nothing is sent until "Stop the print". | mac.printers.stop |
| mac.printers.stop-confirm (sends) | Printers | Confirm dialog `data-testid=confirm`, buttons `confirm-yes` "Stop the print" / `confirm-no` "Keep printing" | click | Yes sends Stop (marked customer-confirmed) and shows the ending; No or clicking outside closes it and sends nothing. "Keep printing" is the focused default. | mac.printers.stop |
| mac.printers.light (sends) | Printers | "Light" button, `div[data-testid=print-buttons]` | click | Reads the printer's light, then sends the opposite (on/off); a printer with no switchable light says "This printer has no light the app can switch." | mac.printers.light-controls |
| mac.printers.card-pause (sends) | Printers | Hub card button `[data-action=pause]` in `card-actions-<cardId>` | click | Same as the Pause button, drawn on a needs-you card; shows Sending then an ending. | mac.printers.pause-resume |
| mac.printers.card-resume (sends) | Printers | Hub card button `[data-action=resume]` | click | Resumes the paused print (e.g. after a filament run-out) and ends as Done / Refused / Can't tell. | mac.printers.pause-resume |
| mac.printers.card-stop (sends) | Printers | Hub card button `[data-action=stop]` | click | Opens the Stop question (hub wording or "Stop the print on <printer>? It cannot be resumed."); Yes sends Stop, "Keep printing" closes. | mac.printers.stop |
| mac.printers.card-restart (sends) | Printers | Hub card buttons `[data-action=restart]`, `restart_and_reheat`, `restart_anyway` | click | Sends a firmware restart (and bed reheat) after the hub's question when it has one; "restart_anyway" always asks first: "Approve one restart" / "Leave it off". | mac.printers.restart |
| mac.printers.card-load-filament | Printers | Hub card button `[data-action=load_filament]` | click | Opens that printer's page scrolled to Filament; sends nothing. | mac.printers.light-controls |
| mac.printers.card-open-camera | Printers | Hub card button `[data-action=open_camera]` | click | Opens the camera screen for that printer. | mac.printers.camera |
| mac.printers.card-skip-object | Printers | Hub card button `[data-action=skip_object]` | click | Only drawn when the running file names its objects; opens the printer page on Control with the Skip an object sheet already open. | mac.printers.light-controls |
| mac.printers.card-its-fine | Printers | Hub card button `[data-action=its_fine]` | click | Hides the card at once and tells the hub that alert is fine for this print; the bell keeps it with Undo. | mac.printers.card-dismiss |
| mac.printers.card-dismiss | Printers | Hub card button `[data-action=dismiss]` | click | Same path as It's fine, worded "Dismissed" in the bell. | mac.printers.card-dismiss |
| mac.printers.card-clear | Printers | Hub card button `[data-action=clear]` | click | Clears the printer's live error on the hub and refreshes; a hub refusal shows under the buttons. | mac.printers.card-dismiss |
| mac.printers.card-dealt-with | Printers | Hub card button `[data-action=dealt_with]` | click | Hides the card on this device until the printer leaves that state; sends nothing. | mac.printers.card-dismiss |
| mac.printers.card-plan-resume | Printers | Hub card button `[data-action=plan_resume]` | click | Opens "Resuming <printer> is done with Claude in chat" with intro, steps and footnote; Done / X closes. | mac.printers.card-dismiss |
| mac.printers.card-see-error | Printers | Hub card button `[data-action=see_error]` | click | Opens a sheet with the card's title and the printer's full error text; Done closes. | mac.printers.card-dismiss |
| mac.printers.card-find-again | Printers | Hub card button `[data-action=find_again]` | click | Opens the printer page's Printer settings so the printer can be found again (see Dead ends: page ignores it). | mac.printers.card-dismiss |
| mac.printers.card-check-notifications | Printers | Hub card button `[data-action=check_notifications]` | click | Opens Settings. | mac.printers.card-dismiss |
| mac.printers.card-kill-switch-help | Printers | Hub card button `[data-action=kill_switch_help]` | click | Opens "Everything is paused by the kill switch" with the instruction text; Done closes. | mac.printers.card-dismiss |
| mac.printers.card-sending | Printers | Any hub card button while a command is in flight (no id) | look | The pressed button reads "Sending…" with a spinner and every command button on that card is disabled until an ending shows. | mac.printers.ending |
| mac.printers.press-ending | Printers | Result line `data-testid=press-ending`, `data-ending=done | refused | cantTell | notSent` | look | After any press shows Done (clears itself after about 6 s), Refused ("Nothing changed."), Can't tell, or "not sent" when the printer state was unknown. | mac.printers.ending |
| mac.printers.press-ending-close | Printers | Small X `aria-label="Close"` on the result line | click | Dismisses the ending. | mac.printers.ending |
| mac.printers.press-open-camera | Printers | "Open camera" in a Can't-tell ending (no id) | click | Opens the camera screen so he can see what the printer did. | mac.printers.camera |
| mac.printers.press-ask-again | Printers | "Ask the printer again" `data-testid=ask-again` | click | Reads the printer's state once (never re-sends the command) and shows the new ending. | mac.printers.ending |
| mac.printers.press-hubcard-do (sends) | Printers | Hub's own question `data-testid=hub-card`, "Do it" | click | Re-sends the identical request with the hub's token and shows the ending. | mac.printers.hub-question |
| mac.printers.press-hubcard-dont | Printers | Hub's own question `data-testid=hub-card`, "Don't" | click | Closes the question and sends nothing. | mac.printers.hub-question |
| mac.printers.need-header | Printers | Small needs-you card header `data-testid=need-<id>` | click | Opens that printer's page. | mac.printers.open-page |
| mac.printers.extra-cards | Printers | Extra warning notices under the lead card (no id) | look | A second open card for the same printer shows its title, body and small buttons that act the same as the main ones. | mac.printers.next |
| mac.printers.printing-card | Printers | Smaller printing card `data-testid=printing-<id>` header | click | Opens that printer's page; shows bed / nozzle temps, finish time and Pause / Stop / Light / Controls. | mac.printers.open-page |
| mac.printers.ready-row | Printers | Ready row `data-testid=ready-<id>` photo or name | click | Opens that printer's page; the line says Ready or Off with the hub's note and the stale age. | mac.printers.open-page |
| mac.printers.print-something | Printers | "Print something" button (Ready row, and the "Nothing is printing" card `data-testid=nothing-printing`) | click | Opens Make. Hidden on rows for Off printers and printers that cannot start now. | mac.printers.next |
| mac.printers.up-next | Printers | "Up next" card `data-testid=up-next` | look | Lists up to two queued jobs ("<job> on <printer>, after this print · about 14:20") or "Nothing queued."; refreshes every 15 s. | mac.printers.next |
| mac.printers.open-jobs | Printers | "Open Jobs" button (no id) | click | Opens Jobs. | mac.printers.next |
| mac.printers.sections | Printers | Headings Needs you / Printing / Ready (no id) | look | Group the printers by state with the worst first; "Printing · Stale" when a printing printer's news is stale. | mac.printers.next |
| mac.printers.reorder-drag | Printers | Grip `data-testid=reorder-grip:<id>` on every tile (`reorder-tile`) | drag (onto another tile) | Moves that printer to the dropped tile's place and keeps the order on the hub and on the phone; tile highlights while over. | mac.printers.reorder |
| mac.printers.reorder-retry | Printers | "Try again" `data-testid=printer-order-retry` in `printer-order-problem` | click | Shown when the new order could not be saved; saves again. | mac.printers.reorder |
| mac.printers.offline-card | Printers | Dimmed card with "Off" / stale pill (no id) | look | A printer off or not heard from shows grey, with "at 21:41" under its numbers; buttons still work. | mac.printers.facts |
| mac.failure.opens-by-itself | Failure alert | Dialog `data-testid=failure-alert` | look | Opens once, by itself, the first time a "Check needed" card appears for a running print, and not again for the same card after closing. | mac.failure.alert |
| mac.failure.frame | Failure alert | Camera frame and four thumbnails `data-testid=failure-frames` | look | Shows the recorded frame nearest the moment it was first seen, labelled "Frame from N min ago · layer N", plus the last four frames; falls back to the live camera when none are kept. | mac.failure.alert |
| mac.failure.live-camera | Failure alert | Live camera box in the dialog (`rd-camera`) | click | Opens the full camera screen and closes the alert. | mac.failure.look |
| mac.failure.first-seen | Failure alert | "First seen 14:02." line (no id) | look | States the time the check first fired and the card body. | mac.failure.alert |
| mac.failure.pause (sends) | Failure alert | Hub button `[data-action=pause]` | click | Pauses the print; Sending… then Done / Refused / Can't tell under the buttons. | mac.failure.pause-stop |
| mac.failure.stop (sends) | Failure alert | Hub button `[data-action=stop]` (solid red) | click | Asks "Stop the print…" first; Yes sends Stop; "Keep printing" sends nothing. | mac.failure.pause-stop |
| mac.failure.skip-object | Failure alert | Hub button `[data-action=skip_object]` | click | Opens the printer's Skip an object picker for the bad part. | mac.failure.pause-stop |
| mac.failure.open-camera | Failure alert | Hub button `[data-action=open_camera]` | click | Opens the camera screen. | mac.failure.look |
| mac.failure.its-fine | Failure alert | Quiet text button `[data-action=its_fine]` "It's fine" | click | Turns the check off for this print only; the alert and card go; the bell keeps it with Undo. | mac.failure.pause-stop |
| mac.failure.close | Failure alert | X `data-testid=failure-close` and the dimmed backdrop | click | Closes the alert without answering; the card stays on the printer. | mac.failure.pause-stop |
| mac.printer.back | Printer page | "Printers" breadcrumb `data-testid=back-to-printers` | click | Returns to the printer list. | mac.printer.list |
| mac.printer.ask-about | Printer page | "Ask about this printer" button (no id) | click | Opens Chat on a new conversation about this printer. | mac.printer.list |
| mac.printer.header-pill | Printer page | State pill and freshness `rd-pill`, `rd-fresh` in the top row | look | Show Stale / Check needed / Needs you / Off / On track / Paused / Ready and "Updated N s ago". | mac.printer.list |
| mac.printer.jump-tab | Printer page | Tabs Now / Control / Filament / More `data-testid=jump-now | jump-control | jump-filament | jump-more`, `role=tab` | click | Scrolls that section under the tab bar and marks it current. | mac.printer.sections |
| mac.printer.open-on-section | Printer page | Arriving from Jobs "Load filament" or a card button (no id) | look | The page opens already scrolled to the asked section (after a moment). | mac.printer.sections |
| mac.printer.load-problem | Printer page | Red box with "Try again" (no id) | click | Shown when the detail read fails; reads again. | mac.printer.sections |
| mac.printer.nothing-needs-you | Printer page | Green row `data-testid=nothing-needs-you` | look | Shown in Now when the printer has no open cards. | mac.printer.now |
| mac.printer.now-card | Printer page | Card `data-testid=now-card` with its hub buttons | click | Each open hub card for this printer shows title, body and the same buttons as on the list. | mac.printer.now |
| mac.printer.now-render | Printer page | Model picture `hero-render` in Now | click | Same as the list: opens the model in Make. | mac.printer.now |
| mac.printer.now-camera | Printer page | Camera box `rd-camera` in Now | click | Opens the camera screen. | mac.printer.now |
| mac.printer.nothing-printing | Printer page | "Nothing printing" block `data-testid=nothing-printing` and its "Print something" button | click | Shows the printer's own line and opens Make. | mac.printer.now |
| mac.printer.timeline | Printer page | Timeline `rd-timeline` with caption "Timeline · drag to rewind the camera" | drag | Rewinds the camera in Now to the recorded frame and names its time and layer; release goes back to live. | mac.printer.timeline |
| mac.printer.timeline-ends | Printer page | Start / finish times `data-testid=timeline-ends` | look | Show when the print started and when it will finish. | mac.printer.timeline |
| mac.printer.timeline-flag | Printer page | Newest issue "⚑ 14:02 ..." `data-testid=timeline-flag` | click | Opens the camera at that moment. | mac.printer.timeline |
| mac.printer.issues-button | Printer page | "Issues (N)" / "No issues · N notes" `data-testid=open-issues` | click | Opens the issues sheet; only shown when a camera timeline exists. | mac.printer.timeline |
| mac.printer.issues-first-problem | Printer page | "⚑ Open the camera at the first problem" `data-testid=issues-first-problem` | click | Closes the sheet and opens the camera at the first flagged problem; only drawn when a problem exists. | mac.printer.timeline |
| mac.printer.issues-row | Printer page | Issue row `data-testid=issue-row`, `aria-label="Open the camera at <time>: <text>"` | click | Closes the sheet and opens the camera at that moment. | mac.printer.timeline |
| mac.printer.issues-close | Printer page | "Close" `data-testid=close-issues` | click | Closes the sheet. Empty list says "Nothing has been flagged on this print." | mac.printer.timeline |
| mac.printer.live-layers-row | Printer page | "Live layers" card `data-testid=live-layers-row`, line `live-layers-line` | look | Shown for a running print whose G-code the hub keeps; says which layer it is on; spinner `live-layers-coming` while the hub is still getting it. | mac.printer.live-layers |
| mac.printer.live-layers-open | Printer page | "Open" `data-testid=open-layers` | click | Opens the layer viewer on the layer printing now, in the filament colour, following the printer. | mac.printer.live-layers |
| mac.control.pin-buttons | Printer page / Control | Pause / Resume / Stop / Light (`print-buttons`) at the top of Control | click | While printing or paused, the same four controls as on the list, sharing one result line. | mac.control.panel |
| mac.control.watch-only | Printer page / Control | "Watch only" card `data-testid=watch-only` | look | A watch-tier printer shows "paired for status and camera only, so there are no controls" and no buttons. | mac.control.panel |
| mac.control.not-offered | Printer page / Control | Note card (no id) | look | A printer that cannot be controlled says why in the hub's words. | mac.control.panel |
| mac.control.notes | Printer page / Control | Hub notes `data-testid=control-note` | look | Plain-words notes about hidden controls, in the hub's wording. | mac.control.panel |
| mac.control.notes-retry | Printer page / Control | "Try the controls again" `data-testid=controls-retry` | click | Asks the hub to forget a Bambu's refusal (nothing goes to the printer), reloads, controls come back; failure text appears in `controls-retry-said`. | mac.control.panel |
| mac.control.speed-slider (sends) | Printer page / Control | Speed slider `aria-label="Speed"`, `data-testid=speed` | drag | Moving it changes the readout; letting go (pointer up or key up) sends the new speed once, and only if it changed. | mac.control.speed-flow |
| mac.control.speed-levels (sends) | Printer page / Control | Level buttons (e.g. Silent / Standard / Sport / Ludicrous) (no id) | click | On printers with levels, sends that speed and highlights the current level. | mac.control.speed-flow |
| mac.control.flow-slider (sends) | Printer page / Control | Flow slider `aria-label="Flow"`, `data-testid=flow` | drag | Same as speed, for flow percent. | mac.control.speed-flow |
| mac.control.z-offset (sends) | Printer page / Control | "− 0.05" / "+ 0.05" etc `aria-label="Lower N mm"` / `"Raise N mm"` | click | Nudges the live Z offset by that step; the readout shows the new offset. | mac.control.speed-flow |
| mac.control.keep-offset (sends) | Printer page / Control | "Keep offset" `data-testid=keep-offset` (only when the printer has a save command) | click | Sends the printer's own save line (`Z_OFFSET_APPLY_PROBE` / `_ENDSTOP`) once; the hub's card, if it asks, is shown as it wrote it. | mac.control.speed-flow |
| mac.control.nozzle-change | Printer page / Control | Nozzle temperature `aria-label="Change the <nozzle> temperature"` | click | Opens a number box with Set. | mac.control.nozzle |
| mac.control.nozzle-set (sends) | Printer page / Control | Number box `aria-label="New <nozzle> temperature"`, "Set" | type then click or Enter | Sends the nozzle target (capped at the printer's maximum) and closes the box. | mac.control.nozzle |
| mac.control.bed-change | Printer page / Control | Bed temperature `data-testid=bed-change` | click | Opens a number box `bed-input` with Set and Off; while printing it says "50° or more, or Off (asks first)". | mac.control.bed |
| mac.control.bed-set (sends) | Printer page / Control | Bed box `data-testid=bed-input`, "Set" `data-testid=bed-set` | type then click or Enter | Sends the bed target; 1 to 49 while printing or paused is refused with words in `data-testid=bed-refused` and nothing is sent. | mac.control.bed |
| mac.control.bed-off (sends) | Printer page / Control | "Off" `data-testid=bed-off` | click | Idle: sends bed off. Printing or paused: opens the bed-off question first. | mac.control.bed-off |
| mac.control.bed-off-confirm (sends) | Printer page / Control | Question with "Turn the bed off" / "Keep it at N°" (no id) | click | Yes sends bed off; the other keeps the target and sends nothing. | mac.control.bed-off |
| mac.control.fan (sends) | Printer page / Control | Fan menu `aria-label="<Fan> fan"` | select | Picking 0 / 20 / 40 / 60 / 80 / 100% sends that fan speed; fans the printer will not let him set show as plain text. | mac.control.nozzle |
| mac.control.light (sends) | Printer page / Control | "Turn on" / "Turn off" light button (idle only) (no id) | click | Sends the light switch and flips the wording. | mac.control.nozzle |
| mac.control.skip-choose | Printer page / Control | "Choose" `data-testid=skip-choose` in `skip-row` | click | Opens the Skip an object sheet; row appears only when the file names its objects. | mac.control.skip-open |
| mac.control.skip-plate | Printer page / Control | Plate map `aria-label="Objects on the plate"` in the Skip sheet | click | Toggles that object picked (badge turns blue); skipped objects cannot be picked. | mac.control.skip-open |
| mac.control.skip-plate-pan | Printer page / Control | Plate map `aria-label="Objects on the plate"` | drag | Pans the plate when zoomed in; a drag never picks an object. | mac.control.skip-open |
| mac.control.skip-plate-zoom | Printer page / Control | Plate map `aria-label="Objects on the plate"` | double-click | Zooms in on that spot, or back to the whole plate if already zoomed. | mac.control.skip-open |
| mac.control.skip-zoom-buttons | Printer page / Control | `aria-label="Zoom out"`, `"Zoom in"`, `"Show the whole plate"` ("Reset") | click | Zooms the map; Reset is disabled at full view. | mac.control.skip-open |
| mac.control.skip-search | Printer page / Control | Search `aria-label="Find an object by number or name"` | type | Shown only with more than 20 objects; filters the list, or says "No object matches". | mac.control.skip-open |
| mac.control.skip-checkbox | Printer page / Control | Row checkbox per object (no id) | click | Picks or unpicks that object and brings it into view on the map. | mac.control.skip-open |
| mac.control.skip-button | Printer page / Control | "Skip" / "Skip N objects" button in the sheet (no id) | click | Disabled unless the plan is valid; picking every object shows the "ends the print" warning and stays disabled; valid closes the sheet and asks the confirm. | mac.control.skip-open |
| mac.control.skip-confirm (sends) | Printer page / Control | Question with "Skip it" / "Skip them" / "Not now" (no id) | click | Yes sends the skip for those objects (customer-confirmed) and refreshes the map; Not now sends nothing. | mac.control.skip-open |
| mac.control.skip-close | Printer page / Control | Sheet X `aria-label="Close"`, "Done", or backdrop | click | Closes the sheet. | mac.control.skip-open |
| mac.control.lock-row | Printer page / Control | Lock row `data-testid=lock-row` | look | While printing or paused: "Move, home, extrude: locked. Unlock lets one command through, once." | mac.control.unlock |
| mac.control.unlock-one | Printer page / Control | "Unlock one" `data-testid=unlock-one` | click | Opens the Unlock one command sheet `unlock-sheet`. | mac.control.unlock |
| mac.control.unlock-pick | Printer page / Control | Radio rows `data-testid=unlock-home | unlock-raise | unlock-extrude | unlock-restart` | click | Selects one command and shows its risk sentence; only one can be picked. | mac.control.unlock |
| mac.control.unlock-confirm | Printer page / Control | "Unlock this once" `data-testid=unlock-confirm` | click | Disabled until one is picked; arms that one command and closes the sheet; nothing is sent yet. | mac.control.unlock |
| mac.control.unlock-cancel | Printer page / Control | "Cancel" or backdrop in the sheet (no id) | click | Closes with nothing unlocked. | mac.control.unlock |
| mac.control.send-unlocked (sends) | Printer page / Control | Red button named for the unlocked command `data-testid=send-unlocked` | click | Sends exactly that one command (Home all axes / Raise 10 mm / Extrude 5 mm / Restart) and locks again at once. | mac.control.unlock |
| mac.control.lock-again | Printer page / Control | "Lock again" `data-testid=lock-again` | click | Re-locks without sending. It also locks itself after 15 minutes or when the print ends. | mac.control.unlock |
| mac.control.motion (sends) | Printer page / Control | Jog arrows `aria-label="..."`, step groups `"XY step"` / `"Z step"`, "Home XY", "Home Z", "Home all" (idle only) | click | Step buttons change the distance; arrows move that axis by it; Home buttons home those axes; each sends one command. | mac.control.motion |
| mac.control.extrude (sends) | Printer page / Control | Length buttons "N mm", "+N mm", length slider, speed group `aria-label="Extrusion speed"` (idle only) | click | Speed buttons choose the rate; length buttons extrude that many mm. | mac.control.motion |
| mac.control.calibrate (sends) | Printer page / Control | Buttons under "Calibration" `data-testid=calibrations` (idle only) | click | Opens that calibration's question; Run sends it; Cancel sends nothing. | mac.control.motion |
| mac.control.idle-note | Printer page / Control | Hub's idle-only sentence (no id) | look | Explains in plain words what waits until the print is finished. | mac.control.panel |
| mac.control.estop-button | Printer page / Control | "Emergency stop" `data-testid=estop` | click | Shown only when the printer supports it; opens the question. | mac.control.estop |
| mac.control.estop-confirm (sends) | Printer page / Control | "Emergency stop?" with "Emergency stop" / "Cancel" (no id) | click | Yes sends M112 at once, marked as confirmed in the app, so no hub card follows; Cancel sends nothing. | mac.control.estop |
| mac.control.ending | Printer page / Control | Result line `data-testid=control-ending` | look | Shows Done / Refused / Can't tell for the last control change, with the same close, camera and ask-again buttons. | mac.control.panel |
| mac.filament.reels | Printer page / Filament | Reel card `data-testid=filament-section` | look | Shows the existing reel list (levels, weigh, add a reel); contents belong to the Filament screen. | mac.filament.slots |
| mac.filament.no-report | Printer page / Filament | "This printer does not report what is loaded." (no id) | look | Shown when a printer reports nothing. | mac.filament.slots |
| mac.more.files | Printer page / More | "Files on this printer" `data-testid=more-files` | click | Opens the printer-files panel `more-panel` (search, print, delete, layers); the Print choice opens the start screen. | mac.printer.more-panels |
| mac.more.mesh | Printer page / More | "Bed mesh" `data-testid=more-mesh` | click | Opens the bed mesh panel (shape, measure again). | mac.printer.more-panels |
| mac.more.calibration | Printer page / More | "Calibration" `data-testid=more-calibration` | click | Opens the panel; while printing says it waits until the print is finished and shows a lock icon. | mac.printer.more-panels |
| mac.more.calibration-run (sends) | Printer page / More | "Run" next to each calibration in the panel (no id) | click | Opens the question; Run sends that calibration (not marked dangerous), Cancel sends nothing. | mac.printer.calibration |
| mac.more.macros | Printer page / More | "Macros" `data-testid=more-macros` | click | Opens the printer's macro list; "open console" jumps to Console, "source" opens the config view. | mac.printer.more-panels |
| mac.more.console | Printer page / More | "Console" `data-testid=more-console` | click | Opens the console panel to send a command by hand. | mac.printer.more-panels |
| mac.more.charts | Printer page / More | "Charts" `data-testid=more-charts` | click | Opens temperature and speed charts, or the hub's reason there are none. | mac.printer.more-panels |
| mac.more.config | Printer page / More | "Config" `data-testid=more-config` | click | Opens the config-file viewer full screen (saving locked while printing); its Close returns to the page. | mac.printer.more-panels |
| mac.more.settings | Printer page / More | "Printer settings" `data-testid=more-settings` | click | Opens name, colour, address, cameras, what-it-can-do and alerts the printer reports. | mac.printer.more-panels |
| mac.more.tier-chip | Printer page / More | Ability chip `data-testid=tier-chip` | click | Opens the "what this printer can do from here" sheet; its close button returns. | mac.printer.more-panels |
| mac.more.remove | Printer page / More | "Remove this printer" `data-testid=more-remove` (red) | click | Opens the Remove panel (PrinterManage); confirming removes the printer and returns to the list. | mac.printer.more-panels |
| mac.more.panel-close | Printer page / More | X `data-testid=more-close`, or backdrop | click | Closes the panel. | mac.printer.more-panels |
| mac.bell.open | Bell | Bell button `data-testid=bell`, `aria-expanded` | click | Opens the Alerts popover `data-testid=bell-popover`; click again closes. What is on screen is marked read and the badge drops. | mac.bell.open |
| mac.bell.close | Bell | X `aria-label="Close alerts"` | click | Closes the popover. | mac.bell.open |
| mac.bell.empty | Bell | "No alerts" `data-testid=bell-empty` | look | Shows when nothing is open, answered or earlier. | mac.bell.open |
| mac.bell.problem | Bell | Red line (no id) | look | Shows when the feed read or Clear all fails, keeping the last list. | mac.bell.open |
| mac.bell.open-card | Bell | Open card `data-testid=bell-card-<id>` with status "Open" | click (its buttons) | Shows title, time and body with the same hub buttons as on the list (see mac.printers.card-*). | mac.bell.feed |
| mac.bell.fine-row | Bell | Answered row `data-testid=bell-fine-<key>` | look | Shows "It's fine" or "Dismissed" with its words `bell-fine-words`, or the hub's refusal, or "The printer no longer reports this." | mac.bell.dismiss |
| mac.bell.undo | Bell | "Undo" `data-testid=bell-undo` | click | Asks the hub to bring the alert back; if the printer still reports it the row goes and the card returns; otherwise the row says it is gone. Button is hidden once gone. | mac.bell.dismiss |
| mac.bell.look-again | Bell | "Look again" on an answered row (no id) | click | Meant to open that printer's camera; today it opens the printer page (see Dead ends). | mac.bell.open-printer |
| mac.bell.feed-row | Bell | History row `data-testid=bell-row-<id>` with status pill `bell-status` | look | Open / Seen, not fixed / Fixed / Earlier, ordered open first. | mac.bell.feed |
| mac.bell.open-printer | Bell | "Open printer" on an open or seen row (no id) | click | Closes the bell and opens that printer's page. | mac.bell.open-printer |
| mac.bell.clear-error | Bell | "Clear this error" (error-code rows) (no id) | click | Clears the printer's live error on the hub and refreshes. | mac.bell.dismiss |
| mac.bell.dismiss | Bell | "Dismiss" (other open rows) (no id) | click | Hides the row and tells the hub; it reappears under Dismissed with Undo. | mac.bell.dismiss |
| mac.bell.clear-all | Bell | "Clear all" `data-testid=bell-clear-all` | click | Shown only when something can be cleared; deletes all alerts on the hub, shows "Clearing…" and any failure sentence. No confirmation. | mac.bell.dismiss |
| mac.bell.card-nav | Bell | Card buttons Load filament / Open camera / Skip object / Notifications (no id) | click | Closes the bell and goes to the printer page or Settings (see Dead ends for what is lost). | mac.bell.open-printer |
| mac.dropped.arrive | Dropped model | Window (file from Finder) (no id) | drag (3MF / STL / STEP onto the window) | Banner "Adding <file> to your Library..." then Make opens on the "make-dropped" sheet with the added line and the Prepare flow for that model; nothing is sliced yet. | mac.dropped.finder-drag |
| mac.dropped.refused | Dropped model | Window (no id) | drag (G-code, other type, too big, unreadable) | Red banner says it is not a model file, too big, or could not be read; nothing is added; the window comes forward. | mac.dropped.finder-drag |
| mac.dropped.sheet | Dropped model | Sheet `data-testid=make-dropped` | look | Green added line, then Make's Prepare flow, with its own Close and next steps (owned by Make). | mac.dropped.sheet |
| mac.dropped.done | Dropped model | "Done" button (no id) | click | Shown when the file is added but there is no flow to start; returns to normal Make. | mac.dropped.sheet |
| mac.dropped.leave | Dropped model | Any sidebar item (no id) | click | Leaving Make drops the dropped sheet. | mac.dropped.sheet |
| mac.link.sheet | Link import | Sheet `data-testid=link-import`, address `link-import-url` | look | Titled "A model page on <site>" with "What I know" and "What I don't know yet" lists once read; spinner "Reading the link…" before. | mac.link.import |
| mac.link.add | Link import | Add button `data-testid=link-import-add` (hub's wording) | click | Saves the page as a Library bookmark once (double press gives one entry), closes the sheet and opens Make with the added line. Nothing downloaded or printed. | mac.link.import |
| mac.link.problem | Link import | Red box `data-testid=link-import-problem` | look | Shows why a link was refused or could not be added; the sheet stays open. | mac.link.import |
| mac.link.close | Link import | "Not now" / "Close" `data-testid=link-import-close` | click | Closes the sheet and adds nothing. | mac.link.import |
| mac.link.escape | Link import | Whole window (no id) | key (Escape) | Closes the sheet. | mac.link.import |
| mac.link.deep-link | Link import | Link `printerpilot://import?url=...` | click (from outside) | Brings the window forward and opens this sheet on that address. | mac.tray.quit-close |
| mac.layers.button | Layers | "Layers" `data-testid=print-layers` (a print row in Jobs) | click | Opens the layer viewer for this print's kept G-code in filament colour, following the printer while it prints. | mac.printer.live-layers |
| mac.layers.coming | Layers | Line `data-testid=print-layers-coming` | look | Spinner and "Getting the layers from the printer…" while the hub is still fetching; no button is drawn when the hub keeps none. | mac.printer.live-layers |
| mac.layers.rail-top | Layers | Top handle `data-testid=viewer-layer-slider` | drag | Moves the highest layer shown; readout `viewer-rail-top` shows layer number over Z. | mac.printer.live-layers |
| mac.layers.rail-low | Layers | Bottom handle `data-testid=viewer-layer-low` | drag | Moves the lowest layer shown so a range can be looked at; disabled when "This layer only" is on; cannot pass the top handle. | mac.printer.live-layers |
| mac.layers.rail-keys | Layers | Either handle `viewer-layer-slider` / `viewer-layer-low` | key (arrows) | Moves by one layer. | mac.printer.live-layers |
| mac.tray.open | Tray / menu bar | Menu item "Open PrinterPilot" (no id) | click | Shows, unminimises and focuses the window. | mac.tray.window |
| mac.tray.printer-row | Tray / menu bar | One row per printing printer, "SV08 Max · 42% · 1 h 12 m left" (paused prefixed "Paused") (no id) | click | Brings the window forward and opens that printer's page. | mac.tray.window |
| mac.tray.note | Tray / menu bar | Greyed line (no id) | look | Says "No printer is printing", "Can't reach your hub" or "Not connected to your hub yet"; not clickable. Menu refreshes every 10 s and only when the content changed. | mac.tray.window |
| mac.tray.tooltip | Tray / menu bar | Icon tooltip (no id) | hover | Says "PrinterPilot: 1 print running" / "N prints running" / "no printer is printing" / unreachable / not connected. | mac.tray.window |
| mac.tray.quit | Tray / menu bar | Menu item "Quit PrinterPilot" (no id) | click | Really quits the app (the only way, with Cmd+Q, to stop notifications). | mac.tray.quit-close |
| mac.tray.icon-double-click | Tray / menu bar | Tray icon (no id) | double-click | Brings the window back (Windows habit). | mac.tray.window |
| mac.tray.dock-badge | Tray / menu bar | Dock icon number (Windows: taskbar dot) (no id) | look | Shows the unread alert count; an unreachable hub leaves it as it was. | mac.tray.quit-close |
| mac.tray.dock-click | Tray / menu bar | Dock icon with the window hidden (no id) | click | Shows the window again. | mac.tray.window |
| mac.tray.close-hides | Tray / menu bar | Window close button (red dot) (no id) | click | Hides the window and keeps the app running; the first time per run a notification says "PrinterPilot is still running" in the menu bar (system tray on Windows). | mac.tray.quit-close |
| mac.tray.cmd-q | Tray / menu bar | App menu Quit, Cmd+Q (no id) | key | Really quits; the close that follows does not hide to the tray. | mac.tray.quit-close |
| mac.tray.notification-click | Tray / menu bar | Alert notification banner (no id) | click | Brings the window forward and opens the printer that alert was about; also works when Focus swallowed the click and the app merely comes forward within a short time. | mac.tray.quit-close |
| mac.tray.hidden-alerts | Tray / menu bar | Hidden window (no id) | look | Alerts are still read every 10 s and raised as notifications while the window is hidden. | mac.tray.quit-close |
| mac.tray.second-launch | Tray / menu bar | Launching a second copy (no id) | click (app icon) | Does not start another copy; the running window comes forward. | mac.tray.window |
| mac.tray.deep-link-printer | Tray / menu bar | Link `printerpilot://printer?id=<id>` | click (from outside) | Brings the window forward and opens that printer. | mac.tray.quit-close |
| mac.tray.deep-link-open | Tray / menu bar | Link `printerpilot://open?id=<id>` | click (from outside) | Brings the window forward and opens that model in the Library. | mac.tray.quit-close |
| mac.tray.deep-link-refused | Tray / menu bar | Link `printerpilot://pair?...` or any unknown link | click (from outside) | Window comes forward with a banner: pairing is by the twelve-character code, or "That link isn't one PrinterPilot can open, so it was ignored." | mac.tray.quit-close |
| mac.printerdetail.list.open-card | Printers list (`Printers.tsx`, legacy) | Idle printer card `plain-card` | click / key Enter or Space | Opens that printer's detail page. | mac.printer.list |
| mac.printerdetail.list.add | Printers list | Add printer button `add-printer` | click | Opens the Add printer flow. | mac.printer.list |
| mac.printerdetail.list.retry | Printers list | Try again `printers-retry` under the hub-did-not-answer box | click | Reads the printers again at once; the last good cards stay on screen meanwhile. | mac.printer.list |
| mac.printerdetail.list.empty | Printers list | Empty state "No printers are set up" (no id) | look | Says no printers yet and points to Add printer. | mac.printer.list |
| mac.printerdetail.list.next-up | Printers list | "Next up: <job>" line `next-up-<id>` | look | Shows the queue's next job per printer; no line when the hub has none. | mac.printer.list |
| mac.printerdetail.list.needs-you | Printers list | Needs-you rows (`NeedsYou.tsx` buttons, Open, camera) | click | Row buttons fix the problem (may send); Open goes to the printer page; camera opens the camera screen; list refreshes after a change. | mac.printer.list |
| mac.printerdetail.list.running-card | Printers list | Running print card (`Hero.tsx`: detail, camera, model, kept print, Open Make) | click | Opens detail, camera, model in Make, kept file in Make, or Make with nothing chosen, per the part clicked. | mac.printer.list |
| mac.printerdetail.back | Printer page | ‹ Printers button (no id) | click | Returns to the printers list. | mac.printer.list |
| mac.printerdetail.ask-about | Printer page | Ask about this printer (no id) | click | Opens the assistant chat about that printer. | mac.printer.list |
| mac.printerdetail.state-pill | Printer page | State pill (Printing / Paused / Error / Offline / Idle) (no id) | look | Shows the printer's current state word with matching colour. | mac.printer.list |
| mac.printerdetail.tier-chip | Printer page | Tier chip `tier-chip` | click | Opens the abilities sheet. | mac.printer.list |
| mac.printerdetail.abilities-close | Printer page | Abilities sheet `abilities-sheet` Done button | click | Closes the sheet; shows what it can and cannot do (`abilities-can`, `abilities-cannot`). | mac.printer.list |
| mac.printerdetail.retry | Printer page | Try again `printer-retry` in the red error box | click | Re-reads the printer at once; last good answer stays below the box. | mac.printer.sections |
| mac.printerdetail.loading | Printer page | "Asking your hub about this printer" (no id) | look | Shows a spinner until the first answer, then the page. | mac.printer.sections |
| mac.printerdetail.needs-you | Printer page | Needs-you rows `printer-needs-you` (e.g. Restart and reheat the bed) | click | Runs the row's fix (may send), then the page and rows refresh. | mac.printer.now |
| mac.printerdetail.header-facts | Printer page | Name, colour swatch, line, job picture, % bar, facts (no id) | look | Shows the printer's live name, line, job title, picture, progress and facts. | mac.printer.list |
| mac.printerdetail.job-picture | Printer page | Job picture (`OpensFullSize`) | click | Opens the job picture full size. | mac.printer.now |
| mac.printerdetail.temps-card | Printer page | Temperatures card (no id) | look | Lists each heater reading; a heater that is off is marked; says why when none. | mac.printer.now |
| mac.printerdetail.alerts | Printer page | Alerts card (no id) | look | Lists alerts with time and level, or "The printer has no alerts." | mac.printer.now |
| mac.printerdetail.camera-still | Printer page | Camera still card (`OpensFullSize`) | click / look | Shows the latest still, refreshed every 10 s; click opens it full size; a failed fetch keeps the last picture and says why. | mac.printer.now |
| mac.printerdetail.charts | Printer page | Charts (progress/temperature) or charts note (no id) | look | Draws each chart with ticks and caption; shows the hub's note when there are none. | mac.printer.now |
| mac.printerdetail.print-tools | Printer page | `PrintTools` strip (tray swatches) | look | Shows the tools/trays the print uses. | mac.printer.live-layers |
| mac.printerdetail.start-from-files | Printer page | Start on a file in Files on this printer (`StartScreen.tsx`) | click | Opens the start screen (sends nothing); its confirm sends the start; page refreshes after. | mac.printer.live-layers |
| mac.printerdetail.start-close | Printer page | Start screen close (no id) | click | Closes it, nothing sent. | mac.printer.live-layers |
| mac.printerdetail.open-source | Printer page | Read what each macro does (linklike, in Macros card) (no id) | click | Opens the Macros and settings screen for this printer. | mac.printer.live-layers |
| mac.printerdetail.open-console | Printer page | Console link in Macros card (no id) | click | Opens the console panel. | mac.printer.live-layers |
| mac.printerdetail.manage-toggle | Printer page | Printer settings Change… / Cancel `printer-settings-toggle` | click | Opens or closes the settings form, loaded from the hub. | mac.printer.manage |
| mac.printerdetail.manage-name | Printer page | Printer name field (no id) | type | Edits the draft name. | mac.printer.manage |
| mac.printerdetail.manage-colour | Printer page | Colour swatches `Colour #xxxxxx` | click | Selects that colour (pressed state). | mac.printer.manage |
| mac.printerdetail.manage-address | Printer page | Address field (no id) | type | Edits the draft address. | mac.printer.manage |
| mac.printerdetail.manage-cameraport | Printer page | Camera port field (no id) | type | Edits the draft camera port. | mac.printer.manage |
| mac.printerdetail.manage-bambu | Printer page | Serial and Access code fields (Bambu only; code is masked) (no id) | type | Accepts a new serial / code; blank keeps the stored one. | mac.printer.manage |
| mac.printerdetail.manage-apply | Printer page | Apply button (no id) | click | Sends ONE update with only what changed to the hub (no printer command); shows "saved" or the hub's error. | mac.printer.manage |
| mac.printerdetail.remove-open | Printer page | Remove printer… `printer-remove-open` | click | Opens the removal confirmation with what will be deleted and kept; deletes nothing yet. | mac.printer.remove |
| mac.printerdetail.remove-keep-history | Printer page | Keep history checkbox in `printer-remove` | click | Switches between the keep list and the delete-all list. | mac.printer.remove |
| mac.printerdetail.remove-confirm | Printer page | Remove printer `printer-remove-confirm` | click | Removes the printer (with or without history as chosen) and returns to the list; failure says why and stays open. | mac.printer.remove |
| mac.printerdetail.remove-cancel | Printer page | Cancel in the removal box (no id) | click | Closes the box; nothing deleted. | mac.printer.remove |
| mac.printerdetail.remove-error | Printer page | Remove load/failure message (no id) | look | Shows the hub's sentence; Cancel is the way out. | mac.printer.remove |
| mac.printerdetail.temp-presets | Printer page | Heat up for PLA/PETG/ABS… and Cool `heat-presets` (sends) | click | Sends nozzle and bed targets in order; banner says Heating or Cooling down; a bed under 50 C is refused by the hub. | mac.printer.now |
| mac.printerdetail.temp-graph | Printer page | Temperature graph `temp-graph` | look | Draws temperature history; hidden if the printer has none. | mac.printer.now |
| mac.printerdetail.chamber | Printer page | Chamber reading (no id) | look | Shows chamber temperature when reported. | mac.printer.now |
| mac.printerdetail.panel-banner | Printer page | Result banner under panels (good / bad / "Cancelled. Nothing was sent.") (no id) | look | Says what was sent or why it was refused. | mac.printer.now |
| mac.printerdetail.ask-sheet | Printer page | App's own question sheet (Measure the bed / Run it / Save and restart) buttons yes / no (no id) | click | Yes sends the command; No closes, nothing sent. | mac.printer.list |
| mac.printerdetail.card-sheet | Printer page | Hub's confirm card sheet, Do it / Cancel (any panel) (no id) | click | Do it re-sends with the hub's token; Cancel closes with "Cancelled. Nothing was sent." | mac.printer.list |
| mac.printerdetail.mesh-open | Printer page | Bed mesh preview picture `mesh-open` | click | Opens the bed-mesh dialog. | mac.printer.bed-mesh |
| mac.printerdetail.mesh-load-profile | Printer page | Load button per saved bed profile (sends) (no id) | click | Loads that profile on the printer; only shown when not printing and not already loaded. | mac.printer.bed-mesh |
| mac.printerdetail.mesh-measure | Printer page | Measure the bed again (sends) (no id) | click | Opens a question; Measure the bed sends a bed-mesh calibration (printer heats and probes); Not now cancels. | mac.printer.bed-mesh |
| mac.printerdetail.mesh-none | Printer page | Bed mesh empty text (no id) | look | Says no measurement is loaded or the printer reports no mesh; section hidden if printer lacks the feature. | mac.printer.bed-mesh |
| mac.printerdetail.macro-run | Printer page | Macro buttons in Macros card (sends) (no id) | click | Sends that macro; macros that ask first open a Run it / Not now question; disabled when offline. | mac.printer.more-panels |
| mac.printerdetail.endstops | Printer page | Check endstops (no id) | click | Reads and shows the endstop states (read only), or why it could not. | mac.printer.more-panels |
| mac.printerdetail.save-config | Printer page | Save changed settings and restart (sends) (no id) | click | Opens a question; Save and restart sends SAVE_CONFIG; shown only when settings are waiting. | mac.printer.more-panels |
| mac.printerdetail.system-rows | Printer page | System card rows (no id) | look | Shows the printer's system facts. | mac.printer.more-panels |
| mac.addprinter.back | Add printer | ‹ Back (no id) | click | Goes back one step. | mac.addprinter.find |
| mac.addprinter.close | Add printer | Close (hidden on the done screen) (no id) | click | Leaves the flow without adding. | mac.addprinter.find |
| mac.addprinter.scanning | Add printer | Looking-for-printers spinner (no id) | look | Shows while the hub searches its network. | mac.addprinter.find |
| mac.addprinter.pick-found | Add printer | Discovered printer tile (disabled if already added) (no id) | click | Selects it and moves to its pairing steps; "already added" tiles do nothing. | mac.addprinter.find |
| mac.addprinter.enter-ip | Add printer | Enter an IP address tile (no id) | click | Shows the address entry screen. | mac.addprinter.find |
| mac.addprinter.not-listed | Add printer | My printer is not listed tile (no id) | click | Shows the brand grid. | mac.addprinter.find |
| mac.addprinter.host-submit | Add printer | Address field + Next (no id) | type / click / key Enter | Sends the address to the hub and moves on; bad address shows a message. | mac.addprinter.find |
| mac.addprinter.pick-brand | Add printer | Brand tile (no id) | click | Shows that brand's models. | mac.addprinter.find |
| mac.addprinter.pick-model | Add printer | Model tile (no id) | click | Moves to that model's pairing steps. | mac.addprinter.find |
| mac.addprinter.bambu-mode | Add printer | Bambu Watch only / Full control tiles (no id) | click | Chooses the pairing mode and goes to the steps. | mac.addprinter.find |
| mac.addprinter.steps-fields | Add printer | Credential fields (access code, serial, API key) (no id) | type | Edits the typed value; shown per model. | mac.addprinter.find |
| mac.addprinter.pair | Add printer | Pair button (no id) | click / key Enter | Sends the credentials to the hub, which checks the printer; wrong values show the validation message. | mac.addprinter.find |
| mac.addprinter.capability-continue | Add printer | Paired summary (tier, capabilities) and Continue (no id) | click | Shows what the printer can do, then moves to naming. | mac.addprinter.find |
| mac.addprinter.name | Add printer | Name field (no id) | type | Edits the printer name. | mac.addprinter.finish |
| mac.addprinter.colour | Add printer | Colour swatches (no id) | click | Selects the colour. | mac.addprinter.finish |
| mac.addprinter.finish | Add printer | Done button (no id) | click / key Enter | Saves the printer with that name and colour; empty name shows a message. | mac.addprinter.finish |
| mac.addprinter.back-to-printers | Add printer | Back to printers (done screen) (no id) | click | Leaves the flow; the new printer is in the list. | mac.addprinter.finish |
| mac.addprinter.failed-retry | Add printer | Failed screen Try again (no id) | click | Retries pairing, keeping what was typed. | mac.addprinter.finish |
| mac.addprinter.failure-box | Add printer | Red failure box (no id) | look | Shows the hub's error; Back/Close is the way out. | mac.addprinter.finish |
| mac.cameras.close | Camera screen | Close camera `close-camera` and breadcrumb printer name | click | Returns to the previous screen. | mac.cameras.live |
| mac.cameras.switch | Camera screen | Camera switcher `camera-choice-<id>` (only with 2+ cameras) | click | Shows that camera; extra cameras are live-only and say "not recorded". | mac.cameras.live |
| mac.cameras.recording-picker | Camera screen | Recording select `recording-picker` (2+ recordings) | click / key | Loads the chosen print's recording. | mac.cameras.recording |
| mac.cameras.live-picture | Camera screen | Live picture `live-camera` with Live tag `live-tag` | look | Shows the live stream with time; on a drop keeps the greyed last picture; `camera-unavailable` shows the hub's reason and fix. | mac.cameras.live |
| mac.cameras.zoom-wheel | Camera screen | Live picture (no id) | scroll / pinch | Zooms toward the pointer, up to 6x; page does not scroll. | mac.cameras.live |
| mac.cameras.pan | Camera screen | Live picture when zoomed (no id) | drag | Moves the picture around. | mac.cameras.live |
| mac.cameras.fit-dblclick | Camera screen | Live picture (no id) | double-click | Returns to fit. | mac.cameras.live |
| mac.cameras.zoom-buttons | Camera screen | Zoom out / Zoom in / Fit buttons, `zoom-text` | click | Steps zoom by 1.5x; − and Fit disabled at 1x, + disabled at max. | mac.cameras.live |
| mac.cameras.timeline | Camera screen | Timeline slider `timeline` | drag / key | Scrubs recorded pictures (thumbnails while moving, sharp on release); right end is Now. | mac.cameras.timeline |
| mac.cameras.prev-next | Camera screen | Previous picture / Next picture (no id) | click | Steps one frame; disabled at the ends. | mac.cameras.timeline |
| mac.cameras.back-to-live | Camera screen | Back to live `back-to-live` | click | Returns to the live picture (or running recording). | mac.cameras.recording |
| mac.cameras.first-problem | Camera screen | ⚑ First problem `first-problem` | click | Jumps to the first flagged moment; disabled when none. | mac.cameras.recording |
| mac.cameras.jump-layer | Camera screen | Layer number field + Jump to layer (no id) | type / click / key Enter | Jumps to that layer, or says the layer is not in the recording. | mac.cameras.timeline |
| mac.cameras.earlier-later | Camera screen | Earlier / Later (no id) | click | Slides the 20-minute window; disabled when there is nothing more. | mac.cameras.timeline |
| mac.cameras.flag-rows | Camera screen | Issues / Notes flag rows (no id) | click | Jumps to that moment. | mac.cameras.recording |
| mac.cameras.card-retry | Camera screen | Try again in `camera-card` (failed state) | click | Reloads the recording. | mac.cameras.live |
| mac.cameras.error | Camera screen | Red error box (no id) | look | Says why the recording failed; live picture stays. | mac.cameras.live |
| mac.cameras.still | Printer page / print sheet | `useStill` still (refreshed every 15 s) | look | Keeps last picture and says why when a fetch fails. | mac.cameras.live |
| mac.cameras.recorded | Camera screen | Recorded frame `recorded-tag` | look | Shows the saved picture with time and layer, or the hub's reason. | mac.cameras.recording |
| mac.live.pause | Live controls | Pause (sends) (no id) | click | Sends pause; banner "Paused."; only shown when the print can pause. | mac.control.motion |
| mac.live.resume | Live controls | Resume (sends) (no id) | click | Sends resume; banner "Resumed." | mac.control.motion |
| mac.live.cancel-print | Live controls | Cancel print (sends) (no id) | click | Opens "Cancel this print?" question first. | mac.control.motion |
| mac.live.cancel-confirm | Live controls | Cancel the print / Keep printing in the question (no id) | click | Cancel the print sends the stop (hub may add its own card); Keep printing sends nothing. | mac.control.motion |
| mac.live.speed-slider | Live controls | Speed slider + Apply (sends) (no id) | drag / click | Apply sends the percentage; disabled when unchanged. | mac.control.speed-flow |
| mac.live.speed-levels | Live controls | Speed level buttons (Bambu names) (sends) (no id) | click | Sends that level; the current one is pressed. | mac.control.speed-flow |
| mac.live.flow | Live controls | Flow slider + Apply (sends) (no id) | drag / click | Sends the flow percentage. | mac.control.speed-flow |
| mac.live.heater-target | Live controls | Heater target field `<label> target` in `heaters` | type | Edits the draft; out-of-range shows "0 to N only" and Set disables. | mac.control.nozzle |
| mac.live.heater-set | Live controls | Set (sends) (no id) | click | Sends the target; a bed under 50 C while printing is refused by the hub. | mac.control.nozzle |
| mac.live.heater-off | Live controls | Off (sends) (no id) | click | Sends target 0 for that heater. | mac.control.bed-off |
| mac.live.fan | Live controls | Fan slider + Apply (sends); automatic fans show text only (no id) | drag / click | Sends fan percentage; non-controllable fans say the printer controls it. | mac.control.nozzle |
| mac.live.light | Live controls | Light on / Light off / Turn on / Turn off (sends) (no id) | click | Switches the light and reports the new state. | mac.control.nozzle |
| mac.live.light-flash | Live controls | Flash (sends) (no id) | click | Flashes the light; shown only where supported. | mac.control.nozzle |
| mac.live.xy-step | Live controls | XY step buttons (no id) | click | Chooses jog distance (pressed state); sends nothing. | mac.control.motion |
| mac.live.z-step | Live controls | Z step buttons (no id) | click | Chooses Z jog distance; sends nothing. | mac.control.motion |
| mac.live.jog | Live controls | Jog pad Y+ X- X+ Y- Z+ Z- (sends) (no id) | click | Moves that axis by the chosen step; idle printer only. | mac.control.motion |
| mac.live.home | Live controls | Home XY / Home Z / Home all (sends) (no id) | click | Homes those axes. | mac.control.motion |
| mac.live.extrude | Live controls | Retract buttons and +N mm (sends) (no id) | click | Pulls back or pushes filament at the chosen speed. | mac.control.motion |
| mac.live.extrude-length | Live controls | Length slider (no id) | drag | Changes the push length; sends nothing. | mac.control.motion |
| mac.live.extrude-speed | Live controls | Extrusion speed buttons (no id) | click | Chooses speed; sends nothing. | mac.control.motion |
| mac.live.calibrate | Live controls | Calibration buttons (sends) (no id) | click | Opens the question; Run sends the calibration; Cancel does not. | mac.control.motion |
| mac.live.idle-note | Live controls | Idle-only note (no id) | look | Explains why moving/extruding/calibrating are off during a print. | mac.control.panel |
| mac.live.emergency | Live controls | Emergency stop `data-testid=live-estop` (sends) | click | Asks "Emergency stop?" in the app at once; Yes sends M112 confirmed in the app (no hub card), Cancel sends nothing. Two taps, always. | mac.control.estop |
| mac.live.zoffset | Live controls | Closer / Further step buttons (sends) (no id) | click | Nudges the Z offset; line shows the new value. | mac.control.speed-flow |
| mac.live.keep-offset | Live controls | Keep this offset for future prints (sends) (no id) | click | Sends the save line (hub card may ask); explains it becomes permanent on next save. | mac.control.speed-flow |
| mac.live.skip-toggle | Live controls | Show the plate / Hide (no id) | click | Shows or hides the objects picker. | mac.control.skip-open |
| mac.live.skip-tap | Live controls | Object on the plate map (no id) | click | Picks or unpicks that object. | mac.control.skip-open |
| mac.live.skip-drag | Live controls | Plate map (no id) | drag | Pans the plate (4 px threshold, not a pick). | mac.control.skip-open |
| mac.live.skip-zoom | Live controls | Plate map and Zoom in / Zoom out / Show the whole plate (no id) | scroll / double-click / click | Zooms about the pointer; double-click zooms in then resets. | mac.control.skip-open |
| mac.live.skip-find | Live controls | Find an object field (20+ objects) (no id) | type | Filters the list by number or name. | mac.control.skip-open |
| mac.live.skip-check | Live controls | Object checkbox rows (no id) | click | Picks an object (skipped ones disabled); scrolls it into view on the map. | mac.control.skip-open |
| mac.live.skip-button | Live controls | Skip N objects (sends) (no id) | click | Opens the question; Skip it / Skip them sends; Not now sends nothing; "ends the print" warning shown if all would be skipped. | mac.control.skip-open |
| mac.live.ask-sheet | Live controls | App question sheet yes / no (no id) | click | Yes sends; no closes with nothing sent. | mac.control.panel |
| mac.live.card-sheet | Live controls | Hub confirm card Do it / Cancel (no id) | click | Do it sends with the token; Cancel says "Cancelled. Nothing was sent." | mac.control.panel |
| mac.live.banner | Live controls | Result banner and load error text (no id) | look | Shows what happened or the hub's words; last answer kept. | mac.control.panel |
| mac.console.open | Console | Console row `Open the console` (only when offered) | click | Opens the console panel. | mac.console.use |
| mac.console.close | Console | Close (no id) | click | Closes the panel. | mac.console.use |
| mac.console.printer-picker | Console | Printer choice buttons (2+ consoles) (no id) | click | Switches to that printer with its own history. | mac.console.use |
| mac.console.clear | Console | Clear (no id) | click | Empties the log on screen, the printer's own lines up to now included (as the phone does); nothing is deleted on the printer and nothing is sent. | mac.console.use |
| mac.console.log | Console | Printer log `printer-log` | look | Shows the printer's own log refreshed every 2 s; empty text when none. | mac.console.use |
| mac.console.quick | Console | Quick command buttons (sends) (no id) | click | Sends that line; red ones open the card first. | mac.console.use |
| mac.console.send | Console | Command field + Send (sends) (no id) | type / click / key Enter | Sends the typed line; shows result or error line. | mac.console.use |
| mac.console.history | Console | Command field (no id) | key ArrowUp / ArrowDown | Recalls earlier typed lines. | mac.console.use |
| mac.console.chips | Console | Recent / suggestion chips `console-chips` | click | Fills the field only; sends nothing. | mac.console.use |
| mac.console.card | Console | "Needs your OK" sheet Do it / Cancel (no id) | click | Do it sends with the hub's token; Cancel logs a declined line. | mac.console.use |
| mac.console.not-offered | Console | Not-offered / load error text (no id) | look | Says why there is no console. | mac.console.use |
| mac.source.back | Macros and settings | ‹ printer name (no id) | click | Returns to the printer page. | mac.source.browse |
| mac.source.ask-why | Macros and settings | Ask why it did something (`WhyAsk`) suggestions + field + submit | click / type | Asks the assistant using the macros; shows answer or failure. | mac.source.browse |
| mac.source.open-macro | Macros and settings | Macro row `Macro <name>` | click | Opens the macro's G-code, description and variables. | mac.source.browse |
| mac.source.show-secrets | Macros and settings | Show passwords and keys checkbox (no id) | click | Reloads showing hidden values; unticking hides them at once and withdraws sharing. | mac.source.browse |
| mac.source.share-secrets | Macros and settings | Let the assistant see them too (only when offered) (no id) | click | Allows the assistant to read secrets for the next question. | mac.source.browse |
| mac.source.open-config | Macros and settings | Config file row (no id) | click | Opens the config file text. | mac.source.browse |
| mac.source.vendor-path | Macros and settings | Firmware file path field (no id) | type | Edits the path to fetch. | mac.source.browse |
| mac.source.vendor-download | Macros and settings | Download button (no id) | click | Fetches one named file from the maker's public repo (read only for the printer); shows it or the error. | mac.source.browse |
| mac.source.read-fetched | Macros and settings | "Read <file>" and per-file Read (no id) | click | Opens the downloaded file. | mac.source.browse |
| mac.source.detail-back | Macros and settings | ‹ Back in macro/file view (no id) | click | Returns to the list. | mac.source.browse |
| mac.source.none | Macros and settings | `source-none` card and failure box | look | Says this printer has no source or why it failed. | mac.source.browse |
| mac.calibration.entry | Calibration | Calibrate card `calibration-entry` | click | Opens the Calibration screen; sends nothing. | mac.printer.calibration |
| mac.calibration.close | Calibration | Close `calibration-close` | click | Closes the screen. | mac.printer.calibration |
| mac.calibration.filament | Calibration | Filament select `calibration-filament` | click / key | Reloads the test list for that filament; disabled while slicing. | mac.printer.calibration |
| mac.calibration.pick-test | Calibration | Test row `calibration-test-<id>` | click | Opens that test's range and explanation. | mac.printer.calibration |
| mac.calibration.not-offered | Calibration | Not offered rows (no id) | look | Say why a test is not available for this printer. | mac.printer.calibration |
| mac.calibration.retry | Calibration | Retry `calibration-retry` in `calibration-retry-card` | click | Asks the hub for the tests again. | mac.printer.calibration |
| mac.calibration.back | Calibration | ‹ Back `calibration-back` | click | Returns to the test list. | mac.printer.calibration |
| mac.calibration.param | Calibration | Test setting fields (checkbox, select, number) `calibration-param-<key>` | click / type | Changes the value; a bad value shows `calibration-param-problem` and disables Slice. | mac.printer.calibration |
| mac.calibration.slice | Calibration | Slice button `calibration-slice` | click | Slices once on the hub (second click ignored); shows progress, never prints. | mac.printer.calibration |
| mac.calibration.result | Calibration | Result card `calibration-result` (bands, squares, check) | look | Shows what the print will contain and the file check. | mac.printer.calibration |
| mac.calibration.layers | Calibration | See the layers `calibration-layers` | click | Opens the layer viewer for the sliced file. | mac.printer.calibration |
| mac.calibration.queue | Calibration | Add to the queue `calibration-queue` | click | Adds the file to the queue (does not start it); shows `calibration-queued` or the error. | mac.printer.calibration |
| mac.calibration.failed | Calibration | `calibration-failed`, `calibration-lost`, Everything Orca printed | click / look | Shows the hub's reason; the details fold opens the raw output; change setting and Slice again is the way out. | mac.printer.calibration |
| mac.calibration.bedmesh-view | Bed mesh dialog | 3D / Flat map `bed-view-3d`, `bed-view-map` | click | Switches the picture (pressed state). | mac.printer.bed-mesh |
| mac.calibration.bedmesh-3d | Bed mesh dialog | 3D surface `bed-surface` | drag / scroll / double-click | Turns, zooms and (double-click) resets the view. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-map-pick | Bed mesh dialog | Flat map `bed-map` | click | Shows that spot's height in `bed-map-readout`. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-source | Bed mesh dialog | Smoothed / Probed only (no id) | click | Switches the surface; only when probed data exists. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-points | Bed mesh dialog | Show the measured points `bed-show-points` | click | Draws or hides probe dots; disabled while comparing. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-tilt | Bed mesh dialog | Remove tilt `bed-remove-tilt` | click | Flattens out the overall lean to show the bed's own shape. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-height | Bed mesh dialog | Height scale slider `bed-height-scale` | drag | Exaggerates the 3D height; words update. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-compare | Bed mesh dialog | Compare with an earlier print's bed `bed-compare` | click | Lists earlier prints; picking one draws the difference; Cancel closes the list. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-stop | Bed mesh dialog | Stop `bed-compare-stop` / Stop comparing | click | Returns to today's bed. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-close | Bed mesh dialog | Close `mesh-close`; click outside | click / key | Closes the dialog. | mac.printer.bed-mesh |
| mac.calibration.bedmesh-none | Bed mesh dialog | `bed-none` | look | Says there is no mesh or the two cover different areas. | mac.printer.bed-mesh |
| mac.filament.row | Filament card | Filament row (reel or "add") (no id) | click | Opens the correct-it sheet for that slot. | mac.filament.slots |
| mac.filament.materials | Filament card | Materials strip `materials-strip` | look | Shows a dot per loaded material, active slot ringed, low warnings. | mac.filament.slots |
| mac.filament.sheet-close | Filament card | Close in `filament-sheet` | click | Closes the sheet. | mac.filament.slots |
| mac.filament.sheet-material | Filament card | Material field (new reel only) (no id) | type | Names the material. | mac.filament.slots |
| mac.filament.sheet-grams | Filament card | Grams field (no id) | type | Enters the weight. | mac.filament.slots |
| mac.filament.sheet-save | Filament card | Save / Weigh button (no id) | click | Records the weight or adds the reel in the hub (no printer command); failure shows below. | mac.filament.slots |
| mac.filament.spool-make | Filament card | Make a preset `spool-make-<id>` | click | Makes a preset in My presets and shows `spool-made-<id>`; failure says why. | mac.filament.slots |
| mac.filament.spool-why | Filament card | `spool-why-<id>` | look | Says why no preset is offered. | mac.filament.slots |
| mac.trays.option | Tray picker | Tray option `tray-option-<filament>-<slot>` | click | Chooses that tray; greyed trays show why they cannot print it. | mac.trays.pick |
| mac.trays.cancel | Tray picker | Cancel (no id) | click | Closes without starting. | mac.trays.pick |
| mac.trays.start | Tray picker | Start `tray-picker-start` (sends) | click | Starts the queued job on the chosen trays; a colour mismatch shows the question instead. | mac.trays.pick |
| mac.trays.use-anyway | Tray picker | Use these colours anyway `tray-picker-use-anyway` (sends) | click | Starts despite the colour mismatch. | mac.trays.pick |
| mac.trays.problem | Tray picker | `tray-picker-problem`, `tray-picker-note`, "Choose a tray" | look | Shows the hub's refusal or why nothing is offered; stays open. | mac.trays.pick |
| mac.reorder.drag | Reorder tile | Grip `reorder-grip:<id>` onto another tile | drag | Moves the printer higher or lower; order is saved on the hub. | mac.printers.reorder |
| mac.reorder.retry | Reorder tile | Try again `printer-order-retry` in `printer-order-problem` | click | Retries saving the order. | mac.printers.reorder |
| mac.retry.button | Any error box | Try again `retry` | click | Asks again at once instead of waiting for the next poll. | mac.printers.verdict |
| mac.jobs.open | Jobs | Jobs tab (board of one card per printer, then History) `jobs-board` | look | Shows one card per printer in the shared printer order, each with its name, photo and a pill (On track, Ready, Paused, Off), then a History card; the right half shows the running or newest print. | mac.jobs.board |
| mac.jobs.loading | Jobs | "Asking your hub what is printing and what is next..." line | look | Shown until the first read of printers and queue returns; replaced by the cards. | mac.jobs.board |
| mac.jobs.empty | Jobs | "Nothing queued" card | look | With nothing printing and nothing waiting on any printer, says "Nothing is printing and nothing is waiting." | mac.jobs.board |
| mac.jobs.empty-make | Jobs | "Find something to print" `Find something to print` | click | On the empty card, opens the Make tab. | mac.jobs.board |
| mac.jobs.stale | Jobs | "Can't reach your Mac. Showing HH:MM." banner with Try again `Try again` | click | When a read fails the last list stays on screen greyed with the time it was read; Try again re-reads at once and clears the banner when it works. | mac.jobs.board |
| mac.jobs.error-first | Jobs | "Can't reach your Mac." banner (no list yet) with Try again | click | With no list ever loaded, Try again re-reads printers and queue and draws the board when it answers. | mac.jobs.board |
| mac.jobs.manage | Jobs | Manage queues `jobs-manage` | click | Replaces the board with the queue screen (named queues, which printers each feeds), with a "‹ Jobs" back button. | mac.jobs.board |
| mac.jobs.manage-back | Jobs | "‹ Jobs" back button on Manage queues and on Show all `jobs-back` | click | Returns to the board; from Manage it re-reads printers and queue so changes made there show. | mac.jobs.board |
| mac.jobs.add-file | Jobs | Add a file `jobs-add` | click | Opens the "Add to the queue" panel above the board; clicking it again closes the panel. | mac.jobs.board |
| mac.jobs.add-file-done | Jobs | Add-to-queue panel finishing (see mac.queue.add.*) | click | After a file is added the panel closes, a status line says what was added, and the board re-reads so the new job shows under its printer. | mac.jobs.board |
| mac.jobs.printer-reorder | Jobs | Printer group card (draggable tile) `jobs-tile:<printerId>` | drag | Dragging one printer's card onto another changes the shared printer order (same order as the Printers home); a notice explains the pending order. "Any printer" group cannot be dragged. | mac.jobs.board |
| mac.jobs.now-select | Jobs | Now row on a printer card (thumbnail, title, "Now · 62% · 1 h 48 m left") `jobs-now-<printerId>` | click | Selects it and the right half shows that printer's current print with its live control panel. | mac.jobs.now |
| mac.jobs.now-select-key | Jobs | Now row, Next row and History row (all `role=button`, tab-focusable) | key | Enter or Space on a focused row selects it exactly as a click does. | mac.jobs.now |
| mac.jobs.now-open-printer | Jobs | Open the printer `jobs-fix-now-<printerId>` | click | On a printer that needs him but has no action card, opens that printer's own page. | mac.jobs.now |
| mac.jobs.card-actions | Jobs | Hub action card on a Now row (title plus buttons, e.g. Load filament, Resume, Check notifications) (sends) `jobs-card-<printerId>` | click | Each button does what the same button does on the Printers home: opens the printer at the named section, opens Settings, or runs the card's command through the guarded path; the list re-reads after. | mac.jobs.now |
| mac.jobs.next-select | Jobs | Next row (queued job: thumbnail, name, "Next · available after..., ready to start, or can't start: ...") `jobs-next-<entryId>` | click | Selects it; the right half shows its picture, name, target printer, time, grams, finish time, colours needed against colours loaded, and warnings. | mac.jobs.next-start |
| mac.jobs.next-start | Jobs | Start (sends) `jobs-start-<entryId>` | click | Shown only on a job the hub says can start now; starts that job through the queue's own start with its pre-flight, button reads "Starting..." and is disabled while it goes, then the row leaves Next. | mac.jobs.next-start |
| mac.jobs.next-start-refused | Jobs | Refusal lines under a row `jobs-stuck-<entryId>` | look | When Start is refused, the hub's own sentence and each stop with its fix appear under the row, and Start is replaced by the fix buttons. | mac.jobs.next-start |
| mac.jobs.next-anyway | Jobs | Send anyway (sends) `jobs-anyway-<entryId>` | click | Appears only after a refusal that allows it; starts the job despite the shown stop. | mac.jobs.next-start |
| mac.jobs.next-trays | Jobs | Choose trays `jobs-trays-<entryId>` | click | When the refusal says trays must be confirmed, opens the Manage queues screen (where Start opens the tray picker). | mac.jobs.next-start |
| mac.jobs.next-fix-prepare | Jobs | Fix button on a stuck job, "Prepare again..." `jobs-fix-<entryId>` | click | Opens the model page on the model the job was made from (or Make's search by its name if the model is unknown); never skips past the job. | mac.jobs.next-fix |
| mac.jobs.next-fix-retry | Jobs | Fix button "Try again" on a stuck job (sends) `jobs-fix-<entryId>` | click | Runs the queue's Start for that job on its printer again so the hub's checks re-run; stays available after a second refusal. | mac.jobs.next-fix |
| mac.jobs.next-remove | Jobs | Remove on a stuck job `jobs-remove-<entryId>` | click | Takes the job out of the hub's queue (no printer touched); the row disappears and the list is what the hub answers. | mac.jobs.next-fix |
| mac.jobs.next-remove-error | Jobs | One-line status under the header (hub refusal for Remove or reorder) | look | If the hub refuses a change, its sentence shows and the list stays as it was. | mac.jobs.next-fix |
| mac.jobs.next-reorder | Jobs | Next row (draggable, not when stuck or not removable) | drag | Dropping a job on another job of the SAME printer and queue moves it to that place and shows a drop line while over; dropping on another printer's job does nothing. | mac.jobs.board |
| mac.jobs.history-select | Jobs | Last three finished prints in History `jobs-history-<key>` | click | Selects it; the right half shows the print's page. | mac.jobs.history |
| mac.jobs.history-empty | Jobs | "No prints yet." / "Reading what the hub recorded..." lines | look | Shown when the hub has recorded no prints, or while it is being read. | mac.jobs.history |
| mac.jobs.show-all | Jobs | Show all N prints `jobs-show-all` | click | Opens the full history screen (every print newest first, list beside detail) with the "‹ Jobs" back button. | mac.jobs.history |
| mac.jobs.detail-choose | Jobs | "Choose a print to see what happened." | look | Shown on the right when nothing is selected and nothing has history. | mac.jobs.history |
| mac.jobs.history.select | Jobs (full history) | Print row in the list `Prints` (role=listbox) | click | Selects the print; detail beside it opens; the newest is open on first sight. | mac.jobs.history |
| mac.jobs.history.empty | Jobs (full history) | "No finished jobs yet." | look | Says the hub records every print and finished ones will appear. | mac.jobs.history |
| mac.jobs.history.error | Jobs (full history) | Red notice above the list | look | A failed read keeps the last list on screen and says "The list below is the last one your hub sent." It re-reads every 30 s. | mac.jobs.history |
| mac.jobs.detail.loading-error | Jobs (detail) | "Reading what the hub recorded..." / red notice | look | Shows a spinner while reading; on failure shows the hub's sentence in place of the page. | mac.jobs.detail |
| mac.jobs.detail.page | Jobs (detail) | Print page: picture, title, printer, when, outcome pill, sections (facts, filaments, pauses, errors) | look | Shows everything the hub recorded about the print, in the hub's order, with every pause and error listed; a print running now refreshes every 30 s. | mac.jobs.detail |
| mac.jobs.detail.picture-open | Jobs (detail) | Print picture and rewind picture | click | Opens the picture full size. | mac.jobs.detail-pictures |
| mac.jobs.detail.print-again | Jobs (detail) | Print again `job-print-again` / `job-print-again-file` | click | On the printer it was printed on: its start sheet when free and it still has the file, its queue when busy, else the model page on that printer; never asks which printer; nothing starts until Start. | mac.jobs.detail-actions |
| mac.jobs.detail.print-elsewhere | Jobs (detail) | Print on a different printer `job-print-elsewhere`, rows `job-elsewhere-<id>`, Optimise `job-elsewhere-optimise-<id>`, why `job-elsewhere-why-<id>`, Try again `job-elsewhere-retry` | click | Lists the other printers with their reported colours and why one can't; Optimise opens the model page on that printer; sends nothing. | mac.jobs.print-elsewhere |
| mac.jobs.detail.open-model | Jobs (detail) | Open the model `job-open-model` | click | Opens the model page for the model the print was made from. | mac.jobs.detail-actions |
| mac.jobs.detail.addto | Jobs (detail) | Print again / Add to list (`job-addto`) when no model page route exists | click | Offers the hub's queues and lists; choosing one adds the model and shows the hub's sentence; nothing starts. | mac.jobs.detail-actions |
| mac.jobs.detail.layers | Jobs (detail) | Layers button (PrintLayersButton) | click | Opens the layer preview of this print's file. | mac.jobs.detail-actions |
| mac.jobs.detail.live | Jobs (detail) | Live control panel on a running print (pause, resume, speed, etc.) (sends) | click | Appears only when the printer itself is printing or paused; each control behaves as on the printer page. A stale "Printing now" row offers no control. | mac.jobs.detail-actions |
| mac.jobs.detail.rewind-slider | Jobs (detail) | Slider "Rewind through the build" | drag | Moving the handle shows the picture at that moment with its time and layer; small picture first, sharp one when it stops. Arrow keys step one picture. | mac.jobs.detail-pictures |
| mac.jobs.detail.rewind-problem | Jobs (detail) | "First problem" `First problem` | click | Jumps the slider to the first flagged picture (red tick). | mac.jobs.detail-pictures |
| mac.jobs.detail.rewind-retry | Jobs (detail) | Try again on "pictures couldn't be loaded" and on a retryable picture problem | click | Re-reads the print's pictures; an older print simply says it has none. | mac.jobs.detail-pictures |
| mac.jobs.detail.ask-why | Jobs (detail) | Ask why card, see mac.ask.why.* | type | The card sits under the section the hub names. | mac.jobs.detail |
| mac.jobs.detail.usable-step | Jobs (detail) | "How many came out usable" stepper - and + `usable-attempted` `usable-usable` | click | Each press moves the number by one within the hub's limits (disabled at the limit); the other number is adjusted by the hub's rule. | mac.jobs.detail |
| mac.jobs.detail.usable-save | Jobs (detail) | Save `usable-save` | click | Writes the count to the hub's ledger (no printer addressed), button reads "Saving...", then the page re-reads and Parts shows the saved count; a refusal shows red text. | mac.jobs.detail |
| mac.jobs.detail.sliced-search | Jobs (detail) | "Sliced with" card: all settings disclosure and search box `settings-card` | type | Opening the disclosure lists every setting; typing filters the list and hides the key lines. | mac.jobs.detail |
| mac.jobs.detail.sliced-retry | Jobs (detail) | Try again on "settings couldn't be loaded" | click | Re-reads the settings. | mac.jobs.detail |
| mac.jobs.detail.bed-open | Jobs (detail) | Bed card picture and Turn it over `bed-open` | click | Opens the bed mesh dialog for the bed the print used; closes back to the page. Without a captured bed it says why in words and draws nothing. | mac.jobs.detail-bed |
| mac.jobs.detail.no-record | Jobs (detail) | "The hub kept no detailed record of this print" line | look | Shown when the hub has no ledger record. | mac.jobs.detail |
| mac.printsheet.open | Print sheet | Print sheet dialog `print-sheet` (opened from the model page's print step) | look | Shows "Print <name>", copies, time and finish time, the two choices for the chosen printer, and the Start button. | mac.printsheet.choose |
| mac.printsheet.choice-now | Print sheet | Print now radio `print-now` | click | Selects Print now; disabled with the hub's reason when the printer cannot start now. Reveals the plate check. | mac.printsheet.choose |
| mac.printsheet.choice-queue | Print sheet | Add to the printer's queue radio `print-queue` | click | Selects queueing; hides the plate check; shows how many wait. | mac.printsheet.choose |
| mac.printsheet.camera | Print sheet | Live camera still `print-camera` | look | Refreshes a still every 3 s with a "Live" time tag; says "has no camera" when none, or the problem when the still fails. | mac.printsheet.choose |
| mac.printsheet.tick | Print sheet | "I can see the plate is clear" checkbox `print-tick` | click | Ticking enables Start printing; unticking greys it again. | mac.printsheet.choose |
| mac.printsheet.start | Print sheet | Start printing on <printer> (sends) `print-start` | click | Adds the sliced file to that printer's queue once, then starts it through the queue's start (50 degree bed floor, pre-flight, tray match); says "Sent to the ... Follow it in Jobs." | mac.printsheet.start |
| mac.printsheet.queue-add | Print sheet | Add to the printer's queue `print-start` | click | Adds the file to that printer's queue and starts nothing; says what was added. | mac.printsheet.start |
| mac.printsheet.refused | Print sheet | Red "Not started" notice `print-problem` with the hub's fixes | look | After a refusal, says the file is waiting in the queue (or that nothing printed), with the hub's words and fixes; a second try starts the entry already added, never a second copy. | mac.printsheet.start |
| mac.printsheet.open-jobs | Print sheet | Open Jobs (in the refusal notice) | click | Opens the Jobs tab to deal with the queued job. | mac.printsheet.start |
| mac.printsheet.other-printer | Print sheet | Print on a different printer instead `print-other` | click | Closes toward Settings to be sliced for the other printer and its colours. | mac.printsheet.choose |
| mac.printsheet.close | Print sheet | Close x `print-sheet-close`, click outside, Escape | click | Closes the sheet; disabled while sending; nothing is restored. | mac.printsheet.choose |
| mac.queue.open | Queue | Queue screen (Manage queues from Jobs) | look | Shows Ready to start cards, then one section per queue in priority order, each with its jobs numbered, time to finish and which printers it feeds; job count in the header. | mac.queue.screen |
| mac.queue.loading-error | Queue | "Asking your hub for the queue..." / "The queue isn't available" with Try again `queue-retry` | click | Try again re-reads the queue; with a list already shown, `queue-retry-stale` says the list is the last one the hub sent. | mac.queue.screen |
| mac.queue.old-hub | Queue | Notice `queue-old-hub` | look | An older hub gets its sentence and no queue-management buttons. | mac.queue.screen |
| mac.queue.empty | Queue | Empty card `queue-empty`; "Nothing in this queue yet" `queue-section-empty-<id>` | look | Says nothing is queued and how to add. | mac.queue.screen |
| mac.queue.add-open | Queue | Add a file `queue-add-file-open` | click | Opens or closes the Add to the queue panel (aria-expanded). | mac.queue.add |
| mac.queue.manage-toggle | Queue | Manage queues / Done managing `queue-manage-toggle` | click | Shows or hides the queue management panel; on an older hub it is absent. | mac.queue.screen |
| mac.queue.ready-start | Queue | Start on a Ready card (sends) `queue-start-<entryId>` | click | Reads whether trays need confirming ("Checking which trays are loaded..."); if not, starts the print; if so, opens the tray picker. A refusal shows the hub's stops and fixes on the card until the next press. | mac.queue.ready |
| mac.queue.ready-anyway | Queue | Send anyway (sends) `queue-send-anyway-<entryId>` | click | Replaces Start only after the stops were shown; starts despite them. | mac.queue.ready |
| mac.queue.ready-prepare-again | Queue | Prepare again on a Ready card `queue-prepare-again-<entryId>` | click | Shown when a sentence says to slice it again; opens the Prepare flow for that job. | mac.queue.ready |
| mac.queue.ready-progress | Queue | Send progress bar and text | look | While a file is being sent shows its text and percent, followed every second. | mac.queue.ready |
| mac.queue.tray-picker | Queue | Tray picker sheet (TrayPicker) opened by Start (sends) | click | Chooses which tray holds which colour; its Start sends with that mapping; a refusal stays inside it, in the hub's words; Close leaves nothing started. | mac.queue.ready |
| mac.queue.row-picture-open | Queue | Job picture / View button `queue-open-viewer-<id>` | click | Opens the model in 3D for a startable job. | mac.queue.row |
| mac.queue.row-prepare | Queue | Prepare / Open page `queue-prepare-<id>` | click | On a job that needs preparing, opens the Prepare flow in place (the prepared file takes the row's place); on a link job opens its page in the browser. | mac.queue.row |
| mac.queue.row-prepare-again | Queue | Prepare again on a row `queue-prepare-again-row-<id>` | click | Opens Prepare when the row's problem says to prepare again. | mac.queue.row |
| mac.queue.row-prepare-cancel | Queue | Prepare sheet `queue-prepare-sheet-<id>` back "‹ Queue" / Close | click | Leaves the Prepare flow and re-reads the queue; if the model left the Library, says so and Close leaves. | mac.queue.row |
| mac.queue.row-move | Queue | Up and down arrows `Move <name> up` `Move <name> down` | click | Moves the job one place within its queue; disabled at the ends. | mac.queue.row |
| mac.queue.row-drag | Queue | Job row (draggable when managed) | drag | Dropping on another job of the same queue puts it in that place; a different queue's job is ignored. | mac.queue.row |
| mac.queue.row-move-queue | Queue | Move to... select `queue-move-to-<id>` | click | Choosing a queue moves the job there. | mac.queue.row |
| mac.queue.row-rename | Queue | Rename `queue-rename-<id>` then Save `queue-rename-save-<id>` / Cancel; Enter | type | Opens a name box with the current name; Save or Enter renames the job (empty keeps the old), Cancel closes. | mac.queue.row |
| mac.queue.row-remove | Queue | Remove, then "Remove it" / Keep | click | Asks "Take <name> out of the queue?" with what is deleted (the hub's copy only); Remove it takes it out; Keep cancels. | mac.queue.row |
| mac.queue.manage-add | Queue | New queue name `manage-new-name`, printer checkboxes (All printers or each), Add queue `manage-new-add` | type | Creates a named queue linked to the chosen printers; disabled with no name. | mac.queue.screen |
| mac.queue.manage-order | Queue | Move queue up / down arrows | click | Changes the queue's priority; first and last are disabled. | mac.queue.screen |
| mac.queue.manage-edit | Queue | Rename or relink `manage-edit-<id>`, name `manage-name-<id>`, Save `manage-save-<id>` | click | Opens a name and printer checkboxes; Save applies; clicking Rename or relink again closes it. | mac.queue.screen |
| mac.queue.manage-delete | Queue | Delete `manage-delete-<id>`, jobs destination select `manage-move-jobs-<id>`, Delete <name> `manage-confirm-delete-<id>` | click | Asks where the queue's jobs go (no file deleted); the delete button waits for a queue to be chosen; an empty queue just confirms. | mac.queue.screen |
| mac.queue.added-note | Queue | Green "added" line `queue-added` | look | After adding a file, says what was added. | mac.queue.add |
| mac.queue.action-error | Queue | Red line after a refused change | look | The hub's own sentence, list unchanged. | mac.queue.add |
| mac.queue.add.home | Queue add | "Add to the queue" panel `queue-add-file`, Close `queue-add-close` | click | Shows Choose a file and the hub's ready-to-print files; Close closes the panel. | mac.queue.add |
| mac.queue.add.empty-error | Queue add | `queue-add-empty` / `queue-add-problem` | look | Says there are no ready files, or why they could not be read. | mac.queue.add |
| mac.queue.add.choose-file | Queue add | Choose a file `queue-choose-file` | click | Opens the Mac file browser for G-code, 3MF and STL; its "‹ Add a file" closes back to the panel. | mac.queue.add |
| mac.queue.add.candidate | Queue add | A ready-to-print file row `queue-candidate-<adaptJob>` | click | Opens the choice of which queue or printer to add it to. | mac.queue.add |
| mac.queue.add.candidate-target | Queue add | Target option `queue-target-<id>` | click | Selects it (tick) as the destination. | mac.queue.add |
| mac.queue.add.candidate-confirm | Queue add | Add to the queue `queue-candidate-confirm` / Back | click | Adds the job to the hub's queue (starts nothing); on a "prepare again" refusal shows Prepare again `queue-candidate-prepare-again`, which returns to the file browser. | mac.queue.add |
| mac.queue.add.gcode-printer | Queue add | Which printer was this made for `gcode-made-for-<printerId>` | click | Runs the hub's whole check against that printer; a clean file is added at once; otherwise the review is shown. | mac.queue.add |
| mac.queue.add.gcode-skip | Queue add | Add without checking `gcode-skip-check` | click | While checking, adds the file at once; a late check result is ignored. | mac.queue.add |
| mac.queue.add.gcode-review | Queue add | Choose another `gcode-choose-another` / Add anyway `gcode-add-anyway` | click | Choose another returns to the printer list; Add anyway adds the file despite the findings. | mac.queue.add |
| mac.queue.add.gcode-failed | Queue add | Failure `gcode-problem`, Prepare again `gcode-prepare-again`, `gcode-failed-action`, Back | click | Shows why; the action returns to choosing a printer; Back returns to the browser. | mac.queue.add |
| mac.queue.add.prepare-chosen | Queue add | A 3MF or STL chosen `queue-prepare-chosen` | click | Opens the Prepare flow for that file; "‹ Add a file" returns. | mac.queue.add |
| mac.lists.open | Lists | Lists section `lists` (on the Models screen) | look | Shows a tab per list with its count, and the open list's models and links in a grid. | mac.lists.manage |
| mac.lists.tab | Lists | List tab `list-tab-<id>` | click | Opens that list. | mac.lists.manage |
| mac.lists.create | Lists | New list name `lists-new-name`, Create list `lists-new` | type | Creates the list, opens it, clears the name; disabled when empty. | mac.lists.manage |
| mac.lists.rename | Lists | Rename `list-rename`, name `list-rename-input`, Save `list-rename-save`, Cancel; Enter | type | Renames the list on Save or Enter; Cancel keeps the old name. | mac.lists.manage |
| mac.lists.move | Lists | Move list earlier / later arrows | click | Moves the list in the order; first and last are disabled. | mac.lists.manage |
| mac.lists.delete | Lists | Delete list `list-delete` | click | Deletes the list (no model or file deleted) and opens the first one; absent on the default list. | mac.lists.manage |
| mac.lists.empty | Lists | `list-empty` | look | Says what to use to add something to the list. | mac.lists.manage |
| mac.lists.item-nudge | Lists | Item arrows `Move <title> earlier` / `later` | click | Moves the item one place; disabled at ends. | mac.lists.manage |
| mac.lists.item-drag | Lists | Item tile `list-item-<id>` | drag | Dropping on another item puts it in that place. | mac.lists.manage |
| mac.lists.item-remove | Lists | Remove `list-remove-<id>` | click | Takes the item off the list only. | mac.lists.manage |
| mac.lists.item-move-list | Lists | Move to list... select `list-move-<id>` | click | Moves the item to the chosen list. | mac.lists.manage |
| mac.lists.item-queue | Lists | Queue this `list-queue-<id>` and a queue choice | click | Puts the item in the chosen queue and starts nothing; shows the hub's sentence. | mac.lists.manage |
| mac.lists.item-open-link | Lists | Open <site> on a link item | click | Opens the page in the browser (external). | mac.links.system-browser |
| mac.lists.errors | Lists | `lists-error`, `lists-action-error`, notice line | look | A failed read or a refused change shows the hub's own sentence; an older hub is told to update. | mac.lists.manage |
| mac.kept.open | Kept print | Kept print page `kept-print-view`, name `kept-name`, "Original model not found yet" | look | Shows the print's picture, layers and the line that the original is not found. | mac.kept.screen |
| mac.kept.back | Kept print | Back `kept-back` | click | Returns to where it was opened from. | mac.kept.screen |
| mac.kept.picture | Kept print | Picture and See the layers `kept-see-layers` | click | Opens the layer preview of that G-code. | mac.kept.screen |
| mac.kept.print-from-files | Kept print | Print it from Files `kept-print` | click | Goes to Files where it is printed; nothing is sent from here. | mac.kept.screen |
| mac.kept.find | Kept print | Find the original `find-original` | click | Opens the finder panel (button disables while open) and searches the Mac, MakerWorld and Printables. | mac.kept.screen |
| mac.kept.find-close | Kept print | Close `find-original-close` | click | Closes the panel. | mac.kept.screen |
| mac.kept.find-retry | Kept print | Try again in the search error `find-original-error` | click | Searches again. | mac.kept.screen |
| mac.kept.pick | Kept print | This is it `original-pick` | click | Links that file as the model and opens it in Make at the scale it was printed; other buttons are disabled meanwhile; an unsure answer shows the hub's sentence. | mac.kept.screen |
| mac.kept.online-open | Kept print | Open in browser `online-open` | click | Opens the MakerWorld or Printables page; nothing is linked. | mac.links.system-browser |
| mac.kept.none | Kept print | `original-none-local`, `online-note` | look | Says nothing looked like it, or why online results are missing. | mac.kept.screen |
| mac.kept.settings | Kept print | "Settings it was sliced with (N)" disclosure `kept-settings` | click | Expands to show every setting name and value; a note says why none could be read. | mac.kept.screen |
| mac.files.open | Files | Files screen | look | Lists the PrinterPilot folder with a count sentence ("N in your PrinterPilot folder"), each file with picture, name and detail. | mac.files.browse |
| mac.files.loading-error | Files | "Reading your PrinterPilot folder..." / red notice | look | Shows the hub's sentence on failure. | mac.files.browse |
| mac.files.truncated | Files | "more files than one screen can list" notice | look | Says the newest are shown. | mac.files.browse |
| mac.files.empty | Files | Empty and no-match states | look | Empty folder shows its path; a search with no match names the search and says all N files are still there. | mac.files.browse |
| mac.files.search | Files | Search your PrinterPilot folder (only when more than 8 files or a query exists) | type | Filters the list as typed; the box stays while a search narrows the list. | mac.files.browse |
| mac.files.sort | Files | Sort files by select | click | Reorders by one of the phone's five sorts. | mac.files.browse |
| mac.files.row | Files | File row | click | Opens the Print this file sheet for that file; clears the last notice. | mac.files.browse |
| mac.files.notice | Files | Green `files-notice` | look | After a rename or Move to Trash, shows the hub's sentence above the list. | mac.files.browse |
| mac.files.sheet.close | Files | Close on the Print this file sheet | click | Closes the sheet. | mac.files.browse |
| mac.files.sheet.picture | Files | Sheet picture and `file-open-viewer` View | click | Opens the 3D model or layer preview of the file. | mac.files.browse |
| mac.files.sheet.ask | Files | Ask about this file | click | Starts a new Chat conversation about the file and switches to Chat. | mac.files.browse |
| mac.files.sheet.rename | Files | Rename `file-rename`, name `file-rename-input`, save `file-rename-save`, Cancel `file-rename-cancel`; Enter | type | Opens a name box with the current name; Save disables when the name is not allowed or too long; on save the sheet shows the new name and the list re-reads. | mac.files.browse |
| mac.files.sheet.trash | Files | Move to Trash `file-trash`, question `file-trash-question`, yes `file-trash-yes`, no `file-trash-no` | click | Asks first; yes moves the file to the Trash, closes the sheet, shows the hub's sentence; no cancels. | mac.files.browse |
| mac.files.sheet.prepare | Files | Prepare `file-prepare` | click | On a model file, opens the model page on it; slices nothing. | mac.files.sheet-make |
| mac.files.sheet.fits | Files | How many fit line (see mac.files.fits.*) | click | Shown under a 3MF or STL model. | mac.files.sheet-make |
| mac.files.sheet.slice | Files | Slice (Slice component inside the sheet) | click | Slices the model into G-code; touches no printer. | mac.files.sheet-make |
| mac.files.sheet.made-for | Files | Which printer was this file sliced for select | click | Sets the answer; one confident match from the file name is pre-selected with a note; no match leaves it open with a warning. | mac.files.sheet-make |
| mac.files.sheet.send | Files | Printer choice buttons in "Send it to" (sends) | click | Starts the print on that printer (the hub checks the file was made for it); disabled until a made-for printer is chosen and when the printer cannot start (reason shown); shows "is on its way" or the hub's refusal and fix. | mac.files.sheet-make |
| mac.files.sheet.addto | Files | Add to queue `file-addto` | click | Once a made-for printer is chosen, adds the file to a chosen queue; starts nothing. | mac.files.sheet-make |
| mac.files.sheet.none-free | Files | "None of your printers can take a print right now" notice | look | Shown when every printer is busy; refreshes every 5 s. | mac.files.sheet-make |
| mac.files.printer.search | Files on a printer | Search files `printer-files-search` (in the printer page, StartScreen) | type | Filters the printer's files by name; clear link `Clear the search` resets. | mac.files.printer |
| mac.files.printer.sort | Files on a printer | Sort files `printer-files-sort` | click | Newest first, Oldest first, Name, Largest first. | mac.files.printer |
| mac.files.detail.open | Files on a printer | A file name `printer-file-open-<path>` opens File details `file-detail` | click | Opens the sheet with picture, name, facts and print history. | mac.files.printer |
| mac.files.detail.close | Files on a printer | Done `file-detail-close` | click | Closes the sheet. | mac.files.printer |
| mac.files.detail.see-model | Files on a printer | See the model `file-see-model` | click | Shown only when a model can be found; opens it in 3D. | mac.files.printer |
| mac.files.detail.print | Files on a printer | Print `file-print` | click | Opens the start screen for the file; nothing is sent until its Start printing. | mac.files.printer |
| mac.files.detail.addto | Files on a printer | Add to a queue `file-detail-addto` | click | Adds the printer's file to a chosen queue. | mac.files.printer |
| mac.files.detail.delete | Files on a printer | Delete `file-delete` (sends) | click | Asks to confirm with the file name; yes deletes it from the printer, closes the sheet, the list re-reads; hidden for the file currently printing. | mac.files.printer |
| mac.files.detail.history-run | Files on a printer | Print history run header `file-run-<printId>` | click | Expands or collapses that run's detail (newest starts open). | mac.files.printer |
| mac.files.detail.history-retry | Files on a printer | Try again `file-history-retry` | click | Re-reads the print history; empty says none recorded. | mac.files.printer |
| mac.files.fits.line | Files | Fits headline `fits-line` | click | Opens or closes the How many fit panel; shows "Working out how many fit..." first and nothing on an older hub. | mac.files.printer |
| mac.files.fits.panel | Files | Per printer card `fits-printer-<id>` | look | Shows Fits N, the reason, a to-scale plate with numbered copies and keep-out areas, the time estimate and long-plate warning. | mac.files.printer |
| mac.files.fits.use | Files | Use N `fits-use-<id>` | click | Puts the suggested count in the box. | mac.files.printer |
| mac.files.fits.count | Files | How many box `fits-input-<id>` | type | Sets how many to prepare, between 1 and what fits. | mac.files.printer |
| mac.files.fits.prepare | Files | Prepare N for the printer `fits-prepare-<id>` | click | Writes a new file with N copies and opens it in Prepare; "Laying the copies out..." shows while busy; error shown red; absent where there is no route into Prepare. | mac.files.printer |
| mac.files.fits.close | Files | Close on the panel | click | Closes the panel. | mac.files.printer |
| mac.files.fits.sizes | Files | Size vs. how many fit `size-open` | click | Opens or closes the size table for the printers that can prepare. | mac.files.printer |
| mac.settings.open | Settings | Settings screen | look | Shows AI helpers, Pair a phone, Connection, assistant memory, Notifications, Camera check, Print recordings, Look, Legal and the version. | mac.settings.open |
| mac.settings.ai.model | Settings | Which model field on a helper `ai-row-<id>` | type | Edits the model name; Save disables when empty or unchanged on a set-up helper. | mac.settings.ai-model |
| mac.settings.ai.save | Settings | Save / Set up (helper) | click | Saves the helper (subscription only, no key field); shows "Working..." then the hub's verdict. | mac.settings.ai-model |
| mac.settings.ai.default | Settings | Use <helper> for PrinterPilot | click | Makes that helper the default for the app. | mac.settings.ai-model |
| mac.settings.ai.test | Settings | Test | click | Runs the hub's test of the helper and shows the verdict line. | mac.settings.ai-model |
| mac.settings.ai.remove | Settings | Remove <helper>, then confirm / No | click | Asks "Remove <helper>?"; yes removes it; no keeps it. Shown for a helper billed to a key, read-only. | mac.settings.ai-model |
| mac.settings.ai.claude-use | Settings | Use this one (Claude sign-in) `claude-sign-in` | click | Switches to that existing Claude sign-in. | mac.settings.ai-model |
| mac.settings.ai.claude-signin | Settings | Sign in | click | Starts a sign-in, opens Claude in the browser, and shows step one and two with a code box. | mac.links.system-browser |
| mac.settings.ai.claude-open | Settings | Open Claude (step one) | click | Opens the sign-in page again. | mac.links.system-browser |
| mac.settings.ai.claude-finish | Settings | Code box, Finish, Cancel | type | Finish disabled until a code is typed; sends it and clears the box; Cancel hides the steps. | mac.settings.ai-model |
| mac.settings.pair.show | Settings | Show code `pair-code-show` | click | Shows the pairing code, how to use it and the safety fingerprint; the hub's problem shows red. | mac.settings.pair |
| mac.settings.connection.test | Settings | Test connection (`settings-connection`) | click | Tests the hub and shows the result line. | mac.settings.pair |
| mac.settings.connection.forget | Settings | Forget this hub, then confirm / No | click | Asks first with the hub's wording; yes forgets and returns to pairing; no keeps it. | mac.settings.pair |
| mac.settings.memory.delete | Settings | Delete on a remembered note `memory-delete-<id>` | click | Removes the note only after the hub confirms; the list shows the hub's answer. | mac.settings.pair |
| mac.settings.memory.forget-all | Settings | Forget everything `memory-forget-all`, confirm `memory-confirm-yes`, cancel `memory-confirm-cancel` | click | Asks "Forget everything?"; yes clears all notes; cancel keeps them. | mac.settings.pair |
| mac.settings.notify.toggle | Settings | One checkbox per alert event | click | Turns that alert on or off for this computer and shows the hub's saved value; a refusal shows red. | mac.settings.open |
| mac.settings.camera-check | Settings | Camera check switch per printer `Camera check for <name>` | click | Shows at once, saves to the hub; a refusal puts it back; a second tap during save is ignored; the old-hub line shows `camera-check-old-hub`. | mac.settings.open |
| mac.settings.recordings | Settings | Print recordings line `settings-recording-space` | look | Shows how much room recordings take, only when the hub says. | mac.settings.open |
| mac.settings.look-theme | Settings | Light or dark select | click | System, Light or Dark applies at once and is remembered. | mac.settings.open |
| mac.settings.look-size | Settings | Text size select | click | Scales the whole window at once and is remembered. | mac.settings.open |
| mac.settings.legal | Settings | Legal and contact links (one per page) | click | Opens the page in the browser. Shown only when the build sets them. | mac.links.system-browser |
| mac.ask.why.ask | Ask | Question box `ask-why-field`, example chips, Ask `ask-why-submit` | type | An example only fills the box; Ask sends the question to the hub about this print and shows the answer; disabled when empty or working. | mac.ask.why |
| mac.ask.why.answer | Ask | Answer `ask-why-answer` and "What this is based on" | click | Shows the answer, the facts it used (disclosure) and the footer; a failure shows `ask-why-failed`. | mac.ask.why |
| mac.ask.describe.example | Ask | Example chips under Describe it | click | Fills the box and sends nothing. | mac.ask.why |
| mac.ask.describe.make | Ask | Make it `describe-submit` | click | Asks the hub to design, build and check the design; says what it made, what it chose, checks passed or failed, and that it is saved on the hub; disabled when empty or working. | mac.ask.why |
| mac.ask.describe.several | Ask | Several to choose from `describe-several` | click | Opens the next screen with the typed request; sends nothing. | mac.ask.why |
| mac.ask.describe.refused | Ask | "I did not make anything" `describe-refused` | look | Says why and what it can and cannot do. | mac.ask.why |
| mac.ask.describe.undo | Ask | Undo `ask-undo` | click | Discards the design from the hub and shows "Discarded"; failure shows a red line. | mac.ask.why |
| mac.ask.search.find | Ask | Describe box `search-field`, Find `search-go` | type | Starts the AI search; shows the shortlist; disabled when empty. | mac.ask.search |
| mac.ask.search.cancel | Ask | Cancel (while searching) | click | Abandons the search; a late answer is ignored. | mac.ask.search |
| mac.ask.search.describe-again | Ask | Describe it again | click | Puts the description back in the box. | mac.ask.search |
| mac.ask.search.open | Ask | Open on a result `search-result` | click | Opens the page in the browser; failure shows a line. | mac.links.system-browser |
| mac.ask.search.more | Ask | More like this `search-more` | click | Shows ones close to the chosen result; others disabled meanwhile. | mac.ask.search |
| mac.ask.search.addto | Ask | Add to queue / Add to list `search-addto` | click | Saves the page as a queue row (needs preparing) or a list item. | mac.ask.search |
| mac.ask.search.back | Ask | Back to the first list / Search again | click | Returns to the first list or resets to an empty box. | mac.ask.search |
| mac.ask.search.failed | Ask | `search-failed`, `search-nothing`, keyword notice | look | Shows the reason; the box returns so he can try again. | mac.ask.search |
| mac.ask.about | Ask | Ask about this printer / file (AskAbout) from any screen | click | Starts a new Chat conversation with that subject on the chip and opens Chat. | mac.ask.why |
| mac.chat.open | Chat | Chat tab `chat` | look | Shows the open conversation with YOU and CLAUDE blocks, the status line and the composer; the unsent draft from last launch returns. | mac.chat.open |
| mac.chat.unavailable | Chat | `chat-unavailable` | look | Says why chat cannot be used. | mac.chat.open |
| mac.chat.refresh | Chat | Window focus and background poll | look | New replies appear without a click (every 3 s while working, 6 s otherwise). | mac.chat.open |
| mac.chat.tab-open | Chat | Conversation tab | click | Opens that conversation. | mac.chat.tabs |
| mac.chat.tab-rename | Chat | Tab (double-click) and pencil `chat-rename-open` | double-click | Opens a name box; Enter or leaving saves, Escape keeps the old name. | mac.chat.tabs |
| mac.chat.tab-new | Chat | + `chat-new` | click | Opens a blank new conversation. | mac.chat.tabs |
| mac.chat.tab-close | Chat | x on a tab `chat-close-<threadId>` and confirmation `chat-delete-confirm` | click | Asks first; Delete removes the conversation; Cancel keeps it. | mac.chat.tabs |
| mac.chat.send | Chat | Message box and Send | key | Enter sends, Shift+Enter makes a new line; the message leaves the box and shows with "The assistant is working on it..."; on a failure it comes back "Your message is still here". | mac.chat.send |
| mac.chat.followup | Chat | Message box while the assistant works | key | A second message is fed into the running turn without taking over the waiting state. | mac.chat.send |
| mac.chat.stop | Chat | Stop `chat-stop` | click | Stops the assistant's current turn (not a printer). | mac.chat.send |
| mac.chat.attach-file | Chat | Attach file (paperclip, `chat-file-input`) | click | Opens the Mac file picker; chosen files show as chips (up to 10); too big or too many shows a refusal. | mac.files.finder-dialog |
| mac.chat.attach-photo | Chat | Add a photo | click | Opens the Mac picker for photos and videos; same chips. | mac.files.finder-dialog |
| mac.chat.attach-remove | Chat | Remove on a chip `chat-picked` | click | Removes that file before sending. | mac.chat.attach |
| mac.chat.subject-remove | Chat | Remove on the subject chip `chat-subject` | click | Clears the "about this printer/file" subject. | mac.chat.attach |
| mac.chat.proposal | Chat | Proposal card buttons (e.g. Do it, Open the start screen, Not now) (sends on a command proposal) `chat-proposal-<id>` | click | The primary button acts: a start opens the start screen for that proposal (nothing sent until Start printing), a command is sent guarded and bound to the state the assistant saw; Not now declines; buttons disabled while the answer is in flight; the result sentence shows below. | mac.chat.proposal |
| mac.chat.devd-option | Chat | Option buttons on a devd question `devd-buttons` | click | Sends that option as a normal message; buttons go off after a tap and for a question no longer live; return after a failed send. | mac.chat.proposal |
| mac.chat.retry | Chat | Retry `chat-owlka-retry` | click | Sends the retry text as a message. | mac.chat.proposal |
| mac.chat.picture | Chat | Picture the assistant sent `chat-picture` | click | Opens it full size; failure says "Picture unavailable." | mac.chat.proposal |
| mac.chat.work | Chat | "Worked for..." disclosure `chat-work` | click | Expands the assistant's steps. | mac.chat.proposal |
| mac.chat.jobs-waiting | Chat | Waiting jobs link `chat-jobs-waiting` | click | Scrolls to the card waiting on him. | mac.chat.owlka-job |
| mac.chat.job-collapsed | Chat | Settled Owlka job card (one line) `chat-job-collapsed-<id>` and the collapse arrow `chat-job-collapse` | click | Expands the full card with five stages; the arrow folds it back. | mac.chat.owlka-job |
| mac.chat.job-open | Chat | Open in Owlka `chat-job-open` | click | Opens the reference app; a failure shows a line. | mac.chat.open-owlka |
| mac.chat.job-resend | Chat | Send again `chat-job-resend` | click | Asks the hub to resend the SAME request (never a second one); only when stalled or failed; says the result. | mac.chat.owlka-job |
| mac.chat.start-screen | Chat | Start screen opened from a proposal | click | Closing it re-reads the chat; its own Start printing is the one send. | mac.chat.open |
| mac.models.open-screen | Models | Models screen (Library list, count text) | look | Opening the screen reads the Library list once (no timer) and shows the count text and one row per model with its format and detail line. | mac.models.library |
| mac.models.library-error-retry | Models | "Try again" under "Your Library isn't available" (no id; alert `model-library-error`) | click | Re-reads the Library list; the error clears and the rows appear if the hub answers. | mac.models.library |
| mac.models.library-empty | Models | Empty-library message `model-library-empty` | look | With no models, STEP files or designs the empty title and message show and no list is drawn. | mac.models.library |
| mac.models.choose-model | Models | A model row `model-<id>` | click | Opens the model: spinner "Opening <name>…", then parts, sizes, colours and watertight state appear; the other rows are disabled while it reads; a model with a problem is disabled and shows its problem line. | mac.models.library |
| mac.models.choose-model-error | Models | Inspect error `model-inspect-error` | look | If the hub cannot read the model its own sentence shows and clicking the row again retries. | mac.models.library |
| mac.models.add-to | Models | Per-row "Add to queue" / "Add to list" `model-addto-<id>-queue`, `-list` | click | Opens a menu of queues or lists; picking one adds the model and says so (or shows the problem). | mac.models.library |
| mac.models.add-to-new-list | Models | New-list name field + button `model-addto-<id>-new-name`, `-new` | type + click | Creates a list with that name and adds the model to it. | mac.models.library |
| mac.models.lists-strip | Models | Lists strip at top of screen (`Lists`, see lists slug) | look | Shows the user's lists above the Library. | mac.models.library |
| mac.models.step-make-printable | Models | STEP file row button `step-make-<id>` (label from hub words) | click | Spinner `step-working-<id>` and "working" caption; saves a NEW Library model beside the STEP file, chooses it and shows the "made" card; the STEP file is untouched. | mac.models.library |
| mac.models.step-make-error | Models | STEP error `step-error` | look | The hub's refusal shows whole and the button comes back so he can retry. | mac.models.library |
| mac.models.open-design | Models | "Your designs" row `model-design-<id>` | click | Opens that design in the step workbench (Make). | mac.models.library |
| mac.models.nothing-chosen | Models | Detail pane "Choose a model to see what is inside it." | look | Shows that hint until a model is chosen; when arriving from "CAD options", `model-opened-from-viewer` says which row is marked and that he must choose it. | mac.models.library |
| mac.models.opened-from-print-heading | Models | Heading `model-heading` with `printed-at` | look | When opened from a running print's render, shows the model name and "Printed at N%" and reads the model without a second click. | mac.models.library |
| mac.models.open-3d | Models | "View in 3D" `model-open-viewer` | click | Opens the 3D viewer sheet over the screen on this model. | mac.models.library |
| mac.models.measure-toggle | Models | Measure button `model-measure-open` | click | Opens the Measure panel for the chosen model; clicking again, or choosing another model, closes it. | mac.models.library |
| mac.models.fuse-check | Models | "Check for loose pieces" / "Check again" `fuse-check-button` | click | Checks (read-only) and shows `fuse-found` headline, details and offer, or `fuse-inspect-error`. | mac.models.library |
| mac.models.fuse-apply | Models | "Fuse them" `fuse-apply-button` | click | Makes a new fused file (original unchanged); `fuse-done` shows result, verified state and where the file is; button disappears. | mac.models.library |
| mac.models.fuse-error | Models | Fuse error `fuse-apply-error` | look | Shows the hub's sentence; the user can press Fuse them again. | mac.models.library |
| mac.models.edit-add-change | Models | "Add a change" (no id) | click | Appends another change block (Stretch a part), up to the hub's max; disabled at the max or while busy. | mac.models.edit |
| mac.models.edit-remove-change | Models | "Remove" per change, aria-label `Remove change N` | click | Removes that change block from the form. | mac.models.edit |
| mac.models.edit-op | Models | "What to do" select `model-step-N-op` | select | Switches between Stretch a part and Cut a hole and swaps the fields shown. | mac.models.edit |
| mac.models.edit-fields | Models | Part / axis / Give / amount / colour-zone / shape / reach / direction / wall-colour fields `model-step-N-part`, `-axis`, `-amount`, `-across`, `-up`, `-size`, `-distance` (others no id) | select / type | Each holds the typed text; nothing is parsed in the page; a bad number is refused by the hub on Make. | mac.models.edit |
| mac.models.edit-name | Models | "Name for the new model" field, aria-label `Name for the new model` | type | Sets the new model's name (blank = hub picks one). | mac.models.edit |
| mac.models.edit-make | Models | "Make the change" `model-edit-button` | click | Shows "Working…", saves a NEW Library model, shows `model-edit-done` with per-change lines and warnings, shows the new model as chosen and refreshes the list; sends nothing to a printer. | mac.models.edit |
| mac.models.edit-error | Models | Edit error `model-edit-error` | look | The hub's refusal shows whole; the form keeps what was typed. | mac.models.edit |
| mac.models.cannot-edit | Models | Note `model-cannot-edit` | look | For a model that cannot be edited (e.g. STL) the reason is shown in place of the form. | mac.models.edit |
| mac.models.mesh-toggle | Models | "Cut into or add onto" / "Hide…" `mesh-toggle` | click | Shows or hides the cut/add form (loads its words on first open). | mac.models.edit |
| mac.models.mesh-fields | Models | Form fields `mesh-op`, `mesh-tool-kind`, `mesh-shape`, `mesh-width`, `mesh-depth`, `mesh-diameter`, `mesh-through`, `mesh-height`, `mesh-axis`, `mesh-tool-model`, `mesh-at-x/y/z`, `mesh-rest-on-top`, `mesh-base-scale`, `mesh-tool-scale` | select / type | Each change swaps the relevant fields (box vs round vs sphere, length vs through, shape vs another model); choosing another model shows its picture beside the choice. | mac.models.edit |
| mac.models.mesh-name | Models | Name field `mesh-name` | type | Names the new model. | mac.models.edit |
| mac.models.mesh-make | Models | "Make it" `mesh-make` | click | Shows "Working…" and `mesh-working`, saves a NEW model, shows `mesh-done` card with picture and measured lines; the new model becomes chosen. | mac.models.edit |
| mac.models.mesh-error | Models | Error `mesh-error` | look | Hub's refusal shows inside the form (or under the toggle when the form is closed). | mac.models.edit |
| mac.models.mesh-done-picture | Models | Picture in `mesh-done` card (large) | click | Opens the new model full size / in 3D (see picture slug). | mac.models.edit |
| mac.modelpage.open | Model page | Page `model-page` | look | Opens on step 1 Model for the file, picks up the kept page (step, printer, colours, copies, settings) and shows "Picked up where you left off at HH:MM" when later than step 1. | mac.modelpage.open |
| mac.modelpage.back | Model page | Breadcrumb "Make" `mp-back` | click | Returns to Make. | mac.modelpage.open |
| mac.modelpage.step-tabs | Model page | Step buttons `mp-step-model`, `mp-step-settings`, `mp-step-preview` | click | Moves to that step; Preview is disabled until a slice exists; finished steps show a check. | mac.modelpage.open |
| mac.modelpage.main-button | Model page | Top-right one button `mp-button` (labels "Next: printer and colours", "Slice for <printer>", "Slice again", "Slicing…", "Print") | click | Next goes to Settings; Slice runs the one slice (only when printer and colours are confirmed, once) and on finish moves to Preview; Print opens the print sheet; button is disabled when the caption says why. Sends nothing to a printer by itself. | mac.modelpage.open |
| mac.modelpage.caption | Model page | Caption `mp-caption` | look | Says in words what the button will do or why it is disabled. | mac.modelpage.open |
| mac.modelpage.cancel-slice | Model page | "Cancel" `mp-cancel` (only while slicing) | click | Stops the slice, clears the run and says "Slicing stopped. Nothing was sent to the printer." | mac.modelpage.slice |
| mac.modelpage.inspect-error | Model page | "Couldn't open this model" card with "Try again" and "Ask the chat" (no id) | click | Try again re-reads the file; Ask the chat opens the chat about this file (disabled with no chat). | mac.modelpage.slice |
| mac.modelpage.view-3d | Model page | "View in 3D" `mp-view-3d` and the render picture `mp-render` | click | Opens the 3D viewer on the model with the chosen printer's plate. | mac.modelpage.open |
| mac.modelpage.lay-flat | Model page | "Lay flat" tile `mp-lay-flat` | click | Opens/closes the Lay flat panel; disabled (tooltip says why) unless the file is in the Library. | mac.modelpage.open |
| mac.modelpage.size | Model page | "Size" tile `mp-size` | click | Opens/closes the size table panel; disabled until fits are known and a printer exists. | mac.modelpage.open |
| mac.modelpage.copies-tile | Model page | "Copies" tile `mp-copies` | click | Adds one copy; the "N on the plate" text updates. | mac.modelpage.copies |
| mac.modelpage.fill-plate | Model page | "Fill plate" tile `mp-fill` | click | Toggles fill-the-plate; text reads "Fill the plate" and stepper disables. | mac.modelpage.copies |
| mac.modelpage.change-it | Model page | "Change it" `mp-change-it` | click | Goes to the Library Models screen to stretch or cut; disabled with no handler. | mac.modelpage.copies |
| mac.modelpage.copies-stepper | Model page | "−" `One fewer` and "+" `One more` (aria-labels) | click | Changes copies by one (min 1); both disabled while fill-the-plate is on; text shows room for N when known. | mac.modelpage.copies |
| mac.modelpage.model-facts | Model page | Size of one / Colours / Fits / "Worth knowing" (designer) | look | Show the model's size, colour swatches (or "One colour"), fit sentence and designer. | mac.modelpage.open |
| mac.modelpage.printer-change | Model page | "Change" / "Choose" `mp-printer-change` | click | Opens/closes the printer list (open automatically while none is chosen). | mac.modelpage.copies |
| mac.modelpage.printer-pick | Model page | Printer row `mp-printer-<id>` | click | Chooses that printer, closes the list, clears any earlier confirmation, and shows if the model cannot print on it. | mac.modelpage.copies |
| mac.modelpage.printer-none | Model page | "No printers yet." | look | Shown when the hub lists no printers. | mac.modelpage.copies |
| mac.modelpage.colours-read | Model page | Colours card `mp-colours`, `mp-reported` | look | Re-reads what the printer reports loaded every few seconds ("read from the X just now / N s ago") and shows a colour row per model colour; matching follows the printer's report. | mac.modelpage.colours |
| mac.modelpage.colours-error | Model page | "reading…" / problem text in colours header | look | If the printer cannot be read, the problem sentence shows instead of the age. | mac.modelpage.colours |
| mac.modelpage.head-pick | Model page | "<colour> prints from" select `mp-head-<n>` (multi-head printers) | select | Assigns that colour to that head and clears the confirmation. | mac.modelpage.colours |
| mac.modelpage.one-colour | Model page | "Print it in one colour" checkbox `mp-one-colour` | click | Toggles one-colour printing for models that offer it. | mac.modelpage.colours |
| mac.modelpage.confirm | Model page | "Confirm printer and colours" `mp-confirm` | click | Records the confirmation with the time ("You confirmed printer and colours at HH:MM"); disabled with the blocking reason shown until every colour has a head. | mac.modelpage.colours |
| mac.modelpage.unconfirm | Model page | "Change" `mp-unconfirm` | click | Removes the confirmation, which re-disables Slice. | mac.modelpage.colours |
| mac.modelpage.settings-search | Model page | "Search every setting" `mp-settings-search` and clear "×" (aria-label `Clear the search`) | type / click | Filters all settings across all levels by text; × clears it. | mac.modelpage.settings |
| mac.modelpage.settings-level | Model page | Simple / Advanced / Expert `mp-level-simple`, `-advanced`, `-expert` | click | Switches how many settings are listed and clears the search. | mac.modelpage.settings |
| mac.modelpage.settings-highlight | Model page | Highlight row `mp-setting-<key>` | click | Puts that setting into the search and opens it for editing; a setting the slicer refused is shown red "the slicer refused this". | mac.modelpage.settings |
| mac.modelpage.settings-row | Model page | Setting row (open/toggle, change value, reset; shared `SlicerSettings.Row`, no id) | click / type | Opens the row, edits value (refusal shown under the row), reset returns it; nothing is sent until Slice. | mac.modelpage.settings |
| mac.modelpage.preset-open | Model page | "Preset" `mp-preset-process` and "Filament" `mp-preset-filament` rows | click | Opens a searchable list of that printer's profiles (inert when none listed). | mac.modelpage.settings |
| mac.modelpage.preset-search | Model page | Profile search `mp-preset-process-search`, `mp-preset-filament-search` | type | Filters the profile names (first 40); "No profile matches." when none. | mac.modelpage.settings |
| mac.modelpage.preset-choose | Model page | Profile option `mp-preset-option-<name>` | click | Chooses it (hub's own pick is marked "the hub's pick"), closes the list; sends nothing until Slice. | mac.modelpage.settings |
| mac.modelpage.every-setting | Model page | "Every setting, and saved presets" `mp-every-setting` | click | Swaps the pane for the full settings editor (`mp-all-settings`) with its own close. | mac.modelpage.settings |
| mac.modelpage.ask-for-change | Model page | "Ask" `mp-ask` | click | Opens the chat about this file; disabled with no chat. | mac.modelpage.settings |
| mac.modelpage.slice-failed | Model page | Failure card `mp-slice-failed` | look | Says "Slicing failed. Nothing was sent to the printer." with the slicer's sentence. | mac.modelpage.slice |
| mac.modelpage.open-setting | Model page | "Open that setting" `mp-open-setting` | click | Fills the settings search with the setting the slicer refused and highlights it. | mac.modelpage.settings |
| mac.modelpage.ask-chat | Model page | "Ask the chat" `mp-ask-chat` | click | Opens the chat about this file; disabled with no chat. | mac.modelpage.settings |
| mac.modelpage.preview | Model page | Preview picture `mp-preview`, `mp-figures`, `mp-checks`, "The plate as sliced" | look | Shows the sliced plate picture, time/weight figures and good/warn checks; a slice kept from earlier shows "Slice again to see its numbers". | mac.modelpage.open |
| mac.modelpage.see-layers | Model page | "See the layers" `mp-layers` | click | Opens the viewer on the sliced layers. | mac.modelpage.open |
| mac.modelpage.print-sheet | Model page | Print sheet (opened by Print; `PrintSheet`, see print-sheet slug) | click | Opens with this slice's printer and colours; "different printer" returns to Settings with the printer list open; sent shows the words as a note. | mac.modelpage.slice |
| mac.modelpage.slice-again-first | Model page | Dialog "Slice again first" + "Back to Settings" (no id) | click | Shown when Print is pressed but the slice's numbers are not on this computer; the button clears the slice and returns to Settings; clicking the backdrop closes it. | mac.modelpage.slice |
| mac.modelpage.slice-changed-note | Model page | Note "Something changed while it was slicing…" | look | If anything changed during a slice the finished slice is dropped and he must slice again. | mac.modelpage.slice |
| mac.modelpage.offline-keep | Model page | Kept-page save (no control) | look | Changes are saved to the hub after a short pause; reopening the page restores them. | mac.modelpage.copies |
| mac.viewer.open | 3D viewer | Sheet `3D view` (dialog) | look | Opens with heading, Model/Layers tabs when both exist, tools bar and canvas; shows "Opening…" first. | mac.viewer.open |
| mac.viewer.close | 3D viewer | "Close" `viewer-close` | click | Closes the viewer. | mac.viewer.open |
| mac.viewer.escape | 3D viewer | Escape | key | Closes the viewer. | mac.viewer.open |
| mac.viewer.tabs | 3D viewer | "Layers" `viewer-tab-layers`, "Model" `viewer-tab-model` | click | Switches between the layers and the model view. | mac.viewer.open |
| mac.viewer.nothing | 3D viewer | Note `viewer-nothing` | look | When there is nothing to draw, the reason shows instead of a canvas. | mac.viewer.open |
| mac.viewer.open-error | 3D viewer | Error alert under heading (no id) | look | Shows the hub's sentence; Close is the only way out. | mac.viewer.open |
| mac.viewer.orbit | 3D viewer | 3D canvas `viewer-canvas` | drag | Turns the model (left drag), pans (right drag), zooms (wheel). | mac.viewer.open |
| mac.viewer.reset-view | 3D viewer | "Reset view" `viewer-reset` | click | Returns the camera to its starting view. | mac.viewer.open |
| mac.viewer.no-webgl | 3D viewer | `viewer-no-webgl` message | look | If 3D cannot start, a sentence says so in place of the canvas. | mac.viewer.open |
| mac.viewer.model-error | 3D viewer | `viewer-model-error`, `viewer-model-problem` | look | Hub's sentence shown whole when a model cannot be read or has a problem. | mac.viewer.open |
| mac.viewer.plate-printer | 3D viewer | "Plate" select `viewer-printer` | select | Draws that printer's bed, fit sentence `viewer-fit` and colour plan; remembers the choice; disabled while switching. | mac.viewer.open |
| mac.viewer.parts-legend | 3D viewer | Parts list `viewer-parts` | look | One coloured dot and label per model part, in the colours currently drawn. | mac.viewer.open |
| mac.viewer.colours-open | 3D viewer | "Colours" `viewer-colours` | click | Opens/closes Customize colours. | mac.viewer.colours |
| mac.viewer.colour-row | 3D viewer | Colour row `viewer-colour-row-<i>` | click | Selects which part is being recoloured. | mac.viewer.colours |
| mac.viewer.colour-swatch | 3D viewer | Swatch buttons in `viewer-colour-loaded`, `viewer-colour-library`, `viewer-colour-palette` (aria-label "<name> <hex>", no per-swatch id) | click | Redraws the selected part in that colour live. | mac.viewer.colours |
| mac.viewer.colour-reset | 3D viewer | "Reset" `viewer-colour-reset` | click | Puts the parts back to their default colours (the file's own; a part with no colour takes the only loaded filament); disabled when nothing changed. | mac.viewer.colours |
| mac.viewer.colour-confirm | 3D viewer | "Confirm" `viewer-colour-confirm` | click | Keeps and remembers the colours for this file on this printer; closes the panel. | mac.viewer.colours |
| mac.viewer.colour-close | 3D viewer | "Close" `viewer-colour-close` | click | Throws away unconfirmed edits and closes the panel. | mac.viewer.colours |
| mac.viewer.tools-slicer | 3D viewer | Slicer button `viewer-tools-slicer` (label from hub) | click | Opens/closes the Slice panel for this file (or a note why it cannot be sliced). | mac.viewer.colours |
| mac.viewer.tools-cad | 3D viewer | CAD button `viewer-tools-cad` | click | Opens/closes the two CAD choices. | mac.viewer.colours |
| mac.viewer.cad-look | 3D viewer | `viewer-cad-look` | click | Closes the viewer and opens the Library model in Models; disabled when the model is not in the Library. | mac.viewer.colours |
| mac.viewer.cad-new | 3D viewer | `viewer-cad-new` | click | Closes the viewer and goes to Make. | mac.viewer.colours |
| mac.viewer.layers-load | 3D viewer | Layers pane busy text / `viewer-reading-bar`, `viewer-reading-reason` | look | Shows "reading the slice" with progress and reason; layers appear as they arrive. | mac.viewer.layers |
| mac.viewer.layers-error | 3D viewer | `viewer-layers-error` | look | Hub's sentence shown whole; no retry button (close and reopen). | mac.viewer.layers |
| mac.viewer.layer-rail | 3D viewer | Rail sliders `viewer-layer-slider` (top layer) and `viewer-layer-low` (lowest layer), `viewer-rail-top` | drag / key | Moves the highest / lowest layer shown; the layer sentence, band and time update. | mac.viewer.layers |
| mac.viewer.layer-step | 3D viewer | "−" `One layer down`, "+" `One layer up` | click | Moves the top layer by one; disabled at the ends. | mac.viewer.layers |
| mac.viewer.layer-only | 3D viewer | "This layer only" checkbox `viewer-layer-only` | click | Shows just the chosen layer. | mac.viewer.layers |
| mac.viewer.layer-jump | 3D viewer | "Go to layer" field + "Go" (no id; aria-label `Go to layer`) | type + click / key (Enter) | Jumps to that layer number. | mac.viewer.layers |
| mac.viewer.scheme | 3D viewer | "Colour by" `viewer-scheme-picker` (buttons for up to 3 schemes, else a select) | click / select | Recolours the layers by line type, speed, etc. and clears any isolate. | mac.viewer.layers |
| mac.viewer.travel | 3D viewer | "Show travel moves" checkbox (no id) | click | Reloads the layers with travel and wipe moves drawn. | mac.viewer.layers |
| mac.viewer.legend-isolate | 3D viewer | Legend row `viewer-legend-<key>` | click | Shows that kind alone; clicking again shows everything. | mac.viewer.layers |
| mac.viewer.live-follow | 3D viewer | "Follow the print" `layers-follow`, `layers-live`, `layers-live-sentence` | click / look | While following a printer, the shown layer tracks the printer's layer every 3 s; moving the rail stops following; the button follows again. Read-only. | mac.viewer.layers |
| mac.viewer.copies-bar | 3D viewer | Copies bar `viewer-copies-bar` | look | Shows only for a model on the Model tab; asks to choose a printer first if none. | mac.viewer.copies |
| mac.viewer.copies-step | 3D viewer | "−" `One copy fewer`, "+" `One copy more`, `viewer-copies-count` | click | Changes the copy count (1 to 400); after a short pause the hub lays them out and the plate redraws. | mac.viewer.copies |
| mac.viewer.copies-fill | 3D viewer | "Fill the plate" `viewer-fill` | click | Asks the hub for as many as fit and shows that count. | mac.viewer.copies |
| mac.viewer.copies-size | 3D viewer | "Smaller" / "Bigger" (aria-labels), `viewer-size`, "Original size" `viewer-size-reset` | click | Changes size in 10% steps (25% to 400%) and redraws; Original size returns to 100%. | mac.viewer.copies |
| mac.viewer.copies-offer | 3D viewer | "Use N" `viewer-copies-offer`; `viewer-copies-problem`, `viewer-copies-note` | click | When more than fit, the hub's words show and Use N asks for the number that fits. | mac.viewer.copies |
| mac.viewer.sizetable-gone | 3D viewer | `viewer-copies-bar` when hub is old | look | Bar hides itself when the hub reports copies unavailable. | mac.viewer.measure |
| mac.viewer.view-button | 3D viewer | "View in 3D" / "See the layers" (`ViewButton`, `open-viewer` by default) | click | Opens the viewer for a model or a sliced file. | mac.viewer.open |
| mac.viewer.lay-flat-open | Lay flat | Lay flat panel `lay-flat` | look | Shows the model in 3D with "Click the face that should sit on the bed." | mac.viewer.lay-flat |
| mac.viewer.lay-flat-pick | Lay flat | The 3D canvas | click | A click (not a drag) on the model marks that face and the note changes to what Lay this face flat will do. | mac.viewer.lay-flat |
| mac.viewer.lay-flat-go | Lay flat | "Lay this face flat" `lay-flat-go` | click | Turns the model so that face sits on the bed and saves a NEW Library model, then opens the model page on it; disabled until a face is picked. | mac.viewer.lay-flat |
| mac.viewer.lay-flat-close | Lay flat | "Close" `lay-flat-close` | click | Closes the panel; disabled while saving. | mac.viewer.lay-flat |
| mac.viewer.lay-flat-error | Lay flat | Alert text (no id) | look | Load or save error shows; he can pick a face and try again. | mac.viewer.lay-flat |
| mac.viewer.measure-pick | Measure | Measure panel `measure-panel`, canvas | click | First click marks point A, second marks B and asks the hub for the distance; a third click starts again. | mac.viewer.measure |
| mac.viewer.measure-snap | Measure | Snap checkbox `measure-snap` | click | Re-measures the two points with or without snapping to corners; disabled while asking. | mac.viewer.measure |
| mac.viewer.measure-result | Measure | `measure-note`, `measure-asking`, `measure-result`, `measure-distance`, `measure-axes`, `measure-snapped` | look | Shows the start/first-point hint, a spinner, then the distance, per-axis split and snapped note. | mac.viewer.measure |
| mac.viewer.measure-error | Measure | `measure-error`, `measure-load-error`, `measure-problem` | look | Hub's sentence shows; clicking points again retries. | mac.viewer.measure |
| mac.viewer.sizetable-open | Size table | Panel `size-panel` (opened from Size tile) | look | Counts how many fit at each size step on the chosen printer, filling rows as answers arrive, then fills in time and weight from the slicer. | mac.viewer.measure |
| mac.viewer.sizetable-close | Size table | "Close" (no id) | click | Closes the panel. | mac.viewer.measure |
| mac.viewer.sizetable-printer | Size table | "Printer" select `size-printer` | select | Restarts the counts and estimates for that printer. | mac.viewer.measure |
| mac.viewer.sizetable-sweet | Size table | Sweet-spot chips `size-sweet-<pct>` | click | Selects that row. | mac.viewer.measure |
| mac.viewer.sizetable-row | Size table | Row `size-row-<pct>` | click | Selects the row (only rows where at least one fits). | mac.viewer.measure |
| mac.viewer.sizetable-prepare | Size table | "Prepare N at X%" `size-prepare` | click | Lays out those copies at that size as a new file ("Laying the copies out...") and opens the model page on it; button disabled while working. | mac.viewer.measure |
| mac.viewer.sizetable-states | Size table | `size-counting`, `size-insight`, `size-estimate-working`, `size-estimate-unavailable`, `size-basis`, `size-accuracy`, `size-prepare-error`, `size-problem` | look | Show progress, the insight line, why time/weight is missing, and the hub's refusal; no retry other than changing printer. | mac.viewer.measure |
| mac.picture.show | Picture | Picture `file-picture` | look | Shows the model/print/queued/printer-file picture; while pending it retries every 5 s (up to 60 times); a good picture is kept if a later fetch fails. | mac.picture.show |
| mac.picture.loading | Picture | `file-picture-loading` | look | Grey loading tile while the hub makes the picture. | mac.picture.show |
| mac.picture.missing | Picture | `file-picture-missing` | look | Shows a cube and the kind; the large form shows the reason ("This file has no picture inside it yet. Slicing it adds one."). | mac.picture.show |
| mac.picture.open | Picture | Picture wrapper `opens-full-size` (aria-label "Open this model" or "Open this picture full size") | click | Opens the 3D viewer for the model when it can be resolved (print, file or queue item), else the full-size picture lightbox. | mac.picture.lightbox |
| mac.picture.open-key | Picture | `opens-full-size` | key (Enter / Space) | Does the same as clicking. | mac.picture.lightbox |
| mac.picture.opens-viewer | Picture | Picture with `onOpen` (e.g. model page `mp-render`, Meshy done) | click | Opens the supplied viewer instead of the lightbox. | mac.picture.lightbox |
| mac.picture.lightbox-close | Picture | "Close" `lightbox-close`, backdrop `lightbox`, Escape | click / key | Closes the lightbox; the click does not reach the row under it. | mac.picture.lightbox |
| mac.picture.lightbox-zoom | Picture | Lightbox image | scroll / double-click / pinch | Wheel zooms, double-click toggles zoom, two-finger pinch zooms. | mac.picture.lightbox |
| mac.picture.lightbox-pan | Picture | Lightbox image when zoomed | drag | Pans the zoomed picture. | mac.picture.lightbox |
| mac.shapes.open | Shapes | Door `shapes-door`, `shapes-loading` | look | Loads the shape library (from a kept copy first, refreshing in the background) and draws tiles as pictures arrive (`shape-pictures-pending`). | mac.shapes.browse |
| mac.shapes.back | Shapes | `shapes-back` ("‹ <title>" in the editor, else the back word) | click | In the editor returns to the picker; in the picker returns to Make. | mac.shapes.browse |
| mac.shapes.failed-retry | Shapes | "Try again" in `shapes-failed` (no id) | click | Reloads the shapes. | mac.shapes.browse |
| mac.shapes.out-of-date | Shapes | `shapes-out-of-date` | look | Tells him the hub is too old; no button. | mac.shapes.browse |
| mac.shapes.search | Shapes | Search field `shape-search`, clear `shape-search-clear` | type / click | Filters the tiles live; the clear button empties it. | mac.shapes.browse |
| mac.shapes.category | Shapes | Category chip `shape-category-<id | all>` | click | Filters to that category (pressed state shown); counts shown. | mac.shapes.browse |
| mac.shapes.no-match | Shapes | `shapes-no-match` with clear button (no id) | click | Clears the search to show all shapes again. | mac.shapes.browse |
| mac.shapes.choose-tile | Shapes | Tile `shape-tile-<id>` (aria-label "<name>. <blurb>") | click | Opens the shape editor for it. | mac.shapes.browse |
| mac.shapes.editor-open | Shapes | Editor `shape-editor` | look | Shows title, blurb, live 3D preview, name field, grouped parameter rows and the build bar. | mac.shapes.browse |
| mac.shapes.editor-trouble | Shapes | `shape-trouble` | look | Hub's sentence shown; only the top back button leaves. | mac.shapes.browse |
| mac.shapes.slider | Shapes | Slider `slider-<name>` | drag / key | Changes the value live and re-draws the preview after a short pause. | mac.shapes.browse |
| mac.shapes.number-type | Shapes | Value chip `value-<name>` then field `field-<name>` | click, type, Enter or blur | Turns the value into a text field; Enter or leaving commits the typed number (hub may refuse with `note-<name>`). | mac.shapes.browse |
| mac.shapes.reset-row | Shapes | "↺" `reset-<name>` (aria-label from hub) | click | Resets that parameter to its default; only shown when changed. | mac.shapes.browse |
| mac.shapes.toggle | Shapes | Checkbox `toggle-<name>` | click | Flips the option and re-draws. | mac.shapes.browse |
| mac.shapes.choice | Shapes | Segmented `choice-<name>-<value>` or select `select-<name>` | click / select | Picks that option and re-draws. | mac.shapes.browse |
| mac.shapes.edit-drawing | Shapes | "Edit drawing" `edit-drawing` (label from hub), `drawing-summary` | click | Opens the sketch pad for that outline. | mac.shapes.browse |
| mac.shapes.name | Shapes | Name field `design-name` | type | Names the design that will be built. | mac.shapes.browse |
| mac.shapes.reset-all | Shapes | Reset button `shape-reset-all` | click | Puts every parameter back to default; disabled when all are default. | mac.shapes.browse |
| mac.shapes.add-another | Shapes | `shape-add-another` | click | Opens the step workbench seeded with this shape and values so another shape can be added. | mac.shapes.build |
| mac.shapes.build | Shapes | "Build it" `build-it` (label from hub) | click | Builds the model, saves a design to the Library and shows the built card; disabled with `build-blocked-reason` shown when the hub refuses the values. | mac.shapes.build |
| mac.shapes.build-error | Shapes | `build-problem` | look | Hub's sentence shows and he can press Build again. | mac.shapes.build |
| mac.shapes.not-saved | Shapes | `shape-not-saved` | look | States the design is not saved until built. | mac.shapes.build |
| mac.shapes.built | Shapes | Built card `shape-built`, `design-summary`, `check-<name>`, `saved-where` | look | Shows name, size, volume, pass/fail/unknown checks and where it was saved. | mac.shapes.build |
| mac.shapes.built-open-steps | Shapes | `built-open-steps` | click | Opens the design in the step workbench. | mac.shapes.build |
| mac.shapes.built-models | Shapes | `built-look-in-models` | click | Goes to Models to look inside it. | mac.shapes.build |
| mac.shapes.built-another | Shapes | `built-another` | click | Returns to the shape picker. | mac.shapes.build |
| mac.shapes.built-done | Shapes | `built-done` | click | Leaves Shapes back to Make. | mac.shapes.build |
| mac.shapes.preview-views | Shapes | "▣" `shape-views` then `shape-view-<id>` (`shape-views-menu`) | click | Opens a menu of camera views; picking one moves the camera and ticks it. | mac.shapes.build |
| mac.shapes.preview-reset | Shapes | "↺" `shape-view-reset` | click | Returns to the starting isometric view. | mac.shapes.build |
| mac.shapes.preview-sizebox | Shapes | "⌗" `shape-size-box` | click | Shows/hides the bounding size box in the preview. | mac.shapes.build |
| mac.shapes.preview-wire | Shapes | "▦" `shape-wireframe` | click | Shows/hides the wireframe. | mac.shapes.build |
| mac.shapes.preview-orbit | Shapes | Preview canvas `shape-preview` | drag / scroll | Orbits and zooms the model. | mac.shapes.build |
| mac.shapes.preview-states | Shapes | `shape-preview-working`, `shape-size`, `preview-refused`, `preview-failed` | look | Spinner while redrawing, size chips, red banner when the hub refuses the values, plain banner on failure; no retry button (change a value). | mac.shapes.build |
| mac.sketch.open | Sketch | Simple pad `sketch-pad` (dialog) | look | Opens over the editor with the outline as drawn, size text and point count. | mac.sketch.canvas |
| mac.sketch.mode | Sketch | `sketch-mode-draw`, `sketch-mode-numbers` | click | Switches between drawing on the canvas and typing point numbers. | mac.sketch.canvas |
| mac.sketch.canvas-add | Sketch | Canvas `sketch-canvas` | click | Adds a point on the line nearest the click (snapped when snap is on). | mac.sketch.canvas |
| mac.sketch.canvas-move | Sketch | Existing point | drag | Moves that point; a tap on it only selects it. | mac.sketch.canvas |
| mac.sketch.canvas-zoom | Sketch | Canvas | scroll | Zooms 0.4x to 6x. | mac.sketch.canvas |
| mac.sketch.numbers-edit | Sketch | Coordinate fields `sketch-across-<n>`, `sketch-back-<n>` | type, Enter or blur | Commits the typed millimetres for that point; bad numbers are refused with a message. | mac.sketch.canvas |
| mac.sketch.numbers-delete | Sketch | "✕" `sketch-delete-<n>` | click | Removes that point; disabled at the minimum. | mac.sketch.canvas |
| mac.sketch.numbers-add | Sketch | `sketch-add-next` (label from hub) | click | Adds a point after the last; disabled at the maximum. | mac.sketch.canvas |
| mac.sketch.problem | Sketch | `sketch-problem`, bad line `sketch-bad-line`, `sketch-size`, `sketch-count` | look | Marks crossing segments red with the hub's sentence, otherwise shows size and point count. | mac.sketch.canvas |
| mac.sketch.undo | Sketch | Undo `sketch-tool-<label>` (label from hub, "↶") | click | Steps back one edit (up to 80); disabled when none. | mac.sketch.canvas |
| mac.sketch.redo | Sketch | Redo (same pattern, "↷") | click | Re-applies the undone edit. | mac.sketch.canvas |
| mac.sketch.delete-point | Sketch | Delete point ("−") | click | Removes the selected point; disabled with none selected. | mac.sketch.canvas |
| mac.sketch.snap | Sketch | Snap toggle ("▦/▢") | click | Turns grid snap on or off for new and moved points. | mac.sketch.canvas |
| mac.sketch.start-again | Sketch | Start again ("⟲") | click | Puts back the outline the pad opened with; undoable; disabled when unchanged. | mac.sketch.canvas |
| mac.sketch.clear-all | Sketch | Clear all ("✕") | click | Removes every point; undoable. | mac.sketch.canvas |
| mac.sketch.fit | Sketch | Fit ("⤢") | click | Resets zoom to 1x; disabled at 1x. | mac.sketch.canvas |
| mac.sketch.cancel | Sketch | `sketch-cancel` | click | Closes without changing the shape. | mac.sketch.canvas |
| mac.sketch.done | Sketch | `sketch-done` | click | Gives the points to the editor and closes; disabled until the outline is valid. | mac.sketch.canvas |
| mac.sketch.editor-open | Sketch | Constrained editor `sketch-editor` (extrude/revolve steps), `sketch-dof` badge | look | Opens the sketch for that step field with a fitted view; badge says whether fully fixed, under or over constrained. | mac.sketch.canvas |
| mac.sketch.editor-load-error | Sketch | "Close" in the loading error card (no id) | click | Closes the editor after a failed open. | mac.sketch.canvas |
| mac.sketch.tool | Sketch | Tool button `sketch-tool-<tool>` (title "<label> (<key>)") | click / key (tool letter) | Chooses that drawing tool (select, line, arc, circle and so on) and shows its hint `sketch-tool-hint`. | mac.sketch.canvas |
| mac.sketch.canvas-place | Sketch | Canvas `sketch-editor-canvas` with a drawing tool | click | Places a point / finishes a shape for that tool; hovering shows a probe `sketch-probe` with a ghost line and H/V hint. | mac.sketch.canvas |
| mac.sketch.canvas-select | Sketch | Canvas with Select tool | click / shift-click | Selects the entity under the pointer (shift adds). | mac.sketch.canvas |
| mac.sketch.canvas-drag | Sketch | Point or entity with Select tool | drag | Drags it; the hub re-solves after a short pause. | mac.sketch.canvas |
| mac.sketch.canvas-pan | Sketch | Canvas (empty space or middle button) | drag | Pans the view. | mac.sketch.canvas |
| mac.sketch.canvas-zoom2 | Sketch | Canvas | scroll | Zooms around the pointer (0.2x to 200x). | mac.sketch.canvas |
| mac.sketch.undo2 | Sketch | `sketch-undo` and Cmd/Ctrl+Z | click / key | Undoes the last sketch edit; Shift+Cmd/Ctrl+Z redoes. | mac.sketch.canvas |
| mac.sketch.redo2 | Sketch | `sketch-redo` | click | Redoes; disabled when none. | mac.sketch.canvas |
| mac.sketch.delete2 | Sketch | `sketch-delete` and Delete / Backspace | click / key | Deletes the selection; disabled when nothing deletable. | mac.sketch.canvas |
| mac.sketch.snap2 | Sketch | `sketch-snap` | click | Toggles grid snap ("Grid snap on/off"). | mac.sketch.canvas |
| mac.sketch.fit2 | Sketch | `sketch-fit` | click | Fits the drawing in view. | mac.sketch.canvas |
| mac.sketch.start-again2 | Sketch | `sketch-start-again` | click | Clears the sketch back to its start; disabled when it is. | mac.sketch.canvas |
| mac.sketch.escape | Sketch | Escape | key | Finishes the current tool action (not close). | mac.sketch.canvas |
| mac.sketch.rule-add | Sketch | Rule button `sketch-rule-<rule>` | click | Applies that rule (horizontal, equal and so on) to the selection and the badge updates. | mac.sketch.canvas |
| mac.sketch.rule-select | Sketch | Rule symbol `sketch-glyph-<rule>` | click / shift-click | Selects that rule (shift adds). | mac.sketch.canvas |
| mac.sketch.measure-select | Sketch | Measurement label `sketch-dim-label-<rule>` | click | Selects the measurement; clicking a selected one opens it for typing. | mac.sketch.canvas |
| mac.sketch.measure-edit | Sketch | Label double-click, or `sketch-measure-edit`; field `sketch-dim-input-<rule>` | double-click / type, Enter, Escape, blur | Types a new millimetre/degree value; Enter or blur commits; Escape cancels. | mac.sketch.canvas |
| mac.sketch.measure-link | Sketch | "Follows a variable" `sketch-measure-link` | select | Ties the measurement to a variable (or "No variable"). | mac.sketch.canvas |
| mac.sketch.editor-notes | Sketch | `sketch-dof-words`, `sketch-shape-note`, `sketch-note`, `sketch-open-note`, error alert | look | Plain-words status: what is still free, shape facts, open-profile warning and hub errors. | mac.sketch.canvas |
| mac.sketch.editor-cancel | Sketch | `sketch-editor-cancel` | click | Closes and throws the sketch away. | mac.sketch.canvas |
| mac.sketch.editor-done | Sketch | `sketch-editor-done` | click | Puts the sketch into the step and closes. | mac.sketch.canvas |
| mac.workbench.designs-list | Design steps | Designs list `cad-designs` | look | Lists saved designs with pictures and version counts; shows `cad-no-designs` when empty. | mac.workbench.designs |
| mac.workbench.designs-back | Design steps | `cad-back-make` | click | Back to Make. | mac.workbench.designs |
| mac.workbench.designs-new | Design steps | `cad-new` | click | Opens an empty workbench. | mac.workbench.designs |
| mac.workbench.design-open | Design steps | Row `cad-design-<id>` | click | Opens that design; disabled with its problem shown. | mac.workbench.designs |
| mac.workbench.designs-error | Design steps | "Try again" in `cad-list-failed` (no id); `cad-out-of-date` | click / look | Reloads the list; the out-of-date notice has no button. | mac.workbench.designs |
| mac.workbench.open | Design steps | Workbench `cad-workbench`, `cad-title`, `cad-loading` | look | Loads the design (or new/seeded) with live preview, steps and actions. | mac.workbench.save |
| mac.workbench.trouble | Design steps | `cad-trouble` + "Try again" + back (no ids) | click | Retries opening; back returns to the list. | mac.workbench.save |
| mac.workbench.leave | Design steps | `cad-leave` | click | Leaves; if there are unsaved changes shows `cad-leave-confirm`. | mac.workbench.save |
| mac.workbench.leave-confirm | Design steps | `cad-throw-away` and "Keep working" (no id) | click | Throw away leaves and loses the unsaved changes; Keep working dismisses. | mac.workbench.save |
| mac.workbench.name | Design steps | `cad-name` | type | Renames the design (kept in the working copy until Save). | mac.workbench.save |
| mac.workbench.step-expand | Design steps | Step row button (no id; inside `cad-step-<id>`, aria-expanded) | click | Opens/closes that step's form. | mac.workbench.steps |
| mac.workbench.step-up-down | Design steps | `cad-up-<id>`, `cad-down-<id>` (aria-labels) | click | Moves the step earlier/later; disabled at the ends or while locked. | mac.workbench.steps |
| mac.workbench.step-duplicate | Design steps | `cad-dup-<id>` | click | Duplicates the step; disabled at the step limit. | mac.workbench.steps |
| mac.workbench.step-delete | Design steps | `cad-del-<id>` | click | Deletes the step at once (no confirm); preview updates. | mac.workbench.steps |
| mac.workbench.step-done | Design steps | `cad-step-done` | click | Closes the step form. | mac.workbench.steps |
| mac.workbench.step-fields | Design steps | Step form rows `param-<name>`, `slider-`, `value-`, `field-`, `toggle-`, `choice-`, `select-`, `reset-` | drag / type / click | Same behaviour as the Shapes editor rows, sent as step edits and re-drawn in the preview. | mac.workbench.steps |
| mac.workbench.text-field | Design steps | Text row `field-<name>` | type | Sends each keystroke as the step's text. | mac.workbench.steps |
| mac.workbench.profile-kind | Design steps | `profile-kind-<name>` | select | Switches the profile type (drawn outline or numbers). | mac.workbench.steps |
| mac.workbench.profile-draw | Design steps | `profile-draw` | click | Opens the simple sketch pad for the profile. | mac.workbench.steps |
| mac.workbench.sketch-edit | Design steps | `sketch-edit-<name>` | click | Opens the constrained sketch editor; on Done keeps the sketch, on Cancel discards it. | mac.workbench.steps |
| mac.workbench.asset-pick | Design steps | Picture file chooser `asset-file` (button "choose/change picture") | click | Opens the Finder file dialog for PNG/JPEG/SVG, uploads it and redraws. | mac.files.finder-dialog |
| mac.workbench.asset-states | Design steps | `asset-needs-design`, `asset-problem` | look | Says the design must be saved first, or shows the upload refusal. | mac.workbench.steps |
| mac.workbench.change-shape | Design steps | `cad-change-shape`, picker `cad-change-shape-picker` | click | Opens the shape picker; choosing a tile swaps the step's shape; Close dismisses. | mac.workbench.steps |
| mac.workbench.shape-card | Design steps | `cad-shape-card`, `cad-group-<title>` | look | Shows the step's shape and its parameter groups. | mac.workbench.steps |
| mac.workbench.step-drawing | Design steps | "Edit drawing" `edit-drawing` inside a step's shape group | click | Opens the sketch pad on that outline. | mac.workbench.steps |
| mac.workbench.link-chip | Design steps | `link-chip-<key>` ("ƒx" or "= name") | click | Opens/closes the variable link editor. | mac.workbench.variables |
| mac.workbench.link-pick | Design steps | `link-pick-<key>`, `link-formula-<key>` | select / type + Enter | Ties that number to a variable or formula. | mac.workbench.variables |
| mac.workbench.link-unlink | Design steps | `link-unlink-<key>` | click | Removes the link. | mac.workbench.variables |
| mac.workbench.add-step | Design steps | `cad-add-step` | click | Opens/closes the list of step types; disabled at the limit with `cad-add-note`. | mac.workbench.steps |
| mac.workbench.add-op | Design steps | `cad-add-<op>` | click | Adds that step (or opens the shape picker `cad-add-shape` for shape steps, with Close). | mac.workbench.steps |
| mac.workbench.add-shape-pick | Design steps | Tile in `cad-add-shape` | click | Adds the step with the chosen shape. | mac.workbench.steps |
| mac.workbench.variables | Design steps | `cad-variables`, `cad-var-text-<name>`, `cad-var-value-<name>` | type, Enter or blur | Edits a variable's number/formula; the value and "used by" text update. | mac.workbench.variables |
| mac.workbench.var-remove | Design steps | `cad-var-remove-<name>` | click | Removes the variable at once (no confirm). | mac.workbench.variables |
| mac.workbench.var-add | Design steps | `cad-var-new-name`, `cad-var-new-text` (Enter), `cad-var-add-button` | type / click | Adds the variable; disabled until both are filled. | mac.workbench.variables |
| mac.workbench.edit-problem | Design steps | `cad-edit-problem`, `cad-problem`, `cad-note`, `cad-save-blocked` | look | The hub's sentence for a refused edit or why Save is blocked. | mac.workbench.save |
| mac.workbench.save | Design steps | `cad-save` (label from hub) | click | Saves a new version ("Saving…"), shows `cad-saved-card` with size, volume, summary and `cad-check-<name>`. | mac.workbench.save |
| mac.workbench.preview | Design steps | `ShapePreview` controls and `cad-no-picture` | look / click | Same view menu, reset, size box, wireframe and orbit as Shapes; empty text when there is nothing to draw. | mac.workbench.save |
| mac.workbench.logo-colours | Design steps | `cad-logo-colours`, printer select `cad-logo-printer`, rows `cad-logo-colour-<i>` | select / look | Shows each logo colour against the printer's reels and warns when far. | mac.workbench.save |
| mac.workbench.logo-use-now | Design steps | `cad-logo-use-now` | click | Applies the reels' colours now loaded to the design; disabled while locked. | mac.workbench.save |
| mac.workbench.print-time | Design steps | `cad-print-time` | click | Asks the slicer for the time; spinner then `cad-print-time-result` or `cad-print-time-problem`. | mac.workbench.save |
| mac.workbench.slice | Design steps | `cad-slice` | click | Hands the saved model to the slicer and opens the Slice panel inline; its "go to" links do nothing here. | mac.workbench.save |
| mac.workbench.save-file | Design steps | `cad-save-<format>` | click | Writes that format and shows `cad-file-saved` with where it went; disabled while busy. | mac.workbench.save |
| mac.workbench.action-problem | Design steps | `cad-action-problem`, `cad-uses-saved` | look | Shows the hub's refusal or that actions use the last saved version. | mac.workbench.save |
| mac.workbench.revert | Design steps | `cad-revert-<id>` | click | Goes back to that version, or asks first when it would lose changes. | mac.workbench.save |
| mac.workbench.revert-confirm | Design steps | `cad-revert-sure-<id>` and "Keep working" (no id) in `cad-revert-warning` | click | Sure goes back to that version; Keep working dismisses. | mac.workbench.save |
| mac.workbench.library-designs | Design steps | "Your designs" `models-designs`, `model-design-<id>` | click | Opens the design (also on Models; see mac.models.open-design). | mac.workbench.designs |
| mac.design.open | Design options | Screen `design-options` | look | Shows title, intro, request box with examples, and an AI note `options-ai-note` when AI is not ready. | mac.design.ask |
| mac.design.back | Design options | `options-back` | click | Back to Make; discards any offered options. | mac.design.ask |
| mac.design.request | Design options | `options-field` | type | Holds the request text. | mac.design.ask |
| mac.design.example | Design options | Example buttons (no id) | click | Fills the request box with that example. | mac.design.ask |
| mac.design.ask | Design options | `options-ask` | click | Asks for options ("working…" `options-working`); disabled while empty or working. | mac.design.ask |
| mac.design.refused | Design options | `options-refused`, `options-failed` | look | Shows why options were not made (refusal or failure); he can edit and ask again. | mac.design.ask |
| mac.design.answers | Design options | `options-answers` (after the first ask) | type | Holds his answers to the questions for the next ask. | mac.design.ask |
| mac.design.offered | Design options | `options-offered`, `options-message`, `options-question`, `option-<n>`, `option-size-<n>` | look | Lists each option with picture (loads one by one), title, size, approach and summary. | mac.design.ask |
| mac.design.option-picture | Design options | `option-picture-loading-<n>`, `option-picture-problem-<n>` | look | Placeholder then picture, or the reason it failed. | mac.design.ask |
| mac.design.choose | Design options | `option-choose-<n>` | click | Makes that option a design and opens it in the step workbench with `options-chosen-message`; all choose buttons disabled while one works. | mac.design.ask |
| mac.design.choose-error | Design options | `options-problem` | look | Shows the refusal; the options stay so he can choose again. | mac.design.ask |
| mac.design.none | Design options | `options-none` | click | Discards the options and returns to the empty ask state. | mac.design.ask |
| mac.meshy.open | Meshy | Screen `meshy-screen` | look | Loads the form; resumes a running job if one exists. | mac.design.ask |
| mac.meshy.back | Meshy | `meshy-back` | click | Back to Make. | mac.design.ask |
| mac.meshy.prompt | Meshy | `meshy-prompt`, `meshy-count` | type | Holds the description and shows "N of max characters"; over the limit turns red and blocks submit. | mac.design.ask |
| mac.meshy.example | Meshy | Example buttons (no id) | click | Fills the prompt. | mac.design.ask |
| mac.meshy.printer | Meshy | `meshy-printer` | select | Picks the printer the result is checked against. | mac.design.ask |
| mac.meshy.submit | Meshy | `meshy-submit` | click | Starts the job (`meshy-starting`); disabled when blank or over the limit. | mac.design.ask |
| mac.meshy.running | Meshy | `meshy-running`, `meshy-message`, `meshy-progress`, `meshy-elapsed`, `meshy-trouble` | look | Polls the hub; shows progress, running time and any trouble; keeps going if he leaves. | mac.design.ask |
| mac.meshy.lost | Meshy | `meshy-lost` | look | Shows why the job was lost; no button (leave with Back). | mac.design.ask |
| mac.meshy.failed | Meshy | `meshy-failed`, `meshy-fail-reason`, `meshy-said` | look | Shows why it failed and what to change. | mac.design.ask |
| mac.meshy.again | Meshy | `meshy-again` | click | Returns to the form keeping the prompt. | mac.design.ask |
| mac.meshy.done | Meshy | `meshy-done`, `meshy-verdict`, `meshy-summary`, `meshy-check-<name>`, `meshy-credits` | look | Shows the made model, the fit verdict with checks and credits used. | mac.design.ask |
| mac.meshy.view | Meshy | `meshy-view` and the picture | click | Opens the made model in the 3D viewer. | mac.design.ask |
| mac.meshy.open-library | Meshy | `meshy-open-library` | click | Opens the model in the Library Models screen. | mac.design.ask |
| mac.make.open-file | Make (find) | "Open a file" button `make-open-file` | click | Opens the Mac's file picker limited to .3mf .stl .step .stp .zip. | mac.files.finder-dialog |
| mac.make.file-chosen | Make (find) | Hidden file input `make-file-input` | type | Choosing a model file swaps the screen to the arrival card for that file under a "‹ Make" bar. | mac.make.open |
| mac.make.search | Make (find) | Search box `make-search` (aria "Search your models and the model sites") | type | After 350 ms shows matching own models plus tiles from every model site, remembers the words across app restarts, and shows skeleton tiles while loading. | mac.make.open |
| mac.make.search-clear | Make (find) | "×" button `Clear the search` (aria-label, only when text present) | click | Empties the search; own models revert to the first 12 and sites show "Type above to search the model sites." | mac.make.open |
| mac.make.chip | Make (find) | Filter chips `make-chip-all` / `-mine` / `-makerworld` / `-printables` / `-thingiverse` / `-myminifactory` / `-fits` (aria-pressed) | click | Marks the chip pressed and narrows the lists: Mine hides site results, a site chip hides own models, "Fits my printers" keeps only site results with a fit. | mac.make.open |
| mac.make.mine-tile | Make (find) | Own model tile `make-mine-{id}` | click | Opens the model page for that model. | mac.make.library |
| mac.make.mine-empty | Make (find) | "None of your models match." / "Nothing here yet." text (no id) | look | Shows the matching empty sentence instead of tiles when no own model matches or the library is empty. | mac.make.library |
| mac.make.mine-problem | Make (find) | Library read error line under "Your models" (no id) | look | Shows the hub's error sentence when the library cannot be read (no button; see Dead ends). | mac.make.library |
| mac.make.all-models | Make (find) | "All your models" link `make-all-models` | click | Opens the Library (Models) screen under a "‹ Make" back bar. | mac.make.library |
| mac.make.files | Make (find) | "Files on your Mac" link `make-files` | click | Opens the Files folder screen under a "‹ Make" back bar. | mac.make.library |
| mac.make.site-tile | Make (find) | Site result tile `make-site-{site}-{id}` showing title, rating, prints and a "Fits ..." line | click | Opens that model's page in the online-models screen. | mac.make.library |
| mac.make.site-problem | Make (find) | Status line "MakerWorld didn't answer." / "Printables needs you to sign in." (no id) | look | Shows which site failed while results from the other site still show; says "Nothing found on the sites." only when no site had an answer. | mac.make.library |
| mac.make.browse-sites | Make (find) | "Browse the sites" link `make-browse-sites` | click | Opens the Online models screen at the last-used site. | mac.make.library |
| mac.make.link-row | Make (find) | Row "That is a link to a web page" + "Add this link to your Library" `make-link-add` | click | When the search text is a web address, shows the row; clicking opens the link-import dialog for that address. | mac.make.library |
| mac.make.link-import | Make (find) | Link-import dialog (LinkImport component) opened from `make-link-add` | click | Adds the page to the Library, closes, clears the search, and shows the added line `make-link-said`. | mac.make.library |
| mac.make.from-file | Make (find) | "From a file" door `make-from-file` | click | Opens the same Mac file picker as "Open a file". | mac.files.finder-dialog |
| mac.make.door | Make (find) | Doors "Shapes", "Sketch", "Describe it" `make-door-shapes` / `-sketch` / `-describe`, and "Meshy" `make-door-meshy` when the hub holds a key | click | Each opens its screen (Sketch: only the shapes you draw); Back returns to Make. | mac.make.ai-doors |
| mac.make.ai-search | Make (find) | Search with AI `make-ai-search` | click | Opens AI search with the words typed in the search box in its field; sends nothing until Find. | mac.make.ai-doors |
| mac.make.back | Make (sub-views) | "‹ Make" back button `make-back` (Library, Files, arrival) | click | Returns to the find screen. | mac.make.open |
| mac.make.arrival-add | Make arrival card | Add button `make-arrival-add` (label from the Mac, "Adding..." while busy) | click | Reads the file, adds it to the hub Library, and opens the model page on it; a failure shows an alert line. | mac.make.library |
| mac.make.arrival-notnow | Make arrival card | Secondary `not now` button (label from the Mac) (selector: button text or aria shown) | click | Leaves the arrival card and returns to find without adding the file. | mac.make.library |
| mac.make.arrival-refused | Make arrival card | Red refusal line replacing the buttons (no id) | look | For a file the hub cannot take, shows the refusal sentence instead of Add and not-now (see Dead ends). | mac.make.library |
| mac.make.arrival-known | Make arrival card | "WHAT I KNOW" and "WHAT I DON'T" lists (no id) | look | Lists what is known and unknown about the file before it is added. | mac.make.library |
| mac.make.arrival-done | Make arrival card | `Done` button (after added, classic flow only) (selector: button text or aria shown) | click | Closes the arrival card back to Make. | mac.make.library |
| mac.make.prepare.back | Prepare flow | Back button (label `‹ Make` or per-caller label) (selector: button text or aria shown) | click | Closes the prepare session and returns to the previous Make screen. | mac.make.prepare |
| mac.make.prepare.picture | Prepare flow | Model picture (large, opens itself) and "View in 3D" button `make-prepare-view` | click | Opens the 3D viewer sheet on the model; the sheet's close returns to Prepare. | mac.make.prepare |
| mac.make.prepare.fits | Prepare flow | `Fits` line under the title (FitsLine) (selector: button text or aria shown) | click | Shows how many copies fit each printer and, where offered, opens a Prepare for that printer. | mac.make.prepare |
| mac.make.prepare.slice-yourself | Prepare flow | "Slice it yourself" toggle `make-slice-yourself` | click | Expands or collapses the full slicing setup (Slice screen) inside the card. | mac.make.prepare |
| mac.make.prepare.look-inside | Prepare flow | "Look inside" button `make-look-inside` | click | Takes him to the Models screen for CAD options on the model. | mac.make.prepare |
| mac.make.prepare.row-action | Prepare flow | Per-printer action buttons inside `make-row-{printerId}` (labels from the Mac, one set per printer) | click | Presses that action on the hub (prepares the file for that printer; sends nothing to the printer) and shows the working card, then the plan or a refusal. | mac.make.prepare |
| mac.make.prepare.leave | Prepare flow | `Leave it alone` button (selector: button text or aria shown) | click | Closes Prepare without preparing anything. | mac.make.prepare |
| mac.make.prepare.working | Prepare flow | Working card `make-working` (spinner, steps, elapsed) | look | Shows the job's steps ticking over until the plan, refusal or failure arrives (polled every second or so). | mac.make.prepare |
| mac.make.prepare.hand-select | Prepare flow (colour sorter) | Per-colour "Which tool for {colour}" dropdown `make-hand-{slot}` | click | Assigns that file colour to the chosen loaded tool and redraws the note. | mac.make.prepare |
| mac.make.prepare.hand-open | Prepare flow (colour sorter) | "Open with these colours" `make-hand-open` | click | Opens the file with the hand-sorted colour mapping. | mac.make.prepare |
| mac.make.prepare.hand-back | Prepare flow (colour sorter) | `Back` button (selector: button text or aria shown) | click | Leaves the sorter and returns to the previous colour question. | mac.make.prepare |
| mac.make.prepare.use-suggestion | Prepare flow (colour suggestion) | "Use my suggestion" `make-use-suggestion` | click | Accepts the suggested colour-to-tool mapping and continues. | mac.make.prepare |
| mac.make.prepare.sort | Prepare flow (colour question) | Sort-by-hand button `make-sort` (label from the Mac) | click | Opens the hand sorter with every file colour and a tool dropdown. | mac.make.prepare |
| mac.make.prepare.merge | Prepare flow (colour shortfall) | "Merge to the colours it has" `make-merge` | click | Folds the file's extra colours onto the printer's loaded colours and continues. | mac.make.prepare |
| mac.make.prepare.one-colour | Prepare flow (colour shortfall) | "Open it in one colour" `make-one-colour` | click | Opens the file as a single-colour print. | mac.make.prepare |
| mac.make.prepare.different-printer | Prepare flow (colour question) | `Choose a different printer` button (selector: button text or aria shown) | click | Goes back to the printer list for this model. | mac.make.prepare |
| mac.make.prepare.refusal-option | Prepare flow (refused) | Option buttons in `make-refusal` (labels from the Mac) | click | Applies that option on top of what was taken and shows the new result. | mac.make.prepare |
| mac.make.prepare.refusal-back | Prepare flow (refused / failed) | `Back to your printers` button (selector: button text or aria shown) | click | Returns to the per-printer offer list. | mac.make.prepare |
| mac.make.prepare.retry | Prepare flow (failed) | "Try again" button in `make-failed` | click | Repeats the last apply exactly (or the inspect) and shows the new result. | mac.make.prepare |
| mac.make.plan.view-model | Plan card | "View in 3D" `make-view-model` and the large render picture | click | Opens the viewer sheet on the prepared model. | mac.modelpage.open |
| mac.make.plan.view-layers | Plan card | "View layers" `make-view-layers` (only once sliced) | click | Opens the viewer sheet on the sliced file's layers. | mac.modelpage.open |
| mac.make.plan.copies-number | Plan card | `How many copies` number box (aria) (selector: button text or aria shown) | type | Clamps to 1..max and updates the label on the "Lay out N copies" button. | mac.modelpage.copies |
| mac.make.plan.copies-layout | Plan card | `Lay out N copies` button (selector: button text or aria shown) | click | Re-lays the plate with N copies; disabled when N equals the number already placed. | mac.modelpage.copies |
| mac.make.plan.fill | Plan card | "Fill the plate" `make-fill` | click | Lays out as many copies as fit the plate. | mac.modelpage.copies |
| mac.make.plan.copies-offer | Plan card | `Use {n}` button inside the red copies problem (selector: button text or aria shown) | click | Re-lays the plate at the offered copy count. | mac.modelpage.copies |
| mac.make.plan.use-copies | Plan card | Long-plate offer button `make-use-copies` | click | Re-prepares at the offered copy count (opens a new session, closes the old one). | mac.modelpage.copies |
| mac.make.plan.see-changes | Plan card | `See all changes` disclosure (selector: button text or aria shown) | click | Expands or collapses every changed setting with its reason. | mac.modelpage.slice |
| mac.make.plan.warnings | Plan card | "WORTH KNOWING" box `make-warnings` with colour dots | look | Lists warnings, with a dot per colour they mention. | mac.modelpage.slice |
| mac.make.plan.slice | Plan card | "Slice it" `make-slice` | click | Starts the slice on the hub (the only way a prepared file is sliced; sends nothing to a printer); disabled when the plan says it cannot slice or while busy; shows the working card, then metrics. | mac.modelpage.slice |
| mac.make.plan.slice-problem | Plan card | Red slice problem `make-slice-problem` | look | Shows why the slice failed; "Slice it" stays available to try again. | mac.modelpage.slice |
| mac.make.plan.queue-pick | Plan card | "Which queue" dropdown `make-queue-pick` (only when he has queues and the model is not replacing a row) | click | Chooses the queue the slice will be added to; default is "All printers". | mac.modelpage.copies |
| mac.make.plan.queue | Plan card | Queue button `make-queue` (label from the Mac) | click | Adds the sliced file to the chosen queue (sends nothing to a printer); disabled once done; failures show a red line. | mac.modelpage.slice |
| mac.make.plan.go-queue | Plan card | "Open the queue to print it" `make-go-queue` | click | Navigates to the Queue screen. | mac.modelpage.slice |
| mac.make.folder.sort | Make classic: folder list | `Sort files by` dropdown (selector: button text or aria shown) | click | Reloads the PrinterPilot folder files in that order. | mac.make.folder |
| mac.make.folder.view | Make classic: folder list | Per-file "View" button `make-view-{name}` | click | Opens the viewer sheet (3D for a model, layers for G-code). | mac.make.folder |
| mac.make.folder.prepare | Make classic: folder list | "Get it ready for a printer" `make-prepare-{name}` | click | Opens Prepare for that model. | mac.make.folder |
| mac.make.folder.print-from-files | Make classic: folder list | `Print it from Files` (already-sliced rows) (selector: button text or aria shown) | click | Navigates to the Files screen. | mac.make.folder |
| mac.make.classic.sites | Make classic: home | "Browse online models" `make-sites` | click | Opens the Online models screen. | mac.make.folder |
| mac.make.classic.door | Make classic: home | Door buttons `make-door-{id}` | click | Opens that door's list of options. | mac.make.folder |
| mac.make.classic.option | Make classic: door | Option buttons `make-option-{id}` | click | Opens that way in (Describe it, Search both, Meshy, CAD shapes, Designs, Logo, Import, Models). Import opens the Mac file picker. | mac.make.folder |
| mac.make.classic.soon | Make classic: door | "Coming next" cards `make-soon-{id}` | look | Say what is not available yet; are not buttons. | mac.make.folder |
| mac.make.classic.door-back | Make classic: door | `‹ {door title}` back (selector: button text or aria shown) | click | Returns to the two doors. | mac.make.folder |
| mac.make.classic.back | Make classic: sub-screens | `‹ Make` back (Describe, Search both, logo) (selector: button text or aria shown) | click | Returns to the classic home. | mac.make.folder |
| mac.make.logo.file | Logo from a picture | Picture file input `make-logo-file` (svg or png) | click | Opens the Mac file picker; choosing a file fills the name from the file name if empty. | mac.files.finder-dialog |
| mac.make.logo.name | Logo from a picture | Name text box `make-logo-name` | type | Sets the design's name. | mac.make.logo |
| mac.make.logo.width | Logo from a picture | Width slider `make-logo-width` (10 to 300 mm) | drag | Sets the logo width and updates the "N mm" label. | mac.make.logo |
| mac.make.logo.printer | Logo from a picture | "Choose heads for the reels on" dropdown `make-logo-printer` | click | Picks which printer's loaded reels the colours are matched to. | mac.make.logo |
| mac.make.logo.go | Logo from a picture | "Make the logo" `make-logo-go` | click | Creates the design (nothing sliced or printed) and opens it in the workbench; failures show `make-logo-problem`. | mac.make.logo |
| mac.make.printerfiles.search | Printer page: Files on this printer | "Search files" box `printer-files-search` | type | Filters the printer's files by name and hides the "All files" toggle while searching. | mac.make.printerfiles |
| mac.make.printerfiles.sort | Printer page: Files on this printer | "Sort files" dropdown `printer-files-sort` | click | Re-orders the printer's file list. | mac.make.printerfiles |
| mac.make.printerfiles.clear | Printer page: Files on this printer | "Clear the search" link in the no-match line `printer-files-nomatch` | click | Empties the search so every file shows again. | mac.make.printerfiles |
| mac.make.printerfiles.open | Printer page: Files on this printer | File name link `printer-file-open-{path}` | click | Opens that file's detail sheet. | mac.make.printerfiles |
| mac.make.printerfiles.layers | Printer page: Files on this printer | "Layers" button `printer-file-layers-{path}` | click | Opens the layer viewer for that file, live if it is the file now printing. | mac.make.printerfiles |
| mac.make.printerfiles.print | Printer page: Files on this printer | `Print…` button per row (selector: button text or aria shown) | click | Opens the Start a print screen for that file (nothing sent yet). | mac.make.printerfiles |
| mac.make.printerfiles.addto | Printer page: Files on this printer | Per-row "Add to queue" button `printer-file-addto-{path}-queue` | click | Opens the queue menu to queue the file where it already sits (see AddTo rows). | mac.make.printerfiles |
| mac.make.printerfiles.delete | Printer page: Files on this printer (sends) | Per-row `Delete` button (hidden for the file now printing) (selector: button text or aria shown) | click | Asks "Delete it / Keep it"; Delete it sends delete_file to the printer and a status line says it was deleted; Keep it sends nothing. | mac.make.printerfiles |
| mac.make.printerfiles.all | Printer page: Files on this printer | `All files (N)` / "Show fewer" link (selector: button text or aria shown) | click | Expands the list past the preview count or collapses it again. | mac.make.printerfiles |
| mac.make.printerfiles.reprint | Printer page: Recent prints | "Reprint" button `reprint-{jobId}` (label from the Mac) | click | Opens the Start a print screen for that job's file. | mac.make.printerfiles |
| mac.make.start.cancel | Start a print sheet | `Cancel` / "Done" button (selector: button text or aria shown) | click | Closes the sheet; after a successful start the label is Done. | mac.make.start |
| mac.make.start.retry | Start a print sheet | "Try again" `start-retry` in the red failure | click | Re-asks the hub about the file and shows the sheet or the error again. | mac.make.start |
| mac.make.start.pick-head | Start a print sheet | Per-colour "Prints from" dropdown (aria "{label}: prints from") in `start-row-{tool}` | click | Chooses which head prints that colour and shows the match, a suggestion note or an empty-head warning. | mac.make.start |
| mac.make.start.press | Start a print sheet (sends) | "Start printing" button `start-press` (label from the Mac, "Starting…" while busy) | click | Sends exactly one start request; disabled until every colour has a head; a second press sends nothing; shows `start-outcome` (good or bad). | mac.make.start |
| mac.make.start.card-notnow | Start a print sheet | "Not now" in the confirmation card `start-card` | click | Sends nothing and returns the sheet to where it was. | mac.make.start |
| mac.make.start.card-confirm | Start a print sheet (sends) | Confirm button in `start-card` (label from the hub) | click | Sends the identical start request again with the hub's token; the outcome line shows the result and Done appears when started. | mac.make.start |
| mac.make.profile.back | Find a filament profile | `‹ Slice` button (selector: button text or aria shown) | click | Returns to the slice setup. | mac.modelpage.settings |
| mac.make.profile.search | Find a filament profile | Search box `profile-finder-query` | type | Fills the query; the Search button enables only when it is not blank. | mac.modelpage.settings |
| mac.make.profile.search-go | Find a filament profile | "Search" `profile-finder-search` (also Enter in the box) | click | Searches the profiles Orca ships on this Mac and lists hits with fit, bed and nozzle facts; shows `profile-finder-found` count and an empty sentence when none. | mac.modelpage.settings |
| mac.make.profile.import | Find a filament profile | Per-hit "Import" button `profile-import-{profile}` ("Import again" afterwards) | click | Imports that profile for this printer and shows a green card listing copied, changed and kept settings and where it was saved; a failure shows a red line on that hit; other Import buttons are disabled meanwhile. | mac.modelpage.settings |
| mac.sites.back | Online models | Back button `sites-back` ("‹ Make" or "‹ Back") | click | Pops one level (designer or model to browse) or, at the top, leaves to Make. | mac.sites.open |
| mac.sites.switch | Online models | Site buttons MakerWorld / Printables / Thingiverse / MyMiniFactory (aria-pressed) (selector: button text or aria shown) | click | Switches site, remembers it, and resets to that site's browse view. | mac.sites.open |
| mac.sites.home-problem | Online models | "Open on {site}" link in `sites-home-problem` | click | Opens the site in his browser when the hub's site list could not be read. | mac.sites.external |
| mac.sites.not-native | Online models | "Open on {site}" `sites-open-site` on a site that cannot be browsed here | click | Opens the site in his browser; the card says why it cannot be browsed here. | mac.sites.external |
| mac.sites.search | Online models (browse) | Search box (aria `Search {site}`) (selector: button text or aria shown) | type | Typing alone does nothing; pressing Enter runs the search and replaces the grid. | mac.sites.open |
| mac.sites.sort | Online models (browse) | `Sort` dropdown (selector: button text or aria shown) | click | Re-fetches the feed in that order. | mac.sites.open |
| mac.sites.filters-open | Online models (browse) | "Filters (N)" `sites-filters-open` | click | Opens the Filters drawer; disabled until the site's browse data has loaded live. | mac.sites.filters |
| mac.sites.refresh | Online models (browse) | `Refresh` button (aria "Refresh") (selector: button text or aria shown) | click | Reloads the site list, browse data and feed. | mac.sites.open |
| mac.sites.interest-chip | Online models (browse) | Interest chips row `sites-chip-row` (aria-pressed) | click | Switches the feed to that interest and scrolls the chip into view. | mac.sites.filters |
| mac.sites.quick-chip | Online models (browse) | "On my printers", "Has a ready-made print file", "My filament" chips `sites-filter-row` | click | Toggles that filter and re-fetches the feed. | mac.sites.filters |
| mac.sites.mine-chip | Online models (browse) | "Mine: {kind}" chips `sites-mine-{id}` (only on sites with account lists) | click | Switches to that signed-in list (likes, downloads, collections and so on); clicking again returns to browse. | mac.sites.filters |
| mac.sites.drawer-chip | Filters drawer | Chip buttons for each filter (printers, toggle, single, filament; aria-pressed) (selector: button text or aria shown) | click | Toggles that option in the draft (single and filament are choose-one and deselect on a second click). | mac.sites.filters |
| mac.sites.drawer-range | Filters drawer | Min and max range sliders (aria `{title} minimum` / "maximum") (selector: button text or aria shown) | drag | Moves the lower or upper bound, never crossing; the label shows "Any to any" at the ends. | mac.sites.filters |
| mac.sites.drawer-reset | Filters drawer | `Reset` button (selector: button text or aria shown) | click | Clears every draft filter. | mac.sites.filters |
| mac.sites.drawer-confirm | Filters drawer | `Confirm` button (selector: button text or aria shown) | click | Applies the draft filters, closes the drawer and re-fetches. | mac.sites.filters |
| mac.sites.drawer-close | Filters drawer | `Close` link (aria "Close filters") (selector: button text or aria shown) | click | Closes the drawer and throws the draft away. | mac.sites.filters |
| mac.sites.card | Online models (grid) | Model card `sites-card` (image, title, designer, likes, "Fits your printers" pill `card-fits`) | click | Opens that model's page. | mac.sites.filters |
| mac.sites.card-menu | Online models (grid) | Model card `sites-card` | right-click | Opens the card drawer `sites-card-menu` with Add to list, Add to queue, Add to Library, Cancel. | mac.sites.filters |
| mac.sites.card-menu-dest | Card drawer | "Add to list" `sites-card-menu-list`, "Add to queue" `-queue`, "Add to Library" `-library` | click | Opens the model, adds it to the Library (asking first when it is non-commercial) then, for list and queue, opens the AddTo picker. | mac.sites.filters |
| mac.sites.card-menu-cancel | Card drawer | `Cancel` link; click on the dim backdrop (selector: button text or aria shown) | click | Closes the drawer. | mac.sites.filters |
| mac.sites.flow-nc | Add flow | Personal-use dialog `sites-card-flow-nc-confirm` with Cancel and Continue | click | Cancel closes; Continue adds the non-commercial model to the Library for personal prints. | mac.sites.noncommercial |
| mac.sites.flow-open | Add flow | `Open it` link after "Added {title} to your Library." (selector: button text or aria shown) | click | Opens the added model in the Library. | mac.sites.noncommercial |
| mac.sites.flow-close | Add flow | "Close" button `sites-card-flow-close` | click | Closes the add flow and the drawer. | mac.sites.noncommercial |
| mac.sites.scroll-more | Online models (grid) | Bottom sentinel `sites-sentinel` | look | Scrolling it into view fetches the next page and appends cards; on a webview without IntersectionObserver it is a "Show more" button. | mac.sites.filters |
| mac.sites.problem | Online models (any list) | Problem card `sites-problem` with sign-in, "Open on {site}" `sites-open-site`, "Try again" | click | Sign-in opens that site's sign-in window and re-fetches on return; Open on opens the browser; Try again re-fetches (hidden for the "needs the app on this computer" case). | mac.sites.external |
| mac.sites.recent | Online models (browse failed) | "Models you looked at recently" grid `sites-recent` | click | When the feed fails, shows previously viewed models and each card still opens its page. | mac.sites.filters |
| mac.sites.stale | Online models | "This is a saved copy. The site did not answer just now." line `sites-stale` | look | Appears when a saved feed or page is shown because the site did not answer. | mac.sites.filters |
| mac.sites.mine-signin | Online models (Mine) | "Sign in to {site}" `sites-mine-signin-button` | click | Opens the site's own sign-in window (no password seen by PrinterPilot) and reloads the list when closed. | mac.sites.external |
| mac.sites.collection | Online models (Mine collections) | Collection folder card `sites-collection` | click | Opens that collection's models. | mac.sites.collection |
| mac.sites.collection-back | Online models (Mine collections) | "‹ Collections: {title}" `sites-collection-back` | click | Returns to the folder list. | mac.sites.collection |
| mac.sites.gallery | Model page | Gallery thumbnails (aria "Picture N") and the big picture (no id) | click | Thumbnail swaps the hero picture; clicking a picture opens it full size. | mac.sites.collection |
| mac.sites.designer | Model page | Designer link `sites-designer` | click | Opens that designer's models grid (absent when the site gave no designer id). | mac.sites.collection |
| mac.sites.print-this | Model page | "Print this" `sites-print-this` | click | Adds the model to the Library (asking first when non-commercial) then opens it on the model page in Make; "Adding…" while busy; disabled with no downloadable file. | mac.sites.print-this |
| mac.sites.nc-confirm | Model page | Personal-use dialog `sites-nc-confirm`: Cancel and Continue | click | Cancel closes it; Continue goes on to add and open the model. | mac.sites.noncommercial |
| mac.sites.add-library | Model page | "Add to Library" `sites-add-library` | click | Adds the model to the Library and shows `sites-added` with an "Open it" link. | mac.sites.print-this |
| mac.sites.added-open | Model page | "Open it" link in `sites-added` | click | Opens the added model in the Library. | mac.sites.print-this |
| mac.sites.open-on-site | Model page | `Open on {site}` button (selector: button text or aria shown) | click | Opens the model's web page in his browser. | mac.sites.external |
| mac.sites.download-on-site | Model page (site-only download) | "Download on {site}" `sites-download-on-site` | click | Opens the site's page in his browser, with a note that the file can only be had there. | mac.sites.external |
| mac.sites.more | Model page | "⋯" `sites-more` (aria "More: add to a list or a queue") | click | Opens or closes a menu `sites-more-menu` with Add to list and Add to queue. | mac.sites.noncommercial |
| mac.sites.more-dest | Model page | "Add to list" `sites-more-list` / "Add to queue" `sites-more-queue` | click | Adds the model to the Library first, then opens the AddTo picker for the chosen destination under the buttons. | mac.sites.noncommercial |
| mac.sites.add-problem | Model page | Problem card after a failed add (sign in, open on site, try again) (no id) | click | Sign-in retries the same add; Open on opens the browser. | mac.sites.external |
| mac.sites.fits | Model page | Fit pills `fit-fits` / `fit-too_big` / `fit-unsure` and the measured FitsLine | look | Shows for each printer whether it fits, with the basis on hover and a spinner while checking. | mac.sites.print-this |
| mac.sites.profiles | Model page | "Print profiles" cards `sites-profiles` with "Fits your {printer}" and "Uses your {filament}" pills | look | Lists the maker's print profiles and which match his printers and filament (not clickable). | mac.sites.print-this |
| mac.sites.comments-all | Model page | "All comments" `sites-all-comments-btn` | click | Replaces the preview with the full paged comments list; more pages load on scroll. | mac.sites.noncommercial |
| mac.sites.comment-image | Model page | Comment picture or description picture (no id) | click | Opens it full size. | mac.sites.noncommercial |
| mac.sites.model-retry | Model page | `Try again` in the problem card when the page could not be read (selector: button text or aria shown) | click | Re-fetches the model page. | mac.sites.noncommercial |
| mac.sites.designer-page | Designer page | Grid of the designer's models `sites-designer-page` | click | Cards open the model; right-click opens the card drawer; empty text "No models to show." | mac.sites.collection |
| mac.sites.prefetch | Make / Online models | Opening Make or Online models (no id) | look | The site list and first feed page are fetched ahead so the grid shows at once from the saved copy (sitesFeed.ts, no control). | mac.sites.filters |
| mac.sites.macbrowser.places | Mac file browser | Place buttons `mac-place-{id}` under section `mac-section-{title}` | click | Opens that folder on his Mac (browsed through the hub). | mac.sites.browser |
| mac.sites.macbrowser.close | Mac file browser | "Close" `mac-close` (label from the caller) | click | Closes the browser without choosing. | mac.sites.browser |
| mac.sites.macbrowser.back | Mac file browser | "‹ Back" `mac-back` | click | Goes up one folder, or back to Places from a top folder. | mac.sites.browser |
| mac.sites.macbrowser.crumb | Mac file browser | Breadcrumb buttons `mac-crumb-places` and each folder name | click | Jumps to Places or that ancestor folder (the current folder is disabled). | mac.sites.browser |
| mac.sites.macbrowser.search | Mac file browser | Folder search box `mac-search` | type | Narrows the visible rows live. | mac.sites.browser |
| mac.sites.macbrowser.sort | Mac file browser | "Sort by" dropdown `mac-sort` | click | Re-orders the rows. | mac.sites.browser |
| mac.sites.macbrowser.row | Mac file browser | File or folder row `mac-row-{name}` (dimmed rows disabled) | click | A folder opens; a usable file is resolved and chosen (or a question card appears); a dimmed row does nothing. | mac.sites.browser |
| mac.sites.macbrowser.question | Mac file browser | Choice cards `mac-choice-{choice}` | click | Applies that answer to the file, shows any notes with Continue `mac-question-continue`, otherwise returns the chosen file. | mac.sites.browser |
| mac.sites.macbrowser.not-now | Mac file browser | "Not now" button `mac-question-not-now` (label from the Mac) | click | Dismisses the question and returns to the folder. | mac.sites.browser |
| mac.sites.macbrowser.retry | Mac file browser | "Try again" in `mac-unavailable` | click | Re-asks the hub for the places on his Mac. | mac.sites.browser |
| mac.sites.macbrowser.states | Mac file browser | `mac-empty`, `mac-problem`, `mac-question-problem`, truncated note | look | Show the empty-folder, load-error, answer-error and "too many files" sentences. | mac.sites.browser |
| mac.slice.printer | Slice setup | Printer buttons `slice-printer-{id}` (aria-pressed, tick) | click | Picks that printer, clears edits and saved-preset choice, and reloads its presets, trays and plate. | mac.slice.setup |
| mac.slice.preset | Slice setup | Machine / process / filament dropdowns `slice-preset-{id}` | click | Picks that profile and reloads the setup; shows caution and unverified notes for the chosen one. | mac.slice.setup |
| mac.slice.tray | Slice setup (tray-mapped printers) | Tray option buttons `slice-tray-{colour}-{slot}` | click | Chooses which loaded tray prints that colour; the Slice button stays off until every colour has one. | mac.slice.setup |
| mac.slice.saved | Slice setup | "My saved presets" dropdown `slice-saved` | click | Applies the saved preset's profiles and changes and shows `slice-saved-note`. | mac.slice.setup |
| mac.slice.find-profile | Slice setup | "Find a filament profile" `slice-find-profile` (only when this printer can) | click | Opens the profile finder. | mac.slice.setup |
| mac.slice.mix-row | Slice setup | Colour-mixing row `slice-mix-row` (shown while the hub reports `can_mix`) | click | Opens the mixing screen; while mixing it shows the predicted colour and the extra tool changes. | mac.slice.mix |
| mac.slice.mix-unavailable | Slice setup | "Colour mixing" card `slice-mix-unavailable` with `slice-mix-unavailable-reason` and `slice-mix-unavailable-fix` | look | On a hub set back to OrcaSlicer 2.4.2: says why mixing is off and how to fix it, in the hub's words, instead of the row. | mac.slice.mix |
| mac.slice.compare-row | Slice setup | "Compare with OrcaSlicer 2.4.2" `slice-compare-row` (shown while the hub reports `can_compare`) | click | Slices the file on the hub's OrcaSlicer and on the other installed one, once per click, nothing sent to a printer, and shows the card `orca-compare` (figures under both versions, sentences, `orca-compare-settings`); off while running, with a mix chosen, or with no printer or profiles. | mac.slice.compare |
| mac.slice.compare-reason | Slice setup | `slice-compare-reason` and `slice-compare-note` under the Compare row | look | The reason the row is off (the H3C: only Bambu Studio slices it), or the note BEFORE the click that the other version borrows this printer's presets (the U1 on 2.4.2). | mac.slice.compare |
| mac.slice.preview-row | Slice setup (preview Orca) | Orca 2.5 preview row `slice-orca-preview-row` | click | Opens the Orca preview compare screen. | mac.slice.setup |
| mac.slice.objects-row | Slice setup | Objects row `slice-objects-row` with changed and painted pills | click | Opens the per-object settings screen. | mac.slice.setup |
| mac.slice.all-settings | Slice setup | "All settings (N changed)" `slice-all-settings` | click | Opens the full slicer settings screen. | mac.slice.setup |
| mac.slice.calibration | Slice setup | Calibration entry (CalibrationEntry, shown when a printer is chosen) (selector: button text or aria shown) | click | Opens the Calibration screen for that printer. | mac.slice.setup |
| mac.slice.slice | Slice setup | "Slice" button `slice-button` ("Starting…" while busy) | click | Starts the slice on this Mac with the chosen profiles, edits, plate and trays (sends nothing to a printer); disabled with the reason shown in `slice-disabled-reason` or `slice-held-reason`; a double press starts one job. | mac.slice.run |
| mac.slice.problem | Slice setup | Red refusal `slice-problem` | look | Shows the refusal headline and bullet list; Slice stays available. | mac.slice.run |
| mac.slice.blocked-retry | Slice | "Try again" in `slice-blocked` | click | Re-asks the Mac what it can slice. | mac.slice.run |
| mac.slice.running | Slice (running) | Running card `slice-running` with bar `slice-bar` | look | Shows title, elapsed time, percent bar and messages, polled every second; a poll error shows `slice-poll-note`. | mac.slice.run |
| mac.slice.add-queue | Slice (done) | "Add to queue" `slice-add-to-queue` | click | Adds the sliced file to the queue and shows the green `slice-queued` card; a failure shows `slice-queue-problem`. | mac.slice.run |
| mac.slice.see-layers | Slice (done) | "See the layers" `slice-see-layers` | click | Opens the layer viewer on the sliced job. | mac.slice.run |
| mac.slice.metrics | Slice (done) | Metric tiles `slice-metric-{id}`, warnings `slice-warnings`, plan card | look | Shows time, filament and other measured results, warnings, the plan card and the mix report if any. | mac.slice.run |
| mac.slice.again | Slice (done / failed / lost) | "Change the printer or profiles and slice again" / "...try again" `slice-again` | click | Returns to the setup with the choices kept. | mac.slice.run |
| mac.slice.failed | Slice (failed) | Failed card `slice-failed` with "Everything Orca printed" `slice-failed-raw` | click | Shows what went wrong in words and, expanded, exit code and raw blocks. | mac.slice.run |
| mac.slice.plan | Slice (done) | Plan card `slice-plan` and "changes" disclosure `slice-plan-changes` | click | Shows what changed, risks, and an expandable list of from → to values. | mac.slice.run |
| mac.slice.plate.open | Slice setup: plate | Plate header `slice-plate-open` | click | Expands or collapses the plate controls. | mac.slice.plate |
| mac.slice.plate.picker | Slice setup: plate | Plate dropdown `slice-plate-picker` | click | Chooses which plate of the file is sliced. | mac.slice.plate |
| mac.slice.plate.toggle | Slice setup: plate | Plate checkboxes `slice-plate-{id}` | click | Turns that plate option on or off; disabled ones show a note. | mac.slice.plate |
| mac.slice.plate.stepper | Slice setup: plate | "−" `slice-plate-{id}-less` and "+" `slice-plate-{id}-more` | click | Steps the value (for example copies) within min and max, disabling at the ends. | mac.slice.plate |
| mac.slice.plate.reset | Slice setup: plate | Reset button `slice-plate-reset` | click | Puts the plate back as the file had it. | mac.slice.plate |
| mac.slice.ask.row | Slice setup | "Ask about slicing" row `slice-ask-row` (aria-expanded) | click | Opens or closes the ask box; disabled when slicing cannot happen. | mac.slice.ask |
| mac.slice.ask.text | Slice ask box | Text area `slice-ask-text` | type | Takes his request in plain words. | mac.slice.ask |
| mac.slice.ask.example | Slice ask box | Example buttons (no id) | click | Puts that example sentence into the text area. | mac.slice.ask |
| mac.slice.ask.submit | Slice ask box | Submit button `slice-ask-submit` | click | Sends the request to the assistant, applies the permitted changes with an Undo, holds the risky ones as cards, and starts a slice if the request asked for one; shows `slice-ask-working` meanwhile. | mac.slice.ask |
| mac.slice.ask.undo | Asked card | Undo button `asked-undo` | click | Reverts every change the ask made and shows `asked-note`. | mac.slice.ask |
| mac.slice.ask.held-apply | Asked card | "Apply" button `slice-held-apply-{key}` | click | Applies that held change after he has seen its reason and diff. | mac.slice.ask |
| mac.slice.ask.held-leave | Asked card | "Leave it out" `slice-held-leave-{key}` | click | Drops that held change; it is listed under `asked-left-out`. | mac.slice.ask |
| mac.slice.ask.problem | Slice ask box / asked card | Red refusal `slice-ask-problem` / `asked-problem` | look | Shows why the request was refused as a headline and bullets. | mac.slice.ask |
| mac.slice.objects.back | Objects screen | "Done" / "Back" `so-back` | click | Done leaves; Back steps from picker to range to object to list and refreshes the list. | mac.slice.plate |
| mac.slice.objects.paint | Objects screen | Paint row `so-paint` | click | Opens the paint screen. | mac.slice.plate |
| mac.slice.objects.object | Objects screen | Object rows `so-object-{id}` (Changed pill) | click | Opens that object's own settings page. | mac.slice.plate |
| mac.slice.objects.retry | Objects screen | "Try again" `so-retry` in `so-error` | click | Re-reads the objects in the file. | mac.slice.plate |
| mac.slice.objects.own-open | Object page | Own-setting row `so-own-open-{key}` | click | Opens the picker with that setting open. | mac.slice.plate |
| mac.slice.objects.own-remove | Object page | "Remove" `so-own-clear-{key}` | click | Takes that setting off the object. | mac.slice.plate |
| mac.slice.objects.add-setting | Object page | "Add a setting" `so-add-setting` | click | Opens the settings picker for this object or range. | mac.slice.plate |
| mac.slice.objects.range | Object page | Height range row `so-range-{index}` | click | Opens that range's own settings page. | mac.slice.plate |
| mac.slice.objects.range-remove | Object page | Range "Remove" `so-range-remove-{index}` | click | Deletes that height range. | mac.slice.plate |
| mac.slice.objects.add-range | Object page | "Add a range" `so-add-range` then From `so-range-from`, To `so-range-to`, "Add" `so-range-add` | click | Reveals the two boxes; Add creates the range or shows `so-problem`. | mac.slice.plate |
| mac.slice.objects.reset | Object page | Reset button `so-reset` (label from the Mac) | click | Puts the object back to the shared settings. | mac.slice.plate |
| mac.slice.objects.picker-search | Settings picker | "Search settings" `so-search` | type | Filters the settings list and the match count `so-match`. | mac.slice.plate |
| mac.slice.objects.picker-row | Settings picker | Setting rows (same Row control as All settings) (no id) | click | Open, edit, or toggle the setting for this object; "Take it off this object/range" removes it. | mac.slice.plate |
| mac.slice.paint.done | Paint screen | "Done" `sp-done` | click | Leaves the paint screen. | mac.slice.paint |
| mac.slice.paint.kind | Paint screen | Paint-kind buttons `sp-kind-{id}` (aria-pressed) | click | Chooses what is painted (colour, supports and so on). | mac.slice.paint |
| mac.slice.paint.mode | Paint screen | Brush-mode buttons `sp-mode-{id}` | click | Chooses the brush mode (paint, erase and so on). | mac.slice.paint |
| mac.slice.paint.filament | Paint screen | Filament buttons `sp-filament-{n}` | click | Chooses which filament the brush paints. | mac.slice.paint |
| mac.slice.paint.size | Paint screen | Brush-size slider `sp-brush-size` | drag | Changes the brush radius and updates `sp-brush-text`. | mac.slice.paint |
| mac.slice.paint.turn | Paint screen | "Turn the model" checkbox `sp-turn` | click | Switches between painting and rotating the view. | mac.slice.paint |
| mac.slice.paint.draw | Paint screen | The 3D model (no id) | drag | A drag paints dabs onto the model surface (one finger or left mouse); a second finger stops the stroke. | mac.slice.paint |
| mac.slice.paint.undo | Paint screen | Undo `sp-undo` | click | Removes the last stroke; disabled when none. | mac.slice.paint |
| mac.slice.paint.clear | Paint screen | Clear `sp-clear` | click | Removes all paint; disabled when none. | mac.slice.paint |
| mac.slice.paint.problem | Paint screen | `sp-problem`, `sp-note-problem`, no-3D message | look | Shows read or drawing problems and the "no 3D drawing" sentence. | mac.slice.paint |
| mac.slice.mix.back | Mixing screen | "‹ Slice" `slice-mix-done` | click | Returns to the setup. | mac.slice.mix |
| mac.slice.mix.toggle | Mixing screen | "Mix colours" / "Stop mixing" `slice-mix-toggle` | click | Turns mixing on or off and reveals or hides the controls. | mac.slice.mix |
| mac.slice.mix.filament | Mixing screen | Filament buttons `slice-mix-filament-{n}` (aria-pressed) | click | Adds or removes that filament from the mix; unavailable ones are disabled with a reason. | mac.slice.mix |
| mac.slice.mix.ratio | Mixing screen | Ratio sliders (aria `{label} share`) (selector: button text or aria shown) | drag | Changes the share of that filament and redraws the predicted colour and estimate. | mac.slice.mix |
| mac.slice.mix.target | Mixing screen | Colour picker `slice-mix-target` and hex box | type | Sets the colour to match. | mac.slice.mix |
| mac.slice.mix.match | Mixing screen | "Find mixes" `slice-mix-match` | click | Lists recipes that come close to the target. | mac.slice.mix |
| mac.slice.mix.suggestion | Mixing screen | "Use this" suggestion buttons `slice-mix-suggestion-{i}` | click | Sets the mix to that recipe and ratio. | mac.slice.mix |
| mac.slice.mix.gradient | Mixing screen | "Gradient" switch `slice-mix-gradient` and bottom and top sliders | click | Switches to a bottom-to-top blend and sets each end's share. | mac.slice.mix |
| mac.slice.mix.fine | Mixing screen | "Fine layers" switch `slice-mix-fine` | click | Turns fine layers on or off. | mac.slice.mix |
| mac.slice.mix.where | Mixing screen | "The whole model" `slice-mix-whole` / "Chosen objects" `slice-mix-chosen` | click | Chooses whether the mix applies to the whole model or only ticked objects; the second reads the objects. | mac.slice.mix |
| mac.slice.mix.basis | Mixing screen | Where the suggestions come from `slice-mix-basis` (after Find mixes on the H3C) | look | Shows the hub's sentence: Bambu's own measured colour recipes, or why they could not be used. | mac.slice.mix-h3c |
| mac.slice.mix.whole-only | Mixing screen | "a mixed colour colours all of it" `slice-mix-whole-only` (a loose model on the H3C) | look | Replaces "Chosen objects": a loose model on the H3C takes one whole-model mix. | mac.slice.mix-h3c |
| mac.slice.mix.object | Mixing screen | Object checkboxes in `slice-mix-objects` (no id on each) | click | Includes or excludes that object from the mix. | mac.slice.mix |
| mac.slice.orca.back | Orca preview | `‹ Slice` button (selector: button text or aria shown) | click | Returns to the setup. | mac.slice.orca |
| mac.slice.orca.compare | Orca preview | "Compare with 2.5" `orca-compare-button` (only while a preview ships) | click | Slices on the hub's OrcaSlicer and on the preview (nothing sent to a printer) and shows a table of differences; disabled with a reason when no printer or profiles are chosen or the version blocks it. | mac.slice.orca |
| mac.slice.orca.filter | Orca preview | Filter buttons `orca-filter-all` / `-new` / `-changed` / `-removed` | click | Shows only that kind of setting. | mac.slice.orca |
| mac.slice.orca.search | Orca preview | "Search the 2.5 settings" `orca-preview-search` | type | Filters the 2.5 settings list. | mac.slice.orca |
| mac.slice.orca.version | Slice setup / preview | Version banner `slice-orca-version` | look | Says when Orca does not match and slicing is held; the Slice button is disabled with "Slicing is off until OrcaSlicer matches". | mac.slice.orca |
| mac.slice.addto.queue | Add to (queue / list) | "Add to queue" button `{testId}-queue` (default testId `addto`) | click | Opens a menu of his queues, or closes it if open. | mac.slice.run |
| mac.slice.addto.queue-pick | Add to (queue) | Queue menu items `{testId}-queue-{id}` | click | Adds the item to that queue and shows the hub's sentence `{testId}-said`. | mac.slice.run |
| mac.slice.addto.list | Add to (queue / list) | "Add to list" button `{testId}-list` | click | Opens a menu of his lists, or closes it if open. | mac.slice.run |
| mac.slice.addto.list-pick | Add to (list) | List menu items `{testId}-list-{id}` | click | Adds the item to that list and shows the hub's sentence. | mac.slice.run |
| mac.slice.addto.new-list | Add to (list) | "New list…" box `{testId}-new-name` and "Create and add" `{testId}-new` (also Enter) | type | Creates a list with that name and adds the item to it; disabled when blank. | mac.slice.run |
| mac.slice.addto.problem | Add to | `{testId}-problem` | look | Shows why the lists or queues could not be read or the add failed. | mac.slice.run |
| mac.slicersettings.done | All settings | "Done" `ss-done` | click | Closes the settings screen; saved presets are re-read. | mac.slicersettings.browse |
| mac.slicersettings.retry | All settings | "Try again" `ss-retry` (load error or red banner) and "Back" | click | Re-reads settings from Orca; Back leaves. | mac.slicersettings.browse |
| mac.slicersettings.chip | All settings | Highlight chips `ss-chip-{key}` | click | Searches for that setting and opens it for editing. | mac.slicersettings.browse |
| mac.slicersettings.search | All settings | "Search every setting" `ss-search` | type | Filters the settings and updates the match text. | mac.slicersettings.browse |
| mac.slicersettings.level | All settings | Level dropdown `ss-level` | click | Limits to All, Simple, Advanced or Expert settings. | mac.slicersettings.browse |
| mac.slicersettings.changed-only | All settings | "Only what I changed" `ss-changed-only` | click | Shows only edited settings. | mac.slicersettings.browse |
| mac.slicersettings.editable-only | All settings | "Only what I can change" `ss-editable-only` | click | Hides view-only settings. | mac.slicersettings.browse |
| mac.slicersettings.reset-all | All settings | "Reset all" `ss-reset-all` | click | Clears every edit. | mac.slicersettings.edit |
| mac.slicersettings.page | All settings | Section header `ss-page-{id}` | click | Opens or closes that page of settings. | mac.slicersettings.edit |
| mac.slicersettings.row | All settings | Setting row `ss-open-{key}` | click | Expands the row's editor (choice, switch, text or multi-value) with hint, range note and preset value. | mac.slicersettings.edit |
| mac.slicersettings.switch | All settings | Direct switch rows `ss-switch-{key}` | click | Flips the setting immediately. | mac.slicersettings.edit |
| mac.slicersettings.edit | All settings | Editor control `ss-control-{key}-{i}` | type | Sends the value; an accepted change marks the row Changed with "was"; a refused one shows `ss-problem-{key}`. | mac.slicersettings.edit |
| mac.slicersettings.row-reset | All settings | "Back to the preset's value" `ss-reset-{key}` | click | Reverts that one setting. | mac.slicersettings.edit |
| mac.slicersettings.save-name | All settings | "Preset name" box `ss-save-name` | type | Names the preset to be saved. | mac.slicersettings.edit |
| mac.slicersettings.save-new | All settings | "Save as a new preset" `ss-save-new` | click | Saves the changes as a named preset for this printer (slices nothing) and shows `ss-save-note`. | mac.slicersettings.edit |
| mac.slicersettings.save-update | All settings | "Update “{name}”" `ss-save-update` | click | Overwrites the active saved preset with the current changes. | mac.slicersettings.edit |
| mac.slicersettings.rename | All settings | Saved preset "Rename" `ss-saved-rename-{id}` then name box `ss-rename-name`, `ss-rename-yes`, `ss-rename-no` | click | Opens the rename dialog; Yes renames, No closes. | mac.slicersettings.edit |
| mac.slicersettings.delete | All settings | Saved preset "Delete" `ss-saved-delete-{id}` then `ss-delete-yes` / `ss-delete-no` | click | Asks to confirm; Yes deletes the saved preset, No keeps it. | mac.slicersettings.edit |
| mac.slicersettings.clear-filters | All settings | "Clear search and filters" in `ss-empty` | click | Resets the search and filter boxes so settings show again. | mac.slicersettings.browse |
