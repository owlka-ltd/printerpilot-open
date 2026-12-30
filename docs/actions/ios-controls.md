# Every iPhone control, and the row of docs/ACTIONS.md that covers it

One line per control (button, swipe, menu item, toggle, field, sheet). The last column is the row whose test proves it.
 fails if a control names a row that does not exist.

| ID | Screen | Element | Gesture | What it must do | Row in docs/ACTIONS.md |
| --- | --- | --- | --- | --- | --- |
| ios.root.tab.printers | App (tab bar) | Printers tab, bottom bar, no id | tap | Shows the Printers tab; the tab you last used is restored after iOS ends the app for memory, but not after a force-quit. | ios.root.tabs |
| ios.root.tab.make | App (tab bar) | Make tab, bottom bar, no id | tap | Shows the Make tab. | ios.root.tabs |
| ios.root.tab.jobs | App (tab bar) | Jobs tab, bottom bar, no id | tap | Shows the Jobs tab. | ios.root.tabs |
| ios.root.tab.chat | App (tab bar) | Chat tab, bottom bar, no id | tap | Shows the Chat tab. | ios.root.tabs |
| ios.root.topbar.logo | Every tab top bar | PrinterPilot mark `topbar.logo` | look | Shows the PrinterPilot mark top left; it is not a button. | ios.root.topbar |
| ios.root.topbar.alerts | Every tab top bar | Bell button with unread count `alertsButton` | tap | Opens the Alerts sheet; the badge shows the number of unread alerts and drops after the sheet has been seen. | ios.root.topbar |
| ios.root.topbar.settings | Every tab top bar | Gear button `settingsButton` | tap | Opens the Settings sheet. | ios.root.topbar |
| ios.root.askabout | App | "Ask about this printer / file" from any screen (notification, no control of its own) | tap | Switches to the Chat tab on a new conversation with that printer or file already attached as the subject. | ios.root.askabout |
| ios.root.openprinter | App | Printer link from a notification, Live Activity or alert row | tap | Switches to the Printers tab and opens that printer's page (several printers) or shows it as the tab root (one printer). | ios.root.openprinter |
| ios.root.chatthread | App | Chat notification | tap | Switches to Chat and opens that conversation, even when the tap cold-launched the app. | ios.root.askabout |
| ios.root.link.pair | App | Pairing link (printerpilot:// or share) | tap | Claims the pairing link and connects instead of opening the model inbox. | ios.root.link |
| ios.root.link.model | App | Model link or share-sheet file arriving | tap | Opens the arrival sheet that describes the model and asks before anything is fetched. | ios.root.link |
| ios.root.link.ignored | App | "Link ignored" alert, OK button | tap | Dismisses the alert that explains why a link was refused. | ios.root.link |
| ios.root.arrival.sheet | App | Arrival sheet buttons `arrivalAddButton`, `arrivalNotNowButton` | tap | "Add" fetches the model into the Library and moves to Make once it closes; "Not now" closes it and fetches nothing. | ios.arrival.sheet |
| ios.root.printrender.sheet | App | "This print" sheet opened over the current tab (any model render of the printing job) | tap | Opens over the tab you are on and closes back to that same tab, only moving to Make when a model is handed over. | ios.root.printrender |
| ios.root.foreground | App | Returning to the app, no control | look | Refreshes printers, arrivals and alert badge and restarts the live stream; going to the background stops the stream. | ios.root.foreground |
| ios.printers.pull | Printers | Pull down on the printer list | swipe down | Refreshes every printer from the hub. | ios.printers.pull |
| ios.printers.subtitle | Printers | Top bar subtitle ("1 needs you", "2 printers") when the hub overview is not available | look | Shows how many printers need you, or how many printers there are. | ios.printers.pull |
| ios.printers.verdict.line | Printers | Verdict banner `verdictLine` with headline `verdictHeadline` and age `verdictUpdated` | tap | Scrolls to the first printer that needs you; with nothing needing you the tap does nothing. | ios.printers.verdict |
| ios.printers.verdict.tryagain | Printers | "Try again" in the hub-unreachable banner `verdictTryAgain` | tap | Asks the hub for fresh printer news again. | ios.printers.verdict |
| ios.printers.verdict.checkconn | Printers | "Check connection" in the hub-unreachable banner `verdictCheckConnection` | tap | Opens Settings on its Advanced connection section. | ios.printers.verdict |
| ios.printers.stale.note | Printers | Stale note `staleNote` | look | Says when the hub was last heard from once the news is old; it has no button. | ios.printers.verdict |
| ios.printers.reorder.drag | Printers | Drag handle above each home card ("Move <printer>") | drag | Picks the card up; dropping it on another printer's card moves it there and saves the new order. | ios.printers.pull |
| ios.printers.reorder.retry | Printers | "Try again" under the order-save problem `printerOrderRetry` | tap | Retries saving the printer order to the hub. | ios.printers.pull |
| ios.printers.home.open | Printers | Printing card name row, printer picture and chevron `printerCard-<id>` | tap | Opens that printer's page. | ios.printers.home.open |
| ios.printers.home.thumb | Printers | Printer picture on a printing card ("<name>. Open this printer") | tap | Opens that printer's page. | ios.printers.home.open |
| ios.printers.home.render | Printers | Model render on a printing card ("Model being printed. See this print") | tap | Opens the "This print" sheet for the current job. | ios.printers.home.pictures |
| ios.printers.home.camera | Printers | Live camera tile on a printing card `cardCamera-<id>` | tap | Opens the full-screen camera for that printer; a printer with no camera shows "No camera on this printer." and no button. | ios.printers.home.pictures |
| ios.printers.home.timeline | Printers | Flag timeline on a printing card `flagTimeline` | drag | Rewinds the camera tile to that point of the print up to now; letting go returns it to live; it is disabled while the card is greyed. | ios.printers.home.pictures |
| ios.printers.home.controls | Printers | "Controls: speed, temperatures…" row `homeControls-<id>` | tap | Opens that printer's page on its Control section. | ios.printers.home.open |
| ios.printers.bar.pause | Printers | Pause button on a printing card `barPause` (sends) | tap | Sends pause, shows "Sending…", then "Paused. The printer confirmed at <time>" or the printer's refusal. | ios.printers.bar |
| ios.printers.bar.resume | Printers | Resume button on a paused card `barResume` (sends) | tap | Sends resume, shows "Sending…", then "Resumed" or the refusal. | ios.printers.bar |
| ios.printers.bar.stop | Printers | Stop button `barStop` | tap | Opens the "Stop this print?" confirmation; nothing is sent yet. | ios.printers.bar |
| ios.printers.bar.light | Printers | Light button `barLight` (sends) | tap | Sends the chamber light on or off, the reverse of its current state. | ios.printers.bar |
| ios.printers.stop.confirm | Printers | "Stop print" in the Stop dialog `confirmDialogYes` (sends) | tap | Sends stop and shows "Stopped" once the printer confirms. | ios.printers.bar |
| ios.printers.stop.keep | Printers | "Keep printing" in the Stop dialog `confirmDialogNo` | tap | Closes the dialog and sends nothing. | ios.printers.bar |
| ios.printers.stop.scrim | Printers | Dimmed area behind the Stop dialog | tap | Cancels the dialog like "Keep printing". | ios.printers.bar |
| ios.printers.stop.fromnotif | Printers | Stop action on a notification | tap | Opens the same Stop confirmation on that printer, only while it is printing or paused. | ios.printers.bar |
| ios.printers.ending.askagain | Printers | "Ask the printer again" under "Can't tell" `endingAskAgain` | tap | Re-reads the printer's state and reports it; it never sends the command a second time. | ios.printers.idle |
| ios.printers.ending.camera | Printers | "Open camera" under "Can't tell" `endingOpenCamera` | tap | Opens the full-screen camera so you can see whether it happened. | ios.printers.idle |
| ios.printers.approval.do | Printers | Approval sheet "Do it" `approvalApprove` (sends) | tap | Approves the held command and sends it once. | ios.printerpage.approval |
| ios.printers.approval.cancel | Printers | Approval sheet "Cancel" `approvalCancel` | tap | Declines the held command; nothing is sent. | ios.printerpage.approval |
| ios.printers.idle.open | Printers | Idle printer row name and picture `printerCard-<id>` | tap | Opens that printer's page. | ios.printers.idle |
| ios.printers.idle.print | Printers | "Print something" `printSomething-<id>` | tap | Switches to the Make tab. | ios.printers.idle |
| ios.printers.off.open | Printers | Switched-off printer row `printerCard-<id>` | tap | Opens that printer's page. | ios.printers.idle |
| ios.printers.off.findit | Printers | "Find it" `findIt-<id>` | tap | Opens that printer's connection settings sheet to reconnect it. | ios.printers.idle |
| ios.printers.card.camera | Printers | Small camera tile on a needs-you card ("Open the camera") | tap | Opens the full-screen camera for that printer. | ios.printers.card.alert-actions |
| ios.printers.card.words | Printers | Words of a "check needed" card `openFailureAlert` | tap | Opens the full-screen Alert page for that failure check. | ios.printers.card.alert-actions |
| ios.printers.card.pause | Printers | Card button Pause `cardButton-pause` (sends) | tap | Sends pause with "Sending…" then the printer's confirmation. | ios.printers.card.alert-actions |
| ios.printers.card.resume | Printers | Card button Resume `cardButton-resume` (sends) | tap | Sends resume with "Sending…" then the printer's confirmation. | ios.printers.card.alert-actions |
| ios.printers.card.stop | Printers | Card button Stop `cardButton-stop` | tap | Opens the Stop confirmation, using the card's own warning words when it has some. | ios.printers.card.alert-actions |
| ios.printers.card.loadfilament | Printers | Card button Load filament `cardButton-load_filament` | tap | Opens the printer's page on its Filament section. | ios.printers.card.alert-actions |
| ios.printers.card.opencamera | Printers | Card button Open camera `cardButton-open_camera` | tap | Opens the full-screen camera. | ios.printers.card.alert-actions |
| ios.printers.card.skipobject | Printers | Card button Skip object `cardButton-skip_object` | tap | Opens the printer's Control section with the skip-object plate map open. | ios.printers.card.alert-actions |
| ios.printers.card.itsfine | Printers | Card button It's fine / Dismiss `cardButton-its_fine`, `cardButton-dismiss` | tap | Clears that one alert, hides the card and lists it in the bell as "It's fine" with an Undo. | ios.printers.card.alert-actions |
| ios.printers.card.clear | Printers | Card button Clear `cardButton-clear` | tap | Clears all of that printer's live alerts and refreshes; a failure shows a red line on the card. | ios.printers.card.alert-actions |
| ios.printers.card.dealtwith | Printers | Card button Mark as dealt with `cardButton-dealt_with` | tap | Hides the card on this phone only; nothing is sent to the hub or printer. | ios.printers.card.alert-actions |
| ios.printers.card.restart | Printers | Card button Restart / Restart and reheat `cardButton-restart`, `cardButton-restart_and_reheat` (sends) | tap | Sends a firmware restart (the hub heats the bed after) and reports the outcome on the card. | ios.printers.card.alert-actions |
| ios.printers.card.restartanyway | Printers | Card button "Restart anyway… (asks for your approval first)" `cardButton-restart_anyway` | tap | Opens the heater-restart sheet; nothing is sent yet. | ios.printers.card.alert-actions |
| ios.printers.card.heater.approve | Printers | Heater sheet "Approve one restart" `heaterApprove` (sends) | tap | Sends one firmware restart for this printer and closes the sheet. | ios.printers.card.alert-actions |
| ios.printers.card.heater.leave | Printers | Heater sheet "Leave it off" `heaterLeaveOff` | tap | Closes the sheet and sends nothing. | ios.printers.card.alert-actions |
| ios.printers.card.planresume | Printers | Card button Plan a resume `cardButton-plan_resume` | tap | Opens the Plan a resume sheet. | ios.printers.card.alert-actions |
| ios.printers.card.planresume.done | Printers | Plan a resume sheet, Done `planResumeSheet` | tap | Closes the sheet; it only explains how to plan a resume in chat. | ios.printers.card.alert-actions |
| ios.printers.card.seeerror | Printers | Card button See error `cardButton-see_error` | tap | Shows an alert with the card's text and the printer's own error message. | ios.printers.card.alert-actions |
| ios.printers.card.findagain | Printers | Card button Find again `cardButton-find_again` | tap | Opens that printer's connection settings sheet. | ios.printers.card.alert-actions |
| ios.printers.card.notifications | Printers | Card button Check notifications `cardButton-check_notifications` | tap | Opens the notification settings screen in a sheet. | ios.printers.card.alert-actions |
| ios.printers.card.killswitch | Printers | Card button Kill switch help `cardButton-kill_switch_help` | tap | Shows an alert explaining how to turn the kill switch off on the Mac. | ios.printers.card.alert-actions |
| ios.printers.needsyou.open | Printers | Needs-you row header `needsYouOpen-<id>` (older list) | tap | Opens that printer's page. | ios.printers.card.alert-actions |
| ios.printers.needsyou.resume | Printers | Needs-you Resume `needsYouResume-<id>` (sends) | tap | Sends resume and shows the banner outcome. | ios.printers.card.alert-actions |
| ios.printers.needsyou.camera | Printers | Needs-you Open camera `needsYouCamera-<id>` | tap | Opens the full-screen camera. | ios.printers.card.alert-actions |
| ios.printers.needsyou.restart | Printers | Needs-you Restart the printer / Restart and reheat the bed `needsYouRestart-<id>`, `needsYouRestartReheat-<id>` (sends) | tap | Sends a firmware restart and shows the banner outcome. | ios.printers.card.alert-actions |
| ios.printers.needsyou.dealtwith | Printers | Needs-you Mark as dealt with `needsYouDealtWith-<id>` | tap | Hides the row on this phone; nothing is sent. | ios.printers.card.alert-actions |
| ios.printers.needsyou.planresume | Printers | Needs-you Plan a resume `needsYouPlanResume-<id>` | tap | Opens the Plan a resume sheet. | ios.printers.card.alert-actions |
| ios.printers.needsyou.clear | Printers | Needs-you Clear `needsYouClear-<id>` | tap | Clears the printer's live alerts; a failure shows a red line under the row. | ios.printers.card.alert-actions |
| ios.printers.needsyou.retry | Printers | Needs-you Try again `needsYouRetry-<id>` | tap | Refreshes printer news from the hub. | ios.printers.card.alert-actions |
| ios.printers.needsyou.dismiss | Printers | Needs-you Dismiss `needsYouDismiss-<id>` | tap | Hides the "went offline" row until the printer changes again. | ios.printers.card.alert-actions |
| ios.printers.legacy.card.open | Printers (older list) | On-track card name, hero and chevron `printerCard-<id>` | tap | Opens that printer's page. | ios.printers.home.open |
| ios.printers.legacy.card.render | Printers (older list) | Model render on an on-track card `cardRender-<id>` | tap | Opens the "This print" sheet. | ios.printers.home.open |
| ios.printers.legacy.card.camera | Printers (older list) | Camera tile on an on-track card `cardCamera-<id>` | tap | Opens the full-screen camera. | ios.printers.home.pictures |
| ios.printers.legacy.card.issues | Printers (older list) | Issues button `cardIssues-<id>` | tap | Opens the Issues sheet listing the recording's flags. | ios.printers.home.open |
| ios.printers.legacy.card.controls | Printers (older list) | Controls button on a card `cardControls-<id>` | tap | Opens that printer's page. | ios.printers.home.open |
| ios.printers.legacy.card.scrub | Printers (older list) | Camera timeline scrubber `cardTimeline-<id>` | drag | Shows the recorded frame for that moment; letting go goes back to live. | ios.printers.home.pictures |
| ios.printers.legacy.ready.open | Printers (older list) | Ready printer row `printerCard-<id>` | tap | Opens that printer's page. | ios.printers.home.open |
| ios.printers.legacy.offline.open | Printers (older list) | Offline printer bar `printerCard-<id>` | tap | Opens that printer's page. | ios.printers.home.open |
| ios.printers.issues.firstproblem | Issues sheet | "Open the camera at the first problem" `issuesFirstProblem` | tap | Closes the sheet and opens the full-screen camera at the first flagged problem. | ios.printers.home.pictures |
| ios.printers.issues.flag | Issues sheet | Each flag row, no id | tap | Moves the camera recording to that flag and closes the sheet. | ios.printers.home.pictures |
| ios.printers.issues.close | Issues sheet | Close (X), no id | tap | Closes the sheet. | ios.printers.home.pictures |
| ios.printers.manage.open | Printers | "Manage printers" `managePrintersButton` | tap | Opens the Manage printers sheet. | ios.printers.manage.list |
| ios.printers.manage.close | Manage printers | Close (X), no id | tap | Closes the sheet. | ios.printers.manage.list |
| ios.printers.manage.row | Manage printers | Printer row `manageRow-<id>` | tap | Opens the Rename alert with the current name filled in. | ios.printers.manage.list |
| ios.printers.manage.menu.rename | Manage printers | "..." menu `manageMenu-<id>`, Rename | tap | Opens the Rename alert. | ios.printers.manage.list |
| ios.printers.manage.menu.reconnect | Manage printers | "..." menu, Reconnect or edit connection | tap | Opens that printer's connection settings sheet. | ios.printers.manage.list |
| ios.printers.manage.menu.remove | Manage printers | "..." menu, Remove | tap | Opens the Remove printer sheet. | ios.printers.manage.list |
| ios.printers.manage.swipe.rename | Manage printers | Row swipe action Rename | swipe left | Opens the Rename alert. | ios.printers.manage.list |
| ios.printers.manage.swipe.remove | Manage printers | Row swipe action Remove | swipe left | Opens the Remove printer sheet; it needs a deliberate tap, a full swipe does not remove. | ios.printers.manage.list |
| ios.printers.manage.rename.save | Manage printers | Rename alert field `renameField` and Save | type | Saves the new name to the hub; an empty, unchanged or clashing name shows a red line instead. | ios.printers.manage.rename |
| ios.printers.manage.rename.cancel | Manage printers | Rename alert Cancel | tap | Closes the alert without changing anything. | ios.printers.manage.rename |
| ios.printers.manage.add | Manage printers | "Add a printer" `manageAddPrinter` | tap | Closes Manage and opens the Add printer flow. | ios.printers.manage.list |
| ios.printers.manage.problem | Manage printers | Red problem line `manageProblem` | look | Shows why a rename was not saved. | ios.printers.manage.list |
| ios.printers.empty.add | Printers | "No printers yet" card, "Add printer" button, no id | tap | Opens the Add printer flow. | ios.printers.manage.list |
| ios.printers.connecting | Printers | "Connecting to your hub" card `connectingToHub` | look | Shows a spinner while the first connection is made. | ios.printers.verdict |
| ios.printers.cantreach.tryagain | Printers | "Can't reach the hub" card, "Try again", no id | tap | Asks the hub again and shows "Checking again…". | ios.printers.verdict |
| ios.printers.notconnected.look | Printers | "PrinterPilot isn't connected to your Mac yet" card, "Look for my Mac", no id | tap | Opens Settings so the Mac can be found. | ios.printers.connect |
| ios.printers.notconnected.measured | Printers | "Something on this iPhone is stopping the connection" card, "Try again", no id | tap | Asks the hub again. | ios.printers.connect |
| ios.printers.notconnected.code | Printers | Pair code card `pairCodeField`, `pairCodeConnect`, `pairFingerprintConfirm`, `pairFingerprintReject` | type | Entering the code from the Mac and confirming the matching fingerprint connects the phone; "They are different" refuses. | ios.printers.connect |
| ios.printers.connect.signin | Printers (first run) | Sign in with Apple button `signInWithAppleButton` | tap | Signs in with the Apple account so the hub can be set up. | ios.printers.connect |
| ios.printers.connect.setup | Printers (first run) | "Set up" `pairSetUpButton` | tap | Connects to the single hub found and shows "Setting up…". | ios.printers.connect |
| ios.printers.connect.choosehub | Printers (first run) | One button per Mac found `pairChooseHub<n>` | tap | Sets up with that Mac. | ios.printers.connect |
| ios.printers.connect.lookagain | Printers (first run) | "Look again" `pairLookAgain` | tap | Searches the Wi-Fi again for the hub. | ios.printers.connect |
| ios.printers.connect.byaccount | Printers (first run) | "Find my Mac through my account" `pairByAccountButton` | tap | Pairs through the account; a problem shows in red under it. | ios.printers.connect |
| ios.printers.connect.advanced | Printers (first run) | "Connect by address instead" `pairShowAdvanced` | tap | Opens Settings on the Advanced connection section. | ios.printers.connect |
| ios.printers.filament.row | Printer page filament | Reel row on a printer (any slot) | tap | Opens the reel sheet to correct the reel, or to add one for an empty slot. | ios.printers.filament |
| ios.printers.filament.close | Reel sheet | Close, no id | tap | Closes the reel sheet. | ios.printers.filament |
| ios.printers.filament.weigh | Reel sheet | "Filament left" grams field and "Save this weight", no id | type | Saves the weighed grams to the reel and closes; a failure shows a red line. | ios.printers.filament |
| ios.printers.filament.add | Reel sheet | Material and starting weight fields and "Add this reel", no id | type | Creates a reel for that slot and closes; Add stays off until a material is typed. | ios.printers.filament |
| ios.printers.source.macro | Macros and settings | Macro row `macroRow-<name>` | tap | Opens that macro's text, variables and description. | ios.printers.source |
| ios.printers.source.macro.copy | Macro page | Macro text `macroBody` | long press | Lets you select and copy the macro's text. | ios.printers.source |
| ios.printers.source.secrets | Macros and settings | "Show passwords and keys too" `includeSecretsToggle` | tap | Reloads the macros and config files with secrets shown on this screen only. | ios.printers.source |
| ios.printers.source.sharesecrets | Macros and settings | "Let the assistant see them too" `shareSecretsToggle` | tap | Lets the next "Ask why" question carry the shown values; it only appears while secrets are shown and switches off when they are hidden again. | ios.printers.source |
| ios.printers.source.configfile | Macros and settings | Config file row, no id | tap | Opens that printer config file as selectable text. | ios.printers.source |
| ios.printers.source.vendor | Macros and settings | Firmware file field `vendorPath` and "Download this file" `vendorFetch` | type | Downloads that file from the maker's open-source repo and lists it as downloaded; failure shows a red line. | ios.printers.source |
| ios.printers.source.askwhy | Macros and settings | "Ask why it did something" card with suggestion chips, no id | type | Sends the question about this printer to the assistant with the downloaded source attached. | ios.printers.source |
| ios.alerts.sheet.close | Alerts | Close (X) `Close` | tap | Closes the Alerts sheet. | ios.alerts.sheet |
| ios.alerts.sheet.clear | Alerts | Clear (tick) in the top bar `clearAlerts` | tap | Clears every printer's alerts at once with no confirmation; it is disabled when there is nothing to clear. | ios.alerts.sheet |
| ios.alerts.empty | Alerts | "No alerts" card | look | Explains that state changes and failures will appear here. | ios.alerts.sheet |
| ios.alerts.row.open | Alerts | Alert row `alert-<id>` | tap | Closes Alerts and opens that printer's page. | ios.alerts.row |
| ios.alerts.row.clear | Alerts | Row "Clear" on an error-code alert `alertClear-<id>` | tap | Clears that printer's live alerts and the row goes. | ios.alerts.row |
| ios.alerts.row.tryagain | Alerts | Row "Try again" on an offline alert `alertTryAgain-<id>` | tap | Refreshes the printer news. | ios.alerts.row |
| ios.alerts.earlier.open | Alerts | Row under EARLIER `alert-<id>` | tap | Closes Alerts and opens that printer's page. | ios.alerts.sheet |
| ios.alerts.card.buttons | Alerts | Buttons on an open alert card `bellCard-<id>` and their `cardButton-<action>` | tap | Each does what the same button does on the Printers home card, in small size. | ios.alerts.row |
| ios.alerts.fine.undo | Alerts | "Undo" on an It's-fine row `bellUndo` | tap | Puts the alert back as open and shows "Undoing…"; if the printer no longer reports it, says so in red. | ios.alerts.fine |
| ios.alerts.fine.lookagain | Alerts | "Look again" `bellLookAgain` | tap | Closes Alerts and opens that printer's page. | ios.alerts.fine |
| ios.alerts.problem | Alerts | Red clear problem line `alertsClearProblem` | look | Says why clearing failed. | ios.alerts.row |
| ios.alerts.permission | Alerts | Notification permission prompt on first open with alerts | look | Asks iOS for notification permission once. | ios.alerts.sheet |
| ios.alerts.failure.close | Alert page | Close (X) `alertClose` | tap | Closes the full-screen Alert page. | ios.alerts.failure.page |
| ios.alerts.failure.frame | Alert page | Live frame `alertFrame` | tap | Opens the full-screen camera at the problem. | ios.alerts.failure.page |
| ios.alerts.failure.pause | Alert page | Pause `alertPause` (sends) | tap | Sends pause with "Sending…" then the outcome. | ios.alerts.failure.pause-stop |
| ios.alerts.failure.stop | Alert page | Stop print `alertStop` | tap | Opens the Stop confirmation; sends nothing until confirmed. | ios.alerts.failure.pause-stop |
| ios.alerts.failure.skip | Alert page | Skip that object `alertSkip` | tap | Closes the page and opens the printer's skip-object plate map. | ios.alerts.failure.pause-stop |
| ios.alerts.failure.live | Alert page | Live camera `alertLive` | tap | Opens the full-screen camera. | ios.alerts.failure.pause-stop |
| ios.alerts.failure.itsfine | Alert page | It's fine / Dismiss `alertItsFine` | tap | Turns that check off for this print, closes the page and lists it in the bell with an Undo. | ios.alerts.failure.itsfine |
| ios.console.close | Console | Close (X), no id | tap | Closes the Console sheet. | ios.console.ui |
| ios.console.printer | Console | Printer picker (only with several consoles), no id | tap | Switches the console to that printer. | ios.console.ui |
| ios.console.clear | Console | "Clear" in the console header, no id | tap | Empties the shown lines; older printer log lines stay hidden. | ios.console.ui |
| ios.console.quick | Console | Quick command buttons `quick-G28`, `quick-M220 S100`, `quick-M112`, `quick-STATUS`, `quick-GET_POSITION`, `quick-QUERY_ENDSTOPS`, `quick-FIRMWARE_RESTART` (sends) | tap | Sends that command through the hub's safety checks; M112 and FIRMWARE_RESTART are red and ask first during a print. | ios.console.ui |
| ios.console.suggest | Console | Command suggestion chip `suggest-<name>` | tap | Puts that command name and a space in the field; nothing is sent. | ios.console.ui |
| ios.console.recent | Console | Recent command chip `recent-<line>` | tap | Puts that earlier command in the field; nothing is sent. | ios.console.ui |
| ios.console.field | Console | G-code field `consoleField` | type | Takes G-code or a macro name; the keyboard return sends it. | ios.console.ui |
| ios.console.send | Console | Send arrow `consoleSend` (sends) | tap | Sends the typed line, clears the field and adds the line and the printer's reply to the log. | ios.console.ui |
| ios.console.approval | Console | Approval sheet `approvalApprove`, `approvalCancel` | tap | A command that needs approval waits on the sheet; Do it sends it once, Cancel drops it. | ios.printerpage.approval |
| ios.console.log.copy | Console | Reply text in the log, no id | long press | Lets you select and copy the reply. | ios.console.ui |
| ios.picture.tile.open | Any picture tile | Model render or camera still `filePicture` | tap | Opens the picture full screen; where a 3D model is known, opens the 3D model viewer instead. | ios.picture.tile |
| ios.picture.tile.why | Any picture tile | "i" on a tile with no picture `filePictureWhy` | tap | Shows the reason there is no picture. | ios.picture.tile |
| ios.picture.tile.whylong | Any picture tile | Tile with no picture | long press | Shows the same reason in a popover `filePictureWhyText`. | ios.picture.tile |
| ios.picture.viewer.close | Picture viewer | Close (X) `pictureViewerClose` | tap | Closes the full-screen picture. | ios.picture.viewer |
| ios.picture.viewer.pinch | Picture viewer | The picture `pictureViewerImage` | pinch | Zooms in up to five times the fitted size, where the fingers are, and back out (shared engine, AppDesign `ZoomablePhotos.swift`). | ios.picture.viewer |
| ios.picture.viewer.double | Picture viewer | The picture `pictureViewerImage` | double tap | Zooms in to 2.5x on the tapped spot, or back to fit if already zoomed. | ios.picture.viewer |
| ios.picture.viewer.pan | Picture viewer | The picture while zoomed | drag | Moves around the zoomed picture. | ios.picture.viewer |
| ios.picture.viewer.pull | Picture viewer | The picture at fit size | drag down | Only at fit size: pulling more than a short distance closes it; a shorter pull springs back. A zoomed picture pans instead. | ios.picture.viewer |
| ios.picture.viewer.rotate | Picture viewer | Turning the phone to landscape on a hero picture | rotate | Opens the picture full screen in landscape; turning back to portrait closes one opened this way. | ios.picture.viewer |
| ios.picture.viewer.live | Picture viewer | Live camera opened from a camera tile | look | Keeps updating the picture live while it is open. | ios.picture.viewer |
| ios.pairing.close | Add printer | Close (X) `pairClose` | tap | Closes the flow; it is hidden on the final "on your Floor" screen. | ios.pairing.finish |
| ios.pairing.back | Add printer | Back arrow `pairBack` | tap | Returns to the previous step; it is hidden while pairing, after pairing and on a failure. | ios.pairing.finish |
| ios.pairing.scanning | Add printer | "Looking on your Wi-Fi…" screen `scanning` | look | Shows a radar while the hub looks, then moves to the found list. | ios.pairing.find |
| ios.pairing.found | Add printer | Found printer card `found-<host>` | tap | Starts pairing with that printer; an already-added printer is greyed and cannot be tapped. | ios.pairing.find |
| ios.pairing.enterip | Add printer | "Enter IP address" `enterIPButton` | tap | Shows the printer address step. | ios.pairing.find |
| ios.pairing.notlisted | Add printer | "My printer isn't listed" `notListedButton` | tap | Shows the brand grid. | ios.pairing.find |
| ios.pairing.ip.next | Add printer | Address field `manualHostField` and "Next" `manualHostNext` | type | Takes the address and goes to the brand grid; an empty address or one with spaces shows a red hint. | ios.pairing.find |
| ios.pairing.brand | Add printer | Brand tile `brand-<id>` | tap | Shows that brand's models. | ios.pairing.details |
| ios.pairing.model | Add printer | Model tile `model-<id>` | tap | Picks the model and goes to the Bambu choice or the pairing steps. | ios.pairing.details |
| ios.pairing.bambu.watch | Add printer | "Watch only" `bambuWatch` | tap | Pairs a Bambu for status and camera only, with no controls. | ios.pairing.bambu |
| ios.pairing.bambu.full | Add printer | "Full control (LAN mode)" `bambuFull` | tap | Pairs a Bambu for control, which needs LAN Only and Developer Mode on. | ios.pairing.bambu |
| ios.pairing.fields | Add printer | Credential fields `field-<name>` (address, access code, serial) | type | Takes what that printer needs; the access code is capitalised. | ios.pairing.find |
| ios.pairing.pair | Add printer | "Pair" `pairButton` | tap | Checks the entries, then pairs with the printer and shows "Checking what this printer can do…"; missing entries show a red line `validation`. | ios.pairing.finish |
| ios.pairing.capability | Add printer | "Continue" `capabilityContinue` | tap | Moves from the "Paired" summary of Status, Camera, Files, Control to naming. | ios.pairing.details |
| ios.pairing.name | Add printer | Name field `nameField` | type | Sets the printer name; an empty name shows "Give it a name." | ios.pairing.details |
| ios.pairing.colour | Add printer | Colour swatch ("Colour <hex>"), no id | tap | Picks that colour for the printer, shown with a ring. | ios.pairing.details |
| ios.pairing.naming.done | Add printer | "Done" `namingDone` | tap | Saves the name and colour and shows the "on your Floor" screen. | ios.pairing.details |
| ios.pairing.finished | Add printer | "Back to the Floor" `pairingFinished` | tap | Adds the printer to the list and closes the flow. | ios.pairing.finish |
| ios.pairing.failed.retry | Add printer | "Try again" on "That didn't work" `tryAgain` | tap | Returns to the previous step with the reason `failureReason` still visible above. | ios.pairing.finish |
| ios.colourmap.row | Colours sheet | Colour row `colourRow-<tool>` | tap | Opens or closes the list of heads or trays for that colour. | ios.colourmap.sheet |
| ios.colourmap.pick | Colours sheet | Head or tray option `colourHead-<tool>-<n>` | tap | Chooses that head or tray for the colour and closes the list; a tray that cannot be used is greyed and disabled. | ios.colourmap.sheet |
| ios.colourmap.start | Colours sheet | "Start printing" `colourMapStart` (sends) | tap | Sends the print start with the chosen mapping and closes the sheet; it stays off until every colour has a head or tray, and a refusal shows in red `colourMapProblem`. | ios.colourmap.sheet |
| ios.colourmap.tray.mismatch | Colours sheet | "These colours don't match" alert, "Use these colours" (sends) | tap | Starts the print anyway with the mismatched tray colours. | ios.colourmap.sheet |
| ios.colourmap.tray.mismatch.cancel | Colours sheet | "These colours don't match" alert, Cancel | tap | Closes the alert and starts nothing. | ios.colourmap.sheet |
| ios.colourmap.useanyway | Colours sheet | "Use this colour anyway" `colourMapUseAnyway` (sends) | tap | After a colour refusal, starts the print with that tray regardless. | ios.colourmap.sheet |
| ios.colourmap.cancel | Colours sheet | Cancel, no id | tap | Closes the sheet and starts nothing. | ios.colourmap.sheet |
| ios.colourmap.picture | Colours sheet | Model picture at the top | tap | Opens the picture full screen. | ios.colourmap.sheet |
| ios.bedmesh.view | Bed | View picker `bedMeshViewPicker` | tap | Switches between the 3D surface and the flat map. | ios.bedmesh.view |
| ios.bedmesh.surface.gestures | Bed | 3D surface `bedMeshScene` | drag | One finger turns the bed, pinch zooms, two fingers move it, double tap puts it back. | ios.bedmesh.view |
| ios.bedmesh.map.pick | Bed | Flat map `bedMeshMap` | tap | Shows the height at the tapped point `bedMeshPickReadout` and rings the point. | ios.bedmesh.view |
| ios.bedmesh.source | Bed | Surface picker `bedMeshSourcePicker` (only when probed points exist) | tap | Switches between the smoothed surface and the probed points only. | ios.bedmesh.view |
| ios.bedmesh.points | Bed | "Show the measured points" `bedMeshShowPoints` | tap | Shows or hides the probe points; it is off while comparing. | ios.bedmesh.view |
| ios.bedmesh.tilt | Bed | "Remove tilt" `bedMeshRemoveTilt` | tap | Takes away the bed's overall lean to show its own shape. | ios.bedmesh.view |
| ios.bedmesh.height | Bed | Height scale slider `bedMeshHeightScale` (3D view only) | drag | Exaggerates the 3D heights from a quarter to four times and updates the "heights drawn x real" words. | ios.bedmesh.view |
| ios.bedmesh.compare | Bed | "Compare with an earlier print's bed" `bedMeshCompareMenu` | tap | Lists earlier prints that recorded a mesh in a dialog; with none, says "No earlier meshes are recorded". | ios.bedmesh.view |
| ios.bedmesh.compare.pick | Bed | Dialog entry for an earlier print, no id | tap | Shows the change between that bed and today's, or a plain reason it cannot be compared. | ios.bedmesh.view |
| ios.bedmesh.compare.cancel | Bed | Dialog Cancel | tap | Closes the list. | ios.bedmesh.view |
| ios.bedmesh.compare.stop | Bed | "Stop" `bedMeshStopCompare` | tap | Returns to today's bed only. | ios.bedmesh.view |
| ios.bedmesh.none | Bed | "No bed mesh" card `bedMeshNone` | look | Explains the printer has not measured its bed or the hub is not connected. | ios.bedmesh.view |
| ios.printerpage.open.card | Printer page | Printer card or row elsewhere that opens this page (navigation in), or the Printers tab itself when there is one printer | tap | Opens that printer's page on the Now section with its name, state pill, "Updated" ticker and network words (Home Wi-Fi / Away). | ios.printerpage.open |
| ios.printerpage.reconnecting | Printer page | Spinner while the printer is not yet in the store `printerPageReconnecting` | look | Shows a spinner, not an error, for up to 8 seconds while the printer loads. | ios.printerpage.open |
| ios.printerpage.notfound | Printer page | "Printer not found" card (no button) | look | After the printer stays missing for 8 s with the hub answering, shows "Printer not found. It may have been removed." | ios.printerpage.open |
| ios.printerpage.back | Printer page | Back chip in the top bar `printerPageBack` | tap | Returns to the screen the page was pushed from (not shown when the page is the single-printer Printers tab). | ios.printerpage.open |
| ios.printerpage.bell | Printer page | Bell in the top bar (no id; shows unread count) | tap | Opens the Alerts sheet over the page. | ios.printerpage.open |
| ios.printerpage.appsettings | Printer page | Gear in the top bar (no id) | tap | Opens the app Settings sheet over the page. | ios.printerpage.open |
| ios.printerpage.status.row | Printer page | State pill, "Updated N s ago" dot and network label `pageNetwork` | look | Shows Ready / On track / Paused / Needs you / Check needed / Offline, a ticking freshness time, and Home Wi-Fi or Away. | ios.printerpage.open |
| ios.printerpage.jump | Printer page | Jump bar buttons Now / Control / Filament / More `jump-now` `jump-control` `jump-filament` `jump-more` | tap | Scrolls to that section and highlights it; scrolling by hand moves the highlight to the section in view. | ios.printerpage.open |
| ios.printerpage.now.needsyou.none | Printer page | "Nothing needs you on this printer" strip `nothingNeedsYou` | look | Shows the green strip when the hub has no cards for this printer. | ios.printerpage.now |
| ios.printerpage.now.cards | Printer page | Hub action cards at the top of Now (each button `cardButton-<action>`, also `openFailureAlert`) (sends) | tap | Each card button runs its hub action (Resume, Restart, Load filament, Mark dealt with and so on) or opens its camera or alert, showing "Sending…" then the result; a stop asks to confirm first. | ios.printerpage.now |
| ios.printerpage.now.cards.old | Printer page | Needs-you row from an older hub (`needsYou-<id>`, `needsYouResume-<id>`, `needsYouCamera-<id>`, `needsYouRestart-<id>`, `needsYouRestartReheat-<id>`, `needsYouDealtWith-<id>`, `needsYouPlanResume-<id>`, `needsYouClear-<id>`, `needsYouRetry-<id>`, `needsYouDismiss-<id>`) (sends) | tap | Each button does what it says (resume, restart, restart and reheat, open camera, mark dealt with, plan a resume sheet, clear, retry, dismiss) for that printer. | ios.printerpage.now |
| ios.printerpage.now.model.open | Printer page | Model picture on the print card (label "Model being printed. See this print") | tap | Opens "This print" for the file now printing. | ios.printerpage.now |
| ios.printerpage.now.camera.open | Printer page | Live camera thumbnail on the print card `nowCamera` | tap | Opens the full-screen camera on live view for the first camera. | ios.printerpage.now.camera |
| ios.printerpage.now.stats | Printer page | Four stats (done, layer, left, finishes) | look | Shows percent done, layer x / y, time left and finish clock time for the running job. | ios.printerpage.now |
| ios.printerpage.now.timeline | Printer page | Flagged timeline "Drag to rewind the camera" `nowTimeline` `flagTimeline` | drag | Dragging along the timeline shows the recorded camera frame for that moment in the camera thumbnail; flags show as ticks. | ios.printerpage.now.camera |
| ios.printerpage.now.layers.open | Printer page | Live layers row, Open button `printerLiveLayers` | tap | Opens the layer viewer following the print; while the hub is still fetching the G-code shows a spinner `printerLiveLayersComing`, and a print with no layers hides the row. | ios.printerpage.now |
| ios.printerpage.now.idle | Printer page | Idle card ("Nothing printing" / "Not reachable") with last-print line | look | Says Nothing printing (or Not reachable if offline) plus how the last print ended. | ios.printerpage.now |
| ios.printerpage.now.printsomething | Printer page | Print something button `pagePrintSomething` | tap | Switches to the Make tab. Hidden when the printer is offline. | ios.printerpage.now |
| ios.printerpage.now.camera.live | Printer page | Live camera card, pill "Live and playback" (label "Open camera <name>") | tap | Opens the full-screen camera on live view; hidden when the printer is offline. | ios.printerpage.now.camera |
| ios.printerpage.now.camera.lastshot | Printer page | Last print picture card `lastPrintShot` | tap | While idle with a finished print, shows its final frame and opens the camera on that print's recording. | ios.printerpage.now.camera |
| ios.printerpage.now.camera.golive | Printer page | "Live" pill on the last-print card `cameraCardLive` | tap | Swaps the card to the live camera until a newer print finishes. | ios.printerpage.now.camera |
| ios.printerpage.pinned.pause | Printer page | Pinned bar Pause / Resume button `barPause` `barResume` (sends) | tap | Sends pause (or resume when paused), shows "Sending…", then Done, Refused or Can't tell; offline hub shows a not-connected toast; a hub approval card may appear. | ios.printerpage.pinned |
| ios.printerpage.pinned.stop | Printer page | Pinned bar Stop button `barStop` (sends) | tap | Asks "Stop this print?" naming what is lost; "Stop print" sends the stop, "Keep printing" sends nothing. | ios.printerpage.pinned |
| ios.printerpage.pinned.light | Printer page | Pinned bar Light button `barLight` (sends) | tap | Toggles the printer light on or off. | ios.printerpage.pinned |
| ios.printerpage.pinned.ending | Printer page | Result strip under the pinned bar `sendEnding`, buttons `endingOpenCamera` `endingAskAgain` | tap | After a send that could not be confirmed, "Open camera" opens the camera and "Ask the printer again" re-reads state without sending a second command. | ios.printerpage.pinned |
| ios.printerpage.pinned.stopconfirm.notification | Printer page | Stop confirm opened by a notification's Stop action | look | Tapping Stop on a print notification opens the app at the "Stop this print?" confirm and never stops directly. | ios.printerpage.pinned |
| ios.printerpage.control.banner | Printer page | Command result banner `commandBanner` | look | After any control change shows a green Sent/Set message or a red/amber refusal, and disappears after a few seconds. | ios.printerpage.control.print |
| ios.printerpage.control.watchonly | Printer page | "Paired for status and camera only" note `watchOnlyNote` | look | A watch-only printer shows this note and no controls. | ios.printerpage.control.print |
| ios.printerpage.control.print.pause | Printer page | Print card Pause / Resume buttons (idle-state card only) `pauseButton` `resumeButton` (sends) | tap | Sends pause or resume for the printer when it can. | ios.printerpage.control.print |
| ios.printerpage.control.print.cancel | Printer page | Print card Cancel button `stopButton` (sends) | tap | Asks "Stop this print?" and sends stop only on "Stop print". | ios.printerpage.control.print |
| ios.printerpage.control.emergency | Printer page | Emergency stop button (Print card when idle, or "Stop now" row while printing) `emergencyStop` (sends) | tap | First tap shows "Emergency stop?" in the app at once; "Stop everything now" sends M112 straight away with no approval card; Cancel sends nothing. Not offered on Bambu; the printer needs a restart afterwards. | ios.printerpage.control.print |
| ios.printerpage.control.speed.slider | Printer page | Print speed slider `speedSlider` and Apply button `applySpeed` (sends) | drag | Slider moves the target 50 to 250 percent; Apply sends it, shows the live reading `speedLive`, and above 150 percent the hub asks first. | ios.printerpage.control.speed-flow |
| ios.printerpage.control.speed.bambu | Printer page | Bambu speed levels Silent / Standard / Sport / Ludicrous `speedLevel-<name>` (sends) | tap | Sends that level; the current level is disabled and Ludicrous asks first. | ios.printerpage.control.speed-flow |
| ios.printerpage.control.flow | Printer page | Flow slider `flowSlider` and Apply `applyFlow` (sends) | drag | Slider sets 80 to 120 percent; Apply sends it while printing. | ios.printerpage.control.speed-flow |
| ios.printerpage.control.zoffset.step | Printer page | Z offset step picker 0.01 / 0.05 mm `zOffsetStep` | tap | Chooses the step size used by Closer and Further. | ios.printerpage.control.speed-flow |
| ios.printerpage.control.zoffset.adjust | Printer page | Z offset Closer `zOffsetCloser` and Further `zOffsetFurther` (sends) | tap | Sends SET_GCODE_OFFSET Z_ADJUST by the chosen step and updates "Offset now" `zOffsetLive`. | ios.printerpage.control.speed-flow |
| ios.printerpage.control.zoffset.save | Printer page | "Keep this offset for future prints" `zOffsetSave` (sends) | tap | Sends the printer's save-offset command; during a print the hub asks first. | ios.printerpage.control.speed-flow |
| ios.printerpage.control.heat.row | Printer page | Temperature rows Nozzle / Head n / Bed `nozzleRow` `nozzleRow-<i>` `bedRow` | tap | Opens the temperature sheet for that heater. | ios.printerpage.control.heat |
| ios.printerpage.control.heat.chamber | Printer page | Chamber row (read only) `chamberRow` | look | Shows chamber temperature; not tappable. | ios.printerpage.control.heat |
| ios.printerpage.control.heat.preset | Printer page | Material presets and Cool `preset-<name>` `preset-cool` (sends) | tap | Heats every nozzle and the bed for that material, or cools both; only offered when nothing is printing. | ios.printerpage.control.heat |
| ios.printerpage.control.temp.slider | Printer page | Temperature sheet slider `tempSlider`, minus and plus buttons ("Five degrees cooler/hotter") | drag | Moves the target in 5 degree steps; during a print the bed slider stops at 50. | ios.printerpage.control.heat |
| ios.printerpage.control.temp.set | Printer page | Temperature sheet "Set n°" `tempSet` (sends) | tap | Sends the target and closes; a bed value of 1 to 49 is refused while printing. | ios.printerpage.control.heat |
| ios.printerpage.control.temp.off | Printer page | Temperature sheet Off `tempOff` (sends) | tap | Sends target 0; for the bed during a print asks "Turn the bed off while it prints?" first (Turn the bed off / Keep it at n°). | ios.printerpage.control.heat |
| ios.printerpage.control.fans | Printer page | Fan sliders `fan-<name>` (sends) | drag | Releasing the slider sends that fan's percent; read-only fans show "read only". | ios.printerpage.control.heat |
| ios.printerpage.control.light | Printer page | Light card On `lightOn`, Off `lightOff`, Flash `lightFlash` (Bambu) (sends) | tap | Sends light on, off or flashing and updates the "light is on/off" line `lightState`. | ios.printerpage.control.heat |
| ios.printerpage.control.skip.choose | Printer page | Skip an object row, Choose button `chooseSkip` `liveSkipObjects` | tap | Opens the plate map sheet; offered while printing when the file names objects (always on Bambu). | ios.printerpage.control.move |
| ios.printerpage.control.lock.unlockone | Printer page | Locked row "Move, home, extrude: locked", Unlock one `unlockOne` `lockRow` | tap | Opens the "Unlock one command" sheet. | ios.printerpage.control.lock |
| ios.printerpage.control.lock.pick | Printer page | Unlock sheet command rows `unlockPick-<name>` | tap | Selects one command (Home all, Raise head, Extrude, Restart) and shows its promise text. | ios.printerpage.control.lock |
| ios.printerpage.control.lock.confirm | Printer page | Unlock sheet "Unlock this once" `unlockThisOnce` and Cancel | tap | Unlock arms that one command and closes the sheet; Cancel closes with nothing unlocked; Unlock is disabled until one is picked. | ios.printerpage.control.lock |
| ios.printerpage.control.lock.send | Printer page | Unlocked row "Send it" `sendUnlocked` (sends) | tap | Sends the unlocked command once and locks again. | ios.printerpage.control.lock |
| ios.printerpage.control.lock.relock | Printer page | Unlocked row "Lock" `relock` | tap | Locks again without sending anything; it also relocks itself after 15 minutes. | ios.printerpage.control.lock |
| ios.printerpage.control.move.jog | Printer page | Movement card arrows `jogY+` `jogY-` `jogX+` `jogX-` `jogZ+` `jogZ-` (sends) | tap | Moves that axis by the chosen step; only when idle, otherwise the card says "Only available when the printer is idle". | ios.printerpage.control.move |
| ios.printerpage.control.move.steps | Printer page | Movement XY step and Z step pickers (1/10/50 mm, 0.1/1/10) | tap | Chooses the distance used by the arrows. | ios.printerpage.control.move |
| ios.printerpage.control.move.home | Printer page | Home XY, Home Z house buttons and "Home all" `homeAll` (sends) | tap | Sends the home command for those axes. | ios.printerpage.control.move |
| ios.printerpage.control.extrude.buttons | Printer page | Extrusion buttons -1 mm `extrude-1`, -5 mm `extrude-5`, +n mm `extrude<n>` (sends) | tap | Extrudes or retracts that length at the chosen speed; only when idle. | ios.printerpage.control.move |
| ios.printerpage.control.extrude.settings | Printer page | Extrusion length slider and speed picker (1/3/5/10 mm/s) | drag | Sets the length and speed the buttons use. | ios.printerpage.control.move |
| ios.printerpage.control.calibrate | Printer page | Calibration card QGL / Bed mesh buttons `calibrate-qgl` `calibrate-bed_mesh` (sends) | tap | Asks "Run <name>?" (printer will home and move across the bed); Run sends it, Cancel does not. | ios.printerpage.control.move |
| ios.printerpage.approval.card | Printer page | Hub approval sheet "Needs your OK" `approvalTitle`, Do it `approvalApprove`, Cancel `approvalCancel` (sends) | tap | Shows what happens and why it is risky; Do it sends the command with the approval, Cancel sends nothing and shows "Cancelled. Nothing was sent." | ios.printerpage.approval |
| ios.printerpage.control.busy | Printer page | Whole Control section while a command is in flight | look | Controls are disabled until the printer answers, so a second command cannot be sent. | ios.printerpage.control.print |
| ios.printerpage.filament.slots | Printer page | Slot rows `slot-<id>` with colour, material, percent left and state chip | look | Shows each slot's colour, name, percent left and Printing from this / Loaded / Low / Nothing loaded. | ios.printerpage.filament.slots |
| ios.printerpage.filament.slot.load | Printer page | Slot Load `slotLoad-<id>` (sends) | tap | Sends LOAD_FILAMENT for that slot; disabled for the slot in use while printing, open on all slots in a run-out pause. | ios.printerpage.filament.slots |
| ios.printerpage.filament.slot.retract | Printer page | Slot Retract `slotRetract-<id>` (sends) | tap | Sends UNLOAD_FILAMENT for that slot; disabled for the slot in use while printing. | ios.printerpage.filament.slots |
| ios.printerpage.filament.printtools | Printer page | PrintTools card (a multi-tool Bambu such as the H3C; none on a Klipper printer) `printToolsCard` | look | Shows each head's colour, in the head or docked, temperature, nozzle size and purpose; not tappable. | ios.printerpage.filament.slots |
| ios.printerpage.filament.reel.correct | Printer page | "Filament left" rows (Add one / Track it) | tap | Opens the reel sheet for that slot to add the loaded reel or correct what is left. | ios.printerpage.filament.reel |
| ios.printerpage.filament.reel.weight | Printer page | Reel sheet "Filament left" weight field and "Save this weight" | type | Saves the weighed grams as the reel's remaining filament and closes the sheet via refresh. | ios.printerpage.filament.reel |
| ios.printerpage.filament.reel.add | Printer page | Reel sheet material field, starting weight field and "Add this reel" | type | Creates a tracked reel for the slot (assumes 1 kg if no weight is given). | ios.printerpage.filament.reel |
| ios.printerpage.filament.reel.close | Printer page | Reel sheet Close button | tap | Closes the sheet without saving. | ios.printerpage.filament.reel |
| ios.printerpage.filament.spoolman | Printer page | Spoolman spools `spoolmanSpools`, "Make a preset" / "Update the preset" `spoolMakePreset-<id>` | tap | Makes or updates a slicer preset from that spool and shows "Made ... It is in My presets" `spoolPresetMade-<id>` or the failure `spoolPresetFailed-<id>`; ineligible spools say why. | ios.printerpage.filament.slots |
| ios.printerpage.more.files | Printer page | More row "Files on this printer" `openFiles` | tap | Opens the printer's Files sheet. | ios.printerpage.more |
| ios.printerpage.more.bedmesh | Printer page | More row "Bed mesh" `openBedMesh` | tap | Opens the bed mesh screen. | ios.printerpage.more |
| ios.printerpage.more.calibration | Printer page | More row "Calibration" `more-calibration` | tap | Opens the Calibration sheet with the Orca calibration tests; locked and not tappable while printing. | ios.printerpage.more |
| ios.printerpage.more.macros | Printer page | More row "Macros" `openPrinterSource` | tap | Opens the printer's macro and config source screen. | ios.printerpage.more |
| ios.printerpage.more.console | Printer page | More row "Console" `openConsole` | tap | Opens the G-code console. | ios.printerpage.more |
| ios.printerpage.more.charts | Printer page | More row "Charts" `more-charts` | tap | Opens the Charts sheet with status, temperature graph and analytics. | ios.printerpage.more |
| ios.printerpage.more.config | Printer page | More row "Config" `more-config` | tap | Opens the Config sheet with the printer panels (view only while printing). | ios.printerpage.more |
| ios.printerpage.more.ask | Printer page | More row "Ask about this printer" `askAboutPrinter` | tap | Opens a chat about this printer with its state attached. | ios.printerpage.more |
| ios.printerpage.more.settings | Printer page | More row "Printer settings" `openPrinterSettings` | tap | Opens the printer settings sheet. | ios.printerpage.more |
| ios.printerpage.more.remove | Printer page | More row "Remove this printer" `removePrinterButton` | tap | Opens the Remove printer sheet. | ios.printerpage.more |
| ios.printerpage.more.sheet.close | Printer page | Close button on the Calibration / Charts / Config sheets | tap | Closes the sheet and returns to the page. | ios.printerpage.more |
| ios.printerpage.charts.status | Printer page | Charts sheet Status card `statusSection`, ETA `etaValue`, firmware `printerFirmware`, notes `printerNote-<id>` | look | Shows progress, ETA and its basis, temperatures, fans, firmware and any standing printer notes. | ios.printerpage.more |
| ios.printerpage.charts.retry | Printer page | Note button "Try the controls again" `retryControls` (sends) | tap | Asks the hub to retry the printer's controls and shows `retryControlsProblem` in red if it still fails. | ios.printerpage.more |
| ios.printerpage.charts.graph | Printer page | Temperature graph `tempGraph` | look | Draws the last ten minutes of nozzle and bed temperatures, or "Collecting readings…" until data arrives. | ios.printerpage.more |
| ios.printerpage.charts.analytics | Printer page | Analytics charts (speed, ETA drift `etaDrift`) | look | Shows speed and ETA charts for the running print. | ios.printerpage.more |
| ios.printerpage.config.graph | Printer page | Config sheet temperature graph card | look | Shows the temperature graph for printers that can report temperatures. | ios.printerpage.config |
| ios.printerpage.config.bedmesh.open | Printer page | Config sheet bed mesh card, "3D view" `openBedMesh3D` and preview `bedMeshPreview` | tap | Opens the 3D bed mesh screen; empty state `bedMeshCardEmpty` says the bed has not been measured. | ios.printerpage.config |
| ios.printerpage.config.bedmesh.load | Printer page | Saved mesh "Load" `loadMesh-<name>` (sends) | tap | Loads that saved mesh on the printer when idle; the loaded one shows a Loaded pill. | ios.printerpage.config |
| ios.printerpage.config.bedmesh.measure | Printer page | "Measure the bed again" `measureBedMesh` (sends) | tap | Asks "Measure the bed?" (will heat, home, probe); Measure sends the calibrate, Cancel does not; offered only when idle. | ios.printerpage.config |
| ios.printerpage.config.files.all | Printer page | Files card "All files" `openAllFiles` | tap | Opens the full Files sheet. | ios.printerpage.config |
| ios.printerpage.config.files.layers | Printer page | File row layers icon `fileLayers-<name>` | tap | Opens the layer viewer for that file. | ios.printerpage.config |
| ios.printerpage.config.files.print | Printer page | File row play icon `printFile-<name>` (sends) | tap | Asks "Print <file>?"; Print starts it (asking for a colour mapping first on multi-colour files), Cancel does nothing; hidden while printing or when the printer cannot start. | ios.printerpage.config |
| ios.printerpage.config.files.delete | Printer page | File row trash icon `deleteFile-<name>` (sends) | tap | Asks "Delete <file>?" saying it cannot be undone from here; "Delete from <printer>" removes it and refreshes the list, "Keep it" does nothing. | ios.printerpage.config |
| ios.printerpage.config.files.colourmap | Printer page | Colour mapping sheet before a multi-colour print (sends) | tap | Lets the maker map file colours to printer heads, then starts the print or shows why it could not. | ios.printerpage.config |
| ios.printerpage.config.macros.run | Printer page | Macro chips `macro-<name>` (sends) | tap | Runs the macro; a macro the hub has not checked (or any off the safe list during a print) asks "Run <name>?" with "Run on <printer>" / Cancel first. | ios.printerpage.config |
| ios.printerpage.config.macros.showall | Printer page | "Show all macros" / "Show fewer" `macrosShowAll` | tap | Expands or collapses the macro groups. | ios.printerpage.config |
| ios.printerpage.config.macros.console | Printer page | Macros card Console `openConsoleFromMacros` | tap | Closes the Config sheet and opens the console. | ios.printerpage.config |
| ios.printerpage.config.macros.source | Printer page | "Read what each macro does" `openMacroSource` | tap | Closes the Config sheet and opens the macro source screen. | ios.printerpage.config |
| ios.printerpage.config.macros.empty | Printer page | "does not list its commands" note `macrosNoCatalog` | look | Says there are no macro buttons for this printer and the console sends any command. | ios.printerpage.config |
| ios.printerpage.config.system.endstops | Printer page | System card "Check endstops" `checkEndstops` | tap | Reads the endstops (idle, not Bambu) and shows the result line or a warning. | ios.printerpage.config |
| ios.printerpage.config.system.save | Printer page | "Save changed settings and restart" `saveConfig` (sends) | tap | Asks "Save settings and restart?"; "Save and restart" sends SAVE_CONFIG, Cancel does nothing; while printing shows an explanatory note instead of a button. | ios.printerpage.config |
| ios.printerpage.config.system.read | Printer page | System card rows (firmware, computer, boards, lifetime, input shaper, updates, power) | look | Shows the printer's own system report, or "Not reported". | ios.printerpage.config |
| ios.printerpage.calibration.entry | Printer page | Calibration card `printerCalibrate` (and `calibrationFilament`, `calibrationTest-<id>`) | tap | Opens the Orca calibration screen listing which tests this Mac can make; nothing prints until queued and started elsewhere. | ios.printerpage.more |
| ios.printerpage.settings.fields | Printer settings | Name `settingsName`, Address `settingsHost`, Camera port `settingsCameraPort`, Serial `settingsSerial`, Access code `settingsAccessCode` (Bambu only) | type | Edits the printer's details; blank secret fields keep the saved ones. | ios.printerpage.settings |
| ios.printerpage.settings.colour | Printer settings | Colour dots (label "Colour <hex>") | tap | Picks that colour, ringed when selected. | ios.printerpage.settings |
| ios.printerpage.settings.apply | Printer settings | "Apply and reconnect" `applyReconnect` | tap | Saves only the changed fields to the hub, reconnects and closes; a failure shows its message in red and stays open. | ios.printerpage.settings |
| ios.printerpage.settings.close | Printer settings | Close button (top left) | tap | Closes without saving. | ios.printerpage.settings |
| ios.printerpage.settings.status | Printer settings | Connection card | look | Says "Connected through the hub" or "Not connected". | ios.printerpage.settings |
| ios.printerpage.remove.keephistory | Remove printer | "Keep history" switch `keepHistoryToggle` | tap | Moves recordings and print history between "Will be deleted" and "Will be kept". | ios.printerpage.remove |
| ios.printerpage.remove.confirm | Remove printer | "Remove printer" button `confirmRemoveButton` | tap | Deletes the printer (and history if not kept), closes the sheet and leaves the page; disabled until the recording count has loaded; a failure shows its message. | ios.printerpage.remove |
| ios.printerpage.remove.cancel | Remove printer | Cancel button | tap | Closes the sheet and removes nothing. | ios.printerpage.remove |
| ios.printerpage.remove.plan | Remove printer | "Will be deleted" and "Will be kept" lists | look | Spells out pairing details, recordings and print history with real counts before anything is deleted. | ios.printerpage.remove |
| ios.objectskip.sheet.open | Skip an object | Plate map sheet (from Choose, or from a notification's skip request) `skipObjectSheet` | look | Shows the plate with numbered dots, "Tap the one to stop printing", and the live camera; more than the simple limit of objects opens the full skip screen instead. | ios.objectskip.full |
| ios.objectskip.sheet.pick | Skip an object | Plate dots `plateObject-<n>` | tap | Selects that object (ringed, shows its card with position words such as "front left"); already skipped dots are disabled. | ios.objectskip.full |
| ios.objectskip.sheet.skip | Skip an object | "Skip <name>" button `skipThisOne` (sends) | tap | Sends exclude_object for the chosen object and closes; disabled with nothing picked or when it is the last object, with a warning that it would end the print. | ios.objectskip.full |
| ios.objectskip.sheet.cancel | Skip an object | Cancel `skipCancel` | tap | Closes with nothing skipped. | ios.objectskip.full |
| ios.objectskip.sheet.states | Skip an object | Loading, "file does not name its objects" and load-failure messages | look | Shows a spinner while loading, then a plain message when there is nothing to pick or the objects cannot be read. | ios.objectskip.full |
| ios.objectskip.full.map.tap | Skip objects | Plate map canvas `bedMap` | tap | Tapping an object toggles it in the selection and scrolls its list row into view. | ios.objectskip.full |
| ios.objectskip.full.map.zoom | Skip objects | Plate map pinch and double tap | pinch | Pinch zooms the plate around the fingers; double tap zooms in to 3 times or back to the whole plate. | ios.objectskip.full |
| ios.objectskip.full.map.pan | Skip objects | Plate map pan | drag | Moves the zoomed plate, clamped to its edges. | ios.objectskip.full |
| ios.objectskip.full.map.buttons | Skip objects | Zoom out `mapZoomOut`, Zoom in `mapZoomIn`, Show the whole plate `mapZoomReset` | tap | Zooms by steps or resets the view; reset is disabled when already whole. | ios.objectskip.full |
| ios.objectskip.full.map.expand | Skip objects | Open the map full screen `mapExpand` | tap | Opens the map full screen `skipMapExpanded`; turning the phone sideways also opens it. | ios.objectskip.full |
| ios.objectskip.full.map.close | Skip objects | Close the map `skipMapClose` | tap | Closes the full-screen map; turning the phone upright also closes it when rotation opened it. | ios.objectskip.full |
| ios.objectskip.full.search | Skip objects | Search field `objectSearch` (shown for more than 20 objects) and its clear button | type | Filters the list by number or name; "No object matches" shows when empty. | ios.objectskip.full |
| ios.objectskip.full.row | Skip objects | Object list rows `object-<name>` `objectList` | tap | Toggles the object in the selection and pans the map to show it; skipped rows are disabled and struck through. | ios.objectskip.full |
| ios.objectskip.full.clear | Skip objects | "Clear" button in the bottom bar | tap | Empties the selection. | ios.objectskip.full |
| ios.objectskip.full.skip | Skip objects | Skip n objects button `skipObjectsButton` (sends) | tap | Asks "Skip ...?" naming the objects and that it cannot be undone; "Skip" sends exclude_object and reloads, "Cancel" sends nothing; disabled when skipping would end the print `skipEndsPrintWarning`. | ios.objectskip.full |
| ios.objectskip.full.refresh | Skip objects | Pull to refresh | swipe down | Reloads the object list from the printer. | ios.objectskip.full |
| ios.objectskip.full.close | Skip objects | Close button (top left) | tap | Closes the screen. | ios.objectskip.full |
| ios.objectskip.full.empty | Skip objects | "No objects found" and "Can't load objects" cards | look | Explains that object skipping needs EXCLUDE_OBJECT in the slicer, or why the load failed; no button. | ios.objectskip.full |
| ios.objectskip.approval | Skip objects | Hub approval sheet for the skip (`approvalApprove`, `approvalCancel`) (sends) | tap | If the hub asks, Do it sends the skip and reloads the list, Cancel sends nothing. | ios.printerpage.approval |
| ios.camera.open | Camera | Full-screen camera (from page, cards, alerts, jobs) | look | Opens full screen with the camera name, printer state, a Close button and the live or recorded picture. | ios.camera.open |
| ios.camera.close | Camera | Close camera `closeCamera` | tap | Returns to the screen underneath. | ios.camera.open |
| ios.camera.switch | Camera | Camera switcher `cameraSwitcher` (shown with more than one camera) | tap | Swaps which camera is shown, each with its own picture and recording. | ios.camera.live |
| ios.camera.extra | Camera | Extra camera note `extraCameraNote` | look | An extra camera shows live only, with "This camera is for looking at; it is not recorded." | ios.camera.live |
| ios.camera.live.pace | Camera | Pace sentence under the live picture `cameraPace` | look | Over the relay says a new picture arrives about twice a second, not smooth video. | ios.camera.live |
| ios.camera.rotate | Camera | Camera screen turned sideways | look | The screen can rotate to landscape. | ios.camera.live |
| ios.playback.norecording | Camera | "Not recording yet" card `notRecording` | look | Shows the live picture plus a card explaining recordings start when a print starts. | ios.playback.states |
| ios.playback.failed.retry | Camera | "Can't load the recording" card, Try again | tap | Reloads the recording list; no button when asking again would fail the same way. | ios.playback.states |
| ios.playback.recording.picker | Camera | Recording picker menu `recordingPicker` | tap | Lists past recordings with outcome and switches the playback to the chosen print. | ios.playback.states |
| ios.playback.scrubber | Camera | Scrubber `scrubber` with flag ticks and layer axis | drag | Dragging shows preview thumbnails and the time and layer; lifting shows the full frame; the right edge is live. | ios.playback.scrub |
| ios.playback.step | Camera | Previous frame / Next frame buttons | tap | Moves one recorded frame back or forward. | ios.playback.scrub |
| ios.playback.backtolive | Camera | "Back to live" `backToLive` | tap | Returns to the live picture; shown only when not already live. | ios.playback.scrub |
| ios.playback.firstproblem | Camera | "First problem" `jumpFirstProblem` | tap | Jumps to the first flagged problem; disabled when the recording has none. | ios.playback.scrub |
| ios.playback.jumplayer | Camera | "Jump to layer" `jumpToLayer`, alert with Layer number field, Go and Cancel | tap | Asks for a layer number (showing the recorded range) and Go jumps to that layer's frame; disabled when no layer data. | ios.playback.scrub |
| ios.playback.flag | Camera | Flag rows in the Flags list | tap | Jumps to the moment of that flag; rows show layer, and "Cleared <time>" when it resolved. | ios.playback.scrub |
| ios.playback.info | Camera | Time, layer and state pills above the scrubber | look | Shows Now or the frame time, the layer, and Finished / Cancelled for ended frames. | ios.playback.states |
| ios.jobs.alerts-open | Jobs tab | Bell with unread count `alertsButton` | click | Opens the Alerts sheet; the badge shows the number of unread alerts for the workshop's printers. | ios.jobs.tab |
| ios.jobs.settings-open | Jobs tab | Gear `settingsButton` | click | Opens the Settings sheet. | ios.jobs.tab |
| ios.jobs.refresh | Jobs tab | The Jobs list (no id) | drag | Pulling down reloads printers, the queue and every printer's finished-print history. | ios.jobs.tab |
| ios.jobs.group-look | Jobs tab | One card per printer `jobsGroupCard-<id>` | look | Shows one card per printer in the Printers-tab order (SV08 Max, Snapmaker U1, Bambu), each with name, state pill, its Now row and its Next rows. | ios.jobs.tab |
| ios.jobs.group-empty | Jobs tab | "Nothing queued." / "Off. Nothing queued." `jobsGroupEmpty-<id>` | look | A printer with nothing running and nothing queued says so in words; an offline printer says "Off. Nothing queued." | ios.jobs.tab |
| ios.jobs.printer-reorder | Jobs tab | Printer grip in the card header (no id; probe `reorderHandle-<id>`) | drag | A tap says "Hold, then drag to reposition". Press, hold and drag the grip onto another printer's card; the dragged printer takes that place and the order stays the same on the Printers tab. | ios.jobs.tab |
| ios.jobs.printer-order-retry | Jobs tab | "Try again" under the order-not-saved notice `printerOrderRetry` | click | Re-saves the new printer order to the Mac; the notice goes when it saves. | ios.jobs.tab |
| ios.jobs.queue-notice | Jobs tab | Red notice card `queueNotice` | look | A refusal from the queue (e.g. a model no longer in the Library) is shown in plain words at the top of the list. | ios.jobs.tab |
| ios.jobs.queue-unavailable | Jobs tab | "The queue isn't available" card `queueUnavailable` | look | When the hub cannot serve the queue the card says why instead of an empty list. | ios.jobs.tab |
| ios.jobs.loading | Jobs tab | Spinner (probe `jobsLoading`) | look | A spinner shows while the queue first loads and goes when it is ready. | ios.jobs.tab |
| ios.jobs.now-open-detail | Jobs tab | Now row (picture, title, "Now · 42% · 1 h left") `queueRow-<printerId>` | click | Tapping a printing or paused print opens Print details for that run. | ios.jobs.now |
| ios.jobs.now-fix | Jobs tab | "Load filament" / "Open printer" button on a paused Now row `jobsNowFix-<printerId>` | click | Jumps to that printer's page (Filament section for a run-out pause). Shown only when the hub has no action card for it. | ios.jobs.now |
| ios.jobs.now-camera | Jobs tab | Camera chip on a printing row `cameraButton-<printerId>` | click | Opens the printer's live camera full screen; absent when the printer has no camera or is offline. | ios.jobs.now |
| ios.jobs.now-camera-close | Jobs tab | Close control on the full-screen camera (no id) | click | Dismisses the full-screen camera back to Jobs. | ios.jobs.now |
| ios.jobs.now-card-actions | Jobs tab | Printer action-card buttons under a Now row (Load filament, Resume, Stop) (sends) `jobsNowCard-<printerId>` | click | Each button does exactly what it does on the Printers tab and the bell; Stop asks first, Resume and Load send to the printer. | ios.jobs.now |
| ios.jobs.unreported-open | Jobs tab | Recorded-but-unreported print card `print-<printId>` | click | Opens Print details for a print the hub is still recording while its printer is offline or not reporting it. | ios.jobs.history.list |
| ios.jobs.unreported-3d | Jobs tab | "3D view" on an unreported print `seeModelUnreported-<printId>` | click | Opens the 3D viewer sheet for that print's model. | ios.jobs.history.list |
| ios.jobs.next-look | Jobs tab | Next row (picture, name, "Next · ready to start / needs preparing / available after X") `queueEntry-<entryId>` | look | Each queued job says what it waits for in the hub's own words, with the time it should start. | ios.jobs.next.look |
| ios.jobs.next-start | Jobs tab | "Start" on a ready job (sends) `queueStart-<entryId>` | click | Asks the hub to start the job on that printer (the hub checks the 50 degree bed floor); button reads "Starting…" and the row moves into Now. A multi-tray Bambu opens the colour screen first. | ios.jobs.next.start |
| ios.jobs.next-start-problem | Jobs tab | Red sentence under a job `queueStartProblem-<entryId>` | look | A refused start says why in words and nothing is sent. | ios.jobs.next.start |
| ios.jobs.next-send-anyway | Jobs tab | "Send anyway" under the preflight stops (sends) `queueSendAnyway-<entryId>` | click | After the hub lists what would stop the print (`queuePreflightStop-<entryId>`), this sends it regardless; shows "Starting…" while it goes. | ios.jobs.next.start |
| ios.jobs.next-transfer | Jobs tab | Upload line and progress bar `queueTransfer-<entryId>` | look | While a file is going to the printer the row shows its words and a progress bar. | ios.jobs.next.look |
| ios.jobs.next-details | Jobs tab | Plan details under a job (time, weight, colours needed vs loaded, warnings) `queueTime-<entryId>` | look | Shows time and weight, which colours are needed against what is loaded, and any warnings. | ios.jobs.next.look |
| ios.jobs.next-prepare | Jobs tab | "Prepare" on a model or link job `queuePrepare-<entryId>` | click | A Library model opens the prepare flow; a site link opens that site's page and the model it hands back is prepared; the prepared file takes this row's place. Nothing starts. | ios.jobs.next.look |
| ios.jobs.next-prepare-again | Jobs tab | "Prepare again" on a job the hub says must be made again `queuePrepareAgain-<entryId>` | click | Opens the model page for the Library model the file came from so it can be sliced again. | ios.jobs.next.start |
| ios.jobs.next-stuck-fix | Jobs tab | Stuck-job fix button ("Prepare again" or the hub's fix text) `queueStuckFix-<entryId>` | click | Opens the model page set to that printer, with the stuck job staying put until replaced. | ios.jobs.next.look |
| ios.jobs.next-stuck-retry | Jobs tab | "Try again" on a stuck job (sends) `queueStuckRetry-<entryId>` | click | Runs the queue's own Start for that job (same checks, 50 degree floor included). | ios.jobs.next.look |
| ios.jobs.next-stuck-remove | Jobs tab | "Remove" on a stuck job `queueStuckRemove-<entryId>` | click | Removes the job from the queue so the jobs behind it can go. | ios.jobs.next.look |
| ios.jobs.next-menu | Jobs tab | Three-dot menu on a queued job `queueMenu-<entryId>` | click | Opens a menu: Move up, Move down, Print on a different printer, Rename, Remove. | ios.jobs.next.look |
| ios.jobs.next-layers | Jobs tab | "See the layers" on a queued G-code `queueLayers-<entryId>` | click | Opens the layer preview of the queued file; drawn only for a job that has G-code. | ios.jobs.next.look |
| ios.jobs.next-move | Jobs tab | "Move up" / "Move down" in the job menu (no id) | click | Moves the job one place within that printer's queue; shown only when the printer's jobs sit in one queue and a move is possible. | ios.jobs.next.look |
| ios.jobs.next-prepare-again-for | Jobs tab | "Print on a different printer" `queueElsewhere-<entryId>`, then a printer `elsewherePick-<printerId>` | click | Opens a sheet of every other printer with its state; busy, offline and needs-you printers are greyed with the reason. Picking a ready one opens the model page already on that printer, at printer and colours. | ios.jobs.next.start |
| ios.jobs.next-rename | Jobs tab | "Rename" in the job menu, then the "Rename this job" alert with Name field, Save, Cancel (no id) | click | Type a new name and Save renames the queued job; Cancel leaves it. | ios.jobs.next.look |
| ios.jobs.next-remove | Jobs tab | "Remove" (red) in the job menu (no id) | click | Removes the queued job. | ios.jobs.next.look |
| ios.jobs.tray-colours | Jobs tab | Colour-map sheet opened by Start on a multi-tray printer (no id) | click | Asks which tray prints which colour; its Start sends the chosen trays (sends), with a colour-mismatch warning offered first. | ios.jobs.reprint |
| ios.jobs.prepare-sheets | Jobs tab | Prepare flow sheet and site-link browser sheet (no id) | click | Opened from Prepare; "Add to the queue" at the end puts the prepared file in the old row's place; closing the browser hands over a picked model. | ios.jobs.tab |
| ios.jobs.history-open | Jobs tab | "History · N prints / last finished HH:MM" row `jobsHistory` | click | Pushes the History list of finished prints. | ios.jobs.history.list |
| ios.jobs.history-row | History list | Finished print card `print-<printId>` | click | Opens Print details for that print. | ios.jobs.history.list |
| ios.jobs.history-look | History list | Finished print (picture, name, printer, when, duration, outcome pill) | look | Shows the model's picture, never a camera frame, and a pill saying Finished, Stopped or Failed. | ios.jobs.history.list |
| ios.jobs.history-flags | History list | Flag sentence under a print `printFlags-<printId>` | look | Shows one plain sentence about what went wrong; absent for a clean print. | ios.jobs.history.list |
| ios.jobs.history-picture-why | History list | Small "i" on a picture-less print (probe `filePictureWhy`) | click | Says why there is no picture. | ios.jobs.history.list |
| ios.jobs.history-reprint | History list | "Print again" `reprint-<printId>` | click | Opens the Print again sheet for that print, on the printer it was printed on. | ios.jobs.reprint |
| ios.jobs.history-open-model | History list | "Open the model" `openModel-<printId>` | click | Pushes the model page for the Library model this print was made from. | ios.jobs.history.list |
| ios.jobs.history-3d | History list | "3D view" `seeModel-<printId>` | click | Opens the 3D viewer sheet for the print's model (shown when the model is not a Library path). | ios.jobs.history.list |
| ios.jobs.history-picture-open | History list | Print picture tile (no id) | click | Opens the picture full screen, or the 3D viewer when the model is known. | ios.jobs.history.list |
| ios.jobs.history-error | History list | "Can't load finished jobs" card with "Try again" (no id) | click | Reloads the history; the card goes when it loads. | ios.jobs.history.list |
| ios.jobs.history-empty | History list | "No finished jobs yet" card (no id) | look | Says the hub records every print and finished ones will appear. | ios.jobs.history.list |
| ios.jobs.history-loading | History list | Spinner (no id) | look | Shown until the first history load answers. | ios.jobs.history.list |
| ios.jobs.history-add-file | History list | "Add a file" `queueAdd` | click | Opens the Add to the queue sheet; disabled when no hub is connected. | ios.jobs.history.list |
| ios.jobs.history-manage-queues | History list | "Manage queues" `queueManage` | click | Opens the Manage queues sheet; disabled when no hub is connected. | ios.jobs.history.list |
| ios.jobs.history-back | History list | Back chevron in the navigation bar (no id) | click | Returns to the Jobs list. | ios.jobs.history.list |
| ios.jobs.reprint-close | Print again sheet | "Close" (no id) | click | Closes the Print again sheet. | ios.jobs.reprint |
| ios.jobs.reprint-printer-look | Print again sheet | The card of the printer it was printed on | look | Shows only the printer it was printed on, with Print again and Add to queue; an action with no file left is greyed with the "file gone" sentence. | ios.jobs.reprint |
| ios.jobs.reprint-again | Print again sheet | "Print again" `reprint-again-<printerId>` | click | Puts the file at the front of that printer's queue and closes the sheet; when only the printer's own copy exists it starts it on an idle printer (sends), asking the colour question first for multi-colour files. Nothing prints unless the printer is idle. | ios.jobs.reprint |
| ios.jobs.reprint-queue | Print again sheet | "Add to queue" `reprint-queue-<printerId>` | click | Opens the queue picker for that printer; picking a queue adds the file and closes the sheet. | ios.jobs.reprint |
| ios.jobs.reprint-elsewhere | Print again sheet | "Print on a different printer" `reprintElsewhere`, rows `reprintElsewhere-<printerId>`, why `reprintWhy-<printerId>`, no model `reprintNoModel`, Try again `reprintElsewhereRetry` | click | Asks the hub (only when tapped) and lists every other printer with its reported colours; one that can't take it says why. | ios.jobs.print-elsewhere |
| ios.jobs.reprint-optimise | Print again sheet | "Optimise for this printer" `reprintOptimise-<printerId>` | click | Closes the sheet and opens the model page on that printer, which re-slices the model; nothing starts. | ios.jobs.print-elsewhere |
| ios.jobs.reprint-on-printer | Print again sheet | "The printer still has its own copy" line `reprintOnPrinter-<printerId>` | look | Explains that the printer's own copy will be used because the hub lost the file. | ios.jobs.reprint |
| ios.jobs.reprint-problem | Print again sheet | Red problem line `reprintProblem` | look | A refused start says why (e.g. printer just finished, clear the plate) and that nothing was sent; the sheet stays open. | ios.jobs.reprint |
| ios.jobs.reprint-colours | Print again sheet | Colour-map sheet for a multi-colour printer copy (no id) | click | Asks which head prints which colour; Start sends the print with that mapping (sends). | ios.jobs.reprint |
| ios.jobs.reprint-approval | Print again sheet | Approval card sheet (Approve / Decline) (no id) | click | When the hub asks for an OK, Approve re-sends the start with the token (sends); Decline shows "Cancelled. Nothing was sent." | ios.printerpage.approval |
| ios.jobs.queue-picker-pick | Add to queue sheet | One row per queue `queuePick-<queueId>` | click | Adds the thing to that queue ("Added to X. It will not start by itself.") and closes after a moment. | ios.jobs.reprint |
| ios.jobs.queue-picker-close | Add to queue sheet | "Close" (no id) | click | Dismisses the picker without adding. | ios.jobs.reprint |
| ios.jobs.queue-picker-feedback | Add to queue sheet | Green `queuePickerDone` / red `queuePickerProblem` line | look | Says it was added, or why the hub would not add it. | ios.jobs.reprint |
| ios.jobdetail.done | Print details | "Done" `jobDetailDone` | click | Closes Print details. | ios.jobdetail.header |
| ios.jobdetail.header | Print details | Title, subtitle, outcome pill, printer and time `jobDetailTitle` `jobDetailSubtitle` `jobDetailOutcome` | look | Shows the print name, what happened, a pill (Printing, Finished, Failed…) and which printer and when. | ios.jobdetail.header |
| ios.jobdetail.header-picture | Print details | Header picture (84 pt) `filePicture` | click | Opens the 3D viewer if the model is known, otherwise the picture full screen. | ios.jobdetail.header |
| ios.jobdetail.header-rotate | Print details | Header picture, phone turned sideways | key | Turning the phone sideways expands the render full screen in landscape. | ios.jobdetail.header |
| ios.jobdetail.picture-why | Print details | Small "i" on a picture-less tile `filePictureWhy` | click | Says why there is no picture. | ios.jobdetail.watch |
| ios.jobdetail.file-tools | Print details | "Slicer settings" `fileToolsSlicer` and "CAD options" `fileToolsCad` | click | See the Viewer file-tools rows; absent when the file has no model. | ios.jobdetail.model |
| ios.jobdetail.sliced-with | Print details | "Sliced with …" chip `fileToolsSlicedWith` | click | Opens the recorded slicer settings list (see viewer.slicedwith rows); shown when no model but the hub recorded the settings. | ios.jobdetail.model |
| ios.jobdetail.photo-look | Print details | Last build photo `jobPhoto` and caption `jobPhotoCaption` | look | Shows the last picture the hub took and its caption ("The finished plate" / "Part way through") with time and layer. | ios.jobdetail.watch |
| ios.jobdetail.photo-open | Print details | Build photo (no id) | click | Opens the photo full screen, zoomable. | ios.jobdetail.watch |
| ios.jobdetail.rewind | Print details | Rewind slider with red flag ticks `jobRewind` | drag | Dragging walks back through the build pictures; the small picture shows while dragging, the sharp one on release. | ios.jobdetail.watch |
| ios.jobdetail.first-problem | Print details | "First problem" `jobFirstProblem` | click | Jumps the slider to the first picture where the recorder flagged something. | ios.jobdetail.header |
| ios.jobdetail.watch-full | Print details | "Watch it full screen" `jobWatchFull` | click | Opens the camera playback screen at the segment holding the first error; absent when the printer has no camera. | ios.jobdetail.watch |
| ios.jobdetail.pictures-note | Print details | Orange note `jobPicturesNote` | look | Says some pictures could not be loaded. | ios.jobdetail.watch |
| ios.jobdetail.pictures-retry | Print details | "Try again" `jobPicturesRetry` under `jobPicturesProblem` | click | Reloads the build pictures; the card goes when they load. | ios.jobdetail.watch |
| ios.jobdetail.live-controls-look | Print details | "Control this print" panel `jobDetailLiveControls` | look | For a print that is running the same control cards as the printer page appear; they go when the print ends. | ios.jobdetail.live |
| ios.jobdetail.live-pause | Print details | "Pause" `pauseButton` (sends) | click | Pauses the running print. | ios.jobdetail.live |
| ios.jobdetail.live-resume | Print details | "Resume" `resumeButton` (sends) | click | Resumes the paused print. | ios.jobdetail.live |
| ios.jobdetail.live-stop | Print details | "Cancel" `stopButton` then "Stop print" / "Keep printing" in the confirm (sends) | click | Asks "Stop this print?" naming what is lost; Stop print sends the stop, Keep printing sends nothing. | ios.jobdetail.live |
| ios.jobdetail.live-emergency | Print details | "Emergency stop" `emergencyStop` (sends) | click | Asks "Emergency stop?" in the app first; "Stop everything now" sends M112 at once with no approval card; Cancel sends nothing. | ios.jobdetail.live |
| ios.jobdetail.live-tuning | Print details | Speed, flow, Z offset, heater targets, fans and light cards inside the panel (sends) | click | Each control sends its change to the running printer exactly as on the printer page; the temperature sheet (`tempSlider`, `tempOff`, `tempSet`) refuses a bed under 50 degrees during a print. | ios.jobdetail.live |
| ios.jobdetail.live-skip | Print details | "Skip objects" card `liveSkipObjects` (sends) | click | Opens the plate map to skip an object; confirming sends the skip. | ios.jobdetail.live |
| ios.jobdetail.live-approval | Print details | Approval card sheet (Approve / Decline) (no id) | click | Approve re-sends the command with the hub's token; Decline sends nothing. | ios.printerpage.approval |
| ios.jobdetail.watch-live | Print details | "Watch it live" `jobDetailWatchLive` | click | Opens the printer's live camera full screen for a running print. | ios.jobdetail.watch |
| ios.jobdetail.model-card | Print details | Model card (3D preview, name) `jobModelCard` | click | Opens the 3D viewer sheet for the print's model. | ios.jobdetail.model |
| ios.jobdetail.model-3d | Print details | "3D view" `jobSeeModel` | click | Opens the 3D viewer sheet. | ios.jobdetail.model |
| ios.jobdetail.model-layers | Print details | "Layers" `jobSeeLayers` | click | Opens the layer preview for the G-code the hub kept (following the print live when it is running). | ios.jobdetail.model |
| ios.jobdetail.files-card | Print details | Files card `jobFilesCard` (`jobFilesSource`, `jobFilesNoSource`, `jobFilesFetching`, `jobFilesGcode`) | look | Says which model this print was made from (or that none is known) and the state of its G-code; a progress bar while the hub is still fetching it. | ios.jobdetail.model |
| ios.jobdetail.sections | Print details | Story sections `jobSection-<id>` with facts `jobFact-<label>`, filaments `jobFilament`, events `jobEvent`, notes `jobNote` | look | Lists pauses, errors, what was sent, filaments with colour dots and the bed. | ios.jobdetail.header |
| ios.jobdetail.bed-open | Print details | "Turn it over" `jobBedOpen` | click | Opens the recorded bed mesh in 3D, turnable. | ios.jobdetail.bed |
| ios.jobdetail.bed-look | Print details | Bed card `jobBedScene` `jobBedSummary` `jobBedWords` | look | Shows the bed's flatness for this print, or says in words why no reading exists. | ios.jobdetail.bed |
| ios.jobdetail.bed-done | Print details | "Done" on the "Bed for this print" sheet (no id) | click | Closes the bed sheet. | ios.jobdetail.bed |
| ios.jobdetail.usable-attempted | Print details | "Printed: N" stepper `usablePartsAttempted` | click | Raises or lowers how many parts were printed (1 to 999); usable never exceeds it. | ios.jobdetail.header |
| ios.jobdetail.usable-usable | Print details | "Usable: N" stepper `usablePartsUsable` | click | Raises or lowers how many parts came out usable (0 to printed). | ios.jobdetail.header |
| ios.jobdetail.usable-save | Print details | "Save N of M usable" `usablePartsSave` | click | Saves the count to the hub ("Saving..." while it goes); a refusal is shown in red under the steppers. | ios.jobdetail.header |
| ios.jobdetail.ask-why-field | Print details | Question field `askWhyField` (with example chips) | type | Type or pick an example question about this print. | ios.jobdetail.ask-why |
| ios.jobdetail.ask-why-submit | Print details | "Ask" `askWhySubmit` | click | Sends the question; shows "Looking at what was recorded…" then the answer `askWhyAnswer` or the failure `askWhyFailed`; changes nothing. | ios.jobdetail.ask-why |
| ios.jobdetail.ask-why-facts | Print details | "What this is based on" disclosure (no id) | click | Expands the recorded facts the answer used. | ios.jobdetail.ask-why |
| ios.queue.add-source-choose | Add to the queue sheet | "Choose a file" card `queueChooseFile` | click | Pushes the Mac file browser (Mac, Drive, Dropbox, OneDrive, this phone). | ios.queue.add.source |
| ios.queue.add-source-pick | Add to the queue sheet | A file inside the browser (no id) | click | A 3MF or STL goes to the prepare flow; a G-code goes to the Which printer? screen; a failure shows `queueChooseProblem`. | ios.queue.add.source |
| ios.queue.add-close | Add to the queue sheet | "Close" (no id) | click | Dismisses the sheet. | ios.queue.add.source |
| ios.queue.add-candidate | Add to the queue sheet | A prepared file under "Ready to print" `queueCandidate-<adaptJob>` | click | Pushes the Add to the queue screen for that file; the picture on the row does not open the viewer, the whole row is the tap. | ios.queue.add.source |
| ios.queue.add-empty | Add to the queue sheet | "Files you have already prepared…" line `queueAddEmpty` | look | Shown when nothing prepared is waiting. | ios.queue.add.source |
| ios.queue.add-adapt-sheet | Add to the queue sheet | Prepare flow sheet (no id) | click | Prepares the picked model for a printer; on dismiss the Ready to print list refreshes. | ios.queue.add.source |
| ios.queue.gcode-printer-pick | Which printer? | One card per printer `gcodeMadeFor-<printerId>` | click | Checks the G-code against that printer; clean files are added to its queue; a file that names its printer is added with no question. | ios.queue.gcode |
| ios.queue.gcode-skip-check | Which printer? | "Add without checking" `gcodeSkipCheck` | click | Cancels the check and adds the file to the queue for that printer straight away. | ios.queue.gcode |
| ios.queue.gcode-choose-another | Which printer? | "Choose another printer" `gcodeChooseAnother` | click | Returns to the printer list. | ios.queue.gcode |
| ios.queue.gcode-add-anyway | Which printer? | "Add it anyway" `gcodeAddAnyway` | click | Adds the file to that printer's queue despite the findings; nothing is sent until Start. | ios.queue.gcode |
| ios.queue.gcode-failed | Which printer? | Red sentence `gcodeProblem` with "Choose a printer" (no id) | click | Says why the add failed; the button returns to the printer list. | ios.queue.gcode |
| ios.queue.gcode-bedfloor-close | Which printer? | "Close" under the 50 degree bed-floor message `gcodeBedFloorClose` | click | Closes the sheet; the text says to prepare the model again for a plate at 50 or more. | ios.queue.gcode |
| ios.queue.gcode-headline | Which printer? | Headline `gcodeChoiceHeadline` and review headline `gcodeReviewHeadline` | look | Says what printer the file was sliced for, or why it is flagged. | ios.queue.gcode |
| ios.queue.confirm-choice | Add to the queue screen | Queue rows (or "Any <printer type>" / one printer when no queues exist) `queueTarget-<id>` | click | Selects where the job goes; the chosen row shows a tick. | ios.queue.add.confirm |
| ios.queue.confirm-manage | Add to the queue screen | "Manage queues" `queueAddManageQueues` | click | Shown when no queue feeds this file's printer; opens Manage queues. | ios.queue.add.confirm |
| ios.queue.confirm-spools | Add to the queue screen | Loaded-spools row (no id) | look | Shows what is loaded on the printer the job will go to. | ios.queue.add.confirm |
| ios.queue.confirm-add | Add to the queue screen | "Add to the queue" `queueAddConfirm` | click | Adds the file to the chosen queue ("Adding..."), closes the sheet on success; failure text `queueAddProblem`. Starts nothing. | ios.queue.add.confirm |
| ios.queue.confirm-picture | Add to the queue screen | Picture (72 pt) (no id) | click | Opens the picture or 3D view; turning the phone expands it. | ios.queue.add.confirm |
| ios.queue.manage-row | Manage queues | Queue row `manageQueue-<queueId>` | click | Opens the queue editor with its name and printers. | ios.queue.manage |
| ios.queue.manage-add | Manage queues | "Add a queue" `manageQueuesAdd` | click | Opens the editor for a new queue. | ios.queue.manage |
| ios.queue.manage-done | Manage queues | "Done" (no id) | click | Closes the sheet. | ios.queue.manage |
| ios.queue.manage-reorder | Manage queues | "Edit" `manageQueuesReorder` (two or more queues) and drag grips | drag | Edit shows grips; dragging reorders the queues, which is their priority for a free printer. | ios.queue.manage |
| ios.queue.manage-delete | Manage queues | Swipe "Delete" on a queue row (no id) | drag | An empty queue is deleted at once; a queue holding jobs opens the move-them sheet. | ios.queue.manage |
| ios.queue.manage-notice | Manage queues | Red notice `manageQueuesNotice` | look | Shows why the hub refused a change. | ios.queue.manage |
| ios.queue.editor-name | Queue editor | Name field `queueEditorName` | type | Names the queue; Save stays off while it is blank. | ios.queue.edit |
| ios.queue.editor-all | Queue editor | "All printers" toggle `queueEditorAll` | click | On: the queue feeds every printer and the list hides; off: pick printers. | ios.queue.edit |
| ios.queue.editor-printer | Queue editor | One row per printer `queueEditorPrinter-<printerId>` | click | Toggles that printer's tick; Save needs at least one when All is off. | ios.queue.edit |
| ios.queue.editor-save | Queue editor | "Save" `queueEditorSave` | click | Creates or updates the queue and closes the editor; a refusal shows in red. | ios.queue.edit |
| ios.queue.editor-cancel | Queue editor | "Cancel" (no id) | click | Closes without saving. | ios.queue.edit |
| ios.queue.delete-move | Delete queue | One row per other queue `deleteQueueMoveTo-<queueId>` | click | Deletes the queue and moves its jobs to the chosen one; no file is deleted; a refusal is shown in red and nothing changes. | ios.queue.delete |
| ios.queue.delete-cancel | Delete queue | "Cancel" (no id) | click | Closes without deleting. | ios.queue.delete |
| ios.queue.section-empty | Jobs tab | "Empty" queue line `queueEmpty-<queueId>` | look | A queue with no jobs says so. | ios.queue.next-up |
| ios.queue.next-up | Jobs tab | Next-up line `nextUp-<printerId>` | look | Names the job that goes next on a printer. | ios.queue.next-up |
| ios.files.close | Printer files | Close (X) at top left (no id) | click | Closes the Files sheet. | ios.files.folder.list |
| ios.files.search | Printer files | Search field "Search files" (no id) | type | Filters the printer's files by name as you type. | ios.files.folder.list |
| ios.files.sort | Printer files | Sort menu, arrow icon "Sort files" (no id) | click | Choose Newest first, Oldest first, Name or Largest first; the list reorders. | ios.files.folder.list |
| ios.files.refresh | Printer files | The files list (no id) | drag | Pulling down reloads files and recent prints. | ios.files.folder.list |
| ios.files.row | Printer files | File row `file-<name>` | click | Opens File details for that file. | ios.files.folder.list |
| ios.files.row-look | Printer files | File row (picture, name, size, date, "best pick" pill `bestPickPill-<name>`, verdict `fileVerdict-<name>`) | look | Shows the hub's note on which of several files is the good one. | ios.files.folder.list |
| ios.files.row-picture | Printer files | Picture on a file row (no id) | click | Opens the file's details (the row wins over opening the picture). | ios.files.folder.list |
| ios.files.recent-reprint | Printer files | "Re-print" on a recent print `reprint-<jobId>` | click | Asks "Print again?" naming the file. | ios.files.recent |
| ios.files.recent-reprint-confirm | Printer files | "Print" / "Cancel" in the Print again? alert (sends) | click | Print starts the file on an idle printer, asking the colour question first for multi-colour files (sends); Cancel does nothing. | ios.files.recent |
| ios.files.empty-error | Printer files | "Can't load files" card (no id) | look | Says why the list is missing, e.g. the hub has no file list for this printer yet. | ios.files.folder.list |
| ios.files.banner | Printer files | Result banner `filesBanner` | look | Shows the outcome of a start or delete in green or red. | ios.files.folder.list |
| ios.files.colours | Printer files | Colour-map sheet (no id) | click | Asks which head prints which colour; Start sends the print with the mapping (sends); a failure shows on that screen. | ios.files.save |
| ios.files.approval | Printer files | Approval card sheet (Approve / Decline) (no id) | click | Approve re-sends the command with the token (sends); Decline sends nothing. | ios.printerpage.approval |
| ios.files.detail-done | File details | "Done" (no id) | click | Closes File details. | ios.files.detail |
| ios.files.detail-picture | File details | Large picture `filePicture` | click | Opens the 3D viewer if the model is known, else the picture full screen. | ios.files.detail |
| ios.files.detail-3d | File details | "3D view" `fileSeeModel` | click | Opens the 3D viewer sheet for the model this G-code was made from. | ios.files.detail |
| ios.files.detail-tools | File details | "Slicer settings" `fileToolsSlicer` / "CAD options" `fileToolsCad` | click | See Viewer file-tools rows. | ios.files.detail |
| ios.files.detail-look | File details | Size, Modified, Est. time, Filament, Layer height, Object height, Slicer | look | Shows the file's facts from the printer's metadata. | ios.files.detail |
| ios.files.detail-print | File details | "Print this file" `printThisFile` (sends) | click | Opens "Start print?" naming the file and printer; Print starts it (sends) and closes the sheet; Cancel does nothing. | ios.files.detail |
| ios.files.detail-queue | File details | "Add to a queue" `addFileToQueue` | click | Opens the queue picker limited to queues feeding this printer; picking one adds the file. | ios.files.detail |
| ios.files.detail-delete | File details | "Delete from <printer>" `deleteThisFile` (sends) | click | Opens a confirm naming the file; "Delete from <printer>" sends the delete and reloads the list, "Keep it" does nothing. Only offered where deletion is allowed. | ios.files.detail |
| ios.files.detail-history | File details | Print history cards `fileRun-<printId>` | click | Expands or collapses that print's full story (the same content as Print details). | ios.files.detail |
| ios.files.detail-history-retry | File details | "Try again" `fileHistoryRetry` with `fileHistoryProblem` | click | Reloads the file's print history. | ios.files.detail |
| ios.files.detail-history-empty | File details | "Nothing recorded" line `fileHistoryEmpty` | look | Said when the hub has no recorded print of this file. | ios.files.detail |
| ios.files.detail-history-controls | File details | Expanded run: pictures, rewind, Ask why, usable parts, live controls (sends while running) | click | Same controls and outcomes as the ios.jobdetail rows. | ios.files.detail |
| ios.files.folder-look | PrinterPilot folder | Count header `folderCount` and file rows `folderFile-<name>` | look | Lists files in the Mac's PrinterPilot folder with picture, name, size/date line and verdict `folderVerdict-<name>`; "Just added" and best-pick pills. | ios.files.folder.list |
| ios.files.folder-refresh | PrinterPilot folder | The list (no id) | drag | Pulling down reloads the folder. | ios.files.folder.list |
| ios.files.folder-sort | PrinterPilot folder | "Sort files by" menu `folderSort` | click | Re-sorts by the chosen order; the label shows the current one. | ios.files.folder.list |
| ios.files.folder-search | PrinterPilot folder | Search box `folderSearch` (shown when the folder is long) | type | Filters files by name. | ios.files.folder.list |
| ios.files.folder-search-clear | PrinterPilot folder | X in the search box "Clear the search" (no id) | click | Empties the search. | ios.files.folder.list |
| ios.files.folder-open | PrinterPilot folder | File row `folderFile-<name>` | click | Opens the File sheet for it. | ios.files.folder.list |
| ios.files.folder-3d | PrinterPilot folder | "3D view" `folderSeeModel-<name>` | click | Opens the 3D viewer sheet. | ios.files.folder.actions |
| ios.files.folder-layers | PrinterPilot folder | "Layers" `folderLayers-<name>` (G-code only) | click | Opens the layer preview. | ios.files.folder.actions |
| ios.files.folder-fits | PrinterPilot folder | Fits line on a row `fitsSummaryCompact` | click | Opens the "How many fit" sheet. | ios.files.folder.actions |
| ios.files.folder-tools | PrinterPilot folder | Compact "Slicer settings" / "CAD options" on a row | click | See Viewer file-tools rows. | ios.files.folder.actions |
| ios.files.folder-context-rename | PrinterPilot folder | Press and hold a row, "Rename" (no id) | right-click | Opens the rename sheet (field `renameField`, `renameSave`, `renameCancel`, too-long warning `renameTooLong`); saving renames the file on the Mac and the row. | ios.files.folder.actions |
| ios.files.folder-context-3d | PrinterPilot folder | Press and hold, "See it in 3D" (no id) | right-click | Opens the 3D viewer. | ios.files.folder.actions |
| ios.files.folder-context-trash | PrinterPilot folder | Press and hold, "Move to Trash" (no id) | right-click | Asks first (see trash confirm). | ios.files.folder.actions |
| ios.files.folder-swipe-trash | PrinterPilot folder | Swipe left "Trash" `folderDelete-<name>` | drag | Reveals Trash; tapping it opens the confirm. | ios.files.folder.actions |
| ios.files.folder-trash-confirm | PrinterPilot folder | Confirm "Move to Trash" / "Keep it" (no id) | click | Move to Trash sends the file to the Mac's Trash (recoverable), the row goes and "X is in your Mac's Trash." appears; Keep it does nothing. | ios.files.folder.actions |
| ios.files.folder-alerts | PrinterPilot folder | "Done" and "That didn't work" alerts with OK (no id) | click | OK dismisses the notice or the plain-words reason a rename or delete failed. | ios.files.folder.actions |
| ios.files.folder-note | PrinterPilot folder | "Can't show your folder" card `folderNote`; empty text `folderEmpty`; subfolder note `folderSubfolderNote` | look | Says why the folder cannot be shown (no hub, old hub) or that it is empty or nothing matches the search. | ios.files.folder.list |
| ios.files.file-picture | File sheet | Big picture `folderFileImage` | click | Opens the file in Make for preparing (and tells the hub to reveal it in the folder). | ios.files.file |
| ios.files.file-tools | File sheet | "Slicer settings" `fileToolsSlicer` / "CAD options" `fileToolsCad` | click | See Viewer file-tools rows. | ios.files.file |
| ios.files.file-fits | File sheet | Fits line `fitsSummary` | click | Opens the "How many fit" sheet. | ios.files.file |
| ios.files.file-look | File sheet | Size, Last printed, Last opened, Last changed, Kind; verdict card `folderFileVerdict`; G-code card `folderGcodeCard` `gcodeSlicedFor` `gcodeWrongPrinter-<printerId>` | look | Shows what PrinterPilot knows about the file, and which printer a G-code was sliced for with a warning for the wrong printers. | ios.files.file |
| ios.files.file-queue-gcode | File sheet | "Add to the queue" `folderFileQueue` (G-code) | click | Opens the Which printer? screen; picking a printer adds the file to the queue. | ios.files.file |
| ios.files.file-add-list | File sheet | "Add to a list" `folderFileAddToList` | click | Opens the add-to-list sheet for this Library model; a file not in the Library shows `folderFileAddProblem`. | ios.files.file |
| ios.files.file-add-queue | File sheet | "Add to a queue" `folderFileAddToQueue` (non G-code) | click | Opens the queue picker for the Library model; a file the Library does not know shows `folderFileAddProblem`. | ios.files.file |
| ios.files.file-edit | File sheet | "Prepare or change this file" `folderFileEdit` | click | Opens the prepare flow; finishing offers the Save sheet. | ios.files.file |
| ios.files.file-ask | File sheet | "Ask about this file" `folderFileAsk` | click | Closes the sheet and starts a chat about this file. | ios.files.file |
| ios.files.file-done | File sheet | "Done" (no id) | click | Closes the File sheet. | ios.files.file |
| ios.files.save-replace | Save your changes | "Save" `saveOverwrite` then "Replace" / "Cancel" alert | click | Replace overwrites the original in the PrinterPilot folder; Cancel does nothing. | ios.files.save |
| ios.files.save-copy-name | Save your changes | Name field `saveAsName` | type | Names the copy; Save as a copy stays off while it is blank. | ios.files.save |
| ios.files.save-copy | Save your changes | "Save as a copy" `saveAsCopy` | click | Saves a new file beside the original (next free name if taken); shows "Saved as X" `saveDone`. | ios.files.save |
| ios.files.save-dismiss | Save your changes | "Cancel" / "Done" `saveDismiss` | click | Closes the sheet. | ios.files.save |
| ios.files.save-problem | Save your changes | "Not saved" card `saveProblem` | look | Says why the save failed. | ios.files.save |
| ios.modelpage.step-pick | Model page | Step bar: "1. Model", "2. Settings", "3. Preview" `modelStep-model` `modelStep-settings` `modelStep-preview` | click | Jumps to that step; finished steps show a tick. | ios.modelpage.preview |
| ios.modelpage.back | Model page | Back chevron beside "Model" (no id) | click | Returns to the screen that opened the page. | ios.modelpage.chrome |
| ios.modelpage.close | Model page | Close X `modelPageClose` (when opened as a sheet) | click | Closes the model page sheet. | ios.modelpage.chrome |
| ios.modelpage.model-look | Model page | Title `modelPageTitle`, picture, size, copies, colours, fits rows | look | Shows the model's name, size, how many copies are on the plate, colours and which printers it fits. | ios.modelpage.chrome |
| ios.modelpage.model-picture | Model page | Model picture (probe `modelPicture`) | click | Opens the 3D viewer. | ios.modelpage.chrome |
| ios.modelpage.tool-lay-flat | Model page | "Lay flat" `modelTool-layFlat` | click | Opens CAD options. | ios.modelpage.tools |
| ios.modelpage.tool-size | Model page | "Size" `modelTool-size` | click | Opens the Size and copies viewer sheet. | ios.modelpage.tools |
| ios.modelpage.tool-copies | Model page | "Copies" `modelTool-copies` | click | Opens the Size and copies viewer sheet. | ios.modelpage.tools |
| ios.modelpage.tool-fill | Model page | "Fill plate" `modelTool-fill` | click | Opens the Size and copies viewer sheet. | ios.modelpage.tools |
| ios.modelpage.tool-change | Model page | "Change it" `modelTool-change` | click | Opens CAD options. | ios.modelpage.preview |
| ios.modelpage.copies-done | Model page | "Done" on the Size and copies sheet (no id) | click | Closes it; a copies plate chosen there becomes the model's plate. | ios.modelpage.tools |
| ios.modelpage.model-failed | Model page | "Couldn't open this model" card with "Ask the chat" (no id) | click | Starts a chat about this file. | ios.modelpage.chrome |
| ios.modelpage.bottom-next | Model page | Bottom button "Next: printer and colours" `modelPageButton` | click | Moves to the Settings step. | ios.modelpage.bottom |
| ios.modelpage.bottom-slice | Model page | Bottom button "Slice for <printer>" / "Slice again" `modelPageButton` | click | Starts slicing on the Mac (no printer command); the bar then reads "Cancel slicing". | ios.modelpage.bottom |
| ios.modelpage.bottom-cancel | Model page | Bottom button "Cancel slicing" `modelPageButton` | click | Stops the running slice. | ios.modelpage.bottom |
| ios.modelpage.bottom-print | Model page | Bottom button "Print" `modelPageButton` | click | Opens the Print sheet; only offered when the slice is current. | ios.modelpage.bottom |
| ios.modelpage.bottom-coldbed | Model page | Greyed "Print" and "Prepare again at 50° or more" `modelPrepareWarmer` | click | When the slice heats the bed under 50 degrees Print is dead and the second button returns to Settings. | ios.modelpage.bottom |
| ios.modelpage.bottom-hint | Model page | Hint line `modelPageHint` | look | Says what the button will do or why it is missing (e.g. confirm first). | ios.modelpage.bottom |
| ios.modelpage.settings-change-printer | Model page | "Change" next to the printer `modelChangePrinter` | click | Opens Which printer?; picking one switches the page to it and clears confirmation. | ios.modelpage.printer |
| ios.modelpage.settings-printer-pick | Which printer? sheet | One row per printer `modelPrinter-<printerId>` | click | Selects that printer (tick) and closes the sheet. | ios.modelpage.printer |
| ios.modelpage.settings-colour-row | Model page | Colour row `modelColour-<i>` | click | Opens the filament picker for that model colour. | ios.modelpage.colours |
| ios.modelpage.settings-filament-pick | Filament picker sheet | One row per loaded spool `modelFilament-<slot>` | click | Assigns that spool or head to the colour (tick) and closes the sheet. | ios.modelpage.printer |
| ios.modelpage.settings-confirm | Model page | "These are right: confirm printer and colours" `modelConfirm` | click | Records confirmation against what the printer reports now; a green line `modelConfirmed` shows the time. | ios.modelpage.colours |
| ios.modelpage.settings-unconfirm | Model page | "Change" in the confirmed line `modelUnconfirm` | click | Removes the confirmation so the choices can change; slicing is held until re-confirmed. | ios.modelpage.colours |
| ios.modelpage.settings-notes | Model page | `modelReportSentence`, `modelConfirmCleared`, `modelConfirmProblem` | look | Say what the printer reports, that confirmation was cleared because the printer or colours changed, or why confirming failed. | ios.modelpage.settings |
| ios.modelpage.settings-search | Model page | "Search all N settings" `modelSearchSettings` | click | Pushes the slicer settings screen with search focused. | ios.modelpage.settings |
| ios.modelpage.settings-level | Model page | Simple / Advanced / Expert `modelLevel-simple` `modelLevel-advanced` `modelLevel-expert` | click | Advanced and Expert open the settings screen filtered to that level; Simple stays. | ios.modelpage.settings |
| ios.modelpage.settings-preset | Model page | "Preset" row `modelPreset` | click | Pushes the preset picker; choosing one sets the process and refreshes the rows. | ios.modelpage.printer |
| ios.modelpage.settings-row | Model page | Setting row (Plate and bed, etc.) `modelSetting-<key>` | click | Opens the settings screen on that setting; a setting the slicer refused is marked red. | ios.modelpage.settings |
| ios.modelpage.settings-inspect-retry | Model page | "Try again" `modelInspectRetry` | click | Re-reads the model's colour question after a failure. | ios.modelpage.settings |
| ios.modelpage.settings-problems | Model page | `modelPrepareProblem`, `modelSliceProblem`, `modelCannotSlice`, `modelPreparing` | look | Say why slicing cannot start, or that colours are being put on the chosen heads. | ios.modelpage.settings |
| ios.modelpage.settings-blocked | Model page | "Try again" on the slicer-blocked card `modelSlicerRetry` | click | Retries reaching the slicer on the Mac. | ios.modelpage.settings |
| ios.modelpage.settings-lost | Model page | "Slice again" on "Lost track of the slice" (no id) | click | Starts the slice again. | ios.modelpage.settings |
| ios.modelpage.settings-slice-failed | Model page | "Slicing failed" card: "Open that setting" `modelOpenFailedSetting`, "Ask the chat" `modelAskChat` | click | Opens the offending setting, or starts a chat about the file; the card says nothing was sent to the printer. | ios.modelpage.settings |
| ios.modelpage.settings-slicing | Model page | Slicing card with percent (probe `modelSlicing`) | look | Shows progress and "It runs on your Mac, so you can leave this screen." | ios.modelpage.settings |
| ios.modelpage.preview-layers | Model page | Layer preview under the Preview step (probe `modelLayers`) | drag | Same layer viewer and rail as the Layers screen. | ios.modelpage.preview |
| ios.modelpage.preview-look | Model page | Metrics (print time, grams per colour, bed) and checks (probe `modelMetrics`, `modelCheckOk`, `modelCheckProblem`) | look | Shows time, filament and bed, and ticks or warns on bed at least 50, colours loaded and slicer warnings. | ios.modelpage.chrome |
| ios.modelpage.preview-empty | Model page | "Nothing sliced yet" `modelPreviewEmpty` | look | Says to confirm and slice first. | ios.modelpage.chrome |
| ios.modelpage.cad-options | CAD options sheet | See viewer.cad rows | click | Opened from Lay flat and Change it; picking an option closes it and opens that tool. | ios.modelpage.preview |
| ios.modelpage.print-choice | Print sheet | "Print now" `printChoice-now` and "Add to the <printer>'s queue" `printChoice-queue` | click | Selects the radio; Print now shows Ready or the printer's state as a badge. | ios.modelpage.print |
| ios.modelpage.print-different | Print sheet | "Print on a different printer instead" `printDifferentPrinter` | click | Closes the sheet, goes to Settings and opens Which printer?. | ios.modelpage.print |
| ios.modelpage.print-plate-clear | Print sheet | Checkbox "I can see the plate is clear" `printPlateClear` | click | Ticks or unticks; Start stays grey until ticked. | ios.modelpage.print |
| ios.modelpage.print-camera | Print sheet | Live camera picture in the plate check (no id) | click | Opens the live camera larger; "No camera" is shown when the printer has none. | ios.modelpage.print |
| ios.modelpage.print-start | Print sheet | "Start printing on <printer>" / "Add to the queue" `printStart` (sends) | click | Adds the sliced file to the queue; for Print now it then asks the hub to start (sends) and says "Sent to the <printer>. Jobs shows it from here."; for queue it says it starts when Start is pressed in Jobs. A refusal shows in `printProblem`. Disabled unless plate ticked, file current and (for now) printer idle. | ios.modelpage.print |
| ios.modelpage.print-hint | Print sheet | Hint under the button | look | Says why Start is grey (plate box, busy printer) or what will happen. | ios.modelpage.print |
| ios.modelpage.print-tray | Print sheet | Colour-map sheet for a tray printer (no id) | click | Start sends the chosen trays (sends). | ios.modelpage.print |
| ios.modelpage.print-close | Print sheet | Close X (no id) | click | Closes the sheet. | ios.modelpage.print |
| ios.modelpage.print-status | Print sheet | `printTransfer`, `printDone` | look | Shows the upload progress and the sent/added confirmation. | ios.modelpage.print |
| ios.viewer.look | 3D viewer | Model scene `modelViewer` | look | Shows the model on the printer's build plate in 3D, red edge when it does not fit. | ios.viewer.orbit |
| ios.viewer.orbit | 3D viewer | Model scene | drag | One finger turns the model. | ios.viewer.orbit |
| ios.viewer.pan | 3D viewer | Model scene | drag | Two fingers move the model. | ios.viewer.orbit |
| ios.viewer.zoom | 3D viewer | Model scene | drag | Pinch zooms in and out within limits. | ios.viewer.orbit |
| ios.viewer.reset | 3D viewer | Model scene | double-click | Double tap returns to the starting view. | ios.viewer.orbit |
| ios.viewer.done | 3D viewer sheet | "Done" `viewerDone` | click | Closes the viewer. | ios.viewer.orbit |
| ios.viewer.landscape | 3D viewer sheet | Phone turned sideways | key | The viewer redraws in landscape. | ios.viewer.orbit |
| ios.viewer.plate-toggle | 3D viewer | "Show the plate" `viewerPlateToggle` | click | Shows or hides the printer's plate under the model. | ios.viewer.orbit |
| ios.viewer.printer-menu | 3D viewer | Printer chip `viewerPrinterMenu` (two or more printers) | click | Lists printers (a printer that cannot print all the colours says so); choosing one redraws the plate and is remembered. | ios.viewer.orbit |
| ios.viewer.printer-chooser | 3D viewer | "Which printer is this for?" list `viewerChooser` / `viewerChoosePrinter-<printerId>` | click | Pick the printer to see its plate. | ios.viewer.orbit |
| ios.viewer.colours-open | 3D viewer | "Colours" `viewerColourButton` | click | Opens the Customize colours sheet. | ios.viewer.colours |
| ios.viewer.colours-part | Customize colours | Colour mapping rows `viewerPart-<i>` | click | Selects which model colour is being changed. | ios.viewer.colours |
| ios.viewer.colours-swatch | Customize colours | Swatch circles `viewerSwatch-<loaded | library | palette>-<hex>` | ios.viewer.colours |
| ios.viewer.colours-reset | Customize colours | "Reset" `viewerColourReset` | click | Returns to the default colours (Prepare's answer, else the file's own; a part with no colour takes the only loaded filament); disabled when nothing changed. | ios.viewer.colours |
| ios.viewer.colours-confirm | Customize colours | "Confirm" `viewerColourConfirm` | click | Keeps the colour picture for this file on this printer and closes; changes only the picture, never the file or the print. | ios.viewer.colours |
| ios.viewer.colours-dismiss | Customize colours | Swipe the sheet away (no id) | drag | Discards unconfirmed colour changes. | ios.viewer.colours |
| ios.viewer.notes | 3D viewer | `viewerColourWarning`, `viewerFitWarning`, `viewerBedNote`, `viewerSimplified`, `viewerPlateCopies`, `viewerPlateNote` | look | Say that the printer cannot print the colours, that it does not fit, why the bed is unknown, and that the preview is simplified. | ios.viewer.orbit |
| ios.viewer.loading | 3D viewer | `viewerLoading`, `viewerDownload`, `viewerSlowNote`, `viewerUnavailable` | look | Spinner, how much of the model has arrived, slow-model note after 3 s, or a plain reason the model cannot be shown. | ios.viewer.orbit |
| ios.viewer.copies-stepper | 3D viewer | Copies stepper `copiesStepper` | click | Raises or lowers the number of copies and lays them out on the plate. | ios.viewer.copies |
| ios.viewer.copies-fill | 3D viewer | "Fill the plate" `copiesFill` | click | Lays out as many copies as fit. | ios.viewer.copies |
| ios.viewer.copies-use-max | 3D viewer | "Use N" `copiesUseMax` | click | After a refusal, uses the most that fit. | ios.viewer.copies |
| ios.viewer.copies-status | 3D viewer | `copiesWorking`, `copiesNote`, `copiesRefused`, `copiesFailed` | look | Says laying out, a note, why N copies were refused or why layout failed. | ios.viewer.copies |
| ios.viewer.copies-size-table | 3D viewer | "Size vs. how many fit" `copiesSizeTable` | click | Opens the size table sheet. | ios.viewer.copies |
| ios.viewer.copies-scale-reset | 3D viewer | "Back to 100%" `copiesScaleReset` (with `copiesScaleNow`) | click | Returns the model to full size. | ios.viewer.copies |
| ios.viewer.fits-line | 3D viewer | "Fits N on the …" line `fitsSummary` | click | Opens the How many fit sheet. | ios.viewer.tools |
| ios.viewer.cad-change | CAD options sheet | "Change this model" `cadOptionChange` | click | Starts a design from this Library model and opens the design steps full screen; "Opening the design steps…" while it goes; failure in `cadOptionChangeProblem`. | ios.viewer.tools |
| ios.viewer.cad-file | CAD options sheet | "Work on the file itself" `cadOptionLookInside` | click | Opens the model-work sheet for parts, stretch, hole, lettering, mirror, split. | ios.viewer.tools |
| ios.viewer.cad-build | CAD options sheet | "Build a new shape" `cadOptionBuild` | click | Opens the design view from scratch. | ios.viewer.tools |
| ios.viewer.cad-fuse | CAD options sheet | "Fix loose pieces" `cadOptionFuse` | click | Opens the Fix loose pieces sheet; disabled with a reason when the file is not a model. | ios.viewer.tools |
| ios.viewer.cad-notinlibrary | CAD options sheet | `cadOptionNotInLibrary`, `cadOptionChangeWords`, `cadOptionFileWords`, `cadOptionBuildWords` | look | Says why Change and Work on the file are off (model not in the Library) or what each does. | ios.viewer.tools |
| ios.viewer.filetools-slicer | Viewer, details, Files | "Slicer settings" `fileToolsSlicer` | click | Opens the model page in a sheet with the file's slicer settings ("Opening…" while it goes); slices nothing; a G-code refuses with "Can't open the slicer settings" and OK. | ios.viewer.tools |
| ios.viewer.filetools-cad | Viewer, details, Files | "CAD options" `fileToolsCad` | click | Opens the CAD options sheet. | ios.viewer.tools |
| ios.viewer.slicedwith-chip | Viewer, details, Files | "Sliced with …" chip `fileToolsSlicedWith` | click | Opens the recorded settings sheet `slicedWithSheet`. | ios.viewer.tools |
| ios.viewer.slicedwith-search | Sliced with sheet | Search settings field (no id) | type | Filters "All N settings" by name. | ios.viewer.tools |
| ios.viewer.slicedwith-done | Sliced with sheet | "Done" (no id) | click | Closes the sheet. | ios.viewer.tools |
| ios.viewer.fuse-check | Fix loose pieces | "Check this model" `fuseCheck` / "Check again" (no id) | click | Asks the hub whether the model is made of loose pieces; shows the verdict. | ios.viewer.tools |
| ios.viewer.fuse-apply | Fix loose pieces | "Fuse them" `fuseApply` | click | Creates a new fused 3MF; the original is untouched. | ios.viewer.tools |
| ios.viewer.fuse-view | Fix loose pieces | "See the fixed model" `fuseOpenViewer` | click | Opens the 3D viewer on the fused file. | ios.viewer.tools |
| ios.viewer.fuse-slicer | Fix loose pieces | "Open it in slicer settings" `fuseOpenSlicer` | click | Opens the model page for the fused file; a failure shows "Can't open that" with OK. | ios.viewer.tools |
| ios.viewer.fuse-done | Fix loose pieces | "Done" (no id) | click | Closes the sheet. | ios.viewer.tools |
| ios.viewer.fuse-words | Fix loose pieces | `fuseHeadline`, `fuseOffer`, `fuseNoApply`, `fuseRefused`, `fuseProblem`, `fuseDoneTitle` | look | Say what was found, why fusing is not offered, or what went wrong. | ios.viewer.tools |
| ios.layers.open | Print details, PrinterPilot folder, Model page | "Layers" button `jobSeeLayers` / `folderLayers-<name>` | click | Opens the layer preview sheet for a G-code. | ios.layers.view |
| ios.layers.done | Layer preview sheet | "Done" `layersDone` | click | Closes the sheet and drops the cached layer data. | ios.layers.view |
| ios.layers.look | Layer preview | Scene `layerViewer` | look | Shows the sliced print on the plate up to the chosen layer, coloured by the chosen scheme. | ios.layers.view |
| ios.layers.orbit-zoom | Layer preview | Scene | drag | One finger turns, two move, pinch zooms, double tap resets (same as the model viewer). | ios.layers.view |
| ios.layers.rail-top | Layer preview | Top handle on the right rail `layerRail` | drag | Dragging sets the top layer shown; layers above are hidden. | ios.layers.view |
| ios.layers.rail-low | Layer preview | Lower hollow handle `layerRailLow` | drag | Sets the lowest layer shown, to view a band of layers. | ios.layers.view |
| ios.layers.rail-adjust | Layer preview | Rail accessibility swipe up and down `layerRail` | key | Steps the top layer by one; the low handle steps with its own control. | ios.layers.view |
| ios.layers.readout | Layer preview | Layer and height pill `layerReadout` | click | Opens the Go to layer sheet. | ios.layers.view |
| ios.layers.jump-field | Go to layer sheet | Field `layerJumpField` | type | Type a layer from 1 to N. | ios.layers.view |
| ios.layers.jump-go | Go to layer sheet | "Go" `layerJumpGo` | click | Moves to that layer and closes; a bad number turns the hint `layerJumpHint` red. | ios.layers.view |
| ios.layers.jump-cancel | Go to layer sheet | "Cancel" `layerJumpCancel` | click | Closes without moving. | ios.layers.view |
| ios.layers.step-down | Layer preview | "-" `layerStepDown` | click | Shows one layer lower; disabled at layer 1. | ios.layers.view |
| ios.layers.step-up | Layer preview | "+" `layerStepUp` | click | Shows one layer higher; disabled at the top. | ios.layers.view |
| ios.layers.sentence | Layer preview | Layer sentence `layerSentence`, band `layerBand`, time `layerTime`, note `layerNote` | look | Says which layer, its height and time, and which band is shown. | ios.layers.view |
| ios.layers.single-layer | Layer preview | "This layer only" `layerOnlyToggle` | click | Shows just the chosen layer. | ios.layers.view |
| ios.layers.move-slider | Layer preview | "Moves in this layer" slider `layerMoveSlider` | drag | Scrubs through the moves of the layer with the nozzle drawn where it is; sentence `layerMoveSentence`. | ios.layers.view |
| ios.layers.move-reset | Layer preview | "Whole layer" `layerMoveReset` | click | Returns the scrubber to the whole layer. | ios.layers.view |
| ios.layers.plate-toggle | Layer preview | "Show the plate" `layersPlateToggle` | click | Shows or hides the plate. | ios.layers.view |
| ios.layers.travel-toggle | Layer preview | "Show the travel moves" `layersTravelToggle` | click | Shows non-printing moves; offered only when the file has them. | ios.layers.view |
| ios.layers.retract-toggle | Layer preview | "Show retractions" `layersRetractToggle` | click | Marks retractions; offered only when the file has them. | ios.layers.view |
| ios.layers.scheme | Layer preview | "Colour by" chips `layersScheme-<scheme>` (lineType, filament, speed, fan, temperature, flow, layerHeight, lineWidth, layerTime) | tap | Colours the layers by that measure (line type is Orca's default; filament shows each run in its loaded colour); the chosen chip is highlighted. | ios.layers.view |
| ios.layers.legend | Layer preview | Legend rows `layerLegend-<title>` | click | Tapping a row isolates that feature or value band (others dim); tapping again clears. | ios.layers.view |
| ios.layers.live-card | Layer preview | "LIVE / NOT PRINTING" card `layersLive` (`layersLiveSentence`, `layersLiveNote`) | look | For a running print says which layer is printing and how far into it, with the nozzle cone. | ios.layers.view |
| ios.layers.follow | Layer preview | "Follow the print" `layersFollow` | click | Re-attaches the viewer to the printing layer after the customer moved a handle. | ios.layers.view |
| ios.layers.show-unprinted | Layer preview | "Show what is still to print" `layersShowUnprinted` | click | Shows or hides the faint unprinted layers. | ios.layers.view |
| ios.layers.loading | Layer preview | `layersLoading`, `layersReading`, `layersProgress`, `layersUnavailable` | look | Shows reading progress for a big file or a plain reason the layers cannot be shown. | ios.layers.view |
| ios.layers.retry | Layer preview | "Try again" `layersRetry` with `layersStopped` | click | Restarts reading the layers after a stop. | ios.layers.view |
| ios.fits.summary | Viewer, Folder, File sheet | "Fits N on the …" line `fitsSummary` / `fitsSummaryCompact` | click | Opens the How many fit sheet; hidden when the file's answer is not worth showing. | ios.fits.sheet |
| ios.fits.working | Viewer | "Counting how many fit…" `fitsWorking` | look | Shown while the hub counts. | ios.fits.sheet |
| ios.fits.refused | Viewer | `fitsRefused` | look | Says in words why the hub cannot count (e.g. not a model). | ios.fits.sheet |
| ios.fits.sheet-close | How many fit sheet | Close X (no id) | click | Closes the sheet. | ios.fits.sheet |
| ios.fits.sheet-look | How many fit sheet | Headline `fitsSheetHeadline`, section per printer `fitsSection-<printerId>`, count `fitsCount-<printerId>`, plate `fitsPlate-<printerId>`, kept-clear `fitsKeptClear-<printerId>`, reason `fitsReason-<printerId>` | look | Shows how many fit on each printer with a drawn plate (front at the bottom), kept-clear areas, or why none fit or the plate size is unknown. | ios.fits.sheet |
| ios.fits.estimate | How many fit sheet | `fitsEstimate-<printerId>` / `fitsEstimateNote-<printerId>` | look | Shows time and weight for the chosen count, or why there is no estimate. | ios.fits.sheet |
| ios.fits.stepper | How many fit sheet | Count stepper `fitsStepper-<printerId>` | click | Changes the number of copies for that printer within what fits. | ios.fits.sheet |
| ios.fits.long-warning | How many fit sheet | Long-print warning `fitsLong-<printerId>` | look | Warns the plate would run very long. | ios.fits.sheet |
| ios.fits.use-suggest | How many fit sheet | "Use N" `fitsUseSuggest-<printerId>` | click | Sets the stepper to the suggested number. | ios.fits.sheet |
| ios.fits.prepare | How many fit sheet | "Prepare N for <printer>" `fitsPrepare-<printerId>` | click | Lays out that many copies on the plate ("Laying them out…"), closes the sheet and either hands the plate to the viewer or opens the prepare flow; failure in `fitsProblem-<printerId>`. | ios.fits.sheet |
| ios.fits.use-print-this | How many fit sheet | `fitsUsePrintThis` | look | Where preparing is not allowed, says to use the Print this button instead. | ios.fits.sheet |
| ios.fits.size-printer | Size table | Printer menu `sizePrinterPicker` | click | Re-counts for the chosen printer. | ios.fits.sheet |
| ios.fits.size-sweet | Size table | Sweet-spot chips `sizeSweet-<percent>` | click | Selects that size row and puts that plate on screen in the viewer. | ios.fits.sheet |
| ios.fits.size-row | Size table | Row per size `sizeRow-<percent>` | click | Selects the size (rows that fit none do nothing) and shows that many in the viewer; highlighted row shows the choice. | ios.fits.sheet |
| ios.fits.size-look | Size table | Insight `sizeInsight`, table `sizeTable`, counting `sizeCounting`, `sizeEstimateWorking`, `sizeEstimateUnavailable`, `sizeBasis`, `sizeAccuracy`, `sizeProblem` | look | Shows size, how many fit, plate time and weight and per-piece time and weight, or why they are missing. | ios.fits.sheet |
| ios.fits.size-prepare | Size table | "Prepare N at P%" `sizePrepare` | click | Lays out and hands the plate back; failure in `sizePrepareProblem`. | ios.fits.sheet |
| ios.fits.size-done | Size table | "Done" `sizeDone` (when no prepare route) | click | Closes the sheet keeping the chosen size in the viewer. | ios.fits.sheet |
| ios.fits.size-close | Size table | Close X (no id) | click | Closes the sheet. | ios.fits.sheet |
| ios.make.alerts | Make tab bar | Bell with unread count in the tab toolbar `ppTabToolbar onAlerts` | click | Opens the Alerts sheet; the badge shows the count of unread alerts and falls as they are read. | ios.make.home |
| ios.make.settings | Make tab bar | Settings gear in the tab toolbar `ppTabToolbar onSettings` | click | Opens Settings; on close, the Meshy-ready check re-runs and any model handed over from the Settings sites screen opens its model page. | ios.make.home |
| ios.make.refresh | Make | Pull down on the Make scroll view `refreshable` | drag | Re-reads the Library, queue candidates, and whether the design engine, logo and Meshy are available. | ios.make.home |
| ios.make.foreground-retry | Make | Returning to the app after a failed Library load (no element) | look | If the last load was "unreachable" or "unavailable" the Library is re-read on return to foreground; after a success or "no hub" it is not. | ios.make.home |
| ios.make.loading | Make | Spinner while the first load runs | look | Shown until the load finishes, and cleared on every path including "no hub configured" (never spins forever on a fresh install). | ios.make.home |
| ios.make.waiting | Make | "N models waiting to be added" row `makeWaiting` | click | Re-opens the Arrival sheet for a model the customer earlier said "Not now" to; only drawn when at least one is waiting. | ios.make.home |
| ios.make.search-type | Make home | Search models field `makeSearch` | type | After a 350 ms pause the typed words filter "Your models" and search every model site; the words are remembered across launches. | ios.make.home |
| ios.make.search-clear | Make home | X inside the search box `makeSearchClear` | click | Empties the box and reloads the unfiltered "popular now" results; the X is drawn only when there is text. | ios.make.home |
| ios.make.filter-chip | Make home | Chips All / Mine / MakerWorld / Printables / Thingiverse / MyMiniFactory `makeFilter-all`, `makeFilter-mine`, `makeFilter-makerworld`, `makeFilter-printables`, `makeFilter-thingiverse`, `makeFilter-myminifactory` (the last two only when the hub holds that site's key) | click | Selected chip is highlighted; All shows 2 of his models plus 4 site results, Mine shows up to 40 of his models only, a site chip shows only that site. | ios.make.home |
| ios.make.your-model | Make home | Your-models tile `makeModel-<file name>` | click | Opens that model's page (printer and loaded colours confirmed there, nothing sliced unasked) and records it as last opened. | ios.make.prepare |
| ios.make.your-models-states | Make home | Your-models empty / no match / not connected / error lines | look | Says "Connect your hub in Settings" with no hub, "Nothing here yet" when empty, "None of your models match" when filtered, the hub's problem sentence if the folder cannot be read, and skeleton tiles while loading. | ios.make.prepare |
| ios.make.site-result | Make home | Site result tile `makeSiteResult-<site>-<id>` | click | Opens that model's native site page (title, pictures, profiles, comments); the tile shows rating, prints and a "Fits ..." line against his printers. | ios.site.cards |
| ios.make.site-result-states | Make home | Site result skeleton / "Nothing on X matches" / "needs a connection to your Mac" lines | look | Each site reports its own state separately; a site with no matches names the words searched. | ios.site.cards |
| ios.make.site-retry | Make home | "Try again" in a site problem card `makeSiteRetry-makerworld`, `-printables` | click | Repeats that one site's search; the card (`makeSiteProblem-<site>`) clears when it answers. | ios.site.cards |
| ios.make.browse-all | Make home | "All of MakerWorld" / "All of Printables" `makeBrowse-<site>` | click | Pushes the full native site home for that site onto the Make stack; Back returns and re-reads the Library. | ios.make.home |
| ios.make.from-a-file | Make home | "From a file" tile `makeFromAFile` | click | Opens the "Open something that exists" door: the two ways in plus the PrinterPilot folder listing. | ios.make.from-a-file |
| ios.make.later-tiles | Make home | "Shapes", "Sketch", "Describe it" tiles `makeTile-Shapes`, `makeTile-Sketch`, `makeTile-Describe it` | click | Shapes opens the shape library; Sketch opens the step-by-step workbench (which holds the sketch pad); Describe it opens the Describe-a-design sheet (with its printer menu), which builds a design from words. A second row adds Meshy (`makeTile-Meshy`, only when the hub reports Meshy, opens the Meshy sheet) and Logo (`makeTile-Logo`, only when the Mac's design engine can make one, opens Logo from a picture): the two entries of the old Build-something-new door that the redesign had left without a way in. | ios.make.home |
| ios.make.tool-folder | Make home | "Your PrinterPilot folder" row `makeTool-folder` | click | Opens door two, with the PrinterPilot folder list. | ios.make.sources |
| ios.make.tool-design | Make home | "Design a part (CAD)" row `makeTool-design` | click | Opens the design screen, to reopen a design or build one step by step. | ios.make.sources |
| ios.make.tool-change | Make home | "Change a model" row `makeTool-change` | click | Opens the Change-a-model sheet (turn, lay flat, measure, cut a hole, open a STEP file). | ios.make.prepare |
| ios.make.tool-ai-search | Make home | "AI search" row `makeTool-aiSearch` | click | Opens the AI search sheet. | ios.make.sources |
| ios.make.tool-elsewhere | Make home | "Browse somewhere else" row `makeTool-elsewhere` | click | Opens the file picker: your Mac, cloud drives on it, or this phone. | ios.make.sources |
| ios.make.door-back | Make door open | "Back to the two ways in" `makeDoorBack` | click | Closes the door and returns to the home sections (search, chips, results). | ios.make.from-a-file |
| ios.make.source-browse-elsewhere | Make door open | "Browse somewhere else" row `makeSource-prepare` | click | Opens the Prepare-a-file sheet on the Mac file browser. | ios.make.sources |
| ios.make.source-online | Make door open | "Browse online models" row `makeSource-online` | click | Pushes the native site home, starting on the last site used. | ios.make.sources |
| ios.make.source-ai-search | Make door open | "AI search" row `makeSource-findboth` | click | Opens the AI search sheet. | ios.make.sources |
| ios.make.reopen-design | Make door open | "Reopen a design to change it, or build one step by step" `makeDesigns` | click | Opens the Designs list; only drawn when the Mac's design engine is available. | ios.make.prepare |
| ios.make.change-model | Make door open | "Change a model: turn it, lay it flat, measure it, cut a hole, or open a STEP file" `makeLookInside` | click | Opens the Change-a-model sheet with the Library list. | ios.make.prepare |
| ios.make.library-note-states | Make door open | Library cards "Not connected yet" `makeNoHub`, "Can't reach the hub" `makeUnreachable`, "Your saved links aren't available yet" `makeUnavailable`, "That model isn't on this hub any more" `makeOpenMissing` | look | Each says its own cause (no hub, network, old hub, deep link to a missing model); none has a button, recovery is pull-to-refresh or return to foreground. | ios.make.library.row |
| ios.make.elsewhere-section | Make door open | "Not in your PrinterPilot folder" list of saved links, left-in-place files and hub-kept copies | look | Lists only those entries (never a folder file), with a "Just added" pill `justAddedPill-<id>` on fresh arrivals; hidden when empty. | ios.make.home |
| ios.make.library-row-open | Make door open | Library row (an adaptable model) `libraryItem-<id>` | click | Opens the Adapt sheet for that model and records it as opened; link rows and projects are not tappable. | ios.make.library.row |
| ios.make.library-see-3d | Make door open | "See the model" on a Library row `librarySeeModel-<id>` | click | Opens the 3D viewer on the file. | ios.make.library.row |
| ios.make.library-layers | Make door open | "Layers" on a G-code Library row `libraryLayers-<id>` | click | Opens the layer preview of that G-code with no slicing. | ios.make.library.row |
| ios.make.library-tools | Make door open | Slicer settings / CAD options bar on each Library row (FileToolsBar, compact) no id | click | Opens the slicer settings or CAD options for that file; opening never slices. | ios.make.library.row |
| ios.make.library-add-list | Make door open | "Add to list" on a Library row `libraryAddToList-<id>` | click | Opens the Add-to-list sheet for that model. | ios.make.library.row |
| ios.make.library-add-queue | Make door open | "Add to queue" on a Library row `libraryAddToQueue-<id>` | click | Opens the queue picker; choosing a queue adds the model. Nothing prints. | ios.make.library.row |
| ios.make.library-delete-swipe | Make door open | Swipe left on a Library row `libraryDelete-<id>` | drag | Raises the delete confirmation for that model (no deletion yet). | ios.make.library.row |
| ios.make.library-context-menu | Make door open | Long-press menu on a Library row: Rename / See it in 3D / Ask me again about this file / Delete | right-click | Rename opens the rename sheet; See it in 3D opens the viewer; "Ask me again" (only for files left in place) forgets the answer and says nothing was moved or deleted; Delete raises the confirmation. | ios.make.library.row |
| ios.make.library-delete-confirm | Make door open | Dialog "Delete <name>?" buttons "Delete" / "Keep it" | click | Delete removes the model on the hub then takes the row off; the message says whether the file stays on the Mac or is deleted with no undo; "Keep it" closes with no change; a hub error shows "That didn't work". | ios.make.library.row |
| ios.make.rename-sheet | Rename sheet | Name field `renameField`, Cancel `renameCancel`, Save `renameSave`, keyboard Done | type | Field opens focused with the current name; Save is disabled when empty, unchanged or over 200 characters (then `renameTooLong` shows); Save or Done renames on the hub and the row updates; Cancel closes with no change. | ios.make.library.row |
| ios.make.problem-alerts | Make | Alerts "That didn't work" and "Done" with an OK button | click | Show the hub's plain-English failure or success sentence; OK closes. | ios.make.home |
| ios.make.ready-to-print | Make | "Ready to print" card per prepared file `makeReady-<job>` | look | Lists each prepared, unqueued file with its printer and size; hidden when none. | ios.make.ready |
| ios.make.ready-add-queue | Make | "Add to queue" on a ready card `makeAddToQueue-<job>` | click | Opens the Add-to-queue sheet for that prepared file. | ios.make.ready |
| ios.make.ready-see-model | Make | "See the model" on a ready card `makeSeeModel-<job>` | click | Opens the viewer on the model the file was prepared from. | ios.make.ready |
| ios.make.ready-tools | Make | Slicer settings bar on a ready card (FileToolsBar) no id | click | Opens settings on the source model, never on the G-code, and never slices. | ios.make.ready |
| ios.make.deeplink-open | Make | `printerpilot://open?id=` link | key | Opens door two, scrolls to and highlights the folder row or Library row, opens the model page for a model file, or says "That model isn't on this hub any more". | ios.make.home |
| ios.make.sheet-dismiss | Make | Drag-down on any Make sheet | drag | Closes it; the Library is re-read after AI search, Meshy and the site stack. | ios.make.prepare |
| ios.arrival.sheet | Arrival sheet | Sheet `arrivalSheet` with name `arrivalName`, source `arrivalSource`, "what I know / don't" `arrivalKnown` | look | Appears when a model is shared in; names it, its source, and what is and is not known (licence, size). | ios.arrival.sheet |
| ios.arrival.add | Arrival sheet | "Add to Library" `arrivalAddButton` | click | Shows "Adding..." and disables itself, then "Added to your Library." `arrivalAddedLine`; a failure shows `arrivalError` and the button stays usable to retry. | ios.arrival.add |
| ios.arrival.not-now | Arrival sheet | "Not now" `arrivalNotNowButton` | click | Closes the sheet and leaves the model counted in Make's "N models waiting" row. | ios.arrival.add |
| ios.arrival.done | Arrival sheet (added) | "Done" `arrivalDoneButton` | click | Finishes and closes; a link that arrived as a bookmark gets no model tools. | ios.arrival.add |
| ios.arrival.file-tools | Arrival sheet (added) | Slicer settings / CAD bar and "how many fit on each printer" summary | click | Opens settings on the new file; the fit summary counts copies per printer. | ios.arrival.sheet |
| ios.arrival.adapt-offer | Arrival sheet (added) | Adapt offer inside the sheet (same controls as ios.adapt.*), "Leave it alone" | click | Runs the adapt flow in place; "Leave it alone" finishes and closes. | ios.arrival.adapt-offer |
| ios.arrival.detent | Arrival sheet | Drag handle | drag | Sheet opens medium and grows to large when the adapt offer appears. | ios.arrival.sheet |
| ios.adapt.sheet | Adapt sheet | Sheet `adaptSheet`, model name `adaptSheetName`, loading `adaptLoading`, unavailable `adaptUnavailable` | look | Opens full height on the model with its picture; shows loading, then the offer; says so if the hub cannot be asked. | ios.adapt.sheet |
| ios.adapt.save-copy | Adapt sheet | "Save a copy" menu `adaptSaveCopy` | click | Menu offers "Save to Files, iCloud Drive or Google Drive" (file exporter) and "Share or AirDrop to a Mac"; only shown for a downloaded copy. | ios.adapt.sheet |
| ios.adapt.offer-printer | Adapt offer | Per-printer button `adaptButton-<printer>[-<option>]` ("Open in Make for <printer>", "Adapt for <printer> <option>") | click | Starts adapting for that printer; notes `adaptNote-<printer>` explain refused rows; progress `adaptProgress` with steps `adaptStep-n` and `adaptElapsed` follow. | ios.adapt.sheet |
| ios.adapt.leave | Adapt offer | "Leave it alone" `adaptLeaveButton` | click | Closes the sheet with nothing adapted. | ios.adapt.sheet |
| ios.adapt.colour-merge | Adapt colour question | "Merge the closest colours" `adaptMergeButton` | click | Opens the model with the closest colours merged to fit the heads; the sentence `adaptMergeSentence` says what merged. | ios.adapt.sheet |
| ios.adapt.colour-one | Adapt colour question | "Open it in one colour" `adaptOneColourButton` | click | Opens the model as a single colour. | ios.adapt.sheet |
| ios.adapt.colour-hand | Adapt colour question | "Sort the colours out myself" / "I'll choose them myself" `adaptSortByHandButton` | click | Opens the hand sorter. | ios.adapt.sheet |
| ios.adapt.colour-suggest | Adapt colour question | "Use my suggestion" `adaptUseSuggestionButton` (mapping rows `adaptMappingRow-<slot>`) | click | Applies the suggested colour-to-head mapping and opens the model. | ios.adapt.sheet |
| ios.adapt.colour-back | Adapt colour question | "Choose a different printer" `adaptColourBackButton` | click | Returns to the printer offer. | ios.adapt.sheet |
| ios.adapt.hand-pick | Adapt hand sorter | Per-colour menu `adaptHandMenu-<slot>` | click | Lists the printer's heads (current one ticked); choosing one assigns that colour to that head. | ios.adapt.sheet |
| ios.adapt.hand-open | Adapt hand sorter | "Open with these colours" `adaptHandOpenButton`, "Back" `adaptHandBackButton` | click | Opens with the hand mapping; Back returns to the colour question. | ios.adapt.sheet |
| ios.adapt.refusal | Adapt refusal | Option buttons `adaptOption-<option>` and "Back to your printers" `adaptBackButton` | click | Option re-runs adaptation with that choice; Back returns to the offer. | ios.adapt.sheet |
| ios.adapt.failure | Adapt failure | "Try again" `adaptRetryButton`, "Back to your printers" `adaptBackButton` | click | Retry repeats the step; Back returns to the offer; the failure sentence is `adaptFailureSentence`. | ios.adapt.sheet |
| ios.adapt.plan-render | Adapt plan card | 3D render of the prepared file `adaptRender` | drag | Turns on drag, zooms on pinch, copies control changes the file this job will slice. | ios.adapt.sheet |
| ios.adapt.plan-summary | Adapt plan card | Title `adaptPlanTitle`, metrics `adaptMetrics`, big changes, `adaptChangeCount`, warnings `adaptWarnings`, "See all changes" disclosure `adaptAllChanges` | click | Shows print time, filament, layers and what was changed; the disclosure expands and collapses the full list; "not sliced yet" `adaptNotSlicedYet` is stated before slicing. | ios.adapt.sheet |
| ios.adapt.slice | Adapt plan card | "Slice it" `adaptSliceButton` | click | Slices on the Mac with progress; disabled while slicing; a failure shows `adaptSliceProblem`; success swaps to the queue button. | ios.adapt.sheet |
| ios.adapt.all-settings | Adapt plan card | "All slicer settings" `adaptAllSettingsButton` | click | Opens the full slicer settings pre-set as prepared, in a sheet; slicing happens from there. | ios.adapt.sheet |
| ios.adapt.queue | Adapt plan card | "Add to the queue" / "Added to the queue" `adaptQueueButton` | click | Adds the sliced job to the queue and becomes a disabled "Added to the queue". Nothing prints. | ios.adapt.sheet |
| ios.adapt.ask-different | Adapt plan card | "Ask for something different" `adaptAskButton` | click | Opens the Ask sheet; disabled with `adaptAskReason` when the hub cannot do it. | ios.adapt.sheet |
| ios.adapt.slice-yourself | Adapt sheet | "Slice it yourself" row `adaptSliceItYourself` | click | Opens the slicing sheet for the file: pick printer, change any setting, send to the queue. | ios.adapt.sheet |
| ios.adapt.workbench-soon | Adapt sheet | "Edit it in the design workbench" card `adaptDesignWorkbench` with Soon pill | look | Explains it is not available yet; not tappable. | ios.adapt.sheet |
| ios.ask.slice-sheet | Ask for a change sheet | Field `askSliceField` with example chips `askExample-<text>`, "Ask" `askSliceSubmit`, "Done" `askSliceDone` | type | Tapping a chip only fills the box; Ask sends the words to the Mac, which proposes changes, checks them and re-slices; Done closes; a failure shows `askSliceProblem`. | ios.ask.design |
| ios.ask.slice-result | Adapt plan card after asking | "As you asked" card `adaptAsked`: delta `askDelta`, "Undo everything I asked" `askUndoAll`, held notes `adaptAskedHeld-<key>` | click | Shows what changed against the earlier slice; Undo all reverts every asked change; items needing his yes are listed as not applied. | ios.ask.design |
| ios.ask.design-sheet | Describe it sheet | Sheet title "Describe it", field `askDesignField`, examples `askExample-<text>`, Close `askDesignClose` | type | Typed or example text fills the box; Close dismisses (blocked while working). | ios.ask.design |
| ios.ask.design-submit | Describe it sheet | "Make it" `askDesignSubmit` | click | Mac designs, builds and checks it (`askDesignWorking`); on success the Built result replaces the form; refusal `askDesignRefused` lists reasons; failure `askDesignFailed`; capability note `askDesignNote`. | ios.ask.design |
| ios.ask.design-options | Describe it sheet | "Show me a few to choose from" `askDesignOptionsDoor` | click | Pushes the several-designs chooser with the same words; disabled while working. | ios.ask.design |
| ios.ask.changes-undo | Ask results | Per-change "Undo" `askUndo-<key>` in the changes list `askChange-<key>`; "NOT CHANGED" `askRefused` | click | Undoes just that change; refused items are listed with their reason. | ios.ask.design |
| ios.ask.design-change | Built result | "Ask for a change" card `designAskCard`: field `askChangeField`, "Ask" `askChangeSubmit`, notice `askChangeNotice` | type | Changes the design's numbers in his words and rebuilds; shows "Working on it..." meanwhile. | ios.ask.design |
| ios.ask.design-undo | Built result | "MADE BY THE AI" card `askMadeByAI` with undo `askUndoDesign` | click | Reverts the AI's last change (or discards the design when it was the first); the result closes if discarded. | ios.ask.design |
| ios.ask.why | Built result | "Ask why" card `askWhyCard`: field `askWhyField`, "Ask" `askWhySubmit`, answer `askWhyAnswer`, failure `askWhyFailed` | type | Answers a question about what was recorded; says "Nothing was changed." | ios.ask.design |
| ios.make.design-list | Designs sheet | Design row `design-<id>` | click | Pushes that design's detail screen (versions, checks). | ios.make.design |
| ios.make.design-states | Designs sheet | "Can't reach your designs" `designProblem`, "No designs yet" `designEmpty` | look | States the cause; no button (recover via the toolbar buttons or reopen). | ios.make.design |
| ios.make.design-close | Designs sheet | Close `designsClose` | click | Dismisses the sheet. | ios.make.design |
| ios.make.design-ask | Designs sheet | Sparkles "Describe a design" `askDesignButton` | click | Opens the Describe it sheet; the list reloads on dismiss. | ios.make.design |
| ios.make.design-steps | Designs sheet | List-numbers "Design by steps" `stepDesignButton` | click | Opens the step-by-step CAD workbench full screen; the list reloads on dismiss. | ios.make.design |
| ios.make.design-new | Designs sheet | Plus "Start a new design" `newDesignButton` | click | Opens the shape picker sheet; building a shape closes it and shows the result. | ios.make.design |
| ios.make.shapes-first | Start from a shape sheet | Sheet `shapesFirstSheet` / `NewDesignSheet`, shape grid, Close `newDesignClose` | click | Shows the shapes; choosing one opens its editor; Close dismisses (blocked while building); a built design opens the result sheet and closing that closes everything. | ios.make.prepare |
| ios.make.design-result-done | Built result | "Done" `designResultDone` and "Edit the steps" `editStepsButton` | click | Done closes; Edit the steps opens the workbench full screen for designs that have steps. | ios.make.design |
| ios.make.design-detail | Design detail | Checks list `check-<name>`, summary `designSummary`, error `designDetailProblem` | look | Shows each check passed, failed or unknown; a failed load says "Can't show this design". | ios.make.design |
| ios.aisearch.sheet | AI search sheet | Close `aiSearchClose`, title "AI search" | click | Closes the sheet; the Library is re-read. | ios.aisearch.run |
| ios.aisearch.field | AI search | Description field `aiSearchField` | type | Takes a sentence like "a bendy dragon for my desk". | ios.aisearch.run |
| ios.aisearch.find | AI search | "Find" `aiSearchGo` | click | Disabled until the words are not blank; starts the live search with stage text `aiSearchStage`/`aiSearchLive` and a cancel. | ios.aisearch.run |
| ios.aisearch.recent | AI search | Recent searches list `aiSearchRecent` | click | Tapping reopens that past search's shortlist (spinner on the row); failures show `aiSearchPastProblem`. | ios.aisearch.run |
| ios.aisearch.recent-delete | AI search | Swipe a recent search, "Delete" | drag | Deletes that past search from the list. | ios.aisearch.run |
| ios.aisearch.cancel | AI search | "Cancel" / stop `aiSearchCancel` | click | Stops the running search and returns to the form (or keeps the finds so far). | ios.aisearch.run |
| ios.aisearch.shortlist | AI search | Shortlist `aiSearchShortlist` with overview `aiSearchOverview`, picked label, "Describe it again" `aiSearchRefine` | click | Shows the AI's different-direction picks; Describe it again puts the words back in the box. | ios.aisearch.run |
| ios.aisearch.pick | AI search | Result card `aiSearchPick-<id>` (picture, site, designer, why, figures, time note) | click | Opens that model's site page in a sheet with its own Close `aiSearchSiteClose`; "Print this" there hands the model to Make and closes the search. | ios.aisearch.run |
| ios.aisearch.similar | AI search | "More like this" `aiSearchSimilar-<id>` | click | Finds models close to that one ("Finding ones close to ..."), then shows them under `aiSearchCloseLabel`; disabled while a lookup runs. | ios.aisearch.run |
| ios.aisearch.back | AI search | "Back to the first list" `aiSearchBack` | click | Returns from the "close to" list to the first shortlist. | ios.aisearch.run |
| ios.aisearch.see-all | AI search | "See everything on both sites" `aiSearchSeeAll` | click | Opens the Search both sheet with the same keywords. | ios.aisearch.run |
| ios.aisearch.again | AI search | "Search again" `aiSearchAgain` | click | Clears the result and returns to the form. | ios.aisearch.run |
| ios.aisearch.keyword-fallback | AI search | Keyword results `aiSearchKeywordResults`, notice `aiSearchKeywordNotice`, "Search both sites directly" `aiSearchKeywordSites` | click | When the AI cannot judge, plain keyword results are shown with the reason; the button opens Search both. | ios.aisearch.run |
| ios.aisearch.states | AI search | Failure `aiSearchFailure`, still looking `aiSearchStillLooking`, finished `aiSearchFinished`, site problem `aiSearchSiteProblem`, unjudged `aiSearchUnjudged`, no picture `aiSearchNoPicture` | look | Each state is told in words; a site that did not answer is named. | ios.aisearch.run |
| ios.make.searchboth | Search both sheet | Field `searchBothField`, "Search both" `searchBothGo`, keyboard Search | type | Go is disabled for blank text; submits to show both sites' results. | ios.make.home |
| ios.make.searchboth-switch | Search both sheet | Site picker `searchBothPicker` (the four model sites) | click | Switches which site's results are on top without reloading the others; the notice `searchBothNotice` explains why it is open. | ios.make.home |
| ios.make.searchboth-close | Search both sheet | Close `searchBothClose` | click | Closes the sheet. | ios.make.home |
| ios.site.home-title | Site home | Title `siteTitle` | click | Scrolls the feed to the top. | ios.site.home |
| ios.site.open-browser | Site home | Safari icon `siteOpenInBrowser` | click | Opens the site's own web page in the in-app browser page. | ios.site.web |
| ios.site.switch | Site home | Site picker (the four model sites) | click | Switches site and reloads its feed and filters. | ios.site.home |
| ios.site.search | Site home | Search field `siteSearch`, keyboard Search, clear X "Clear search" | type | Submitting searches that site; the X clears and shows the default feed. | ios.site.search-filter |
| ios.site.interest-chip | Site home | Interest chips (horizontal row) | click | Selects a category and reloads; the chosen chip scrolls into view and is highlighted; a search overrides the highlight. | ios.site.home |
| ios.site.quick-chips | Site home | "On my printers", "Ready-made file", "My filament" chips `siteQuickPrinters`, `siteQuickReadyFile`, `siteQuickFilament` | click | Toggles that filter and reloads; each is drawn only when the site supports it. | ios.site.home |
| ios.site.mine | Site home | "Mine" menu `siteMine` | click | Lists Mine kinds (e.g. likes, collections); choosing shows them, "Back to everything" returns; signed-out shows the sign-in prompt. | ios.site.mine |
| ios.site.sort | Site home | Sort button `siteSort` | click | Opens the sort sheet; picking an option closes it and reloads sorted; disabled when the site has no sorts. | ios.site.search-filter |
| ios.site.filters | Site home | Filter button `siteFilters` with count badge | click | Opens the filter sheet. | ios.site.search-filter |
| ios.site.filter-sheet | Filter sheet | Chips (multi, single, toggle), range slider `SiteRangeSlider`, "Expand/Hide" fold, "Reset" `siteFilterReset`, "Confirm" `siteFilterConfirm` | drag | Chips toggle on and off; slider handles drag to set a range; Reset clears all; Confirm closes and reloads with the filters. | ios.site.search-filter |
| ios.site.card | Site feed | Model card (SiteLink) | click | Pushes that model's native page. | ios.site.cards |
| ios.site.card-menu | Site feed | Long-press a card: "Add to list" `siteCardAddToList-<id>`, "Add to queue" `siteCardAddToQueue-<id>`, "Add to Library" `siteCardAddToLibrary-<id>` | right-click | List opens the Add-to-list sheet; queue opens the queue picker; Library downloads into the Library and offers "Open in Make" in an "In your Library" alert; refusals name the reason with "Open on <site>". | ios.site.cards |
| ios.site.personal-use | Site feed / model page | Alert "For personal prints only. Continue?" Continue / Cancel | click | Continue proceeds with a non-commercial-licence model; Cancel does nothing. | ios.site.home |
| ios.site.back-to-top | Site home | "Back to top" pill `siteBackToTop` | click | Appears after scrolling down; scrolls to the top. | ios.site.home |
| ios.site.refresh | Site home | Pull down | drag | Reloads the feed. | ios.site.home |
| ios.site.more-retry | Site home | "Try again" under the feed | click | Retries loading the next page; infinite scroll loads more as the last cards appear. | ios.site.home |
| ios.site.problem | Site home | Problem card with "Try again" and open-on-site link; "Saved on this phone / Recently viewed" cards | click | Offline or failed feeds say why, retry reloads, saved copies still open. | ios.site.home |
| ios.site.collection | Site home (Mine > Collections) | Collection card `siteCollection-<id>`, back `siteCollectionBack` | click | Opens a collection; back returns to collections. | ios.site.mine |
| ios.site.signin-prompt | Site home | "Sign in to <site>" `siteMineSignIn` | click | Opens the sign-in sheet over the site's login page; Done `siteSignInDone` closes and the Mine view reloads. | ios.site.mine |
| ios.site.signin-sheet | Sign-in sheet | Banner plus in-app web login, "Done" `siteSignInDone` | click | Signs in without PrinterPilot seeing the password; a model downloaded here is handed to Make. | ios.site.mine |
| ios.site.model-share | Site model page | Share icon "Share" | click | Opens the iOS share sheet with the page link. | ios.site.model |
| ios.site.model-browser | Site model page | Safari icon "Open in browser" | click | Opens the site's web page in the in-app browser. | ios.site.model |
| ios.site.model-gallery | Site model page | Picture carousel; tap a picture | click | Opens the full-screen zoom gallery (the shared engine): swipe between pictures only at 1x (a zoomed picture pans instead), pinch to zoom (1x to 5x, where the fingers are), double-tap zooms in and out, swipe down at 1x closes, close button. The full-size picture is loaded while it is on show. Proved by `ZoomablePhotoUITests`. | ios.site.model |
| ios.site.model-designer | Site model page | Designer row | click | Pushes the designer page with their models, loading more on scroll. | ios.site.model |
| ios.site.model-profile | Site model page | Print-profile row `siteProfile-<id>` / file row | click | Chooses which profile or file "Print this" will use; the chosen row is highlighted and the bar reads "Prints: <name>". | ios.site.model |
| ios.site.model-change | Site model page | "Change" menu in the bottom bar `siteChange` | click | Lists the other profiles/files, current one ticked; picking switches the choice. | ios.site.model |
| ios.site.model-description | Site model page | "Show more" / "Show less" | click | Expands or collapses the description. | ios.site.model |
| ios.site.model-comments | Site model page | "All comments" link | click | Pushes the comments page, loading more on scroll. | ios.site.model |
| ios.site.model-more | Site model page | Ellipsis menu `siteModelMore`: "Add to list" `siteModelAddToList`, "Add to queue" `siteModelAddToQueue` | click | Adds this model to a list or opens the queue picker; disabled while busy. | ios.site.model |
| ios.site.model-library | Site model page | "Add to Library" `siteAddToLibrary` | click | Downloads the model into the Library with a busy line; then shows "In your Library" with an "Open" button `siteAddedToast`; failure shows a sentence and "Open on <site>". | ios.site.model |
| ios.site.model-print | Site model page | Primary button `sitePrintThis` (label from the page, e.g. "Print this") | click | Downloads the chosen file and hands it to Make, which opens the model page; where the site needs its own download it opens the site page instead. | ios.site.model |
| ios.site.web-nav | Site web browser page | Bottom bar Back, Forward, Home (`<site> home`) | click | Moves through the in-app web page history, or loads the site's home. | ios.site.web |
| ios.site.web-add | Site web browser page | Bottom bar add menu `siteAddMenu`: "Add to list" `siteAddToList`, "Add to queue" `siteAddToQueue` | click | Reads the model open in the web page and adds it; if none is open, the alert "Open a model first" has an OK. | ios.site.web |
| ios.site.web-download | Site web browser page | Tap a download link on the site | click | Downloads and sends to Make; status line `siteStatus` shows progress or failure; "OK" dismisses it; `sitePromoWarning` warns of a deal-page. | ios.site.web |
| ios.site.web-zip | Site web browser page | ZIP entry list `siteZipChoice` | click | Chooses which model inside a downloaded archive to add; disabled while busy. | ios.site.web |
| ios.site.web-save-copy | Site web browser page | "Save a copy" menu `siteSaveCopy` | click | Offers Save to Files or Share/AirDrop for the held copy. | ios.site.web |
| ios.site.web-popup | Site web browser page | Pop-up sheet with Cancel `sitePopupCancel` | click | Shows a site login pop-up; Cancel closes it. | ios.site.web |
| ios.lists.new | Make lists section | Plus "New list" `listsNew` | click | Opens a "New list" alert with a name field, "Make it" and "Cancel"; blank names do nothing; the list appears in the section. | ios.lists.index |
| ios.lists.row | Make lists section | List row `listRow-<id>` | click | Pushes that list's detail page. | ios.lists.index |
| ios.lists.unavailable | Make lists section / Add to list | "Lists are not available" `listsUnavailable` | look | Explains why; no retry button. | ios.lists.index |
| ios.lists.item | List detail | Item tile `listItem-<id>` | click | Opens a menu: "Queue this", "Open the page" (links), "Move to another list", "Remove from this list"; a model gone from the Library says so. | ios.lists.item |
| ios.lists.item-queue | List detail | "Queue this" | click | Opens the queue picker and adds the item to the chosen queue. | ios.lists.item |
| ios.lists.item-move | List detail | "Move to another list" then a list button `moveItemTo-<id>`, Cancel | click | Moves the item and closes; a failure shows `listNotice`. | ios.lists.item |
| ios.lists.item-remove | List detail | "Remove from this list" | click | Takes the item off that list only. | ios.lists.item |
| ios.lists.menu | List detail | Ellipsis `listMenu`: Rename, Reorder, Delete list | click | Rename opens an alert with name field and Save/Cancel; Reorder (only with 2+ items) opens a drag-to-reorder sheet with Done; Delete list asks "Delete this list?" saying models stay in the Library. | ios.lists.index |
| ios.lists.reorder | List detail > Reorder | Drag handles on rows | drag | Moves an item; the new order is saved. | ios.lists.item |
| ios.lists.refresh | List detail | Pull down | drag | Re-reads the lists. | ios.lists.index |
| ios.lists.states | List detail | "Nothing on this list yet" `listEmpty`, "This list is gone" line, `listNotice` | look | Empty list tells him how to add; a deleted list says it is gone (use Back). | ios.lists.index |
| ios.lists.add-sheet | Add to list sheet | List buttons `listPick-<id>`, "A new list" field `listNewName`, "Make the list and add it" `listNewAdd`, Close | click | Adds the model to that list or to a new one; result `listAddResult` shows success (sheet closes after a moment) or failure; buttons disabled while working. | ios.lists.index |
| ios.macfiles.sheet | Prepare a file sheet | Close X | click | Dismisses the sheet. | ios.macfiles.browse |
| ios.macfiles.place | Mac file browser | Place row `place-<id>` (PrinterPilot folder, Mac folders, cloud drives) | click | Opens that place and lists its files; notes `printerPilotFolderNote`, `cloudDrivesMissingNote` explain missing drives. | ios.macfiles.browse |
| ios.macfiles.phone | Mac file browser | "This phone" `placePhone` | click | Opens the iOS file picker for model files; a file that cannot be opened shows a sentence to copy it into Files first. | ios.macfiles.browse |
| ios.macfiles.folder | Mac file browser | Folder row `file-<name>` | click | Opens the folder, adds a breadcrumb. | ios.macfiles.browse |
| ios.macfiles.file | Mac file browser | Model file row `file-<name>` | click | Asks the hub what opening means; inside the PrinterPilot folder or previously answered it goes straight on, else the folder question sheet opens; non-model rows are dimmed and disabled. | ios.macfiles.browse |
| ios.macfiles.back | Mac file browser | Back `fileBrowserBack` | click | Goes up one folder; native back is hidden while inside a listing. | ios.macfiles.browse |
| ios.macfiles.sort | Mac file browser | Sort menu `fileBrowserSort` | click | Choose Name or Date modified; the list re-orders. | ios.files.folder.list |
| ios.macfiles.crumbs | Mac file browser | Breadcrumb "Places" `crumb-places` and folder crumbs | click | Jumps to Places or that ancestor folder. | ios.macfiles.browse |
| ios.macfiles.states | Mac file browser | `fileBrowserUnavailable`, `fileBrowserProblem`, `fileBrowserEmpty`, "Try again" | click | Says why the Mac could not be read; Try again re-loads places. | ios.macfiles.browse |
| ios.macfiles.folder-question | Folder question sheet | Option buttons `folderChoice-<choice>` (move, copy, leave), "Not now" `folderQuestionNotNow`, "Continue" `folderQuestionContinue` | click | Each option states its consequence; choosing runs it with a spinner, then notes `folderQuestionNote` and Continue picks the file; failures show `folderQuestionProblem`; Not now closes. | ios.macfiles.browse |
| ios.make.prepare-chosen | Prepare a file (model chosen) | 3D viewer; "Get it ready for a printer" `prepareFileButton`; "Slice it with my own settings" `sliceFileButton`; "Choose a different file" `chooseFileButton`; problem `prepareProblem` | click | Get ready opens the Adapt sheet; Slice opens the slicing sheet; Choose different returns to the browser; buttons disabled while working. | ios.make.prepare |
| ios.make.prepare-gcode | Prepare a file (G-code chosen) | "Add to the queue" `queueGcodeButton`; "Choose a different file" `chooseFileButton` | click | Queue reads which printer it was made for and adds it to a queue; nothing prints; Choose different returns. | ios.make.prepare |
| ios.make.printrender-picture | Print render sheet | Picture of the print `printRenderPicture` | click | Opens the picture large (flat picture) or the 3D/layers view; Done `printRenderDone` closes. | ios.make.ready |
| ios.make.printrender-actions | Print render sheet | "See it in 3D" `printRenderSee3D`, "Layers" `printRenderLayers`, "Add to the queue" `printRenderQueue` | click | See it in 3D opens the viewer on the model or kept G-code; Layers opens the layer preview; queue opens the Add-to-queue sheet. | ios.make.ready |
| ios.make.printrender-states | Print render sheet | Loading `printRenderLoading`, fetching `printRenderFetching`, nothing kept `printRenderNothingKept`, not found `printRenderNotFound` | look | Each tells whether the hub is getting the G-code, has nothing kept, or cannot find the model. | ios.make.ready |
| ios.make.findoriginal | Print render sheet | "Find the original" `printFindOriginal`; Find original sheet candidates `findOriginalLocal-<name>`, `findOriginalOnline-<n>`, Done, Try again | click | Searches the Mac and MakerWorld/Printables for the source model; choosing a candidate links it and the sheet closes; `findOriginalNothing` says none found. | ios.make.prepare |
| ios.modelwork.sheet | Change a model sheet | Library rows `modelWorkModel-<id>`, ticked when chosen; Done | click | Choosing a model selects it (tick) and shows its detail; Done closes; unreadable models show their problem line. | ios.modelwork.tools |
| ios.modelwork.library-states | Change a model | `modelWorkLibraryError` with "Try again", `modelWorkLibraryEmpty`, STEP-file rows | click | Error offers retry; empty explains how to add models. | ios.modelwork.tools |
| ios.modelwork.step | Change a model | "Make printable" `modelWorkMakePrintable-<id>` | click | Converts a STEP file to a printable model saved in the Library, spinner meanwhile; error `modelWorkStepError`. | ios.modelwork.tools |
| ios.modelwork.look-inside | Change a model | "Look inside" `modelWorkLookInside` | click | Mac reads the model (`modelWorkLooking`); shows tiles `modelWorkTile-<id>`, parts `modelWorkPart-<n>`, colours, watertight status; unreadable models say `modelWorkCannotEdit`. | ios.modelwork.tools |
| ios.modelwork.canvas | Change a model | 3D canvas `modelWorkCanvas` | drag | Drag turns, pinch zooms, a tap picks a point per the tap mode; marked points drawn in the accent colour. | ios.modelwork.tools |
| ios.modelwork.tap-mode | Change a model | Tap-mode picker `modelWorkTapMode` (Look, Hole, Shape, Letters, Lay flat, Measure) | click | Switches what a tap does and shows its help line; hit result in `modelWorkTapNote`. | ios.modelwork.tools |
| ios.modelwork.lay-flat | Change a model | "Lay this face flat" `modelWorkLayFlat` | click | Appears in Lay flat mode after a tap; saves a new model sitting on that face. | ios.modelwork.tools |
| ios.modelwork.measure | Change a model | "Snap to the nearest corner" toggle `modelWorkMeasureSnap`; result `modelWorkMeasurement` | click | Two taps give the distance and per-axis split; toggling re-measures; error `modelWorkMeasureError`. | ios.modelwork.tools |
| ios.modelwork.emboss | Change a model | Lettering field `modelWorkEmbossText`, Raised/Engraved `modelWorkEmbossMode`, "Put it on" `modelWorkEmbossApply` | type | Adds the text at the tapped spot as a new model; error `modelWorkEmbossError`. | ios.modelwork.tools |
| ios.modelwork.verbs | Change a model | Turn axis `modelWorkTurnAxis`, degrees `modelWorkTurnDegrees`, "Turn" `modelWorkRotate`, mirror axis `modelWorkMirrorAxis`, "Mirror" `modelWorkMirror`, "Split" `modelWorkSplit` | click | Each saves a new model in the Library and shows it; the original is unchanged; busy overlay `modelWorkTransforming`; error `modelWorkTransformError`. | ios.modelwork.tools |
| ios.modelwork.steps | Change a model | "Add a change" `modelWorkAddStep`, per-change "Remove" `modelWorkRemove-<n>`, op picker `modelWorkOp-<n>`, part/axis/shape pickers and number fields, name field `modelWorkName`, "Make the change" `modelWorkMake` | type | Builds up to the allowed number of stretch/hole steps; Make saves a new model (up to two minutes); `modelWorkDone` reports; `modelWorkEditError` on failure. | ios.modelwork.tools |
| ios.modelwork.mesh | Change a model | "Cut into or add onto" `meshToggle`, op `meshOp`, tool kind `meshToolKind`, shape `meshShape`, axis `meshAxis`, "Right through the model" `meshThrough`, "Stand it on top" `meshRestOnTop`, model picker `meshToolModel`, name `meshName`, "Make it" `meshMake` | click | Opens a form that cuts a hole or adds a shape/second model; Make saves a new model; `meshDone`, `meshError`, `meshFlattenWarning` report. | ios.modelwork.tools |
| ios.meshy.sheet | Meshy sheet | Close/Done `meshyClose` | click | Closes ("Done" once finished); a running job keeps going on the Mac and the Library is re-read. | ios.meshy.design |
| ios.meshy.prompt | Meshy sheet | Prompt box `meshyPrompt` with example chips `askExample-<text>`, counter "n of 800 characters" | type | Examples fill the box; the counter turns red above 800. | ios.meshy.design |
| ios.meshy.printer | Meshy sheet | "Check it against" menu `meshyPrinter` | click | Shown with 2+ printers; picks which printer the result is checked against, current ticked. | ios.meshy.design |
| ios.meshy.submit | Meshy sheet | "Make it" `meshySubmit` | click | Disabled for blank or over-long text; sends to Meshy (`meshyStarting`), then shows running status `meshyRunning`, progress `meshyProgress`, elapsed `meshyElapsed`, trouble `meshyTrouble`. | ios.meshy.design |
| ios.meshy.failed | Meshy sheet | "Change the description" `meshyAgain`, `meshyFailed`/`meshyFailReason`/`meshySaid` | click | Returns to the form keeping the prompt. | ios.meshy.design |
| ios.meshy.lost-touch | Meshy sheet | "Lost touch with your Mac" `meshyLostTouch` | look | Explains the job is still running; no button, reopen later. | ios.meshy.design |
| ios.meshy.done | Meshy sheet | "It is in your Library" `meshyDone`, credits `meshyCredits`, verdict `meshyVerdict`, summary `meshySummary`, checks `meshyCheck-<name>` | look | Shows what the Mac found out about printability. | ios.meshy.design |
| ios.settings.open-close | Settings (home) | Close X in the top bar `Close settings` | click | Dismisses Settings and returns to the tab the user came from. | ios.settings.connection |
| ios.settings.account-signed-in-look | Settings (home) | "Your account" card, signed-in state `accountSignedIn`, `signedInName` | look | Shows the signed-in name (or "Signed in with Apple" when Apple gave none, with the plain explanation) and which Mac the printers are on. | ios.settings.account |
| ios.settings.account-signed-out-look | Settings (home) | "Your account" card, signed-out or demo state `accountSignedOut` | look | Says "Not signed in" or "Using the demo" with a one-line reason to sign in. | ios.settings.account |
| ios.settings.account-sign-in | Settings (home) | `Sign in` button `signInButton` (signed out) | click | Opens the connect screen (Sign in with Apple, find my Mac, connect by address, pair code). | ios.settings.account |
| ios.settings.account-sign-out | Settings (home) | `Sign out` button `signOutButton` | click | Asks "Sign out?" with "Sign out" and "Stay signed in"; this phone only forgets the hub. | ios.settings.account |
| ios.settings.account-sign-out-confirm | Settings (home) | Confirmation `Sign out` (destructive) / `Stay signed in` in the dialog | click | "Sign out" clears the hub from this phone and the card flips to signed out; "Stay signed in" closes the dialog and changes nothing. | ios.settings.account |
| ios.settings.account-delete-open | Settings (home) | `Delete my account` red row `deleteAccountButton` | click | Opens the Delete account sheet that says what is lost and what stays on the Mac. | ios.settings.account |
| ios.settings.account-delete-type | Delete account sheet | Text field `deleteConfirmField` | type | Typing DELETE enables the red button; anything else leaves it disabled. | ios.settings.account |
| ios.settings.account-delete-confirm | Delete account sheet | `Delete my account` red button `confirmDeleteButton` | click | With DELETE typed, deletes the account, closes the sheet and shows a "Done" alert with the hub's own words about what was deleted; on failure a red sentence `deleteFailure` appears and the sheet stays open. | ios.settings.account |
| ios.settings.account-delete-cancel | Delete account sheet | `Keep my account` button `cancelDeleteButton` | click | Closes the sheet with nothing deleted. | ios.settings.account |
| ios.settings.account-delete-done-ok | Settings (home) | "Done" alert, `OK` button | click | Dismisses the alert. | ios.settings.account |
| ios.settings.appearance-menu | Settings (home) | `Light or dark` menu `appearanceMenu`, items `appearance-<choice>` | click | Opens a menu with every appearance choice, the current one ticked; picking one changes the whole app's look at once and the row shows the new answer. | ios.settings.appearance |
| ios.settings.textsize-menu | Settings (home) | `Text size` menu `textSizeMenu`, items `textSize-<choice>` | click | Opens a menu with every text size, current ticked; picking one resizes text across the app and the row shows the new answer. | ios.settings.appearance |
| ios.settings.ai-helpers-open | Settings (home) | `AI helpers` row `openAIHelpers` | click | Pushes the AI helpers screen; the subtitle reads "Checking…", "Connect your Mac first", "Couldn't check", "None set up yet" or "<name> is set up" from the hub's real answer. | ios.settings.ai |
| ios.settings.memory-open | Settings (home) | `What the assistant remembers` row `openAssistantMemory` | click | Pushes the assistant-memory screen. | ios.settings.memory |
| ios.settings.notifications-open | Settings (home) | `Notifications` row `openNotifications` | click | Pushes the notification switches screen. | ios.settings.notifications |
| ios.settings.privacy-link | Settings (home) | `Privacy policy` row `privacyLink` | click | Opens the privacy policy page in the browser. Shown only when the build sets it. | ios.settings.about |
| ios.settings.terms-link | Settings (home) | `Terms of use` row `termsLink` | click | Opens the terms page in the browser. Shown only when the build sets it. | ios.settings.about |
| ios.settings.contact-link | Settings (home) | `Contact us` row `contactLink` | click | Opens a new email to the support address in the Mail app. Shown only when the build sets it. | ios.settings.about |
| ios.settings.advanced-open | Settings (home) | `Advanced` row `advancedConnectButton` | click | Opens the "connect to your hub by address" sheet. | ios.settings.connection |
| ios.settings.version-look | Settings (home) | Footer text `settingsVersion` | look | Shows "PrinterPilot <version> (<build>)". | ios.settings.about |
| ios.settings.connect-card | Connection sheet (not signed in or demo) | Connect card (Sign in with Apple `signInWithAppleButton`, `pairSetUpButton`, `pairLookAgain`, `pairByAccountButton`, `pairShowAdvanced`, `pairChooseHub<n>`) | click | Each route either connects the made-up Mac or shows a plain reason it could not; detailed in the Pairing part, here only proving the card is present inside the sheet. | ios.settings.connection |
| ios.settings.pair-code-type | Connection sheet (no Mac) | Pair code field `pairCodeField` | type | Accepts a 12-character code, upper-cased. | ios.settings.mac |
| ios.settings.pair-code-connect | Connection sheet (no Mac) | `Connect` button `pairCodeConnect` | click | Disabled while empty; with a code it looks the code up and shows the safety-check screen, or a red reason if the code is wrong or expired. | ios.settings.mac |
| ios.settings.pair-code-confirm | Connection sheet (safety check) | `They match, connect` `pairFingerprintConfirm` | click | Pairs with the Mac and closes the sheet; a failure shows a red sentence and returns to the code step. | ios.settings.mac |
| ios.settings.pair-code-reject | Connection sheet (safety check) | `They are different` `pairFingerprintReject` | click | Throws the candidate away, clears the code and says nothing was sent to the Mac. | ios.settings.mac |
| ios.settings.pair-show-code | Connection sheet (connected) | `Show a code for another phone` `showPairCode` | click | Asks the Mac for a one-time code and shows it with its safety characters and the 15-minute note; a failure shows a red reason. | ios.settings.mac |
| ios.settings.connected-look | Connection sheet (connected) | Hub card `connectedToName`, `connectionRoute`, `pushProblem` | look | Shows "Connected to <Mac name>", the route in use, and any red relay or push problem. | ios.settings.connection |
| ios.settings.forget-mac | Connection sheet (connected, signed in) | `Forget this Mac` `forgetMacButton` | click | Asks "Forget <Mac>?" with an explanation. | ios.settings.mac |
| ios.settings.forget-mac-confirm | Connection sheet | Dialog `Forget this Mac` (destructive) `forgetMacConfirm` / `Cancel` | click | Confirm hands the Mac back and returns to the unconnected state; Cancel changes nothing; a failure shows `forgetMacMessage`. | ios.settings.mac |
| ios.settings.address-expand | Connection sheet | `Advanced: connect by address` disclosure `advancedToggle` | click | Expands or folds the address and token fields. | ios.settings.connection |
| ios.settings.address-type | Connection sheet | Address field `hubAddressField` and Token field `hubTokenField` | type | Accepts the Mac's address and token; the token is hidden. | ios.settings.connection |
| ios.settings.address-save | Connection sheet | `Save` `saveHubButton` | click | Disabled while the address is empty; a good address is stored and the sheet closes and the app connects; a bad one shows a red "does not look right" line. | ios.settings.connection |
| ios.settings.address-test | Connection sheet | `Test connection` button (no id) | click | Shows a green "Connected. Hub version ..." card or a red reason card; says if the kill switch is on. | ios.settings.connection |
| ios.settings.disconnect | Connection sheet | `Disconnect from hub` button (no id) | click | Clears the saved address and token at once and the sheet shows the unconnected cards. | ios.settings.connection |
| ios.settings.about-look | Connection sheet | About card `aboutConnection`, `recordingSpace` | look | Shows version, connection kind, alert count, printer count and recorder free space. | ios.settings.about |
| ios.settings.connection-close | Connection sheet | Close X `Close settings` | click | Dismisses the sheet. | ios.settings.connection |
| ios.settings.notify-toggle | Notifications | Switch per alert kind `notify-<event>` | click | Flips whether that alert reaches this phone; turning one ON asks iOS for notification permission once, turning OFF asks nothing. | ios.settings.notifications |
| ios.settings.notify-sync-retry | Notifications | `Send to my Mac again` `notifySyncRetry` (shown only when the Mac never heard) | click | Re-sends the switch choices to the Mac and the red sentence goes away on success. | ios.settings.notifications |
| ios.settings.notify-aicheck | Notifications | Per-printer switch `aiCheck-<printer>` under "Camera check: plate looks empty" | click | Turns the empty-plate camera watch on or off for that printer on the Mac; a failure shows `aiCheckError`. | ios.settings.notifications |
| ios.settings.notify-back | Notifications | Back chevron in the navigation bar | click | Returns to Settings. | ios.settings.notifications |
| ios.settings.ai-state | AI helpers | Loading, `aiNoHub`, `aiTooOld`, `aiFailed` cards | look | Each state shows its own plain words; the failed card has a `Try again` button that reloads the list. | ios.settings.ai |
| ios.settings.ai-retry | AI helpers | `Try again` in the "Couldn't reach your hub" card | click | Asks the hub again and shows the list when it answers. | ios.settings.ai |
| ios.settings.ai-helper-open | AI helpers | One row per helper `aiHelper-<id>` | click | Opens that helper's detail screen with its status line `aiStatus`. | ios.settings.ai |
| ios.settings.claude-sign-in-start | AI helpers | `Sign in` per Claude sign-in `claudeSignIn-<id>` | click | Starts the Claude sign-in flow and shows steps 1 and 2. | ios.settings.claude |
| ios.settings.claude-use | AI helpers | `Use this one` `claudeUse-<id>` | click | Switches PrinterPilot to that signed-in Claude on the Mac and the "In use" tag moves. | ios.settings.claude |
| ios.settings.claude-open-page | AI helpers (sign-in flow) | `Open Claude` `claudeOpenPage` | click | Opens Claude's sign-in page in the browser. | ios.settings.claude |
| ios.settings.claude-code-type | AI helpers (sign-in flow) | Code field `claudeCodeField` | type | Accepts the pasted code. | ios.settings.claude |
| ios.settings.claude-paste | AI helpers (sign-in flow) | `Paste` `claudePaste` | click | Fills the code field from the clipboard. | ios.settings.claude |
| ios.settings.claude-finish | AI helpers (sign-in flow) | `Finish` `claudeFinish` | click | Disabled while the code is empty; sends the code, clears the field, and shows "Finishing sign-in…" then the result `claudeResult`. | ios.settings.claude |
| ios.settings.claude-cancel | AI helpers (sign-in flow) | `Cancel` `claudeCancel` | click | Abandons the sign-in and clears the code. | ios.settings.claude |
| ios.settings.ai-model-type | AI helper detail (Claude) | Model name field `aiModelField` | type | Accepts a model name; Save stays disabled while empty or unchanged. | ios.settings.ai |
| ios.settings.ai-save | AI helper detail (Claude) | `Switch Claude on` / `Save changes` `aiSave` | click | Saves the model name on the Mac; first time it also makes Claude the default; a green or red notice `aiNotice` shows the result. | ios.settings.ai |
| ios.settings.ai-make-default | AI helper detail | `Use <name> for PrinterPilot` `aiMakeDefault` | click | Makes that helper the one PrinterPilot asks. | ios.settings.ai |
| ios.settings.ai-test | AI helper detail | `Test it` `aiTest` | click | Asks the helper a test question and shows a green or red notice. | ios.settings.ai |
| ios.settings.ai-remove | AI helper detail | `Remove <name>` `aiRemove` | click | Asks "Remove <name>?" first. | ios.settings.ai |
| ios.settings.ai-remove-confirm | AI helper detail | Dialog `Remove it` (destructive) / `Keep it` | click | Remove takes the helper off the Mac; Keep closes the dialog. | ios.settings.ai |
| ios.settings.memory-states | Assistant memory | Loading, "Can't load these" card, `assistantMemoryEmpty`, `assistantMemoryPromise`, `assistantMemoryFailure` | look | Shows the right plain sentence for loading, an old hub, no notes, the promise text, or a failed delete. | ios.settings.memory |
| ios.settings.memory-refresh | Assistant memory | Pull down on the list | drag | Reloads the notes from the Mac. | ios.settings.memory |
| ios.settings.memory-delete-one | Assistant memory | `Delete` on a note `assistantMemoryDelete-<id>` | click | Deletes that one note from the Mac and removes its row. | ios.settings.memory |
| ios.settings.memory-forget-all | Assistant memory | `Forget everything` `assistantMemoryForgetAll` | click | Asks "Forget everything?" ("cannot be undone"). | ios.settings.memory |
| ios.settings.memory-forget-all-confirm | Assistant memory | Dialog `Forget everything` (destructive) / `Cancel` | click | Forget deletes every note and shows the empty state; Cancel changes nothing. | ios.settings.memory |
| ios.chat.tab-look | Chat tab | Tab strip `chatTabStrip`, each tab `chatTab-<thread>` | look | Shows numbered tabs with a status dot and title; the open one is highlighted. | ios.chat.tabs |
| ios.chat.tab-select | Chat tab | Tab `chatTab-<thread>` | click | Opens that conversation and its draft. | ios.chat.tabs |
| ios.chat.tab-new | Chat tab | `+` button `chatTab-new` | click | Opens a fresh empty conversation and focuses the composer; a second tap while it is being made does nothing. | ios.chat.tabs |
| ios.chat.tab-new-menu | Chat tab | Long-press on `+`, menu `New tab` | right-click | Same as tapping `+`. | ios.chat.tabs |
| ios.chat.tab-close | Chat tab | Small X on a tab `chatTabClose-<thread>` | click | Asks "Close this tab?" with the warning that its conversation ends for good. | ios.chat.tabs |
| ios.chat.tab-close-confirm | Chat tab | Dialog `Close tab` (destructive) / `Cancel` | click | Close removes the tab and opens a neighbour; Cancel keeps it. | ios.chat.tabs |
| ios.chat.tab-menu | Chat tab | Long-press on a tab, menu `Rename` / `Close` | right-click | Rename opens the rename alert; Close opens the close dialog. | ios.chat.tabs |
| ios.chat.tab-rename | Chat tab | Alert "Rename tab", name field, `Rename` / `Cancel` | type | Rename saves the new title on the tab; Cancel keeps the old one. | ios.chat.tabs |
| ios.chat.top-bar-alerts | Chat tab | Alerts bell in the top bar (shared bar) | click | Opens the alerts sheet; the badge shows the unread count. | ios.chat.tabs |
| ios.chat.top-bar-settings | Chat tab | Settings gear in the top bar (shared bar) | click | Opens the connection settings sheet; closing it lets the arrivals model re-check. | ios.chat.tabs |
| ios.chat.composer-type | Chat tab | Message field `composerField` | type | Typing keeps a per-conversation draft; tapping anywhere in the box focuses it. | ios.chat.composer |
| ios.chat.composer-send | Chat tab | Send paper-plane `composerSend` | click | Disabled with nothing to send; otherwise sends the message, clears the box, and the reply streams in. While the assistant is busy it reads "Send follow-up". | ios.chat.composer |
| ios.chat.composer-attach-menu | Chat tab | Paperclip menu (label `Attach photo or file`, id `composerAttach`) | click | Offers Take Photo, Photo Library, Choose File; a count badge shows files waiting. | ios.chat.attach |
| ios.chat.composer-attach-camera | Chat tab | Menu item `Take Photo` | click | Opens the camera and stages the photo; with no camera says "This device has no camera." | ios.chat.attach |
| ios.chat.composer-attach-photos | Chat tab | Menu item `Photo Library` | click | Opens the photo picker (images and videos, up to the per-message limit) and stages them. | ios.chat.attach |
| ios.chat.composer-attach-files | Chat tab | Menu item `Choose File` | click | Opens the Files picker and stages the chosen files; unreadable ones show a red "could not be read". | ios.chat.attach |
| ios.chat.composer-staged-remove | Chat tab | Staged file chip X `composerStagedRemove` | click | Removes that file from the message before sending. | ios.chat.attach |
| ios.chat.composer-staged-retry | Chat tab | Staged file retry button (no id) | click | Re-tries a staged upload that failed. | ios.chat.attach |
| ios.chat.composer-promise | Chat tab | Text `composerAttachmentPromise` | look | While phone files are staged, says what the assistant promises to do with them. | ios.chat.composer |
| ios.chat.composer-mac-file | Chat tab | Chip "about <file>" `composerContextLine` | click | Removes the Mac-file context so the next message is not about that file. | ios.chat.attach |
| ios.chat.keyboard-dismiss | Chat tab | Conversation area | drag | Dragging or tapping the conversation puts the keyboard away. | ios.chat.composer |
| ios.chat.skip-to-bottom | Chat tab | Down-arrow button `chatSkipToBottom` (shown when scrolled up) | click | Scrolls to the newest line. | ios.chat.composer |
| ios.chat.picture-open | Chat tab | Inline picture `chatPicture` | click | Opens the picture full screen. | ios.chat.media |
| ios.chat.picture-viewer | Chat tab (full-screen picture) | Pinch, drag, double-tap on `chatPictureViewerImage` | drag | Pinch zooms (to 5x, where the fingers are), drag pans, double-tap toggles zoom, swipe down at 1x closes (the shared engine). | ios.chat.media |
| ios.chat.picture-viewer-close | Chat tab (full-screen picture) | Close X `pictureViewerClose` | click | Closes the viewer. | ios.chat.media |
| ios.chat.picture-unavailable | Chat tab | "Picture unavailable" `chatPictureUnavailable` | click | Tries to fetch the picture again. | ios.chat.media |
| ios.chat.video-play | Chat tab | Video tile `chatVideo` | click | Opens the player and plays the clip. | ios.chat.media |
| ios.chat.video-close | Chat tab (video player) | Close X `videoViewerClose` | click | Closes the player. | ios.chat.media |
| ios.chat.status-steps | Chat tab | Working status card `chatStatus` | click | Opens a "what it did" sheet listing steps. | ios.chat.status |
| ios.chat.steps-done | Chat tab (steps sheet) | `Done` | click | Closes the steps sheet. | ios.chat.status |
| ios.chat.pending-retry | Chat tab | Failed message `Retry` `chatRetry` | click | Re-sends the message that did not go. | ios.chat.pending |
| ios.chat.pending-without-files | Chat tab | Failed message `Send without the files` (no id) | click | Sends the words only, dropping the attachments. | ios.chat.pending |
| ios.chat.pending-remove | Chat tab | Failed message `Remove` (no id) | click | Deletes the unsent message. | ios.chat.pending |
| ios.chat.open-retry | Chat tab | `Try again` `chatRetryOpen` on a conversation that failed to open | click | Tries to open the conversation again. | ios.chat.composer |
| ios.chat.choice-button | Chat tab | Answer buttons on the latest needs-answer question `chatChoice-<n>` | click | Sends that option's words as the reply; buttons are disabled once answered. | ios.chat.composer |
| ios.chat.owlka-retry | Chat tab | The reference app retry button `chatOwlkaRetry` | click | Re-sends the note handed to Owlka. | ios.chat.status |
| ios.chat.owlka-open | Chat tab | `Open in Owlka` `chatOpenInOwlka` | click | Opens the reference app; if it is not on this phone, says so in a sentence. | ios.chat.status |
| ios.chat.job-waiting-jump | Chat tab | "N request waiting for you" link `chatJobWaiting` | click | Scrolls to the waiting job card. | ios.chat.job-card |
| ios.chat.job-card-expand | Chat tab | Collapsed job card `chatJobCardCollapsed-<id>` | click | Expands the card to show stages and the current line. | ios.chat.job-card |
| ios.chat.job-card-collapse | Chat tab | Chevron `chatJobCollapse` (settled job) | click | Collapses the card. | ios.chat.job-card |
| ios.chat.job-open-owlka | Chat tab | `Open in Owlka` `chatJobOpenInOwlka` | click | Opens the reference app or says it is not on this phone. | ios.chat.job-card |
| ios.chat.job-resend | Chat tab | `Send again` `chatJobResend` | click | Re-sends the request when the server offers it. | ios.chat.job-card |
| ios.chat.proposal-do | Chat tab | Proposal card primary button `chatProposalDo` (title "Do it" / "Start print" / "Open in Make") (sends) | click | "Do it" sends the suggested printer command to the made-up printer; "Start print" asks for colour mapping then starts; "Open in Make" only opens Make; the card then says what happened. | ios.chat.proposal |
| ios.chat.proposal-not-now | Chat tab | `Not now` `chatProposalNotNow` | click | Declines the suggestion; the card says it was set aside and nothing is sent. | ios.chat.proposal |
| ios.chat.proposal-try-again | Chat tab | `Try again` `chatProposalTryAgain` (when the printer was unreachable) (sends) | click | Re-tries the same suggestion. | ios.chat.proposal |
| ios.chat.proposal-recheck | Chat tab | Card text `chatProposalRecheck` | look | When the details changed since suggested, the card shows the new details with a "read them again" line before Do it works. | ios.chat.proposal |
| ios.chat.proposal-earlier | Chat tab | Older proposal card | look | A card that is not the latest shows "From earlier in this conversation" and has no buttons. | ios.chat.proposal |
| ios.chat.proposal-colours | Chat tab | Colour-map sheet raised by "Start print" | click | Lets the user match file colours to loaded heads and confirm; dismissing cancels the start. | ios.chat.proposal |
| ios.cad.workbench-close | CAD steps | Close X `cadWorkbenchClose` | click | Closes at once if nothing is unsaved; otherwise asks "Throw these steps away?". | ios.cad.workbench |
| ios.cad.close-confirm | CAD steps | Dialog `Throw them away` (destructive) / `Keep working` | click | Throw closes and loses the steps; Keep returns to the list. | ios.cad.workbench |
| ios.cad.undo | CAD steps | Undo arrow `cadUndo` | click | Undoes the last change to the steps; disabled when nothing to undo. | ios.cad.workbench |
| ios.cad.redo | CAD steps | Redo arrow `cadRedo` | click | Redoes the undone change; disabled when nothing to redo. | ios.cad.workbench |
| ios.cad.reorder-toggle | CAD steps | `Reorder` / `Done` `cadReorder` | click | Turns drag-to-reorder handles on and off. | ios.cad.steps |
| ios.cad.step-drag-reorder | CAD steps | Step row handle | drag | Moves the step in the order (never above a pinned first step) and the preview rebuilds. | ios.cad.steps |
| ios.cad.name-type | CAD steps | `Name your design` field `cadDesignName` | type | Sets the design name; Build stays disabled with a reason while empty. | ios.cad.workbench |
| ios.cad.step-open | CAD steps | Step row `cadStep-<id>` | click | Opens that step's editor; a failing step shows its problem `cadStepProblem-<id>` in red. | ios.cad.steps |
| ios.cad.step-swipe-delete | CAD steps | Step row, swipe left `Delete` | drag | Removes the step and the preview rebuilds. | ios.cad.steps |
| ios.cad.step-swipe-duplicate | CAD steps | Step row, swipe right `Duplicate` | drag | Inserts a copy of the step right after it. | ios.cad.steps |
| ios.cad.step-menu | CAD steps | Long-press a step: Edit / Duplicate / Move up / Move down / Delete | right-click | Each does what it says; Move up and Move down are disabled at the ends. | ios.cad.steps |
| ios.cad.step-move-on-model | CAD steps | Move-on-model button `cadMoveStep-<id>` | click | Shows slide, lift and turn handles on the 3D preview for that step; tap again stops. | ios.cad.steps |
| ios.cad.moving-done | CAD steps | Moving bar `Done` `cadMovingDone` | click | Hides the handles. | ios.cad.steps |
| ios.cad.handle-drag | CAD steps | Slide / lift / turn handle on the 3D preview `cadHandle-<kind>` | drag | Moves, lifts or turns the step's part; values update live and the preview rebuilds. | ios.cad.step-editor |
| ios.cad.handle-nudge | CAD steps | Handle accessibility increment and decrement | key | Nudges by one grid step in mm or degrees. | ios.cad.step-editor |
| ios.cad.add-step | CAD steps | `Add a step` `cadAddStep` | click | Opens the add-step sheet; disabled at the step limit. | ios.cad.steps |
| ios.cad.add-op | CAD add-step sheet | One row per kind of step `addOp-<id>` | click | Adds that step (a shape step opens the shape picker first) and opens its editor. | ios.cad.steps |
| ios.cad.add-step-close | CAD add-step sheet | Close X | click | Closes without adding. | ios.cad.steps |
| ios.cad.shape-picker-close | CAD shape picker (from add step) | Close X `cadShapePickerClose` | click | Closes without adding a shape. | ios.cad.steps |
| ios.cad.build | CAD steps | `Build it` / `Build again` `cadBuild` | click | Builds the design on the made-up Mac; result card shows size, summary and checks; a failure shows `cadBuildProblem`. | ios.cad.workbench |
| ios.cad.load-retry | CAD steps | `Try again` `cadLoadRetry` | click | Re-asks the Mac for the list of step kinds. | ios.cad.workbench |
| ios.cad.keyboard-done | CAD steps | Keyboard bar `Done` | click | Puts the keyboard away. | ios.cad.workbench |
| ios.cad.print-time | CAD result | `Print time` `cadPrintTime` | click | Has the slicer measure it and shows "about N" in `cadPrintTimeResult`, or a red reason. | ios.cad.workbench |
| ios.cad.slice | CAD result | `Slice it` `cadSlice` | click | Opens the slice sheet for this design. | ios.cad.workbench |
| ios.cad.save-file | CAD result | `Save a file` menu `cadSaveFile` with one item per format | click | Downloads the chosen format and opens the share sheet; a failure shows `cadActionProblem`. | ios.cad.workbench |
| ios.cad.version-revert | CAD result | `Go back to this version` `cadRevert-<id>` | click | Rebuilds that earlier version as the current one; failure shows `cadRevertProblem`. | ios.cad.workbench |
| ios.cad.step-editor-fields | CAD step editor | Field rows `param-<name>`, `field-<name>`, mode picker `cadMode`, switches | type | Each field edits the step's value and the 3D card above updates live. | ios.cad.steps |
| ios.cad.step-duplicate | CAD step editor | `Duplicate` `cadDuplicateStep` | click | Copies the step and returns to the list. | ios.cad.steps |
| ios.cad.step-delete | CAD step editor | `Delete step` `cadDeleteStep` | click | Removes the step and returns to the list. | ios.cad.steps |
| ios.cad.step-change-shape | CAD step editor | `Change` `cadChangeShape` | click | Opens the shape picker sheet; picking one swaps the shape and keeps compatible settings. | ios.cad.steps |
| ios.cad.step-link | CAD step editor | "Follow a variable" chip beside a number | click | Opens the link sheet to follow a variable or formula. | ios.cad.steps |
| ios.cad.link-variable | CAD link sheet | Variable row `cadLinkTo-<name>` | click | The field now follows that variable. | ios.cad.step-editor |
| ios.cad.link-formula | CAD link sheet | Formula field `cadLinkFormula` and `Follow this formula` `cadLinkFormulaApply` | type | Applies the typed formula to the field. | ios.cad.step-editor |
| ios.cad.link-new-variable | CAD link sheet | Name field `cadLinkNewName` and `Make a variable of <n>` `cadLinkMakeVariable` | click | Creates a variable of the current value and follows it. | ios.cad.step-editor |
| ios.cad.link-stop | CAD link sheet | `Stop following` `cadUnlink` | click | Frees the field back to a plain number. | ios.cad.step-editor |
| ios.cad.profile-kind | CAD step editor (prism) | Outline kind picker `cadProfileKind` | click | Switches the outline between kinds (for example drawn or round). | ios.cad.sketch.canvas |
| ios.cad.profile-draw | CAD step editor (prism) | `Draw the outline` `cadDrawOutline` / `Edit the drawing` | click | Opens the sketch pad for that outline. | ios.cad.sketch.canvas |
| ios.cad.sketch-edit | CAD step editor (sketch step) | `Edit the sketch` `cadEditSketch` | click | Opens the constraint sketch editor. | ios.cad.sketch.rules |
| ios.cad.picture-choose | CAD step editor (picture step) | `Choose a picture` `cadChoosePicture` | click | Opens the photo picker and uploads the chosen picture as the step's source; failure shows `cadAssetProblem`. | ios.cad.step-editor |
| ios.cad.variables-add | CAD steps | `Add a variable` `cadAddVariable` | click | Opens the variable sheet. | ios.cad.variables |
| ios.cad.variable-edit | CAD steps | Variable row `cadVariable-<name>` | click | Opens it for editing. | ios.cad.variables |
| ios.cad.variable-swipe-delete | CAD steps | Variable row, swipe left `Delete` | drag | Asks "Delete <name>?". | ios.cad.variables |
| ios.cad.variable-delete-confirm | CAD steps | Dialog `Delete` (destructive) / cancel | click | Delete removes the variable (steps using it are warned); cancel keeps it. | ios.cad.variables |
| ios.cad.variable-sheet | CAD variable sheet | Name `cadVariableName`, kind `cadVariableKind`, formula `cadVariableFormula`, number `cadVariableNumber`, `Save` `cadVariableSave`, `Cancel` | type | Save is disabled until the name and value are valid; it stores the variable. | ios.cad.variables |
| ios.cad.sketch-mode | CAD sketch editor | `View` picker `cadSketchMode` | click | Switches between the drawing and the rules list. | ios.cad.sketch.canvas |
| ios.cad.sketch-tool | CAD sketch editor | `Tool` picker `cadSketchTool` (Choose, Line, Arc, Circle) | click | Changes what a touch on the canvas does. | ios.cad.sketch.canvas |
| ios.cad.sketch-canvas-draw | CAD sketch editor | Canvas `cadSketchCanvas` with Line or Circle tool | drag | A tap places a point (a second tap finishes the line); a drag draws a line or a circle, snapping to the grid or an existing point. | ios.cad.sketch.canvas |
| ios.cad.sketch-canvas-arc | CAD sketch editor | Canvas with Arc tool | click | Successive taps place the arc's points. | ios.cad.sketch.canvas |
| ios.cad.sketch-canvas-select | CAD sketch editor | Canvas with Choose tool | click | Tapping a point, line or circle toggles its selection; tapping a number opens its value sheet; tapping empty space clears the selection. | ios.cad.sketch.canvas |
| ios.cad.sketch-canvas-move | CAD sketch editor | Point or circle edge on canvas | drag | Moves the point (or sets the radius) while rules keep everything satisfied; a free background drag pans. | ios.cad.sketch.canvas |
| ios.cad.sketch-pinch | CAD sketch editor | Canvas | drag | Pinch zooms between 0.1x and 20x. | ios.cad.sketch.canvas |
| ios.cad.sketch-rule-chip | CAD sketch editor | Rule chips `cadSketchRule-<type>` | click | Applies that rule to the selection; rules with a number open the value sheet. | ios.cad.sketch.rules |
| ios.cad.sketch-edit-value | CAD sketch editor | `Change the number` `cadSketchEditValue` | click | Opens the value sheet for the selected rule. | ios.cad.sketch.rules |
| ios.cad.sketch-link | CAD sketch editor | Link chip `cadSketchLink` | click | Opens the link sheet to follow a variable. | ios.cad.sketch.rules |
| ios.cad.sketch-delete-rule | CAD sketch editor | `Remove this rule` `cadSketchDeleteRule` | click | Removes the selected rule. | ios.cad.sketch.rules |
| ios.cad.sketch-undo | CAD sketch editor | Toolbar `Undo` `cadSketchTool-Undo` | click | Undoes the last edit; disabled when nothing to undo. | ios.cad.sketch.rules |
| ios.cad.sketch-redo | CAD sketch editor | Toolbar `Redo` `cadSketchTool-Redo` | click | Redoes it. | ios.cad.sketch.rules |
| ios.cad.sketch-delete | CAD sketch editor | Toolbar `Delete` `cadSketchTool-Delete` | click | Deletes the selected points or lines. | ios.cad.sketch.rules |
| ios.cad.sketch-snap | CAD sketch editor | Toolbar `Snap on`/`Snap off` `cadSketchTool-Snap on` | click | Toggles snap to grid. | ios.cad.sketch.canvas |
| ios.cad.sketch-fit | CAD sketch editor | Toolbar `Fit` `cadSketchTool-Fit` | click | Resets zoom and pan to fit the sketch. | ios.cad.sketch.canvas |
| ios.cad.sketch-conflict-remove | CAD sketch editor | Conflict `Remove` `cadSketchRemoveConflict-<id>` | click | Removes the clashing rule and the red warning clears. | ios.cad.sketch.rules |
| ios.cad.sketch-rules-list | CAD sketch editor (rules view) | Rule row value button; swipe `Remove` | click | Tapping the number opens the value sheet; swipe removes the rule. | ios.cad.sketch.rules |
| ios.cad.sketch-value-sheet | CAD value sheet | Number field `cadSketchValueField`, `Set` `cadSketchValueSet`, `Cancel`, link `cadSketchValueLink` | type | Set applies a valid number (disabled otherwise); Cancel discards. | ios.cad.sketch.rules |
| ios.cad.sketch-done | CAD sketch editor | `Done` `cadSketchDone` / `Cancel` `cadSketchCancel` | click | Done hands the sketch back to the step; Cancel closes with no change. | ios.cad.sketch.canvas |
| ios.cad.options-type | CAD design options | Request field `optionsField` and example chips | type | Fills the request; tapping an example fills it in. | ios.cad.step-editor |
| ios.cad.options-ask | CAD design options | `Show me designs` `optionsAsk` | click | Asks the Mac for several designs, shows progress `optionsWorking`, then option cards; a refusal or failure shows `optionsRefused` / `optionsFailed`. | ios.cad.step-editor |
| ios.cad.options-answers | CAD design options | "differently" field `optionsAnswers` | type | Adds a different instruction before asking again. | ios.cad.step-editor |
| ios.cad.options-choose | CAD design options | `Start from this one` `optionChoose-<n>` | click | Opens the chosen design in the steps list, or the result view if it has no steps. | ios.cad.step-editor |
| ios.cad.options-none | CAD design options | `None of these` `optionsNone` | click | Throws the offered designs away and returns to the request. | ios.cad.step-editor |
| ios.cad.logo-source-photos | Logo from a picture | `Choose from Photos` `logoFromPhotos` | click | Opens the photo picker and shows the chosen picture `logoPictureChosen`. | ios.cad.logo |
| ios.cad.logo-source-files | Logo from a picture | `Choose from Files (SVG or PNG)` `logoFromFiles` | click | Opens the Files picker and shows the chosen picture. | ios.cad.logo |
| ios.cad.logo-name | Logo from a picture | Name field `logoName` | type | Names the design. | ios.cad.logo |
| ios.cad.logo-width | Logo from a picture | Width slider `logoWidth` | drag | Sets the logo width in mm (10 to 300). | ios.cad.logo |
| ios.cad.logo-printer | Logo from a picture | `Printer for the colours` picker `logoPrinter` | click | Chooses which printer's loaded colours the logo uses. | ios.cad.logo |
| ios.cad.logo-make | Logo from a picture | `Make the logo` `logoMake` | click | Builds the logo on the Mac showing `logoWorking`; failure shows `logoFailed`; success shows `logoMade`. | ios.cad.logo |
| ios.cad.logo-use-heads | Logo from a picture | `Use the reels loaded now` `logoUseHeadsNow` | click | Rebuilds the logo using the colours now loaded. | ios.cad.logo |
| ios.cad.logo-edit-steps | Logo from a picture | `Change the logo's settings` `logoEditSteps` | click | Opens the step list for the logo design. | ios.cad.logo |
| ios.cad.logo-done | Logo from a picture | `Done` `logoDone` / Close X | click | Closes the logo screen. | ios.cad.logo |
| ios.shapes.search | Shape picker | Search field `shapeSearch` | type | Filters the grid live; count `shapeCount` updates. | ios.shapes.browse |
| ios.shapes.search-clear | Shape picker | X in search `shapeSearchClear` | click | Clears the text. | ios.shapes.browse |
| ios.shapes.category | Shape picker | Category chip `shapeCategory-<id>` (including `all`) | click | Shows only that category's shapes. | ios.shapes.browse |
| ios.shapes.tile | Shape picker | Shape tile `shapeTile-<id>` (also in "Recently used") | click | Opens the shape editor for that shape. | ios.shapes.browse |
| ios.shapes.retry | Shape picker | `Try again` (no id) on `shapesFailed` | click | Reloads the catalogue from the Mac. | ios.shapes.browse |
| ios.shapes.clear-search | Shape picker | `Clear search` (no id) in `shapesNoMatch` | click | Clears the search so shapes come back. | ios.shapes.browse |
| ios.shapes.editor-name | Shape editor | Name field `designNameField` | type | Names the design. | ios.shapes.editor |
| ios.shapes.editor-slider | Shape editor | Slider `slider-<param>` | drag | Changes the number; the live 3D preview rebuilds; size chip `previewSize` updates. | ios.shapes.editor |
| ios.shapes.editor-value-chip | Shape editor | Value chip `value-<param>` | click | Turns into a number field `field-<param>`; submit applies, an out-of-range value shows a red note. | ios.shapes.editor |
| ios.shapes.editor-reset-one | Shape editor | Reset arrow `reset-<param>` (only when changed) | click | Puts that setting back to its default. | ios.shapes.editor |
| ios.shapes.editor-choice | Shape editor | Choice picker `param-<param>` | click | Selects an option; hidden settings appear or disappear. | ios.shapes.editor |
| ios.shapes.editor-toggle | Shape editor | Switch `param-<param>` | click | Flips the option and rebuilds the preview. | ios.shapes.editor |
| ios.shapes.editor-draw | Shape editor | `Edit the drawing` `editDrawing` | click | Opens the sketch pad for the outline. | ios.shapes.editor |
| ios.shapes.editor-reset-all | Shape editor | `Reset` `shapeResetAll` | click | Puts every setting back to default; disabled when already default. | ios.shapes.editor |
| ios.shapes.editor-build | Shape editor | `Build it` `buildDesignButton` | click | Builds the design on the Mac and opens its result; a failure shows `newDesignProblem`; disabled with a reason `buildBlockedReason`. | ios.shapes.editor |
| ios.shapes.editor-add-another | Shape editor | `Add another shape` `addAnotherShape` | click | Hands this shape to the step list as step one and opens the picker for the next. | ios.shapes.editor |
| ios.shapes.editor-keyboard-done | Shape editor | Keyboard bar `Done` | click | Puts the keyboard away. | ios.shapes.editor |
| ios.shapes.viewer-orbit | Shape and CAD 3D preview | Preview `shapePreview` | drag | One finger turns the model, two fingers pan and pinch zooms. | ios.shapes.viewer |
| ios.shapes.viewer-views | Shape and CAD 3D preview | `Views` menu `viewMenu` | click | Offers Isometric, Front, Top and others; picking one snaps the camera there. | ios.shapes.viewer |
| ios.shapes.viewer-reset | Shape and CAD 3D preview | Reset arrow `viewReset` | click | Returns the camera to the default view. | ios.shapes.viewer |
| ios.shapes.viewer-bounds | Shape and CAD 3D preview | Ruler `viewBounds` | click | Toggles the size box around the model. | ios.shapes.viewer |
| ios.shapes.viewer-wireframe | Shape and CAD 3D preview | Grid `viewWireframe` | click | Toggles the wireframe view. | ios.shapes.viewer |
| ios.shapes.preview-state | Shape editor | `previewRefused`, `previewFailed`, `previewWorking` | look | Shows the Mac's plain refusal, a failure, or a working spinner in place of the model. | ios.shapes.browse |
| ios.shapes.sketch-mode | Sketch pad | `View` picker `sketchMode` (Drawing / Numbers) | click | Switches between drawing and the numbers list `sketchNumbers`. | ios.shapes.sketch |
| ios.shapes.sketch-tap-add | Sketch pad | Canvas `sketchCanvas` | click | Tapping near an edge inserts a point there and selects it. | ios.shapes.sketch |
| ios.shapes.sketch-drag-point | Sketch pad | Point on canvas | drag | Moves the point, snapping if snap is on; an invalid shape shows `sketchProblem` in red. | ios.shapes.sketch |
| ios.shapes.sketch-pinch | Sketch pad | Canvas | drag | Pinch zooms. | ios.shapes.sketch |
| ios.shapes.sketch-tools | Sketch pad | Toolbar `sketchTool-<label>`: Undo, Redo, Delete point, Snap, Start again, Clear all, Fit | click | Each does what it says; disabled when it cannot apply. | ios.shapes.sketch |
| ios.shapes.sketch-number-edit | Sketch pad (numbers) | `across` and `back` fields per point | type | Moves that point to the typed number. | ios.shapes.sketch |
| ios.shapes.sketch-number-delete | Sketch pad (numbers) | Swipe left `Delete` on a point | drag | Removes the point when enough remain. | ios.shapes.sketch |
| ios.shapes.sketch-number-add | Sketch pad (numbers) | `Add a point` (no id) | click | Appends a point 10 mm along; disabled at the point limit. | ios.shapes.sketch |
| ios.shapes.sketch-done | Sketch pad | `Done` `sketchDone` / `Cancel` `sketchCancel` | click | Done hands the outline back (disabled when invalid); Cancel discards. | ios.shapes.sketch |
| ios.slice.close | Slice sheet | Close X `Close` | click | Dismisses the sheet; a running slice keeps going on the Mac. | ios.slice.open |
| ios.slice.checking-blocked | Slice sheet | `Try again` `sliceRetry` in the blocked card `sliceBlocked` | click | Asks the Mac what it can slice again. | ios.slice.open |
| ios.slice.choose-different | Slice sheet | `Choose a different model` `sliceChooseDifferent` | click | Returns to model selection. | ios.slice.open |
| ios.slice.printer-pick | Slice sheet | Printer row `slicePrinter-<id>` | click | Selects that printer, reloads its presets and trays; ticked row. | ios.slice.preset |
| ios.slice.preset-machine | Slice sheet | `Printer and nozzle` row `slicePreset-machine` | click | Opens the searchable preset list. | ios.slice.preset |
| ios.slice.preset-process | Slice sheet | `Print profile` row `slicePreset-process` | click | Opens the list with fitting profiles first; non-fitting ones carry a warning line. | ios.slice.preset |
| ios.slice.preset-filament | Slice sheet | `Filament` row `slicePreset-filament` | click | Opens the filament preset list. | ios.slice.preset |
| ios.slice.preset-pick | Preset list | Row `preset-<name>` | click | Chooses it and goes back; the chosen one is ticked. | ios.slice.preset |
| ios.slice.preset-search | Preset list | Search field | type | Filters by every typed word; "Nothing matches" when empty. | ios.slice.preset |
| ios.slice.tray-pick | Slice sheet | Tray menu per colour `sliceTray-<n>` | click | Lists loaded trays (unavailable ones greyed with a reason); picking maps that colour to that tray. | ios.slice.preset |
| ios.slice.tray-retry | Slice sheet | `Read the trays again` `sliceTraysRetry` | click | Re-reads the printer's loaded trays. | ios.slice.preset |
| ios.slice.plate-open | Slice sheet | Plate card `slicePlateOpen` | click | Opens or folds the plate controls. | ios.slice.plate |
| ios.slice.plate-which | Slice sheet (plate) | `Which plate` menu `slicePlatePicker` | click | Chooses one plate or all plates of the project file. | ios.slice.plate |
| ios.slice.plate-arrange | Slice sheet (plate) | `Arrange on the plate` `slicePlateArrange` | click | Toggles auto-arrange; disabled with a reason while the model is turned. | ios.slice.plate |
| ios.slice.plate-orient | Slice sheet (plate) | `Auto-orient` `slicePlateOrient` | click | Toggles auto-orient. | ios.slice.plate |
| ios.slice.plate-steppers | Slice sheet (plate) | Steppers `slicePlateRotateZ`, `slicePlateRotateX`, `slicePlateRotateY`, `slicePlateScale`, `slicePlateCopies` | click | Each step changes the value (15 degrees, 5 percent, 1 copy) and the summary line updates. | ios.slice.plate |
| ios.slice.plate-reset | Slice sheet (plate) | `Put the plate back as in the file` `slicePlateReset` | click | Restores default plate options. | ios.slice.plate |
| ios.slice.summary-chip | Slice sheet and result | Setting chip `settingsSummary-<key>` | click | Opens All settings scrolled to that setting. | ios.slice.open |
| ios.slice.settings-open | Slice sheet | `All settings` row `sliceSettingsRow` | click | Opens the searchable list of every OrcaSlicer setting; disabled until the list arrives. | ios.slice.settings.list |
| ios.slice.settings-search | All settings | Search field `slicerSettings` | type | Filters settings by words. | ios.slice.settings.list |
| ios.slice.settings-level | All settings | `Level` picker `settingsLevel` | click | Shows only simple, advanced or expert settings. | ios.slice.settings.list |
| ios.slice.settings-changed-only | All settings | `settingsChangedOnly` switch | click | Shows only settings changed from the preset. | ios.slice.settings.list |
| ios.slice.settings-editable-only | All settings | `settingsEditableOnly` switch | click | Hides view-only settings. | ios.slice.settings.list |
| ios.slice.settings-list-switch | All settings | `Settings list` picker `settingsListSwitch` | click | Switches between the normal list and the read-only beta preview list. | ios.slice.settings.list |
| ios.slice.settings-section | All settings | Section row `settingsSection-<title>` | click | Opens that section's settings. | ios.slice.settings.list |
| ios.slice.settings-row | All settings | Setting row `setting-<key>` (switches inline) | click | Opens its detail, or flips a yes/no switch in place. | ios.slice.settings.list |
| ios.slice.settings-clear-filters | All settings | `Clear search and filters` (no id) | click | Resets the search and filters. | ios.slice.settings.list |
| ios.slice.settings-retry | All settings | `Try again` (no id) in `settingsValuesFailed` / `settingsDefaultsFailed` | click | Re-reads the setting values from the Mac. | ios.slice.settings.list |
| ios.slice.settings-reset-all | All settings | `Reset all` `settingsResetAll` | click | Drops every changed setting back to the preset. | ios.slice.settings.edit |
| ios.slice.setting-edit | Setting detail | Inputs `settingField-<i>`, `settingToggle-<i>`, `settingChoice-<i>`, point fields `settingPoint<axis>-<i>` | type | Changes the value; out-of-range or bad values show `settingProblem` and are not kept. | ios.slice.settings.edit |
| ios.slice.setting-point-add-remove | Setting detail | `settingPointAdd`, `settingPointRemove-<i>` | click | Adds or removes a point in a curve setting. | ios.slice.settings.edit |
| ios.slice.setting-reset | Setting detail | `Back to the preset's value` `settingReset` | click | Removes the change for this setting. | ios.slice.settings.edit |
| ios.slice.mypresets-open | Slice sheet | `My presets` row `sliceMyPresetsRow` | click | Opens saved presets. | ios.slice.mypresets |
| ios.slice.mypresets-name | My presets | Name field `myPresetName` | type | Names a new preset; a bad name shows `myPresetNameProblem`. | ios.slice.mypresets |
| ios.slice.mypresets-save | My presets | `Save as a preset` `myPresetSave` | click | Saves the screen's current settings as a preset; disabled with `myPresetCannotSave` reason. | ios.slice.mypresets |
| ios.slice.mypresets-use | My presets | `Use` `myPresetUse-<name>` | click | Applies that preset to this slice. | ios.slice.mypresets |
| ios.slice.mypresets-menu | My presets | Row menu `myPresetMenu-<name>` | click | Offers Rename, Replace with what is on screen, Delete. | ios.slice.mypresets |
| ios.slice.mypresets-rename | My presets | Alert field `myPresetRenameField`, `Rename` / `Cancel` | type | Renames the preset. | ios.slice.mypresets |
| ios.slice.mypresets-replace | My presets | Dialog `Replace with what is on screen` / `Cancel` | click | Overwrites the preset with the screen's settings, or cancels. | ios.slice.mypresets |
| ios.slice.mypresets-delete | My presets | Dialog `Delete preset` (destructive) / `Keep it` | click | Deletes the preset, or keeps it. | ios.slice.mypresets |
| ios.slice.profile-finder-search | My presets | `profileFinderQuery` field | type | Searches every OrcaSlicer filament profile as you type or on Search. | ios.slice.preset |
| ios.slice.profile-finder-import | My presets | `Import as a preset` `profileImport-<profile>` | click | Imports that profile for this printer; success shows `profileImported`, failure a red reason. | ios.slice.preset |
| ios.slice.objects-open | Slice sheet | `Objects` row `sliceObjectsRow` | click | Opens the object list. | ios.slice.objects |
| ios.slice.objects-retry | Objects | `Try again` `sliceObjectsRetry` | click | Re-reads the objects in the file. | ios.slice.objects |
| ios.slice.object-open | Objects | Object row `sliceObject-<id>` | click | Opens that object's own settings and height ranges. | ios.slice.objects |
| ios.slice.object-add-setting | Object | `Add a setting for this object` `objectAddSetting` | click | Opens a searchable list `objectSettingPicker` of allowed settings; picking opens its detail. | ios.slice.objects |
| ios.slice.object-setting-open | Object | Its own setting row | click | Opens the setting detail with "For <object> only". | ios.slice.objects |
| ios.slice.object-setting-delete | Object | Swipe left on its own setting | drag | Clears that setting for the object. | ios.slice.objects |
| ios.slice.object-add-range | Object | `Add a height range` `objectAddRange` | click | Shows From and To fields. | ios.slice.objects |
| ios.slice.object-range-add | Object | `rangeFrom`, `rangeTo`, `Add` `rangeAdd` | type | Adds the range; a bad range shows `rangeProblem`. | ios.slice.objects |
| ios.slice.object-range-open | Object | Range row `objectRange-<mm>` | click | Opens the range's own settings (`rangeAddSetting`). | ios.slice.objects |
| ios.slice.object-range-delete | Object | Swipe left on a range | drag | Removes the range. | ios.slice.objects |
| ios.slice.object-reset | Object | `Undo my changes to this object` `objectReset` | click | Clears all of that object's overrides and ranges. | ios.slice.objects |
| ios.slice.paint-open | Objects | `Paint on the model` `slicePaintRow` | click | Opens the paint screen. | ios.slice.mix |
| ios.slice.paint-canvas | Paint | Canvas `paintCanvas` | drag | One finger paints, two fingers turn the model; a tap dabs. | ios.slice.mix |
| ios.slice.paint-kind | Paint | `Paint` picker `paintKind` | click | Chooses support, seam, colour or fuzzy skin. | ios.slice.mix |
| ios.slice.paint-mode | Paint | `Brush` picker `paintMode` | click | Chooses enforce or block (or erase). | ios.slice.mix |
| ios.slice.paint-filament | Paint | Filament chip `paintFilament-<n>` | click | Chooses the filament to paint with. | ios.slice.mix |
| ios.slice.paint-size | Paint | Slider `paintBrushSize` | drag | Changes brush size; `paintBrushSizeText` updates. | ios.slice.mix |
| ios.slice.paint-undo | Paint | `Undo` `paintUndo` | click | Removes the last stroke. | ios.slice.mix |
| ios.slice.paint-clear | Paint | `Clear` `paintClear` | click | Removes all strokes. | ios.slice.mix |
| ios.slice.ask-open | Slice sheet | `Ask for a change` `sliceAskRow` | click | Opens the ask sheet; disabled when the Mac cannot ask. | ios.slice.ask |
| ios.slice.ask-type | Slice ask sheet | Field `sliceAskField` and example chips | type | Fills the request. | ios.slice.ask |
| ios.slice.ask-submit | Slice ask sheet | `Ask` `sliceAskSubmit` | click | Sends the request; results appear as "What the assistant did"; a failure shows `sliceAskProblem`. | ios.slice.ask |
| ios.slice.ask-done | Slice ask sheet | `Done` `sliceAskDone` | click | Closes the sheet (blocked while working). | ios.slice.ask |
| ios.slice.ask-undo | Slice sheet and ask sheet | `Undo what the assistant changed` `askedUndo` | click | Reverts every change the assistant applied. | ios.slice.ask |
| ios.slice.held-apply | Slice sheet and ask sheet | `Apply this change` `heldApply-<key>` | click | Applies the change that needed a yes. | ios.slice.held |
| ios.slice.held-leave | Slice sheet and ask sheet | `Leave it out` `heldLeaveOut-<key>` | click | Drops the change and lists it as left out. | ios.slice.held |
| ios.slice.mix-open | Slice sheet (beta preview on) | `Mix a colour` `sliceMixRow` | click | Opens the Mix a colour sheet. | ios.slice.mix |
| ios.slice.mix-change | Slice sheet | `Change` `sliceMixChange` | click | Re-opens the mix sheet with the current mix. | ios.slice.mix |
| ios.slice.mix-remove | Slice sheet | `Remove` `sliceMixRemove` | click | Removes the mix. | ios.slice.mix |
| ios.slice.mix-mode | Mix a colour | `How` picker `mixMode` | click | Switches between picking filaments and matching a target colour. | ios.slice.mix |
| ios.slice.mix-filament | Mix a colour | Filament row `mixFilament-<n>` | click | Adds or removes that filament from the mix; mixed materials show `mixMaterialProblem`. | ios.slice.mix |
| ios.slice.mix-shares | Mix a colour | Sliders `mixRatio`, `mixShare-<i>` | drag | Sets each share in 5 percent steps; the predicted swatch `mixPredictedSwatch` and cost update. | ios.slice.mix |
| ios.slice.mix-target | Mix a colour | Colour picker `mixTarget` | click | Chooses the colour to match. | ios.slice.mix |
| ios.slice.mix-find | Mix a colour | `Find the closest mixes` `mixFindMatches` | click | Asks the Mac and lists suggestions `mixSuggestion-<id>`. | ios.slice.mix |
| ios.slice.mix-suggestion | Mix a colour | Suggestion `mixSuggestion-<id>` | click | Loads that mix into the sheet. | ios.slice.mix |
| ios.slice.mix-fine | Mix a colour | Switches `mixFineLayers`, `mixGradient`; sliders `mixGradientFrom`, `mixGradientTo` | click | Turns on thin layers or a gradient along height. | ios.slice.mix |
| ios.slice.mix-apply | Mix a colour | `mixApplyModel`, `mixApplyObject-<id>` | click | Chooses whole model or specific objects. | ios.slice.mix |
| ios.slice.mix-basis | Mix a colour | Where the suggestions come from `mixRecipeBasis` (after Find on the H3C) | look | Shows the hub's sentence: Bambu's own measured colour recipes, or why they could not be used. | ios.slice.mix-h3c |
| ios.slice.mix-whole-only | Mix a colour | "a mixed colour colours all of it" `mixWholeModelOnly` (a loose model on the H3C) | look | Replaces the object list: a loose model on the H3C takes one whole-model mix. | ios.slice.mix-h3c |
| ios.slice.mix-use | Mix a colour | `Use this mix` `mixUse` | click | Puts the mix on this slice and closes; disabled under two parts or with a material problem. | ios.slice.mix |
| ios.slice.mix-close | Mix a colour | Close X | click | Closes with no change. | ios.slice.mix |
| ios.slice.compare-open | Slice sheet (shown while the hub reports `can_compare`) | `Compare with OrcaSlicer 2.4.2` `sliceCompareRow`, with `sliceCompareNote` and `sliceCompareDisabledReason` under it | click | Opens the comparison sheet and runs both slices (the hub's OrcaSlicer and the other installed one); the note says before the tap when the other version borrows this printer's presets; disabled with the reason on the H3C, with a mix, or with no presets. | ios.slice.compare |
| ios.slice.compare-close | Compare sheet | Close X | click | Closes the sheet and returns to the slice sheet. | ios.slice.compare |
| ios.slice.preview-list-compare | Settings list (beta preview) | `Compare a slice with <preview>` `previewListCompare` and `Show` filter `previewListFilter` | click | Opens the comparison; the filter narrows the read-only list. | ios.slice.open |
| ios.slice.preview-list-retry | Settings list (beta preview) | `Try again` (no id) in `previewListFailed` | click | Re-fetches the preview list. | ios.slice.open |
| ios.slice.slice | Slice sheet | `Slice` `sliceButton` | click | Starts the slice on the Mac and shows progress `sliceProgress` with elapsed time; disabled with `sliceDisabledReason` when something is missing. | ios.slice.open |
| ios.slice.progress-look | Slice progress | `sliceProgress`, `sliceProgressBar` | look | Shows percent, phase and "closing this screen does not stop it". | ios.slice.open |
| ios.slice.lost-again | Slice lost | `Change settings and slice again` `sliceAgainButton` | click | Returns to setup. | ios.slice.held |
| ios.slice.failed-again | Slice failed | `Change settings and try again` `sliceAgainButton` | click | Returns to setup with settings kept. | ios.slice.held |
| ios.slice.failed-raw | Slice failed | `Everything Orca printed` `sliceFailedRaw` | click | Expands the exit code, output, errors and log. | ios.slice.held |
| ios.slice.done-metrics | Slice result | Tiles `sliceMetric-<id>` | look | Shows print time, filament, layers, height (and cost). | ios.slice.held |
| ios.slice.done-long-plate | Slice result | `sliceLongPlateUse` | click | Re-lays out with the suggested copies count. | ios.slice.held |
| ios.slice.done-plan | Slice result | `slicePlanChanges` disclosure | click | Expands the list of settings changed with old and new values. | ios.slice.held |
| ios.slice.add-to-queue | Slice result | `Add to queue` `sliceAddToQueue` | click | Adds the G-code to the made-up queue (nothing starts); card `sliceQueued` appears; failure shows `sliceQueueProblem`. | ios.slice.open |
| ios.slice.layers | Slice result | `See the layers` `sliceLayersButton` | click | Opens the layer preview sheet. | ios.slice.open |
| ios.slice.again | Slice result | `Change settings and slice again` `sliceAgainButton` | click | Returns to setup. | ios.slice.open |
| ios.calibration.open | Printer detail | `Calibrate` card `printerCalibrate` | click | Opens the calibration sheet for that printer. | ios.calibration.list |
| ios.calibration.retry | Calibration | `Try again` `calibrationRetry` | click | Re-asks the Mac which tests it can make. | ios.calibration.list |
| ios.calibration.filament | Calibration | `Filament` row `calibrationFilament` | click | Opens the filament preset list; choosing reloads the tests. | ios.calibration.list |
| ios.calibration.test-open | Calibration | Test row `calibrationTest-<id>` | click | Opens that test with its explanation and parameters. | ios.calibration.list |
| ios.calibration.param | Calibration test | `calibrationParam-<key>` field, switches and pickers | type | Sets the parameter; a bad value shows `calibrationParamProblem`. | ios.calibration.list |
| ios.calibration.slice | Calibration test | `Slice this test` `calibrationSlice` | click | Slices the test on the Mac with `calibrationSlicing`; result shows `calibrationResult`. | ios.calibration.list |
| ios.calibration.layers | Calibration test | `See the layers` `calibrationLayers` | click | Opens the layer preview. | ios.calibration.list |
| ios.calibration.queue | Calibration test | `Add to the queue for <printer>` `calibrationQueue` | click | Adds the test to the queue only; nothing starts; shows `calibrationQueued`. | ios.calibration.list |
| ios.calibration.close | Calibration | Close X | click | Closes the sheet. | ios.calibration.list |
| ios.share.save-file | Share extension | Share a 3MF, STL, STEP, G-code or zip file to PrinterPilot | click | Saves it into the PrinterPilot inbox and shows "Saved to PrinterPilot" with a tick, then closes itself. | ios.share.received |
| ios.share.save-link | Share extension | Share a web page link or text containing a model link | click | Saves the link as an inbox item with the page's title, author and thumbnail where known, then shows "Saved to PrinterPilot". | ios.share.received |
| ios.share.save-many | Share extension | Share several files at once | click | Saves each; says "Saved N to PrinterPilot". | ios.share.received |
| ios.share.unsupported | Share extension | Share a file type not accepted | click | Shows "PrinterPilot takes 3MF, STL, STEP, G-code and zip files, or a link to a model page." for about two seconds, then closes. | ios.share.received |
| ios.share.failed | Share extension | Share something that cannot be saved | click | Shows "PrinterPilot couldn't save this." then closes with an error. | ios.share.received |
| ios.widget.print-board-small | Home Screen widget "Prints" (small) | Tap the widget | click | Opens the app on the printer detail of the most urgent print. | ios.widget.board |
| ios.widget.print-board-large | Home Screen widget "Prints" (medium and large) | Tap the widget | click | Opens the app on its home screen. | ios.widget.board |
| ios.widget.print-board-look | Home Screen widget "Prints" | Widget body | look | Shows the fleet summary and one row per running print, "+N more printing", or "All N printers are idle"; a stale one says when it last heard. | ios.widget.board |
| ios.widget.lock-card-tap | Live Activity (lock screen) | Tap the card | click | With one print opens that printer in the app; with several opens the app. | ios.widget.lock-actions |
| ios.widget.lock-pause | Live Activity (lock screen) | `Pause` button, single running print (sends) | click | Pauses that printer without opening the app; the card flips to `Resume`. | ios.widget.lock-actions |
| ios.widget.lock-resume | Live Activity (lock screen) | `Resume` button, single paused print (sends) | click | Resumes that printer without opening the app; the card flips to `Pause`. | ios.widget.lock-actions |
| ios.widget.lock-stop | Live Activity (lock screen) | `Stop…` button | click | Opens the app on the confirm-stop screen; never stops the print by itself. | ios.widget.lock-actions |
| ios.widget.island-compact | Dynamic Island compact and minimal | Tap | click | Opens the app (the one print's printer when there is exactly one). | ios.widget.island |
| ios.widget.island-expanded | Dynamic Island expanded | Tap rows | click | Opens the app (the one print's printer when there is exactly one); shows up to the row limit with a "+N more" line. | ios.widget.island |
