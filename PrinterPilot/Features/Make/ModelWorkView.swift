import ClaudeTabUI
import SwiftUI

/// Look inside a model in the Library (its parts, sizes, colours, whether each is watertight) and, for a 3MF, stretch a part or
/// cut a hole in it. An edit is saved as a NEW Library model; the original is never changed. The phone's twin of the Mac app's
/// Models screen (`desktop/src/Models.tsx`), driven by `ModelWorkModel` / `ModelWork`.
///
/// It touches no printer. It has no Start, Pause or Cancel. Inspect begins at the tap on "Look inside" and edit at the tap on
/// "Make the change": nothing here reads a model on load, on a timer or on a retry. Only the Library LIST is read on open.
///
/// This view draws; every sentence, number and request is decided in `ModelWorkModel.swift`.
struct ModelWorkView: View {
    @StateObject private var model: ModelWorkModel
    /// When the screen is opened for ONE model (from a file's CAD options), the Library list is not the first thing it shows.
    let showsLibrary: Bool
    private let hub: () -> HubAPI?

    init(hub: @escaping () -> HubAPI?, preselected: ModelWork.Choice? = nil) {
        _model = StateObject(wrappedValue: ModelWorkModel(hub: hub, preselected: preselected))
        showsLibrary = preselected == nil
        self.hub = hub
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if showsLibrary { libraryPart }
                detailPart
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("Change a model").navigationBarTitleDisplayMode(.inline)
        .task { if showsLibrary { await model.loadLibrary() } }
    }

    // MARK: the Library

