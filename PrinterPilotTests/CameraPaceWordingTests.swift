import XCTest
@testable import PrinterPilot

/// The product must not overstate what it does. Through the relay the hub pushes about two pictures a second
/// by design, and the Snapmaker U1's firmware will not beat one every few seconds on any road -- so a badge
/// reading "Live" over either of those is the app claiming something it is not delivering.
final class CameraPaceWordingTests: XCTestCase {

    func testTheBadgeNeverSaysLiveWhenPicturesAreNotVideo() {
        XCTAssertNotEqual(LiveCameraView.badgeWording(note: nil, route: .relay), "Live",
                          "two pictures a second is not live video")
        XCTAssertNotEqual(LiveCameraView.badgeWording(note: "About one picture every few seconds, not smooth video.",
                                                      route: .lan), "Live",
                          "the U1's firmware ceiling applies on the home network too")
        XCTAssertNotEqual(LiveCameraView.badgeWording(note: "About one picture every few seconds, not smooth video.",
                                                      route: .relay), "Live")
    }

    func testLiveIsStillSaidWhereItIsTrue() {
        // MJPEG straight off the home network really is video: the SV08 measures about six pictures a second.
        XCTAssertEqual(LiveCameraView.badgeWording(note: nil, route: .lan), "Live")
    }

    func testTheCamerasOwnNoteWinsOverTheAppsGuess() {
        // The driver knows the firmware's ceiling; the app must not talk over it with a faster claim.
        let u1 = "About one picture every few seconds, not smooth video."
        XCTAssertEqual(LiveCameraView.badgeWording(note: u1, route: .relay), "Every few seconds")
        XCTAssertEqual(LiveCameraView.badgeWording(note: u1, route: .lan), "Every few seconds")
    }

    func testAnEmptyNoteIsNotTreatedAsAClaim() {
        XCTAssertEqual(LiveCameraView.badgeWording(note: "", route: .lan), "Live")
        XCTAssertEqual(LiveCameraView.badgeWording(note: "", route: .relay), "About 2 a second")
    }

    func testACamerasPaceNoteSurvivesDecodingFromTheHub() throws {
        // The hub already sends `note` for the U1 (`camera_entry` + the moonraker driver). It reached the app
        // and was thrown away until this property existed, so the app had nothing truthful to show.
        let json = Data("""
        {"id": "u1-cam", "name": "Camera", "live_url": "/v1/cameras/u1-cam/live",
         "snapshot_url": "/v1/cameras/u1-cam/snapshot",
         "note": "About one picture every few seconds, not smooth video."}
        """.utf8)
        let cam = try HubCoding.makeDecoder().decode(Printer.Camera.self, from: json)
        XCTAssertEqual(cam.note, "About one picture every few seconds, not smooth video.")
    }

    func testACameraWithNoNoteDecodesWithNone() throws {
        let json = Data("""
        {"id": "a1-cam", "name": "Chamber camera", "live_url": "/v1/cameras/a1-cam/live",
         "snapshot_url": "/v1/cameras/a1-cam/snapshot"}
        """.utf8)
        XCTAssertNil(try HubCoding.makeDecoder().decode(Printer.Camera.self, from: json).note)
    }
}
