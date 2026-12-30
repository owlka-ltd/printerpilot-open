import ClaudeTabUI
import SwiftUI

/// MIX A COLOUR (OrcaSlicer 2.5's "mixed colour", an ordinary slice on the hub; docs/HUB-API-CONTRACT.md "Colour mixing").
///
/// Two or three of the filaments loaded in the printer, printed as thin alternating layers that read as a colour in between.
/// Two ways in: pick the filaments and a ratio, or pick the colour you want and let the hub suggest the mixes that come closest.
/// Either way the predicted colour and the COST (extra tool changes and time, from `POST /v1/slicer/mix/estimate`) are on screen
/// before anything is sliced. Nothing is sliced here: "Use this mix" puts it on the slice, and Slice is still his tap.
///
/// RESPONSIVENESS: every hub call runs in a task and is debounced while a slider moves, so a tap or a drag is answered at once and
/// the swatch and cost follow when the hub answers.
@MainActor
final class MixColourModel: ObservableObject {
    enum Mode: String, CaseIterable, Identifiable { case pick, match; var id: String { rawValue } }

    let filaments: [SliceFlowModel.LoadedFilament]
    @Published var mode: Mode = .pick
    /// The filament numbers chosen, in the order chosen (the first is the one the slider and the gradient talk about).
    @Published private(set) var components: [Int] = []
    /// One share per component, each kept 10-90 (Orca's band). Two components: the first's share; the second is the rest.
    @Published var shares: [Double] = []
    @Published var fineLayers = false
    @Published var gradientOn = false
    @Published var gradientFrom: Double = 90
    @Published var gradientTo: Double = 10
    @Published var target: Color = Color(hex: Theme.unknownFilamentHex)
    /// Empty = the whole model. Otherwise the ids of the objects from the objects list.
    @Published var objectIds: Set<Int> = []

    @Published private(set) var predicted: String?
    @Published private(set) var predictedNote: String?
    @Published private(set) var suggestions: [MixSuggestion] = []
    @Published private(set) var suggesting = false
    @Published private(set) var estimate: MixEstimate?
    @Published private(set) var estimating = false
    @Published private(set) var problem: String?
    @Published private(set) var assumption: String?
    /// Where "Match a colour" got its suggestions, in the hub's words: on the H3C, Bambu's own measured colour recipes (or why
    /// they could not be used).
    @Published private(set) var basis: String?
    /// The hub's note on Bambu's recipes (measured with fine layers).
    @Published private(set) var recipeNote: String?
    /// A loose model on a printer that slices per tray (the H3C): one whole-model mix only.
    let wholeModelOnly: Bool

    private let hub: () -> HubAPI?
    private let printerId: String?
    private let modelPath: String
    private let machine: String?
    private let debounce: Double
    private var previewTask: Task<Void, Never>?
    private var estimateTask: Task<Void, Never>?

    init(hub: @escaping () -> HubAPI?, filaments: [SliceFlowModel.LoadedFilament], printerId: String?, modelPath: String,
         machine: String?, existing: MixRequest? = nil, debounce: Double = 0.35, wholeModelOnly: Bool = false) {
        self.hub = hub; self.filaments = filaments; self.printerId = printerId; self.modelPath = modelPath
        self.machine = machine; self.debounce = debounce; self.wholeModelOnly = wholeModelOnly
        if let m = existing {
            components = m.components
            shares = m.ratio
            fineLayers = m.fineLayers
            if let g = m.gradient { gradientOn = true; gradientFrom = g.from.first ?? 90; gradientTo = g.to.first ?? 10 }
            if case .objects(let ids) = m.applyTo, !wholeModelOnly { objectIds = Set(ids) }
        } else {
            components = Array(filaments.filter { $0.hex != nil }.prefix(2).map(\.number))
            shares = [50, 50]
        }
        predicted = localPrediction
    }

