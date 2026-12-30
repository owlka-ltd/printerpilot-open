import SwiftUI

/// "SHOW ME A FEW TO CHOOSE FROM" (`POST /v1/ask/design/options`). Describe a part; the Mac's AI writes three to five genuinely
/// different designs, builds each one and checks it will print; every one comes back with its picture, its size and a plain
/// title. Pick one to start from, or throw them all away and say what to do differently. Nothing is a design until one is
/// chosen, and the hub keeps nothing it was not asked to keep.
///
/// THE AI IS THE CUSTOMER'S OWN SUBSCRIPTION ON THEIR MAC. This screen never asks for a key: when the Mac has no AI set up it
/// shows the hub's own sentence about how to set it up there (`AskCapabilities.aiNote`), exactly as "Describe it" does.
///
/// WHERE A CHOSEN DESIGN OPENS. A design built from steps opens in the step list. Every design this route makes today is a
/// program the AI wrote (the hub stores it as `{ops: [], generated: {script}}`), which has NO steps to edit one at a time, so
/// it opens on its result instead -- model, checks, slice, save, ask for a change in words -- and the screen says why rather
/// than opening an empty step list that would look like the design had been lost.
@MainActor
final class CadDesignOptionsModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case working
        /// None got through; the hub's own words.
        case refused(String)
        /// The hub could not be asked (no AI, not reachable); its words.
        case failed(String)
        case offered
    }

    @Published var request: String
    /// What to do differently, said after "none of these".
    @Published var answers = ""
    @Published private(set) var phase: Phase = .idle
    @Published private(set) var offer: CadDesignOptions?
    /// Each option's picture as it arrives, by option number.
    @Published private(set) var pictures: [Int: UIImage] = [:]
    @Published private(set) var pictureProblems: [Int: String] = [:]
    @Published private(set) var choosing: Int?
    @Published private(set) var problem: String?
    @Published private(set) var chosen: CadRevision?
    @Published private(set) var capabilities: AskCapabilities?
    /// Set by the first ask: from then on the screen offers "what should be different?" for the next one.
    @Published private(set) var askedOnce = false
    /// The printer the designs are checked against (the hub needs one when there are several). nil: the hub's own default.
    var printer: String?
    private let hub: () -> HubAPI?
    private let render: @MainActor (Data) -> UIImage?

    init(request: String = "", hub: @escaping () -> HubAPI?,
         render: @escaping @MainActor (Data) -> UIImage? = { ShapeThumbnailRenderer.image(stl: $0) }) {
        self.request = request; self.hub = hub; self.render = render
    }

    var trimmed: String { request.trimmingCharacters(in: .whitespacesAndNewlines) }
    var canAsk: Bool { !trimmed.isEmpty && phase != .working && choosing == nil }

    func loadCapabilities() async { capabilities = try? await hub()?.askCapabilities() }

    /// Ask for the designs. A set already on offer is thrown away first: asking again means none of those.
    func ask() async {
        guard canAsk else { return }
        guard let h = hub() else { phase = .failed("Connect your Mac first."); return }
        await discardHeld()
        askedOnce = true
        phase = .working; problem = nil; pictures = [:]; pictureProblems = [:]
        do {
            let o = try await h.askDesignOptions(request: trimmed, printer: printer, count: nil,
                                                 answers: answers.trimmingCharacters(in: .whitespacesAndNewlines))
            guard o.optionSet != nil, !o.options.isEmpty else {
                phase = .refused(o.message.isEmpty ? "None of the designs got through the checks, and the hub did not say why. Nothing was made." : o.message)
                return
            }
            offer = o
            phase = .offered
            await loadPictures()
        } catch HubError.notFound {
            phase = .failed("Your Mac needs a PrinterPilot update to offer several designs. You can still describe one, or start from a shape.")
        } catch {
            phase = .failed((error as? HubError)?.message ?? error.localizedDescription)
        }
    }

    func loadPictures() async {
        guard let o = offer, let sid = o.optionSet, let h = hub() else { return }
        for opt in o.options {
            do {
                let stl = try await h.designOptionModel(optionSet: sid, option: opt.n)
                guard offer?.optionSet == sid else { return }          // asked again meanwhile
                if let img = render(stl) { pictures[opt.n] = img } else { pictureProblems[opt.n] = "The picture could not be drawn." }
            } catch {
                pictureProblems[opt.n] = (error as? HubError)?.message ?? error.localizedDescription
            }
        }
    }

    /// The chosen option becomes a design; the hub throws the rest away.
    func choose(_ n: Int) async {
        guard let sid = offer?.optionSet, choosing == nil, let h = hub() else { return }
        choosing = n; problem = nil
        defer { choosing = nil }
        do {
            chosen = try await h.chooseDesignOption(optionSet: sid, option: n)
            offer = nil
        } catch {
            problem = (error as? HubError)?.message ?? error.localizedDescription
        }
    }

    /// None of these: the set is thrown away, and the screen asks what to do differently.
    func noneOfThese() async {
        await discardHeld()
        phase = .idle
    }

    /// Leaving without choosing throws the set away, so nothing is left on the Mac that nobody asked to keep.
    func discardHeld() async {
        guard let sid = offer?.optionSet else { return }
        offer = nil
        try? await hub()?.discardDesignOptions(optionSet: sid)
    }

    /// A design made of steps opens in the step list; one the AI wrote as a program has none, so it opens on its result.
    static func opensInStepList(_ rev: CadRevision) -> Bool {
        guard let d = CadPartDraft(partDocument: rev.partDocument) else { return false }
        return !d.steps.isEmpty
    }

    static let noStepsNote = "The AI wrote this design as a program, so it has no steps to change one at a time. It is saved in your designs: slice it, save a file, or ask for a change in your own words."
}

