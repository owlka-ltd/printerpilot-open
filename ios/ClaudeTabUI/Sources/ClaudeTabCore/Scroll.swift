import Foundation

/// WHEN THE CONVERSATION MAY MOVE ITSELF.
///
/// THE CAUSE (measured in `TranscriptScrollHostedTests`, the real view hosted on a simulator). The transcript scrolled
/// itself on WHAT CHANGED, never on WHERE THE READER WAS: an animated `scrollTo(bottom)` on every `turns.count` change (and
/// a poll during a reply brings tool steps, which are not even drawn, so that was most polls), three more at 150 / 600 /
/// 1500 ms after each, and one per streamed poll. None of the first four asked whether he had scrolled away, and the last
/// asked the skip-to-bottom button's question (96 pt up), so a reader 60 pt up was pulled back down every 1.5 s. Measured:
/// a reader 400 pt up was dragged to the bottom on every poll; one at the bottom ended 100 to 180 pt short of it after a
/// poll, far enough to flash the skip-to-bottom button (a false "scrolled up") and stop the follow until the next yank.
///
/// THE RULE, as the reference app keeps it (`PaneScrollMath.atBottomTolerance` + `SummaryStreamingFollow`): the
/// conversation follows new content ONLY for a reader who was at the newest line (within 24 pt) the moment before it grew,
/// and never while his finger is on it. A reader anywhere higher stays exactly where he is. Otherwise it moves itself only
/// for his own acts (opening a tab, sending, the skip-to-bottom button) and to settle a tab that has just opened, and that
/// settle stops for good the moment he touches the conversation.
public enum TranscriptScroll {
    /// The reference app's skip-to-bottom thresholds (`PaneScrollMath.scrolledUpShowsAbove` /
    /// `scrolledUpHidesBelow`): the button shows above 96 pt from the bottom and hides again within 24 pt, the gap
    /// stops it flickering.
    public static let showsAbove: Double = 96
    public static let hidesBelow: Double = 24
    /// The reference app's `PaneScrollMath.atBottomTolerance`: this close to the end counts as reading the
    /// newest line.
    public static let atBottomTolerance: Double = 24

    /// How far the end of the conversation is below the bottom of the pane (0 at the newest line).
    ///
    /// THE TOP INSET COUNTS. SwiftUI's `ScrollGeometry.containerSize` is the pane LESS its insets, while `contentOffset` is
    /// the scroll view's own offset, which already runs from `-top`. The old sum (`content + bottom - (offset + container)`)
    /// left the top inset in, so a reader exactly at the newest line read as `top` points up (62 pt under a status bar,
    /// measured in `TranscriptScrollHostedTests`), and one paragraph of a reply took that over the 96 pt "scrolled up" line:
    /// the skip-to-bottom button flashed and the streaming follow switched itself off at the bottom. The reference app's
    /// `PaneScrollMath.distanceFromBottom` is the same sum with the inset where it belongs.
    public static func distanceFromBottom(contentHeight: Double, offsetY: Double, containerHeight: Double,
                                          topInset: Double, bottomInset: Double) -> Double {
        contentHeight + bottomInset - (offsetY + containerHeight + topInset)
    }

    /// Whether the skip-to-bottom button shows. ONLY the button: it never decides following, so a reader 60 pt up (no
    /// button yet) is still never pulled back down.
    public static func scrolledUp(distance: Double, wasScrolledUp: Bool) -> Bool {
        wasScrolledUp ? distance > hidesBelow : distance > showsAbove
    }

    public enum Event: Sendable, Equatable {
        /// A different tab opened.
        case opened
        /// The open tab's turns arrived for the first time (it was empty a moment ago).
        case landed
        /// A settle pass after `landed`: pictures and lazily built rows arrive late and push the end down.
        case settle
        /// The customer sent a message (the unsent list grew).
        case sent
        /// The skip-to-bottom button.
        case skipToBottom
        /// The content or the pane changed height (the live partial grew, tool steps landed, the reply finished, a picture
        /// or a card arrived, the keyboard moved). `distanceBefore`: how far from the end he was the moment before;
        /// `distanceNow`: how far it is after the change (0 when `.defaultScrollAnchor(.bottom, for: .sizeChanges)` already
        /// kept him at the end).
        case resized(distanceBefore: Double, distanceNow: Double)
    }

    public enum Move: Sendable, Equatable {
        /// Leave the scroll position alone.
        case stay
        /// Straight to the end of the content, no animation. NOT animated even for his own acts: an animated scroll in a
        /// `LazyVStack` aims at an end computed from estimated rows and stopped 100 to 650 pt short of it (measured), the
        /// very miss the old triple re-scroll was papering over. The reference app's skip-to-bottom returns at once too.
        case jump
    }

    /// `readerHasScrolled`: he has dragged the conversation since this tab opened. `userScrolling`: his finger is on it, or
    /// it is still coasting from his flick, right now.
    public static func move(_ event: Event, readerHasScrolled: Bool, userScrolling: Bool) -> Move {
        switch event {
        case .opened: return .jump
        case .landed, .settle: return readerHasScrolled || userScrolling ? .stay : .jump
        case .sent, .skipToBottom: return .jump
        case .resized(let before, let now):
            // ALREADY AT THE END: STAY (UX sweep). Opening a settled Owlka hand-over card in the chat froze the app for
            // good: no query answered for 110 s and the stall log never closed the stall, so the main thread never got back
            // to its run loop. The jump is a write to the scroll position from inside `onScrollGeometryChange`, i.e. during
            // layout; each write re-renders the transcript and re-measures its lazy rows, the content height moves by a
            // fraction, which is another resize while "at the bottom", which is another jump, all in one pass. A jump to
            // where he already is moves nothing, so it is never made, and the chain has nothing to feed on. Not the whole
            // cure: opening a card NEAR the end still froze it until the open stopped being animated
            // (`OwlkaJobCard.collapsed`).
            if now <= atEndSlack { return .stay }
            return before <= atBottomTolerance && !userScrolling ? .jump : .stay
        }
    }

    /// Within this of the end after a resize, he is already there: no jump. Sub-point, so a real one-line growth still follows.
    public static let atEndSlack: Double = 1

    /// When the settle passes after `landed` run, in milliseconds from it.
    public static let settleAfterMs: [Int] = [150, 600, 1500]
}
