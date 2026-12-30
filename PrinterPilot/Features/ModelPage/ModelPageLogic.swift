import Foundation

/// THE ONE MODEL PAGE'S RULES, as pure functions so each is pinned by a test (redesign
/// "Make", section 10 change 3; mockups phone-07, 08a, 08, 09, 15, 16).
///
/// The page has three steps (Model, Settings, Preview) and ONE button at the bottom, whose job changes:
///
///     step 1                          "Next: printer and colours"     (never Slice)
///     step 2, before he confirms       no button: "Slice appears once you have confirmed"
///     step 2, after he confirms        "Slice for <printer>"
///     slicing                          "Cancel slicing" (a second Slice can never be pressed)
///     after slicing                    "Print"
///     a setting changed since, or the slice failed     "Slice again" (only while the confirmation still holds)
///
/// THE WHITE-LIZARDS RULE (a 30 h plate whose body went to the white head): colours are matched to what the printer REPORTS is
/// loaded, never to the model's own colour order, and the confirmation is cleared the moment the printer or what it reports
/// changes. A stale "yes" can therefore never reach a slice.
///
/// THREAT MODEL: accidents (a slice before the colours were looked at, a double tap, a reel swapped after confirming). It does
/// not try to stop someone who means to slice the wrong thing.
enum ModelPageLogic {

    // MARK: What the printer reports loaded

    /// One filament the printer reports, under the name the printer uses for where it sits.
    struct Loaded: Equatable, Identifiable {
        /// The printer's own slot id (`Printer.Material.slot`): what a choice is kept by.
        var slot: String
        /// "Head 2", "AMS 1, slot 3", "Tray 4", or "Loaded" on a one-reel printer.
        var place: String
        /// "#RRGGBB", or nil when the printer did not say.
        var hex: String?
        /// The material's own name ("Red PLA"), or its type, never invented.
        var name: String
        var id: String { slot }
        /// "Head 2 · Red PLA".
        var label: String { place == "Loaded" ? name : "\(place) · \(name)" }
    }

    /// What `printer` reports loaded, in its own order. A slot with no colour and no name is left out: there is nothing to match.
    static func loaded(_ printer: Printer?) -> [Loaded] {
        guard let p = printer else { return [] }
        let many = p.materials.count > 1
        return p.materials.enumerated().compactMap { i, m in
            let hex = ColourChoices.normalise(m.colourHex)
            let named = [m.name, m.type].compactMap { $0?.trimmingCharacters(in: .whitespaces) }.first { !$0.isEmpty }
            guard hex != nil || named != nil else { return nil }
            let place: String
            if let label = m.label, !label.isEmpty { place = label }
            else if !many { place = "Loaded" }
            else if p.family == .bambu { place = "Tray \((Int(m.slot.value) ?? i) + 1)" }
            else { place = "Head \((m.tool ?? Int(m.slot.value) ?? i) + 1)" }
            return Loaded(slot: m.slot.value, place: place, hex: hex, name: named ?? colourName(hex) ?? "Filament")
        }
    }

    /// WHAT THE PRINTER REPORTS, as one string: a confirmation is kept against it and is void the moment it differs.
    /// Includes the printer, every slot's colour and material, in slot order.
    static func loadedSignature(_ printer: Printer?) -> String {
        guard let p = printer else { return "" }
        let slots = p.materials.map { m in
            "\(m.slot.value)=\(ColourChoices.normalise(m.colourHex) ?? "-")/\((m.type ?? "").lowercased())/\((m.name ?? "").lowercased())"
        }
        return p.id + "|" + slots.joined(separator: ";")
    }

    /// "The U1 reports head 1 White, 2 Red, 3 Green, 4 Black." Said under the colours so the match can be checked at a glance.
    static func reportSentence(printer: Printer?, loaded: [Loaded]) -> String? {
        guard let p = printer, !loaded.isEmpty else { return nil }
        let short = PrinterShortName.of(p.name)
        if loaded.count == 1 { return "The \(short) reports \(colourWord(loaded[0])) loaded." }
        let heads = loaded.allSatisfy { $0.place.hasPrefix("Head ") }
        let parts = loaded.enumerated().map { i, l -> String in
            let n = heads ? String(l.place.dropFirst(5)) : l.place
            return (i == 0 && heads ? "head " : "") + "\(n) \(colourWord(l))"
        }
        return "The \(short) reports \(parts.joined(separator: ", "))."
    }

