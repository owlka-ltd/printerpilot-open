import Foundation
import SwiftUI

/// The slice journey for ONE model: choose a printer and its presets, change any setting Orca has, slice on the Mac,
/// see the result, and send the G-code to the queue. It talks only to `/v1/slicer/*` and `/v1/queue`.
///
/// What it never does: send anything to a printer (the queue's Start does that, from a tap), hold its own list of
/// settings (the schema comes from the hub), or invent a reason for a failure (the hub's typed `SliceError` is shown as
/// it arrived).
@MainActor
final class SliceFlowModel: ObservableObject, Identifiable {
    /// Why this screen cannot be used at all, in words. Not a dead control: the screen says so instead of offering one.
    struct Blocked: Equatable { var title: String; var message: String }

    enum Stage: Equatable {
        /// Asking the hub whether it can slice.
        case checking
        case blocked(Blocked)
        /// Choosing printer, presets and settings.
        case setup
        case slicing
        case done
        /// Orca failed. The hub's own typed error.
        case failed(SliceFailureDetail)
        /// The hub stopped answering, or forgot the job (it keeps jobs in memory). The Mac may still be slicing.
        case lost(String)
    }

    enum Load: Equatable { case idle, loading, ready, failed(String) }

    enum QueueAdd: Equatable { case idle, adding, added, failed(String) }

    /// WHAT THE ADAPT ENGINE CHOSE for a file it prepared, so the settings open on THAT and not on defaults picked here:
    /// the presets, one filament per slot, and the overrides it carried. Only the prepared-file sheet passes one; every
    /// other caller keeps the unseeded behaviour. Overrides are applied as the customer's own changes, so they show in "Only
    /// what I changed" and his edits layer on top (his edit wins; nothing is silently put back).
    struct SliceSeed: Equatable {
        var printerId: String
        var vendor: String?
        var machine: String
        var process: String
        var filaments: [String]
        var overrides: [(key: String, value: SettingValue)]
        /// Said on every seeded setting, e.g. "Carried over from the designer's file for your Snapmaker U1".
        var note: String

        static func == (a: SliceSeed, b: SliceSeed) -> Bool {
            a.printerId == b.printerId && a.machine == b.machine && a.process == b.process && a.filaments == b.filaments
                && a.note == b.note && a.overrides.map(\.key) == b.overrides.map(\.key)
        }
    }

    /// WHERE THE VALUES ON THIS SCREEN CAME FROM, said on the screen so he is never left guessing whether the adapt's changes are
    /// loaded. Seeded: they are. Unseeded: it is the printer's own profile, and for a file the adapt prepared earlier (its path
    /// is in the hub's `adapt/` folder) it says that the preparation's settings are NOT loaded.
    var originNote: String {
        if let seed {
            let n = seed.overrides.count
            return "Opened with the settings I prepared this file with" + (n > 0 ? " (\(n) carried over from the file)" : "") + ". What you change goes on top."
        }
        if modelPath.contains("/adapt/") {
            return "I prepared this file earlier, but the settings I prepared it with are not loaded here. These are your printer's own profile values."
        }
        return "These are your printer's own profile values."
    }

    let id = UUID()
    /// The file being sliced. Changes only when the customer takes "Use M copies" after a long plate (see `useCopies`).
    private(set) var modelPath: String {
        didSet { if oldValue != modelPath { objectsContextChanged() } }
    }
    let modelName: String
    let seed: SliceSeed?
    /// The keys the seed set, for the "from the file" mark on those rows.
    var seededKeys: Set<String> { Set((seed?.overrides ?? []).map(\.key)) }
    @Published private(set) var filamentList: [String] = []
    var hasFilamentList: Bool { filamentList.count > 1 }

    @Published private(set) var stage: Stage = .checking
    @Published private(set) var printers: [Printer] = []
    @Published private(set) var printerId: String?
    @Published private(set) var presets: SlicerPresets?
    @Published private(set) var presetsLoad: Load = .idle
    @Published private(set) var machine: String?
    @Published private(set) var process: String?
    @Published private(set) var filament: String?

    @Published private(set) var schema: SlicerSchema? { didSet { rebuildCatalog() } }
    @Published private(set) var schemaLoad: Load = .idle
    @Published private(set) var preset: SlicerPresetValues? { didSet { rebuildCatalog() } }
    /// The hub predates `/v1/slicer/preset`: it cannot say which settings the presets hold, so none is editable.
    @Published private(set) var hubCannotSayValues = false { didSet { rebuildCatalog() } }
    /// Built once per change, not per screen refresh: sorting 800+ settings on every keystroke would be felt.
    @Published private(set) var catalog: SettingsCatalog?
    @Published private(set) var valuesLoad: Load = .idle
    @Published private(set) var overrides = SlicerOverrides()
    /// The changed settings this opened with (what a prepared file carried), before the user touched any.
    private(set) var openedWith: [String: SettingValue] = [:]
    /// A setting the prepared file carried now has another value. Opening the file again puts the carried one back.
    var changedACarriedSetting: Bool { openedWith.contains { overrides.value(for: $0.key) != $0.value } }
    /// Changes made on the slice screens that the model page does not keep on the Mac: per-object settings and height ranges,
    /// painting, a mixed colour, and how the plate is laid out.
    var hasChangesThatAreNotKept: Bool {
        var layout = plateOptions
        layout.plate = SlicePlateOptions().plate            // which plate is the page's own choice, and kept
        return !objectEdits.isEmpty || !paintStrokes.isEmpty || mix != nil || layout != SlicePlateOptions()
    }
    /// Said once when a different preset made some of the customer's changes unusable.
    @Published private(set) var droppedNote: String?

    @Published private(set) var job: SlicerJob? {
        didSet {
            // A slice of EVERY plate says how many the file has; that is how the plate picker learns the real count.
            if sentPlate == 0, let n = job?.result?.plateCount, n >= 1 { knownPlateCount = n }
        }
    }
    /// The plate controls (Stage C1). Untouched, nothing is sent and the slice is exactly what it was before they existed.
    @Published var plateOptions = SlicePlateOptions() {
        didSet { if oldValue.plate != plateOptions.plate { objectsContextChanged() } }
    }
    /// How many plates the file has, once a slice of all of them has said so. Nil until then.
    @Published private(set) var knownPlateCount: Int?
    /// The `plate` number the current job was asked for (0 = all), so its plate count is only believed for an all-plates slice.
    private var sentPlate = 0
    /// A 3MF project can hold several plates and several objects; an STL/OBJ/STEP is one object.
    var isProject: Bool { modelPath.lowercased().hasSuffix(".3mf") }
    @Published private(set) var plan: SlicePlan?
    @Published private(set) var planNote: String?
    /// A refusal at the moment of slicing, in the hub's words (`reason`, `fix`, and a line per refused change).
    @Published private(set) var problem: String?
    @Published private(set) var queueAdd: QueueAdd = .idle

    private let hubProvider: () -> HubAPI?
    /// The same hub the flow talks to, for a card that asks it a question (the setting's "what does this do").
    var hub: () -> HubAPI? { hubProvider }
    private let printersProvider: () -> [Printer]
    private let onQueued: () -> Void
    private let pause: @MainActor (Double) async -> Void
    private let pollInterval: Double
    private let maxMisses: Int
    private var polling: Task<Void, Never>?
    private var valuesTask: Task<Void, Never>?

    init(path: String, name: String, hubProvider: @escaping () -> HubAPI?, printersProvider: @escaping () -> [Printer],
         preferredPrinter: String? = nil, onQueued: @escaping () -> Void = {}, pollInterval: Double = 1.0, maxMisses: Int = 6,
         seed: SliceSeed? = nil,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.seed = seed
        self.modelPath = path
        self.modelName = name
        self.hubProvider = hubProvider
        self.printersProvider = printersProvider
        self.preferredPrinter = preferredPrinter
        self.onQueued = onQueued
        self.pollInterval = pollInterval
        self.maxMisses = maxMisses
        self.pause = pause
    }

    private let preferredPrinter: String?
    /// The printer this flow was opened for (a prepared file's own printer first), for the model page that replaces its sheet.
    var startPrinter: String? { seed?.printerId ?? preferredPrinter }
    private var seededOnce = false