    deinit { previewTask?.cancel(); estimateTask?.cancel() }

    // MARK: Choosing

    func isChosen(_ n: Int) -> Bool { components.contains(n) }

    /// Tapping a filament adds it (up to three) or takes it away (never below two: there must be something to mix).
    func toggle(_ n: Int) {
        guard filament(n)?.hex != nil else { return }       // no colour reported: it cannot be mixed by colour
        if let i = components.firstIndex(of: n) {
            guard components.count > 2 else { return }
            components.remove(at: i); shares.remove(at: i)
        } else {
            guard components.count < 3 else { return }
            components.append(n); shares.append(100 / Double(components.count))
        }
        normalise()
        if components.count != 2 { gradientOn = false }
        changed()
    }

    /// The two-filament slider: the first filament's share; the second gets the rest.
    var firstShare: Double {
        get { shares.first ?? 50 }
        set {
            guard components.count == 2 else { return }
            let v = Self.clamp(newValue)
            shares = [v, 100 - v]
            changed()
        }
    }

    /// One share of three, moved; the other two share the rest in the proportion they had, each kept 10-90.
    func setShare(_ i: Int, _ v: Double) {
        guard shares.indices.contains(i), shares.count == 3 else { return }
        let v = min(max(v, 10), 80)
        let others = shares.indices.filter { $0 != i }
        let rest = 100 - v
        let had = others.map { shares[$0] }.reduce(0, +)
        for o in others { shares[o] = had > 0 ? max(10, rest * shares[o] / had) : rest / 2 }
        shares[i] = v
        normalise()
        changed()
    }

    static func clamp(_ v: Double) -> Double { min(max(v.rounded(), 10), 90) }

    private func normalise() {
        let total = shares.reduce(0, +)
        guard total > 0 else { return }
        shares = shares.map { ($0 / total * 100).rounded() }
    }

    func use(_ s: MixSuggestion) {
        components = s.components
        shares = s.ratio
        if components.count != 2 { gradientOn = false }
        mode = .pick
        changed()
    }

    /// The mix as it would go on the slice.
    var request: MixRequest {
        let gradient = gradientOn && components.count == 2
            ? (from: [Self.clamp(gradientFrom), 100 - Self.clamp(gradientFrom)], to: [Self.clamp(gradientTo), 100 - Self.clamp(gradientTo)])
            : nil
        return MixRequest(components: components, ratio: shares, gradient: gradient, fineLayers: fineLayers || gradient != nil,
                          applyTo: objectIds.isEmpty || wholeModelOnly ? .model : .objects(objectIds.sorted()))
    }

    func filament(_ n: Int) -> SliceFlowModel.LoadedFilament? { filaments.first { $0.number == n } }

    /// A mix must be one material: Orca refuses a mix of PLA and PETG.
    var materialProblem: String? {
        let kinds = Set(components.compactMap { filament($0)?.material?.uppercased() })
        return kinds.count > 1 ? "These filaments are different materials (\(kinds.sorted().joined(separator: " and "))). A mix must be one material." : nil
    }

    // MARK: Asking the hub (debounced)

    /// The colour of the mix as it stands, worked out here at once (`MixColour`, the hub's own formula), so the swatch follows
    /// the slider with no wait. The hub's answer replaces it a moment later.
    var localPrediction: String? {
        let hexes = components.compactMap { filament($0)?.hex }
        guard hexes.count == components.count, hexes.count >= 2 else { return nil }
        return MixColour.predict(hexes, shares)
    }

