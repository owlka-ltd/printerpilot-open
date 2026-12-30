import SwiftUI

// THE ONE WAY TO ASK. Three places reach it (the Make tab, a design, a slice) and they all look the same: your own
// words in a box, a line saying what will happen, the hub's own sentence when it cannot, and what changed shown before
// anything is final, with a way to undo it. The menus stay complete; nothing here is the only way to do anything.

/// The box and its examples. `text` is the customer's own words, sent as typed.
struct AskField: View {
    @Binding var text: String
    let placeholder: String
    var examples: [String] = []
    var identifier: String = "askField"
    var disabled = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField(placeholder, text: $text, axis: .vertical)
                .lineLimit(2...5)
                .font(.ppBody)
                .padding(12)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.surface)
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.border, lineWidth: 1)))
                .disabled(disabled)
                .accessibilityIdentifier(identifier)
            if !examples.isEmpty {
                // Examples are only a way to type less: tapping one fills the box, it never sends anything.
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(examples, id: \.self) { e in
                            Button(e) { text = e }
                                .font(.ppCaptionSemi)
                                .ppSmall()
                                .disabled(disabled)
                                .accessibilityIdentifier("askExample-\(e)")
                        }
                    }
                }
            }
        }
    }
}

/// What the hub changed, one line each, in its words, with an undo where one is possible.
struct AskChangeList: View {
    let changes: [AskChange]
    var undo: ((AskChange) -> Void)?
    var undoDisabled = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(changes) { c in
                HStack(alignment: .top, spacing: 8) {
                    Text("\u{2022}").foregroundStyle(Theme.markStrong)
                    Text(c.sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    if let undo {
                        Button("Undo") { undo(c) }
                            .ppSmall()
                            .disabled(undoDisabled)
                            .accessibilityIdentifier("askUndo-\(c.key)")
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("askChange-\(c.key)")
            }
        }
    }
}

/// A change the hub refused, with its reason. Never hidden: someone who asked for two things and got one is told which.
struct AskRefusedList: View {
    let refused: [AskRefusedEdit]
    var body: some View {
        if !refused.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                Text("NOT CHANGED").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                ForEach(refused) { r in
                    Text("\(r.name): \(r.reason)").font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("askRefused")
        }
    }
}

// MARK: - Ask for a design

@MainActor
final class AskDesignModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case working
        /// Nothing was made. The hub's own sentence, which says why and what it can do instead.
        case refused(String)
        /// The hub could not be asked at all (no AI set up, not signed in, unreachable): its sentence.
        case failed(String)
        case made(CadRevision, String)

