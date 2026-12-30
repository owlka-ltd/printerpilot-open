import Foundation

// Which colours a G-code file asks for, and which head of the printer could print each
// (docs: hub `GET /v1/printers/{id}/files/tools?path=`). A multi-tool file addresses its colours as T0, T1...
// which are positions in a MAPPING, not head numbers. The hub does all the colour comparison; the app only draws
// `band` / `phrase` as given and never computes a colour distance of its own.
//
// Every optional really is optional, and nothing here throws on a shape it does not know: a decode failure on
// this payload makes the app start the print exactly as it always did, so it must only fail on garbage.

/// How near a head's colour is to the colour the file asks for. `phrase` is the hub's wording, shown verbatim.
struct ColourMatch: Codable, Hashable {
    /// The hub's bands. NO band means "wrong": `sameFamily` is the normal result for a correctly loaded reel in
    /// a slightly different shade, so it is never an error. An unknown string keeps its text and reads as neutral.
    enum Band: String {
        case identical, same
        case sameShade = "same_shade"
        case near
        case sameFamily = "same_family"
        case look
        case unrecognised
    }

    /// How the app should colour a result.
    enum Tone: Equatable {
        /// A good match: tick.
        case good
        /// Informational only: not a tick, not a warning.
        case neutral
        /// `look`: worth checking before starting. Never blocks.
        case caution
    }

    var deltaE: Double?
    /// The band exactly as the hub sent it.
    var bandRaw: String
    var phrase: String

    enum CodingKeys: String, CodingKey { case deltaE, bandRaw = "band", phrase }

    init(deltaE: Double? = nil, bandRaw: String, phrase: String, forcedTone: Tone? = nil) {
        self.deltaE = deltaE; self.bandRaw = bandRaw; self.phrase = phrase; self.forcedTone = forcedTone
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        deltaE = try? c.decodeIfPresent(Double.self, forKey: .deltaE)
        bandRaw = (try? c.decodeIfPresent(String.self, forKey: .bandRaw)) ?? ""
        phrase = (try? c.decodeIfPresent(String.self, forKey: .phrase)) ?? ""
    }

    var band: Band { Band(rawValue: bandRaw) ?? .unrecognised }

    /// A screen that words the band itself (tray mode, `ColourMapModel.trayMatch`) sets the tone with it. Not on the wire.
    var forcedTone: Tone? = nil

    var tone: Tone {
        if let forcedTone { return forcedTone }
        switch band {
        case .identical, .same, .sameShade, .near: return .good
        case .sameFamily, .unrecognised: return .neutral
        case .look: return .caution
        }
    }

    /// What to say for a match that is `nil` (a colour nobody could parse). Not a tick and not a clash.
    static let cannotCompare = "Can't compare these colours."
}

struct FileTools: Codable, Hashable {
    var file: String
    /// How many colours the file uses. `nil` when the hub could not tell.
    var toolCount: Int?
    var headCount: Int?
    /// The ONLY flag to branch on. False for a one-head printer and for a single-tool file.
    var needsMapping: Bool
    var heads: [Head]
    var tools: [Tool]
    /// `"bambu_trays"` on a multi-tool Bambu (the H3C): `heads[]` are the loaded TRAYS, the answer is a tray per
    /// filament (`trays` on the queue start), not a head per row. nil on every other printer.
    var mappingKind: String?
    /// The hub's sentence when it cannot list rows (a file PrinterPilot did not slice for this printer).
    var note: String?
    // THE START SHEET'S FACTS (hub), all optional: an older hub sends none and the sheet says less.
    /// "Green and red are not loaded. Load them, or pick a tray for each." nil when nothing is missing.
    var missingSentence: String?
    var missingColours: [String] = []
    /// False: some loaded reels carry no RFID tag, so their colours are only what someone typed in, and on a Bambu H3C they were
    /// wrong. The sheet then says it isn't sure, never a confident match. nil from an older hub.
    var coloursConfirmed: Bool?
    var bedC: Double?
    var timeS: Int?
    var grams: Double?

    static let bambuTrays = "bambu_trays"
    /// The ONE flag the queue start branches on for the tray screen.
    var isTrayMapping: Bool { mappingKind == Self.bambuTrays }