struct CadDesignOptionsView: View {
    @StateObject private var model: CadDesignOptionsModel
    let hub: () -> HubAPI?
    @State private var openSteps: Opened?
    @State private var openResult: Opened?

    /// A chosen design on its way to the next screen. Identified by the hand-over, not the revision, which is only Equatable.
    struct Opened: Identifiable, Hashable {
        let id = UUID()
        let revision: CadRevision
        static func == (a: Opened, b: Opened) -> Bool { a.id == b.id }
        func hash(into h: inout Hasher) { h.combine(id) }
    }

    init(request: String = "", hub: @escaping () -> HubAPI?, printer: String? = nil, model: CadDesignOptionsModel? = nil) {
        self.hub = hub
        let made = CadDesignOptionsModel(request: request, hub: hub)
        made.printer = printer
        _model = StateObject(wrappedValue: model ?? made)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("A few designs to choose from").font(.ppTitle).foregroundStyle(Theme.text)
                Text("Describe the part. Your Mac writes several different designs, builds each one and checks it will print. Pick the one closest to what you want.")
                    .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                AskField(text: $model.request, placeholder: "A desk tidy for pens and sticky notes",
                         examples: ["A stand for my phone", "A hook for a broom handle", "A box for SD cards"],
                         identifier: "optionsField", disabled: model.phase == .working)
                if let note = model.capabilities?.aiNote, !note.isEmpty, model.capabilities?.aiReady == false {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("optionsAINote")
                }
                if model.askedOnce, model.phase != .working, model.phase != .offered { differentlyField }
                status
                if model.phase != .offered {
                    Button(model.phase == .working ? "Designing…" : "Show me designs") { Task { await model.ask() } }
                        .ppPrimary().disabled(!model.canAsk)
                        .accessibilityIdentifier("optionsAsk")
                }
                if let o = model.offer, model.phase == .offered { offered(o) }
                if let p = model.problem {
                    Text(p).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("optionsProblem")
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("Choose a design")
        .navigationBarTitleDisplayMode(.inline)
        .task { await model.loadCapabilities() }
        .onDisappear { Task { await model.discardHeld() } }
        .onChange(of: model.chosen) { _, rev in
            guard let rev else { return }
            if CadDesignOptionsModel.opensInStepList(rev) { openSteps = Opened(revision: rev) } else { openResult = Opened(revision: rev) }
        }
        .fullScreenCover(item: $openSteps) { o in CadWorkbenchView(hub: hub, opening: o.revision) }
        .navigationDestination(item: $openResult) { o in
            VStack(spacing: 0) {
                Text(CadDesignOptionsModel.noStepsNote).font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Theme.pad).padding(.vertical, 8)
                    .accessibilityIdentifier("optionsNoStepsNote")
                DesignResultView(revision: o.revision, hub: hub)
            }
            .ppScreen()
        }
        .accessibilityIdentifier("designOptions")
    }

