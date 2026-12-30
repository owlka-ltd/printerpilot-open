import SwiftUI

/// A line of text that scrolls sideways when it is too long to fit, and sits still when it fits.
///
/// The truncation is the actual problem, not the width: these names are generated and the part that
/// identifies them is often at the END -- `65x_Owl_Nightlight_adaptive_SV08Max` versus
/// `75x_Owl_Nightlight_fast_SV08Max` differ in the middle and the end, and an ellipsis hides exactly
/// that. Two different plates were reading as the same job.
///
/// IT SITS STILL WHEN IT FITS. Movement that is not telling you anything is noise, and a card with
/// three static names and one jittering one is worse than four truncated ones.
///
/// IT ALSO SITS STILL IF THE CUSTOMER HAS ASKED FOR THAT, through Reduce Motion, and then it truncates
/// with an ellipsis. A review caught that the first cut did NOT truncate on that path: the measuring
/// `Text` carried `.fixedSize()`, and adding `.lineLimit(1)` outside it does nothing, so the full name
/// was laid out at its ideal width and ran straight off the edge of the card. No hidden copy at the name's natural width
/// is measured any more: whether it fits is asked of `ViewThatFits`, and the moving name is drawn on a `Canvas`. (The
/// scroller keeps one invisible one-line `Text`, only as wide as it is offered, to give the canvas its height.)
struct MarqueeText: View {
    let text: String
    var font: Font = .ppCaption
    var colour: Color = Theme.muted
    /// Points per second. See `MarqueeRule.defaultSpeed` for how this number was chosen.
    var speed: Double = MarqueeRule.defaultSpeed
    /// How long it waits before setting off, so the beginning is readable rather than already moving.
    var startDelay: Double = 1.6
    /// The clear space between the end of one pass and the start of the next.
    var gap: CGFloat = 36
    /// `nil` means "wrap instead": the caller has decided there is room for more than one line, which
    /// is what the printer card does at large text sizes. A ticker is for a line that must stay one
    /// line, so with no limit this is a plain wrapping `Text` and nothing moves.
    var lineLimit: Int? = 1
    /// Where the text sits when it FITS (a scrolling line always starts at the leading edge). The top
    /// bar centres its title and subtitle, so it needs this; everything else keeps the default.
    var alignment: Alignment = .leading
    /// Take only as much width as the text needs, up to what is offered. Without it the ticker fills
    /// the row, which is right for a name with a gap after it and wrong inside a capsule that used to
    /// hug its label.
    var hugs: Bool = false

    @Environment(\.accessibilityReduceMotion) private var systemReduceMotion
    /// The system setting, or `--reduce-motion` under `--uitesting`. A UI test cannot flip the real setting per launch,
    /// so Reduce Motion plus large text had never been drawn by the suite. SwiftUI's own value is read-only, so the
    /// one view that consults it takes the override here instead.
    private var reduceMotion: Bool { systemReduceMotion || MarqueeRule.forcedStillByTest }
    /// When this ticker started, so its position is a pure function of the clock. A row rebuilt by a status poll does
    /// not reset a `@State` that lives on the same view identity, and there is no animation to restart or stack.
    @State private var startedAt = Date()
    /// BATTERY: the ticker redrew every frame for as long as the view existed, even in the background. It now stops
    /// when the app is not active or the view has gone (`MarqueeRule.isPaused`). A view covered by a sheet fires neither, and the
    /// app has no "something is on top" signal to add, so that case still animates (SwiftUI does not draw it, but the timeline lives).
    @Environment(\.scenePhase) private var scenePhase
    @State private var appeared = false
    private var paused: Bool { MarqueeRule.isPaused(scenePhase: scenePhase, appeared: appeared, reduceMotion: reduceMotion) }

    var body: some View {
        if lineLimit == nil {
            // The caller wants it to wrap. No measuring, no animation, no fixed height.
            Text(text).font(font).foregroundStyle(colour)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            ticker
        }
    }

    /// WHETHER IT FITS IS ASKED OF THE LAYOUT, not measured by a hidden copy.
    ///
    /// This used to lay out a never-drawn copy of the text at its natural width inside a zero-width frame and read its
    /// size. That copy overhangs a zero-width frame on both sides, and the overhang is part of every enclosing view's
    /// accessibility frame: a long printer-file name made its whole CARD report a frame 20 pt past the right edge of
    /// the screen (and 5 pt past the left at the largest text size), with nothing visibly wrong. Measured by dumping
    /// the card's element tree; `.clipped()`, `.hidden()` and `.accessibilityHidden(true)` each failed to remove it,
    /// because the frame is taken from the view tree and not from what is drawn.
    ///
    /// `ViewThatFits` takes the first child whose natural width is within the offer, and asks without placing the
    /// others, so nothing overhangs. Reduce Motion takes a plain truncating `Text` and never builds the scroller.
    @ViewBuilder private var ticker: some View {
        Group {
            if !MarqueeRule.mayMove(reduceMotion: reduceMotion) {
                // A PLAIN Text with no `fixedSize`, so the ellipsis can actually happen. A first cut let the full name
                // lay out at its ideal width here and it ran straight off the edge of the card.
                Text(text).font(font).foregroundStyle(colour).lineLimit(1).truncationMode(.tail)
            } else {
                ViewThatFits(in: .horizontal) {
                    Text(text).font(font).foregroundStyle(colour).lineLimit(1).fixedSize(horizontal: true, vertical: false)
                    scroller
                }
            }
        }
        // Every caller that does not hug fills the row; the text sits where `alignment` puts it when it fits (a
        // scrolling line always starts at the leading edge, and it fills the row so that is where it is).
        //
        // THE IDEAL WIDTH IS SMALL ON PURPOSE, in both modes. A ticker can always scroll, so it must never be the
        // reason a parent `ViewThatFits` (the printer card's header) decides the row is too wide and rearranges
        // itself; and the answer must not depend on Reduce Motion, or the same card would lay out differently
        // depending on an accessibility setting. This is what the old `GeometryReader` did by accident.
        .frame(minWidth: 0, idealWidth: 10, maxWidth: hugs ? nil : .infinity, alignment: alignment)
        // READ WHOLE, never mid-scroll, and reported at the view's OWN frame: one plain Text, not the copies.
        .accessibilityRepresentation { Text(text) }
    }

