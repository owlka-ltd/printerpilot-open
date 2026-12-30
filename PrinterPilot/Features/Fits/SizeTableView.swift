import SwiftUI

// SIZE VS HOW MANY FIT: the sheet. A printer drop-down, a one-line insight, and one row per size: size, how many fit, the time and
// weight of the full plate, and per piece. Sizes where the count jumps are marked ("90%: 9 fit (+4)"). Tapping a row puts that
// size and count in the viewer; "Prepare N at X%" writes that plate.

struct SizeTableSheet: View {
    @ObservedObject var model: SizeTableModel
    /// Tapping a row: set the viewer to this size and this many copies.
    var onUse: (Double, Int) -> Void
    /// "Prepare N at X%": nil when the model is not one the Library holds.
    var onPrepare: ((FitsPrepared) -> Void)?
    let hubProvider: () -> HubAPI?
    let source: ModelSource

    @Environment(\.dismiss) private var dismiss
    @State private var working = false
    @State private var prepareProblem: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    printerPicker
                    if let h = model.headline {
                        Text(h).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("sizeInsight")
                            .uiProbe("sizeInsight")
                    }
                    sweetSpots
                    if let p = model.problem {
                        Text(p).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("sizeProblem")
                    } else {
                        table
                    }
                    estimateStatus
                    footnote
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .safeAreaInset(edge: .bottom) { if let r = selectedRow { prepareBar(r) } }
            .navigationTitle("Size vs. how many fit")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") }
            }
        }
        .presentationDetents([.large])
        .task { model.hubProvider = hubProvider; model.start() }
        .onDisappear { model.stop() }
    }

    // MARK: pieces

    private var printerPicker: some View {
        HStack(spacing: 8) {
            Text("Printer").font(.ppCaptionSemi).foregroundStyle(Theme.muted)
            Picker("Printer", selection: Binding(get: { model.printerId }, set: { model.choose($0) })) {
                ForEach(model.printers) { Text($0.name).tag($0.id) }
            }
            .pickerStyle(.menu).tint(Theme.mark)
            .accessibilityIdentifier("sizePrinterPicker")
            Spacer(minLength: 0)
            if model.counting { ProgressView().controlSize(.small).tint(Theme.mark).accessibilityIdentifier("sizeCounting") }
        }
    }

    /// "90%: 9 fit (+4)" chips for the sizes where the count jumps.
    @ViewBuilder private var sweetSpots: some View {
        let spots = model.rows.filter(\.isSweetSpot)
        if !spots.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(spots) { r in
                        Button { choose(r) } label: {
                            Text(SizeTableLogic.sweetSpotLabel(r)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                                .padding(.horizontal, 12).padding(.vertical, 7)
                                .background(Capsule().fill(Theme.tintMark))
                                .overlay(Capsule().stroke(Theme.mark, lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("sizeSweet-\(Int((r.scale * 100).rounded()))")
                    }
                }
            }
            .accessibilityIdentifier("sizeSweetSpots")
        }
    }

    private var table: some View {
        VStack(spacing: 0) {
            header
            Divider().overlay(Theme.border)
            ForEach(model.rows) { r in
                rowView(r)
                    .onTapGesture { choose(r) }
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(rowSpeech(r))
                    .accessibilityAddTraits(.isButton)
                    .accessibilityAction { choose(r) }
                    .accessibilityIdentifier("sizeRow-\(Int((r.scale * 100).rounded()))")
                Divider().overlay(Theme.border.opacity(0.5))
            }
            if model.rows.isEmpty && model.counting {
                Text("Counting\u{2026}").font(.ppCaption).foregroundStyle(Theme.muted).padding(.vertical, 18)
            }
        }
        .padding(.horizontal, 10)
        .background(RoundedRectangle(cornerRadius: 16).fill(Theme.surface))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("sizeTable")
    }

    private var header: some View {
        HStack(spacing: 6) {
            col("Size", width: 66, align: .leading)
            col("On plate", width: 64, align: .leading)
            col("Plate", width: nil, align: .trailing)
            col("Each", width: 74, align: .trailing)
        }
        .padding(.vertical, 8)
    }

    private func col(_ t: String, width: CGFloat?, align: Alignment) -> some View {
        Text(t).font(.ppMicro).foregroundStyle(Theme.muted)
            .frame(width: width, alignment: align).frame(maxWidth: width == nil ? .infinity : nil, alignment: align)
    }

    private func rowView(_ r: SizeTableLogic.Row) -> some View {
        HStack(alignment: .center, spacing: 6) {
            VStack(alignment: .leading, spacing: 1) {
                Text(SizeTableLogic.percent(r.scale)).font(.ppBodyMedium).foregroundStyle(Theme.text)
                Text(SizeTableLogic.mm(r.largestMm)).font(.ppMicro).foregroundStyle(Theme.muted)
            }
            .frame(width: 66, alignment: .leading)
            HStack(spacing: 4) {
                Text("\(r.fits)").font(.ppBodyMedium).foregroundStyle(r.fits == 0 ? Theme.danger : Theme.text)
                if let d = r.delta, d != 0 {
                    Text(SizeTableLogic.deltaLabel(d)).font(.ppMicro).foregroundStyle(d > 0 ? Theme.success : Theme.muted)
                }
            }
            .frame(width: 64, alignment: .leading)
            VStack(alignment: .trailing, spacing: 1) {
                Text(r.fits == 0 ? "\u{2013}" : SizeTableLogic.duration(r.plateSeconds)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                Text(r.fits == 0 ? "" : SizeTableLogic.grams(r.plateGrams)).font(.ppMicro).foregroundStyle(Theme.muted)
            }
            .frame(maxWidth: .infinity, alignment: .trailing)
            VStack(alignment: .trailing, spacing: 1) {
                Text(SizeTableLogic.duration(r.perPieceSeconds)).font(.ppMicro).foregroundStyle(Theme.muted)
                Text(SizeTableLogic.grams(r.perPieceGrams)).font(.ppMicro).foregroundStyle(Theme.muted)
            }
            .frame(width: 74, alignment: .trailing)
        }
        .padding(.vertical, 8).padding(.horizontal, 4)
        .background(rowBackground(r))
        .contentShape(Rectangle())
    }

    @ViewBuilder private func rowBackground(_ r: SizeTableLogic.Row) -> some View {
        if model.selected.map({ abs($0 - r.scale) < 1e-6 }) == true {
            RoundedRectangle(cornerRadius: 8).fill(Theme.accentSoft.opacity(0.55))
        } else if r.isCurrent {
            RoundedRectangle(cornerRadius: 8).fill(Theme.tintMark)
        } else if r.isSweetSpot {
            RoundedRectangle(cornerRadius: 8).fill(Theme.tintMint)
        } else {
            Color.clear
        }
    }

    @ViewBuilder private var estimateStatus: some View {
        switch model.estimateState {
        case .working:
            HStack(spacing: 6) {
                ProgressView().controlSize(.small).tint(Theme.mark)
                Text("Working out time and weight with the slicer\u{2026}").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .accessibilityIdentifier("sizeEstimateWorking")
        case .unavailable(let why):
            Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("sizeEstimateUnavailable")
        default:
            EmptyView()
        }
    }

    @ViewBuilder private var footnote: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let n = SizeTableLogic.basisNote(model.rows) {
                Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sizeBasis")
            }
            if let a = model.accuracy {
                Text(a).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sizeAccuracy")
            }
            Text("Counts use the same layout as Fill the plate: copies may turn, and the printer's kept-clear areas are respected.")
                .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: choosing

    private var selectedRow: SizeTableLogic.Row? {
        guard let s = model.selected else { return nil }
        return model.rows.first { abs($0.scale - s) < 1e-6 && $0.fits >= 1 }
    }

    private func choose(_ r: SizeTableLogic.Row) {
        guard r.fits >= 1 else { return }
        model.selected = r.scale
        prepareProblem = nil
        onUse(r.scale, r.fits)
    }

    private func rowSpeech(_ r: SizeTableLogic.Row) -> String {
        var s = "\(SizeTableLogic.percent(r.scale)), \(SizeTableLogic.mm(r.largestMm)), \(r.fits) fit"
        if let d = r.delta, d != 0 { s += ", \(d > 0 ? "plus" : "minus") \(abs(d))" }
        if r.isCurrent { s += ", current size" }
        return s
    }

    @ViewBuilder private func prepareBar(_ r: SizeTableLogic.Row) -> some View {
        VStack(spacing: 6) {
            if let p = prepareProblem {
                Text(p).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sizePrepareProblem")
            }
            HStack(spacing: 10) {
                Text("Showing \(r.fits) at \(SizeTableLogic.percent(r.scale)) in the viewer").font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if onPrepare != nil {
                    Button(working ? "Laying them out\u{2026}" : "Prepare \(r.fits) at \(SizeTableLogic.percent(r.scale))") { prepare(r) }
                        .ppPrimary().disabled(working)
                        .accessibilityIdentifier("sizePrepare")
                        .uiProbe("sizePrepare")
                } else {
                    Button("Done") { dismiss() }.ppPrimary().accessibilityIdentifier("sizeDone")
                }
            }
        }
        .padding(.horizontal, Theme.pad).padding(.vertical, 10)
        .background(.ultraThinMaterial)
    }

    private func prepare(_ r: SizeTableLogic.Row) {
        working = true; prepareProblem = nil
        let printerId = model.printerId
        Task {
            defer { working = false }
            prepareProblem = await SizeTablePrepare.run(source: source, printerId: printerId, count: r.fits, scale: r.scale,
                                                        hub: hubProvider(), onPrepare: onPrepare, close: { dismiss() })
        }
    }
}

/// "Prepare N at X%", outside the view so both endings can be tested: it closes the table once the plate is written, and keeps
/// the table open with the reason when it is not.
enum SizeTablePrepare {
    /// The sentence to show under the button; nil when there is nothing to say (done, or the request was cancelled).
    @MainActor static func run(source: ModelSource, printerId: String, count: Int, scale: Double, hub: HubAPI?,
                               onPrepare: ((FitsPrepared) -> Void)?, close: () -> Void) async -> String? {
        guard let hub else { return "Connect a hub in Settings first." }
        do {
            let made = try await FitsPreparer.prepare(source: source, printerId: printerId, count: count, hub: hub, scale: scale)
            onPrepare?(made)
            // The user asked for this plate: close the table so it is seen. The tapped row had already drawn it in the viewer,
            // so without this the button did its work and nothing on screen changed.
            close()
            return nil
        } catch let f as FitsPreparer.Failure {
            return f.message
        } catch {
            if HubError.isCancellation(error) { return nil }
            return HubStore.describe(error)
        }
    }
}
