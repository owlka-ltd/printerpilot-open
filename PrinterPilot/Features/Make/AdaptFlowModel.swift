import Foundation
import SwiftUI

/// The adapt flow for ONE model (docs/SPEC-ADAPT-FLOW.md section 2): the offer, the one click, honest progress,
/// and the plan card. It talks only to `/v1/adapt/*`. It never sends anything to a printer.
@MainActor
final class AdaptFlowModel: ObservableObject, Identifiable {
    struct Working: Equatable {
        var printerName: String
        var steps: [AdaptStep] = []
        var message: String?
        var elapsed: Double = 0
        var stage: String?
    }

    enum Phase: Equatable {
        /// Asking the hub what the model was prepared for.
        case loading
        /// The sentence and one answer per printer.
        case offer
        /// This hub has no adapt engine. Make keeps working; there is just nothing to offer.
        case unavailable
        case working(Working)
        /// A finished, real slice: the reviewable diff.
        case plan(AdaptResult)
        /// The printer cannot take it. The engine's one sentence, and any option the API will accept.
        case refused(AdaptResult)
        case failed(String)
    }

    // THE "PRINT IS OFF" LINE IS GONE. It said the hub had no route that moves a prepared file onto a printer. That stopped
    // being true: `POST /v1/queue` takes the sliced job (`adapt_job`), and starting a print from the queue is the existing,
    // separate, deliberate step. So a sliced file now offers "Add to the queue", and a PREPARED file offers "Slice it"
    // first, because a prepared file has no G-code to queue (the hub refuses it, pinned in
    // hub/tests/test_adapt_prepare_only.py).
    static let askUnavailableReason = "Asking for something different isn't available on this hub yet."

    let id = UUID()
    let path: String
    let name: String
    @Published private(set) var inspection: AdaptInspection?
    @Published private(set) var phase: Phase = .loading

    private let hubProvider: () -> HubAPI?
    /// For the "why" card on the plan, which asks the same hub.
    var hub: () -> HubAPI? { hubProvider }
    private let pause: @MainActor (Double) async -> Void
    private let pollInterval: Double
    private let maxMisses: Int
    private var lastApply: (printer: AdaptPrinterAnswer, option: String?, colourMap: [String: Int]?, told: Bool)?
    /// The hub job that PREPARED the file (what `Slice it` slices) and the job that SLICED it (what the queue takes).
    @Published private(set) var preparedJobId: String?
    @Published private(set) var slicedJobId: String? { didSet { if slicedJobId != oldValue { queueProblem = nil } } }
    /// The slice that is in the queue: it, and the changes asked for in it, are safe there.
    @Published private(set) var queuedJobId: String?
    @Published private(set) var queueing = false
    @Published private(set) var queueProblem: String?
    /// `add` answers why the slice was not added, or nil when it was. Only then is it safe in the queue.
    func addToQueue(_ add: (String) async -> String?) async {
        guard let job = slicedJobId, !queueing else { return }
        queueing = true
        queueProblem = await add(job)
        if queueProblem == nil { queuedJobId = job }
        queueing = false
    }
    /// What only this screen holds: a hand colour sort, changes asked for in words, work under way, and a slice not in the queue.
    var holdsUnsavedWork: Bool {
        let inTheQueue = slicedJobId != nil && slicedJobId == queuedJobId
        return handMap != nil || askWorking != nil || slicing || (!inTheQueue && (slicedJobId != nil || !askedEdits.isEmpty))
    }
    /// Set while a slice the customer asked for is running.
    @Published private(set) var slicing = false
    @Published private(set) var sliceProblem: String?
    private var running = false

    // MARK: Asking for a change (the plan card's "Ask for something different")
    //
    // THE AI PROPOSES, THE HUB CHECKS, THE CUSTOMER SEES. `request` is the customer's own words; the hub asks the AI for
    // typed changes, refuses anything outside the slicer's allowed settings and ranges or the customer's locks, and
    // re-slices. What it accepted comes back as `ai.asked.edits`, which this model keeps in `askedEdits`. Undo is
    // re-running with an edit left out: nothing the AI did is stored anywhere on the hub except in that slice.

