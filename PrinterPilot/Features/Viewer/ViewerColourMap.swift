import Foundation

// BAMBU HANDY'S "CUSTOMIZE COLORS", for the 3D viewer.
//
// Each colour of the file is drawn as "file colour -> chosen colour". This file is the chosen colour's default and the memory
// of what the customer changed it to. It is pure logic (no views), so it is tested.
//
// THE DEFAULT NEVER GUESSES. A file is drawn in its OWN colours unless there is a real answer for what it will print in: the one
// Prepare gave (`slot_remaps`), which the customer saw and accepted there. A
// nearest-colour guess ignores material, and is wrong whenever the wanted reel is not reported or is another material (it can
// land on a reel the print only uses for supports), so the picture would disagree with the file. Only a part with NO colour of
// its own is drawn in the reel of a printer that reports exactly one. That never paints over a colour the file has, because one
// reported reel does not mean a one-head printer: the hub leaves empty slots out of `materials`.
//
// THREAT MODEL: forgetting and mis-matching. This only changes what is DRAWN; the file and the print are never touched.

/// CIEDE2000 between two "#RRGGBB" colours: a port of `hub/printerpilot_hub/colour_match.py` `delta_e`, so the phone and
/// the hub rank the same filament nearest. nil when either colour cannot be read, which means "cannot say", never 0.
enum ColourDistance {
    static func deltaE(_ a: String?, _ b: String?) -> Double? {
        guard let la = lab(a), let lb = lab(b) else { return nil }
        let (l1, a1, b1) = la, (l2, a2, b2) = lb
        let c1 = hypot(a1, b1), c2 = hypot(a2, b2)
        let cbar = (c1 + c2) / 2, cbar7 = pow(cbar, 7)
        let g = cbar > 0 ? 0.5 * (1 - (cbar7 / (cbar7 + pow(25, 7))).squareRoot()) : 0.5
        let a1p = (1 + g) * a1, a2p = (1 + g) * a2
        let c1p = hypot(a1p, b1), c2p = hypot(a2p, b2)
        func hue(_ b: Double, _ ap: Double) -> Double {
            guard ap != 0 || b != 0 else { return 0 }
            let d = atan2(b, ap) * 180 / .pi
            return d < 0 ? d + 360 : d
        }
        let h1p = hue(b1, a1p), h2p = hue(b2, a2p)
        let dlp = l2 - l1, dcp = c2p - c1p
        var dhp = 0.0
        if c1p * c2p != 0 {
            if abs(h2p - h1p) <= 180 { dhp = h2p - h1p }
            else if h2p - h1p > 180 { dhp = h2p - h1p - 360 }
            else { dhp = h2p - h1p + 360 }
        }
        let dhhp = 2 * (c1p * c2p).squareRoot() * sin(dhp * .pi / 180 / 2)
        let lbar = (l1 + l2) / 2, cbarp = (c1p + c2p) / 2
        var hbar: Double
        if c1p * c2p == 0 { hbar = h1p + h2p }
        else if abs(h1p - h2p) <= 180 { hbar = (h1p + h2p) / 2 }
        else if h1p + h2p < 360 { hbar = (h1p + h2p + 360) / 2 }
        else { hbar = (h1p + h2p - 360) / 2 }
        func rad(_ d: Double) -> Double { d * .pi / 180 }
        let t = 1 - 0.17 * cos(rad(hbar - 30)) + 0.24 * cos(rad(2 * hbar))
            + 0.32 * cos(rad(3 * hbar + 6)) - 0.20 * cos(rad(4 * hbar - 63))
        let sl = 1 + (0.015 * pow(lbar - 50, 2)) / (20 + pow(lbar - 50, 2)).squareRoot()
        let sc = 1 + 0.045 * cbarp, sh = 1 + 0.015 * cbarp * t
        let cbarp7 = pow(cbarp, 7)
        let rt = cbarp > 0
            ? -2 * (cbarp7 / (cbarp7 + pow(25, 7))).squareRoot() * sin(rad(60 * exp(-pow((hbar - 275) / 25, 2))))
            : 0
        let v = pow(dlp / sl, 2) + pow(dcp / sc, 2) + pow(dhhp / sh, 2) + rt * (dcp / sc) * (dhhp / sh)
        return max(v, 0).squareRoot()
    }

    private static func lab(_ hex: String?) -> (Double, Double, Double)? {
        guard let h = ColourChoices.normalise(hex), let v = UInt32(h.dropFirst(), radix: 16) else { return nil }
        func lin(_ c: Double) -> Double { c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4) }
        let r = lin(Double((v >> 16) & 0xFF) / 255), g = lin(Double((v >> 8) & 0xFF) / 255), b = lin(Double(v & 0xFF) / 255)
        let x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
        let y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.0
        let z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883
        func f(_ t: Double) -> Double { t > 0.008856 ? pow(t, 1.0 / 3.0) : 7.787 * t + 16.0 / 116.0 }
        return (116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z)))
    }
}

