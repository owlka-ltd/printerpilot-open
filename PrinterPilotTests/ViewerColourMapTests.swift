import XCTest
@testable import PrinterPilot

/// Bambu Handy's "Customize colors" for the 3D viewer. Before any choice the viewer draws the file's own colours, unless
/// Prepare already answered (a part with no colour takes the only reported reel); Reset goes back to that default.
final class ViewerColourMapTests: XCTestCase {
    private func loaded(_ hexes: String...) -> [Swatch] { hexes.enumerated().map { Swatch(hex: $0.element, name: "Slot \($0.offset + 1)") } }
    private func mat(_ slot: String, _ hex: String?) -> Printer.Material {
        Printer.Material(slot: FlexString(slot), tool: nil, colourHex: hex, type: "PLA", name: nil, remainingPct: nil, active: false)
    }

    // MARK: the default

    private func drawn(_ file: [String?], _ mats: [Printer.Material], known: [String: String] = [:]) -> [String?] {
        ViewerColourDefault.make(fileColours: file, loaded: ColourChoices.loaded(from: mats), slots: mats.count, known: known).colours
    }

    func testASeveralSlotPrinterKeepsTheFilesOwnColoursWhateverIsLoaded() {
        // A pink and blue file; the reels reported are a red and a dark one. Nothing is moved onto the nearest reel.
        XCTAssertEqual(drawn(["#FF69B4", "#1E6FD9"], [mat("1", "#DE4343"), mat("2", "#4A0E14")]), ["#FF69B4", "#1E6FD9"])
    }

    func testSeveralSlotsWithOnlyOneKnownColourKeepTheFilesColours() {
        // One usable colour is not one slot.
        XCTAssertEqual(drawn(["#FF69B4", "#1E6FD9", nil], [mat("1", "#DE4343"), mat("2", nil), mat("3", "junk")]),
                       ["#FF69B4", "#1E6FD9", nil])
    }

    func testSeveralSlotsOfOneColourKeepTheFilesColours() {
        XCTAssertEqual(drawn(["#FF69B4"], [mat("1", "#DE4343"), mat("2", "#DE4343")]), ["#FF69B4"])
    }

    func testTheOneReportedReelIsOnlyForPartsWithNoColour() {
        // Empty slots are not reported, so one reported reel may be a four-head printer with one reel in: the file's colours stay.
        XCTAssertEqual(drawn(["#FF0000", "#0000FF", nil], [mat("1", "#3A7D44")]), ["#FF0000", "#0000FF", "#3A7D44"])
    }

    func testAOneSlotPrinterWithNoUsableColourKeepsTheFilesColours() {
        XCTAssertEqual(drawn(["#ff0000", nil], [mat("1", nil)]), ["#FF0000", nil])
    }

    func testAColourlessPartStaysPlainWhenSeveralFilamentsAreLoaded() {
        XCTAssertEqual(drawn([nil], [mat("1", "#FFFFFF"), mat("2", "#000000")]), [nil],
                       "nobody has said which filament a colourless model will use")
    }

    func testNoFilamentsReportedKeepTheFilesColours() {
        XCTAssertEqual(drawn(["#ff0000", nil, "#00FF00"], []), ["#FF0000", nil, "#00FF00"])
    }

    func testWhatPrepareDecidedWins() {
        // Prepare put the file's red on the white reel on purpose; the preview must show what will print. The other colour
        // has no answer, so it stays the file's own.
        XCTAssertEqual(drawn(["#FF0000", "#0000FF"], [mat("1", "#D81B1B"), mat("2", "#FFFFFF")], known: ["#ff0000": "#ffffff"]),
                       ["#FFFFFF", "#0000FF"])
        XCTAssertEqual(drawn(["#FF0000"], [mat("1", "#3A7D44")], known: ["#FF0000": "#FFFFFF"]), ["#FFFFFF"],
                       "the answer also wins when one reel is reported")
    }

    // MARK: the model page's pairing

    func testThePairingNeverSharesOneFilamentWhenThereAreEnough() {
        let picks = ViewerColourDefault.assign(wanted: ["#FF0000", "#EE2222"], heads: ["#D81B1B", "#FFFFFF"])
        XCTAssertEqual(Set(picks).count, 2)
    }

    func testThePairingReusesTheNearestWhenThereAreMoreColoursThanFilaments() {
        XCTAssertEqual(ViewerColourDefault.assign(wanted: ["#FF0000", "#EE2222", "#0000FF"], heads: ["#D81B1B", "#1E4FD8"]), [0, 0, 1])
    }

