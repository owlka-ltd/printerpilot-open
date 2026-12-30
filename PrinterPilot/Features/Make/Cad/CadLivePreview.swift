import Foundation

/// THE MODEL YOU ARE EDITING, ALWAYS ON SCREEN (plan E1). The hub builds a whole step list without saving it
/// (`POST /v1/cad/preview` with `part`), so the step list is no longer blind until "Build it": every change to a field asks for a
/// fresh picture of the part as it now stands.
///
/// WHY IT WAITS AND WHY IT DROPS. A preview runs on the same CAD kernel as a real build, on the customer's Mac, one job at a time.
/// Dragging a number fires a change per tick, so asking for each would queue dozens of builds behind each other and the picture
/// would trail the finger by seconds. So a request waits `delay` (0.6 s) for the editing to settle, a newer request CANCELS the one
/// waiting or in flight, and an answer that comes back for a list that is no longer the newest is thrown away rather than drawn
/// over a newer one. Each of those three is pinned by a test that fails without it.
@MainActor
final class CadLivePreview: ObservableObject {
    enum State: Equatable {
        /// Nothing to draw: the list has no steps.
        case idle
        /// A change has come in and the editing has not settled yet.
        case waiting
        /// The hub is building it.
        case building
        case ready
        /// The hub's own sentence, and the step it named (nil for a refusal about the whole part).
        case failed(String, step: String?)
    }

    typealias Fetch = @MainActor (_ part: [String: Any], _ design: String?) async throws -> ShapePreview

    @Published private(set) var state: State = .idle
    /// The newest picture that built. KEPT when a later list is refused, so the customer still sees what they had while the
    /// failing step is marked: a blank card would hide the part exactly when they need to look at it.
    @Published private(set) var mesh: ShapePreview?
    /// Bumps every time `mesh` is replaced, so the 3D view redraws even when two meshes measure the same.
    @Published private(set) var meshCount = 0
    /// The hub's sentence about each variable it could not work out, from the last refused picture (a part with variables is
    /// refused WITH them). Cleared by the next picture that builds.
    @Published private(set) var variableProblems: [CadVariable] = []

    private let fetch: Fetch
    let delay: Double
    private let pause: @MainActor (Double) async -> Void
    private var task: Task<Void, Never>?
    private var generation = 0
    /// The list the current picture (or the request in flight) is for, so an unchanged list is not asked for twice.
    private(set) var requested: CadPartDraft?
    /// Set once the hub has shown it cannot preview a step list at all (an older hub). From then on an edit does not ask again, so
    /// the one sentence stays put instead of flickering through waiting and building on every change. `retry` clears it.
    private var hubTooOld = false

    init(delay: Double = 0.6, fetch: @escaping Fetch,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.delay = delay; self.fetch = fetch; self.pause = pause
    }

    convenience init(hub: @escaping () -> HubAPI?, delay: Double = 0.6) {
        self.init(delay: delay, fetch: { part, design in
            guard let h = hub() else { throw HubError.server(status: 0, message: "Connect your Mac first.") }
            return try await h.cadPreviewPart(part: part, design: design)
        })
    }

    /// The step the hub said is the problem, if the newest list was refused.
    var failingStep: String? { if case .failed(_, let s) = state { return s }; return nil }
    var problem: String? { if case .failed(let m, _) = state { return m }; return nil }
    var isWorking: Bool { state == .waiting || state == .building }

