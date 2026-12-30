import XCTest
@testable import PrinterPilot

/// The printer page's camera card after a print: the last print's final picture by default, its playback one tap away, and a "Live"
/// button for the live camera. While a print runs the card is live, as before.
@MainActor
final class LastPrintShotTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_790_000_000)

    private func rec(_ id: String, startedAt: TimeInterval, ended: Bool, frames: Int = 100, outcome: String = "complete") -> Recording {
        Recording(jobId: id, file: "\(id).gcode", startedAt: t0.addingTimeInterval(startedAt),
                  endedAt: ended ? t0.addingTimeInterval(startedAt + 3_600) : nil,
                  outcome: ended ? outcome : "", frames: frames, hasVideo: false, flags: [])
    }

    // MARK: Which recording

    func testTheNewestFinishedRecordingIsPicked() {
        let list = [rec("old", startedAt: 0, ended: true), rec("new", startedAt: 10_000, ended: true)]
        XCTAssertEqual(LastPrintShot.finishedRecording(in: list)?.jobId, "new")
        XCTAssertEqual(LastPrintShot.finishedRecording(in: list.reversed())?.jobId, "new", "order of the list does not matter")
    }

    func testAnOpenNewestRecordingMeansNoShot() {
        // A print in progress (or one the hub has not closed yet) belongs to the live card, even with an older finished one.
        let list = [rec("old", startedAt: 0, ended: true), rec("running", startedAt: 10_000, ended: false)]
        XCTAssertNil(LastPrintShot.finishedRecording(in: list))
    }

    func testNoRecordingsOrNoFramesMeansNoShot() {
        XCTAssertNil(LastPrintShot.finishedRecording(in: []))
        XCTAssertNil(LastPrintShot.finishedRecording(in: [rec("empty", startedAt: 0, ended: true, frames: 0)]))
    }

    func testTheLabelSaysHowItEndedAndWhen() async throws {
        let loaded = await LastPrintShot.load(hub: MockHub(ticking: false), printerId: "a1")
        let shot = try XCTUnwrap(loaded)
        let end = try XCTUnwrap(shot.recording.endedAt)
        XCTAssertEqual(shot.title, "gridfinity_bin.3mf")
        XCTAssertTrue(shot.ended(now: end.addingTimeInterval(7_200)).hasPrefix("Finished "))
        let unknown = LastPrintShot(recording: rec("x", startedAt: 0, ended: true, outcome: "unknown"), entry: shot.entry)
        XCTAssertTrue(unknown.ended().hasPrefix("Ended "), "never \"Result not recorded 2 hr ago\"")
    }

    // MARK: Loading from the hub

    func testLoadGivesTheFinishedPrintsLastFrame() async throws {
        let hub = MockHub(ticking: false)
        let loaded = await LastPrintShot.load(hub: hub, printerId: "a1")
        let shot = try XCTUnwrap(loaded)
        XCTAssertEqual(shot.recording.jobId, "a1-0210")
        let all = try await hub.recordingIndex(jobId: "a1-0210")
        XCTAssertEqual(shot.entry, all.last, "the LAST picture of the print, not its first")
    }

    func testLoadIsNilWhileThePrintersNewestRecordingIsStillOpen() async {
        let shot = await LastPrintShot.load(hub: MockHub(ticking: false), printerId: "sv08-max")
        XCTAssertNil(shot)
    }

    // MARK: When the card shows it

    func testTheCardShowsTheLastShotOnlyWhenNothingIsPrintingAndLiveWasNotAsked() async throws {
        let hub = MockHub(ticking: false)
        let loaded = await LastPrintShot.load(hub: hub, printerId: "a1")
        let shot = try XCTUnwrap(loaded)
        var p = try await hub.printer(id: "a1")
        for idle in [PrinterState.idle, .complete, .cancelled, .error] {
            p.state = idle
            XCTAssertTrue(PrinterCameraCard.showsLastShot(for: p, shot: shot, wantsLive: false), "\(idle)")
            XCTAssertFalse(PrinterCameraCard.showsLastShot(for: p, shot: shot, wantsLive: true), "Live pressed: \(idle)")
            XCTAssertFalse(PrinterCameraCard.showsLastShot(for: p, shot: nil, wantsLive: false), "nothing to show: \(idle)")
        }
        for active in [PrinterState.printing, .paused] {
            p.state = active
            XCTAssertFalse(PrinterCameraCard.showsLastShot(for: p, shot: shot, wantsLive: false), "a running print stays live: \(active)")
        }
    }

    // MARK: Tapping it opens playback at the print's end

    func testOpeningOnTheShotsPrintLandsOnItsLastFrameWithLiveOneTapAway() async throws {
        let hub = MockHub(ticking: false)
        let loaded = await LastPrintShot.load(hub: hub, printerId: "a1")
        let shot = try XCTUnwrap(loaded)
        let l = PlaybackLoader(hub: hub, printerId: "a1", preferredJobId: shot.recording.jobId)
        await l.load()
        XCTAssertEqual(l.selected?.jobId, "a1-0210")
        XCTAssertFalse(l.isLive, "opens on the recording, not on now")
        XCTAssertEqual(l.currentEntry?.at, shot.entry.at, "on the same picture the card showed")
        await l.backToLive()
        XCTAssertTrue(l.isLive, "the camera screen's Back to live still reaches the live camera")
        l.stop()
    }
}