/// What the viewer draws before the customer changes anything.
struct ViewerColourDefault: Equatable {
    /// One per part, in part order. nil = draw the plain material (the part has no colour of its own).
    var colours: [String?]

    /// `known` is the file's own answer from Prepare: `file colour -> loaded colour`, both "#RRGGBB" (the caller passes it only
    /// for the printer it was made for). `slots` is how many filament slots the printer REPORTS, with or without a usable
    /// colour; `loaded` is the usable colours among them.
    static func make(fileColours: [String?], loaded: [Swatch], slots: Int, known: [String: String] = [:]) -> ViewerColourDefault {
        let told = Dictionary(known.compactMap { k, v -> (String, String)? in
            guard let a = ColourChoices.normalise(k), let b = ColourChoices.normalise(v) else { return nil }
            return (a, b)
        }, uniquingKeysWith: { first, _ in first })
        // The one reported reel is for parts with no colour of their own, never over a colour the file has.
        let only = slots == 1 ? loaded.first?.hex : nil
        return ViewerColourDefault(colours: fileColours.map { raw in
            let own = ColourChoices.normalise(raw)
            return own.flatMap { told[$0] ?? $0 } ?? only
        })
    }

    // MARK: nearest-filament pairing (the model page's proposed match; the viewer's default does not use it)

    private static let unknownCost = 100.0
    private static let exactBudget = 40_320

    private static func cost(_ w: String?, _ h: String) -> Double { ColourDistance.deltaE(w, h) ?? unknownCost }

    /// The hub's rule (`colour_match.propose`): no more colours than filaments -> the one-to-one pairing with the least
    /// total distance, so two colours never print from one reel; otherwise each colour takes its nearest filament.
    /// Returns, for each wanted colour, the INDEX into `heads`.
    static func assign(wanted: [String?], heads: [String]) -> [Int] {
        let n = wanted.count, m = heads.count
        guard n > 0, m > 0 else { return [] }
        let costs = wanted.map { w in heads.map { cost(w, $0) } }
        func nearest(_ t: Int) -> Int { costs[t].indices.min { costs[t][$0] < costs[t][$1] }! }
        guard n <= m, permutations(m, n) <= exactBudget else { return (0..<n).map(nearest) }
        var best: (Double, [Int])?
        var pick = [Int](), used = [Bool](repeating: false, count: m)
        func walk(_ t: Int, _ sum: Double) {
            if let b = best, sum >= b.0 { return }
            if t == n { best = (sum, pick); return }
            for h in 0..<m where !used[h] {
                used[h] = true; pick.append(h)
                walk(t + 1, sum + costs[t][h])
                pick.removeLast(); used[h] = false
            }
        }
        walk(0, 0)
        return best?.1 ?? (0..<n).map(nearest)
    }

    private static func permutations(_ m: Int, _ n: Int) -> Int {
        var p = 1
        for i in 0..<n { p *= (m - i); if p > exactBudget { return p } }
        return p
    }
}

/// What the customer chose, remembered per FILE and PRINTER, keyed by the file's own colour (not the part's position) so a
/// model that is re-read with its parts in another order keeps its choices.
struct ViewerColourMemory {
    static let storeKey = "pp.viewerColours.v1"
    static let keep = 200
    let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) { self.defaults = defaults }

    private struct Entry: Codable { var chosen: [String: String]; var at: Date }

    private func all() -> [String: Entry] {
        guard let d = defaults.data(forKey: Self.storeKey), let e = try? JSONDecoder().decode([String: Entry].self, from: d) else { return [:] }
        return e
    }

    private static func key(file: String, printer: String) -> String { "\(printer)|\(file)" }

    /// The remembered choice for this file on this printer, as per-part overrides. Empty when nothing was chosen.
    func load(file: String, printer: String, fileColours: [String?]) -> ColourEdit {
        guard let e = all()[Self.key(file: file, printer: printer)] else { return ColourEdit() }
        var edit = ColourEdit()
        for (i, c) in fileColours.enumerated() {
            let k = ColourChoices.normalise(c) ?? Self.plainKey
            if let hex = e.chosen[k] { edit.set(part: i, hex: hex) }
        }
        return edit
    }

    /// Remembers `edit`; an unchanged edit (Reset, then Confirm) FORGETS, so Reset really goes back to the default.
    func save(_ edit: ColourEdit, file: String, printer: String, fileColours: [String?]) {
        var store = all()
        let k = Self.key(file: file, printer: printer)
        var chosen: [String: String] = [:]
        for (i, hex) in edit.overrides where i < fileColours.count { chosen[ColourChoices.normalise(fileColours[i]) ?? Self.plainKey] = hex }
        if chosen.isEmpty { store[k] = nil } else { store[k] = Entry(chosen: chosen, at: Date()) }
        if store.count > Self.keep {
            for old in store.sorted(by: { $0.value.at < $1.value.at }).prefix(store.count - Self.keep) { store[old.key] = nil }
        }
        if let d = try? JSONEncoder().encode(store) { defaults.set(d, forKey: Self.storeKey) }
    }

    /// A part with no colour of its own has no colour to key on.
    static let plainKey = "plain"
}