    private var differentlyField: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("What should be different? (optional)").font(.ppCaptionSemi).foregroundStyle(Theme.text)
            TextField("Taller, with a slot for a phone", text: $model.answers, axis: .vertical)
                .font(.ppBody).lineLimit(1...3)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
                .accessibilityIdentifier("optionsAnswers")
        }
    }

    @ViewBuilder private var status: some View {
        switch model.phase {
        case .working:
            HStack(spacing: 10) {
                ProgressView().tint(Theme.mark)
                // MEASURED: 144 to 294 seconds for a real brief (`AskTimeouts.measuredWorstOptions`), so "a minute" would be untrue.
                Text("Your Mac is writing several designs, building each one and checking it will print. This takes a few minutes; you can leave this screen open.")
                    .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("optionsWorking")
        case .refused(let m):
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("No designs this time").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(m).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("optionsRefused")
        case .failed(let m):
            Card(padding: 14) { Text(m).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true) }
                .accessibilityIdentifier("optionsFailed")
        default:
            EmptyView()
        }
    }

    private func offered(_ o: CadDesignOptions) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if !o.message.isEmpty { Text(o.message).font(.ppBodyMedium).foregroundStyle(Theme.text).accessibilityIdentifier("optionsMessage") }
            ForEach(o.notes, id: \.self) { n in Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
            ForEach(o.options) { opt in card(opt) }
            if let q = o.question { Text(q).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true) }
            ForEach(o.questions, id: \.self) { q in
                Text("\u{2022} \(q)").font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            Button("None of these") { Task { await model.noneOfThese() } }
                .ppSecondary().disabled(model.choosing != nil)
                .accessibilityIdentifier("optionsNone")
            if let w = o.otherwise { Text(w).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
        }
    }

    private func card(_ opt: CadDesignOption) -> some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                ZStack {
                    RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.chartSurface)
                    if let img = model.pictures[opt.n] {
                        // Every picture opens when tapped (`PictureViewer`), as everywhere else in the app.
                        Image(uiImage: img).resizable().scaledToFit().padding(6)
                            .opensFullScreen(image: img, title: opt.title)
                            .accessibilityLabel("A picture of \(opt.title)")
                            .accessibilityIdentifier("optionPicture-\(opt.n)")
                    } else if let why = model.pictureProblems[opt.n] {
                        Text(why).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(12)
                            .accessibilityIdentifier("optionPictureProblem-\(opt.n)")
                    } else {
                        ProgressView().tint(Theme.mark)
                    }
                }
                .frame(height: 170)
                Text(opt.title).font(.ppHeadline).foregroundStyle(Theme.text)
                if let size = opt.sizeText {                   // the hub's measurement of the part that was checked
                    Text(size).font(.ppBodyMedium).foregroundStyle(Theme.markStrong).accessibilityIdentifier("optionSize-\(opt.n)")
                }
                if let a = opt.approach, !a.isEmpty {
                    Text(a).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                if let s = opt.summary, !s.isEmpty {
                    Text(s).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Button(model.choosing == opt.n ? "Starting…" : "Start from this one") { Task { await model.choose(opt.n) } }
                    .ppPrimary().disabled(model.choosing != nil)
                    .accessibilityIdentifier("optionChoose-\(opt.n)")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("option-\(opt.n)")
    }
}
