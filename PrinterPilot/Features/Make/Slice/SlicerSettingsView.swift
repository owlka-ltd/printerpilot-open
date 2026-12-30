import ClaudeTabUI
import SwiftUI

/// EVERY ORCA SETTING, NAVIGABLE (docs/SPEC-SETTINGS-PARITY.md). About 840 of them, drawn from what the hub reports,
/// never from a list in the app.
///
/// Four ways in, because no single one works at that size:
///  * Sections: Orca's own categories, and for the settings Orca did not categorise, the kind of preset that holds them.
///  * Search: across the name, the key, the description and the choices, all words required.
///  * Level: Simple, Advanced, Expert (Orca's own levels).
///  * Changed: only what you have altered from the preset.
/// Nothing is curated out. With no search and no filter, the list is exactly the schema.
struct SlicerSettingsView: View {
    @ObservedObject var model: SliceFlowModel
    /// Open straight onto this setting's editor (the settings summary's chips). nil = the list, as before.
    var focusKey: String? = nil
    @State private var query = SettingsQuery()
    /// The level or search to open on (the model page's Simple / Advanced / Expert and its search box). nil = everything.
    var initialQuery: SettingsQuery? = nil
    /// Open with the search field in use and the keyboard up (the model page's "Search all N settings" box).
    var focusSearch = false
    @State private var searchOpen = false
    @State private var appliedSearch = false
    @State private var appliedInitial = false
    @State private var showFocus = false
    @State private var didFocus = false
    /// Which settings list is on screen: today's (the one every slice uses) or the OrcaSlicer 2.5 beta preview's, read-only.
    /// The switch exists only while the hub's preview is on.
    @State private var showingPreview = false

    /// The setting `focusKey` names, if the catalog has it. A key the catalog lacks leaves the list on screen, untouched.
    private var focusDef: SettingDef? { focusKey.flatMap { k in model.catalog?.defs.first { $0.key == k } } }

    var body: some View {
        Group {
            if let catalog = model.catalog { list(catalog) } else { loadFailed }
        }
        .navigationDestination(isPresented: $showFocus) {
            if let catalog = model.catalog, let def = focusDef {
                SettingDetailView(model: model, catalog: catalog, def: def)
            }
        }
        .onAppear {
            if !appliedInitial, let q = initialQuery { appliedInitial = true; query = q }
            openFocus()
            if focusSearch, !appliedSearch {
                appliedSearch = true
                Task { @MainActor in try? await Task.sleep(nanoseconds: 400_000_000); searchOpen = true }
            }
        }
        .onChange(of: model.catalog != nil) { _, _ in openFocus() }
        .navigationTitle("All settings")
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $query.text, isPresented: $searchOpen, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search every setting")
        .accessibilityIdentifier("slicerSettings")
    }

    /// Once per arrival, so backing out of the editor lands on the list and does not push it again.
    private func openFocus() {
        guard !didFocus, focusDef != nil else { return }
        didFocus = true
        showFocus = true
    }

    @ViewBuilder private var loadFailed: some View {
        VStack(spacing: 12) {
            MessageCard(icon: .layers, title: "The settings list isn't here",
                        message: { if case .failed(let why) = model.schemaLoad { return why }; return "Your Mac has not sent it yet." }(),
                        actionTitle: "Try again", action: { Task { await model.retry() } })
        }
        .padding(Theme.pad)
        .ppScreen()
    }

