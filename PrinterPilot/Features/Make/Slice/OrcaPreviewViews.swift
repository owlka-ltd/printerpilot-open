import ClaudeTabUI
import SwiftUI

// THE ORCASLICER VERSION CHECK AND THE 2.5 PREVIEW, on the slice screens (docs/HUB-API-CONTRACT.md).
//
// Everything here appears ONLY when the hub says so: a hub that sends no `orca_version_check` shows no note, and a hub whose
// preview is off (or that predates it) shows no 2.5 list, no Compare and no mixing. The words are the hub's own wherever it
// gave words; the few written here are kept short and literal so the Mac app can mirror them line for line.

/// A small round swatch of a hex colour.
struct ColourSwatch: View {
    let hex: String
    var size: CGFloat = 22
    var body: some View {
        Circle().fill(Color(hex: hex))
            .frame(width: size, height: size)
            .overlay(Circle().stroke(Theme.border, lineWidth: 1))
            .accessibilityHidden(true)
    }
}

// MARK: - Is the Mac's OrcaSlicer the right one

/// On the slice setup screen, BEFORE Slice: when the versions differ, the hub's sentence and its fix, as a card that cannot be
/// missed (Slice is off and says the same under itself). When the hub could not tell, one quiet line. When they match, nothing.
struct OrcaVersionNote: View {
    let check: OrcaVersionCheck?

    var body: some View {
        if let c = check {
            switch c.matches {
            case false?:
                Card(padding: 14, fill: Theme.tintMark) {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 8) {
                            LineIcon(name: .alert, size: 18, stroke: 2, color: Theme.danger)
                            Text("OrcaSlicer doesn't match").font(.ppHeadline).foregroundStyle(Theme.text)
                        }
                        Text(c.message).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("orcaVersionMessage")
                        if !c.fix.isEmpty {
                            Text(c.fix).font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("orcaVersionFix")
                        }
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("orcaVersionMismatch")
                .uiProbe("orcaVersionMismatch")
            case nil:
                Text(c.message).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("orcaVersionUnknown")
                    .uiProbe("orcaVersionUnknown")
            case true?:
                EmptyView()
            }
        }
    }
}

// MARK: - The 2.5 rows on the setup screen

/// "Mix a colour" whenever the hub can mix (`can_mix`), shown disabled with the hub's reason when it cannot, and
/// "Compare with OrcaSlicer 2.4.2" (the other installed version), whenever the hub says `can_compare`.
struct SliceOrcaPreviewRows: View {
    @ObservedObject var model: SliceFlowModel
    @State private var mixing = false
    @State private var comparing = false

    var body: some View {
        if model.offersCompare || model.canMix || model.mixUnavailableReason != nil {
            VStack(alignment: .leading, spacing: 12) {
                if model.canMix { mixRow } else if let why = model.mixUnavailableReason { mixUnavailableRow(why) }
                if model.offersCompare { compareRow }
            }
            .sheet(isPresented: $mixing) { MixColourSheet(model: model) }
            .sheet(isPresented: $comparing) {
                if let r = model.compareRequest() {
                    OrcaCompareSheet(compare: OrcaCompareModel(hub: model.hub, request: r), previewName: model.compareName,
                                     modelName: model.modelName)
                }
            }
        }
    }

    @ViewBuilder private var mixRow: some View {
        if let mix = model.mix {
            // THE COST IS THE HEADLINE. A mix is a stack of tool changes, and the customer sees how many before he slices.
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 10) {
                        if let hex = model.mixPredicted { ColourSwatch(hex: hex, size: 34) }
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Mixed colour").font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Text(MixSheetWords.summary(mix, filaments: model.loadedFilaments)).font(.ppCaption).foregroundStyle(Theme.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 0)
                    }
                    if let cost = model.mixEstimate?.perMix.first?.chosenCost {
                        Text(cost.sentence).font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("sliceMixCost")
                            .uiProbe("sliceMixCost")
                    }
                    Text("Sliced with OrcaSlicer 2.5.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 10) {
                        Button("Change") { mixing = true }.ppSecondary().accessibilityIdentifier("sliceMixChange")
                        Button("Remove") { model.setMix(nil, estimate: nil, predicted: nil) }.ppSecondary()
                            .accessibilityIdentifier("sliceMixRemove")
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("sliceMixCard")
            .uiProbe("sliceMixCard")
        } else {
            rowButton(title: "Mix a colour",
                      subtitle: "Two or three loaded filaments in thin layers that read as a colour in between.",
                      identifier: "sliceMixRow") { mixing = true }
        }
    }

