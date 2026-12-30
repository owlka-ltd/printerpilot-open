import SwiftUI

/// What the colour screen has chosen so far. Pure logic, so it is testable without a view.
@MainActor
final class ColourMapModel: ObservableObject {
    let tools: FileTools
    /// The colours to ask about, in THE ORDER THE HUB SENT THEM. That order is the contract: the i-th head in
    /// `mapping` is the head for `rows[i].tool`, and the hub rebuilds the same list to turn it back into tool
    /// numbers. Re-ordering or re-indexing this list would send every colour to a head nobody chose.
    let rows: [FileTools.Tool]
    /// Tool number -> chosen head. A tool with no entry has no head yet.
    @Published private(set) var choice: [Int: Int] = [:]
    /// TRAY MODE ONLY: the loaded trays from `GET /trays`, by slot, used for nothing but their labels ("AMS 1, slot 3",
    /// how much is left). Empty when that read failed; every tray is then called "Tray <slot>".
    let trayInfo: [Int: LoadedTray]

    init(tools: FileTools, trays: [LoadedTray] = []) {
        self.tools = tools
        self.rows = tools.tools
        self.trayInfo = Dictionary(trays.map { ($0.slot, $0) }, uniquingKeysWith: { a, _ in a })
        // Pre-selected to the hub's suggestion. A tool with no suggestion is a gap the customer must fill. In tray mode
        // a suggestion the hub itself would now refuse (the reel was swapped for another material since slicing) is
        // NOT pre-selected: a pre-filled choice that cannot start is a trap, an empty one is a question.
        for t in rows {
            if let h = t.suggestedHead, unavailableReason(head: h, for: t) == nil { choice[t.tool] = h }
        }
    }

    /// A multi-tool Bambu: the rows are the slice's filaments and the options are loaded TRAYS (`head` = tray slot).
    var isTrayMode: Bool { tools.isTrayMapping }

    /// An option the hub would refuse is never chosen, so the screen can only ever send a choice that can start.
    func select(head: Int, for tool: Int) {
        if let row = rows.first(where: { $0.tool == tool }), unavailableReason(head: head, for: row) != nil { return }
        choice[tool] = head
    }

    /// The tool numbers of `rows`, in the same order as `mapping`. Sent with the start so the hub can refuse if the
    /// file's colours are no longer the ones this screen asked about.
    var toolIndices: [Int] { rows.map(\.tool) }

    func chosenHead(for tool: Int) -> Int? { choice[tool] }

    /// True only when every tool has a head (a tray, in tray mode). The start button is disabled otherwise.
    var canStart: Bool { isTrayMode ? trayChoice != nil : mapping != nil }

    /// One physical head per ROW, in the hub's own row order, or nil while any row has none.
    ///
    /// POSITION IS THE MEANING, AND THE POSITION IS THE ROW -- NOT THE TOOL NUMBER. A file's used colours are not
    /// always `T0, T1, T2`: the measured twelve-colour paddle file uses tools 1, 4 and 8, and the hub asks about
    /// exactly those three. An earlier cut of this property required `rows` to be tools `0...n-1` and returned nil
    /// otherwise, which left the start button permanently disabled for that file -- the app refusing a print again,
    /// by a different route. The hub pairs each head with `rows[i].tool` on the way back out.
    var mapping: [Int]? {
        guard !rows.isEmpty else { return nil }
        var out: [Int] = []
        for t in rows {
            guard let h = choice[t.tool] else { return nil }
            out.append(h)
        }
        return out
    }

    /// The file needs more colours than the printer has heads, so the hub's suggestion is a starting point.
    var sharesAHead: Bool { rows.contains { $0.suggestionExact == false } }

    func headInfo(_ head: Int) -> FileTools.Head? { tools.heads.first { $0.head == head } }

    func isEmpty(head: Int, for tool: FileTools.Tool) -> Bool {
        tool.heads.first { $0.head == head }?.empty ?? headInfo(head)?.empty ?? false
    }

    /// The hub's comparison of `head` with what `tool` asks for. nil means it could not compare.
    func match(head: Int, for tool: FileTools.Tool) -> ColourMatch? {
        if isTrayMode { return trayMatch(head: head, for: tool) }
        if let option = tool.heads.first(where: { $0.head == head }) { return option.match }
        if head == tool.suggestedHead { return tool.suggestionMatch }
        return nil
    }