    /// One physical head and what the printer says it holds.
    struct Head: Codable, Hashable {
        var head: Int
        var colourHex: String?
        var type: String?
        var name: String?
        /// True: no filament, and `colourHex` may be a stale colour. `nil`: the printer did not say.
        var empty: Bool?
        var sku: String?
        var official: Bool?
        // A loaded TRAY on a multi-tool Bambu (`mapping_kind == "bambu_trays"`): `head` is then the tray's `slot`.
        /// The PrintTool (0-based) this tray feeds, or nil when the printer did not say.
        var tool: Int?
        /// The AMS model the tray is in ("AMS 3H"...), as the hub names it.
        var amsKind: String?
        /// False when the printer did not say what kind of AMS the tray is in: the hub cannot address it in a start.
        var addressable: Bool?
        /// True only when the printer read this reel's own tag. False: the colour is a typed-in label.
        var colourConfirmed: Bool?

        init(head: Int, colourHex: String? = nil, type: String? = nil, name: String? = nil,
             empty: Bool? = nil, sku: String? = nil, official: Bool? = nil,
             tool: Int? = nil, amsKind: String? = nil, addressable: Bool? = nil) {
            self.head = head; self.colourHex = colourHex; self.type = type; self.name = name
            self.empty = empty; self.sku = sku; self.official = official
            self.tool = tool; self.amsKind = amsKind; self.addressable = addressable
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            head = try c.decode(Int.self, forKey: .head)
            colourHex = try? c.decodeIfPresent(String.self, forKey: .colourHex)
            type = try? c.decodeIfPresent(String.self, forKey: .type)
            name = try? c.decodeIfPresent(String.self, forKey: .name)
            empty = try? c.decodeIfPresent(Bool.self, forKey: .empty)
            sku = try? c.decodeIfPresent(String.self, forKey: .sku)
            official = try? c.decodeIfPresent(Bool.self, forKey: .official)
            tool = try? c.decodeIfPresent(Int.self, forKey: .tool)
            amsKind = try? c.decodeIfPresent(String.self, forKey: .amsKind)
            addressable = try? c.decodeIfPresent(Bool.self, forKey: .addressable)
            colourConfirmed = try? c.decodeIfPresent(Bool.self, forKey: .colourConfirmed)
        }
    }

    /// One colour the file asks for (T0, T1...) and how every head compares with it.
    struct Tool: Codable, Hashable {
        var tool: Int
        var needsColourHex: String?
        var needsType: String?
        /// `nil`: nothing could be suggested. The customer must fill the gap.
        var suggestedHead: Int?
        var suggestionMatch: ColourMatch?
        /// False when the file has more colours than the printer has heads, so the suggestion is a starting
        /// point rather than a one-to-one answer. `nil` is read as "exact".
        var suggestionExact: Bool?
        /// Why the hub suggested this head, when it is not a colour match: his own answer from Make, a colour he told
        /// us, or the file's own order on a printer that cannot say what is loaded. The hub's words, shown as they are.
        var suggestionNote: String?
        var heads: [HeadOption]
        // Tray mode (`mapping_kind == "bambu_trays"`) only.
        /// The 1-based filament number of the slice. The key of the start's `trays` map.
        var filament: Int?
        /// The PrintTool (0-based) the file was sliced to print this filament with, or nil.
        var slicedForTool: Int?
        /// Why `suggestedHead` was suggested ("chosen_when_sliced"), or nil.
        var suggestionBasis: String?
        /// The colour in words ("light blue") and how much of it the print uses (hub).
        var needsColourName: String?
        var grams: Double?
        /// True: no loaded reel is near this colour; the suggestion is only the best of what is there.
        var missing: Bool?

        init(tool: Int, needsColourHex: String? = nil, needsType: String? = nil, suggestedHead: Int? = nil,
             suggestionMatch: ColourMatch? = nil, suggestionExact: Bool? = nil, suggestionNote: String? = nil,
             heads: [HeadOption] = [], filament: Int? = nil, slicedForTool: Int? = nil, suggestionBasis: String? = nil) {
            self.tool = tool; self.needsColourHex = needsColourHex; self.needsType = needsType
            self.suggestedHead = suggestedHead; self.suggestionMatch = suggestionMatch
            self.suggestionExact = suggestionExact; self.suggestionNote = suggestionNote; self.heads = heads
            self.filament = filament; self.slicedForTool = slicedForTool; self.suggestionBasis = suggestionBasis
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            tool = try c.decode(Int.self, forKey: .tool)
            needsColourHex = try? c.decodeIfPresent(String.self, forKey: .needsColourHex)
            needsType = try? c.decodeIfPresent(String.self, forKey: .needsType)
            suggestedHead = try? c.decodeIfPresent(Int.self, forKey: .suggestedHead)
            suggestionMatch = try? c.decodeIfPresent(ColourMatch.self, forKey: .suggestionMatch)
            suggestionExact = try? c.decodeIfPresent(Bool.self, forKey: .suggestionExact)
            suggestionNote = try? c.decodeIfPresent(String.self, forKey: .suggestionNote)
            heads = (try? c.decodeIfPresent([HeadOption].self, forKey: .heads)) ?? []
            filament = try? c.decodeIfPresent(Int.self, forKey: .filament)
            slicedForTool = try? c.decodeIfPresent(Int.self, forKey: .slicedForTool)
            suggestionBasis = try? c.decodeIfPresent(String.self, forKey: .suggestionBasis)
            needsColourName = try? c.decodeIfPresent(String.self, forKey: .needsColourName)
            grams = try? c.decodeIfPresent(Double.self, forKey: .grams)
            missing = try? c.decodeIfPresent(Bool.self, forKey: .missing)
        }

