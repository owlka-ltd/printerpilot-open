import SwiftUI

// MARK: - Step 2: Settings (phone-08a before confirming, phone-08 after, phone-15 slicing, phone-16 slice failed)

/// The printer, the colours matched to what it REPORTS is loaded, the confirmation, then the settings. The settings are the
/// existing slicer screens (`SlicerSettingsView`, every Orca setting, its search and its levels), reached from here; nothing
/// here is a second settings list.
struct SettingsStepView: View {
    @ObservedObject var model: ModelPageModel
    @ObservedObject var slice: SliceFlowModel
    let onChangePrinter: () -> Void
    let onChooseColour: (Int) -> Void
    let onSettings: (ModelPageView.SettingsRoute) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if case .failed(let e) = slice.stage { SliceFailedCard(model: model, error: e, onOpenSetting: { onSettings(.init(focusKey: $0)) }) }
            if case .lost(let why) = slice.stage {
                MessageCard(icon: .layers, title: "Lost track of the slice", message: why,
                            actionTitle: ModelPageLogic.lostSliceAction(confirmed: model.confirmed),
                            action: { Task { await model.startSlice() } }, actionIdentifier: "modelSliceAgain")
            }
            if case .blocked(let b) = slice.stage {
                MessageCard(icon: .layers, title: b.title, message: b.message, actionTitle: "Try again",
                            action: { Task { await slice.retry() } }, actionIdentifier: "modelSlicerRetry")
            }
            printerCard
            coloursCard
            searchBox
            levelPicker
            settingsRows
            // Absent until printer and colours are confirmed: the sheet has its own Slice and Ask, which must not bypass that.
            if model.confirmed { MoreSliceSettingsRow(model: slice) }
            if case .slicing(let p) = model.sliceStatus { SlicingCard(printer: model.printerName, percent: p, elapsed: slice.job?.elapsed) }
            if model.preparing {
                HStack(spacing: 10) {
                    ProgressView().tint(Theme.mark)
                    Text("Putting each colour on the head you chose…").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .accessibilityIdentifier("modelPreparing")
            }
            if let why = model.prepareProblem {
                VStack(alignment: .leading, spacing: 8) {
                    Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("modelPrepareProblem")
                    if why == ModelPageModel.inspectionWords {
                        Button("Try again") { Task { await model.loadInspection() } }
                            .ppSmall()
                            .accessibilityIdentifier("modelInspectRetry")
                            .uiProbe("modelInspectRetry")
                    }
                }
            }
            if let problem = slice.problem {
                Text(problem).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelSliceProblem")
            } else if model.confirmed, let why = slice.cannotSliceReason, model.action != .cancelSlicing {
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelCannotSlice")
            }
        }
    }

    // MARK: Printer

    private var printerCard: some View {
        Card(padding: 16) {
            HStack(spacing: 14) {
                if let p = model.printer {
                    PrinterPhotoOffMain(printer: p).frame(width: 46, height: 46)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text("PRINTER").font(.ppMicro).tracking(1).foregroundStyle(Theme.muted)
                    Text(model.printer?.name ?? "Choose a printer").font(.pp(.semibold, 17)).foregroundStyle(Theme.text)
                    if let id = model.state.printerId { PrinterNowLine(printerId: id) }
                }
                Spacer(minLength: 8)
                Button("Change", action: onChangePrinter)
                    .font(.ppBodyMedium).foregroundStyle(Theme.text)
                    .padding(.horizontal, 14).padding(.vertical, 8)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color(Theme.trackColour)))
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("modelChangePrinter")
            }
        }
        .uiProbe("modelPrinterCard")
    }

    // MARK: Colours

    private var coloursCard: some View {
        Card(padding: 16) {
            VStack(alignment: .leading, spacing: 10) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Colours").font(.pp(.semibold, 17)).foregroundStyle(Theme.text)
                    Spacer(minLength: 8)
                    if let p = model.printer {
                        if !model.nothingToConfirm {
                            Text(p.isOffline ? "\(PrinterShortName.of(p.name)) is not answering" : "read from the \(PrinterShortName.of(p.name)) just now")
                                .font(.ppCaption).foregroundStyle(p.isOffline ? Theme.danger : Theme.muted)
                        }
                    }
                }
                ForEach(Array(model.choices.enumerated()), id: \.offset) { i, c in
                    if i > 0 { Divider() }
                    colourRow(i, c)
                }
                if model.choices.isEmpty, model.modelLoad == .loading {
                    Text("Reading the model's colours…").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Divider()
                if let s = ModelPageLogic.reportSentence(printer: model.printer, loaded: model.loaded) {
                    Text(s + " Matching follows what the printer reports, not the model\u{2019}s colour order.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("modelReportSentence")
                }
                if let note = model.clearedNote {
                    Text(note).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("modelConfirmCleared")
                }
                if model.nothingToConfirm {
                    Text(ModelPageLogic.unreportedSentence(printer: model.printer,
                                                           sliceFor: ModelPageLogic.filamentName(model.slice.filament ?? "PLA")))
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("modelNothingToConfirm")
                } else {
                    confirmLine
                }
                if let why = model.confirmProblem, !model.nothingToConfirm {
                    Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("modelConfirmProblem")
                }
            }
        }
    }

    private func colourRow(_ i: Int, _ c: ModelPageState.ColourChoice) -> some View {
        let l = model.loadedFilament(c.slot)
        let warning = ModelPageLogic.mismatchWarning(c, loaded: model.loaded)
        return VStack(alignment: .leading, spacing: 6) {
            colourRowButton(i, c, l)
            if let warning {
                Text(warning).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelMismatch-\(i)")
            }
        }
    }

    private func colourRowButton(_ i: Int, _ c: ModelPageState.ColourChoice, _ l: ModelPageLogic.Loaded?) -> some View {
        Button { onChooseColour(i) } label: {
            HStack(spacing: 10) {
                FilamentDot(hex: c.colour, size: 34)
                VStack(alignment: .leading, spacing: 1) {
                    Text(c.colour == nil ? "Whole model" : (ModelPageLogic.colourName(c.colour) ?? "Colour \(i + 1)"))
                        .font(.pp(.semibold, 16)).foregroundStyle(Theme.text)
                    Text("Colour \(i + 1)").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                Spacer(minLength: 4)
                LineIcon(name: .chevron, size: 12, stroke: 2, color: Theme.muted)
                HStack(spacing: 8) {
                    FilamentDot(hex: l?.hex, size: 22)
                    Text(l?.label ?? "Choose").font(.pp(.semibold, 14)).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.75)
                }
                .padding(.horizontal, 10).padding(.vertical, 8)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.tintMint))
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("modelColour-\(i)")
    }

    @ViewBuilder private var confirmLine: some View {
        if model.confirmed, let at = model.state.confirmed?.at {
            HStack(spacing: 10) {
                LineIcon(name: .check, size: 18, stroke: 2.4, color: Theme.success)
                Text("You confirmed printer and colours at \(Format.clock(at))")
                    .font(.pp(.semibold, 14)).foregroundStyle(Theme.success).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 6)
                Button("Change") { model.unconfirm() }.font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
                    .accessibilityIdentifier("modelUnconfirm")
            }
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Theme.tintMint))
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("modelConfirmed")
            .uiProbe("modelConfirmed")
        } else {
            Button { model.confirm() } label: {
                Text(ModelPageLogic.confirmTitle(choices: model.choices, loaded: model.loaded)).lineLimit(1).minimumScaleFactor(0.8)
            }
            .ppPrimary()
            .accessibilityIdentifier("modelConfirm")
            .uiProbe("modelConfirm")
        }
    }

    // MARK: Settings

    private var searchBox: some View {
        Button { onSettings(.init(search: true)) } label: {
            HStack(spacing: 10) {
                LineIcon(name: .search, size: 18, stroke: 1.8, color: Theme.muted)
                Text("Search all \(slice.catalog?.total ?? 840) settings").font(.ppBody).foregroundStyle(Theme.muted)
                Spacer()
            }
            .padding(.horizontal, 14).frame(height: 46)
            .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Theme.surface))
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Theme.border, lineWidth: 1.5))
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("modelSearchSettings")
    }

    private var levelPicker: some View {
        HStack(spacing: 4) {
            ForEach([SettingsLevelFilter.simple, .advanced, .expert]) { level in
                Button { if level != .simple { onSettings(.init(level: level)) } } label: {
                    Text(level.title).font(.pp(level == .simple ? .semibold : .medium, 14))
                        .foregroundStyle(level == .simple ? Theme.text : Theme.muted)
                        .frame(maxWidth: .infinity).frame(height: 34)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(level == .simple ? Theme.surface : .clear))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("modelLevel-\(level.rawValue)")
            }
        }
        .padding(3)
        .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(Color(Theme.trackColour)))
    }

    /// The handful of settings a print is decided by, each opening its own editor. The one a failed slice named is marked.
    @ViewBuilder private var settingsRows: some View {
        let failedKey = Self.failedKey(slice)
        Card(padding: 16) {
            VStack(spacing: 0) {
                if let presets = slice.presets, !presets.hasNoProfiles {
                    NavigationLink {
                        PresetPickerView(title: "Preset", entries: presets.process, chosen: slice.process) { name in
                            Task { await slice.choose(process: name); model.settingsChanged() }
                        }
                    } label: { row("Preset", slice.process.map(Self.presetName) ?? "Choose", key: nil, failed: false) }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("modelPreset")
                }
                if let catalog = slice.catalog {
                    ForEach(Self.rows(catalog: catalog, overrides: slice.overrides), id: \.key) { r in
                        Divider()
                        Button { onSettings(.init(focusKey: r.key)) } label: {
                            row(r.key == failedKey ? "\(r.label) · \(Self.clashWords(slice))" : r.label, r.value, key: r.key,
                                failed: r.key == failedKey)
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("modelSetting-\(r.key)")
                    }
                } else if slice.stage == .checking || slice.presetsLoad == .loading {
                    HStack(spacing: 10) {
                        ProgressView().tint(Theme.mark)
                        Text("Asking your Mac for the settings…").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    .padding(.vertical, 10)
                }
            }
        }
    }

    private func row(_ label: String, _ value: String, key: String?, failed: Bool) -> some View {
        HStack {
            Text(label).font(.ppBody).foregroundStyle(failed ? Theme.danger : Theme.text).lineLimit(1).minimumScaleFactor(0.8)
            Spacer(minLength: 8)
            Text(value).font(.ppBodyMedium).foregroundStyle(Theme.text).lineLimit(1)
            LineIcon(name: .chevron, size: 11, stroke: 2, color: Theme.muted)
        }
        .padding(.vertical, 12)
        .padding(.horizontal, failed ? 8 : 0)
        .background(RoundedRectangle(cornerRadius: 12).fill(failed ? Color(Theme.dangerWashColour) : .clear))
        .contentShape(Rectangle())
        .uiProbe(failed ? "modelSettingFailed-\(key ?? "")" : "modelSettingRow")
    }

    struct Row: Equatable { var key: String; var label: String; var value: String }

    /// Plate and bed first (the 50° rule lives there), then the six settings a print is decided by.
    static func rows(catalog: SettingsCatalog, overrides: SlicerOverrides) -> [Row] {
        var out: [Row] = []
        if let plate = catalog.defs.first(where: { $0.key == "curr_bed_type" }), let v = catalog.current(plate, overrides) {
            let bed = ModelPageBed.temperature(catalog: catalog, overrides: overrides)
            out.append(Row(key: plate.key, label: "Plate and bed",
                           value: SettingText.display(plate, value: v) + (bed.map { " · \(SettingText.number($0))°" } ?? "")))
        }
        out += SettingsSummary.items(catalog: catalog, overrides: overrides).filter { $0.key != "nozzle_diameter" }
            .map { Row(key: $0.key, label: $0.label, value: $0.value) }
        return out
    }

    /// "0.20mm Standard @Snapmaker U1" -> "0.20mm Standard".
    static func presetName(_ s: String) -> String { s.components(separatedBy: " @").first ?? s }

    /// The setting a failed slice named, by its key (the slicer's own words matched to the settings list), or nil.
    static func failedKey(_ slice: SliceFlowModel) -> String? {
        guard case .failed(let e) = slice.stage, e.namesASetting, let schema = slice.schema, let said = e.recognised else { return nil }
        let words = said.split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "_") }).map(String.init)
        return words.first { schema.keys[$0] != nil }
    }

    static func clashWords(_ slice: SliceFlowModel) -> String { "the slicer refused this" }
}

