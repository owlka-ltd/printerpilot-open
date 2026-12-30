import ClaudeTabUI
import SwiftUI
import Combine

/// The state behind the settings screen: what is selected, what the Mac says about it, and whether it can be built.
@MainActor
final class ShapeEditorModel: ObservableObject {
    @Published var draft: ShapeDraft {
        didSet { if draft != oldValue { preview.request(draft) } }
    }
    @Published var name: String
    @Published private(set) var building = false
    /// Why the last attempt to BUILD (not preview) failed, in the hub's words.
    @Published private(set) var buildProblem: String?
    let preview: ShapePreviewDriver
    private var forward: AnyCancellable?

    init(spec: ShapeSpec, hub: @escaping () -> HubAPI?, debounce: UInt64 = 280_000_000) {
        draft = ShapeDraft(spec: spec)
        name = spec.name
        preview = ShapePreviewDriver(hub: hub, debounce: debounce)
        // `canBuild` reads the preview's state, and a screen watching this model does not see a change inside a NESTED
        // observable. Without this the Build button stayed lit while the Mac was refusing the setting.
        forward = preview.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
    }

    func start() { preview.request(draft, immediately: true) }

    var trimmedName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// This shape, as the step list should receive it: the shape, the settings as they stand, and the name.
    /// Built here rather than in the view so "Add another shape" cannot hand over a different draft from the
    /// one the preview has been showing.
    var seed: CadShapeSeed { CadShapeSeed(spec: draft.spec, settings: draft.params, name: trimmedName) }

    /// Every drawing the shape needs is one the Mac can build: a sketch that crosses itself is caught here, before the Mac is asked.
    var sketchProblem: String? {
        for p in draft.spec.params where p.kind == .points {
            if let why = SketchDocument(param: p, points: draft.points(p)).problem { return why.message }
        }
        return nil
    }

    /// The reason the Build button is off, in words, or nil when it is on.
    var cannotBuildBecause: String? {
        if trimmedName.isEmpty { return "Give it a name." }
        if let s = sketchProblem { return s }
        if case .refused(let why) = preview.state { return why }
        return nil
    }

    var canBuild: Bool { !building && cannotBuildBecause == nil }

    func build(into designs: DesignModel) async -> CadRevision? {
        guard canBuild else { return nil }
        building = true
        buildProblem = nil
        defer { building = false }
        let rev = await designs.create(draft: draft, name: trimmedName)
        if rev == nil { buildProblem = designs.problem }
        else { RecentShapes().add(draft.spec.id) }
        return rev
    }
}

/// The settings of one shape, driven entirely by what the Mac says about it: a live 3D view that stays put at the top,
/// and under it every setting with its unit, its range and its default.
struct ShapeEditorView: View {
    @ObservedObject var designs: DesignModel
    @StateObject private var model: ShapeEditorModel
    @StateObject private var viewer = ModelViewerController()
    let built: (CadRevision) -> Void
    private let hub: () -> HubAPI?

    @State private var sketching: ShapeParam?
    /// This shape, on its way into the step list, when "Add another shape" was pressed.
    @State private var promoting: CadShapeSeed?
    @FocusState private var typing: Bool

    init(spec: ShapeSpec, designs: DesignModel, hub: @escaping () -> HubAPI?, built: @escaping (CadRevision) -> Void) {
        self.designs = designs
        self.built = built
        self.hub = hub
        _model = StateObject(wrappedValue: ShapeEditorModel(spec: spec, hub: hub))
    }

