import SwiftUI

/// Design by steps: the screen where a design is a list you add to, reorder, edit and delete, with the model above it.
///
/// A design is an ordered list of steps (the feature tree Onshape and Fusion use). Each is shown by what it is in the hub's own
/// words, in the order it is built. Tap one to edit it; drag in Reorder to move it; swipe to delete or duplicate. The add-step
/// picker lists EVERY operation the hub's vocabulary has. THE MODEL ABOVE IS THE LIST AS IT STANDS (plan E1): the hub builds the
/// steps without saving them after every change (`CadLivePreview`), and a step it cannot build is marked in red with its words.
/// "Build it" saves; every later build is a new version of the same design. Undo and redo are in the toolbar.
struct CadWorkbenchView: View {
    @StateObject private var model: CadWorkbenchModel
    let hub: () -> HubAPI?
    var onBuilt: ((CadRevision) -> Void)?
    private let seed: CadShapeSeed?
    @Environment(\.dismiss) private var dismiss
    @State private var path: [String] = []
    @State private var adding = false
    /// The shape picker, opened on its own rather than through the add-step list. Set once on arrival, when
    /// this screen was reached by promoting a shape with "Add another shape".
    @State private var pickingNextShape = false
    @State private var editMode: EditMode = .inactive
    @State private var confirmingClose = false
    /// The variable sheets and delete question, presented from here (the root) and not from the List row they start from.
    @State private var editingVariable: CadVariableDraft?
    @State private var addingVariable = false
    @State private var deletingVariable: CadVariableDraft?
    /// The step whose handles are on the model, if any (`CadHandles.swift`).
    @State private var moving: String?
    @FocusState private var typing: Bool

    /// `seed` is a shape the customer has already set up on the one-shape screen, promoted here by "Add
    /// another shape". It becomes step one, with its settings, and the shape picker opens straight away for
    /// the next one -- so the journey reads as "that shape, and now another", not "start again".
    ///
    /// Every shape after that comes in through "Add a step" and the identical picker, which is what makes this
    /// the surface that holds several of them.
    init(hub: @escaping () -> HubAPI?, opening revision: CadRevision? = nil, seed: CadShapeSeed? = nil,
         onBuilt: ((CadRevision) -> Void)? = nil) {
        self.hub = hub
        self.seed = seed
        self.onBuilt = onBuilt
        _model = StateObject(wrappedValue: CadWorkbenchModel(hub: hub, opening: revision))
    }

    /// Said when "Ask the chat" is pressed while the steps are being built: there is nothing to ask him yet, and silence looked dead.
    static let stillBuilding = "Your design is still building. Ask the chat when it's done."

    static let leaveQuestion = LeaveQuestion(title: "Throw these steps away?",
                                             message: "Some of your steps have not been built, and closing now loses them.",
                                             leave: "Throw them away", stay: "Keep working")