    deinit { polling?.cancel(); valuesTask?.cancel(); versionTask?.cancel() }

    // MARK: Derived

    var printer: Printer? { printers.first { $0.id == printerId } }
    var hasProfiles: Bool { presets?.hasNoProfiles == false }

    private func rebuildCatalog() {
        catalog = schema.map { SettingsCatalog(schema: $0, preset: preset, hubReportsValues: !hubCannotSayValues) }
    }

    /// Why Slice is off, or nil when it can go. A control that cannot work says so beside itself.
    var cannotSliceReason: String? {
        // FIRST, because no other choice on this screen can fix it: the hub refuses every slice while the Mac's OrcaSlicer is
        // not the version its settings list is for (hub). The hub's own two sentences, naming both versions.
        if let c = orcaCheck, c.matches == false { return c.refusal }
        if printerId == nil { return "Choose a printer first." }
        if presetsLoad == .loading { return "Looking up this printer's presets…" }
        if case .failed(let why) = presetsLoad { return why }
        if presets?.hasNoProfiles == true { return noProfilesText }
        if machine == nil || process == nil || filament == nil { return "Choose a machine, a print profile and a filament." }
        if let why = traysReason { return why }
        return nil
    }

    var noProfilesText: String {
        "OrcaSlicer has no profiles for \(printer?.name ?? "this printer"), so it cannot be sliced from here. Choose another printer."
    }

    var displayName: String { (modelName as NSString).deletingPathExtension }

    // MARK: Start

    func start() async {
        guard stage == .checking else { return }
        guard let hub = hubProvider() else {
            stage = .blocked(.init(title: "Not connected", message: "Connect a hub in Settings first. Slicing happens on your Mac."))
            return
        }
        printers = printersProvider()
        if printers.isEmpty {
            stage = .blocked(.init(title: "No printer yet",
                                   message: "OrcaSlicer slices for one specific printer. Add a printer first, then come back."))
            return
        }
        // Which OrcaSlicer the Mac has, and whether the 2.5 preview is on: asked beside the settings list, never in front of it, so
        // a slow version read (the route waits for it) holds up nothing on screen.
        // Asked for the printer the screen will open on, so the H3C's own `can_mix` (Bambu Studio's) is the first answer.
        let opening = (printers.first { $0.id == preferredPrinter } ?? printers.first)?.id
        versionAskedFor = opening
        versionTask = Task { [weak self] in await self?.loadVersion(printerId: opening) }
        // Can the Mac slice at all? The settings list is what every other screen here is built from, so asking for it
        // answers the question for real, and it is kept for the settings screen. A hub that cannot says why, in its words.
        schemaLoad = .loading
        do {
            schema = try await hub.slicerSchema()
            schemaLoad = .ready
        } catch HubError.notFound {
            schemaLoad = .failed("This hub does not have the slicer yet.")
            stage = .blocked(.init(title: "Your Mac can't slice yet",
                                   message: "This hub does not have the slicer. Update the PrinterPilot hub on your Mac, then try again."))
            return
        } catch let f as SlicerFailure {
            schemaLoad = .failed(f.message)
            stage = .blocked(.init(title: "Your Mac can't slice yet", message: f.message))
            return
        } catch {
            schemaLoad = .failed(HubStore.describe(error))
            stage = .blocked(.init(title: "Can't reach the hub", message: HubStore.describe(error)))
            return
        }
        stage = .setup
        let first = printers.first { $0.id == preferredPrinter } ?? printers.first
        if let first { await choosePrinter(first.id) }
    }

    /// Load the schema again after it failed to arrive (a relay that refused the size, a hub that was busy).
    func retry() async {
        stage = .checking
        schema = nil
        await start()
    }

    // MARK: Choosing

    func choosePrinter(_ id: String) async {
        guard let hub = hubProvider() else { return }
        // A mix names this printer's heads; on another printer it would mean other colours, so it goes with the printer.
        if printerId != id { setMix(nil, estimate: nil, predicted: nil) }
        printerId = id
        // Whether THIS printer can mix (the H3C mixes with Bambu Studio): asked again when the printer changes, beside the rest.
        if versionAskedFor != id {
            versionTask?.cancel()
            versionAskedFor = id
            versionTask = Task { [weak self] in await self?.loadVersion(printerId: id) }
        }
        presets = nil
        machine = nil; process = nil; filament = nil
        preset = nil; valuesLoad = .idle
        loadedTrays = []; trayPicks = []; traysLoad = .idle
        presetsLoad = .loading
        do {
            let p = try await hub.slicerPresets(printerId: id)
            guard printerId == id else { return }          // the customer chose another printer meanwhile
            presets = p
            presetsLoad = .ready
            if !p.hasNoProfiles {
                if let seed, seed.printerId == id, p.machine.contains(where: { $0.name == seed.machine }) {
                    machine = seed.machine; process = seed.process; filament = seed.filaments.first
                    filamentList = seed.filaments
                } else {
                    machine = Self.defaultMachine(p.machine)
                    process = Self.defaultProcess(p.process, machine: machine)
                    filament = Self.defaultFilament(p.filament)
                    filamentList = []
                }
            }
            Task { await self.loadMyPresets() }
            if p.slicesWithTrays { await loadTrays(printerId: id) }
            await reloadValues()
            if let seed, seed.printerId == id, machine == seed.machine, !seededOnce {
                seededOnce = true
                for o in seed.overrides { overrides.set(o.key, to: o.value, preset: preset?.base(o.key)) }
                openedWith = overrides.values
            }
        } catch let e {
            guard printerId == id else { return }
            presetsLoad = .failed(Self.words(e))
        }
    }

    /// Choosing a machine variant (a different nozzle) moves the print profile with it when the current one was made
    /// for the old variant: Orca refuses a 0.4 mm profile on a 0.6 mm nozzle ("not compatible"), and the customer
    /// should not have to know that to get a slice.
    func choose(machine name: String) async {
        machine = name
        if let list = presets?.process, let current = process, !Self.fits(current, machine: name),
           let better = Self.defaultProcess(list, machine: name) {
            process = better
        }
        await reloadValues()
    }
    func choose(process name: String) async { process = name; await reloadValues() }
    func choose(filament name: String) async { filament = name; filamentList = []; await reloadValues() }

    static func defaultMachine(_ list: [SlicerPresetEntry]) -> String? {
        (list.first { $0.variant == "0.4" } ?? list.first)?.name
    }

    /// "(0.4 nozzle)" from "Snapmaker U1 (0.4 nozzle)"; nil when the machine's name carries no such tag. Orca names a
    /// print profile for the machine it was made for, "... @Snapmaker U1 (0.4 nozzle)", so the tag says which fit.
    nonisolated static func machineTag(_ machine: String?) -> String? {
        guard let m = machine, let open = m.lastIndex(of: "("), let close = m.lastIndex(of: ")"), open < close else { return nil }
        return String(m[open...close])
    }
    /// A preset whose name carries the machine's tag was made for it. With no tag to go on, everything fits.
    nonisolated static func fits(_ preset: String, machine: String?) -> Bool {
        guard let tag = machineTag(machine) else { return true }
        return preset.contains(tag)
    }

    static func defaultProcess(_ list: [SlicerPresetEntry], machine: String? = nil) -> String? {
        let made = list.filter { fits($0.name, machine: machine) }
        let pool = made.isEmpty ? list : made
        let ok = pool.filter { $0.compatibility == .yes }
        return (ok.first { $0.name.contains("0.20") && $0.name.contains("Standard") } ?? ok.first { $0.name.contains("0.20") }
                ?? ok.first ?? pool.first)?.name
    }
    static func defaultFilament(_ list: [SlicerPresetEntry]) -> String? {
        let ok = list.filter { $0.compatibility == .yes }
        return (ok.first { $0.name.hasPrefix("Generic PLA") } ?? ok.first { $0.name.contains("PLA") } ?? ok.first ?? list.first)?.name
    }