    /// The name drawn twice, one gap apart, on a `Canvas` whose position is taken from the clock.
    ///
    /// A CANVAS, BECAUSE IT CANNOT OVERHANG. Moving real `Text` views with `.offset` inside a clip left their frames
    /// out in the open: the clip stops them being DRAWN but not being REPORTED, and every enclosing card then reported
    /// a frame hundreds of points off the screen (VoiceOver's focus box, and the UI tests, both saw it). A canvas draws
    /// inside its own bounds and has no children to report. As a side effect there is no `repeatForever` animation to
    /// restart, stack or skip: the position is `elapsed time`, so a rebuilt row simply carries on.
    private var scroller: some View {
        // The invisible Text gives the canvas its height and, being a plain one-line Text, is only as wide as it is
        // offered, so it cannot overhang either.
        Text(text).font(font).lineLimit(1).hidden()
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay {
                TimelineView(.animation(minimumInterval: nil, paused: paused)) { timeline in
                    Canvas { context, size in
                        let resolved = context.resolve(Text(text).font(font).foregroundStyle(colour))
                        let w = resolved.measure(in: CGSize(width: .greatestFiniteMagnitude, height: size.height)).width
                        guard w > 0 else { return }
                        let cycle = MarqueeRule.cycleSeconds(textWidth: w, gap: gap, speed: speed)
                        let elapsed = timeline.date.timeIntervalSince(startedAt) - startDelay
                        let x = elapsed > 0 ? -CGFloat(elapsed.truncatingRemainder(dividingBy: cycle) / cycle) * (w + gap) : 0
                        let y = size.height / 2
                        context.draw(resolved, at: CGPoint(x: x, y: y), anchor: .leading)
                        context.draw(resolved, at: CGPoint(x: x + w + gap, y: y), anchor: .leading)
                    }
                }
            }
            .clipped()
            .onChange(of: text) { _, _ in startedAt = Date() }
            .onAppear { appeared = true }
            .onDisappear { appeared = false }
            // Resuming restarts cleanly from the beginning (with its start delay) rather than jumping to wherever the clock got to.
            .onChange(of: paused) { _, nowPaused in if !nowPaused { startedAt = Date() } }
    }
}

/// Whether a name needs to move at all, as a plain function so the rule is tested without a view.
///
/// `MarqueeText` calls `mayMove` for the Reduce Motion half. The fits-or-not half is asked of the layout now (see
/// `MarqueeText.ticker`), so `shouldScroll` is the same rule over measured widths, kept and tested as the statement of it.
enum MarqueeRule {
    static let forcedStillByTest: Bool = {
        let a = ProcessInfo.processInfo.arguments
        return a.contains("--uitesting") && a.contains("--reduce-motion")
    }()

    /// Points per second. This is 14, which is 42% slower: a 30-character filename (about 210 pt at caption size)
    /// takes about 17 s per pass, and the eye can follow it at roughly two characters a second. It is a judgement,
    /// not a measurement, because the thing being judged is how it feels on his phone; it is ONE constant, so if
    /// it is still wrong the change is one number.
    static let defaultSpeed: Double = 14

    /// Seconds for one full pass: the text's own width plus the gap, at `speed` points per second.
    /// A non-positive speed is treated as the default rather than dividing by zero.
    static func cycleSeconds(textWidth: CGFloat, gap: CGFloat, speed: Double) -> Double {
        let s = speed > 0 ? speed : defaultSpeed
        return Double(max(textWidth, 0) + max(gap, 0)) / s
    }

    /// The half of the rule `MarqueeText` consults: whether a scroller may be built at all. Whether the text FITS is
    /// asked of the layout (`ViewThatFits`), so `shouldScroll` below is the same rule stated over measured widths.
    static func mayMove(reduceMotion: Bool) -> Bool { !reduceMotion }

    /// Whether the ticker's clock should stop: the app is not in the foreground, the view is not on screen, or Reduce Motion /
    /// the test override asks for stillness. Pure, so it is tested without a view.
    static func isPaused(scenePhase: ScenePhase, appeared: Bool, reduceMotion: Bool) -> Bool {
        scenePhase != .active || !appeared || !mayMove(reduceMotion: reduceMotion)
    }

    /// Movement only when the text genuinely does not fit AND the customer has not asked for less of it.
    ///
    /// Both halves matter. Animating something that fits is noise; animating when Reduce Motion is on
    /// is the one thing that setting exists to prevent, and a ticker is its textbook case.
    static func shouldScroll(textWidth: CGFloat, containerWidth: CGFloat, reduceMotion: Bool) -> Bool {
        guard mayMove(reduceMotion: reduceMotion) else { return false }
        guard containerWidth > 0, textWidth > 0 else { return false }
        return textWidth > containerWidth + 0.5
    }
}
