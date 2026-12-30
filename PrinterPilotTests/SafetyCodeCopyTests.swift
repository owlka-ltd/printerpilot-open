import XCTest
@testable import PrinterPilot

/// The words of the safety-code check, on BOTH screens — including the branch a customer on an old
/// hub actually lands in, which had no test at all until this file.
///
/// WHY THIS GAP MATTERED MORE THAN IT LOOKED. Six tests already named the fingerprint and every one
/// was about the phone TYPING a code or about the derivation itself. The phone SHOWING a code whose
/// Mac is too old to supply one was covered by nothing, and the independent reviewer concluded it was
/// still unfixed when it had already been fixed. If a reviewer reading the diff cannot tell, nobody
/// can, and that is what an untested string costs.
///
/// AND IT IS THE FIRST THING THE USER SEES. The hub runs the code installed on his Mac, not the code in this
/// repo, so the day build 13 reaches his phone his hub IS the too-old case. This is the default path on day
/// one, not a fallback.
final class SafetyCodeCopyTests: XCTestCase {

    // MARK: The phone SHOWING a code, with nothing from its hub

    /// Mutation: return `Showing(title: "", fingerprint: nil, body: "", needsAction: false)` for the
    /// nil case, i.e. render blank space. Every assertion below goes red.
    func testWithNoFingerprintFromTheHubTheScreenNamesTheCauseAndTheAction() {
        let copy = SafetyCodeCopy.showing(fingerprint: nil)

        XCTAssertNil(copy.fingerprint, "there is nothing to show, so nothing may be presented as a code")
        XCTAssertFalse(copy.title.isEmpty, "a blank heading next to a 12-character code reads as a glitch")
        XCTAssertFalse(copy.body.isEmpty,
                       "BLANK IS THE ONE FORBIDDEN OUTCOME: the other phone is meanwhile asking the "
                       + "customer to compare ten characters, and empty space next to a confident "
                       + "instruction is how someone learns to tap past a safety check")

        // It must say WHY, in words about their Mac rather than about our software versions.
        XCTAssertTrue(copy.body.lowercased().contains("too old"), "the cause is not named: \(copy.body)")
        XCTAssertTrue(copy.body.contains("Mac"), "the cause is not attributed to their Mac: \(copy.body)")
        // And WHAT TO DO. A dead end here leaves the customer unable to pair and unable to act.
        XCTAssertTrue(copy.body.lowercased().contains("update"), "no action is offered: \(copy.body)")
        // And it must not be styled as calm supporting text.
        XCTAssertTrue(copy.needsAction, "the absent case needs the customer to do something, so it must say so")
    }

    /// An empty string is the same situation as nil and must not slip through as a code.
    /// Mutation: `guard let fingerprint` without the `!fingerprint.isEmpty` test -> red.
    func testAnEmptyFingerprintIsTreatedAsAbsentRatherThanShownAsACode() {
        let copy = SafetyCodeCopy.showing(fingerprint: "")
        XCTAssertNil(copy.fingerprint)
        XCTAssertTrue(copy.needsAction)
        XCTAssertEqual(copy, SafetyCodeCopy.showing(fingerprint: nil),
                       "empty and absent are one case; two spellings would mean two behaviours")
    }

    // MARK: The phone SHOWING a code, with one

    /// Mutation: swap the two branches -> red.
    func testWithAFingerprintTheScreenShowsItAndDoesNotWarn() {
        let copy = SafetyCodeCopy.showing(fingerprint: "GZ7ZQ-85D9E")
        XCTAssertEqual(copy.fingerprint, "GZ7ZQ-85D9E")
        XCTAssertFalse(copy.needsAction, "a working safety code is not a problem to be fixed")
        XCTAssertFalse(copy.body.lowercased().contains("too old"),
                       "the happy path must not carry the warning's words")
        XCTAssertFalse(copy.body.lowercased().contains("update"))
    }

    // MARK: The phone TYPING a code

    /// THE PROPERTY THE REWORDING EXISTS FOR. The typing phone cannot know whether the other phone
    /// has a safety code, because that depends on the OTHER Mac's hub version. It used to say "The
    /// other phone is showing these ten characters", which is an assertion about something it cannot
    /// see. Told to compare against blank space, a customer either taps "they match" without looking
    /// — worse than no check, because it trains them past it — or taps "they are different" and
    /// cannot pair at all.
    ///
    /// Mutation: restore `instruction` to "The other phone is showing these ten characters…" -> red.
    func testTheTypingPhoneNeverAssertsWhatTheOtherPhoneIsShowing() {
        let copy = SafetyCodeCopy.checking()

        XCTAssertFalse(copy.instruction.lowercased().contains("is showing"),
                       "this phone cannot know what the other one displays: \(copy.instruction)")
        // It directs the eye instead of making a claim, and both outcomes are conditional.
        XCTAssertTrue(copy.instruction.lowercased().contains("if it shows"),
                      "the match must be stated as a condition, not a fact: \(copy.instruction)")
        XCTAssertTrue(copy.instruction.lowercased().contains("if they are different"),
                      "the mismatch outcome must be named: \(copy.instruction)")
    }

    /// Mutation: delete `ifNothingToCompare`, or make it optional and nil -> red.
    func testTheTypingPhoneAlwaysExplainsTheNothingToCompareCase() {
        let copy = SafetyCodeCopy.checking()
        XCTAssertFalse(copy.ifNothingToCompare.isEmpty,
                       "the other phone may legitimately have no code; leaving that unexplained is the "
                       + "trap this wording was changed to close")
        XCTAssertTrue(copy.ifNothingToCompare.lowercased().contains("no code"),
                      "the case must be recognisable to someone looking at a screen with no code")
        XCTAssertTrue(copy.ifNothingToCompare.lowercased().contains("update"),
                      "and it must say what to do about it")
    }

    // MARK: The two screens have to make sense together

    /// The pair of screens is the feature; either one alone proves nothing. A customer on an old hub
    /// reads BOTH, and both must point at the same action.
    func testBothScreensPointAtTheSameActionWhenTheHubIsTooOld() {
        let showing = SafetyCodeCopy.showing(fingerprint: nil)
        let checking = SafetyCodeCopy.checking()
        XCTAssertTrue(showing.body.lowercased().contains("update")
                      && checking.ifNothingToCompare.lowercased().contains("update"),
                      "the two screens must not give a customer two different instructions")
    }

    /// Nothing here may be an empty string: every field reaches a screen.
    func testNoFieldIsEverEmpty() {
        for copy in [SafetyCodeCopy.showing(fingerprint: nil),
                     SafetyCodeCopy.showing(fingerprint: ""),
                     SafetyCodeCopy.showing(fingerprint: "GZ7ZQ-85D9E")] {
            XCTAssertFalse(copy.title.isEmpty)
            XCTAssertFalse(copy.body.isEmpty)
        }
        let checking = SafetyCodeCopy.checking()
        XCTAssertFalse(checking.title.isEmpty)
        XCTAssertFalse(checking.instruction.isEmpty)
        XCTAssertFalse(checking.ifNothingToCompare.isEmpty)
    }
}
