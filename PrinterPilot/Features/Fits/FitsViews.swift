import SwiftUI

// HOW MANY FIT: the one-line summary, and the sheet it opens.
//
// EMBEDDING: `FitsSummaryView(path: p)` is the whole API for another screen. It asks the hub once per (file, printer set), draws
// nothing at all on an older hub or when no printer's plate is known, and does its own "Prepare N" hand-off into the Make flow.
// `allowsPrepare: false` is for a model that is NOT in the Library (a MakerWorld or Printables page): counts and plates only,
// no "Prepare N" (the licence question is asked by "Print this"), and the sheet says where to prepare copies instead.

struct FitsSummaryView: View {
    let source: ModelSource
    /// Anything that changes when the FILE changes (a modified date, a revision). It is part of what the answer is kept under.
    var version: String?
    /// Told when a "Prepare N" produced a new plate. Left nil, the new file opens in the Make flow ("Get it ready for a printer").
    var onPrepared: ((FitsPrepared) -> Void)?
    /// False for a model that is not in the Library: the sheet then shows counts and plates but no "Prepare N".
    var allowsPrepare = true
    /// One quiet line for a LIST ROW: no glass pill, no counting message, and nothing at all when the hub refused. Tapping it opens
    /// the same sheet. Its asks are paced (`FitsModel.throttled`) so a screen of rows does not make the Mac read every file at once.
    var compact = false
    /// The size the customer is looking at (1 = the file's own): the count is for THAT size, so the line never disagrees with the plate.
    var scale = 1.0

    @EnvironmentObject private var app: AppModel
    @EnvironmentObject private var store: HubStore
    @StateObject private var model = FitsModel()
    @State private var open = false
    @State private var pending: FitsPrepared?
    @State private var adapting: AdaptFlowModel?

    init(source: ModelSource, version: String? = nil, allowsPrepare: Bool = true, compact: Bool = false, scale: Double = 1,
         onPrepared: ((FitsPrepared) -> Void)? = nil) {
        self.source = source; self.version = version; self.onPrepared = onPrepared; self.allowsPrepare = allowsPrepare
        self.compact = compact; self.scale = scale
    }

    /// The one-line form: a model file on the hub, by path.
    init(path: String, name: String? = nil, version: String? = nil, allowsPrepare: Bool = true, compact: Bool = false,
         onPrepared: ((FitsPrepared) -> Void)? = nil) {
        self.init(source: .hubPath(path, name: name ?? (path as NSString).lastPathComponent), version: version,
                  allowsPrepare: allowsPrepare, compact: compact, onPrepared: onPrepared)
    }

    private var printerIds: [String] { store.printers.map(\.id) }
    private var taskKey: String {
        FitsModel.key(source: source, printerIds: printerIds, version: version, scale: scale) + (store.phase == .loading ? "|loading" : "")
    }