    var body: some View {
        NavigationStack(path: $path) {
            VStack(spacing: 0) {
                CadLiveModelCard(preview: model.preview, stepNumber: model.stepNumber(of:),
                                 emptyText: "Add a step and it appears here.",
                                 handles: moving.flatMap(model.placement(of:)),
                                 onHandle: { e in if let id = moving { model.handle(e, on: id) } })
                    .padding(.horizontal, Theme.pad).padding(.top, 6)
                if let id = moving, let n = model.stepNumber(of: id) { movingBar(n, model.placement(of: id)) }
                content
            }
            .ppScreen()
            .navigationTitle(model.isEditingExisting ? model.draft.name : "Design by steps")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button(role: .close) { if model.hasUnsavedWork { confirmingClose = true } else { dismiss() } }
                        .accessibilityLabel("Close").accessibilityIdentifier("cadWorkbenchClose")
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button { model.undo() } label: { Image(systemName: "arrow.uturn.backward") }
                        .disabled(!model.canUndo)
                        .accessibilityLabel("Undo").accessibilityIdentifier("cadUndo")
                    Button { model.redo() } label: { Image(systemName: "arrow.uturn.forward") }
                        .disabled(!model.canRedo)
                        .accessibilityLabel("Redo").accessibilityIdentifier("cadRedo")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button(editMode.isEditing ? "Done" : "Reorder") { withAnimation { editMode = editMode.isEditing ? .inactive : .active } }
                        .disabled(model.draft.steps.count < 2)
                        .accessibilityIdentifier("cadReorder")
                }
                ToolbarItemGroup(placement: .keyboard) { Spacer(); Button("Done") { typing = false } }
            }
            .safeAreaInset(edge: .bottom) { bottomBar }
            .navigationDestination(for: String.self) { id in CadStepEditorView(model: model, stepID: id, hub: hub) }
            .sheet(isPresented: $adding) {
                CadAddStepSheet(model: model, hub: hub) { id in
                    adding = false
                    if let id { path.append(id) }
                }
            }
            // THE SECOND SHAPE, through the same picker and the same `addStep` the add-step sheet uses -- one
            // importer, so a second shape arrives exactly like the first.
            .sheet(isPresented: $pickingNextShape) {
                CadShapePickerSheet(model: model, hub: hub) { id in
                    pickingNextShape = false
                    if let id { path.append(id) }
                }
            }
        }
        // EVERY CHANGE ASKS FOR A NEW PICTURE; `CadLivePreview` waits for the editing to settle and drops stale answers.
        .onChange(of: model.draft) { _, _ in
            model.refreshPreview()
            // A step that was deleted, or undone away, or lost its position, takes its handles with it.
            if let id = moving, model.placement(of: id) == nil { moving = nil }
        }
        .task {
            await model.load()
            defer { model.refreshPreview() }
            // ONLY ON ARRIVAL, AND ONLY WITH NOTHING IN THE DESIGN YET. `task` runs once per view lifetime, and
            // the empty check is belt and braces: seeding twice would duplicate the customer's shape, and
            // opening the picker over a design they have started would bury their work behind a sheet they did
            // not ask for.
            guard let seed, model.draft.steps.isEmpty, let op = model.shapeOp else { return }
            model.addStep(op, shape: seed.spec, settings: seed.settings)
            if !seed.name.isEmpty { model.draft.name = seed.name }
            pickingNextShape = true
        }
        .interactiveDismissDisabled(model.building || model.hasUnsavedWork)
        .holdsUnsavedWork(model.building || model.hasUnsavedWork, question: model.building ? nil : Self.leaveQuestion, wait: Self.stillBuilding)
        .confirmationDialog(Self.leaveQuestion.title, isPresented: $confirmingClose, titleVisibility: .visible) {
            Button(Self.leaveQuestion.leave, role: .destructive) { dismiss() }
            Button(Self.leaveQuestion.stay, role: .cancel) {}
        } message: {
            Text(Self.leaveQuestion.message)
        }
        .modifier(CadVariablesPresenters(model: model, editing: $editingVariable, adding: $addingVariable, deleting: $deletingVariable))
        .accessibilityIdentifier("cadWorkbench")
    }

    @ViewBuilder
    private var content: some View {
        if let problem = model.loadProblem {
            ScrollView {
                MessageCard(icon: .workbench, title: "Can't open the design steps", message: problem,
                            actionTitle: "Try again", action: { Task { await model.load() } }, actionIdentifier: "cadLoadRetry")
                    .padding(Theme.pad)
                    .accessibilityIdentifier("cadLoadProblem")
            }
        } else if model.vocabulary == nil {
            ProgressView().tint(Theme.mark).frame(maxWidth: .infinity).padding(.top, 40)
            Spacer()
        } else {
            List {
                if !model.isEditingExisting {
                    Section {
                        TextField("Name your design", text: $model.draft.name)
                            .font(.ppBody)
                            .focused($typing)
                            .accessibilityIdentifier("cadDesignName")
                    }
                }
                Section {
                    if model.draft.steps.isEmpty {
                        Text("A design is a list of steps, built in order. Add the first one.")
                            .font(.ppBody).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("cadNoSteps")
                    }
                    ForEach(Array(model.draft.steps.enumerated()), id: \.element.id) { i, step in
                        row(i, step)
                    }
                    // nothing may be dropped above the model a design starts from
                    .onMove { model.draft.move(from: $0, to: max($1, startsFromModel ? 1 : 0)) }
                } header: {
                    HStack {
                        Text("Steps").accessibilityAddTraits(.isHeader)
                        Spacer()
                        if let max = model.vocabulary?.maxSteps { Text("\(model.draft.steps.count) of \(max)").accessibilityIdentifier("cadStepCount") }
                    }
                }
                // NAMED NUMBERS THAT DRIVE THE PART, only from a Mac whose design language has them.
                if model.hasVariables { CadVariablesSection(model: model, editing: $editingVariable, adding: $addingVariable, deleting: $deletingVariable) }
                if model.built != nil { resultSection }
            }
            .listStyle(.insetGrouped)
            .scrollContentBackground(.hidden)
            .environment(\.editMode, $editMode)
            .scrollDismissesKeyboard(.interactively)
            .accessibilityIdentifier("cadStepList")
        }
    }

    // MARK: A step

    /// Under the model while a step's handles are shown: what each one does, and the way out.
    private func movingBar(_ number: Int, _ p: CadPlacement?) -> some View {
        HStack(alignment: .top, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Moving step \(number)").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                Text(p?.rotateZ == nil
                     ? "Drag the blue disc to slide it across the plate and the green arrow to lift it. Each drag is one undo."
                     : "Drag the blue disc to slide it, the green arrow to lift it and the orange ring to turn it. Each drag is one undo.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                if let p {
                    Text(CadHandleText.position(p)).font(.ppCaption).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("cadMovingPosition")
                }
            }
            Spacer(minLength: 0)
            Button("Done") { moving = nil }.font(.ppCaptionSemi).tint(Theme.mark).accessibilityIdentifier("cadMovingDone")
        }
        .padding(.horizontal, Theme.pad + 4).padding(.top, 6)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("cadMovingBar")
    }

    private func row(_ index: Int, _ step: CadStep) -> some View {
        // The model a design STARTS FROM stays first and stays: no delete, no copy, no moving it (the hub only takes it first).
        let pinned = model.op(step.op)?.startsFromModel == true
        return HStack(alignment: .center, spacing: 8) {
            rowButton(index, step)
            // ONLY A STEP WITH A POSITION GETS THE HANDLES BUTTON: rounded edges or a mirror have nothing to move.
            if model.placement(of: step.id) != nil {
                let on = moving == step.id
                Button { moving = on ? nil : step.id } label: {
                    Image(systemName: "arrow.up.and.down.and.arrow.left.and.right")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(on ? Theme.onMark : Theme.mark)
                        .frame(width: 34, height: 34)
                        .background(Circle().fill(on ? Theme.chip : Theme.tintMark))
                }
                .buttonStyle(.borderless)
                .accessibilityLabel(on ? "Stop moving step \(index + 1)" : "Move step \(index + 1) on the model")
                .accessibilityIdentifier("cadMoveStep-\(step.id)")
            }
        }
        .listRowBackground(model.preview.failingStep == step.id ? Theme.danger.opacity(0.10)
                           : (moving == step.id ? Theme.tintMark : nil))
        .swipeActions(edge: .trailing) {
            if !pinned {
                Button(role: .destructive) { model.draft.remove(id: step.id) } label: { Label("Delete", systemImage: "trash") }
            }
        }
        .swipeActions(edge: .leading) {
            if !pinned {
                Button { model.draft.duplicate(id: step.id) } label: { Label("Duplicate", systemImage: "plus.square.on.square") }.tint(Theme.mark)
            }
        }
        .moveDisabled(pinned)
        .contextMenu {
            Button { path.append(step.id) } label: { Label("Edit", systemImage: "slider.horizontal.3") }
            if !pinned {
                Button { model.draft.duplicate(id: step.id) } label: { Label("Duplicate", systemImage: "plus.square.on.square") }
                Button { model.draft.moveUp(id: step.id) } label: { Label("Move up", systemImage: "arrow.up") }
                    .disabled(index == 0 || (index == 1 && startsFromModel))
                Button { model.draft.moveDown(id: step.id) } label: { Label("Move down", systemImage: "arrow.down") }
                    .disabled(index == model.draft.steps.count - 1)
                Button(role: .destructive) { model.draft.remove(id: step.id) } label: { Label("Delete", systemImage: "trash") }
            }
        }
    }

    private func rowButton(_ index: Int, _ step: CadStep) -> some View {
        let failing = model.preview.failingStep == step.id
        return Button { path.append(step.id) } label: {
            HStack(alignment: .top, spacing: 12) {
                Text("\(index + 1)").font(.ppCaptionSemi).foregroundStyle(Theme.onMark)
                    .frame(width: 26, height: 26).background(Circle().fill(step.cuts || failing ? Theme.danger : Theme.chip))
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(model.title(of: step)).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        if step.cuts {
                            Text("CUT").font(.ppMicro).foregroundStyle(Theme.danger)
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(Capsule().stroke(Theme.danger, lineWidth: 1))
                                .accessibilityIdentifier("cadCutBadge-\(step.id)")
                        }
                    }
                    let facts = model.facts(of: step)
                    if !facts.isEmpty { Text(facts).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(2) }
                    // THE HUB'S WORDS, ON THE STEP THEY ARE ABOUT. The same sentence is on the model card; here it says where.
                    if failing, let why = model.preview.problem {
                        Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("cadStepProblem-\(step.id)")
                    }
                }
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.borderless)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Step \(index + 1), \(model.title(of: step))\(step.cuts ? ", cuts" : "")\(failing ? ", cannot be built" : ""). \(model.facts(of: step))")
        .accessibilityIdentifier("cadStep-\(step.id)")
    }

    /// The design's first step is a model it started from.
    private var startsFromModel: Bool {
        model.draft.steps.first.flatMap { model.op($0.op) }?.startsFromModel == true
    }

    // MARK: The result of the last build

    @ViewBuilder
    private var resultSection: some View {
        if let rev = model.built {
            Section("Last build") {
                if model.changedSinceBuild {
                    Text("You have changed the steps since this was saved. The model above shows the changes; build again to save them as a new version.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("cadStale")
                }
                if let note = model.buildNote { Text(note).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("cadBuildNote") }
                if let size = rev.sizeText { Text(size).font(.ppBodyMedium).foregroundStyle(Theme.markStrong).accessibilityIdentifier("cadBuiltSize") }
                if let s = rev.summary, !s.isEmpty { Text(s).font(.ppBody).foregroundStyle(Theme.text).accessibilityIdentifier("cadBuiltSummary") }
                // What the Mac says should be known about this build (a 3MF's colours not kept when a design starts from it).
                ForEach(rev.notes, id: \.self) { n in
                    Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("cadBuiltNote")
                }
                ForEach(rev.checks) { c in
                    HStack(alignment: .top, spacing: 10) {
                        LineIcon(name: c.passed ? .check : (c.unknown ? .alert : .x), size: 16, stroke: 2.2,
                                 color: c.passed ? Theme.success : (c.unknown ? Theme.muted : Theme.danger)).frame(width: 20)
                        Text(c.sentence).font(.ppCaption).foregroundStyle(Theme.text)
                    }
                    .accessibilityElement(children: .combine)
                }
                CadActionsCard(design: rev.design, revision: rev.revision, name: rev.name, formats: rev.exportFormats, hub: hub)
            }
            Section {
                CadVersionsCard(design: rev.design, current: rev.revision, hub: hub,
                                reverting: model.reverting, problem: model.revertProblem) { id in
                    Task { await model.revert(to: id) }
                }
            }
            .listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets())
        }
    }

    // MARK: Bottom bar

    private var bottomBar: some View {
        VStack(spacing: 6) {
            if let p = model.buildProblem {
                Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger).lineLimit(5)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("cadBuildProblem")
            } else if let why = model.pendingNewDesignReason {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("cadNewDesignNotice")
            } else if let why = model.cannotBuildBecause, !model.building, !model.draft.steps.isEmpty || !model.trimmedName.isEmpty {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("cadBuildBlocked")
            }
            HStack(spacing: 10) {
                Button { adding = true } label: { Label("Add a step", systemImage: "plus") }
                    .ppSecondary().disabled(model.vocabulary == nil || model.atStepLimit)
                    .accessibilityIdentifier("cadAddStep")
                Button(model.building ? "Building…" : (model.isEditingExisting ? "Build again" : "Build it")) {
                    typing = false
                    Task { if let rev = await model.build() { onBuilt?(rev) } }
                }
                .ppPrimary().disabled(!model.canBuild)
                .accessibilityIdentifier("cadBuild")
            }
        }
        .padding(.horizontal, Theme.pad).padding(.top, 10).padding(.bottom, 8)
        .background(.ultraThinMaterial)
    }
}

