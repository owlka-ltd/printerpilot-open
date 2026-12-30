import ClaudeTabUI
import SwiftUI
import PhotosUI

/// One step, edited. EVERY CONTROL ON THIS SCREEN IS DRAWN FROM THE HUB'S OWN DESCRIPTION OF THE FIELD: its label, its unit, its
/// range, its default and its choices (`CadFieldSpec`). A field type is a row (`num` and `int` a slider with a typed value,
/// `vec2`/`vec3` one such slider per axis, `bool` a switch, `choice` a picker, `text` a text field, `profile` an outline
/// editor, `asset` a picture, `params` the chosen ready-made shape's own settings), so an operation the hub adds tomorrow is
/// editable here with no change to the app. The slicer settings screen does the same for 858 settings.
struct CadStepEditorView: View {
    @ObservedObject var model: CadWorkbenchModel
    let stepID: String
    let hub: () -> HubAPI?
    @Environment(\.dismiss) private var dismiss
    @FocusState private var typing: Bool
    @State private var changingShape = false
    /// Set the moment a typed field opens (before the scroll to it), cleared when the keyboard goes: the room below the
    /// last field must already be there when the screen scrolls, or the last field cannot reach the middle.
    @State private var revealing = false
    @StateObject private var library: ShapeLibrary
    /// The edited step's own shape, built on its own, laid over the whole design in orange (`CadStepHighlight`).
    @StateObject private var highlight: CadLivePreview

    init(model: CadWorkbenchModel, stepID: String, hub: @escaping () -> HubAPI?) {
        self.model = model; self.stepID = stepID; self.hub = hub
        _library = StateObject(wrappedValue: ShapeLibrary(hub: hub))
        _highlight = StateObject(wrappedValue: CadLivePreview(hub: hub))
    }

    private var step: CadStep? { model.draft.step(stepID) }