/// The bed temperature a slice will use, from the plate type the settings name (Orca keeps one temperature per plate type).
enum ModelPageBed {
    static func key(forPlate plate: String?) -> String {
        let p = (plate ?? "").lowercased()
        if p.contains("cool") { return "cool_plate_temp" }
        if p.contains("engineering") { return "eng_plate_temp" }
        if p.contains("textured") { return "textured_plate_temp" }
        if p.contains("supertack") { return "supertack_plate_temp" }
        return "hot_plate_temp"
    }

    /// The HIGHER of the first-layer and other-layer bed temperatures is not the point: the 50° floor applies to every bed target,
    /// so this is the LOWER of the two (the one that would be refused). nil when the settings do not say.
    static func temperature(catalog: SettingsCatalog, overrides: SlicerOverrides) -> Double? {
        let plate = catalog.defs.first { $0.key == "curr_bed_type" }.flatMap { catalog.current($0, overrides) }
        let plateWord: String? = { if case .one(let s) = plate { return s }; if case .many(let a) = plate { return a.first }; return nil }()
        let k = key(forPlate: plateWord)
        let temps = [k, k + "_initial_layer"].compactMap { key -> Double? in
            guard let d = catalog.defs.first(where: { $0.key == key }), let v = catalog.current(d, overrides) else { return nil }
            switch v { case .one(let s): return Double(s); case .many(let a): return a.compactMap(Double.init).min() }
        }
        return temps.min()
    }
}