    var body: some View {
        VStack(spacing: 0) {
            // WHILE A NUMBER IS BEING TYPED, THE PREVIEW AND THE BUILD BAR STEP ASIDE. On a 874 pt phone the preview
            // (about 330 pt), the Build bar with its two buttons (about 125 pt) and the number pad (about 300 pt) leave
            // the settings list roughly 40 pt, so the field being typed into was scrolled out of sight behind them
            // and the customer typed blind. The preview cannot change until the number is committed anyway, and both
            // come back the moment the keyboard goes away.
            if !typing {
                ShapeViewerCard(viewer: viewer, driver: model.preview)
                    .padding(.horizontal, Theme.pad).padding(.top, 6)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(model.draft.spec.blurb).font(.ppCaption).foregroundStyle(Theme.muted)
                    nameCard
                    ForEach(model.draft.spec.groups) { group in
                        let visible = group.params.filter { model.draft.isVisible($0) }
                        if !visible.isEmpty { groupCard(group.title, visible) }
                    }
                    if let p = model.buildProblem {
                        Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("newDesignProblem")
                    }
                    Color.clear.frame(height: 90)
                }
                .padding(Theme.pad)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .ppScreen()
        .navigationTitle(model.draft.spec.name)
        .navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) { if !typing { buildBar } }
        .animation(.easeInOut(duration: 0.2), value: typing)
        // The step list, carrying this shape in as step one with its settings, and the picker already open for
        // the next. `onBuilt` is left alone: that screen has its own Build and its own result.
        .sheet(item: $promoting) { seed in
            CadWorkbenchView(hub: hub, seed: seed)
        }
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("Reset") { model.draft.resetAll() }
                    .disabled(model.draft.isAllDefault)
                    .accessibilityIdentifier("shapeResetAll")
            }
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Done") { typing = false }
            }
        }
        .task { model.start() }
        .onChange(of: model.preview.currentKey) { _, _ in
            if let p = model.preview.current { viewer.show(p.stl) }
        }
        .fullScreenCover(item: $sketching) { p in
            SketchPadView(title: model.draft.spec.name, param: p, points: model.draft.points(p),
                          lineWidthMm: model.draft.spec.params.first { $0.name == "line_width" }.map { model.draft.number($0) }) { pts in
                model.draft.setPoints(p, pts)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("shapeEditor")
    }

    // MARK: Pieces

    private var nameCard: some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                SectionLabel("Name")
                TextField("What is it?", text: $model.name)
                    .font(.ppBody)
                    .focused($typing)
                    .padding(.horizontal, 14).padding(.vertical, 12)
                    .background(Capsule().fill(Theme.chartSurface))
                    .accessibilityIdentifier("designNameField")
            }
        }
    }

    private func groupCard(_ title: String, _ params: [ShapeParam]) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 16) {
                if !title.isEmpty { SectionLabel(title) }
                ForEach(params) { p in control(p).transition(.opacity.combined(with: .move(edge: .top))) }
            }
            .animation(.easeInOut(duration: 0.2), value: model.draft.values.count)
        }
    }

    @ViewBuilder
    private func control(_ p: ShapeParam) -> some View {
        switch p.kind {
        case .num, .int:
            ShapeNumberRow(param: p, value: Binding(get: { model.draft.number(p) }, set: { model.draft.setNumber(p, $0) }),
                           isDefault: model.draft.isDefault(p), reset: { model.draft.reset(p) }, typing: $typing)
        case .bool:
            VStack(alignment: .leading, spacing: 4) {
                Toggle(isOn: Binding(get: { model.draft.flag(p) }, set: { model.draft.setFlag(p, $0) })) {
                    Text(p.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
                }
                .tint(Theme.mark)
                if !p.help.isEmpty { Text(p.help).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("param-\(p.name)")
        case .choice:
            ShapeChoiceRow(param: p, value: Binding(get: { model.draft.text(p) }, set: { model.draft.setChoice(p, $0) }))
        case .points:
            drawingRow(p)
        }
    }

    private func drawingRow(_ p: ShapeParam) -> some View {
        let doc = SketchDocument(param: p, points: model.draft.points(p))
        return VStack(alignment: .leading, spacing: 10) {
            Text(p.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
            SketchMiniature(document: doc)
                .frame(height: 120)
                .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
            if let s = doc.size {
                Text("\(doc.count) points · \(ShapeFormat.number(s.width.rounded())) × \(ShapeFormat.number(s.height.rounded())) mm")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
            if !p.help.isEmpty { Text(p.help).font(.ppCaption).foregroundStyle(Theme.muted) }
            Button { sketching = p } label: { Label("Edit the drawing", systemImage: "pencil.and.scribble") }
                .ppPrimary()
                .accessibilityIdentifier("editDrawing")
        }
        .accessibilityElement(children: .contain)
            .accessibilityIdentifier("param-\(p.name)")
    }

    private var buildBar: some View {
        VStack(spacing: 6) {
            if let why = model.cannotBuildBecause, !model.trimmedName.isEmpty || model.sketchProblem != nil {
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger).lineLimit(3)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityIdentifier("buildBlockedReason")
            }
            Button(model.building ? "Building…" : "Build it") {
                Task { if let rev = await model.build(into: designs) { built(rev) } }
            }
            .ppPrimary()
            .disabled(!model.canBuild)
            .accessibilityIdentifier("buildDesignButton")
            // SEVERAL SHAPES, FROM THE SCREEN THAT HAS ONE.
            //
            // The step list is the surface that holds several (a design there IS an ordered list of steps, and
            // a step can be a catalogue shape), so this hands THIS shape over as its first step, with the
            // settings as the customer left them, and the picker opens for the next one.
            //
            // It is the second shape that moves screens, not the first. Pointing "Start from a basic shape"
            // straight at the step list was my first attempt and it threw away the live preview, the Mac's
            // refusal of a setting as you type it, and the sketch pad -- the step list has none of those,
            // because `/v1/cad/preview` builds ONE catalogue shape and a list of steps has no preview cheaper
            // than a real build. One shape keeps all of it; several get the surface that can hold them.
            Button("Add another shape") { promoting = model.seed }
                .ppSecondary()
                .disabled(model.sketchProblem != nil)
                .accessibilityIdentifier("addAnotherShape")
        }
        .padding(.horizontal, Theme.pad).padding(.top, 10).padding(.bottom, 8)
        .background(.ultraThinMaterial)
    }
}

extension String {
    /// "wall thickness" -> "Wall thickness". The hub writes labels in lower case so they read inside a sentence.
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}

// MARK: - A number

extension EnvironmentValues {
    /// Asked by a number row when its typed field opens: "bring the row named this to the middle of the screen". A screen
    /// with a scroll view answers it (`CadStepEditorView`); with no answer the row behaves as it always did.
    ///
    /// WHY IT EXISTS. With the live model above a step's fields, the first field opened exactly at the top of the keyboard,
    /// and iOS 26's floating keyboard bar -- the "Done" button -- sits OVER that strip. SwiftUI's own keyboard avoidance
    /// counts the keyboard but not that bar, so the field was "visible" under the button: a tap on the end of the number
    /// pressed Done, the field closed, and nothing could be typed. Measured from a screenshot of the failing walk (field at
    /// y 532-552, the Done pill over x 300-380 of it).
    @Entry var revealTypedField: ((String) -> Void)? = nil
}

/// The scroll anchor a number row carries, so a screen can bring it clear of the keyboard.
func typedFieldAnchor(_ name: String) -> String { "typed-field-\(name)" }

struct ShapeNumberRow: View {
    let param: ShapeParam
    @Binding var value: Double
    let isDefault: Bool
    let reset: () -> Void
    var typing: FocusState<Bool>.Binding
    @Environment(\.revealTypedField) private var reveal

    @State private var text = ""
    @State private var editing = false
    @State private var note: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(param.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 6)
                if !isDefault {
                    Button { reset(); note = nil } label: {
                        Image(systemName: "arrow.counterclockwise").font(.system(size: 12, weight: .bold))
                            .foregroundStyle(Theme.muted)
                    }
                    .accessibilityLabel("Reset \(param.label) to \(ShapeFormat.withUnit(param.defaultValue.number ?? 0, param))")
                    .accessibilityIdentifier("reset-\(param.name)")
                }
                valueChip
            }
            Slider(value: $value, in: param.min...param.max, step: param.kind == .int ? 1 : max(param.step, 0.001))
                .tint(Theme.mark)
                .accessibilityLabel(param.label)
                .accessibilityValue(ShapeFormat.withUnit(value, param))
                .accessibilityIdentifier("slider-\(param.name)")
            HStack {
                Text(ShapeFormat.withUnit(param.min, param)).font(.ppMicro).foregroundStyle(Theme.muted)
                Spacer()
                if let note { Text(note).font(.ppMicro).foregroundStyle(Theme.danger) }
                Spacer()
                Text(ShapeFormat.withUnit(param.max, param)).font(.ppMicro).foregroundStyle(Theme.muted)
            }
            if !param.help.isEmpty { Text(param.help).font(.ppCaption).foregroundStyle(Theme.muted) }
        }
        .accessibilityElement(children: .contain)
            .accessibilityIdentifier("param-\(param.name)")
        .id(typedFieldAnchor(param.name))
    }

    private var valueChip: some View {
        Group {
            if editing {
                TextField("", text: $text)
                    .keyboardType(.decimalPad)
                    .multilineTextAlignment(.trailing)
                    .focused(typing)
                    .frame(width: 84)
                    .onSubmit(commit)
                    .onAppear {
                        DispatchQueue.main.async { typing.wrappedValue = true }   // the field only exists now: focus it next turn
                        reveal?(param.name)                                       // and clear of the keyboard's Done bar
                    }
                    .onChange(of: typing.wrappedValue) { _, now in if !now { commit() } }
                    .accessibilityIdentifier("field-\(param.name)")
            } else {
                Button {
                    text = ShapeFormat.number(value); editing = true; typing.wrappedValue = true
                } label: { Text(ShapeFormat.withUnit(value, param)) }
                .accessibilityIdentifier("value-\(param.name)")
            }
        }
        .font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
        .padding(.horizontal, 10).padding(.vertical, 4)
        .background(Capsule().fill(Theme.tintMark))
    }

    /// A typed number is moved inside the range, and the customer is told when it had to be.
    private func commit() {
        guard editing else { return }
        editing = false
        let cleaned = text.replacingOccurrences(of: ",", with: ".").trimmingCharacters(in: .whitespaces)
        guard let typed = Double(cleaned) else { note = "That is not a number."; return }
        let snapped = ShapeDraft.snap(typed, param)
        value = snapped
        note = typed < param.min || typed > param.max
            ? "Limited to \(ShapeFormat.withUnit(snapped, param)): the range is \(ShapeFormat.number(param.min)) to \(ShapeFormat.withUnit(param.max, param))."
            : nil
    }
}