// MARK: - Add a step

/// EVERY OPERATION THE HUB HAS, from `GET /v1/cad/vocabulary`. Nothing here names an operation; the hub's own phrase for each
/// ("a box", "rounded edges") is the row, and the names of its fields are the second line, so an operation added there
/// appears here by itself.
struct CadAddStepSheet: View {
    @ObservedObject var model: CadWorkbenchModel
    let hub: () -> HubAPI?
    /// The new step's id, or nil if the sheet was closed without adding.
    let finished: (String?) -> Void
    @StateObject private var library: ShapeLibrary
    @State private var choosingShapeFor: CadOpSpec?

    init(model: CadWorkbenchModel, hub: @escaping () -> HubAPI?, finished: @escaping (String?) -> Void) {
        self.model = model; self.hub = hub; self.finished = finished
        _library = StateObject(wrappedValue: ShapeLibrary(hub: hub))
    }

    var body: some View {
        NavigationStack {
            List {
                if let ops = model.vocabulary?.addable(after: model.draft.steps) {
                    Section {
                        ForEach(ops) { op in
                            Button { pick(op) } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(op.what.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Text(op.fields.filter { $0.name != "params" }.map(\.label).joined(separator: ", "))
                                        .font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityIdentifier("addOp-\(op.id)")
                            .listRowInsets(EdgeInsets(top: 4, leading: 16, bottom: 4, trailing: 16))
                        }
                    } header: {
                        Text("\(ops.count) kinds of step").accessibilityIdentifier("cadOpCount")
                    }
                }
            }
            .listStyle(.insetGrouped)
            .environment(\.defaultMinListRowHeight, 40)
            .scrollContentBackground(.hidden)
            .background(Theme.bg.ignoresSafeArea())
            .navigationTitle("Add a step")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { finished(nil) }.accessibilityLabel("Close") } }
            .navigationDestination(item: $choosingShapeFor) { op in
                ShapePickerView(library: library) { spec in finished(model.addStep(op, shape: spec)) }
                    .navigationTitle("Which shape?")
                    .navigationBarTitleDisplayMode(.inline)
            }
        }
        .accessibilityIdentifier("cadAddStepSheet")
        .presentationDetents([.large])
    }

    private func pick(_ op: CadOpSpec) {
        // The one operation that wraps the shape catalogue starts from choosing a shape, because its settings are that shape's.
        // `CadWorkbenchModel.shapeOp` finds the same operation the same way, so the two routes to a shape agree by construction.
        if op.id == model.shapeOp?.id {
            Task { await library.load() }
            choosingShapeFor = op
        } else {
            finished(model.addStep(op))
        }
    }
}