/// "Slicing for Snapmaker U1 · 41%" with its bar, while Orca works on the Mac (phone-15).
struct SlicingCard: View {
    let printer: String
    let percent: Double?
    let elapsed: Double?

    var body: some View {
        Card(padding: 16) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("Slicing for \(printer)").font(.pp(.semibold, 17)).foregroundStyle(Theme.text)
                    Spacer()
                    if let p = percent { Text("\(Int(p))%").font(.pp(.semibold, 17)).foregroundStyle(Theme.text) }
                }
                ThinProgress(progress: (percent ?? 0) / 100, tint: Theme.mark)
                Text(Self.line(percent: percent, elapsed: elapsed)).font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("modelSlicing")
        .uiProbe("modelSlicing")
    }

    static func line(percent: Double?, elapsed: Double?) -> String {
        let tail = "It runs on your Mac, so you can leave this screen."
        guard let p = percent, p >= 5, p < 100, let e = elapsed, e > 0 else { return "Starting on your Mac. " + tail }
        let left = Int((e * (100 - p) / p).rounded())
        let words = left < 60 ? "About \(max(left, 5)) s left." : "About \(Int((Double(left) / 60).rounded())) min left."
        return words + " " + tail
    }
}

/// "Slicing failed. Nothing was sent to the printer." with the hub's words and the setting it named (phone-16).
struct SliceFailedCard: View {
    @ObservedObject var model: ModelPageModel
    let error: SliceFailureDetail
    let onOpenSetting: (String) -> Void

