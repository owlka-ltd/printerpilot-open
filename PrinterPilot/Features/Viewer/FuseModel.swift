import Foundation

/// FIX LOOSE PIECES, in words. A model built from separate pieces that only touch at their edges (pixel art) prints as loose
/// islands; the hub can fuse the pieces of each colour into solid shapes and write a NEW 3MF. This is the phone's door to the
/// hub's `/v1/fuse/inspect` and `/v1/fuse/apply`.
///
/// THE RULES THIS KEEPS:
///  * Nothing runs on load. Inspect begins at the tap on "Fix loose pieces"; apply at the tap on "Fuse them". Never on a timer.
///  * The hub's headline, details, lines and refusals are shown AS GIVEN. The app writes only the framing around them.
///  * It never claims the fix worked unless the hub says it checked (`verified`) AND the count of loose patches went down.
///  * An STL is inspected, never fused: the hub's apply takes a 3MF only, and the screen says so.
///  * It touches no printer.
enum FuseWork {
    static let stlNoApply = "An STL can be checked but not fixed here, because the fix works on a 3MF's separate pieces and an STL has none to keep apart. Use the 3MF copy of the model to fuse it."
    static let tooOld = "This hub is too old to fix loose pieces. Update PrinterPilot on your Mac."
    static let notAModel = "Fixing loose pieces needs a 3MF or STL model on your Mac. This file is not one, or has no model file behind it."
    static let nothingToFuse = "The hub found nothing that needs fusing, so it made no new file."

    static func isThreeMF(_ path: String) -> Bool { ModelWork.formatOf(path: path) == "3MF" }
    static func isModel(_ path: String) -> Bool { ModelWork.formatOf(path: path) != nil }

    /// The hub path and name Fix loose pieces would run on, or nil when the file on screen is not a 3MF/STL on the hub.
    static func target(_ source: ModelSource?) -> (path: String, name: String)? {
        if case .hubPath(let p, let n)? = source, isModel(p) { return (p, n.isEmpty ? (p as NSString).lastPathComponent : n) }
        return nil
    }

    /// A refusal quoted: the hub's reason, then its fix. Nothing added.
    static func refusal(reason: String?, fix: String?) -> String {
        let text = [reason, fix].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
        return text.isEmpty ? "The hub could not do that, and did not say why." : text
    }

    /// What the check found, for the screen.
    enum Verdict: Equatable {
        /// `ok:false` from the hub: its words.
        case refused(String)
        /// The hub measured and the model is fine (or could not be fully measured; the headline says which).
        case notNeeded(headline: String, details: [String], measuredAll: Bool)
        /// Needs it. `canFuse` is false for an STL.
        case needed(headline: String, details: [String], offer: String?, canFuse: Bool, whyNot: String?)
    }

    static func verdict(_ i: FuseInspection, path: String) -> Verdict {
        guard i.ok else { return .refused(refusal(reason: i.reason, fix: i.fix)) }
        guard i.needed else { return .notNeeded(headline: i.headline, details: i.details, measuredAll: i.measuredAll) }
        let can = isThreeMF(path)
        return .needed(headline: i.headline, details: i.details, offer: i.offer, canFuse: can, whyNot: can ? nil : stlNoApply)
    }

    /// How sure the hub is that the fix worked. Drives the title; the hub's own lines are always shown under it.
    enum Check: Equatable { case nothingChanged, notChecked, improved, noImprovement, checkedNothingToCompare }

    static func check(_ r: FuseResult) -> Check {
        guard r.changed else { return .nothingChanged }
        guard r.verified else { return .notChecked }
        if let m = r.measured, let b = m.before, let a = m.after { return a < b ? .improved : .noImprovement }
        return .checkedNothingToCompare
    }

    static func title(_ c: Check) -> String {
        switch c {
        case .nothingChanged: return "Nothing was changed"
        case .notChecked: return "Fused, but not checked"
        case .improved: return "Fused, and checked"
        case .noImprovement: return "Fused, but the check showed no improvement"
        case .checkedNothingToCompare: return "Fused; the check had nothing to compare"
        }
    }

