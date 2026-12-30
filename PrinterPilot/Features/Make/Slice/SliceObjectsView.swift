import SwiftUI

// OBJECTS (PLAN C2): OrcaSlicer's object list, on the phone. Each object on the plate can have its own settings (100% infill,
// more walls) and height ranges ("from 20 mm to 30 mm use these"), exactly as Orca's right-click "Add settings" and "Height
// range modifier" do. The settings editor is the slice screen's own, offered only the settings Orca lets one object (or one
// height range) carry. Nothing is sliced until he taps Slice; the hub writes the changes into a temporary copy, never his file.

/// The row on the slice screen: how many objects, and how many have their own settings.
struct SliceObjectsRow: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        NavigationLink { SliceObjectsView(model: model) } label: {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Objects").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    if model.objectChangeCount > 0 { Pill(text: "\(model.objectChangeCount) changed").accessibilityIdentifier("sliceObjectsChangedPill") }
                    if !model.paintStrokes.isEmpty { Pill(text: "Painted").accessibilityIdentifier("sliceObjectsPaintedPill") }
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .disabled(model.schema == nil)
        .accessibilityIdentifier("sliceObjectsRow")
    }

    private var subtitle: String {
        if let list = model.objectList {
            let n = list.objects.count
            return (n == 1 ? "1 object" : "\(n) objects") + ". Give one its own settings, or settings for a range of heights."
        }
        return "Give one object its own settings, or settings for a range of heights, as in OrcaSlicer."
    }
}

struct SliceObjectsView: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                switch model.objectsLoad {
                case .idle, .loading:
                    HStack(spacing: 10) { ProgressView().tint(Theme.mark); Text("Reading the objects in this file…").font(.ppCaption).foregroundStyle(Theme.muted) }
                        .accessibilityIdentifier("sliceObjectsLoading")
                case .failed(let why):
                    MessageCard(icon: .layers, title: "Couldn't list the objects", message: why, actionTitle: "Try again",
                                action: { Task { await model.loadObjects() } }, actionIdentifier: "sliceObjectsRetry")
                case .ready:
                    // PAINTING (PLAN C3), offered only by a hub that says it can paint.
                    if model.paintCapabilities != nil { SlicePaintRow(model: model) }
                    if let list = model.objectList {
                        if list.objects.isEmpty {
                            Text("The hub found no objects in this file.").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                        ForEach(list.objects) { o in
                            NavigationLink { SliceObjectView(model: model, objectId: o.id) } label: { row(o) }
                                .buttonStyle(.plain)
                                .accessibilityIdentifier("sliceObject-\(o.id)")
                        }
                    }
                }
                if let p = model.problem {
                    Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("sliceObjectsProblem")
                }
                Text("Changes here are for the one object only. The hub writes them into a copy of the file it slices; your file is not changed.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle("Objects")
        .navigationBarTitleDisplayMode(.inline)
        .task { if model.objectList == nil { await model.loadObjects() } }
    }

    private func row(_ o: SliceObject) -> some View {
        let own = model.objectOverrides(o.id).count, ranges = model.objectRanges(o.id).count
        let changed = model.objectEdits[o.id] != nil
        return Card(padding: 12, fill: changed ? Theme.tintMark : Theme.surface) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(o.name).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(2)
                    Text(ObjectSettingRules.summary(own: own, ranges: ranges)).font(.ppCaption).foregroundStyle(Theme.muted)
                    if o.parts.count > 1 {
                        Text("\(o.parts.count) parts").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                Spacer(minLength: 8)
                if changed { Pill(text: "Changed") }
                LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
            }
        }
    }
}

/// One object: its own settings, its height ranges, and adding either.
struct SliceObjectView: View {
    @ObservedObject var model: SliceFlowModel
    let objectId: Int
    @State private var adding = false
    @State private var fromText = ""
    @State private var toText = ""
    @State private var rangeProblem: String?