    var body: some View {
        let key = SettingsStepView.failedKey(model.slice)
        VStack(alignment: .leading, spacing: 10) {
            Text("Slicing failed. Nothing was sent to the printer.").font(.pp(.bold, 17)).foregroundStyle(Theme.text)
                .fixedSize(horizontal: false, vertical: true)
            Text(error.message).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("modelSliceFailedMessage")
            if let name = SliceFailureView.settingNamed(in: error, schema: model.slice.schema) {
                Text("That is the setting called \u{201C}\(name)\u{201D}. Change it and slice again.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
            HStack(spacing: 10) {
                // Only when the slicer's words name a setting: a button that cannot open anything is not offered.
                if let key {
                    Button("Open that setting") { onOpenSetting(key) }
                        .ppPrimary()
                        .accessibilityIdentifier("modelOpenFailedSetting")
                }
                Button("Ask the chat") { AskAbout.post(.file(path: model.request.path, name: model.request.name)) }
                    .ppSecondary(tint: Theme.muted)
                    .accessibilityIdentifier("modelAskChat")
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface))
        .overlay(alignment: .leading) {
            UnevenRoundedRectangle(topLeadingRadius: Theme.cardRadius, bottomLeadingRadius: Theme.cardRadius, style: .continuous)
                .fill(Theme.danger).frame(width: 5)
        }
        .uiProbe("modelSliceFailed")
    }
}

// MARK: - Step 3: Preview (phone-09)

/// The layers (the ONE place line-type colours are allowed), the time, the filament, the bed, and the checks. A pass is a green
/// tick; only a real problem is drawn as one.
struct PreviewStepView: View {
    @ObservedObject var model: ModelPageModel
    @ObservedObject var slice: SliceFlowModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if slice.stage == .done, let id = slice.job?.id {
                LayerPreview(job: id, viewerHeight: 280)
                    .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                    .accessibilityElement(children: .contain)
                    .accessibilityIdentifier("modelLayers")
                    .uiProbe("modelLayers")
                metrics
                checks
            } else if case .slicing(let p) = model.sliceStatus {
                SlicingCard(printer: model.printerName, percent: p, elapsed: slice.job?.elapsed)
            } else {
                MessageCard(icon: .layers, title: "Nothing sliced yet",
                            message: model.confirmed ? "Press Slice below to see the layers, the time and the filament."
                                                     : "Confirm the printer and colours in Settings, then slice to see the layers here.")
                    .accessibilityIdentifier("modelPreviewEmpty")
            }
        }
    }