/// A shape the customer has already set up on the one-shape screen, on its way into the step list.
///
/// It carries the SETTINGS and not just the shape, which is the whole point: "Add another shape" that quietly
/// reset their sizes to the catalogue defaults would be worse than no button at all.
struct CadShapeSeed: Equatable, Identifiable {
    /// Fresh per hand-over, so pressing "Add another shape" twice presents twice rather than being swallowed as
    /// "the same item". `==` deliberately ignores it: two seeds are equal when they describe the same shape.
    let id = UUID()
    let spec: ShapeSpec
    /// `ShapeDraft.params` as the customer left it. Re-vetted by `addStep`, so a value out of range is moved
    /// inside it rather than refused on the next build.
    let settings: [String: Any]
    /// What they called it. Empty leaves the step list to ask for a name, as it does for a fresh design.
    let name: String

    static func == (a: CadShapeSeed, b: CadShapeSeed) -> Bool {
        a.spec == b.spec && a.name == b.name
            && NSDictionary(dictionary: a.settings).isEqual(to: b.settings)
    }
}

/// The shape catalogue on its own, adding the shape you pick to the design as a step.
///
/// This is "Start from a basic shape"'s first screen. It exists so that door opens on SHAPES while still landing in the step
/// list, which is the surface that holds more than one of them - It adds through `CadWorkbenchModel.addStep`, the same call
/// `CadAddStepSheet` makes, rather than a second importer that could drift from it.
struct CadShapePickerSheet: View {
    @ObservedObject var model: CadWorkbenchModel
    let hub: () -> HubAPI?
    /// The new step's id, or nil if the sheet was closed without choosing one.
    let finished: (String?) -> Void
    @StateObject private var library: ShapeLibrary

