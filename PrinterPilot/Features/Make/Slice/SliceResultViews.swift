import SwiftUI

// MARK: - 3. The result

/// How a slice's numbers read. Pure, so a test can pin the wording.
enum SliceResultText {
    static func time(_ s: Int?) -> String { s.map { Format.duration(TimeInterval($0)) } ?? "Unknown" }
    static func grams(_ g: Double?) -> String { g.map { String(format: "%.1f g", $0) } ?? "Unknown" }
    static func metres(_ mm: Double?) -> String? { mm.map { String(format: "%.1f m", $0 / 1000) } }
    static func height(_ mm: Double?) -> String { mm.map { "\(SettingText.number(($0 * 10).rounded() / 10)) mm" } ?? "Unknown" }
    static func cost(_ c: Double?) -> String? { c.flatMap { $0 > 0 ? String(format: "%.2f", $0) : nil } }

    /// "+10m", "-2.1 g": what the changes did, signed.
    static func signedTime(_ d: Double?) -> String? {
        guard let d, d != 0 else { return nil }
        return (d > 0 ? "+" : "-") + Format.duration(abs(d))
    }
    static func signedGrams(_ d: Double?) -> String? {
        guard let d, abs(d) >= 0.05 else { return nil }
        return String(format: "%+.1f g", d)
    }

    /// An override Orca did not apply, in a sentence: what was asked for and what Orca used instead.
    ///
    /// `key` is needed only to withhold a printer's address or credential, which is never put on screen even
    /// here -- this sentence rendered the RAW value and consulted no `SettingDef` at all.
    static func notApplied(key: String, label: String, requested: SettingValue?, resolved: SettingValue?) -> String {
        if SettingDef.hidesValue(key: key) {
            return "Orca did not use your change to \(label). Its value isn't shown here because it is a "
                 + "printer connection detail."
        }
        return "Orca did not use your change to \(label): you asked for \(requested?.plainText ?? "a new value") and it used \(resolved?.plainText ?? "its own value")."
    }
}

struct SliceResultView: View {
    @ObservedObject var model: SliceFlowModel
    @State private var showChanges = false
    @State private var showLayers = false

