import Combine
import Foundation
import SwiftUI

/// WHAT OPENS THE MODEL PAGE: a model file on the hub, and where it came from. The same page from every entry point (a site
/// result handed over, a file in your folder, a queue row's "Prepare again", a past print's "Open the model", the chat).
struct ModelPageRequest: Identifiable, Hashable {
    var path: String
    var name: String
    /// The printer to start on (a queue row's printer, the one a past print ran on). nil = the page's kept choice, else the first.
    var printerId: String?
    /// True when `printerId` is an explicit choice that beats the page's kept one ("Print on a different printer" from History: he
    /// picked THAT printer a moment ago, so the page must not reopen on the printer it last used).
    var choosesPrinter = false
    /// The line under the title: "Your model · made 14 Nov", "MakerWorld · ★ 4.8".
    var subtitle: String?
    var id: String { path }
}

/// THE ONE MODEL PAGE's state and its single button (`ModelPageLogic`). It ROUTES TO the existing slice flow rather than building a
/// second one: `slice` is the same `SliceFlowModel` the slice sheet uses, so presets, every Orca setting, the search, the trays and
/// the slicing itself are exactly what they were.
///
/// What it adds is the order: printer and colours shown and CONFIRMED before Slice exists, the confirmation voided the moment
/// the printer or what it reports changes, and the page kept on the hub (`/v1/model-page`) so closing the app loses nothing.
///
/// It sends nothing to a printer. Slicing runs on the Mac; printing is the print sheet's, through the queue's own Start.
@MainActor
final class ModelPageModel: ObservableObject, Identifiable {
    enum ModelLoad: Equatable { case loading, ready, failed(String) }

    let request: ModelPageRequest
    var id: String { request.id }
    let slice: SliceFlowModel
    var key: String { ModelPageLogic.key(path: request.path) }

    @Published private(set) var state = ModelPageState()
    @Published private(set) var modelLoad: ModelLoad = .loading
    /// The model's distinct colours, part order; `[nil]` for a model with no colours of its own.
    /// The colours the model's preview shows (distinct, part order). Used when the hub asks no colour question for this printer.
    @Published private(set) var previewColours: [String?] = []
    /// What `/v1/adapt/inspect` said about this model on each printer, including the colour question in the FILE's numbering.
    @Published private(set) var inspection: AdaptInspection?
    /// True while the hub puts each colour on its confirmed head (`/v1/adapt/apply`, `slice: false`) before the slice.
    @Published private(set) var preparing = false
    @Published private(set) var prepareProblem: String?
    /// `/v1/adapt/inspect` did not answer: the colour question is unknown, so a multi-colour slice is held back.
    @Published private(set) var inspectionFailed = false
    private var preparingCancelled = false
    /// Width, depth, height of one, in mm, when the hub said.
    @Published private(set) var sizeMm: [Double]?
    /// How many fit on each of his printers (`/v1/adapt/fits`), when the hub answered.
    @Published private(set) var fits: FitsAnswer?
    /// Why "Fits" has no answer, in words, once the hub has refused or not answered. It used to stay on "…" for ever, because
    /// the failure was thrown away (`try?`): a multi-plate file is refused by the copies counter, so it never resolved.
    @Published private(set) var fitsProblem: String?
    /// The file's slicer plates when it has TWO OR MORE (a MakerWorld project of 10 plates); empty for one plate.
    @Published private(set) var plates: [ModelPreview3MF.Plate] = []
    /// The printers as the store has them now: what is loaded is read from here, live.
    @Published private(set) var printers: [Printer] = []
    /// True once the kept page has been read (or there was none): nothing is saved before, so a half-read page never overwrites it.
    @Published private(set) var restored = false
    /// Said on the page when the confirmation was cleared because the printer changed what it reports.
    @Published private(set) var clearedNote: String?
    /// A refusal to confirm, in words.
    @Published private(set) var confirmProblem: String?