    init(model: CadWorkbenchModel, hub: @escaping () -> HubAPI?, finished: @escaping (String?) -> Void) {
        self.model = model; self.hub = hub; self.finished = finished
        _library = StateObject(wrappedValue: ShapeLibrary(hub: hub))
    }

    var body: some View {
        NavigationStack {
            ShapePickerView(library: library) { spec in
                finished(model.shapeOp.flatMap { model.addStep($0, shape: spec) })
            }
            .navigationTitle("Start from a shape")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(role: .close) { finished(nil) }.accessibilityLabel("Close")
                        .accessibilityIdentifier("cadShapePickerClose")
                }
            }
        }
        .task { await library.load() }
        .accessibilityIdentifier("cadShapePickerSheet")
        .presentationDetents([.large])
    }
}

extension CadOpSpec: Hashable {
    func hash(into h: inout Hasher) { h.combine(id) }
}

// MARK: - The model

/// THE ONE CALL SITE for drawing a built design. It asks the hub for the model (`.../export?format=stl`) and hands it to the
/// app's 3D view. When the new viewer (`Features/Viewer`, branch `viz/model-on-the-plate`) is on this branch, this is the only
/// place that changes: swap the `ModelViewerView` below for it.
struct CadModelCard: View {
    let design: String?
    let revision: String?
    /// Bumps on every build so a rebuilt model is fetched again even if the version label is the same.
    var buildCount = 0
    var emptyText = "No model yet."
    let hub: () -> HubAPI?
    @StateObject private var loader: CadMeshLoader
    @StateObject private var viewer = ModelViewerController()

