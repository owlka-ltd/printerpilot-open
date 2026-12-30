import SwiftUI

/// The slice journey in one sheet: setup, progress, result. Driven entirely by `SliceFlowModel.stage`.
struct SliceSheet: View {
    @ObservedObject var model: SliceFlowModel
    /// Offered on the setup screen when the sheet was opened from the model chooser, so a wrong pick is one tap to undo.
    var onChooseDifferent: (() -> Void)? = nil
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    switch model.stage {
                    case .checking:
                        HStack(spacing: 10) {
                            ProgressView().tint(Theme.mark)
                            Text("Asking your Mac what it can slice…").font(.ppBody).foregroundStyle(Theme.muted)
                        }
                        .accessibilityIdentifier("sliceChecking")
                    case .blocked(let b):
                        MessageCard(icon: .layers, title: b.title, message: b.message,
                                    actionTitle: "Try again", action: { Task { await model.retry() } },
                                    actionIdentifier: "sliceRetry")
                            .accessibilityIdentifier("sliceBlocked")
                    case .setup: SliceSetupView(model: model, onChooseDifferent: onChooseDifferent)
                    case .slicing: SliceProgressView(model: model)
                    case .done: SliceResultView(model: model)
                    case .failed(let e): SliceFailureView(model: model, error: e)
                    case .lost(let why): SliceLostView(model: model, message: why)
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Slice a model")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(role: .close) { dismiss() }.accessibilityLabel("Close")
                }
            }
        }
        .task { await model.start() }
    }
}

// MARK: - 1. Setup

