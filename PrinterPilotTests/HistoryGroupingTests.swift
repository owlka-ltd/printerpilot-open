import XCTest
import SwiftUI
@testable import PrinterPilot

/// History shows PRINTS, not recording segments, and says in plain English how each ended.
final class HistoryGroupingTests: XCTestCase {
    private let json = """
    [{"print_id":"sv08-max-20250711T031401","file":"75x_Owl_Nightlight_fast_SV08Max.gcode",
      "started_at":"2025-07-11T03:14:01Z","ended_at":null,"duration_s":54000,"state":"in_progress",
      "frames":8820,"has_video":false,
      "flags":[{"at":"2025-07-11T09:00:00Z","layer":4,"kind":"error","text":"Heater fault"}],
      "segments":[
        {"job_id":"sv08-max-20250711T031401","started_at":"2025-07-11T03:14:01Z","ended_at":"2025-07-11T06:15:38Z","frames":1652,"outcome":"unknown"},
        {"job_id":"sv08-max-20250711T061552","started_at":"2025-07-11T06:15:52Z","ended_at":"2025-07-11T12:15:14Z","frames":3189,"outcome":"unknown"},
        {"job_id":"sv08-max-20250711T121618","started_at":"2025-07-11T12:16:18Z","ended_at":null,"frames":3979,"outcome":null}]}]
    """

    func testTheHubsPrintDecodesWithItsSegmentsInOrderAndAnOpenEnd() throws {
        let runs = try HubCoding.decode([PrintRun].self, from: Data(json.utf8))
        XCTAssertEqual(runs.count, 1)
        XCTAssertEqual(runs[0].segments.map(\.jobId),
                       ["sv08-max-20250711T031401", "sv08-max-20250711T061552", "sv08-max-20250711T121618"])
        XCTAssertNil(runs[0].endedAt)
        XCTAssertNil(runs[0].segments[2].endedAt)
        XCTAssertEqual(runs[0].durationS, 54000)
        XCTAssertEqual(runs[0].state, "in_progress")
    }

    func testEveryStateReadsInPlainEnglishNeverAsABareToken() {
        func label(_ s: String, _ c: RecordingOutcome.Context) -> String {
            PrintRun(printId: "p", file: "f", startedAt: Date(), endedAt: nil, durationS: 0, state: s,
                     frames: 0, hasVideo: false, flags: [], segments: []).outcomeKind.label(in: c)
        }
        // (state, label on a History row = a PRINT, label on the Playback screen = a camera CLIP)
        let want: [(String, String, String)] = [
            ("in_progress", "Printing now", "Recording"),
            ("complete", "Finished", "Finished"),
            ("cancelled", "Cancelled", "Cancelled"),
            ("error", "Failed", "Failed"),
            ("not_recorded", "Result not recorded", "Result not recorded"),
            ("something_new", "Result not recorded", "Result not recorded"),   // never shown raw
        ]
        for (s, p, c) in want {
            XCTAssertEqual(label(s, .print), p, s)
            XCTAssertEqual(label(s, .clip), c, s)
        }
        XCTAssertEqual(PrintRun(printId: "p", file: "f", startedAt: Date(), endedAt: nil, durationS: 0,
                                state: "in_progress", frames: 0, hasVideo: false, flags: [], segments: []).stateLabel,
                       "Printing now", "a History row says it in print words")
        for s in ["in_progress", "complete", "cancelled", "error", "not_recorded", "unknown"] {
            for c in [RecordingOutcome.Context.print, .clip] {
                XCTAssertFalse(label(s, c).contains("_"))
                XCTAssertNotEqual(label(s, c).lowercased(), "unknown")
            }
        }
    }

    func testAnEndNobodySawIsNotGuessedWhenAHubHasNoPrintsRoute() {
        let t = Date(timeIntervalSince1970: 1_790_000_000)
        func run(_ outcome: String, ended: Bool) -> PrintRun {
            PrintRun(single: Recording(jobId: "j", file: "f", startedAt: t, endedAt: ended ? t + 60 : nil,
                                       outcome: outcome, frames: 1, hasVideo: false, flags: []))
        }
        XCTAssertEqual(run("complete", ended: true).state, "complete")
        XCTAssertEqual(run("cancelled", ended: true).state, "cancelled")
        XCTAssertEqual(run("error", ended: true).state, "error")
        XCTAssertEqual(run("unknown", ended: true).state, "not_recorded")
        XCTAssertEqual(run("", ended: false).state, "in_progress")
    }

    func testTheHeaderCountsPrintsNotRecordings() {
        XCTAssertEqual(JobsView.countText(1), "1 print")
        XCTAssertEqual(JobsView.countText(4), "4 prints")
    }

    func testPlaybackOpensTheSegmentWithTheFirstErrorElseTheFirst() throws {
        var run = try HubCoding.decode([PrintRun].self, from: Data(json.utf8))[0]
        XCTAssertEqual(JobsView.playbackSegment(of: run), "sv08-max-20250711T061552",
                       "the 09:00 error is inside the second segment")
        run.flags = []
        XCTAssertEqual(JobsView.playbackSegment(of: run), "sv08-max-20250711T031401")
    }

    func testTheMockHubShowsOnePrintRowPerPrintAndTheRunningOneInSegments() async throws {
        let hub = MockHub(ticking: false)
        let runs = try await hub.prints(printerId: "sv08-max")
        let recs = try await hub.recordings(printerId: "sv08-max")
        XCTAssertEqual(runs.count, recs.count)
        XCTAssertEqual(runs.first { $0.state == "in_progress" }?.segments.count, 3)
    }
}