    @ViewBuilder private var libraryPart: some View {
        switch model.libraryPhase {
        case .idle, .loading:
            ProgressView().tint(Theme.mark).frame(maxWidth: .infinity)
        case .failed(let why):
            Card {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Your Library isn't available").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(why).font(.ppBody).foregroundStyle(Theme.darkGrey).textSelection(.enabled)
                        .accessibilityIdentifier("modelWorkLibraryError")
                    Button("Try again") { Task { await model.loadLibrary() } }.ppSecondary()
                }
            }
        case .ready:
            Text(model.library.countText).font(.ppCaption).foregroundStyle(Theme.muted)
            if let t = model.library.emptyTitle {
                VStack(alignment: .leading, spacing: 6) {
                    Text(t).font(.ppHeadline).foregroundStyle(Theme.text)
                    Text(model.library.emptyMessage ?? "").font(.ppBody).foregroundStyle(Theme.darkGrey)
                }
                .accessibilityIdentifier("modelWorkLibraryEmpty")
            }
            ForEach(model.library.models) { m in libraryRow(m) }
            if !model.library.stepFiles.isEmpty { stepRows }
            if let o = model.library.othersNote {
                Text(o).font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
    }

    private func libraryRow(_ m: ModelWork.Choice) -> some View {
        Button { model.choose(m) } label: {
            Card(padding: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack {
                        Text(m.name).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                        if !m.format.isEmpty { Text("· \(m.format)").font(.ppCaptionSemi).foregroundStyle(Theme.muted) }
                        Spacer(minLength: 0)
                        if model.chosen?.id == m.id { Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.markStrong) }
                    }
                    Text(m.problem ?? m.detail).font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(m.problem != nil || model.busy)
        .accessibilityIdentifier("modelWorkModel-\(m.id)")
    }

    /// STEP files: a CAD drawing, not a mesh, so "Make printable" turns one into an STL beside it (plan E5).
    @ViewBuilder private var stepRows: some View {
        SectionLabel("STEP files")
        Text(ModelWork.stepWords).font(.ppCaption).foregroundStyle(Theme.muted)
        ForEach(model.library.stepFiles) { f in
            Card(padding: 12) {
                HStack(spacing: 10) {
                    // Every file row shows its picture: the hub's render of the STEP file, else the STEP icon and why not.
                    FilePicture(request: .file(path: f.path, kind: f.kind))
                        .accessibilityIdentifier("modelWorkStepPicture-\(f.id)")
                    VStack(alignment: .leading, spacing: 3) {
                        Text(f.name).font(.ppBody).foregroundStyle(Theme.text)
                        Text(f.detail).font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    Spacer(minLength: 0)
                    if model.importingStep == f.id {
                        ProgressView().tint(Theme.mark)
                    } else {
                        Button("Make printable") { Task { await model.makePrintable(f) } }
                            .ppSecondary().disabled(model.busy)
                            .accessibilityIdentifier("modelWorkMakePrintable-\(f.id)")
                    }
                }
            }
        }
        if let e = model.stepError {
            Text(e).font(.ppBody).foregroundStyle(Theme.danger).textSelection(.enabled).accessibilityIdentifier("modelWorkStepError")
        }
    }

    // MARK: the chosen model

    @ViewBuilder private var detailPart: some View {
        if let c = model.chosen {
            Card {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 12) {
                        FilePicture(request: .file(path: c.path, kind: c.kind), width: 56)
                        Text(c.name).font(.ppHeadline).foregroundStyle(Theme.text).textSelection(.enabled)
                    }
                    // HOW MANY FIT on each printer, for the model being looked at (nothing for a bookmark: no file).
                    if let path = c.path {
                        FitsSummaryView(path: path, name: c.name)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if model.looking {
                        HStack(spacing: 8) {
                            ProgressView().tint(Theme.mark)
                            Text("Your Mac is reading \(c.name). A big model can take a minute or two.")
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        .accessibilityIdentifier("modelWorkLooking")
                    } else {
                        Button { Task { await model.lookInside() } } label: {
                            Text(model.view == nil ? "Look inside" : "Look inside again")
                        }
                        .ppPrimary().disabled(model.busy)
                        .accessibilityIdentifier("modelWorkLookInside")
                    }
                }
            }
            // THE MODEL ITSELF, to tap on (plan E4): the hub's preview of the file, with the whole-model verbs under it.
            ModelWorkCanvas(model: model, hub: hub)
        } else if showsLibrary {
            Text("Choose a model to see what is inside it.").font(.ppBody).foregroundStyle(Theme.muted)
        }
        if let e = model.viewError {
            problemCard(e, id: "modelWorkInspectError")
        }
        if let d = model.meshDone { meshDoneCard(d) }
        if model.chosen != nil { MeshCombineSection(model: model) }
        if let d = model.done { doneCard(d) }
        if let v = model.view {
            inspection(v)
            if v.edit != nil { editForm(v) }
            else if let why = v.cannotEdit {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).textSelection(.enabled)
                    .accessibilityIdentifier("modelWorkCannotEdit")
            }
        }
    }

    private func problemCard(_ text: String, id: String) -> some View {
        Card {
            Text(text).font(.ppBody).foregroundStyle(Theme.danger).textSelection(.enabled)
        }
        .accessibilityIdentifier(id)
    }

    private func swatch(_ hex: String?) -> some View {
        Group {
            if let c = ModelWork.color(hex: hex) {
                Circle().fill(c).frame(width: 12, height: 12).overlay(Circle().stroke(Theme.border, lineWidth: 1))
            }
        }
    }

    private func colours(_ rows: [ModelWork.ColourRow]) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(rows) { c in
                HStack(spacing: 6) {
                    swatch(c.colour)
                    Text(c.area.isEmpty ? c.label : "\(c.label) · \(c.area)").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        }
    }

    private func inspection(_ v: ModelWork.InspectView) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(v.title).font(.ppTitle).foregroundStyle(Theme.text).textSelection(.enabled)
            if let s = v.subtitle { Text(s).font(.ppCaption).foregroundStyle(Theme.muted).textSelection(.enabled) }
            Text(v.frameNote).font(.ppCaption).foregroundStyle(Theme.muted)
            ForEach(v.tiles) { t in
                HStack {
                    Text(t.label).font(.ppCaption).foregroundStyle(Theme.muted)
                    Spacer(minLength: 8)
                    Text(t.value).font(.ppBody).foregroundStyle(Theme.text)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("modelWorkTile-\(t.id)")
            }
            if let n = v.slicerNote { Text(n).font(.ppBody).foregroundStyle(Theme.darkGrey).textSelection(.enabled) }
            ForEach(Array(v.warnings.enumerated()), id: \.offset) { _, w in
                Text(w).font(.ppBody).foregroundStyle(Theme.danger).textSelection(.enabled)
            }
            ForEach(Array(v.notes.enumerated()), id: \.offset) { _, w in
                Text(w).font(.ppBody).foregroundStyle(Theme.darkGrey).textSelection(.enabled)
            }
            if !v.colours.isEmpty {
                SectionLabel("Colours")
                colours(v.colours)
            }
            SectionLabel(v.parts.count == 1 ? "Part" : "Parts")
            ForEach(v.parts) { p in partCard(p) }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("modelWorkInspection")
    }

    private func partCard(_ p: ModelWork.PartRow) -> some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 4) {
                if let u = p.unreadable {
                    Text(p.name).font(.ppBody).foregroundStyle(Theme.text)
                    Text(u).font(.ppCaption).foregroundStyle(Theme.warning).textSelection(.enabled)
                } else {
                    HStack {
                        Text((p.index.map { "\($0). " } ?? "") + p.name).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                        Spacer(minLength: 0)
                        if let r = p.role { Text(r).font(.ppCaptionSemi).foregroundStyle(Theme.warning) }
                    }
                    Text([p.size, p.faces, p.volume.isEmpty ? nil : "Volume \(p.volume)"].compactMap { $0 }.joined(separator: " · "))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                    if p.watertight == true { Text("Watertight").font(.ppCaption).foregroundStyle(Theme.success) }
                    if p.watertight == false {
                        Text("Not watertight" + (p.gaps.map { ": \($0)" } ?? "")).font(.ppCaption).foregroundStyle(Theme.danger)
                    }
                    if let e = p.extruder {
                        HStack(spacing: 6) { swatch(p.colour); Text(e).font(.ppCaption).foregroundStyle(Theme.muted) }
                    }
                    if !p.colours.isEmpty { colours(p.colours) }
                    if let a = p.approximate { Text(a).font(.ppCaption).foregroundStyle(Theme.muted) }
                    if let b = p.bounds { Text("Lies at \(b)").font(.ppCaption).foregroundStyle(Theme.muted).textSelection(.enabled) }
                }
            }
        }
        .accessibilityIdentifier("modelWorkPart-\(p.id + 1)")
    }

    // MARK: the change

    private func doneCard(_ d: ModelWork.EditDone) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                Text(d.title).font(.ppHeadline).foregroundStyle(Theme.success)
                Text(d.text).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                if let s = d.hubSummary, !s.isEmpty {
                    Text(s).font(.ppCaption).foregroundStyle(Theme.muted).textSelection(.enabled)
                        .accessibilityIdentifier("modelWorkHubSummary")
                }
                ForEach(d.lines) { l in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(l.text).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                        ForEach(Array(l.warnings.enumerated()), id: \.offset) { _, w in
                            Text(w).font(.ppCaption).foregroundStyle(Theme.warning).textSelection(.enabled)
                        }
                    }
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("modelWorkDone")
    }

    private func meshDoneCard(_ d: MeshCombine.Done) -> some View {
        Card {
            VStack(alignment: .leading, spacing: 8) {
                Text(d.title).font(.ppHeadline).foregroundStyle(Theme.success)
                Text(d.text).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                if let s = d.hubSummary, !s.isEmpty {
                    Text(s).font(.ppBody).foregroundStyle(Theme.text).textSelection(.enabled)
                        .accessibilityIdentifier("meshHubSummary")
                }
                ForEach(Array(d.measured.enumerated()), id: \.offset) { _, line in
                    Text(line).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .accessibilityIdentifier("meshMeasured")
                ForEach(Array(d.notes.enumerated()), id: \.offset) { _, n in
                    Text(n).font(.ppBody).foregroundStyle(Theme.warning).textSelection(.enabled)
                }
                if let m = d.meshNote, !m.isEmpty {
                    Text(m).font(.ppCaption).foregroundStyle(Theme.muted).textSelection(.enabled)
                        .accessibilityIdentifier("meshNote")
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("meshDone")
    }

    private func editForm(_ v: ModelWork.InspectView) -> some View {
        let form = v.edit!
        return VStack(alignment: .leading, spacing: 10) {
            SectionLabel("Change a part")
            ForEach(Array(model.drafts.enumerated()), id: \.element.id) { i, d in
                StepEditor(n: i + 1, form: form, draft: Binding(
                    get: { model.drafts.indices.contains(i) ? model.drafts[i] : d },
                    set: { if model.drafts.indices.contains(i) { model.drafts[i] = $0 } }),
                    disabled: model.making, onRemove: { model.removeStep(d.id) })
            }
            Button("Add a change") { model.addStep() }
                .ppSecondary().disabled(model.making || model.drafts.count >= form.maxSteps)
                .accessibilityIdentifier("modelWorkAddStep")
            TextField("Name for the new model (optional)", text: $model.newName)
                .textFieldStyle(.roundedBorder).disabled(model.making)
                .accessibilityIdentifier("modelWorkName")
            Button { Task { await model.make() } } label: { Text(model.making ? "Working…" : "Make the change") }
                .ppPrimary().disabled(model.busy)
                .accessibilityIdentifier("modelWorkMake")
            Text("This saves a new model in your Library and leaves the original as it is. It takes a while on a big model, up to two minutes. Nothing is sent to a printer.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
            if let e = model.editError { problemCard(e, id: "modelWorkEditError") }
        }
    }
}

/// One change of the form: everything is TEXT until "Make the change".
private struct StepEditor: View {
    let n: Int
    let form: ModelWork.EditForm
    @Binding var draft: ModelWork.Draft
    let disabled: Bool
    let onRemove: () -> Void

    private var axis: ModelWork.AxisChoice { form.axes.first { $0.value == draft.axis } ?? form.axes[0] }

    private func extruderPicker(_ selection: Binding<String>) -> some View {
        Picker("", selection: selection) {
            Text("Let PrinterPilot choose").tag("")
            ForEach(form.extruders) { Text($0.label).tag($0.value) }
        }
        .labelsHidden()
    }

    private func field(_ label: String, text: Binding<String>, id: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
            TextField("", text: text).keyboardType(.numbersAndPunctuation).textFieldStyle(.roundedBorder)
                .accessibilityIdentifier(id)
        }
    }

    var body: some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("Change \(n)").font(.ppHeadline).foregroundStyle(Theme.text)
                    Spacer(minLength: 0)
                    Button("Remove", action: onRemove).font(.ppCaptionSemi).buttonStyle(.plain).foregroundStyle(Theme.danger)
                        .accessibilityLabel("Remove change \(n)").accessibilityIdentifier("modelWorkRemove-\(n)")
                }
                AppSegmentedPicker("What to do", selection: $draft.op) {
                    Text("Stretch a part").tag("scale")
                    Text("Cut a hole").tag("hole")
                }.accessibilityIdentifier("modelWorkOp-\(n)")
                HStack {
                    Text("Part").font(.ppCaption).foregroundStyle(Theme.muted)
                    Picker("Part", selection: $draft.part) {
                        ForEach(form.parts) { Text($0.label).tag($0.value) }
                    }
                    .labelsHidden()
                    Spacer(minLength: 0)
                }
                HStack {
                    Text(draft.op == "scale" ? "Stretch along" : "Cut along").font(.ppCaption).foregroundStyle(Theme.muted)
                    AppSegmentedPicker("Axis", selection: $draft.axis) {
                        ForEach(form.axes) { Text($0.label).tag($0.value) }
                    }
                }
                if draft.op == "scale" { stretchFields } else { holeFields }
            }
            .disabled(disabled)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("modelWorkStep-\(n)")
    }

    @ViewBuilder private var stretchFields: some View {
        Picker("Give", selection: $draft.by) {
            Text("Length it should end up (mm)").tag("size")
            Text("A multiple of its length").tag("factor")
        }
        .labelsHidden()
        field(draft.by == "size" ? "Length (mm)" : "Multiple", text: $draft.amount, id: "modelWorkAmount-\(n)")
        Text("Stretch the colour").font(.ppCaption).foregroundStyle(Theme.muted)
        extruderPicker($draft.extruder)
        Picker("Which part of it", selection: $draft.zone) {
            Text("Let PrinterPilot choose a plain stretch").tag("auto")
            Text("The whole region, evenly").tag("uniform")
        }
        .labelsHidden()
    }

    @ViewBuilder private var holeFields: some View {
        field(axis.acrossLabel, text: $draft.across, id: "modelWorkAcross-\(n)")
        field(axis.upLabel, text: $draft.up, id: "modelWorkUp-\(n)")
        AppSegmentedPicker("Shape", selection: $draft.shape) {
            Text("Hexagon").tag("hex")
            Text("Round").tag("round")
        }
        field(draft.shape == "hex" ? "Across the flats (mm)" : "Diameter (mm)", text: $draft.size, id: "modelWorkSize-\(n)")
        Picker("Give", selection: $draft.reach) {
            Text("How deep it goes (mm)").tag("depth")
            Text("Where it stops along \(draft.axis) (mm)").tag("end")
        }
        .labelsHidden()
        field(draft.reach == "depth" ? "Depth (mm)" : "Stops at \(draft.axis) (mm)", text: $draft.distance, id: "modelWorkDistance-\(n)")
        Picker("Starts from", selection: $draft.direction) {
            Text("The high side of \(draft.axis)").tag("+")
            Text("The low side of \(draft.axis)").tag("-")
        }
        .labelsHidden()
        Text("Colour of the hole's walls").font(.ppCaption).foregroundStyle(Theme.muted)
        extruderPicker($draft.wallExtruder)
    }
}