    private var result: SliceResult? { model.job?.result }
    private var def: (String) -> SettingDef? { { model.schema?.keys[$0] } }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(model.job?.state == .doneWithViolations ? "Sliced, with a warning" : "Sliced for \(model.printer?.name ?? "your printer")")
                        .font(.ppHeadline).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("sliceDoneTitle")
                    Text(model.modelName).font(.ppCaption).foregroundStyle(Theme.muted)
                }
            }
            SliceAskedCard(model: model)
            if let mix = model.job?.mix { SliceMixResultCard(report: mix) }
            metrics
            longPlateRow
            SettingsSummaryLinks(model: model, title: model.queueAdd == .added ? "Queued with these settings" : "Settings used",
                                 sliced: model.job?.overrides)
            warnings
            if let plan = model.plan { planCard(plan) }
            else if let note = model.planNote {
                Text("Couldn't show what your changes did: \(note)").font(.ppCaption).foregroundStyle(Theme.muted)
                    .accessibilityIdentifier("slicePlanNote")
            }
            LoadedSpoolsRow(printerId: model.printerId)
            queueSection
            Button("Change settings and slice again") { model.again() }
                .ppSecondary()
                .accessibilityIdentifier("sliceAgainButton")
            // The Preview every slicer opens on after a slice: the plate, the print up to a chosen layer, a layer slider
            // and the line-type legend. Read-only. (This used to say the preview "isn't available from your Mac yet".)
            if let id = model.job?.id {
                Button { showLayers = true } label: { Label("See the layers", systemImage: "square.3.layers.3d") }
                    .ppSecondary()
                    .accessibilityIdentifier("sliceLayersButton")
                    .sheet(isPresented: $showLayers, onDismiss: {
                        // Done AND a swipe down both end here, so the loaded layers are always dropped.
                        LayerPreviewModel.forget(job: id, path: nil)
                    }) { LayerPreviewSheet(job: id, name: model.modelName) }
            }
        }
        // `.contain`, or the root's identifier is stamped over every child that has none of its own (the Add to queue
        // button read "sliceDone" to a test, and would to anything else that finds controls by name).
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sliceDone")
    }

    private var metrics: some View {
        let r = result
        let tiles: [(String, String, String)] = [
            ("time", "Print time", SliceResultText.time(r?.predictedTimeS)),
            ("filament", "Filament", [SliceResultText.grams(r?.filamentG), SliceResultText.metres(r?.filamentMm)].compactMap { $0 }.joined(separator: " · ")),
            ("layers", "Layers", r?.layerCount.map(String.init) ?? "Unknown"),
            ("height", "Height", SliceResultText.height(r?.objectHeightMm)),
        ] + (SliceResultText.cost(r?.filamentCost).map { [("cost", "Material cost", $0)] } ?? [])
        return LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
            ForEach(tiles, id: \.0) { id, label, value in
                Card(padding: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
                        Text(value).font(.ppHeadline).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("sliceMetric-\(id)")
            }
        }
    }

    /// A plate of copies that came out over a day or one reel: the numbers, and the largest count that stays under both.
    @ViewBuilder private var longPlateRow: some View {
        if let long = model.longPlate {
            Card(padding: 12, fill: Theme.tintMark) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(long.sentence).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("sliceLongPlateText")
                    if let p = model.reduceProblem {
                        Text(p).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    }
                    Button { Task { await model.useCopies(long.suggested) } } label: {
                        Text(model.reducing ? "Laying them out\u{2026}" : long.buttonTitle).font(.ppCaptionSemi)
                    }
                    .ppSmall()
                    .disabled(model.reducing)
                    .accessibilityIdentifier("sliceLongPlateUse")
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("sliceLongPlate")
        }
    }

    /// Everything the hub flagged, and every change Orca did not take, each in a sentence.
    @ViewBuilder private var warnings: some View {
        let lines = Self.warningLines(job: model.job, label: { model.schema?.keys[$0]?.title ?? $0 })
        if !lines.isEmpty {
            Card(padding: 12, fill: Theme.tintMark) {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(lines.enumerated()), id: \.offset) { _, l in
                        Text(l).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("sliceWarnings")
        }
    }

    static func warningLines(job: SlicerJob?, label: (String) -> String) -> [String] {
        var out: [String] = []
        if job?.state == .doneWithViolations { out.append(job?.message ?? "A locked setting was changed.") }
        // A multi-plate project: Orca slices every plate and the hub reports the first plate's G-code. Said, not hidden,
        // because the queue gets that one file and the customer may have expected all of them.
        if let n = job?.result?.plateCount, n > 1 {
            out.append("This file has \(n) plates. Orca sliced all of them, and the first plate is what goes to the queue.")
        }
        for w in (job?.warnings ?? []) + (job?.result?.warnings ?? []) where !out.contains(w) { out.append(w) }
        for (k, e) in (job?.result?.overrideEffects ?? [:]).sorted(by: { $0.key < $1.key }) where !e.applied {
            let s = SliceResultText.notApplied(key: k, label: label(k), requested: e.requested, resolved: e.resolved)
            if !out.contains(s) { out.append(s) }
        }
        return out
    }

    private func planCard(_ plan: SlicePlan) -> some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text("What your changes did").font(.ppHeadline).foregroundStyle(Theme.text)
                let parts = [SliceResultText.signedTime(plan.time.delta).map { "Print time \($0)" },
                             SliceResultText.signedGrams(plan.grams.delta).map { "Filament \($0)" }].compactMap { $0 }
                Text(parts.isEmpty ? "No change to print time or filament." : parts.joined(separator: " · "))
                    .font(.ppBody).foregroundStyle(Theme.text).accessibilityIdentifier("slicePlanDeltas")
                ForEach(plan.risks) { r in
                    Text(r.message).font(.ppCaption).foregroundStyle(Theme.warning).fixedSize(horizontal: false, vertical: true)
                }
                .accessibilityIdentifier("slicePlanRisks")
                DisclosureGroup(isExpanded: $showChanges) {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(plan.changes) { c in
                            VStack(alignment: .leading, spacing: 1) {
                                Text(c.label).font(.ppBodyMedium).foregroundStyle(Theme.text)
                                Text("\(shown(c.key, c.old)) → \(shown(c.key, c.new))")
                                    .font(.ppCaption).foregroundStyle(Theme.muted)
                            }
                            .accessibilityElement(children: .combine)
                            .accessibilityIdentifier("slicePlanChange-\(c.key)")
                        }
                    }
                    .padding(.top, 6)
                } label: {
                    Text("\(plan.changes.count) setting\(plan.changes.count == 1 ? "" : "s") changed")
                        .font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                }
                .accessibilityIdentifier("slicePlanChanges")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("slicePlan")
    }

    private func shown(_ key: String, _ v: SettingValue?) -> String {
        guard let v else { return "not set" }
        if let d = model.schema?.keys[key] { return SettingText.display(d, value: v) }
        // No definition for this key, so the def-based rule cannot be used -- but the fallback printed the
        // raw value, so the key-only rule has to be applied here too.
        if SettingDef.hidesValue(key: key) { return SettingText.withheld }
        return v.plainText
    }

    @ViewBuilder private var queueSection: some View {
        switch model.queueAdd {
        case .added:
            Card(padding: 14, fill: Theme.tintMint) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Added to your queue").font(.ppHeadline).foregroundStyle(Theme.text)
                    Text("Open the Queue tab to start it when the printer is free. Nothing prints until you say so.")
                        .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("sliceQueued")
        default:
            if result?.gcodePath == nil {
                Text("Orca did not report where it saved the G-code, so it cannot be added to the queue.")
                    .font(.ppCaption).foregroundStyle(Theme.danger).accessibilityIdentifier("sliceNoGcode")
            } else {
                Button(model.queueAdd == .adding ? "Adding…" : "Add to queue") { Task { await model.addToQueue() } }
                    .ppPrimary()
                    .disabled(model.queueAdd == .adding)
                    .accessibilityIdentifier("sliceAddToQueue")
                if case .failed(let why) = model.queueAdd {
                    Text(why).font(.ppCaptionSemi).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("sliceQueueProblem")
                }
            }
        }
    }
}

