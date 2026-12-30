import Foundation
import SwiftUI

/// The state behind the step-by-step design screen: the draft, what the Mac says a step can be, the live picture, and the last build.
///
/// YOU SEE IT WHILE YOU EDIT IT (plan E1). `preview` asks the hub for a picture of the whole step list after every change (built, not
/// saved), so the model above the list is always the list as it stands. "Build it" is now only SAVING: the first build starts the
/// design and every later one is a new version of THE SAME design (`CadChangePlan`: add / set / remove when the edit is exactly
/// one of those, otherwise the whole list as `replace`). Undo and redo walk the draft (`CadEditHistory`); going back to an older
/// version is the hub's revert, which is itself a new version.
@MainActor
final class CadWorkbenchModel: ObservableObject {
    @Published var draft: CadPartDraft {
        didSet {
            guard !applyingHistory, dragStart == nil, draft != oldValue else { return }
            history.note(before: oldValue, after: draft, at: now())
            historyCount += 1
        }
    }
    @Published private(set) var vocabulary: CadVocabularyDoc?
    @Published private(set) var catalogue: ShapeCatalogue?
    @Published private(set) var loadProblem: String?
    @Published private(set) var loading = false
    @Published private(set) var building = false
    /// The hub's own sentence for why the last build was refused, or a transport failure in words. Nothing was saved.
    @Published private(set) var buildProblem: String?
    @Published private(set) var built: CadRevision?
    /// Said after a build when it did something other than the obvious: that it is a new version, or why it became a new design.
    @Published private(set) var buildNote: String?
    @Published private(set) var buildCount = 0
    /// Bumps on every undoable change, undo and redo, so the toolbar's buttons redraw.
    @Published private(set) var historyCount = 0
    /// Set while going back to an older version; the hub's sentence if that was refused.
    @Published private(set) var reverting: String?
    @Published private(set) var revertProblem: String?

    /// The live picture of the list as it stands.
    let preview: CadLivePreview
    private(set) var history = CadEditHistory<CadPartDraft>()
    private var applyingHistory = false
    /// The draft as a handle drag began, while one is under way: the whole drag becomes ONE undo when it ends.
    private var dragStart: CadPartDraft?
    private var dragFrom: CadPlacement?
    private var dragStep: String?
    private let now: () -> Date

    private let hub: () -> HubAPI?
    /// The draft as of the last build (or as opened): what an edit is measured against.
    private(set) var base: CadPartDraft?
    private(set) var designID: String?
    private(set) var headRevision: String?

    /// Starts a new design, or, with a built revision, opens that design for editing step by step.
    init(hub: @escaping () -> HubAPI?, opening revision: CadRevision? = nil, preview: CadLivePreview? = nil,
         now: @escaping () -> Date = Date.init) {
        self.hub = hub
        self.now = now
        self.preview = preview ?? CadLivePreview(hub: hub)
        if let revision, let d = CadPartDraft(partDocument: revision.partDocument) {
            draft = d
            base = d
            designID = revision.design
            headRevision = revision.revision
            built = revision
        } else {
            draft = CadPartDraft()
        }
    }

    var isEditingExisting: Bool { designID != nil }

    // MARK: Loading what the hub says

    func load() async {
        guard vocabulary == nil || catalogue == nil else { return }
        guard let h = hub() else { loadProblem = "Connect your Mac first."; return }
        loading = true
        defer { loading = false }
        do {
            let v = try await h.cadVocabulary()
            vocabulary = v
            quietly { draft.schema = v.schema }     // the hub's language version, not an edit to undo
            loadProblem = nil
        } catch {
            loadProblem = Self.words(error)
            return
        }
        // The ready-made shapes are optional: a hub that cannot list them still builds from every other operation.
        catalogue = try? await h.cadShapes()
    }

    func op(_ id: String) -> CadOpSpec? { vocabulary?.op(id) }
    func hubForAssets() -> HubAPI? { hub() }