    /// The edits accepted so far, in the order they were made.
    @Published private(set) var askedEdits: [AskEdit] = []
    /// While an ask is running, so the plan stays on screen and the ask sheet can say what is happening.
    @Published private(set) var askWorking: Working?
    /// The hub's own sentence when an ask could not be done. The plan is untouched.
    @Published private(set) var askProblem: String?
    /// The numbers of the slice the latest ask or undo started from, to say what it did to time and filament.
    @Published private(set) var numbersBeforeAsk: AdaptNumbers?
    /// True once the hub has told us it does not do asks (a hub older than this feature).
    @Published private(set) var askUnsupported = false

    /// Whether to start the one possible adaptation without asking. See `soleAction`.
    private let autoAdapt: Bool
    private var autoAdapted = false

    init(path: String, name: String, inspection: AdaptInspection? = nil, hubProvider: @escaping () -> HubAPI?,
         autoAdapt: Bool = false,
         pollInterval: Double = 1.0, maxMisses: Int = 5,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.path = path
        self.name = name
        self.inspection = inspection
        self.hubProvider = hubProvider
        self.autoAdapt = autoAdapt
        self.pollInterval = pollInterval
        self.maxMisses = maxMisses
        self.pause = pause
        if inspection != nil { phase = .offer }
    }

    /// The one adaptation there is no question about: a single printer, with a single thing it could do.
    ///
    /// With one printer there is no question to put, so putting one is a tap that carries no information. Nil for everything
    /// else -- two printers, a printer offering a choice of options, a model already native to the only printer (nothing to
    /// do), or no printers at all.
    ///
    /// Only acted on when the caller asked for it (`autoAdapt`). Tapping a Library row to SEE what a model was
    /// prepared for must not start a slice.
    var soleAction: OfferAction? {
        let rows = offerRows
        guard rows.count == 1, let only = rows.first, only.actions.count == 1,
              let action = only.actions.first, !action.asksAboutColours, action.option == nil else { return nil }
        return action
    }

    /// Whether there is a prepared or sliced plan on screen.
    var hasPlan: Bool { if case .plan = phase { return true }; return false }

    /// The offer and the progress screen carry their own exits ("Leave it alone"; swipe down), so the arrival
    /// sheet's Done button would be a second, competing way out.
    var isOfferingOrWorking: Bool {
        switch phase {
        case .offer, .working, .loading: return true
        default: return false
        }
    }

    // MARK: Offer

    struct OfferAction: Hashable, Identifiable {
        var id: String { "\(printerId)-\(option ?? "plain")" }
        var printerId: String
        var label: String
        var option: String?
        /// Tapping this does not start anything: the printer has fewer colours than the file needs, so the next
        /// step is the colour question (`colourChoice`).
        var asksAboutColours = false
    }

