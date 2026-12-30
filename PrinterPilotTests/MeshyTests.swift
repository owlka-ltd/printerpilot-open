import XCTest
@testable import PrinterPilot

/// Making a model with Meshy, on a key the HUB already holds.
///
/// A customer is never asked for an API key - (hard rule). So what these pin first is the absence: no key screen, no key calls,
/// and no Meshy door at all unless the hub already has a key. Then the part a screenshot cannot: that Meshy's refusals reach
/// the screen in Meshy's own words, that a job survives the sheet being closed, and that a generated model is never described
/// as "ready to print" on evidence the hub does not have. Each docstring names the MUTANT that must turn it red.
final class MeshyTests: XCTestCase {

    // MARK: the hard rule: the phone never asks for a key

    private static var root: URL {
        var dir = URL(fileURLWithPath: #filePath)
        for _ in 0..<2 { dir.deleteLastPathComponent() }
        return dir
    }

    private static func swiftFiles(under relative: String) -> [URL] {
        let base = root.appendingPathComponent(relative)
        guard let walk = FileManager.default.enumerator(at: base, includingPropertiesForKeys: nil) else { return [] }
        return walk.compactMap { $0 as? URL }.filter { $0.pathExtension == "swift" }
    }

    /// Every app target's source folder. The share extension and the widgets are customer-facing too.
    private static let appTargets = ["PrinterPilot", "PrinterPilotShare", "PrinterPilotWidgets"]

    /// The iOS twin of the desktop's `the_desktop_never_asks_for_an_ai_key`. Every Swift file of every app target is read,
    /// and none may carry a key prompt, a link to a provider's key console, a call that sends or deletes the Meshy key, or
    /// the old key fields. The needles are built by concatenation so this file does not match itself.
    /// REVERT: bring back `MeshySettingsView`'s key field, `saveMeshyKey`'s PUT, `removeMeshyKey`'s DELETE, or the AI
    /// helpers' `aiKeyField`, and this fails.
    func testThePhoneNeverAsksForAnAIKey() throws {
        let app = Self.swiftFiles(under: "PrinterPilot")
        XCTAssertGreaterThanOrEqual(app.count, 100, "only \(app.count) Swift files found: the scan is not looking at the app")
        let share = Self.swiftFiles(under: "PrinterPilotShare"), widgets = Self.swiftFiles(under: "PrinterPilotWidgets")
        XCTAssertFalse(share.isEmpty, "the share extension's sources were not found")
        XCTAssertFalse(widgets.isEmpty, "the widgets' sources were not found")
        let files = Self.appTargets.flatMap { Self.swiftFiles(under: $0) }
        let needles = [
            "Paste your " + "key",
            "Paste your Meshy " + "connection code",
            "console." + "anthropic.com",
            "platform." + "openai.com",
            "aistudio." + "google.com",
            "meshy.ai/developers/" + "keys",
            "\"PUT\", \"/v1/meshy/" + "key",
            "\"DELETE\", \"/v1/meshy/" + "key",
            "meshyKey" + "Field",
            "aiKey" + "Field",
            "func saveMeshy" + "Key",
            "func removeMeshy" + "Key",
        ]
        var hits: [String] = []
        for f in files {
            let text = try String(contentsOf: f, encoding: .utf8)
            for n in needles where text.contains(n) { hits.append("\(f.lastPathComponent): \(n)") }
        }
        XCTAssertEqual(hits, [], "the phone must never ask a customer for an API key")
    }

    /// NO SECRET-ENTRY FIELD ANYWHERE in the app targets except two, neither of which is a vendor key. A `SecureField` is
    /// the shape of a key prompt, so a new one has to be argued for here, by name, rather than slipped in.
    /// REVERT: add a `SecureField` to any other file (an AI helper or Meshy key screen), or a second secure field to
    /// either excepted file, and this fails.
    func testTheOnlySecretFieldsAreTheHubTokenAndThePrintersAccessCode() throws {
        let secure = "Secure" + "Field("
        // The two explicit exceptions. Each file's helper is the ONLY SecureField in it, and each helper has exactly one
        // caller, named here, so the exception cannot quietly grow into a key prompt.
        let exceptions: [String: (helperCall: String, onlyCaller: String)] = [
            // Settings: the hub's pairing token, typed by the owner to reach his own hub. Not a vendor key.
            "PrinterPilot/Features/Settings/SettingsView.swift": ("secure" + "Field(", "id: \"hubTokenField\""),
            // A printer's settings: the Bambu LAN access code printed on the printer's own screen. Not a vendor key.
            "PrinterPilot/Features/Detail/PrinterSettingsView.swift": ("secure: " + "true", "id: \"settingsAccessCode\""),
        ]
        var checked = 0
        for target in Self.appTargets {
            for f in Self.swiftFiles(under: target) {
                let text = try String(contentsOf: f, encoding: .utf8)
                let count = text.components(separatedBy: secure).count - 1
                guard count > 0 else { continue }
                let relative = f.path.replacingOccurrences(of: Self.root.path + "/", with: "")
                guard let exception = exceptions[relative] else {
                    XCTFail("\(relative) has a secret-entry field; the phone never asks a customer for an API key")
                    continue
                }
                XCTAssertEqual(count, 1, "\(relative): only the one excepted secure field")
                let calls = text.components(separatedBy: "\n").filter { $0.contains(exception.helperCall) && !$0.contains("func ") }
                XCTAssertEqual(calls.count, 1, "\(relative): the secure field has exactly one caller")
                XCTAssertTrue(calls.first?.contains(exception.onlyCaller) ?? false, "\(relative): the caller is \(exception.onlyCaller)")
                checked += 1
            }
        }
        XCTAssertEqual(checked, exceptions.count, "both exceptions were found and checked, so the scan is looking at the app")
    }

    // MARK: the row on the Make tab

    /// No key on the hub: NO Meshy row, and nothing on the screen asks for one. A key on the hub: the row, ready.
    /// MUTANT: offer the row with `.needsSetUp(...)` when `meshyReady` is false (the old "connect your account" row).
    func testTheRowExistsOnlyWhenTheHubHoldsAKey() throws {
        let without = MakeSource.doors(cadReady: true, meshyReady: false).flatMap(\.options)
        XCTAssertFalse(without.contains { $0.id == "meshy" }, "no key on the hub, so no Meshy door")
        for row in without {
            XCTAssertFalse("\(row.title) \(row.blurb) \(row.readiness)".lowercased().contains("meshy"),
                           "nothing on Make may mention Meshy, let alone ask for an account, when the hub has no key: \(row.id)")
        }
        let with = try XCTUnwrap(MakeSource.doors(cadReady: true, meshyReady: true)[0].options.first { $0.id == "meshy" })
        XCTAssertEqual(with.readiness, .ready)
        XCTAssertTrue(with.isTappable)
        XCTAssertFalse(with.title.lowercased().contains("account"), "it is not the customer's account")
    }

    /// The row's tap always opens the Meshy sheet; there is no connect screen to open instead.
    /// REVERT: bring back `MeshyRowTap` / `connectingMeshy` / `MeshyConnectSheet`.
    func testTheMeshyTapOpensTheSheetAndNothingElse() throws {
        let make = try String(contentsOf: Self.root.appendingPathComponent("PrinterPilot/Features/Make/MakeView.swift"), encoding: .utf8)
        let line = try XCTUnwrap(make.components(separatedBy: "\n").first { $0.contains("case \"meshy\":") })
        XCTAssertEqual(line.trimmingCharacters(in: .whitespaces), "case \"meshy\": meshing = true")
        for banned in ["connectingMeshy", "MeshyConnectSheet", "MeshyRowTap"] {
            XCTAssertFalse(make.contains(banned), "MakeView must not carry \(banned)")
        }
    }

    /// The Make tab's flag is the HUB's answer, not a typed value: `available` from the jobs reply when the hub sends it,
    /// otherwise the read-only `stored` flag. MUTANT: return true when the hub throws or is absent, ignore `available`, or
    /// drop the fallback (current hub, which has no `available` yet, would lose Meshy).
    @MainActor func testReadinessIsWhatTheHubSaysAndNeverAGuess() async throws {
        let hub = MockHub()
        let none = await MeshyReadiness.isReady(hub: hub)
        XCTAssertFalse(none, "no key on the hub")
        await hub.setMeshyKeyStored(true)                        // the owner set it on the hub
        let some = await MeshyReadiness.isReady(hub: hub)
        XCTAssertTrue(some)
        await hub.setMeshyReportsAvailable(false)                // today's hub: no `available` field, so fall back to `stored`
        let fallback = await MeshyReadiness.isReady(hub: hub)
        XCTAssertTrue(fallback, "a hub without `available` keeps Meshy through GET /v1/meshy/key")
        await hub.setMeshyKeyStored(false)
        let fallbackNone = await MeshyReadiness.isReady(hub: hub)
        XCTAssertFalse(fallbackNone)
        await hub.setMeshyAvailable(false)                       // an older hub: the routes 404
        let old = await MeshyReadiness.isReady(hub: hub)
        XCTAssertFalse(old, "a hub that cannot be asked is not a hub with a key")
        let nohub = await MeshyReadiness.isReady(hub: nil)
        XCTAssertFalse(nohub)
    }

    /// `available` WINS over `stored` when the hub sends it: a hub that holds a key but says Meshy is unavailable (say an
    /// Owlka-held account switched off) has no door. MUTANT: check `meshyKeyStored()` first.
    func testAvailableFromTheJobsReplyWinsOverStored() async {
        let stub = ReadinessHub(available: false, stored: true)
        let ready = await MeshyReadiness.isReady(hub: stub)
        XCTAssertFalse(ready)
        let yes = await MeshyReadiness.isReady(hub: ReadinessHub(available: true, stored: false))
        XCTAssertTrue(yes)
    }

    /// The jobs reply decodes `available` when present and nil when absent. MUTANT: make the field required (today's hub
    /// would then read as "could not ask") or default it to true.
    func testTheJobsReplysAvailableFieldIsOptional() throws {
        XCTAssertEqual(try MeshyWire.available(from: Data(#"{"jobs":[],"available":true}"#.utf8)), true)
        XCTAssertEqual(try MeshyWire.available(from: Data(#"{"jobs":[],"available":false}"#.utf8)), false)
        XCTAssertNil(try MeshyWire.available(from: Data(#"{"jobs":[]}"#.utf8)))
    }

    // MARK: making a model

    @MainActor private func readyModel(_ hub: MockHub, prompt: String) async throws -> MeshyMakeModel {
        await hub.setMeshyKeyStored(true)
        let m = MeshyMakeModel(hub: { hub }, pollSeconds: 0)
        m.prompt = prompt
        return m
    }

    /// The whole journey against the mock, ending in the Library with the findings attached.
    /// MUTANT: stop following a running job, or drop `libraryId`/`printability` from the finished state.
    @MainActor func testAJobIsFollowedToTheLibraryWithItsFindings() async throws {
        let hub = MockHub()
        let m = try await readyModel(hub, prompt: "a small dragon")
        await m.submit()
        guard case .running(let first) = m.phase else { return XCTFail("expected running, got \(m.phase)") }
        XCTAssertEqual(first.message, "Sending your description to Meshy.")
        await m.follow()
        guard case .done(let job) = m.phase else { return XCTFail("expected done, got \(m.phase)") }
        XCTAssertEqual(job.message, "It is in your Library.")
        let libraryId = try XCTUnwrap(job.libraryId)
        let p = try XCTUnwrap(job.printability)
        XCTAssertTrue(p.ready)
        XCTAssertEqual(p.checks.first { $0.check == "walls" }?.status, "unknown", "wall thickness is never claimed as measured")
        let library = try await hub.library()
        let item = try XCTUnwrap(library.first { $0.id == libraryId })
        XCTAssertEqual(item.sourceSite, "Meshy")
        XCTAssertEqual(item.name, "a small dragon")
        let started = await hub.meshyStarted
        XCTAssertEqual(started, ["a small dragon"])
    }

    /// A job that does not print as it is says so, and the sheet's wording never promises more.
    /// MUTANT: show `ready` as the verdict regardless of the hub's answer.
    @MainActor func testABallThatWillNotPrintIsNotCalledReady() async throws {
        let hub = MockHub()
        let m = try await readyModel(hub, prompt: "a ball")
        await m.submit()
        await m.follow()
        guard case .done(let job) = m.phase else { return XCTFail("expected done, got \(m.phase)") }
        let p = try XCTUnwrap(job.printability)
        XCTAssertFalse(p.ready)
        XCTAssertTrue(p.summary.hasPrefix("It will not print as it is:"), p.summary)
        XCTAssertEqual(p.checks.first { $0.check == "base" }?.status, "fail")
        XCTAssertEqual(p.verdict, .blocked)
        XCTAssertEqual(MeshyResultView.headline(p.verdict), "Needs work before it will print")
        XCTAssertEqual(MeshyCheckWords.label("fail"), "Will not print")
        XCTAssertEqual(MeshyCheckWords.label("unknown"), "Not measured", "an unmeasured check must never read as a pass")
        XCTAssertNotEqual(MeshyCheckWords.label("unknown"), MeshyCheckWords.label("pass"))
    }

    /// The headline is about what was FOUND, not about `ready`: with no printer named the hub says `ready: false` because it
    /// could not fit the bed, and "needs work" would be wrong about a part nothing was found wrong with.
    /// MUTANT: lead with `ready` alone, or call an unreadable file a clean one.
    func testTheHeadlineSeparatesBlockedFromNotCheckedFromNothingFound() {
        func check(_ id: String, _ status: String) -> MeshyCheck { MeshyCheck(status: status, check: id, sentence: "s") }
        func printability(ready: Bool, _ checks: [MeshyCheck]) -> MeshyPrintability {
            MeshyPrintability(ready: ready, summary: "s", checks: checks, bedNote: nil, measured: nil)
        }
        XCTAssertEqual(printability(ready: false, [check("base", "fail"), check("walls", "unknown")]).verdict, .blocked)
        XCTAssertEqual(printability(ready: false, [check("bed", "unknown"), check("walls", "unknown"), check("base", "pass")]).verdict,
                       .nothingFound, "a bed nobody named is not a defect in the model")
        XCTAssertEqual(printability(ready: true, [check("walls", "unknown")]).verdict, .nothingFound)
        XCTAssertEqual(printability(ready: false, []).verdict, .couldNotCheck, "a file the hub could not read is not a clean one")
        XCTAssertEqual(MeshyResultView.headline(.couldNotCheck), "I could not check this one")
    }

    /// 402 and a failed task reach the screen as the hub's sentence plus Meshy's own words, unchanged.
    /// MUTANT: build the failure from `message` only (Meshy's words lost), or swallow `error`.
    @MainActor func testMeshysOwnWordsReachTheScreenUnchanged() async throws {
        let hub = MockHub()
        let credits = try await readyModel(hub, prompt: "a vase, credits please")
        await credits.submit()
        await credits.follow()
        guard case .failed(let f) = credits.phase else { return XCTFail("expected failed, got \(credits.phase)") }
        XCTAssertEqual(f.reason, "Meshy has run out of credits.")
        XCTAssertEqual(f.meshySaid, "Insufficient credits to perform this task.")
        XCTAssertEqual(f.fix, "The Meshy account this hub uses has run out of credits.")
        let crate = try await readyModel(hub, prompt: "a crate full of fruit")
        await crate.submit()
        await crate.follow()
        guard case .failed(let g) = crate.phase else { return XCTFail("expected failed, got \(crate.phase)") }
        XCTAssertEqual(g.meshySaid, "The uploaded image is too complex for 3D generation.")
        let after = try await hub.library()
        XCTAssertTrue(after.allSatisfy { $0.sourceSite != "Meshy" }, "a failed job adds nothing to the Library")
        crate.reset()
        XCTAssertEqual(crate.phase, .form)
        XCTAssertEqual(crate.prompt, "a crate full of fruit", "the description is kept so it can be changed, not retyped")
    }

    /// Asking with no key on the hub is refused by the hub in words, and nothing is started. MUTANT: skip the key check in the mock
    /// or the model: a job would start on a Mac with no key.
    @MainActor func testNoKeyMeansNothingIsStarted() async throws {
        let hub = MockHub()
        let m = MeshyMakeModel(hub: { hub }, pollSeconds: 0)
        m.prompt = "a vase"
        await m.submit()
        guard case .failed(let f) = m.phase else { return XCTFail("expected failed, got \(m.phase)") }
        XCTAssertEqual(f.reason, "No Meshy key is stored on this Mac.")
        let started = await hub.meshyStarted
        XCTAssertEqual(started, [])
    }

    /// The submit button's rule. MUTANT: allow blank or over-long descriptions.
    @MainActor func testTheButtonRule() {
        let m = MeshyMakeModel(hub: { nil })
        XCTAssertFalse(m.canSubmit)
        m.prompt = "   "
        XCTAssertFalse(m.canSubmit)
        m.prompt = String(repeating: "a", count: 800)
        XCTAssertTrue(m.canSubmit)
        m.prompt = String(repeating: "a", count: 801)
        XCTAssertFalse(m.canSubmit, "Meshy's own limit is 800 characters")
    }

    /// Closing the sheet stops the ASKING, never the job; coming back finds it. MUTANT: cancel the job on cancel, or
    /// make `resumeIfRunning` do nothing (a customer who left would come back to a blank form).
    @MainActor func testALeftJobIsFoundAgainAndNotDoubled() async throws {
        let hub = MockHub()
        let first = try await readyModel(hub, prompt: "a vase")
        await first.submit()
        let watcher = Task { await first.follow() }
        watcher.cancel()                                          // the sheet closed
        await watcher.value
        let jobs = try await hub.meshyJobs()
        XCTAssertEqual(jobs.count, 1)
        XCTAssertTrue(jobs[0].isRunning, "closing the sheet must not end the job")
        let back = MeshyMakeModel(hub: { hub }, pollSeconds: 0)
        await back.resumeIfRunning()
        guard case .running(let job) = back.phase else { return XCTFail("expected running, got \(back.phase)") }
        XCTAssertEqual(job.id, jobs[0].id)
        XCTAssertEqual(back.prompt, "a vase")
        await back.follow()
        XCTAssertTrue(back.phase.isDoneForTest)
        // A second tap on the same description while it runs is the same job, not a second payment.
        let again = try await readyModel(hub, prompt: "a vase")
        await again.submit()
        await again.submit()
        let started = await hub.meshyStarted
        XCTAssertEqual(started.filter { $0 == "a vase" }.count, 2, "once for the first job, once for the deliberate repeat after it finished")
    }

    /// Losing touch is not failing: the job is fine on the Mac. MUTANT: turn a run of failed questions into `.failed`.
    @MainActor func testLosingTouchIsNotAFailedJob() async throws {
        let stub = TroubledMeshyHub()
        let m = MeshyMakeModel(hub: { stub }, pollSeconds: 0)
        m.prompt = "a vase"
        await m.submit()
        await m.follow()
        XCTAssertEqual(m.phase, .lostTouch(prompt: "a vase"))
        XCTAssertEqual(stub.asked, MeshyMakeModel.patience)
        XCTAssertEqual(m.trouble, "Having trouble reaching your Mac. The model is still being made.")
    }

    // MARK: the wire

    /// A 401 here is the HUB refusing the phone and a 422 with `meshy_said` is Meshy's refusal; they must not be confused,
    /// or a rejected key sends the customer to re-pair their phone. MUTANT: treat every non-2xx as a MeshyFailure.
    func testTheWireKeepsTheHubsRefusalAndMeshysApart() throws {
        XCTAssertThrowsError(try MeshyWire.result(status: 401, data: Data())) { XCTAssertEqual($0 as? HubError, .unauthorized) }
        XCTAssertThrowsError(try MeshyWire.result(status: 404, data: Data("404: Not Found".utf8))) {
            XCTAssertEqual($0 as? HubError, .notFound, "a hub WITHOUT the routes")
        }
        let body = #"{"reason":"Meshy did not accept your API key.","fix":"Paste it again.","meshy_said":"Unauthorized"}"#
        XCTAssertThrowsError(try MeshyWire.result(status: 422, data: Data(body.utf8))) {
            XCTAssertEqual($0 as? MeshyFailure, MeshyFailure(status: 422, reason: "Meshy did not accept your API key.",
                                                             fix: "Paste it again.", meshySaid: "Unauthorized"))
        }
        let job = #"{"reason":"No such Meshy job.","fix":"","meshy_said":""}"#
        XCTAssertThrowsError(try MeshyWire.result(status: 404, data: Data(job.utf8))) {
            XCTAssertEqual(($0 as? MeshyFailure)?.status, 404, "a 404 WITH the hub's reason is a real answer")
        }
        XCTAssertNoThrow(try MeshyWire.result(status: 202, data: Data("{}".utf8)))
    }

    /// The exact JSON the hub sends (copied from hub/tests/test_meshy.py's wire-shape test) decodes with nothing dropped.
    /// MUTANT: rename a field in `MeshyJob`/`MeshyPrintability` so a real answer stops decoding.
    func testAJobDecodesFromTheHubsJSON() throws {
        let json = """
        {"id":"mj-1","state":"done","stage":"done","message":"It is in your Library.","prompt":"a vase","progress":100,
         "credits":20,"elapsed_s":95,"created_at":"2025-04-06T10:00:00Z","updated_at":"2025-04-06T10:01:35Z",
         "meshy_task_id":"t-1","library_id":"m-abc",
         "printability":{"ready":false,"summary":"It will not print as it is: x","checks":[{"check":"base","status":"fail","sentence":"x","measurement":{"base_area_mm2":0}}],
           "bed":null,"bed_note":"No printer was named, so I do not know the bed size.","measured":{"size_mm":[40.0,40.0,40.5],"triangles":720,"volume_cm3":33.5}},
         "error":null}
        """
        let job = try HubCoding.decode(MeshyJob.self, from: Data(json.utf8))
        XCTAssertEqual(job.elapsedS, 95)
        XCTAssertEqual(job.libraryId, "m-abc")
        XCTAssertEqual(job.printability?.bedNote, "No printer was named, so I do not know the bed size.")
        XCTAssertEqual(job.printability?.measured?.sizeMm, [40, 40, 40.5])
        XCTAssertEqual(job.printability?.measured?.volumeCm3, 33.5)
        let failed = #"{"id":"mj-2","state":"failed","stage":"failed","message":"m","prompt":"p","progress":null,"credits":null,"elapsed_s":3,"meshy_task_id":null,"library_id":null,"printability":null,"error":{"reason":"r","fix":"f","meshy_said":"words"}}"#
        let f = try HubCoding.decode(MeshyJob.self, from: Data(failed.utf8))
        XCTAssertEqual(f.error, MeshyJobError(reason: "r", fix: "f", meshySaid: "words"))
        XCTAssertTrue(f.isFailed)
        XCTAssertEqual(MeshyMakeModel.finished(f), .failed(MeshyFailure(status: 0, reason: "r", fix: "f", meshySaid: "words")))
    }
}

private extension MeshyMakeModel.Phase {
    var isDoneForTest: Bool { if case .done = self { return true } else { return false } }
}

/// A hub whose Meshy answers start fine and then stop: the shape of a phone walking out of range mid-job.
private final class TroubledMeshyHub: HubAPI, @unchecked Sendable {
    var isMock: Bool { true }
    var asked = 0
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }

    func startMeshy(prompt: String, printerId: String?) async throws -> MeshyJob {
        MeshyJob(id: "mj-1", state: "running", stage: "generating", message: "m", prompt: prompt, progress: 10, credits: nil,
                 elapsedS: 5, meshyTaskId: "t", libraryId: nil, printability: nil, error: nil)
    }
    func meshyJob(id: String) async throws -> MeshyJob {
        asked += 1
        throw HubError.transport("out of range")
    }
}

/// A hub that answers only the two readiness questions, to pin which one wins.
private final class ReadinessHub: HubAPI, @unchecked Sendable {
    let available: Bool?
    let stored: Bool
    init(available: Bool?, stored: Bool) { self.available = available; self.stored = stored }
    var isMock: Bool { true }
    func printers() async throws -> [Printer] { [] }
    func printer(id: String) async throws -> Printer { throw HubError.notFound }
    func stream(printerId: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func discover() async throws -> [DiscoveredPrinter] { [] }
    func catalogue() async throws -> Catalogue { Catalogue(brands: []) }
    func addPrinter(_ request: AddPrinterRequest) async throws -> Printer { throw HubError.notFound }
    func updatePrinter(id: String, patch: PrinterPatch) async throws -> Printer { throw HubError.notFound }
    func deletePrinter(id: String, keepHistory: Bool) async throws -> DeleteReport { DeleteReport() }
    func send(_ command: CommandRequest, to printerId: String) async throws -> CommandOutcome { .sent }
    func recordings(printerId: String) async throws -> [Recording] { [] }
    func recordingIndex(jobId: String) async throws -> [IndexEntry] { [] }
    func imageData(urlString: String) async throws -> Data { Data() }
    func liveFrames(urlString: String) -> AsyncThrowingStream<Data, Error> { AsyncThrowingStream { $0.finish() } }
    func health() async throws -> HubHealth { throw HubError.notFound }

    func meshyJobsAvailable() async throws -> Bool? { available }
    func meshyKeyStored() async throws -> Bool { stored }
}