    func changed() {
        predicted = localPrediction
        predictedNote = nil
        previewTask?.cancel()
        estimateTask?.cancel()
        let delay = debounce
        previewTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard !Task.isCancelled else { return }
            await self?.loadPreview()
        }
        estimateTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard !Task.isCancelled else { return }
            await self?.loadEstimate()
        }
    }

    /// Test seam: wait for the answers the last change asked for.
    func settle() async { await previewTask?.value; await estimateTask?.value }

    private var colourList: [(slot: Int, colour: String)] { filaments.compactMap { f in f.hex.map { (f.number, $0) } } }

    func loadPreview() async {
        guard let h = hub(), components.count >= 2 else { return }
        let q = MixSuggestQuery(target: mode == .match ? target.hexString : nil, filaments: colourList, maxComponents: 3,
                                fineLayers: request.printsFineLayers, preview: (components, shares), printer: printerId)
        do {
            let a = try await h.mixSuggest(q)
            guard !Task.isCancelled else { return }
            predicted = a.preview?.predicted
            predictedNote = a.preview?.note
            assumption = a.assumption.isEmpty ? assumption : a.assumption
        } catch {
            if HubError.isCancellation(error) { return }
            problem = SliceFlowModel.words(error)
        }
    }

    func loadEstimate() async {
        guard let h = hub(), components.count >= 2 else { return }
        estimating = true
        defer { estimating = false }
        let q = MixEstimateQuery(mix: [request], modelPath: modelPath, heightMm: nil, filaments: filaments.map(\.number).max(),
                                 machine: machine, printer: printerId)
        do {
            let e = try await h.mixEstimate(q)
            guard !Task.isCancelled else { return }
            estimate = e
            problem = nil
        } catch {
            if HubError.isCancellation(error) { return }
            problem = SliceFlowModel.words(error)
        }
    }

    /// "Match a colour": the mixes of the loaded filaments nearest the colour he picked, nearest first.
    func findMatches() async {
        guard let h = hub() else { return }
        suggesting = true
        defer { suggesting = false }
        do {
            // With the printer: on the H3C the hub suggests from Bambu's own measured colour recipes.
            let a = try await h.mixSuggest(MixSuggestQuery(target: target.hexString, filaments: colourList, maxComponents: 3,
                                                           fineLayers: fineLayers, preview: nil, printer: printerId))
            suggestions = a.suggestions
            basis = a.source != nil ? a.basis : nil
            recipeNote = a.measured ? a.note : nil
            assumption = a.assumption.isEmpty ? assumption : a.assumption
            problem = a.suggestions.isEmpty ? "No mix of the loaded filaments comes near that colour." : nil
        } catch {
            if HubError.isCancellation(error) { return }
            problem = SliceFlowModel.words(error)
        }
    }
}

enum MixSheetWords {
    /// "Red PLA and Black PLA, 60:40, whole model".
    static func summary(_ m: MixRequest, filaments: [SliceFlowModel.LoadedFilament]) -> String {
        // Two reels the printer names alike ("Generic PLA" twice on the U1) are told apart by their heads.
        var names = m.components.map { n in filaments.first { $0.number == n }?.name ?? "filament \(n)" }
        if Set(names).count < names.count {
            names = zip(names, m.components).map { name, n in
                let f = filaments.first { $0.number == n }
                return "\(name) (\(f?.tray != nil ? f?.placeName ?? "tray \(n)" : "head \(n)"))"
            }
        }
        let joined = names.count == 3 ? "\(names[0]), \(names[1]) and \(names[2])" : names.joined(separator: " and ")
        var parts = [joined]
        if let g = m.gradient {
            parts.append("fading from \(Int(g.from.first ?? 0))% to \(Int(g.to.first ?? 0))% \(names.first ?? "")")
        } else {
            parts.append(MixWords.ratio(m.ratio))
        }
        if m.printsFineLayers { parts.append("fine layers") }
        switch m.applyTo {
        case .model: parts.append("whole model")
        case .objects(let ids): parts.append(ids.count == 1 ? "1 object" : "\(ids.count) objects")
        }
        return parts.joined(separator: ", ")
    }
}

struct MixColourSheet: View {
    @ObservedObject var model: SliceFlowModel
    @StateObject private var mix: MixColourModel
    @Environment(\.dismiss) private var dismiss