    private var result: SliceResult? { slice.job?.result }

    private var metrics: some View {
        Card(padding: 16) {
            HStack(alignment: .top) {
                metric(result?.predictedTimeS.map { Format.duration(TimeInterval($0)) } ?? "–", "print time")
                Spacer()
                ForEach(Array(PreviewGrams.split(total: result?.filamentG, perFilament: result?.gramsPerFilament, colours: model.choices.map(\.colour)).enumerated()), id: \.offset) { _, g in
                    metric(g.amount, g.label)
                    Spacer()
                }
                metric(bed.map { "\(SettingText.number($0))°" } ?? "–", "bed")
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("modelMetrics")
        .uiProbe("modelMetrics")
    }

    private var bed: Double? { slice.catalog.flatMap { ModelPageBed.temperature(catalog: $0, overrides: slice.overrides) } }

    private func metric(_ value: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value).font(.pp(.bold, 19)).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.7)
            Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    private var checks: some View {
        Card(padding: 16) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(PreviewChecks.lines(bed: bed, confirmed: model.confirmed,
                                                  sliceFor: model.nothingToConfirm ? model.slice.filament.map(ModelPageLogic.filamentName) : nil, colourCount: model.choices.count,
                                                  printer: model.printer.map { PrinterShortName.of($0.name) } ?? "printer",
                                                  warnings: slice.job?.allWarnings ?? []).enumerated()), id: \.offset) { i, c in
                    if i > 0 { Divider() }
                    HStack(alignment: .top, spacing: 14) {
                        LineIcon(name: c.ok ? .check : .alert, size: 18, stroke: 2.4, color: c.ok ? Theme.success : Theme.danger)
                            .padding(.top, 2)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(c.text).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            if let d = c.detail { Text(d).font(.ppCaption).foregroundStyle(Theme.muted) }
                        }
                    }
                    .padding(.vertical, 11)
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier(c.ok ? "modelCheckOk" : "modelCheckProblem")
                    .uiProbe(c.ok ? "modelCheckOk" : "modelCheckProblem")
                }
            }
        }
    }
}

