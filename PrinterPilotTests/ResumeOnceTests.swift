import XCTest
@testable import PrinterPilot

// The build-12 crash: `CheckedContinuation.resume(throwing:)` reached a continuation that had already been resumed,
// inside `URLSessionRelaySocket.ping()`. Four TestFlight reports, all from one iPhone.
//
// HOW THESE FAIL ON THE UNFIXED CODE, which is not the usual way. Resuming a checked continuation twice is a
// `_assertionFailure` -> SIGTRAP: not a throw, not an `XCTFail`. So the tests that reproduce the double-fire do not
// go red on the old code -- they KILL THE TEST PROCESS, which xcodebuild reports as a crashed run. That is a louder
// failure than a red assertion, not a weaker one, and it is the same event that killed the app on the user's phone.
// The revert-check table in the report says which test produced which signal.
//
// `ResumeOnceTests` fails the ordinary way as well: it asserts on the Bool that says who won, so removing the
// guard makes an assertion red before it makes anything trap.

private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    func bump() { lock.lock(); n += 1; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return n }
}

final class ResumeOnceTests: XCTestCase {

    func testTheFirstResumeWinsAndLaterOnesAreDropped() async {
        let value: Int = await withCheckedContinuation { (c: CheckedContinuation<Int, Never>) in
            let once = ResumeOnce(c, whenDropped: .success(-1))
            XCTAssertTrue(once.resume(returning: 1), "the first resume must be the one that takes effect")
            XCTAssertFalse(once.resume(returning: 2), "a second resume must be dropped, not trap")
            XCTAssertFalse(once.resume(returning: 3))
        }
        XCTAssertEqual(value, 1, "the awaiting task sees the FIRST answer, not the last")
    }

    func testTheCrashShapeAnErrorArrivingAfterASuccess() async throws {
        // Exactly the build-12 frames: a successful resume, then `resume(throwing:)` on the same continuation.
        try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
            let once = ResumeOnce(c, whenDropped: .failure(RelayLinkError.closed))
            XCTAssertTrue(once.resume())
            XCTAssertFalse(once.resume(throwing: RelayLinkError.closed),
                           "this call is the one in the four crash reports; it must do nothing")
        }
    }

    func testExactlyOneOfSixtyFourRacingResumesWins() async {
        // The callbacks arrive on whichever lane the framework is draining -- the four crashes landed on
        // threads 1, 3, 8 and 9. A plain `var resumed = false` passes the two tests above and loses this one.
        //
        // The race is started OFF the continuation body and the count is only read once every iteration has
        // finished: resuming wakes the awaiting task immediately, so asserting straight after the `await`
        // would read `wins` while the other 63 iterations were still running.
        let wins = Counter()
        let raceFinished = expectation(description: "all 64 attempted resumes have returned")
        let value: Int = await withCheckedContinuation { (c: CheckedContinuation<Int, Never>) in
            let once = ResumeOnce(c, whenDropped: .success(-1))
            DispatchQueue.global().async {
                DispatchQueue.concurrentPerform(iterations: 64) { i in
                    if once.resume(returning: i) { wins.bump() }
                }
                raceFinished.fulfill()
            }
        }
        await fulfillment(of: [raceFinished], timeout: 20)
        XCTAssertEqual(wins.value, 1, "exactly one resume may win, whatever order 64 queues arrive in")
        XCTAssertTrue((0..<64).contains(value), "and the value delivered is one that was actually offered")
    }

    func testADroppedWrapperAnswersWithTheStatedValueRatherThanHanging() async {
        // NEVER ZERO TIMES. If this test HANGS instead of passing, the guard has traded a crash for a
        // permanently stuck task, which is the worse bug: no report, no message, nothing to find it by.
        let value: Int = await withCheckedContinuation { (c: CheckedContinuation<Int, Never>) in
            var once: ResumeOnce<Int, Never>? = ResumeOnce(c, whenDropped: .success(99))
            once = nil      // the last reference goes and nobody ever resumed it
            XCTAssertNil(once)
        }
        XCTAssertEqual(value, 99, "a dropped callback must answer with `whenDropped`")
    }

    func testADroppedWrapperCanAnswerWithAnError() async {
        do {
            try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
                var once: ResumeOnce<Void, Error>? = ResumeOnce(c, whenDropped: .failure(RelayLinkError.closed))
                once = nil
                XCTAssertNil(once)
            }
            XCTFail("a dropped callback must not read as success")
        } catch {
            XCTAssertEqual(error as? RelayLinkError, .closed)
        }
    }

    func testTheWrapperIsDeallocatedOnceItsCallbackIsGone() async {
        // The whole never-zero guarantee rests on `deinit` actually running, so this watches the object
        // die through a WEAK reference rather than just re-reading the variable it was cleared from.
        // An earlier version of this test asserted `once == nil` straight after setting it to nil, which
        // pinned nothing: it would have passed against a wrapper that leaked itself and therefore never
        // answered a dropped callback at all.
        weak var observed: ResumeOnce<Void, Never>?
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            var once: ResumeOnce<Void, Never>? = ResumeOnce(c, whenDropped: .success(()))
            observed = once
            XCTAssertNotNil(observed, "the weak reference must see a live object to be worth anything")
            once?.resume()
            once = nil
        }
        XCTAssertNil(observed, "the wrapper must not outlive its callback, or `deinit` never runs")
    }
}

