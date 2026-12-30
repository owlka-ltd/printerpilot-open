import XCTest
import simd
import SwiftUI
@testable import PrinterPilot

/// The decisions behind the 3D viewer: the plate, whether the model fits it, the colour offered, and the camera.
/// Every assertion is on a NUMBER or a CHOICE that comes out, never on "it did not crash".
final class ViewerLogicTests: XCTestCase {
    /// REAL hub output (see ModelPreview3MFTests): a 20 mm cube painted white and black at 165..185 x 160..180.
    static let hubReply = """
    {"version":1,"unit":"mm","coloured":true,"colours":["#000000","#FFFFFF"],"triangle_count":12,"bounds":{"min":[165.0,160.0,0.0],"max":[185.0,180.0,20.0]},"parts":[{"colour":"#FFFFFF","vertex_count":8,"triangle_count":6,"vertices":"AAAlQwAAIEMAAAAAAAA5QwAANEMAAAAAAAA5QwAAIEMAAAAAAAAlQwAAIEMAAKBBAAA5QwAAIEMAAKBBAAA5QwAANEMAAKBBAAAlQwAANEMAAAAAAAAlQwAANEMAAKBB","indices":"AAAAAAEAAAACAAAAAwAAAAQAAAAFAAAAAAAAAAIAAAAEAAAAAgAAAAEAAAAFAAAAAQAAAAYAAAAHAAAABgAAAAAAAAADAAAA"},{"colour":"#000000","vertex_count":8,"triangle_count":6,"vertices":"AAAlQwAAIEMAAAAAAAAlQwAANEMAAAAAAAA5QwAANEMAAAAAAAAlQwAAIEMAAKBBAAA5QwAANEMAAKBBAAAlQwAANEMAAKBBAAA5QwAAIEMAAKBBAAA5QwAAIEMAAAAA","indices":"AAAAAAEAAAACAAAAAwAAAAQAAAAFAAAAAAAAAAYAAAADAAAABwAAAAQAAAAGAAAAAgAAAAUAAAAEAAAAAQAAAAMAAAAFAAAA"}]}
    """

    private func realModel() throws -> ModelPreview3MF {
        try HubCoding.decode(ModelPreview3MF.self, from: Data(Self.hubReply.utf8))
    }

    // MARK: the plate

    func testAPrinterReportedBedBecomesAPlateOfThatSize() {
        let k = PlateSizing.knowledge(from: BedSize(known: true, width: 500, depth: 500, source: "printer"))
        XCTAssertEqual(k, .known(PlateSpec(width: 500, depth: 500, source: .printer)))
        let c = PlateSizing.knowledge(from: BedSize(known: true, width: 350, depth: 320, source: "catalogue"))
        XCTAssertEqual(c.plate, PlateSpec(width: 350, depth: 320, source: .catalogue))
    }

    /// MUTATION: default to a 256 mm plate when the size is missing and every one of these goes green.
    func testAnUnknownOrNonsenseBedIsNeverDrawn() {
        for bed in [BedSize(known: false, width: nil, depth: nil, source: "unknown", reason: "no figure"),
                    BedSize(known: true, width: nil, depth: 200, source: "printer"),
                    BedSize(known: true, width: 0, depth: 0, source: "printer"),
                    BedSize(known: true, width: -300, depth: 300, source: "printer"),
                    BedSize(known: true, width: .nan, depth: 300, source: "printer"),
                    BedSize(known: true, width: 30, depth: 30, source: "printer"),
                    BedSize(known: true, width: 9000, depth: 9000, source: "printer")] {
            XCTAssertNil(PlateSizing.knowledge(from: bed).plate, "\(bed)")
        }
        XCTAssertEqual(PlateSizing.knowledge(from: BedSize(known: false, width: nil, depth: nil, source: "unknown", reason: "no figure")),
                       .unknown("no figure"), "the hub's own words are kept")
        XCTAssertEqual(PlateSizing.knowledge(from: BedSize(known: false, width: nil, depth: nil, source: nil)),
                       .unknown(PlateSizing.unknownSentence))
    }