    private let hubProvider: () -> HubAPI?
    private let printersProvider: () -> [Printer]
    private let now: () -> Date
    private var bag = Set<AnyCancellable>()
    private var saveTask: Task<Void, Never>?
    private let saveDelay: UInt64
    private let pause: @MainActor (Double) async -> Void
    private let prepPoll: Double
    /// The hub has no model-page store (an older hub): stop asking.
    private var keepsNothing = false
    /// The settings the hub holds for this page now, as far as this page knows.
    @Published private var keptSettings: [String: SettingValue] = [:]
    /// The user changed slicer settings that closing this page loses. The rest are on the Mac and come back when the model is opened.
    var losesSettingsOnClose: Bool {
        guard restored, !restoringSlicer else { return false }
        let now = slice.overrides.values
        return slice.hasChangesThatAreNotKept || slice.changedACarriedSetting || (now != slice.openedWith && now != keptSettings)
    }
    private var lastRelevance = ""
    static func relevance(_ list: [Printer]) -> String {
        list.map { "\($0.id):\($0.isOffline ? 0 : 1):\($0.state.rawValue):\(ModelPageLogic.loadedSignature($0))" }.joined(separator: "#")
    }
    /// True while the kept presets and settings are being put back: the slice flow's defaults must not be taken for his choices.
    private var restoringSlicer = false
    /// The job a slice started on the full slice screen was kept as (see `sliceMoved`).
    private var sliceFromFullScreen: String?
    /// The page's own Slice is between asking and writing its job down: that one is the page's, not the full screen's.
    private var startingOwnSlice = false

    init(request: ModelPageRequest, hubProvider: @escaping () -> HubAPI?, printersProvider: @escaping () -> [Printer],
         printersPublisher: AnyPublisher<[Printer], Never>? = nil, now: @escaping () -> Date = Date.init,
         saveDelayNanos: UInt64 = 400_000_000, slicePollInterval: Double = 1.0, seed: SliceFlowModel.SliceSeed? = nil,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.request = request
        self.hubProvider = hubProvider
        self.printersProvider = printersProvider
        self.now = now
        self.saveDelay = saveDelayNanos
        self.pause = pause
        self.prepPoll = slicePollInterval
        slice = SliceFlowModel(path: request.path, name: request.name, hubProvider: hubProvider, printersProvider: printersProvider,
                               preferredPrinter: request.printerId, pollInterval: slicePollInterval, seed: seed, pause: pause)
        printers = printersProvider()
        // The slice flow is the page's too: its changes redraw the page (the button follows the slice).
        slice.objectWillChange.sink { [weak self] _ in
            self?.objectWillChange.send()
            Task { @MainActor [weak self] in self?.sliceMoved() }
        }.store(in: &bag)
        printersPublisher?.receive(on: DispatchQueue.main).sink { [weak self] p in self?.printersChanged(p) }.store(in: &bag)
    }

    deinit { saveTask?.cancel() }

    // MARK: Derived

    /// The hub's colour question for the chosen printer (several colours on a printer with several heads), or nil.
    var colourMapping: AdaptColourMapping? { inspection?.printers?.first { $0.id == state.printerId }?.colourMapping }
    /// The model's colours in the FILE's order when the hub asked the colour question, else the preview's.
    var modelColours: [String?] {
        if let src = colourMapping?.sources, !src.isEmpty { return src.map { ColourChoices.normalise($0.colour) } }
        return previewColours
    }
    var colourSources: [Int]? { colourMapping?.sources.flatMap { $0.isEmpty ? nil : $0.map(\.slot) } }

    var printer: Printer? { printers.first { $0.id == state.printerId } }
    var printerName: String { printer?.name ?? "your printer" }
    var loaded: [ModelPageLogic.Loaded] { ModelPageLogic.loaded(printer) }
    var choices: [ModelPageState.ColourChoice] { state.colours ?? [] }
    var signature: String { ModelPageLogic.loadedSignature(printer) }
    /// The printer does not report its filament and the model is KNOWN to be one colour: its picture was read and the hub's
    /// colour question answered. A model that could not be read has an unknown number of colours, never one.
    var nothingToConfirm: Bool {
        ModelPageLogic.nothingToConfirm(printer: printer, loaded: loaded,
                                        oneColour: modelLoad == .ready && inspection != nil && !slice.needsTrays
                                            && modelColours.count == 1 && previewColours.count == 1
                                            && ModelPageLogic.printsInTheFirst(inspection)
                                            && slice.filament != nil && noProfileFor == nil)
    }
    var confirmed: Bool {
        nothingToConfirm || ModelPageLogic.confirmationHolds(state.confirmed, printerId: state.printerId, signature: signature, choices: choices)
    }