    private func list(_ catalog: SettingsCatalog) -> some View {
        let overrides = model.overrides
        let sections = query.isFiltering ? catalog.sections(query, overrides) : []
        let matches = sections.reduce(0) { $0 + $1.rows.count }
        return List {
            if model.previewOn { Section { listSwitch } }
            if showingPreview && model.previewOn {
                OrcaPreviewSettingsList(model: model, query: query.text)
            } else {
                Section { statusBanners }
                Section {
                    AppSegmentedPicker("Level", selection: $query.level) {
                        ForEach(SettingsLevelFilter.allCases) { Text($0.title).tag($0) }
                    }
                    .accessibilityIdentifier("settingsLevel")
                    Toggle(isOn: $query.changedOnly) {
                        Text(overrides.isEmpty ? "Only what I changed" : "Only what I changed (\(overrides.count))")
                    }
                    .tint(Theme.mark)
                    .accessibilityIdentifier("settingsChangedOnly")
                    if catalog.hubReportsValues {
                        Toggle(isOn: $query.editableOnly) { Text("Only what I can change") }
                            .tint(Theme.mark)
                            .accessibilityIdentifier("settingsEditableOnly")
                    }
                    Text(summaryLine(catalog: catalog, matches: matches))
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("settingsSummary")
                }
                if query.isFiltering {
                    if sections.isEmpty {
                        Section { emptyResult }
                    }
                    ForEach(sections) { s in
                        Section("\(s.title) · \(s.rows.count)") {
                            ForEach(s.rows) { d in SettingRowView(model: model, catalog: catalog, def: d) }
                        }
                    }
                } else {
                    Section("Sections") {
                        ForEach(catalog.sections(SettingsQuery(), overrides)) { s in
                            NavigationLink {
                                SettingsSectionView(model: model, catalog: catalog, section: s)
                            } label: {
                                HStack {
                                    Text(s.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                    Spacer(minLength: 8)
                                    let n = s.rows.filter { overrides.contains($0.key) }.count
                                    if n > 0 { Pill(text: "\(n) changed") }
                                    Text("\(s.rows.count)").font(.ppCaption).foregroundStyle(Theme.muted)
                                }
                            }
                            .accessibilityIdentifier("settingsSection-\(s.title)")
                        }
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.bg.ignoresSafeArea())
    }

    /// TWO LISTS, CLEARLY NAMED. The first is what every slice uses; the second is the 2.5 beta's, there to compare.
    private var listSwitch: some View {
        VStack(alignment: .leading, spacing: 6) {
            AppSegmentedPicker("Settings list", selection: $showingPreview) {
                Text("OrcaSlicer \(SettingsListNames.normal(model.schema?.orcaTag))").tag(false)
                Text("\(model.previewName) beta preview").tag(true)
            }
            .accessibilityIdentifier("settingsListSwitch")
            if showingPreview {
                Text("OrcaSlicer \(model.orcaPreview?.shortVersion ?? "2.5") beta settings list (preview, not used for normal slicing). Read-only.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("settingsPreviewLabel")
            }
        }
    }

    private func summaryLine(catalog: SettingsCatalog, matches: Int) -> String {
        if !query.isFiltering {
            let c = catalog.availabilityCounts()
            let base = "\(catalog.total) settings from OrcaSlicer \(model.schema?.orcaTag ?? "")."
            // Said plainly: the rest are shown with Orca's own description, but the chosen presets do not set them.
            guard catalog.hubReportsValues else { return ([base, catalog.undeclaredSentence].compactMap { $0 }).joined(separator: " ") + " Search, or browse a section." }
            var parts = ["\(c.editable) can be changed."]
            if c.notASliceSetting > 0 {
                // NOT one reason any more. These are command-line options, numbers Orca works out while slicing,
                // its own running state, placeholders for custom G-code, resin-printer options and preset
                // bookkeeping. Each row says which it is; the summary says only how many and where to look.
                parts.append("\(c.notASliceSetting) are things OrcaSlicer works out itself or uses elsewhere, so a print setting cannot change them — open one and it says which.")
            }
            if c.viewOnly > 0 { parts.append("\(c.viewOnly) are shown view-only.") }
            if c.other > 0 { parts.append("\(c.other) have nowhere for a change to be saved — open one and it says why.") }
            if let u = catalog.undeclaredSentence { parts.append(u) }
            return ([base] + parts).joined(separator: " ")
        }
        return "\(matches) of \(catalog.total) settings"
    }

    @ViewBuilder private var emptyResult: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(query.changedOnly && query.text.isEmpty && query.level == .all
                 ? "You haven't changed anything. Every setting is as the preset has it."
                 : "No setting matches that.")
                .font(.ppBody).foregroundStyle(Theme.text)
            if query.isFiltering {
                Button("Clear search and filters") { query = SettingsQuery() }.font(.ppCaptionSemi)
            }
        }
        .accessibilityIdentifier("settingsEmpty")
    }

    /// Why some settings cannot be edited yet, said once at the top rather than on every row.
    @ViewBuilder private var statusBanners: some View {
        switch model.valuesLoad {
        case .loading:
            HStack(spacing: 10) {
                ProgressView().tint(Theme.mark)
                Text("Loading what your presets hold…").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .accessibilityIdentifier("settingsValuesLoading")
        case .failed(let why):
            VStack(alignment: .leading, spacing: 6) {
                Text("Couldn't read what your presets hold, so settings are view-only for now. \(why)")
                    .font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                Button("Try again") { Task { await model.reloadValues() } }.font(.ppCaptionSemi)
            }
            .accessibilityIdentifier("settingsValuesFailed")
        case .idle:
            Text("Choose a printer and presets first, then the values appear here.")
                .font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("settingsValuesIdle")
        case .ready:
            if model.hubCannotSayValues {
                Text("Your hub can't yet say which settings your presets use, so these are view-only until the hub is updated. Slicing still works with the presets as they are.")
                    .font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("settingsHubTooOld")
            } else {
                if let why = model.preset?.defaultsError {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Your hub could not ask Orca what it uses for the settings your presets leave alone, so only the ones your presets set can be changed. \(why)")
                            .font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                        Button("Try again") { Task { await model.reloadValues() } }.font(.ppCaptionSemi)
                    }
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("settingsDefaultsFailed")
                }
                HStack {
                    Text(model.overrides.isEmpty ? "Nothing changed from the preset." : "\(model.overrides.count) changed from the preset.")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("settingsChangedCount")
                    Spacer(minLength: 8)
                    if !model.overrides.isEmpty {
                        Button("Reset all") { model.resetAllOverrides() }.font(.ppCaptionSemi)
                            .accessibilityIdentifier("settingsResetAll")
                    }
                }
            }
        }
    }
}

// MARK: - One section

struct SettingsSectionView: View {
    @ObservedObject var model: SliceFlowModel
    let catalog: SettingsCatalog
    let section: SettingsSection

    var body: some View {
        List {
            ForEach(SettingsCatalog.orcaGroups(of: section.rows)) { g in
                Section(g.title.isEmpty ? "" : "\(g.title) · \(g.rows.count)") {
                    ForEach(g.rows) { d in SettingRowView(model: model, catalog: catalog, def: d) }
                }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .background(Theme.bg.ignoresSafeArea())
        .navigationTitle(section.title)
        .navigationBarTitleDisplayMode(.inline)
    }
}

// MARK: - One row

struct SettingRowView: View {
    @ObservedObject var model: SliceFlowModel
    let catalog: SettingsCatalog
    let def: SettingDef

    var body: some View {
        let availability = catalog.availability(def)
        let current = catalog.current(def, model.overrides)
        let changed = catalog.isChanged(def, model.overrides)
        if availability == .editable, def.kind == .bool, let current, !current.isList {
            toggleRow(current, changed: changed)
        } else {
            NavigationLink {
                SettingDetailView(model: model, catalog: catalog, def: def)
            } label: { label(current: current, changed: changed, availability: availability) }
                .accessibilityIdentifier("setting-\(def.key)")
        }
    }

    private func toggleRow(_ current: SettingValue, changed: Bool) -> some View {
        Toggle(isOn: Binding(get: { current.elements.first == "1" },
                             set: { model.setOverride(def.key, to: .one($0 ? "1" : "0")) })) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(def.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                    if changed { Pill(text: "Changed") }
                    if model.seededKeys.contains(def.key) { Pill(text: "From the file", color: Theme.muted) }
                }
                Text(def.key).font(.system(.caption2, design: .monospaced)).foregroundStyle(Theme.muted)
            }
        }
        .tint(Theme.mark)
        .accessibilityIdentifier("setting-\(def.key)")
    }

    private func label(current: SettingValue?, changed: Bool, availability: SettingAvailability) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Text(def.title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                if changed { Pill(text: "Changed") }
                if model.seededKeys.contains(def.key) { Pill(text: "From the file", color: Theme.muted) }
                if availability != .editable { Pill(text: "View only", color: Theme.muted) }
            }
            HStack(spacing: 6) {
                Text(current.map { SettingText.display(def, value: $0) } ?? "No value to show")
                    .font(.ppCaptionSemi).foregroundStyle(changed ? Theme.mark : Theme.darkGrey).lineLimit(1)
                if changed, let base = catalog.baseValue(def) {
                    Text("was \(SettingText.display(def, value: base))").font(.ppCaption).foregroundStyle(Theme.muted).lineLimit(1)
                }
            }
            if changed, SettingRowView.printerOwned.contains(def.key) {
                // The start and end G-code were swapped for this printer's own by the converter. Editing them is allowed
                // (his edit wins) and is said plainly, because they run before and after every print.
                Text("You changed your printer's own start/end G-code. It runs at the start and end of every print.")
                    .font(.ppCaption).foregroundStyle(Theme.external).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("settingGcodeWarning-\(def.key)")
            }
            Text(def.key).font(.system(.caption2, design: .monospaced)).foregroundStyle(Theme.muted)
        }
    }

    static let printerOwned: Set<String> = ["machine_start_gcode", "machine_end_gcode"]
}

// MARK: - One setting

/// What the customer can tap to ask about a setting. The hub's answer to "what does this setting do" comes from the model's
/// own knowledge of OrcaSlicer (the hub ships no explanation text), and only for a SHORT question that names nothing but the
/// setting. These are worded to be exactly that: `hub/tests/test_ask_why.py` reads this list and checks each one passes the
/// hub's own shape test, so rewording one to "what does this do for my print?" fails there, not on a customer's phone.
enum SettingAsk {
    static let suggestions = ["What does this setting do?", "What is this setting for?", "Explain this setting"]
}

/// WHERE AN EDIT GOES when it is not the whole print's: one object, or one height range of an object (PLAN C2). The value it
/// starts from is the whole print's (preset plus his print-wide changes); a value set here is that object's own.
struct SettingTarget {
    /// "For Cube B only", said on the screen so he knows the change is not the whole print's.
    let note: String
    let value: (String) -> SettingValue?
    let set: (String, SettingValue) -> Void
    let clear: (String) -> Void
}

struct SettingDetailView: View {
    @ObservedObject var model: SliceFlowModel
    let catalog: SettingsCatalog
    let def: SettingDef
    var target: SettingTarget? = nil