    /// THE SECOND STEP, shown only when the chosen printer holds fewer colours than the file uses.
    ///
    /// WHAT IS OFFERED IS WHAT THE HUB CAN DO, and each of the three is a real route: merge to the colours it has
    /// (`merge_colours`, nearest colour), sort them out by hand (`colour_map`, starting from that merge), or one colour
    /// (`one_colour`). A model with its colours PAINTED on can only go one colour, and says why.
    // WHAT WAS AND WAS NOT PROVEN. Read before assuming more than this:
    //  - The merge and sort-by-hand routes are tested against the hub's FAKE slicer. No real Orca run is behind the
    //    many-to-one colour table: it is shown to reach the 3MF's per-object extruder numbers, not to slice correctly.
    //  - A painted model is merged by rewriting its painted triangles with the parts (hub `rewrite.remap_paint_bytes`). The
    //    string codec is proven on Busy Gecko 3.0's 55,826 strings; the hub's own sentence says what merged.
    //  - A Bambu reports only OCCUPIED trays (drivers/bambu.py), so an A1 with no AMS at all and one spool reads
    //    "1 colour loaded right now". True, but it cannot say the machine has no AMS.
    //  - The merge and sort screens have NO UI-level test: the mock hub has no printer with two or more loaded
    //    colours, so only the model logic (OpenInMakeColourTests) is covered.
    struct ColourChoice: Hashable {
        var printerId: String
        var printerName: String
        /// Plain words for what the file needs and what the printer has.
        var sentence: String
        /// Said only when the count is what is LOADED rather than what the machine holds, so it is clear the number can change.
        var stateNote: String?
        /// Said only for a model whose colours are painted on its surface: why it cannot be merged or sorted.
        var paintedNote: String?
        /// "Print in 4 colours: dark green + light green share tool 3". Said under the merge button.
        var mergeSentence: String?
        var canMerge: Bool
        var canSortByHand: Bool
        var sources: [AdaptSourceColour]
        var targets: [AdaptTargetColour]
        var suggested: [String: Int]
        /// A SUGGESTION the customer can overrule, not a shortfall: the printer has enough colours, and the question is
        /// which goes where. Carries the hub's reason for each colour and its one sentence about what it could and
        /// could not see (`basisSentence`).
        var isSuggestion = false
        var reasons: [String: String] = [:]
        var basisSentence: String?
        var fileOrder = false
        /// What the printer calls a colour slot ("Head" or "Tray"), so the menus say what its own screens say.
        var slotWord = "Head"
    }

    /// THE WORDS FOLLOW WHAT THE NUMBER IS, NOT WHICH PRINTER IT IS. The hub says whether M is a capability (a
    /// toolchanger's heads, a single extruder) or the current state (spools loaded). A capability is stated as
    /// hardware; a state is stated as a state, and never as "prints one colour at a time".
    static func colourChoice(for printer: AdaptPrinterAnswer, _ s: ColourShortfall) -> ColourChoice {
        let name = printer.name
        let n = s.needed.map { "\($0) colours" } ?? "more colours than your \(name) has"
        var sentence = "This uses \(n)."
        var stateNote: String?
        if let m = s.available {
            if s.onlySomeLoaded {
                sentence += " Your \(name) has \(m) colour\(m == 1 ? "" : "s") loaded right now."
                stateNote = "That count is what is loaded at the moment, and it changes when more spools are loaded."
            } else if m == 1 {
                sentence += " Your \(name) prints one colour at a time."
            } else {
                sentence += " Your \(name) can print \(m) at once."
            }
        } else if let h = s.hubSentence, s.needed == nil {
            sentence = h
        }
        return ColourChoice(printerId: printer.id, printerName: name, sentence: sentence, stateNote: stateNote,
                            paintedNote: nil, mergeSentence: s.mergeSentence,
                            canMerge: s.canMerge, canSortByHand: s.canSortByHand,
                            sources: s.sources, targets: s.targets, suggested: s.suggested, slotWord: printer.slotName)
    }

    /// THE COLOUR QUESTION FOR A PRINTER THAT HAS ENOUGH COLOURS. The hub sends this only where there is a real decision (see
    /// `AdaptEngine._colour_mapping`); the app never invents the question. The suggestion is pre-filled and labelled as a
    /// suggestion with its reason, and when the printer cannot say what is loaded the sentence says so instead of pretending a
    /// match was made.
    static func mappingChoice(for printer: AdaptPrinterAnswer, _ m: AdaptColourMapping) -> ColourChoice {
        let sources = m.sources ?? [], targets = m.targets ?? []
        let sentence = "This uses \(sources.count) colours. Which of your \(printer.name)'s colours should each one go on?"
        return ColourChoice(printerId: printer.id, printerName: printer.name, sentence: sentence,
                            stateNote: m.basisSentence, paintedNote: nil, canMerge: false,
                            canSortByHand: sources.count >= 1 && targets.count >= 2,
                            sources: sources, targets: targets, suggested: m.suggested ?? [:],
                            isSuggestion: true, reasons: m.reasons ?? [:], basisSentence: m.basisSentence,
                            fileOrder: m.basis == "file_order", slotWord: printer.slotName)
    }