    private static func colourWord(_ l: Loaded) -> String { colourName(l.hex) ?? l.name }

    // MARK: A colour on a filament of a clearly different colour (user.prep.colours-match-heads)

    /// The hub's "a different colour, worth a look" band starts above this CIEDE2000 distance (`colour_match.py`), and the Mac's model page
    /// warns from the same line (`colourNear.ts` `LOOK_ABOVE`). after a green body printed on a white head: a clear mismatch is warned on
    /// its row and the confirm asks for an explicit yes.
    static let clearlyDifferentAbove = 50.0

    /// True only when both colours are known and they are clearly different. An unknown colour is "cannot say", never a warning.
    static func clearlyDifferent(_ file: String?, _ loaded: String?) -> Bool {
        guard let d = ColourDistance.deltaE(file, loaded) else { return false }
        return d > clearlyDifferentAbove
    }

    /// The row's warning, or nil when this colour sits on a filament of its own colour (or either colour is unknown).
    /// "Purple would print in Green loaded on head 1: a different colour from the file's."
    static func mismatchWarning(_ c: ModelPageState.ColourChoice, loaded: [Loaded]) -> String? {
        guard let l = loaded.first(where: { $0.slot == c.slot }), clearlyDifferent(c.colour, l.hex) else { return nil }
        let name = colourName(c.colour) ?? "This colour"
        let place = l.place == "Loaded" ? "the printer" : l.place.lowercased()
        return "\(name) would print in \(colourName(l.hex) ?? "the colour") loaded on \(place): a different colour from the file\u{2019}s."
    }

    /// The confirm button's words: an explicit "anyway" when any colour is on a clearly different filament.
    static func confirmTitle(choices: [ModelPageState.ColourChoice], loaded: [Loaded]) -> String {
        choices.contains { mismatchWarning($0, loaded: loaded) != nil }
            ? "Use these colours anyway" : "These are right: confirm printer and colours"
    }

    // MARK: Colours of the model, matched to what is loaded

    /// The model's distinct colours in part order. A model whose parts carry no colour at all is ONE colour (nil): it still has to
    /// go on a filament, and he still has to say which.
    static func modelColours(_ parts: [String?]) -> [String?] {
        var seen = Set<String>(), out: [String?] = []
        for c in parts {
            guard let hex = ColourChoices.normalise(c), seen.insert(hex).inserted else { continue }
            out.append(hex)
        }
        return out.isEmpty ? [nil] : out
    }

    /// THE PROPOSED MATCH: each model colour on the nearest loaded filament, one-to-one where there are enough (the hub's own rule,
    /// `colour_match.propose`, ported in `ViewerColourDefault.assign`). It follows WHAT IS LOADED: the model's colour order never
    /// decides a head. A colourless model goes on the only filament when there is one, else on the first loaded one.
    static func propose(modelColours: [String?], loaded: [Loaded], sources: [Int]? = nil) -> [ModelPageState.ColourChoice] {
        guard !loaded.isEmpty else { return [] }
        func src(_ i: Int) -> Int? { sources.flatMap { i < $0.count ? $0[i] : nil } }
        let withColour = loaded.filter { $0.hex != nil }
        let pool = withColour.isEmpty ? loaded : withColour
        let wanted = modelColours
        if wanted.allSatisfy({ $0 == nil }) {
            return wanted.enumerated().map { ModelPageState.ColourChoice(colour: $1, slot: pool[0].slot, source: src($0)) }
        }
        let picks = ViewerColourDefault.assign(wanted: wanted, heads: pool.map { $0.hex ?? Theme.unknownFilamentHex })
        return zip(wanted, picks).enumerated().map { i, p in ModelPageState.ColourChoice(colour: p.0, slot: pool[p.1].slot, source: src(i)) }
    }

    /// The kept choices when they still fit this model and this printer's slots, else a fresh proposal.
    static func choices(kept: [ModelPageState.ColourChoice]?, modelColours: [String?], loaded: [Loaded],
                        sources: [Int]? = nil) -> [ModelPageState.ColourChoice] {
        let slots = Set(loaded.map(\.slot))
        if let kept, kept.map(\.colour) == modelColours, kept.map(\.source) == (sources.map { $0.map { Optional($0) } } ?? kept.map { _ in Int?.none }),
           kept.allSatisfy({ slots.contains($0.slot) }) { return kept }
        return propose(modelColours: modelColours, loaded: loaded, sources: sources)
    }