struct SliceSetupView: View {
    @ObservedObject var model: SliceFlowModel
    var onChooseDifferent: (() -> Void)? = nil
    @State private var asking = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(model.modelName).font(.ppHeadline).foregroundStyle(Theme.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("Sliced on your Mac with OrcaSlicer").font(.ppCaption).foregroundStyle(Theme.muted)
                    Text(model.originNote).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("sliceOriginNote")
                    if let n = model.copiesNote {
                        Text(n).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("sliceCopiesNote")
                    }
                    if let onChooseDifferent {
                        Button("Choose a different model", action: onChooseDifferent)
                            .font(.ppCaptionSemi).padding(.top, 2)
                            .accessibilityIdentifier("sliceChooseDifferent")
                    }
                }
            }
            .accessibilityIdentifier("sliceModelCard")

            // Is the Mac's OrcaSlicer the version the settings list is for? Said here, before Slice, never after a refusal.
            OrcaVersionNote(check: model.orcaCheck)

            SectionLabel("Printer").accessibilityAddTraits(.isHeader)
            ForEach(model.printers) { p in printerRow(p) }

            presetsSection

            SliceTraysSection(model: model)

            SlicePlateSection(model: model)

            SectionLabel("Settings").accessibilityAddTraits(.isHeader)
            SettingsSummaryLinks(model: model, title: "This print")
            settingsRow
            MyPresetsRow(model: model)
            SliceObjectsRow(model: model)
            // Mix a colour (whenever the hub can mix; disabled with its reason when it cannot) and Compare with 2.5 (only while the preview is on).
            SliceOrcaPreviewRows(model: model)
            askRow
            SliceAskedCard(model: model)

            if let note = model.droppedNote {
                Text(note).font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sliceDroppedNote")
            }
            if let problem = model.problem {
                Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sliceProblem")
            }

            Button(model.startingSlice ? "Starting…" : "Slice") { Task { await model.slice() } }
                .ppPrimary()
                // A SECOND TAP STARTS NOTHING (review B6): it used to start a second slice while the first was being asked for.
                .disabled(model.cannotSliceReason != nil || model.startingSlice)
                .accessibilityIdentifier("sliceButton")
                .uiProbe(model.cannotSliceReason == nil ? "sliceButtonOn" : "sliceButtonOff")
            if let why = model.cannotSliceReason {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sliceDisabledReason")
            }
        }
    }

    private func printerRow(_ p: Printer) -> some View {
        let chosen = model.printerId == p.id
        return Button { Task { await model.choosePrinter(p.id) } } label: {
            Card(padding: 12, fill: chosen ? Theme.tintMark : Theme.surface) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(p.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text([p.brand, p.model].filter { !$0.isEmpty }.joined(separator: " "))
                            .font(.ppCaption).foregroundStyle(Theme.muted)
                        PrinterNowLine(printerId: p.id)
                    }
                    Spacer(minLength: 8)
                    if chosen { LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.mark) }
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(chosen ? .isSelected : [])
        .accessibilityIdentifier("slicePrinter-\(p.id)")
    }

    @ViewBuilder private var presetsSection: some View {
        switch model.presetsLoad {
        case .idle: EmptyView()
        case .loading:
            HStack(spacing: 10) {
                ProgressView().tint(Theme.mark)
                Text("Looking up this printer's presets…").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .accessibilityIdentifier("slicePresetsLoading")
        case .failed(let why):
            Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("slicePresetsFailed")
        case .ready:
            if model.presets?.hasNoProfiles == true {
                Card(padding: 14) {
                    Text(model.noProfilesText).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityIdentifier("sliceNoProfiles")
            } else if let presets = model.presets {
                SectionLabel("Presets").accessibilityAddTraits(.isHeader)
                presetRow("machine", "Printer and nozzle", model.machine, presets.machine)
                // Profiles made for the chosen nozzle first; the others stay listed, marked, because Orca ships them
                // for the same printer and the customer may know better.
                let machine = model.machine
                let ordered = presets.process.filter { SliceFlowModel.fits($0.name, machine: machine) }
                    + presets.process.filter { !SliceFlowModel.fits($0.name, machine: machine) }
                presetRow("process", "Print profile", model.process, ordered,
                          caution: { SliceFlowModel.fits($0.name, machine: machine) ? nil : "Made for a different nozzle than \(SliceFlowModel.machineTag(machine) ?? "this one")" })
                if model.hasFilamentList {
                    // ONE PER COLOUR, set by the colour mapping the customer made or accepted. Not a picker: changing one here
                    // would silently break that mapping. Preparing the file again is how it changes.
                    Card(padding: 12) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Filaments").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            ForEach(Array(model.filamentList.enumerated()), id: \.offset) { i, f in
                                Text("Colour \(i + 1): \(f)").font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            Text("Set by the colour mapping. To change them, go back and prepare the file again.")
                                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("sliceFilamentList")
                } else {
                    presetRow("filament", "Filament", model.filament, presets.filament)
                }
            }
        }
    }

    private func presetRow(_ id: String, _ title: String, _ chosen: String?, _ list: [SlicerPresetEntry],
                           caution: @escaping (SlicerPresetEntry) -> String? = { _ in nil }) -> some View {
        NavigationLink {
            PresetPickerView(title: title, entries: list, chosen: chosen, caution: caution) { name in
                Task {
                    switch id {
                    case "machine": await model.choose(machine: name)
                    case "process": await model.choose(process: name)
                    default: await model.choose(filament: name)
                    }
                }
            }
        } label: {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title).font(.ppCaption).foregroundStyle(Theme.muted)
                        Text(chosen ?? "Choose…").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("\(list.count) available").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("slicePreset-\(id)")
    }

    private var settingsRow: some View {
        let ready = model.schema != nil
        let n = model.overrides.count
        return NavigationLink {
            SlicerSettingsView(model: model)
        } label: {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("All settings").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(settingsSubtitle(ready: ready, changed: n)).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    if n > 0 { Pill(text: "\(n) changed").accessibilityIdentifier("sliceChangedPill") }
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(!ready)
        .accessibilityIdentifier("sliceSettingsRow")
    }

    /// Asking the assistant for a change. It reaches every setting the All settings screen has, and the changes it makes
    /// land in the same "only what I changed" list.
    private var askRow: some View {
        Button { asking = true } label: {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Ask for a change").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text("Say what you want, like \u{201C}make it stronger\u{201D}. It changes the settings for you and shows you what it did.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(!model.canAsk)
        .accessibilityIdentifier("sliceAskRow")
        .sheet(isPresented: $asking) { SliceAskSheet(model: model) }
    }

    private func settingsSubtitle(ready: Bool, changed: Int) -> String {
        guard let schema = model.schema, ready else { return "The settings list has not arrived." }
        let base = "Every one of OrcaSlicer's \(schema.count) settings, searchable."
        return changed == 0 ? base + " Using the preset as it is." : base
    }
}

// MARK: - 2. Progress

struct SliceProgressView: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        let job = model.job
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text(SliceFlowModel.progressTitle(job)).font(.ppHeadline).foregroundStyle(Theme.text)
                    Spacer(minLength: 0)
                    if let job { Text(Self.elapsed(job.elapsed)).font(.ppCaptionSemi).foregroundStyle(Theme.muted) }
                }
                // A real percentage when Orca reported one. Otherwise no bar at all: a bar that creeps along on a
                // timer is a number nobody measured.
                if let pct = job?.percent {
                    ProgressView(value: min(max(pct, 0), 100), total: 100).tint(Theme.mark)
                        .accessibilityIdentifier("sliceProgressBar")
                }
                if let m = job?.message, !m.isEmpty {
                    Text(m).font(.ppCaption).foregroundStyle(Theme.muted)
                }
                if job?.phase == "baseline" {
                    Text("Because you changed settings, your Mac slices twice: once as the preset is, then with your changes, so it can show what they did.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Text("Your Mac is doing the work. Closing this screen does not stop it, but you would need to slice again to see the result.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sliceProgress")
    }

    static func elapsed(_ s: Double) -> String {
        let t = Int(s.rounded())
        return t >= 60 ? "\(t / 60)m \(t % 60)s" : "\(t)s"
    }
}

// MARK: - The hub stopped answering

struct SliceLostView: View {
    @ObservedObject var model: SliceFlowModel
    let message: String

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            MessageCard(icon: .alert, title: "Lost track of the slice", message: message)
                .accessibilityIdentifier("sliceLost")
            Button("Change settings and slice again") { model.again() }
                .ppPrimary()
                .accessibilityIdentifier("sliceAgainButton")
        }
    }
}

