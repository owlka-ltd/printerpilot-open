import Foundation

// SIZE VS HOW MANY FIT: the decisions that need no screen.
//
// The hub does the counting (`/v1/adapt/size-table`) and the slicing estimate (`/v1/adapt/size-estimate`). This file only joins the
// two into rows, finds the sizes where the count jumps, and says every figure in the words the screen shows. Every time and weight
// is "about": it is an estimate, and the sheet says how far off the estimates have been.

enum SizeTableLogic {
    /// 50% to 130% in 5% steps, plus the current size when it is not on the grid. The hub uses the same list when none is sent.
    static func steps(current: Double) -> [Double] {
        var out = (0...16).map { ((0.5 + 0.05 * Double($0)) * 10000).rounded() / 10000 }
        let c = (current * 10000).rounded() / 10000
        if !out.contains(where: { abs($0 - c) < 1e-6 }) { out.append(c) }
        return out.sorted()
    }

    /// The order the sizes are asked in so the table fills from the middle out: the current size first (it is the row he is looking
    /// for), then its neighbours, a few at a time.
    static func askOrder(_ scales: [Double], current: Double, chunk: Int = 3) -> [[Double]] {
        let byDistance = scales.sorted { abs($0 - current) < abs($1 - current) }
        return stride(from: 0, to: byDistance.count, by: chunk).map { Array(byDistance[$0..<min($0 + chunk, byDistance.count)]) }
    }

    // MARK: rows

    struct Row: Equatable, Identifiable {
        var scale: Double
        var fits: Int
        var largestMm: Double?
        var isCurrent: Bool
        /// The count against the count at the current size ("+4"), nil for the current row itself.
        var delta: Int?
        /// The BIGGEST size that fits this many, and more than now: shrinking to here is the cheapest way to get the extra.
        var isSweetSpot: Bool
        var perPieceSeconds: Double?
        var perPieceGrams: Double?
        var plateSeconds: Double?
        var plateGrams: Double?
        var basis: String?
        var calibrated: Bool
        var id: Double { scale }
    }

    /// Joins the counts with the estimate (either may be partial: rows appear as soon as their count is known).
    static func rows(counts: [SizeTableRow], estimate: [SizeEstimateRow], current: Double) -> [Row] {
        let sorted = counts.sorted { $0.scale < $1.scale }
        let est = Dictionary(estimate.map { (key($0.scale), $0) }, uniquingKeysWith: { a, _ in a })
        let now = sorted.first { abs($0.scale - current) < 1e-6 }?.fits
        return sorted.enumerated().map { i, r in
            let next = i + 1 < sorted.count ? sorted[i + 1].fits : nil
            let e = est[key(r.scale)]
            let jump = now.map { r.fits > $0 && r.scale < current + 1e-6 } ?? false
            // Sweet spot: more than now, and the next size up fits FEWER (so this is the largest size that still gets this many).
            let sweet = jump && (next.map { r.fits > $0 } ?? true)
            return Row(scale: r.scale, fits: r.fits, largestMm: r.largestMm, isCurrent: abs(r.scale - current) < 1e-6,
                       delta: (now != nil && abs(r.scale - current) >= 1e-6) ? r.fits - now! : nil, isSweetSpot: sweet,
                       perPieceSeconds: e?.seconds, perPieceGrams: e?.grams,
                       plateSeconds: (e?.seconds).map { $0 * Double(r.fits) }, plateGrams: (e?.grams).map { $0 * Double(r.fits) },
                       basis: e?.basis, calibrated: e?.calibrated ?? false)
        }
    }

    private static func key(_ s: Double) -> Int { Int((s * 10000).rounded()) }

    // MARK: words

    static func percent(_ scale: Double) -> String { "\(Int((scale * 100).rounded()))%" }

    static func mm(_ v: Double?) -> String { v.map { "\(Int($0.rounded())) mm" } ?? "\u{2013}" }

