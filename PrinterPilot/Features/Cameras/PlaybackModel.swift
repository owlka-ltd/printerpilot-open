import Foundation

/// The maths behind the Playback scrubber, kept free of UI so it can be tested.
/// A recording is an ordered list of index entries (one per stored frame). The scrubber maps
/// a horizontal fraction 0...1 to an entry; flags become red ticks at their time position.
///
/// EVERYTHING THE SCREEN DRAWS FROM IS WORKED OUT ONCE, HERE, AND NEVER IN A VIEW'S BODY (build 41: the camera's X "does nothing
/// for 8-10 s"). The ticks, the layer axis and the layer range used to be computed properties, so every redraw of the camera screen
/// (a printer status update, a live picture, a step) recomputed them on the main thread. The ticks were the worst: each flag
/// scanned every frame for its nearest one, so a 60,000-frame recording with 60 flags cost 471 ms per redraw. Now the ticks use a
/// binary search and are stored, and `make` builds the whole model off the main thread, so a long recording costs the main thread
/// nothing but the assignment.
struct PlaybackModel: Equatable, Sendable {
    let entries: [IndexEntry]
    let flags: [Recording.Flag]
    /// Timeline positions of the flag ticks, one per flag, in flag order.
    let flagTicks: [(fraction: Double, flag: Recording.Flag)]
    let layerRange: ClosedRange<Int>?
    /// The five-tick layer axis the scrubber draws (`layerAxis(count: 5)`), stored.
    private let axis5: [(layer: Int, fraction: Double)]
    private let firstProblemIndex: Int?

    init(entries: [IndexEntry], flags: [Recording.Flag]) {
        let sortedEntries = Self.isSorted(entries) ? entries : entries.sorted { $0.at < $1.at }
        let sortedFlags = flags.sorted { $0.at < $1.at }
        self.entries = sortedEntries
        self.flags = sortedFlags
        var lo: Int?, hi: Int?
        for e in sortedEntries { if let l = e.layer { lo = min(lo ?? l, l); hi = max(hi ?? l, l) } }
        let range: ClosedRange<Int>? = (lo != nil && hi != nil) ? lo!...hi! : nil
        self.layerRange = range
        self.flagTicks = sortedFlags.map { (Self.fraction(ofIndex: Self.nearestIndex(in: sortedEntries, to: $0.at), count: sortedEntries.count), $0) }
        self.axis5 = Self.layerAxis(entries: sortedEntries, range: range, count: 5)
        self.firstProblemIndex = sortedFlags.first { $0.kind != .state }.map { Self.nearestIndex(in: sortedEntries, to: $0.at) }
    }

    /// Builds the model OFF the main thread: sorting, the layer range, the ticks. What a screen calls with a fetched index.
    static func make(entries: [IndexEntry], flags: [Recording.Flag]) async -> PlaybackModel {
        await Task.detached(priority: .userInitiated) { PlaybackModel(entries: entries, flags: flags) }.value
    }

    static func == (a: PlaybackModel, b: PlaybackModel) -> Bool { a.entries == b.entries && a.flags == b.flags }

    var isEmpty: Bool { entries.isEmpty }
    var start: Date? { entries.first?.at }
    var end: Date? { entries.last?.at }
    var duration: TimeInterval { (end ?? .distantPast).timeIntervalSince(start ?? .distantPast) }

    /// Entry nearest a horizontal fraction of the timeline.
    func index(atFraction f: Double) -> Int {
        guard entries.count > 1 else { return 0 }
        let clamped = min(max(f, 0), 1)
        return Int((clamped * Double(entries.count - 1)).rounded())
    }

    /// Where an entry sits on the timeline, 0...1 (by entry count, so a burst of
    /// 1 fps frames around a pause stays scrubbable rather than collapsing to a hair).
    func fraction(ofIndex i: Int) -> Double { Self.fraction(ofIndex: i, count: entries.count) }

    private static func fraction(ofIndex i: Int, count: Int) -> Double {
        guard count > 1 else { return 0 }
        return Double(min(max(i, 0), count - 1)) / Double(count - 1)
    }

    /// Index of the entry closest in time to `date` (the earlier one on a tie).
    func nearestIndex(to date: Date) -> Int { Self.nearestIndex(in: entries, to: date) }

    /// Binary search over entries already in time order: O(log n), where a scan of a long recording was O(n).
    static func nearestIndex(in entries: [IndexEntry], to date: Date) -> Int {
        guard !entries.isEmpty else { return 0 }
        var lo = 0, hi = entries.count                     // first index whose time is >= date
        while lo < hi {
            let mid = (lo + hi) / 2
            if entries[mid].at < date { lo = mid + 1 } else { hi = mid }
        }
        if lo == entries.count { return firstOfRun(entries, entries.count - 1) }
        if lo == 0 { return 0 }
        let before = abs(entries[lo - 1].at.timeIntervalSince(date)), after = abs(entries[lo].at.timeIntervalSince(date))
        return before <= after ? firstOfRun(entries, lo - 1) : lo
    }

    /// Frames stamped with the same second: the first of them, as a front-to-back scan would have found.
    private static func firstOfRun(_ entries: [IndexEntry], _ i: Int) -> Int {
        var j = i
        while j > 0 && entries[j - 1].at == entries[i].at { j -= 1 }
        return j
    }

    /// "Jump to first problem": the earliest flag that is not just an informational state change.
    var firstProblem: Recording.Flag? {
        flags.first { $0.kind != .state }
    }

    func indexOfFirstProblem() -> Int? { firstProblemIndex }

    /// "Jump to layer N": the first entry at or after that layer; the last entry if N is beyond the end.
    func index(forLayer layer: Int) -> Int? { Self.index(in: entries, forLayer: layer) }

    private static func index(in entries: [IndexEntry], forLayer layer: Int) -> Int? {
        guard !entries.isEmpty else { return nil }
        if let i = entries.firstIndex(where: { ($0.layer ?? 0) >= layer }) { return i }
        return entries.count - 1
    }

    /// Ticks for the layer axis: roughly `count` evenly spaced layer numbers with their timeline position.
    func layerAxis(count: Int = 5) -> [(layer: Int, fraction: Double)] {
        count == 5 ? axis5 : Self.layerAxis(entries: entries, range: layerRange, count: count)
    }

    private static func layerAxis(entries: [IndexEntry], range: ClosedRange<Int>?, count: Int) -> [(layer: Int, fraction: Double)] {
        guard let range, range.upperBound > range.lowerBound, count > 1 else { return [] }
        return (0..<count).compactMap { k in
            let layer = range.lowerBound + (range.upperBound - range.lowerBound) * k / (count - 1)
            guard let i = index(in: entries, forLayer: layer) else { return nil }
            return (layer, fraction(ofIndex: i, count: entries.count))
        }
    }

    private static func isSorted(_ e: [IndexEntry]) -> Bool {
        zip(e, e.dropFirst()).allSatisfy { $0.at <= $1.at }
    }
}