    /// `/v1/adapt/apply`'s `colour_map` for the confirmed match: the file's colour number -> the head it prints from. nil when
    /// the choices do not all carry the file's numbering (the hub asked no colour question for this printer).
    static func colourMap(_ choices: [ModelPageState.ColourChoice]) -> [String: Int]? {
        var out: [String: Int] = [:]
        for c in choices {
            guard let src = c.source, let head = Int(c.slot) else { return nil }
            out[String(src)] = head
        }
        return out.isEmpty ? nil : out
    }

    // MARK: Confirmation

    /// Whether "these are right" still stands: the same printer, every colour matched, and the printer reporting exactly what it
    /// reported when he confirmed. Anything else and the page asks again.
    static func confirmationHolds(_ c: ModelPageState.Confirmed?, printerId: String?, signature: String,
                                  choices: [ModelPageState.ColourChoice]) -> Bool {
        guard let c, let printerId, c.printerId == printerId, c.loaded == signature, !signature.isEmpty else { return false }
        return c.colours == choices
    }

    /// NOTHING TO CONFIRM, SO NOTHING TO WAIT FOR: slicing and uploading must not need the filament colour. A printer
    /// that does not say what filament it holds cannot have its colours checked, so
    /// the page does not ask; he loads what he wants before he prints. ONE COLOUR ONLY: which head each of several
    /// colours prints from is part of the file, whatever is loaded, and a printer with one head cannot print them as they are. An offline printer
    /// may well report its filament once it answers, so it is not "does not say".
    static func nothingToConfirm(printer: Printer?, loaded: [Loaded], oneColour: Bool) -> Bool {
        printer.map { !$0.isOffline } == true && loaded.isEmpty && oneColour
    }

    /// Said where the colours would be. "The SV08 Max doesn't say what filament is loaded, so there is nothing to match. It will be sliced for..."
    /// `sliceFor` is the filament profile the slice uses, which is NAMED: nobody can check it against a reel.
    static func unreportedSentence(printer: Printer?, sliceFor: String) -> String {
        "The \(PrinterShortName.of(printer?.name ?? "printer")) doesn\u{2019}t say what filament is loaded, so there is nothing to match. "
            + "It will be sliced for \(sliceFor). Load that before you print, in any colour."
    }

    /// "Generic PETG" from "Generic PETG @Sovol SV08 Max".
    static func filamentName(_ preset: String) -> String {
        preset.components(separatedBy: " @")[0].trimmingCharacters(in: .whitespaces)
    }

    /// The material the model prints in, from the hub's answer: the used filament's type, or the only one listed. nil: not known.
    static func material(_ i: AdaptInspection?) -> String? {
        let types = i?.origin?.filamentTypes ?? []
        var found: String?
        if let used = i?.coloursUsed, used.count == 1, types.indices.contains(used[0] - 1) { found = types[used[0] - 1] }
        else if types.count == 1 { found = types[0] }
        return found?.isEmpty == false ? found : nil
    }

    /// The model prints in the FIRST filament the project lists (or it lists one, or none). A later one would be sliced for a
    /// head by that number, which a printer with one head has not got: the page keeps asking then, and the Mac's page, which has
    /// the hub renumber the file, takes it.
    static func printsInTheFirst(_ i: AdaptInspection?) -> Bool {
        (i?.origin?.filamentTypes ?? []).count <= 1 && (i?.origin?.filamentCount ?? 0) <= 1 || i?.coloursUsed == [1]
    }

    /// The profile for a material: "Generic PETG" first, then any with the material as a word of its own (so PLA never finds
    /// PLA-CF). nil when the printer has none: another material's is never used instead.
    static func filamentPreset(for material: String, in list: [SlicerPresetEntry]) -> String? {
        let ok = list.filter { $0.compatibility == .yes }
        let want = material.uppercased()
        func words(_ n: String) -> [String] { filamentName(n).uppercased().components(separatedBy: " ") }
        return (ok.first { filamentName($0.name).uppercased() == "GENERIC \(want)" }
                ?? ok.first { words($0.name).first == "GENERIC" && words($0.name).contains(want) }
                ?? ok.first { words($0.name).contains(want) })?.name
    }