// MARK: - Choosing a preset

/// A searchable list. A printer can have hundreds of filament presets, so a menu would be unusable.
struct PresetPickerView: View {
    let title: String
    let entries: [SlicerPresetEntry]
    let chosen: String?
    /// A warning for an entry that is listed but probably wrong for what is already chosen.
    var caution: (SlicerPresetEntry) -> String? = { _ in nil }
    let onChoose: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""

    private var shown: [SlicerPresetEntry] {
        let tokens = query.lowercased().split(whereSeparator: { $0.isWhitespace })
        return tokens.isEmpty ? entries : entries.filter { e in tokens.allSatisfy { e.name.lowercased().contains($0) } }
    }

    var body: some View {
        List {
            ForEach(shown) { preset in
                Button {
                    onChoose(preset.name)
                    dismiss()
                } label: {
                    HStack(spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(preset.name).font(.ppBody).foregroundStyle(Theme.text)
                            if let c = caution(preset) {
                                Text(c).font(.ppCaption).foregroundStyle(Theme.warning)
                            }
                            if preset.compatibility == .unverified {
                                Text("Orca could not confirm this fits your printer")
                                    .font(.ppCaption).foregroundStyle(Theme.warning)
                            }
                        }
                        Spacer(minLength: 8)
                        if preset.name == chosen { LineIcon(name: .check, size: 16, stroke: 2.2, color: Theme.mark) }
                    }
                }
                .accessibilityIdentifier("preset-\(preset.name)")
                // The tick, said as well as drawn: the chosen preset reads "selected" (VoiceOver, and the UX sweep).
                .accessibilityAddTraits(preset.name == chosen ? .isSelected : [])
            }
            if shown.isEmpty {
                Text("Nothing matches \u{201C}\(query)\u{201D}.").font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search \(entries.count)")
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }
}


// MARK: - Asking the assistant

/// The box the customer types into. Sending it starts a slice with the assistant's changes in it, so the sheet closes
/// when that happens; what the assistant did stays on screen in `SliceAskedCard`, not in this sheet.
struct SliceAskSheet: View {
    @ObservedObject var model: SliceFlowModel
    @State private var text = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Ask for a change").font(.ppTitle).foregroundStyle(Theme.text)
                    Text("Your Mac proposes changes to any setting on the All settings screen, or a different profile or filament for your printer, then slices again so you can see what it did. You can undo all of it.")
                        .font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    AskField(text: $text, placeholder: "Make it stronger",
                             examples: ["Make it stronger", "Use less filament", "Print it faster", "Make the surface smoother"],
                             identifier: "sliceAskField", disabled: model.askWorking)
                    if model.askWorking {
                        HStack(spacing: 10) {
                            ProgressView().tint(Theme.mark)
                            Text("Asking your Mac…").font(.ppBody).foregroundStyle(Theme.muted)
                        }
                        .accessibilityIdentifier("sliceAskWorking")
                    }
                    if let p = model.askProblem {
                        Card(padding: 14) {
                            Text(p).font(.ppBody).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityIdentifier("sliceAskProblem")
                    }
                    SliceAskedCard(model: model)
                    Button("Ask") {
                        Task {
                            await model.ask(text)
                            // A slice started: close, and the progress and the card carry on behind. Anything else
                            // (everything held, or refused) stays here so it is read.
                            if model.stage == .slicing { dismiss() }
                        }
                    }
                    .ppPrimary()
                    .disabled(model.askWorking || text.trimmingCharacters(in: .whitespaces).isEmpty || !model.canAsk)
                    .accessibilityIdentifier("sliceAskSubmit")
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Ask")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button("Done") { dismiss() }.accessibilityIdentifier("sliceAskDone") }
            }
        }
        .presentationDetents([.large])
        .interactiveDismissDisabled(model.askWorking)
    }
}

