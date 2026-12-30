import SwiftUI

// MY PRESETS (PLAN B3): save the changes on screen as a named preset for this printer ("Alex PETG strong"), and list, apply,
// rename, update and delete them. The hub keeps them as a layer on top of an Orca system preset; Orca's own files are never
// edited. Nothing here slices, prints or sends anything to a printer: applying a preset only changes what the slice screen
// will ask for, and Slice is still his own tap.

/// The row on the slice screen that opens the presets: how many there are, and which is in use.
struct MyPresetsRow: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        NavigationLink { MyPresetsView(model: model) } label: {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("My presets").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    if let p = model.myPresetInUse { Pill(text: p.name).accessibilityIdentifier("myPresetInUsePill") }
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(model.printerId == nil)
        .accessibilityIdentifier("sliceMyPresetsRow")
    }

    private var subtitle: String {
        if let why = model.myPresetsUnavailable { return why }
        let n = model.myPresets.count
        if n == 0 { return "Save the changes you make as a preset of your own, and use it again on any model." }
        return n == 1 ? "1 saved for this printer" : "\(n) saved for this printer"
    }
}

struct MyPresetsView: View {
    @ObservedObject var model: SliceFlowModel
    @State private var name = ""
    @State private var renaming: MyPreset?
    @State private var newName = ""
    @State private var deleting: MyPreset?
    @State private var replacing: MyPreset?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                saveCard
                if let note = model.myPresetNote {
                    Text(note).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("myPresetNote")
                }
                SectionLabel(model.myPresets.isEmpty ? "Saved presets" : "Saved presets (\(model.myPresets.count))")
                    .accessibilityAddTraits(.isHeader)
                list
                // Any vendor's filament profile, imported as a preset for this printer. Absent on a hub without the finder.
                FilamentProfileFinderCard(hub: model.hub, printerId: model.printerId) { await model.loadMyPresets() }
                Text("A preset keeps your changes and the profiles they go on top of. Orca's own profiles are never changed, and nothing is sliced or printed until you tap Slice.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("My presets")
        .navigationBarTitleDisplayMode(.inline)
        .task { if model.myPresetsLoad == .idle { await model.loadMyPresets() } }
        .alert("Rename preset", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
            TextField("Name", text: $newName).accessibilityIdentifier("myPresetRenameField")
            Button("Cancel", role: .cancel) { renaming = nil }
            Button("Rename") { if let p = renaming { Task { await model.renameMyPreset(p, to: newName) } }; renaming = nil }
        }
        .confirmationDialog("Delete \u{201C}\(deleting?.name ?? "")\u{201D}?",
                            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }), titleVisibility: .visible) {
            Button("Delete preset", role: .destructive) { if let p = deleting { Task { await model.deleteMyPreset(p) } }; deleting = nil }
            Button("Keep it", role: .cancel) { deleting = nil }
        } message: { Text("It is removed from your Mac. The settings on screen stay as they are.") }
        .confirmationDialog("Replace what \u{201C}\(replacing?.name ?? "")\u{201D} holds?",
                            isPresented: Binding(get: { replacing != nil }, set: { if !$0 { replacing = nil } }), titleVisibility: .visible) {
            Button("Replace with what is on screen") { if let p = replacing { Task { await model.updateMyPresetFromScreen(p) } }; replacing = nil }
            Button("Cancel", role: .cancel) { replacing = nil }
        } message: { Text("It will hold the \(model.overrides.count == 1 ? "1 change" : "\(model.overrides.count) changes") and the profiles on screen now.") }
    }

    private var saveCard: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text("Save these changes").font(.ppHeadline).foregroundStyle(Theme.text)
                Text(model.overrides.isEmpty ? "No changes on screen yet."
                     : "\(model.overrides.count == 1 ? "1 change" : "\(model.overrides.count) changes") on top of \(model.process ?? "the print profile").")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                TextField("Name, like \u{201C}PETG strong\u{201D}", text: $name)
                    .font(.ppBody).padding(12)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.chartSurface))
                    .submitLabel(.done)
                    .accessibilityIdentifier("myPresetName")
                Button("Save as a preset") {
                    Task { if await model.saveMyPreset(name: name) { name = "" } }
                }
                .ppPrimary()
                .disabled(model.cannotSavePresetReason != nil || MyPresetRules.clean(name).isEmpty || model.myPresetBusy)
                .accessibilityIdentifier("myPresetSave")
                if let why = model.cannotSavePresetReason {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("myPresetCannotSave")
                } else if let pid = model.printerId, !name.isEmpty,
                          let why = MyPresetRules.problem(name: name, printer: pid, existing: model.myPresets) {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("myPresetNameProblem")
                }
            }
        }
    }

    @ViewBuilder private var list: some View {
        switch model.myPresetsLoad {
        case .idle, .loading:
            HStack(spacing: 10) { ProgressView().tint(Theme.mark); Text("Looking up your presets…").font(.ppCaption).foregroundStyle(Theme.muted) }
        case .failed(let why):
            Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("myPresetsFailed")
        case .ready:
            if model.myPresets.isEmpty {
                Text("None yet for \(model.printer?.name ?? "this printer").").font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("myPresetsEmpty")
            }
            ForEach(model.myPresets) { p in MyPresetRowCard(preset: p, inUse: model.myPresetInUse?.id == p.id, busy: model.myPresetBusy,
                                                            apply: { Task { await model.applyMyPreset(p) } },
                                                            rename: { newName = p.name; renaming = p },
                                                            replace: { replacing = p },
                                                            delete: { deleting = p },
                                                            canReplace: !model.overrides.isEmpty) }
        }
    }
}

/// One saved preset: its name, what it holds, Use, and a menu for the rest. The one on screen now is tinted and ticked.
struct MyPresetRowCard: View {
    let preset: MyPreset
    let inUse: Bool
    var busy = false
    let apply: () -> Void
    let rename: () -> Void
    let replace: () -> Void
    let delete: () -> Void
    var canReplace = true

    var body: some View {
        Card(padding: 12, fill: inUse ? Theme.tintMark : Theme.surface) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(preset.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Text(MyPresetRules.summary(preset)).font(.ppCaption).foregroundStyle(Theme.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                if inUse {
                    LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.mark).accessibilityLabel("In use")
                } else {
                    Button("Use", action: apply).font(.ppCaptionSemi).ppControl().disabled(busy)
                        .accessibilityIdentifier("myPresetUse-\(preset.name)")
                }
                Menu {
                    Button("Rename", action: rename)
                    Button("Replace with what is on screen", action: replace).disabled(!canReplace)
                    Button("Delete", role: .destructive, action: delete)
                } label: {
                    Image(systemName: "ellipsis.circle").font(.system(size: 20)).foregroundStyle(Theme.muted).frame(width: 34, height: 34)
                }
                .accessibilityLabel("More for \(preset.name)")
                .accessibilityIdentifier("myPresetMenu-\(preset.name)")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("myPresetRow-\(preset.name)")
    }
}