/// The screen as a sheet: its own navigation, a Done button. `preselected` opens it on one model (from a file's CAD options).
struct ModelWorkSheet: View {
    @EnvironmentObject private var app: AppModel
    @Environment(\.dismiss) private var dismiss
    let preselected: ModelWork.Choice?

    var body: some View {
        NavigationStack {
            ModelWorkView(hub: { [weak app] in app?.hub }, preselected: preselected)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
    }
}


/// "Cut into or add onto": pick cut or add, a shape (with sizes) or another Library model, where it goes, and "Make it". Everything
/// is TEXT until the tap; the sentences and the request are `MeshCombine`'s. Works for an STL and a 3MF.
private struct MeshCombineSection: View {
    @ObservedObject var model: ModelWorkModel

    private var d: Binding<MeshCombine.Draft> { $model.meshDraft }

    private func field(_ label: String, text: Binding<String>, id: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
            TextField("", text: text).keyboardType(.numbersAndPunctuation).textFieldStyle(.roundedBorder)
                .accessibilityIdentifier(id)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button { model.toggleMesh() } label: { Text(model.meshOpen ? "Hide cut into or add onto" : "Cut into or add onto") }
                .ppSecondary().disabled(model.busy)
                .accessibilityIdentifier("meshToggle")
            if model.meshOpen { form }
            if let e = model.meshError, !model.meshOpen {
                Card { Text(e).font(.ppBody).foregroundStyle(Theme.danger).textSelection(.enabled) }
                    .accessibilityIdentifier("meshError")
            }
        }
    }

