import SwiftUI

/// THE SETTINGS SUMMARY: the handful of settings that decide what a print is like, shown on the screens where a customer is about
/// to commit to one, EVERY VALUE OF IT EDITABLE.
///
/// WHY THESE SIX. Bambu Handy shows "Nozzle 0.4mm, Layer height 0.16mm, Walls 2, Infill 8%" and cannot change any of it. Those four
/// are also exactly what MakerWorld itself publishes per profile (`projectSettings.layerHeight / wallLoops / sparseInfillDensity`
/// plus the nozzle), so a customer comparing a listing with their own slice sees the same words. Two more are added because our own
/// presets vary on them and a customer feels the difference: supports (does the print need scraping off) and brim (never wants one
/// he did not need). Measured over the 2,942 process presets that ship with OrcaSlicer: `layer_height` is set by 2,008 of them (49
/// distinct values), `wall_loops` 1,060 (6), `sparse_infill_density` 899 (19), `support_type` 740, `brim_width` 701. The rest of
/// what varies is speeds, line widths and accelerations, which are tuning and not what a print is.
///
/// Every key here is read from the real catalog. A key the catalog does not define is OMITTED, never shown with a made-up value.
struct SettingsSummaryItem: Identifiable, Equatable {
    let key: String
    let label: String
    /// The value in force (or, after a slice, the value that SLICE used).
    let value: String
    /// The customer altered it from the preset.
    let changed: Bool
    /// What the preset says, shown beside a changed value.
    let was: String?
    /// After a slice: the customer has edited this since, so the file on screen does not have it yet.
    let nowValue: String?
    var id: String { key }
}

enum SettingsSummary {
    static let fields: [(key: String, label: String)] = [
        ("nozzle_diameter", "Nozzle"),
        ("layer_height", "Layer height"),
        ("wall_loops", "Walls"),
        ("sparse_infill_density", "Infill"),
        ("enable_support", "Supports"),
        ("brim_type", "Brim"),
    ]

    /// `sliced` is the set of changes a finished slice was made with; nil means "the settings as they stand now".
    static func items(catalog: SettingsCatalog, overrides: SlicerOverrides, sliced: [String: SettingValue]? = nil) -> [SettingsSummaryItem] {
        fields.compactMap { f in
            guard let def = catalog.defs.first(where: { $0.key == f.key }) else { return nil }
            let base = catalog.baseValue(def)
            let now = catalog.current(def, overrides)
            let used: SettingValue? = sliced.map { $0[f.key] ?? base } ?? now
            guard let used else { return nil }
            let usedChanged = sliced.map { $0[f.key] != nil } ?? catalog.isChanged(def, overrides)
            var nowText: String?
            if sliced != nil, let now, !SettingCompare.same(now, used) { nowText = text(def, now) }
            return SettingsSummaryItem(key: f.key, label: f.label, value: text(def, used), changed: usedChanged,
                                       was: usedChanged ? base.map { text(def, $0) } : nil, nowValue: nowText)
        }
    }

    /// A multi-extruder printer lists the nozzle once per extruder; "0.4 mm" four times is noise, "0.4 mm" once is the fact.
    static func text(_ def: SettingDef, _ v: SettingValue) -> String {
        if def.hidesValue { return SettingText.withheld }
        var seen: [String] = []
        for e in v.elements {
            let s = SettingText.display(def, element: e)
            if !seen.contains(s) { seen.append(s) }
        }
        return seen.joined(separator: " / ")
    }
}

/// The summary as chips. A tap hands the setting's key to `onEdit`; the caller decides how to reach the editor.
struct SettingsSummaryView: View {
    let title: String
    let items: [SettingsSummaryItem]
    let onEdit: (String) -> Void

    var body: some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(title).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                    Spacer(minLength: 8)
                    Text("Tap one to change it").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                    ForEach(items) { item in
                        Button { onEdit(item.key) } label: { chip(item) }
                            .buttonStyle(.plain)
                            .accessibilityElement(children: .combine)
                            .accessibilityHint("Opens this setting so you can change it")
                            .accessibilityIdentifier("settingsSummary-\(item.key)")
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("settingsSummaryBlock")
        }
    }

    private func chip(_ item: SettingsSummaryItem) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Text(item.label).font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                Spacer(minLength: 2)
                if item.changed { Text("CHANGED").font(.system(size: 9, weight: .bold)).foregroundStyle(Theme.markStrong) }
                else { LineIcon(name: .chevron, size: 10, stroke: 2, color: Theme.muted) }
            }
            Text(item.value).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(1)
                .minimumScaleFactor(0.8)
            if let was = item.was { Text("was \(was)").font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1) }
            if let now = item.nowValue {
                Text("now \(now): slice again to use it").font(.ppCaptionSemi).foregroundStyle(Theme.text).lineLimit(2)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12).fill(item.changed ? Theme.tintMark : Theme.surface))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(item.changed ? Theme.mark : Theme.border, lineWidth: item.changed ? 1.5 : 1))
    }
}

/// A chip that opens the editor for one setting. Used wherever a summary appears inside the slice sheet's navigation stack.
struct SettingsSummaryLinks: View {
    @ObservedObject var model: SliceFlowModel
    let title: String
    /// nil = current values; non-nil = what a finished slice used.
    var sliced: [String: SettingValue]? = nil
    @State private var target: String?

    var body: some View {
        if let catalog = model.catalog {
            SettingsSummaryView(title: title, items: SettingsSummary.items(catalog: catalog, overrides: model.overrides, sliced: sliced),
                                onEdit: { target = $0 })
                .navigationDestination(isPresented: Binding(get: { target != nil }, set: { if !$0 { target = nil } })) {
                    SlicerSettingsView(model: model, focusKey: target)
                }
        }
    }
}
