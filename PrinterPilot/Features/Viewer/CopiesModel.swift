import SwiftUI

// COPIES / FILL THE PLATE, on the file the customer is looking at.
//
// This is the control for it, and its rules are the user's own:
//
//  * Asking for copies RE-RENDERS THE PLATE and does nothing else. The hub lays the copies out inside the printer's own bed and
//    hands back the new plate; nothing is sliced here and nothing goes near a printer.
//  * Slicing stays the existing flow. A file the customer was shown PREPARED keeps its job id (the hub swaps the file the later
//    slice will use); any other file gets a NEW plate whose path is what "Slicer settings" is then opened on. Either way the
//    estimate is of every copy, because the slicer is simply given the plate with every copy on it.
//  * Asking for more than fit is not an error screen and not a silent smaller plate: the hub says how many do, in words, and the
//    control offers exactly that number.

/// The decisions that need no screen.
enum CopiesLogic {
    static let range = 1...400

    /// Can this source be copied at all? A job always can (the hub holds a 3MF for it). A path or phone file only if it is a model.
    static func supports(_ source: ModelSource) -> Bool {
        switch source {
        case .adaptJob: return true
        case .hubPath(let p, _): return isModel(p)
        case .localFile(let u): return isModel(u.path)
        }
    }

    static func isModel(_ path: String) -> Bool {
        let e = (path as NSString).pathExtension.lowercased()
        return e == "3mf" || e == "stl"
    }

    /// "1 copy", "9 copies".
    static func label(_ n: Int) -> String { n == 1 ? "1 copy" : "\(n) copies" }

    /// The words under the control. A refusal is shown as the hub wrote it; the offer ("Use 9") is separate.
    static func offer(maxFit: Int?, current: Int) -> Int? {
        guard let m = maxFit, m >= 1, m != current else { return nil }
        return m
    }
}