// MARK: - A choice

struct ShapeChoiceRow: View {
    let param: ShapeParam
    @Binding var value: String

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(param.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
            if param.choices.count <= 3 {
                AppSegmentedPicker(param.label, selection: $value) {
                    ForEach(param.choices) { Text($0.label).tag($0.value) }
                }
            } else {
                Picker(param.label, selection: $value) {
                    ForEach(param.choices) { Text($0.label).tag($0.value) }
                }
                .pickerStyle(.menu)
                .tint(Theme.mark)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            if !param.help.isEmpty { Text(param.help).font(.ppCaption).foregroundStyle(Theme.muted) }
        }
        .accessibilityElement(children: .contain)
            .accessibilityIdentifier("param-\(param.name)")
    }
}

// MARK: - The 3D card

struct ShapeViewerCard: View {
    @ObservedObject var viewer: ModelViewerController
    @ObservedObject var driver: ShapePreviewDriver

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous)
                .fill(LinearGradient(colors: [Theme.surface, Theme.chartSurface], startPoint: .top, endPoint: .bottom))
            ModelViewerView(controller: viewer)
                .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                .opacity(isRefused ? 0.45 : 1)
                .accessibilityLabel("A 3D view of the shape. Drag to turn it, pinch to zoom.")
            if driver.current == nil { emptyState }
            VStack {
                HStack(alignment: .top) {
                    if driver.state == .working { ProgressView().tint(Theme.mark).padding(8)
                        .background(Circle().fill(Theme.surface.opacity(0.9))).accessibilityIdentifier("previewWorking") }
                    Spacer()
                    controls
                }
                Spacer()
                HStack(alignment: .bottom) {
                    measurements
                    Spacer()
                }
                banner
            }
            .padding(10)
        }
        .frame(height: 300)
        .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).stroke(Theme.border, lineWidth: 1))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("shapePreview")
    }

    private var isRefused: Bool { if case .refused = driver.state { return true } else { return false } }

    @ViewBuilder private var emptyState: some View {
        switch driver.state {
        case .failed(let why):
            VStack(spacing: 6) {
                LineIcon(name: .workbench, size: 26, stroke: 1.6, color: Theme.muted)
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(.horizontal, 24)
            }
        case .refused: EmptyView()
        default:
            VStack(spacing: 8) {
                ProgressView().tint(Theme.mark)
                Text("Building a preview…").font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
    }

    private var controls: some View {
        VStack(spacing: 8) {
            Menu {
                ForEach(ViewPreset.allCases) { p in
                    Button { viewer.setPreset(p) } label: {
                        Label(p.title, systemImage: viewer.preset == p ? "checkmark" : "cube")
                    }
                }
            } label: { round("cube.transparent", "Views") }
                .accessibilityIdentifier("viewMenu")
            Button { viewer.resetCamera() } label: { round("arrow.counterclockwise", "Reset the view") }
                .accessibilityIdentifier("viewReset")
            // The on/off state is said on the BUTTON (VoiceOver's "Selected"), as the shape picker's category chips do. Put on
            // the image inside the label it never reached the button, so the two toggles always read as off.
            Button { viewer.showBounds.toggle() } label: { round("ruler", "Show the size box", on: viewer.showBounds) }
                .accessibilityAddTraits(viewer.showBounds ? .isSelected : [])
                .accessibilityIdentifier("viewBounds")
            Button { viewer.wireframe.toggle() } label: { round("square.grid.3x3", "Show the wireframe", on: viewer.wireframe) }
                .accessibilityAddTraits(viewer.wireframe ? .isSelected : [])
                .accessibilityIdentifier("viewWireframe")
        }
    }

    private func round(_ symbol: String, _ label: String, on: Bool = false) -> some View {
        Image(systemName: symbol).font(.system(size: 14, weight: .semibold))
            .foregroundStyle(on ? Theme.onMark : Theme.text)
            .frame(width: 34, height: 34)
            .background(Circle().fill(on ? Theme.chip : Theme.surface.opacity(0.92)))
            .overlay(Circle().stroke(Theme.border, lineWidth: 1))
            .accessibilityLabel(label)
    }

    @ViewBuilder private var measurements: some View {
        if let p = driver.current {
            let s = p.sizeMm
            HStack(spacing: 6) {
                chip("W", s[0]); chip("D", s[1]); chip("H", s[2])
                Text(String(format: "%.1f cm³", p.volumeCm3)).font(.ppMicro).foregroundStyle(Theme.muted)
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("Size \(p.sizeText)")
            .accessibilityIdentifier("previewSize")
        }
    }

    private func chip(_ axis: String, _ mm: Double) -> some View {
        HStack(spacing: 3) {
            Text(axis).font(.ppMicro).foregroundStyle(Theme.muted)
            Text(ShapeFormat.number((mm * 10).rounded() / 10)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
        }
        .padding(.horizontal, 8).padding(.vertical, 4)
        .background(Capsule().fill(Theme.surface.opacity(0.92)))
        .overlay(Capsule().stroke(Theme.border, lineWidth: 1))
    }

    @ViewBuilder private var banner: some View {
        switch driver.state {
        case .refused(let why):
            Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger)
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.surface.opacity(0.96)))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Theme.danger.opacity(0.5), lineWidth: 1))
                .accessibilityIdentifier("previewRefused")
        case .failed(let why) where driver.current != nil:
            Text(why).font(.ppCaption).foregroundStyle(Theme.muted)
                .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.surface.opacity(0.94)))
                .accessibilityIdentifier("previewFailed")
        default: EmptyView()
        }
    }
}