    /// Accept the suggestion exactly as shown. Sent as an explicit map (so what he saw is what is used) but NOT marked as
    /// told: he accepted a suggestion, he did not tell us what is in his tools.
    func useSuggestedColours() async {
        guard let c = colourChoice, c.isSuggestion,
              let p = inspection?.printerAnswers.first(where: { $0.id == c.printerId }) else { return }
        await adapt(printer: p, colourMap: c.suggested, told: false)
    }

    /// Set while the colour question is on screen.
    @Published private(set) var colourChoice: ColourChoice?
    /// While the customer is sorting the colours out themselves: file colour number to the loaded tool's slot. Starts as
    /// the hub's nearest-colour merge, so the first screen is already a sensible answer and every row can be changed.
    @Published private(set) var handMap: [Int: Int]?

    struct OfferRow: Hashable, Identifiable {
        var id: String { printer.id }
        var printer: AdaptPrinterAnswer
        /// What is said under the printer's name: the engine's own sentence for a refusal or an uncertain fit.
        var note: String?
        var actions: [OfferAction]
    }

    /// One row per printer, each decided on ITS OWN answer. A printer that cannot take the model says so in
    /// the engine's sentence and offers nothing; the others are untouched by it.
    var offerRows: [OfferRow] {
        (inspection?.printerAnswers ?? []).map { p in
            var actions: [OfferAction] = []
            var note: String?
            if p.isNative {
                note = p.offer ?? "Already prepared for your \(p.name)."
            } else if p.canAdapt {
                // A REAL COLOUR DECISION comes first when the hub says there is one (`colourMapping`); otherwise straight in.
                actions.append(OfferAction(printerId: p.id, label: Self.openLabel(p.name), option: nil,
                                           asksAboutColours: p.colourMapping != nil))
                if p.status == "unknown_fit" { note = p.reason }
            } else if p.colourShortfall != nil {
                // OPENING IS THE FIRST STEP, THE COLOUR QUESTION THE SECOND. No note here: the hub's sentence is a
                // colour decision, and that decision is not the headline.
                actions.append(OfferAction(printerId: p.id, label: Self.openLabel(p.name), option: nil, asksAboutColours: true))
            } else {
                note = p.reason ?? "Your \(p.name) can't take this."
                // An option is offered only if the API will take it (`AdaptOption.supported`).
                for o in p.takeableOptions {
                    actions.append(OfferAction(printerId: p.id, label: "Adapt for \(p.name) \(AdaptOption.label(o))", option: o))
                }
            }
            return OfferRow(printer: p, note: note, actions: actions)
        }
    }

    static func openLabel(_ printerName: String) -> String { "Open in Make for \(printerName)" }

    func start() async {
        // Already inspected and sitting on the offer: there is nothing to fetch, but the sole adaptation may
        // still be waiting to be started (the handed-over model arrives with its inspection already done).
        guard inspection == nil || phase == .loading else { await adaptSoleIfAsked(); return }
        guard let hub = hubProvider() else { phase = .unavailable; return }
        phase = .loading
        do {
            inspection = try await hub.inspectAdapt(path: path)
            phase = .offer
            await adaptSoleIfAsked()
        } catch HubError.notFound {
            phase = .unavailable
        } catch {
            phase = .failed((error as? HubError)?.message ?? error.localizedDescription)
        }
    }

    /// Starts `soleAction` once, and only when the caller asked for it. Never re-runs: after an adaptation has
    /// finished, "Leave it alone" and a swipe back to the offer must not silently start it again.
    private func adaptSoleIfAsked() async {
        guard autoAdapt, !autoAdapted, phase == .offer, let action = soleAction else { return }
        autoAdapted = true
        await adapt(action)
    }

    func backToOffer() {
        guard !running else { return }
        colourChoice = nil
        handMap = nil
        phase = inspection == nil ? .loading : .offer
    }

    // MARK: Apply

