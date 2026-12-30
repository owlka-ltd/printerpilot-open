import Foundation

/// The words on both halves of the safety-code check, as DATA rather than as text buried in a
/// SwiftUI `body`.
///
/// WHY THIS TYPE EXISTS. The check only works if the customer understands what they are comparing,
/// so the wording is the feature, not decoration around it. But wording inside a `View` body cannot
/// be asserted on without a UI test, and the branch that most needed pinning is the quietest one:
/// the phone SHOWING a code whose Mac is too old to supply a fingerprint. Nothing covered it, the
/// independent reviewer believed it was still unfixed after it had been fixed, and that confusion is
/// itself the evidence that an untested string is a string that will drift.
///
/// AND IT IS NOT AN EDGE CASE. The hub runs the code installed on the user's Mac, not the code in this repo,
/// so on the day build 13 reaches his phone his hub IS the too-old case. The absent branch is what he meets
/// first, not a rare fallback.
///
/// Pure, no SwiftUI, no `AppModel`: `SafetyCodeCopyTests` drives it directly.
enum SafetyCodeCopy {

    // MARK: The phone SHOWING a code

    /// What goes under the 12-character code on the phone that minted it.
    struct Showing: Equatable {
        var title: String
        var fingerprint: String?
        var body: String
        /// True when the customer needs to DO something (their Mac cannot supply a code). Drives the
        /// warning colour, so "there is no safety code" never renders as calm supporting text.
        var needsAction: Bool
    }

    static func showing(fingerprint: String?) -> Showing {
        guard let fingerprint, !fingerprint.isEmpty else {
            // Names the cause and the one action that fixes it. Never blank: the OTHER phone is
            // meanwhile asking the customer to compare ten characters, and empty space next to a
            // confident instruction is exactly how someone learns to tap past a safety check.
            return Showing(
                title: "No safety code",
                fingerprint: nil,
                body: "This Mac's PrinterPilot is too old to show one, so the other phone can't check "
                    + "that this connection is private. Update PrinterPilot on your Mac to get it.",
                needsAction: true)
        }
        return Showing(
            title: "Safety code",
            fingerprint: fingerprint,
            body: "The other phone will ask you to check these ten characters match.",
            needsAction: false)
    }

    // MARK: The phone TYPING a code

    struct Checking: Equatable {
        var title: String
        var instruction: String
        /// What to do if the other phone has nothing to compare. Always present, because this phone
        /// cannot know whether the other one has a code.
        var ifNothingToCompare: String
    }

    /// Deliberately takes no argument. This phone ALWAYS has a fingerprint — it derives one from the
    /// keys it was handed, and `AppModel.lookUpPairCode` refuses the payload outright if they will
    /// not parse — so there is no absent case here to branch on. What it cannot know is whether the
    /// OTHER phone has one, which is why `instruction` must not assert that it does.
    static func checking() -> Checking {
        Checking(
            title: "Check this matches",
            instruction: "Look under the code on the other phone. If it shows the same ten characters, "
                + "your Macs are talking to each other and nobody else. If they are different, stop "
                + "and ask for a new code.",
            ifNothingToCompare: "If the other phone shows no code to compare, update PrinterPilot on "
                + "your Mac first. Until then this connection can't be checked.")
    }
}