    /// What the chosen presets hold. Changed whenever a choice changes, because the answer is per combination.
    func reloadValues() async {
        valuesTask?.cancel()
        guard let hub = hubProvider(), let pid = printerId, let m = machine, let p = process, let f = filament else {
            preset = nil; valuesLoad = .idle; return
        }
        valuesLoad = .loading
        hubCannotSayValues = false
        do {
            let v = try await hub.slicerPresetValues(printerId: pid, machine: m, process: p, filament: f)
            guard (machine, process, filament) == (m, p, f), printerId == pid else { return }
            preset = v
            valuesLoad = .ready
            let dropped = overrides.reconcile(with: v)
            droppedNote = dropped.isEmpty ? nil : Self.droppedText(dropped, schema: schema)
        } catch HubError.notFound {
            preset = nil
            hubCannotSayValues = true
            valuesLoad = .ready
        } catch let e {
            guard (machine, process, filament) == (m, p, f) else { return }
            preset = nil
            valuesLoad = .failed(Self.words(e))
        }
    }

    nonisolated static func droppedText(_ keys: [String], schema: SlicerSchema?) -> String {
        let names = keys.prefix(4).map { schema?.keys[$0]?.title ?? $0 }
        let more = keys.count > 4 ? " and \(keys.count - 4) more" : ""
        return "These changes were dropped because the printer, print or filament you chose now doesn't use them: \(names.joined(separator: ", "))\(more)."
    }

    // MARK: My presets (PLAN B3)

    /// His own saved presets for the chosen printer, most recently changed first.
    @Published private(set) var myPresets: [MyPreset] = []
    @Published private(set) var myPresetsLoad: Load = .idle
    /// What the last save, apply, rename or delete did, or why it could not, in one sentence.
    @Published private(set) var myPresetNote: String?
    @Published private(set) var myPresetBusy = false

    /// The preset the screen shows exactly now (same presets, same changes), for the tick on its row.
    var myPresetInUse: MyPreset? {
        myPresets.first { MyPresetRules.isInUse($0, machine: machine, process: process, filament: filament, overrides: overrides.values) }
    }

    /// Why "Save as a preset" cannot be used now, or nil.
    var cannotSavePresetReason: String? {
        if printerId == nil { return "Choose a printer first." }
        if overrides.isEmpty { return "Change a setting first. A preset keeps your changes on top of the printer's own profile." }
        if myPresetsLoad != .ready { return myPresetsUnavailable ?? "Looking up your presets…" }
        return nil
    }

    /// Words for a hub that cannot keep presets (older than the route) or did not answer.
    var myPresetsUnavailable: String? {
        if case .failed(let why) = myPresetsLoad { return why }
        return nil
    }

    func loadMyPresets() async {
        guard let hub = hubProvider(), let pid = printerId else { myPresets = []; myPresetsLoad = .idle; return }
        myPresetsLoad = .loading
        do {
            let list = try await hub.myPresets(printerId: pid)
            guard printerId == pid else { return }
            myPresets = list
            myPresetsLoad = .ready
        } catch HubError.notFound {
            guard printerId == pid else { return }
            myPresets = []
            myPresetsLoad = .failed("Your Mac's hub is too old to keep presets. Update the PrinterPilot hub on your Mac.")
        } catch {
            guard printerId == pid else { return }
            myPresetsLoad = .failed(Self.words(error))
        }
    }

    /// What a new preset saves: the presets chosen now and his changes on top of them.
    func myPresetDraft(name: String) -> MyPresetDraft? {
        guard let pid = printerId else { return nil }
        let vendor = presets?.machine.first { $0.name == machine }?.vendor
        let filaments = hasFilamentList ? filamentList : (filament.map { [$0] } ?? [])
        return MyPresetDraft(name: MyPresetRules.clean(name), printer: pid, vendor: vendor, machine: machine, process: process,
                             filament: filaments, overrides: overrides.values)
    }

    /// Save the changes on screen as a named preset for this printer. Returns false (with `myPresetNote`) when it could not.
    @discardableResult
    func saveMyPreset(name: String) async -> Bool {
        guard cannotSavePresetReason == nil, let pid = printerId, let hub = hubProvider() else { return false }
        if let why = MyPresetRules.problem(name: name, printer: pid, existing: myPresets) { myPresetNote = why; return false }
        guard let draft = myPresetDraft(name: name) else { return false }
        myPresetBusy = true; defer { myPresetBusy = false }
        do {
            let p = try await hub.createMyPreset(draft)
            myPresets.removeAll { $0.id == p.id }
            myPresets.insert(p, at: 0)
            myPresetNote = "Saved \u{201C}\(p.name)\u{201D} with \(p.overrides.count == 1 ? "1 change" : "\(p.overrides.count) changes")."
            return true
        } catch {
            myPresetNote = Self.words(error)
            return false
        }
    }

    /// Put a saved preset on screen: its print profile, printer and filament where this printer has them, then its changes
    /// in place of the ones on screen. What does not fit the chosen presets is said, never silently kept or dropped.
    func applyMyPreset(_ p: MyPreset) async {
        myPresetBusy = true; defer { myPresetBusy = false }
        var notes: [String] = []
        if let m = p.machine, m != machine {
            if presets?.machine.contains(where: { $0.name == m }) == true { await choose(machine: m) }
            else { notes.append("The printer profile \u{201C}\(m)\u{201D} is not on this printer's list, so the current one is kept.") }
        }
        if let pr = p.process, pr != process {
            if presets?.process.contains(where: { $0.name == pr }) == true { await choose(process: pr) }
            else { notes.append("The print profile \u{201C}\(pr)\u{201D} is not on this printer's list, so the current one is kept.") }
        }
        if !hasFilamentList, p.filament.count == 1, p.filament[0] != filament {
            if presets?.filament.contains(where: { $0.name == p.filament[0] }) == true { await choose(filament: p.filament[0]) }
            else { notes.append("The filament \u{201C}\(p.filament[0])\u{201D} is not on this printer's list, so the current one is kept.") }
        }
        overrides.resetAll()
        for (k, v) in p.overrides { overrides.set(k, to: v, preset: preset?.base(k)) }
        if let v = preset {
            let dropped = overrides.reconcile(with: v)
            if !dropped.isEmpty { notes.append(Self.droppedText(dropped, schema: schema)) }
        }
        let n = overrides.count
        myPresetNote = (["Using \u{201C}\(p.name)\u{201D}: \(n == 1 ? "1 change" : "\(n) changes") on top of the profile."] + notes)
            .joined(separator: " ")
    }

    func renameMyPreset(_ p: MyPreset, to name: String) async {
        guard let hub = hubProvider() else { return }
        if let why = MyPresetRules.problem(name: name, printer: p.printer, existing: myPresets, except: p.id) { myPresetNote = why; return }
        myPresetBusy = true; defer { myPresetBusy = false }
        do {
            let new = try await hub.updateMyPreset(id: p.id, MyPresetDraft(name: MyPresetRules.clean(name)))
            if let i = myPresets.firstIndex(where: { $0.id == p.id }) { myPresets[i] = new }
            myPresetNote = "Renamed to \u{201C}\(new.name)\u{201D}."
        } catch { myPresetNote = Self.words(error) }
    }

    /// Replace what a preset holds with the presets and changes on screen now.
    func updateMyPresetFromScreen(_ p: MyPreset) async {
        guard let hub = hubProvider(), var draft = myPresetDraft(name: p.name) else { return }
        draft.name = nil; draft.printer = nil
        myPresetBusy = true; defer { myPresetBusy = false }
        do {
            let new = try await hub.updateMyPreset(id: p.id, draft)
            myPresets.removeAll { $0.id == p.id }
            myPresets.insert(new, at: 0)
            myPresetNote = "\u{201C}\(new.name)\u{201D} now holds the \(new.overrides.count == 1 ? "1 change" : "\(new.overrides.count) changes") on screen."
        } catch { myPresetNote = Self.words(error) }
    }

    func deleteMyPreset(_ p: MyPreset) async {
        guard let hub = hubProvider() else { return }
        myPresetBusy = true; defer { myPresetBusy = false }
        do {
            try await hub.deleteMyPreset(id: p.id)
            myPresets.removeAll { $0.id == p.id }
            myPresetNote = "Deleted \u{201C}\(p.name)\u{201D}. The settings on screen are not changed."
        } catch { myPresetNote = Self.words(error) }
    }

    // MARK: Settings

    func setOverride(_ key: String, to value: SettingValue) {
        overrides.set(key, to: value, preset: preset?.base(key))
    }
    func resetOverride(_ key: String) { overrides.reset(key) }
    func resetAllOverrides() { overrides.resetAll() }