    func adapt(_ action: OfferAction) async {
        guard let p = inspection?.printerAnswers.first(where: { $0.id == action.printerId }) else { return }
        if action.asksAboutColours, let m = p.colourMapping {
            colourChoice = Self.mappingChoice(for: p, m)       // a question, not a start: nothing is sent
            return
        }
        if action.asksAboutColours, let s = p.colourShortfall {
            colourChoice = Self.colourChoice(for: p, s)        // a question, not a start: nothing is sent
            return
        }
        await adapt(printer: p, option: action.option)
    }

    /// The refusal screen's title. "Not for your U1" is for a file that truly cannot go there (nothing is offered). Anything
    /// the customer can do about it reads as a small change, not a dead end.
    static func refusalHeader(options: [String], printer: String?) -> String {
        let p = printer ?? "printer"
        if options.contains(AdaptOption.useNearestLegal) { return "One setting your \(p) can't take" }
        return options.isEmpty ? "Not for your \(p)" : "Needs a small change for your \(p)"
    }

    /// Merge to the colours it has: each of the file's colours to the nearest loaded one.
    func openMerged() async {
        guard let c = colourChoice, c.canMerge,
              let p = inspection?.printerAnswers.first(where: { $0.id == c.printerId }) else { return }
        await adapt(printer: p, option: AdaptOption.mergeColours)
    }

    /// Show the sort-it-out-myself screen, starting from the hub's nearest-colour merge.
    func beginSortingByHand() {
        guard let c = colourChoice, c.canSortByHand else { return }
        var m: [Int: Int] = [:]
        for src in c.sources {
            let suggested = c.suggested[String(src.slot)]
            m[src.slot] = c.targets.contains { $0.slot == suggested } ? suggested : c.targets.first?.slot
        }
        handMap = m
    }

    func setHand(colour: Int, to tool: Int) {
        guard handMap != nil, colourChoice?.targets.contains(where: { $0.slot == tool }) == true else { return }
        handMap?[colour] = tool
    }

    func leaveSortingByHand() { handMap = nil }

    /// Open it with exactly the assignment on screen.
    func openWithHandMap() async {
        guard let c = colourChoice, let m = handMap,
              let p = inspection?.printerAnswers.first(where: { $0.id == c.printerId }) else { return }
        await adapt(printer: p, colourMap: Dictionary(uniqueKeysWithValues: m.map { (String($0.key), $0.value) }), told: true)
    }

    /// The colour question's one answer that always works: open it printing in a single colour.
    func openInOneColour() async {
        guard let c = colourChoice,
              let p = inspection?.printerAnswers.first(where: { $0.id == c.printerId }) else { return }
        await adapt(printer: p, option: AdaptOption.oneColour)
    }

    /// `option` is sent to the hub as `option` and nothing else. One the API does not take is refused HERE,
    /// so no screen can offer it.
    func adapt(printer: AdaptPrinterAnswer, option: String? = nil, colourMap: [String: Int]? = nil, told: Bool = false) async {
        if let option, !AdaptOption.isTakeable(option) { return }
        guard !running else { return }
        running = true
        defer { running = false }
        colourChoice = nil
        handMap = nil
        lastApply = (printer, option, colourMap, told)
        preparedJobId = nil; slicedJobId = nil; sliceProblem = nil
        askedEdits = []                                    // a fresh adaptation starts with nothing asked
        numbersBeforeAsk = nil
        askProblem = nil
        guard hubProvider() != nil else { phase = .failed("Connect a hub in Settings first."); return }
        phase = .working(Working(printerName: printer.name))
        // slice: false. PREPARING NEVER SLICES: the file is converted and shown, and slicing is `sliceNow()`.
        let run = await execute(AdaptApplyRequest(path: path, printer: printer.id, option: option, modelRef: nil,
                                                  colourMap: colourMap, slice: false, colourMapTold: told ? true : nil),
                                printerName: printer.name) { [weak self] w in self?.phase = .working(w) }
        switch run {
        case .failed(let message): phase = .failed(message)
        case .finished(let job):
            phase = Self.outcome(of: job)
            if case .plan(let r) = phase, r.isPrepared { preparedJobId = job.jobId; PreparedSeeds.register(r) }
        case .cancelled: return
        }
    }