    init(design: String?, revision: String?, buildCount: Int = 0, emptyText: String = "No model yet.", hub: @escaping () -> HubAPI?) {
        self.design = design; self.revision = revision; self.buildCount = buildCount; self.emptyText = emptyText; self.hub = hub
        _loader = StateObject(wrappedValue: CadMeshLoader(hub: hub))
    }

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
                .fill(LinearGradient(colors: [Theme.surface, Theme.chartSurface], startPoint: .top, endPoint: .bottom))
            ModelViewerView(controller: viewer)
                .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                .accessibilityLabel("A 3D view of the design. Drag to turn it, pinch to zoom.")
            overlay
        }
        .frame(height: 250)
        .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).stroke(Theme.border, lineWidth: 1))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("cadModel")
        .task(id: "\(design ?? "")/\(revision ?? "")/\(buildCount)") {
            guard let design, let revision else { return }
            await loader.load(design: design, revision: revision)
            if let m = loader.mesh, loader.state == .ready { _ = viewer.show(m.stl) }
        }
    }

    @ViewBuilder private var overlay: some View {
        switch loader.state {
        case .loading:
            ProgressView().tint(Theme.mark)
        case .failed(let why):
            VStack(spacing: 6) {
                LineIcon(name: .workbench, size: 24, stroke: 1.6, color: Theme.muted)
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(.horizontal, 24)
            }
            .accessibilityIdentifier("cadModelProblem")
        case .idle where design == nil:
            Text(emptyText).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("cadModelEmpty")
        default:
            VStack {
                Spacer()
                if let p = loader.mesh {
                    HStack(spacing: 6) {
                        ForEach(Array(zip(["W", "D", "H"], p.sizeMm)), id: \.0) { axis, mm in
                            HStack(spacing: 3) {
                                Text(axis).font(.ppMicro).foregroundStyle(Theme.muted)
                                Text(ShapeFormat.number((mm * 10).rounded() / 10)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            }
                            .padding(.horizontal, 8).padding(.vertical, 4)
                            .background(Capsule().fill(Theme.surface.opacity(0.92)))
                        }
                        Spacer()
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel("Size \(p.sizeText)")
                    .accessibilityIdentifier("cadModelSize")
                }
            }
            .padding(10)
        }
    }
}

// MARK: - The model as it stands

/// THE STEP LIST, DRAWN AS IT STANDS (plan E1): `CadLivePreview`'s newest picture in the app's 3D view. While the hub works a small
/// "Updating" mark shows over the last picture rather than blanking it; when the newest list is refused the last good picture stays
/// and the hub's sentence is laid over it, naming the step. Nothing here is saved.
struct CadLiveModelCard: View {
    @ObservedObject var preview: CadLivePreview
    /// The step's place in the list, for the refusal's heading.
    var stepNumber: (String) -> Int? = { _ in nil }
    var emptyText = "No model yet."
    var height: CGFloat = 250
    /// The step whose handles are shown, and where it sits. nil: no handles (`CadHandles.swift`).
    var handles: CadPlacement? = nil
    /// A finger moved a handle.
    var onHandle: ((CadHandleEvent) -> Void)? = nil
    /// The edited step's own shape, drawn over the design in orange (`CadStepEditorView`). nil: nothing highlighted.
    var highlight: Data? = nil
    @StateObject private var viewer = ModelViewerController()

    /// "Step 3 can't be built", or nil for a refusal about the whole part.
    nonisolated static func heading(step: String?, number: Int?) -> String {
        guard step != nil else { return "This can't be built yet" }
        return number.map { "Step \($0) can't be built" } ?? "A step can't be built"
    }

    var body: some View {
        // The closure names the step being moved, which can change while the placement stays the same (two steps both at
        // the middle), so it is handed over on every render rather than on a change.
        let _ = { viewer.onHandle = onHandle }()
        ZStack {
            RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
                .fill(LinearGradient(colors: [Theme.surface, Theme.chartSurface], startPoint: .top, endPoint: .bottom))
            ModelViewerView(controller: viewer)
                .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                .opacity(preview.problem == nil ? 1 : 0.45)
                .accessibilityLabel("A 3D view of the design as it stands. Drag to turn it, pinch to zoom.")
            handleMarks
            overlay
        }
        .frame(height: height)
        .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
            .stroke(preview.problem == nil ? Theme.border : Theme.danger, lineWidth: preview.problem == nil ? 1 : 2))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("cadModel")
        .onAppear { draw() }
        .onChange(of: preview.meshCount) { _, _ in draw() }
        .onChange(of: handles) { _, new in viewer.setHandles(new) }
        .onChange(of: highlight) { _, new in viewer.setHighlight(new) }
    }

    private func draw() {
        if let m = preview.mesh { viewer.show(m.stl) } else { viewer.clear() }
        viewer.setHandles(handles)
        viewer.setHighlight(highlight)
    }

    /// ONE ELEMENT PER HANDLE, where it is on screen: VoiceOver can find each and move it a step at a time (swipe up or
    /// down), and a UI test can press the exact point. They never take a touch themselves; the 3D view under them does.
    @ViewBuilder private var handleMarks: some View {
        if handles != nil {
            ForEach(CadHandleKind.allCases, id: \.self) { k in
                if let p = viewer.handleScreenPoints[k] {
                    Color.clear.frame(width: 30, height: 30)
                        .position(p)
                        .allowsHitTesting(false)
                        .accessibilityElement()
                        .accessibilityLabel(k.words)
                        .accessibilityAdjustableAction { dir in nudge(k, up: dir == .increment) }
                        .accessibilityIdentifier("cadHandle-\(k.rawValue)")
                }
            }
        }
    }

    /// One grid step of a handle, for VoiceOver: half a millimetre to the right or up, or five degrees round.
    private func nudge(_ k: CadHandleKind, up: Bool) {
        guard let onHandle else { return }
        let sign: Double = up ? 1 : -1
        onHandle(.began(k))
        switch k {
        case .slide: onHandle(.slid(SIMD2(sign * CadHandleMath.gridMm, 0)))
        case .lift: onHandle(.lifted(sign * CadHandleMath.gridMm))
        case .turn: onHandle(.turned(sign * CadHandleMath.gridDegrees))
        }
        onHandle(.ended)
    }

    @ViewBuilder private var overlay: some View {
        VStack(spacing: 0) {
            HStack {
                Spacer()
                if preview.isWorking {
                    HStack(spacing: 6) {
                        ProgressView().controlSize(.mini).tint(Theme.mark)
                        Text("Updating").font(.ppMicro).foregroundStyle(Theme.muted)
                    }
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .background(Capsule().fill(Theme.surface.opacity(0.92)))
                    .accessibilityIdentifier("cadModelUpdating")
                }
            }
            Spacer()
            if let why = preview.problem {
                VStack(alignment: .leading, spacing: 4) {
                    Text(Self.heading(step: preview.failingStep, number: preview.failingStep.flatMap(stepNumber)))
                        .font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                    Text(why).font(.ppCaption).foregroundStyle(Theme.text).lineLimit(4)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Theme.surface.opacity(0.95)))
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("cadModelProblem")
            } else if let p = preview.mesh {
                HStack(spacing: 6) {
                    ForEach(Array(zip(["W", "D", "H"], p.sizeMm)), id: \.0) { axis, mm in
                        HStack(spacing: 3) {
                            Text(axis).font(.ppMicro).foregroundStyle(Theme.muted)
                            Text(ShapeFormat.number((mm * 10).rounded() / 10)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        }
                        .padding(.horizontal, 8).padding(.vertical, 4)
                        .background(Capsule().fill(Theme.surface.opacity(0.92)))
                    }
                    Spacer()
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Size \(p.sizeText)")
                .accessibilityIdentifier("cadModelSize")
            } else if preview.state == .idle {
                Text(emptyText).font(.ppCaption).foregroundStyle(Theme.muted).frame(maxWidth: .infinity)
                    .accessibilityIdentifier("cadModelEmpty")
                Spacer()
            } else if preview.isWorking {
                ProgressView().tint(Theme.mark).frame(maxWidth: .infinity)
                Spacer()
            }
        }
        .padding(10)
    }
}

// MARK: - What to do with a built design

/// Print time from the Mac's slicer, send it to the slicer, or save a file. EXPORT FEEDS THE SLICER AND THE VIEWER FIRST: the
/// model above is the export, and "Slice it" hands the same export to the slicer on the Mac. Saving a file is the last of the three.
struct CadActionsCard: View {
    let design: String
    let revision: String
    let name: String
    let formats: [String]
    let hub: () -> HubAPI?
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @EnvironmentObject private var queue: QueueModel
    @StateObject private var time: CadPrintTimeModel
    @State private var slicing: SliceFlowModel?
    @State private var working: String?
    @State private var problem: String?
    @State private var shared: SharedFile?

    init(design: String, revision: String, name: String, formats: [String], hub: @escaping () -> HubAPI?) {
        self.design = design; self.revision = revision; self.name = name; self.formats = formats; self.hub = hub
        _time = StateObject(wrappedValue: CadPrintTimeModel(hub: hub))
    }

    struct SharedFile: Identifiable { let id = UUID(); let url: URL }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Button { Task { await time.measure(design: design, revision: revision) } } label: { Label("Print time", systemImage: "clock") }
                    .ppSecondary().disabled(time.state == .working)
                    .accessibilityIdentifier("cadPrintTime")
                Button { Task { await slice() } } label: { Label("Slice it", systemImage: "square.3.layers.3d.down.right") }
                    .ppPrimary().disabled(working != nil)
                    .accessibilityIdentifier("cadSlice")
            }
            switch time.state {
            case .idle: EmptyView()
            case .working: HStack { ProgressView().tint(Theme.mark); Text("The slicer on your Mac is measuring it…").font(.ppCaption).foregroundStyle(Theme.muted) }
            case .done(let s): Text(s).font(.ppBody).foregroundStyle(Theme.text).accessibilityIdentifier("cadPrintTimeResult")
            case .failed(let s): Text(s).font(.ppCaptionSemi).foregroundStyle(Theme.danger).accessibilityIdentifier("cadPrintTimeProblem")
            }
            Menu {
                ForEach(formats.isEmpty ? ["stl"] : formats, id: \.self) { f in
                    Button(f.uppercased()) { Task { await save(f) } }
                }
            } label: { Label("Save a file", systemImage: "square.and.arrow.down") }
                .disabled(working != nil)
                .accessibilityIdentifier("cadSaveFile")
            if let working { HStack { ProgressView().tint(Theme.mark); Text(working).font(.ppCaption).foregroundStyle(Theme.muted) } }
            if let problem { Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).accessibilityIdentifier("cadActionProblem") }
        }
        .sheet(item: $slicing) { flow in ModelPageSheet(flow: flow) }
        // The share sheet is PRESENTED by UIKit, as UIKit requires, not embedded in a SwiftUI `.sheet`. This did NOT cure the iPhone sweep's hang
        // after the STL tap: a sample taken during it shows the main thread inside UIActivityViewController's own presentation, waiting on a
        // synchronous XPC reply from the simulator's share-sheet service that never comes. That wait is in the system, not in this code. Under
        // --uitesting a stub presents instead.
        .onChange(of: shared?.id) { _, _ in
            guard let f = shared else { return }
            shared = nil
            CadShareSheet.present(f.url)
        }
    }

    private func file(_ format: String) async throws -> URL {
        guard let h = hub() else { throw HubError.notConfigured }
        let data = try await h.cadExport(design: design, revision: revision, format: format)
        let slug = name.lowercased().map { $0.isLetter || $0.isNumber ? String($0) : "-" }.joined()
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("pp-cad-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent("\(slug.isEmpty ? "design" : slug).\(format)")
        try data.write(to: url)
        return url
    }

    private func save(_ format: String) async {
        working = "Getting the \(format.uppercased()) file…"; problem = nil
        defer { working = nil }
        do { shared = SharedFile(url: try await file(format)) } catch { problem = CadWorkbenchModel.words(error) }
    }

    private func slice() async {
        working = "Handing the model to the slicer…"; problem = nil
        defer { working = nil }
        guard let h = hub() else { problem = "Connect your Mac first."; return }
        do {
            let url = try await file("stl")
            let (path, label) = try await FilePreparation.hubPath(for: .phone(url), hub: h)
            slicing = SliceFlowModel(path: path, name: label, hubProvider: { [weak app] in app?.hub },
                                     printersProvider: { [weak store] in store?.printers ?? [] },
                                     onQueued: { [weak queue] in Task { await queue?.refresh() } })
        } catch let f as FilePreparation.Failure {
            problem = f.message
        } catch {
            problem = CadWorkbenchModel.words(error)
        }
    }
}