    /// Why he cannot confirm yet, or nil when he can.
    static func cannotConfirm(printer: Printer?, loaded: [Loaded], choices: [ModelPageState.ColourChoice]) -> String? {
        guard let p = printer else { return "Choose a printer first." }
        if p.isOffline { return "\(p.name) is not answering, so what it has loaded can't be read. Check it is on, then try again." }
        if loaded.isEmpty { return "\(p.name) did not say what filament is loaded, so this model's colours can't be matched to it." }
        if choices.isEmpty { return "Choose a filament for every colour." }
        return nil
    }

    // MARK: The one button

    enum SliceStatus: Equatable {
        case none
        /// The tap was taken and the hub has not answered yet, or Orca is working.
        case slicing(percent: Double?)
        case done
        case failed
    }

    enum Action: Equatable {
        /// "Next: printer and colours" (step 1).
        case next
        /// No button: "Slice appears once you have confirmed" (step 2 or 3 before confirming).
        case confirmFirst
        /// "Slice for <printer>".
        case slice(printer: String)
        /// "Cancel slicing": the slice cannot be started twice.
        case cancelSlicing
        /// "Slice again": a setting changed since the slice, or it failed.
        case sliceAgain(afterFailure: Bool)
        /// "Print".
        case print
        /// THE 50° BED FLOOR (no exceptions): the slice heats the bed under 50°, so Print is grey and the way out is "Prepare again at
        /// 50° or more" (back to Settings). The hub would refuse the start too; this says it first.
        case coldBed(Double)

        var title: String? {
            switch self {
            case .next: return "Next: printer and colours"
            case .confirmFirst: return nil
            case .slice(let p): return "Slice for \(p)"
            case .cancelSlicing: return "Cancel slicing"
            case .sliceAgain: return "Slice again"
            case .print: return "Print"
            case .coldBed: return "Print"
            }
        }
    }

    /// The bottom button for this moment. `sliceCurrent` is false when a setting, the printer or a colour changed after the slice.
    static func action(step: ModelPageState.Step, confirmed: Bool, slice: SliceStatus, sliceCurrent: Bool,
                       printerName: String, bed: Double? = nil) -> Action {
        if case .slicing = slice { return .cancelSlicing }
        if step == .model { return .next }
        guard confirmed else { return .confirmFirst }
        switch slice {
        case .done:
            guard sliceCurrent else { return .sliceAgain(afterFailure: false) }
            if let b = bed, b < 50 { return .coldBed(b) }
            return .print
        case .failed: return .sliceAgain(afterFailure: true)
        case .none, .slicing: return .slice(printer: printerName)
        }
    }

    /// The line above the button.
    static func hint(_ a: Action, step: ModelPageState.Step, slicedAt: Date?) -> String? {
        switch a {
        case .next: return "Slice appears once you have confirmed the printer and colours"
        case .confirmFirst:
            return step == .settings ? "Slice appears here once you have confirmed the printer and colours above"
                                     : "Slice appears once you have confirmed the printer and colours in Settings"
        case .slice: return "Nothing is sliced until you press this"
        case .cancelSlicing: return nil
        case .sliceAgain(let failed):
            return failed ? "Your settings and colour choices are kept" : "You changed something since the slice, so it needs slicing again"
        case .coldBed(let b):
            return "This file heats the bed to only \(SettingText.number(b))°. A print's bed must be 50° or more, so it can't print."
        case .print:
            let at = slicedAt.map { " " + Format.clock($0) } ?? ""
            return "Sliced\(at) with the settings shown · change one and this becomes \u{201C}Slice again\u{201D}"
        }
    }

    /// Which step a tab shows as done ("✓ Model"). Model is done once he has moved on; Settings once he has confirmed. The
    /// lost-slice card's button. Offered only once printer and colours are confirmed: `ModelPageModel.startSlice` does nothing
    /// before that, so a "Slice again" shown earlier was a button that did nothing (iPhone sweep). Before confirming, the
    /// page's own line under the colours ("Slice appears here once you have confirmed...") says what to do.
    static func lostSliceAction(confirmed: Bool) -> String? { confirmed ? "Slice again" : nil }

    static func stepDone(_ s: ModelPageState.Step, current: ModelPageState.Step, confirmed: Bool) -> Bool {
        switch s {
        case .model: return current != .model || confirmed
        case .settings: return confirmed && current == .preview
        case .preview: return false
        }
    }