    var body: some View {
        Group {
            if let step, let op = model.op(step.op) {
                editor(step, op)
            } else if let step {
                // The hub no longer lists this operation. Say so rather than showing an empty screen.
                MessageCard(icon: .workbench, title: model.title(of: step),
                            message: "Your Mac does not offer this kind of step any more, so it cannot be edited here. It can still be removed.")
                    .padding(Theme.pad)
            } else {
                Color.clear.onAppear { dismiss() }
            }
        }
        .ppScreen()
        .navigationTitle(step.map { model.title(of: $0) } ?? "Step")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) { Spacer(); Button("Done") { typing = false } }
        }
        .accessibilityIdentifier("cadStepEditor")
        .sheet(isPresented: $changingShape) {
            NavigationStack {
                ShapePickerView(library: library) { spec in
                    model.changeShape(of: stepID, to: spec)
                    changingShape = false
                }
                .navigationTitle("Change the shape")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { changingShape = false } } }
            }
            .task { await library.load() }
        }
    }

    private func editor(_ step: CadStep, _ op: CadOpSpec) -> some View {
        ScrollViewReader { proxy in
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                // THE WHOLE DESIGN, WITH THIS STEP IN ORANGE, ABOVE ITS OWN FIELDS, and the step's handles on it. This
                // picture used to cost the number fields their typing. It never took a touch or the keyboard: it pushed the
                // first field down to the top of the keyboard, under iOS 26's floating Done button, so a tap on the number
                // pressed Done. A field that opens is now brought to the middle of the screen (`revealTypedField`).
                CadLiveModelCard(preview: model.preview, stepNumber: model.stepNumber(of:), emptyText: "The model appears here.",
                                 height: 220, handles: model.placement(of: stepID),
                                 onHandle: { [model, stepID] e in model.handle(e, on: stepID) },
                                 highlight: highlight.state == .ready ? highlight.mesh?.stl : nil)
                    .accessibilityIdentifier("cadStepModel")
                if op.startsFromModel {
                    startCard(step, op)
                } else {
                    Text(op.what.capitalizedFirst).font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("cadStepWhat")
                }
                if let mode = op.field("mode"), mode.kind == .choice { modeCard(step, mode) }
                if step.op == "shape" { shapeCard(step, op) }
                ForEach(CadStepText.editableFields(of: op).filter { !["mode", "kind", "params"].contains($0.name) }) { f in
                    Card { CadFieldRow(model: model, step: step, field: f, typing: $typing) }
                }
                if let axes = model.vocabulary?.axesText, op.fields.contains(where: { $0.kind == .vec3 || $0.kind == .vec2 }) {
                    Text(axes).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                // The model a design starts from is the design: it is not copied or deleted here (a design without it would
                // be a different design; "Build a new shape" is how to start one).
                if !op.startsFromModel {
                    HStack(spacing: 10) {
                        Button { model.draft.duplicate(id: step.id) ; dismiss() } label: { Label("Duplicate", systemImage: "plus.square.on.square") }
                            .ppSecondary().accessibilityIdentifier("cadDuplicateStep")
                        Button(role: .destructive) { model.draft.remove(id: step.id); dismiss() } label: { Label("Delete step", systemImage: "trash") }
                            .ppSecondary(tint: Theme.danger).accessibilityIdentifier("cadDeleteStep").uiProbe("cadDeleteStep")
                    }
                    .padding(.top, 4)
                }
                // While typing, room below the last field so it too can be brought to the middle, clear of the keyboard bar.
                Color.clear.frame(height: revealing || typing ? 360 : 30)
            }
            .padding(Theme.pad)
        }
        .scrollDismissesKeyboard(.interactively)
        // A typed field that opens is brought to the middle, clear of the keyboard and its Done bar, once the keyboard is up.
        .environment(\.revealTypedField) { name in
            revealing = true
            // Twice: once the keyboard is up, and again in case a scroll the finger started was still gliding the first
            // time (its momentum wins over a programmatic scroll; seen on the last field of a box after a swipe).
            for delay in [0.45, 1.0] {
                DispatchQueue.main.asyncAfter(deadline: .now() + delay) {
                    withAnimation(.easeOut(duration: 0.2)) { proxy.scrollTo(typedFieldAnchor(name), anchor: .center) }
                }
            }
        }
        }
        .onChange(of: typing) { _, now in if !now { revealing = false } }
        .onAppear { askForHighlight() }
        .onChange(of: model.draft.step(stepID)) { _, _ in askForHighlight() }
    }

    /// The step on its own, for the orange overlay. Only a step with a position has a shape of its own; rounded edges or a
    /// mirror work on what is already there and have nothing to show on their own.
    private func askForHighlight() {
        guard let d = CadStepHighlight.draft(for: stepID, in: model.draft, has: model.placement(of: stepID) != nil) else {
            highlight.request(CadPartDraft(), design: nil)          // no steps: idle, nothing drawn
            return
        }
        highlight.request(d, design: model.designID)
    }

    // MARK: The model it starts from

    /// READ-ONLY: "Start from <name>", and what can be done to it. Its place, turn and size follow as ordinary fields.
    private func startCard(_ step: CadStep, _ op: CadOpSpec) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 6) {
                Label(CadStepText.startTitle(step, op: op), systemImage: "cube")
                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("cadStartFrom").uiProbe("cadStartFrom")
                Text(CadStepText.startWords).font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("cadStartFromWords")
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // MARK: Add or cut

    /// ADD AND CUT, ON EVERY STEP THAT HAS THEM. The choice is the hub's (`mode`, with its own values), set as the first thing on the
    /// screen because cutting one shape out of another is the most-used step there is.
    private func modeCard(_ step: CadStep, _ f: CadFieldSpec) -> some View {
        let current = step.values[f.name]?.string ?? f.defaultValue?.string ?? f.choices.first ?? ""
        return Card {
            VStack(alignment: .leading, spacing: 8) {
                SectionLabel(f.label.capitalizedFirst)
                AppSegmentedPicker(f.label, selection: Binding(get: { current },
                                                   set: { model.draft.set(f.name, to: .string($0), in: step.id) })) {
                    ForEach(f.choices, id: \.self) { Text($0.capitalizedFirst).tag($0) }
                }
                .accessibilityIdentifier("cadMode")
            }
        }
    }

    // MARK: A ready-made shape

    @ViewBuilder
    private func shapeCard(_ step: CadStep, _ op: CadOpSpec) -> some View {
        let kind = step.values["kind"]?.string ?? ""
        let spec = model.catalogue?.spec(kind)
        Card {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        SectionLabel(op.field("kind")?.label.capitalizedFirst ?? "Shape")
                        Text(spec?.name ?? kind).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    }
                    Spacer()
                    if model.catalogue != nil {
                        Button("Change") { changingShape = true }.ppSecondary().accessibilityIdentifier("cadChangeShape")
                    }
                }
                if let spec { Text(spec.blurb).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
        }
        if let spec {
            CadShapeParamsView(spec: spec, step: step, model: model, typing: $typing)
        }
    }
}