    // MARK: Ask the assistant

    /// What the assistant did, kept on screen until the customer undoes it or starts over. Nothing in here is applied
    /// silently: `applied` is what is now in "only what I changed", `held` is what was NOT applied and why, and
    /// `leftOut` is what the customer chose not to apply.
    struct AskOutcome: Equatable {
        var request: String
        var message: String
        var applied: [AskedChange]
        var held: [HeldChange]
        var leftOut: [String]
        var refused: [SlicerFailure.Rejected]
    }
    @Published private(set) var askOutcome: AskOutcome?
    @Published private(set) var askWorking = false
    @Published private(set) var askProblem: String?
    /// Said after an undo, because the slice on screen no longer matches the settings.
    @Published private(set) var askNote: String?

    private enum Prior: Equatable { case nothing, value(SettingValue) }
    /// What each setting the assistant touched was BEFORE it did (the customer's own change, or nothing), so undo puts it
    /// back exactly. Only the first value seen is kept: a second ask must not make the undo go back to the first ask's result.
    private var askSnapshot: [String: Prior] = [:]
    private var presetsBeforeAsk: (machine: String?, process: String?, filament: String?)?
    private var overridesBeforePresets: [String: SettingValue]?

    var canAsk: Bool { cannotSliceReason == nil && !askWorking && stage == .setup }

    private func remember(_ keys: [String]) {
        for k in keys where askSnapshot[k] == nil {
            askSnapshot[k] = overrides.value(for: k).map { .value($0) } ?? .nothing
        }
    }

    /// Put an assistant change into the customer's own list (the one "Only what I changed" shows). It lands as the value
    /// the hub reported, so the settings screen, a later slice and the undo all agree with the change list.
    private func adopt(_ changes: [AskedChange]) {
        let settings = changes.filter { !$0.isPreset }
        remember(settings.map(\.key))
        for c in settings { overrides.set(c.key, to: c.to, preset: preset?.base(c.key)) }
    }

    func ask(_ text: String) async {
        let said = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !said.isEmpty, canAsk, let hub = hubProvider(), let pid = printerId,
              let m = machine, let p = process, let f = filament else { return }
        askProblem = nil; askNote = nil; askWorking = true
        defer { askWorking = false }
        let vendor = presets?.machine.first { $0.name == m }?.vendor
        var req = SliceRequest(modelPath: modelPath, printerId: pid, vendor: vendor, machine: m, process: p, filament: f,
                               overrides: overrides.values)
        req.plate = sendablePlate
        req.objects = sendableObjects
        req.paint = paintStrokes
        sentPlate = req.plate.plate
        req.askText = said
        req.trays = sendableTrays
        carryMix(&req, filament: f)
        do {
            let a = try await hub.askSlice(req)
            await absorb(a, said: said)
        } catch let f as SlicerFailure {
            askProblem = f.message
        } catch HubError.notFound {
            askProblem = "This hub can't take an ask yet. Update the PrinterPilot hub on your Mac."
        } catch {
            askProblem = Self.words(error)
        }
    }

    private func absorb(_ a: AskSliceAnswer, said: String) async {
        // A preset switch re-checks every one of the customer's own changes against the new preset and DROPS the ones it
        // no longer needs (`SlicerOverrides.reconcile`), including a value that now equals the preset's. The assistant
        // caused that, so undo has to give them back: keep what he had before the switch.
        if !a.presets.isEmpty, presetsBeforeAsk == nil {
            presetsBeforeAsk = (machine, process, filament)
            overridesBeforePresets = overrides.values
        }
        // A preset first (it reloads what the settings hold), then the settings on top of it.
        if let n = a.presets["machine"] { await choose(machine: n) }
        if let n = a.presets["process"] { await choose(process: n) }
        if let n = a.presets["filament"] { await choose(filament: n) }
        adopt(a.changes)
        let kept = (askOutcome?.applied ?? []).filter { old in !a.changes.contains { $0.key == old.key } }
        let held = a.held + (askOutcome?.held ?? []).filter { old in
            !a.held.contains { $0.key == old.key } && !a.changes.contains { $0.key == old.key }
        }
        askOutcome = AskOutcome(request: said, message: a.message, applied: kept + a.changes, held: held,
                                leftOut: askOutcome?.leftOut ?? [], refused: a.refused)
        if a.started, let j = a.job { begin(j) }
    }

    private func begin(_ j: SlicerJob) {
        problem = nil
        job = j; plan = nil; planNote = nil; queueAdd = .idle
        stage = .slicing
        follow(j.id)
    }

    /// The ONE TAP that applies a held change. It sends the hub's own `confirm` pair back unchanged, with the change as a
    /// proposal; the hub refuses a proposal whose exact value was not confirmed, so this cannot cover a different value.
    func apply(held h: HeldChange) async {
        guard let hub = hubProvider(), let pid = printerId, let m = machine, let p = process, let f = filament,
              !askWorking else { return }
        askProblem = nil; askNote = nil; askWorking = true
        defer { askWorking = false }
        let vendor = presets?.machine.first { $0.name == m }?.vendor
        var req = SliceRequest(modelPath: modelPath, printerId: pid, vendor: vendor, machine: m, process: p, filament: f,
                               overrides: overrides.values)
        req.plate = sendablePlate
        req.objects = sendableObjects
        req.paint = paintStrokes
        sentPlate = req.plate.plate
        req.proposals = [h.edit]
        req.confirmed = [h.confirm]
        req.trays = sendableTrays
        carryMix(&req, filament: f)
        do {
            let j = try await hub.startSlice(req)
            let change = AskedChange(key: h.key, label: h.label, from: overrides.value(for: h.key), to: .one(h.value),
                                     sentence: h.sentence, isPreset: false, diff: h.diff)
            adopt([change])
            if var o = askOutcome {
                o.held.removeAll { $0.key == h.key }
                o.applied.append(change)
                askOutcome = o
            }
            begin(j)
        } catch let f as SlicerFailure {
            askProblem = f.message
        } catch {
            askProblem = Self.words(error)
        }
    }

    /// Declining a held change. It stays on screen as "left out", so it never just disappears.
    func leaveOut(held h: HeldChange) {
        guard var o = askOutcome else { return }
        o.held.removeAll { $0.key == h.key }
        o.leftOut.append("\(h.label): \(h.sentence)")
        askOutcome = o
    }

    /// Put every setting the assistant touched back to what it was, and the presets too. Nothing else changes.
    func undoAsk() async {
        // Presets FIRST: a value is only kept as an override when it differs from the preset it sits on, so the customer's
        // own value must be put back against the preset it was made on, not the one the assistant switched to.
        if let was = presetsBeforeAsk {
            presetsBeforeAsk = nil
            if let n = was.machine, n != machine { await choose(machine: n) }
            if let n = was.process, n != process { await choose(process: n) }
            if let n = was.filament, n != filament { await choose(filament: n) }
        }
        for (k, prior) in askSnapshot {
            switch prior {
            case .nothing: overrides.reset(k)
            case .value(let v): overrides.set(k, to: v, preset: preset?.base(k))
            }
        }
        askSnapshot = [:]
        if let saved = overridesBeforePresets {
            overridesBeforePresets = nil
            for (k, v) in saved { overrides.set(k, to: v, preset: preset?.base(k)) }
        }
        askOutcome = nil
        askNote = stage == .done ? "Put back. The slice on screen still has the assistant's changes; slice again to see it as it was." : "Put back."
    }

    // MARK: The OrcaSlicer version check and the 2.5 preview (hub)

    /// Is the Mac's OrcaSlicer the version the settings list is for. nil until the hub answers, and from a hub too old to say.
    @Published private(set) var orcaCheck: OrcaVersionCheck?
    /// The OrcaSlicer 2.5 preview, when the hub reports it. Off (or nil) offers no 2.5 list, no Compare and no mixing.
    @Published private(set) var orcaPreview: OrcaPreviewInfo?
    /// Whether the hub can mix colours (`can_mix` on the version answer). nil = unknown (an older hub, or no answer): no Mix row.
    @Published private(set) var mixAvailability: MixAvailability?
    /// Whether the hub can compare a slice on two OrcaSlicers (`can_compare` on the version answer). nil = unknown (an older hub): no row.
    @Published private(set) var compareAvailability: CompareAvailability?
    private var versionTask: Task<Void, Never>?
    /// The printer the last version question was for (nil = the hub-wide answer).
    private var versionAskedFor: String?