    var body: some View {
        // A zero-height carrier sits beside whatever is shown. A `.task` on a view that is EMPTY (every state but "ready") is not
        // run at all, so with nothing to draw the question would never be asked and nothing would ever appear.
        VStack(spacing: 0) {
            Color.clear.frame(height: 0)
            switch model.phase {
            case .asking where compact:
                EmptyView()
            case .asking:
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small).tint(Theme.mark)
                    Text("Counting how many fit\u{2026}").font(.ppCaption).foregroundStyle(Theme.muted)
                }
                .accessibilityIdentifier("fitsWorking")
            case .ready(let a) where FitsLogic.shows(a) && compact:
                Button { open = true } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "square.grid.3x3").font(.caption2).foregroundStyle(Theme.markStrong)
                        Text(a.headline).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.caption2).foregroundStyle(Theme.muted)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(a.headline)
                .accessibilityHint("Shows the plate for each printer")
                .accessibilityIdentifier("fitsSummaryCompact")
                .uiProbe("fitsSummaryCompact")
            case .ready(let a) where FitsLogic.shows(a):
                Button { open = true } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "square.grid.3x3").foregroundStyle(Theme.markStrong)
                        Text(a.headline).font(.ppCaptionSemi).foregroundStyle(Theme.text)
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.caption2).foregroundStyle(Theme.muted)
                    }
                    .padding(.horizontal, 12).padding(.vertical, 8)
                    .glassEffect(.regular, in: .rect(cornerRadius: 12))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(a.headline)
                .accessibilityHint("Shows the plate for each printer")
                .accessibilityIdentifier("fitsSummary")
                .uiProbe("fitsSummary")
            case .refused(let why) where !compact:
                Text(why).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("fitsRefused")
            default:
                EmptyView()
            }
        }
        .task(id: taskKey) {
            guard store.phase != .loading else { return }
            model.hubProvider = { [weak app] in app?.hub }
            await model.load(source: source, printerIds: printerIds, version: version, throttled: compact, scale: scale)
        }
        .sheet(isPresented: $open, onDismiss: handOff) {
            if let a = model.answer {
                FitsSheet(answer: a, source: source, allowsPrepare: allowsPrepare, hubProvider: { [weak app] in app?.hub }) { made in
                    pending = made
                    open = false
                }
            }
        }
        .sheet(item: $adapting) { flow in
            AdaptSheet(model: flow)
                .environmentObject(app).environmentObject(store).environmentObject(app.queue)
        }
    }

    /// The sheet is gone: now open the new plate, so two sheets are never fighting to appear.
    private func handOff() {
        guard let made = pending else { return }
        pending = nil
        if let onPrepared { onPrepared(made) }
        else if let flow = FitsPreparer.flow(for: made, hubProvider: { [weak app] in app?.hub }) { adapting = flow }
    }
}

/// "How many fit": one section per printer.
struct FitsSheet: View {
    let answer: FitsAnswer
    let source: ModelSource
    /// False: no "Prepare N" in any section, and a muted line says to use Print this (see `FitsSummaryView`).
    var allowsPrepare = true
    let hubProvider: () -> HubAPI?
    let onPrepared: (FitsPrepared) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(answer.headline).font(.ppBody).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("fitsSheetHeadline")
                    if !allowsPrepare {
                        Text(FitsLogic.useThisToPrepare).font(.ppCaption).foregroundStyle(Theme.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("fitsUsePrintThis")
                            .uiProbe("fitsUsePrintThis")
                    }
                    ForEach(FitsLogic.sections(answer)) { p in
                        FitsPrinterSection(printer: p, answer: answer, source: source, allowsPrepare: allowsPrepare,
                                           hubProvider: hubProvider, onPrepared: onPrepared)
                    }
                }
                .padding(Theme.pad)
            }
            .ppScreen()
            .navigationTitle("How many fit")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button(role: .close) { dismiss() }.accessibilityLabel("Close") }
            }
        }
        .presentationDetents([.large])
        .accessibilityIdentifier("fitsSheet")
    }
}

struct FitsPrinterSection: View {
    let printer: FitsPrinter
    let answer: FitsAnswer
    let source: ModelSource
    let allowsPrepare: Bool
    let hubProvider: () -> HubAPI?
    let onPrepared: (FitsPrepared) -> Void

    @State private var count: Int
    @State private var working = false
    @State private var problem: String?

    init(printer: FitsPrinter, answer: FitsAnswer, source: ModelSource, allowsPrepare: Bool = true,
         hubProvider: @escaping () -> HubAPI?, onPrepared: @escaping (FitsPrepared) -> Void) {
        self.printer = printer; self.answer = answer; self.source = source; self.allowsPrepare = allowsPrepare
        self.hubProvider = hubProvider; self.onPrepared = onPrepared
        _count = State(initialValue: max(printer.fits, 1))
    }