    /// The model's material when this printer has no profile for it and he has not chosen another filament himself.
    var noProfileFor: String? {
        guard let m = ModelPageLogic.material(inspection), let list = slice.presets?.filament,
              slice.filament == SliceFlowModel.defaultFilament(list), ModelPageLogic.filamentPreset(for: m, in: list) == nil else { return nil }
        return m
    }

    /// His kept presets and settings are back on the slice. Before that, writing them down would keep the defaults instead.
    private var settingsBack = false

    /// A PRINTER THAT DOES NOT SAY WHAT IT HOLDS: the slice is for the MODEL's material, never the "Generic PLA" the slicer
    /// screen starts on (a PETG or TPU part sliced as PLA with nothing on screen to say so). A filament he
    /// chose on the slice screen is his and stays. Every slot the project lists gets it: Orca fills an unnamed one from the
    /// project, which is the other printer's.
    private func sliceForTheModelsMaterial() async {
        guard settingsBack, let p = printer, !p.isOffline, loaded.isEmpty, !slice.needsTrays,
              let list = slice.presets?.filament, let now = slice.filament else { return }
        let wanted = ModelPageLogic.material(inspection).flatMap { ModelPageLogic.filamentPreset(for: $0, in: list) }
        if now == SliceFlowModel.defaultFilament(list), let wanted, wanted != now { await slice.choose(filament: wanted) }
        if let n = inspection?.origin?.filamentTypes?.count, n > 1, inspection?.coloursUsed?.count == 1, let f = slice.filament {
            slice.useModel(path: slice.modelPath, filaments: Array(repeating: f, count: n))
        }
        rememberPresets()
    }

    var cannotConfirm: String? {
        if let p = printer, !p.isOffline, loaded.isEmpty, let m = noProfileFor {
            return "This model is made for \(m), and there is no \(m) profile for the \(PrinterShortName.of(p.name)), so it can't be sliced for it."
        }
        if let p = printer, !p.isOffline, loaded.isEmpty, !ModelPageLogic.printsInTheFirst(inspection), inspection?.coloursUsed?.count == 1 {
            return "This model prints in a later filament of its project, which the phone can't move to the \(PrinterShortName.of(p.name)). "
                + "Slice it in PrinterPilot on your Mac, or ask the chat to."
        }
        return ModelPageLogic.cannotConfirm(printer: printer, loaded: loaded, choices: choices)
    }

    var sliceStatus: ModelPageLogic.SliceStatus {
        if preparing || slice.startingSlice { return .slicing(percent: nil) }
        switch slice.stage {
        case .slicing: return .slicing(percent: slice.job?.percent)
        case .done: return .done
        case .failed: return .failed
        default: return .none
        }
    }

    /// What the next slice would be made with, compared with what the kept one was made with.
    var fingerprint: String {
        ModelPageLogic.sliceFingerprint(printerId: state.printerId, machine: slice.machine, process: slice.process,
                                        filament: slice.filament, overrides: slice.overrides.values, choices: choices,
                                        plate: ModelPagePlates.fingerprintPlate(path: state.platePath, slicerPlate: chosenPlate))
    }
    var sliceCurrent: Bool { state.slicedWith == nil || state.slicedWith == fingerprint }

    var action: ModelPageLogic.Action {
        ModelPageLogic.action(step: state.step, confirmed: confirmed, slice: sliceStatus, sliceCurrent: sliceCurrent,
                              printerName: printerName, bed: bed)
    }

    /// The bed temperature the settings slice with (the lower of first layer and the rest), when the settings list says.
    var bed: Double? { slice.catalog.flatMap { ModelPageBed.temperature(catalog: $0, overrides: slice.overrides) } }

    /// Print is offered only for a slice that is current, made for what he confirmed, and with a bed of 50° or more.
    var printable: Bool { confirmed && sliceCurrent && slice.stage == .done && (bed ?? 50) >= 50 && slice.job?.result?.gcodePath != nil }

    func loadedFilament(_ slot: String) -> ModelPageLogic.Loaded? { loaded.first { $0.slot == slot } }