    enum Run {
        case finished(AdaptJob)
        case failed(String)
        case cancelled
    }

    /// Start the job and wait for it, reporting progress as it goes. The words of every failure are the hub's own.
    private func execute(_ request: AdaptApplyRequest, printerName: String, sliceJob: String? = nil,
                         progress: @escaping @MainActor (Working) -> Void) async -> Run {
        guard let hub = hubProvider() else { return .failed("Connect a hub in Settings first.") }
        var working = Working(printerName: printerName)
        progress(working)
        var job: AdaptJob
        do {
            if let sliceJob { job = try await hub.sliceAdaptJob(id: sliceJob) } else { job = try await hub.applyAdapt(request) }
        } catch HubError.notFound {
            if sliceJob != nil { return .failed("Your hub no longer has this prepared file. It may have restarted. Prepare it again, then slice it.") }
            return .failed("Your hub can't adapt models for \(printerName) right now.")
        } catch let HubError.unprocessable(f) {
            return .failed("\(f.reason) \(f.fix)".trimmingCharacters(in: .whitespaces))
        } catch {
            return .failed((error as? HubError)?.message ?? error.localizedDescription)
        }
        var misses = 0
        while !job.isFinished {
            working.steps = job.steps ?? working.steps
            working.message = job.progress?.message
            working.stage = job.progress?.stage
            working.elapsed = job.progress?.elapsedS ?? working.elapsed
            progress(working)
            await pause(pollInterval)
            if Task.isCancelled { return .cancelled }
            do {
                job = try await hub.adaptJob(id: job.jobId)
                misses = 0
            } catch HubError.notFound {
                return .failed("Your hub no longer has this job. It may have restarted. Try adapting again.")
            } catch {
                misses += 1
                if misses >= maxMisses { return .failed("Lost touch with your hub. The job may still be running there.") }
            }
        }
        return .finished(job)
    }

    // MARK: Slice (only ever because the customer asked)

    /// Slice the file that was prepared, exactly as prepared. NOTHING calls this but the customer's tap on "Slice it"
    /// (pinned by AdaptPrepareTests). The plan stays on screen while it runs; on success the plan becomes the sliced one
    /// (numbers, and the queue), on failure the prepared plan is still there with the hub's own words in `sliceProblem`.
    func sliceNow() async {
        guard case .plan(let prepared) = phase, prepared.isPrepared, let id = preparedJobId, !running, !slicing else { return }
        running = true; slicing = true; sliceProblem = nil
        defer { running = false; slicing = false }
        let run = await execute(AdaptApplyRequest(path: path, printer: lastApply?.printer.id ?? "", slice: true),
                                printerName: prepared.printerName ?? "your printer", sliceJob: id) { [weak self] w in self?.askWorking = w }
        askWorking = nil
        switch run {
        case .cancelled: return
        case .failed(let message): sliceProblem = message
        case .finished(let job):
            guard job.state == "done", let r = job.result, r.isReady else {
                // A refusal or failure found only by slicing (too tall, several plates, a limit): the hub's sentence. The
                // prepared file is untouched, so he can change something and try again.
                sliceProblem = job.result?.sentence ?? job.progress?.message ?? "Your hub finished, but sent no result."
                return
            }
            slicedJobId = job.jobId
            phase = .plan(r)
        }
    }

    // MARK: Ask

    /// Ask for a change in the customer's own words ("make this stronger"). The plan stays on screen throughout.
    /// -> true if the hub made a new slice (even one with nothing changed), false with `askProblem` set otherwise.
    @discardableResult
    func ask(_ request: String) async -> Bool {
        let text = request.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { askProblem = "Say what you want changed."; return false }
        return await reslice(request: text, asked: askedEdits)
    }

    /// Undo one change the AI made: the same slice again without that edit. No AI is involved.
    @discardableResult
    func undo(key: String) async -> Bool {
        await reslice(request: nil, asked: askedEdits.filter { $0.key != key })
    }

