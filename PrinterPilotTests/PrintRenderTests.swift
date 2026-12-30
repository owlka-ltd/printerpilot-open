import XCTest
@testable import PrinterPilot

/// Tapping a running print's render said "No model to open" with "Not now". A tap on a print's picture now ALWAYS opens something
/// useful in Make. These pin the decision (a pure function), the wire shapes of the find-original answer and of `source.scale`, and
/// the "Printed at 60%" wording.
final class PrintRenderTests: XCTestCase {
    private func gcode(_ state: String, path: String? = nil, sentence: String? = nil, done: Double? = nil, total: Double? = nil) -> PrintFiles.Gcode {
        .init(state: state, name: "16x Wyverns 60pct SV08Max.gcode", sentence: sentence, path: path, done: done, total: total)
    }
    private let file = "16x Wyverns 60pct SV08Max.gcode"

    // MARK: what a tap on the picture opens, and which picture

    /// MUTANT: make `.keptGcode` return `.flatPicture` -- the old behaviour (a flat, unrotatable picture) and this goes red.
    func testTapOpensModelIn3DElseGcodeIn3DElseFlat() {
        let withModel = PrintFiles(gcode: gcode("kept", path: "/g/a.gcode"), source: .init(path: "/m/d.3mf", name: "D", file: "d.3mf", scale: nil))
        XCTAssertEqual(PrintRenderTarget.decide(files: withModel, file: file, library: []).tap, .model3D)
        let gcodeOnly = PrintFiles(gcode: gcode("kept", path: "/g/a.gcode"))
        XCTAssertEqual(PrintRenderTarget.decide(files: gcodeOnly, file: file, library: []).tap, .gcode3D)
        XCTAssertEqual(PrintRenderTarget.decide(files: PrintFiles(gcode: gcode("fetching")), file: file, library: []).tap, .flatPicture)
        XCTAssertEqual(PrintRenderTarget.decide(files: PrintFiles(gcode: gcode("gone")), file: file, library: []).tap, .flatPicture)
        XCTAssertEqual(PrintRenderTarget.decide(files: nil, file: file, library: nil).tap, .flatPicture)
    }

    /// A model linked only by a suffixed name opens in 3D. MUTANT: revert `LibraryMatch.find` to exact-only and this is red.
    func testSuffixedNameLinksLibraryModelAndPrefersItsRender() {
        let lib = [PrinterPilot.LibraryItem(id: "1", name: "Saxon_Helmet", kind: "model", path: "/lib/vh.3mf", bookmark: false)]
        let name = "Saxon_Helmet_120pct_SV08Max_PLA_0.2_17h"
        let t = PrintRenderTarget.decide(files: PrintFiles(gcode: gcode("kept", path: "/g/a.gcode")), file: name, library: lib)
        XCTAssertEqual(t.tap, .model3D)
        let req = PrintRenderRequest(printerId: "p1", file: name)
        XCTAssertEqual(PrintRenderPicture.choose(target: t, request: req).url, PictureRequest.file(path: "/lib/vh.3mf", kind: "3mf", large: true).url)
        // no model: the print's own picture
        let g = PrintRenderTarget.keptGcode(path: "/g/a.gcode", name: name)
        XCTAssertEqual(PrintRenderPicture.choose(target: g, request: req), .currentJob(printerId: "p1", file: name, large: true))
    }

    // MARK: the decision

    /// MUTANT: check `kept` before `source` in `decide` -- a linked model would open the G-code instead and this goes red.
    func testALinkedModelOpensTheModelWithItsScale() {
        let f = PrintFiles(gcode: gcode("kept", path: "/g/a.gcode"),
                           source: .init(path: "/lib/dragon.3mf", name: "Dragon", file: "dragon.3mf", scale: 0.6))
        XCTAssertEqual(PrintRenderTarget.decide(files: f, file: file, library: []),
                       .model(path: "/lib/dragon.3mf", name: "dragon.3mf", scale: 0.6, keptGcodePath: "/g/a.gcode"))
    }

