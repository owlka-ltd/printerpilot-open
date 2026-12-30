import SwiftUI

/// Start a design: browse or search the library of shapes the Mac offers, set it up with a live 3D view, and build it.
///
/// EVERY NUMBER IS IN MILLIMETRES AND SAYS SO. The hub's whole vocabulary is millimetres and degrees, and a 3D printer
/// customer thinks in millimetres, so there is no unit picker and nothing to get wrong. Each setting is a slider with the
/// range the Mac allows and a value you can type, because a typo in a size is a wasted build.
///
/// NOTHING IN HERE NAMES A SHAPE. The list, the categories, the settings, their ranges and their words all come from the
/// Mac (`ShapeLibrary`), so a shape added there appears here with no change to the app.
struct NewDesignSheet: View {
    @ObservedObject var model: DesignModel
    @ObservedObject var library: ShapeLibrary
    let hub: () -> HubAPI?
    let built: (CadRevision) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var path: [ShapeSpec] = []

    var body: some View {
        NavigationStack(path: $path) {
            ShapePickerView(library: library) { path.append($0) }
                .navigationTitle("Start from a shape")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button(role: .close) { dismiss() }.accessibilityLabel("Close")
                            .accessibilityIdentifier("newDesignClose")
                    }
                }
                .navigationDestination(for: ShapeSpec.self) { spec in
                    // On failure the editor STAYS OPEN with the hub's reason on it. Dismissing would throw away both the
                    // reason and everything they set, and the usual fix is one number.
                    ShapeEditorView(spec: spec, designs: model, hub: hub, built: built)
                }
        }
        .task { await library.load() }
        .interactiveDismissDisabled(model.building)
    }
}

/// What the Mac made, and whether it will print.
struct DesignResultView: View {
    /// Where to ask the Mac for the model to draw. nil draws nothing (a preview of a design that is not one catalogue shape).
    var hub: (() -> HubAPI?)?
    /// Set when the design came from a sentence: the hub's one-line account of what it made.
    var madeFromAsk: String?
    /// Called once the customer has discarded an AI design from here (the screen closes itself too).
    var onDiscarded: (() -> Void)?
    @Environment(\.dismiss) private var dismiss
    @StateObject private var viewer = ModelViewerController()
    @StateObject private var preview: ShapePreviewDriver
    @StateObject private var ask: DesignAskModel
    @State private var editingSteps = false

    init(revision: CadRevision, hub: (() -> HubAPI?)? = nil, madeFromAsk: String? = nil, onDiscarded: (() -> Void)? = nil) {
        self.hub = hub
        self.madeFromAsk = madeFromAsk
        self.onDiscarded = onDiscarded
        _preview = StateObject(wrappedValue: ShapePreviewDriver(hub: hub ?? { nil }))
        _ask = StateObject(wrappedValue: DesignAskModel(revision: revision, hub: hub ?? { nil }))
    }