        /// The number the start's `trays` map is keyed by. The hub always sends `filament` in tray mode; without it
        /// the hub's own rule (`tool = filament - 1`) gives it back.
        var filamentNumber: Int { filament ?? tool + 1 }
    }

    /// One head as a choice for one tool.
    struct HeadOption: Codable, Hashable {
        var head: Int
        /// `nil`: a colour nobody could parse. Render "can't compare", never a tick or a clash.
        var match: ColourMatch?
        var empty: Bool?
        /// True: this head holds a different material from the one the file asks for. Show `note`.
        var materialDiffers: Bool?
        var note: String?
        // Tray mode only. The hub's colour band for this tray against the colour asked for (`identical`, `same`,
        // `same_shade`, `near`, `same_family`, `look`), or nil when it could not compare.
        var colourBand: String?
        /// False: the tray holds a different material. The hub refuses that start, so the option cannot be chosen.
        var typeOk: Bool?
        /// False: the tray feeds a different PrintTool from the one the file was sliced for. Refused likewise.
        var toolOk: Bool?

        init(head: Int, match: ColourMatch? = nil, empty: Bool? = nil, materialDiffers: Bool? = nil, note: String? = nil,
             colourBand: String? = nil, typeOk: Bool? = nil, toolOk: Bool? = nil) {
            self.head = head; self.match = match; self.empty = empty
            self.materialDiffers = materialDiffers; self.note = note
            self.colourBand = colourBand; self.typeOk = typeOk; self.toolOk = toolOk
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            head = try c.decode(Int.self, forKey: .head)
            match = try? c.decodeIfPresent(ColourMatch.self, forKey: .match)
            empty = try? c.decodeIfPresent(Bool.self, forKey: .empty)
            materialDiffers = try? c.decodeIfPresent(Bool.self, forKey: .materialDiffers)
            note = try? c.decodeIfPresent(String.self, forKey: .note)
            colourBand = try? c.decodeIfPresent(String.self, forKey: .colourBand)
            typeOk = try? c.decodeIfPresent(Bool.self, forKey: .typeOk)
            toolOk = try? c.decodeIfPresent(Bool.self, forKey: .toolOk)
        }
    }

    init(file: String, toolCount: Int? = nil, headCount: Int? = nil, needsMapping: Bool,
         heads: [Head] = [], tools: [Tool] = [], mappingKind: String? = nil, note: String? = nil) {
        self.file = file; self.toolCount = toolCount; self.headCount = headCount
        self.needsMapping = needsMapping; self.heads = heads; self.tools = tools
        self.mappingKind = mappingKind; self.note = note
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        file = (try? c.decodeIfPresent(String.self, forKey: .file)) ?? ""
        toolCount = try? c.decodeIfPresent(Int.self, forKey: .toolCount)
        headCount = try? c.decodeIfPresent(Int.self, forKey: .headCount)
        // A missing flag reads as "no mapping needed": the print starts as it always did.
        needsMapping = (try? c.decodeIfPresent(Bool.self, forKey: .needsMapping)) ?? false
        heads = (try? c.decodeIfPresent([Head].self, forKey: .heads)) ?? []
        tools = (try? c.decodeIfPresent([Tool].self, forKey: .tools)) ?? []
        mappingKind = try? c.decodeIfPresent(String.self, forKey: .mappingKind)
        note = try? c.decodeIfPresent(String.self, forKey: .note)
        let miss = (try? c.decodeIfPresent(String.self, forKey: .missingSentence)) ?? nil
        missingSentence = (miss?.isEmpty ?? true) ? nil : miss
        missingColours = ((try? c.decodeIfPresent([String].self, forKey: .missingColours)) ?? nil) ?? []
        bedC = try? c.decodeIfPresent(Double.self, forKey: .bedC)
        timeS = try? c.decodeIfPresent(Int.self, forKey: .timeS)
        grams = try? c.decodeIfPresent(Double.self, forKey: .grams)
        coloursConfirmed = try? c.decodeIfPresent(Bool.self, forKey: .coloursConfirmed)
    }
}