    var body: some View {
        Card(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Text(printer.name).font(.ppCaptionSemi).foregroundStyle(Theme.muted)
                if printer.bed == nil || printer.fits < 1 {
                    Text(printer.bed == nil ? "Plate size unknown" : "Fits 0").font(.ppTitle).foregroundStyle(Theme.text)
                    if let r = printer.reason {
                        Text(r).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("fitsReason-\(printer.printerId)")
                    }
                } else {
                    Text("Fits \(printer.fits)").font(.system(size: 34, weight: .bold, design: .rounded)).foregroundStyle(Theme.text)
                        .accessibilityIdentifier("fitsCount-\(printer.printerId)")
                        .uiProbe("fitsCount-\(printer.printerId)")
                    if let bed = printer.bed { plate(bed) }
                    estimate
                    if printer.long { longRow }
                    controls
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("fitsSection-\(printer.printerId)")
    }

    @ViewBuilder private func plate(_ bed: FitsBed) -> some View {
        PlatePreview(bed: bed, layout: printer.layout)
            .frame(maxWidth: .infinity)
            .accessibilityIdentifier("fitsPlate-\(printer.printerId)")
        HStack(spacing: 10) {
            Text("Front of the bed is at the bottom").font(.ppMicro).foregroundStyle(Theme.muted)
            Spacer(minLength: 0)
        }
        let names = Array(NSOrderedSet(array: bed.keptClear.map(\.what))) as? [String] ?? []
        if !names.isEmpty {
            HStack(alignment: .top, spacing: 6) {
                RoundedRectangle(cornerRadius: 2).fill(Theme.danger.opacity(0.28))
                    .overlay(RoundedRectangle(cornerRadius: 2).stroke(Theme.danger.opacity(0.6), lineWidth: 1))
                    .frame(width: 14, height: 10).padding(.top, 3)
                Text("Kept clear: " + names.joined(separator: ", ")).font(.ppCaption).foregroundStyle(Theme.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityIdentifier("fitsKeptClear-\(printer.printerId)")
        }
    }

    @ViewBuilder private var estimate: some View {
        if let line = FitsLogic.estimateLine(printer, count: count, allowsPrepare: allowsPrepare) {
            Text(line).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("fitsEstimate-\(printer.printerId)")
        } else if let note = FitsLogic.noEstimateLine(printer, answer: answer, allowsPrepare: allowsPrepare) {
            Text(note).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("fitsEstimateNote-\(printer.printerId)")
                // The probe says what the line SAYS, so a test can tell a note that points at a Prepare button from one that does not.
                .uiProbe(FitsLogic.pointsAtPrepare(note) ? "fitsEstimateNotePointsAtPrepare-\(printer.printerId)" : "fitsEstimateNote-\(printer.printerId)")
        }
    }

    private var longRow: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.danger).font(.caption)
            VStack(alignment: .leading, spacing: 6) {
                Text(printer.whyLong).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                if let s = printer.suggest, s >= 1, s != count {
                    Button { count = FitsLogic.clamp(s, printer) } label: { Text("Use \(s)").font(.ppCaptionSemi) }
                        .ppSmall()
                        .accessibilityIdentifier("fitsUseSuggest-\(printer.printerId)")
                }
            }
            Spacer(minLength: 0)
        }
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 12).fill(Theme.danger.opacity(0.10)))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("fitsLong-\(printer.printerId)")
    }

    @ViewBuilder private var controls: some View {
        if let range = FitsLogic.range(printer) {
            Stepper(value: $count, in: range) {
                Text(CopiesLogic.label(count)).font(.ppCaptionSemi).foregroundStyle(Theme.text)
            }
            .accessibilityIdentifier("fitsStepper-\(printer.printerId)")
            if let problem {
                Text(problem).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("fitsProblem-\(printer.printerId)")
            }
            if FitsLogic.offersPrepare(allowsPrepare: allowsPrepare, printer: printer) {
                Button(working ? "Laying them out\u{2026}" : FitsLogic.prepareTitle(count: count, printer: printer)) { prepare() }
                    .ppPrimary()
                    .disabled(working)
                    .accessibilityIdentifier("fitsPrepare-\(printer.printerId)")
                    .uiProbe("fitsPrepare-\(printer.printerId)")
            }
        }
    }

    private func prepare() {
        guard let hub = hubProvider() else { problem = "Connect a hub in Settings first."; return }
        working = true; problem = nil
        let n = count
        Task {
            defer { working = false }
            do {
                let made = try await FitsPreparer.prepare(source: source, printerId: printer.printerId, count: n, hub: hub)
                onPrepared(made)
            } catch let f as FitsPreparer.Failure {
                problem = f.message
            } catch {
                if HubError.isCancellation(error) { return }
                problem = HubStore.describe(error)
            }
        }
    }
}
