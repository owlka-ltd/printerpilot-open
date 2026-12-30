import Foundation

/// HOW LONG A GENERATION IS GIVEN. Every number here came from a measurement, and the measurement is named so the
/// next person can repeat it instead of trusting this comment.
///
/// WHY THESE EXIST. Previously, `POST /v1/ask/design` reached a catalogue: two quick model calls picked one of 85 ready-made shapes
/// and set its numbers, and 180 seconds was generous for that. It now reaches the GENERATOR — the model writes build123d code, a
/// sandbox runs it, and the hub measures and checks the solid it leaves. That is a different order of work, and the old ceiling
/// would have turned the feature into a timeout: the customer taps "Describe it", waits three minutes and is told it failed. That is
/// the complaint this whole feature answers, so it must not be how the feature arrives.
///
/// MEASURED on a Mac mini against the real Claude subscription, `hub/scripts/measure_variants.py`:
///
///   ONE design (`/v1/ask/design`, four briefs): 19.3 s, 21.0 s, 48.3 s, 68.9 s — a wall hook, a desk tidy, a 16:1
///   compound gear reducer and a 9-piece articulated dragon. All four passed on the first attempt.
///
///   SEVERAL designs (`/v1/ask/design/options`, three briefs, four designs each): 143.6 s, 239.4 s, 293.6 s. It is
///   slower by roughly the number of designs, because each one is its own sandbox run and its own printability check.
///
/// THE LIMITS ARE SET AGAINST THE STRUCTURAL WORST CASE, NOT THE WORST SAMPLE, because a timeout is a backstop and a
/// backstop set to the average is a bug that only appears on a slow day. **That principle was right and the numbers
/// were still wrong**, which is the next section.
///
/// # THE PHONE GAVE UP BEFORE THE MAC WAS EVEN ALLOWED TO FINISH (found)
///
/// **The app's ceiling was SMALLER than the hub's own budget for the same request** -- smaller, in fact, than the budget for a
/// SINGLE attempt -- so a slow brief could not succeed. The phone was guaranteed to hang up first.
///
/// The hub's budget for one `POST /v1/ask/design`, every number read off the Python and none of them guessed:
///
/// | Step | Constant | Seconds |
/// | --- | --- | --- |
/// | generation attempts | `ask/make.py` `GEN_ATTEMPTS` | 2 |
/// | ...each: the model | `llm/providers/claude_cli.py` `TIMEOUT_S` (and `llm/providers/base.py`) | 300 |
/// | ...each: running the script | `cad/sandbox.py` `DEFAULT_WALL_S` | 60 |
/// | ...each: measuring the result | `cad/worker.py` `DEFAULT_TIMEOUT_S` | 180 |
/// | then, on failure, the catalogue fallback: `choose_shape` then `propose` | `ask/design.py` `propose_design`, TWO model calls | 2 x 300 |
///
/// 2 x (300 + 60 + 180) + 2 x 300 = **1,680 s**. The app allowed **300 s**. One attempt alone may take 540 s.
///
/// The fallback is two calls and not one, which the first draft of this comment had wrong: `propose_design`
/// asks the model which catalogue shape to use and then asks it again how to size that shape. Worth stating,
/// because the whole argument here is arithmetic and an arithmetic argument with a wrong term is just an
/// opinion with a table.
///
/// Every value below was under his 900 s floor; the slicer, the one slow path somebody checked, already had 900 (`slicer/runner.py`
/// `DEFAULT_TIMEOUT_S`).
///
/// **Raising these is safe on the relay route, and that was measured, not assumed**:
/// the relay's nginx carries `proxy_read_timeout 3600`, the relay service has no reply clock of its own, and
/// the hub has held one connection for five hours. 3,600 s is therefore the real transport ceiling and nothing
/// here exceeds it.
///
/// THIS SHAPE IS STILL WRONG AND IS STILL KNOWN TO BE WRONG -- a held request does not survive the app being
/// backgrounded. `docs/HUB-API-EXTENSIONS.md` ("Generation should be a job, not a held request") carries the
/// design. Raising the ceiling does not pretend otherwise; it stops the phone losing a race it was never able
/// to win.
///
/// Pinned by `AskTimeoutTests`, which asserts the limit actually reaching the wire is above the measured worst case, above the hub's
/// own budget, and above the user's floor. If a measurement ever replaces these, change `measuredWorst…` in the same edit -- the
/// test compares the two, so a limit lowered without a new measurement fails rather than silently shipping.
enum AskTimeouts {
    /// The slowest `POST /v1/ask/design` measured, in seconds. Evidence, not a limit.
    static let measuredWorstSingle: TimeInterval = 68.9
    /// The slowest `POST /v1/ask/design/options` measured, in seconds. Evidence, not a limit.
    static let measuredWorstOptions: TimeInterval = 293.6

    /// What the HUB is allowed to spend on one `POST /v1/ask/design`, from the table above. A ceiling below this
    /// cannot be right whatever anyone measured: it hangs up on work the Mac is still permitted to be doing.
    static let hubBudgetSingle: TimeInterval = 1680

    /// What the HUB can spend inside one `POST /v1/ask/ai-search/run` (the agentic search, as one answer): the searching loop is
    /// bounded by its own `max_seconds` (180 s, `ask/agentic.py` `MAX_SECONDS`), and around it the plan and the final pick are two
    /// model calls that can each spend the 645 s worst case documented at `hubBudgetAskSlice`. 180 + 2 x 645. Read off the Python.
    /// Judging calls still in flight when the 180 s ends are NOT counted, so this is a bound on the realistic case. MEASURED, a
    /// good run: first find about 17.7 s, full summary about 41.2 s. A slow or backing-off site is far longer.
    static let hubBudgetAISearch: TimeInterval = 1470
    /// The agentic search as one answer, which is how it travels the relay. Equal to the hub tunnel's own backstop
    /// (`tunnel.py` `CALL_TIMEOUT_S`, 2400 s) so that if a run ever wedges it is the HUB that speaks first, in words, rather than the
    /// phone hanging up on work the Mac is still doing. Above `hubBudgetAISearch`; under `transportCeiling`.
    static let aiSearch: TimeInterval = 2400

    /// The shortest any timeout in this product may be.
    static let floor: TimeInterval = 900

    /// What the transport can actually carry: the relay's nginx `proxy_read_timeout`. A limit above this would be
    /// a number the network never honours.
    static let transportCeiling: TimeInterval = 3600

    /// One design: two generation attempts, each built and measured, plus a catalogue fallback if none got
    /// through the checks. Above `hubBudgetSingle` with headroom for the request itself.
    static let design: TimeInterval = 2400
    /// Three to five designs, each built and checked, with a replacement round if too few survived.
    ///
    /// BE HONEST ABOUT WHAT THIS DOES NOT COVER: five designs at the single-design budget would be far more than any held
    /// request can carry, so this is a bound on the realistic case and not a hard one. It is also the value the "Ask for a
    /// few designs" screen waits for (`CadDesignOptionsView`); the screen says the wait is a few minutes, because 144 to
    /// 294 s were measured.
    static let designOptions: TimeInterval = 3000
    /// Where every ask that is NOT a generation sits. One model call (300 s) is the whole of it, so this is the
    /// floor itself rather than a budget: it was 180 s, which is under the floor for no reason anyone recorded.
    static let quick: TimeInterval = 900

    /// What the HUB can spend inside one `POST /v1/ask/slice` before it answers, read off the Python and not measured end to
    /// end. The route holds ONE model call and then answers 202; the slice itself is a job the phone polls, so none of its
    /// time is in here.
    ///
    /// | Step | Constant | Seconds |
    /// | --- | --- | --- |
    /// | the model call that times out (a timeout ends the model ladder) | `llm/providers/claude_cli.py` `TIMEOUT_S` | 300 |
    /// | a sign-in that does not authenticate: look for another one, ONCE | `DISCOVERY_TIMEOUT_S` | 45 |
    /// | ...then the whole ladder again | `TIMEOUT_S` | 300 |
    /// | reading the printer's presets and the settings | `presets_for`, measured on a 348-filament list | 0.14 |
    ///
    /// 300 + 45 + 300 = **645 s**. NOT counted, and an assumption: a rung that ENDS the ladder early by reporting the
    /// subscription allowance used up. That is reported when `claude` returns, which is seconds, and was not measured.
    static let hubBudgetAskSlice: TimeInterval = 645

    /// `POST /v1/ask/slice`. **Above `hubBudgetAskSlice`**, because a client that hangs up first abandons work the Mac then
    /// finishes: the customer sees a failure, the slice runs, and the result is thrown away, with nothing in any log saying why.
    /// `quick` (900) was used first and satisfied the user's floor while meeting only half of that: 900 is the floor, not the hub's
    /// budget, and the two are different requirements. The 555 s of headroom is for the exhausted-rung term above. Pinned by
    /// `RequestFloorTests.testTheAskSliceLimitBeatsTheHubsOwnBudget`.
    static let askSlice: TimeInterval = 1200

    /// Work the Mac does on the customer's own file: `POST /v1/adapt/inspect`, `POST /v1/adapt/apply`,
    /// `GET /v1/adapt/jobs/{id}` and `POST /v1/cad/designs`.
    ///
    /// **These four were left on `makeRequest`'s default 15 s** (found from the user's timing out; every neighbour had a value,
    /// these had none, so it was an omission and not a decision). The hub has no clock of its own for them: `adapt_inspect`
    /// reads the file in a thread (`AdaptEngine.inspect`: the 3MF's model XML and the settings, no slicing, no subprocess) and
    /// `adapt_apply` answers 202 at once and runs as a job. Measured on this Mac, idle-ish, inspect took 0.0 s for a 390 MB
    /// G-code (it reads the first 32 KB and the last 512 KB), 0.2 to 2.1 s for ordinary 3MFs, and **10.0 s and 11.5 s for two 16
    /// MB multi-object 3MFs**, per request, before the relay hop and before the hub's per-printer state lookup. That is under 15
    /// s only when nothing else is running, which is not this Mac while it prints. So the floor, which is the user's number.
    static let prepare: TimeInterval = floor

    /// The ONE request in the product that is deliberately shorter than `floor`: `GET /v1/health`.
    ///
    /// `AppModel` uses it to ask "is the hub there?" before choosing a route. A fifteen-minute answer to "are you there" is
    /// not an answer, and the user's rule is about work taking time, not about waiting a quarter of an hour to learn a Mac is
    /// off. Everything else is raised to `floor` by `clamped(_:)`, so this exemption is a single value named here, and a test
    /// asserts it is the only one.
    static let liveness: TimeInterval = 15

    /// The limit that may reach the wire. Both clients pass EVERY request's limit through this, so a route that forgets to say
    /// (it used to get 15 s) or says a short number (20, 30, 60, 120 in 40-odd places) cannot go under the user's floor.
    /// `liveness` is the single value let through unchanged. Anything above `floor` is untouched.
    static func clamped(_ requested: TimeInterval) -> TimeInterval {
        requested == liveness ? requested : max(requested, floor)
    }
}

/// See `HubAPI.clearAlerts`.
enum AlertClearScope: String, Equatable { case live, resolved, all }

/// Everything the app needs from the hub. The real implementation is `HTTPHubClient`; `MockHub` implements the same protocol for
/// previews, the simulator and tests. READING A CHAT THREAD: use `chatThread(id:)` and nothing else. `GET /v1/chat/threads/{id}`
/// is the whole transcript, which only grows and can exceed the relay's 1 MiB (measured: four 200 KB tool results are enough);
/// over the relay the hub answers 413, the same size every time, so a "Try again" for it can never work. `ChatThreadPaging` asks
/// for `?paged=1&from=&measured_from=` and `chatThread(id:)` follows `next_from` until it is null. A hub test fails if app source
/// names a thread route without `paged=1`.
protocol HubAPI: AnyObject, Sendable {
    var isMock: Bool { get }

    func printers() async throws -> [Printer]
    /// `PUT /v1/printers/order`: the ONE printer order, kept on the hub so every device agrees. Send every id in the order
    /// wanted; the hub drops unknown ids, appends any left out, and answers with the order now in force.
    func setPrinterOrder(_ ids: [String]) async throws -> [String]
    func printer(id: String) async throws -> Printer
    /// Raw JSON payloads of partial `Printer` updates. Finishes with an error when the connection drops.
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error>

    func discover() async throws -> [DiscoveredPrinter]
    func catalogue() async throws -> Catalogue
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome

    func recordings(printerId: String) async throws -> [Recording]
    func recordingIndex(jobId: String) async throws -> [IndexEntry]
    /// The same, thinned by the hub to at most `maxFrames` evenly spaced pictures (first and last always kept). A long
    /// print has thousands of frames and a 3 MB index; a scrubber needs a few hundred. A hub that predates the `max`
    /// parameter ignores it and sends everything, so the caller must still cope with a long answer.
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry]
    /// Only the pictures from `since` on (that picture included), for a recording that is still growing. Over the relay
    /// a whole index of a long print is several answers, so a screen that refreshes asks for the new end, not all of it.
    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry]
    /// Recordings folded into prints: one row per print, however many segments it was recorded in.
    func prints(printerId: String) async throws -> [PrintRun]

    /// JPEG bytes for a frame, thumb, snapshot or job thumbnail. `urlString` is whatever
    /// the hub put in the JSON: an absolute URL or a path on the hub.
    func imageData(urlString: String) async throws -> Data
    /// The same, plus which KIND of picture it is (`HubPicture.Source`), and `PictureMissing` (with the hub's sentence)
    /// when the hub has none. The default is in `HubPicture.swift`.
    func printPicture(urlString: String) async throws -> HubPicture
    /// The newest picture the Mac already HOLDS of a camera, and when it was taken. It never asks the camera, so it answers
    /// when the camera does not. `HubError.notFound` when there is none, or the hub is older than this.
    func savedCameraPicture(liveUrl: String) async throws -> SavedCameraPicture
    /// Frames of a live MJPEG camera.
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error>

    func health() async throws -> HubHealth

    // Parity additions (docs/HUB-API-EXTENSIONS.md). A hub that lacks one answers 404 (`HubError.notFound`);
    // a transport that cannot carry one throws `HubError.needsDirectConnection`. Neither is defaulted here.
    func analytics(printerId: String) async throws -> PrinterAnalytics
    func objects(printerId: String) async throws -> PrintObjectsResponse
    func files(printerId: String) async throws -> [HubFile]
    func fileMetadata(printerId: String, path: String) async throws -> FileMetadata
    /// Which colours a G-code file asks for and how each head compares. A hub or printer without it answers 404.
    func fileTools(printerId: String, path: String) async throws -> FileTools
    func recentJobs(printerId: String) async throws -> [JobSummary]
    /// Which alerts a Clear removes. The hub gets the same DELETE from two buttons that mean different
    /// things, and used to sweep resolved notes out of the bell whenever a live problem was dismissed.
    /// `live` is the "Needs you" Clear (a standing problem he has dealt with); `all` is the bell's
    /// (empty my notifications); `resolved` is reserved for dismissing notes alone. A hub that
    /// predates the parameter ignores it and clears everything, which is what it always did.
    func clearAlerts(printerId: String, scope: AlertClearScope) async throws
    /// `DELETE /v1/printers/{id}/alerts?scope=live&id=<alert id>`: ONE action card's Dismiss / It's fine clears that one
    /// alert and leaves the printer's others. A hub that predates `id` ignores it and clears every live alert.
    func clearAlert(printerId: String, alertId: String) async throws
    /// `POST /v1/printers/{id}/alerts/{alert}/restore`: Undo for a card's It's fine / Dismiss. The hub shows it again only
    /// while the printer still reports it. Answers `{"restored": bool}`.
    func restoreAlert(printerId: String, alertId: String) async throws -> Bool
    /// `POST /v1/printers/{id}/controls/retry`: "Try the controls again". A Bambu that refused one of the hub's own
    /// unsigned commands has some controls withheld for a while; this makes the hub forget that now. Sends nothing to
    /// the printer. Answers `{forgotten, capabilities}`; a hub that predates it answers 404.
    func retryControls(printerId: String) async throws -> ControlsRetryAnswer
    /// `POST /v1/printers/{id}/plate_cleared` (robustness): "I took the part off." Hub bookkeeping only; nothing is sent to
    /// the printer. A hub that predates it answers 404, which the app words as "your Mac needs updating".
    func plateCleared(printerId: String) async throws
    /// `GET /v1/overview` (docs/HUB-API-CONTRACT.md): the verdict line, each printer's group and freshness, and
    /// every open action card with its buttons. Read-only. A hub that predates it answers 404 (`HubError.notFound`), and
    /// the app then falls back to working out "Needs you" itself (`PrinterGroups.needsYou`).
    func overview() async throws -> HubOverview
    func updateNotificationPrefs(_ prefs: NotificationPrefsPayload) async throws
    /// `GET /v1/notification-prefs`: the hub's own copy, the source of truth for the camera check. A hub that predates
    /// it answers 404 (`HubError.notFound`) and the phone falls back to sending its local value with the whole copy.
    func notificationPrefs() async throws -> HubNotificationPrefs
    /// `PUT /v1/notification-prefs/ai-check/{id}` `{on}`: sets ONE printer's camera check and nothing else.
    func setAICheck(printerId: String, on: Bool) async throws -> HubNotificationPrefs
    /// Hands the hub the push token for the Live Activity watching one printer's print.
    ///
    /// A DIFFERENT TOKEN FROM THE APNs DEVICE TOKEN, and not interchangeable: ActivityKit mints
    /// this one when the activity starts, it is good only for that activity, and it only works
    /// against the `.push-type.liveactivity` topic. Sending an activity update to a device token
    /// produces a tile that never changes and no error anywhere to say why.
    func registerLiveActivity(printerId: String, token: String) async throws
    /// The same, with ActivityKit's own id for the card, so a token iOS REISSUES mid-card keeps the card's age on the
    /// hub (its 7h45m retirement clock). A requirement, not only an extension method, so a call through `HubAPI`
    /// reaches the client's own version.
    func registerLiveActivity(printerId: String, token: String, activityId: String) async throws
    /// Hands the hub ActivityKit's PUSH-TO-START token (`POST /v1/live-activity-start-token`), which lets the hub start
    /// the lock-screen card for a new print with the app closed. An old hub answers `notFound`.
    func registerLiveActivityStartToken(_ token: String, device: String) async throws
    /// The hub's broadcast channel for a lock-screen card the APP starts (`POST /v1/live-activity-channel`). A card on
    /// it is updated by the hub with the app closed and no token handed back. nil: the hub has no channel (Broadcast not
    /// switched on yet), so the card is started with a token as before. An old hub answers `notFound`.
    func liveActivityChannel() async throws -> String?
    /// Tells the hub a card is listening on its channel (`POST /v1/live-activity-channel-card`), which is how the hub
    /// knows a start landed. `startedAt` is when THIS app started it (nil for a card the hub started). True if the hub
    /// accepted it; false means the channel is from a cycle the hub has already ended.
    func reportLiveActivityChannelCard(channelId: String, startedAt: Date?) async throws -> Bool
    /// The customer's Library (Make tab).
    func library() async throws -> [LibraryItem]
    /// Removes a model from the Library AND its stored file. There is no undo, so every caller confirms first.
    func deleteModel(id: String) async throws
    /// Renames a Library entry. The DISPLAY name only: the stored file keeps its name, so a model renamed
    /// after it was adapted still opens at the same `path`.
    func renameModel(id: String, to name: String) async throws -> LibraryItem

    // --- Designs made on the Mac (`/v1/cad/*`) ------------------------------------------------
    /// `GET /v1/cad/vocabulary`. Succeeds only when the Mac's design engine is installed, so this is
    /// how the app ASKS rather than assuming -- the engine is an optional install and the hub answers
    /// 503 without it.
    func cadIsAvailable() async -> Bool
    /// `GET /v1/printers/{id}/bed-mesh`. 404/501 means this printer does not measure its bed, which is
    /// NOT the same as a flat one and must never be drawn as one.
    func bedMesh(printerId: String) async throws -> BedMesh
    /// `GET /v1/printers/{id}/config/macros`: every macro on the printer with its full body. READ-ONLY. A value is hidden only
    /// when its option is named like a credential, and `note` says which by name. 404 means this printer has none to read.
    func printerMacros(printerId: String, includeSecrets: Bool) async throws -> PrinterMacros
    // --- The printer page's panels (docs/HUB-API-EXTENSIONS.md §7). All read-only; 404 = this printer has no such thing.
    /// `GET /v1/printers/{id}/console?count=`: the printer's own console log, temperature chatter removed.
    func consoleLog(printerId: String, count: Int) async throws -> ConsoleLog
    /// `GET /v1/printers/{id}/commands/catalog`: every command the printer answers to, for autocomplete and macro buttons.
    func commandCatalog(printerId: String) async throws -> CommandCatalog
    /// `GET /v1/printers/{id}/temps/history?seconds=`: the recent past the printer kept, for the small graph.
    func tempHistory(printerId: String, seconds: Int) async throws -> TempHistory
    /// `GET /v1/printers/{id}/system`: firmware, host, boards, lifetime totals, input shaper, updates, power devices.
    func printerSystem(printerId: String) async throws -> PrinterSystem
    /// `GET /v1/printers/{id}/bed-mesh/profiles`: the bed meshes the printer has saved, and which one is loaded.
    func meshProfiles(printerId: String) async throws -> MeshProfiles
    /// `GET /v1/printers/{id}/endstops`: each endstop read now. 409 with a sentence while printing or paused.
    func endstops(printerId: String) async throws -> EndstopReading
    /// `GET /v1/printers/{id}/config`: the config files the printer keeps, and which of them can be read here.
    func printerConfigFiles(printerId: String) async throws -> PrinterConfigFiles
    /// `GET /v1/printers/{id}/config/file?path=`: one config file as the printer holds it, credential values hidden by name.
    func printerConfigFile(printerId: String, path: String, includeSecrets: Bool) async throws -> PrinterConfigText
    /// `GET /v1/printers/{id}/source`: the maker's open-source firmware that bears on this printer. Downloads NOTHING.
    func vendorSource(printerId: String) async throws -> VendorSourceList
    /// `POST /v1/printers/{id}/source/fetch`: the customer has ALLOWED it. Downloads this ONE file at a named revision.
    func fetchVendorSource(printerId: String, repo: String, path: String) async throws -> VendorSourceFile
    /// `GET /v1/ledger/attempts?printer_id=`: what the hub recorded about each print on one printer, newest first. A hub
    /// without the ledger answers 404; the job screen then shows only what the History row itself knows.
    func ledgerAttempts(printerId: String) async throws -> [LedgerAttempt]
    /// One PAGE of that list: `limit` prints, newest first, older than the print `before` names (nil: the newest page).
    /// The hub thins each print's ETA history to the few predictions the estimate rows read, and a page of 50 is ~100
    /// KB, inside the relay's 1 MiB frame. A hub that predates `before` answers the first page again, so a caller stops
    /// when a page brings nothing new (`JobDetailLedgerPaging`). Defaulted to `ledgerAttempts` for stubs.
    func ledgerAttempts(printerId: String, limit: Int, before: String?) async throws -> [LedgerAttempt]
    /// `GET /v1/ledger/attempts/{id}/bed-mesh`: the bed as it was when that print began. Always answers for a known
    /// print; `status` says which of five things is true.
    func ledgerBedMesh(attemptId: String) async throws -> BedMeshRecord
    /// The same `GET /v1/ledger/attempts?printer_id=` list, read for its bed-mesh facts ONLY (id, start, mesh status, file).
    /// Every other field is skipped unread: on an SV08 Max the full list was 50 MB (nearly all `eta_predictions`; a
    /// hub on thins those, see above) and decoding it all took the phone over three minutes. Defaulted to `ledgerAttempts`
    /// for stubs.
    func ledgerMeshIndex(printerId: String) async throws -> [LedgerMeshEntry]
    /// `GET /v1/ledger/attempts/{id}/settings`: the slicer settings that print was sliced with. 404 when the hub recorded none.
    func ledgerSettings(attemptId: String) async throws -> PrintSettingsRecord
    /// `POST /v1/ledger/attempts/{id}/usable` `{usable, attempted}`: the one answer only the customer has -- how many of the
    /// parts on that print came out usable. Answers the attempt now holding it (a changed answer is a new version of the
    /// row, so the id can differ). The job screen's "Parts: N of M usable" line is drawn from it.
    func setUsableParts(attemptId: String, usable: Int, attempted: Int) async throws -> LedgerAttempt
    // "How was the print?" (hub/printerpilot_hub/howwasit.py, postprint.py). A hub too old to have them answers 404, which
    // the screen says in words. Defaulted (see the extension) so a stub with nothing to do with prints need not answer.
    /// `GET /v1/prints/asks?order=newest&limit=`: the prints nobody has answered, newest first.
    func printAsks(limit: Int) async throws -> PrintAsksPage
    /// `POST /v1/prints/{key}/answer`. `rating` is one of great / ok / poor / failed / dismissed. Dismissing closes the
    /// question and keeps the print's record.
    func answerPrintAsk(key: String, rating: String, note: String?) async throws -> PrintAskAnswer
    /// `POST /v1/prints/asks/dismiss-older` `{"older_than_days": n}`: closes every waiting question whose print ended more than
    /// `n` days ago, as "dismissed". Never touches a print record. A hub without the route answers 404 (`HubError.notFound`).
    func dismissOlderAsks(olderThanDays: Int) async throws -> DismissOlderResult
    /// `POST /v1/prints/{key}/photos`: one photo of the print, multipart. A relay connection cannot carry it.
    func addPrintAskPhoto(key: String, jpeg: Data) async throws
    /// `POST /v1/prints/{key}/diagnose`: why it came out like that. Runs the customer's AI on the hub, so it can take a minute.
    func diagnosePrint(key: String, question: String?) async throws -> PrintDiagnosis
    /// `GET /v1/printers/{id}/filament`: how much is left on the reels in this printer's slots. A hub without the
    /// route answers 404, which the printer page treats as "nothing to show" rather than an error -- the customer
    /// may simply not have set up a reel, which is the ordinary case on a printer that reports no slots of its own.
    func printerFilament(printerId: String) async throws -> PrinterFilament
    /// `POST /v1/filament/reels/{id}/weigh`: a weight from the kitchen scales. The hub treats this as a
    /// MEASUREMENT: it replaces the estimate and resets the drift.
    func weighReel(id: String, _ weighIn: FilamentWeighIn) async throws -> FilamentReel
    /// `POST /v1/filament/reels`: a fresh reel. Only the material is required.
    func createReel(_ reel: FilamentNewReel) async throws -> FilamentReel
    /// `PUT /v1/printers/{id}/filament/{slot}` with `{"colour_hex"}` and NO `reel_id`: save a colour on the hub's own reel record, for
    /// a printer that stores none (wave 3 (a)). Sends nothing to the printer, so it is allowed at any time, mid-print included.
    /// A refusal throws `HubError.server` carrying the hub's own sentence and next step.
    func setReelColour(printerId: String, slot: Int, hex: String) async throws -> FilamentReel
    /// `PUT /v1/printers/{id}/filament/{slot}/fullness`: how full a reel set on the printer is. Answers the updated slot row.
    /// Writes the hub's ledger only; nothing reaches the printer. Refusals (409, 422) carry the hub's reason and fix.
    func setFullness(printerId: String, slot: Int, fraction: Double) async throws -> PrinterFilament.Slot
    /// `GET /v1/cad/designs`.
    func cadDesigns() async throws -> [CadDesignSummary]
    /// `GET /v1/cad/designs/{id}/revisions/{rev}` -- the built shape, its size, and the hub's checks.
    func cadRevision(design: String, revision: String) async throws -> CadRevision
    /// `POST /v1/cad/designs` with an explicit part. Needs no AI provider.
    func createCadDesign(part: [String: Any], intent: String) async throws -> CadRevision
    /// `POST /v1/cad/designs` with `{from_model}` (hub, "Change this model"): a NEW design whose first step is that Library
    /// model, copied into the design. The Library file is only read. An older hub answers `notFound`/422.
    func createCadDesign(fromModel modelId: String) async throws -> CadRevision
    // THE DESK TIDY'S TWO ROUTES ARE GONE. They were `deskTidyOptions` (`POST /v1/cad/options`, designs for a
    // pen-pot/note-tray/paper-slot brief) and `createCadDesign(optionSet:option:printer:)` (`POST /v1/cad/designs` with
    // `{option_set, option}`), which turned one of those offered designs into a design of its own. Nothing else called
    // either: the "ask for several designs" route has its own pair (`askDesignOptions` + `chooseDesignOption`), which are
    // untouched. The hub still SERVES `POST /v1/cad/options`; the app no longer asks.
    /// `GET /v1/cad/vocabulary` IN FULL: every operation a design can be made of, each field's label, unit, range, default and
    /// choices. The step list and the step editor are drawn from this and from nothing typed into the app.
    func cadVocabulary() async throws -> CadVocabularyDoc
    /// `GET /v1/cad/designs/{id}`: the design and every version of it.
    func cadDesign(id: String) async throws -> CadDesignDetail
    /// `POST /v1/cad/designs/{id}/revisions` with a `change` (add steps, set values, remove steps): a new version. Needs no AI.
    /// A refusal throws with the hub's own sentence, and nothing is saved.
    func changeCadDesign(design: String, parent: String?, change: CadChange, intent: String?) async throws -> CadRevision
    /// `POST /v1/cad/designs/{id}/assets`: a PNG, JPEG or SVG for an `emboss_image` step. The body is the raw file.
    func addCadAsset(design: String, data: Data) async throws -> CadAsset
    /// `GET /v1/cad/designs/{id}/revisions/{rev}/export?format=`: the built model as `stl`, `3mf`, `step` or `glb`.
    func cadExport(design: String, revision: String, format: String) async throws -> Data
    /// `POST /v1/cad/designs/{id}/revisions/{rev}/print-time`: the slicer measures it on the Mac. Returns the job (202).
    func cadPrintTime(design: String, revision: String) async throws -> CadJobInfo
    /// `GET /v1/cad/jobs/{id}`.
    func cadJob(id: String) async throws -> CadJobInfo
    /// `GET /v1/ask`: whether an AI is set up on the hub, and what can and cannot be asked.
    func askCapabilities() async throws -> AskCapabilities
    /// `POST /v1/ask/design`: "a 40 mm hook that holds a broom handle". The AI WRITES the geometry for it, the hub runs
    /// it in a sandbox and checks the result, and only a part that passed is stored. If it cannot get one through the
    /// checks it offers the closest ready-made shape instead and SAYS SO (`route` is `catalogue`, `substituted` true).
    /// A refusal is a normal answer (`created` false) with the hub's words. Slow: see `AskTimeouts`.
    func askDesign(request: String) async throws -> AskedDesign
    /// The same, checked against one printer's bed. The hub needs a printer when the customer has more than one: without it
    /// it makes nothing and says "choose a printer and ask again". `printer` nil is `askDesign(request:)`.
    func askDesign(request: String, printer: String?) async throws -> AskedDesign
    /// `POST /v1/ask/design/{id}/discard`: undo for `askDesign`. The hub refuses once the design has been changed.
    func discardAskedDesign(id: String) async throws
    /// `POST /v1/ask/design/options`: three to five designs, each written by the AI, built and checked on the Mac, offered to
    /// choose from. Nothing is stored until one is chosen. The slowest call there is: see `AskTimeouts.designOptions`.
    func askDesignOptions(request: String, printer: String?, count: Int?, answers: String?) async throws -> CadDesignOptions
    /// `GET /v1/ask/design/options/{id}/{n}/model`: the picture of one offered design, as an STL (the checked bytes).
    func designOptionModel(optionSet: String, option: Int) async throws -> Data
    /// `POST /v1/ask/design/options/{id}/choose`: the chosen option becomes a design; the rest are thrown away.
    func chooseDesignOption(optionSet: String, option: Int) async throws -> CadRevision
    /// `POST /v1/ask/design/options/{id}/discard`: none of them; the whole set is thrown away and nothing is stored.
    func discardDesignOptions(optionSet: String) async throws
    /// `POST /v1/cad/designs/{id}/revisions` with an `instruction`: the AI changes the NUMBERS of an existing design.
    func reviseCadDesign(design: String, instruction: String) async throws -> CadRevisionChange
    /// `POST /v1/cad/designs/{id}/revert`: a new version with an older one's steps. Nothing is deleted; it can be undone too.
    func revertCadDesign(design: String, to revision: String) async throws -> CadRevision
    /// `POST /v1/ask/why`: an explanation built from what the hub recorded, with the facts it rests on.
    func askWhy(question: String, subject: AskWhySubject) async throws -> AskWhyAnswer
    /// `POST /v1/chat/threads`: a new conversation. See `askAssistant`, which is what callers use.
    func chatNewThread() async throws -> ChatThreadRef
    /// `POST /v1/chat/threads/{id}/turns`: says something. `filePath` names a file on the Mac; the hub resolves it inside the
    /// customer's own file space or refuses (403). `attachmentId` names a photo or file the PHONE uploaded with `chatAttach`
    /// to this same conversation. At most one of the two. Answers 202 with a job to poll.
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket
    /// A photo or file from this phone, put on the hub for one conversation: `POST .../attachments`, then the bytes in
    /// pieces as base64 JSON, then `.../complete`. The same three calls on the home network and through the relay (whose
    /// frames are capped at 1 MiB, which is why it is in pieces). Refuses a file over `ChatAttachmentLimits.maxBytes`
    /// before sending a byte. See `ChatAttachmentUpload`.
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef
    /// `GET /v1/chat/jobs/{id}`.
    func chatJob(id: String) async throws -> ChatJobStatus
    /// `POST /v1/chat/threads/{id}/stop`: asks the hub to stop the running turn. 202 when it was running; 409 (thrown as
    /// `HubError.server(status: 409, ...)`) when nothing is. The job then ends normally with an answer saying it stopped.
    func chatStop(thread: String) async throws
    /// ONE PIECE of a picture attached to an assistant turn: `GET /v1/chat/threads/{id}/attachments/{aid}?offset=&length=`
    /// (APP-CONTRACT-1C §2). Callers use `chatImage(thread:attachment:)`, which walks the pieces until `done`.
    func chatAttachmentPiece(thread: String, attachment: String, offset: Int, length: Int) async throws -> ChatAttachmentPiece
    /// ONE PAGE of a conversation (`ChatThreadPaging` says why it is never the whole thing in one read). Callers use
    /// `chatThread(id:)`, which walks the pages and joins them.
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage
    /// `GET /v1/chat/threads`: every conversation on the hub, newest activity first (summaries, no transcripts).
    func chatThreads() async throws -> [ChatThreadSummary]
    /// `DELETE /v1/chat/threads/{id}`: forgets one conversation and its attachments. The hub refuses (409, in words) while a
    /// turn is running in it.
    func chatDeleteThread(id: String) async throws
    /// `GET /v1/chat/memory`: the notes the assistant keeps between conversations, with the hub's promise about them.
    func chatMemory() async throws -> ChatMemoryList
    /// `POST /v1/cad/model/inspect`: what is inside a Library model (parts, sizes, colours, watertightness). Reads only. Can take
    /// minutes behind another model job, so it waits the long time.
    func modelInspect(modelId: String) async throws -> ModelInspection
    /// `POST /v1/cad/model/edit`: stretch a part and/or cut a hole in a part of a 3MF. Saves a NEW Library model; the original is
    /// untouched. A refusal is thrown as `HubError.server` carrying the hub's `reason` then `fix`, verbatim.
    func modelEdit(_ request: ModelEditRequest) async throws -> ModelEditResult
    /// `POST /v1/cad/mesh`: cut into, or add onto, a Library model (STL or 3MF) with a shape or another model. The hub FLATTENS the
    /// result to one mesh and saves it as a NEW Library model; the original is untouched. A refusal is thrown as `HubError.server`
    /// carrying the hub's `reason` then `fix`, verbatim. Waits the long time.
    func meshCombine(_ request: MeshCombineRequest) async throws -> MeshCombineResult
    /// `POST /v1/cad/model/measure`: the distance between two points on a Library model, plate mm, optionally snapped to corners.
    /// Reads only; no file is written.
    func modelMeasure(_ request: ModelMeasureRequest) async throws -> ModelMeasurement
    /// `POST /v1/cad/model/from-step`: a STEP file in the Library, turned into a printable STL saved as a NEW Library model beside
    /// it (the STEP is untouched). Needs the design engine on the Mac. Waits the long time.
    func modelFromStep(modelId: String, name: String?) async throws -> MeshCombineResult
    /// `POST /v1/fuse/inspect`: does this 3MF or STL need its loose pieces fused? Reads only; slow on a big model, so it waits the long time.
    func fuseInspect(path: String) async throws -> FuseInspection
    /// `POST /v1/fuse/apply` (3MF only): fuse the pieces and write a NEW 3MF; the original is untouched. `slice` is the slicing request
    /// (its `modelPath` is ignored) that lets the hub slice before and after and count loose patches; nil means the answer says plainly
    /// that it was not checked. A refusal is thrown as `HubError.server` carrying the hub's `reason`.
    func fuseApply(path: String, slice: SliceRequest?) async throws -> FuseResult
    /// `DELETE /v1/chat/memory/{id}`: forgets one note. Throws with the hub's words if it is already gone.
    func chatForgetMemory(id: Int) async throws
    /// `DELETE /v1/chat/memory`: forgets every note. Returns how many.
    func chatForgetAllMemory() async throws -> Int
    /// `POST /v1/ask/ai-search`: AI search, stage 1. A description in, a deliberately varied and explained spread out.
    func askAISearch(description: String) async throws -> AISearchAnswer
    /// `POST /v1/ask/ai-search/similar`: AI search, stage 2. The id of the one the customer chose in, a tight set close to it out.
    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer
    /// `POST /v1/ask/ai-search/stream`: AI search, agentic and streamed. Yields the JSON payload of each server-sent event as it
    /// arrives (see `AISearchEvent.parse`). Throws BEFORE the first event when the hub refuses (no AI, 429 already running, Claude
    /// out of allowance), carrying the hub's own sentence. Ending the iteration closes the connection, which cancels the search.
    func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error>
    /// `GET /v1/ask/ai-search/history`: past AI searches, newest first.
    func aiSearchHistory() async throws -> [AISearchPast]
    /// `GET /v1/ask/ai-search/history/{id}`: one past search with its stored events, for `AISearchLive.replay`.
    func aiSearchHistoryEntry(id: String) async throws -> AISearchPastFull
    /// `DELETE /v1/ask/ai-search/history/{id}`.
    func aiSearchHistoryDelete(id: String) async throws
    /// `GET /v1/cad/shapes`: every shape the Mac can start a design from, with each one's settings, units and ranges.
    func cadShapes() async throws -> ShapeCatalogue
    /// `GET /v1/cad/shapes/thumbnails?ids=`: light meshes of each shape at its defaults, built in the background on the
    /// Mac and cached there. One answer is capped so it fits through the relay; `more` names what did not fit.
    func cadShapeThumbnails(ids: [String]) async throws -> ShapeThumbnailsPage
    /// `POST /v1/cad/preview`: a light mesh of one shape with these settings, for the live view while a number is
    /// dragged. A setting the shape cannot take throws with the hub's own sentence.
    func cadPreview(kind: String, params: [String: Any]) async throws -> ShapePreview
    /// `POST /v1/cad/preview` with `{part, design?}`: a light mesh of a WHOLE step list, built but not saved, for the live view
    /// while a design's steps are edited. A refusal throws `CadPreviewRefusal` (the hub's sentence and the step it named).
    /// `design` lends that design's uploaded pictures to an emboss-a-picture step.
    func cadPreviewPart(part: [String: Any], design: String?) async throws -> ShapePreview
    /// `POST /v1/cad/sketch/solve` `{sketch}` (hub): the sketch's points moved until every rule and measurement holds, how many
    /// more would define it, and which rules disagree. Pure arithmetic on the Mac; nothing is written. A sketch the hub will not
    /// read (unknown id, over a limit) throws with its sentence. An older hub answers `notFound`.
    func cadSketchSolve(sketch: [String: Any]) async throws -> CadSketchSolution
    /// Adds a model to the Library: `POST /v1/library/models` (multipart). `fileURL` nil = a bookmark.
    func importModel(fileURL: URL?, origin: ModelOrigin) async throws -> LibraryItem
    /// `POST /v1/preview/3mf`: the hub reads a 3MF (Model I/O cannot) and returns geometry plus colour. A hub without
    /// it answers 404; a relay connection (request bodies are JSON) throws `needsDirectConnection`.
    func preview3MF(fileURL: URL) async throws -> ModelPreview3MF
    /// `POST /v1/preview/model`: a model already on the hub, named by `path` or by the prepared file's `adaptJob`.
    /// Plain JSON both ways, so unlike `preview3MF(fileURL:)` it works over the relay too.
    func previewModel(path: String?, adaptJob: String?) async throws -> ModelPreview3MF
    /// The same, for ONE slicer plate of a multi-plate 3MF (`plate`, from 1), or the whole file when nil.
    func previewModel(path: String?, adaptJob: String?, plate: Int?) async throws -> ModelPreview3MF
    /// The same model at FULL detail (`PackedPreview`): the packed mesh in frame-sized chunks, cached on the phone. nil when this
    /// hub cannot (an older one, a mock): the caller keeps the simplified model it already has. `progress` runs 0...1.
    func previewModelFull(path: String?, adaptJob: String?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF?
    /// Full detail of ONE plate (see `previewModel(path:adaptJob:plate:)`).
    func previewModelFull(path: String?, adaptJob: String?, plate: Int?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF?
    /// `POST /v1/preview/toolpaths` without `from`: a slice's layers, legend and bed, no geometry. Read-only. A hub that
    /// predates it answers 404 (`HubError.notFound`).
    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary
    /// The same route with `from`: a window of layers' geometry, small enough to cross the relay. `next` says where to go on.
    /// `travel` asks for the non-printing moves too (the hub leaves them out by default, as Orca does, because they are
    /// most of a file's moves and none of its shape).
    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow
    /// `toolpathLayers` for an app that puts a too-big layer back together from PARTS (it sends `parts: true`; `part` says
    /// which piece of layer `from`). A hub that predates parts thins the layer as before and never says `next_part`.
    func toolpathLayerPart(job: String?, path: String?, from: Int, part: Int, count: Int, travel: Bool) async throws -> ToolpathWindow
    /// `GET /v1/printers/{id}/bed`: how big this printer's build plate is, or `known == false`.
    func bedSize(printerId: String) async throws -> BedSize
    /// OPTIONAL: asks what a stored model was prepared for. A hub that 404s is fine.
    func inspectAdapt(path: String) async throws -> AdaptInspection
    /// `POST /v1/adapt/apply`: starts the one-click adaptation and returns the job (202). A hub without it 404s.
    func applyAdapt(_ request: AdaptApplyRequest) async throws -> AdaptJob
    /// `GET /v1/adapt/jobs/{id}`: the job's progress, and its result once it is finished.
    func adaptJob(id: String) async throws -> AdaptJob
    /// `POST /v1/adapt/jobs/{id}/slice`: slice a file the hub PREPARED, exactly as prepared. Returns a NEW job (202) whose
    /// result is an ordinary sliced one. 404 when the hub no longer holds the prepared file.
    func sliceAdaptJob(id: String) async throws -> AdaptJob
    /// `POST /v1/adapt/copies`: lay out N copies (or as many as fit) of a model on one plate for a printer's bed. Never slices.
    /// A refusal is a `CopiesFailure` in the hub's words, with `maxFit` when the answer was "only N fit". 404 means an older hub.
    func addCopies(_ request: CopiesRequest) async throws -> CopiesResult
    /// `POST /v1/adapt/fits`: how many copies fit on each printer's plate, with the drawing. READ-ONLY. 404 with no reason is an
    /// older hub (the line hides itself); a refusal is a `CopiesFailure` in the hub's words. A REQUIREMENT, not an extension
    /// default (see the note above `gcodeInfo`).
    func copiesFit(_ request: FitsRequest) async throws -> FitsAnswer
    /// `POST /v1/adapt/size-table`: how many fit at each size, on one printer. READ-ONLY. Same refusal mapping as `copiesFit`.
    func sizeTable(_ request: SizeTableRequest) async throws -> SizeTableAnswer
    /// `POST /v1/adapt/size-estimate`: about how long and heavy one piece is at each size, from a background slice on the Mac.
    /// `state` is "running" until it is ready: ask again with the same body.
    func sizeEstimate(_ request: SizeEstimateRequest) async throws -> SizeEstimateAnswer

    // The print queue (docs/HUB-API-CONTRACT.md, "Queue"). A hub without it answers 404, which the Queue tab
    // says in words instead of showing an empty list. Refusals throw `QueueFailure` with the hub's own words.
    func queue() async throws -> QueueSnapshot
    func queueCandidates() async throws -> [QueueCandidate]
    func addToQueue(_ request: AddToQueueRequest) async throws -> QueueEntry
    func removeFromQueue(id: String) async throws
    func reorderQueue(_ order: [String]) async throws -> QueueSnapshot
    /// Check the file against the printer, send it, start the print. Returns at once; poll `queueTransfer`.
    ///
    /// `sendAnyway` overrides a PRE-FLIGHT stop and nothing else, so it has no default here: Swift forbids a
    /// default in a protocol requirement, and the convenience below supplies the only safe one.
    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer
    func queueTransfer(id: String) async throws -> QueueTransfer
    // The tray-mapped start on a multi-tool Bambu (the H3C, HUB-API-EXTENSIONS §8b). Requirements, not extension
    // defaults, for the reason given below: an extension-only method is bound statically and the relay's would never run.
    /// `GET /v1/queue/{id}/tools?printer=`: the colours a queued job was sliced with and the trays loaded now, in the
    /// `files/tools` shape. Read-only. `mappingKind == "bambu_trays"` is the only answer that changes what Start does.
    func queueTools(id: String, printerId: String) async throws -> FileTools
    /// `GET /v1/printers/{id}/trays`: the reels loaded now, from the printer's own last report. Read-only.
    func printerTrays(printerId: String) async throws -> [LoadedTray]
    /// `POST /v1/queue/{id}/start` with the customer's confirmed tray choice. `QueueStartRequest.mapped` builds the body.
    func startQueuedMapped(id: String, _ request: QueueStartRequest) async throws -> QueueTransfer

    // Named queues and lists (docs/HUB-API-CONTRACT.md, "Named queues" and "Lists"). Each is a protocol REQUIREMENT and not only an
    // extension default below: a method that lives only in the extension is bound statically, so the relay client's real version
    // would never run and the phone would answer "hub too old" to a hub that has the route.
    /// `PATCH /v1/queue/{id}`: move a job to another queue (it goes last) and/or rename it. Answers the whole view.
    func editQueueEntry(id: String, _ edit: QueueEntryEdit) async throws -> QueueSnapshot
    /// `PUT /v1/queue/order` with `queue`: reorders ONE queue; the other queues' jobs keep their places.
    func reorderQueue(_ order: [String], queueId: String) async throws -> QueueSnapshot
    func createQueue(name: String, printers: QueueLinks) async throws -> QueueSnapshot
    func editQueue(id: String, name: String?, printers: QueueLinks?) async throws -> QueueSnapshot
    /// A queue with jobs needs `moveTo` (the queue they go to); no file is deleted.
    func deleteQueue(id: String, moveTo: String?) async throws -> QueueSnapshot
    func orderQueues(_ order: [String]) async throws -> QueueSnapshot
    func lists() async throws -> ListsSnapshot
    func createList(name: String) async throws -> ListsSnapshot
    func renameList(id: String, name: String) async throws -> ListsSnapshot
    func deleteList(id: String) async throws -> ListsSnapshot
    func orderLists(_ order: [String]) async throws -> ListsSnapshot
    func addToList(id: String, _ request: ListAddRequest) async throws -> ListsSnapshot
    func removeFromList(id: String, item: String) async throws -> ListsSnapshot
    func moveListItem(id: String, item: String, to list: String) async throws -> ListsSnapshot
    func orderListItems(id: String, _ order: [String]) async throws -> ListsSnapshot

    // The hub's AI helpers (hub/printerpilot_hub/llm). Bring your own key; a key is never sent back.
    // A hub without them answers 404, which the AI screen says in words.
    func llmProviders() async throws -> LLMProviderList
    func saveLLMProvider(id: String, _ save: LLMProviderSave) async throws -> LLMProviderInfo
    func removeLLMProvider(id: String) async throws
    /// One cheap real call with the saved key, so the customer can be told it works.
    func probeLLMProvider(id: String) async throws -> LLMProbeResult
    // Which Claude sign-in the hub uses, and signing in / switching from the phone (docs/HUB-API-CONTRACT.md, "AI sign-in").
    func claudeAccounts() async throws -> ClaudeAccounts
    /// `signIn` is an id from `claudeAccounts()`; nil means the standard one.
    func startClaudeLogin(signIn: String?) async throws -> ClaudeLoginStart
    /// Throws `HubError.unprocessable` with the hub's own words when the code did not work.
    func completeClaudeLogin(code: String) async throws -> ClaudeAccounts
    func useClaudeSignIn(id: String) async throws -> ClaudeAccounts

    // Making a model with Meshy (docs/HUB-API-CONTRACT.md, "Meshy"). MESHY RUNS ONLY ON A KEY THE HUB ALREADY HOLDS: the owner's,
    // set on the hub itself, or a future Owlka-held account. A customer is never asked for an API key - (hard rule). So the phone
    // has NO way to send, replace or remove a key: there is no PUT or DELETE here, and `testThePhoneNeverAsksForAnAIKey` fails if
    // one comes back. A hub without the routes answers 404. A refusal throws `MeshyFailure` with the hub's words and Meshy's own.
    /// `GET /v1/meshy/key`: whether the hub holds a key. Read-only; the key itself never comes back. The fallback for
    /// readiness on a hub whose jobs reply does not carry `available` yet.
    func meshyKeyStored() async throws -> Bool
    /// `GET /v1/meshy/jobs`, the `available` field only: whether this hub can make a model with Meshy right now. `nil`
    /// when the hub does not report it (a hub from before the field existed).
    func meshyJobsAvailable() async throws -> Bool?
    /// `POST /v1/meshy/generate`: starts a job (202) and returns it. Asking again for a prompt already being made returns
    /// that job rather than paying twice.
    func startMeshy(prompt: String, printerId: String?) async throws -> MeshyJob
    /// `GET /v1/meshy/jobs/{id}`.
    func meshyJob(id: String) async throws -> MeshyJob
    /// `GET /v1/meshy/jobs`, newest first.
    func meshyJobs() async throws -> [MeshyJob]

    // Browsing the Mac's own folders (docs/HUB-API-CONTRACT.md, "Files"). A hub without them answers 404, which the
    // browser says in words. Refusals throw `FilesFailure` with the hub's own words.
    /// `GET /v1/files/places`.
    func filePlaces() async throws -> [FilePlace]
    /// `GET /v1/files/list?path=`.
    func listFolder(path: String) async throws -> FileListing
    /// `GET /v1/files/content?path=` saved to a temporary file, for the preview. Direct connection only.
    func downloadMacFile(path: String, name: String) async throws -> URL

    // The customer's PrinterPilot folder (docs/HUB-API-CONTRACT.md, "The PrinterPilot folder"). All JSON, so all of it
    // works over the relay. A hub without the folder answers 404 (`HubError.notFound`); a refusal throws
    // `FilesFailure` with the hub's own words. The hub does the moving and copying; the phone only asks.
    /// `POST /v1/folder/open`: what opening this file means. NEVER moves or copies anything.
    func openInFolder(path: String) async throws -> FolderOpenAnswer
    /// `POST /v1/folder/choose`: carries out the customer's answer for one file.
    func chooseForFile(path: String, choice: FolderChoice) async throws -> FolderChosen
    /// `POST /v1/folder/forget`: forget the answer for a file so it asks again. Moves and deletes nothing.
    func forgetFolderChoice(path: String) async throws
    /// `GET /v1/folder/recents`: the last 20 files worked on that still exist, newest first.
    func recentFiles() async throws -> [RecentFile]
    /// `GET /v1/folder/files`: EVERY file in the customer's PrinterPilot folder, with last printed and last
    /// opened. This is a listing of the folder, so unlike `recentFiles` it cannot under-report what is in it.
    func folderFiles() async throws -> PilotFolder
    /// `POST /v1/folder/save`: make `target` (a file in the PrinterPilot folder) hold the bytes of `source`.
    /// REPLACES the customer's file, by one atomic rename; an interrupted save leaves the original intact.
    func saveFile(source: String, target: String) async throws -> FileSaved
    /// `POST /v1/folder/save-as`: save `source` into the folder under `name`, leaving everything there alone.
    /// A taken name gets the next free one and `renamed` is true: nothing is ever replaced.
    func saveFileAs(source: String, name: String) async throws -> FileSaved
    /// `POST /v1/folder/rename`: rename one file in the folder, ON DISK. A file in a folder has no separate
    /// display name, which is why this is not `renameModel`. A name already taken is refused and nothing moves;
    /// the file's ending is kept whether it is typed or not.
    func renameFolderFile(path: String, to name: String) async throws -> FileRenamed
    /// `POST /v1/folder/delete`: MOVE one file in the folder to the Mac's Trash. Never an unlink: a mis-swipe is
    /// the ordinary accident, so the undo is the one every Mac customer already knows. The answer says where the
    /// file is now, and `deleteModel` is still the call for a Library entry, which this is not.
    func deleteFolderFile(path: String) async throws -> FileTrashed

    // The slicer on the Mac (docs/HUB-API-CONTRACT.md, "Slicer"). Every call is JSON, so all of them work over the relay.
    // A hub without the slicer answers 404 (`HubError.notFound`); a refusal throws `SlicerFailure` with the hub's words.
    /// `GET /v1/slicer/schema`: Orca's own definition of every setting. The largest answer the app asks for.
    func slicerSchema() async throws -> SlicerSchema
    /// `GET /v1/slicer/presets?printer=`: the machine, process and filament presets Orca ships for this printer.
    func slicerPresets(printerId: String) async throws -> SlicerPresets
    /// `GET /v1/slicer/preset`: the values those presets hold, and which settings a slice can therefore change.
    func slicerPresetValues(printerId: String, machine: String, process: String, filament: String) async throws -> SlicerPresetValues
    /// `POST /v1/slicer/slice`: returns the job at once (202); poll `sliceJob`.
    func startSlice(_ request: SliceRequest) async throws -> SlicerJob
    /// `POST /v1/ask/slice`: the assistant changes settings (any the All settings screen has) or switches preset, then the
    /// hub slices. A change that needs the customer's yes comes back HELD, not applied. Slow: a model call plus a slice, so
    /// `AskTimeouts.askSlice`, which sits above the hub's own 645 s budget, through the same funnel as every other ask.
    func askSlice(_ request: SliceRequest) async throws -> AskSliceAnswer
    /// `GET /v1/slicer/jobs/{id}`.
    func sliceJob(id: String) async throws -> SlicerJob
    /// `POST /v1/slicer/jobs/{id}/cancel`: stop a running slice (the OrcaSlicer process is killed; the job is `cancelled` with
    /// no result). 409 when it had already finished. A hub older than the route 404s with no words.
    func cancelSlice(jobId: String) async throws
    /// `GET /v1/slicer/jobs/{id}/plan`: what the customer's changes did. Throws when the job changed nothing.
    func slicePlan(jobId: String) async throws -> SlicePlan
    /// `GET /v1/slicer/my-presets?printer=`: his own saved presets for that printer, most recently changed first.
    func myPresets(printerId: String) async throws -> [MyPreset]
    /// `POST /v1/slicer/my-presets` (201). A taken name is a 409 and an unknown setting a 422, both in the hub's words.
    func createMyPreset(_ draft: MyPresetDraft) async throws -> MyPreset
    /// `PUT /v1/slicer/my-presets/{id}`: rename, or replace the changes it holds.
    func updateMyPreset(id: String, _ draft: MyPresetDraft) async throws -> MyPreset
    /// `DELETE /v1/slicer/my-presets/{id}`: removes his preset from the hub. Orca's own presets are never touched.
    func deleteMyPreset(id: String) async throws
    /// `POST /v1/slicer/objects`: the objects in a model, with the settings and height ranges each already carries. Read-only.
    func sliceObjects(modelPath: String, plate: Int?, presets: SliceObjectsPresets?) async throws -> SliceObjects
    /// `GET /v1/slicer/calibrations?printer=[&filament=]`: Orca's calibration prints for this printer, and those not offered.
    func calibrations(printerId: String, filament: String?) async throws -> CalibrationList
    /// `POST /v1/slicer/calibrations/{test}` (202): slices the test. Poll `sliceJob`. It prints nothing.
    func startCalibration(test: String, body: Data) async throws -> SlicerJob

    // THE ORCASLICER VERSION CHECK, THE 2.5 PREVIEW AND COLOUR MIXING (docs/HUB-API-CONTRACT.md). REQUIREMENTS with "hub too old"
    // defaults below, for the reason given at `gcodeInfo`. A hub older than these answers 404 and the screens offer nothing: no
    // warning, no preview list, no Compare, no Mix a colour. Models in `HubModelsOrcaMix.swift`.
    /// `GET /v1/slicer/version`: is the Mac's OrcaSlicer the one the settings list is for, and is the 2.5 preview on.
    func slicerVersion() async throws -> SlicerVersionInfo
    /// `GET /v1/slicer/version?printer=<id>`: the same, with `can_mix` (and `mix_engine`) for THAT printer (hub: the H3C mixes
    /// with Bambu Studio). `404` for a printer the hub does not know; a hub older than the parameter ignores it.
    func slicerVersion(printerId: String?) async throws -> SlicerVersionInfo
    /// `GET /v1/slicer/schema?orca=preview`: the 2.5 preview's own settings list, with what is new, removed or changed. Read-only.
    func slicerPreviewSchema() async throws -> PreviewSchema
    /// `POST /v1/slicer/compare` (202): the same slice on today's OrcaSlicer and on the preview. Nothing goes to a printer.
    func startCompare(_ request: SliceRequest) async throws -> CompareStatus
    /// `GET /v1/slicer/compare/{id}`.
    func compareStatus(id: String) async throws -> CompareStatus
    /// `POST /v1/slicer/mix/suggest`: mixes of the loaded filaments nearest a colour, and/or one mix's predicted colour. Arithmetic only.
    func mixSuggest(_ query: MixSuggestQuery) async throws -> MixSuggestAnswer
    /// `POST /v1/slicer/mix/estimate`: the extra tool changes and time a mix adds, before anything is sliced.
    func mixEstimate(_ query: MixEstimateQuery) async throws -> MixEstimate
    /// `GET /v1/printers/{id}/filament/spoolman`: the customer's Spoolman spools for this printer. Read-only.
    func spoolmanSpools(printerId: String) async throws -> SpoolmanList
    /// `POST /v1/slicer/my-presets/from-spool`: a filament preset in My presets made from one spool. Writes only the hub's own file.
    func presetFromSpool(printerId: String, spoolId: Int) async throws -> SpoolPresetResult
    /// `GET /v1/slicer/filament-profiles/search?q=&printer=&limit=`: any vendor's filament profile Orca ships. Read-only, offline.
    func filamentProfileSearch(query: String, printerId: String?, limit: Int) async throws -> FilamentProfileSearch
    /// `POST /v1/slicer/my-presets/from-profile`: a found profile imported as a My preset for this printer.
    func presetFromProfile(printerId: String, profile: String, vendor: String?) async throws -> ProfilePresetResult
    /// `GET /v1/cad/designs/{id}/revisions/{rev}/colours?printer=`: a logo's colour -> head list.
    func logoColours(design: String, revision: String, printerId: String?) async throws -> LogoColours

    // REQUIREMENTS, NOT ONLY DEFAULTS. Each of these has a "hub too old" default in the extension below; a method that
    // exists ONLY in a protocol extension is dispatched statically, so a call through `HubAPI` ran the default and threw
    // `notFound` even though HTTPHubClient and RelayHubClient implement it. Found on the live hub: tapping the SV08's
    // render said "The hub has not kept a copy" for a file the hub held, and Find the original said "The hub does not
    // know about that", while the hub never saw a request. Pinned by `HubAPIDispatchTests`.
    func gcodeInfo(path: String) async throws -> GcodeInfo
    func gcodeCheck(path: String, printerId: String) async throws -> Preflight
    func printFiles(printerId: String, file: String, startedAt: Date?) async throws -> PrintFiles
    /// `GET /v1/prints/{id}/timelapse`: where a past print's timelapse stands. The first ask makes the hub start finding or making
    /// it (read-only towards the printer); the answer is immediate, so callers ask again while it says `building`.
    func printTimelapse(printId: String, retry: Bool) async throws -> PrintTimelapse
    /// `GET /v1/prints/{id}/facts`: grams per colour, layer height, temperatures, read by the hub from the G-code it kept.
    func printFacts(printId: String) async throws -> PrintFacts
    /// `GET /v1/prints/{id}/timelapse/video` saved to a temporary `.mp4`. Direct connection only (a relay cannot carry video).
    func downloadPrintTimelapse(printId: String) async throws -> URL
    /// `GET /v1/print-elsewhere`: where this finished print's model could be prepared again (read-only; starts nothing).
    func printElsewhere(printerId: String, file: String, startedAt: Date?) async throws -> PrintElsewhere
    /// `GET /v1/print-files/plate`: where every copy of a multi-copy print sits on the plate (docs/HUB-API-CONTRACT.md).
    func plateLayout(printerId: String, file: String, startedAt: Date?) async throws -> PlateLayout
    func findOriginal(printerId: String, file: String, online: Bool) async throws -> FindOriginalResult
    func linkPrintFile(printerId: String, file: String, path: String?, libraryId: String?, scale: Double?) async throws -> PrintFiles
    func gcodeSettings(path: String) async throws -> PrintSettingsRecord

    // MAKERWORLD AND PRINTABLES, NATIVE (docs/HUB-API-CONTRACT.md, "Model sites, native"). REQUIREMENTS, each with a
    // "hub too old" default below, for the reason given above: a method only in the extension is dispatched statically and
    // would never reach either real client. Every one throws `SiteClientFetch` for the hub's `409 fetch_via_client` and
    // `SiteBackedOff` for a site the hub is backing off from (`SitesWire`). Pinned by `SiteAPIDispatchTests`.
    /// `GET /v1/sites`: the two sites, HIS printers with each site's id for them, and his loaded filament.
    func sitesOverview() async throws -> SitesOverview
    /// `GET /v1/sites/{site}/browse`: the chips, sorts and the filter schema (only filters the site can really apply).
    func siteHome(site: String) async throws -> SiteHome
    /// `GET /v1/sites/{site}/models`: one page of cards.
    func siteModels(site: String, query: SiteQuery) async throws -> SiteCardPage
    /// `GET /v1/sites/{site}/models/{id}`: one model page.
    func siteModel(site: String, id: String) async throws -> SiteModelPage
    /// `GET /v1/sites/{site}/models/{id}/fits`: does it fit each of his printers. Slow on Printables (the hub measures the file).
    func siteFits(site: String, id: String) async throws -> SiteFits
    func siteComments(site: String, id: String, cursor: String?) async throws -> SiteCommentPage
    func siteDesigner(site: String, id: String, cursor: String?) async throws -> SiteDesignerPage
    /// `GET /v1/sites/{site}/mine/{kind}`: usually a `SiteClientFetch`, because the session is the phone's.
    func siteMine(site: String, kind: SiteMineKind, cursor: String?, collection: String?) async throws -> SiteCardPage
    /// `POST /v1/sites/{site}/normalise`: the site's raw answer to a `SiteClientFetch`, made into the hub's shapes. Answers the
    /// hub's JSON for `kind`, which the caller decodes. `context` is a JSON object: the 409's own `context` (the hub's paging
    /// `offset`, its `notes`) merged with the caller's (`SitesWire.mergedContext`). Dropping the 409's half restarted every
    /// MakerWorld page at offset 0.
    func siteNormalise(site: String, kind: SiteNormaliseKind, payload: Data, context: Data) async throws -> Data
    /// `GET /v1/sites/recent`: recently viewed models, which open offline.
    func siteRecent() async throws -> [SiteCard]
    /// `POST /v1/sites/{site}/models/{id}/add`: into the Library through the same door the share sheet uses. NEVER slices.
    func siteAdd(site: String, id: String, request: SiteAddRequest) async throws -> LibraryItem
    /// `POST /v1/sites/{site}/models/{id}/measure` (same body as `siteAdd`): the hub path of one readable file of a model that is NOT
    /// in the Library, for `copiesFit`. Adds nothing. MakerWorld with nothing cached throws `SiteClientFetch` (the file needs the
    /// phone's session); `422` (nothing measurable) arrives as `HubError.server`.
    func siteMeasure(site: String, id: String, request: SiteAddRequest) async throws -> SiteMeasured

    // THE OPEN MODEL PAGE (redesign, `HubModelsModelPage.swift`). Requirements with a "hub too old" default below.
    /// `GET /v1/model-page?key=`: the page as it was left, or nil when nothing is kept (the hub's 404).
    func modelPage(key: String) async throws -> ModelPageDoc?
    /// `PUT /v1/model-page`: keep the page's state. The hub stores it and decides nothing from it.
    func saveModelPage(key: String, state: ModelPageState) async throws
    /// `DELETE /v1/model-page?key=`: forget it (the model is printed, or he started again).
    func forgetModelPage(key: String) async throws
}

/// Defaults here must be a real answer rather than a silent "no": a hub or transport with no grouped-prints route shows
/// each recording on its own. A default that answered "not available" is how the relay silently lost the AI, CAD and file features while the app told the
/// customer to update a hub that was already current. A transport that cannot carry a call must say so in words with
/// `HubError.needsDirectConnection`; a transport that forgets a method does not compile.
extension HubAPI {
    /// A hub client that does not know parts asks for the layer whole, as it always did.
    func toolpathLayerPart(job: String?, path: String?, from: Int, part: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        try await toolpathLayers(job: job, path: path, from: from, count: count, travel: travel)
    }
    func ledgerAttempts(printerId: String, limit: Int, before: String?) async throws -> [LedgerAttempt] {
        try await ledgerAttempts(printerId: printerId)
    }
    func ledgerMeshIndex(printerId: String) async throws -> [LedgerMeshEntry] {
        try await ledgerAttempts(printerId: printerId).map {
            LedgerMeshEntry(attemptId: $0.attemptId, startedAt: $0.startedAt, bedMeshStatus: $0.bedMeshStatus, printerFile: $0.printerFile)
        }
    }
    func printAsks(limit: Int) async throws -> PrintAsksPage { throw HubError.notFound }
    func chatMemory() async throws -> ChatMemoryList { throw HubError.notFound }
    func modelInspect(modelId: String) async throws -> ModelInspection { throw HubError.notFound }
    func modelEdit(_ request: ModelEditRequest) async throws -> ModelEditResult { throw HubError.notFound }
    func createCadDesign(fromModel modelId: String) async throws -> CadRevision { throw HubError.notFound }
    func cadPreviewPart(part: [String: Any], design: String?) async throws -> ShapePreview { throw HubError.notFound }
    func cadSketchSolve(sketch: [String: Any]) async throws -> CadSketchSolution { throw HubError.notFound }
    func meshCombine(_ request: MeshCombineRequest) async throws -> MeshCombineResult { throw HubError.notFound }
    func modelMeasure(_ request: ModelMeasureRequest) async throws -> ModelMeasurement { throw HubError.notFound }
    func modelFromStep(modelId: String, name: String?) async throws -> MeshCombineResult { throw HubError.notFound }
    func fuseInspect(path: String) async throws -> FuseInspection { throw HubError.notFound }
    func fuseApply(path: String, slice: SliceRequest?) async throws -> FuseResult { throw HubError.notFound }
    func chatForgetMemory(id: Int) async throws { throw HubError.notFound }
    func chatForgetAllMemory() async throws -> Int { throw HubError.notFound }
    func answerPrintAsk(key: String, rating: String, note: String?) async throws -> PrintAskAnswer { throw HubError.notFound }
    func dismissOlderAsks(olderThanDays: Int) async throws -> DismissOlderResult { throw HubError.notFound }
    func addPrintAskPhoto(key: String, jpeg: Data) async throws { throw HubError.notFound }
    func diagnosePrint(key: String, question: String?) async throws -> PrintDiagnosis { throw HubError.notFound }

    /// Another default of the acceptable kind: it never says "not available". A conformer
    /// with no thinned index (a test double) answers with the whole one, which is the same answer, only larger. Both
    /// real transports implement the thinned form.
    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] { try await recordingIndex(jobId: jobId) }

    /// The same kind of default: the whole index, cut to the tail. Same answer, only larger.
    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] {
        try await recordingIndex(jobId: jobId).filter { $0.at >= since }
    }

    func prints(printerId: String) async throws -> [PrintRun] {
        try await recordings(printerId: printerId).map { PrintRun(single: $0) }
    }

    /// A hub that does not offer these routes answers exactly as an OLD hub does: `notFound`, which every caller
    /// already turns into "update the PrinterPilot hub on your Mac". Defaulted so a conformance that has nothing
    /// to do with the Library -- a camera stub, a queue stub -- does not have to answer for it, and so the two
    /// cases, "this hub is old" and "this stub does not care", read the same to the screen.
    func deleteModel(id: String) async throws { throw HubError.notFound }
    func renameModel(id: String, to name: String) async throws -> LibraryItem { throw HubError.notFound }
    /// Defaulted for the same reason as the Library routes: a hub too old to know this route answers
    /// `notFound`, and a stub that has nothing to do with notifications should not have to answer
    /// for it. The caller treats either as "the lock screen will update only while the app is open",
    /// which is exactly what it did before this route existed.
    func registerLiveActivity(printerId: String, token: String) async throws { throw HubError.notFound }
    /// A stub that only knows the two-argument route still gets the token; the card id is an extra, not a requirement.
    func registerLiveActivity(printerId: String, token: String, activityId: String) async throws {
        try await registerLiveActivity(printerId: printerId, token: token)
    }
    func registerLiveActivityStartToken(_ token: String, device: String) async throws { throw HubError.notFound }
    func liveActivityChannel() async throws -> String? { throw HubError.notFound }
    func reportLiveActivityChannelCard(channelId: String, startedAt: Date?) async throws -> Bool { throw HubError.notFound }

    // Named queues and lists. A hub that does not have the routes answers exactly as an OLD hub does: `notFound`, which the
    // screens turn into "update the PrinterPilot hub on your Mac" and never into an empty list.
    func editQueueEntry(id: String, _ edit: QueueEntryEdit) async throws -> QueueSnapshot { throw HubError.notFound }
    func reorderQueue(_ order: [String], queueId: String) async throws -> QueueSnapshot { throw HubError.notFound }
    func createQueue(name: String, printers: QueueLinks) async throws -> QueueSnapshot { throw HubError.notFound }
    func editQueue(id: String, name: String?, printers: QueueLinks?) async throws -> QueueSnapshot { throw HubError.notFound }
    func deleteQueue(id: String, moveTo: String?) async throws -> QueueSnapshot { throw HubError.notFound }
    func orderQueues(_ order: [String]) async throws -> QueueSnapshot { throw HubError.notFound }
    func lists() async throws -> ListsSnapshot { throw HubError.notFound }
    func createList(name: String) async throws -> ListsSnapshot { throw HubError.notFound }
    func renameList(id: String, name: String) async throws -> ListsSnapshot { throw HubError.notFound }
    func deleteList(id: String) async throws -> ListsSnapshot { throw HubError.notFound }
    func orderLists(_ order: [String]) async throws -> ListsSnapshot { throw HubError.notFound }
    func addToList(id: String, _ request: ListAddRequest) async throws -> ListsSnapshot { throw HubError.notFound }
    func removeFromList(id: String, item: String) async throws -> ListsSnapshot { throw HubError.notFound }
    func moveListItem(id: String, item: String, to list: String) async throws -> ListsSnapshot { throw HubError.notFound }
    func orderListItems(id: String, _ order: [String]) async throws -> ListsSnapshot { throw HubError.notFound }

    /// Start a queued job the ordinary way: with the pre-flight check in force.
    ///
    /// The override is a separate, explicit call, and it is spelt out at every call site rather than defaulted
    /// in the protocol -- Swift forbids a default there anyway, and the ban turns out to be the right shape:
    /// nothing reaches `sendAnyway: true` without someone having typed it.
    func startQueued(id: String, printerId: String?) async throws -> QueueTransfer {
        try await startQueued(id: id, printerId: printerId, sendAnyway: false)
    }

    /// `GET /v1/files/gcode`: open a G-code file. Defaulted because a hub older than this answers 404, and the
    /// caller then asks the customer the old question instead.
    func gcodeInfo(path: String) async throws -> GcodeInfo { throw HubError.notFound }
    /// `GET /v1/files/gcode/check`: the whole pre-flight for this file against ONE printer, before anything is queued.
    /// Read-only. Slow on a big file, so callers give it a way to be skipped.
    func gcodeCheck(path: String, printerId: String) async throws -> Preflight { throw HubError.notFound }
    /// `GET /v1/print-files`: what the hub keeps of ONE print (its G-code and the model it is linked to), and it starts
    /// the copy off the printer if the hub has not begun. Defaulted because a hub older than this answers 404; the screen
    /// then keeps the `files` the print row carried, or none, and matches by name as it always did.
    func printFiles(printerId: String, file: String, startedAt: Date?) async throws -> PrintFiles { throw HubError.notFound }
    func printTimelapse(printId: String, retry: Bool) async throws -> PrintTimelapse { throw HubError.notFound }
    func printFacts(printId: String) async throws -> PrintFacts { throw HubError.notFound }
    func downloadPrintTimelapse(printId: String) async throws -> URL {
        throw HubError.needsDirectConnection("Playing a timelapse needs a connection to your Mac. Try again in a moment.")
    }
    func printElsewhere(printerId: String, file: String, startedAt: Date?) async throws -> PrintElsewhere { throw HubError.notFound }
    /// A hub older than the plate route answers 404; the viewer then draws the model on its own, as it always did.
    func plateLayout(printerId: String, file: String, startedAt: Date?) async throws -> PlateLayout { throw HubError.notFound }
    /// `POST /v1/print-files/find-original`: where the model behind a print might be (the Mac first, then MakerWorld and
    /// Printables when `online`). Can take about a minute the first time. Defaulted: an older hub answers 404.
    func findOriginal(printerId: String, file: String, online: Bool) async throws -> FindOriginalResult { throw HubError.notFound }
    /// `POST /v1/print-files/link`: the customer chose this model as the print's original. Answers the print's updated `files`.
    /// `scale` is the fraction the print is of the model (0.6), when the hub measured one.
    func linkPrintFile(printerId: String, file: String, path: String?, libraryId: String?, scale: Double?) async throws -> PrintFiles { throw HubError.notFound }
    /// `GET /v1/files/gcode/settings`: the slicer settings a kept G-code was sliced with. Read-only.
    func gcodeSettings(path: String) async throws -> PrintSettingsRecord { throw HubError.notFound }

    // The version check, the 2.5 preview, mixing, a preset from a spool and a logo's colours: an older hub answers 404 and the
    // screens offer none of them.
    func slicerVersion() async throws -> SlicerVersionInfo { throw HubError.notFound }
    /// Without a per-printer answer, the hub-wide one: a client that cannot ask for a printer asks as before.
    func slicerVersion(printerId: String?) async throws -> SlicerVersionInfo { try await slicerVersion() }
    func slicerPreviewSchema() async throws -> PreviewSchema { throw HubError.notFound }
    func startCompare(_ request: SliceRequest) async throws -> CompareStatus { throw HubError.notFound }
    func compareStatus(id: String) async throws -> CompareStatus { throw HubError.notFound }
    func mixSuggest(_ query: MixSuggestQuery) async throws -> MixSuggestAnswer { throw HubError.notFound }
    func mixEstimate(_ query: MixEstimateQuery) async throws -> MixEstimate { throw HubError.notFound }
    func spoolmanSpools(printerId: String) async throws -> SpoolmanList { throw HubError.notFound }
    func presetFromSpool(printerId: String, spoolId: Int) async throws -> SpoolPresetResult { throw HubError.notFound }
    func logoColours(design: String, revision: String, printerId: String?) async throws -> LogoColours { throw HubError.notFound }
    func filamentProfileSearch(query: String, printerId: String?, limit: Int) async throws -> FilamentProfileSearch { throw HubError.notFound }
    func presetFromProfile(printerId: String, profile: String, vendor: String?) async throws -> ProfilePresetResult { throw HubError.notFound }

    // The native model sites: a hub older than them answers 404, and the screen opens the site's web page instead.
    func sitesOverview() async throws -> SitesOverview { throw HubError.notFound }
    func siteHome(site: String) async throws -> SiteHome { throw HubError.notFound }
    func siteModels(site: String, query: SiteQuery) async throws -> SiteCardPage { throw HubError.notFound }
    func siteModel(site: String, id: String) async throws -> SiteModelPage { throw HubError.notFound }
    func siteFits(site: String, id: String) async throws -> SiteFits { throw HubError.notFound }
    func siteComments(site: String, id: String, cursor: String?) async throws -> SiteCommentPage { throw HubError.notFound }
    func siteDesigner(site: String, id: String, cursor: String?) async throws -> SiteDesignerPage { throw HubError.notFound }
    func siteMine(site: String, kind: SiteMineKind, cursor: String?, collection: String?) async throws -> SiteCardPage { throw HubError.notFound }
    func siteNormalise(site: String, kind: SiteNormaliseKind, payload: Data, context: Data) async throws -> Data { throw HubError.notFound }
    func siteRecent() async throws -> [SiteCard] { throw HubError.notFound }
    func siteAdd(site: String, id: String, request: SiteAddRequest) async throws -> LibraryItem { throw HubError.notFound }
    func siteMeasure(site: String, id: String, request: SiteAddRequest) async throws -> SiteMeasured { throw HubError.notFound }

    // A hub older than the model page keeps nothing: the page still works, from step 1 each time it opens.
    func modelPage(key: String) async throws -> ModelPageDoc? { throw HubError.notFound }
    func cancelSlice(jobId: String) async throws { throw HubError.notFound }
    func saveModelPage(key: String, state: ModelPageState) async throws { throw HubError.notFound }
    func forgetModelPage(key: String) async throws { throw HubError.notFound }
}