    /// The file the slice and the viewer use: the plate of copies once there is one, else the model.
    var modelPath: String { state.platePath ?? request.path }

    /// The slicer plate shown, sized and sliced, for a multi-plate file: the one he chose, else the first. nil for one plate.
    var chosenPlate: Int? { ModelPagePlates.chosen(kept: state.slicerPlate, plates: plates) }
    var chosenPlateInfo: ModelPreview3MF.Plate? { plates.first { $0.plate == chosenPlate } }

    /// He picked a plate: it is what the size, the picture and the slice are about from now on.
    func choosePlate(_ n: Int) {
        guard plates.contains(where: { $0.plate == n }), n != chosenPlate || state.slicerPlate == nil else { return }
        state.slicerPlate = n
        applyPlate()
        scheduleSave()
    }

    /// The chosen plate is the slice's plate (the slice flow's own plate control, `SlicePlateOptions.plate`).
    private func applyPlate() {
        guard let n = chosenPlate, slice.plateOptions.plate != n else { return }
        slice.plateOptions.plate = n
    }

    // MARK: Opening

    /// Reads the kept page, then the model, then the slicer. Nothing here slices or sends.
    func open() async {
        guard !restored else { return }
        printers = printersProvider()
        lastRelevance = Self.relevance(printers)
        if let hub = hubProvider() {
            do {
                if let doc = try await hub.modelPage(key: key) {
                    state = doc.state
                    keptSettings = doc.state.settings?.mapValues(\.value) ?? [:]
                }
            } catch HubError.notFound {
                keepsNothing = true
            } catch {
                // A page that could not be read starts at step 1; his model is unaffected and the next change is kept.
            }
        }
        if request.choosesPrinter, let id = request.printerId, printers.contains(where: { $0.id == id }) {
            // HE PICKED THIS PRINTER A MOMENT AGO ("Print on a different printer"): the page opens on it, at its printer-and-colours
            // step, so he is not asked "Next: printer and colours" for a printer he has just chosen (maker test).
            if state.printerId != id { state.colours = nil; state.confirmed = nil }
            state.printerId = id
            if state.step == .model { state.step = .settings }
        } else if state.printerId == nil || !printers.contains(where: { $0.id == state.printerId }) {
            state.printerId = request.printerId.flatMap { id in printers.first { $0.id == id }?.id } ?? printers.first?.id
        }
        restored = true
        async let model: Void = loadModel()
        async let slicer: Void = startSlicer()
        _ = await (model, slicer)
        settingsBack = true
        await sliceForTheModelsMaterial()
        reconcileChoices()
    }

    private func loadModel() async {
        guard let hub = hubProvider() else { modelLoad = .failed("Connect to your hub to open this model."); return }
        modelLoad = .loading
        do {
            let m = try await hub.previewModel(path: request.path, adaptJob: nil)
            previewColours = ModelPageLogic.modelColours(m.parts.map(\.colour))
            if let b = m.bounds, b.min.count == 3, b.max.count == 3 {
                sizeMm = (0..<3).map { (b.max[$0] - b.min[$0]).rounded() }
            }
            plates = m.plates ?? []
            applyPlate()
            modelLoad = .ready
        } catch {
            // The page still works: one colour, chosen by him. The picture tile says what it can.
            previewColours = [nil]
            modelLoad = .failed(HubStore.describe(error))
        }
        // The colour question in the file's own numbering, per printer: the SAME question the Mac's model page asks.
        await loadInspection()
        reconcileChoices()
        Task { await loadFits() }
    }

    /// Asks the hub the colour question. A failure is remembered (`inspectionFailed`): a multi-colour model on a printer with
    /// several heads is then NOT sliced, because his head choices could not reach the file (review).
    func loadInspection() async {
        guard let hub = hubProvider() else { inspectionFailed = true; return }
        do {
            inspection = try await hub.inspectAdapt(path: request.path)
            inspectionFailed = false
        } catch {
            inspection = nil
            inspectionFailed = true
        }
        if prepareProblem == Self.inspectionWords { prepareProblem = nil }
        reconcileChoices()
    }

    static let inspectionWords = "Couldn't read the colour question. Try again."