    /// `printerId`: ask whether THAT printer can mix (`?printer=<id>`). A hub that does not know it (404) is asked again without.
    func loadVersion(printerId pid: String? = nil) async {
        guard let hub = hubProvider() else { return }
        do {
            let v: SlicerVersionInfo
            do {
                v = try await hub.slicerVersion(printerId: pid)
            } catch let e where pid != nil && Self.isUnknownRoute(e) {
                v = try await hub.slicerVersion()
            }
            // An answer for a printer no longer chosen is dropped: the newer question's answer is the one that counts.
            guard pid == nil || printerId == nil || printerId == pid else { return }
            orcaCheck = v.versionCheck
            orcaPreview = v.preview
            mixAvailability = v.mixAvailability
            compareAvailability = v.compareAvailability
        } catch {
            // An older hub (404) or no answer: nothing is said and nothing is offered. The hub still checks at slice time and
            // its refusal is shown in its own words if it comes.
            if HubError.isCancellation(error) { return }
        }
    }

    /// A 404: no such route on an older hub, or "No such printer." from a hub that does not know the printer asked about.
    nonisolated static func isUnknownRoute(_ e: Error) -> Bool {
        if case HubError.notFound = e { return true }
        return (e as? SlicerFailure)?.status == 404
    }

    /// Test seam: wait for the version answer `start` asked for.
    func waitForVersion() async { await versionTask?.value }

    /// The 2.5 preview is on and can slice: Compare and the 2.5 settings list are offered.
    var previewOn: Bool { orcaPreview?.on == true }

    /// "OrcaSlicer 2.5" for buttons.
    var previewName: String { "OrcaSlicer \(orcaPreview?.shortVersion ?? "2.5")" }

    /// The Compare row is offered: the hub sent `can_compare` (true or false). Not tied to the retired preview.
    var offersCompare: Bool { compareAvailability != nil }

    /// "OrcaSlicer 2.4.2": the other OrcaSlicer the hub compares with, for the buttons and the sheet.
    var compareName: String {
        compareAvailability?.name ?? compareAvailability?.with.map { "OrcaSlicer \($0)" } ?? previewName
    }

    /// The hub's note under the Compare row (presets lent to the other OrcaSlicer). Only while Compare can run: a disabled row
    /// says its reason instead.
    var compareNote: String? {
        guard let c = compareAvailability, c.available else { return nil }
        return c.note
    }

    /// The OrcaSlicer the hub slices with, for "Slices this on OrcaSlicer 2.5.1 and on ...".
    var compareHubName: String {
        "OrcaSlicer \(compareAvailability?.hubVersion ?? orcaCheck?.installed ?? "")".trimmingCharacters(in: .whitespaces)
    }

    /// Why Compare cannot be used now, or nil.
    var cannotCompareReason: String? {
        guard let c = compareAvailability else { return "This hub can't compare yet." }
        if !c.available {
            let t = c.explanation
            return t.isEmpty ? "The hub can't compare this slice." : t
        }
        if let why = cannotSliceReason { return why }
        if mix != nil { return "A comparison cannot include a mixed colour. Remove the mix to compare." }
        return nil
    }

    /// The request a comparison sends: exactly the slice on screen, without a mix.
    func compareRequest() -> SliceRequest? {
        guard cannotCompareReason == nil, let pid = printerId, let m = machine, let p = process, let f = filament else { return nil }
        let vendor = presets?.machine.first { $0.name == m }?.vendor
        var r = SliceRequest(modelPath: modelPath, printerId: pid, vendor: vendor, machine: m, process: p, filament: f,
                             filamentList: filamentList, overrides: overrides.values)
        r.plate = sendablePlate
        r.objects = sendableObjects
        r.paint = paintStrokes
        return r
    }

    // MARK: Mixing a colour (OrcaSlicer 2.5)

    /// One filament loaded in the printer, numbered as the slice numbers its filaments (head 1 first).
    struct LoadedFilament: Equatable, Identifiable {
        var number: Int
        /// nil when the printer does not say what colour is on that head: said in words, never drawn as a made-up grey.
        var hex: String?
        var name: String
        var material: String?
        /// On a printer that slices per tray (the H3C): the hub's tray number, what the slice's `trays` names. nil elsewhere.
        var tray: Int? = nil
        /// Where it is loaded: "Head 2", or the tray's own name ("AMS 1, slot 3") on a printer that slices per tray.
        var place: String = ""
        var id: Int { number }

        var placeName: String { place.isEmpty ? "Head \(number)" : place }
    }

    /// The mixed colour the next slice carries, and what it was estimated to cost when it was chosen.
    @Published private(set) var mix: MixRequest?
    @Published private(set) var mixEstimate: MixEstimate?
    /// The predicted colour of the chosen mix, for the swatch on the setup screen.
    @Published private(set) var mixPredicted: String?

    /// What the chosen printer reports loaded, head 1 first. The numbers are the printer's own heads.
    var loadedFilaments: [LoadedFilament] {
        // THE H3C: the filaments are its TRAYS (every loaded tray with a colour and a known PrintTool, in slot order, numbered
        // from 1), because a mixed slice there sends `trays` and the hub numbers the mix's components into that list.
        if needsTrays {
            return loadedTrays.sorted { $0.slot < $1.slot }
                .filter { $0.colourHex?.isEmpty == false && Self.trayUnavailable($0) == nil }
                .enumerated().map { i, t in
                    let name = [t.name, t.type].compactMap { $0 }.first { !$0.isEmpty } ?? "Tray \(t.slot)"
                    return LoadedFilament(number: i + 1, hex: t.colourHex, name: name, material: t.type, tray: t.slot,
                                          place: t.label ?? "Tray \(t.slot)")
                }
        }
        guard let p = printer else { return [] }
        return p.materials.enumerated().map { i, m in
            let hex = (m.colourHex?.isEmpty == false) ? m.colourHex : nil
            let n = (m.tool ?? Int(m.slot.value) ?? i) + 1
            let name = [m.name, m.type].compactMap { $0 }.first { !$0.isEmpty } ?? "Filament \(n)"
            return LoadedFilament(number: n, hex: hex, name: name, material: m.type)
        }
        .sorted { $0.number < $1.number }
    }

    /// Two or more loaded filaments with a colour (the Snapmaker U1 first), on the setup screen.
    private var canOfferMix: Bool { loadedFilaments.filter { $0.hex != nil }.count >= 2 && stage == .setup }

    /// Mixing works: the hub slices with OrcaSlicer 2.5. Not tied to the preview. Not while the installed OrcaSlicer is the wrong
    /// version either: the hub refuses every slice then, so a mix could not be sent (the same rule as the Mac).
    /// A printer Bambu Studio mixes for (the H3C) is not held up by the OrcaSlicer version.
    var canMix: Bool {
        mixAvailability?.available == true && (mixAvailability?.byBambuStudio == true || orcaCheck?.matches != false) && canOfferMix
    }

    /// The hub said it cannot mix right now (set back to OrcaSlicer 2.4.2, or Bambu Studio missing for the H3C): the row is shown
    /// disabled with the hub's own words.
    var mixUnavailableReason: String? {
        guard let m = mixAvailability, !m.available, canOfferMix else { return nil }
        let text = m.explanation
        if !text.isEmpty { return text }
        return m.byBambuStudio || needsTrays
            ? "Colour mixing on this printer needs Bambu Studio on the computer PrinterPilot runs on."
            : "Colour mixing needs OrcaSlicer 2.5, and this hub is not using it."
    }

    /// The slicer that mixes for the chosen printer, by name, for the sheet's words.
    var mixSlicerName: String { needsTrays ? "Bambu Studio" : "OrcaSlicer 2.5" }

    /// A loose model (STL, OBJ, STEP) on a printer that slices per tray takes ONE whole-model mix (hub: `apply_to` objects on a
    /// loose model is 422), so only the whole model is offered.
    var mixWholeModelOnly: Bool { needsTrays && (modelPath as NSString).pathExtension.lowercased() != "3mf" }