/// The bodies of the two print-files POSTs, one place so the direct and the relay client cannot ask differently.
enum PrintFilesBody {
    static func findOriginal(printerId: String, file: String, online: Bool) throws -> Data {
        try JSONSerialization.data(withJSONObject: ["printer": printerId, "file": file, "online": online])
    }
    static func link(printerId: String, file: String, path: String?, libraryId: String?, scale: Double?) throws -> Data {
        var b: [String: Any] = ["printer": printerId, "file": file]
        if let path, !path.isEmpty { b["path"] = path } else if let libraryId, !libraryId.isEmpty { b["library_id"] = libraryId }
        if let scale { b["scale"] = scale }
        return try JSONSerialization.data(withJSONObject: b)
    }
}

/// The query of `GET /v1/print-files`, one place so the direct and the relay client cannot ask differently.
enum PrintFilesQuery {
    static func items(printerId: String, file: String, startedAt: Date?) -> [String: String] {
        var q = ["printer": printerId, "file": file]
        if let startedAt {
            let f = ISO8601DateFormatter()
            f.formatOptions = [.withInternetDateTime]
            q["started_at"] = f.string(from: startedAt)
        }
        return q
    }
}

/// The hub's grouped prints, or, when the hub has no such route (`notFound`), each recording on its own.
/// Any other error is the real answer and passes through.
func printsOrRecordings(fetch: () async throws -> [PrintRun],
                        recordings: () async throws -> [Recording]) async throws -> [PrintRun] {
    do { return try await fetch() } catch HubError.notFound {
        return try await recordings().map { PrintRun(single: $0) }
    }
}

