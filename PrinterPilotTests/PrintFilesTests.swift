import XCTest
@testable import PrinterPilot

/// Prints sent by scripts showed "files aren't available". The hub now links each print to its model and keeps its G-code (`files`
/// on a print row, `GET /v1/print-files`). These pin: the wire shape decodes (and its absence does not break a row), the hub's link
/// beats a name match, a missing link falls back to the name, and a file the hub is still fetching is never described as missing.
final class PrintFilesTests: XCTestCase {
    private static let rowJSON = #"""
    {"print_id":"u1-1","file":"job_0042.gcode","started_at":"2026-10-19T10:00:00Z","ended_at":null,"duration_s":60,
     "state":"in_progress","frames":0,"has_video":false,"flags":[],"segments":[]%@}
    """#

    private func row(files: String?) -> String {
        String(format: Self.rowJSON, files.map { ",\"files\":\($0)" } ?? "")
    }

    private let filesJSON = #"""
    {"gcode":{"state":"kept","name":"job_0042.gcode","sentence":"Kept.","library_id":"m-1","path":"/hub/g/job_0042.gcode",
              "size":1234,"done":10,"total":20,"title":"Lighthouse","settings_count":600,"has_picture":true},
     "source":{"library_id":"m-9","path":"/hub/lib/tall-lighthouse.3mf","name":"Tall lighthouse","file":"tall-lighthouse.3mf",
               "how":"embedded","sentence":"Matched because the G-code names this model."},
     "source_sentence":null}
    """#

    private func library(_ name: String = "job_0042", path: String = "/hub/lib/by-name.3mf") -> [PrinterPilot.LibraryItem] {
        [PrinterPilot.LibraryItem(id: "n", name: name, kind: "model", detail: nil, path: path)]
    }

    // MARK: decoding

    /// MUTANT: drop `case files` from `PrintRun.CodingKeys` (or rename a snake-case field): `run.files` is nil and this goes red.
    func testPrintRunDecodesFiles() throws {
        let run = try HubCoding.decode(PrintRun.self, from: Data(row(files: filesJSON).utf8))
        let f = try XCTUnwrap(run.files)
        XCTAssertEqual(f.gcode?.state, "kept")
        XCTAssertEqual(f.gcode?.path, "/hub/g/job_0042.gcode")
        XCTAssertEqual(f.gcode?.settingsCount, 600)
        XCTAssertEqual(f.gcode?.hasPicture, true)
        XCTAssertEqual(f.source?.path, "/hub/lib/tall-lighthouse.3mf")
        XCTAssertEqual(f.source?.how, "embedded")
        XCTAssertNil(f.sourceSentence)
    }

    /// An older hub sends no `files`: the row must still decode, with nil. MUTANT: make `files` non-optional / throw on absence.
    func testPrintRunWithoutFilesStillDecodes() throws {
        let run = try HubCoding.decode(PrintRun.self, from: Data(row(files: nil).utf8))
        XCTAssertNil(run.files)
        XCTAssertEqual(run.printId, "u1-1")
    }

    /// A `files` of a strange shape costs the row its Files card and nothing more. MUTANT: replace the `try?` decoding in
    /// `PrintFiles.init(from:)` with `try`.
    func testMalformedFilesDoesNotBreakTheRow() throws {
        let run = try HubCoding.decode(PrintRun.self, from: Data(row(files: #"{"gcode":"oops","source":5}"#).utf8))
        XCTAssertNil(run.files?.gcode)
        XCTAssertNil(run.files?.source)
    }

    /// A printer-files row may carry `kept`. MUTANT: drop `kept` from `HubFile`.
    func testHubFileDecodesKept() throws {
        let json = #"{"path":"a.gcode","name":"a.gcode","size":5,"modified":"2026-10-19T10:00:00Z","kept":\#(filesJSON)}"#
        let f = try HubCoding.decode(HubFile.self, from: Data(json.utf8))
        XCTAssertEqual(f.kept?.source?.name, "Tall lighthouse")
        let bare = try HubCoding.decode(HubFile.self, from: Data(#"{"path":"a","name":"a","size":5,"modified":"2026-10-19T10:00:00Z"}"#.utf8))
        XCTAssertNil(bare.kept)
    }

    // MARK: ModelAccess

    private func files() throws -> PrintFiles {
        try XCTUnwrap(HubCoding.decode(PrintRun.self, from: Data(row(files: filesJSON).utf8)).files)
    }

    /// The hub's link wins over a same-name Library model. MUTANT: in `ModelAccess.request`, delete the
    /// `if let linked = linked(...)` line (or move it below the name match).
    func testHubLinkBeatsNameMatch() throws {
        let req = try XCTUnwrap(ModelAccess.request(file: "job_0042", library: library(), printerId: "u1", files: try files()))
        XCTAssertEqual(req.source, .hubPath("/hub/lib/tall-lighthouse.3mf", name: "tall-lighthouse.3mf"))
    }

    /// With no `files` (old hub) the name match still works. MUTANT: make `request` return nil when `files` is nil.
    func testNameMatchStillWorksWithoutALink() {
        let req = ModelAccess.request(file: "job_0042", library: library(), printerId: "u1", files: nil)
        XCTAssertEqual(req?.source, .hubPath("/hub/lib/by-name.3mf", name: "job_0042"))
        // a files object with no source behaves the same
        let none = ModelAccess.request(file: "job_0042", library: library(), printerId: "u1",
                                       files: PrintFiles(gcode: .init(state: "gone"), source: nil, sourceSentence: "No model."))
        XCTAssertEqual(none?.source, .hubPath("/hub/lib/by-name.3mf", name: "job_0042"))
    }

    /// No link and no name match: nothing, never a guess. MUTANT: make `linked` fall back to the gcode path.
    func testNoLinkNoNameIsNil() {
        XCTAssertNil(ModelAccess.request(file: "job_0042", library: [], files: PrintFiles(gcode: .init(state: "kept", path: "/g.gcode"))))
    }

    // MARK: wording while the hub is still fetching

    /// MUTANT: remove `isComing` handling in `PrintFilesCardContent.make` (treat coming as settled), or drop the
    /// `missingWording` guard: the hub's "isn't available" sentence leaks through.
    func testComingNeverSaysMissing() throws {
        for state in ["queued", "fetching", "waiting"] {
            let leaky = PrintFiles(gcode: .init(state: state, sentence: "This file isn't available on your Mac.", done: 5, total: 20))
            let c = try XCTUnwrap(PrintFilesCardContent.make(leaky))
            XCTAssertTrue(c.isComing, state)
            guard case .coming(let said, let p) = c.gcode else { return XCTFail("not coming: \(state)") }
            XCTAssertEqual(said, PrintFilesCardContent.comingFallback)
            XCTAssertEqual(try XCTUnwrap(p), 0.25, accuracy: 0.0001)
            for bad in PrintFilesCardContent.missingWording { XCTAssertFalse(said.lowercased().contains(bad)) }
        }
    }

    /// The hub's own coming sentence is kept, and with no totals the bar is indeterminate (nil). MUTANT: always return
    /// the fallback sentence, or divide by zero total.
    func testComingKeepsHubSentenceAndIndeterminateBar() throws {
        let c = try XCTUnwrap(PrintFilesCardContent.make(PrintFiles(gcode: .init(state: "fetching", sentence: "Copying from the U1.", done: 0, total: 0))))
        XCTAssertEqual(c.gcode, .coming(sentence: "Copying from the U1.", progress: nil))
    }

    /// A settled bad state shows the hub's sentence plainly; and a kept print's layers use the kept path only.
    /// MUTANT: treat `gone` as coming, or let `keptGcodePath` return a path for a non-kept state.
    func testSettledStatesAreShownPlainly() throws {
        let gone = PrintFiles(gcode: .init(state: "gone", sentence: "The printer no longer has this file."),
                              source: nil, sourceSentence: "No model matches.")
        let c = try XCTUnwrap(PrintFilesCardContent.make(gone))
        XCTAssertFalse(c.isComing)
        XCTAssertEqual(c.gcode, .settled(sentence: "The printer no longer has this file."))
        XCTAssertNil(c.modelLine)
        XCTAssertEqual(c.modelSentence, "No model matches.")
        XCTAssertNil(PrintFilesCardContent.keptGcodePath(gone))
        XCTAssertEqual(PrintFilesCardContent.keptGcodePath(try files()), "/hub/g/job_0042.gcode")
        XCTAssertNil(PrintFilesCardContent.make(nil))
    }

    /// The linked model line reads "Model: <name>" with the hub's sentence. MUTANT: change the prefix or drop the sentence.
    func testLinkedModelLine() throws {
        let c = try XCTUnwrap(PrintFilesCardContent.make(try files()))
        XCTAssertEqual(c.modelLine, "Model: Tall lighthouse")
        XCTAssertEqual(c.modelSentence, "Matched because the G-code names this model.")
    }
}