        static func == (a: Phase, b: Phase) -> Bool {
            switch (a, b) {
            case (.idle, .idle), (.working, .working): return true
            case (.refused(let x), .refused(let y)), (.failed(let x), .failed(let y)): return x == y
            case (.made(let r, let m), .made(let s, let n)): return r == s && m == n
            default: return false
            }
        }
    }

    @Published var request = ""
    @Published private(set) var phase: Phase = .idle
    @Published private(set) var capabilities: AskCapabilities?
    /// The printers to check the design against, and the one chosen. The hub makes nothing without a printer when there are
    /// several ("choose a printer and ask again"), so the screen asks which; the only printer, or the one he last used in
    /// the 3D viewer, is already chosen.
    @Published private(set) var printers: [Printer] = []
    @Published var printerId: String? {
        didSet {
            guard let door = waitingForPrinter, printerId != nil else { return }
            waitingForPrinter = nil
            if door == .few { showingOptions = true } else { Task { await submit() } }
        }
    }
    /// "Make it" or "Show me a few to choose from".
    enum Door { case one, few }
    /// What was asked for before a printer was chosen: the screen says so, and goes on once one is.
    @Published private(set) var waitingForPrinter: Door?
    /// The several-designs screen is up.
    @Published var showingOptions = false
    private let hub: () -> HubAPI?
    private var working = false

    init(hub: @escaping () -> HubAPI?) { self.hub = hub }

    func loadCapabilities() async {
        capabilities = try? await hub()?.askCapabilities()
    }

    func loadPrinters() async {
        printers = (try? await hub()?.printers()) ?? []
        if printerId == nil || !printers.contains(where: { $0.id == printerId }) {
            printerId = ViewerPrinterChoice.initial(context: nil, remembered: UserDefaults.standard.string(forKey: ViewerPrinterChoice.rememberedKey),
                                                    printers: printers)
        }
    }

    /// With several printers and none chosen, the hub would refuse: so both buttons ask for a choice first.
    var needsPrinter: Bool { printers.count > 1 && printerId == nil }

    var canSubmit: Bool { !request.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !working }

    /// "Show me a few to choose from". With several printers and none chosen the hub builds no designs, so ask first.
    func askForOptions() {
        if needsPrinter { waitingForPrinter = .few } else { showingOptions = true }
    }

    /// "Make it".
    func makeIt() async {
        if needsPrinter { waitingForPrinter = .one } else { await submit() }
    }

    func submit() async {
        let text = request.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !working else { return }
        guard let h = hub() else { phase = .failed("Connect your Mac first."); return }
        working = true
        phase = .working
        defer { working = false }
        do {
            let a = try await h.askDesign(request: text, printer: printerId)
            if a.created, let rev = a.revision { phase = .made(rev, a.message) }
            else { phase = .refused(a.message.isEmpty ? "I could not make that, and the hub did not say why. Nothing was made." : a.message) }
        } catch HubError.notFound {
            phase = .failed(AdaptFlowModel.askUnavailableReason + " You can still start from a shape.")
        } catch {
            phase = .failed((error as? HubError)?.message ?? error.localizedDescription)
        }
    }

    func reset() { phase = .idle }
}

/// "Describe what you want", from the Make tab or the designs list.
struct AskDesignSheet: View {
    @StateObject private var model: AskDesignModel
    private let hub: () -> HubAPI?
    @Environment(\.dismiss) private var dismiss
    // THE DESK TIDY IS GONE, ENTIRELY. It had already come off the top menu and survived as a worked example under this
    // box; he has now dropped the feature, not just its menu row. `DeskTidyView.swift`, `HubModelsDeskTidy.swift` and
    // `MockHubDeskTidy.swift` are deleted, as are `HubAPI.deskTidyOptions` and
    // `HubAPI.createCadDesign(optionSet:option:printer:)` -- the second was reachable from the desk tidy and from
    // nothing else. The desk tidy survives only as one EXAMPLE SENTENCE in the ask field below, which is a prompt a
    // customer can type and not a feature with a screen behind it.
    //
    // `@EnvironmentObject var store: HubStore` went with it: the printer list was passed to the desk tidy brief
    // and this screen reads nothing else from the store.

    init(hub: @escaping () -> HubAPI?) {
        self.hub = hub
        _model = StateObject(wrappedValue: AskDesignModel(hub: hub))
    }