/// The checks under the preview, in words. A pass is a green tick (change 11: a good result is not a warning).
enum PreviewChecks {
    struct Line: Equatable { var ok: Bool; var text: String; var detail: String? = nil }

    static func lines(bed: Double?, confirmed: Bool, sliceFor: String? = nil, colourCount: Int, printer: String, warnings: [String]) -> [Line] {
        var out: [Line] = []
        if let b = bed {
            out.append(b >= 50 ? Line(ok: true, text: "Bed is \(SettingText.number(b))°, above the 50° minimum")
                               : Line(ok: false, text: "Bed is only \(SettingText.number(b))°. It must be 50° or more, so this can't print.",
                                      detail: "Change Plate and bed in Settings, then slice again."))
        }
        if let sliceFor {
            out.append(Line(ok: true, text: "Sliced for \(sliceFor)",
                            detail: "The \(printer) doesn\u{2019}t say what is loaded. Load that before you print, in any colour."))
        } else if confirmed {
            let what = colourCount <= 1 ? "The colour is loaded" : (colourCount == 2 ? "Both colours are loaded" : "All \(colourCount) colours are loaded")
            out.append(Line(ok: true, text: "\(what) on the \(printer)"))
        } else {
            out.append(Line(ok: false, text: "The printer or its colours changed since you confirmed", detail: "Confirm them again in Settings."))
        }
        out += warnings.map { Line(ok: false, text: $0) }
        return out
    }
}

/// "96 g red · 22 g white": grams per colour from the slice's own per-filament line, matched to the model's colours in order.
/// When the slice did not say per filament (an older hub), or the counts differ, the total is shown once: never a made-up split.
enum PreviewGrams {
    struct Amount: Equatable { var amount: String; var label: String }
    static func split(total: Double?, perFilament: [Double]? = nil, colours: [String?]) -> [Amount] {
        func g(_ x: Double) -> String { "\(Int(x.rounded())) g" }
        if let per = perFilament, per.count == colours.count, per.count > 1 {
            return zip(per, colours).enumerated().map { i, pair in
                Amount(amount: g(pair.0), label: ModelPageLogic.colourName(pair.1)?.lowercased() ?? "colour \(i + 1)")
            }
        }
        guard let t = total ?? perFilament?.reduce(0, +) else { return [] }
        if colours.count == 1, let name = ModelPageLogic.colourName(colours[0]) { return [Amount(amount: g(t), label: name.lowercased())] }
        return [Amount(amount: g(t), label: "filament")]
    }
}

/// The printer's photo, decoded OFF the main thread. `PrinterThumb` decodes the bundled photo inside `body`, which cost the
/// model page's first switch to Settings about 0.3 s (measured by `testTheModelPageNeverStallsWhileItLoads`); here the frame is
/// drawn at once and the picture arrives when it is ready. The line-art glyph is drawn while it decodes, and for a printer with
/// no photo. A tap opens the photo full screen, as every printer photo does.
struct PrinterPhotoOffMain: View {
    let printer: Printer
    @State private var image: UIImage?

    var body: some View {
        Group {
            if let image {
                Image(uiImage: image).resizable().scaledToFit()
                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(Theme.border, lineWidth: 1))
                    .opensFullScreen(image: image, title: printer.name)
                    .accessibilityHidden(true)
            } else {
                PrinterIllustration(shape: printer.shape, tint: Theme.mark, lineWidth: 2)
            }
        }
        .task(id: printer.id) {
            guard let name = PrinterImageResolver.shared.resolve(printer)?.asset else { return }
            image = await Task.detached(priority: .userInitiated) {
                UIImage(named: name)?.preparingThumbnail(of: CGSize(width: 138, height: 138))
            }.value
        }
    }
}