/// What the assistant did, in the order the hub returned it (most important first; never re-sorted here), what it did NOT
/// do and why, and the undo. A change that was held is on screen as not applied, with the one tap that applies it.
struct SliceAskedCard: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        if let o = model.askOutcome {
            VStack(alignment: .leading, spacing: 12) {
                Card(padding: 14) {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("WHAT THE ASSISTANT DID").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                        Text("You asked: \u{201C}\(o.request)\u{201D}").font(.ppCaption).foregroundStyle(Theme.muted)
                        if o.applied.isEmpty {
                            Text(o.held.isEmpty ? o.message : "Nothing has been changed yet.").font(.ppBody).foregroundStyle(Theme.text)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        ForEach(o.applied) { c in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(c.sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                                if let d = c.diff { ScriptDiffView(diff: d) }
                            }
                            .accessibilityElement(children: .combine)
                            .accessibilityIdentifier("askedChange-\(c.key)")
                        }
                        if !o.refused.isEmpty {
                            ForEach(Array(o.refused.enumerated()), id: \.offset) { _, r in
                                Text("Not changed: \(r.key.isEmpty ? "" : r.key + ". ")\(r.reason)")
                                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                            .accessibilityIdentifier("askedRefused")
                        }
                        if !o.applied.isEmpty {
                            Button("Undo what the assistant changed") { Task { await model.undoAsk() } }
                                .ppSecondary()
                                .disabled(model.askWorking)
                                .accessibilityIdentifier("askedUndo")
                        }
                    }
                }
                // A CONTAINER, so each change keeps its own `askedChange-<key>` and the Undo its `askedUndo`. Without
                // `.contain` the card's identifier was stamped on every element inside it, and neither could be found
                // (iPhone sweep: all four read "slicerAsked").
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("slicerAsked")
                ForEach(o.held) { h in SliceHeldCard(model: model, held: h) }
                if !o.leftOut.isEmpty {
                    ForEach(o.leftOut, id: \.self) { Text("You left this out: \($0)").font(.ppCaption).foregroundStyle(Theme.muted) }
                        .accessibilityIdentifier("askedLeftOut")
                }
                if let p = model.askProblem {
                    Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("askedProblem")
                }
            }
        } else if let n = model.askNote {
            Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("askedNote")
        }
    }
}

/// A change that was NOT applied. The hub's words say it is a safety check, the exact value is shown (for a script, the
/// lines it adds and removes), and one tap applies exactly that.
struct SliceHeldCard: View {
    @ObservedObject var model: SliceFlowModel
    let held: HeldChange

    var body: some View {
        Card(padding: 14, fill: Theme.tintMark) {
            VStack(alignment: .leading, spacing: 10) {
                Text("NOT APPLIED. NEEDS YOUR YES").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.warning)
                Text(held.label).font(.ppHeadline).foregroundStyle(Theme.text)
                Text(held.gateReason).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                if let d = held.diff { ScriptDiffView(diff: d) } else {
                    Text(held.sentence).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                if !held.why.isEmpty {
                    Text("Why it wanted this: \(held.why)").font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Button("Apply this change") { Task { await model.apply(held: held) } }
                    .ppPrimary()
                    .disabled(model.askWorking)
                    .accessibilityIdentifier("heldApply-\(held.key)")
                Button("Leave it out") { model.leaveOut(held: held) }
                    .ppSecondary()
                    .disabled(model.askWorking)
                    .accessibilityIdentifier("heldLeaveOut-\(held.key)")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("askedHeld-\(held.key)")
    }
}

/// The exact lines of a script change: what is added and what is taken away.
struct ScriptDiffView: View {
    let diff: ScriptDiff
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(diff.removed.enumerated()), id: \.offset) { _, l in
                Text("\u{2212} \(l)").font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.danger)
            }
            ForEach(Array(diff.added.enumerated()), id: \.offset) { _, l in
                Text("+ \(l)").font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.text)
            }
            if diff.added.isEmpty && diff.removed.isEmpty {
                Text("No lines change.").font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("scriptDiff")
    }
}


// MARK: - Trays (a Bambu Studio printer: the H3C)