    /// Several colours, and a printer with several heads (not a tray printer): the head choices have to reach the file.
    var multiColourOnSeveralHeads: Bool {
        previewColours.compactMap { $0 }.count > 1 && (printer?.materials.count ?? 0) > 1 && !slice.needsTrays
    }

    /// The hub could not be asked the colour question for a model that needs it: slicing would drop his head choices.
    var colourQuestionMissing: Bool { colourMapping == nil && inspectionFailed && multiColourOnSeveralHeads }

    private func loadFits() async {
        guard let hub = hubProvider() else { fitsProblem = "Connect to your hub to check."; return }
        guard !printers.isEmpty else { fitsProblem = "Add a printer to check."; return }
        do {
            fits = try await hub.copiesFit(FitsRequest(path: request.path, printers: printers.map(\.id)))
            fitsProblem = nil
        } catch is CancellationError {
        } catch {
            fits = nil
            fitsProblem = ModelPagePlates.fitsProblem(plates: plates.count, error: error)
        }
    }

    private func startSlicer() async {
        restoringSlicer = true
        defer { restoringSlicer = false }
        await slice.start()
        guard slice.stage == .setup else { return }
        if let pid = state.printerId, slice.printerId != pid { await slice.choosePrinter(pid) }
        // His presets and changed settings, as he left them.
        if let m = state.machine, m != slice.machine, slice.presets?.machine.contains(where: { $0.name == m }) == true {
            await slice.choose(machine: m)
        }
        if let p = state.process, p != slice.process, slice.presets?.process.contains(where: { $0.name == p }) == true {
            await slice.choose(process: p)
        }
        if let f = state.filament, f != slice.filament, slice.presets?.filament.contains(where: { $0.name == f }) == true {
            await slice.choose(filament: f)
        }
        for (k, v) in state.settings ?? [:] where slice.overrides.value(for: k) == nil { slice.setOverride(k, to: v.value) }
        // A slice that was running, or finished, when the page closed: follow it (nothing is sliced again).
        if let job = state.sliceJob { slice.resume(jobId: job) }
    }

    // MARK: Printer and colours

    /// The printer changed what it reports (a reel swapped, a head emptied), or the list arrived.
    func printersChanged(_ list: [Printer]) {
        // A live printer list changes several times a second (temperatures, progress). The page only cares which printers there
        // are, whether each answers, and what each reports loaded, so anything else is not a change here and redraws nothing.
        let key = Self.relevance(list)
        guard key != lastRelevance else { return }
        lastRelevance = key
        let before = signature
        printers = list
        // It came on, or stopped saying what it holds, with the page open: the slice is for the model's own material from now on.
        if restored { Task { await sliceForTheModelsMaterial() } }
        guard restored, before != signature else { return }
        // THE MATCH FOLLOWS WHAT IS LOADED: what the printer reports changed, so the colours are matched again from scratch
        // (keeping the old slots would keep a head whose reel is now another colour), and the confirmation is void.
        if !before.isEmpty { state.colours = nil }
        reconcileChoices()
    }

    /// Keeps the colour choices in step with the model and with what the printer reports, and voids a confirmation that no longer
    /// matches (the white-newts rule). Called whenever any of the three changes.
    func reconcileChoices() {
        guard restored, !modelColours.isEmpty else { return }
        let fresh = ModelPageLogic.choices(kept: state.colours, modelColours: modelColours, loaded: loaded, sources: colourSources)
        if state.colours != fresh { state.colours = fresh }
        if state.confirmed != nil && !confirmed {
            state.confirmed = nil
            clearedNote = "\(printerName) now reports different filament, so check the colours and confirm again."
            scheduleSave()
        } else if state.colours != nil {
            scheduleSave()
        }
    }

    func choosePrinter(_ id: String) async {
        guard id != state.printerId, printers.contains(where: { $0.id == id }) else { return }
        state.printerId = id
        state.colours = nil
        state.confirmed = nil
        clearedNote = nil
        confirmProblem = nil
        reconcileChoices()
        scheduleSave()
        await slice.choosePrinter(id)
        await sliceForTheModelsMaterial()
        rememberPresets()
    }

    /// He picked a different filament for one colour. The confirmation goes: he has not confirmed THIS match.
    func choose(slot: String, forColour index: Int) {
        guard var c = state.colours, c.indices.contains(index), loaded.contains(where: { $0.slot == slot }) else { return }
        c[index].slot = slot
        state.colours = c
        state.confirmed = nil
        scheduleSave()
    }

