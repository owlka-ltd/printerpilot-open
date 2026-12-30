import XCTest
@testable import PrinterPilot

final class CameraScreenLabelTests: XCTestCase {
    private func rec(file: String) -> Recording {
        Recording(jobId: "j", file: file, startedAt: Date(), endedAt: nil, outcome: "", frames: 0, hasVideo: false, flags: [])
    }
    private func flag(_ t: TimeInterval, _ kind: FlagKind, _ text: String) -> Recording.Flag {
        Recording.Flag(at: Date(timeIntervalSince1970: t), layer: 1, kind: kind, text: text)
    }

    func testPickerTitleIsThePrintsDisplayName() {
        XCTAssertEqual(RecordingPickerLabel.title(for: rec(file: "Xmas_Slippers_94pc_x12_A1_14h18m.gcode.3mf")),
                       "Xmas Slippers 94pc x12 A1 14h18m")
        XCTAssertEqual(RecordingPickerLabel.title(for: nil), "Recording")
    }

    func testPlateEmptyErrorIsClearedByALaterOccupiedFlag() {
        let err = flag(10, .error, "The build plate looks empty on the camera, but the printer still says it is printing.")
        let back = flag(50, .state, "The plate looks occupied again on the camera.")
        XCTAssertEqual(FlagResolution.clearedAt(err, in: [err, back]), back.at)
        XCTAssertNil(FlagResolution.clearedAt(err, in: [err]))                       // still standing
        XCTAssertNil(FlagResolution.clearedAt(back, in: [err, back]))                // only the error is cleared
        let other = flag(10, .error, "Nozzle clog detected")
        XCTAssertNil(FlagResolution.clearedAt(other, in: [other, back]))             // other errors stay red
    }
}