/// Which loaded tray prints each colour of the slice. Shown ONLY for a printer the hub slices with Bambu Studio
/// (`SliceFlowModel.needsTrays`), once its trays have been read; on a failed read the Slice button's caption says why.
struct SliceTraysSection: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        if model.needsTrays, case .failed = model.traysLoad, let pid = model.printerId {
            // "COULDN'T READ WHICH REELS ARE LOADED" COMES WITH A WAY TO READ THEM AGAIN (review C29). The reason stays the
            // Slice button's caption; this is the button for it.
            Button("Read the trays again") { Task { await model.loadTrays(printerId: pid) } }
                .ppSecondary()
                .accessibilityIdentifier("sliceTraysRetry")
                .uiProbe("sliceTraysRetry")
        }
        if model.needsTrays, model.traysLoad == .ready, !model.loadedTrays.isEmpty {
            SectionLabel("Trays").accessibilityAddTraits(.isHeader)
            Card(padding: 12) {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(0..<model.trayColourCount, id: \.self) { i in row(i) }
                }
            }
            .accessibilityIdentifier("sliceTrays")
        }
    }

    private func row(_ i: Int) -> some View {
        let chosen = model.trayPick(forColour: i).flatMap { slot in model.loadedTrays.first { $0.slot == slot } }
        return Menu {
            ForEach(model.loadedTrays) { t in
                let why = SliceFlowModel.trayUnavailable(t)
                Button { model.chooseTray(t.slot, forColour: i) } label: {
                    Text(Self.line(t) + (why.map { " (\($0))" } ?? ""))
                }
                .disabled(why != nil)
            }
        } label: {
            HStack(spacing: 10) {
                Text("Colour \(i + 1)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
                if let chosen {
                    swatch(chosen.colourHex)
                    VStack(alignment: .trailing, spacing: 0) {
                        Text(chosen.placeLabel).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(Self.detail(chosen)).font(.ppCaption).foregroundStyle(Theme.muted)
                            .multilineTextAlignment(.trailing).fixedSize(horizontal: false, vertical: true)
                    }
                } else {
                    Text("Choose a tray").font(.ppBodyMedium).foregroundStyle(Theme.danger)
                }
                Image(systemName: "chevron.up.chevron.down").font(.footnote).foregroundStyle(Theme.muted)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("sliceTray-\(i)")
    }

    /// "PLA Basic · PrintTool 3 · 80% left"
    static func detail(_ t: LoadedTray) -> String {
        [t.name ?? t.type, t.tool.map { "PrintTool \($0 + 1)" }, t.remainingPct.map { "\($0)% left" }]
            .compactMap { $0 }.joined(separator: " · ")
    }

    /// One menu line: "AMS 1, slot 3 · PLA Basic · PrintTool 3 · 80% left".
    static func line(_ t: LoadedTray) -> String {
        ([t.placeLabel] + [detail(t)].filter { !$0.isEmpty }).joined(separator: " · ")
    }

    private func swatch(_ hex: String?) -> some View {
        Group {
            if let hex {
                Circle().fill(Color(hex: hex)).overlay(Circle().stroke(Theme.border, lineWidth: 1))
            } else {
                Circle().strokeBorder(Theme.muted, style: StrokeStyle(lineWidth: 1.5, dash: [3, 3]))
            }
        }
        .frame(width: 22, height: 22)
        .accessibilityHidden(true)
    }
}

// MARK: - The model page's way into the full slice screen

/// ONE ENTRY on the model page's Settings step to the full slice screen (My presets, one object's own settings and height ranges,
/// plate arrange / orient / nudge, held results, Ask about this slice). #499 removed the five doors that opened `SliceSheet` and
/// left nothing that did, which put those screens out of reach (depth may MOVE, it may never be
/// removed). This opens the SAME `SliceFlowModel` the page already holds, so the printer and presets the page chose are the ones
/// the sheet opens with. It lives in this file because `RedesignReviewFixesTests.testEverySliceDoorOpensTheModelPage` forbids
/// `SliceSheet(model:` anywhere else.
struct MoreSliceSettingsRow: View {
    @ObservedObject var model: SliceFlowModel
    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @State private var open = false

    var body: some View {
        Button { open = true } label: {
            Card(padding: 16) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("More slice settings").font(.ppBody).foregroundStyle(Theme.text)
                        Text("My presets, one object's own settings, the plate, Ask about this slice")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .chevron, size: 11, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("modelMoreSliceSettings")
        .sheet(isPresented: $open) {
            SliceSheet(model: model).environmentObject(app).environmentObject(store).environmentObject(app.queue)
        }
    }
}