    /// "These are right: confirm printer and colours".
    func confirm() {
        if let why = cannotConfirm { confirmProblem = why; return }
        guard let pid = state.printerId else { return }
        state.confirmed = ModelPageState.Confirmed(printerId: pid, colours: choices, loaded: signature, at: now())
        confirmProblem = nil
        clearedNote = nil
        applyTrays()
        scheduleSave()
    }

    /// "Change" on the confirmed line.
    func unconfirm() {
        state.confirmed = nil
        scheduleSave()
    }

    /// A tray-sliced printer (the H3C) slices with a tray per colour: the confirmed match is what it is sliced with.
    private func applyTrays() {
        guard slice.needsTrays else { return }
        for (i, c) in choices.enumerated() { slice.chooseTray(Int(c.slot), forColour: i) }
    }

    // MARK: Steps and the button

    func go(_ step: ModelPageState.Step) {
        guard state.step != step else { return }
        state.step = step
        scheduleSave()
    }

    /// THE ONE BUTTON. Each case does only what its words say; a tap that arrives when the button has already changed (a double
    /// tap during slicing) finds `.cancelSlicing` or nothing, and starts nothing.
    func pressButton() async {
        switch action {
        case .next: go(.settings)
        case .confirmFirst: break
        case .slice, .sliceAgain: await startSlice()
        case .cancelSlicing: cancelSlicing()
        case .print: break      // the view opens the print sheet
        case .coldBed: go(.settings)
        }
    }

    /// Slices, only when the printer and colours are confirmed against what the printer reports NOW.
    func startSlice() async {
        guard confirmed else { return }
        if case .slicing = sliceStatus { return }
        if slice.stage != .setup { slice.again() }
        applyTrays()
        rememberPresets()
        let made = fingerprint
        // SEVERAL COLOURS ON A PRINTER WITH SEVERAL HEADS: the hub first puts each colour on the head he confirmed, exactly as
        // Make and the Mac do (`/v1/adapt/apply`, `slice: false`, `colour_map`). The prepared project carries that answer;
        // the hub writes it down against the file when it is sliced, and the queue's Start hands it to the printer
        // (`prepared_maps`, `QueueService._recorded_mapping`). A tray printer keeps its own tray confirmation.
        // NEVER DROP HIS HEAD CHOICES: without the hub's colour question they cannot be put on the file, so nothing slices.
        if colourQuestionMissing {
            prepareProblem = Self.inspectionWords
            return
        }
        if colourMapping != nil, !slice.needsTrays {
            let asConfirmed = state.confirmed
            guard let prepared = await prepareColours() else { return }
            // The printer may have reported other filament, or he may have changed a colour, while the hub prepared: the
            // prepared file is then not what he confirmed, and it is not sliced.
            guard confirmed, state.confirmed == asConfirmed else {
                prepareProblem = "The colours changed while they were being prepared, so nothing was sliced. Check them and confirm again."
                return
            }
            slice.useModel(path: prepared.path, filaments: prepared.filaments)
        }
        startingOwnSlice = true
        defer { startingOwnSlice = false }
        await slice.slice()
        guard let id = slice.jobId, slice.problem == nil else { return }
        state.sliceJob = id
        state.slicedWith = made
        state.slicedAt = nil
        scheduleSave()
    }

    /// The colours put on his heads, as a prepared project: its path, and its filament per colour. nil (with the hub's words in
    /// `prepareProblem`) when the hub refused, or when he cancelled.
    func prepareColours() async -> (path: String, filaments: [String]?)? {
        guard let hub = hubProvider(), let pid = state.printerId, let map = ModelPageLogic.colourMap(choices) else {
            prepareProblem = "The colours could not be matched to the file's own colours. Choose them again."
            return nil
        }
        preparing = true
        preparingCancelled = false
        prepareProblem = nil
        defer { preparing = false }
        do {
            var job = try await hub.applyAdapt(AdaptApplyRequest(path: modelPath, printer: pid, colourMap: map, slice: false,
                                                                 colourMapTold: map != colourMapping?.suggested))
            while !job.isFinished {
                if preparingCancelled { return nil }
                await pause(prepPoll)
                job = try await hub.adaptJob(id: job.jobId)
            }
            if preparingCancelled { return nil }
            guard let r = job.result, r.status == "prepared", let path = r.adaptedPath else {
                prepareProblem = job.result?.reason ?? job.result?.headline ?? "The colours could not be put on those heads."
                return nil
            }
            return (path, r.sliceSetup?.filament)
        } catch {
            prepareProblem = HubStore.describe(error)
            return nil
        }
    }