// MARK: - A field

struct CadFieldRow: View {
    @ObservedObject var model: CadWorkbenchModel
    let step: CadStep
    let field: CadFieldSpec
    var typing: FocusState<Bool>.Binding
    @State private var linking: LinkTarget?

    private var value: CadValue? { step.values[field.name] }

    var body: some View {
        rowBody.sheet(item: $linking) { t in CadLinkSheetFor(model: model, target: t, unit: field.unit) }
    }

    @ViewBuilder private var rowBody: some View {
        switch field.kind {
        case .num, .int: numberRow(label: field.label, component: nil)
        case .vec2, .vec3: vectorRow
        case .bool:
            Toggle(isOn: Binding(get: { value?.bool ?? false }, set: { model.draft.set(field.name, to: .bool($0), in: step.id) })) {
                Text(field.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
            }
            .tint(Theme.mark)
            .accessibilityIdentifier("param-\(field.name)")
        case .choice:
            ShapeChoiceRow(param: CadFieldBridge.param(field, label: field.label),
                           value: Binding(get: { value?.string ?? field.defaultValue?.string ?? field.choices.first ?? "" },
                                          set: { model.draft.set(field.name, to: .string($0), in: step.id) }))
        case .text:
            VStack(alignment: .leading, spacing: 8) {
                SectionLabel(field.label.capitalizedFirst)
                TextField("Type it here", text: Binding(get: { value?.string ?? "" },
                                                        set: { model.draft.set(field.name, to: .string($0), in: step.id) }))
                    .font(.ppBody)
                    .focused(typing)
                    .padding(.horizontal, 14).padding(.vertical, 12)
                    .background(Capsule().fill(Theme.chartSurface))
                    .accessibilityIdentifier("field-\(field.name)")
            }
        case .profile:
            CadProfileRow(profile: Binding(get: { CadProfile(value) ?? .starter },
                                           set: { model.draft.set(field.name, to: $0.value, in: step.id) }),
                          field: field, typing: typing)
        case .asset:
            CadAssetRow(model: model, step: step, field: field)
        case .params:
            EmptyView()                        // drawn by the shape card, from the catalogue
        case .model:
            EmptyView()                        // the model a design starts from: its name is the step's title, never edited
        case .sketch:
            CadSketchRow(model: model, step: step, field: field)
        case .other(let raw):
            VStack(alignment: .leading, spacing: 4) {
                Text(field.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
                Text("This kind of setting (\(raw)) needs a newer PrinterPilot to edit. It is kept as it is.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
    }

    private func numberRow(label: String, component: Int?) -> some View {
        let p = CadFieldBridge.param(field, label: label, name: component.map { "\(field.name)-\($0)" })
        let current: Double = {
            if let c = component { return value?.array?[safe: c]?.number ?? field.defaultValue?.array?[safe: c]?.number ?? field.min ?? 0 }
            return value?.number ?? field.defaultNumber ?? field.min ?? 0
        }()
        let dflt: Double? = component.map { field.defaultValue?.array?[safe: $0]?.number } ?? field.defaultNumber
        let key = CadLinks.key(step: step.id, field: field.name, index: component)
        let formula = model.formula(for: key)
        return VStack(alignment: .trailing, spacing: 4) {
            // A NUMBER THAT FOLLOWS A VARIABLE is the hub's to write: its slider rests, and the chip says what it follows.
            if model.hasVariables {
                CadLinkChip(formula: formula, action: { linking = LinkTarget(key: key, label: label, current: current) },
                            identifier: "cadLinkChip-\(key)")
            }
            Group {
                if field.min != nil, field.max != nil {
                    ShapeNumberRow(param: p, value: Binding(get: { current }, set: { write($0, component) }),
                                   isDefault: dflt == nil || dflt == current,
                                   reset: { if let dflt { write(dflt, component) } }, typing: typing)
                } else {
                    CadPlainNumberRow(label: label, unit: field.unit, value: Binding(get: { current }, set: { write($0, component) }), typing: typing)
                }
            }
            .disabled(formula != nil)
            .opacity(formula != nil ? 0.55 : 1)
        }
    }

    private func write(_ x: Double, _ component: Int?) {
        let clamped = field.clamp(x)
        guard let c = component else { model.draft.set(field.name, to: .number(clamped), in: step.id); return }
        var parts = value?.array ?? field.defaultValue?.array ?? Array(repeating: .number(field.min ?? 0), count: field.arity)
        while parts.count < field.arity { parts.append(.number(field.min ?? 0)) }
        parts[c] = .number(clamped)
        model.draft.set(field.name, to: .array(parts), in: step.id)
    }

    /// One slider per number, named by axis; the hub's axes sentence is shown under the fields.
    private var vectorRow: some View {
        let names = field.kind == .vec3 ? CadFieldBridge.axes3 : CadFieldBridge.axes2
        return VStack(alignment: .leading, spacing: 14) {
            SectionLabel(field.label.capitalizedFirst)
            ForEach(0..<field.arity, id: \.self) { i in numberRow(label: "\(field.label), \(names[i])", component: i) }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("param-\(field.name)")
    }
}

/// Turns the hub's description of a field into the `ShapeParam` the shape editor's rows already know how to draw, so the two
/// halves of the app have one set of sliders, typed values and choice pickers.
enum CadFieldBridge {
    /// Which number of a position or size is which. The hub states its axes once ("X is left to right, Y is front to back, Z is
    /// up", `conventions.axes`) and the editor shows that sentence; the numbers are named by those letters.
    static let axes3 = ["X", "Y", "Z"]
    static let axes2 = ["X", "Y"]

    /// The sketch pad's limits for a list of corner points: the hub's own, from its outline description. A hub that does not
    /// publish them gets a wide range, and its refusal sentence says what the real limit is.
    static func padParam(label: String, points: [[Double]], polygon: CadProfileSpec?) -> ShapeParam {
        ShapeParam(name: "outline", kind: .points, label: label, unit: "mm", defaultValue: .points(points),
                   minPoints: polygon?.minPoints ?? 3, maxPoints: polygon?.maxPoints ?? 1000, extent: polygon?.extent ?? 2000,
                   drawing: "closed")
    }

    /// A slider's grain. Not a limit: a typed number is only moved onto it, and the hub still judges the value.
    static func step(_ f: CadFieldSpec) -> Double { f.kind == .int ? 1 : (f.unit == "degrees" ? 1 : 0.1) }

    static func param(_ f: CadFieldSpec, label: String, name: String? = nil) -> ShapeParam {
        switch f.kind {
        case .choice:
            return ShapeParam(name: name ?? f.name, kind: .choice, label: label, unit: "", step: 1,
                              defaultValue: .text(f.defaultValue?.string ?? f.choices.first ?? ""),
                              choices: f.choices.map { ShapeChoice(value: $0, label: $0.capitalizedFirst) })
        default:
            let lo = f.min ?? 0, hi = Swift.max(f.max ?? lo + 1, lo + 0.001)
            return ShapeParam(name: name ?? f.name, kind: f.kind == .int ? .int : .num, label: label, unit: f.unit,
                              min: lo, max: hi, step: step(f), defaultValue: .number(f.defaultNumber ?? lo))
        }
    }
}

extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}

/// A number with no published range: a typed value, and the hub's refusal if it will not take it.
struct CadPlainNumberRow: View {
    let label: String
    let unit: String
    @Binding var value: Double
    var typing: FocusState<Bool>.Binding
    @State private var text = ""

    var body: some View {
        HStack {
            Text(label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            TextField("", text: $text)
                .keyboardType(.decimalPad).multilineTextAlignment(.trailing).focused(typing).frame(width: 84)
                .font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                .padding(.horizontal, 10).padding(.vertical, 6).background(Capsule().fill(Theme.tintMark))
                .onAppear { text = ShapeFormat.number(value) }
                .onChange(of: text) { _, t in
                    if let d = Double(t.replacingOccurrences(of: ",", with: ".")) { value = d }
                }
                .accessibilityIdentifier("field-\(label)")
            if !unit.isEmpty { Text(unit == "degrees" ? "°" : unit).font(.ppCaption).foregroundStyle(Theme.muted) }
        }
    }
}

// MARK: - The settings of a ready-made shape

/// The chosen shape's own settings, from the catalogue the hub published: the same rows as the shape editor.
struct CadShapeParamsView: View {
    let spec: ShapeSpec
    let step: CadStep
    @ObservedObject var model: CadWorkbenchModel
    var typing: FocusState<Bool>.Binding
    @State private var sketching: ShapeParam?
    @State private var linking: LinkTarget?

    private var draft: ShapeDraft {
        var json: [String: Any] = [:]
        for (k, v) in step.values["params"]?.object ?? [:] { json[k] = v.json }
        return ShapeDraft(spec: spec, params: json)
    }

    private func write(_ d: ShapeDraft) {
        model.draft.set("params", to: .object(d.params.mapValues { CadValue(json: $0) }), in: step.id)
    }

    var body: some View {
        let d = draft
        ForEach(d.spec.groups) { group in
            let visible = group.params.filter { d.isVisible($0) }
            if !visible.isEmpty {
                Card {
                    VStack(alignment: .leading, spacing: 16) {
                        if !group.title.isEmpty { SectionLabel(group.title) }
                        ForEach(visible) { p in control(p, d) }
                    }
                }
            }
        }
        .fullScreenCover(item: $sketching) { p in
            SketchPadView(title: spec.name, param: p, points: draft.points(p)) { pts in
                var n = draft; n.setPoints(p, pts); write(n)
            }
        }
        .sheet(item: $linking) { t in CadLinkSheetFor(model: model, target: t, unit: "") }
    }

    @ViewBuilder
    private func control(_ p: ShapeParam, _ d: ShapeDraft) -> some View {
        switch p.kind {
        case .num, .int:
            let key = "\(step.id).params.\(p.name)"
            let formula = model.formula(for: key)
            VStack(alignment: .trailing, spacing: 4) {
                if model.hasVariables {
                    CadLinkChip(formula: formula, action: { linking = LinkTarget(key: key, label: p.label, current: d.number(p)) },
                                identifier: "cadLinkChip-\(key)")
                }
                ShapeNumberRow(param: p, value: Binding(get: { d.number(p) }, set: { var n = draft; n.setNumber(p, $0); write(n) }),
                               isDefault: d.isDefault(p), reset: { var n = draft; n.reset(p); write(n) }, typing: typing)
                    .disabled(formula != nil).opacity(formula != nil ? 0.55 : 1)
            }
        case .bool:
            Toggle(isOn: Binding(get: { d.flag(p) }, set: { var n = draft; n.setFlag(p, $0); write(n) })) {
                Text(p.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
            }
            .tint(Theme.mark)
        case .choice:
            ShapeChoiceRow(param: p, value: Binding(get: { d.text(p) }, set: { var n = draft; n.setChoice(p, $0); write(n) }))
        case .points:
            VStack(alignment: .leading, spacing: 10) {
                Text(p.label.capitalizedFirst).font(.ppBodyMedium).foregroundStyle(Theme.text)
                SketchMiniature(document: SketchDocument(param: p, points: d.points(p)))
                    .frame(height: 110)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
                Button { sketching = p } label: { Label("Edit the drawing", systemImage: "pencil.and.scribble") }.ppPrimary()
            }
        }
    }
}

// MARK: - The outline of a prism

/// Draw your own outline. Three kinds, as the hub describes them: corner points you tap in and drag, a regular many-sided shape, or
/// a rounded rectangle. The corner-points editor is the sketch pad the shape library already has (tap to add a point, drag to
/// move it, tap a line to put a point into it, a Numbers view for exact positions), so drawing feels the same in both places.
/// How many corners, how far out, and every number of the other two kinds come from the hub's description of the outline.
struct CadProfileRow: View {
    @Binding var profile: CadProfile
    let field: CadFieldSpec
    var typing: FocusState<Bool>.Binding
    @State private var drawing = false

    private func spec(_ k: CadProfile.Kind) -> CadProfileSpec? { field.profiles.first { $0.kind == k.rawValue } }
    private var padParam: ShapeParam { CadFieldBridge.padParam(label: field.label, points: profile.points, polygon: spec(.polygon)) }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            SectionLabel(field.label.capitalizedFirst)
            Picker(field.label, selection: Binding(get: { profile.kind },
                                                   set: { profile = profile.switched(to: $0, fields: spec($0)?.fields ?? []) })) {
                ForEach(CadProfile.Kind.allCases) { Text((spec($0)?.what ?? $0.fallbackTitle).capitalizedFirst).tag($0) }
            }
            .pickerStyle(.menu).tint(Theme.mark)
            .accessibilityIdentifier("cadProfileKind")
            switch profile.kind {
            case .polygon:
                let doc = SketchDocument(param: padParam, points: profile.points)
                SketchMiniature(document: doc)
                    .frame(height: 130)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
                    .accessibilityIdentifier("cadProfileMiniature")
                if let s = doc.size {
                    Text("\(doc.count) points · \(ShapeFormat.number(s.width.rounded())) × \(ShapeFormat.number(s.height.rounded())) mm")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("cadProfileSummary")
                }
                Button { drawing = true } label: { Label("Draw the outline", systemImage: "pencil.and.scribble") }
                    .ppPrimary().accessibilityIdentifier("cadDrawOutline")
            default:
                ForEach(spec(profile.kind)?.fields ?? []) { f in
                    let p = CadFieldBridge.param(f, label: f.label)
                    let current = profile.numbers[f.name] ?? f.defaultNumber ?? f.min ?? 0
                    let set: (Double) -> Void = { profile.numbers[f.name] = f.clamp($0) }
                    if f.min != nil, f.max != nil {
                        ShapeNumberRow(param: p, value: Binding(get: { current }, set: set),
                                       isDefault: f.defaultNumber == nil || f.defaultNumber == current,
                                       reset: { if let d = f.defaultNumber { set(d) } }, typing: typing)
                    } else {
                        CadPlainNumberRow(label: f.label, unit: f.unit, value: Binding(get: { current }, set: set), typing: typing)
                    }
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("param-profile")
        .fullScreenCover(isPresented: $drawing) {
            SketchPadView(title: "Outline", param: padParam, points: profile.points) { pts in profile.points = pts }
        }
    }
}

// MARK: - A picture

struct CadAssetRow: View {
    @ObservedObject var model: CadWorkbenchModel
    let step: CadStep
    let field: CadFieldSpec
    @State private var picked: PhotosPickerItem?
    @State private var working = false
    @State private var problem: String?

    private var chosen: Bool { (step.values[field.name]?.string ?? "").isEmpty == false }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel(field.label.capitalizedFirst)
            if model.designID == nil {
                // A picture is stored WITH a design on the Mac, so there must be one first.
                Text("A picture is kept with the design on your Mac. Build the design once, then come back to choose it.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cadAssetNeedsDesign")
            } else {
                PhotosPicker(selection: $picked, matching: .images) {
                    Label(chosen ? "Choose a different picture" : "Choose a picture", systemImage: "photo")
                }
                .ppSecondary().disabled(working)
                .accessibilityIdentifier("cadChoosePicture")
                if chosen { Text("A picture is chosen.").font(.ppCaption).foregroundStyle(Theme.muted) }
            }
            if working { ProgressView().tint(Theme.mark) }
            if let problem { Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).accessibilityIdentifier("cadAssetProblem") }
        }
        .onChange(of: picked) { _, item in
            guard let item else { return }
            Task { await upload(item) }
        }
    }

    private func upload(_ item: PhotosPickerItem) async {
        guard let design = model.designID else { return }
        working = true; problem = nil
        defer { working = false; picked = nil }
        do {
            guard let raw = try await item.loadTransferable(type: Data.self) else { problem = "That picture could not be read."; return }
            let data = CadAssetPrep.acceptable(raw)
            guard let h = model.hubForAssets() else { problem = "Connect your Mac first."; return }
            let asset = try await h.addCadAsset(design: design, data: data)
            model.draft.set(field.name, to: .string(asset.asset), in: step.id)
        } catch {
            problem = CadWorkbenchModel.words(error)
        }
    }
}

enum CadAssetPrep {
    /// PNG and JPEG go as they are. A phone photo is often HEIC, which the hub does not read, so that one is turned into JPEG; a
    /// file the phone cannot read is sent unchanged and the hub says what it thinks of it.
    static func acceptable(_ data: Data) -> Data {
        let png: [UInt8] = [0x89, 0x50, 0x4E, 0x47], jpg: [UInt8] = [0xFF, 0xD8, 0xFF]
        let head = [UInt8](data.prefix(4))
        if head.starts(with: png) || head.starts(with: jpg) { return data }
        if let s = String(data: data.prefix(4096), encoding: .utf8)?.lowercased(), s.contains("<svg") { return data }
        return UIImage(data: data)?.jpegData(compressionQuality: 0.9) ?? data
    }
}

// MARK: - The model above a step's fields

/// Which part of the design is "this step": the step built on its own, as an ADD even when it cuts (a cut on its own is
/// nothing), in the design's own coordinates, so it lands exactly where it sits in the whole.
enum CadStepHighlight {
    static func draft(for stepID: String, in d: CadPartDraft, has placement: Bool) -> CadPartDraft? {
        guard placement, var s = d.step(stepID) else { return nil }
        if s.values["mode"] != nil { s.values["mode"] = .string("add") }
        return CadPartDraft(name: "Highlight", steps: [s], schema: d.schema)
    }
}

// MARK: - Following a variable

/// Which number a link sheet is about.
struct LinkTarget: Identifiable, Equatable {
    let key: String
    let label: String
    let current: Double
    var id: String { key }
}

/// The link sheet for one number of a step, wired to the design: follow a variable or a formula, make a variable of this number,
/// or stop following.
struct CadLinkSheetFor: View {
    @ObservedObject var model: CadWorkbenchModel
    let target: LinkTarget
    let unit: String

    var body: some View {
        if let spec = model.vocabulary?.variables {
            CadLinkSheet(title: target.label.capitalizedFirst, current: target.current, unit: unit,
                         formula: model.formula(for: target.key), variables: model.variablesForLinking, spec: spec,
                         onLink: { model.link(target.key, to: $0) },
                         onMakeVariable: { name in
                             model.setVariable(CadVariableDraft(name: name, value: target.current))
                             model.link(target.key, to: name)
                         })
        }
    }
}

// MARK: - A sketch

/// A step's SKETCH: a picture of it, what is drawn, and the editor. A hub that publishes no sketch description gets the plain
/// "needs a newer PrinterPilot" line and the sketch is kept as it is.
struct CadSketchRow: View {
    @ObservedObject var model: CadWorkbenchModel
    let step: CadStep
    let field: CadFieldSpec
    @State private var editing = false

    private var sketch: CadSketch? { CadSketch(step.values[field.name]) ?? CadSketch(field.defaultValue) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionLabel(field.label.capitalizedFirst)
            if let spec = field.sketch, let k = sketch {
                CadSketchMiniature(sketch: k, side: spec.isHalfSection, path: spec.isPath)
                    .frame(height: 140)
                    .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.chartSurface))
                    .accessibilityIdentifier("cadSketchMiniature")
                Text(CadStepText.sketch(k) ?? k.summary).font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("cadSketchSummary")
                Button { editing = true } label: { Label("Edit the sketch", systemImage: "pencil.and.ruler") }
                    .ppPrimary()
                    .accessibilityIdentifier("cadEditSketch")
                    .uiProbe("cadEditSketch")
            } else {
                Text("This kind of setting (sketch) needs a newer PrinterPilot to edit. It is kept as it is.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
        .fullScreenCover(isPresented: $editing) {
            if let spec = field.sketch, let k = sketch {
                let prefix = "\(step.id).\(field.name)."
                let mine = model.draft.links.filter { $0.key.hasPrefix(prefix) }
                CadSketchEditorView(
                    title: field.label.capitalizedFirst,
                    model: CadSketchEditorModel(spec: spec, sketch: k,
                                                links: Dictionary(uniqueKeysWithValues: mine.map { (String($0.key.dropFirst(prefix.count)), $0.value) }),
                                                variables: model.variablesForLinking, variablesSpec: model.vocabulary?.variables,
                                                hub: model.hubForAssets)
                ) { done, links, made in
                    var d = model.draft
                    for v in made where !d.variables.contains(where: { $0.name == v.name }) {
                        d.variables.append(CadVariableDraft(name: v.name, value: v.value))
                    }
                    d.links = d.links.filter { !$0.key.hasPrefix(prefix) }
                    for (rule, f) in links { d.links[prefix + rule] = f }
                    d.set(field.name, to: done.value, in: step.id)
                    model.draft = d                                   // one change, one undo
                }
            }
        }
    }
}

/// A small picture of a sketch: its outlines filled, its lines drawn, fitted to the space.
struct CadSketchMiniature: View {
    let sketch: CadSketch
    var side = false
    var path = false

    var body: some View {
        Canvas { ctx, size in
            guard let b = sketch.bounds else { return }
            var lo = b.min, hi = b.max
            if side { lo.x = min(lo.x, 0) }
            let w = max(hi.x - lo.x, 1), h = max(hi.y - lo.y, 1)
            let s = min((size.width - 24) / CGFloat(w), (size.height - 24) / CGFloat(h))
            let mid = (lo + hi) / 2
            let f = SketchFrame(scale: s, origin: CGPoint(x: size.width / 2 - CGFloat(mid.x) * s, y: size.height / 2 + CGFloat(mid.y) * s))
            var fill = Path()
            for l in path ? [] : CadSketchOutlines.loops(sketch) { fill.addLines(l.map(f.screen)); fill.closeSubpath() }
            ctx.fill(fill, with: .color(Theme.mark.opacity(0.18)), style: FillStyle(eoFill: true))
            for e in sketch.entities {
                var p = Path()
                if e.type == "line", let (a, c) = sketch.ends(e.id) { p.move(to: f.screen(a)); p.addLine(to: f.screen(c)) }
                else if e.type == "arc", let pts = CadSketchOutlines.arcPath(sketch, e) { p.addLines(pts.map(f.screen)) }
                else if e.type == "circle", let c = sketch.point(e.centre), let r = e.r {
                    let cs = f.screen(c), rs = CGFloat(r) * s
                    p.addEllipse(in: CGRect(x: cs.x - rs, y: cs.y - rs, width: 2 * rs, height: 2 * rs))
                }
                ctx.stroke(p, with: .color(Theme.mark), style: StrokeStyle(lineWidth: 2, lineCap: .round))
            }
            if side {
                var axis = Path(); axis.move(to: CGPoint(x: f.origin.x, y: 0)); axis.addLine(to: CGPoint(x: f.origin.x, y: size.height))
                ctx.stroke(axis, with: .color(Theme.mark.opacity(0.6)), style: StrokeStyle(lineWidth: 1, dash: [4, 3]))
            }
        }
        .accessibilityHidden(true)
    }
}