// MARK: - 4. When Orca fails: exactly what it said

struct SliceFailureView: View {
    @ObservedObject var model: SliceFlowModel
    let error: SliceFailureDetail
    @State private var showRaw = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Card(padding: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("This didn't slice").font(.ppHeadline).foregroundStyle(Theme.danger)
                        .accessibilityIdentifier("sliceFailedTitle")
                    // The hub's own sentence. It is the runner's typed reason; the app adds nothing to it.
                    Text(error.message).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("sliceFailedMessage")
                    if let said = error.recognised, !said.isEmpty {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Orca said").font(.ppCaption).foregroundStyle(Theme.muted)
                            Text(said).font(.system(.footnote, design: .monospaced)).foregroundStyle(Theme.text)
                                .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityIdentifier("sliceFailedSaid")
                    }
                    if let name = Self.settingNamed(in: error, schema: model.schema) {
                        Text("That is the setting called \u{201C}\(name)\u{201D}.").font(.ppCaption).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("sliceFailedSetting")
                    }
                }
            }
            if error.hasRawOutput || error.exitCode != nil {
                DisclosureGroup(isExpanded: $showRaw) {
                    VStack(alignment: .leading, spacing: 10) {
                        if let c = error.exitCode { raw("Exit code", String(c)) }
                        raw("Standard output", error.stdout)
                        raw("Errors", error.stderr)
                        raw("Log", error.log)
                    }
                    .padding(.top, 6)
                } label: {
                    Text("Everything Orca printed").font(.ppCaptionSemi).foregroundStyle(Theme.markStrong)
                }
                .accessibilityIdentifier("sliceFailedRaw")
            }
            Button("Change settings and try again") { model.again() }
                .ppPrimary()
                .accessibilityIdentifier("sliceAgainButton")
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sliceFailed")
    }

    @ViewBuilder private func raw(_ title: String, _ text: String) -> some View {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.ppCaption).foregroundStyle(Theme.muted)
                // The hub keeps the TAIL of each stream (the useful end). Say when the app trims further, never silently.
                let clipped = t.count > Self.maxShown
                Text(clipped ? String(t.suffix(Self.maxShown)) : t)
                    .font(.system(.caption2, design: .monospaced)).foregroundStyle(Theme.text)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                if clipped { Text("Showing the last \(Self.maxShown) characters.").font(.ppCaption).foregroundStyle(Theme.muted) }
            }
        }
    }

    static let maxShown = 6_000

    /// When Orca refuses a value it names the setting ("layer_height: invalid value -1.000000"). If a setting the
    /// schema knows is named in the text Orca printed, say what it is called on screen. Reads Orca's words only.
    static func settingNamed(in e: SliceFailureDetail, schema: SlicerSchema?) -> String? {
        guard e.namesASetting, let schema, let said = e.recognised else { return nil }
        let words = said.split(whereSeparator: { !($0.isLetter || $0.isNumber || $0 == "_") }).map(String.init)
        guard let key = words.first(where: { schema.keys[$0] != nil }) else { return nil }
        return schema.keys[key]?.title
    }
}