// MARK: - HTTP implementation

final class HTTPHubClient: HubAPI, @unchecked Sendable {
    let baseURL: URL
    /// The Mac's encrypted door, asked AS EACH REQUEST IS BUILT. A client made before the phone met the door outlives that
    /// moment (a screen or a printer's stream still holds it, and `AppModel` replaces its own a step later); without this its
    /// next request took the token over the Wi-Fi in the clear.
    private let tls: HubTLS?
    private var base: URL { tls?.secured(baseURL) ?? baseURL }
    private let token: String
    private let session: URLSession
    /// Configuration for the long-lived live camera connection (tests swap in a stub).
    private let liveConfiguration: URLSessionConfiguration
    var isMock: Bool { false }

    /// The session that carries each printer's long-lived `/stream`, NEVER the one that carries requests and commands.
    ///
    /// WHY (UX sweep). Every printer holds one stream open for as long as the app is showing. They used to share
    /// `URLSession.shared` with everything else, which keeps only a few HTTP/1.1 connections per host (Apple: 4 on iOS).
    /// On the made-up workshop's seven printers the streams took them all: from that moment no request reached the hub,
    /// not the overview poll, not the 30 s refresh, and not Pause, which sat queued until the app said it could not
    /// tell. Measured in the hub's log: 66 s with nothing but streams. Pinned end to end by
    /// `SweepPrintersUITests.testPauseThenResume` (seven printers) and by `HubAPIDispatchTests`.
    let streamSession: URLSession

