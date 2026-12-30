import XCTest
import SwiftUI
@testable import PrinterPilot

/// The top bar's shared decisions, which a UI test cannot see directly.
///
/// The alignment used to be a side effect of whether a tab had a subtitle. It is now one constant used by
/// every tab, and these tests pin that it is one value and which one.
final class TabChromeTests: XCTestCase {
    /// MUTATION: change `TabChrome.titleAlignment` back to `.center`.
    ///
    /// Centred was tried and shipped in build 7, and the user saw the result The centre slot is sized by what the
    /// side items leave, so a wide trailing capsule starves it. Leading is a deliberate decision and this is the
    /// tripwire.
    func testTitleSitsBesideTheMarkOnEveryTab() {
        XCTAssertEqual(TabChrome.titleAlignment, .leading)
    }

    /// MUTATION: set `titleScrolls` to true, or wrap the title in a `MarqueeText` again.
    ///
    /// A tab name is our own short fixed text. Scrolling it is never right, and doing so is what made a
    /// title that fits easily look like it did not.
    func testTheTitleIsNeverATicker() {
        XCTAssertFalse(TabChrome.titleScrolls)
    }
}