    /// Ask for a picture of `draft`. Cheap to call on every change: it waits, and supersedes anything older.
    func request(_ draft: CadPartDraft, design: String?) {
        if let requested, requested.steps == draft.steps, requested.name == draft.name, requested.variables == draft.variables,
           requested.liveLinks == draft.liveLinks, state != .idle { return }
        generation += 1
        let g = generation
        task?.cancel()
        requested = draft
        guard !draft.steps.isEmpty else {
            state = .idle; mesh = nil; meshCount += 1
            return
        }
        // The hub wants a name on a part; a preview is never saved, so a placeholder is honest while the customer has not typed one.
        let name = draft.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let part = draft.document(name: name.isEmpty ? "Preview" : name)
        if hubTooOld {
            let failed = State.failed(CadWorkbenchModel.previewNeedsNewerHub, step: nil)
            if state != failed { state = failed }
            return
        }
        state = .waiting
        task = Task { [weak self] in
            guard let self else { return }
            await self.pause(self.delay)
            guard !Task.isCancelled, g == self.generation else { return }
            self.state = .building
            do {
                let p = try await self.fetch(part, design)
                guard !Task.isCancelled, g == self.generation else { return }
                self.mesh = p; self.meshCount += 1; self.state = .ready; self.variableProblems = []
            } catch let r as CadPreviewRefusal {
                guard g == self.generation else { return }
                self.variableProblems = r.variables.filter { ($0.problem ?? "").isEmpty == false }
                self.state = .failed(r.message, step: r.step)
            } catch {
                guard !Task.isCancelled, g == self.generation else { return }
                if CadWorkbenchModel.isOldHubPreview(error) {
                    self.hubTooOld = true
                    self.state = .failed(CadWorkbenchModel.previewNeedsNewerHub, step: nil)
                    return
                }
                self.state = .failed(CadWorkbenchModel.words(error), step: nil)
            }
        }
    }

    /// Forget the list, so the next `request` asks again even if nothing changed (after a reconnect, or "Try again").
    func retry(_ draft: CadPartDraft, design: String?) {
        requested = nil
        hubTooOld = false
        request(draft, design: design)
    }

    /// Waits for the request in flight, for tests and for the screen's first appearance.
    func settle() async { await task?.value }
}

// MARK: - Undo and redo

/// The workbench's undo stack: snapshots of the whole draft, which is small (a list of steps), so there is no command log to keep
/// in step with the editor.
///
/// A DRAG IS ONE UNDO, NOT FIFTY. A slider changes the draft on every tick; a snapshot per tick would make "Undo" walk back one
/// millimetre at a time. Changes that arrive within `coalesce` seconds of the previous one join it, so undo goes back to where
/// the value was before the drag began. Any undo or redo ends a run, so the next edit always starts a fresh entry.
struct CadEditHistory<State: Equatable> {
    private(set) var past: [State] = []
    private(set) var future: [State] = []
    var limit = 100
    var coalesce: TimeInterval = 0.8
    /// When the current run STARTED. The window is measured from here and not from the latest change, otherwise a slow steady
    /// trickle of edits (each under `coalesce` after the last) would merge into one undo forever.
    private var runStart: Date?

    init(limit: Int = 100, coalesce: TimeInterval = 0.8) { self.limit = limit; self.coalesce = coalesce }

    var canUndo: Bool { !past.isEmpty }
    var canRedo: Bool { !future.isEmpty }

    /// Record that the state changed from `before` (to something else) at `at`.
    mutating func note(before: State, after: State, at: Date) {
        guard before != after else { return }
        future.removeAll()
        if let runStart, at.timeIntervalSince(runStart) < coalesce, !past.isEmpty { return }
        runStart = at
        past.append(before)
        if past.count > limit { past.removeFirst(past.count - limit) }
    }

    /// -> the state to show, or nil when there is nothing to undo.
    /// Record a change that must be ONE undo whatever its length: a handle drag. It never joins the edit before it, and the
    /// edit after it starts a fresh entry too.
    mutating func record(before: State, after: State) {
        guard before != after else { return }
        future.removeAll()
        past.append(before)
        if past.count > limit { past.removeFirst(past.count - limit) }
        runStart = nil
    }

    mutating func undo(current: State) -> State? {
        guard let s = past.popLast() else { return nil }
        future.append(current)
        runStart = nil
        return s
    }

    mutating func redo(current: State) -> State? {
        guard let s = future.popLast() else { return nil }
        past.append(current)
        runStart = nil
        return s
    }

    mutating func clear() { past.removeAll(); future.removeAll(); runStart = nil }
}