@MainActor
final class CopiesModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case working
        /// The hub said no, in words. `maxFit` is how many DO fit.
        case refused(String, maxFit: Int?)
        case failed(String)
    }

    /// What the stepper shows. Changes at once; the hub is asked a moment after the last tap.
    @Published private(set) var wanted = 1
    /// What is on the plate now.
    @Published private(set) var placed = 1
    /// The size the plate is written at, as a factor of the file's own (1 = as authored). Set by the size table.
    @Published private(set) var scale = 1.0
    @Published private(set) var phase: Phase = .idle
    /// The hub's own sentence about the layout ("Filled the plate: 9 copies fit... 8 mm between them").
    @Published private(set) var note: String?
    /// How many fit, once the hub has said.
    @Published private(set) var maxFit: Int?
    /// An older hub with no such route: the control hides itself rather than showing an error for something never offered.
    @Published private(set) var unavailable = false
    /// Bumped whenever the plate changed, so the viewer draws it again.
    @Published private(set) var revision = 0
    private var placedSource: ModelSource?

    let source: ModelSource
    var hubProvider: () -> HubAPI? = { nil }
    var printerProvider: () -> String? = { nil }
    /// Told the path of every new plate (a prepared file's settings are remembered by path and must follow it).
    var onPlate: ((String) -> Void)?
    private var generation = 0
    private var pending: Task<Void, Never>?
    private var basePath: String?
    private var lastWasFill = false
    var debounce: Duration = .milliseconds(450)

    init(source: ModelSource) { self.source = source }

    /// The file to show and to slice: the plate with the copies on it, or the original when there are none.
    var effective: ModelSource { placedSource ?? source }
    var isAvailable: Bool { CopiesLogic.supports(source) && !unavailable }
    /// A size other than the file's own is only asked of a file by path: a prepared job keeps the size it was prepared at.
    var canScale: Bool { if case .hubPath = source { return true }; return false }
    var offerCount: Int? {
        if case .refused(_, let m) = phase { return CopiesLogic.offer(maxFit: m, current: placed) }
        return nil
    }

    // MARK: asking

    /// The stepper moved. Waits for the taps to stop, so a run of "+" is one question, not nine.
    func setWanted(_ n: Int) {
        let n = min(max(n, CopiesLogic.range.lowerBound), CopiesLogic.range.upperBound)
        wanted = n
        if case .refused = phase { phase = .idle }
        pending?.cancel()
        let wait = debounce
        pending = Task { [weak self] in
            try? await Task.sleep(for: wait)
            guard !Task.isCancelled, let self else { return }
            await self.ask(count: n, fill: false)
        }
    }

    /// A row of the size table was tapped: this many copies at this size (a factor of the file's own). Asked at once, no debounce.
    func use(scale s: Double, count n: Int) {
        guard canScale else { return }
        let n = min(max(n, CopiesLogic.range.lowerBound), CopiesLogic.range.upperBound)
        wanted = n
        if case .refused = phase { phase = .idle }
        pending?.cancel()
        pending = Task { [weak self] in await self?.ask(count: n, fill: false, scale: s) }
    }

    /// Back to the file's own size, with the copies that are there or as many of them as fit. 64 copies at 50% do not fit at
    /// 100%: asking only for all 64 was refused and left the size at 50%, so the button did not do what it says.
    func resetScale() {
        guard canScale else { return }
        let n = max(placed, 1)
        wanted = n
        if case .refused = phase { phase = .idle }
        pending?.cancel()
        pending = Task { [weak self] in await self?.ask(count: n, fill: false, scale: 1, orAsManyAsFit: true) }
    }

    /// The file the size table counts from: the original, never a plate of copies made from it.
    var originalPath: String? { basePath ?? source.hubPathValue }

    /// "Fill the plate": as many as fit.
    func fill() {
        pending?.cancel()
        pending = Task { [weak self] in await self?.ask(count: nil, fill: true) }
    }

    /// The customer switched printers: a plate laid out for the old bed is not laid out for the new one, so ask again for the
    /// same thing (a prepared file is for one printer, so its plate does not change).
    func printerChanged() {
        if case .adaptJob = source { return }
        guard placed > 1 || scale != 1 else { return }
        let n = placed, wasFill = lastWasFill
        pending?.cancel()
        pending = Task { [weak self] in await self?.ask(count: wasFill ? nil : n, fill: wasFill) }
    }

    /// Take the number the hub said does fit.
    func useOffer() {
        guard let n = offerCount else { return }
        setWanted(n)
    }

    /// Runs the question now and waits for the answer (what the debounce and the buttons call; tests call it directly).
    func ask(count: Int?, fill: Bool, scale target: Double? = nil, orAsManyAsFit: Bool = false) async {
        generation += 1
        let mine = generation
        lastWasFill = fill
        let size = target ?? scale
        guard let hub = hubProvider() else { phase = .failed("Connect a hub in Settings first. The copies are laid out on your Mac."); return }
        phase = .working
        do {
            // One copy is the plate as it was. A prepared file is asked (the hub puts it back); anything else simply drops the copies.
            if !fill, count == 1, size == 1, case .hubPath = source { return settle(mine) { self.reset() } }
            if !fill, count == 1, size == 1, case .localFile = source { return settle(mine) { self.reset() } }
            let request = try await makeRequest(hub: hub, count: count, fill: fill, scale: size)
            let r = try await hub.addCopies(request)
            settle(mine) { self.apply(r, scale: size) }
        } catch let f as CopiesFailure {
            if orAsManyAsFit, mine == generation, !Task.isCancelled, let fits = f.maxFit, fits >= 1, let n = count, fits < n {
                await ask(count: fits, fill: false, scale: size)
                // Said only when that is what is now on the plate (not a failure, nor a newer question's answer).
                if generation == mine + 1, phase == .idle, placed == fits, scale == size {
                    note = "\(fits) \(fits == 1 ? "fits" : "fit") at \(SizeTableLogic.percent(size))."
                }
                return
            }
            settle(mine) {
                self.maxFit = f.maxFit ?? self.maxFit
                self.wanted = self.placed                    // the plate is still what it was
                self.phase = .refused(f.message, maxFit: f.maxFit)
            }
        } catch HubError.notFound {
            settle(mine) { self.unavailable = true; self.phase = .idle }
        } catch let f as FileToolsRoute.Failure {
            settle(mine) { self.wanted = self.placed; self.phase = .failed(f.message) }
        } catch {
            if HubError.isCancellation(error) { return }
            settle(mine) { self.wanted = self.placed; self.phase = .failed(HubStore.describe(error)) }
        }
    }

    /// The plate the hub made, taken as the current one: what the stepper shows, the file to draw, and the registry that lets a
    /// later slice of it know how many copies it holds.
    private func apply(_ r: CopiesResult, scale s: Double = 1) {
        scale = s
        placed = r.placed; wanted = r.placed; maxFit = r.maxFit ?? maxFit
        note = r.placed == 1 ? nil : r.headline
        phase = .idle
        if case .adaptJob = source {
            placedSource = nil          // the job keeps its id; the viewer re-reads it
            if let p = r.path { onPlate?(p) }
        } else if r.placed > 1 || s != 1, let p = r.path {
            placedSource = .hubPath(p, name: source.name)
            if let base = basePath ?? source.hubPathValue {
                CopiesPlates.record(plate: p, original: base, count: r.placed, printerId: printerProvider())
            }
            onPlate?(p)
        } else {
            placedSource = nil
        }
        revision += 1
    }

    /// A plate made somewhere else (the "How many fit" sheet's Prepare N) taken the way an ask made here would be.
    func adopt(count: Int, path: String?, original: String?, scale: Double = 1) {
        generation += 1
        if basePath == nil { basePath = original }
        apply(CopiesResult(placed: count, path: path), scale: scale)
    }

    private func reset() {
        placed = 1; wanted = 1; note = nil; phase = .idle; scale = 1
        if placedSource != nil { placedSource = nil; revision += 1 }
    }

    /// Only the newest question may change the screen: an answer to a question that has since been replaced is dropped.
    private func settle(_ mine: Int, _ apply: () -> Void) {
        guard mine == generation else { return }
        apply()
    }

    private func makeRequest(hub: HubAPI, count: Int?, fill: Bool, scale: Double = 1) async throws -> CopiesRequest {
        if case .adaptJob(let job, _) = source {
            return CopiesRequest(adaptJob: job, count: fill ? nil : count, fill: fill ? true : nil)
        }
        guard let printer = printerProvider() else {
            throw FileToolsRoute.Failure(message: "Choose which printer this is for first, so I know how big the plate is.")
        }
        // ALWAYS from the original, never from an earlier plate: asking again must not multiply the multiples.
        if basePath == nil { basePath = try await FileToolsRoute.slicePath(for: source, hub: hub).path }
        return CopiesRequest(path: basePath, printer: printer, count: fill ? nil : count, fill: fill ? true : nil,
                             scale: scale == 1 ? nil : scale)
    }
}