    func setMix(_ m: MixRequest?, estimate: MixEstimate?, predicted: String?) {
        mix = m
        mixEstimate = m == nil ? nil : estimate
        mixPredicted = m == nil ? nil : predicted
    }

    /// THE CHOSEN MIXED COLOUR GOES WITH EVERY SLICE THIS SCREEN STARTS: "Slice it", an ask ("make it stronger"), and applying a
    /// change the assistant held. An ask is an ordinary slice on the hub (`slicer/service.py` `ask` passes the body through), so a
    /// mix left off it was a slice WITHOUT the colour the customer chose, with nothing said. (Found on the Mac.) A mix is an
    /// ordinary slice; the hub also slices it without the mix so the result can say what mixing really added.
    // MARK: Trays (a Bambu Studio printer: the H3C, HUB-API-EXTENSIONS §8b)
    //
    // DETECTED FROM THE PRESETS ANSWER (`engine == "bambu_studio"`), not from the printer's model or its `tools[]`: the
    // presets answer is the hub's own routing decision for this printer's slices, so the app asks for trays exactly when
    // the hub will slice with Bambu Studio, and never for an Orca printer.

    /// The reels loaded on the chosen printer now, from `GET /trays`. Empty unless the printer slices with trays.
    @Published private(set) var loadedTrays: [LoadedTray] = []
    @Published private(set) var traysLoad: Load = .idle
    /// The tray slot chosen for each colour of the slice, in colour order. nil = not chosen yet.
    @Published private(set) var trayPicks: [Int?] = []

    var needsTrays: Bool { presets?.slicesWithTrays == true }

    /// How many colours the slice uses: the filament list it already carries, at least one.
    var trayColourCount: Int { max(filamentList.count, 1) }

    /// The `trays` the slice sends: only for a tray-sliced printer, and only once every colour has one.
    var sendableTrays: [Int]? {
        guard needsTrays else { return nil }
        let picks = (0..<trayColourCount).compactMap { trayPick(forColour: $0) }
        return picks.count == trayColourCount ? picks : nil
    }

    /// The tray chosen for colour `i` (0-based), or nil. Safe if the colour count changed since the trays were read.
    func trayPick(forColour i: Int) -> Int? { i >= 0 && i < trayPicks.count ? trayPicks[i] : nil }

    /// Why the trays stop the slice, or nil. One line; the hub would refuse a slice without them anyway.
    var traysReason: String? {
        guard needsTrays else { return nil }
        switch traysLoad {
        case .idle, .loading: return "Reading the trays loaded on \(printer?.name ?? "this printer")…"
        case .failed: return "Couldn't read which reels are loaded on \(printer?.name ?? "this printer"), so it can't be sliced for them yet. Check it is on and connected."
        case .ready:
            if loadedTrays.isEmpty { return "No reels are loaded in \(printer?.name ?? "this printer")'s AMS. Load one, then try again." }
            return sendableTrays == nil ? "Choose a tray for every colour." : nil
        }
    }

    /// Why a tray cannot take a colour of this slice, or nil. The hub refuses a tray whose PrintTool it was not told.
    nonisolated static func trayUnavailable(_ t: LoadedTray) -> String? {
        t.tool == nil ? "The printer didn't say which PrintTool this tray feeds." : nil
    }

    func chooseTray(_ slot: Int?, forColour i: Int) {
        guard needsTrays, i >= 0, i < trayColourCount else { return }
        if trayPicks.count < trayColourCount { trayPicks += Array(repeating: nil, count: trayColourCount - trayPicks.count) }
        if let slot, let t = loadedTrays.first(where: { $0.slot == slot }), Self.trayUnavailable(t) != nil { return }
        trayPicks[i] = slot
    }

    func loadTrays(printerId id: String) async {
        guard let hub = hubProvider() else { return }
        traysLoad = .loading
        do {
            let trays = try await hub.printerTrays(printerId: id)
            guard printerId == id else { return }
            loadedTrays = trays
            // Colour i starts on the i-th usable loaded tray when there is one; the customer can change any of them.
            let usable = trays.filter { Self.trayUnavailable($0) == nil }
            trayPicks = (0..<trayColourCount).map { $0 < usable.count ? usable[$0].slot : nil }
            traysLoad = .ready
        } catch {
            guard printerId == id else { return }
            loadedTrays = []
            trayPicks = []
            traysLoad = .failed(Self.words(error))
        }
    }

    func carryMix(_ request: inout SliceRequest, filament f: String) {
        guard let mix else { return }
        request.mix = [mix]
        request.mixCompare = true
        if needsTrays {
            // THE H3C: every loaded tray with a colour, in slot order (the mix's components number into it), replacing the one
            // tray per colour the Trays picker chose. No filament list: the hub picks each tray's profile from its reel.
            request.trays = loadedFilaments.compactMap(\.tray)
            return
        }
        request.filamentList = mixFilamentList(f)
    }

    /// The filaments a mixing slice names: one per head up to the highest one mixed, in head order. Each loaded head uses the
    /// chosen filament profile (a mix must be one material, and the profile is how Orca knows it). A colour-mapped file keeps
    /// its own list.
    func mixFilamentList(_ f: String) -> [String] {
        if hasFilamentList { return filamentList }
        let top = max(loadedFilaments.map(\.number).max() ?? 1, mix?.components.max() ?? 1)
        return Array(repeating: f, count: top)
    }

    // MARK: Slice

    /// True from the Slice tap until the hub has answered it. A second `slice()` while this is true does nothing (review B6: two
    /// quick taps used to start two slices, because the first one's request was still in flight).
    @Published private(set) var startingSlice = false

    func slice() async {
        // A slice already running is never started again: the model page's button turns into "Cancel slicing", and this guard
        // makes a second tap that arrives before the screen redraws a no-op too.
        guard !startingSlice, stage != .slicing, cannotSliceReason == nil, let hub = hubProvider(), let pid = printerId,
              let m = machine, let p = process, let f = filament else { return }
        startingSlice = true
        defer { startingSlice = false }
        problem = nil
        job = nil; plan = nil; planNote = nil; queueAdd = .idle
        let vendor = presets?.machine.first { $0.name == m }?.vendor
        var request = SliceRequest(modelPath: modelPath, printerId: pid, vendor: vendor, machine: m, process: p,
                                   filament: f, filamentList: filamentList, overrides: overrides.values)
        request.plate = sendablePlate
        request.objects = sendableObjects
        request.paint = paintStrokes
        request.trays = sendableTrays
        carryMix(&request, filament: f)
        sentPlate = request.plate.plate
        do {
            let j = try await hub.startSlice(request)
            job = j
            stage = .slicing
            follow(j.id)
        } catch let f as SlicerFailure {
            // A setting outside what the printer takes is refused by the hub before Orca runs. That is a failed slice that
            // names its setting (docs/ACTIONS.md user.prep.failed-slice-names-setting): the failed card with "Open that
            // setting", never a bare line.
            if let refused = SliceFailureDetail.refused(f) { stage = .failed(refused) } else { problem = f.message }
        } catch HubError.notFound {
            problem = "This hub can't slice yet. Update the PrinterPilot hub on your Mac."
        } catch let e {
            problem = Self.words(e)
        }
    }

    // MARK: One object's own settings and height ranges (PLAN C2)

    /// The objects in the model, as the hub listed them (read-only), and what the customer changed on each.
    @Published private(set) var objectList: SliceObjects?
    @Published private(set) var objectsLoad: Load = .idle
    @Published private(set) var objectEdits: [Int: ObjectEdit] = [:]

    /// What he changed on one object: settings laid over what the file carries (`nil` removes one the file carries), and,
    /// once he touches them, the whole set of height ranges it should have.
    struct ObjectEdit: Equatable {
        var overrides: [String: SettingValue?] = [:]
        var ranges: [HeightRange]?
        var isEmpty: Bool { overrides.isEmpty && ranges == nil }
    }

    /// Bumped whenever the plate or the model changes, so a list still on its way for the old one is thrown away.
    private var objectsGeneration = 0