// MARK: - Loaded trays (`GET /v1/printers/{id}/trays`, HUB-API-EXTENSIONS §8b)

/// One reel loaded in an AMS on a multi-tool Bambu, as the printer last reported it. Used ONLY to label trays on the
/// tray screens ("AMS 1, slot 3", how much is left) and to fill the slice's tray pickers; nothing is decided from it.
struct LoadedTray: Codable, Hashable, Identifiable {
    /// The number a start's or a slice's `trays` names.
    var slot: Int
    var amsId: Int?
    var slotId: Int?
    var amsKind: String?
    /// Bambu's own address for the tray. nil: the printer did not say what kind of AMS it is in.
    var mappingId: Int?
    /// The PrintTool (0-based) this tray feeds, or nil.
    var tool: Int?
    var type: String?
    var name: String?
    var colourHex: String?
    var filamentId: String?
    var remainingPct: Int?
    /// The hub's own name for the tray ("AMS 1, slot 5"). Preferred over working it out: the H3C reports its AMS 3H
    /// rack as `ams_id` 32, which `amsId + 1` would show as "AMS 33".
    var label: String?
    var id: Int { slot }

    init(slot: Int, amsId: Int? = nil, slotId: Int? = nil, amsKind: String? = nil, mappingId: Int? = nil, tool: Int? = nil,
         type: String? = nil, name: String? = nil, colourHex: String? = nil, filamentId: String? = nil, remainingPct: Int? = nil,
         label: String? = nil) {
        self.slot = slot; self.amsId = amsId; self.slotId = slotId; self.amsKind = amsKind; self.mappingId = mappingId
        self.tool = tool; self.type = type; self.name = name; self.colourHex = colourHex; self.filamentId = filamentId
        self.remainingPct = remainingPct; self.label = label
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        slot = try c.decode(Int.self, forKey: .slot)
        amsId = try? c.decodeIfPresent(Int.self, forKey: .amsId)
        slotId = try? c.decodeIfPresent(Int.self, forKey: .slotId)
        amsKind = try? c.decodeIfPresent(String.self, forKey: .amsKind)
        mappingId = try? c.decodeIfPresent(Int.self, forKey: .mappingId)
        tool = try? c.decodeIfPresent(Int.self, forKey: .tool)
        type = try? c.decodeIfPresent(String.self, forKey: .type)
        name = try? c.decodeIfPresent(String.self, forKey: .name)
        colourHex = try? c.decodeIfPresent(String.self, forKey: .colourHex)
        filamentId = try? c.decodeIfPresent(String.self, forKey: .filamentId)
        remainingPct = (try? c.decodeIfPresent(Double.self, forKey: .remainingPct)).flatMap { $0 }.map { Int($0) }
        label = (try? c.decodeIfPresent(String.self, forKey: .label)).flatMap { $0 }
    }

    /// The hub's `label` when it sent one; else "AMS 1, slot 3" (both numbers on the wire count from 0, the hub's
    /// `ams_id` / `slot_id`; people count from 1).
    var placeLabel: String {
        if let l = label?.trimmingCharacters(in: .whitespaces), !l.isEmpty { return l }
        guard let a = amsId, let s = slotId else { return Self.fallbackLabel(slot) }
        return "AMS \(a + 1), slot \(s + 1)"
    }

    /// When the trays could not be read: the hub's own number, as its refusals say it ("Tray 30 chosen for colour 1").
    static func fallbackLabel(_ slot: Int) -> String { "Tray \(slot)" }
}

/// The `/trays` answer. Every unknown key is ignored; a tray that cannot be read is dropped, never the whole list.
struct LoadedTrays: Decodable, Equatable {
    var trays: [LoadedTray]

    init(trays: [LoadedTray]) { self.trays = trays }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let raw: [Lenient] = (try? c.decodeIfPresent([Lenient].self, forKey: .trays)) ?? []
        trays = raw.compactMap(\.tray)
    }

    private enum CodingKeys: String, CodingKey { case trays }
    private struct Lenient: Decodable {
        var tray: LoadedTray?
        init(from decoder: Decoder) throws { tray = try? LoadedTray(from: decoder) }
    }
}