    /// Every head worth listing for `tool`: the hub's per-tool options plus any head the printer reported.
    func headNumbers(for tool: FileTools.Tool) -> [Int] {
        var all = Set(tool.heads.map(\.head)).union(tools.heads.map(\.head))
        if let s = tool.suggestedHead { all.insert(s) }
        return all.sorted()
    }

    /// One place for how a head is named. The WIRE is 0-based (head 0 is the first) and every human-facing number
    /// on this printer is 1-based: the U1's own screen says "1" to "4", and the hub's own messages say "Pick a head
    /// between 1 and 4" and "colour 1 from head 4". Showing the raw index would make the app the only thing in the
    /// system that counts heads from zero.
    static func headLabel(_ head: Int) -> String { "Head \(head + 1)" }

    /// How a colour is named: by its POSITION in the list the customer is looking at, not by its tool number.
    /// The twelve-colour paddle file uses tools 1, 4 and 8 -- "Colour 8" would be meaningless next to two other
    /// rows, and it is also exactly how the hub's approval card counts them.
    func colourLabel(forRow index: Int) -> String { "Colour \(index + 1)" }

    // MARK: Tray mode (a multi-tool Bambu, HUB-API-EXTENSIONS §8b)

    /// The colour bands the hub starts without asking (`bambu_mapping.COLOUR_OK`). Anything else, including no band at
    /// all, is a colour mismatch the customer must agree to in words before the start says `allow_colour_mismatch`.
    nonisolated static let colourOKBands: Set<String> = ["identical", "same", "same_shade", "near"]

    /// The start's `trays` map: filament number (as text, the wire's key) -> tray slot. nil while any row has no tray.
    var trayChoice: [String: Int]? {
        guard isTrayMode, !rows.isEmpty else { return nil }
        var out: [String: Int] = [:]
        for t in rows {
            guard let slot = choice[t.tool] else { return nil }
            out[String(t.filamentNumber)] = slot
        }
        return out
    }

    /// Why `head` (a tray) cannot print `tool`, in plain words, or nil when it can. Each reason is one the hub would
    /// refuse the start for (`check_and_map`), so the option is shown, greyed, with the reason, and is not selectable.
    func unavailableReason(head: Int, for tool: FileTools.Tool) -> String? {
        guard isTrayMode else { return nil }
        let tray = headInfo(head)
        let option = tool.heads.first { $0.head == head }
        if tray?.addressable == false {
            return "PrinterPilot can't use this tray yet: the printer didn't say which kind of AMS it is in."
        }
        if option?.typeOk == false {
            return "Material doesn't match: \(tool.needsType ?? "another material") needed, \(tray?.type ?? "a different one") loaded"
        }
        if option?.toolOk == false {
            if let feeds = tray?.tool, let sliced = tool.slicedForTool {
                return "Feeds PrintTool \(feeds + 1); this colour was sliced for PrintTool \(sliced + 1)"
            }
            return "Feeds a different PrintTool from the one this colour was sliced for"
        }
        return nil
    }

    /// The hub's colour band for a tray, put into words. The app does not compare colours; it names the hub's band.
    func trayMatch(head: Int, for tool: FileTools.Tool) -> ColourMatch? {
        let band = tool.heads.first(where: { $0.head == head })?.colourBand ?? ""
        // AN UNTAGGED REEL'S COLOUR IS A TYPED-IN LABEL: never a tick. But a PROPOSAL whose reported colour is far from the one
        // needed says so (dark purple was proposed on a lavender reel with nothing said), as a "check", never a refusal.
        if headInfo(head)?.colourConfirmed == false {
            if band.isEmpty { return ColourMatch(bandRaw: "unconfirmed", phrase: Self.unconfirmedWords) }
            switch band {
            case "identical", "same", "same_shade":
                return ColourMatch(bandRaw: band, phrase: "Reported as this colour", forcedTone: .neutral)
            case "near":
                return ColourMatch(bandRaw: band, phrase: "Reported as a different shade: check", forcedTone: .caution)
            default:
                return ColourMatch(bandRaw: band, phrase: Self.notCloseWords, forcedTone: .caution)
            }
        }
        guard !band.isEmpty else { return nil }
        return ColourMatch(bandRaw: band, phrase: Self.bandWords(band), forcedTone: Self.trayTone(band))
    }