    /// The user screenshot: G-code kept, no model, nothing in the Library of that name. MUTANT: return `.nothingKept` here and red.
    func testAKeptGcodeWithNoModelOpensTheGcodeAndOffersFindTheOriginal() {
        let f = PrintFiles(gcode: gcode("kept", path: "/g/a.gcode"), source: nil, sourceSentence: "not in your Library")
        let t = PrintRenderTarget.decide(files: f, file: file, library: [])
        XCTAssertEqual(t, .keptGcode(path: "/g/a.gcode", name: file))
        XCTAssertTrue(t.offersFindOriginal)
        XCTAssertEqual(PrintRenderTarget.originalNotFoundLine, "Original model not found yet")
        XCTAssertEqual(PrintRenderTarget.findOriginalButton, "Find the original")
    }

    /// MUTANT: drop the `isKept` path check (a `kept` with no path) -- it would claim a G-code it cannot open.
    func testAKeptStateWithNoPathIsNotKept() {
        let t = PrintRenderTarget.decide(files: PrintFiles(gcode: gcode("kept", path: nil)), file: file, library: [])
        guard case .nothingKept = t else { return XCTFail("\(t)") }
    }

    /// MUTANT: make `.model` not offer-free (`offersFindOriginal` true for a model) -- the line would sit beside a found model.
    func testAModelHasNoNotFoundLine() {
        let t = PrintRenderTarget.decide(files: PrintFiles(source: .init(path: "/lib/a.3mf")), file: file, library: nil)
        XCTAssertFalse(t.offersFindOriginal)
    }

    /// The hub's own sentence and progress, and never a "missing" word while fetching.
    /// MUTANT: skip the `missingWording` replacement -- "isn't available" would show during a fetch.
    func testAFetchingGcodeKeepsTheHubSentenceAndProgress() {
        let f = PrintFiles(gcode: gcode("fetching", sentence: "Copying 2 of 9 MB.", done: 2, total: 8))
        XCTAssertEqual(PrintRenderTarget.decide(files: f, file: file, library: []), .fetching(sentence: "Copying 2 of 9 MB.", progress: 0.25))
        let bad = PrintFiles(gcode: gcode("queued", sentence: "The file isn't available."))
        XCTAssertEqual(PrintRenderTarget.decide(files: bad, file: file, library: []),
                       .fetching(sentence: PrintRenderTarget.fetchingFallback, progress: nil))
    }

    /// Nothing kept, nothing known, an old hub: STILL a screen with words, never an alert, and the search is offered.
    /// MUTANT: return an empty sentence from the fallback.
    func testNothingKeptStillOpensAnExplanation() {
        for files in [nil, PrintFiles(), PrintFiles(gcode: gcode("gone", sentence: "The printer no longer has this file."))] {
            let t = PrintRenderTarget.decide(files: files, file: file, library: nil)
            guard case .nothingKept(let said) = t else { return XCTFail("\(t)") }
            XCTAssertTrue(said.contains("MakerWorld"), said)
            XCTAssertTrue(t.offersFindOriginal)
        }
    }

    /// A Library model of the same name still opens (what the tap did before), when the hub linked nothing.
    /// MUTANT: remove the Library step.
    func testALibraryModelOfTheSameNameStillOpens() {
        let lib = [LibraryItem(id: "n", name: "16x Wyverns 60pct SV08Max", kind: "model", detail: nil, path: "/lib/x.3mf")]
        guard case .model(let p, _, let s, _) = PrintRenderTarget.decide(files: nil, file: file, library: lib) else { return XCTFail() }
        XCTAssertEqual(p, "/lib/x.3mf"); XCTAssertNil(s)
    }

    // MARK: wording

    /// MUTANT: use `Int(s * 100)` (truncation): 0.29 would read "Printed at 28%".
    func testPrintedAtWording() {
        XCTAssertEqual(PrintedAt.words(0.6), "Printed at 60%")
        XCTAssertEqual(PrintedAt.words(0.29), "Printed at 29%")  // 0.29 * 100 is 28.999999999999996
        XCTAssertNil(PrintedAt.words(nil))
        XCTAssertNil(PrintedAt.words(0))
        XCTAssertNil(PrintedAt.words(.nan))
    }

    // MARK: decoding