/// A hub older than `/prints` must not take History away, and a recording must map to an honest state.
final class PrintsFallbackTests: XCTestCase {
    private let t = Date(timeIntervalSince1970: 1_790_000_000)
    private func rec(_ id: String, _ outcome: String, ended: Bool = true) -> Recording {
        Recording(jobId: id, file: "f", startedAt: t, endedAt: ended ? t + 60 : nil, outcome: outcome,
                  frames: 1, hasVideo: false, flags: [], printerId: "p")
    }

    func testAHubWithoutThePrintsRouteFallsBackToOneRowPerRecording() async throws {
        let runs = try await printsOrRecordings(fetch: { throw HubError.notFound },
                                                recordings: { [self.rec("a", "complete"), self.rec("b", "cancelled")] })
        XCTAssertEqual(runs.map(\.printId), ["a", "b"])
        XCTAssertEqual(runs.map(\.state), ["complete", "cancelled"])
    }

    func testOtherErrorsAreNotSwallowedByTheFallback() async {
        do {
            _ = try await printsOrRecordings(fetch: { throw HubError.transport("down") }, recordings: { [] })
            XCTFail("a real failure must reach the screen")
        } catch { XCTAssertEqual(error as? HubError, .transport("down")) }
    }

    func testTheHubsAnswerIsUsedWhenItHasOne() async throws {
        let mine = PrintRun(single: rec("x", "complete"))
        let runs = try await printsOrRecordings(fetch: { [mine] }, recordings: { XCTFail("not needed"); return [] })
        XCTAssertEqual(runs, [mine])
    }

    func testStateMappingNeverGuessesAnEnd() {
        // success / failed are the print LEDGER's words; a recording never carries them, so they are
        // not a result we can read.
        XCTAssertEqual(PrintRun(single: rec("a", "success")).state, "not_recorded")
        XCTAssertEqual(PrintRun(single: rec("a", "failed")).state, "not_recorded")
        XCTAssertEqual(PrintRun(single: rec("a", "complete")).state, "complete")
        XCTAssertEqual(PrintRun(single: rec("a", "unknown")).state, "not_recorded", "an end with no known result")
        XCTAssertEqual(PrintRun(single: rec("a", "", ended: false)).state, "in_progress")
        XCTAssertEqual(PrintRun(single: rec("a", "unknown")).stateLabel, "Result not recorded")
    }

    func testPlaybackPicksTheSegmentHoldingTheFirstErrorWhenSeveralFlagsExist() {
        func seg(_ id: String, _ s: Double) -> PrintRun.Segment {
            .init(jobId: id, startedAt: t + s, endedAt: t + s + 99, frames: 1, outcome: nil)
        }
        var run = PrintRun(printId: "s1", file: "f", startedAt: t, endedAt: nil, durationS: 300, state: "in_progress",
                           frames: 3, hasVideo: false,
                           flags: [.init(at: t + 250, layer: 1, kind: .error, text: "late"),
                                   .init(at: t + 150, layer: 1, kind: .error, text: "early"),
                                   .init(at: t + 10, layer: 1, kind: .pause, text: "not an error")],
                           segments: [seg("s1", 0), seg("s2", 100), seg("s3", 200)])
        XCTAssertEqual(JobsView.playbackSegment(of: run), "s2", "the EARLIEST error (150s), not the first listed; a pause is ignored")
        run.flags = []
        XCTAssertEqual(JobsView.playbackSegment(of: run), "s1")
        run.segments = []
        XCTAssertEqual(JobsView.playbackSegment(of: run), "s1", "falls back to the print id")
    }
}

/// History's rows read the ONE outcome mapping (`RecordingOutcome`). The three vocabularies
/// (recording outcome, print-ledger outcome, the /prints `state`) are described on that enum.
final class HistoryRowLookTests: XCTestCase {
    private func run(_ state: String) -> PrintRun {
        PrintRun(printId: "p", file: "f", startedAt: Date(), endedAt: nil, durationS: 0, state: state,
                 frames: 0, hasVideo: false, flags: [], segments: [])
    }

    func testNoRawTokenReachesAHistoryRowLabel() {
        let raw: Set<String> = ["complete", "cancelled", "error", "unknown", "in_progress", "not_recorded",
                                "success", "failed", "cancelled_by_user", "something_new", ""]
        for s in raw {
            let label = JobsView.look(of: run(s)).label
            XCTAssertFalse(raw.contains(label), "raw token \(s) reached the label: \(label)")
            XCTAssertFalse(label.contains("_"), label)
        }
        // And through the real path a recording takes into a row.
        let t = Date(timeIntervalSince1970: 1_790_000_000)
        for w in ["complete", "cancelled", "error", "unknown", "success", "failed", ""] {
            let r = Recording(jobId: "j", file: "f", startedAt: t, endedAt: t + 60, outcome: w, frames: 1, hasVideo: false, flags: [])
            XCTAssertFalse(raw.contains(JobsView.look(of: PrintRun(single: r)).label), w)
        }
    }

    func testColourAndIconMappingIsPinned() {
        let want: [(String, String, Color, IconName)] = [
            ("complete", "Finished", Theme.success, .check),
            ("error", "Failed", Theme.danger, .x),
            ("in_progress", "Printing now", Theme.mark, .play),
            ("cancelled", "Cancelled", Theme.warning, .stop),     // amber, not grey
            ("not_recorded", "Result not recorded", Theme.muted, .stop),
        ]
        for (state, label, color, icon) in want {
            let l = JobsView.look(of: run(state))
            XCTAssertEqual(l.label, label, state)
            XCTAssertEqual(l.color, color, state)
            XCTAssertEqual(l.icon, icon, state)
        }
    }

    func testPrintStateRoundTripsThroughTheOneMapping() {
        for k in RecordingOutcome.allCases {
            XCTAssertEqual(RecordingOutcome(printState: k.printState), k)
        }
    }
}