    /// The hub is set back to OrcaSlicer 2.4.2: the row is there, off, and says why in the hub's own words.
    private func mixUnavailableRow(_ why: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            rowButton(title: "Mix a colour",
                      subtitle: "Two or three loaded filaments in thin layers that read as a colour in between.",
                      identifier: "sliceMixRow") {}
                .disabled(true)
            Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("sliceMixUnavailableReason")
                .uiProbe("sliceMixUnavailableReason")
        }
    }

    private var compareRow: some View {
        VStack(alignment: .leading, spacing: 4) {
            rowButton(title: "Compare with \(model.compareName)",
                      subtitle: "Slices this on \(model.compareHubName) and on \(model.compareName), then lists the settings and figures that came out different. Nothing goes to a printer.",
                      identifier: "sliceCompareRow") { comparing = true }
                .disabled(model.cannotCompareReason != nil)
            if let note = model.compareNote {
                Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sliceCompareNote")
                    .uiProbe("sliceCompareNote")
            }
            if let why = model.cannotCompareReason, model.cannotSliceReason == nil || model.compareAvailability?.available == false {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sliceCompareDisabledReason")
                    .uiProbe("sliceCompareDisabledReason")
            }
        }
    }

    private func rowButton(title: String, subtitle: String, identifier: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Card(padding: 12) {
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(subtitle).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier(identifier)
        .uiProbe(identifier)
    }
}

// MARK: - Compare with 2.5

@MainActor
final class OrcaCompareModel: ObservableObject {
    enum State: Equatable { case starting, running(String), done(CompareSummary), failed(String) }
    @Published private(set) var state: State = .starting
    @Published private(set) var profilesNote: String?
    private let hub: () -> HubAPI?
    private let request: SliceRequest
    private let pause: @MainActor (Double) async -> Void
    private let maxPolls: Int

    init(hub: @escaping () -> HubAPI?, request: SliceRequest, maxPolls: Int = 900,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.hub = hub; self.request = request; self.maxPolls = maxPolls; self.pause = pause
    }

    /// Starts the comparison and follows it to the end. Two slices on the Mac, so it takes as long as two slices.
    func run() async {
        guard state == .starting else { return }
        guard let h = hub() else { state = .failed("Connect your Mac first."); return }
        do {
            var c = try await h.startCompare(request)
            profilesNote = c.profilesNote
            var polls = 0
            while !c.isFinished {
                state = .running(c.message.isEmpty ? "Slicing on both OrcaSlicers…" : c.message)
                await pause(2)
                if Task.isCancelled { return }
                polls += 1
                if polls > maxPolls { state = .failed("The comparison is taking too long. Your Mac may still be slicing; try again later."); return }
                c = try await h.compareStatus(id: c.id)
            }
            if let s = c.summary, c.state == .done { state = .done(s) } else { state = .failed(c.message.isEmpty ? "The comparison did not finish." : c.message) }
        } catch HubError.notFound {
            state = .failed("Your Mac's hub can't compare yet. Update the PrinterPilot hub on your Mac.")
        } catch {
            if HubError.isCancellation(error) { return }
            state = .failed(SliceFlowModel.words(error))
        }
    }
}

