import XCTest
@testable import PrinterPilot

/// The CLEAR items from the iPhone screen audit: one ETA, one label per action, paused says paused, no raw hub text,
/// one number format, tidy alerts, honest offline cameras, one name per file, a 3D view on every surface.
final class ScreenAuditFixesTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_790_000_000)

    private func printer(_ id: String, state: PrinterState, online: Bool = true, job: Printer.Job? = nil) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed,
                tier: .control, online: online, state: state, job: job,
                cameras: [.init(id: "\(id)-cam", name: id, liveUrl: "mock://live/\(id)", snapshotUrl: "mock://snapshot/\(id)")],
                alerts: [], capabilities: ["resume"])
    }

    private func makeRun(_ state: String = "in_progress", file: String = "part.gcode", printer: String? = "sv08") -> PrintRun {
        PrintRun(printId: "p1", file: file, startedAt: now.addingTimeInterval(-3600), endedAt: state == "in_progress" ? nil : now,
                 durationS: 600, state: state, frames: 1, hasVideo: false, flags: [], segments: [], printerId: printer)
    }

    // 1. PAUSED SAYS PAUSED ------------------------------------------------------------------------------------------

    /// MUTATION: make `liveHeadline` return `(headline, headlineTone)` unconditionally. Print details then says
    /// "Printing now" over a paused printer again and this goes red.
    func testPrintDetailsHeadlineFollowsThePrintersLiveState() {
        let r = makeRun()
        let d = JobDetailBuilder.build(run: r, attempts: [], printerName: "SV08", now: now)
        XCTAssertEqual(d.headline, "Printing now")
        let job = Printer.Job(file: "part.gcode", startedAt: nil, progress: 0.5, layer: nil, totalLayers: nil, etaAt: nil)
        XCTAssertEqual(d.liveHeadline(run: r, printer: printer("sv08", state: .paused, job: job)).text, "Paused")
        XCTAssertEqual(d.liveHeadline(run: r, printer: printer("sv08", state: .paused, job: job)).tone, .warning)
        XCTAssertEqual(d.liveHeadline(run: r, printer: printer("sv08", state: .printing, job: job)).text, "Printing now")
        XCTAssertEqual(d.liveHeadline(run: r, printer: nil).text, "Printing now", "no printer to ask: the record stands")
        // A FINISHED print is never re-worded by whatever its printer is doing later.
        let done = makeRun("complete")
        let dd = JobDetailBuilder.build(run: done, attempts: [], printerName: "SV08", now: now)
        XCTAssertEqual(dd.liveHeadline(run: done, printer: printer("sv08", state: .paused, job: job)).text, dd.headline)
    }

    // 2. ONE ETA -----------------------------------------------------------------------------------------------------

    /// MUTATION: build `finishWords` any other way than `etaSlot` (say `Format.weekdayTime(finish)`). Jobs then words
    /// the finish differently from Printers, and this goes red.
    func testJobsAndPrintersWordTheFinishWithTheSameCall() {
        let job = Printer.Job(file: "part.gcode", startedAt: nil, progress: 0.4, layer: nil, totalLayers: nil,
                              etaAt: now.addingTimeInterval(5_000), etaStr: "Tue 01:59")
        let p = printer("sv08", state: .printing, job: job)
        let plan = QueuePlan.derive(printers: [p], now: now)
        let printersSays = EtaInfo.etaSlot(job: job, now: now)?.words
        XCTAssertEqual(printersSays, FinishWords.text(now.addingTimeInterval(5_000), now: now),
                       "worded from the instant, never the hub's own string")
        XCTAssertEqual(plan.running.first?.finishWords, printersSays)
        XCTAssertEqual(plan.lastFinishWords, printersSays, "the 'Everything done by' subtitle uses it too")
    }

    func testTheSubtitleNamesTheLatestFinishersOwnWords() {
        let early = Printer.Job(file: "a.gcode", startedAt: nil, progress: 0.9, layer: nil, totalLayers: nil,
                                etaAt: now.addingTimeInterval(600), etaStr: "Early words")
        let late = Printer.Job(file: "b.gcode", startedAt: nil, progress: 0.2, layer: nil, totalLayers: nil,
                               etaAt: now.addingTimeInterval(9_000), etaStr: "Late words")
        let plan = QueuePlan.derive(printers: [printer("a", state: .printing, job: early), printer("b", state: .printing, job: late)], now: now)
        let words = [600.0, 9_000].map { FinishWords.text(now.addingTimeInterval($0), now: now) }
        XCTAssertEqual(plan.lastFinishWords, words[1])
        XCTAssertEqual(plan.running.map(\.finishWords), words)
    }

    // 3. ONE LABEL PER ACTION ----------------------------------------------------------------------------------------

    /// MUTATION: put `title: "3D"` back on any `SeeModelButton(` call, or change the default. The source scan goes red.
    func testEverySeeModelButtonUsesTheOneWording() throws {
        XCTAssertEqual(SeeModelButton.defaultTitle, "3D view")
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PrinterPilot/Features")
        let files = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)!.compactMap { $0 as? URL }
            .filter { $0.pathExtension == "swift" }
        var calls = 0
        for f in files {
            let text = try String(contentsOf: f, encoding: .utf8)
            for line in text.split(separator: "\n") where line.contains("SeeModelButton(") && !line.contains("struct ") {
                calls += 1
                XCTAssertFalse(line.contains("title:"), "\(f.lastPathComponent): \(line)")
            }
        }
        XCTAssertGreaterThan(calls, 6)
    }

    // 4. ONE WORD PAIR -----------------------------------------------------------------------------------------------

    func testTheToolLabelsAreOneWordPair() {
        XCTAssertEqual(FileToolsLabels.slicer, "Slicer settings")
        XCTAssertEqual(FileToolsLabels.cad, "CAD options")
    }

    // 5. NO RAW HUB TEXT ---------------------------------------------------------------------------------------------

    private func entries(_ n: Int) -> [IndexEntry] {
        (0..<n).map { IndexEntry(at: now.addingTimeInterval(Double($0)), layer: $0, state: .printing, thumbUrl: "t\($0)", frameUrl: "f\($0)") }
    }

    /// MUTATION: interpolate `said(firstFailure!)` back into the note, or drop the `stillRecording` test.
    func testARunningPrintsMissingSegmentSaysNothingAndNeverQuotesTheHub() {
        guard case .shown(_, let running) = PicturesOutcome.combine(run: makeRun(), results: [.success(entries(3)), .failure(HubError.notFound)])
        else { return XCTFail() }
        XCTAssertNil(running, "the newest segment is not on the hub yet: that is not a fault")
        guard case .shown(_, let finished) = PicturesOutcome.combine(run: makeRun("complete"), results: [.success(entries(3)), .failure(HubError.notFound)])
        else { return XCTFail() }
        XCTAssertNotNil(finished)
        XCTAssertFalse(finished!.contains("The hub does not know"), finished!)
        XCTAssertFalse(finished!.contains("("), "no raw parenthetical")
        // A running print whose ONLY segment is unknown is told plainly, not with the hub's sentence.
        guard case .unavailable(let why, _) = PicturesOutcome.combine(run: makeRun(), results: [.failure(HubError.notFound)]) else { return XCTFail() }
        XCTAssertFalse(why.contains("does not know"), why)
    }

    // 6. ONE NUMBER FORMAT -------------------------------------------------------------------------------------------

    func testPercentAndTemperaturesAreWholeNumbersEverywhere() throws {
        XCTAssertEqual(Format.percent(0.63), "63%")
        XCTAssertEqual(Format.temp(205.0), "205°")
        XCTAssertEqual(Format.heater(.init(current: 205.0, target: 58.0)), "205° / 58°")
        // The printer page used to hand-format "%.1f%%" / "%.1f°"; nothing in it may again.
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("PrinterPilot/Features/Detail/PrinterStatusSection.swift")
        let text = try String(contentsOf: url, encoding: .utf8)
        XCTAssertFalse(text.contains("%.1f%%"))
        XCTAssertFalse(text.contains("%.1f°"))
        XCTAssertFalse(text.contains("%.0f°"))
    }

    // 7. NAMES WRAP AT WORDS -----------------------------------------------------------------------------------------

    func testOneNamePerFileBreaksAtWordsNotInsideThem() {
        XCTAssertEqual(PrintName.of(file: "Robin_SUPPORTS_v3.3mf").title, "Robin SUPPORTS v3")
        let ready = QueueReady(printerId: "p", printerName: "SV08", entryId: "e", entryName: "Dragon_head_v2.gcode",
                               message: "SV08 is free. Start Dragon_head_v2.gcode?")
        XCTAssertEqual(ready.displayMessage, "SV08 is free. Start Dragon head v2?")
    }

    // 8. ALERTS ------------------------------------------------------------------------------------------------------

    private func item(_ text: String, derived: Bool = false, category: AlertCategory = .filamentRunout) -> AlertFeedItem {
        AlertFeedItem(id: "x", printerId: "p", printerName: "P", jobName: nil, category: category, level: .warn,
                      text: text, at: now.addingTimeInterval(-3_600), derived: derived)
    }

    /// MUTATION: return `Format.relative` only for non-derived rows (the old rule), or drop the equal-to-title check.
    func testEveryAlertHasATimeAndNoBodyRepeatsItsTitle() {
        XCTAssertEqual(item("x", derived: true, category: .printerOffline).timeText(now: now), "Now")
        XCTAssertEqual(item("x").timeText(now: now), Format.relative(now.addingTimeInterval(-3_600), now: now))
        XCTAssertNil(item("Filament ran out").bodyText())
        XCTAssertNil(item("  filament ran OUT. ").bodyText())
        XCTAssertEqual(item("Filament ran out, 34% in.").bodyText(), "Filament ran out, 34% in.")
    }

    // 9. OFFLINE CAMERA ----------------------------------------------------------------------------------------------

    func testAnOfflinePrintersPageHasNoLiveLookingCamera() {
        XCTAssertTrue(PrinterCameraCard.showsLive(for: printer("a", state: .idle)))
        XCTAssertFalse(PrinterCameraCard.showsLive(for: printer("a", state: .offline, online: false)))
    }

    // C. NAMES ---------------------------------------------------------------------------------------------------------

    func testNameCleaningIsTheOneRule() {
        XCTAssertEqual(PrintName.clean("phone_stand"), "phone stand")
        XCTAssertEqual(PrintName.clean("  a__b   c "), "a b c")
        XCTAssertEqual(PrintName.of(file: "___.gcode").title, PrintName.unnamed)
    }

    // B. A 3D VIEW ON EVERY SURFACE ----------------------------------------------------------------------------------

    /// MUTATION: make `request` ignore `adaptJob`, or ignore the library. A queued, ready or running twin loses its button.
    func testOneHelperDecidesWhetherAPrintHasAModel() {
        let lib = [LibraryItem(id: "m1", name: "Dragon head", kind: "model", path: "/Mac/Dragon head.stl", location: "folder")]
        XCTAssertNotNil(ModelAccess.request(file: "Dragon_head.gcode", library: lib), "matched by name, any extension")
        XCTAssertNil(ModelAccess.request(file: "Other.gcode", library: lib))
        let prepared = ModelAccess.request(file: "Other.gcode", library: lib, adaptJob: "job-9", printerId: "sv08")
        XCTAssertEqual(prepared?.source, .adaptJob("job-9", name: "Other.gcode"))
        XCTAssertEqual(prepared?.printerId, "sv08")
        XCTAssertNil(ModelAccess.request(file: "Other.gcode", library: lib, adaptJob: ""))
    }

    // A. EACH FILE'S OWN PICTURE -------------------------------------------------------------------------------------

    func testTwoDifferentFilesNeverAskForTheSamePicture() {
        let a = PictureRequest.file(path: "/Mac/owl.stl", kind: "stl")
        let b = PictureRequest.file(path: "/Mac/dragon.stl", kind: "stl")
        XCTAssertNotNil(a.url); XCTAssertNotNil(b.url)
        XCTAssertNotEqual(a.url, b.url)
        let la = PictureRequest.library(LibraryItem(id: "1", name: "owl", kind: "model", path: "/Mac/owl.stl", location: "folder"))
        let lb = PictureRequest.library(LibraryItem(id: "2", name: "dragon", kind: "model", path: "/Mac/dragon.stl", location: "folder"))
        XCTAssertNotEqual(la.url, lb.url)
    }
}
