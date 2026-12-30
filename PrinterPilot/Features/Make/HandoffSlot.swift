import Foundation

/// A value left by one screen for another, which may take it ONLY once the screen that left it has actually gone.
///
/// Settings is a sheet. Opening Make's adapt flow while it is still closing silently fails (two sheets cannot be up at
/// once), and a fixed delay is a guess that fails on a slow phone. So the order is observed, not timed:
/// `leave` (Settings hands it over) -> `sheetGone` (the presenter's `onDismiss`, which UIKit calls AFTER the dismissal
/// finishes) -> `take`. `take` before `sheetGone` returns nothing, which is the whole point. Pure, so it is run in tests.
struct HandoffSlot<Value: Equatable>: Equatable {
    private(set) var waiting: Value?
    private(set) var ready: Value?

    var isReady: Bool { ready != nil }

    mutating func leave(_ v: Value) { waiting = v; ready = nil }

    /// The sheet that held the sender has finished closing. A no-op when nothing was left.
    mutating func sheetGone() { if let w = waiting { ready = w; waiting = nil } }

    mutating func take() -> Value? { defer { ready = nil }; return ready }
}