struct OrcaCompareSheet: View {
    @StateObject var compare: OrcaCompareModel
    let previewName: String
    let modelName: String
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(modelName).font(.ppHeadline).foregroundStyle(Theme.text)
                    switch compare.state {
                    case .starting, .running:
                        Card(padding: 14) {
                            HStack(spacing: 10) {
                                ProgressView().tint(Theme.mark)
                                Text({ if case .running(let m) = compare.state { return m }; return "Starting…" }())
                                    .font(.ppBody).foregroundStyle(Theme.muted)
                            }
                        }
                        .accessibilityIdentifier("compareRunning")
                    case .failed(let why):
                        MessageCard(icon: .alert, title: "Couldn't compare", message: why).accessibilityIdentifier("compareFailed")
                    case .done(let s):
                        CompareSummaryView(summary: s)
                    }
                    if let note = compare.profilesNote {
                        Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("compareProfilesNote")
                    }
                    Text("Nothing was sent to a printer. The \(previewName) slice is for comparing only.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Compare with \(previewName)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") } }
        }
        .task { await compare.run() }
    }
}

/// The difference in the hub's sentences, then the figures side by side and the settings that came out different.
struct CompareSummaryView: View {
    let summary: CompareSummary

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("WHAT DIFFERS").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                    ForEach(Array(summary.sentences.enumerated()), id: \.offset) { _, s in
                        Text(s).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("compareSentences")
            .uiProbe("compareSentences")
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("").frame(maxWidth: .infinity, alignment: .leading)
                        Text(summary.normalOrca).font(.ppCaptionSemi).foregroundStyle(Theme.muted).frame(width: 90, alignment: .trailing)
                        Text(summary.previewOrca).font(.ppCaptionSemi).foregroundStyle(Theme.muted).frame(width: 90, alignment: .trailing)
                    }
                    figure("Print time", summary.printTimeS) { SliceResultText.time(Int($0)) }
                    figure("Filament", summary.filamentG) { String(format: "%.1f g", $0) }
                    ForEach(Array(summary.gramsPerFilament.enumerated()), id: \.offset) { i, r in
                        if summary.gramsPerFilament.count > 1 { figure("Filament \(i + 1)", r) { String(format: "%.1f g", $0) } }
                    }
                    figure("Tool changes", summary.toolChanges) { String(Int($0)) }
                    figure("Layers", summary.layers) { String(Int($0)) }
                    figure("Bed, first layer", summary.bedFirstLayerC) { "\(Int($0))°C" }
                    figure("Bed, other layers", summary.bedOtherLayersC) { "\(Int($0))°C" }
                    figure("Nozzle, first layer", summary.nozzleFirstC) { "\(Int($0))°C" }
                }
            }
            .accessibilityElement(children: .contain)      // one element holding its rows, so the name is the card's and not every text's
            .accessibilityIdentifier("compareFigures")
            if !summary.settingsChanged.isEmpty {
                Card(padding: 14) {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("SETTINGS THAT CAME OUT DIFFERENT").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                        ForEach(summary.settingsChanged) { c in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(c.label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                Text("\(c.normal) on \(summary.normalOrca), \(c.preview) on \(summary.previewOrca)")
                                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        if summary.onlyInPreview + summary.onlyInNormal > 0 {
                            Text("\(summary.onlyInPreview) settings are only in the \(summary.previewOrca) file and \(summary.onlyInNormal) only in the \(summary.normalOrca) file.")
                                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .accessibilityElement(children: .contain)
                .accessibilityIdentifier("compareSettings")
            }
        }
    }

    @ViewBuilder private func figure(_ label: String, _ r: CompareRow, _ fmt: @escaping (Double) -> String) -> some View {
        if r.normal != nil || r.preview != nil {
            HStack {
                Text(label).font(.ppCaption).foregroundStyle(Theme.text).frame(maxWidth: .infinity, alignment: .leading)
                Text(r.normal.map(fmt) ?? "–").font(.ppCaption).foregroundStyle(Theme.text).frame(width: 90, alignment: .trailing)
                Text(r.preview.map(fmt) ?? "–").font(r.same ? .ppCaption : .ppCaptionSemi)
                    .foregroundStyle(r.same ? Theme.text : Theme.mark).frame(width: 90, alignment: .trailing)
            }
        }
    }
}

// MARK: - The 2.5 settings list, in the settings browser

@MainActor
final class OrcaPreviewListModel: ObservableObject {
    enum Load: Equatable { case idle, loading, ready(PreviewSchema), failed(String) }
    @Published private(set) var load: Load = .idle
    private let hub: () -> HubAPI?
    init(hub: @escaping () -> HubAPI?) { self.hub = hub }

    func fetch() async {
        if case .ready = load { return }
        if load == .loading { return }
        guard let h = hub() else { load = .failed("Connect your Mac first."); return }
        load = .loading
        do { load = .ready(try await h.slicerPreviewSchema()) }
        catch HubError.notFound { load = .failed("Your Mac's hub doesn't have the 2.5 settings list. Update the PrinterPilot hub on your Mac.") }
        catch {
            if HubError.isCancellation(error) { load = .idle; return }
            load = .failed(SliceFlowModel.words(error))
        }
    }

    /// The rows for a filter and a search, sorted by name. Pure, so it is tested without a screen.
    nonisolated static func rows(_ p: PreviewSchema, filter: PreviewSchema.Change, query: String) -> [PreviewRow] {
        var out: [PreviewRow] = []
        let tokens = query.lowercased().split(whereSeparator: \.isWhitespace)
        func matches(_ key: String, _ title: String) -> Bool {
            tokens.allSatisfy { key.lowercased().contains($0) || title.lowercased().contains($0) }
        }
        switch filter {
        case .removed:
            for k in p.removedKeys where matches(k, SettingDef.humanise(k)) {
                out.append(PreviewRow(key: k, title: SettingDef.humanise(k), detail: "Not in OrcaSlicer 2.5", change: .removed))
            }
        default:
            for (k, d) in p.schema.keys {
                let change = p.change(of: k)
                if filter == .new, change != .new { continue }
                if filter == .changed, change != .changed { continue }
                guard matches(k, d.title) else { continue }
                var detail = [d.category, d.units].compactMap { $0 }.joined(separator: " · ")
                if let t = p.changedType[k], t.count == 2 { detail = PreviewRow.typeChange(t[0], t[1]) }
                out.append(PreviewRow(key: k, title: d.title, detail: detail, change: change))
            }
            if filter == .all {
                for k in p.removedKeys where matches(k, SettingDef.humanise(k)) {
                    out.append(PreviewRow(key: k, title: SettingDef.humanise(k), detail: "Not in OrcaSlicer 2.5", change: .removed))
                }
            }
        }
        return out.sorted { $0.title.localizedCaseInsensitiveCompare($1.title) == .orderedAscending }
    }
}

struct PreviewRow: Identifiable, Equatable {
    var key: String
    var title: String
    var detail: String
    var change: PreviewSchema.Change?
    var id: String { key }

    var badge: String? {
        switch change {
        case .new?: return "New"
        case .changed?: return "Changed"
        case .removed?: return "Removed"
        default: return nil
        }
    }

    /// "Now one value per extruder" for coFloat -> coFloats, the commonest change in 2.5.
    static func typeChange(_ old: String, _ new: String) -> String {
        if new == old + "s" { return "Now one value per extruder" }
        return "Was \(SettingKindWords.word(old)), now \(SettingKindWords.word(new))"
    }
}

enum SettingKindWords {
    static func word(_ type: String) -> String {
        let base = type.hasPrefix("co") ? String(type.dropFirst(2)) : type
        switch base {
        case "Bool": return "on or off"
        case "Bools": return "on or off per extruder"
        case "Int", "Float": return "a number"
        case "Ints", "Floats": return "a number per extruder"
        case "Percent", "FloatOrPercent": return "a number or a percentage"
        case "Percents", "FloatsOrPercents": return "a number or a percentage per extruder"
        case "Enum": return "a choice"
        case "Enums": return "a choice per extruder"
        case "String": return "text"
        case "Strings": return "text per extruder"
        default: return base.lowercased()
        }
    }
}

/// THE 2.5 BETA SETTINGS LIST, labelled for what it is: a preview to compare, never what a normal slice uses. Read-only.
struct OrcaPreviewSettingsList: View {
    @StateObject private var list: OrcaPreviewListModel
    @ObservedObject var model: SliceFlowModel
    let query: String
    @State private var filter: PreviewSchema.Change = .new
    @State private var comparing = false

    init(model: SliceFlowModel, query: String) {
        self.model = model
        self.query = query
        _list = StateObject(wrappedValue: OrcaPreviewListModel(hub: model.hub))
    }

    var body: some View {
        Group {
            switch list.load {
            case .idle, .loading:
                Section {
                    HStack(spacing: 10) {
                        ProgressView().tint(Theme.mark)
                        Text("Loading the \(model.previewName) settings list…").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    .accessibilityIdentifier("previewListLoading")
                }
            case .failed(let why):
                Section {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("previewListFailed")
                    Button("Try again") { Task { await list.fetch() } }.font(.ppCaptionSemi)
                }
            case .ready(let p):
                header(p)
                let rows = OrcaPreviewListModel.rows(p, filter: filter, query: query)
                Section("\(rows.count) settings") {
                    ForEach(rows) { r in
                        HStack(alignment: .top, spacing: 8) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(r.title).font(.ppBody).foregroundStyle(r.change == .removed ? Theme.muted : Theme.text)
                                if !r.detail.isEmpty { Text(r.detail).font(.ppCaption).foregroundStyle(Theme.muted) }
                            }
                            Spacer(minLength: 6)
                            if let b = r.badge { Pill(text: b, color: r.change == .removed ? Theme.muted : Theme.mark) }
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("previewSetting-\(r.key)")
                    }
                }
            }
        }
        .task { await list.fetch() }
    }

    @ViewBuilder private func header(_ p: PreviewSchema) -> some View {
        Section {
            Text(p.message.isEmpty ? "The OrcaSlicer 2.5 beta settings list (preview, not used for normal slicing)." : p.message)
                .font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("previewListMessage")
            AppSegmentedPicker("Show", selection: $filter) {
                Text("New (\(p.newKeys.count))").tag(PreviewSchema.Change.new)
                Text("Changed (\(p.changedType.count))").tag(PreviewSchema.Change.changed)
                Text("Removed (\(p.removedKeys.count))").tag(PreviewSchema.Change.removed)
                Text("All").tag(PreviewSchema.Change.all)
            }
            .accessibilityIdentifier("previewListFilter")
            Button("Compare a slice with \(model.compareName)") { comparing = true }
                .font(.ppCaptionSemi)
                .disabled(model.cannotCompareReason != nil)
                .accessibilityIdentifier("previewListCompare")
                .sheet(isPresented: $comparing) {
                    if let r = model.compareRequest() {
                        OrcaCompareSheet(compare: OrcaCompareModel(hub: model.hub, request: r), previewName: model.compareName,
                                         modelName: model.modelName)
                    }
                }
        }
    }
}

// MARK: - What mixing really did, on the result

struct SliceMixResultCard: View {
    let report: SliceMixReport

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    ForEach(Array(report.slots.enumerated()), id: \.offset) { _, s in
                        if let hex = s.predictedColour { ColourSwatch(hex: hex, size: 26) }
                    }
                    Text("WHAT MIXING DID").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                }
                if report.actualSentences.isEmpty, let e = report.estimateSentence {
                    Text("Estimated before slicing: \(e)").font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                ForEach(Array(report.actualSentences.enumerated()), id: \.offset) { _, s in
                    Text(s).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                }
                ForEach(Array(report.notes.enumerated()), id: \.offset) { _, n in
                    Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                Text("Sliced with the OrcaSlicer 2.5 preview, which is not used for normal printing.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sliceMixActual")
        .uiProbe("sliceMixActual")
    }
}