    /// The ONE operation that wraps the ready-made shape catalogue, found by its shape of fields rather than by
    /// name -- nothing in this app names an operation, the hub's vocabulary does.
    ///
    /// Defined here because two screens need the same answer: the add-step picker, which jumps straight to the shapes
    /// for this operation, and "Start from a basic shape", which opens on it. Several shapes in one design is what a
    /// list of steps already IS, so the shapes door now opens this screen rather than a one-shape editor, and `addStep`
    /// is the single importer both routes go through.
    var shapeOp: CadOpSpec? { vocabulary?.ops.first { $0.fields.contains { $0.kind == .params } } }

    /// 1-based place of a step in the list, for "Step 3 cannot be built". nil for an id that is not in the list.
    func stepNumber(of id: String) -> Int? { draft.steps.firstIndex { $0.id == id }.map { $0 + 1 } }

    func title(of step: CadStep) -> String { CadStepText.title(step, op: op(step.op), catalogue: catalogue) }
    func facts(of step: CadStep) -> String { CadStepText.facts(step, op: op(step.op)) }

    // MARK: Editing

    var atStepLimit: Bool { draft.steps.count >= (vocabulary?.maxSteps ?? Int.max) }

    /// -> the new step's id, so the screen can open it. A ready-made shape needs `shape` chosen first.
    ///
    /// `settings` carries a shape the customer has ALREADY set up, which is how "Add another shape" on the
    /// one-shape screen hands its work over: without it the promoted step would silently reset to the
    /// catalogue defaults and the sizes they had just chosen would be gone. Omitted, the shape's own defaults
    /// are used, which is what picking a shape fresh means.
    @discardableResult
    func addStep(_ op: CadOpSpec, shape: ShapeSpec? = nil, settings: [String: Any]? = nil) -> String? {
        guard !atStepLimit else { return nil }
        var params: [String: CadValue]?
        if let shape {
            // Through `ShapeDraft` either way, so a value outside its range is moved inside it and a value the
            // shape does not have is dropped -- the same vetting a freshly picked shape gets.
            let d = settings.map { ShapeDraft(spec: shape, params: $0) } ?? ShapeDraft(spec: shape)
            params = d.params.mapValues { CadValue(json: $0) }
        }
        let step = draft.newStep(op, shapeKind: shape?.id, shapeParams: params)
        draft.add(step)
        // THE FIRST SHAPE PROPOSES THE NAME, because Build is off without one ("Give it a name.") and the
        // one-shape editor this route replaced pre-filled it from the shape (`ShapeEditorModel.init`). Without
        // this, "Start from a basic shape" became: pick a box, then be refused a build until you type
        // something -- friction nobody asked for, introduced by moving the door rather than by any decision.
        //
        // ONLY EVER FILLS A BLANK. A name the customer typed, or one an opened design already has, is never
        // overwritten; and it is here rather than in the shapes sheet so the add-step route behaves the same,
        // which is the point of both routes sharing one importer.
        if let shape, trimmedName.isEmpty { draft.name = shape.name }
        return step.id
    }

    /// A step becomes a different ready-made shape: its settings start again from that shape's defaults.
    func changeShape(of stepID: String, to spec: ShapeSpec) {
        draft.set("kind", to: .string(spec.id), in: stepID)
        draft.set("params", to: .object(ShapeDraft(spec: spec).params.mapValues { CadValue(json: $0) }), in: stepID)
    }

    // MARK: Variables and links (hub)

    /// The Mac's design language has variables: the Variables card and the link chips show.
    var hasVariables: Bool { vocabulary?.variables != nil }

    /// Adds a variable, or changes the one with that name.
    func setVariable(_ v: CadVariableDraft) {
        if let i = draft.variables.firstIndex(where: { $0.name == v.name }) { draft.variables[i] = v } else { draft.variables.append(v) }
    }

    /// Takes a variable away, and every link whose formula names it: those numbers keep their present values.
    func removeVariable(_ name: String) {
        var d = draft
        d.variables.removeAll { $0.name == name }
        d.links = d.links.filter { !CadLinks.names(in: $0.value).contains(name) }
        draft = d
    }