/// The control. Visible wherever the viewer is: a stepper, "Fill the plate", and under them one line that says what happened,
/// or why it could not.
struct CopiesControl: View {
    @ObservedObject var model: CopiesModel
    /// Opens the "Size vs. how many fit" sheet. nil hides the button (a prepared file keeps its size).
    var onSizeTable: (() -> Void)? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) { stepper; fillButton }
                VStack(alignment: .leading, spacing: 6) { stepper; fillButton }
            }
            if onSizeTable != nil || model.scale != 1 { sizeRow }
            status
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("copiesControl")
    }

    /// The size table button, and (once a size other than the file's own is in use) which size and the way back.
    private var sizeRow: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) { sizeButton; sizeNow }
            VStack(alignment: .leading, spacing: 6) { sizeButton; sizeNow }
        }
    }

    @ViewBuilder private var sizeButton: some View {
        if let onSizeTable {
            Button(action: onSizeTable) {
                Label("Size vs. how many fit", systemImage: "arrow.up.left.and.arrow.down.right").font(.ppCaptionSemi).lineLimit(1)
            }
            .ppSmall()
            .accessibilityIdentifier("copiesSizeTable")
            .uiProbe("copiesSizeTable")
        }
    }

    @ViewBuilder private var sizeNow: some View {
        if model.scale != 1 {
            HStack(spacing: 8) {
                Text("At \(SizeTableLogic.percent(model.scale)) size").font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("copiesScaleNow")
                Button { model.resetScale() } label: { Text("Back to 100%").font(.ppCaptionSemi) }
                    .ppSmall()
                    .disabled(model.phase == .working)
                    .accessibilityIdentifier("copiesScaleReset")
            }
        }
    }

    private var stepper: some View {
        Stepper(value: Binding(get: { model.wanted }, set: { model.setWanted($0) }), in: CopiesLogic.range) {
            Label(CopiesLogic.label(model.wanted), systemImage: "square.on.square")
                .font(.ppCaptionSemi).lineLimit(1).fixedSize()
        }
        .fixedSize()
        .padding(.horizontal, 12).padding(.vertical, 6)
        .glassEffect(.regular, in: .capsule)
        .accessibilityIdentifier("copiesStepper")
    }

    private var fillButton: some View {
        Button { model.fill() } label: {
            Label("Fill the plate", systemImage: "rectangle.grid.3x2").font(.ppCaptionSemi).lineLimit(1)
        }
        .ppSmall()
        .disabled(model.phase == .working)
        .accessibilityIdentifier("copiesFill")
    }

    @ViewBuilder private var status: some View {
        switch model.phase {
        case .idle:
            if let n = model.note { line(n, tint: Theme.muted, id: "copiesNote") }
        case .working:
            HStack(spacing: 6) {
                ProgressView().controlSize(.small).tint(Theme.mark)
                Text("Laying them out\u{2026}").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            .padding(.horizontal, 10).padding(.vertical, 6)
            .glassEffect(.regular, in: .rect(cornerRadius: 10))
            .accessibilityIdentifier("copiesWorking")
        case .refused(let why, _):
            VStack(alignment: .leading, spacing: 6) {
                line(why, tint: Theme.danger, id: "copiesRefused")
                if let n = model.offerCount {
                    Button { model.useOffer() } label: { Text("Use \(n)").font(.ppCaptionSemi) }
                        .ppSmall()
                        .accessibilityIdentifier("copiesUseMax")
                }
            }
        case .failed(let why):
            line(why, tint: Theme.danger, id: "copiesFailed")
        }
    }

    private func line(_ text: String, tint: Color, id: String) -> some View {
        Text(text).font(.ppCaption).foregroundStyle(Theme.text)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .glassEffect(.regular, in: .rect(cornerRadius: 10))
            .overlay(alignment: .leading) { Rectangle().fill(tint).frame(width: 3).clipShape(Capsule()).padding(.vertical, 4) }
            .accessibilityIdentifier(id)
    }
}