    /// What the app adds under the hub's lines, only where the hub's lines do not already say it.
    static func footnote(_ c: Check, savedAs name: String?) -> String? {
        switch c {
        case .nothingChanged: return nil
        default:
            let n = name.map { "“\($0)”" } ?? "a new 3MF"
            return "Saved as \(n) on your Mac. Your original file is untouched."
        }
    }

    struct Done: Equatable {
        var check: Check
        var title: String
        var lines: [String]
        var footnote: String?
        /// Hub path and name of the new 3MF, to open it. Nil when nothing was written.
        var file: (path: String, name: String)?

        static func == (l: Done, r: Done) -> Bool {
            l.check == r.check && l.title == r.title && l.lines == r.lines && l.footnote == r.footnote
                && l.file?.path == r.file?.path && l.file?.name == r.file?.name
        }
    }

    static func done(_ r: FuseResult) -> Result<Done, Failure> {
        guard r.ok else { return .failure(Failure(message: refusal(reason: r.reason, fix: nil))) }
        let c = check(r)
        var lines = r.lines
        if lines.isEmpty && c == .nothingChanged { lines = [nothingToFuse] }
        let file: (String, String)? = (r.changed ? r.file : nil).flatMap { $0.isEmpty ? nil : ($0, ($0 as NSString).lastPathComponent) }
        return .success(Done(check: c, title: title(c), lines: lines, footnote: footnote(c, savedAs: file?.1), file: file))
    }

    struct Failure: Error, Equatable { var message: String }

    @MainActor static func words(_ e: Error) -> String {
        switch e {
        case HubError.notFound: return tooOld
        case HubError.transport(let m) where m.lowercased().contains("timed out"):
            return "The hub did not answer in time. For a fix it may still be working and may have saved a new 3MF; look in your PrinterPilot folder before trying again."
        default: return HubStore.describe(e)
        }
    }
}

/// What the Fix loose pieces screen holds and does. Talks to the hub through `HubAPI` only.
@MainActor
final class FuseModel: ObservableObject {
    enum Phase: Equatable {
        /// Nothing has been asked of the hub.
        case idle
        case checking
        case checked(FuseWork.Verdict)
        case fusing
        case done(FuseWork.Done)
        case failed(String)
    }

    let path: String
    let name: String
    @Published private(set) var phase: Phase = .idle
    private let hubProvider: () -> HubAPI?
    private var ask = 0

    init(hub: @escaping () -> HubAPI?, path: String, name: String) {
        hubProvider = hub; self.path = path; self.name = name
    }

    var busy: Bool { phase == .checking || phase == .fusing }

    /// The tap on "Fix loose pieces". The only thing that reads the model.
    func check() async {
        guard !busy else { return }
        guard let hub = hubProvider() else { phase = .failed("Connect your Mac to fix loose pieces."); return }
        ask += 1; let mine = ask
        phase = .checking
        do {
            let r = try await hub.fuseInspect(path: path)
            guard ask == mine else { return }
            phase = .checked(FuseWork.verdict(r, path: path))
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            phase = .failed(FuseWork.words(error))
        }
    }

    /// The tap on "Fuse them". Only offered after a check said it is needed, for a 3MF. No slicing request is sent: the app has not
    /// been given printer settings to check against, so the hub's answer says plainly that it did not check.
    func fuse() async {
        guard !busy, case .checked(.needed(_, _, _, true, _)) = phase else { return }
        guard let hub = hubProvider() else { phase = .failed("Connect your Mac to fix loose pieces."); return }
        ask += 1; let mine = ask
        phase = .fusing
        do {
            let r = try await hub.fuseApply(path: path, slice: nil)
            guard ask == mine else { return }
            switch FuseWork.done(r) {
            case .success(let d): phase = .done(d)
            case .failure(let f): phase = .failed(f.message)
            }
        } catch {
            guard ask == mine, !HubError.isCancellation(error) else { return }
            phase = .failed(FuseWork.words(error))
        }
    }
}
