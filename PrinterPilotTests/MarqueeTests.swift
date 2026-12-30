import SwiftUI
import XCTest
@testable import PrinterPilot

/// When a long print name should move, and when it must not.
///
/// The decision is a plain function so it can be tested without hosting a view, and so the two
/// conditions that keep it STILL are as pinned as the one that makes it move. Those are the ones worth
/// protecting: a ticker that runs when the text already fits is noise on every card, and a ticker that
/// runs when Reduce Motion is on is the exact thing that setting exists to stop.
final class MarqueeRuleTests: XCTestCase {
    /// MUTANT: drop the `+ 0.5`, or compare with `>=`. A name that fits EXACTLY would start crawling,
    /// and because the measurement is in floating-point points that case is common, not exotic.
    func testTextThatFitsDoesNotMove() {
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 100, containerWidth: 200, reduceMotion: false))
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 200, containerWidth: 200, reduceMotion: false),
                       "a name that fits exactly must sit still")
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 200.4, containerWidth: 200, reduceMotion: false),
                       "a fraction of a point over is a measurement artefact, not an overflow")
    }

    /// MUTANT: remove the `reduceMotion` guard.
    func testReduceMotionStopsItEvenWhenItOverflows() {
        XCTAssertTrue(MarqueeRule.shouldScroll(textWidth: 400, containerWidth: 200, reduceMotion: false))
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 400, containerWidth: 200, reduceMotion: true),
                       "Reduce Motion is exactly the setting a ticker must obey")
    }

    /// MUTANT: drop the zero-width guards. Before a layout pass both widths are 0, and 0 > 0 + 0.5 is
    /// false by luck rather than by intent -- but a container of 0 with a measured text is a view that
    /// has not been laid out yet, and starting an animation against it sends the text off to nowhere.
    func testAnUnmeasuredViewDoesNotStartAnimating() {
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 0, containerWidth: 0, reduceMotion: false))
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 400, containerWidth: 0, reduceMotion: false),
                       "no container width yet means no layout yet")
        XCTAssertFalse(MarqueeRule.shouldScroll(textWidth: 0, containerWidth: 200, reduceMotion: false))
    }

    /// MUTATION: set `defaultSpeed` back to 24 or higher.
    func testTheDefaultSpeedIsSlowerThanTheOneOwnerComplainedAbout() {
        XCTAssertLessThan(MarqueeRule.defaultSpeed, 24)
        XCTAssertGreaterThan(MarqueeRule.defaultSpeed, 5, "slower than this and a long name takes minutes per pass")
    }

    /// MUTATION: drop the gap from the sum, or divide by something other than the speed.
    func testOnePassTakesTheTextPlusTheGapAtTheStatedSpeed() {
        XCTAssertEqual(MarqueeRule.cycleSeconds(textWidth: 200, gap: 40, speed: 12), 20, accuracy: 0.0001)
        XCTAssertEqual(MarqueeRule.cycleSeconds(textWidth: 400, gap: 40, speed: 20), 22, accuracy: 0.0001)
        // A name twice as long takes longer, at the SAME speed: speed is points per second, not seconds per pass.
        XCTAssertGreaterThan(MarqueeRule.cycleSeconds(textWidth: 400, gap: 36, speed: 14),
                             MarqueeRule.cycleSeconds(textWidth: 200, gap: 36, speed: 14))
    }

    /// MUTATION: remove the zero guard. A zero speed would make the duration infinite.
    func testAZeroOrNegativeSpeedFallsBackInsteadOfStalling() {
        let expected = MarqueeRule.cycleSeconds(textWidth: 100, gap: 36, speed: MarqueeRule.defaultSpeed)
        XCTAssertEqual(MarqueeRule.cycleSeconds(textWidth: 100, gap: 36, speed: 0), expected)
        XCTAssertEqual(MarqueeRule.cycleSeconds(textWidth: 100, gap: 36, speed: -5), expected)
        XCTAssertTrue(MarqueeRule.cycleSeconds(textWidth: 100, gap: 36, speed: 0).isFinite)
    }

    /// The shape that prompted this. Both names truncate to the same thing on a phone, and the part
    /// that tells them apart is past the cut.
    func testTheRealNamesThatMotivatedIt() {
        let a = "65x_Owl_Nightlight_adaptive_SV08Max"
        let b = "75x_Owl_Nightlight_fast_SV08Max"
        XCTAssertEqual(String(a.prefix(26)), "65x_Owl_Nightlight_adaptiv")
        XCTAssertNotEqual(a, b)
        XCTAssertEqual(String(a.prefix(19)), String(b.prefix(19)).replacingOccurrences(of: "75x", with: "65x"),
                       "they agree for the first 19 characters, which is why a tail ellipsis hides the difference")
    }

    /// MUTANT: drop any one of the three conditions in `isPaused`. The ticker would keep redrawing in the background, off screen,
    /// or under Reduce Motion, which is the battery drain this exists to stop.
    func testTheTickerPausesWhenItCannotBeSeenOrMotionIsOff() {
        XCTAssertFalse(MarqueeRule.isPaused(scenePhase: .active, appeared: true, reduceMotion: false), "foreground, visible: it runs")
        XCTAssertTrue(MarqueeRule.isPaused(scenePhase: .background, appeared: true, reduceMotion: false), "in the background it stops")
        XCTAssertTrue(MarqueeRule.isPaused(scenePhase: .inactive, appeared: true, reduceMotion: false), "inactive (app switcher) stops too")
        XCTAssertTrue(MarqueeRule.isPaused(scenePhase: .active, appeared: false, reduceMotion: false), "a view that has disappeared stops")
        XCTAssertTrue(MarqueeRule.isPaused(scenePhase: .active, appeared: true, reduceMotion: true), "Reduce Motion stops it")
    }
}