    private var form: some View {
        let verb = model.meshDraft.op == "cut" ? "Cut with" : "Add"
        return Card {
            VStack(alignment: .leading, spacing: 8) {
                AppSegmentedPicker("What to do", selection: d.op) {
                    Text("Cut into it").tag("cut")
                    Text("Add onto it").tag("add")
                }.accessibilityIdentifier("meshOp")
                AppSegmentedPicker(verb, selection: Binding(get: { model.meshDraft.toolKind }, set: { model.chooseToolKind($0) })) {
                    Text("A shape").tag("shape")
                    Text("Another model").tag("model")
                }.accessibilityIdentifier("meshToolKind")
                if model.meshDraft.toolKind == "shape" { shapeFields } else { modelFields }
                Text("Where it goes").font(.ppCaption).foregroundStyle(Theme.muted)
                field("Along x from the middle (mm)", text: d.atX, id: "meshAtX")
                field("Along y from the middle (mm)", text: d.atY, id: "meshAtY")
                field("Along z from the middle (mm)", text: d.atZ, id: "meshAtZ")
                Text(MeshCombine.positionHelp).font(.ppCaption).foregroundStyle(Theme.muted)
                if !(model.meshDraft.toolKind == "shape" && model.meshDraft.through) {
                    Toggle("Stand it on top of the model", isOn: d.restOnTop).accessibilityIdentifier("meshRestOnTop")
                }
                field("Resize your model first (a multiple, optional)", text: d.baseScale, id: "meshBaseScale")
                if model.meshDraft.toolKind == "model" {
                    field("Resize the other model first (a multiple, optional)", text: d.toolScale, id: "meshToolScale")
                }
                TextField("Name for the new model (optional)", text: $model.meshName)
                    .textFieldStyle(.roundedBorder).accessibilityIdentifier("meshName")
                VStack(alignment: .leading, spacing: 4) {
                    Text(MeshCombine.flattenWarning).font(.ppBody).foregroundStyle(Theme.text)
                    Text(MeshCombine.hubMeshWords).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .textSelection(.enabled).accessibilityIdentifier("meshFlattenWarning")
                Button { Task { await model.combine() } } label: { Text(model.combining ? "Working…" : "Make it") }
                    .ppPrimary().disabled(model.busy)
                    .accessibilityIdentifier("meshMake")
                Text(MeshCombine.slowNote).font(.ppCaption).foregroundStyle(Theme.muted)
                if let e = model.meshError {
                    Text(e).font(.ppBody).foregroundStyle(Theme.danger).textSelection(.enabled)
                        .accessibilityIdentifier("meshError")
                }
            }
            .disabled(model.combining)
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("meshForm")
    }

    @ViewBuilder private var shapeFields: some View {
        AppSegmentedPicker("Shape", selection: d.shape) {
            ForEach(MeshCombine.shapes) { Text($0.label).tag($0.value) }
        }.accessibilityIdentifier("meshShape")
        switch model.meshDraft.shape {
        case "box":
            field("Width (mm)", text: d.width, id: "meshWidth")
            field("Depth (mm)", text: d.depth, id: "meshDepth")
        default:
            field(model.meshDraft.shape == "sphere" ? "Width of the ball (mm)" : "Diameter (mm)", text: d.diameter, id: "meshDiameter")
        }
        if model.meshDraft.shape != "sphere" {
            Toggle("Right through the model", isOn: d.through).accessibilityIdentifier("meshThrough")
            if !model.meshDraft.through { field("Length along its direction (mm)", text: d.height, id: "meshHeight") }
            HStack {
                Text("Points along").font(.ppCaption).foregroundStyle(Theme.muted)
                AppSegmentedPicker("Axis", selection: d.axis) {
                    Text("x").tag("x"); Text("y").tag("y"); Text("z (height)").tag("z")
                }.accessibilityIdentifier("meshAxis")
            }
        }
    }

    @ViewBuilder private var modelFields: some View {
        if model.toolChoices.isEmpty {
            Text(model.libraryPhase == .loading || model.libraryPhase == .idle
                 ? "Reading your Library…" : "There is no other model in your Library to use. Add one, or use a shape.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
        } else {
            Picker("Model", selection: d.toolModelId) {
                Text("Choose a model").tag("")
                ForEach(model.toolChoices) { Text("\($0.name) · \($0.format)").tag($0.id) }
            }
            .accessibilityIdentifier("meshToolModel")
        }
    }
}