// MARK: - A drawing, small

struct SketchMiniature: View {
    let document: SketchDocument

    var body: some View {
        Canvas { ctx, size in
            let pts = document.points
            guard pts.count >= 2 else { return }
            let xs = pts.map { $0[0] }, ys = pts.map { $0[1] }
            let minX = xs.min()!, maxX = xs.max()!, minY = ys.min()!, maxY = ys.max()!
            let w = max(maxX - minX, 1), h = max(maxY - minY, 1)
            let s = min((size.width - 24) / w, (size.height - 24) / h)
            func map(_ p: [Double]) -> CGPoint {
                CGPoint(x: size.width / 2 + (p[0] - (minX + maxX) / 2) * s, y: size.height / 2 - (p[1] - (minY + maxY) / 2) * s)
            }
            var path = Path()
            if document.mode == .smooth, pts.count >= 3 {
                path.addLines(document.smoothCurve().map { map([Double($0.x), Double($0.y)]) }); path.closeSubpath()
            } else {
                path.addLines(pts.map(map))
                if document.isClosed, pts.count >= 3 { path.closeSubpath() }
            }
            if document.isClosed { ctx.fill(path, with: .color(Theme.mark.opacity(0.18))) }
            ctx.stroke(path, with: .color(Theme.mark), style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))
        }
        .accessibilityHidden(true)
    }
}