    init(model: SliceFlowModel) {
        self.model = model
        _mix = StateObject(wrappedValue: MixColourModel(hub: model.hub, filaments: model.loadedFilaments, printerId: model.printerId,
                                                        modelPath: model.modelPath, machine: model.machine, existing: model.mix,
                                                        wholeModelOnly: model.mixWholeModelOnly))
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    AppSegmentedPicker("How", selection: $mix.mode) {
                        Text("Pick filaments").tag(MixColourModel.Mode.pick)
                        Text("Match a colour").tag(MixColourModel.Mode.match)
                    }
                    .accessibilityIdentifier("mixMode")
                    if mix.mode == .match { matchSection } else { pickSection }
                    resultCard
                    optionsSection
                    applySection
                    if let p = mix.problem {
                        Text(p).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("mixProblem")
                    }
                    Button("Use this mix") {
                        model.setMix(mix.request, estimate: mix.estimate, predicted: mix.predicted)
                        dismiss()
                    }
                    .ppPrimary()
                    .disabled(mix.components.count < 2 || mix.materialProblem != nil)
                    .accessibilityIdentifier("mixUse")
                    .uiProbe("mixUse")
                    Text("Nothing is sliced yet. The mix goes on this slice, made with \(model.mixSlicerName).")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("Mix a colour")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") } }
        }
        .task {
            mix.changed()
            if model.objectList == nil, !mix.wholeModelOnly { await model.loadObjects() }
        }
    }

    // MARK: Pick

    @ViewBuilder private var pickSection: some View {
        SectionLabel("Loaded filaments")
        ForEach(mix.filaments) { fil in
            Button { mix.toggle(fil.number) } label: {
                Card(padding: 12, fill: mix.isChosen(fil.number) ? Theme.tintMark : Theme.surface) {
                    HStack(spacing: 10) {
                        if let hex = fil.hex { ColourSwatch(hex: hex, size: 30) } else { UnknownColourSwatch(size: 30) }
                        VStack(alignment: .leading, spacing: 2) {
                            Text(fil.name).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Text([fil.placeName, fil.material].compactMap { $0 }.joined(separator: " · "))
                                .font(.ppCaption).foregroundStyle(Theme.muted)
                            if fil.hex == nil {
                                Text("The printer does not say what colour is on this head, so it cannot be mixed by colour.")
                                    .font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        Spacer(minLength: 8)
                        if mix.isChosen(fil.number) { LineIcon(name: .check, size: 18, stroke: 2.2, color: Theme.mark) }
                    }
                }
            }
            .buttonStyle(.plain)
            .disabled(fil.hex == nil)
            .accessibilityAddTraits(mix.isChosen(fil.number) ? .isSelected : [])
            .accessibilityIdentifier("mixFilament-\(fil.number)")
        }
        Text("Choose two or three. They must be the same material.").font(.ppCaption).foregroundStyle(Theme.muted)
        if let why = mix.materialProblem {
            Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("mixMaterialProblem")
        }
        ratioControls
    }

    @ViewBuilder private var ratioControls: some View {
        if mix.components.count == 2, !mix.gradientOn {
            let a = mix.filament(mix.components[0]), b = mix.filament(mix.components[1])
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("\(a?.placeName ?? "Head 0"): \(Int(mix.firstShare))%").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    Spacer()
                    Text("\(b?.placeName ?? "Head 0"): \(100 - Int(mix.firstShare))%").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                }
                Slider(value: Binding(get: { mix.firstShare }, set: { mix.firstShare = $0 }), in: 10...90, step: 5)
                    .tint(Theme.mark)
                    .accessibilityIdentifier("mixRatio")
            }
        } else if mix.components.count == 3 {
            ForEach(Array(mix.components.enumerated()), id: \.offset) { i, n in
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(mix.filament(n)?.name ?? "Filament \(n)") \(Int(mix.shares[safe: i] ?? 0))%")
                        .font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    Slider(value: Binding(get: { mix.shares[safe: i] ?? 33 }, set: { mix.setShare(i, $0) }), in: 10...80, step: 5)
                        .tint(Theme.mark)
                        .accessibilityIdentifier("mixShare-\(i)")
                }
            }
        }
    }

    // MARK: Match

    @ViewBuilder private var matchSection: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                ColorPicker("The colour you want", selection: $mix.target, supportsOpacity: false)
                    .font(.ppBodyMedium)
                    .accessibilityIdentifier("mixTarget")
                Button(mix.suggesting ? "Finding mixes…" : "Find the closest mixes") { Task { await mix.findMatches() } }
                    .ppSecondary()
                    .disabled(mix.suggesting)
                    .accessibilityIdentifier("mixFindMatches")
                if let b = mix.basis {
                    Text(b).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("mixRecipeBasis")
                }
                if let n = mix.recipeNote, !mix.suggestions.isEmpty {
                    Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        ForEach(mix.suggestions) { s in
            Button { mix.use(s) } label: {
                Card(padding: 12) {
                    HStack(spacing: 10) {
                        ColourSwatch(hex: s.predicted, size: 30)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(s.closeness?.phrase.capitalizedFirst ?? s.predicted).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            Text(MixSheetWords.summary(MixRequest(components: s.components, ratio: s.ratio), filaments: mix.filaments)
                                .replacingOccurrences(of: ", whole model", with: ""))
                                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 6)
                        Text("Use").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                    }
                }
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("mixSuggestion-\(s.id)")
        }
    }

    // MARK: The colour and the cost, prominently

    private var resultCard: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                // THE INGREDIENTS AND THE RESULT, side by side and large. The result follows the slider at once.
                HStack(alignment: .top, spacing: 8) {
                    ForEach(Array(mix.components.enumerated()), id: \.offset) { i, n in
                        VStack(spacing: 4) {
                            if let hex = mix.filament(n)?.hex { ColourSwatch(hex: hex, size: 46) } else { UnknownColourSwatch(size: 46) }
                            Text("\(Int(mix.shares[safe: i] ?? 0))%").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            Text(mix.filament(n)?.placeName ?? "Head \(n)").font(.ppMicro).foregroundStyle(Theme.muted)
                        }
                        if i < mix.components.count - 1 { Text("+").font(.ppHeadline).foregroundStyle(Theme.muted).padding(.top, 12) }
                    }
                    Text("=").font(.ppHeadline).foregroundStyle(Theme.muted).padding(.top, 18)
                    VStack(spacing: 4) {
                        if let hex = mix.predicted {
                            ColourSwatch(hex: hex, size: 70).accessibilityIdentifier("mixPredictedSwatch").uiProbe("mixPredictedSwatch")
                        } else { UnknownColourSwatch(size: 70) }
                        Text(mix.predicted ?? "").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                        Text("Predicted").font(.ppMicro).foregroundStyle(Theme.muted)
                    }
                    Spacer(minLength: 0)
                }
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Predicted colour \(mix.predicted ?? "not known")")
                if let n = mix.predictedNote { Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true) }
                Divider()
                if let cost = mix.estimate?.perMix.first?.chosenCost {
                    Text(cost.sentence).font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("mixCost")
                        .uiProbe("mixCost")
                    if let per = mix.estimate?.perMix.first, per.chosen == "whole_layers", let fine = per.fineLayers {
                        Text("With fine layers: \(fine.sentence)").font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else if mix.estimating {
                    HStack(spacing: 8) {
                        ProgressView().tint(Theme.mark)
                        Text("Counting the extra tool changes…").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                if let a = mix.assumption {
                    Text(a).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("mixResult")
    }

    // MARK: Options

    @ViewBuilder private var optionsSection: some View {
        SectionLabel("How it prints")
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                Toggle(isOn: Binding(get: { mix.fineLayers || mix.gradientOn }, set: { mix.fineLayers = $0; mix.changed() })) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Fine layers").font(.ppBodyMedium)
                        Text("Splits every layer so the ratio is exact. About twice the tool changes.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                }
                .tint(Theme.mark)
                .disabled(mix.gradientOn)
                .accessibilityIdentifier("mixFineLayers")
                if mix.components.count == 2 {
                    Toggle(isOn: Binding(get: { mix.gradientOn }, set: { mix.gradientOn = $0; mix.changed() })) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Fade from bottom to top").font(.ppBodyMedium)
                            Text("A gradient. It needs fine layers, so they are switched on.").font(.ppCaption).foregroundStyle(Theme.muted)
                        }
                    }
                    .tint(Theme.mark)
                    .accessibilityIdentifier("mixGradient")
                    if mix.gradientOn, let a = mix.filament(mix.components[0]) {
                        Text("\(a.name) at the bottom: \(Int(mix.gradientFrom))%").font(.ppCaptionSemi)
                        Slider(value: Binding(get: { mix.gradientFrom }, set: { mix.gradientFrom = $0; mix.changed() }), in: 10...90, step: 5)
                            .tint(Theme.mark).accessibilityIdentifier("mixGradientFrom")
                        Text("\(a.name) at the top: \(Int(mix.gradientTo))%").font(.ppCaptionSemi)
                        Slider(value: Binding(get: { mix.gradientTo }, set: { mix.gradientTo = $0; mix.changed() }), in: 10...90, step: 5)
                            .tint(Theme.mark).accessibilityIdentifier("mixGradientTo")
                    }
                }
            }
        }
    }

    @ViewBuilder private var applySection: some View {
        SectionLabel("What to mix")
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                Button { mix.objectIds = []; mix.changed() } label: {
                    HStack {
                        Text("The whole model").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Spacer()
                        if mix.objectIds.isEmpty { LineIcon(name: .check, size: 16, stroke: 2.2, color: Theme.mark) }
                    }
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("mixApplyModel")
                if mix.wholeModelOnly {
                    Text("This file is a single model, so on this printer a mixed colour colours all of it.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("mixWholeModelOnly")
                } else if let objects = model.objectList?.objects, objects.count > 1 {
                    ForEach(objects) { o in
                        Button {
                            if mix.objectIds.contains(o.id) { mix.objectIds.remove(o.id) } else { mix.objectIds.insert(o.id) }
                            mix.changed()
                        } label: {
                            HStack {
                                Text(o.name).font(.ppBody).foregroundStyle(Theme.text)
                                Spacer()
                                if mix.objectIds.contains(o.id) { LineIcon(name: .check, size: 16, stroke: 2.2, color: Theme.mark) }
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("mixApplyObject-\(o.id)")
                    }
                    Text("A part that already has its own filament (lettering) keeps it.").font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
        }
    }
}

extension Color {
    /// "#RRGGBB" for the hub. Colours from a picker can sit outside sRGB; they are clamped.
    var hexString: String {
        let ui = UIColor(self)
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        ui.getRed(&r, green: &g, blue: &b, alpha: &a)
        func byte(_ x: CGFloat) -> Int { Int((min(max(x, 0), 1) * 255).rounded()) }
        return String(format: "#%02X%02X%02X", byte(r), byte(g), byte(b))
    }
}

/// A head whose colour the printer does not report: a dashed ring with a question mark, never a guessed grey.
struct UnknownColourSwatch: View {
    var size: CGFloat = 22
    var body: some View {
        Circle().strokeBorder(Theme.muted, style: StrokeStyle(lineWidth: 1.5, dash: [3, 3]))
            .frame(width: size, height: size)
            .overlay(Text("?").font(.ppCaptionSemi).foregroundStyle(Theme.muted))
            .accessibilityLabel("Colour not reported")
    }
}