    /// MUTANT: drop `scale` from `PrintFiles.Source` -- nil, red.
    func testSourceScaleDecodes() throws {
        let json = #"{"gcode":{"state":"kept","path":"/g/a.gcode"},"source":{"path":"/lib/a.3mf","scale":0.6},"source_sentence":null}"#
        let f = try HubCoding.decode(PrintFiles.self, from: Data(json.utf8))
        XCTAssertEqual(f.source?.scale, 0.6)
        let none = try HubCoding.decode(PrintFiles.self, from: Data(#"{"source":{"path":"/lib/a.3mf"}}"#.utf8))
        XCTAssertNil(none.source?.scale)
    }

    private let findJSON = #"""
    {"query":"dragon","local":[{"path":"/lib/dragon.3mf","name":"dragon.3mf","where":"Your Library","size":3200000,
      "modified":"2026-09-02T10:00:00Z","library_id":"m-1","score":7.5,"scale":0.6,"why":"Same shape."},
      {"path":"/dl/dragon2.stl","name":"dragon2.stl","where":"Downloads","size":10,"modified":null,"library_id":null,"score":1,"scale":null,"why":""},
      {"nonsense":true}],
     "online":[{"site":"makerworld","title":"Dragon","url":"https://makerworld.com/m/1","thumb_url":"https://x/t.jpg","designer":"D"}],
     "online_note":"Printables could not be searched (timeout).","shape_note":null,"printed_size_mm":[96,64,31],
     "searched":["Your Library","Downloads"]}
    """#

    /// MUTANT: rename `onlineNote`/`printedSizeMm`/`thumbUrl` handling or drop `lossy` -- fields go nil or the bad row kills the list.
    /// RENDER FIRST online: the cover comes through the hub, never from an outside address.
    /// MUTATION: drop `pictureUrl` decoding, or stop refusing a non-hub address.
    func testOnlinePictureIsAHubAddressOnly() throws {
        let json = #"{"query":"x","local":[],"online":[{"site":"makerworld","title":"A","url":"https://makerworld.com/m/1","picture_url":"/v1/print-files/online-picture/abc"},{"site":"printables","title":"B","url":"https://printables.com/m/2","picture_url":"https://evil.example/x.png"}],"searched":[]}"#
        let r = try HubCoding.decode(FindOriginalResult.self, from: Data(json.utf8))
        XCTAssertEqual(r.online[0].pictureUrl, "/v1/print-files/online-picture/abc")
        XCTAssertNil(r.online[1].pictureUrl)
    }

    func testFindOriginalResponseDecodes() throws {
        let r = try HubCoding.decode(FindOriginalResult.self, from: Data(findJSON.utf8))
        XCTAssertEqual(r.query, "dragon")
        XCTAssertEqual(r.local.count, 2, "the malformed row is skipped, not fatal")
        XCTAssertEqual(r.local[0].where, "Your Library")
        XCTAssertEqual(r.local[0].libraryId, "m-1")
        XCTAssertEqual(r.local[0].scale, 0.6)
        XCTAssertNil(r.local[1].scale)
        XCTAssertEqual(r.online.first?.thumbUrl, "https://x/t.jpg")
        XCTAssertEqual(r.onlineNote, "Printables could not be searched (timeout).")
        XCTAssertEqual(r.printedSizeMm, [96, 64, 31])
        XCTAssertEqual(r.searched, ["Your Library", "Downloads"])
    }

    /// Nothing found says WHERE it looked. MUTANT: return the empty string.
    func testNothingFoundNamesThePlacesSearched() {
        let r = FindOriginalResult(searched: ["Your Library", "Downloads", "MakerWorld"])
        let said = FindOriginalWords.nothingFound(r)
        XCTAssertTrue(said.contains("Your Library, Downloads and MakerWorld"), said)
        XCTAssertFalse(FindOriginalWords.hasAnything(r))
        XCTAssertTrue(FindOriginalWords.nothingFound(FindOriginalResult()).contains("MakerWorld and Printables"))
    }

    /// The link body carries the scale and prefers a library id when there is no path. MUTANT: omit `scale`.
    func testLinkBody() throws {
        let b = try PrintFilesBody.link(printerId: "sv08", file: "a.gcode", path: nil, libraryId: "m-1", scale: 0.6)
        let o = try XCTUnwrap(JSONSerialization.jsonObject(with: b) as? [String: Any])
        XCTAssertEqual(o["library_id"] as? String, "m-1"); XCTAssertNil(o["path"]); XCTAssertEqual(o["scale"] as? Double, 0.6)
        let f = try XCTUnwrap(JSONSerialization.jsonObject(with: try PrintFilesBody.findOriginal(printerId: "sv08", file: "a", online: true)) as? [String: Any])
        XCTAssertEqual(f["online"] as? Bool, true)
    }
}