    @State private var draft: [String] = []
    /// X and Y per point, AS TYPED. Held apart from `draft` so a half-written point cannot rewrite the other
    /// coordinate -- see `SettingPointList.axes`.
    @State private var axes: [[String]] = []
    @State private var problem: String?

    private var availability: SettingAvailability { catalog.availability(def) }
    private var base: SettingValue? { catalog.baseValue(def) }
    private var current: SettingValue? { target?.value(def.key) ?? catalog.current(def, model.overrides) }
    private var isChangedHere: Bool { target.map { $0.value(def.key) != nil } ?? model.overrides.contains(def.key) }
    private func write(_ value: SettingValue) { if let target { target.set(def.key, value) } else { model.setOverride(def.key, to: value) } }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                header
                if let tip = def.tooltip, !tip.isEmpty {
                    Text(tip).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("settingTooltip")
                }
                switch availability {
                case .editable: editor
                case .viewOnly(let reasons): readOnly(unavailableText(reasons))
                case .notInPreset:
                    readOnly("The presets you chose don't set this one, so Orca uses its own default, and this hub is too old to change a setting a preset doesn't set. Update the hub on your Mac to change it.")
                case .notASliceSetting(let kind):
                    readOnly(SettingWhy.cannotChange(kind: kind, title: def.title))
                case .noPresetHoldsIt:
                    readOnly(SettingWhy.noPresetHoldsIt)
                case .defaultsUnavailable(let why):
                    readOnly("Your presets don't set this one, so Orca uses its own default, and the hub could not ask Orca what that is. \(why)")
                case .hubCannotSay:
                    readOnly("Your hub can't yet say what your presets hold for this setting, so it can't be changed from here.")
                }
                // ASK. A setting's name is all the hub ships; what it does comes from asking, not from a baked-in sentence.
                AskWhyCard(subject: .setting(key: def.key), hub: model.hub, title: "Ask about this setting",
                           suggestions: SettingAsk.suggestions)
                    .id(def.key)
                if availability == .editable, def.showsDoubtNote {
                    // The hub's doubt, said, because the customer is trusted to edit it and Orca checks the value.
                    Text("The hub is less sure how Orca defines this setting\(def.reasons.isEmpty ? "" : " (\(def.reasons.joined(separator: "; ")))"). You can still change it: Orca checks the value when you slice and says so if it refuses.")
                        .font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("settingLessSure")
                }
                if let base, availability == .editable || availability == .hubCannotSay {
                    let fromPreset = catalog.preset?.values[def.key] != nil
                    Text("\(fromPreset ? "Preset value" : "Orca's own value, which your presets leave alone"): \(SettingText.display(def, value: base))")
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("settingPresetValue")
                }
            }
            .padding(Theme.pad)
        }
        .ppScreen()
        .navigationTitle(def.title)
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { syncDraft() }
        .accessibilityIdentifier("settingDetail")
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let target {
                Text(target.note).font(.ppCaptionSemi).foregroundStyle(Theme.markStrong).accessibilityIdentifier("settingTargetNote")
            }
            Text(def.title).font(.ppTitle).foregroundStyle(Theme.text)
            Text(def.key).font(.system(.footnote, design: .monospaced)).foregroundStyle(Theme.muted).textSelection(.enabled)
            HStack(spacing: 6) {
                if let c = def.category { Pill(text: c, color: Theme.muted) }
                if def.level != .unspecified { Pill(text: String(describing: def.level).capitalized, color: Theme.muted) }
            }
        }
    }

    private func unavailableText(_ reasons: [String]) -> String {
        let why = reasons.isEmpty ? "" : " The hub's note: \(reasons.joined(separator: "; "))."
        return "Shown so you can see it, not editable: the hub couldn't fully read how Orca defines this setting.\(why)"
    }

    private func readOnly(_ why: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Card(padding: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(current.map { SettingText.display(def, value: $0) } ?? "No value to show")
                        .font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("settingValue")
                    // `plainText` is the RAW value and bypasses `SettingText.display`, so the credential rule has
                    // to be repeated here. It is the only such place; everything else goes through `display`.
                    if let v = current, !def.hidesValue, v.elements.contains(where: { $0.contains("\n") }) {
                        Text(v.plainText).font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.muted)
                            .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("settingViewOnlyWhy")
        }
    }

    // MARK: Editing

    private var isList: Bool { (current ?? base)?.isList ?? false }

    @ViewBuilder private var editor: some View {
        VStack(alignment: .leading, spacing: 10) {
            if base == nil {
                // A setting no preset mentions and Orca reports no value for. Said plainly, because an empty
                // field with no explanation reads as a bug.
                //
                // THE WORDING DEPENDS ON THE CONTROL, and it used to say "starts empty" for all of them -- untrue of
                // a switch and a picker, which have no empty state and so were showing a value Orca is not using as
                // though it were one (found by review).
                Text(SettingNoValue.note(def))
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("settingNoValueYet")
            }
            if def.kind == .point, def.type != "coPointsGroups" {
                pointEditor
            } else {
                if def.type == "coPointsGroups" {
                    Text("This one holds a group of points for each extruder. PrinterPilot keeps it exactly as "
                         + "OrcaSlicer wrote it and passes it on unchanged; OrcaSlicer checks it when you slice "
                         + "and says so if it won't take it.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("settingPointGroups")
                }
                if draft.count > 1 {
                    Text("This setting holds \(draft.count) values. Edit each.").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                ForEach(draft.indices, id: \.self) { i in
                    VStack(alignment: .leading, spacing: 4) {
                        if draft.count > 1 { Text("Value \(i + 1)").font(.ppCaption).foregroundStyle(Theme.muted) }
                        field(i)
                    }
                }
            }
            if let note = SettingValidator.rangeNote(def) {
                Text(note).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("settingRange")
            }
            if def.nullable {
                Text("Type nil to use your printer's own setting instead.").font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("settingNullable")
            }
            if let problem {
                Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("settingProblem")
            }
            if isChangedHere {
                Button(target == nil ? "Back to the preset's value" : "Back to the print's value") {
                    if let target { target.clear(def.key) } else { model.resetOverride(def.key) }
                    syncDraft()
                }
                .ppSecondary()
                .accessibilityIdentifier("settingReset")
            }
        }
    }

    // MARK: Points

    /// A POINT IS TWO NUMBERS, so it gets two number fields and not a text box to type "270.5x271" into.
    ///
    /// `coPoints` is a LIST of them -- the bed outline is four corners, an exclude area is however many it needs --
    /// so the list can be added to and taken from. That is what makes an EMPTY point setting reachable at all:
    /// `head_wrap_detect_zone` and `wrapping_exclude_area` arrive as `[]`, the screen drew one field per existing
    /// value, and so it drew none and there was no way in.
    @ViewBuilder private var pointEditor: some View {
        VStack(alignment: .leading, spacing: 10) {
            // `axes` is what is being edited; `draft` only catches up when a point is complete, so the rows
            // must be drawn from `axes` or adding a point would not show a field until it was filled in.
            if isPointList {
                Text(axes.count == 1 ? "1 point" : "\(axes.count) points")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
            ForEach(axes.indices, id: \.self) { i in
                HStack(alignment: .bottom, spacing: 8) {
                    pointFields(i)
                    if isPointList, axes.count > 1 {
                        Button {
                            removePoint(at: i)
                        } label: {
                            Image(systemName: "minus.circle.fill").foregroundStyle(Theme.danger)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Remove point \(i + 1)")
                        .accessibilityIdentifier("settingPointRemove-\(i)")
                    }
                }
            }
            if isPointList {
                Button {
                    addPoint()
                } label: {
                    Label("Add a point", systemImage: "plus.circle")
                }
                .font(.ppCaptionSemi)
                .accessibilityIdentifier("settingPointAdd")
            }
        }
    }

    private var isPointList: Bool { def.kind == .point && (def.isList || axes.count > 1) }

    @ViewBuilder private func pointFields(_ i: Int) -> some View {
        HStack(spacing: 8) {
            ForEach(Array(["X", "Y"].enumerated()), id: \.offset) { slot, axis in
                VStack(alignment: .leading, spacing: 2) {
                    Text(isPointList ? "\(axis)\(axes.count > 1 ? " \(i + 1)" : "")" : axis)
                        .font(.ppCaption).foregroundStyle(Theme.muted)
                    // Bound to the TYPED text, not to a re-parse of the joined value. Clearing X leaves Y
                    // exactly as the customer left it.
                    TextField(axis, text: Binding(
                        get: { i < axes.count && slot < axes[i].count ? axes[i][slot] : "" },
                        set: { v in setAxis(v, point: i, slot: slot) }))
                        .keyboardType(.numbersAndPunctuation)
                        .textFieldStyle(.roundedBorder)
                        .accessibilityIdentifier("settingPoint\(axis)-\(i)")
                }
            }
        }
    }

    private func setAxis(_ text: String, point i: Int, slot: Int) {
        guard i < axes.count, slot < axes[i].count else { return }
        axes[i][slot] = text
        commitPoints()
    }

    private func addPoint() {
        let blank = SettingPointList.blank(def, elements: draft)
        axes.append([blank.x, blank.y])
        commitPoints()
    }

    private func removePoint(at i: Int) {
        guard axes.count > 1, i < axes.count else { return }
        axes.remove(at: i)
        commitPoints()
    }

    /// Joined only when BOTH coordinates of EVERY point are there and in range, and the ranges come from the
    /// setting's own min and max in the schema. A half-typed point withholds the change and says so; it never
    /// stores a value built from a coordinate the customer did not type.
    private func commitPoints() {
        // The separator comes from the value as it arrived, not from the axes, which no longer carry it.
        let (elements, why) = SettingPointList.join(def, axes: axes,
                                                    separator: SettingPointList.separator(def, elements: draft))
        problem = why
        guard let elements else { return }
        draft = elements
        let value: SettingValue = (def.isList || elements.count > 1) ? .many(elements) : .one(elements[0])
        write(value)
    }

    @ViewBuilder private func field(_ i: Int) -> some View {
        let binding = Binding<String>(get: { i < draft.count ? draft[i] : "" }, set: { set($0, at: i) })
        switch def.kind {
        case .bool:
            Toggle(isOn: Binding(get: { binding.wrappedValue == "1" }, set: { binding.wrappedValue = $0 ? "1" : "0" })) {
                Text("On").font(.ppBody)
            }
            .tint(Theme.mark)
            .accessibilityIdentifier("settingToggle-\(i)")
        case .choice:
            Picker(def.title, selection: binding) {
                ForEach(choices(including: binding.wrappedValue), id: \.self) { v in Text(def.choiceLabel(for: v)).tag(v) }
            }
            .pickerStyle(.menu)
            .accessibilityIdentifier("settingChoice-\(i)")
        case .int, .float, .percent, .floatOrPercent:
            HStack(spacing: 8) {
                TextField("Value", text: binding)
                    .keyboardType(.numbersAndPunctuation)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityIdentifier("settingField-\(i)")
                if let u = def.units { Text(u).font(.ppCaption).foregroundStyle(Theme.muted) }
            }
        case .text, .point:
            if def.multiline {
                TextEditor(text: binding)
                    .font(.system(.caption, design: .monospaced))
                    .frame(minHeight: 160)
                    .scrollContentBackground(.hidden)
                    .padding(6)
                    .background(RoundedRectangle(cornerRadius: 10).fill(Theme.surface))
                    .accessibilityIdentifier("settingField-\(i)")
            } else {
                TextField("Value", text: binding)
                    .textFieldStyle(.roundedBorder)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                    .accessibilityIdentifier("settingField-\(i)")
            }
        }
    }

    /// Orca's options, plus the current value if it is not among them (a preset can hold one Orca no longer lists), so
    /// the menu never shows a blank.
    private func choices(including v: String) -> [String] {
        def.enumValues.contains(v) || v.isEmpty ? def.enumValues : [v] + def.enumValues
    }

    private func syncDraft() {
        let elements = (current ?? base)?.elements ?? []
        // An editable setting with no value to show still needs a field of the right shape, or there is nothing
        // to type into: see `SettingsCatalog.startingDraft`.
        draft = (elements.isEmpty && availability == .editable) ? catalog.startingDraft(def) : elements
        axes = SettingPointList.axes(of: draft, def: def)
        problem = nil
    }

    private func set(_ text: String, at i: Int) {
        guard i < draft.count else { return }
        draft[i] = text
        let normalised = draft.map { SettingValidator.normalised(def, element: $0) }
        let value: SettingValue = isList || normalised.count > 1 ? .many(normalised) : .one(normalised[0])
        // Validated against Orca's own limits from the schema. A value outside them is not stored: the last good value
        // stays in force and the screen says why, so what is sliced is always something Orca accepts.
        if let p = SettingValidator.problem(def, value: value) { problem = p; return }
        problem = nil
        write(value)
    }
}


enum SettingsListNames {
    /// "2.4.2" from the schema's "v2.4.2".
    static func normal(_ tag: String?) -> String {
        guard let t = tag, !t.isEmpty else { return "today" }
        return t.hasPrefix("v") ? String(t.dropFirst()) : t
    }
}