    /// Everything a slice depends on, as one string: a slice is current only while this is unchanged.
    static func sliceFingerprint(printerId: String?, machine: String?, process: String?, filament: String?,
                                 overrides: [String: SettingValue], choices: [ModelPageState.ColourChoice], plate: String?) -> String {
        let o = overrides.keys.sorted().map { k -> String in
            switch overrides[k]! { case .one(let s): return "\(k)=\(s)"; case .many(let a): return "\(k)=\(a.joined(separator: ","))" }
        }
        let c = choices.map { "\($0.colour ?? "-")>\($0.slot)" }
        return [printerId ?? "-", machine ?? "-", process ?? "-", filament ?? "-", plate ?? "-",
                o.joined(separator: "&"), c.joined(separator: ",")].joined(separator: "|")
    }

    // MARK: Words

    /// The nearest everyday colour name for a hex ("Red", "White"), from the app's own palette. nil without a colour.
    static func colourName(_ hex: String?) -> String? {
        guard let h = ColourChoices.normalise(hex) else { return nil }
        return namingPalette.min { (ColourDistance.deltaE(h, $0.hex) ?? 999) < (ColourDistance.deltaE(h, $1.hex) ?? 999) }?.name
    }

    /// THE NAMES A COLOUR IS CALLED BY: the picker's palette plus the muted shades a filament really comes in, so a muted green is
    /// not named after the nearest of sixteen bright colours. planning filament from these names: the nutcracker's #68724D (Bambu
    /// PLA Matte) was labelled "Grey". #808000 is GOLD: it is how 3D-printing files mark a gold or silk-gold spool (the nutcracker's
    /// Generic PLA Silk slot), so it must never read "Olive". The picker's own "Gold" (#C0A060) stays. Naming only: the picker still
    /// offers `ColourChoices.palette`.
    static let namingPalette: [Swatch] = ColourChoices.palette + [
        ("#6B7A45", "Olive green"), ("#556B2F", "Dark olive"), ("#808000", "Gold"), ("#2E7D32", "Dark green"),
    ].map { Swatch(hex: $0.0, name: $0.1) }

    /// Where the page's state is kept on the hub, for a model file: one page per model, whichever screen opened it.
    static func key(path: String) -> String { "path:" + path }
}

enum PrinterShortName {
    static func of(_ name: String) -> String {
        let brands = ["Snapmaker ", "Sovol ", "Bambu Lab ", "Bambu ", "Creality ", "Prusa ", "Elegoo ", "Anycubic "]
        for b in brands where name.hasPrefix(b) && name.count > b.count { return String(name.dropFirst(b.count)) }
        return name
    }
}

/// A MULTI-PLATE 3MF ON THE MODEL PAGE, as pure rules (a 10-plate MakerWorld nutcracker read as ONE model, "Size of one 1413 × 1035 ×
/// 157 mm", and "Fits …" never resolved).
enum ModelPagePlates {
    /// The plate in use: the kept one while the file still has it, else the BIGGEST (`ViewerPlates.biggest`). nil for one plate.
    static func chosen(kept: Int?, plates: [ModelPreview3MF.Plate]) -> Int? {
        guard plates.count >= 2 else { return nil }
        if let kept, plates.contains(where: { $0.plate == kept }) { return kept }
        return ViewerPlates.biggest(plates)
    }

    /// What the kept slice is compared against for the plate: the plate of copies, plus the slicer plate when there is one, so
    /// a slice of plate 3 is not offered as current for plate 4. A one-plate file's fingerprint is exactly what it was.
    static func fingerprintPlate(path: String?, slicerPlate: Int?) -> String? {
        guard let n = slicerPlate else { return path }
        return (path ?? "") + "#plate\(n)"
    }

    /// "Fits" when the hub could not count: said, never left on "…". A file of several plates is refused by the copies counter
    /// by design (it will not guess which plate to multiply), so that is said in those words.
    static func fitsProblem(plates: Int, error: Error) -> String {
        if plates >= 2 { return "Not counted for a file of \(plates) plates. Each plate's size is above." }
        let m = (error as? HubError)?.message ?? error.localizedDescription
        return m.isEmpty ? "Couldn't check." : m
    }

    /// "Plate 3 of 10".
    static func label(_ n: Int, of count: Int) -> String { "Plate \(n) of \(count)" }
}