    /// Undo everything that was asked.
    @discardableResult
    func undoAll() async -> Bool { await reslice(request: nil, asked: []) }

    private func reslice(request: String?, asked: [AskEdit]) async -> Bool {
        guard case .plan(let before) = phase, let l = lastApply, !running else { return false }
        running = true
        defer { running = false }
        askProblem = nil
        // A change asked for on a file he has ALREADY sliced is sliced again, so he sees what it did to the time and the
        // filament. On a file he has not sliced it only prepares: asking is not asking to slice.
        let wasSliced = before.isReady
        let run = await execute(AdaptApplyRequest(path: path, printer: l.printer.id, option: l.option, modelRef: nil,
                                                  request: request, asked: asked, colourMap: l.colourMap, slice: wasSliced ? true : false,
                                                  colourMapTold: l.told ? true : nil),
                                printerName: l.printer.name) { [weak self] w in self?.askWorking = w }
        askWorking = nil
        switch run {
        case .cancelled: return false
        case .failed(let message):
            if message.contains("can't adapt models") { askUnsupported = true; askProblem = Self.askUnavailableReason }
            else { askProblem = message }
            return false
        case .finished(let job):
            guard job.state == "done", let r = job.result, wasSliced ? r.isReady : r.isPrepared else {
                // The hub's own sentence (an AI that could not answer comes back this way). The plan the customer was
                // looking at is still the right one, so it stays.
                askProblem = job.result?.sentence ?? job.progress?.message ?? "Your hub finished, but sent no result."
                return false
            }
            numbersBeforeAsk = before.numbers
            askedEdits = r.ai?.asked?.edits ?? []
            phase = .plan(r)
            preparedJobId = r.isPrepared ? job.jobId : nil      // a new preparation replaces the old; any earlier slice no longer matches
            PreparedSeeds.register(r)
            slicedJobId = r.isReady ? job.jobId : nil
            return true
        }
    }

    func clearAskProblem() { askProblem = nil }

    func retry() async {
        guard let l = lastApply else { await start(); return }
        await adapt(printer: l.printer, option: l.option, colourMap: l.colourMap, told: l.told)
    }

    /// Re-apply for the printer that refused, with the option the refusal offered.
    func choose(option: String) async {
        guard let l = lastApply else { return }
        // ON TOP OF what was already taken: a file refused for its colours and then for a value its printer cannot
        // take needs BOTH answers, and sending only the newest would bring the first refusal straight back.
        await adapt(printer: l.printer, option: AdaptOption.combined(l.option, adding: option), colourMap: l.colourMap, told: l.told)
    }

    /// A finished job becomes exactly one of three screens. Only a real, finished slice is ever a plan.
    nonisolated static func outcome(of job: AdaptJob) -> Phase {
        guard let r = job.result else {
            return .failed(job.progress?.message ?? "Your hub finished, but sent no result.")
        }
        if job.state == "done" && (r.isReady || r.isPrepared) { return .plan(r) }
        if r.status == "cannot" { return .refused(r) }
        return .failed(r.sentence)
    }
}

// MARK: - The plan card's words

/// What the plan card shows, as pure functions so the card's honesty is testable without a screen.
enum PlanCardLogic {
    struct Metric: Hashable, Identifiable {
        var id: String { label }
        var value: String
        var label: String
    }

    struct Row: Hashable, Identifiable {
        var id: String { title + "|" + (why ?? "") }
        var title: String
        var why: String?
    }

    struct Section: Hashable, Identifiable {
        var id: String { title }
        var title: String
        var rows: [Row]
    }

    /// Time, grams, layers, parts on the plate: only what the engine measured. A missing number is left out,
    /// never shown as a zero.
    static func metrics(_ n: AdaptNumbers?) -> [Metric] {
        guard let n else { return [] }
        var out: [Metric] = []
        if let t = n.timeText, !t.isEmpty { out.append(Metric(value: t, label: "Print time")) }
        if let g = n.filamentG { out.append(Metric(value: String(format: "%g g", g), label: "Filament")) }
        if let l = n.layers { out.append(Metric(value: "\(l)", label: "Layers")) }
        if let o = n.objectsOnPlate { out.append(Metric(value: "\(o)", label: "On the plate")) }
        return out
    }

