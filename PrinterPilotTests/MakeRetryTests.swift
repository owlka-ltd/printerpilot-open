import SwiftUI
import XCTest
@testable import PrinterPilot

/// The Make tab used to latch a failure: one failed load and it said "your Library isn't available"
/// until the screen was destroyed, even after the hub came back. The user hit exactly that while the
/// hub's access log showed his phone getting HTTP 200.
final class MakeRetryTests: XCTestCase {
    /// THE BUG. MUTATION: return false here, or drop the `.unavailable` arm, and the screen
    /// goes back to latching for ever.
    func testComingBackAfterAFailureRetries() {
        XCTAssertTrue(MakeRetry.shouldRetry(phase: .active, state: .unavailable))
    }

    /// The case that actually happens: a VPN drop or a hub restart. MUTATION: leave
    /// `.unreachable` out of the switch and the retry fires for the rarer reason only.
    func testComingBackAfterTheHubWasUnreachableRetries() {
        XCTAssertTrue(MakeRetry.shouldRetry(phase: .active, state: .unreachable("no route")))
    }

    /// MUTATION: widen it to any state. Every glance at another app then costs a request on
    /// the customer's home network, for a Library that already loaded.
    func testASuccessfulLibraryIsNotRefetchedOnEveryGlance() {
        XCTAssertFalse(MakeRetry.shouldRetry(phase: .active, state: .ok))
    }

    /// There is no hub to ask, so retrying cannot help and the screen already says so.
    /// MUTATION: include `.noHub` -- this fails.
    func testNoHubIsNotRetried() {
        XCTAssertFalse(MakeRetry.shouldRetry(phase: .active, state: .noHub))
    }

    /// Only on the way back IN. MUTATION: drop the phase check and it fires while the app is
    /// going to the background, which is the one moment the request cannot be seen through.
    func testGoingAwayDoesNotRetry() {
        XCTAssertFalse(MakeRetry.shouldRetry(phase: .background, state: .unavailable))
        XCTAssertFalse(MakeRetry.shouldRetry(phase: .inactive, state: .unavailable))
    }
}