    /// "Cancel slicing": the hub stops the slicer for that job (`POST /v1/slicer/jobs/{id}/cancel`), and the page drops it.
    func cancelSlicing() {
        preparingCancelled = true
        if let id = slice.jobId ?? state.sliceJob, let hub = hubProvider() {
            Task { try? await hub.cancelSlice(jobId: id) }
        }
        slice.again()
        state.sliceJob = nil
        state.slicedWith = nil
        state.slicedAt = nil
        scheduleSave()
    }

    /// A slice finished (or failed) while the page was open: the page moves to Preview and keeps the result.
    private func sliceMoved() {
        guard restored, !restoringSlicer else { return }
        // A preset or a setting changed on the settings screens: keep it on the hub too (it also makes a kept slice "Slice again").
        let o = slice.overrides.values
        if slice.stage == .setup || slice.stage == .done,
           state.machine != slice.machine || state.process != slice.process || state.filament != slice.filament
            || (state.settings?.mapValues(\.value) ?? [:]) != o {
            rememberPresets()
            scheduleSave()
        }
        // A SLICE STARTED ON THE FULL SLICE SCREEN ("More slice settings") runs on this page's own slice flow, and was never
        // written down: close the page mid-slice and the reopened page knew nothing of it (iPhone sweep). Keep it exactly as a
        // slice the page started, so it is followed after a reopen and on the other devices.
        if !startingOwnSlice, let id = slice.jobId, id != state.sliceJob, slice.stage == .slicing || slice.stage == .done {
            state.sliceJob = id
            state.slicedWith = fingerprint
            state.slicedAt = nil
            sliceFromFullScreen = id
            scheduleSave()
        }
        if slice.stage == .done, state.sliceJob != nil, state.slicedAt == nil {
            state.slicedAt = now()
            // The page moves to Preview for its own slice. Not for one from the full slice screen: that screen is a sheet over
            // the Settings step, and moving the step would close it under him.
            if state.step != .preview, state.sliceJob != sliceFromFullScreen { state.step = .preview }
            scheduleSave()
        }
        if case .lost = slice.stage, state.sliceJob != nil {
            state.sliceJob = nil
            state.slicedWith = nil
            scheduleSave()
        }
    }

    /// A setting changed on the settings screens: keep it on the hub too.
    func settingsChanged() {
        rememberPresets()
        scheduleSave()
    }

    private func rememberPresets() {
        state.machine = slice.machine
        state.process = slice.process
        state.filament = slice.filament
        state.preset = slice.process
        state.filamentPreset = slice.filament
        let o = slice.overrides.values
        state.settings = o.isEmpty ? nil : o.mapValues(SettingValueWire.init)
    }

    /// The plate of copies made on the Copies screen: the slice uses it from now on.
    func useCopiesPlate(_ path: String, count: Int?) {
        state.platePath = path == request.path ? nil : path
        state.copies = count
        scheduleSave()
    }

    // MARK: Keeping it on the hub

    /// Coalesced: a run of changes is one PUT. Never before the kept page was read, so it cannot overwrite it.
    func scheduleSave() {
        guard restored, !keepsNothing else { return }
        saveTask?.cancel()
        let snapshot = state, key = key, delay = saveDelay
        saveTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
            guard !Task.isCancelled, let hub = self?.hubProvider() else { return }
            do {
                try await hub.saveModelPage(key: key, state: snapshot)
                self?.keptSettings = snapshot.settings?.mapValues(\.value) ?? [:]
            }
            catch HubError.notFound { self?.keepsNothing = true }
            catch { /* the next change tries again; the page on screen is unaffected */ }
        }
    }

    /// Test seam: wait for the pending save.
    func waitForSave() async { await saveTask?.value }
}