    private var revision: CadRevision { ask.revision }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                if let madeFromAsk, !madeFromAsk.isEmpty {
                    Text(madeFromAsk).font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("askMadeMessage")
                }
                // THE MOMENT A SHAPE IS BUILT IS WHEN YOU WANT TO SEE IT. The model is drawn here, on the result, before anything else:
                // turn it, look from the front, show its size box.
                if revision.shapeKind != nil {
                    ShapeViewerCard(viewer: viewer, driver: preview)
                        .accessibilityElement(children: .contain)
                        .accessibilityIdentifier("resultModel")
                } else if hub != nil {
                    // A design of several steps has no catalogue shape to preview, so its model is the hub's own export of it.
                    CadModelCard(design: revision.design, revision: revision.revision, hub: { hub?() })
                        .id(revision.revision)
                        .accessibilityIdentifier("resultModel")
                } else {
                    // Never a silent absence: with no hub there is nothing to ask for the model, and the screen says so.
                    Text("There is no Mac to ask for this design's model, so only its checks are shown.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("resultNoModel")
                }
                Card {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(revision.name).font(.ppTitle).foregroundStyle(Theme.text)
                        if let size = revision.sizeText {
                            Text(size).font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                        }
                        if let v = revision.volumeCm3 {
                            Text(String(format: "%.1f cm³ of plastic", v))
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                }
                if let summary = revision.summary, !summary.isEmpty {
                    // The hub's sentence, not ours. It is the only one that knows what it could and
                    // could not check -- "I do not know this printer's bed size" is a real answer and
                    // the app must not round it to "ready" or "not ready".
                    Card {
                        Text(summary).font(.ppBody).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityIdentifier("designSummary")
                }
                if !revision.checks.isEmpty {
                    SectionLabel("Checks").accessibilityAddTraits(.isHeader)
                    ForEach(revision.checks) { c in
                        Card(padding: 12) {
                            HStack(alignment: .top, spacing: 10) {
                                LineIcon(name: c.passed ? .check : (c.unknown ? .alert : .x),
                                         size: 18, stroke: 2.2,
                                         color: c.passed ? Theme.success : (c.unknown ? Theme.muted : Theme.danger))
                                    .frame(width: 22)
                                Text(c.sentence).font(.ppBody).foregroundStyle(Theme.text)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 0)
                            }
                        }
                        .accessibilityIdentifier("check-\(c.check)")
                        .accessibilityElement(children: .combine)
                    }
                }
                if let hub {
                    // THE STEPS, AND WHAT TO DO WITH THE RESULT. Every design opens in the step editor, whatever made it.
                    if revision.partDocument != nil {
                        Button { editingSteps = true } label: { Label("Edit the steps", systemImage: "list.number") }
                            .ppSecondary().accessibilityIdentifier("editStepsButton")
                    }
                    Card { CadActionsCard(design: revision.design, revision: revision.revision, name: revision.name,
                                          formats: revision.exportFormats, hub: hub) }
                    CadVersionsCard(design: revision.design, current: revision.revision, hub: hub,
                                    problem: ask.noticeIsProblem ? ask.notice : nil) { id in Task { await ask.revert(to: id) } }
                }
                // ASK, ON THE DESIGN ITSELF. Only when there is a hub to ask: a preview of a design has none.
                if let hub {
                    DesignAskCard(model: ask)
                    AskWhyCard(subject: .check(design: revision.design, revision: revision.revision), hub: hub,
                               title: "Ask why", suggestions: ["Why will this not print?", "What do these checks mean?"])
                        .id(revision.revision)
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("Built")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let kind = revision.shapeKind else { return }          // with no hub the driver itself reports "Connect your Mac first."
            preview.load(kind: kind, params: revision.shapeParams.mapValues { $0.json })
        }
        .onChange(of: ask.revision) { _, new in
            // A change came back: draw the new numbers, not the old ones.
            guard let kind = new.shapeKind, hub != nil else { return }
            preview.load(kind: kind, params: new.shapeParams.mapValues { $0.json })
        }
        .onChange(of: preview.currentKey) { _, _ in
            if let p = preview.current { viewer.show(p.stl) }
        }
        .onChange(of: ask.discarded) { _, gone in
            guard gone else { return }
            onDiscarded?()
            dismiss()
        }
        .fullScreenCover(isPresented: $editingSteps) {
            CadWorkbenchView(hub: { hub?() }, opening: revision)
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("Done") { dismiss() }.accessibilityIdentifier("designResultDone")
            }
        }
    }
}

/// One design and its newest version.
struct DesignDetailView: View {
    let design: CadDesignSummary
    let hub: () -> HubAPI?
    @State private var revision: CadRevision?
    @State private var problem: String?

    var body: some View {
        Group {
            if let revision {
                DesignResultView(revision: revision, hub: hub)
            } else if let problem {
                MessageCard(icon: .workbench, title: "Can't show this design", message: problem)
                    .padding(Theme.pad)
                    .accessibilityIdentifier("designDetailProblem")
            } else {
                ProgressView().tint(Theme.mark)
            }
        }
        .ppScreen()
        .task {
            guard let h = hub() else { problem = "Connect your Mac first."; return }
            do { revision = try await h.cadRevision(design: design.id, revision: design.head) }
            catch { problem = (error as? HubError)?.message ?? error.localizedDescription }
        }
    }
}