    /// Object ids belong to ONE plate of ONE file: an edit kept across a change could land on a different object. Drop the
    /// edits and the list, and ask the hub again if the customer had already opened the Objects screen.
    private func objectsContextChanged() {
        objectsGeneration += 1
        let hadLoaded = objectsLoad != .idle
        objectEdits = [:]
        // A mix on chosen objects names objects of the old file or plate; a mix on the whole model still means the same thing.
        if case .objects? = mix?.applyTo { setMix(nil, estimate: nil, predicted: nil) }
        objectList = nil
        objectsLoad = .idle
        // Painting is in the frame of ONE file: a different model (or plate) would put it somewhere else.
        paintStrokes = []
        paintPreview = nil
        if hadLoaded { Task { [weak self] in await self?.loadObjects() } }
    }

    func loadObjects() async {
        guard let hub = hubProvider() else { return }
        if objectsLoad == .loading { return }
        objectsLoad = .loading
        let generation = objectsGeneration
        do {
            let plate = sendablePlate.plate
            let list = try await hub.sliceObjects(modelPath: modelPath, plate: plate > 0 ? plate : nil, presets: nil)
            guard generation == objectsGeneration else { return }
            objectList = list
            objectsLoad = .ready
        } catch HubError.notFound {
            guard generation == objectsGeneration else { return }
            objectsLoad = .failed("Your Mac's hub is too old to give one object its own settings. Update the PrinterPilot hub on your Mac.")
        } catch {
            guard generation == objectsGeneration else { return }
            objectsLoad = .failed(Self.words(error))
        }
    }

    func object(_ id: Int) -> SliceObject? { objectList?.objects.first { $0.id == id } }

    /// The settings an object will slice with of its own: what the file carries, with his changes on top.
    func objectOverrides(_ id: Int) -> [String: SettingValue] {
        var out = object(id)?.overrides ?? [:]
        for (k, v) in objectEdits[id]?.overrides ?? [:] { out[k] = v }
        return out
    }

    func objectRanges(_ id: Int) -> [HeightRange] { objectEdits[id]?.ranges ?? object(id)?.ranges ?? [] }

    func setObjectSetting(_ id: Int, _ key: String, to value: SettingValue) {
        var e = objectEdits[id] ?? ObjectEdit()
        if object(id)?.overrides[key] == value { e.overrides[key] = nil } else { e.overrides[key] = .some(value) }
        store(e, for: id)
    }

    /// Back to the print's own value for this object: his change dropped, and a setting the file carried removed.
    func clearObjectSetting(_ id: Int, _ key: String) {
        var e = objectEdits[id] ?? ObjectEdit()
        if object(id)?.overrides[key] != nil { e.overrides[key] = .some(nil) } else { e.overrides[key] = nil }
        store(e, for: id)
    }

    func addRange(_ id: Int, from: Double, to: Double) -> String? {
        let ranges = objectRanges(id)
        if let why = ObjectSettingRules.rangeProblem(from: from, to: to, existing: ranges, height: objectHeight(id)) { return why }
        var e = objectEdits[id] ?? ObjectEdit()
        e.ranges = (ranges + [HeightRange(fromMm: from, toMm: to, overrides: [:])]).sorted { $0.fromMm < $1.fromMm }
        store(e, for: id)
        return nil
    }

    func removeRange(_ id: Int, _ range: UUID) {
        var e = objectEdits[id] ?? ObjectEdit()
        e.ranges = objectRanges(id).filter { $0.id != range }
        store(e, for: id)
    }

    func setRangeSetting(_ id: Int, _ range: UUID, _ key: String, to value: SettingValue?) {
        var e = objectEdits[id] ?? ObjectEdit()
        var ranges = objectRanges(id)
        guard let i = ranges.firstIndex(where: { $0.id == range }) else { return }
        ranges[i].overrides[key] = value
        e.ranges = ranges
        store(e, for: id)
    }

    /// Everything he changed on this object, undone: it slices as the file says again.
    func resetObject(_ id: Int) { objectEdits[id] = nil }

    private func store(_ e: ObjectEdit, for id: Int) {
        // Ranges edited back to exactly what the file had are no change.
        var e = e
        if let r = e.ranges, r == (object(id)?.ranges ?? []) { e.ranges = nil }
        objectEdits[id] = e.isEmpty ? nil : e
    }

    /// The object's height, when the hub knows it (an STL); nil for a 3MF, where the hub checks.
    func objectHeight(_ id: Int) -> Double? { object(id)?.sizeMm.flatMap { $0.count == 3 ? $0[2] : nil } }

    /// What a slice sends: only objects he changed; nothing at all when he changed none, so the slice is as before.
    var sendableObjects: [SliceObjectRequest] {
        objectEdits.keys.sorted().compactMap { id in
            guard let e = objectEdits[id], !e.isEmpty else { return nil }
            return SliceObjectRequest(id: id, overrides: e.overrides, ranges: e.ranges)
        }
    }

    var objectChangeCount: Int { objectEdits.count }

    // MARK: Painting on the model (PLAN C3)

    /// Every stroke he painted, in painting order, in plate millimetres. Empty: no `paint` key is sent, the slice is as before.
    /// Nothing is sliced when he paints; the strokes go with the next slice he asks for.
    @Published private(set) var paintStrokes: [PaintStroke] = []

    func setPaint(_ strokes: [PaintStroke]) { if strokes != paintStrokes { paintStrokes = strokes } }

    /// What the hub can paint, from the objects reply; nil (an older hub) offers no painting.
    var paintCapabilities: PaintCapabilities? { objectList?.paint }

    /// "2 support strokes, 1 seam stroke, 3 colour strokes", for the Objects row.
    var paintSummary: String? {
        guard !paintStrokes.isEmpty else { return nil }
        let parts = PaintKind.allCases.compactMap { k -> String? in
            let n = paintStrokes.filter { $0.kind == k }.count
            return n > 0 ? PaintWords.strokes(n, k) : nil
        }
        return "Painted: " + parts.joined(separator: ", ")
    }

    /// The colour brush's filaments for THIS slice (C3b): numbered as Orca numbers them, each with its colour in words. nil
    /// until the paint screen asks, or from a hub that does not say; then colour painting is not offered.
    @Published private(set) var paintFilaments: PaintFilaments?

    /// Ask the hub which filaments this slice can paint with (the same objects call, with the slice's presets). Read-only.
    func loadPaintFilaments() async {
        guard let hub = hubProvider(), let m = machine, let p = process, let f = filament else { return }
        let fils = hasFilamentList ? filamentList : [f]
        let plate = sendablePlate.plate
        let vendor = presets?.machine.first { $0.name == m }?.vendor
        do {
            let list = try await hub.sliceObjects(modelPath: modelPath, plate: plate > 0 ? plate : nil,
                                                  presets: SliceObjectsPresets(printerId: printerId, vendor: vendor, machine: m,
                                                                               process: p, filaments: fils))
            paintFilaments = list.paintFilaments
        } catch {
            if HubError.isCancellation(error) { return }
            paintFilaments = nil
        }
    }

    /// The model drawn for painting: the hub's preview of the same file, in the same plate frame the strokes are sent in.
    @Published private(set) var paintPreview: ModelPreview3MF?
    @Published private(set) var paintPreviewProblem: String?

    func loadPaintPreview() async {
        guard paintPreview == nil else { return }
        paintPreviewProblem = nil
        guard let hub = hubProvider() else { paintPreviewProblem = "Connect your Mac to see the model."; return }
        do {
            paintPreview = try await hub.previewModel(path: modelPath, adaptJob: nil)
        } catch {
            if HubError.isCancellation(error) { return }
            paintPreviewProblem = Self.words(error)
        }
    }

    /// The plate options as they may be sent: copies only for a single-object file (the hub copies per build item, so it could copy a project's
    /// objects, but this app leaves a project's copies to the model viewer's Copies, which packs them to fit the bed), and a plate number only for a 3MF.
    var sendablePlate: SlicePlateOptions {
        var o = plateOptions
        if isProject { o.copies = 1 } else { o.plate = 0 }
        if let n = knownPlateCount, o.plate > n { o.plate = 0 }
        return o
    }

    // MARK: A plate that is too much

    /// Said on the setup screen after "Use M copies": what changed, and that nothing has been sliced yet.
    @Published private(set) var copiesNote: String?
    @Published private(set) var reducing = false
    @Published private(set) var reduceProblem: String?