    var body: some View {
        NavigationStack {
            Group {
                if case .made(let rev, let message) = model.phase {
                    DesignResultView(revision: rev, hub: hub, madeFromAsk: message, onDiscarded: { model.reset() })
                } else {
                    form
                }
            }
            .navigationTitle(model.phase.isMade ? "Built" : "Describe it")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                // Once built, the result screen has its own Done; two would be two ways out of one screen.
                if !model.phase.isMade {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("Close") { dismiss() }.accessibilityIdentifier("askDesignClose")
                    }
                }
            }
        }
        .task { await model.loadCapabilities(); await model.loadPrinters() }
        .presentationDetents([.large])
        .interactiveDismissDisabled(model.phase == .working)
    }

    private var form: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("Say what you want in a sentence.").font(.ppTitle).foregroundStyle(Theme.text)
                // THESE TWO SENTENCES BECAME FALSE and they are corrected rather than redesigned. "Picks a shape" was
                // true while this screen reached a catalogue of ready-made shapes. It now reaches the generator: the
                // Mac writes the geometry for what you described, runs it and checks the result, and only falls back
                // to a ready-made shape when it cannot — which it then says. Leaving the old wording would promise
                // one thing and deliver another, and the fallback's own sentence ("this is NOT the thing you
                // described") would contradict the screen it appears on. No layout, no new view and no progress
                // display: what the customer sees during a long wait is a separate decision and is the user's to
                // make.
                Text("Your Mac designs what you describe, builds it and checks it will print. You will see what it made, and you can undo it.")
                    .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                // ONE OF THESE IS WHAT IS LEFT OF THE DESK TIDY, and deliberately: an example sentence the
                // customer can type is the generator doing its job, not a feature with its own screen. The
                // dedicated flow is deleted (see the note at the top of this type).
                AskField(text: $model.request, placeholder: "A 40 mm hook that holds a broom handle",
                         examples: ["A desk tidy: a pen pot, a sticky-note tray and a paper slot in one piece",
                                    "A tray for pens, 120 mm long", "A round coaster, 90 mm", "A star keyring"],
                         identifier: "askDesignField", disabled: model.phase == .working)
                if let note = model.capabilities?.aiNote, !note.isEmpty, model.capabilities?.aiReady == false {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("askDesignNote")
                }
                switch model.phase {
                case .working:
                    HStack(spacing: 10) {
                        ProgressView().tint(Theme.mark)
                        // "This can take a minute" is still honest for THIS call: measured 19, 21, 48 and 69 seconds
                        // on four real briefs. It would not be honest for asking for several designs at once, which
                        // took 144 to 294 seconds — that screen does not exist yet and will need its own words.
                        Text("Designing it, building it and checking it will print. This can take a minute.")
                            .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityIdentifier("askDesignWorking")
                case .refused(let message):
                    Card(padding: 14) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("I did not make anything").font(.ppHeadline).foregroundStyle(Theme.text)
                            Text(message).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            if let can = model.capabilities?.design?.can {
                                Text(can).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                            ForEach(model.capabilities?.design?.cannot ?? [], id: \.self) { c in
                                Text("\u{2022} \(c)").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            Text("You can always start from a shape yourself.").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("askDesignRefused")
                case .failed(let message):
                    Card(padding: 14) {
                        Text(message).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityIdentifier("askDesignFailed")
                default: EmptyView()
                }
                if model.waitingForPrinter != nil {
                    Card(padding: 14) {
                        Text("Choose a printer first, just below. The design is checked against its bed.")
                            .font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityIdentifier("askDesignChoosePrinter")
                }
                if model.printers.count > 1 {
                    // WHICH PRINTER: the design is checked against that printer's bed.
                    Menu {
                        ForEach(model.printers) { p in
                            Button(p.name) { model.printerId = p.id }
                                .accessibilityIdentifier("askDesignPrinter-\(p.id)")
                        }
                    } label: {
                        Label("For: " + (model.printers.first { $0.id == model.printerId }?.name ?? "choose a printer"),
                              systemImage: "printer")
                    }
                    .ppSecondary()
                    .disabled(model.phase == .working)
                    .accessibilityIdentifier("askDesignPrinter")
                }
                Button("Make it") { Task { await model.makeIt() } }
                    .ppPrimary()
                    .disabled(!model.canSubmit)
                    .accessibilityIdentifier("askDesignSubmit")
                // SEVERAL TO CHOOSE FROM, with the same words: the Mac writes three to five different designs and the
                // customer picks one (`CadDesignOptionsView`). Slower, so it is the second button, not the first.
                Button { model.askForOptions() } label: {
                    Label("Show me a few to choose from", systemImage: "square.grid.2x2")
                }
                .ppSecondary()
                .disabled(model.phase == .working)
                .accessibilityIdentifier("askDesignOptionsDoor")
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationDestination(isPresented: $model.showingOptions) {
            CadDesignOptionsView(request: model.request, hub: hub, printer: model.printerId)
        }
    }
}

private extension AskDesignModel.Phase {
    var isMade: Bool { if case .made = self { return true } else { return false } }
}

// MARK: - Ask for a change to a design, undo it, and ask why

@MainActor
final class DesignAskModel: ObservableObject {
    @Published private(set) var revision: CadRevision
    @Published var request = ""
    @Published private(set) var working = false
    /// The hub's own sentence when it could not do something, or did nothing and said why.
    @Published private(set) var notice: String?
    @Published private(set) var noticeIsProblem = false
    /// Set once the hub has discarded the design: the screen closes.
    @Published private(set) var discarded = false
    private let hub: () -> HubAPI?

    init(revision: CadRevision, hub: @escaping () -> HubAPI?) {
        self.revision = revision
        self.hub = hub
    }

    /// The hub marks a version the AI made, so the way back is offered for exactly those.
    var madeByAI: Bool { revision.source == "ai" }
    /// A first version made by the AI has nothing before it: undoing it means not having the design.
    var undoLabel: String? {
        guard madeByAI else { return nil }
        return revision.previous == nil ? "Discard this design" : "Undo this change"
    }

    func ask() async {
        let text = request.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !working, let h = hub() else { return }
        working = true; notice = nil
        defer { working = false }
        do {
            let r = try await h.reviseCadDesign(design: revision.design, instruction: text)
            if r.changed, let new = r.revision { revision = new; request = ""; noticeIsProblem = false }
            else { notice = r.message.isEmpty ? "Nothing was changed." : r.message; noticeIsProblem = false }
        } catch HubError.notFound {
            notice = AdaptFlowModel.askUnavailableReason; noticeIsProblem = true
        } catch {
            notice = (error as? HubError)?.message ?? error.localizedDescription; noticeIsProblem = true
        }
    }

    /// Go back to ANY older version (the versions card): the hub makes a new version with that one's steps, and it is shown.
    func revert(to old: String) async {
        guard !working, let h = hub() else { return }
        working = true; notice = nil
        defer { working = false }
        do {
            revision = try await h.revertCadDesign(design: revision.design, to: old)
            noticeIsProblem = false
            notice = "Went back to that version. It is saved as a new version, so nothing was lost."
        } catch {
            notice = (error as? HubError)?.message ?? error.localizedDescription; noticeIsProblem = true
        }
    }

    func undo() async {
        guard madeByAI, !working, let h = hub() else { return }
        working = true; notice = nil
        defer { working = false }
        do {
            if let previous = revision.previous {
                revision = try await h.revertCadDesign(design: revision.design, to: previous)
                noticeIsProblem = false
            } else {
                try await h.discardAskedDesign(id: revision.design)
                discarded = true
            }
        } catch {
            notice = (error as? HubError)?.message ?? error.localizedDescription; noticeIsProblem = true
        }
    }
}

struct DesignAskCard: View {
    @ObservedObject var model: DesignAskModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if model.madeByAI { chosen }
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("Ask for a change").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text("Change the sizes in your own words. It can change the numbers of this design, nothing else.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    AskField(text: $model.request, placeholder: "Make the arm longer", examples: ["Make it taller", "Make the walls thicker"],
                             identifier: "askChangeField", disabled: model.working)
                    Button("Ask") { Task { await model.ask() } }
                        .ppPrimary()
                        .disabled(model.working || model.request.trimmingCharacters(in: .whitespaces).isEmpty)
                        .accessibilityIdentifier("askChangeSubmit")
                    if model.working {
                        HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text("Working on it...").font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                    if let n = model.notice {
                        Text(n).font(.ppBody).foregroundStyle(model.noticeIsProblem ? Theme.danger : Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("askChangeNotice")
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("designAskCard")
        }
    }

    /// What the AI chose, from what the hub computed for this version, with the way back.
    private var chosen: some View {
        Card(padding: 14, fill: Theme.tintMark) {
            VStack(alignment: .leading, spacing: 8) {
                Text("MADE BY THE AI").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                if let intent = model.revision.intent, !intent.isEmpty {
                    Text("You asked: \u{201C}\(intent)\u{201D}").font(.ppBody).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let shape = model.revision.ai?.shapeName {
                    Text("It chose: \(shape)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                }
                if let changes = model.revision.ai?.changes, !changes.isEmpty {
                    AskChangeList(changes: changes)
                } else if model.revision.ai?.shapeName != nil {
                    Text("At the shape's standard sizes.").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                if let why = model.revision.ai?.rationale, !why.isEmpty {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                if let label = model.undoLabel {
                    Button(label) { Task { await model.undo() } }
                        .ppSecondary()
                        .disabled(model.working)
                        .accessibilityIdentifier("askUndoDesign")
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("askMadeByAI")
    }
}

// MARK: - Ask why

@MainActor
final class AskWhyModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case working
        case answered(AskWhyAnswer)
        case failed(String)
    }
    @Published private(set) var phase: Phase = .idle
    @Published var question = ""
    private let hub: () -> HubAPI?
    let subject: AskWhySubject

    init(subject: AskWhySubject, hub: @escaping () -> HubAPI?) { self.subject = subject; self.hub = hub }

    func ask(_ q: String? = nil) async {
        let text = (q ?? question).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, phase != .working else { return }
        guard let h = hub() else { phase = .failed("Connect your Mac first."); return }
        question = text
        phase = .working
        do { phase = .answered(try await h.askWhy(question: text, subject: subject)) }
        catch HubError.notFound { phase = .failed("This hub can't answer questions like that yet.") }
        catch { phase = .failed((error as? HubError)?.message ?? error.localizedDescription) }
    }
}

/// "Why?": answered from what the hub recorded, with the facts shown under the answer so it can be checked. It changes nothing.
struct AskWhyCard: View {
    @StateObject private var model: AskWhyModel
    let suggestions: [String]
    let title: String

    init(subject: AskWhySubject, hub: @escaping () -> HubAPI?, title: String = "Ask why", suggestions: [String]) {
        _model = StateObject(wrappedValue: AskWhyModel(subject: subject, hub: hub))
        self.title = title
        self.suggestions = suggestions
    }

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text(title).font(.ppHeadline).foregroundStyle(Theme.text)
                AskField(text: $model.question, placeholder: suggestions.first ?? "Why?", examples: suggestions,
                         identifier: "askWhyField", disabled: model.phase == .working)
                Button("Ask") { Task { await model.ask() } }
                    .ppSecondary()
                    .disabled(model.phase == .working || model.question.trimmingCharacters(in: .whitespaces).isEmpty)
                    .accessibilityIdentifier("askWhySubmit")
                switch model.phase {
                case .working:
                    HStack(spacing: 8) { ProgressView().tint(Theme.mark); Text("Looking at what was recorded...").font(.ppCaption).foregroundStyle(Theme.muted) }
                case .failed(let m):
                    Text(m).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("askWhyFailed")
                case .answered(let a):
                    VStack(alignment: .leading, spacing: 8) {
                        Text(a.answer).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("askWhyAnswer")
                        if let facts = a.facts?.facts, !facts.isEmpty {
                            DisclosureGroup("What this is based on") {
                                VStack(alignment: .leading, spacing: 4) {
                                    ForEach(facts) { f in
                                        Text(f.shownValue.map { "\(f.label): \($0)" } ?? f.label)
                                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                                .padding(.top, 4)
                            }
                            .font(.ppCaptionSemi).tint(Theme.mark)
                        }
                        Text("Nothing was changed.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                case .idle: EmptyView()
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("askWhyCard")
    }
}

// MARK: - Ask for a change to a slice

/// What the customer asked for on the plan card, what the hub accepted, what it refused, and what it did to time and
/// filament. Each accepted change can be undone on its own.
struct AdaptAskedCard: View {
    @ObservedObject var model: AdaptFlowModel
    let result: AdaptResult

    var body: some View {
        if let asked = result.ai?.asked, hasSomethingToShow(asked) {
            Card(padding: 14, fill: Theme.tintMark) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("AS YOU ASKED").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                    if let r = asked.request, !r.isEmpty {
                        Text("\u{201C}\(r)\u{201D}").font(.ppBodyMedium).foregroundStyle(Theme.text)
                    }
                    if let refused = asked.refused, !refused.isEmpty {
                        Text(refused).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                    let changes = asked.changes ?? []
                    if !changes.isEmpty {
                        AskChangeList(changes: changes, undo: { c in Task { await model.undo(key: c.key) } },
                                      undoDisabled: model.askWorking != nil)
                        let lines = AskDelta.lines(before: model.numbersBeforeAsk, after: result.numbers)
                        if !lines.isEmpty {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("WHAT IT DID").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                                ForEach(lines, id: \.self) { Text($0).font(.ppBody).foregroundStyle(Theme.text) }
                                Text("Compared with the slice before you asked. When you ask, the assistant's own automatic adjustments are not repeated, so this can differ a little from your first plan.")
                                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                            .accessibilityElement(children: .combine)
                            .accessibilityIdentifier("askDelta")
                        }
                        if changes.count > 1 {
                            Button("Undo everything I asked") { Task { await model.undoAll() } }
                                .ppSecondary()
                                .disabled(model.askWorking != nil)
                                .accessibilityIdentifier("askUndoAll")
                        }
                    } else if asked.refused == nil, let m = asked.message, !m.isEmpty {
                        Text(m).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                    AskRefusedList(refused: asked.refusedEdits ?? [])
                    // NOT APPLIED, AND SAID SO. This path cannot take a yes, so a held change is left out here; it is
                    // listed with where to go, and never dropped.
                    ForEach(asked.needsConfirmation ?? []) { h in
                        VStack(alignment: .leading, spacing: 4) {
                            Text("NOT APPLIED: \(h.name)").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.warning)
                            if let r = h.gate?.reason, !r.isEmpty {
                                Text(r).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            }
                            Text("It needs your yes, and this screen cannot take one. Choose Slice a model, then Ask for a change, and ask for it there.")
                                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("adaptAskedHeld-\(h.key)")
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("adaptAsked")
        }
    }

    private func hasSomethingToShow(_ a: AdaptAsked) -> Bool {
        !(a.changes ?? []).isEmpty || !(a.refusedEdits ?? []).isEmpty || !(a.needsConfirmation ?? []).isEmpty || a.refused != nil || (a.request?.isEmpty == false)
    }
}

/// The sheet behind "Ask for something different".
struct AskChangeSheet: View {
    @ObservedObject var model: AdaptFlowModel
    @State private var text = ""
    @State private var asked = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Ask for something different").font(.ppTitle).foregroundStyle(Theme.text)
                    Text("Say what you want, like \u{201C}make it stronger\u{201D}. Your Mac proposes changes to the print settings, checks each one against what your printer allows, and slices again so you can see what it did. You can undo any change.")
                        .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    AskField(text: $text, placeholder: "Make it stronger",
                             examples: ["Make it stronger", "Use less filament", "Print it faster", "Make the surface smoother"],
                             identifier: "askSliceField", disabled: model.askWorking != nil)
                    if let w = model.askWorking {
                        AdaptProgressView(working: w)
                    }
                    if let p = model.askProblem {
                        Card(padding: 14) {
                            Text(p).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityIdentifier("askSliceProblem")
                    }
                    if asked, model.askProblem == nil, model.askWorking == nil, case .plan(let r) = model.phase {
                        AdaptAskedCard(model: model, result: r)
                    }
                    Button("Ask") {
                        asked = true
                        Task { await model.ask(text) }
                    }
                    .ppPrimary()
                    .disabled(model.askWorking != nil || text.trimmingCharacters(in: .whitespaces).isEmpty)
                    .accessibilityIdentifier("askSliceSubmit")
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Ask")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { model.clearAskProblem(); dismiss() }.accessibilityIdentifier("askSliceDone")
                }
            }
        }
        .presentationDetents([.large])
        .interactiveDismissDisabled(model.askWorking != nil)
    }
}