    func testTheBedDecodesFromTheHubsOwnReply() throws {
        let known = try HubCoding.decode(BedSize.self, from: Data(#"{"known":true,"width":351.5,"depth":349.0,"source":"printer"}"#.utf8))
        XCTAssertEqual(PlateSizing.knowledge(from: known).plate, PlateSpec(width: 351.5, depth: 349, source: .printer))
        let none = try HubCoding.decode(BedSize.self, from: Data(#"{"known":false,"width":null,"depth":null,"source":"unknown","reason":"R"}"#.utf8))
        XCTAssertEqual(PlateSizing.knowledge(from: none), .unknown("R"))
    }

    func testPlateSentencesSaySizeAndWhoSaidSo() {
        XCTAssertEqual(PlateSpec(width: 256, depth: 256, source: .catalogue).sentence, "Bed 256 \u{00D7} 256 mm, from OrcaSlicer's profile for this printer.")
        XCTAssertEqual(PlateSpec(width: 351.5, depth: 349, source: .printer).sentence, "Bed 351.5 \u{00D7} 349 mm, as the printer reports it.")
    }

    // MARK: the model's size, and whether it fits

    func testTheModelsExtentComesFromTheHubsBounds() throws {
        let e = try XCTUnwrap(ModelExtent.of(try realModel()))
        XCTAssertEqual([e.width, e.depth, e.height], [20, 20, 20])
        XCTAssertEqual([e.centreX, e.centreY, e.minZ], [175, 170, 0])
    }

    /// An older hub sends no bounds; the vertices are then measured. Same answer from the real fixture.
    func testWithoutBoundsTheVerticesAreMeasured() throws {
        var m = try realModel()
        m.bounds = nil
        let e = try XCTUnwrap(ModelExtent.of(m))
        XCTAssertEqual([e.width, e.depth, e.height], [20, 20, 20])
        XCTAssertEqual([e.minX, e.minY, e.minZ], [165, 160, 0])
    }

    func testBackwardsBoundsAreNotTrustedAndNoVerticesMeansNoExtent() throws {
        var m = try realModel()
        m.bounds = .init(min: [10, 10, 10], max: [0, 0, 0])
        XCTAssertEqual(ModelExtent.of(m)?.width, 20, "falls back to the vertices")
        XCTAssertNil(ModelExtent.of(ModelPreview3MF(coloured: false, colours: [], triangleCount: 0, parts: [])))
    }

    private func extent(_ w: Double, _ d: Double, _ h: Double = 10) -> ModelExtent {
        ModelExtent(width: w, depth: d, height: h, minX: 0, minY: 0, minZ: 0)
    }
    private let bed256 = PlateSpec(width: 256, depth: 256, source: .catalogue)

    func testFitDecision() {
        XCTAssertEqual(ModelFit.decide(model: extent(100, 100), plate: bed256), .fits)
        XCTAssertEqual(ModelFit.decide(model: extent(256, 256), plate: bed256), .fits, "exactly the bed")
        XCTAssertEqual(ModelFit.decide(model: extent(256.4, 255), plate: bed256), .fits, "inside the 0.5 mm tolerance")
        XCTAssertEqual(ModelFit.decide(model: extent(257, 100), plate: bed256), .tooBig(modelWidth: 257, modelDepth: 100))
        XCTAssertEqual(ModelFit.decide(model: extent(100, 300), plate: bed256), .tooBig(modelWidth: 100, modelDepth: 300))
    }

    /// 240 x 340 on a 350 x 250 bed fits ONLY turned (340 <= 350, 240 <= 250). That is its own verdict, because the
    /// scene then draws it turned and says so; it is not reported as an ordinary fit.
    func testAPartThatFitsOnlyTurnedIsSaidToBeTurned() {
        let bed = PlateSpec(width: 350, depth: 250, source: .printer)
        XCTAssertEqual(ModelFit.decide(model: extent(240, 340), plate: bed), .fitsTurned)
        XCTAssertEqual(ModelFit.fitsTurned.turnedSentence, "Shown turned a quarter turn so it fits the bed.")
        XCTAssertNil(ModelFit.fits.turnedSentence)
        XCTAssertEqual(ModelFit.decide(model: extent(360, 340), plate: bed), .tooBig(modelWidth: 360, modelDepth: 340))
    }

    /// Height is deliberately not judged; no verdict is invented without a plate or a model either.
    func testNoVerdictWithoutBothSizes() {
        XCTAssertEqual(ModelFit.decide(model: extent(10, 10, 9999), plate: bed256), .fits)
        XCTAssertEqual(ModelFit.decide(model: nil, plate: bed256), .unknown)
        XCTAssertEqual(ModelFit.decide(model: extent(1000, 1000), plate: nil), .unknown)
        XCTAssertNil(ModelFit.unknown.sentence(plate: bed256))
    }

    func testTheTooBigSentenceNamesBothSizes() {
        let s = ModelFit.decide(model: extent(300.4, 120), plate: bed256).sentence(plate: bed256)
        XCTAssertEqual(s, "This model is 300 \u{00D7} 120 mm, which does not fit a 256 \u{00D7} 256 mm bed.")
    }

    // MARK: colour

    func testNormalise() {
        XCTAssertEqual(ColourChoices.normalise("#ff00aa"), "#FF00AA")
        XCTAssertEqual(ColourChoices.normalise("ff00aa"), "#FF00AA")
        XCTAssertEqual(ColourChoices.normalise("#ff00aaCC"), "#FF00AA", "alpha dropped")
        for bad in [nil, "", "#12345", "#GGGGGG", "red", "#1234567"] { XCTAssertNil(ColourChoices.normalise(bad), "\(String(describing: bad))") }
    }

    private func mat(_ slot: String, _ hex: String?, type: String? = "PLA", name: String? = nil) -> Printer.Material {
        Printer.Material(slot: FlexString(slot), tool: nil, colourHex: hex, type: type, name: name, remainingPct: nil, active: false)
    }

    func testLoadedFilamentsComeFirstInSlotOrderWithoutDuplicates() {
        let mats = [mat("1", "#E53935", name: "Red PLA"), mat("2", nil), mat("3", "e53935"), mat("4", "#1E5BD8", type: "PETG"), mat("5", "junk")]
        let loaded = ColourChoices.loaded(from: mats)
        XCTAssertEqual(loaded, [Swatch(hex: "#E53935", name: "Red PLA"), Swatch(hex: "#1E5BD8", name: "PETG")])
        let offered = ColourChoices.offered(materials: mats)
        XCTAssertEqual(offered.loaded, loaded)
        XCTAssertFalse(offered.palette.contains { ["#E53935", "#1E5BD8"].contains($0.hex) }, "already offered above, so not repeated")
        XCTAssertEqual(offered.palette.count, ColourChoices.palette.count - 2)
    }

    func testNoLoadedFilamentsMeansOnlyThePalette() {
        let o = ColourChoices.offered(materials: [])
        XCTAssertTrue(o.loaded.isEmpty)
        XCTAssertEqual(o.palette, ColourChoices.palette)
        XCTAssertEqual(Set(ColourChoices.palette.map(\.hex)).count, ColourChoices.palette.count, "no duplicate swatch")
        XCTAssertTrue(ColourChoices.palette.allSatisfy { ColourChoices.normalise($0.hex) == $0.hex })
    }

    func testRecolouringAndReset() {
        var e = ColourEdit()
        let file: [String?] = ["#FFFFFF", "#000000", nil]
        XCTAssertEqual(e.resolved(fileColours: file), ["#FFFFFF", "#000000", nil], "untouched: the file's own colours")
        e.set(part: 1, hex: "#e53935")
        e.set(part: 2, hex: "#1E5BD8")
        XCTAssertEqual(e.resolved(fileColours: file), ["#FFFFFF", "#E53935", "#1E5BD8"])
        XCTAssertTrue(e.isChanged)
        e.set(part: 0, hex: "not a colour"); e.set(part: -1, hex: "#000000")
        XCTAssertEqual(e.resolved(fileColours: file)[0], "#FFFFFF", "an invalid choice changes nothing")
        e.reset()
        XCTAssertFalse(e.isChanged)
        XCTAssertEqual(e.resolved(fileColours: file), ["#FFFFFF", "#000000", nil])
    }

    func testPartLabels() throws {
        XCTAssertEqual(ColourChoices.partLabels(try realModel()), ["Part 1 (#FFFFFF)", "Part 2 (#000000)"])
        let one = ModelPreview3MF(coloured: false, colours: [], triangleCount: 1, parts: [try realModel().parts[0]])
        XCTAssertEqual(ColourChoices.partLabels(one), ["Whole model"])
    }

    func testTheLoadedColoursOfThePickedPrinterAreWhatIsOffered() {
        let a = Printer.stub(id: "a", materials: [mat("1", "#112233")])
        let b = Printer.stub(id: "b", materials: [mat("1", "#445566")])
        XCTAssertEqual(ColourChoices.offered(materials: a.materials).loaded.map(\.hex), ["#112233"])
        XCTAssertEqual(ColourChoices.offered(materials: b.materials).loaded.map(\.hex), ["#445566"])
    }

    // MARK: camera

    func testTheFirstViewFramesTheWholeSceneWithRoomToSpare() {
        let radius: Float = 400
        let c = ViewerCamera.framing(radius: radius)
        // The sphere of `radius` fits the vertical field of view when distance * sin(fov/2) >= radius.
        XCTAssertGreaterThanOrEqual(c.distance * sin(ViewerCamera.fieldOfView * .pi / 360), radius)
        XCTAssertLessThan(c.distance, radius * 5, "and is not absurdly far")
        XCTAssertEqual(c.target, .zero)
        XCTAssertGreaterThan(c.position.y, 0, "looking down on the plate")
        XCTAssertGreaterThan(c.position.z, 0, "from the front")
    }

    func testPositionIsDistanceAwayAndFollowsTheAngles() {
        let c = ViewerCamera(target: [1, 2, 3], distance: 10, yaw: 0, pitch: 0)
        XCTAssertEqual(c.position, [1, 2, 13], "yaw 0, pitch 0 looks from +Z")
        let up = ViewerCamera(target: .zero, distance: 10, yaw: 0, pitch: .pi / 2)
        XCTAssertEqual(up.position.y, 10, accuracy: 1e-4)
        let side = ViewerCamera(target: .zero, distance: 10, yaw: .pi / 2, pitch: 0)
        XCTAssertEqual(side.position.x, 10, accuracy: 1e-4)
        for (y, p) in [(0.3, 0.7), (2.0, 1.2), (-1.0, 0.1)] as [(Float, Float)] {
            let c = ViewerCamera(target: [5, 5, 5], distance: 37, yaw: y, pitch: p)
            XCTAssertEqual(simd_length(c.position - c.target), 37, accuracy: 1e-3)
        }
    }

    func testDraggingRightTurnsTheModelRightAndPitchIsClamped() {
        var c = ViewerCamera(target: .zero, distance: 100, yaw: 0, pitch: 0.5)
        c.orbit(dx: 100, dy: 0)
        XCTAssertEqual(c.yaw, -100 * ViewerCamera.orbitSpeed, accuracy: 1e-6)
        XCTAssertLessThan(c.position.x, 0, "camera goes left so the model appears to turn right")
        c.orbit(dx: 0, dy: 100000)
        XCTAssertEqual(c.pitch, ViewerCamera.maxPitch, "cannot flip over the top")
        c.orbit(dx: 0, dy: -100000)
        XCTAssertEqual(c.pitch, ViewerCamera.minPitch, "cannot flip under the bottom")
        XCTAssertLessThan(c.position.y, c.target.y, "and it can look from underneath")
        XCTAssertGreaterThan(ViewerCamera.minPitch, -.pi / 2, "short of the pole, where `look(at:)` would spin")
        XCTAssertLessThan(ViewerCamera.plateOpacity(cameraHeight: c.position.y), 0.5, "the plate fades so it hides nothing")
        XCTAssertEqual(ViewerCamera.plateOpacity(cameraHeight: 40), 1)
    }

    func testPinchZoomsInAndOutWithinTheRange() {
        let range = ViewerCamera.distanceRange(radius: 100)
        var c = ViewerCamera.framing(radius: 100)
        let d0 = c.distance
        c.zoom(scale: 2, range: range)
        XCTAssertEqual(c.distance, d0 / 2, accuracy: 1e-3)
        c.zoom(scale: 0.5, range: range)
        XCTAssertEqual(c.distance, d0, accuracy: 1e-3)
        c.zoom(scale: 1000, range: range)
        XCTAssertEqual(c.distance, range.lowerBound)
        c.zoom(scale: 0.0001, range: range)
        XCTAssertEqual(c.distance, range.upperBound)
        let before = c.distance
        for bad in [Float.nan, 0, -2, .infinity] { c.zoom(scale: bad, range: range) }
        XCTAssertEqual(c.distance, before, "a bad pinch value changes nothing")
    }

    func testTwoFingerPanMovesTheViewedPointWithTheFingerAndScalesWithDistance() {
        var c = ViewerCamera(target: .zero, distance: 100, yaw: 0, pitch: 0)      // looking down -Z, right = +X, up = +Y
        c.pan(dx: 50, dy: 0, viewHeight: 800)
        let expected = 2 * 100 * tan(ViewerCamera.fieldOfView * .pi / 360) / 800 * 50
        XCTAssertEqual(c.target.x, -expected, accuracy: 1e-3, "drag right: the scene follows, so the target moves left")
        XCTAssertEqual(c.target.y, 0, accuracy: 1e-4); XCTAssertEqual(c.target.z, 0, accuracy: 1e-4)
        var far = ViewerCamera(target: .zero, distance: 200, yaw: 0, pitch: 0)
        far.pan(dx: 50, dy: 0, viewHeight: 800)
        XCTAssertEqual(far.target.x, c.target.x * 2, accuracy: 1e-3, "twice as far, twice as much world per point")
        var down = ViewerCamera(target: .zero, distance: 100, yaw: 0, pitch: 0)
        down.pan(dx: 0, dy: 50, viewHeight: 800)
        XCTAssertEqual(down.target.y, expected, accuracy: 1e-3, "drag down: the scene follows, target moves up")
        XCTAssertEqual(down.distance, 100)
        var none = ViewerCamera(target: [1, 2, 3], distance: 100, yaw: 1, pitch: 0.4)
        none.pan(dx: 10, dy: 10, viewHeight: 0)
        XCTAssertEqual(none.target, [1, 2, 3], "no view height, no move")
    }

    func testPanFollowsTheCurrentHeadingNotTheWorldAxes() {
        var c = ViewerCamera(target: .zero, distance: 100, yaw: .pi / 2, pitch: 0)   // looking down -X, right = -Z
        c.pan(dx: 50, dy: 0, viewHeight: 800)
        XCTAssertGreaterThan(c.target.z, 0)
        XCTAssertEqual(c.target.x, 0, accuracy: 1e-3)
    }

    // MARK: finding a model from a name

    private func item(_ id: String, _ name: String, path: String? = "/lib/x.3mf", bookmark: Bool = false, kind: String = "model") -> PrinterPilot.LibraryItem {
        PrinterPilot.LibraryItem(id: id, name: name, kind: kind, path: path, bookmark: bookmark)
    }

    /// MUTANT: make `stemKey` return `key` -- the Saxon helmet's slicing suffixes stop being stripped and this goes red.
    func testSlicingSuffixesStillFindTheLibraryModel() {
        let lib = [item("1", "Saxon_Helmet"), item("2", "Benchy")]
        for n in ["Saxon_Helmet_120pct_SV08Max_PLA_0.2_17h", "Saxon_Helmet_PLA_0.2_947g", "Saxon_Helmet_6h49m_STRONG.gcode",
                  "saxon helmet 0.2mm PETG.gcode", "Saxon_Helmet_U1_PLA.gcode"] {
            XCTAssertEqual(LibraryMatch.find(file: n, in: lib)?.id, "1", n)
        }
    }

    /// MUTANT: strip any trailing token (e.g. drop the decimal-only rule for numbers) -- "Cube_2" would link to "Cube".
    func testSlicingSuffixMatchNeverLinksDifferentModels() {
        let lib = [item("1", "Saxon_Helmet"), item("2", "Cube")]
        XCTAssertNil(LibraryMatch.find(file: "Saxon_Helmet_Small_PLA_0.2_5h", in: lib))   // "small" is part of another model's name
        XCTAssertNil(LibraryMatch.find(file: "Saxon_Helmet_Visor_PLA.gcode", in: lib))
        XCTAssertNil(LibraryMatch.find(file: "Cube_2_PLA_0.2.gcode", in: lib))             // a bare integer is not a slicing token
        XCTAssertNil(LibraryMatch.find(file: "PLA_0.2_17h.gcode", in: lib))                // nothing left of the name
        // two models of the stripped name: cannot tell, so nothing
        XCTAssertNil(LibraryMatch.find(file: "Saxon_Helmet_PLA_0.2.gcode", in: lib + [item("3", "Saxon Helmet")]))
        // an exact name still wins over the loose rule
        XCTAssertEqual(LibraryMatch.find(file: "Saxon_Helmet_PLA.gcode", in: lib + [item("4", "Saxon_Helmet_PLA")])?.id, "4")
    }

    func testAPrintedFileFindsItsLibraryModelByName() {
        let lib = [item("1", "Owl Nightlight"), item("2", "Benchy")]
        XCTAssertEqual(LibraryMatch.find(file: "Owl_Nightlight.gcode", in: lib)?.id, "1")
        XCTAssertEqual(LibraryMatch.find(file: "owl nightlight.gcode.3mf", in: lib)?.id, "1")
        XCTAssertEqual(LibraryMatch.find(file: "BENCHY.3mf", in: lib)?.id, "2")
        XCTAssertNil(LibraryMatch.find(file: "Something else.gcode", in: lib))
        XCTAssertNil(LibraryMatch.find(file: ".gcode", in: lib))
    }

    /// MUTATION: return the first hit and a wrong model is shown for a name two models share.
    func testAmbiguousProjectBookmarkAndPathlessItemsLinkToNothing() {
        XCTAssertNil(LibraryMatch.find(file: "Benchy.gcode", in: [item("1", "Benchy"), item("2", "benchy")]))
        XCTAssertNil(LibraryMatch.find(file: "Benchy.gcode", in: [item("1", "Benchy", kind: "project")]))
        XCTAssertNil(LibraryMatch.find(file: "Benchy.gcode", in: [item("1", "Benchy", bookmark: true)]))
        XCTAssertNil(LibraryMatch.find(file: "Benchy.gcode", in: [item("1", "Benchy", path: nil)]))
    }

    /// MUTATION: fall back to "the first online printer" and the SV08 Max is silently chosen for a six-colour model.
    func testThePrinterIsTheContextsThenTheRememberedThenTheOnlyOneAndOtherwiseNoneAtAll() {
        let ps = [Printer.stub(id: "a", online: false), Printer.stub(id: "b", online: true), Printer.stub(id: "c", online: true)]
        XCTAssertEqual(ViewerPrinterChoice.initial(context: "c", remembered: "b", printers: ps), "c", "what the job says wins")
        XCTAssertEqual(ViewerPrinterChoice.initial(context: nil, remembered: "b", printers: ps), "b", "else their last choice")
        XCTAssertEqual(ViewerPrinterChoice.initial(context: "gone", remembered: "gone too", printers: ps), nil, "stale ids are not used, and nothing is guessed")
        XCTAssertNil(ViewerPrinterChoice.initial(context: nil, remembered: nil, printers: ps), "several printers, no answer: ask")
        XCTAssertEqual(ViewerPrinterChoice.initial(context: nil, remembered: nil, printers: [ps[0]]), "a", "one printer is not a guess")
        XCTAssertNil(ViewerPrinterChoice.initial(context: nil, remembered: nil, printers: []))
    }

    private func slots(_ n: Int) -> [Printer.Material] { (0..<n).map { mat("\($0)", "#112233") } }

    func testAMultiColourModelOnASingleColourPrinterSaysSoInOneSentence() throws {
        let sv08 = Printer.stub(id: "sv08", materials: slots(1)), u1 = Printer.stub(id: "u1", materials: slots(4))
        let six = ModelPreview3MF(coloured: true, colours: ["#1", "#2", "#3", "#4", "#5", "#6"], triangleCount: 1, parts: [])
        XCTAssertEqual(PrinterFit.coloursNeeded(six), 6)
        XCTAssertEqual(PrinterFit.sentence(PrinterFit.verdict(needed: 6, printer: sv08)), "This model uses 6 colours. The SV08 prints one.")
        XCTAssertEqual(PrinterFit.sentence(PrinterFit.verdict(needed: 6, printer: u1)), "This model uses 6 colours. The U1 prints 4.")
        XCTAssertEqual(PrinterFit.verdict(needed: 4, printer: u1), .ok)
        XCTAssertEqual(PrinterFit.coloursNeeded(try realModel()), 2)
        XCTAssertEqual(PrinterFit.coloursNeeded(ModelPreview3MF(coloured: false, colours: [], triangleCount: 1, parts: [])), 1)
        XCTAssertEqual(PrinterFit.verdict(needed: 1, printer: sv08), .ok, "a one-colour model is fine on a one-colour printer")
    }

    /// A printer that reports no slots is "not known", never "prints one colour": no claim either way.
    func testAPrinterThatReportsNoSlotsIsNotJudged() {
        let none = Printer.stub(id: "x", materials: [])
        XCTAssertNil(PrinterFit.colourCapacity(none))
        XCTAssertEqual(PrinterFit.verdict(needed: 6, printer: none), .unknown)
        XCTAssertEqual(PrinterFit.verdict(needed: 6, printer: nil), .unknown)
        XCTAssertNil(PrinterFit.sentence(.unknown))
    }

    func testPrintersThatCanPrintTheModelAreOfferedFirst() {
        let ps = [Printer.stub(id: "one", materials: slots(1)), Printer.stub(id: "none", materials: []),
                  Printer.stub(id: "four", materials: slots(4)), Printer.stub(id: "six", materials: slots(6))]
        XCTAssertEqual(PrinterFit.ordered(needed: 5, printers: ps).map(\.id), ["six", "none", "one", "four"])
        XCTAssertEqual(PrinterFit.ordered(needed: 1, printers: ps).map(\.id), ["one", "four", "six", "none"])
    }

    func testASimplifiedModelSaysSoWithTheRealCounts() throws {
        var m = try realModel()
        XCTAssertNil(PreviewNote.simplified(m))
        m.decimatedFrom = 999_850
        XCTAssertEqual(PreviewNote.simplified(m), "Simplified preview: showing 12 of 999,850 triangles. Full detail is kept for printing.")
        m.decimatedFrom = 5
        XCTAssertNil(PreviewNote.simplified(m), "a nonsense original count claims nothing")
        let wire = try HubCoding.decode(ModelPreview3MF.self, from: Data(#"{"coloured":false,"colours":[],"triangle_count":10,"decimated_from":900,"parts":[]}"#.utf8))
        XCTAssertEqual(wire.decimatedFrom, 900)
    }

    func testThePlateLookupWaitsForPrintersInsteadOfFlashingNoPrinter() {
        XCTAssertEqual(BedLookup.plan(printerId: nil, printersLoading: true), .wait)
        XCTAssertEqual(BedLookup.plan(printerId: nil, printersLoading: false, printerCount: 0), .noPrinter)
        XCTAssertEqual(BedLookup.plan(printerId: nil, printersLoading: false, printerCount: 3), .choosePrinter)
        XCTAssertEqual(BedLookup.plan(printerId: "u1", printersLoading: true), .ask("u1"))
    }

    func testSourceIdentityAndNames() {
        XCTAssertEqual(ModelSource.hubPath("/a/b.3mf", name: "B").name, "B")
        XCTAssertEqual(ModelSource.localFile(URL(fileURLWithPath: "/x/y.stl")).name, "y.stl")
        XCTAssertNotEqual(ModelSource.hubPath("/a", name: "n").id, ModelSource.adaptJob("/a", name: "n").id)
    }

    // MARK: STL on the phone

    private func binarySTL(_ tris: [[Float]]) -> Data {
        var d = Data(repeating: 0x78, count: 80)
        var n = UInt32(tris.count).littleEndian
        withUnsafeBytes(of: &n) { d.append(contentsOf: $0) }
        for t in tris {
            for f in [0, 0, 1] + t { var b = Float(f).bitPattern.littleEndian; withUnsafeBytes(of: &b) { d.append(contentsOf: $0) } }
            d.append(contentsOf: [0, 0])
        }
        return d
    }

    private let box: [[Float]] = [[0, 0, 0, 20, 0, 0, 20, 10, 0], [0, 0, 0, 20, 10, 0, 0, 10, 0], [0, 0, 5, 20, 0, 5, 20, 10, 5]]

    func testABinaryStlIsReadWithSharedVerticesAndItsRealSize() throws {
        let m = try STLReader.parse(binarySTL(box))
        XCTAssertFalse(m.coloured); XCTAssertEqual(m.triangleCount, 3); XCTAssertEqual(m.parts.count, 1)
        XCTAssertEqual(m.parts[0].vertexCount, 7, "9 corners; the first two triangles share two of theirs, leaving 7 distinct")
        let e = try XCTUnwrap(ModelExtent.of(m))
        XCTAssertEqual([e.width, e.depth, e.height], [20, 10, 5])
        XCTAssertNotNil(ColouredModelScene.geometry(for: m.parts[0]), "and the viewer can draw what the reader produced")
    }

    func testATextStlIsReadToo() throws {
        var s = "solid t\n"
        for t in box { s += "facet normal 0 0 1\nouter loop\n"; for i in 0..<3 { s += "vertex \(t[i*3]) \(t[i*3+1]) \(t[i*3+2])\n" }; s += "endloop\nendfacet\n" }
        let m = try STLReader.parse(Data((s + "endsolid t").utf8))
        XCTAssertEqual(m.triangleCount, 3)
        XCTAssertEqual(try XCTUnwrap(ModelExtent.of(m)).width, 20)
    }

    func testNotAnStlIsRefusedInWordsNotMisread() {
        XCTAssertThrowsError(try STLReader.parse(Data("hello".utf8))) { XCTAssertEqual($0 as? STLReader.Failure, .notAnSTL) }
        var cut = binarySTL(box); cut.removeLast(7)
        XCTAssertThrowsError(try STLReader.parse(cut)) { XCTAssertEqual($0 as? STLReader.Failure, .notAnSTL) }
        XCTAssertThrowsError(try STLReader.parse(binarySTL([]))) { XCTAssertEqual($0 as? STLReader.Failure, .empty) }
        XCTAssertThrowsError(try STLReader.parse(Data("solid x\nendsolid x".utf8))) { XCTAssertEqual($0 as? STLReader.Failure, .empty) }
    }

    // MARK: loading, in words

    @MainActor
    func testAFileWithNoHubAndAFileTheViewerCannotShowSayWhy() async {
        let vm = ModelViewerModel()
        await vm.loadModel(.hubPath("/x/a.3mf", name: "a"), hub: nil)
        XCTAssertEqual(vm.load, .unavailable("Connect to your hub to see this model."))
        await vm.loadModel(.localFile(URL(fileURLWithPath: "/x/a.obj")), hub: nil)
        XCTAssertEqual(vm.load, .unavailable("a.obj is not a 3MF or STL, so it can't be shown as a model yet."))
        await vm.loadModel(.localFile(URL(fileURLWithPath: "/nonexistent/a.stl")), hub: nil)
        XCTAssertEqual(vm.load, .unavailable("The app could not read a.stl."))
    }

    @MainActor
    func testALocalStlLoadsWithoutAHubAndGetsItsPlateVerdict() async throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("viewer-\(UUID().uuidString).stl")
        try binarySTL(box).write(to: url)
        defer { try? FileManager.default.removeItem(at: url) }
        let vm = ModelViewerModel()
        await vm.loadModel(.localFile(url), hub: nil)
        XCTAssertEqual(vm.model?.triangleCount, 3)
        XCTAssertEqual(vm.fit, .unknown, "no plate yet, so no verdict")
    }
}

extension Printer {
    static func stub(id: String, online: Bool = true, materials: [Printer.Material] = []) -> Printer {
        Printer(id: id, name: id.uppercased(), family: .moonraker, brand: "B", model: "M", shape: .corexy_enclosed,
                tier: .full, online: online, state: .idle, materials: materials)
    }
}


/// A DETAILED MODEL IS SHOWN SIMPLIFIED, NEVER REFUSED. build 33, opening `Macaroon_fidget-U1.3mf` (2,335,132 triangles): a
/// blank viewer reading "This model is too detailed to preview on the phone." The hub side is
/// `hub/tests/test_preview_heavy.py`; these are the phone's two halves: its own STL reader (which had the same refusal at
/// 500,000) and the viewer screen, hosted in a real window.
@MainActor
final class HeavyModelViewerTests: XCTestCase {
    /// A rippled grid of `side` x `side` squares, two triangles each, as a binary STL, 0.1 mm squares.
    private func gridSTL(side: Int) -> Data {
        let n = 2 * side * side
        var d = Data(count: 84 + 50 * n)
        d.withUnsafeMutableBytes { raw in
            raw.storeBytes(of: UInt32(n).littleEndian, toByteOffset: 80, as: UInt32.self)
            var o = 84
            func put(_ f: Float) { raw.storeBytes(of: f.bitPattern.littleEndian, toByteOffset: o, as: UInt32.self); o += 4 }
            for j in 0..<side {
                for i in 0..<side {
                    let x = Float(i) * 0.1, y = Float(j) * 0.1, z = Float((i + j) % 5) * 0.02
                    for t in [[x, y, z, x + 0.1, y, z, x + 0.1, y + 0.1, z], [x, y, z, x + 0.1, y + 0.1, z, x, y + 0.1, z]] {
                        put(0); put(0); put(1); t.forEach(put); o += 2
                    }
                }
            }
        }
        return d
    }

    /// MUTANT: restore `if n > maxTriangles { throw Failure.tooDetailed(n) }` (500,000) in `STLReader.parse` -> throws.
    func testADetailedStlOnThePhoneIsSimplifiedNotRefused() throws {
        let side = 520                                                  // 540,800 triangles: past the old 500,000 refusal
        let target = 150_000                                            // the cap is now 3,000,000; a smaller one still simplifies
        let m = try STLReader.parse(gridSTL(side: side), target: target)
        XCTAssertEqual(m.decimatedFrom, 2 * side * side)
        XCTAssertLessThanOrEqual(m.triangleCount, Int(Double(target) * 1.1))
        XCTAssertGreaterThan(m.triangleCount, target / 4, "a preview, not a scrap")
        let b = try XCTUnwrap(m.bounds)
        XCTAssertEqual(b.max[0], 52, accuracy: 0.01, "the WHOLE model's extent, not what survived")
        XCTAssertNotNil(PreviewNote.simplified(m))
        XCTAssertNotNil(ColouredModelScene.geometry(for: m.parts[0]), "and the viewer can draw what the reader produced")
    }

    /// MUTANT: set `STLReader.previewTarget` back to 150_000 -> the 540,800 triangles come back simplified.
    func testAnStlUpToTheFullDetailCapIsNotSimplifiedAtAll() throws {
        let side = 520
        let m = try STLReader.parse(gridSTL(side: side))
        XCTAssertEqual(m.triangleCount, 2 * side * side, "every triangle of the file is drawn")
        XCTAssertNil(m.decimatedFrom)
        XCTAssertNil(PreviewNote.simplified(m), "and nothing says it was simplified")
    }

    func testASmallStlIsLeftExactlyAsItIs() throws {
        let m = try STLReader.parse(gridSTL(side: 20))
        XCTAssertEqual(m.triangleCount, 800)
        XCTAssertNil(m.decimatedFrom)
    }

    func testTheSimplifiedCaptionSaysPreviewAndThatPrintingKeepsFullDetail() {
        let m = ModelPreview3MF(coloured: false, colours: [], triangleCount: 126_929, parts: [], decimatedFrom: 2_333_692)
        XCTAssertEqual(PreviewNote.simplified(m),
                       "Simplified preview: showing 126,929 of 2,333,692 triangles. Full detail is kept for printing.")
    }

    private func app() async -> AppModel {
        let a = AppModel(settings: HubSettings(), arguments: ["--mockhub", "--uitesting"],
                         pairedStore: SecretPairedHubStore(secrets: MemorySecretStore()),
                         identityStore: MemoryRelayIdentityStore(), watchRoutes: false)
        await a.store.refresh()
        return a
    }

    /// The hub's answer for Macaroon as the viewer receives it: simplified, and saying from how many triangles.
    private func simplifiedMacaroon() -> ModelPreview3MF {
        var m = DemoModel.block()
        m.decimatedFrom = 2_333_692
        return m
    }

    /// The screen the user saw, hosted in a real window against a hub that answers with a simplified model: the model and the small
    /// "Simplified preview" caption are drawn, and the dead end is not.
    /// MUTANT: delete the `PreviewNote.simplified` caption in `ModelViewer.scene` -> no `viewerSimplified`.
    func testTheViewerShowsAHeavyModelWithTheSimplifiedCaptionAndNoDeadEnd() async throws {
        let a = await app()
        let mock = try XCTUnwrap(a.hub as? MockHub, "--mockhub gives a MockHub")
        await mock.setPreviewReply(simplifiedMacaroon())
        let view = NavigationStack {
            ModelViewer(source: .hubPath("/lib/Macaroon_fidget-U1.3mf", name: "Macaroon_fidget-U1.3mf"), preferredPrinterId: "u1")
        }
        .environmentObject(a).environmentObject(a.store).environmentObject(a.queue)
        let ids = HostedUI.ids(await HostedUI.identifiers(in: view, wait: 2.5))
        XCTAssertTrue(ids.contains("viewerSimplified"), "the caption is on screen. Drawn: \(ids.sorted())")
        XCTAssertFalse(ids.contains("viewerUnavailable"), "no dead end. Drawn: \(ids.sorted())")
    }

    /// The old dead end, from a hub that predates this fix, is the ONLY way the phone could still show those words; the phone
    /// itself never writes them. MUTANT: put "too detailed" back into any phone-side sentence -> fails.
    func testNoPhoneSideSentenceCallsAModelTooDetailed() throws {
        for f in ["PrinterPilot/Features/Viewer/ViewerLogic.swift", "PrinterPilot/Features/Viewer/ModelViewerView.swift"] {
            let src = try String(contentsOfFile: Self.repo + "/" + f, encoding: .utf8)
            XCTAssertFalse(src.contains("too detailed to preview"), f)
        }
    }

    /// A first open of a heavy model takes seconds on the Mac. A bare spinner for that long reads as stuck, so after a few
    /// seconds the wait explains itself. MUTANT: delete the `if slow { Text(...) }` block in `ViewerLoading`.
    func testALongWaitExplainsItself() async {
        let quick = HostedUI.ids(await HostedUI.identifiers(in: ViewerLoading(), wait: 0.5))
        XCTAssertFalse(quick.contains("viewerSlowNote"), "not at once: most models open quicker than that")
        let slow = HostedUI.ids(await HostedUI.identifiers(in: ViewerLoading(), wait: 4))
        XCTAssertTrue(slow.contains("viewerSlowNote"))
    }

    private static let repo: String = {
        var u = URL(fileURLWithPath: #filePath)
        u.deleteLastPathComponent(); u.deleteLastPathComponent()
        return u.path
    }()
}