final class RelaySocketPingTests: XCTestCase {

    // MARK: The bug

    func testAPongFollowedByALateErrorDoesNotKillTheApp() async throws {
        // THE BUILD-12 CRASH, driven through the seam. `sendPing`'s handler is called once for the pong and
        // again when the task tears down with that ping still outstanding. On the unfixed code the second
        // call is a SIGTRAP and this test process dies on this line.
        try await URLSessionRelaySocket.ping { handler in
            handler(nil)                                    // the pong arrives
            handler(URLError(.networkConnectionLost))       // teardown drains the same handler
        }
        // Reaching this line at all is the assertion: the ping answered once and the process is alive.
    }

    func testTwoErrorsOnTheSameHandlerThrowOnceAndOnlyOnce() async {
        var caught: [Error] = []
        do {
            try await URLSessionRelaySocket.ping { handler in
                handler(URLError(.networkConnectionLost))
                handler(URLError(.cancelled))
            }
        } catch { caught.append(error) }
        XCTAssertEqual(caught.count, 1, "one ping, one answer")
        XCTAssertEqual((caught.first as? URLError)?.code, .networkConnectionLost,
                       "the first error is the one the keepalive loop reconnects on")
    }

    func testTheTwoCallsAreSafeWhenTheyLandOnDifferentQueues() async {
        // The real thing never calls the handler twice from one stack frame; the calls come off separate
        // dispatch lanes. A guard that only works when both calls share a thread passes the tests above.
        // Which call wins is genuinely a race, so nothing here asserts WHICH answer arrives -- only that one
        // does, and that the loser does not take the process down.
        let bothCalled = expectation(description: "both handler calls have returned")
        bothCalled.expectedFulfillmentCount = 2
        var answered = 0
        do {
            try await URLSessionRelaySocket.ping { handler in
                DispatchQueue.global(qos: .userInitiated).async { handler(nil); bothCalled.fulfill() }
                DispatchQueue.global(qos: .utility).async {
                    handler(URLError(.networkConnectionLost)); bothCalled.fulfill()
                }
            }
            answered = 1
        } catch {
            answered = 1
        }
        await fulfillment(of: [bothCalled], timeout: 20)
        XCTAssertEqual(answered, 1, "the ping resolved exactly once")
    }

    func testAStormOfThirtyTwoCallsOnOneHandlerResolvesOnce() async {
        let allCalled = expectation(description: "every call has been made")
        allCalled.expectedFulfillmentCount = 32
        var answered = 0
        do {
            try await URLSessionRelaySocket.ping { handler in
                for i in 0..<32 {
                    DispatchQueue.global().async {
                        handler(i == 0 ? nil : URLError(.networkConnectionLost))
                        allCalled.fulfill()
                    }
                }
            }
            answered = 1
        } catch {
            answered = 1
        }
        await fulfillment(of: [allCalled], timeout: 30)
        XCTAssertEqual(answered, 1)
    }

    // MARK: Exactly once, in both directions

    func testASinglePongResumesTheCaller() async throws {
        try await URLSessionRelaySocket.ping { $0(nil) }
    }

    func testASingleErrorIsThrownToTheCaller() async {
        do {
            try await URLSessionRelaySocket.ping { $0(URLError(.timedOut)) }
            XCTFail("a failed ping must throw, or the keepalive loop never reconnects")
        } catch {
            XCTAssertEqual((error as? URLError)?.code, .timedOut)
        }
    }

    func testAHandlerThatNeverFiresThrowsRatherThanHangingTheKeepalive() async {
        // A task torn down with a ping outstanding can release the handler without calling it. With no
        // answer, `RelayTransport.session`'s keepalive loop awaits here for the lifetime of the process: no
        // crash, no reconnect, and a dead connection that looks healthy. If this test HANGS, that is the bug.
        do {
            try await URLSessionRelaySocket.ping { _ in }   // takes the handler, drops it un-fired
            XCTFail("a dropped handler must not read as a successful ping")
        } catch {
            XCTAssertEqual(error as? RelayLinkError, .closed,
                           "the keepalive loop treats a throw as `reconnect`, which is the right answer here")
        }
    }

    // MARK: The wire is unchanged

    func testThePingStillGoesThroughTheTaskExactlyOnce() async throws {
        let sends = Counter()
        try await URLSessionRelaySocket.ping { handler in sends.bump(); handler(nil) }
        XCTAssertEqual(sends.value, 1, "the guard is on the ANSWER; it must not retry or swallow the send")
    }
}

final class HubFinderResumeOnceTests: XCTestCase {

    func testABonjourSearchAnswersExactlyOnceAndKeepsItsBlockedRule() async {
        // `BonjourHubFinder` builds its own `NWBrowser`, so this drives the real thing with a short timeout.
        // Three independent callers can reach `Run.finish` -- the state handler, the results handler and the
        // timeout -- and on a double resume this traps rather than returning. Nothing is asserted about WHAT
        // it finds: this machine may or may not have a hub announcing, and that is not what is under test.
        for _ in 0..<3 {
            let search = await BonjourHubFinder().search(timeout: 0.5)
            XCTAssertFalse(search.blocked && !search.hubs.isEmpty,
                           "`blocked` only means the customer said no, which cannot be true of a search that found a hub")
        }
    }
}
