import Foundation
import UIKit

/// Deterministic in-process hub: five printers (printing, paused, error, idle, offline),
/// recordings with flags, a discovery list, a catalogue, and the same state-bound command
/// rules as the real hub (409 on state mismatch, 428 + token for anything off the
/// mid-print allowlist). Used by the simulator build, previews, and tests.
actor MockHub: HubAPI {
    nonisolated var isMock: Bool { true }

    var db: [Printer]   // internal, not private: MockHubQueue.swift reads and updates printer state
    private var recordingsByPrinter: [String: [Recording]]
    private var tokens: [String: PendingToken] = [:]
    private var tokenCounter = 0
    let now: Date   // internal: MockHubLedger.swift lines its attempts up with the recordings
    nonisolated let ticking: Bool
    /// Every command that reached the "sent" state, for tests.
    private(set) var sentLog: [(printerId: String, command: CommandRequest)] = []
    private(set) var pairedCredentials: [String: [String: String]] = [:]
    private var fileToolsOverride: FileTools?
    private var pictureOverrides: [String: HubPicture] = [:]
    private var printsOverride: [String: [PrintRun]] = [:]
    /// The open model pages (MockHubModelPage.swift), by key, kept the way the hub keeps them: as the JSON it was sent.
    var modelPages: [String: Data] = [:]
    /// Every model-page PUT, in order, for tests.
    var modelPagePuts: [String] = []
    var modelPagesAvailable = true
    // The print queue (MockHubQueue.swift). Stored here because an extension cannot hold state.
    var queueEntries: [QueueEntry] = []
    var queueCandidatesList: [QueueCandidate] = []
    var queueTransfers: [String: QueueTransfer] = [:]
    var queueTransferPolls: [String: Int] = [:]
    var queueAvailable = true
    /// Named queues and lists (MockHubQueue.swift, MockHubLists.swift).
    var mockQueues: [QueueInfo] = []
    var mockLists: [PrintList] = []
    var listsAvailable = true
    /// Named queues are SHOWN (queues + forecast in the snapshot) only for the rich demo. The plain mock answers like a hub from before
    /// named queues, so every older screen test sees the screen it was written against; the internal queues still drive `ready`.
    var showsNamedQueues = false
    /// Every call that reached `startQueued`, so a test can prove nothing but a tap starts a print.
    var startCalls: [String] = []
    // The tray-mapped start (MockHubQueue.swift). TEST SEAMS ONLY: the default mock has no tray-mapped printer, so every
    // queue start reads "no mapping needed" and behaves exactly as before.
    var queueToolsOverride: [String: FileTools] = [:]
    var traysOverride: [String: [LoadedTray]] = [:]
    var queueToolsCalls: [String] = []
    var mappedStartCalls: [(id: String, request: QueueStartRequest)] = []
    /// Refusals the next mapped starts answer with, first first. Empty: the mapped start goes through.
    var mappedStartRefusals: [QueueFailure] = []
    /// A refusal the next PLAIN start answers with (e.g. `needs_tray_confirmation`), then cleared.
    var plainStartRefusal: QueueFailure?
    /// TEST SEAM: the slicer engine the presets answer names, by printer (nil = Orca, as for every mock printer).
    var slicerEngineOverride: [String: String] = [:]
    /// Entries a prepared file took the place of (`replaces`), for tests.
    var replacedLog: [String] = []
    // The usable-parts answers given through `setUsableParts` (MockHubLedger.swift), applied to `ledgerAttempts`.
    var usableAnswers: [String: (usable: Int, attempted: Int)] = [:]
    // "How was the print?" (MockHubHowWasIt.swift). Stored here because an extension cannot hold state.
    var printAsksOpen: [PrintAsk] = []
    var printAsksSeeded = false
    // The assistant's notes (MockHubMemory.swift). Stored here because an extension cannot hold state.
    var memoryNotes: [ChatMemoryNote] = []
    var memorySeeded = false
    // Model work (MockHubModelWork.swift). Stored here because an extension cannot hold state.
    var modelWorkReports: [String: ModelReport] = [:]
    var modelInspectCalls: [String] = []
    var modelEditRequests: [ModelEditRequest] = []
    var modelEditError: HubError?
    var modelMeasureRequests: [ModelMeasureRequest] = []
    var modelFromStepRequests: [String] = []
    // Cut into / add onto a mesh (MockHubMeshCombine.swift).
    var meshCombineRequests: [MeshCombineRequest] = []
    var meshCombineError: HubError?
    // Fuse loose pieces (MockHubFuse.swift). Stored here because an extension cannot hold state.
    var fuseInspectCalls: [String] = []
    var fuseApplyRequests: [(path: String, slice: SliceRequest?)] = []
    var fuseInspectOverride: FuseInspection?
    var fuseApplyOverride: FuseResult?
    var fuseError: HubError?
    var printAnswers: [(key: String, rating: String, note: String?)] = []
    /// `dismissOlderAsks` calls received, and whether to answer them like a hub that predates the route.
    var dismissOlderCalls: [Int] = []
    var dismissOlderUnavailable = false
    var printPhotos: [String: Int] = [:]
    var diagnosisCalls: [String] = []
    var printAnswerError: Error?
    var printPhotoError: Error?
    var diagnosisError: Error?
    // Filament reels (the extension at the end of this file). Stored here because an extension cannot hold state.
    var filamentAvailable = true
    var filamentByPrinter: [String: PrinterFilament] = [:]
    // Browsing the Mac's folders (MockHubFiles.swift). Stored here because an extension cannot hold state.
    var filesAvailable = true
    var fileListCalls: [String] = []
    // The PrinterPilot folder (MockHubFiles.swift). Stored here because an extension cannot hold state.
    var foldersAvailable = true
    /// origin path -> (answer, where the file lives now): the hub's remembered answers.
    var folderAnswers: [String: (choice: FolderChoice, path: String)] = [:]
    var folderRecentPaths: [String] = []
    var folderOpenCalls: [String] = []
    var folderChooseCalls: [(path: String, choice: FolderChoice)] = []
    var folderForgotten: [String] = []
    /// Set to make the next choose fail, for the sheet that must say the original is untouched.
    var folderChooseFails: FilesFailure?
    /// Set to make the next choose report a name clash, for the sheet that must say nothing was replaced.
    var folderChooseRenames = false
    /// Files saved into the mock's folder during this run, so a Save As turns up in the next listing exactly as
    /// it does on a real hub.
    var folderSaved: [PilotFile] = []
    var folderSaveCalls: [(source: String, target: String)] = []
    var folderSaveAsCalls: [(source: String, name: String)] = []
    // Model sites, native (MockHubSites.swift). Stored here because an extension cannot hold state.
    var siteRecentCards: [SiteCard] = []
    var siteModelsCalls: [(site: String, query: SiteQuery)] = []
    var siteModelCalls: [(site: String, id: String)] = []
    var siteAddCalls: [(site: String, id: String, request: SiteAddRequest)] = []
    var siteMeasureCalls: [(site: String, id: String, request: SiteAddRequest)] = []
    /// Answer `measure` with a 422 (nothing measurable), as the hub does for a model that is too large or has several plates.
    var siteMeasureRefuses = false
    var siteNormaliseCalls: [(site: String, kind: SiteNormaliseKind, payload: Data, context: [String: Any])] = []
    /// Answer listings with `409 fetch_via_client` carrying the page's `offset` in its context, as MakerWorld's do.
    var siteListViaClient = false
    /// Answer every site route like a hub older than them (404).
    var sitesUnavailable = false
    /// Answer model pages with `409 fetch_via_client`, which is what the hub does when it has no cleared browser.
    var siteModelViaClient = false
    /// Answer every site route as the site being backed off (503 with a fallback page).
    var siteBackedOff = false
    /// Answer every site route as a hub that cannot be reached (the offline case).
    var siteHubDown = false
    /// Set to make the next folder listing fail, for the screen that must say why rather than show nothing.
    var folderFilesFails: FilesFailure?
    /// Renames and deletes made during this run, so the NEXT listing has really changed. A mock whose list came
    /// back the same would let a test of either pass against a screen that only redrew itself.
    /// Keyed on the file's ORIGINAL fixture path, so renaming the same file twice still resolves.
    var folderRenames: [String: String] = [:]
    var folderDeletedPaths: Set<String> = []
    /// Every rename and delete the mock was asked for, in order, so a test can prove the phone TOLD the Mac.
    var folderRenameCalls: [(path: String, name: String)] = []
    var folderDeleteCalls: [String] = []
    /// Set to make the next rename or delete fail, for the screen that must put the row back and say why.
    var folderEditFails: Error?
    // The slicer (MockHubSlicer.swift). Stored here because an extension cannot hold state.
    var slicerMode: MockSlicer.Mode = .normal
    var sliceJobs: [String: (request: SliceRequest, polls: Int)] = [:]
    /// Every slice request the mock received, so tests can pin exactly what the app asked for.
    var sliceCalls: [SliceRequest] = []
    /// Every slice the app cancelled (`POST /v1/slicer/jobs/{id}/cancel`), in order.
    var sliceCancels: [String] = []
    /// Scripted answers to `askSlice`, in order (the hub's JSON shape). Empty means the canned one.
    var askSliceAnswers: [Data] = []
    var askCalls: [SliceRequest] = []
    /// His saved slicer presets (MockHubSlicer.swift), kept in memory as the hub keeps them in a file.
    var myPresetStore: [MyPreset] = []
    /// Every calibration the mock was asked to slice: the test and the body as sent.
    var calibrationCalls: [(test: String, body: [String: Any])] = []
    // The OrcaSlicer version check, the 2.5 preview, mixing, Spoolman and logo colours (MockHubOrcaMix.swift).
    /// What the version check says: true (they match), false (every slice refused) or nil (could not tell).
    var orcaMatches: Bool? = true
    /// The 2.5 preview flag, ON in the demo so every new screen can be seen offline. Off = today's hub with the flag off.
    var orcaPreviewOn = true
    /// Whether the demo hub can mix colours (`can_mix`); false = set back to OrcaSlicer 2.4.2.
    var mockCanMix = true
    /// Whether the demo hub can compare (`can_compare`): true = the other OrcaSlicer (2.4.2) is installed beside 2.5.1. nil = a hub
    /// older than the field (sends no `can_compare` at all).
    var mockCanCompare: Bool? = true
    /// Whether Bambu Studio is installed on the demo Mac: what a Bambu Studio printer's (the H3C's) `can_mix` follows.
    var mockBambuStudioInstalled = true
    /// The printer each `GET /v1/slicer/version` was asked for (nil = hub-wide), in order.
    var versionAskedFor: [String?] = []
    /// A hub older than the version route: `GET /v1/slicer/version` 404s.
    var orcaVersionUnavailable = false
    var compares: [String: (request: SliceRequest, polls: Int)] = [:]
    var compareCalls: [SliceRequest] = []
    var mixSuggestCalls: [MixSuggestQuery] = []
    var mixEstimateCalls: [MixEstimateQuery] = []
    /// The printers the demo pretends run Spoolman.
    var spoolmanPrinters: Set<String> = ["sv08-max"]
    var spoolPresetCalls: [(printer: String, spool: Int)] = []
    var logoColourCalls: [(design: String, revision: String, printer: String?)] = []
    /// The filament profile finder (hub). Off = a hub older than the route (404), and the screen hides it.
    var profileFinderAvailable = true
    var profileSearchCalls: [String] = []
    // The AI helpers (MockHubLLM.swift). Stored here because an extension cannot hold state.
    var llmEntries: [LLMProviderInfo] = MockHub.fixtureLLM
    var llmAvailable = true
    // Claude sign-ins (MockHubLLM.swift): the standard one is signed out and a separate one is in use, which is the
    // real shape on the Mac this was built for and the one that must be called out in words.
    var claudeSignIns: [ClaudeSignIn] = MockHub.fixtureClaudeSignIns
    var claudeLoginPending: String?
    // Meshy (MockHubMeshy.swift). Stored here because an extension cannot hold state. The mock never holds the key itself,
    // only whether the hub has one, and that is set on the hub (`setMeshyKeyStored`, `--mockhub-meshy-key`), never by the phone.
    var meshyAvailable = true
    var meshyKeyIsStored = false
    var meshyReportsAvailable = true
    var meshyJobList: [MeshyJob] = []
    var meshyPolls: [String: Int] = [:]
    /// Every prompt the app asked to make, so a test can pin that nothing was sent twice or without a key.
    var meshyStarted: [String] = []
    /// `--mockhub-hang`: the hub never answers the screens' first questions (printers, Library, queue), so a
    /// loading state can be put on screen and photographed. Every earlier screenshot was of a loaded screen,
    /// which is why the loading screen's problems were not seen.
    nonisolated let hangsForever: Bool

    struct PendingToken {
        var printerId: String
        var action: String
        var args: [String: JSONValue]
        var state: PrinterState
    }

    /// - Parameter onlyFirstPrinter: trim the fixture to ONE printer, so the
    ///   single-printer collapse (`PrintersView`: the tab becomes that printer's
    ///   page) is testable. The five-printer fixture made that path the one
    ///   configuration never exercised, and one printer is what most customers
    ///   actually have.
    /// - Parameter libraryFailsOnce: throw on the FIRST `library()` call and succeed after,
    ///   which is what a hub being restarted looks like from the phone. It is how the
    ///   "a failed load must not latch" behaviour is tested.
    /// - Parameter libraryUnavailable: make `library()` throw, as EVERY real hub
    ///   does today because none implements `/v1/library` yet. Without this the
    ///   mock only ever exercised the happy path, and the screen a real customer
    ///   would actually see went untested — which is how it came to claim their
    ///   Library was empty when it had never managed to ask.
    /// - Parameter downCameras: printer ids whose camera the hub reports as not answering, exactly
    ///   as the real hub does when a printer's camera service is switched off (a 503 with a
    ///   `reason` and a `fix`). Lets the "dead camera" screen be seen and tested.
    init(now: Date = Date(), ticking: Bool = true, onlyFirstPrinter: Bool = false,
         libraryUnavailable: Bool = false, libraryFailsOnce: Bool = false,
         adaptUnavailable: Bool = false, importUnavailable: Bool = false,
         importFailsOnce: Bool = false, adaptMode: MockAdapt.Mode = .normal,
         queueUnavailable: Bool = false, downCameras: Set<String> = [], hangsForever: Bool = false,
         slicerMode: MockSlicer.Mode = .normal, skippedObjects: Bool = false, fleetPrinting: Int? = nil,
         plateObjects: Int = 0,
         listsUnavailable: Bool = false, richQueues: Bool = false, meshyKeyStored: Bool = false,
         u1Finished: Bool = false) {
        self.meshyKeyIsStored = meshyKeyStored
        self.plateObjects = plateObjects
        self.hangsForever = hangsForever
        self.slicerMode = slicerMode
        self.adaptMode = adaptMode
        self.libraryUnavailable = libraryUnavailable
        self.libraryFailsOnce = libraryFailsOnce
        self.adaptUnavailable = adaptUnavailable
        self.importUnavailable = importUnavailable
        self.importShouldFailOnce = importFailsOnce
        self.downCameras = downCameras
        // whole seconds, so fixtures survive an ISO-8601 round trip exactly
        let base = Date(timeIntervalSince1970: floor(now.timeIntervalSince1970))
        self.now = base
        self.ticking = ticking
        let all = MockHub.fixturePrinters(now: base)
        var shown = onlyFirstPrinter ? Array(all.prefix(1)) : all
        if let n = fleetPrinting { shown = MockHub.fleetFixture(count: n, now: base, template: all[0]) }
        if skippedObjects, let i = shown.firstIndex(where: { $0.id == "sv08-max" }) {
            // The user's print: 75 nightlight, 7 skipped. The hub only words the note this way when its own pace estimate is
            // the one on show, so the mock switches the method to "pace" to match.
            shown[i].job?.etaMethod = "pace"
            shown[i].job?.objects = .init(total: 75, skipped: 7,
                                              skippedNames: [3, 8, 11, 20, 41, 52, 74].map { "owl_arm_ID_\($0)_copy_0" }, current: nil)
            shown[i].job?.etaNote = "7 of 75 objects skipped, finish time adjusted"
        }
        self.db = shown
        self.recordingsByPrinter = MockHub.fixtureRecordings(now: base)
        // `--mockhub-u1-finished` (UI-test seam): the user's case, the U1 idle after its print finished, so the printer page's camera
        // card shows the last picture of that print (`LastPrintShot`).
        if u1Finished, let i = db.firstIndex(where: { $0.id == "u1" }), var rec = recordingsByPrinter["u1"]?.first {
            db[i].state = .complete
            rec.endedAt = base
            rec.outcome = "complete"
            recordingsByPrinter["u1"]?[0] = rec
        }
        self.queueEntries = MockHub.fixtureQueue(now: base, rich: richQueues)
        self.queueCandidatesList = MockHub.fixtureQueueCandidates
        self.queueAvailable = !queueUnavailable
        self.mockQueues = MockHub.fixtureQueues(rich: richQueues)
        self.mockLists = MockHub.fixtureLists(rich: richQueues)
        self.listsAvailable = !listsUnavailable
        self.showsNamedQueues = richQueues
    }

    /// UI-TEST AND SCREENSHOT SEAM, nothing a customer reaches: `--mockhub-fleet=N` replaces the fixture with N printers
    /// that are ALL printing, so the lock-screen Live Activity can be seen with three printers and with eight. The user's
    /// three come first, with the figures his lock screen showed that night.
    static func fleetFixture(count: Int, now: Date, template: Printer) -> [Printer] {
        let rows: [(id: String, name: String, file: String, progress: Double, eta: TimeInterval, conf: String)] = [
            ("bambu-a1", "Bambu A1", "Sample Gear Cube - Print In Place", 0.19, 7_080, "0.5"),
            ("snapmaker-u1", "Snapmaker U1", "Macaroon_fidget-U1-9up.gcode", 0.76, 42_360, "0.5"),
            ("sv08-max", "SV08 Max", "16x_Wyverns_60pct_SV08Max.gcode", 0.06, 145_800, "0.5"),
            ("k1-max", "Creality K1 Max", "cable_clips_x24.gcode", 0.42, 12_000, "high"),
            ("mk4s", "Prusa MK4S", "benchy.gcode", 0.88, 1_500, "high"),
            ("x1c", "Bambu X1C", "lamp_shade.3mf", 0.33, 24_000, "0.5"),
            ("a1-mini", "Bambu A1 mini", "keychain.3mf", 0.51, 3_300, "high"),
            ("q1-pro", "Qidi Q1 Pro", "helmet_left.gcode", 0.05, 180_000, "0.5"),
        ]
        return rows.prefix(max(0, min(count, rows.count))).map { r in
            var p = template
            p.id = r.id
            p.name = r.name
            p.colour = "#3D9BFF"
            p.state = .printing
            p.online = true
            p.alerts = []
            p.job?.file = r.file
            p.job?.progress = r.progress
            p.job?.etaAt = now.addingTimeInterval(r.eta)
            p.job?.remainingS = r.eta
            p.job?.etaConfidence = FlexString(r.conf)
            p.job?.etaStr = Format.weekdayTime(now.addingTimeInterval(r.eta))
            return p
        }
    }

    // MARK: Printers

    /// Waits until the task is cancelled. Used by `--mockhub-hang` so the spinner stays up.
    func hangIfAsked() async throws {
        guard hangsForever else { return }
        while true { try await Task.sleep(nanoseconds: 3_600_000_000_000) }
    }

    /// A test can make the next `printers()` calls fail the way an unreachable Mac does, and later let them succeed.
    var printersFailure: HubError?
    /// False makes `overview()` answer 404 like a hub that predates it (the app then works "Needs you" out itself).
    var overviewAvailable = true
    /// When set, `overview()` answers exactly this (a captured or hub-built payload), so a screen that re-reads it keeps what the render was given.
    var overviewOverride: HubOverview?
    func setOverviewOverride(_ o: HubOverview?) { overviewOverride = o }
    func setOverviewAvailable(_ on: Bool) { overviewAvailable = on }
    /// Ids passed to `clearAlert`, in order, for tests.
    var clearedAlertIds: [String] = []
    var restoredAlertIds: [String] = []
    /// Printers whose "Try the controls again" was asked for, in order.
    var retriedControls: [String] = []
    func setPrintersFailure(_ e: HubError?) { printersFailure = e }

    func printers() async throws -> [Printer] {
        try await hangIfAsked()
        if let printersFailure { throw printersFailure }
        return db
    }

    func setPrinterOrder(_ ids: [String]) async throws -> [String] {
        try await hangIfAsked()
        if let printersFailure { throw printersFailure }
        let named = ids.compactMap { id in db.first { $0.id == id } }
        let seen = Set(named.map(\.id))
        db = named.reduce(into: [Printer]()) { acc, p in if !acc.contains(where: { $0.id == p.id }) { acc.append(p) } }
            + db.filter { !seen.contains($0.id) }
        return db.map(\.id)
    }

    func printer(id: String) async throws -> Printer {
        guard let p = db.first(where: { $0.id == id }) else { throw HubError.notFound }
        return p
    }

    nonisolated func stream(printerId: String) -> AsyncThrowingStream<Data, Error> {
        AsyncThrowingStream { continuation in
            let task = Task { [weak self] in
                guard let self else { continuation.finish(); return }
                guard self.ticking else { return }  // quiet stream: stays open, sends nothing
                var n = 0
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 2_000_000_000)
                    n += 1
                    if let payload = await self.tick(printerId: printerId, n: n) { continuation.yield(payload) }
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private func tick(printerId: String, n: Int) -> Data? {
        guard let i = db.firstIndex(where: { $0.id == printerId }),
              db[i].state == .printing, var job = db[i].job, let total = job.totalLayers else { return nil }
        job.progress = min(0.99, job.progress + 0.0004)
        job.layer = min(total, Int(Double(total) * job.progress))
        db[i].job = job
        let wobble = Double(n % 3)
        let payload: [String: Any] = [
            "job": ["progress": job.progress, "layer": job.layer ?? 0],
            "temps": ["nozzles": [["id": "0", "current": 249.0 + wobble * 0.4, "target": 250.0]]],
        ]
        return try? JSONSerialization.data(withJSONObject: payload)
    }

    // MARK: Pairing

    func discover() async throws -> [DiscoveredPrinter] {
        try? await Task.sleep(nanoseconds: 600_000_000)
        return [
            DiscoveredPrinter(family: .bambu, brand: "Bambu Lab", model: "P1S", shape: .corexy_enclosed,
                              host: "192.0.2.41", serial: "01P00A000000042", nameHint: "P1S-0042", alreadyPaired: false),
            DiscoveredPrinter(family: .prusalink, brand: "Prusa", model: "Core One", shape: .corexy_enclosed,
                              host: "192.0.2.57", serial: nil, nameHint: "prusa-core-one", alreadyPaired: false),
            DiscoveredPrinter(family: .moonraker, brand: "Sovol", model: "SV08 Max", shape: .corexy_enclosed,
                              host: "192.0.2.108", serial: nil, nameHint: "sv08-max", alreadyPaired: true),
        ]
    }

    func catalogue() async throws -> Catalogue { MockHub.fixtureCatalogue }

    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer {
        try? await Task.sleep(nanoseconds: 500_000_000)
        if request.family == .bambu, request.credentials["access_code"] == "00000000" {
            throw HubError.unprocessable(PairingFailure(
                reason: "The printer refused that access code.",
                fix: "On the printer open Settings, then Network, and read the 8-character access code again."))
        }
        let id = MockHub.slug(request.name) + "-" + String(db.count + 1)
        let tier: CapabilityTier = {
            switch request.family {
            case .moonraker, .prusalink, .octoprint: return .full
            case .bambu: return .control
            default: return .watch
            }
        }()
        // MATCHED TO WHAT THE REAL DRIVERS DECLARE. This used to give `files` only at Full tier, so a
        // mock Bambu claimed it had no file list -- while the real A1 answers /files with its actual
        // contents. A fake that refuses what the device accepts hides a working feature; a fake that
        // accepts what the device refuses ships a broken one. Both are the same mistake.
        var caps = ["status", "camera"]
        if tier != .watch { caps += ["files", "pause", "resume", "stop", "speed", "fans", "temps", "light"] }
        if tier == .full { caps += ["start", "calibrate", "gcode_console", "jog", "extrude",
                                    "bed_mesh", "macros", "skip_objects"] }
        let p = Printer(
            id: id, name: request.name, colour: request.colour, family: request.family,
            brand: request.family == .bambu ? "Bambu Lab" : "Unknown", model: request.credentials["model"] ?? "",
            shape: .corexy_enclosed, tier: tier, online: true, state: .idle,
            temps: .init(nozzles: [.init(id: FlexString("0"), current: 24, target: 0)], bed: .init(current: 23, target: 0), chamber: nil),
            cameras: [.init(id: id + "-cam", name: request.name, liveUrl: "mock://live/\(id)", snapshotUrl: "mock://snapshot/\(id)")],
            capabilities: caps)
        db.append(p)
        pairedCredentials[id] = request.credentials
        return p
    }

    /// Lets pairing tests/previews build a printer with the model the user actually picked.
    func addPrinterWithModel(_ request: AddPrinterRequest, brand: String, model: String, shape: PrinterShape) async throws -> Printer {
        var p = try await addPrinter(request)
        if let i = db.firstIndex(where: { $0.id == p.id }) {
            db[i].brand = brand; db[i].model = model; db[i].shape = shape
            p = db[i]
        }
        return p
    }

    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer {
        guard let i = db.firstIndex(where: { $0.id == id }) else { throw HubError.notFound }
        if let n = patch.name { db[i].name = n }
        if let c = patch.colour { db[i].colour = c }
        if let h = patch.host { db[i].host = h }
        return db[i]
    }

    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport {
        guard db.contains(where: { $0.id == id }) else { throw HubError.notFound }
        db.removeAll { $0.id == id }
        pairedCredentials[id] = nil
        var deleted = ["credentials"]
        if !keepHistory { deleted += ["recordings", "history"] }
        if !keepHistory { recordingsByPrinter[id] = nil }
        return DeleteReport(deleted: deleted)
    }

    // MARK: Commands

    private static let midPrintAllowlist: Set<String> = ["pause", "resume", "stop", "fan", "light"]
    private static let alwaysConfirmGcode = ["FIRMWARE_RESTART", "RESTART", "M112"]

    private func number(_ v: JSONValue?) -> Double? { if case .number(let d)? = v { return d }; return nil }
    private func string(_ v: JSONValue?) -> String? { if case .string(let s)? = v { return s }; return nil }

    /// The printer-safety allowlist for raw G-code mid-print.
    static func gcodeAllowedMidPrint(_ line: String) -> Bool {
        let up = line.uppercased().trimmingCharacters(in: .whitespaces)
        for p in ["M117", "SET_GCODE_OFFSET", "SET_FAN_SPEED", "PAUSE", "RESUME", "CANCEL_PRINT_CONFIRMED"] where up.hasPrefix(p) { return true }
        func pct(_ prefix: String, _ range: ClosedRange<Double>) -> Bool {
            guard up.hasPrefix(prefix), let sIdx = up.range(of: "S") else { return false }
            return Double(up[sIdx.upperBound...].trimmingCharacters(in: .whitespaces)).map(range.contains) ?? false
        }
        return pct("M220", 50...150) || pct("M221", 80...120)
    }

    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome {
        guard let i = db.firstIndex(where: { $0.id == printerId }) else { throw HubError.notFound }
        let printer = db[i]
        if command.expectState != printer.state { return .stateChanged }

        let line = string(command.args["line"]) ?? ""
        let alwaysConfirm = command.action == "gcode"
            && MockHub.alwaysConfirmGcode.contains { line.uppercased().hasPrefix($0) }
        let midPrint = printer.state.isActiveJob
        var allowedMid = MockHub.midPrintAllowlist.contains(command.action)
        if command.action == "speed" { allowedMid = number(command.args["pct"]).map { (50...150).contains($0) } ?? false }
        if command.action == "flow" { allowedMid = number(command.args["pct"]).map { (80...120).contains($0) } ?? false }
        if command.action == "gcode" { allowedMid = MockHub.gcodeAllowedMidPrint(line) }
        // Deleting a file from the printer asks in every state, as the hub does (`executor.ALWAYS_CARD_ACTIONS`).
        let needsToken = alwaysConfirm || command.action == "delete_file" || (midPrint && !allowedMid)

        if needsToken {
            if let t = command.confirmToken, let pending = tokens[t],
               pending.printerId == printerId, pending.action == command.action,
               pending.args == command.args, pending.state == printer.state {
                tokens[t] = nil
            } else {
                tokenCounter += 1
                let token = "mock-token-\(tokenCounter)"
                tokens[token] = PendingToken(printerId: printerId, action: command.action, args: command.args, state: printer.state)
                return .needsConfirmation(token: token, card: MockHub.card(for: command, printer: printer))
            }
        }
        apply(command, at: i)
        sentLog.append((printerId, command))
        if command.action == "gcode" { return .sentWithResponse(MockHub.consoleResponse(line, printer: db[i])) }
        return .sent
    }

    private func apply(_ command: CommandRequest, at i: Int) {
        switch command.action {
        case "pause": db[i].state = .paused
        case "resume": db[i].state = .printing
        case "stop": db[i].state = .cancelled; db[i].job = nil
        case "speed": if let p = number(command.args["pct"]) { db[i].speedFactor = p / 100 }
        case "flow": if let p = number(command.args["pct"]) { db[i].flowFactor = p / 100 }
        case "light": if case .bool(let on)? = command.args["on"] { db[i].lightOn = on }
        case "fan":
            if let n = string(command.args["name"]), let p = number(command.args["pct"]),
               let f = db[i].fans.firstIndex(where: { $0.name == n }) { db[i].fans[f].pct = p }
        case "temp":
            let target = number(command.args["target"]) ?? 0
            if string(command.args["heater"]) == "bed" { db[i].temps?.bed?.target = target }
            else if !(db[i].temps?.nozzles.isEmpty ?? true) { db[i].temps?.nozzles[0].target = target }
        case "delete_file":
            if let path = string(command.args["path"]) { deletedFiles[db[i].id, default: []].insert(path) }
        case "exclude_object":
            if case .array(let names)? = command.args["names"] {
                for case .string(let n) in names { excludedObjects[db[i].id, default: []].insert(n) }
            }
        default: break
        }
    }

    static func consoleResponse(_ line: String, printer: Printer) -> String {
        let up = line.uppercased().trimmingCharacters(in: .whitespaces)
        if up == "STATUS" { return "// Klipper state: \(printer.state == .error ? "Shutdown" : "Ready")" }
        if up.hasPrefix("GET_POSITION") { return "// mcu: stepper_x:12000 stepper_y:12000\n// toolhead: X:250.000 Y:250.000 Z:10.200 E:0.000" }
        if up.hasPrefix("QUERY_ENDSTOPS") { return "x:open y:open z:open" }
        if up.hasPrefix("M117") { return "ok" }
        if up.hasPrefix("G28") { return "ok\n// Homing complete" }
        return "ok"
    }

    private static func card(for c: CommandRequest, printer: Printer) -> ApprovalCard {
        switch c.action {
        case "temp":
            return ApprovalCard(
                title: "Change a heater during a print",
                whatHappens: "\(printer.name) will be told to heat to a new temperature while it is printing.",
                whyRisky: "A wrong temperature mid-print can ruin the part or clog the nozzle. It cannot be undone once the plastic has been laid down.")
        case "gcode":
            let line = { () -> String in if case .string(let s)? = c.args["line"] { return s }; return "" }().uppercased()
            if line.hasPrefix("M112") {
                return ApprovalCard(
                    title: "Emergency stop",
                    whatHappens: "\(printer.name) shuts down immediately. Heaters switch off and motors stop.",
                    whyRisky: "It kills the print and the printer needs a firmware restart afterwards. It cannot be undone.")
            }
            if line.hasPrefix("FIRMWARE_RESTART") || line.hasPrefix("RESTART") {
                return ApprovalCard(
                    title: "Restart the printer firmware",
                    whatHappens: "\(printer.name)'s firmware restarts and the printer disconnects for a moment.",
                    whyRisky: "A restart during a print ends it, and the printer forgets its homed position.")
            }
            return ApprovalCard(
                title: "Send a raw G-code line",
                whatHappens: "\(printer.name) will run exactly the line you typed.",
                whyRisky: "Raw G-code can restart the firmware or move the head into the part. Only the printer's safe list is allowed without asking.")
        case "start":
            return ApprovalCard(
                title: "Start a print",
                whatHappens: "\(printer.name) will start printing the chosen file.",
                whyRisky: "It uses filament and time, and cannot be taken back.")
        case "exclude_object":
            return ApprovalCard(
                title: "Skip objects for the rest of this print",
                whatHappens: "\(printer.name) stops printing the chosen objects. The rest of the plate carries on.",
                whyRisky: "A skipped object cannot be brought back during this print.")
        case "jog", "home", "extrude":
            return ApprovalCard(
                title: "Move the printer during a print",
                whatHappens: "\(printer.name) would move or extrude outside the print.",
                whyRisky: "Moving the head mid-print can ruin the part or crash the nozzle into it.")
        case "calibrate":
            return ApprovalCard(
                title: "Run a calibration",
                whatHappens: "\(printer.name) will home and probe the bed.",
                whyRisky: "Calibration moves the head across the bed, which will damage a print in progress.")
        case "speed", "flow":
            return ApprovalCard(
                title: "Outside the safe range",
                whatHappens: "\(printer.name) will change its \(c.action) factor beyond the range that is always allowed mid-print.",
                whyRisky: "Very fast or slow speeds can cause under-extrusion, layer shifts or a failed print.")
        default:
            return ApprovalCard(
                title: "Confirm this action",
                whatHappens: "\(printer.name) will carry out '\(c.action)'.",
                whyRisky: "It is outside the set of actions that are always safe mid-print.")
        }
    }

    // MARK: Parity additions

    func analytics(printerId: String) async throws -> PrinterAnalytics {
        guard let p = db.first(where: { $0.id == printerId }) else { throw HubError.notFound }
        guard let job = p.job, let total = job.totalLayers, total > 0 else { return PrinterAnalytics() }
        let current = job.layer ?? 0
        let graph: [SpeedGraphEntry] = (0...total).map { layer in
            let a = layer < 40 ? 0.8 : 0.12 + 0.18 * abs(sin(Double(layer) / 37)) + (layer % 97 < 6 ? 0.25 : 0)
            let pct = layer < 40 ? 100 : Int(210 + 160 * (1 - min(a, 0.5) * 2))
            let status = layer < current ? "past" : (layer == current ? "current" : "future")
            return SpeedGraphEntry(alpha: a, layer: layer, optimalPct: pct, status: status)
        }
        let started = job.startedAt ?? now.addingTimeInterval(-7200)
        let eta = job.etaAt ?? now.addingTimeInterval(7200)
        let history: [EtaHistoryEntry] = (0...20).map { k in
            let elapsed = Double(k) * 0.25
            let drift = Double(k) * 120 - (k > 14 ? 900 : 0)
            let finish = eta.timeIntervalSince1970 - 2400 + drift
            return EtaHistoryEntry(elapsedH: elapsed, finishStr: Format.weekdayTime(Date(timeIntervalSince1970: finish)),
                                   finishTs: finish, progress: Double(k) * 3,
                                   remainingH: max(0, (finish - started.timeIntervalSince1970) / 3600 - elapsed))
        }
        return PrinterAnalytics(speedGraph: graph, etaHistory: history)
    }

    /// `--mockhub-objects=30`: the SV08's plate carries that many labelled, numbered copies (the hub's new `label` and
    /// `number` fields), with two already skipped. 0 keeps the old nine-object fixture older tests count on.
    let plateObjects: Int
    private var excludedObjects: [String: Set<String>] = [:]

    /// A plate of `count` copies in a grid, front row first, as the real hub numbers them. Object ids run down the
    /// columns, NOT along the rows, so a test that numbered by id instead of by plate position would be wrong.
    static func manyObjects(count: Int, bed: PrintObjectsResponse.Bed) -> [PrintObjectsResponse.Object] {
        let cols = Int(ceil(sqrt(Double(count))))
        let rows = Int(ceil(Double(count) / Double(cols)))
        let cellW = bed.width / Double(cols), cellH = bed.height / Double(rows)
        let w = min(cellW, cellH) * 0.36
        return (0..<count).map { n in
            let r = n / cols, c = n % cols
            let cx = cellW * (Double(c) + 0.5), cy = cellH * (Double(r) + 0.5)
            let poly = [[cx - w, cy - w], [cx + w, cy - w], [cx + w, cy + w], [cx - w, cy + w]]
            let id = c * rows + r
            return .init(name: "dragon_ID_\(id)_copy_0", center: [cx, cy], polygon: poly, label: "Dragon \(n + 1)", number: n + 1)
        }
    }
    var deletedFiles: [String: Set<String>] = [:]

    func objects(printerId: String) async throws -> PrintObjectsResponse {
        guard let p = db.first(where: { $0.id == printerId }) else { throw HubError.notFound }
        guard p.state.isActiveJob else { return PrintObjectsResponse(bed: nil, currentObject: nil, excluded: [], objects: []) }
        let bed = printerId == "u1" ? PrintObjectsResponse.Bed(width: 271, height: 335) : PrintObjectsResponse.Bed(width: 500, height: 500)
        let cols = printerId == "u1" ? 2 : 3
        let rows = printerId == "u1" ? 2 : 3
        if plateObjects > 0, printerId == "sv08-max" {
            let many = Self.manyObjects(count: plateObjects, bed: bed)
            if excludedObjects[printerId] == nil { excludedObjects[printerId] = [many[5].name, many[12 % many.count].name] }
            return PrintObjectsResponse(bed: bed, currentObject: many[2].name,
                                        excluded: Array(excludedObjects[printerId] ?? []).sorted(), objects: many)
        }
        var objs: [PrintObjectsResponse.Object] = []
        for r in 0..<rows { for c in 0..<cols {
            let idx = r * cols + c
            let cx = bed.width * (Double(c) + 0.5) / Double(cols)
            let cy = bed.height * (Double(r) + 0.5) / Double(rows)
            let w = min(bed.width / Double(cols), bed.height / Double(rows)) * 0.32
            let poly = [[cx - w, cy - w], [cx + w, cy - w], [cx + w, cy + w], [cx - w, cy + w]]
            objs.append(.init(name: "arm_ID_\(idx)_copy_0", center: [cx, cy], polygon: poly))
        } }
        return PrintObjectsResponse(bed: bed, currentObject: "arm_ID_1_copy_0",
                                    excluded: Array(excludedObjects[printerId] ?? []).sorted(), objects: objs)
    }

    func files(printerId: String) async throws -> [HubFile] {
        guard db.contains(where: { $0.id == printerId }) else { throw HubError.notFound }
        let names = ["owl_nightlight_arms_v3.gcode", "benchy_petg.gcode", "gridfinity_bin_4x2.gcode", "phone_stand.gcode",
                     "cable_clip_x20.gcode", "vase_spiral.gcode", "calibration_cube.gcode", "u1_nozzle_wiper.gcode"]
        let gone = deletedFiles[printerId] ?? []
        return names.filter { !gone.contains($0) }.enumerated().map { i, n in
            HubFile(path: n, name: n, size: 2_400_000 + i * 913_000, modified: now.addingTimeInterval(-Double(i) * 86_400 - 3_600),
                    verdict: n == "owl_nightlight_arms_v3.gcode"
                        ? FileVerdict(headline: "Newest version (v3) of this model. The one before it (v2) failed at layer 57.",
                                      tone: "good", best: true,
                                      facts: [FileFact(kind: "newest", text: "Newest version (v3) of this model. The one before it (v2) failed at layer 57.", tone: "good", fix: nil)])
                        : nil)
        }.sorted { $0.modified > $1.modified }
    }

    func fileMetadata(printerId: String, path: String) async throws -> FileMetadata {
        FileMetadata(estimatedTimeS: 26_040, filamentTotalMm: 61_300, filamentWeightG: 212.4, layerHeight: 0.2,
                     objectHeight: 131, slicer: "OrcaSlicer 2.3", thumbnailUrl: "mock://job/\(printerId)")
    }

    /// The mock's files are single-colour: no mapping, so the print starts with no extra screen.
    func fileTools(printerId: String, path: String) async throws -> FileTools {
        if var o = fileToolsOverride { o.file = path; return o }
        return FileTools(file: path, toolCount: 1, headCount: 1, needsMapping: false)
    }
    /// TEST SEAM: make the mock's files multi-colour so the colour screen is asked for. Nothing a customer reaches.
    func setFileToolsForTest(_ t: FileTools?) { fileToolsOverride = t }
    /// Replace the demo printers (a real-data render: the hub's own `/v1/printers` answer).
    func setPrintersForTest(_ p: [Printer]) { db = p }
    /// A real-data render: the hub's own pictures, by address without its query (`/v1/queue/{id}/picture`), and its own
    /// print history per printer, instead of the mock's drawn placeholders and demo history.
    func setPicturesForTest(_ p: [String: HubPicture]) { pictureOverrides = p }
    func setPrintsForTest(_ p: [String: [PrintRun]]) { printsOverride = p }

    func recentJobs(printerId: String) async throws -> [JobSummary] {
        let rows: [(String, String, Double, Double)] = [
            ("benchy_petg.gcode", "completed", 1.5, 1), ("phone_stand.gcode", "error", 2.2, 27),
            ("cable_clip_x20.gcode", "completed", 3.4, 52), ("vase_spiral.gcode", "cancelled", 0.6, 76),
            ("gridfinity_bin_4x2.gcode", "completed", 5.1, 99),
        ]
        return rows.enumerated().map { i, r in
            let end = now.addingTimeInterval(-r.3 * 3600)
            return JobSummary(jobId: "\(printerId)-job-\(i)", file: r.0, status: r.1,
                              startedAt: end.addingTimeInterval(-r.2 * 3600), endedAt: end, durationS: r.2 * 3600)
        }
    }

    /// Test seam: put exact printers (with exact alerts) in front of the app.
    func replacePrinters(_ printers: [Printer]) { db = printers }

    func clearAlerts(printerId: String, scope: AlertClearScope) async throws {
        guard let i = db.firstIndex(where: { $0.id == printerId }) else { throw HubError.notFound }
        // Mirrors the hub: what leaves `alerts` goes to history, and a scope removes only its own rows.
        let going = db[i].alerts.filter { a in
            switch scope {
            case .all: return true
            case .live: return a.isLive
            case .resolved: return !a.isLive
            }
        }.map { a -> PrinterAlert in var d = a; d.dismissed = true; return d }
        let goingIds = Set(going.map(\.id))
        db[i].alerts.removeAll { goingIds.contains($0.id) }
        // Like the hub: a clear that is not the Needs-you one also dismisses what is already in history.
        if scope != .live { for k in db[i].alertHistory.indices { db[i].alertHistory[k].dismissed = true } }
        db[i].alertHistory.insert(contentsOf: going, at: 0)
    }

    private(set) var lastNotificationPrefs: NotificationPrefsPayload?
    /// Per printer, the last Live Activity push token the app handed over.
    private(set) var liveActivityTokens: [String: String] = [:]
    private(set) var liveActivityStartToken: String?
    /// The broadcast channel this mock hub hands out (nil = a hub without channels), and every card reported on one.
    private(set) var mockLiveActivityChannel: String?
    func setLiveActivityChannel(_ channel: String?) { mockLiveActivityChannel = channel }
    private(set) var reportedChannelCards: [String] = []
    func updateNotificationPrefs(_ prefs: NotificationPrefsPayload) async throws { lastNotificationPrefs = prefs }
    private var mockAICheckOn: [String: Bool] = [:]
    func notificationPrefs() async throws -> HubNotificationPrefs { HubNotificationPrefs(aiCheckOn: mockAICheckOn) }
    func setAICheck(printerId: String, on: Bool) async throws -> HubNotificationPrefs {
        mockAICheckOn[printerId] = on
        return HubNotificationPrefs(aiCheckOn: mockAICheckOn)
    }
    /// Recorded rather than defaulted, so a test can assert the app actually handed the token over.
    func registerLiveActivity(printerId: String, token: String) async throws {
        liveActivityTokens[printerId] = token
    }
    func registerLiveActivity(printerId: String, token: String, activityId: String) async throws {
        liveActivityTokens[printerId] = token
    }
    func registerLiveActivityStartToken(_ token: String, device: String) async throws {
        liveActivityStartToken = token
    }
    func liveActivityChannel() async throws -> String? { mockLiveActivityChannel }
    func reportLiveActivityChannelCard(channelId: String, startedAt: Date?) async throws -> Bool {
        reportedChannelCards.append(channelId)
        return channelId == mockLiveActivityChannel
    }

    // MARK: Recordings

    func recordings(printerId: String) async throws -> [Recording] { recordingsByPrinter[printerId] ?? [] }

    /// Like the real hub, one row per print. The running SV08 print is shown recorded in three
    /// segments (the hub restarts mid-print); only the first has frames in this mock.
    func prints(printerId: String) async throws -> [PrintRun] {
        if let real = printsOverride[printerId] { return real }
        let recs = recordingsByPrinter[printerId] ?? []
        var out: [PrintRun] = []
        for r in recs {
            var run = PrintRun(single: r)
            if r.jobId == "sv08-0932" {
                let third: TimeInterval = Date().timeIntervalSince(r.startedAt) / 3
                var segs: [PrintRun.Segment] = []
                for i in 0..<3 {
                    let id: String = i == 0 ? r.jobId : "\(r.jobId)-part\(i + 1)"
                    let gap: TimeInterval = i == 0 ? 0 : 14
                    let start: Date = r.startedAt.addingTimeInterval(third * Double(i) + gap)
                    let end: Date? = i == 2 ? nil : r.startedAt.addingTimeInterval(third * Double(i + 1))
                    segs.append(PrintRun.Segment(jobId: id, startedAt: start, endedAt: end,
                                                 frames: r.frames / 3, outcome: i == 2 ? nil : "unknown"))
                }
                run.segments = segs
            }
            run.files = MockHub.printFilesFixture(file: r.file)
            out.append(run)
        }
        return out
    }

    /// `GET /v1/print-files`. Previews and UI tests get: a KEPT print linked to a model, one still being fetched, and
    /// (for any other file) a print the hub knows nothing more about.
    func printFiles(printerId: String, file: String, startedAt: Date?) async throws -> PrintFiles {
        MockHub.printFilesFixture(file: file) ?? PrintFiles(
            gcode: .init(state: "gone", name: file, sentence: "The printer no longer has this file, so the hub could not keep a copy."),
            source: nil, sourceSentence: nil)
    }

    /// `GET /v1/prints/{id}/timelapse`. Previews get the "there is none" answer with its how-to; the real video path is
    /// proven against the made-up workshop's real hub.
    func printTimelapse(printId: String, retry: Bool) async throws -> PrintTimelapse {
        PrintTimelapse(printId: printId, state: .none,
                       message: "There is no timelapse for this print. The printer did not make a timelapse of this print. The hub had too few camera pictures of it to make one.",
                       howToEnable: "This printer has the timelapse add-on installed but switched off. To turn it on, open the printer's Mainsail or Fluidd page, go to Settings, then Timelapse, and switch Enabled on. PrinterPilot never changes this setting itself.")
    }

    /// `GET /v1/prints/{id}/facts`.
    func printFacts(printId: String) async throws -> PrintFacts {
        PrintFacts(available: true,
                   filaments: [.init(slot: 1, grams: 36.9, colour: "#39FF14", type: "PLA"), .init(slot: 2, grams: 125.5, colour: "#8BD5EE", type: "PLA")],
                   totalGrams: 162.4, layerHeightMm: 0.2, firstLayerHeightMm: 0.2, layers: 654, nozzleC: 220, nozzleFirstLayerC: 225,
                   bedC: 65, bedFirstLayerC: 65, bedPlate: "Textured PEI Plate")
    }

    /// `GET /v1/print-elsewhere`. A two-colour model, one printer that can take it now, one busy that queues it, one that cannot.
    func printElsewhere(printerId: String, file: String, startedAt: Date?) async throws -> PrintElsewhere {
        PrintElsewhere(
            printedOn: .init(id: printerId, name: "SV08 Max"),
            model: .init(path: "library/models/borealis/Borealis_dragon.3mf", name: "Borealis dragon"),
            coloursNeeded: 2, any: true,
            printers: [
                .init(id: "voron-24", name: "Voron 2.4", state: "idle", online: true, can: true, when: "now",
                      colours: [.init(tool: 0, hex: "#2E7D32", name: "Green", material: "PLA"), .init(tool: 1, hex: "#FFFFFF", name: "White", material: "PLA")],
                      coloursText: "Green PLA, White PLA"),
                .init(id: "snapmaker-u1", name: "Snapmaker U1", state: "printing", online: true, can: true, when: "queue",
                      note: "Printing now. It waits in its queue until this printer is free.",
                      colours: [.init(tool: 0, hex: "#2E7D32", name: "Green", material: "PLA"), .init(tool: 1, hex: "#FFFFFF", name: "White", material: "PLA")],
                      coloursText: "Green PLA, White PLA"),
                .init(id: "bambu-a1", name: "Bambu A1", state: "idle", online: true, can: false,
                      why: "This model needs 2 colours and the A1 has 1 loaded.", colours: [.init(tool: 0, hex: "#FFFFFF", name: "White", material: "PLA")],
                      coloursText: "White PLA"),
            ])
    }

    /// `GET /v1/print-files/plate`. The mock's 16-dragon print has a 4 x 4 plate with four copies cancelled; any other file is one
    /// object.
    func plateLayout(printerId: String, file: String, startedAt: Date?) async throws -> PlateLayout {
        if plateFailures > 0 { plateFailures -= 1; throw URLError(.timedOut) }
        guard file == MockHub.dragonFile || file == MockHub.linkedDragonFile else { return PlateLayout(available: false, why: "This print is one object.") }
        let copies = (0..<16).map { n in
            PlateLayout.Instance(name: "d60_\(String(format: "%02d", n + 1)).stl_id_\(n)_copy_0",
                                 x: 75 + Double(n / 4) * 116.7, y: 82 + Double(n % 4) * 111.7, scale: 0.6, skipped: n >= 12)
        }
        return PlateLayout(available: true, instances: copies)
    }

    /// The mock's two special prints. `phone_stand.gcode` was kept and linked to a model that is NOT named like it, so a
    /// screen that matched by file name would find nothing; `owl_nightlight_arms_v3.gcode` (the running SV08 print) is
    /// still being copied off the printer. Other files carry no `files` at all, like a print from an older hub.
    static func printFilesFixture(file: String) -> PrintFiles? {
        switch file {
        case "phone_stand.gcode":
            return PrintFiles(
                gcode: .init(state: "kept", name: file, sentence: "Kept: the G-code that printed.",
                             libraryId: "m-phone-stand", path: "library/gcode/phone_stand.gcode", size: 4_812_330,
                             title: "Phone stand", settingsCount: 612, hasPicture: false),
                source: .init(libraryId: "model-lighthouse", path: "library/models/model-lighthouse/tall-lighthouse.3mf",
                              name: "Tall lighthouse", file: "tall-lighthouse.3mf", how: "embedded",
                              sentence: "Matched because the G-code names this model inside it."),
                sourceSentence: nil)
        case "owl_nightlight_arms_v3.gcode":
            return PrintFiles(
                gcode: .init(state: "fetching", name: file, sentence: "Getting the G-code from the printer so the hub can keep it.",
                             done: 2_400_000, total: 9_600_000),
                source: nil,
                sourceSentence: "No model on this Mac matches owl_nightlight_arms_v3 yet. Add that 3MF to your Library and it will be linked.")
        case MockHub.linkedDragonFile:
            // The same print once the hub HAS linked the model it was made from (the 16 copies are drawn from that one model).
            return PrintFiles(
                gcode: .init(state: "kept", name: file, sentence: "Kept: the G-code that printed.",
                             path: "library/gcode/16x-wyverns-60pct-sv08max.gcode", size: 21_400_000,
                             title: "16x Wyverns", settingsCount: 590, hasPicture: false),
                source: .init(libraryId: "model-borealis", path: "library/models/borealis/Borealis.3mf",
                              name: "Borealis", file: "Borealis.3mf", how: "embedded", scale: 0.6),
                sourceSentence: nil)
        case MockHub.dragonFile:
            // Kept G-code, no linked model: the hub could not tell which 3MF it came from.
            return PrintFiles(
                gcode: .init(state: "kept", name: file, sentence: "Kept: the G-code that printed.",
                             path: "library/gcode/16x-wyverns-60pct-sv08max.gcode", size: 21_400_000,
                             title: "16x Wyverns", settingsCount: 590, hasPicture: false),
                source: nil,
                sourceSentence: "The model it was made from is not in your Library.")
        default:
            return nil
        }
    }

    /// The print that has a kept G-code and no model: what "Find the original" is for.
    static let dragonFile = "16x Wyverns 60pct SV08Max.gcode"
    /// The 16-dragon print with its model linked: opening 3D from it must always show all sixteen.
    static let linkedDragonFile = "16x Wyverns 60pct SV08Max linked.gcode"

    /// A dragon example: one local candidate that is the same shape at 60%, one online result.
    func findOriginal(printerId: String, file: String, online: Bool) async throws -> FindOriginalResult {
        try await Task.sleep(nanoseconds: 700_000_000)
        return FindOriginalResult(
            query: "dragon",
            local: [.init(path: "library/models/dragon/articulated-dragon.3mf", name: "articulated-dragon.3mf",
                          where: "Your Library", size: 3_200_000, modified: "2026-09-02T10:00:00Z",
                          libraryId: "model-dragon", score: 7.5, scale: 0.6,
                          why: "Same shape: this model at 60% is exactly the size of what the print made (96 x 64 x 31 mm). Its name shares \"dragon\" with the print's.")],
            online: online ? [.init(site: "makerworld", title: "Articulated dragon", url: "https://makerworld.com/en/models/12345",
                                    thumbUrl: nil, designer: "A designer")] : [],
            onlineNote: nil, shapeNote: nil, printedSizeMm: [96, 64, 31],
            searched: ["Your Library", "the PrinterPilot folder", "Downloads", "Desktop", "MakerWorld", "Printables"])
    }

    func linkPrintFile(printerId: String, file: String, path: String?, libraryId: String?, scale: Double?) async throws -> PrintFiles {
        var f = MockHub.printFilesFixture(file: file) ?? PrintFiles()
        let p = path ?? "library/models/dragon/articulated-dragon.3mf"
        f.source = .init(libraryId: libraryId, path: p, name: "Articulated dragon", file: (p as NSString).lastPathComponent,
                         how: "picked", sentence: "You chose this model.", scale: scale)
        f.sourceSentence = nil
        return f
    }

    func gcodeSettings(path: String) async throws -> PrintSettingsRecord {
        PrintSettingsRecord(attemptId: "", settings: [
            .init(key: "layer_height", value: "0.2"), .init(key: "wall_loops", value: "3"),
            .init(key: "sparse_infill_density", value: "15%"), .init(key: "nozzle_diameter", value: "0.4")])
    }

    func recordingIndex(jobId: String) async throws -> [IndexEntry] {
        guard let spec = MockHub.jobs[jobId] else { throw HubError.notFound }
        let n = MockHub.entryCount(forJob: jobId)
        let start = now.addingTimeInterval(-spec.startedAgo)
        let span = spec.span
        return (0..<n).map { i in
            let f = n > 1 ? Double(i) / Double(n - 1) : 0
            let progress = MockHub.jobProgress(jobId, index: i)
            let paused = jobId == "u1-0417" && i == n - 1
            return IndexEntry(
                at: start.addingTimeInterval(span * f),
                layer: max(1, Int(progress * Double(spec.totalLayers))),
                state: paused ? .paused : .printing,
                thumbUrl: "mock://thumb/\(jobId)/\(i)",
                frameUrl: "mock://frame/\(jobId)/\(i)")
        }
    }

    private let downCameras: Set<String>
    nonisolated static let cameraDownError = HubError.cameraUnavailable(
        reason: "The camera is not sending pictures.", fix: "The printer's camera service may be off.")
    private nonisolated func isDown(_ urlString: String) -> Bool {
        let parts = urlString.components(separatedBy: "/")
        return (urlString.hasPrefix("mock://live/") || urlString.hasPrefix("mock://snapshot/"))
            && parts.last.map(downCameras.contains) == true
    }

    func imageData(urlString: String) async throws -> Data {
        if isDown(urlString) { throw MockHub.cameraDownError }
        return MockImages.jpeg(forMockURL: urlString)
    }

    /// Every camera has a saved picture, twelve minutes old.
    func savedCameraPicture(liveUrl: String) async throws -> SavedCameraPicture {
        SavedCameraPicture(at: Date().addingTimeInterval(-720), dataB64: MockImages.jpeg(forMockURL: liveUrl))
    }

    /// The hub's one-resolver answer, in miniature, so the simulator shows what the real hub's mix looks like: most prints have
    /// the slicer's picture and one in five nothing at all, with the hub's sentence. NEVER a camera frame: the real hub no
    /// longer sends one as a print's picture.
    func printPicture(urlString: String) async throws -> HubPicture {
        // `--mockhub-no-pictures`: every picture request is answered with a sentence, so a test can put a picture-less
        // thumbnail inside a real Button row.
        if ProcessInfo.processInfo.arguments.contains("--mockhub-no-pictures") {
            throw PictureMissing(reason: "The hub has no picture for this file.")
        }
        guard urlString.contains("/picture") else {
            return HubPicture(data: MockImages.jpeg(forMockURL: urlString), source: nil)
        }
        let key = urlString.split(separator: "?").first.map(String.init) ?? urlString
        if let real = pictureOverrides[key] { return real }
        let n = key.unicodeScalars.reduce(0) { ($0 &* 31 &+ Int($1.value)) & 0xFFFF }
        if n % 7 == 6 || n % 5 == 4 {
            throw PictureMissing(reason: ModelPictureRule.noModelSentence)
        }
        return HubPicture(data: MockImages.modelPicture(seed: n), source: .embedded)
    }

    nonisolated func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> {
        let animate = ticking
        if isDown(urlString) { return AsyncThrowingStream { $0.finish(throwing: MockHub.cameraDownError) } }
        return AsyncThrowingStream { continuation in
            let task = Task {
                var phase = 0.0
                if !animate {
                    // Quiet mode (UI tests): one still frame, then hold the stream open.
                    continuation.yield(MockImages.jpeg(forMockURL: urlString, phase: 0))
                    while !Task.isCancelled { try? await Task.sleep(nanoseconds: 3_600_000_000_000) }
                    return
                }
                while !Task.isCancelled {
                    continuation.yield(MockImages.jpeg(forMockURL: urlString, phase: phase))
                    phase += 0.35
                    try? await Task.sleep(nanoseconds: 400_000_000)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private let libraryUnavailable: Bool
    private let libraryFailsOnce: Bool
    private var libraryHasFailed = false
    /// `POST /v1/adapt/inspect` answers 404, as every hub does until the adapt engine ships.
    private let adaptUnavailable: Bool
    /// `POST /v1/library/models` answers 404 (a hub with no import yet).
    private let importUnavailable: Bool
    private var importShouldFailOnce: Bool
    /// Models added through `importModel`, newest first. Keyed by the caller's `client_id`, so a retry
    /// after a crash returns the entry it already made instead of adding a second.
    private(set) var imported: [LibraryItem] = []
    private var importedByClientId: [String: LibraryItem] = [:]
    /// Every import call the mock received, including repeats, for tests.
    private(set) var importCalls: [(origin: ModelOrigin, fileBytes: Int?)] = []
    private(set) var inspectCalls: [String] = []
    private let adaptMode: MockAdapt.Mode
    /// Every `applyAdapt` body the mock received, so tests can pin exactly what the app asked for (`option` above all).
    private(set) var applyCalls: [AdaptApplyRequest] = []
    private var adaptJobs: [String: (request: AdaptApplyRequest, polls: Int)] = [:]
    /// The prepared jobs the app asked to have sliced, in order. Empty means nothing was sliced.
    private(set) var preparedSliceCalls: [String] = []
    /// Every `addCopies` body the mock received, and the copies it is showing for each prepared job, for tests and the demo.
    var copiesCalls: [CopiesRequest] = []
    var demoCopies: [String: Int] = [:]
    /// An older hub that has no copies route (404), and every `previewModel` the viewer asked for, in order.
    var copiesUnavailable = false
    /// The next N plate-layout requests fail (a dropped connection), then they answer again.
    var plateFailures = 0
    func failNextPlateLayouts(_ n: Int) { plateFailures = n }
    /// Every `copiesFit` body the mock received.
    var fitsCalls: [FitsRequest] = []
    /// Every `sizeTable` / `sizeEstimate` body the mock received; how many `sizeEstimate` asks answer "running" before "done"
    /// (0 = at once), and an estimate that fails the way a refused slice does.
    var sizeTableCalls: [SizeTableRequest] = []
    var sizeEstimateCalls: [SizeEstimateRequest] = []
    var sizeEstimateWaits = 0
    var sizeEstimateFails = false
    /// The next this-many `sizeTable` asks fail the way a dropped connection does.
    var sizeTableDrops = 0
    func setSizeTableDrops(_ n: Int) { sizeTableDrops = n }
    func setSizeEstimate(waits: Int, fails: Bool = false) { sizeEstimateWaits = waits; sizeEstimateFails = fails }
    func setCopiesUnavailable(_ v: Bool) { copiesUnavailable = v }
    var previewRequests: [PreviewModelRequest] = []
    /// When set, every `previewModel` answers with this (a test's simplified heavy model).
    var previewReply: ModelPreview3MF?
    func setPreviewReply(_ m: ModelPreview3MF?) { previewReply = m }
    /// When set, every `inspectAdapt` answers with this.
    var inspectReply: AdaptInspection?
    func setInspectReply(_ i: AdaptInspection?) { inspectReply = i }
    /// Every `previewModel` fails, as for a model too detailed to draw.
    var previewFails = false
    func setPreviewFails(_ on: Bool) { previewFails = on }

    // Designs (the engine itself is in MockHubCad.swift). Kept so a test can see what the app asked for.
    var cadCreated: [CadDesignSummary] = []
    var cadCreatedParts: [[String: Any]] = []
    var cadPreviewCalls: [(kind: String, params: [String: Any])] = []
    var cadCreatedCount: Int { cadCreated.count }
    // Designs by steps (MockHubCadOps.swift): the newest model of each design, every version's record, and what the app asked.
    var cadHeadMesh: [String: Data] = [:]
    var cadVersionLog: [String: [[String: Any]]] = [:]
    var cadChangeCalls: [(design: String, parent: String?, change: [String: Any])] = []
    /// When set, `changeCadDesign` throws it (after recording the call): how a test plays an older hub that refuses a change.
    var cadChangeFailure: Error?
    func setCadChangeFailure(_ e: Error?) { cadChangeFailure = e }
    var cadExportCalls: [(design: String, revision: String, format: String)] = []
    var cadAssetCalls: [(design: String, bytes: Int)] = []
    var cadPrintTimeCalls: [(design: String, revision: String)] = []
    var cadJobPolls = 0
    var cadVocabularyCalls = 0
    /// Every whole-list preview the app asked for (`cadPreviewPart`), in order.
    var cadPartPreviewCalls: [[String: Any]] = []
    /// Every sketch the app asked the solver about (`cadSketchSolve`), in order.
    var cadSketchSolveCalls: [[String: Any]] = []
    /// Each version's part, per design, so "go back to this version" has the steps to go back to.
    var cadVersionParts: [String: [[String: Any]]] = [:]

    // Ask for anything (MockHubAsk.swift): what the app asked, so a test can pin it, and the versions of the designs it made.
    var askDesignCalls: [String] = []
    var askReviseCalls: [(design: String, instruction: String)] = []
    var askRevertCalls: [(design: String, to: String)] = []
    var askDiscarded: [String] = []
    var askWhyCalls: [(question: String, subject: AskWhySubject)] = []
    var askedDesignRevisions: [String: [CadRevision]] = [:]
    // Several designs to choose from (MockHubAsk.swift): each held set's options and their pictures.
    var designOptionCalls: [String] = []
    var designOptionSets: [String: [(option: CadDesignOption, stl: Data)]] = [:]
    var designOptionsDiscarded: [String] = []
    var designOptionsChosen: [(set: String, option: Int)] = []
    func recordPreview(kind: String, params: [String: Any]) { cadPreviewCalls.append((kind, params)) }
    func recordCreated(_ s: CadDesignSummary, part: [String: Any]) { cadCreated.append(s); cadCreatedParts.append(part) }

    func library() async throws -> [LibraryItem] {
        try await hangIfAsked()
        if libraryUnavailable { throw HubError.notFound }
        // FAILS ONCE, THEN WORKS. This exists to make a real bug testable: the Make tab
        // latched a failed load and never tried again, so it kept saying "your Library
        // isn't available" long after the hub came back and started answering. Proving the
        // retry needs a hub that is broken and then is not -- which is exactly what a hub
        // being restarted looks like from the phone.
        if libraryFailsOnce && !libraryHasFailed { libraryHasFailed = true; throw HubError.notFound }
        // A deleted or renamed fixture must not come back on the next read, or a test of delete would pass
        // against a list that never changed.
        return imported + MockHub.fixtureLibrary(now: now).filter { !removedFixtureIds.contains($0.id) }
    }

    /// Fixture ids that have been deleted or replaced by a rename.
    private var removedFixtureIds: Set<String> = []

    /// Ids this mock has been asked to delete, and the renames it was asked to make, so a test can prove the
    /// screen actually told the hub rather than only redrawing itself.
    var deletedModelIds: [String] = []
    var renamedModels: [(id: String, name: String)] = []
    /// Set to make the next delete or rename fail, for the screens that must put the row back and say why.
    var libraryEditFails: HubError?

    func deleteModel(id: String) async throws {
        try await hangIfAsked()
        if let e = libraryEditFails { throw e }
        guard imported.contains(where: { $0.id == id }) || MockHub.fixtureLibrary(now: now).contains(where: { $0.id == id })
        else { throw HubError.notFound }
        deletedModelIds.append(id)
        imported.removeAll { $0.id == id }
        removedFixtureIds.insert(id)
    }

    func renameModel(id: String, to name: String) async throws -> LibraryItem {
        try await hangIfAsked()
        if let e = libraryEditFails { throw e }
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw HubError.unprocessable(PairingFailure(reason: "A model needs a name.", fix: "Type one and try again."))
        }
        guard var item = (imported + MockHub.fixtureLibrary(now: now)).first(where: { $0.id == id }) else {
            throw HubError.notFound
        }
        renamedModels.append((id, trimmed))
        item.name = trimmed
        imported.removeAll { $0.id == id }
        imported.insert(item, at: 0)
        removedFixtureIds.insert(id)
        return item
    }

    /// A model Meshy made lands in the Library through the hub, as an import does (MockHubMeshy.swift).
    func receiveGenerated(_ item: LibraryItem) { imported.insert(item, at: 0) }

    func importModel(fileURL: URL?, origin: ModelOrigin) async throws -> LibraryItem {
        let bytes = fileURL.flatMap { try? FileManager.default.attributesOfItem(atPath: $0.path)[.size] as? Int }
        importCalls.append((origin, bytes))
        if importUnavailable || libraryUnavailable { throw HubError.notFound }
        if importShouldFailOnce { importShouldFailOnce = false; throw HubError.transport("The connection was lost.") }
        if let existing = importedByClientId[origin.clientId] { return existing }
        let isBookmark = fileURL == nil
        let ext = ((origin.filename ?? "") as NSString).pathExtension.uppercased()
        let name = origin.title ?? origin.filename ?? origin.sourceUrl ?? "Model"
        // AN IMPORTED FILE LANDS IN THE CUSTOMER'S PRINTERPILOT FOLDER, which is what the real hub does
        // (`library.LibraryStore._place`: `location: "folder"`, in `~/Documents/PrinterPilot`). This mock used to
        // answer `library/models/<id>/<file>` with no location, i.e. a hidden hub-kept copy -- the hub's FALLBACK
        // for when that folder cannot be written. That difference decides which list the Make screen draws the
        // model in, so a mock that answered the fallback would have had every UI test walking a screen the
        // customer never sees. A LINK has no file, so it stays a Library row, which is also real.
        let fileName = origin.filename ?? "model"
        let item = LibraryItem(
            id: "imp-\(origin.clientId.prefix(8).lowercased())", name: name, kind: "model",
            detail: isBookmark ? "Link, not downloaded" : "\(ext.isEmpty ? "File" : ext), \(ByteCountFormatter.string(fromByteCount: Int64(bytes ?? 0), countStyle: .file))",
            thumbnailUrl: origin.thumbnailUrl, updatedAt: now,
            path: isBookmark ? nil : "\(MockHub.mockFolder)/\(fileName)",
            bookmark: isBookmark ? true : nil, sourceUrl: origin.sourceUrl, sourceSite: origin.sourceSite,
            author: origin.author, license: origin.license, location: isBookmark ? nil : "folder")
        imported.insert(item, at: 0)
        importedByClientId[origin.clientId] = item
        // AND ONLY A KIND THE REAL LISTING WOULD DRAW. `folder.files()` lists the kinds `LIBRARY_ACCEPTED` names
        // and nothing else, so a mock folder holding anything else would be a folder the device cannot produce —
        // and the Make screen's "not in your folder" list is driven by what the listing SHOWS, so the two halves
        // have to agree here or the mock would exercise a case that cannot happen. Raised in review.
        let listable = ["3mf", "stl", "gcode", "gco", "gc", "step", "stp", "obj"]
        if !isBookmark, listable.contains(ext.lowercased()) {
            // And the folder listing really holds it, so the row the screen draws is the folder's own.
            let kind = ext.lowercased()
            folderSaved.append(PilotFile(path: "\(MockHub.mockFolder)/\(fileName)", name: fileName, kind: kind,
                                         kindWord: kind == "stl" ? "STL file" : (kind == "gcode" ? "G-code file" : "3MF file"),
                                         size: bytes ?? 1_000_000,
                                         sizeText: MacFileBrowserLogic.sizeText(bytes ?? 1_000_000) ?? "",
                                         modified: now, lastOpened: now, lastPrinted: nil,
                                         hasThumbnail: kind != "stl"))
        }
        return item
    }

    func inspectAdapt(path: String) async throws -> AdaptInspection {
        inspectCalls.append(path)
        if adaptUnavailable { throw HubError.notFound }
        if let inspectReply { return inspectReply }
        // The shape of the real hub's `POST /v1/adapt/inspect`: a `sentence`, an `origin`, one answer per printer.
        return MockAdapt.inspection(forPath: path, mode: adaptMode)
    }

    func applyAdapt(_ request: AdaptApplyRequest) async throws -> AdaptJob {
        applyCalls.append(request)
        if adaptUnavailable { throw HubError.notFound }
        guard ["u1", "sv08-max"].contains(request.printer) else { throw HubError.notFound }
        if request.request?.lowercased().contains("offline") == true { throw HubError.server(status: 422, message: MockAsk.noAI) }
        let id = "mockjob-\(adaptJobs.count + 1)"
        adaptJobs[id] = (request, 0)
        return MockAdapt.job(id: id, request: request, poll: 0, mode: adaptMode)
    }

    /// Slicing a prepared file: a NEW job, as the real hub makes one, whose result is the ordinary sliced one.
    func sliceAdaptJob(id: String) async throws -> AdaptJob {
        if adaptUnavailable { throw HubError.notFound }
        guard var prior = adaptJobs[id]?.request, prior.slice == false else { throw HubError.notFound }
        preparedSliceCalls.append(id)
        prior.slice = true
        let newId = "mockslice-\(adaptJobs.count + 1)"
        adaptJobs[newId] = (prior, 0)
        return MockAdapt.job(id: newId, request: prior, poll: 0, mode: adaptMode)
    }

    func adaptJob(id: String) async throws -> AdaptJob {
        if adaptUnavailable { throw HubError.notFound }
        guard var j = adaptJobs[id] else { throw HubError.notFound }
        j.polls += 1
        adaptJobs[id] = j
        return MockAdapt.job(id: id, request: j.request, poll: j.polls, mode: adaptMode)
    }

    func health() async throws -> HubHealth {
        HubHealth(version: "mock-1", uptimeS: 86_400,
                  drivers: ["moonraker": "ok", "bambu": "ok"],
                  recorder: .init(writing: true, freeGb: 164, usedGb: 3.2), killSwitch: false)
    }
}

/// What the mock genuinely cannot do. These used to come from silent protocol defaults; stated here instead, so a
/// screen that needs them under the mock shows its "not available" words ON PURPOSE rather than by omission.
///
/// `cadDesigns`, `createCadDesign`, `cadShapes`, `cadShapeThumbnails` and `cadPreview` are NOT here: the shape
/// library gives the mock a real design engine in `MockHubCad.swift`, so the picker, the parameter screen and the
/// viewer all work offline and in the UI tests. Declaring a refusal here as well was a redeclaration, and the
/// compiler said so on the first build after the merge.
extension MockHub {
    func bedMesh(printerId: String) async throws -> BedMesh { try ownerSizedBedMesh(printerId: printerId) }
    func preview3MF(fileURL: URL) async throws -> ModelPreview3MF { throw HubError.notFound }
}

/// Filament reels in the demo hub. Deliberately shaped to include the AWKWARD state as well as the happy one:
/// `u1` slot 2 is a reel whose level is NOT KNOWN, because that is the case the screen is most likely to get
/// wrong, and a mock that only ever shows a tidy number would hide it from every preview and UI test.
///
/// The `confidenceText` sentences are copied VERBATIM from what `hub/printerpilot_hub/filament.py` really emits
/// for each confidence word. They are not paraphrased for the demo: the sentence is the thing the customer uses
/// to decide whether to trust the figure, so a mock with friendlier wording would be testing a kinder product
/// than the one that ships.
extension MockHub {
    static func fixtureFilament() -> [String: PrinterFilament] {
        func reel(_ id: String, _ name: String, _ material: String, state: String = "active",
                  confidence: String, _ text: String, remaining: FilamentReel.Remaining?,
                  lastEstimateG: Double? = nil, startG: Double = 1000,
                  startSource: String = "given by you") -> FilamentReel {
            FilamentReel(id: id, name: name, state: state, material: material, confidence: confidence,
                         confidenceText: text, remaining: remaining, lastEstimateG: lastEstimateG,
                         startWeightG: startG, startWeightSource: startSource, spoolWeightG: 190)
        }
        let sv08 = PrinterFilament(printerId: "sv08-max", slots: [
            .init(slot: 0, reel: reel("01MOCKREELPETG", "Polymaker PETG White", "PETG", confidence: "counted",
                                      "Worked out by taking 3 prints off the starting figure you gave. It drifts as "
                                      + "prints add up and does not see filament moved by hand; weigh the reel to "
                                      + "reset it.",
                                      remaining: .init(grams: 276.1, metres: 90.4, marginG: 37.2, marginM: 12.2)),
                  canAdopt: false,
                  // The SV08 Max stores no colour, so the hub keeps it on the reel (wave 3 (a)).
                  colourSettable: true, colourSavedIn: "hub",
                  colourNote: "Saved in PrinterPilot. The printer does not store colours.")])
        let u1 = PrinterFilament(printerId: "u1", slots: [
            .init(slot: 0, reel: reel("01MOCKREELRED", "Snapmaker PLA Red", "PLA", confidence: "label",
                                      "A new reel at the 500 g the spool's own tag says it started with. That is a "
                                      + "stated figure, not a measurement, and real reels vary a little.",
                                      remaining: .init(grams: 500, metres: 167.6, marginG: 15, marginM: 5),
                                      startG: 500, startSource: "the spool's own tag"),
                  canAdopt: false),
            .init(slot: 1, reel: reel("01MOCKREELBLACK", "Snapmaker PLA Black", "PLA", confidence: "weighed",
                                      "You weighed this reel, so the figure is as good as your scale.",
                                      remaining: .init(grams: 642, metres: 215.2, marginG: 5, marginM: 1.7)),
                  canAdopt: false),
            // THE AWKWARD ONE. The printer's report of this slot changed, so the hub raised a question, stopped
            // counting and sends NO figure. `lastEstimateG` is what the count had got to, and must never be drawn
            // where a real figure goes.
            .init(slot: 2, reel: reel("01MOCKREELWHITE", "Generic PLA White", "PLA", confidence: "unknown",
                                      "Not known: slot 2 may have a different reel in it: the slot was emptied and "
                                      + "then loaded again. Nothing has been reset; answer the question or weigh "
                                      + "the reel.",
                                      remaining: nil, lastEstimateG: 31.4),
                  canAdopt: false),
            // A reel set on the PRINTER's own screen: it reports the material and colour but no amount, and we hold no
            // record, so the hub asks how full it is (nothing is ever guessed). Tapping an answer adopts it.
            .init(slot: 3, reel: nil, canAdopt: true,
                  loaded: .init(type: "PLA", name: "Snapmaker PLA Orange", remainingPct: nil),
                  fullnessAsk: true, fullnessChoices: Self.fullnessChoices)])
        let a1 = PrinterFilament(printerId: "a1", slots: [
            .init(slot: 0, reel: reel("01MOCKREELA1", "Bambu PLA Basic White", "PLA", state: "empty",
                                      confidence: "empty",
                                      "The printer ran out of filament on this reel, so it is empty. Whatever was "
                                      + "left on the core is not usable.",
                                      remaining: .init(grams: 0, metres: 0, marginG: 0, marginM: 0)),
                  canAdopt: false)])
        return ["sv08-max": sv08, "u1": u1, "a1": a1]
    }

    /// The four answers the hub offers, with its own labels.
    static let fullnessChoices: [PrinterFilament.Slot.FullnessChoice] = [
        .init(fraction: 1.0, label: "Full"), .init(fraction: 0.75, label: "¾"),
        .init(fraction: 0.5, label: "½"), .init(fraction: 0.25, label: "¼")]

    func setFullness(printerId: String, slot: Int, fraction: Double) async throws -> PrinterFilament.Slot {
        guard filamentAvailable else { throw HubError.notFound }
        if filamentByPrinter.isEmpty { filamentByPrinter = Self.fixtureFilament() }
        guard Self.fullnessChoices.contains(where: { $0.fraction == fraction }) else {
            throw HubError.server(status: 422, message: "That is not one of the choices. Pick full, three quarters, half or a quarter.")
        }
        guard let f = filamentByPrinter[printerId], let i = f.slots.firstIndex(where: { $0.slot == slot }),
              f.slots[i].fullnessAsk == true else {
            throw HubError.server(status: 409, message: "Nothing here needs asking. Reload the page.")
        }
        // The hub adopts the slot, so material and colour come from the printer; grams left = fraction x nominal weight.
        let grams = fraction * 1000
        let made = FilamentReel(
            id: "01MOCKREELFULLNESS\(slot)", name: f.slots[i].loaded?.name ?? "Reel", state: "active",
            material: f.slots[i].loaded?.type ?? "PLA", confidence: "counted",
            confidenceText: "Counted from the \(Int(grams)) g you said was on it. That is your estimate, not a measurement; "
                + "weigh the reel to reset it.",
            remaining: .init(grams: grams, metres: (grams / 2.98 * 10).rounded() / 10, marginG: 50, marginM: 16.8),
            lastEstimateG: nil, startWeightG: grams, startWeightSource: "your answer, how full it was", spoolWeightG: nil)
        var slots = f.slots
        slots[i] = .init(slot: slot, reel: made, canAdopt: false, loaded: f.slots[i].loaded)
        filamentByPrinter[printerId] = PrinterFilament(printerId: f.printerId, slots: slots)
        return slots[i]
    }

    func printerFilament(printerId: String) async throws -> PrinterFilament {
        guard filamentAvailable else { throw HubError.notFound }
        if filamentByPrinter.isEmpty { filamentByPrinter = Self.fixtureFilament() }
        guard let f = filamentByPrinter[printerId] else {
            // A printer with no reels set up: an EMPTY slot list, not an error. The SV08 Max reports no slots of
            // its own and the A1 reports no per-print usage, so "nothing here yet" is the ordinary answer.
            return PrinterFilament(printerId: printerId, slots: [], spoolman: SpoolmanPresence(available: spoolmanPrinters.contains(printerId)))
        }
        var out = f
        out.spoolman = SpoolmanPresence(available: spoolmanPrinters.contains(printerId))
        return out
    }

    func weighReel(id: String, _ weighIn: FilamentWeighIn) async throws -> FilamentReel {
        guard filamentAvailable else { throw HubError.notFound }
        if filamentByPrinter.isEmpty { filamentByPrinter = Self.fixtureFilament() }
        // The whole reel on the scales needs the spool's weight off it, as the hub does.
        guard let grams = weighIn.remainingG
                ?? weighIn.grossWeightG.map({ $0 - (weighIn.spoolWeightG ?? 190) }) else {
            throw HubError.server(status: 422, message: "Give either the filament weight or the whole reel's weight.")
        }
        guard grams >= 0 else {
            throw HubError.server(status: 422, message: "The reel weighs less than the empty spool you gave.")
        }
        for (pid, f) in filamentByPrinter {
            guard let i = f.slots.firstIndex(where: { $0.reel?.id == id }), var r = f.slots[i].reel else { continue }
            var slots = f.slots
            // A weigh-in is a MEASUREMENT: it clears the question, re-activates the reel and takes the
            // confidence to `weighed`, exactly as the hub does.
            let gpm = r.remaining.map { $0.grams / max($0.metres, 0.001) } ?? 2.98
            r.state = "active"
            r.confidence = "weighed"
            r.confidenceText = "You weighed this reel, so the figure is as good as your scale."
            r.remaining = .init(grams: grams, metres: (grams / gpm * 10).rounded() / 10, marginG: 5, marginM: 1.7)
            r.lastEstimateG = nil
            slots[i].reel = r
            filamentByPrinter[pid] = PrinterFilament(printerId: f.printerId, slots: slots)
            return r
        }
        throw HubError.notFound
    }

    func setReelColour(printerId: String, slot: Int, hex: String) async throws -> FilamentReel {
        guard filamentAvailable else { throw HubError.notFound }
        if filamentByPrinter.isEmpty { filamentByPrinter = Self.fixtureFilament() }
        guard let f = filamentByPrinter[printerId], let i = f.slots.firstIndex(where: { $0.slot == slot }),
              f.slots[i].colourSavedIn == "hub", var r = f.slots[i].reel else {
            throw HubError.server(status: 409, message: "There is no reel in that slot to give a colour to. Add the reel first, then set its colour.")
        }
        var slots = f.slots
        r.colourHex = hex
        slots[i].reel = r
        var out = f
        out.slots = slots
        filamentByPrinter[printerId] = out
        return r
    }

    func createReel(_ new: FilamentNewReel) async throws -> FilamentReel {
        guard filamentAvailable else { throw HubError.notFound }
        if filamentByPrinter.isEmpty { filamentByPrinter = Self.fixtureFilament() }
        let start = new.startWeightG ?? 1000
        let stated = new.startWeightG != nil
        let made = FilamentReel(
            id: "01MOCKREELNEW\(Int(Date().timeIntervalSince1970))",
            name: [new.brand, new.material, new.colour].compactMap { $0 }.joined(separator: " "),
            state: "active", material: new.material, confidence: "label",
            // Both sentences are the hub's own. The ASSUMED one matters: a 1 kg nobody stated must not be
            // described as a label figure.
            confidenceText: stated
                ? "A new reel at the \(Int(start)) g you gave. That is a stated figure, not a measurement, and real "
                  + "reels vary a little."
                : "A full reel of \(Int(start)) g. Nothing told PrinterPilot what this reel started with, so that is "
                  + "an assumption, not a measurement and not even a label. If it did not start at \(Int(start)) g, "
                  + "correct the starting weight or weigh it.",
            remaining: .init(grams: start, metres: (start / 2.98 * 10).rounded() / 10,
                             marginG: (start * 0.03 * 10).rounded() / 10, marginM: (start * 0.03 / 2.98 * 10).rounded() / 10),
            lastEstimateG: nil, startWeightG: start,
            startWeightSource: stated ? "given by you" : "assumed: a 1 kg reel, because nothing said otherwise",
            spoolWeightG: nil)
        if let pid = new.printerId, let slot = new.slot, let f = filamentByPrinter[pid] {
            var slots = f.slots
            if let i = slots.firstIndex(where: { $0.slot == slot }) {
                slots[i] = .init(slot: slot, reel: made, canAdopt: false)
            } else {
                slots.append(.init(slot: slot, reel: made, canAdopt: false))
            }
            filamentByPrinter[pid] = PrinterFilament(printerId: f.printerId, slots: slots)
        }
        return made
    }
}