    /// "5 h", "1 d 4 h", "42 min". Rounded: an estimate does not need the minutes of a day-long print.
    static func duration(_ seconds: Double?) -> String {
        guard let s = seconds, s > 0 else { return "\u{2013}" }
        let h = s / 3600
        if h < 1 { return "\(max(1, Int((s / 60).rounded()))) min" }
        if h < 10 { let t = (h * 2).rounded() / 2; return t == t.rounded() ? "\(Int(t)) h" : String(format: "%.1f h", t) }
        if h < 48 { return "\(Int(h.rounded())) h" }
        let d = Int(h) / 24, rem = Int(h.rounded()) - d * 24
        return rem == 0 ? "\(d) d" : "\(d) d \(rem) h"
    }

    static func grams(_ g: Double?) -> String {
        guard let g, g > 0 else { return "\u{2013}" }
        if g >= 1000 { return String(format: "%.1f kg", g / 1000) }
        return "\(Int(g.rounded())) g"
    }

    /// "+4", "\u{2212}2" (a real minus sign), "" for the current row.
    static func deltaLabel(_ d: Int?) -> String {
        guard let d, d != 0 else { return "" }
        return d > 0 ? "+\(d)" : "\u{2212}\(-d)"
    }

    /// "90%: 9 fit (+4)" for a sweet-spot row, as the headline chip says it.
    static func sweetSpotLabel(_ r: Row) -> String {
        "\(percent(r.scale)): \(r.fits) fit" + (r.delta.map { $0 != 0 ? " (\(deltaLabel($0)))" : "" } ?? "")
    }

    /// Where a row's figure comes from, for the footnote under the table. nil when the table has no estimate at all yet.
    static func basisNote(_ rows: [Row]) -> String? {
        let withNumbers = rows.filter { $0.perPieceSeconds != nil || $0.perPieceGrams != nil }
        guard !withNumbers.isEmpty else { return nil }
        let calibrated = withNumbers.filter(\.calibrated).map { percent($0.scale) }
        var parts = ["Times and weights are about: the slicer's own estimate for one piece, times the number on the plate."]
        if withNumbers.contains(where: { $0.basis == "rough" }) {
            parts.append("The slicer was not available, so these are scaled from one of your past prints and could be well out.")
        }
        if !calibrated.isEmpty { parts.append("Matched to your past prints: " + calibrated.joined(separator: ", ") + ".") }
        return parts.joined(separator: " ")
    }

    /// The one-line headline, same words as the hub's (`sizes.insight`). Used for the demo hub and when the hub sent none.
    static func insight(rows: [SizeTableRow], current: Double) -> String {
        let ordered = rows.sorted { $0.scale < $1.scale }
        guard let here = ordered.first(where: { abs($0.scale - current) < 1e-6 }) else { return "" }
        let cur = here.fits
        if cur == 0 {
            if let top = ordered.last(where: { $0.fits >= 1 && $0.scale < current }) {
                return "Too big at \(percent(current)): \(percent(top.scale)) is the largest size here that fits (\(top.fits))."
            }
            return "It does not fit at any size in this table."
        }
        var parts: [String] = []
        if let jump = ordered.last(where: { $0.scale < current && $0.fits > cur }) {
            parts.append("Shrinking to \(percent(jump.scale)) fits \(jump.fits) instead of \(cur).")
        }
        var top: SizeTableRow?
        for r in ordered where r.scale > current { if r.fits != cur { break }; top = r }
        if let top { parts.append("Growing to \(percent(top.scale)) still fits \(cur).") }
        if parts.isEmpty { parts.append("\(cur) fit at \(percent(current)); no smaller size in this table fits more.") }
        return parts.joined(separator: " ")
    }

    // MARK: what can be asked

    /// Only a model file the hub holds, by path: the hub counts from the file and writes nothing.
    static func supports(_ source: ModelSource) -> Bool {
        if case .hubPath(let p, _) = source { return CopiesLogic.isModel(p) }
        return false
    }
}
