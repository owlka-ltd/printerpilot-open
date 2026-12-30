import XCTest
@testable import PrinterPilot

/// The queue that makes "a crash report is never lost" true across a relaunch.
final class CrashOutboxTests: XCTestCase {

    private var root: URL!

    override func setUpWithError() throws {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("crash-outbox-tests-\(UUID().uuidString)", isDirectory: true)
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: root)
    }

    private func report(signal: Int, kind: CrashReport.Kind = .crash) -> CrashReport {
        var r = CrashReport(kind: kind)
        r.signal = signal
        r.build = "12"
        return r.finalised()
    }

    // MARK: - It is on disk, and that is the whole point

    func testAQueuedReportIsStillThereForACompletelyNewOutboxOnTheSameFolder() throws {
        // MUTATION: hold the queue in memory (an array property) instead of writing files.
        //
        // THIS IS THE RELAUNCH. MetricKit hands a crash over on a LATER run, and the hub may be asleep or
        // unpaired at that moment. A queue that does not outlive the process loses the report in exactly the
        // case the feature exists for. A second instance on the same folder IS the next launch.
        let first = CrashOutbox(root: root)
        XCTAssertTrue(first.enqueue(report(signal: 11)))

        let afterRelaunch = CrashOutbox(root: root)
        XCTAssertEqual(afterRelaunch.pending().map(\.signal), [11])
    }

    func testTheReportComesBackIntactIncludingItsStack() throws {
        var r = CrashReport(kind: .crash)
        r.signal = 11
        r.terminationReason = "Namespace SIGNAL, Code 11"
        r.callStack = CrashReport.stack(fromJSON: Data(#"{"callStacks":[{"x":1}]}"#.utf8)).stack
        let finalised = r.finalised()

        let outbox = CrashOutbox(root: root)
        XCTAssertTrue(outbox.enqueue(finalised))
        XCTAssertEqual(CrashOutbox(root: root).pending(), [finalised])
    }

    // MARK: - Dedupe: MetricKit hands over the same payload every launch

    func testQueueingTheSameReportTwiceStoresItOnce() throws {
        // MUTATION: name the file with a UUID or a timestamp instead of the report id.
        //
        // `pastDiagnosticPayloads` still contains a payload on the next launch, so the same crash is rebuilt
        // every launch. Without dedupe, one crash becomes one report per launch for ever.
        let outbox = CrashOutbox(root: root)
        XCTAssertTrue(outbox.enqueue(report(signal: 11)))
        XCTAssertFalse(outbox.enqueue(report(signal: 11)), "the second enqueue of the same crash is a no-op")
        XCTAssertEqual(outbox.pending().count, 1)
    }

    func testAReportAlreadyDeliveredIsNotQueuedAgain() throws {
        // MUTATION: delete the delivered ledger, or have `markDelivered` only remove the file.
        //
        // Deleting the file is not enough: the next launch re-reads MetricKit, rebuilds the identical report,
        // finds no file, and sends it again — for ever. The ledger is what ends that.
        let outbox = CrashOutbox(root: root)
        let r = report(signal: 11)
        XCTAssertTrue(outbox.enqueue(r))
        outbox.markDelivered(id: r.id)
        XCTAssertTrue(outbox.pending().isEmpty)

        let nextLaunch = CrashOutbox(root: root)
        XCTAssertFalse(nextLaunch.enqueue(r), "a delivered crash must not come back on the next launch")
        XCTAssertTrue(nextLaunch.pending().isEmpty)
        XCTAssertTrue(nextLaunch.hasDelivered(r.id))
    }

    func testTwoDifferentCrashesBothQueue() throws {
        let outbox = CrashOutbox(root: root)
        XCTAssertTrue(outbox.enqueue(report(signal: 11)))
        XCTAssertTrue(outbox.enqueue(report(signal: 6)))
        XCTAssertEqual(Set(outbox.pending().compactMap(\.signal)), [11, 6])
    }

    // MARK: - Order, bounds and bad input

    func testTheBacklogClearsOldestFirst() throws {
        let outbox = CrashOutbox(root: root)
        for s in [1, 2, 3] {
            XCTAssertTrue(outbox.enqueue(report(signal: s)))
            // The sort key is the file's modification date; same-millisecond writes fall back to the name.
            Thread.sleep(forTimeInterval: 0.01)
        }
        XCTAssertEqual(outbox.pending().compactMap(\.signal), [1, 2, 3])
    }

    func testThePendingQueueIsBoundedAndDropsTheOldest() throws {
        // MUTATION: remove `trimPendingLocked`.
        //
        // This is the ONE place a report is ever discarded. Without the bound, a phone in a crash loop fills
        // the customer's storage — breaking the app for the sake of a diagnostic about the app.
        let outbox = CrashOutbox(root: root, maxPending: 3)
        for s in 1...6 {
            outbox.enqueue(report(signal: s))
            Thread.sleep(forTimeInterval: 0.01)
        }
        let held = outbox.pending().compactMap(\.signal)
        XCTAssertEqual(held.count, 3)
        XCTAssertEqual(held, [4, 5, 6], "the newest are kept and the oldest go")
    }

    func testAnUnfinalisedReportIsRefusedRatherThanWrittenToAFileCalledDotJSON() throws {
        let outbox = CrashOutbox(root: root)
        XCTAssertFalse(outbox.enqueue(CrashReport(kind: .crash)), "an empty id means finalised() was not called")
        XCTAssertTrue(outbox.pending().isEmpty)
    }

    func testAFileThatWillNotDecodeIsSetAsideRatherThanDeleted() throws {
        // MUTATION: in `pending()`, `try? fm.removeItem(at: url)` instead of moving it to `.corrupt`.
        //
        // A report that will not decode can never be sent, so leaving it in the queue would mislead every
        // future count — but DELETING it is not the answer either, because "this build cannot parse it" is
        // not "it is worthless": a downgrade meeting a newer report's `kind` lands exactly here. It is set
        // aside, so the bytes are still on the phone.
        let outbox = CrashOutbox(root: root)
        let good = report(signal: 11)
        XCTAssertTrue(outbox.enqueue(good))
        let junk = root.appendingPathComponent("outbox/not-a-report.json")
        try Data("{{{ truncated".utf8).write(to: junk)

        XCTAssertEqual(outbox.pending(), [good], "the readable report survives its undecodable neighbour")
        XCTAssertFalse(FileManager.default.fileExists(atPath: junk.path), "it leaves the queue")
        XCTAssertTrue(FileManager.default.fileExists(atPath: junk.appendingPathExtension("corrupt").path),
                      "but it is set aside, not destroyed")
    }

    func testAReportThatCannotBeREADYetIsLeftExactlyWhereItIs() throws {
        // MUTATION: in `pending()`, collapse the read and the decode back into one `try?` that removes the
        // file on either failure. (That is what the first version of this did.)
        //
        // ***THIS IS A REAL WAY TO LOSE A CRASH REPORT, and it is the one the reviewer found.*** MetricKit can
        // launch the app in the BACKGROUND after a reboot, before the phone has been unlocked — and a file
        // written with the default data-protection class cannot be read until first unlock. Treating "I could
        // not read it just now" as "it is corrupt" deletes the only copy of the report, in precisely the
        // circumstance the feature exists for.
        //
        // An unreadable file is simulated with a DIRECTORY named `<id>.json`: `Data(contentsOf:)` throws on
        // it, while the bytes are plainly still there afterwards.
        let outbox = CrashOutbox(root: root)
        let good = report(signal: 11)
        XCTAssertTrue(outbox.enqueue(good))

        let unreadable = root.appendingPathComponent("outbox/cannot-read-me.json")
        try FileManager.default.createDirectory(at: unreadable, withIntermediateDirectories: true)

        XCTAssertEqual(outbox.pending(), [good], "the readable report still comes back")
        XCTAssertTrue(FileManager.default.fileExists(atPath: unreadable.path),
                      "a report that could not be read must be LEFT ALONE, not deleted")
        XCTAssertFalse(FileManager.default.fileExists(atPath: unreadable.appendingPathExtension("corrupt").path),
                       "and it must not be written off as corrupt either")

        // And it is still there on the next launch, to be read by an attempt that can read it.
        XCTAssertEqual(CrashOutbox(root: root).pending(), [good])
        XCTAssertTrue(FileManager.default.fileExists(atPath: unreadable.path))
    }

    func testAnEmptyOutboxIsEmptyRatherThanAnError() throws {
        // The first launch of a fresh install: no folder exists yet.
        XCTAssertTrue(CrashOutbox(root: root).pending().isEmpty)
        XCTAssertEqual(CrashOutbox(root: root).pendingCount(), 0)
    }

    func testTheDeliveredLedgerIsBoundedButForgettingOnlyCostsADuplicate() throws {
        // Bounded on purpose, and this is the safe direction to fail: forgetting an id costs ONE extra
        // request that the hub deduplicates on its primary key. Forgetting in the other direction — dropping
        // a queued report — would lose a crash.
        let outbox = CrashOutbox(root: root, maxDeliveredIDs: 2)
        let a = report(signal: 1), b = report(signal: 2), c = report(signal: 3)
        for r in [a, b, c] { outbox.markDelivered(id: r.id) }
        XCTAssertFalse(outbox.hasDelivered(a.id), "the oldest delivered id is forgotten past the bound")
        XCTAssertTrue(outbox.hasDelivered(b.id))
        XCTAssertTrue(outbox.hasDelivered(c.id))
    }
}