/// The system share sheet, which offers "Save to Files", presented the way UIKit requires: modally from the screen on top
/// (as a popover anchored mid-screen where the device asks for one), never embedded in another view or sheet.
///
/// UNDER THE UI-TEST LAUNCH ARGUMENT (`--uitesting`, which every sweep passes) the real sheet is swapped for a stub: the iOS
/// simulator's share service (SFShareSheetSlotManager) never answers, so the real sheet never opens there and the sweep's "Save a
/// file" test hung on it. The stub records the file it was asked to share (`requests`) and shows a small confirmation
/// (`stubConfirmationID`, its value is the file's path) that the test reads. A shipped build is never launched with `--uitesting`,
/// so it always gets the real sheet; `presenter(arguments:)` is what a unit test pins.
enum CadShareSheet {
    enum Presenter: Equatable { case system, testStub }
    static let uiTestArgument = "--uitesting"
    static let stubConfirmationID = "cadShareStubConfirmation"
    /// Every file the stub was asked to share, in order. Only the stub appends to it.
    @MainActor static var requests: [URL] = []

    static func presenter(arguments: [String] = ProcessInfo.processInfo.arguments) -> Presenter {
        arguments.contains(uiTestArgument) ? .testStub : .system
    }

    @MainActor static func present(_ url: URL, arguments: [String] = ProcessInfo.processInfo.arguments) {
        switch presenter(arguments: arguments) {
        case .testStub: presentStub(url)
        case .system: presentSystem(url)
        }
    }