    private var object: SliceObject? { model.object(objectId) }

    var body: some View {
        List {
            if let catalog = model.catalog, let o = object {
                Section {
                    let own = model.objectOverrides(objectId).sorted { $0.key < $1.key }
                    if own.isEmpty {
                        Text("None yet. This object uses the print's settings.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    ForEach(own, id: \.key) { k, v in
                        if let def = catalog.defs.first(where: { $0.key == k }) {
                            NavigationLink {
                                SettingDetailView(model: model, catalog: catalog, def: def, target: objectTarget(o))
                            } label: { valueRow(def.title, SettingText.display(def, value: v)) }
                        } else {
                            valueRow(SettingDef.humanise(k), v.plainText)
                        }
                    }
                    .onDelete { idx in for i in idx { model.clearObjectSetting(objectId, own[i].key) } }
                    NavigationLink {
                        ObjectSettingPicker(model: model, catalog: catalog, allowed: ObjectSettingKeys.forObject(model.objectList),
                                            title: "A setting for \(o.name)") { def in
                            SettingDetailView(model: model, catalog: catalog, def: def, target: objectTarget(o))
                        }
                    } label: { Label("Add a setting for this object", systemImage: "plus") }
                        .accessibilityIdentifier("objectAddSetting")
                } header: { Text("Its own settings") } footer: {
                    Text("Only settings OrcaSlicer lets one object have are offered: walls, infill, shells, supports, brim, seam and the speeds of each line.")
                }

                Section {
                    let ranges = model.objectRanges(objectId)
                    if ranges.isEmpty {
                        Text("None. Add one to use different settings between two heights.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    ForEach(ranges) { r in
                        NavigationLink { HeightRangeView(model: model, objectId: objectId, rangeId: r.id) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(r.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                Text(r.overrides.isEmpty ? "No settings yet" : r.overrides.count == 1 ? "1 setting" : "\(r.overrides.count) settings")
                                    .font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                        }
                        .accessibilityIdentifier("objectRange-\(ObjectSettingRules.mm(r.fromMm))")
                    }
                    .onDelete { idx in for i in idx { model.removeRange(objectId, ranges[i].id) } }
                    if adding {
                        HStack {
                            TextField("From mm", text: $fromText).keyboardType(.decimalPad).accessibilityIdentifier("rangeFrom")
                            TextField("To mm", text: $toText).keyboardType(.decimalPad).accessibilityIdentifier("rangeTo")
                            Button("Add") {
                                let a = Double(fromText.replacingOccurrences(of: ",", with: ".")) ?? .nan
                                let b = Double(toText.replacingOccurrences(of: ",", with: ".")) ?? .nan
                                rangeProblem = model.addRange(objectId, from: a, to: b)
                                if rangeProblem == nil { adding = false; fromText = ""; toText = "" }
                            }
                            .accessibilityIdentifier("rangeAdd")
                        }
                        if let rangeProblem {
                            Text(rangeProblem).font(.ppCaption).foregroundStyle(Theme.danger).accessibilityIdentifier("rangeProblem")
                        }
                    } else {
                        Button { adding = true } label: { Label("Add a height range", systemImage: "plus") }
                            .accessibilityIdentifier("objectAddRange")
                    }
                } header: { Text("Height ranges") } footer: {
                    Text("Between the two heights, this object prints with the range's settings, as OrcaSlicer's height range modifier does. Each range keeps a layer height; the hub adds the object's own when you do not set one.")
                }

                if model.objectEdits[objectId] != nil {
                    Section {
                        Button("Undo my changes to this object", role: .destructive) { model.resetObject(objectId) }
                            .accessibilityIdentifier("objectReset")
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.bg.ignoresSafeArea())
        .navigationTitle(object?.name ?? "Object")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func objectTarget(_ o: SliceObject) -> SettingTarget {
        let id = o.id
        return SettingTarget(note: "For \(o.name) only",
                             value: { [weak model] k in model?.objectOverrides(id)[k] },
                             set: { [weak model] k, v in model?.setObjectSetting(id, k, to: v) },
                             clear: { [weak model] k in model?.clearObjectSetting(id, k) })
    }

    private func valueRow(_ title: String, _ value: String) -> some View {
        HStack {
            Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
            Spacer(minLength: 8)
            Text(value).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
        }
    }
}

/// One height range of one object: its settings, edited with the same editor.
struct HeightRangeView: View {
    @ObservedObject var model: SliceFlowModel
    let objectId: Int
    let rangeId: UUID

    private var range: HeightRange? { model.objectRanges(objectId).first { $0.id == rangeId } }

    var body: some View {
        List {
            if let catalog = model.catalog, let r = range {
                Section {
                    let own = r.overrides.sorted { $0.key < $1.key }
                    if own.isEmpty {
                        Text("No settings yet. Add one, like Sparse infill density at 100%.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    ForEach(own, id: \.key) { k, v in
                        if let def = catalog.defs.first(where: { $0.key == k }) {
                            NavigationLink { SettingDetailView(model: model, catalog: catalog, def: def, target: target(r)) } label: {
                                HStack { Text(def.title).font(.ppBodyMedium); Spacer(); Text(SettingText.display(def, value: v)).font(.ppCaption).foregroundStyle(Theme.muted) }
                            }
                        }
                    }
                    .onDelete { idx in for i in idx { model.setRangeSetting(objectId, rangeId, own[i].key, to: nil) } }
                    NavigationLink {
                        ObjectSettingPicker(model: model, catalog: catalog, allowed: ObjectSettingKeys.forRange(model.objectList),
                                            title: "A setting for \(r.title)") { def in
                            SettingDetailView(model: model, catalog: catalog, def: def, target: target(r))
                        }
                    } label: { Label("Add a setting for this range", systemImage: "plus") }
                        .accessibilityIdentifier("rangeAddSetting")
                } header: { Text(r.title) }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.bg.ignoresSafeArea())
        .navigationTitle(range?.title ?? "Height range")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func target(_ r: HeightRange) -> SettingTarget {
        let oid = objectId, rid = rangeId
        return SettingTarget(note: "From \(r.title) on \(model.object(oid)?.name ?? "this object") only",
                             value: { [weak model] k in model?.objectRanges(oid).first { $0.id == rid }?.overrides[k] },
                             set: { [weak model] k, v in model?.setRangeSetting(oid, rid, k, to: v) },
                             clear: { [weak model] k in model?.setRangeSetting(oid, rid, k, to: nil) })
    }
}

/// The settings editor's list, cut to the settings one object (or one height range) may carry, with the same search, in
/// Orca's sections.
struct ObjectSettingPicker<Destination: View>: View {
    @ObservedObject var model: SliceFlowModel
    let catalog: SettingsCatalog
    let allowed: Set<String>
    let title: String
    @ViewBuilder let destination: (SettingDef) -> Destination
    @State private var text = ""

    var body: some View {
        let q = SettingsQuery(text: text)
        let sections = catalog.sections(q, model.overrides).compactMap { s -> SettingsSection? in
            let rows = s.rows.filter { allowed.contains($0.key) }
            return rows.isEmpty ? nil : SettingsSection(title: s.title, rows: rows)
        }
        List {
            ForEach(sections) { s in
                Section("\(s.title) \u{00B7} \(s.rows.count)") {
                    ForEach(s.rows) { d in
                        NavigationLink { destination(d) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(d.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                Text(d.key).font(.system(.caption2, design: .monospaced)).foregroundStyle(Theme.muted)
                            }
                        }
                        .accessibilityIdentifier("objectSetting-\(d.key)")
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.bg.ignoresSafeArea())
        .searchable(text: $text, prompt: "Search settings")
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .accessibilityIdentifier("objectSettingPicker")
    }
}
