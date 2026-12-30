import XCTest
@testable import PrinterPilot

/// THE "Sliced with" CHIP SAYS WHAT SLICED THE FILE (it showed only the words "Sliced with").
final class SlicedWithChipTests: XCTestCase {
    private static let helmet = #"""
    {"attempt_id":"a1","slicer":"OrcaSlicer 2.4.2","settings":{
      "layer_height":"0.28","sparse_infill_density":"10%","wall_loops":"3","enable_support":"1",
      "filament_settings_id":["Snapmaker PLA @U1"],"print_settings_id":"0.28mm Standard @Snapmaker U1","printer_settings_id":"Snapmaker U1 (0.4 nozzle)"}}
    """#

    private func record(_ json: String) throws -> PrintSettingsRecord { try PrintSettingsRecord.parse(Data(json.utf8)) }

    func testHelmetChipSaysSlicerAndSummary() throws {
        let r = try record(Self.helmet)
        XCTAssertEqual(r.slicer, "OrcaSlicer 2.4.2")
        XCTAssertEqual(SlicedWithLogic.chipTitle(r), "Sliced with OrcaSlicer 2.4.2")
        XCTAssertEqual(SlicedWithLogic.chipSecondLine(r), "0.28 mm · 10% infill · 3 walls · supports · Snapmaker PLA @U1")
    }

    func testOlderHubWithoutSlicerStillShowsTheSummaryNeverTheBareWords() throws {
        let r = try record(#"{"attempt_id":"a","settings":{"layer_height":"0.2","sparse_infill_density":"15","wall_loops":"1","enable_support":"0"}}"#)
        XCTAssertNil(r.slicer)
        XCTAssertEqual(SlicedWithLogic.chipTitle(r), "Sliced with 0.2 mm · 15% infill · 1 wall · no supports")
        XCTAssertNil(SlicedWithLogic.chipSecondLine(r), "the summary is already on line one")
    }

    func testUnknownSettingsAreLeftOutAndNothingAtAllFallsBackToTheWords() throws {
        let r = try record(#"{"attempt_id":"a","settings":{"layer_height":"0.16"}}"#)
        XCTAssertEqual(SlicedWithLogic.summary(r), "0.16 mm")
        let none = PrintSettingsRecord(attemptId: "", settings: [PrintSettingsRecord.Entry(key: "x", value: "1")])
        XCTAssertNil(SlicedWithLogic.summary(none))
        XCTAssertEqual(SlicedWithLogic.chipTitle(none), "Sliced with")
    }

    func testBlankSlicerFieldIsTreatedAsAbsent() throws {
        XCTAssertNil(try record(#"{"slicer":"  ","settings":{"layer_height":"0.2"}}"#).slicer)
    }
}