    /// The changes, biggest first (the engine's own weights).
    static func orderedChanges(_ r: AdaptResult) -> [AdaptChange] {
        (r.changes ?? []).enumerated().sorted {
            ($0.element.weight ?? 0, -Double($0.offset)) > ($1.element.weight ?? 0, -Double($1.offset))
        }.map(\.element)
    }

    static let bigCount = 3
    static func bigChanges(_ r: AdaptResult) -> [AdaptChange] { Array(orderedChanges(r).prefix(bigCount)) }

    static func changeCountSentence(_ r: AdaptResult) -> String? {
        let k = (r.changes ?? []).count
        return k == 0 ? nil : "I changed \(k) thing\(k == 1 ? "" : "s")."
    }

    static func display(_ v: JSONValue?) -> String {
        switch v {
        case .string(let s): return s
        case .number(let d): return String(format: "%g", d)
        case .bool(let b): return b ? "on" : "off"
        case .array(let a): return a.map { display($0) }.joined(separator: ", ")
        case .null, nil: return "none"
        }
    }

    /// Everything behind "See all changes": every change sentence, then the engine's structured diff with the
    /// reason for each line where the engine gave one.
    static func sections(_ r: AdaptResult) -> [Section] {
        var out: [Section] = []
        let printer = r.printerName ?? "printer"
        let all = orderedChanges(r).map { Row(title: $0.text.prefix(1).uppercased() + $0.text.dropFirst(), why: nil) }
        if !all.isEmpty { out.append(Section(title: "What I changed", rows: all)) }
        guard let d = r.diff else { return out }
        var swapped: [Row] = []
        for s in d.identitySwaps ?? [] {
            swapped.append(Row(title: "\(s.key): \(display(s.fromValue)) to \(display(s.toValue))", why: "These name the printer, so they are your \(printer)'s."))
        }
        for s in d.gcodeSwaps ?? [] {
            swapped.append(Row(title: "\(s.key) replaced", why: "The start and end G-code belong to a specific printer."))
        }
        for s in d.machineValuesReplaced ?? [] {
            swapped.append(Row(title: "\(s.key): \(display(s.fromValue)) to \(display(s.toValue))", why: s.group.map { "Part of \($0)." }))
        }
        if !swapped.isEmpty { out.append(Section(title: "Replaced with your \(printer)'s own", rows: swapped)) }
        let colours = (d.slotRemaps ?? []).map { m -> Row in
            let to = m.targetName ?? m.targetColour ?? "nothing loaded"
            let why = [m.match.map { "Match: \($0)." }, (m.note?.isEmpty == false ? m.note : nil)].compactMap { $0 }.joined(separator: " ")
            return Row(title: "Colour \(m.sourceSlot ?? 0) to \(to)", why: why.isEmpty ? nil : why)
        }
        if !colours.isEmpty { out.append(Section(title: "Colours", rows: colours)) }
        let clamped = (d.valuesClamped ?? []).map {
            Row(title: "\($0.key): \(display($0.fromValue)) became \(display($0.toValue))", why: "Pulled inside what your \(printer) allows.")
        }
        if !clamped.isEmpty { out.append(Section(title: "Pulled inside your printer's limits", rows: clamped)) }
        let dropped = (d.keysDropped ?? []).map { Row(title: $0.key, why: $0.reason) }
        if !dropped.isEmpty { out.append(Section(title: "Left out", rows: dropped)) }
        if let n = d.unknownPreserved?.count, n > 0 {
            out.append(Section(title: "Kept, not applied", rows: [Row(title: "\(n) setting\(n == 1 ? "" : "s") I don't recognise",
                                                                    why: "They stay in the file exactly as they were, and are not used.")]))
        }
        return out
    }
}
