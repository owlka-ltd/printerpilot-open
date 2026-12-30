import SwiftUI

// HOW MANY FIT: asking the hub, and "Prepare N".
//
// ASKED ONCE per (file, printer set, file version). The hub reads a big 3MF once and remembers it, but a screen that asked on
// every redraw would still make the Mac lay out the plate again each time, so the answer is kept here for the session.

@MainActor
final class FitsModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case asking
        case ready(FitsAnswer)
        /// An older hub (no such route), a file that is not a model, or a hub that cannot be reached: show nothing.
        case hidden
        /// The hub refused with words of its own (several plates, unreadable). Shown muted, as written.
        case refused(String)
    }

    @Published private(set) var phase: Phase = .idle
    var hubProvider: () -> HubAPI? = { nil }
    private(set) var asked = 0

    var answer: FitsAnswer? { if case .ready(let a) = phase { return a }; return nil }

    // The session's answers, keyed by what was asked. Dropped after ten minutes so an edited file is not described by an old
    // answer for ever; a caller that knows the file changed passes a new `version`, which is a new key.
    private static var cache: [String: (at: Date, answer: FitsAnswer)] = [:]
    static let lifetime: TimeInterval = 600
    static func forgetAll() { cache = [:] }

    static func key(source: ModelSource, printerIds: [String], version: String?, scale: Double = 1) -> String {
        "\(source.id)|\(printerIds.sorted().joined(separator: ","))|\(version ?? "-")" + (scale == 1 ? "" : "|x\(scale)")
    }

    static func request(source: ModelSource, printerIds: [String], scale: Double = 1) -> FitsRequest? {
        switch source {
        case .hubPath(let p, _): return FitsRequest(path: p, printers: printerIds.isEmpty ? nil : printerIds, scale: scale == 1 ? nil : scale)
        case .adaptJob(let j, _): return FitsRequest(adaptJob: j)
        case .localFile: return nil
        }
    }

    /// At most this many `throttled` asks are with the hub at once. A list of rows each asking for its own count would otherwise make
    /// the Mac read a dozen big files together while it is printing; the hub keeps sixteen files in memory and a burst evicts them.
    static let throttleLimit = 2
    private static var inFlight = 0
    static func tryEnter() -> Bool { guard inFlight < throttleLimit else { return false }; inFlight += 1; return true }
    static func leave() { inFlight = max(0, inFlight - 1) }
    static func resetThrottle() { inFlight = 0 }

    func load(source: ModelSource, printerIds: [String], version: String?, throttled: Bool = false, now: Date = Date(), scale: Double = 1) async {
        guard FitsLogic.supports(source), let req = Self.request(source: source, printerIds: printerIds, scale: scale) else { phase = .hidden; return }
        let k = Self.key(source: source, printerIds: printerIds, version: version, scale: scale)
        if let hit = Self.cache[k], now.timeIntervalSince(hit.at) < Self.lifetime { phase = .ready(hit.answer); return }
        guard let hub = hubProvider() else { phase = .hidden; return }
        if throttled {
            while !Self.tryEnter() {
                do { try await Task.sleep(nanoseconds: 300_000_000) } catch { return }       // scrolled away: nothing was asked
            }
        }
        defer { if throttled { Self.leave() } }
        phase = .asking
        asked += 1
        do {
            let a = try await hub.copiesFit(req)
            Self.cache[k] = (now, a)
            phase = .ready(a)
        } catch let f as CopiesFailure {
            phase = .refused(f.message)
        } catch {
            // 404 (an older hub), a dropped connection, a cancelled task: this is a nicety, so it is silent.
            phase = .hidden
        }
    }
}

/// What "Prepare N for the printer" produced: the new plate's file, ready to open in the Make flow.
struct FitsPrepared: Equatable {
    var path: String?
    var adaptJob: String?
    var count: Int
    var printerId: String
    var original: String?
    var name: String
    /// The size the plate was written at, as a factor of the file's own (1 = as authored).
    var scale: Double = 1
}

enum FitsPreparer {
    struct Failure: Error, Equatable { var message: String }

    /// ONE step: `addCopies` with the chosen count and printer. The path form writes a new 3MF and returns its path; a prepared
    /// job is changed in place (the same job id). NOTHING is sliced. A refusal is returned in the hub's own words.
    @MainActor static func prepare(source: ModelSource, printerId: String, count: Int, hub: HubAPI, scale: Double = 1) async throws -> FitsPrepared {
        let request: CopiesRequest
        switch source {
        case .adaptJob(let job, _): request = CopiesRequest(adaptJob: job, count: count)
        case .hubPath(let p, _): request = CopiesRequest(path: p, printer: printerId, count: count, scale: scale == 1 ? nil : scale)
        case .localFile: throw Failure(message: "This file is only on your phone, so the Mac cannot lay copies out from it yet.")
        }
        do {
            let r = try await hub.addCopies(request)
            var made = FitsPrepared(path: r.path, adaptJob: nil, count: r.placed, printerId: printerId, original: nil, name: source.name, scale: scale)
            switch source {
            case .adaptJob(let j, _): made.adaptJob = j
            case .hubPath(let p, _):
                made.original = p
                if r.path == nil && scale == 1 { made.path = p }      // one copy is the file as it was; the hub may hand back no new file
            case .localFile: break
            }
            if let plate = made.path, let original = made.original, plate != original, made.count > 1 || scale != 1 {
                CopiesPlates.record(plate: plate, original: original, count: made.count, printerId: printerId)
            }
            return made
        } catch let f as CopiesFailure {
            throw Failure(message: f.message)
        } catch HubError.notFound {
            throw Failure(message: "This hub can't lay copies out yet. Update the PrinterPilot hub on your Mac.")
        }
    }

    /// The existing Make flow for a file on the hub ("Get it ready for a printer"). Opening it slices nothing.
    @MainActor static func flow(for made: FitsPrepared, hubProvider: @escaping () -> HubAPI?) -> AdaptFlowModel? {
        guard let path = made.path else { return nil }
        return AdaptFlowModel(path: path, name: made.name, hubProvider: hubProvider)
    }
}
