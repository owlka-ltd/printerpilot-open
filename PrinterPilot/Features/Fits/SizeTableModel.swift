import SwiftUI

// SIZE VS HOW MANY FIT: asking the hub, progressively.
//
// The counts are fast and arrive a few sizes at a time, current size first, so the table fills from the middle out. The time and
// weight are a background slice on the Mac: they are asked for at once (the hub answers with whatever it already knows), then asked
// again every few seconds until the hub says done or failed. Changing printer, or closing the sheet, throws away what is in flight.

@MainActor
final class SizeTableModel: ObservableObject, Identifiable {
    enum EstimateState: Equatable {
        case idle
        case working
        case done
        /// The slicer could not give numbers (or the hub is older): the counts stand alone, with this said in words.
        case unavailable(String)
    }

    struct PrinterChoice: Equatable, Identifiable { var id: String; var name: String }

    let path: String
    let name: String
    let currentScale: Double
    let printers: [PrinterChoice]

    @Published var printerId: String
    @Published private(set) var counts: [SizeTableRow] = []
    @Published private(set) var estimates: [SizeEstimateRow] = []
    @Published private(set) var insight: String?
    @Published private(set) var accuracy: String?
    @Published private(set) var counting = false
    @Published private(set) var estimateState: EstimateState = .idle
    @Published private(set) var problem: String?
    /// The row the customer last tapped (its size), if any.
    @Published var selected: Double?

    var hubProvider: () -> HubAPI? = { nil }
    /// How long between asks while the slice runs, and how many asks before giving up (about three minutes at the default).
    var pollEvery: Duration = .seconds(3)
    var maxPolls = 60
    /// A dropped connection is asked again (a read the hub caches costs nothing to repeat): twice, after this long. The Make list
    /// asks the hub about every file at once, and a hub that busy has been seen to close a connection that was waiting its turn.
    var retryEvery: Duration = .seconds(2)
    private var run = 0
    private var task: Task<Void, Never>?

    init(path: String, name: String, currentScale: Double, printers: [PrinterChoice], printerId: String) {
        self.path = path; self.name = name; self.currentScale = currentScale; self.printers = printers
        self.printerId = printers.contains { $0.id == printerId } ? printerId : (printers.first?.id ?? printerId)
    }

    var scales: [Double] { SizeTableLogic.steps(current: currentScale) }
    var rows: [SizeTableLogic.Row] { SizeTableLogic.rows(counts: counts, estimate: estimates, current: currentScale) }
    var printerName: String { printers.first { $0.id == printerId }?.name ?? "this printer" }
    var headline: String? {
        if let i = insight, !i.isEmpty { return i }
        guard !counts.isEmpty else { return nil }
        let s = SizeTableLogic.insight(rows: counts, current: currentScale)
        return s.isEmpty ? nil : s
    }

    /// Start (or restart for the chosen printer). Cancels anything in flight first.
    func start() {
        task?.cancel()
        run += 1
        let mine = run
        counts = []; estimates = []; insight = nil; accuracy = nil; problem = nil; counting = true; estimateState = .working
        let pid = printerId
        task = Task { [weak self] in
            guard let self else { return }
            async let estimate: Void = self.pollEstimate(printer: pid, run: mine)
            await self.fillCounts(printer: pid, run: mine)
            await estimate
        }
    }

    func stop() { task?.cancel(); run += 1 }

    func choose(_ id: String) {
        guard id != printerId else { return }
        printerId = id
        selected = nil
        start()
    }

    // MARK: counts

    private func fillCounts(printer: String, run mine: Int) async {
        guard let hub = hubProvider() else { settle(mine) { self.problem = "Connect a hub in Settings first."; self.counting = false; self.estimateState = .idle }; return }
        do {
            for chunk in SizeTableLogic.askOrder(scales, current: currentScale) {
                try Task.checkCancellation()
                let a = try await self.retrying { try await hub.sizeTable(SizeTableRequest(path: self.path, printer: printer, scales: chunk, scale: self.currentScale)) }
                if let why = a.reason, a.rows.isEmpty { settle(mine) { self.problem = why; self.counting = false }; return }
                settle(mine) {
                    var byScale = Dictionary(uniqueKeysWithValues: self.counts.map { ($0.scale, $0) })
                    for r in a.rows { byScale[r.scale] = r }
                    self.counts = byScale.values.sorted { $0.scale < $1.scale }
                }
            }
            // Every size is cached on the hub now, so asking for all of them again is instant and gives the one-line headline.
            let all = try await retrying { try await hub.sizeTable(SizeTableRequest(path: self.path, printer: printer, scales: self.scales, scale: self.currentScale)) }
            settle(mine) { self.insight = all.insight; self.counting = false }
        } catch let f as CopiesFailure {
            settle(mine) { self.problem = f.message; self.counting = false }
        } catch HubError.notFound {
            settle(mine) { self.problem = "This hub can't work out sizes yet. Update the PrinterPilot hub on your Mac."; self.counting = false; self.estimateState = .idle }
        } catch {
            if HubError.isCancellation(error) || error is CancellationError { return }
            settle(mine) { self.problem = HubStore.describe(error); self.counting = false }
        }
    }

    /// Runs `op`, asking again (twice) when the connection dropped. Anything the hub SAID (a refusal, an older hub) is final.
    private func retrying<T>(_ op: () async throws -> T) async throws -> T {
        var attempt = 0
        while true {
            do { return try await op() }
            catch HubError.transport where attempt < 2 {
                attempt += 1
                try await Task.sleep(for: retryEvery)
            }
        }
    }

    // MARK: time and weight


    private func pollEstimate(printer: String, run mine: Int) async {
        guard let hub = hubProvider() else { return }
        let req = SizeEstimateRequest(path: path, printer: printer, scale: currentScale, scales: scales)
        var polls = 0
        while polls < maxPolls {
            polls += 1
            do {
                try Task.checkCancellation()
                let a = try await retrying { try await hub.sizeEstimate(req) }
                var finished = false
                settle(mine) {
                    self.estimates = a.rows
                    self.accuracy = a.accuracy
                    switch a.state {
                    case "running": self.estimateState = .working
                    case "done": self.estimateState = .done; finished = true
                    default:
                        let have = a.rows.contains { $0.grams != nil || $0.seconds != nil }
                        self.estimateState = .unavailable(a.message ?? (have ? "The slicer was not available." : "No time or weight estimate for this one."))
                        finished = true
                    }
                }
                if finished || mine != run { return }
                try await Task.sleep(for: pollEvery)
            } catch {
                if HubError.isCancellation(error) || error is CancellationError { return }
                settle(mine) { self.estimateState = .unavailable("The estimate could not be reached.") }
                return
            }
        }
        settle(mine) { if self.estimateState == .working { self.estimateState = .unavailable("The slicer is taking too long, so there is no time or weight yet.") } }
    }

    /// Only the newest run may change the screen.
    private func settle(_ mine: Int, _ apply: () -> Void) {
        guard mine == run else { return }
        apply()
    }
}