    func testTheMatchingIsTheHubsCIEDE2000() {
        // Each figure is what `hub/printerpilot_hub/colour_match.py` `delta_e` returns for the pair (run on the hub's own Python);
        // the pairs cover the lightness, chroma and hue terms. The phone must rank filaments exactly as the hub does.
        let hub: [(String, String, Double)] = [
            ("#FF0000", "#00FF00", 86.6082374535), ("#336699", "#3366AA", 2.4316751119), ("#FFFFFF", "#000000", 100.0000038667),
            ("#808080", "#FF8000", 31.5471276371), ("#123456", "#654321", 33.5999338839), ("#0000FF", "#800080", 19.8423841548),
        ]
        for (a, b, want) in hub {
            XCTAssertEqual(ColourDistance.deltaE(a, b) ?? -1, want, accuracy: 1e-6, "\(a) vs \(b)")
            XCTAssertEqual(ColourDistance.deltaE(b, a) ?? -1, want, accuracy: 1e-6, "\(b) vs \(a)")
        }
        XCTAssertEqual(ColourDistance.deltaE("#FFFFFF", "#FFFFFF") ?? -1, 0, accuracy: 1e-9)
        XCTAssertNil(ColourDistance.deltaE("nope", "#FFFFFF"), "unreadable is cannot-say, never 0")
    }

    // MARK: the default, the customer's choice, and Reset

    func testResetReturnsToTheDefault() {
        let cases: [([Printer.Material], [String?], [String?])] = [
            ([mat("1", "#DE4343"), mat("2", "#4A0E14")], ["#FF69B4", "#1E6FD9"], ["#FF69B4", "#1E6FD9"]),
            // A part with no colour starts in the one reported reel, so Reset must return it there, not to plain.
            ([mat("1", "#3A7D44")], ["#FF69B4", nil], ["#FF69B4", "#3A7D44"]),
        ]
        for (mats, file, want) in cases {
            let d = drawn(file, mats)
            var edit = ColourEdit()
            XCTAssertEqual(edit.resolved(fileColours: file, defaults: d), want, "untouched: the default")
            edit.set(part: 0, hex: "#00FF00")
            XCTAssertEqual(edit.resolved(fileColours: file, defaults: d), ["#00FF00", want[1]], "the customer's choice wins")
            edit.reset()
            XCTAssertFalse(edit.isChanged)
            XCTAssertEqual(edit.resolved(fileColours: file, defaults: d), want)
        }
    }

    func testWithNoDefaultsTheFilesOwnColoursStillResolve() {
        XCTAssertEqual(ColourEdit().resolved(fileColours: ["#abcdef", nil]), ["#ABCDEF", nil])
    }

    // MARK: remembered per file and printer

    private func suite() -> UserDefaults {
        let name = "pp.viewerColours.tests.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        addTeardownBlock { d.removePersistentDomain(forName: name) }
        return d
    }

    func testAChoiceIsRememberedPerFileAndPrinter() {
        let mem = ViewerColourMemory(defaults: suite())
        let file: [String?] = ["#FF0000", "#0000FF"]
        var edit = ColourEdit(); edit.set(part: 1, hex: "#00FF00")
        mem.save(edit, file: "path:/a.3mf", printer: "sv08", fileColours: file)
        XCTAssertEqual(mem.load(file: "path:/a.3mf", printer: "sv08", fileColours: file).overrides, [1: "#00FF00"])
        XCTAssertFalse(mem.load(file: "path:/a.3mf", printer: "a1", fileColours: file).isChanged, "another printer has its own")
        XCTAssertFalse(mem.load(file: "path:/b.3mf", printer: "sv08", fileColours: file).isChanged, "another file has its own")
    }

    func testARememberedChoiceFollowsTheColourWhenThePartsComeBackInAnotherOrder() {
        let mem = ViewerColourMemory(defaults: suite())
        var edit = ColourEdit(); edit.set(part: 1, hex: "#00FF00")
        mem.save(edit, file: "f", printer: "p", fileColours: ["#FF0000", "#0000FF"])
        XCTAssertEqual(mem.load(file: "f", printer: "p", fileColours: ["#0000FF", "#FF0000"]).overrides, [0: "#00FF00"])
    }

    func testResetThenConfirmForgetsTheChoice() {
        let d = suite(), mem = ViewerColourMemory(defaults: d)
        let file: [String?] = ["#FF0000"]
        var edit = ColourEdit(); edit.set(part: 0, hex: "#00FF00")
        mem.save(edit, file: "f", printer: "p", fileColours: file)
        edit.reset()
        mem.save(edit, file: "f", printer: "p", fileColours: file)
        XCTAssertFalse(mem.load(file: "f", printer: "p", fileColours: file).isChanged)
        let stored = try? JSONSerialization.jsonObject(with: d.data(forKey: ViewerColourMemory.storeKey) ?? Data()) as? [String: Any]
        XCTAssertEqual(stored?.count, 0, "nothing is kept for it, not an empty record")
    }

    func testTheMemoryIsBoundedSoItCannotGrowForever() {
        let d = suite(), mem = ViewerColourMemory(defaults: d)
        var edit = ColourEdit(); edit.set(part: 0, hex: "#00FF00")
        for i in 0..<(ViewerColourMemory.keep + 25) { mem.save(edit, file: "f\(i)", printer: "p", fileColours: ["#FF0000"]) }
        let stored = try? JSONSerialization.jsonObject(with: d.data(forKey: ViewerColourMemory.storeKey) ?? Data()) as? [String: Any]
        XCTAssertEqual(stored?.count, ViewerColourMemory.keep)
        XCTAssertTrue(mem.load(file: "f\(ViewerColourMemory.keep + 24)", printer: "p", fileColours: ["#FF0000"]).isChanged, "the newest survives")
    }
}