    /// Streams only: room for every printer a maker could have, on its own pool.
    static let printerStreams: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpMaximumConnectionsPerHost = 64
        c.timeoutIntervalForRequest = 3600
        return URLSession(configuration: c, delegate: HubTLS.shared, delegateQueue: nil)
    }()

    init(baseURL: URL, token: String, session: URLSession = .hub, tls: HubTLS? = nil,
         liveConfiguration: URLSessionConfiguration = .ephemeral, streamSession: URLSession? = nil) {
        self.baseURL = baseURL
        self.tls = tls
        self.token = token
        self.session = session
        self.liveConfiguration = liveConfiguration
        // A caller that injects its own session (a test's stub) keeps everything on it; the app's shared one never carries
        // streams.
        self.streamSession = streamSession ?? (session === URLSession.hub ? Self.printerStreams : session)
    }

    // MARK: URL helpers

    /// A hub-supplied picture or camera address, resolved ON THE PAIRED HUB and nowhere else.
    ///
    /// THE PROPERTY THIS GUARANTEES: whatever string goes in, what comes out carries `base`'s
    /// scheme, host and port: the paired hub's, by its encrypted door once that is known. It is never nil-safe to relax that, because BOTH callers
    /// (`imageData`, `liveFrames`) attach `Authorization: Bearer <hub token>` to whatever this
    /// returns, so the origin of the result is the set of hosts the hub credential can reach.
    ///
    /// WHAT IT USED TO DO AND WHY THAT WAS WRONG. It returned `URL(string:)` unchanged for anything
    /// starting `http://` or `https://`, so an absolute address ANYWHERE in the hub's JSON sent the
    /// bearer token to that host. This needs no attacker: a camera configured with an absolute URL,
    /// a reverse proxy, or a printer that answers with its own address is enough. The relative
    /// branch had the same hole by a quieter route — RFC 3986 resolves a network-path reference
    /// (`//example.com/x`) against the base's SCHEME ONLY, so `//example.com/x` became
    /// `http://example.com/x` without ever matching the `http://` prefix test above.
    ///
    /// WHY RE-BASING AND NOT REFUSING. The hub emits only relative paths for these
    /// (`drivers/base.py:398-399`: `/v1/cameras/<id>/live`, `/v1/cameras/<id>/snapshot`) and
    /// proxies every camera itself, so no legitimate absolute address exists to preserve. An
    /// absolute address naming the paired hub still resolves to exactly what it used to, byte for
    /// byte; only one that names somewhere ELSE changes, and it is reduced to its path and query on
    /// the paired hub. That is what `RelayHubClient.pathAndQuery` already does ("over the relay
    /// there is exactly one hub and it is the one paired"), so the two transports now treat the
    /// same hub JSON the same way instead of one of them trusting it.
    ///
    /// Threat model, stated so this is not reviewed against one it never claimed: this stops the
    /// token LEAVING the paired hub. It is not a defence against a hub that is itself hostile —
    /// that hub already has the token.
    func resolve(_ urlString: String) -> URL? {
        let base = base
        guard let candidate = Self.absolute(urlString, base: base) else { return nil }
        if Self.sameOrigin(candidate, base) { return candidate }
        return Self.rebased(candidate, onto: base)
    }

    /// The old resolution rules, unchanged — used only to work out what the string MEANT. Its
    /// answer is then checked, never trusted.
    private static func absolute(_ s: String, base: URL) -> URL? {
        if s.hasPrefix("http://") || s.hasPrefix("https://") { return URL(string: s) }
        return URL(string: s, relativeTo: base)?.absoluteURL
    }

    /// Scheme, host and port must all match. Host case-insensitively, because `HUB.local` and
    /// `hub.local` are one machine; port after the scheme's default is filled in, so `http://h`
    /// and `http://h:80` are one origin and an absolute address that spells the port out does not
    /// get needlessly rewritten.
    static func sameOrigin(_ a: URL, _ b: URL) -> Bool {
        func scheme(_ u: URL) -> String? { u.scheme?.lowercased() }
        func port(_ u: URL) -> Int? {
            if let p = u.port { return p }
            switch scheme(u) {
            case "http": return 80
            case "https": return 443
            default: return nil
            }
        }
        guard let ha = a.host?.lowercased(), !ha.isEmpty, let hb = b.host?.lowercased(), !hb.isEmpty else { return false }
        return scheme(a) == scheme(b) && ha == hb && port(a) == port(b)
    }

    /// Keeps the path and query, takes the scheme, host and port from the hub. The fragment is
    /// dropped: it never reaches a server, so carrying it forward would only preserve attacker-
    /// chosen bytes for nothing.
    static func rebased(_ u: URL, onto base: URL) -> URL? {
        guard var out = URLComponents(url: base, resolvingAgainstBaseURL: false) else { return nil }
        let from = URLComponents(url: u, resolvingAgainstBaseURL: false)
        let path = from?.percentEncodedPath ?? ""
        out.percentEncodedPath = path.hasPrefix("/") ? path : "/" + path
        out.percentEncodedQuery = from?.percentEncodedQuery
        out.fragment = nil
        return out.url
    }

    private func url(_ path: String, query: [URLQueryItem] = []) -> URL {
        var comps = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        let basePath = comps.path.hasSuffix("/") ? String(comps.path.dropLast()) : comps.path
        comps.path = basePath + path
        // NOT `comps.queryItems = query`: that leaves "+" alone (it is legal in a query), and the hub reads a "+" in a query
        // as a space. So "C++ Models" arrived as "C   Models" and a folder or preset with a plus in its name named
        // nothing. Found on the slicer (a filament called "eSUN PLA+") and true of every call that carries a name or a
        // path: file browsing, recordings, file metadata. Escaped here, once, for all of them.
        comps.percentEncodedQuery = query.isEmpty ? nil : Self.encodeQuery(query)
        return comps.url!
    }

    /// `name=value&...` with `+ & = # ;` (and `%`) escaped inside names and values, everything else as `URLComponents` would.
    static func encodeQuery(_ items: [URLQueryItem]) -> String {
        var allowed = CharacterSet.urlQueryAllowed
        allowed.remove(charactersIn: "+&=#;")
        func enc(_ s: String) -> String { s.addingPercentEncoding(withAllowedCharacters: allowed) ?? s }
        return items.map { "\(enc($0.name))=\(enc($0.value ?? ""))" }.joined(separator: "&")
    }

    private func makeRequest(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil,
                             timeout: TimeInterval = AskTimeouts.floor) -> URLRequest {
        var r = URLRequest(url: url(path, query: query), timeoutInterval: AskTimeouts.clamped(timeout))
        r.httpMethod = method
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body { r.httpBody = body; r.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        return r
    }

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, resp) = try await session.data(for: request)
            guard let http = resp as? HTTPURLResponse else { throw HubError.transport("Not an HTTP response.") }
            return (data, http)
        } catch let e as HubError {
            throw e
        } catch {
            throw HubError.wrapTransport(error)
        }
    }

    /// Maps non-2xx statuses that are not command-specific into `HubError`.
    private func check(_ data: Data, _ http: HTTPURLResponse) throws { try Self.check(status: http.statusCode, data: data) }

    /// The status-to-error mapping, shared with `RelayHubClient` so an error reads the same whichever way it arrived.
    static func check(status: Int, data: Data) throws {
        switch status {
        case 200..<300: return
        case 401, 403: throw HubError.unauthorized
        case 404: throw HubError.notFound
        case 422:
            struct Body: Decodable { var reason: String?; var fix: String? }
            let b = try? HubCoding.makeDecoder().decode(Body.self, from: data)
            throw HubError.unprocessable(PairingFailure(reason: b?.reason ?? "The hub could not pair that printer.",
                                                        fix: b?.fix ?? ""))
        case 503: throw HubError.killSwitch
        case 413:
            // Too big for the relay. The hub's two sentences are the whole explanation (what, and where it does work);
            // `HubError.retryCanHelp` is false for this, so no screen offers a button that cannot succeed.
            struct Body: Decodable { var reason: String?; var fix: String? }
            let b = try? HubCoding.makeDecoder().decode(Body.self, from: data)
            let words = [b?.reason, b?.fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
            throw HubError.server(status: 413, message: words.isEmpty
                ? "That is too large to send to your phone from outside your home network. Open PrinterPilot on the same Wi-Fi as your Mac to see it." : words)
        default:
            throw HubError.server(status: status, message: Self.errorText(data))
        }
    }

    /// `check` for the objects route. The hub answers 404 for "this print has no objects to show" AND says why in the
    /// body ("This print's file has no object labels, so parts can't be skipped..."); plain `check` throws that away
    /// as `.notFound`. A 404 that carries words becomes `.server(404, words)` so the skip map can show them; a 404 with
    /// none (an older hub) stays `.notFound`, and the map falls back to its own line.
    static func checkObjects(status: Int, data: Data) throws {
        if status == 404 {
            struct Body: Decodable { var reason: String?; var fix: String? }
            let b = try? HubCoding.makeDecoder().decode(Body.self, from: data)
            let words = [b?.reason, b?.fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
            if !words.isEmpty { throw HubError.server(status: 404, message: words) }
        }
        try check(status: status, data: data)
    }

    /// `check` for the fullness route. The hub refuses a bad fraction (422) and a slot that is empty, already has a reel or cannot
    /// be read (409) with a plain `reason` and a `fix`; plain `check` would keep only the reason (409) or swap it for a
    /// pairing sentence (422). Both are shown whole, in the hub's own words.
    static func checkFullness(status: Int, data: Data) throws {
        if status == 409 || status == 422 {
            struct Body: Decodable { var reason: String?; var fix: String? }
            let b = try? HubCoding.makeDecoder().decode(Body.self, from: data)
            let words = [b?.reason, b?.fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
            if !words.isEmpty { throw HubError.server(status: status, message: words) }
        }
        try check(status: status, data: data)
    }

    static func errorText(_ data: Data) -> String {
        if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            for k in ["reason", "error", "message", "detail"] { if let s = obj[k] as? String { return s } }
        }
        return ""
    }

    private func get<T: Decodable>(_ type: T.Type, _ path: String, query: [URLQueryItem] = [],
                                   timeout: TimeInterval = AskTimeouts.floor) async throws -> T {
        let (data, http) = try await perform(makeRequest("GET", path, query: query, timeout: timeout))
        try check(data, http)
        return try HubCoding.decode(type, from: data)
    }

    /// The checked body of a GET, for a reply that must be read from its own bytes (`CadRevision.decode`).
    private func rawGet(_ path: String, timeout: TimeInterval = AskTimeouts.floor) async throws -> Data {
        let (data, http) = try await perform(makeRequest("GET", path, timeout: timeout))
        try check(data, http)
        return data
    }

    // MARK: Printers

    func printers() async throws -> [Printer] { try await get([Printer].self, "/v1/printers") }
    func setPrinterOrder(_ ids: [String]) async throws -> [String] {
        let body = try HubCoding.makeEncoder().encode(PrinterOrderBody(order: ids))
        let (data, http) = try await perform(makeRequest("PUT", "/v1/printers/order", body: body))
        try check(data, http)
        return try HubCoding.decode(PrinterOrderBody.self, from: data).order
    }
    func printer(id: String) async throws -> Printer { try await get(Printer.self, "/v1/printers/\(id)") }

    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> {
        var req = makeRequest("GET", "/v1/printers/\(printerId)/stream", timeout: 3600)
        req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        let session = self.streamSession
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, resp) = try await session.bytes(for: req)
                    if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                        throw HubError.server(status: http.statusCode, message: "")
                    }
                    for try await line in bytes.lines {
                        if let payload = PrinterStream.payload(fromLine: line) { continuation.yield(payload) }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: Pairing

    func discover() async throws -> [DiscoveredPrinter] {
        let (data, http) = try await perform(makeRequest("GET", "/v1/discover", timeout: 20))
        try check(data, http)
        return try HubCoding.decode([DiscoveredPrinter].self, from: data)
    }

    func catalogue() async throws -> Catalogue { try await get(Catalogue.self, "/v1/catalogue") }

    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/printers", body: body, timeout: 40))
        try check(data, http)
        return try HubCoding.decode(Printer.self, from: data)
    }

    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer {
        let body = try HubCoding.makeEncoder().encode(patch)
        let (data, http) = try await perform(makeRequest("PATCH", "/v1/printers/\(id)", body: body))
        try check(data, http)
        return try HubCoding.decode(Printer.self, from: data)
    }

    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport {
        let q = [URLQueryItem(name: "keep_history", value: keepHistory ? "true" : "false")]
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/printers/\(id)", query: q))
        try check(data, http)
        return (try? HubCoding.decode(DeleteReport.self, from: data)) ?? DeleteReport()
    }

    // MARK: Commands

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome {
        let body = try HubCoding.makeEncoder().encode(command)
        let (data, http) = try await perform(makeRequest("POST", "/v1/printers/\(printerId)/commands", body: body))
        return try Self.commandOutcome(status: http.statusCode, data: data)
    }

    /// What a command's answer means. Shared with `RelayHubClient`.
    static func commandOutcome(status: Int, data: Data) throws -> CommandOutcome {
        switch status {
        case 200..<300:
            // A console command may return the printer's reply as {"response": "..."}.
            if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let text = obj["response"] as? String, !text.isEmpty {
                return .sentWithResponse(text)
            }
            return .sent
        case 409:
            return .stateChanged
        case 428:
            let c = try HubCoding.decode(ConfirmationRequired.self, from: data)
            return .needsConfirmation(token: c.confirmToken, card: c.card)
        case 503:
            return .killSwitch
        default:
            try check(status: status, data: data)
            return .sent
        }
    }

    // MARK: Recordings

    func recordings(printerId: String) async throws -> [Recording] {
        var list = try await get([Recording].self, "/v1/printers/\(printerId)/recordings")
        for i in list.indices { list[i].printerId = printerId }
        return list
    }

    func prints(printerId: String) async throws -> [PrintRun] {
        // Hub and app update independently: a hub older than /prints answers 404, and History must
        // still work, one row per recording, rather than vanish.
        try await printsOrRecordings(fetch: {
            var list = try await self.get([PrintRun].self, "/v1/printers/\(printerId)/prints")
            for i in list.indices { list[i].printerId = printerId }
            return list
        }, recordings: { try await self.recordings(printerId: printerId) })
    }

    func recordingIndex(jobId: String) async throws -> [IndexEntry] {
        try await get([IndexEntry].self, "/v1/recordings/\(jobId)/index")
    }

    func recordingIndex(jobId: String, maxFrames: Int) async throws -> [IndexEntry] {
        try await get([IndexEntry].self, "/v1/recordings/\(jobId)/index", query: [URLQueryItem(name: "max", value: String(maxFrames))])
    }

    func recordingIndex(jobId: String, since: Date) async throws -> [IndexEntry] {
        try await get([IndexEntry].self, "/v1/recordings/\(jobId)/index",
                      query: [URLQueryItem(name: "from", value: RecordingPaging.fromParameter(since))])
    }

    /// The ONE place a picture request is built, shared by `imageData` and `printPicture` (`RequestFloorTests` allows a
    /// fixed number of request builders in this file, and a second copy of this is how they drift apart).
    private func imageResponse(_ urlString: String) async throws -> (Data, HTTPURLResponse) {
        guard let u = resolve(urlString) else { throw HubError.transport("Bad image address.") }
        var r = URLRequest(url: u, timeoutInterval: AskTimeouts.clamped(20))
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        return try await perform(r)
    }

    func imageData(urlString: String) async throws -> Data {
        let (data, http) = try await imageResponse(urlString)
        if http.statusCode == 202 { throw Self.notReady(data) }
        if !(200..<300).contains(http.statusCode) { throw Self.cameraFailure(status: http.statusCode, data: data) }
        return data
    }

    func savedCameraPicture(liveUrl: String) async throws -> SavedCameraPicture {
        guard let url = SavedCameraPicture.address(liveUrl: liveUrl) else { throw HubError.notFound }
        let (data, http) = try await imageResponse(url)
        try Self.check(status: http.statusCode, data: data)
        return try HubCoding.decode(SavedCameraPicture.self, from: data)
    }

    func printPicture(urlString: String) async throws -> HubPicture {
        let (data, http) = try await imageResponse(urlString)
        if http.statusCode == 202 { throw Self.notReady(data) }
        if http.statusCode == 404, let missing = PictureWire.missing(from: data) { throw missing }
        if !(200..<300).contains(http.statusCode) { throw Self.cameraFailure(status: http.statusCode, data: data) }
        return HubPicture(data: data, source: http.value(forHTTPHeaderField: "X-Picture-Source").flatMap(HubPicture.Source.init))
    }

    /// A 202 on a picture address: the hub is drawing it. Shared with `RelayHubClient`.
    static func notReady(_ data: Data) -> PictureNotReady {
        struct Body: Decodable { var reason: String? }
        let reason = (try? HubCoding.makeDecoder().decode(Body.self, from: data))?.reason
        return PictureNotReady(sentence: reason ?? "The hub is drawing a picture of this file.")
    }

    /// What a non-2xx answer from a picture or camera address means. A 503 here is the hub saying
    /// "that camera is not answering" (with its own `reason` and `fix`), NOT the kill switch: the
    /// kill switch never stops cameras.
    static func cameraFailure(status: Int, data: Data) -> HubError {
        switch status {
        case 401, 403: return .unauthorized
        case 404: return .notFound
        default:
            struct Body: Decodable { var reason: String?; var fix: String? }
            if let b = try? HubCoding.makeDecoder().decode(Body.self, from: data), let reason = b.reason, !reason.isEmpty {
                return .cameraUnavailable(reason: reason, fix: b.fix ?? "")
            }
            return .server(status: status, message: errorText(data))
        }
    }

    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        guard let u = resolve(urlString) else {
            return AsyncThrowingStream { $0.finish(throwing: HubError.transport("Bad camera address.")) }
        }
        var r = URLRequest(url: u, timeoutInterval: 3600)
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        return MJPEGLoader.frames(request: r, configuration: liveConfiguration)
    }

    // MARK: Health

    func health() async throws -> HubHealth { try await get(HubHealth.self, "/v1/health", timeout: AskTimeouts.liveness) }

    // MARK: Parity additions

    func analytics(printerId: String) async throws -> PrinterAnalytics {
        try await get(PrinterAnalytics.self, "/v1/printers/\(printerId)/analytics")
    }
    func objects(printerId: String) async throws -> PrintObjectsResponse {
        let (data, http) = try await perform(makeRequest("GET", "/v1/printers/\(printerId)/objects", timeout: AskTimeouts.floor))
        try Self.checkObjects(status: http.statusCode, data: data)
        return try HubCoding.decode(PrintObjectsResponse.self, from: data)
    }
    func files(printerId: String) async throws -> [HubFile] {
        try await get([HubFile].self, "/v1/printers/\(printerId)/files")
    }
    func fileMetadata(printerId: String, path: String) async throws -> FileMetadata {
        try await get(FileMetadata.self, "/v1/printers/\(printerId)/files/metadata", query: [URLQueryItem(name: "path", value: path)])
    }
    func fileTools(printerId: String, path: String) async throws -> FileTools {
        try await get(FileTools.self, "/v1/printers/\(printerId)/files/tools", query: [URLQueryItem(name: "path", value: path)])
    }
    func recentJobs(printerId: String) async throws -> [JobSummary] {
        try await get([JobSummary].self, "/v1/printers/\(printerId)/jobs")
    }
    func clearAlerts(printerId: String, scope: AlertClearScope) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/printers/\(printerId)/alerts",
                                                        query: [URLQueryItem(name: "scope", value: scope.rawValue)]))
        try check(data, http)
    }
    func clearAlert(printerId: String, alertId: String) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/printers/\(printerId)/alerts",
                                                        query: [URLQueryItem(name: "scope", value: AlertClearScope.live.rawValue),
                                                                URLQueryItem(name: "id", value: alertId)]))
        try check(data, http)
    }
    func overview() async throws -> HubOverview { try await get(HubOverview.self, "/v1/overview") }
    func restoreAlert(printerId: String, alertId: String) async throws -> Bool {
        let path = "/v1/printers/\(printerId)/alerts/\(alertId)/restore"
        let (data, http) = try await perform(makeRequest("POST", path))
        try check(data, http)
        return (try? HubCoding.decode(RestoreAnswer.self, from: data))?.restored ?? false
    }
    func plateCleared(printerId: String) async throws {
        let (data, http) = try await perform(makeRequest("POST", "/v1/printers/\(printerId)/plate_cleared"))
        try check(data, http)
    }
    func retryControls(printerId: String) async throws -> ControlsRetryAnswer {
        let (data, http) = try await perform(makeRequest("POST", "/v1/printers/\(printerId)/controls/retry"))
        try check(data, http)
        return try HubCoding.decode(ControlsRetryAnswer.self, from: data)
    }
    func library() async throws -> [LibraryItem] {
        try await get(LibraryResponse.self, "/v1/library").items
    }
    func deleteModel(id: String) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/library/models/\(id)"))
        try check(data, http)
    }
    func renameModel(id: String, to name: String) async throws -> LibraryItem {
        let body = try HubCoding.makeEncoder().encode(["name": name])
        let (data, http) = try await perform(makeRequest("PATCH", "/v1/library/models/\(id)", body: body))
        try check(data, http)
        return try HubCoding.decode(LibraryItem.self, from: data)
    }

    // MARK: Designs made on the Mac

    /// ASKS, rather than assuming. The design engine is an optional install on the Mac, and without it
    /// every other `/v1/cad/*` call answers 503 "the design engine is not installed on this hub". The
    /// app finds that out once, up front, so it can say so plainly instead of offering a button that
    /// fails. Any failure at all reads as "not available": a hub that cannot answer this cannot design.
    func bedMesh(printerId: String) async throws -> BedMesh {
        try await get(BedMesh.self, "/v1/printers/\(printerId)/bed-mesh")
    }

    func printerMacros(printerId: String, includeSecrets: Bool) async throws -> PrinterMacros {
        try await get(PrinterMacros.self, "/v1/printers/\(printerId)/config/macros",
                      query: includeSecrets ? [URLQueryItem(name: "include_secrets", value: "1")] : [], timeout: 30)
    }

    // MARK: The printer page's panels (read-only)

    func consoleLog(printerId: String, count: Int) async throws -> ConsoleLog {
        try await get(ConsoleLog.self, "/v1/printers/\(printerId)/console", query: [URLQueryItem(name: "count", value: "\(count)")])
    }
    func commandCatalog(printerId: String) async throws -> CommandCatalog {
        try await get(CommandCatalog.self, "/v1/printers/\(printerId)/commands/catalog", timeout: 30)
    }
    func tempHistory(printerId: String, seconds: Int) async throws -> TempHistory {
        try await get(TempHistory.self, "/v1/printers/\(printerId)/temps/history", query: [URLQueryItem(name: "seconds", value: "\(seconds)")])
    }
    func printerSystem(printerId: String) async throws -> PrinterSystem {
        try await get(PrinterSystem.self, "/v1/printers/\(printerId)/system", timeout: 30)
    }
    func meshProfiles(printerId: String) async throws -> MeshProfiles {
        try await get(MeshProfiles.self, "/v1/printers/\(printerId)/bed-mesh/profiles")
    }
    func endstops(printerId: String) async throws -> EndstopReading {
        try await get(EndstopReading.self, "/v1/printers/\(printerId)/endstops")
    }
    func printerConfigFiles(printerId: String) async throws -> PrinterConfigFiles {
        try await get(PrinterConfigFiles.self, "/v1/printers/\(printerId)/config", timeout: 30)
    }
    func printerConfigFile(printerId: String, path: String, includeSecrets: Bool) async throws -> PrinterConfigText {
        var q = [URLQueryItem(name: "path", value: path)]
        if includeSecrets { q.append(URLQueryItem(name: "include_secrets", value: "1")) }
        return try await get(PrinterConfigText.self, "/v1/printers/\(printerId)/config/file", query: q, timeout: 30)
    }
    func vendorSource(printerId: String) async throws -> VendorSourceList {
        try await get(VendorSourceList.self, "/v1/printers/\(printerId)/source", timeout: 30)
    }
    func fetchVendorSource(printerId: String, repo: String, path: String) async throws -> VendorSourceFile {
        try HubCoding.decode(VendorSourceFile.self, from: try await askPost("/v1/printers/\(printerId)/source/fetch",
                                                                          ["repo": repo, "path": path], timeout: 60))
    }

    func ledgerAttempts(printerId: String) async throws -> [LedgerAttempt] {
        try await get(LossyList<LedgerAttempt>.self, "/v1/ledger/attempts",
                      query: [URLQueryItem(name: "printer_id", value: printerId), URLQueryItem(name: "limit", value: "200")],
                      timeout: 30).items
    }

    func ledgerAttempts(printerId: String, limit: Int, before: String?) async throws -> [LedgerAttempt] {
        try await get(LossyList<LedgerAttempt>.self, "/v1/ledger/attempts",
                      query: JobDetailLedgerPaging.query(printerId: printerId, limit: limit, before: before)
                        .map { URLQueryItem(name: $0.0, value: $0.1) },
                      timeout: 30).items
    }

    func ledgerMeshIndex(printerId: String) async throws -> [LedgerMeshEntry] {
        try await get(LossyList<LedgerMeshEntry>.self, "/v1/ledger/attempts",
                      query: [URLQueryItem(name: "printer_id", value: printerId), URLQueryItem(name: "limit", value: "200")],
                      timeout: 60).items
    }

    func ledgerBedMesh(attemptId: String) async throws -> BedMeshRecord {
        try await get(BedMeshRecord.self, "/v1/ledger/attempts/\(attemptId)/bed-mesh", timeout: 30)
    }

    func ledgerSettings(attemptId: String) async throws -> PrintSettingsRecord {
        let (data, http) = try await perform(makeRequest("GET", "/v1/ledger/attempts/\(attemptId)/settings", timeout: 30))
        try check(data, http)
        return try PrintSettingsRecord.parse(data)
    }

    func setUsableParts(attemptId: String, usable: Int, attempted: Int) async throws -> LedgerAttempt {
        let body = try JSONSerialization.data(withJSONObject: ["usable": usable, "attempted": attempted])
        let (data, http) = try await perform(makeRequest("POST", "/v1/ledger/attempts/\(attemptId)/usable", body: body))
        try check(data, http)
        return try HubCoding.decode(LedgerAttempt.self, from: data)
    }

    // MARK: How was the print?

    func printAsks(limit: Int) async throws -> PrintAsksPage {
        try await get(PrintAsksPage.self, "/v1/prints/asks",
                      query: [URLQueryItem(name: "order", value: "newest"), URLQueryItem(name: "limit", value: String(limit))],
                      timeout: 30)
    }

    func answerPrintAsk(key: String, rating: String, note: String?) async throws -> PrintAskAnswer {
        var json: [String: Any] = ["rating": rating]
        if let note, !note.isEmpty { json["note"] = note }
        let body = try JSONSerialization.data(withJSONObject: json)
        let (data, http) = try await perform(makeRequest("POST", "/v1/prints/\(Self.pathKey(key))/answer", body: body, timeout: 30))
        try Self.askCheck(status: http.statusCode, data: data)
        return try HubCoding.decode(PrintAskAnswer.self, from: data)
    }

    func dismissOlderAsks(olderThanDays: Int) async throws -> DismissOlderResult {
        let body = try JSONSerialization.data(withJSONObject: ["older_than_days": olderThanDays])
        let (data, http) = try await perform(makeRequest("POST", "/v1/prints/asks/dismiss-older", body: body, timeout: 30))
        // A hub that predates the route answers 404; the model then dismisses the old ones one at a time.
        if http.statusCode == 404 { throw HubError.notFound }
        try Self.askCheck(status: http.statusCode, data: data)
        return try HubCoding.decode(DismissOlderResult.self, from: data)
    }

    func addPrintAskPhoto(key: String, jpeg: Data) async throws {
        let boundary = "pp-\(UUID().uuidString)"
        var body = Data()
        body.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"print.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n".utf8))
        body.append(jpeg)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))
        var req = makeRequest("POST", "/v1/prints/\(Self.pathKey(key))/photos", body: body, timeout: 120)
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        let (data, http) = try await perform(req)
        try Self.askCheck(status: http.statusCode, data: data)
    }

    func diagnosePrint(key: String, question: String?) async throws -> PrintDiagnosis {
        var json: [String: Any] = [:]
        if let question, !question.isEmpty { json["question"] = question }
        return try HubCoding.decode(PrintDiagnosis.self,
                                    from: try await askPost("/v1/prints/\(Self.pathKey(key))/diagnose", json, timeout: 240))
    }

    /// A print key is the PRINTER's id and carries a colon (`moonraker:00A11D`, `bambu:1200000032:1200000032`), which is
    /// legal in a path segment but is escaped anyway so no key can ever add a segment.
    static func pathKey(_ key: String) -> String {
        key.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: "/?#"))) ?? key
    }

    func printerFilament(printerId: String) async throws -> PrinterFilament {
        // 30s: this route settles any print that finished since the last look, which asks the printer for its job
        // history first. The default 15 is tight for a printer that is mid-print and slow to answer.
        try await get(PrinterFilament.self, "/v1/printers/\(printerId)/filament", timeout: 30)
    }

    func weighReel(id: String, _ weighIn: FilamentWeighIn) async throws -> FilamentReel {
        let body = try HubCoding.makeEncoder().encode(weighIn)
        let (data, http) = try await perform(makeRequest("POST", "/v1/filament/reels/\(id)/weigh", body: body))
        try check(data, http)
        return try HubCoding.decode(FilamentReel.self, from: data)
    }

    func createReel(_ reel: FilamentNewReel) async throws -> FilamentReel {
        let body = try HubCoding.makeEncoder().encode(reel)
        let (data, http) = try await perform(makeRequest("POST", "/v1/filament/reels", body: body))
        try check(data, http)
        return try HubCoding.decode(FilamentReel.self, from: data)
    }

    func setReelColour(printerId: String, slot: Int, hex: String) async throws -> FilamentReel {
        let body = try JSONSerialization.data(withJSONObject: ["colour_hex": hex])
        let (data, http) = try await perform(makeRequest("PUT", "/v1/printers/\(Self.pathSegment(printerId))/filament/\(slot)", body: body))
        try Self.checkColourSave(status: http.statusCode, data: data)
        return try HubCoding.decode(FilamentReel.self, from: data)
    }

    /// The hub's refusal of a colour save (422 / 409) is `{reason, fix}`: the sentence AND the next step, shown to the customer
    /// whole. Everything that is not a refusal keeps the ordinary mapping.
    static func checkColourSave(status: Int, data: Data) throws {
        guard status == 422 || status == 409 else { return try check(status: status, data: data) }
        struct Body: Decodable { var reason: String?; var fix: String? }
        let b = try? HubCoding.makeDecoder().decode(Body.self, from: data)
        let words = [b?.reason, b?.fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
        throw HubError.server(status: status, message: words.isEmpty ? "The hub could not save that colour. Try again in a moment." : words)
    }

    func setFullness(printerId: String, slot: Int, fraction: Double) async throws -> PrinterFilament.Slot {
        let body = try HubCoding.makeEncoder().encode(FilamentFullness(fraction: fraction))
        let (data, http) = try await perform(makeRequest("PUT", "/v1/printers/\(printerId)/filament/\(slot)/fullness", body: body))
        try HTTPHubClient.checkFullness(status: http.statusCode, data: data)
        return try HubCoding.decode(PrinterFilament.Slot.self, from: data)
    }

    func cadIsAvailable() async -> Bool {
        (try? await get(CadVocabulary.self, "/v1/cad/vocabulary")) != nil
    }

    func cadDesigns() async throws -> [CadDesignSummary] {
        try await get([CadDesignSummary].self, "/v1/cad/designs")
    }

    func cadRevision(design: String, revision: String) async throws -> CadRevision {
        try CadRevision.decode(try await rawGet("/v1/cad/designs/\(design)/revisions/\(revision)"))
    }

    func createCadDesign(part: [String: Any], intent: String) async throws -> CadRevision {
        // `JSONSerialization` rather than `Encodable`: a part document is the hub's vocabulary, not the
        // app's model, and the shapes differ per step. Encoding it as a typed Swift struct would mean
        // the app owning a second copy of a schema the hub already publishes and validates.
        let body = try JSONSerialization.data(withJSONObject: ["part": part, "intent": intent])
        let (data, http) = try await perform(makeRequest("POST", "/v1/cad/designs", body: body, timeout: AskTimeouts.prepare))
        try check(data, http)
        return try CadRevision.decode(data)
    }

    func createCadDesign(fromModel modelId: String) async throws -> CadRevision {
        let body = try JSONSerialization.data(withJSONObject: CadFromModel.body(modelId: modelId))
        let (data, http) = try await perform(makeRequest("POST", "/v1/cad/designs", body: body, timeout: AskTimeouts.prepare))
        try check(data, http)
        return try CadRevision.decode(data)
    }

    // MARK: Designs, step by step

    func cadVocabulary() async throws -> CadVocabularyDoc {
        let (data, http) = try await perform(makeRequest("GET", "/v1/cad/vocabulary", timeout: 30))
        try Self.cadCheck(status: http.statusCode, data: data)
        return try Self.vocabulary(data: data)
    }

    static func vocabulary(data: Data) throws -> CadVocabularyDoc {
        do { return try CadVocabularyDoc.parse(data) }
        catch { throw HubError.decoding("The design language was not what the app expected.") }
    }

    func cadDesign(id: String) async throws -> CadDesignDetail {
        try await get(CadDesignDetail.self, "/v1/cad/designs/\(id)", timeout: 30)
    }

    func changeCadDesign(design: String, parent: String?, change: CadChange, intent: String?) async throws -> CadRevision {
        var body: [String: Any] = ["change": change.json]
        if let parent { body["parent"] = parent }
        if let intent { body["intent"] = intent }
        return try CadRevision.decode(try await askPost("/v1/cad/designs/\(design)/revisions", body, timeout: 120))
    }

    func addCadAsset(design: String, data: Data) async throws -> CadAsset {
        var r = makeRequest("POST", "/v1/cad/designs/\(design)/assets", timeout: 60)
        r.httpBody = data
        r.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        let (out, http) = try await perform(r)
        try Self.askCheck(status: http.statusCode, data: out)
        return try HubCoding.decode(CadAsset.self, from: out)
    }

    func cadExport(design: String, revision: String, format: String) async throws -> Data {
        let (data, http) = try await perform(makeRequest("GET", "/v1/cad/designs/\(design)/revisions/\(revision)/export",
                                                         query: [URLQueryItem(name: "format", value: format)], timeout: 90))
        try Self.askCheck(status: http.statusCode, data: data)
        return data
    }

    func cadPrintTime(design: String, revision: String) async throws -> CadJobInfo {
        try HubCoding.decode(CadJobInfo.self, from: try await askPost("/v1/cad/designs/\(design)/revisions/\(revision)/print-time", [:], timeout: 30))
    }

    func cadJob(id: String) async throws -> CadJobInfo { try await get(CadJobInfo.self, "/v1/cad/jobs/\(id)", timeout: 30) }

    // MARK: Ask for anything

    /// The hub's own sentence for a refused ask: its `reason` AND its `fix`, because for these routes the two together are
    /// what tells a customer what to do ("No AI is set up on this hub... Sign in to Claude on the Mac"). Any other status
    /// is a plain failure; none of them is the kill switch, which `check` would claim for a 503.
    static func askCheck(status: Int, data: Data) throws {
        switch status {
        case 200..<300: return
        case 401, 403: throw HubError.unauthorized
        default:
            let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            let text = [o?["reason"] as? String, o?["fix"] as? String].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
            throw HubError.server(status: status, message: text.isEmpty ? "The hub could not do that, and did not say why." : text)
        }
    }

    private func askPost(_ path: String, _ json: [String: Any], timeout: TimeInterval) async throws -> Data {
        let body = try JSONSerialization.data(withJSONObject: json)
        let (data, http) = try await perform(makeRequest("POST", path, body: body, timeout: timeout))
        try Self.askCheck(status: http.statusCode, data: data)
        return data
    }

    func askCapabilities() async throws -> AskCapabilities { try await get(AskCapabilities.self, "/v1/ask") }

    func askDesign(request: String) async throws -> AskedDesign { try await askDesign(request: request, printer: nil) }

    func askDesign(request: String, printer: String?) async throws -> AskedDesign {
        var json: [String: Any] = ["request": request]
        if let printer { json["printer"] = printer }
        return try HubCoding.decode(AskedDesign.self, from: try await askPost("/v1/ask/design", json, timeout: AskTimeouts.design))
    }

    /// `POST /v1/ask/design/options`. ON `HubAPI` SINCE, with the screen that calls it (`CadDesignOptionsView`): it was
    /// kept off the protocol until a screen used it, because putting it there obliges every client, the demo Mac and the
    /// test doubles to answer it. They all do now.
    func askDesignOptions(request: String, printer: String? = nil, count: Int? = nil,
                          answers: String? = nil) async throws -> CadDesignOptions {
        var body: [String: Any] = ["request": request]
        if let printer { body["printer"] = printer }
        if let count { body["count"] = count }
        if let answers, !answers.isEmpty { body["answers"] = answers }
        return try HubCoding.decode(CadDesignOptions.self,
                                    from: try await askPost("/v1/ask/design/options", body, timeout: AskTimeouts.designOptions))
    }

    func designOptionModel(optionSet: String, option: Int) async throws -> Data {
        let (data, http) = try await perform(makeRequest("GET", "/v1/ask/design/options/\(optionSet)/\(option)/model", timeout: 90))
        try Self.askCheck(status: http.statusCode, data: data)
        return data
    }

    /// `POST /v1/ask/design/options/{id}/choose`: the chosen option becomes a design, stored from the bytes that were
    /// checked. Quick: the geometry already exists, so this only publishes it.
    func chooseDesignOption(optionSet: String, option: Int) async throws -> CadRevision {
        try CadRevision.decode(try await askPost("/v1/ask/design/options/\(optionSet)/choose", ["option": option],
                                                 timeout: AskTimeouts.quick))
    }

    func discardDesignOptions(optionSet: String) async throws {
        _ = try await askPost("/v1/ask/design/options/\(optionSet)/discard", [:], timeout: 30)
    }

    func discardAskedDesign(id: String) async throws { _ = try await askPost("/v1/ask/design/\(id)/discard", [:], timeout: 30) }

    func reviseCadDesign(design: String, instruction: String) async throws -> CadRevisionChange {
        try HubCoding.decode(CadRevisionChange.self, from: try await askPost("/v1/cad/designs/\(design)/revisions", ["instruction": instruction],
                                                                     timeout: AskTimeouts.quick))
    }

    func revertCadDesign(design: String, to revision: String) async throws -> CadRevision {
        try CadRevision.decode(try await askPost("/v1/cad/designs/\(design)/revert", ["to": revision], timeout: 120))
    }

    func askWhy(question: String, subject: AskWhySubject) async throws -> AskWhyAnswer {
        try HubCoding.decode(AskWhyAnswer.self, from: try await askPost("/v1/ask/why", ["question": question, "subject": subject.json], timeout: 120))
    }

    /// THE SHARED CHAT'S DOOR (ClaudeTabUI, `ChatRawCarrier`): one `/v1/chat/*` call exactly as the package built it, path and
    /// query included. Non-2xx comes back as `HubError` through `askCheck`, so the hub's own words reach the screen.
    func chatRaw(_ method: String, _ path: String, json: Data?, timeout: TimeInterval) async throws -> Data {
        let (p, q) = ChatRawPath.split(path)
        let (data, http) = try await perform(makeRequest(method, p, query: q.map { URLQueryItem(name: $0.0, value: $0.1) },
                                                         body: json, timeout: timeout))
        try Self.askCheck(status: http.statusCode, data: data)
        return data
    }

    func chatNewThread() async throws -> ChatThreadRef {
        try HubCoding.decode(ChatThreadRef.self, from: try await askPost("/v1/chat/threads", [:], timeout: 30))
    }
    func chatSendTurn(thread: String, message: String, filePath: String?, attachmentId: String?) async throws -> ChatTurnTicket {
        var body: [String: Any] = ["message": message]
        if let filePath { body["file"] = ["path": filePath] }
        if let attachmentId { body["file"] = ["attachment_id": attachmentId] }
        return try HubCoding.decode(ChatTurnTicket.self, from: try await askPost("/v1/chat/threads/\(thread)/turns", body, timeout: 30))
    }
    func chatAttach(thread: String, name: String, data: Data) async throws -> ChatAttachmentRef {
        try await ChatAttachmentUpload.run(thread: thread, name: name, data: data) { path, json in
            try await self.askPost(path, json, timeout: 60)
        }
    }
    func chatJob(id: String) async throws -> ChatJobStatus { try await get(ChatJobStatus.self, "/v1/chat/jobs/\(id)", timeout: 30) }
    func chatStop(thread: String) async throws { _ = try await askPost("/v1/chat/threads/\(thread)/stop", [:], timeout: 30) }
    func chatAttachmentPiece(thread: String, attachment: String, offset: Int, length: Int) async throws -> ChatAttachmentPiece {
        try await get(ChatAttachmentPiece.self, ChatAttachmentDownload.path(thread: thread, attachment: attachment),
                      query: ChatAttachmentDownload.query(offset: offset, length: length).map { URLQueryItem(name: $0.name, value: $0.value) },
                      timeout: 60)
    }
    func chatThreads() async throws -> [ChatThreadSummary] {
        try await get(ChatThreadList.self, ChatThreadPaging.listPath, timeout: 30).threads
    }
    func chatDeleteThread(id: String) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", ChatThreadPaging.path(id), timeout: 30))
        try Self.askCheck(status: http.statusCode, data: data)
    }
    func chatMemory() async throws -> ChatMemoryList { try await get(ChatMemoryList.self, "/v1/chat/memory", timeout: 30) }
    /// Inspect and edit run in a sandbox on the hub's Mac under a lock, up to 120 s each, behind any other model job: the Mac app
    /// waits 300 s. `AskTimeouts.clamped` floors this at 900 s anyway, which is longer and therefore fine.
    func modelInspect(modelId: String) async throws -> ModelInspection {
        try HubCoding.decode(ModelInspection.self, from: try await askPost("/v1/cad/model/inspect", ["base": ["model": modelId]], timeout: 300))
    }
    func modelEdit(_ request: ModelEditRequest) async throws -> ModelEditResult {
        try HubCoding.decode(ModelEditResult.self, from: try await askPost("/v1/cad/model/edit", request.body, timeout: 300))
    }
    /// Mesh work runs in the same sandbox under the same lock, up to 120 s, behind any other model job.
    func meshCombine(_ request: MeshCombineRequest) async throws -> MeshCombineResult {
        try HubCoding.decode(MeshCombineResult.self, from: try await askPost("/v1/cad/mesh", request.body, timeout: 300))
    }
    func modelMeasure(_ request: ModelMeasureRequest) async throws -> ModelMeasurement {
        try HubCoding.decode(ModelMeasurement.self, from: try await askPost("/v1/cad/model/measure", request.body, timeout: 300))
    }
    func modelFromStep(modelId: String, name: String?) async throws -> MeshCombineResult {
        try HubCoding.decode(MeshCombineResult.self, from: try await askPost("/v1/cad/model/from-step", ModelWorkWire.fromStepBody(modelId: modelId, name: name), timeout: 300))
    }
    /// Fuse runs the geometry kernel and, with `slice`, the slicer twice: minutes. `AskTimeouts.clamped` floors this at 900 s.
    func fuseInspect(path: String) async throws -> FuseInspection {
        try HubCoding.decode(FuseInspection.self, from: try await askPost("/v1/fuse/inspect", ["path": path], timeout: 300))
    }
    func fuseApply(path: String, slice: SliceRequest?) async throws -> FuseResult {
        try HubCoding.decode(FuseResult.self, from: try await askPost("/v1/fuse/apply", try FuseWire.applyBody(path: path, slice: slice), timeout: 600))
    }
    func chatForgetMemory(id: Int) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/chat/memory/\(id)", timeout: 30))
        try Self.askCheck(status: http.statusCode, data: data)
    }
    func chatForgetAllMemory() async throws -> Int {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/chat/memory", timeout: 30))
        try Self.askCheck(status: http.statusCode, data: data)
        return (try? HubCoding.decode(ChatMemoryForgotAll.self, from: data))?.deleted ?? 0
    }
    func chatThreadPage(id: String, from: Int, measuredFrom: Int) async throws -> ChatThreadPage {
        try await get(ChatThreadPage.self, ChatThreadPaging.path(id),
                      query: ChatThreadPaging.query(from: from, measuredFrom: measuredFrom).map { URLQueryItem(name: $0.name, value: $0.value) },
                      timeout: 60)
    }

    func askAISearch(description: String) async throws -> AISearchAnswer {
        try HubCoding.decode(AISearchAnswer.self, from: try await askPost("/v1/ask/ai-search", ["description": description],
                                                                          timeout: AskTimeouts.aiSearch))
    }

    func askAISearchSimilar(description: String, id: String) async throws -> AISearchAnswer {
        try HubCoding.decode(AISearchAnswer.self, from: try await askPost("/v1/ask/ai-search/similar",
                                                                          ["description": description, "id": id],
                                                                          timeout: AskTimeouts.aiSearch))
    }

    func aiSearchStream(description: String) -> AsyncThrowingStream<Data, Error> {
        let body = (try? JSONSerialization.data(withJSONObject: ["description": description])) ?? Data()
        var req = makeRequest("POST", "/v1/ask/ai-search/stream", body: body, timeout: AskTimeouts.transportCeiling)
        req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        let session = self.session
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, resp) = try await session.bytes(for: req)
                    if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                        // A refusal (422 no AI / Claude out, 429 already running) arrives as an ordinary JSON body BEFORE any
                        // event. Read it whole and keep the hub's own sentence.
                        var data = Data()
                        for try await b in bytes { data.append(b); if data.count > 65_536 { break } }
                        try Self.askCheck(status: http.statusCode, data: data)
                    }
                    for try await line in bytes.lines {
                        if let payload = PrinterStream.payload(fromLine: line) { continuation.yield(payload) }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error is HubError ? error : HubError.wrapTransport(error))
                }
            }
            // Ending the iteration (the sheet closing, Cancel) cancels this task, which drops the connection: the hub sees the
            // disconnect and stops the search.
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    func aiSearchHistory() async throws -> [AISearchPast] {
        try await get(AISearchPastList.self, "/v1/ask/ai-search/history", timeout: 30).searches
    }

    func aiSearchHistoryEntry(id: String) async throws -> AISearchPastFull {
        let (data, http) = try await perform(makeRequest("GET", "/v1/ask/ai-search/history/\(Self.pathSegment(id))", timeout: 60))
        try Self.askCheck(status: http.statusCode, data: data)
        return try AISearchPastFull.decode(data)
    }

    func aiSearchHistoryDelete(id: String) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/ask/ai-search/history/\(Self.pathSegment(id))"))
        try Self.askCheck(status: http.statusCode, data: data)
    }

    func cadShapes() async throws -> ShapeCatalogue {
        try await get(ShapeCatalogue.self, "/v1/cad/shapes", timeout: 30)
    }

    func cadShapeThumbnails(ids: [String]) async throws -> ShapeThumbnailsPage {
        let q = ids.isEmpty ? [] : [URLQueryItem(name: "ids", value: ids.joined(separator: ","))]
        return try await get(ShapeThumbnailsPage.self, "/v1/cad/shapes/thumbnails", query: q, timeout: 30)
    }

    func cadPreview(kind: String, params: [String: Any]) async throws -> ShapePreview {
        let body = try JSONSerialization.data(withJSONObject: ["kind": kind, "params": params])
        let (data, http) = try await perform(makeRequest("POST", "/v1/cad/preview", body: body, timeout: 60))
        try Self.cadCheck(status: http.statusCode, data: data)
        return try Self.shapePreview(data: data)
    }

    func cadPreviewPart(part: [String: Any], design: String?) async throws -> ShapePreview {
        let body = try JSONSerialization.data(withJSONObject: Self.partPreviewBody(part: part, design: design))
        let (data, http) = try await perform(makeRequest("POST", "/v1/cad/preview", body: body, timeout: 60))
        try Self.partPreviewCheck(status: http.statusCode, data: data, part: part)
        return try Self.shapePreview(data: data)
    }

    func cadSketchSolve(sketch: [String: Any]) async throws -> CadSketchSolution {
        let body = try JSONSerialization.data(withJSONObject: ["sketch": sketch])
        let (data, http) = try await perform(makeRequest("POST", "/v1/cad/sketch/solve", body: body, timeout: 30))
        try Self.cadCheck(status: http.statusCode, data: data)
        return try CadSketchSolution.parse(data)
    }

    static func partPreviewBody(part: [String: Any], design: String?) -> [String: Any] {
        var b: [String: Any] = ["part": part]
        if let design { b["design"] = design }
        return b
    }

    /// A 422 from a step-list preview names a step; it is thrown as `CadPreviewRefusal` so the screen can mark that row.
    /// Everything else is `cadCheck`'s answer.
    static func partPreviewCheck(status: Int, data: Data, part: [String: Any]) throws {
        if status == 422 {
            let ids = (part["ops"] as? [[String: Any]] ?? []).map { $0["id"] as? String ?? "" }
            if let r = CadPreviewRefusal.parse(data, sentIDs: ids) { throw r }
        }
        try cadCheck(status: status, data: data)
    }

    /// The hub's own sentence for a design refusal, and ONLY the sentence. `check` would turn a 503 into "the kill switch is
    /// on" and a 422 into a pairing failure; for a preview a 422 means "that setting does not work with the others" and a 503
    /// means "the design engine is not installed", and both come with words the customer should read as written.
    static func cadCheck(status: Int, data: Data) throws {
        switch status {
        case 200..<300: return
        case 401, 403: throw HubError.unauthorized
        case 404, 422, 500, 503:
            let text = errorText(data)
            throw HubError.server(status: status, message: text.isEmpty ? "The design engine could not do that." : text)
        default: try check(status: status, data: data)
        }
    }

    static func shapePreview(data: Data) throws -> ShapePreview {
        guard let p = ShapePreview(stl: data) else {
            throw HubError.decoding("The preview was not a model the phone could read.")
        }
        return p
    }

    func updateNotificationPrefs(_ prefs: NotificationPrefsPayload) async throws {
        let body = try HubCoding.makeEncoder().encode(prefs)
        let (data, http) = try await perform(makeRequest("PUT", "/v1/notification-prefs", body: body))
        try check(data, http)
    }
    func notificationPrefs() async throws -> HubNotificationPrefs {
        try await get(HubNotificationPrefs.self, "/v1/notification-prefs")
    }
    func setAICheck(printerId: String, on: Bool) async throws -> HubNotificationPrefs {
        let body = try JSONSerialization.data(withJSONObject: ["on": on])
        let (data, http) = try await perform(makeRequest("PUT", "/v1/notification-prefs/ai-check/\(printerId)", body: body))
        try Self.checkAICheck(status: http.statusCode, data: data)
        return try HubCoding.decode(HubNotificationPrefs.self, from: data)
    }
    /// `check` for the per-printer camera-check PUT. Its 404 ("No such printer.") and 422 carry the hub's own
    /// sentence, which the toggle shows when it reverts; plain `check` would flatten them to generic text.
    static func checkAICheck(status: Int, data: Data) throws {
        if status == 404 || status == 422 {
            struct Body: Decodable { var reason: String?; var fix: String? }
            let b = try? HubCoding.makeDecoder().decode(Body.self, from: data)
            let words = [b?.reason, b?.fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
            if !words.isEmpty { throw HubError.server(status: status, message: words) }
        }
        try check(status: status, data: data)
    }
    func registerLiveActivity(printerId: String, token: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["printer_id": printerId, "token": token])
        let (data, http) = try await perform(makeRequest("POST", "/v1/live-activity-token", body: body))
        try check(data, http)
    }
    func registerLiveActivity(printerId: String, token: String, activityId: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["printer_id": printerId, "token": token,
                                                               "activity_id": activityId])
        let (data, http) = try await perform(makeRequest("POST", "/v1/live-activity-token", body: body))
        try check(data, http)
    }
    func registerLiveActivityStartToken(_ token: String, device: String) async throws {
        let body = try JSONSerialization.data(withJSONObject: LiveActivityChannelWire.startTokenBody(token, device: device))
        let (data, http) = try await perform(makeRequest("POST", "/v1/live-activity-start-token", body: body))
        try check(data, http)
    }
    func liveActivityChannel() async throws -> String? {
        let body = try JSONSerialization.data(withJSONObject: LiveActivityChannelWire.channelBody())
        let (data, http) = try await perform(makeRequest("POST", "/v1/live-activity-channel", body: body))
        try check(data, http)
        return LiveActivityChannelWire.channel(from: data)
    }
    func reportLiveActivityChannelCard(channelId: String, startedAt: Date?) async throws -> Bool {
        let body = try JSONSerialization.data(withJSONObject: LiveActivityChannelWire.cardBody(channelId, startedAt: startedAt))
        let (data, http) = try await perform(makeRequest("POST", "/v1/live-activity-channel-card", body: body))
        try check(data, http)
        return LiveActivityChannelWire.accepted(data)
    }

    // MARK: Model import

    /// multipart/form-data: a `metadata` JSON part and, for a file, a `file` part. The body is written to
    /// a temporary file and uploaded from disk, so a large 3MF never sits in memory twice.
    func importModel(fileURL: URL?, origin: ModelOrigin) async throws -> LibraryItem {
        let boundary = "pp-" + UUID().uuidString
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pp-upload-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: tmp) }
        try Self.writeMultipart(boundary: boundary, origin: origin, file: fileURL, to: tmp)
        var r = makeRequest("POST", "/v1/library/models", timeout: 900)
        r.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        let data: Data, http: HTTPURLResponse
        do {
            let (d, resp) = try await session.upload(for: r, fromFile: tmp)
            guard let h = resp as? HTTPURLResponse else { throw HubError.transport("Not an HTTP response.") }
            (data, http) = (d, h)
        } catch let e as HubError { throw e }
        catch { throw HubError.wrapTransport(error) }
        try check(data, http)
        return try HubCoding.decode(LibraryItem.self, from: data)
    }

    static func writeMultipart(boundary: String, origin: ModelOrigin, file: URL?, to dest: URL) throws {
        FileManager.default.createFile(atPath: dest.path, contents: nil)
        let out = try FileHandle(forWritingTo: dest)
        defer { try? out.close() }
        func put(_ s: String) throws { try out.write(contentsOf: Data(s.utf8)) }
        try put("--\(boundary)\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n")
        try out.write(contentsOf: try HubCoding.makeEncoder().encode(origin))
        try put("\r\n")
        if let file {
            // The name was validated on the way into the inbox; strip quotes and breaks anyway.
            let name = (origin.filename ?? file.lastPathComponent).filter { $0 != "\"" && $0 != "\r" && $0 != "\n" }
            try put("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(name)\"\r\nContent-Type: application/octet-stream\r\n\r\n")
            let input = try FileHandle(forReadingFrom: file)
            defer { try? input.close() }
            while let chunk = try input.read(upToCount: 1 << 20), !chunk.isEmpty { try out.write(contentsOf: chunk) }
            try put("\r\n")
        }
        try put("--\(boundary)--\r\n")
    }

    /// The raw 3MF as the request body, uploaded from disk so a large file is never held in memory.
    func preview3MF(fileURL: URL) async throws -> ModelPreview3MF {
        var r = makeRequest("POST", "/v1/preview/3mf", timeout: 120)
        r.setValue("model/3mf", forHTTPHeaderField: "Content-Type")
        let data: Data, http: HTTPURLResponse
        do {
            let (d, resp) = try await session.upload(for: r, fromFile: fileURL)
            guard let h = resp as? HTTPURLResponse else { throw HubError.transport("Not an HTTP response.") }
            (data, http) = (d, h)
        } catch let e as HubError { throw e }
        catch { throw HubError.wrapTransport(error) }
        try check(data, http)
        return try HubCoding.decode(ModelPreview3MF.self, from: data)
    }

    func previewModel(path: String?, adaptJob: String?) async throws -> ModelPreview3MF {
        try await previewModel(path: path, adaptJob: adaptJob, plate: nil)
    }

    func previewModel(path: String?, adaptJob: String?, plate: Int?) async throws -> ModelPreview3MF {
        let body = try HubCoding.makeEncoder().encode(PreviewModelRequest(path: path, adaptJob: adaptJob, plate: plate))
        let (data, http) = try await perform(makeRequest("POST", "/v1/preview/model", body: body, timeout: 120))
        try Self.checkPreview(status: http.statusCode, data: data)
        return try HubCoding.decode(ModelPreview3MF.self, from: data)
    }

    func previewModelFull(path: String?, adaptJob: String?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? {
        try await previewModelFull(path: path, adaptJob: adaptJob, plate: nil, progress: progress)
    }

    func previewModelFull(path: String?, adaptJob: String?, plate: Int?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? {
        try await PackedPreview.load(progress: progress) { i in
            let body = try HubCoding.makeEncoder().encode(PreviewModelRequest(path: path, adaptJob: adaptJob,
                                                                              maxTriangles: PreviewModelRequest.fullDetail, chunk: i, plate: plate))
            let (data, http) = try await perform(makeRequest("POST", "/v1/preview/model", body: body, timeout: 300))
            try Self.checkPreview(status: http.statusCode, data: data)
            return data
        }
    }

    func toolpathSummary(job: String?, path: String?) async throws -> ToolpathSummary {
        try await toolpathCall(ToolpathRequest(job: job, path: path, wait: false))
    }

    func toolpathLayers(job: String?, path: String?, from: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        try await toolpathCall(ToolpathRequest(job: job, path: path, from: from, count: count, travel: travel ? true : nil,
                                               scalars: true, wait: false))
    }

    func toolpathLayerPart(job: String?, path: String?, from: Int, part: Int, count: Int, travel: Bool) async throws -> ToolpathWindow {
        try await toolpathCall(ToolpathRequest(job: job, path: path, from: from, count: count, travel: travel ? true : nil,
                                               scalars: true, wait: false, parts: true, part: part > 0 ? part : nil))
    }

    /// `wait: false` and `scalars: true` are ignored by a hub that predates them, which then answers exactly as before. A
    /// 202 is the hub still reading a big file: thrown as `ToolpathParsing` for the caller to ask again (`ToolpathPoll`).
    private func toolpathCall<T: Decodable>(_ request: ToolpathRequest) async throws -> T {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/preview/toolpaths", body: body, timeout: 120))
        if let parsing = ToolpathParsing.from(status: http.statusCode, data: data) { throw parsing }
        try Self.checkPreview(status: http.statusCode, data: data)
        return try HubCoding.decode(T.self, from: data)
    }

    func bedSize(printerId: String) async throws -> BedSize {
        try await get(BedSize.self, "/v1/printers/\(printerId)/bed")
    }

    /// The hub explains a 404 on the preview route in words ("no longer keeps the model behind this prepared file"),
    /// and the generic mapping would throw that away. 422 already carries `reason` and `fix`.
    static func checkPreview(status: Int, data: Data) throws {
        if status == 404 {
            struct Body: Decodable { var reason: String?; var fix: String? }
            if let b = try? HubCoding.makeDecoder().decode(Body.self, from: data), let r = b.reason, !r.isEmpty {
                throw HubError.unprocessable(PairingFailure(reason: r, fix: b.fix ?? ""))
            }
        }
        try check(status: status, data: data)
    }

    func inspectAdapt(path: String) async throws -> AdaptInspection {
        let body = try HubCoding.makeEncoder().encode(["path": path])
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/inspect", body: body, timeout: AskTimeouts.prepare))
        try check(data, http)
        return try HubCoding.decode(AdaptInspection.self, from: data)
    }

    func applyAdapt(_ request: AdaptApplyRequest) async throws -> AdaptJob {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/apply", body: body, timeout: AskTimeouts.prepare))
        try check(data, http)
        return try HubCoding.decode(AdaptJob.self, from: data)
    }

    func addCopies(_ request: CopiesRequest) async throws -> CopiesResult {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/copies", body: body, timeout: AskTimeouts.prepare))
        return try HubCoding.decode(CopiesResult.self, from: try Self.copiesResult(status: http.statusCode, data: data))
    }

    func copiesFit(_ request: FitsRequest) async throws -> FitsAnswer {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/fits", body: body, timeout: AskTimeouts.prepare))
        return try HubCoding.decode(FitsAnswer.self, from: try Self.fitsResult(status: http.statusCode, data: data))
    }

    func sizeTable(_ request: SizeTableRequest) async throws -> SizeTableAnswer {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/size-table", body: body, timeout: AskTimeouts.prepare))
        return try HubCoding.decode(SizeTableAnswer.self, from: try Self.fitsResult(status: http.statusCode, data: data))
    }

    func sizeEstimate(_ request: SizeEstimateRequest) async throws -> SizeEstimateAnswer {
        let body = try HubCoding.makeEncoder().encode(request)
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/size-estimate", body: body, timeout: AskTimeouts.prepare))
        return try HubCoding.decode(SizeEstimateAnswer.self, from: try Self.fitsResult(status: http.statusCode, data: data))
    }

    func sliceAdaptJob(id: String) async throws -> AdaptJob {
        let (data, http) = try await perform(makeRequest("POST", "/v1/adapt/jobs/\(id)/slice", body: Data("{}".utf8), timeout: AskTimeouts.prepare))
        try check(data, http)
        return try HubCoding.decode(AdaptJob.self, from: data)
    }

    func adaptJob(id: String) async throws -> AdaptJob {
        try await get(AdaptJob.self, "/v1/adapt/jobs/\(id)", timeout: AskTimeouts.prepare)
    }

    // MARK: Queue

    /// One call to a queue route. Every non-2xx answer becomes a `QueueFailure` carrying the hub's `reason` and `fix`,
    /// except 404 on the LIST (an older hub with no queue), which stays `HubError.notFound` so the screen can say so.
    private func queueCall(_ method: String, _ path: String, body: Data? = nil) async throws -> Data {
        let (data, http) = try await perform(makeRequest(method, path, body: body, timeout: 30))
        return try Self.queueResult(status: http.statusCode, data: data)
    }

    /// Shared with `RelayHubClient`.
    static func queueResult(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401, 403: throw HubError.unauthorized
        default:
            struct Words: Decodable {
                var reason: String?; var fix: String?; var preflight: Preflight?
                // The tray refusals' extra keys (`print_queue.start`, `bambu_mapping.check_and_map`).
                var needsTrayConfirmation: Bool?; var colourMismatch: Bool?; var filament: Int?; var slot: Int?
            }
            let w = try? HubCoding.makeDecoder().decode(Words.self, from: data)
            if status == 404, w?.reason == nil { throw HubError.notFound }
            throw QueueFailure(status: status,
                               reason: w?.reason ?? "The hub could not do that (error \(status)).",
                               fix: w?.fix ?? "",
                               preflight: w?.preflight,
                               needsTrayConfirmation: w?.needsTrayConfirmation == true,
                               colourMismatch: w?.colourMismatch == true,
                               filament: w?.filament, slot: w?.slot)
        }
    }

    func queue() async throws -> QueueSnapshot {
        try HubCoding.decode(QueueSnapshot.self, from: try await queueCall("GET", "/v1/queue"))
    }
    func queueCandidates() async throws -> [QueueCandidate] {
        try HubCoding.decode([QueueCandidate].self, from: try await queueCall("GET", "/v1/queue/candidates"))
    }
    func addToQueue(_ request: AddToQueueRequest) async throws -> QueueEntry {
        let body = try HubCoding.makeEncoder().encode(request)
        return try HubCoding.decode(QueueEntry.self, from: try await queueCall("POST", "/v1/queue", body: body))
    }
    func removeFromQueue(id: String) async throws {
        _ = try await queueCall("DELETE", "/v1/queue/\(id)")
    }
    func reorderQueue(_ order: [String]) async throws -> QueueSnapshot {
        let body = try HubCoding.makeEncoder().encode(QueueOrderRequest(order: order))
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueCall("PUT", "/v1/queue/order", body: body))
    }
    func startQueued(id: String, printerId: String?, sendAnyway: Bool) async throws -> QueueTransfer {
        let body = try HubCoding.makeEncoder().encode(QueueStartRequest(printer: printerId, sendAnyway: sendAnyway))
        return try HubCoding.decode(QueueTransfer.self, from: try await queueCall("POST", "/v1/queue/\(id)/start", body: body))
    }
    func queueTransfer(id: String) async throws -> QueueTransfer {
        try HubCoding.decode(QueueTransfer.self, from: try await queueCall("GET", "/v1/queue/\(id)/transfer"))
    }
    func queueTools(id: String, printerId: String) async throws -> FileTools {
        try await get(FileTools.self, "/v1/queue/\(id)/tools", query: [URLQueryItem(name: "printer", value: printerId)])
    }
    func printerTrays(printerId: String) async throws -> [LoadedTray] {
        try await get(LoadedTrays.self, "/v1/printers/\(printerId)/trays").trays
    }
    func startQueuedMapped(id: String, _ request: QueueStartRequest) async throws -> QueueTransfer {
        let body = try HubCoding.makeEncoder().encode(request)
        return try HubCoding.decode(QueueTransfer.self, from: try await queueCall("POST", "/v1/queue/\(id)/start", body: body))
    }

    // MARK: Named queues and lists
    //
    // The same wire code serves the direct and the relay client: both build (method, path, body) and decode the answer.
    func editQueueEntry(id: String, _ edit: QueueEntryEdit) async throws -> QueueSnapshot {
        let call = QueueRoutes.editEntry(id: id, edit)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(call))
    }
    func reorderQueue(_ order: [String], queueId: String) async throws -> QueueSnapshot {
        let call = QueueRoutes.reorder(order, queueId: queueId)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(call))
    }
    func createQueue(name: String, printers: QueueLinks) async throws -> QueueSnapshot {
        let call = QueueRoutes.createQueue(name: name, printers: printers)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(call))
    }
    func editQueue(id: String, name: String?, printers: QueueLinks?) async throws -> QueueSnapshot {
        let call = QueueRoutes.editQueue(id: id, name: name, printers: printers)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(call))
    }
    func deleteQueue(id: String, moveTo: String?) async throws -> QueueSnapshot {
        let call = QueueRoutes.deleteQueue(id: id, moveTo: moveTo)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(call))
    }
    func orderQueues(_ order: [String]) async throws -> QueueSnapshot {
        let call = QueueRoutes.orderQueues(order)
        return try HubCoding.decode(QueueSnapshot.self, from: try await queueRoute(call))
    }
    func lists() async throws -> ListsSnapshot { try await listCall(ListRoutes.all()) }
    func createList(name: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.create(name: name)) }
    func renameList(id: String, name: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.rename(id: id, name: name)) }
    func deleteList(id: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.delete(id: id)) }
    func orderLists(_ order: [String]) async throws -> ListsSnapshot { try await listCall(ListRoutes.order(order)) }
    func addToList(id: String, _ request: ListAddRequest) async throws -> ListsSnapshot { try await listCall(ListRoutes.add(id: id, request)) }
    func removeFromList(id: String, item: String) async throws -> ListsSnapshot { try await listCall(ListRoutes.remove(id: id, item: item)) }
    func moveListItem(id: String, item: String, to list: String) async throws -> ListsSnapshot {
        try await listCall(ListRoutes.move(id: id, item: item, to: list))
    }
    func orderListItems(id: String, _ order: [String]) async throws -> ListsSnapshot { try await listCall(ListRoutes.orderItems(id: id, order)) }
    private func queueRoute(_ call: HubCall) async throws -> Data {
        let (data, http) = try await perform(makeRequest(call.method, call.path, query: call.query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) },
                                                         body: call.body, timeout: 30))
        return try Self.queueResult(status: http.statusCode, data: data)
    }

    private func listCall(_ call: HubCall) async throws -> ListsSnapshot {
        let (data, http) = try await perform(makeRequest(call.method, call.path, query: call.query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) },
                                                         body: call.body, timeout: 30))
        return try HubCoding.decode(ListsSnapshot.self, from: try Self.listResult(status: http.statusCode, data: data))
    }

    /// Shared with `RelayHubClient`. A 404 with no words is a hub without the routes (`notFound`); a refusal with words
    /// (`reason`, `fix`) is the hub talking, and is kept as `ListFailure`. A 503 is a damaged `lists.json`: said, never "empty".
    static func listResult(status: Int, data: Data) throws -> Data {
        switch status {
        case 200..<300: return data
        case 401, 403: throw HubError.unauthorized
        default:
            struct Words: Decodable { var reason: String?; var fix: String? }
            let w = try? HubCoding.makeDecoder().decode(Words.self, from: data)
            if status == 404, w?.reason == nil { throw HubError.notFound }
            throw ListFailure(status: status, reason: w?.reason ?? "The hub could not do that (error \(status)).", fix: w?.fix ?? "")
        }
    }

    func gcodeInfo(path: String) async throws -> GcodeInfo {
        let (data, http) = try await perform(makeRequest("GET", "/v1/files/gcode",
                                                         query: [URLQueryItem(name: "path", value: path)], timeout: 30))
        return try HubCoding.decode(GcodeInfo.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }
    func gcodeCheck(path: String, printerId: String) async throws -> Preflight {
        // The check reads the whole file and asks the printer about itself: minutes are not unusual for 400 MB.
        let q = [URLQueryItem(name: "path", value: path), URLQueryItem(name: "printer", value: printerId)]
        let (data, http) = try await perform(makeRequest("GET", "/v1/files/gcode/check", query: q, timeout: 180))
        return try HubCoding.decode(Preflight.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }

    func printFiles(printerId: String, file: String, startedAt: Date?) async throws -> PrintFiles {
        // The first ask can make the hub start copying; the answer itself is quick.
        let (data, http) = try await perform(makeRequest("GET", "/v1/print-files",
                                                         query: PrintFilesQuery.items(printerId: printerId, file: file, startedAt: startedAt)
                                                             .map { URLQueryItem(name: $0.key, value: $0.value) }
                                                             .sorted { $0.name < $1.name }, timeout: 30))
        return try HubCoding.decode(PrintFiles.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }

    func printTimelapse(printId: String, retry: Bool) async throws -> PrintTimelapse {
        let (data, http) = try await perform(makeRequest("GET", "/v1/prints/\(PrintTimelapseWire.escaped(printId))/timelapse",
                                                         query: retry ? [URLQueryItem(name: "retry", value: "1")] : [], timeout: 20))
        return try HubCoding.decode(PrintTimelapse.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }

    func printFacts(printId: String) async throws -> PrintFacts {
        let (data, http) = try await perform(makeRequest("GET", "/v1/prints/\(PrintTimelapseWire.escaped(printId))/facts", timeout: 30))
        return try HubCoding.decode(PrintFacts.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }

    func downloadPrintTimelapse(printId: String) async throws -> URL {
        // Kept for the run of the app: asking twice for the same print costs nothing.
        let dest = PrintTimelapseWire.localFile(printId: printId)
        if PrintTimelapseWire.isUsable(dest) { return dest }
        var r = makeRequest("GET", "/v1/prints/\(PrintTimelapseWire.escaped(printId))/timelapse/video", timeout: 600)
        r.setValue("video/mp4", forHTTPHeaderField: "Accept")
        let tmp: URL, resp: URLResponse
        do { (tmp, resp) = try await session.download(for: r) }
        catch { throw HubError.wrapTransport(error) }
        guard let http = resp as? HTTPURLResponse else { throw HubError.transport("Not an HTTP response.") }
        guard (200..<300).contains(http.statusCode) else {
            let body = (try? Data(contentsOf: tmp)) ?? Data()
            try? FileManager.default.removeItem(at: tmp)
            _ = try FilesWire.result(status: http.statusCode, data: body)
            throw HubError.server(status: http.statusCode, message: "")
        }
        try PrintTimelapseWire.keep(tmp, as: dest)
        return dest
    }

    func printElsewhere(printerId: String, file: String, startedAt: Date?) async throws -> PrintElsewhere {
        // The hub reads the file's colours and every printer's heads, so this is slower than the file list.
        let (data, http) = try await perform(makeRequest("GET", "/v1/print-elsewhere",
                                                         query: PrintFilesQuery.items(printerId: printerId, file: file, startedAt: startedAt)
                                                             .map { URLQueryItem(name: $0.key, value: $0.value) }
                                                             .sorted { $0.name < $1.name }, timeout: 45))
        return try HubCoding.decode(PrintElsewhere.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }

    func plateLayout(printerId: String, file: String, startedAt: Date?) async throws -> PlateLayout {
        let (data, http) = try await perform(makeRequest("GET", "/v1/print-files/plate",
                                                         query: PrintFilesQuery.items(printerId: printerId, file: file, startedAt: startedAt)
                                                             .map { URLQueryItem(name: $0.key, value: $0.value) }
                                                             .sorted { $0.name < $1.name }, timeout: 30))
        return try HubCoding.decode(PlateLayout.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }

    func findOriginal(printerId: String, file: String, online: Bool) async throws -> FindOriginalResult {
        // The first search reads folders and two websites, politely, one at a time: up to about a minute.
        let body = try PrintFilesBody.findOriginal(printerId: printerId, file: file, online: online)
        let (data, http) = try await perform(makeRequest("POST", "/v1/print-files/find-original", body: body, timeout: 150))
        return try HubCoding.decode(FindOriginalResult.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }
    func linkPrintFile(printerId: String, file: String, path: String?, libraryId: String?, scale: Double?) async throws -> PrintFiles {
        let body = try PrintFilesBody.link(printerId: printerId, file: file, path: path, libraryId: libraryId, scale: scale)
        let (data, http) = try await perform(makeRequest("POST", "/v1/print-files/link", body: body, timeout: 30))
        return try HubCoding.decode(PrintFiles.self, from: try FilesWire.result(status: http.statusCode, data: data))
    }
    func gcodeSettings(path: String) async throws -> PrintSettingsRecord {
        let (data, http) = try await perform(makeRequest("GET", "/v1/files/gcode/settings",
                                                         query: [URLQueryItem(name: "path", value: path)], timeout: 30))
        return try PrintSettingsRecord.parse(try FilesWire.result(status: http.statusCode, data: data))
    }

    // MARK: Model sites, native

    /// 60 s ceiling asked for, raised to the floor by `clamped` like every call: the hub may be waiting on its one-at-a-time,
    /// one-second-apart courtesy queue for the site.
    private func sitesCall(_ method: String, _ path: String, query: [(String, String)] = [], body: Data? = nil) async throws -> Data {
        let (data, http) = try await perform(makeRequest(method, path, query: query.map { URLQueryItem(name: $0.0, value: $0.1) },
                                                         body: body, timeout: 60))
        return try SitesWire.result(status: http.statusCode, data: data)
    }
    private func cursorQuery(_ cursor: String?) -> [(String, String)] { cursor.map { [("cursor", $0)] } ?? [] }

    func sitesOverview() async throws -> SitesOverview {
        try HubCoding.decode(SitesOverview.self, from: try await sitesCall("GET", "/v1/sites"))
    }
    func siteHome(site: String) async throws -> SiteHome {
        try HubCoding.decode(SiteHome.self, from: try await sitesCall("GET", SitesWire.path(site, "/browse")))
    }
    func siteModels(site: String, query: SiteQuery) async throws -> SiteCardPage {
        try HubCoding.decode(SiteCardPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/models"), query: query.items))
    }
    func siteModel(site: String, id: String) async throws -> SiteModelPage {
        try HubCoding.decode(SiteModelPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/models/\(SitesWire.seg(id))")))
    }
    func siteFits(site: String, id: String) async throws -> SiteFits {
        try HubCoding.decode(SiteFits.self, from: try await sitesCall("GET", SitesWire.path(site, "/models/\(SitesWire.seg(id))/fits")))
    }
    func siteComments(site: String, id: String, cursor: String?) async throws -> SiteCommentPage {
        try HubCoding.decode(SiteCommentPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/models/\(SitesWire.seg(id))/comments"),
                                                                            query: cursorQuery(cursor)))
    }
    func siteDesigner(site: String, id: String, cursor: String?) async throws -> SiteDesignerPage {
        try HubCoding.decode(SiteDesignerPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/designers/\(SitesWire.seg(id))"),
                                                                             query: cursorQuery(cursor)))
    }
    func siteMine(site: String, kind: SiteMineKind, cursor: String?, collection: String?) async throws -> SiteCardPage {
        try HubCoding.decode(SiteCardPage.self, from: try await sitesCall("GET", SitesWire.path(site, "/mine/\(kind.rawValue)"),
                                                                         query: cursorQuery(cursor) + (collection.map { [("collection", $0)] } ?? [])))
    }
    func siteNormalise(site: String, kind: SiteNormaliseKind, payload: Data, context: Data) async throws -> Data {
        try await sitesCall("POST", SitesWire.path(site, "/normalise"),
                            body: try SitesWire.normaliseBody(kind: kind, payload: payload, context: context))
    }
    func siteRecent() async throws -> [SiteCard] {
        try HubCoding.decode(SiteCardPage.self, from: try await sitesCall("GET", "/v1/sites/recent")).items
    }
    func siteAdd(site: String, id: String, request: SiteAddRequest) async throws -> LibraryItem {
        // The hub downloads the file before it answers, so this one is given longer.
        let (data, http) = try await perform(makeRequest("POST", SitesWire.path(site, "/models/\(SitesWire.seg(id))/add"),
                                                         body: try JSONSerialization.data(withJSONObject: request.json), timeout: 600))
        return try SitesWire.addedItem(try SitesWire.result(status: http.statusCode, data: data))
    }
    func siteMeasure(site: String, id: String, request: SiteAddRequest) async throws -> SiteMeasured {
        // The hub may fetch the file from the site before it answers, so this one is given longer.
        let (data, http) = try await perform(makeRequest("POST", SitesWire.path(site, "/models/\(SitesWire.seg(id))/measure"),
                                                         body: try JSONSerialization.data(withJSONObject: request.json), timeout: 600))
        return try HubCoding.decode(SiteMeasured.self, from: try SitesWire.result(status: http.statusCode, data: data))
    }

    // MARK: Files on the Mac

    private func filesCall(_ path: String, query: [URLQueryItem] = []) async throws -> Data {
        let (data, http) = try await perform(makeRequest("GET", path, query: query, timeout: 30))
        return try FilesWire.result(status: http.statusCode, data: data)
    }

    func filePlaces() async throws -> [FilePlace] {
        try HubCoding.decode(FilePlacesResponse.self, from: try await filesCall("/v1/files/places")).places
    }
    func listFolder(path: String) async throws -> FileListing {
        try HubCoding.decode(FileListing.self, from: try await filesCall("/v1/files/list", query: [URLQueryItem(name: "path", value: path)]))
    }
    // MARK: The PrinterPilot folder

    private func folderCall(_ method: String, _ path: String, body: Data? = nil) async throws -> Data {
        let (data, http) = try await perform(makeRequest(method, path, body: body, timeout: 600))
        return try FilesWire.result(status: http.statusCode, data: data)
    }

    func openInFolder(path: String) async throws -> FolderOpenAnswer {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: nil))
        return try HubCoding.decode(FolderOpenAnswer.self, from: try await folderCall("POST", "/v1/folder/open", body: body))
    }
    func chooseForFile(path: String, choice: FolderChoice) async throws -> FolderChosen {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: choice.rawValue))
        return try HubCoding.decode(FolderChosen.self, from: try await folderCall("POST", "/v1/folder/choose", body: body))
    }
    func forgetFolderChoice(path: String) async throws {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: nil))
        _ = try await folderCall("POST", "/v1/folder/forget", body: body)
    }

    func modelPage(key: String) async throws -> ModelPageDoc? {
        let (data, http) = try await perform(makeRequest("GET", "/v1/model-page", query: [URLQueryItem(name: "key", value: key)]))
        return try ModelPageWire.doc(status: http.statusCode, data: data)
    }
    func saveModelPage(key: String, state: ModelPageState) async throws {
        let body = try HubCoding.makeEncoder().encode(ModelPagePut(key: key, state: state))
        _ = try await folderCall("PUT", "/v1/model-page", body: body)
    }
    func forgetModelPage(key: String) async throws {
        let (data, http) = try await perform(makeRequest("DELETE", "/v1/model-page", query: [URLQueryItem(name: "key", value: key)]))
        _ = try FilesWire.result(status: http.statusCode, data: data)
    }
    func recentFiles() async throws -> [RecentFile] {
        try HubCoding.decode(RecentFilesResponse.self, from: try await folderCall("GET", "/v1/folder/recents")).items
    }
    func folderFiles() async throws -> PilotFolder {
        try HubCoding.decode(PilotFolder.self, from: try await folderCall("GET", "/v1/folder/files"))
    }
    func saveFile(source: String, target: String) async throws -> FileSaved {
        let body = try HubCoding.makeEncoder().encode(FileSaveRequest(source: source, target: target, name: nil))
        return try HubCoding.decode(FileSaved.self, from: try await folderCall("POST", "/v1/folder/save", body: body))
    }
    func saveFileAs(source: String, name: String) async throws -> FileSaved {
        let body = try HubCoding.makeEncoder().encode(FileSaveRequest(source: source, target: nil, name: name))
        return try HubCoding.decode(FileSaved.self, from: try await folderCall("POST", "/v1/folder/save-as", body: body))
    }
    func renameFolderFile(path: String, to name: String) async throws -> FileRenamed {
        let body = try HubCoding.makeEncoder().encode(FileRenameRequest(path: path, name: name))
        return try HubCoding.decode(FileRenamed.self, from: try await folderCall("POST", "/v1/folder/rename", body: body))
    }
    func deleteFolderFile(path: String) async throws -> FileTrashed {
        let body = try HubCoding.makeEncoder().encode(FolderRequest(path: path, choice: nil))
        return try HubCoding.decode(FileTrashed.self, from: try await folderCall("POST", "/v1/folder/delete", body: body))
    }

    func downloadMacFile(path: String, name: String) async throws -> URL {
        var r = makeRequest("GET", "/v1/files/content", query: [URLQueryItem(name: "path", value: path)], timeout: 300)
        r.setValue("*/*", forHTTPHeaderField: "Accept")
        let tmp: URL, resp: URLResponse
        do { (tmp, resp) = try await session.download(for: r) }
        catch { throw HubError.wrapTransport(error) }
        guard let http = resp as? HTTPURLResponse else { throw HubError.transport("Not an HTTP response.") }
        guard (200..<300).contains(http.statusCode) else {
            let body = (try? Data(contentsOf: tmp)) ?? Data()
            try? FileManager.default.removeItem(at: tmp)
            _ = try FilesWire.result(status: http.statusCode, data: body)
            throw HubError.server(status: http.statusCode, message: "")
        }
        // Keep the real file name: Model I/O decides how to read it from the extension.
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-mac-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let dest = dir.appendingPathComponent((name as NSString).lastPathComponent)
        try FileManager.default.moveItem(at: tmp, to: dest)
        return dest
    }

    // MARK: Slicer

    private func slicerCall(_ method: String, _ path: String, query: [URLQueryItem] = [], body: Data? = nil,
                            timeout: TimeInterval = 30) async throws -> Data {
        let (data, http) = try await perform(makeRequest(method, path, query: query, body: body, timeout: timeout))
        return try SlicerWire.result(status: http.statusCode, data: data)
    }

    func slicerSchema() async throws -> SlicerSchema {
        try SlicerWire.schema(from: try await slicerCall("GET", "/v1/slicer/schema", timeout: 60))
    }
    func slicerPresets(printerId: String) async throws -> SlicerPresets {
        try SlicerWire.presets(from: try await slicerCall("GET", "/v1/slicer/presets", query: [URLQueryItem(name: "printer", value: printerId)]))
    }
    func slicerPresetValues(printerId: String, machine: String, process: String, filament: String) async throws -> SlicerPresetValues {
        try SlicerWire.presetValues(from: try await slicerCall(
            "GET", "/v1/slicer/preset",
            query: [URLQueryItem(name: "printer", value: printerId), URLQueryItem(name: "machine", value: machine),
                    URLQueryItem(name: "process", value: process), URLQueryItem(name: "filament", value: filament)],
            timeout: 90))
    }
    func startSlice(_ request: SliceRequest) async throws -> SlicerJob {
        try SlicerWire.job(from: try await slicerCall("POST", "/v1/slicer/slice", body: try request.body()))
    }
    func askSlice(_ request: SliceRequest) async throws -> AskSliceAnswer {
        try SlicerWire.askAnswer(from: try await slicerCall("POST", "/v1/ask/slice", body: try request.body(),
                                                            timeout: AskTimeouts.askSlice))
    }
    func sliceJob(id: String) async throws -> SlicerJob {
        try SlicerWire.job(from: try await slicerCall("GET", "/v1/slicer/jobs/\(id)"))
    }
    func cancelSlice(jobId: String) async throws {
        _ = try await slicerCall("POST", "/v1/slicer/jobs/\(jobId)/cancel")
    }
    func slicePlan(jobId: String) async throws -> SlicePlan {
        try SlicerWire.plan(from: try await slicerCall("GET", "/v1/slicer/jobs/\(jobId)/plan"))
    }
    func myPresets(printerId: String) async throws -> [MyPreset] {
        try SlicerWire.myPresets(from: try await slicerCall("GET", "/v1/slicer/my-presets", query: [URLQueryItem(name: "printer", value: printerId)]))
    }
    func createMyPreset(_ draft: MyPresetDraft) async throws -> MyPreset {
        try SlicerWire.myPresetReply(from: try await slicerCall("POST", "/v1/slicer/my-presets", body: try draft.body()))
    }
    func updateMyPreset(id: String, _ draft: MyPresetDraft) async throws -> MyPreset {
        try SlicerWire.myPresetReply(from: try await slicerCall("PUT", "/v1/slicer/my-presets/\(Self.pathSegment(id))", body: try draft.body()))
    }
    func deleteMyPreset(id: String) async throws {
        _ = try await slicerCall("DELETE", "/v1/slicer/my-presets/\(Self.pathSegment(id))")
    }
    /// A preset id inside a path: the hub makes them, but a slash or a space must never change which route is asked.
    static func pathSegment(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-_."))) ?? s
    }
    func sliceObjects(modelPath: String, plate: Int?, presets: SliceObjectsPresets?) async throws -> SliceObjects {
        try SlicerWire.sliceObjects(from: try await slicerCall("POST", "/v1/slicer/objects",
                                                               body: try sliceObjectsBody(modelPath, plate, presets),
                                                               timeout: 120))
    }
    func calibrations(printerId: String, filament: String?) async throws -> CalibrationList {
        var q = [URLQueryItem(name: "printer", value: printerId)]
        if let filament { q.append(URLQueryItem(name: "filament", value: filament)) }
        return try SlicerWire.calibrations(from: try await slicerCall("GET", "/v1/slicer/calibrations", query: q, timeout: 60))
    }
    func startCalibration(test: String, body: Data) async throws -> SlicerJob {
        let t = test.addingPercentEncoding(withAllowedCharacters: .alphanumerics.union(CharacterSet(charactersIn: "-_"))) ?? test
        return try SlicerWire.job(from: try await slicerCall("POST", "/v1/slicer/calibrations/\(t)", body: body, timeout: 120))
    }

    // MARK: The version check, the 2.5 preview, mixing, a preset from a spool, a logo's colours

    func slicerVersion() async throws -> SlicerVersionInfo {
        // This route WAITS for the version read (up to a few seconds on a PC that has to start OrcaSlicer to ask).
        try OrcaMixWire.version(from: try await slicerCall("GET", "/v1/slicer/version", timeout: 60))
    }
    func slicerVersion(printerId: String?) async throws -> SlicerVersionInfo {
        guard let p = printerId, !p.isEmpty else { return try await slicerVersion() }
        return try OrcaMixWire.version(from: try await slicerCall("GET", "/v1/slicer/version",
                                                                  query: [URLQueryItem(name: "printer", value: p)], timeout: 60))
    }
    func slicerPreviewSchema() async throws -> PreviewSchema {
        try OrcaMixWire.previewSchema(from: try await slicerCall("GET", "/v1/slicer/schema",
                                                                 query: [URLQueryItem(name: "orca", value: "preview")], timeout: 60))
    }
    func startCompare(_ request: SliceRequest) async throws -> CompareStatus {
        try OrcaMixWire.compare(from: try await slicerCall("POST", "/v1/slicer/compare", body: try request.body()))
    }
    func compareStatus(id: String) async throws -> CompareStatus {
        try OrcaMixWire.compare(from: try await slicerCall("GET", "/v1/slicer/compare/\(Self.pathSegment(id))"))
    }
    func mixSuggest(_ query: MixSuggestQuery) async throws -> MixSuggestAnswer {
        try OrcaMixWire.suggest(from: try await slicerCall("POST", "/v1/slicer/mix/suggest", body: try query.body()))
    }
    func mixEstimate(_ query: MixEstimateQuery) async throws -> MixEstimate {
        try OrcaMixWire.estimate(from: try await slicerCall("POST", "/v1/slicer/mix/estimate", body: try query.body(), timeout: 60))
    }
    func spoolmanSpools(printerId: String) async throws -> SpoolmanList {
        try OrcaMixWire.spoolman(from: try await slicerCall("GET", "/v1/printers/\(Self.pathSegment(printerId))/filament/spoolman"))
    }
    func presetFromSpool(printerId: String, spoolId: Int) async throws -> SpoolPresetResult {
        let body = try JSONSerialization.data(withJSONObject: ["printer": printerId, "spool_id": spoolId] as [String: Any])
        return try OrcaMixWire.spoolPreset(from: try await slicerCall("POST", "/v1/slicer/my-presets/from-spool", body: body, timeout: 60))
    }
    func filamentProfileSearch(query: String, printerId: String?, limit: Int) async throws -> FilamentProfileSearch {
        var q = [URLQueryItem(name: "q", value: query), URLQueryItem(name: "limit", value: String(limit))]
        if let printerId { q.append(URLQueryItem(name: "printer", value: printerId)) }
        return try OrcaMixWire.profileSearch(from: try await slicerCall("GET", "/v1/slicer/filament-profiles/search", query: q, timeout: 60))
    }
    func presetFromProfile(printerId: String, profile: String, vendor: String?) async throws -> ProfilePresetResult {
        var o: [String: Any] = ["printer": printerId, "profile": profile]
        if let vendor { o["vendor"] = vendor }
        return try OrcaMixWire.profilePreset(from: try await slicerCall("POST", "/v1/slicer/my-presets/from-profile",
                                                                       body: try JSONSerialization.data(withJSONObject: o), timeout: 60))
    }
    func logoColours(design: String, revision: String, printerId: String?) async throws -> LogoColours {
        let q = printerId.map { [URLQueryItem(name: "printer", value: $0)] } ?? []
        return try OrcaMixWire.logoColours(from: try await slicerCall(
            "GET", "/v1/cad/designs/\(Self.pathSegment(design))/revisions/\(Self.pathSegment(revision))/colours", query: q))
    }

    // MARK: AI helpers

    /// 30 s, because the probe makes a real call to the provider. A 422 carries the hub's own `reason` and `fix`
    /// (`check` turns it into `HubError.unprocessable`); a 404 is a hub that has no AI helpers.
    private func llmCall(_ method: String, _ path: String, body: Data? = nil, timeout: TimeInterval = 30) async throws -> Data {
        let (data, http) = try await perform(makeRequest(method, path, body: body, timeout: timeout))
        try check(data, http)
        return data
    }

    func llmProviders() async throws -> LLMProviderList {
        try HubCoding.decode(LLMProviderList.self, from: try await llmCall("GET", "/v1/llm/providers"))
    }
    func saveLLMProvider(id: String, _ save: LLMProviderSave) async throws -> LLMProviderInfo {
        let body = try HubCoding.makeEncoder().encode(save)
        return try HubCoding.decode(LLMProviderInfo.self, from: try await llmCall("PUT", "/v1/llm/providers/\(id)", body: body))
    }
    func removeLLMProvider(id: String) async throws {
        _ = try await llmCall("DELETE", "/v1/llm/providers/\(id)")
    }
    func probeLLMProvider(id: String) async throws -> LLMProbeResult {
        try HubCoding.decode(LLMProbeResult.self, from: try await llmCall("POST", "/v1/llm/probe/\(id)"))
    }
    func claudeAccounts() async throws -> ClaudeAccounts {
        try HubCoding.decode(ClaudeAccounts.self, from: try await llmCall("GET", "/v1/llm/claude/accounts"))
    }
    func startClaudeLogin(signIn: String?) async throws -> ClaudeLoginStart {
        let body = try JSONSerialization.data(withJSONObject: signIn.map { ["sign_in": $0] } ?? [:])
        return try HubCoding.decode(ClaudeLoginStart.self, from: try await llmCall("POST", "/v1/llm/claude/login/start", body: body))
    }
    func completeClaudeLogin(code: String) async throws -> ClaudeAccounts {
        let body = try JSONSerialization.data(withJSONObject: ["code": code])
        return try HubCoding.decode(ClaudeAccounts.self, from: try await llmCall("POST", "/v1/llm/claude/login/complete", body: body, timeout: 60))
    }
    func useClaudeSignIn(id: String) async throws -> ClaudeAccounts {
        let body = try JSONSerialization.data(withJSONObject: ["sign_in": id])
        return try HubCoding.decode(ClaudeAccounts.self, from: try await llmCall("POST", "/v1/llm/claude/use", body: body))
    }

    // MARK: Meshy

    private func meshyCall(_ method: String, _ path: String, body: Data? = nil, timeout: TimeInterval = 30) async throws -> Data {
        let (data, http) = try await perform(makeRequest(method, path, body: body, timeout: timeout))
        return try MeshyWire.result(status: http.statusCode, data: data)
    }

    func meshyKeyStored() async throws -> Bool {
        try MeshyWire.stored(from: try await meshyCall("GET", "/v1/meshy/key"))
    }
    func meshyJobsAvailable() async throws -> Bool? {
        try MeshyWire.available(from: try await meshyCall("GET", "/v1/meshy/jobs"))
    }
    func startMeshy(prompt: String, printerId: String?) async throws -> MeshyJob {
        var obj: [String: Any] = ["prompt": prompt]
        if let printerId { obj["printer"] = printerId }
        let body = try JSONSerialization.data(withJSONObject: obj)
        return try HubCoding.decode(MeshyJob.self, from: try await meshyCall("POST", "/v1/meshy/generate", body: body))
    }
    func meshyJob(id: String) async throws -> MeshyJob {
        try HubCoding.decode(MeshyJob.self, from: try await meshyCall("GET", "/v1/meshy/jobs/\(id)"))
    }
    func meshyJobs() async throws -> [MeshyJob] {
        struct Body: Decodable { var jobs: [MeshyJob] }
        return try HubCoding.decode(Body.self, from: try await meshyCall("GET", "/v1/meshy/jobs")).jobs
    }
}

// MARK: - MJPEG over a delegate-based data task

enum MJPEGLoader {
    /// ONLY THE NEWEST FRAME WAITS (review A4). The stream used to buffer without limit, so a reader that fell behind
    /// (a slow decode, a busy main thread) worked through a growing backlog of old pictures: the camera screen got
    /// slower the longer it was open and the picture fell further behind. A live camera only ever wants the latest
    /// picture, so anything older than the newest unread frame is dropped. Pinned by `CameraFrameBacklogTests`.
    static let bufferingPolicy: AsyncThrowingStream<Data, Error>.Continuation.BufferingPolicy = .bufferingNewest(1)

    static func frames(request: URLRequest, configuration: URLSessionConfiguration = .ephemeral) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream(bufferingPolicy: bufferingPolicy) { continuation in
            let delegate = Delegate(continuation: continuation)
            let session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: nil)
            let task = session.dataTask(with: request)
            continuation.onTermination = { _ in
                task.cancel()
                session.invalidateAndCancel()
            }
            task.resume()
        }
    }

    private final class Delegate: NSObject, URLSessionDataDelegate {
        let continuation: AsyncThrowingStream<Data, Error>.Continuation
        var splitter = JPEGFrameSplitter()
        /// Set when the hub refuses the stream; its explanation arrives as the body, so keep it.
        var failureStatus: Int?
        var failureBody = Data()
        init(continuation: AsyncThrowingStream<Data, Error>.Continuation) { self.continuation = continuation }

        func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            HubTLS.shared.urlSession(session, didReceive: challenge, completionHandler: completionHandler)
        }
        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
                        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
            if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                failureStatus = http.statusCode
                completionHandler(.allow)
            } else {
                completionHandler(.allow)
            }
        }
        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
            if failureStatus != nil { failureBody.append(data); return }
            for f in splitter.feed(data) { continuation.yield(f) }
        }
        func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
            if let status = failureStatus {
                continuation.finish(throwing: HTTPHubClient.cameraFailure(status: status, data: failureBody))
            } else if let error { continuation.finish(throwing: error) } else { continuation.finish() }
        }
    }
}