    /// Set when this file is a plate this app made (so its copy count is KNOWN) and the slice came out over a day or a reel.
    /// Nothing for any other file: the count is not guessed.
    var longPlate: FitsLogic.LongPlate? {
        FitsLogic.longPlate(copies: CopiesPlates.entry(for: modelPath)?.count,
                            seconds: job?.result?.predictedTimeS, grams: job?.result?.filamentG)
    }

    /// "Use M copies": ask the hub for a plate of M copies of the ORIGINAL file (never of this plate, which would multiply the
    /// multiples) and go back to setup on it. NOTHING is sliced: slicing stays his explicit action.
    func useCopies(_ m: Int) async {
        guard let entry = CopiesPlates.entry(for: modelPath) else { return }
        guard let hub = hubProvider() else { reduceProblem = "Connect a hub in Settings first."; return }
        guard let pid = entry.printerId ?? printerId else { reduceProblem = "Choose which printer this is for first."; return }
        reducing = true; reduceProblem = nil
        defer { reducing = false }
        do {
            let r = try await hub.addCopies(CopiesRequest(path: entry.original, printer: pid, count: m))
            let newPath = r.path ?? entry.original
            if r.placed > 1 { CopiesPlates.record(plate: newPath, original: entry.original, count: r.placed, printerId: pid) }
            modelPath = newPath
            again()
            copiesNote = "Now \(CopiesLogic.label(r.placed)) on the plate. Nothing is sliced yet: slice again when you're ready."
        } catch let f as CopiesFailure {
            reduceProblem = f.message
        } catch {
            reduceProblem = Self.words(error)
        }
    }

    /// PICKS UP A SLICE STARTED EARLIER: the model page was closed while it ran, or the Mac started it (the page's state on the hub
    /// names the job). It only follows the job; nothing is sliced. A hub that has forgotten the job says so (`lost`).
    func resume(jobId: String) {
        guard stage == .setup, !jobId.isEmpty else { return }
        stage = .slicing
        follow(jobId)
    }

    /// SLICE A PREPARED PROJECT INSTEAD OF THE ORIGINAL: the model page's colours, once the hub has put each colour on the head
    /// he confirmed (`/v1/adapt/apply`, `slice: false`). Every preset and setting he chose stays; the prepared project's own
    /// filament per colour is used when it names one per colour.
    func useModel(path: String, filaments: [String]?) {
        modelPath = path
        if let f = filaments, f.count > 1 { filamentList = f }
    }

    /// The id of the slice on screen (running, done or failed), for the page to keep.
    var jobId: String? { job?.id }

    /// Back to the setup screen with everything as it was, to change a setting and slice again.
    func again() {
        polling?.cancel()
        job = nil; plan = nil; planNote = nil; problem = nil; queueAdd = .idle
        stage = .setup
    }

    private func follow(_ jobId: String) {
        polling?.cancel()
        polling = Task { [weak self] in
            var misses = 0
            while !Task.isCancelled {
                guard let self, let hub = self.hubProvider() else { return }
                do {
                    let j = try await hub.sliceJob(id: jobId)
                    misses = 0
                    self.job = j
                    if j.isFinished { await self.finish(j, hub: hub); return }
                } catch HubError.notFound {
                    self.stage = .lost("Your hub no longer has this slice. It may have restarted. Your Mac's Orca may have finished; slice again to be sure.")
                    return
                } catch let f as SlicerFailure where f.status == 404 {
                    self.stage = .lost("Your hub no longer has this slice. It may have restarted. Slice again to be sure.")
                    return
                } catch {
                    misses += 1
                    if misses >= self.maxMisses {
                        self.stage = .lost("Lost touch with the hub (\(Self.words(error))). Your Mac may still be slicing; come back and slice again to check.")
                        return
                    }
                }
                await self.pause(self.pollInterval)
            }
        }
    }

    private func finish(_ j: SlicerJob, hub: HubAPI) async {
        if j.succeeded {
            if j.hasPlan {
                do { plan = try await hub.slicePlan(jobId: j.id) } catch { planNote = Self.words(error) }
            }
            stage = .done
            return
        }
        // Failed. The hub's typed error, or, if it somehow sent none, its own message: never a made-up reason.
        if let e = j.result?.error {
            stage = .failed(e)
        } else {
            stage = .failed(SliceFailureDetail(kind: "", message: j.message.isEmpty ? "The slice did not finish." : j.message,
                                               exitCode: nil, recognised: nil, stdout: "", stderr: "", log: ""))
        }
    }

    /// Test seam: wait for the polling task to settle.
    func waitUntilSettled() async { await polling?.value }

    // MARK: Queue

    func addToQueue() async {
        guard let hub = hubProvider(), let pid = printerId, let path = job?.result?.gcodePath, queueAdd != .adding else { return }
        queueAdd = .adding
        do {
            _ = try await hub.addToQueue(AddToQueueRequest(adaptJob: nil, printer: pid, name: displayName, path: path, preparedFor: pid))
            queueAdd = .added
            onQueued()
        } catch let f as QueueFailure {
            queueAdd = .failed(f.message)
        } catch HubError.notFound {
            queueAdd = .failed("This hub does not have a queue yet, so the file could not be added.")
        } catch {
            queueAdd = .failed(HubStore.describe(error))
        }
    }

    // MARK: Words

    /// The hub's own sentence when it gave one.
    static func words(_ error: Error) -> String {
        if let f = error as? SlicerFailure { return f.message }
        if let f = error as? QueueFailure { return f.message }
        return HubStore.describe(error)
    }

    /// What the progress screen says about the stage the hub reported. The hub's `message` wins when it has one.
    static func progressTitle(_ j: SlicerJob?) -> String {
        guard let j else { return "Starting…" }
        switch j.phase {
        case "baseline": return "Slicing it as the preset is"
        default: return j.overrides.isEmpty ? "Slicing" : "Slicing with your changes"
        }
    }
}


// MARK: - Seeds from a prepared file

extension SliceFlowModel.SliceSeed {
    /// The seed for a PREPARED result, or nil when it carries no setup (a sliced result, or a hub that predates it).
    static func from(_ r: AdaptResult) -> SliceFlowModel.SliceSeed? {
        guard let setup = r.sliceSetup, let machine = setup.machine, let process = setup.process, let pid = r.printerId else { return nil }
        let overrides: [(key: String, value: SettingValue)] = (setup.overrides ?? []).compactMap { pair in
            guard let v = settingValue(pair.value) else { return nil }
            return (pair.key, v)
        }
        return SliceFlowModel.SliceSeed(printerId: pid, vendor: setup.vendor, machine: machine, process: process,
                                        filaments: setup.filament ?? [], overrides: overrides,
                                        note: "Carried over from the file for your \(r.printerName ?? "printer")")
    }

    static func settingValue(_ v: JSONValue) -> SettingValue? {
        switch v {
        case .string(let s): return .one(s)
        case .number(let d): return .one(String(format: "%g", d))
        case .bool(let b): return .one(b ? "1" : "0")
        case .array(let a):
            let parts = a.compactMap { settingValue($0)?.elements.first }
            return parts.count == a.count ? .many(parts) : nil
        case .null: return nil
        }
    }
}

/// WHICH FILES THE ADAPT PREPARED, and with what. A file shown anywhere (the viewer, the library, a folder) is only a path;
/// when that path is one this app prepared in this session, the settings opened from it arrive seeded with what the engine
/// chose. In memory by design: after a relaunch the settings open on the printer's own profile, and the screen SAYS so
/// (`SliceFlowModel.originNote`), rather than pretending to remember.
@MainActor
enum PreparedSeeds {
    private(set) static var seeds: [String: SliceFlowModel.SliceSeed] = [:]
    static func register(_ r: AdaptResult) {
        guard r.isPrepared, let path = r.adaptedPath, let seed = SliceFlowModel.SliceSeed.from(r) else { return }
        seeds[path] = seed
    }
    static func seed(forPath path: String) -> SliceFlowModel.SliceSeed? { seeds[path] }
    /// The plate with copies on it is a different file from the one that was prepared, but it is the same preparation: the
    /// settings open on it exactly as they would have on the prepared one.
    static func carry(from old: String, to new: String) {
        if let s = seeds[old] { seeds[new] = s }
    }
    static func reset() { seeds = [:] }
}
