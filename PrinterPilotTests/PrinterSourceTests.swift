import XCTest
@testable import PrinterPilot

/// A printer's own macros and config, read-only, and the maker's open-source firmware on the customer's say-so.
/// The fixtures are the hub's REAL answers (written by its own tests with `WRITE_ASK_WIRE=1`), so a decoder that drifts from the
/// hub fails here or there and not on a phone.
@MainActor
final class PrinterSourceTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
        let url = try XCTUnwrap(Bundle(for: PrinterSourceTests.self).url(forResource: name, withExtension: "json"),
                                "\(name).json is not in the test bundle")
        return try HubCoding.decode(type, from: try Data(contentsOf: url))
    }

    /// REVERT: drop `renamedFrom` from `PrinterMacro` and the screen cannot say that `resume` replaces Klipper's own RESUME_BASE,
    /// which is the whole reason a resume homed Z.
    func testTheMacrosCarryTheirFullBodyAndWhatTheyReplace() throws {
        let m = try decode(PrinterMacros.self, "printer-macros")
        let resume = try XCTUnwrap(m.macros.first { $0.name == "resume" })
        XCTAssertEqual(resume.renamedFrom, "RESUME_BASE")
        XCTAssertTrue(resume.gcode.contains("G28 Z"), "the whole body, not a summary")
        XCTAssertEqual(resume.variables["state"], "idle")
        XCTAssertEqual(m.count, m.macros.count)
    }

    /// Nothing is hidden silently: the options are named, the values are not there. REVERT: drop `hidden` or its `where` key.
    func testWhatWasHiddenIsNamedAndNeverValued() throws {
        let m = try decode(PrinterMacros.self, "printer-macros")
        XCTAssertEqual(Set(m.hidden.map(\.option)), ["X-Api-Key", "variable_api_key"])
        XCTAssertEqual(m.hidden.first?.place, "in macro notify", "the CodingKey maps the hub's `where`")
        let notify = try XCTUnwrap(m.macros.first { $0.name == "notify" })
        XCTAssertFalse(notify.gcode.contains("Zq81xkd9"), "the invented key never reaches the phone")
        XCTAssertTrue(notify.gcode.contains("[hidden]"))
        XCTAssertNotNil(m.note)
    }

    func testTheConfigFileListSaysWhichCanBeRead() throws {
        let f = try decode(PrinterConfigFiles.self, "printer-config-files")
        XCTAssertEqual(f.count, f.files.count)
        XCTAssertTrue(try XCTUnwrap(f.files.first { $0.path == "printer.cfg" }).readable)
        let json = try XCTUnwrap(f.files.first { $0.path == "gcode_profile.json" })
        XCTAssertFalse(json.readable)
        XCTAssertNotNil(json.whyNot)
    }

    func testAConfigFileKeepsEverythingButTheCredentialValue() throws {
        let t = try decode(PrinterConfigText.self, "printer-config-file")
        XCTAssertTrue(t.text.contains("serial: /dev/x"))
        XCTAssertFalse(t.text.contains("s3cretSpoolman99"))
        XCTAssertEqual(t.hidden.first?.option, "api_key")
        XCTAssertEqual(t.hidden.first?.place, "[spoolman]")
    }

    func testTheMakersFirmwareIsOfferedNotDownloaded() throws {
        let v = try decode(VendorSourceList.self, "printer-source")
        XCTAssertEqual(v.repos.map(\.name), ["Snapmaker/u1-klipper", "Snapmaker/u1-moonraker"])
        XCTAssertTrue(v.downloaded.isEmpty, "listing downloads nothing")
        XCTAssertEqual(v.repos.first?.license, "GPL-3.0")
    }

    /// A downloaded file names its repository, path and revision, so an answer can cite them and never blur them with a macro.
    func testADownloadedFileNamesRepositoryPathAndRevision() throws {
        let f = try decode(VendorSourceFile.self, "printer-source-file")
        XCTAssertEqual(f.repository, "Snapmaker/u1-klipper")
        XCTAssertEqual(f.path, "klippy/extras/purifier.py")
        XCTAssertEqual(f.revision.count, 40)
        XCTAssertTrue(f.url.contains(f.revision))
        XCTAssertTrue(f.downloadedNow)
    }

    // MARK: the question

    /// REVERT: leave `include_secrets` out of the subject and the toggle does nothing; make it default true and passwords go
    /// to the assistant without the customer choosing it.
    func testTheSubjectIsPrinterScopedAndSecretsAreOffUnlessChosen() {
        let off = AskWhySubject.printer(id: "sv08", source: [], includeSecrets: false).json
        XCTAssertEqual(off["kind"] as? String, "printer")
        XCTAssertEqual(off["printer"] as? String, "sv08")
        XCTAssertEqual(off["include_secrets"] as? Bool, false)
        let on = AskWhySubject.printer(id: "sv08", source: [VendorSourceRef(repo: "r", path: "p.py")], includeSecrets: true).json
        XCTAssertEqual(on["include_secrets"] as? Bool, true)
        XCTAssertEqual((on["source"] as? [[String: String]])?.first, ["repo": "r", "path": "p.py"])
    }

    /// Seeing a value and sending it to the assistant are two switches. REVERT: make `askSubject` use `includeSecrets` again.
    func testShowingSecretsDoesNotSendThemToTheAssistantUntilAskedSeparately() async {
        let hub = MockHub(ticking: false)
        let m = PrinterSourceModel(printerId: "sv08", hub: { hub })
        await m.load()
        await m.setIncludeSecrets(true)
        XCTAssertEqual(m.askSubject, .printer(id: "sv08", source: [], includeSecrets: false), "displayed, not shared")
        m.setShareSecretsWithAssistant(true)
        XCTAssertEqual(m.askSubject, .printer(id: "sv08", source: [], includeSecrets: true))
        await m.setIncludeSecrets(false)
        XCTAssertFalse(m.shareSecretsWithAssistant, "hiding again withdraws the permission")
        XCTAssertEqual(m.askSubject, .printer(id: "sv08", source: [], includeSecrets: false))
    }

    func testSharingCannotBeSwitchedOnWhileTheValuesAreHidden() async {
        let m = PrinterSourceModel(printerId: "sv08", hub: { MockHub(ticking: false) })
        m.setShareSecretsWithAssistant(true)
        XCTAssertFalse(m.shareSecretsWithAssistant)
    }

    /// A new visit to the screen is a new model: both switches start off.
    func testANewVisitStartsWithBothOff() {
        let m = PrinterSourceModel(printerId: "sv08", hub: { nil })
        XCTAssertFalse(m.includeSecrets)
        XCTAssertFalse(m.shareSecretsWithAssistant)
    }

    func testTheModelStartsWithSecretsHiddenAndNamesWhatIsHidden() async {
        let hub = MockHub(ticking: false)
        let m = PrinterSourceModel(printerId: "sv08", hub: { hub })
        await m.load()
        XCTAssertFalse(m.includeSecrets)
        XCTAssertEqual(m.macros?.hidden.map(\.option), ["variable_api_key"])
        XCTAssertTrue(m.macros?.note?.contains("variable_api_key") == true)
        XCTAssertEqual(m.askSubject, .printer(id: "sv08", source: [], includeSecrets: false))
    }

    /// REVERT: make `setIncludeSecrets` only flip the flag without re-reading, and the screen keeps showing hidden values.
    func testIncludingSecretsRereadsAndSendsThemAlongWithTheQuestion() async {
        let hub = MockHub(ticking: false)
        let m = PrinterSourceModel(printerId: "sv08", hub: { hub })
        await m.load()
        await m.setIncludeSecrets(true)
        XCTAssertTrue(m.macros?.hidden.isEmpty == true)
        XCTAssertNil(m.macros?.note)
    }

    /// Nothing is downloaded until the customer taps for a file; then the file is offered to the assistant by name.
    /// REVERT: fetch in `load()`, or leave the fetched file out of `downloadedRefs`.
    func testNothingIsDownloadedUntilAskedAndThenTheAssistantCanReadThatFile() async {
        let hub = MockHub(ticking: false)
        let m = PrinterSourceModel(printerId: "sv08", hub: { hub })
        await m.load()
        XCTAssertTrue(m.fetched.isEmpty)
        XCTAssertTrue(m.downloadedRefs.isEmpty)
        let repo = try! XCTUnwrap(m.vendor?.repos.first)
        m.vendorPath = "klippy/extras/purifier.py"
        await m.fetchFile(repo: repo)
        XCTAssertEqual(m.fetched.count, 1)
        XCTAssertEqual(m.downloadedRefs, [VendorSourceRef(repo: "sovol-klipper", path: "klippy/extras/purifier.py")])
        XCTAssertEqual(m.vendorPath, "")
        XCTAssertNil(m.fetchProblem)
    }

    func testABlankPathDownloadsNothing() async {
        let hub = MockHub(ticking: false)
        let m = PrinterSourceModel(printerId: "sv08", hub: { hub })
        await m.load()
        m.vendorPath = "   "
        await m.fetchFile(repo: m.vendor!.repos[0])
        XCTAssertTrue(m.fetched.isEmpty)
    }

    func testTheAnswerNamesTheMacrosItRestedOn() async {
        let hub = MockHub(ticking: false)
        let m = AskWhyModel(subject: .printer(id: "sv08", source: [], includeSecrets: false), hub: { hub })
        await m.ask("Why did it home Z when I resumed?")
        guard case .answered(let a) = m.phase else { return XCTFail("phase is \(m.phase)") }
        XCTAssertTrue(a.answered)
        XCTAssertTrue(a.basedOn?.contains("macro resume") == true, "the answer names what it read")
        let calls = await hub.askWhyCalls
        XCTAssertEqual(calls.first?.subject, .printer(id: "sv08", source: [], includeSecrets: false))
    }

    /// A printer with nothing to read says so in the hub's words and the screen shows them, rather than an empty list.
    func testAPrinterWithNoMacrosShowsTheHubsSentence() async {
        let hub = StubNoMacros()
        let m = PrinterSourceModel(printerId: "a1", hub: { hub })
        await m.load()
        XCTAssertNil(m.macros)
        XCTAssertEqual(m.macrosProblem, "A Bambu printer has no macros.")
    }
}

private final class StubNoMacros: HubAPI, @unchecked Sendable {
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
    func printerMacros(printerId: String, includeSecrets: Bool) async throws -> PrinterMacros {
        throw HubError.server(status: 404, message: "A Bambu printer has no macros.")
    }
}