    /// How many numbers follow this variable (directly, through a link's formula).
    func followers(of name: String) -> Int { draft.liveLinks.values.filter { CadLinks.names(in: $0).contains(name) }.count }

    func formula(for key: String) -> String? { draft.links[key] }

    /// Follow a formula, or nil to stop. A link to a variable whose value is known also writes that value into the field now,
    /// so the number on screen is the one the hub will build.
    func link(_ key: String, to formula: String?) {
        let f = formula?.trimmingCharacters(in: .whitespaces)
        draft.links[key] = (f?.isEmpty ?? true) ? nil : f
    }

    /// What the hub worked a variable out to, and its sentence if it could not: from the last picture's refusal, else from the
    /// last build when the variable is still defined as it was then. nil while it has not been worked out.
    func workedOut(_ v: CadVariableDraft) -> CadVariable? {
        if let p = preview.variableProblems.first(where: { $0.name == v.name }) { return p }
        guard base?.variables.first(where: { $0.name == v.name }) == v else { return nil }
        return built?.variables.first { $0.name == v.name }
    }

    /// The variables as the link sheet lists them: each draft variable with the value the hub worked out, where it has one.
    var variablesForLinking: [CadVariable] {
        draft.variables.map { v in
            CadVariable(name: v.name, value: v.isFormula ? workedOut(v)?.value : v.value, formula: v.formula)
        }
    }

    // MARK: Handles on the model

    /// Where a step sits, if it has a position the hand can move (`CadPlacement.of`).
    func placement(of stepID: String) -> CadPlacement? {
        guard let s = draft.step(stepID) else { return nil }
        return CadPlacement.of(s, op: op(s.op))
    }

    /// A finger on a handle of `stepID`. Every change between `.began` and `.ended` writes the step's own fields (so they
    /// follow the finger and the live picture is asked for as usual) and the whole drag is one undo.
    func handle(_ e: CadHandleEvent, on stepID: String) {
        switch e {
        case .began:
            guard let p = placement(of: stepID) else { return }
            dragStart = draft; dragFrom = p; dragStep = stepID
        case .ended:
            guard let before = dragStart else { return }
            dragStart = nil; dragFrom = nil; dragStep = nil
            if before != draft { history.record(before: before, after: draft); historyCount += 1 }
        default:
            guard let from = dragFrom, dragStep == stepID, let s = draft.step(stepID), let o = op(s.op) else { return }
            let next = CadHandleMath.apply(e, to: from, atField: o.field("at"), rotField: o.field("rotate_z"))
            set(next, in: stepID)
        }
    }

    /// Write a placement into a step's fields, leaving any field it does not change exactly as it was.
    func set(_ p: CadPlacement, in stepID: String) {
        guard let current = placement(of: stepID) else { return }
        if current.at != p.at { draft.set("at", to: .array([p.at.x, p.at.y, p.at.z].map { .number($0) }), in: stepID) }
        if let r = p.rotateZ, current.rotateZ != r { draft.set("rotate_z", to: .number(r), in: stepID) }
    }

    var isDraggingHandle: Bool { dragStart != nil }

    // MARK: Undo and redo

    var canUndo: Bool { history.canUndo }
    var canRedo: Bool { history.canRedo }

    func undo() {
        guard let s = history.undo(current: draft) else { return }
        quietly { draft = s }
        historyCount += 1
    }

    func redo() {
        guard let s = history.redo(current: draft) else { return }
        quietly { draft = s }
        historyCount += 1
    }

    private func quietly(_ change: () -> Void) {
        applyingHistory = true
        change()
        applyingHistory = false
    }

    // MARK: The live picture

    /// Ask for a picture of the list as it stands. The screen calls this on every change; `CadLivePreview` waits and drops stale ones.
    func refreshPreview() { preview.request(draft, design: designID) }

    // MARK: Building