    @MainActor private static func presentStub(_ url: URL) {
        requests.append(url)
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        guard let window = scene?.keyWindow ?? scene?.windows.first else { return }
        window.viewWithTag(stubTag)?.removeFromSuperview()
        let label = UILabel()
        label.tag = stubTag
        label.text = "Share sheet (test): \(url.lastPathComponent)"
        label.font = .preferredFont(forTextStyle: .caption1)
        label.textAlignment = .center
        label.backgroundColor = .secondarySystemBackground
        label.isAccessibilityElement = true
        label.accessibilityIdentifier = stubConfirmationID
        label.accessibilityLabel = "Share sheet asked to share \(url.lastPathComponent)"
        label.accessibilityValue = url.path
        label.frame = CGRect(x: 0, y: window.safeAreaInsets.top, width: window.bounds.width, height: 28)
        label.autoresizingMask = [.flexibleWidth]
        window.addSubview(label)
    }
    private static let stubTag = 0x5348_5354

    @MainActor private static func presentSystem(_ url: URL) {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        guard let root = scene?.keyWindow?.rootViewController ?? scene?.windows.first?.rootViewController else { return }
        var top = root
        while let next = top.presentedViewController, !next.isBeingDismissed { top = next }
        let vc = UIActivityViewController(activityItems: [url], applicationActivities: nil)
        if let pop = vc.popoverPresentationController {
            pop.sourceView = top.view
            pop.sourceRect = CGRect(x: top.view.bounds.midX, y: top.view.bounds.midY, width: 0, height: 0)
            pop.permittedArrowDirections = []
        }
        top.present(vc, animated: true)
    }
}

// MARK: - Versions

/// Every version of a design, newest last, from `GET /v1/cad/designs/{id}`: what was done in the hub's words, who did it, and how
/// big it came out. A version that could not be built says why, in the hub's sentence.
struct CadVersionsCard: View {
    let design: String
    let current: String
    let hub: () -> HubAPI?
    /// The version being gone back to, while the hub works.
    var reverting: String? = nil
    /// The hub's sentence if going back was refused.
    var problem: String? = nil
    /// "Go back to this version", for every version but the one shown. nil shows the history only.
    var onRevert: ((String) -> Void)? = nil
    @State private var versions: [CadVersion] = []
    @State private var loadProblem: String?
    @State private var loaded = false

    var body: some View {
        // ALWAYS SOMETHING ON SCREEN, if only a zero-height spacer: an empty Group inside a List row is never laid out, so its
        // `task` never ran and the card stayed empty in the workbench (it worked on the result screen, which is a ScrollView).
        VStack(alignment: .leading, spacing: 0) {
            Color.clear.frame(height: 0)
            if versions.count > 1 || loadProblem != nil {
                VStack(alignment: .leading, spacing: 8) {
                    SectionLabel("Versions").accessibilityAddTraits(.isHeader)
                    if let loadProblem { Text(loadProblem).font(.ppCaption).foregroundStyle(Theme.muted) }
                    ForEach(versions) { v in
                        Card(padding: 12) {
                            VStack(alignment: .leading, spacing: 3) {
                                HStack {
                                    Text("Version \(v.seq.map(String.init) ?? v.id)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    if v.id == current { Text("shown").font(.ppMicro).foregroundStyle(Theme.markStrong) }
                                    Spacer()
                                    if let s = v.sizeText { Text(s).font(.ppCaption).foregroundStyle(Theme.muted) }
                                }
                                if let i = v.intent, !i.isEmpty { Text(i).font(.ppCaption).foregroundStyle(Theme.muted) }
                                if let p = v.problem, !p.isEmpty { Text(p).font(.ppCaption).foregroundStyle(Theme.danger) }
                                if let onRevert, v.id != current, v.problem?.isEmpty ?? true {
                                    // Going back is a NEW version with these steps: nothing is deleted, and it can be gone back from.
                                    Button(reverting == v.id ? "Going back…" : "Go back to this version") { onRevert(v.id) }
                                        .font(.ppCaptionSemi).tint(Theme.mark).buttonStyle(.borderless)
                                        .disabled(reverting != nil)
                                        .padding(.top, 2)
                                        .accessibilityIdentifier("cadRevert-\(v.id)")
                                }
                            }
                        }
                        .accessibilityElement(children: .contain)
                        .accessibilityIdentifier("cadVersion-\(v.id)")
                    }
                    if let problem = self.problem {
                        Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).accessibilityIdentifier("cadRevertProblem")
                    }
                }
                .accessibilityIdentifier("cadVersions")
            }
        }
        .task(id: current) {
            guard let h = hub() else { return }
            do { versions = try await h.cadDesign(id: design).revisions; loadProblem = nil }
            catch HubError.notFound { versions = [] }      // an older hub without this route: no history to show, which is not an error
            catch { loadProblem = CadWorkbenchModel.words(error) }
        }
    }
}