    nonisolated static let notCloseWords = "Not a close colour: check"

    /// ONLY A REAL MATCH IS A TICK on a reel printer (pink proposed on an orange reel read "A very close colour" with a
    /// tick). `near` reaches a colour distance of 25, where pink and orange are told apart at a glance, so there it is a
    /// different shade to check; the U1's head screen keeps the hub's wider bands (measured pairs there).
    nonisolated static func trayTone(_ band: String) -> ColourMatch.Tone {
        switch band {
        case "identical", "same", "same_shade": return .good
        default: return .caution
        }
    }

    nonisolated static let unconfirmedWords = "Unconfirmed colour: check the reel"

    /// PROPOSED, NOT CHOSEN (six red "Choose a tray" rows): tray mode where some reel's colour is a typed-in label. The hub then proposes
    /// a reel for every colour from the colours the printer reports, and the sheet says once that they are proposals to check.
    var isProposal: Bool { isTrayMode && !rows.isEmpty && tools.coloursConfirmed == false }

    nonisolated static let proposalWords = "Proposed from the colours the printer reports. Some reels have no tag, so the printer can't confirm their colour: check each one."

    nonisolated static func bandWords(_ band: String) -> String {
        switch band {
        case "identical": return "Exactly this colour"
        case "same": return "The same colour"
        case "same_shade": return "The same colour to the eye"
        case "near": return "A different shade: check"
        // The hub's `same_family` reaches a colour distance of 50, which on the live H3C took in YELLOW against light
        // blue (customer-eyes review). "The same colour" was then false; this is true across the band.
        case "same_family": return notCloseWords
        case "look": return notCloseWords
        default: return notCloseWords
        }
    }

    /// "AMS 1, slot 3", or "Tray <slot>" when the trays could not be read.
    func trayLabel(_ slot: Int) -> String { trayInfo[slot]?.placeLabel ?? LoadedTray.fallbackLabel(slot) }

    /// How much is left on the reel, when the printer said.
    func trayRemaining(_ slot: Int) -> String? { trayInfo[slot]?.remainingPct.map { "\($0)% left" } }

    /// "PrintTool 3": the tool the tray feeds, from the hub's tools answer or else the trays answer.
    func trayTool(_ slot: Int) -> String? {
        (headInfo(slot)?.tool ?? trayInfo[slot]?.tool).map { "PrintTool \($0 + 1)" }
    }

    /// The label for an option on THIS screen: a tray in tray mode, a head otherwise.
    func optionLabel(_ head: Int) -> String { isTrayMode ? trayLabel(head) : Self.headLabel(head) }

    /// A chosen tray whose colour the hub does not call a match.
    struct ColourMismatch: Equatable {
        var row: Int
        var needs: String?
        var slot: Int
        var holds: String?
    }

    var colourMismatches: [ColourMismatch] {
        guard isTrayMode else { return [] }
        return rows.enumerated().compactMap { i, t in
            guard let slot = choice[t.tool] else { return nil }
            // A colour the printer can't vouch for is not evidence of a mismatch: no confirm asked about it.
            if headInfo(slot)?.colourConfirmed == false { return nil }
            let band = t.heads.first { $0.head == slot }?.colourBand
            guard band.map({ !Self.colourOKBands.contains($0) }) ?? true else { return nil }
            return ColourMismatch(row: i, needs: t.needsColourHex, slot: slot, holds: headInfo(slot)?.colourHex)
        }
    }

    /// The confirm's question, naming every colour that differs. nil when nothing does.
    var colourMismatchQuestion: String? {
        let m = colourMismatches
        guard !m.isEmpty else { return nil }
        let lines = m.map { x in
            "\(colourLabel(forRow: x.row)) needs \(x.needs ?? "a colour the file doesn't name") and tray \(trayLabel(x.slot)) holds \(x.holds ?? "a colour the printer didn't report")."
        }
        return (lines + ["Print with these colours anyway?"]).joined(separator: " ")
    }
}

/// A tray-mapped start the hub refused, in its own words. `colourMismatch`: the one refusal the customer can overrule.
struct ColourMapTrayRefusal: Equatable {
    var message: String
    var colourMismatch: Bool
}
