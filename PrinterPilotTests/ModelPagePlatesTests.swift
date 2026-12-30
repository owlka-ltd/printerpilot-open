import SwiftUI
import XCTest
@testable import PrinterPilot

/// A MULTI-PLATE 3MF ON THE MODEL PAGE AND IN THE VIEWER (a MakerWorld "Christmas Nutcracker 40cm" of 10 plates: "Size of one 1413 ×
/// 1035 × 157 mm", the 3D view strewn round one bed, "Fits …" for ever, and the colour names written down the screen one letter per
/// line). Each test names the MUTATION that turns it red.
@MainActor
final class ModelPagePlatesTests: XCTestCase {
    private func plate(_ n: Int, _ size: [Double], name: String? = nil) -> ModelPreview3MF.Plate {
        ModelPreview3MF.Plate(plate: n, name: name, objects: 1, sizeMm: size)
    }

    /// The hub's reply (snake case) carries the plates. MUTATION: drop `plates` from `ModelPreview3MF` -> nil -> red.
    func testTheHubsPlatesAreRead() throws {
        let json = """
        {"version":1,"unit":"mm","coloured":false,"colours":[],"triangle_count":0,"bounds":{"min":[0,0,0],"max":[1,1,1]},"parts":[],
         "plates":[{"plate":1,"name":null,"objects":8,"size_mm":[100.0,69.0,14.1]},
                   {"plate":10,"name":"Internal Support","objects":5,"size_mm":[151.0,166.0,19.8]}],"plate":10}
        """
        let m = try HubCoding.decode(ModelPreview3MF.self, from: Data(json.utf8))
        XCTAssertEqual(m.plates?.map(\.plate), [1, 10])
        XCTAssertEqual(m.plate, 10)
        XCTAssertEqual(m.plates?.last?.sizeMm, [151.0, 166.0, 19.8])
        XCTAssertEqual(ViewerPlates.title(m.plates![1]), "Plate 10 · Internal Support")
        XCTAssertEqual(ViewerPlates.size(m.plates![0]), "100 × 69 × 14 mm")
    }

    /// A file of several plates opens on its FIRST plate, unless he asked for all of them.
    /// MUTATION: return nil always from `opening` -> the whole file stays strewn round one bed -> red.
    func testTheViewerOpensAMultiPlateFileOnAPlate() {
        var whole = ModelPreview3MF(coloured: false, colours: [], triangleCount: 0, parts: [])
        whole.plates = [plate(1, [100, 69, 14]), plate(2, [200, 194, 61]), plate(3, [95, 171, 72])]
        XCTAssertEqual(ViewerPlates.opening(model: whole, chosen: nil, wantsWholeFile: false), 2)
        XCTAssertNil(ViewerPlates.opening(model: whole, chosen: nil, wantsWholeFile: true))
        XCTAssertNil(ViewerPlates.opening(model: whole, chosen: 2, wantsWholeFile: false))
        var one = whole; one.plates = nil
        XCTAssertNil(ViewerPlates.opening(model: one, chosen: nil, wantsWholeFile: false))
    }

    /// The plate in use is the kept one while the file has it, else the BIGGEST (plate 1 of the nutcracker is eight pegs); a
    /// one-plate file has none. MUTATION: ignore `kept`, or return `plates[0]` -> red.
    func testTheChosenPlate() {
        let plates = [plate(1, [100, 69, 14]), plate(2, [214, 162, 51]), plate(3, [95, 171, 72])]
        XCTAssertEqual(ModelPagePlates.chosen(kept: 3, plates: plates), 3)
        XCTAssertEqual(ModelPagePlates.chosen(kept: 9, plates: plates), 2)
        XCTAssertEqual(ModelPagePlates.chosen(kept: nil, plates: plates), 2)
        XCTAssertEqual(ViewerPlates.biggest([plate(4, [10, 10, 10]), plate(5, [10, 10, 10])]), 4)
        XCTAssertNil(ModelPagePlates.chosen(kept: 1, plates: [plate(1, [1, 1, 1])]))
    }

    /// A slice of plate 3 is not current for plate 4; a one-plate file's fingerprint is unchanged.
    /// MUTATION: return `path` alone from `fingerprintPlate` -> the two plates read the same -> red.
    func testTheSliceFingerprintFollowsThePlate() {
        XCTAssertNotEqual(ModelPagePlates.fingerprintPlate(path: nil, slicerPlate: 3), ModelPagePlates.fingerprintPlate(path: nil, slicerPlate: 4))
        XCTAssertEqual(ModelPagePlates.fingerprintPlate(path: "/p", slicerPlate: nil), "/p")
        XCTAssertNil(ModelPagePlates.fingerprintPlate(path: nil, slicerPlate: nil))
    }

    /// MUTED GREENS ARE NAMED AS GREENS: the nutcracker's #68724D (Bambu PLA Matte) was labelled "Grey" and the user plans filament from
    /// these names. MUTATION: name from `ColourChoices.palette` alone -> "Grey" -> red.
    func testMutedGreensAreNotCalledGrey() {
        XCTAssertEqual(ModelPageLogic.colourName("#68724D"), "Olive green")
        XCTAssertEqual(ModelPageLogic.colourName("#556B2F"), "Dark olive")
        XCTAssertEqual(ModelPageLogic.colourName("#808000"), "Gold")       // the file's silk-gold slot, never "Olive"
        XCTAssertEqual(ModelPageLogic.colourName("#C0A060"), "Gold")
        XCTAssertEqual(ModelPageLogic.colourName("#808080"), "Grey")
        XCTAssertEqual(ModelPageLogic.colourName("#C0C0C0"), "Light grey")
        XCTAssertEqual(ModelPageLogic.colourName("#E8DBB7"), "Wood")
        XCTAssertEqual(ModelPageLogic.colourName("#FF0000"), "Red")
        XCTAssertEqual(ModelPageLogic.colourName("#161616"), "Black")
    }

    /// "Fits" says why when the hub cannot count. MUTATION: return "…" -> red.
    func testFitsSaysWhyItHasNoAnswer() {
        XCTAssertEqual(ModelPagePlates.fitsProblem(plates: 10, error: HubError.server(status: 422, message: "x")),
                       "Not counted for a file of 10 plates. Each plate's size is above.")
        XCTAssertEqual(ModelPagePlates.fitsProblem(plates: 0, error: HubError.server(status: 422, message: "Too big.")), "Too big.")
    }

    /// THE COLOUR NAMES STAY HORIZONTAL: seven names in a card's width wrap as chips, each one line tall and wider than a letter.
    /// MUTATION: put `ColoursRow`'s label and names back in one HStack -> each name is squeezed to a letter wide and wraps down
    /// the screen (a chip far taller than one line) -> red.
    func testColourNamesWrapAsChipsNotDownTheScreen() async {
        let colours: [String?] = ["#E53935", "#BDBDBD", "#111111", "#FFFFFF", "#6B7B5A", "#8A8A2E", "#E8DCC0"]
        let found = await HostedUI.identifiers(in: ColoursRow(colours: colours).frame(width: 330).padding(20),
                                               size: CGSize(width: 390, height: 600))
        let chips = found.filter { $0.identifier.hasPrefix("modelColour-") }
        XCTAssertEqual(Set(chips.map(\.identifier)).count, 7, "\(found)")
        for c in chips {
            XCTAssertLessThan(c.frame.height, 48, "\(c.identifier) is \(c.frame) - its name is not on one line")
            XCTAssertGreaterThan(c.frame.width, 60, "\(c.identifier) is \(c.frame) - squeezed")
        }
    }
}