extension HubAPI {
    /// A hub with no full-detail route (a mock, a test stub, an older client): nothing more to show than `previewModel` gave.
    func previewModelFull(path: String?, adaptJob: String?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? { nil }
    /// A hub client with no plate route (a mock, a test stub): the whole file, and no full detail of one plate.
    func previewModel(path: String?, adaptJob: String?, plate: Int?) async throws -> ModelPreview3MF {
        try await previewModel(path: path, adaptJob: adaptJob)
    }
    func previewModelFull(path: String?, adaptJob: String?, plate: Int?, progress: @escaping @Sendable (Double) -> Void) async throws -> ModelPreview3MF? {
        (plate ?? PreviewModelRequest.openingPlate) == PreviewModelRequest.openingPlate
            ? try await previewModelFull(path: path, adaptJob: adaptJob, progress: progress) : nil
    }
}


extension HubAPI {
    /// Default for the hubs that have no plate state (test doubles, an old build): the hub answers "not found".
    func plateCleared(printerId: String) async throws { throw HubError.notFound }
}


/// THE WIRE SHAPE OF THE LOCK-SCREEN CARD'S CHANNEL ROUTES, shared by the home-network and relay clients so the two
/// cannot drift. Server side: `register_live_activity_start_token`, `live_activity_channel` and
/// `live_activity_channel_card` in `hub/printerpilot_hub/server.py`.
enum LiveActivityChannelWire {
    /// `reports_channel_cards`: this app tells the hub when a card is listening on its channel, so the hub may restart
    /// a card that never reports in. An older app does not say so, and is never restarted on silence.
    static func startTokenBody(_ token: String, device: String) -> [String: Any] {
        ["token": token, "device": device, "apns_environment": PushRegistrar.apnsEnvironment,
         "reports_channel_cards": true]
    }

    static func channelBody() -> [String: Any] { ["apns_environment": PushRegistrar.apnsEnvironment] }

    static func cardBody(_ channelId: String, startedAt: Date?) -> [String: Any] {
        var body: [String: Any] = ["channel_id": channelId, "apns_environment": PushRegistrar.apnsEnvironment]
        if let startedAt { body["started_at"] = startedAt.timeIntervalSince1970 }
        return body
    }

    /// The channel id, or nil when the hub has none (it answers `channel_id: null`) or the body is not readable.
    static func channel(from data: Data) -> String? {
        guard let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let id = obj["channel_id"] as? String, !id.isEmpty else { return nil }
        return id
    }

    static func accepted(_ data: Data) -> Bool {
        ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["ok"] as? Bool ?? false
    }
}