    var trimmedName: String { draft.name.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// Why Build is off, in words, or nil when it is on. Only things the app can know without asking the hub.
    var cannotBuildBecause: String? {
        if trimmedName.isEmpty { return "Give it a name." }
        if draft.steps.isEmpty { return "Add a first step." }
        if building { return "Building…" }
        if let base, isEditingExisting, draft.plan(against: base) == .nothing, buildProblem == nil, built != nil {
            return "Nothing has changed since the last build."
        }
        return nil
    }
    var canBuild: Bool { cannotBuildBecause == nil }

    /// Work that closing the screen would throw away: steps (or a name) with nothing built from them yet, or edits since the last build.
    var hasUnsavedWork: Bool {
        guard let base else { return !draft.steps.isEmpty || !trimmedName.isEmpty }
        return draft.plan(against: base) != .nothing
    }

    /// Said BEFORE building, when the edit cannot be a new version and will be saved as a new design instead.
    var pendingNewDesignReason: String? {
        guard isEditingExisting, let base, case .newDesign(let why) = draft.plan(against: base) else { return nil }
        return why + " Your original is unchanged."
    }

    /// Has anything changed since the model on screen was built?
    var changedSinceBuild: Bool {
        guard let base else { return !draft.steps.isEmpty }
        return draft.plan(against: base) != .nothing
    }

    @discardableResult
    func build() async -> CadRevision? {
        guard canBuild else { return nil }
        guard let h = hub() else { buildProblem = "Connect your Mac first."; return nil }
        building = true
        buildProblem = nil
        buildNote = nil
        defer { building = false }
        let sent = draft
        do {
            let rev: CadRevision
            if let design = designID, let base {
                switch sent.plan(against: base) {
                case .nothing:
                    return built
                case .revise(let change):
                    rev = try await h.changeCadDesign(design: design, parent: headRevision, change: change, intent: nil)
                    buildNote = "Saved as a new version of this design."
                case .newDesign(let why):
                    rev = try await h.createCadDesign(part: sent.document(name: trimmedName), intent: "Built step by step.")
                    buildNote = "Saved as a new design. " + why + " Your original is unchanged."
                }
            } else {
                rev = try await h.createCadDesign(part: sent.document(name: trimmedName), intent: "Built step by step.")
            }
            built = rev
            designID = rev.design
            headRevision = rev.revision
            base = sent
            // A design with variables comes back with every linked number written in by the hub (and a sketch measurement
            // re-solved): the draft takes the hub's part, so the fields show what was built. Only when nothing was edited
            // while it built, and not as an undo step.
            if !(sent.variables.isEmpty && sent.liveLinks.isEmpty) || !rev.variables.isEmpty, draft == sent,
               var d = CadPartDraft(partDocument: rev.partDocument) {
                d.schema = sent.schema
                quietly { draft = d }
                base = d
            }
            buildCount += 1
            return rev
        } catch {
            buildProblem = Self.buildWords(error)
            return nil
        }
    }

    // MARK: Versions

    /// Go back to an older version. The hub makes a NEW version with that one's steps (nothing is deleted, and this can itself be
    /// undone the same way), and the screen carries on editing from it.
    @discardableResult
    func revert(to revision: String) async -> CadRevision? {
        guard let design = designID, reverting == nil else { return nil }
        guard let h = hub() else { revertProblem = "Connect your Mac first."; return nil }
        reverting = revision
        revertProblem = nil
        defer { reverting = nil }
        do {
            let rev = try await h.revertCadDesign(design: design, to: revision)
            adopt(rev)
            buildNote = "Went back to that version. It is saved as a new version, so nothing was lost."
            return rev
        } catch {
            revertProblem = Self.words(error)
            return nil
        }
    }

    /// A version the hub made (a revert): the draft, what edits are measured against, and the model all become it.
    func adopt(_ rev: CadRevision) {
        if let d = CadPartDraft(partDocument: rev.partDocument) {
            var d = d
            if let v = vocabulary { d.schema = v.schema }
            draft = d                       // undoable: undo brings back the steps you had before going back
            base = d
        }
        built = rev
        designID = rev.design
        headRevision = rev.revision
        buildProblem = nil
        buildCount += 1
    }

    /// The hub's sentence, as it came.
    /// What "Build it" says. An older hub that does not know the change type `replace` refuses the save with a 404, or a 422 that
    /// points at the change `type`; that is "your Mac is old", not something the customer did, so it is said so. Any other refusal
    /// stays the hub's own words.
    static let needsHubUpdate = "Your Mac needs a PrinterPilot update to save this kind of change. Nothing was lost."
    static func buildWords(_ error: Error) -> String {
        switch error as? HubError {
        case .notFound?: return needsHubUpdate
        case .server(let status, let message)?:
            if status == 404 { return needsHubUpdate }
            if status == 422, message.lowercased().range(of: #"\btype\b"#, options: .regularExpression) != nil { return needsHubUpdate }
        default: break
        }
        return words(error)
    }

    /// An older hub that does not take `part` on the preview route answers 404, or a 422 complaining about a missing `kind`.
    static let previewNeedsNewerHub = "Live preview needs a newer PrinterPilot on your Mac."
    static func isOldHubPreview(_ error: Error) -> Bool {
        switch error as? HubError {
        case .notFound?: return true
        case .server(let status, let message)?:
            return status == 404 || (status == 422 && message.lowercased().range(of: #"\bkind\b"#, options: .regularExpression) != nil)
        default: return false
        }
    }

    static func words(_ error: Error) -> String {
        if let r = error as? CadPreviewRefusal { return r.message }
        return (error as? HubError)?.message ?? error.localizedDescription
    }
}

// MARK: - The model, from a built version

/// Fetches the built model (the hub's STL export) so it can be drawn. This is the one place a built design's geometry is
/// asked for; the 3D view is whatever `CadModelCard` hosts.
@MainActor
final class CadMeshLoader: ObservableObject {
    enum State: Equatable { case idle, loading, ready, failed(String) }
    @Published private(set) var state: State = .idle
    @Published private(set) var mesh: ShapePreview?
    private let hub: () -> HubAPI?
    private(set) var loadedKey: String?

    init(hub: @escaping () -> HubAPI?) { self.hub = hub }

    func load(design: String, revision: String) async {
        let key = "\(design)/\(revision)"
        guard key != loadedKey || state != .ready else { return }
        guard let h = hub() else { state = .failed("Connect your Mac first."); return }
        state = .loading
        do {
            let data = try await h.cadExport(design: design, revision: revision, format: "stl")
            guard let m = ShapePreview(stl: data) else {
                state = .failed("The model came back in a form the phone could not read.")
                return
            }
            mesh = m; loadedKey = key; state = .ready
        } catch {
            state = .failed(CadWorkbenchModel.words(error))
        }
    }
}

// MARK: - Print time, from the slicer on the Mac

@MainActor
final class CadPrintTimeModel: ObservableObject {
    enum State: Equatable { case idle, working, done(String), failed(String) }
    @Published private(set) var state: State = .idle
    private let hub: () -> HubAPI?
    private let pause: @MainActor (Double) async -> Void
    private let maxPolls: Int

    init(hub: @escaping () -> HubAPI?, maxPolls: Int = 120,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.hub = hub; self.maxPolls = maxPolls; self.pause = pause
    }

    func reset() { state = .idle }

    /// Asks the Mac's slicer, then waits for its answer. The sentence shown is the hub's: it says what was measured, or why it
    /// could not be ("no slicer", "no printer chosen").
    func measure(design: String, revision: String) async {
        guard let h = hub() else { state = .failed("Connect your Mac first."); return }
        state = .working
        do {
            var job = try await h.cadPrintTime(design: design, revision: revision)
            var polls = 0
            while !job.finished, polls < maxPolls {
                await pause(1)
                job = try await h.cadJob(id: job.jobId)
                polls += 1
            }
            guard job.finished else { state = .failed("The slicer is still working. Try again in a moment."); return }
            if let t = job.items.first?.printTime { state = .done(t.sentence); return }
            state = job.state == "failed" ? .failed(job.message ?? "The slicer could not measure it.") : .failed("The hub did not give a print time.")
        } catch {
            state = .failed(CadWorkbenchModel.words(error))
        }
    }
}
