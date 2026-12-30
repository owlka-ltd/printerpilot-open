import Foundation
import CoreGraphics
import simd

/// The state behind the constrained sketch editor: the drawing, what is selected, the drawing tool, and what the hub's solver
/// last said about it.
///
/// THE FINGER IS ANSWERED AT ONCE AND THE HUB AFTERWARDS. A dragged point follows the finger locally on every frame and nothing is
/// sent while it moves; when the finger lifts, the sketch is sent to `POST /v1/cad/sketch/solve` after a short pause (a second drag
/// within it cancels the first request), and the solved points and circle radii are written back. An answer for a drawing that has
/// changed since it was asked for is thrown away. So a tap never waits on the network.
@MainActor
final class CadSketchEditorModel: ObservableObject {
    enum Tool: String, CaseIterable, Identifiable { case select, line, arc, circle; var id: String { rawValue } }

    enum Hit: Equatable { case dimension(String), glyph(String), point(String), entity(String), none }

    typealias Solve = @MainActor (_ sketch: [String: Any]) async throws -> CadSketchSolution

    let spec: CadSketchSpec
    @Published var sketch: CadSketch
    @Published var tool: Tool = .select { didSet { if tool != oldValue { cancelPending() } } }
    /// Points and entities, in the order they were tapped (it decides which end is "a" for a signed distance).
    @Published private(set) var selection: [String] = []
    @Published var selectedRule: String?
    @Published private(set) var solution: CadSketchSolution?
    @Published private(set) var solving = false
    /// Why the hub could not be asked, in words. The drawing still works; the hub solves it again when the part is built.
    @Published private(set) var solveProblem: String?
    /// A limit reached, said once.
    @Published private(set) var note: String?
    /// Snap new and dragged points to a 1 mm grid, and a nearly level or upright new line to exactly that (with its rule).
    @Published var snap = true
    /// Links of THIS sketch's measurements: rule id -> formula. Written back to the design with the sketch.
    @Published private(set) var links: [String: String]
    /// The design's variables, with the hub's worked-out values where it has them, for the link sheet.
    @Published private(set) var variables: [CadVariable]
    /// A variable made here from a measurement ("make this a variable"), handed to the design when the sketch is done.
    @Published private(set) var madeVariables: [CadVariable] = []
    let variablesSpec: CadVariablesSpec?

    // Drawing in progress
    @Published private(set) var lineStart: LineStart?
    @Published private(set) var pendingCentre: SIMD2<Double>?
    @Published private(set) var pendingArc: [SIMD2<Double>] = []
    @Published private(set) var rubberBand: (from: SIMD2<Double>, to: SIMD2<Double>)?

    private(set) var history = CadEditHistory<CadSketch>()
    private var dragBefore: CadSketch?
    private var solveTask: Task<Void, Never>?
    private var generation = 0
    private let solveCall: Solve?
    private let delay: Double
    private let pause: @MainActor (Double) async -> Void
    private let original: CadSketch

    init(spec: CadSketchSpec, sketch: CadSketch, links: [String: String] = [:], variables: [CadVariable] = [],
         variablesSpec: CadVariablesSpec? = nil, delay: Double = 0.25, solve: Solve?,
         pause: @escaping @MainActor (Double) async -> Void = { try? await Task.sleep(nanoseconds: UInt64($0 * 1_000_000_000)) }) {
        self.spec = spec; self.sketch = sketch; self.original = sketch; self.links = links
        self.variables = variables; self.variablesSpec = variablesSpec
        self.solveCall = solve; self.delay = delay; self.pause = pause
    }

    convenience init(spec: CadSketchSpec, sketch: CadSketch, links: [String: String], variables: [CadVariable],
                     variablesSpec: CadVariablesSpec?, hub: @escaping () -> HubAPI?) {
        self.init(spec: spec, sketch: sketch, links: links, variables: variables, variablesSpec: variablesSpec, solve: { body in
            guard let h = hub() else { throw HubError.server(status: 0, message: "Connect your Mac first.") }
            return try await h.cadSketchSolve(sketch: body)
        })
    }

    var changed: Bool { sketch != original }

    // MARK: What the solver said

    func isFree(_ id: String) -> Bool { solution?.free.contains(id) ?? false }
    func isConflict(_ ruleID: String) -> Bool { solution.map { !$0.solved && $0.conflicts.contains(ruleID) } ?? false }

    /// The badge: the hub's own sentence, or what is happening.
    var badge: String {
        if let solveProblem { return solveProblem }
        if solving || (solution == nil && !sketch.points.isEmpty) { return "Solving…" }
        if sketch.entities.isEmpty { return "Draw lines, arcs or circles, then add rules and measurements." }
        return solution?.words ?? ""
    }

    /// `exact`, `under`, `over`, `failed`, or nil before the first answer.
    var state: String? { solveProblem == nil ? solution?.state : nil }

    /// Each conflicting rule, with what it does in the hub's words.
    var conflictSentences: [(id: String, text: String)] {
        guard let s = solution, !s.solved else { return [] }
        return s.conflicts.compactMap { id in sketch.rule(id).map { (id, describe($0)) } }
    }

    /// "d3: sets the straight distance between two points, or the length of a line (30 mm)".
    func describe(_ r: CadSketch.Rule) -> String {
        let what = spec.rule(r.type)?.what ?? r.type
        let unit = spec.rule(r.type)?.unit == "degrees" ? "°" : " mm"
        let v = r.value.map { " (\(ShapeFormat.number(($0 * 100).rounded() / 100))\(unit))" } ?? ""
        let on = r.operands.joined(separator: ", ")
        return "\(r.id) on \(on): \(what)\(v)"
    }

    // MARK: Solving

    /// Ask the hub, after a short pause, and write its answer back if the drawing has not changed since.
    func scheduleSolve() {
        generation += 1
        let g = generation
        solveTask?.cancel()
        guard let solveCall, !sketch.points.isEmpty else { solving = false; return }
        solving = true
        solveTask = Task { [weak self] in
            guard let self else { return }
            await self.pause(self.delay)
            guard !Task.isCancelled, g == self.generation else { return }
            let sent = self.sketch
            do {
                let s = try await solveCall(sent.json)
                guard g == self.generation, self.sketch == sent else { return }       // a newer drawing: its own answer is coming
                self.adopt(s)
                self.solveProblem = nil
            } catch {
                guard g == self.generation else { return }
                self.solveProblem = Self.words(error)
            }
            if g == self.generation { self.solving = false }
        }
    }

    func settle() async { await solveTask?.value }

    /// The solver's answer: a solved drawing's points and circle radii are written back; a drawing the rules cannot all fit is
    /// left as drawn, with the rules at fault shown.
    func adopt(_ s: CadSketchSolution) {
        solution = s
        guard s.solved else { return }
        var k = sketch
        for (id, p) in s.points where k.points[id] != nil { k.points[id] = p }
        for (id, r) in s.radii { if let i = k.entities.firstIndex(where: { $0.id == id }) { k.entities[i].r = r } }
        if k != sketch { sketch = k }
    }

    static let needsNewerHub = "Solving sketches needs a newer PrinterPilot on your Mac. Your drawing is kept, and it is solved when the part is built."
    static func words(_ error: Error) -> String {
        if case .notFound? = error as? HubError { return needsNewerHub }
        if case .server(let status, _)? = error as? HubError, status == 404 { return needsNewerHub }
        return CadWorkbenchModel.words(error)
    }

    // MARK: Undoable changes

    private func change(_ edit: (inout CadSketch) -> Void) {
        let before = sketch
        var k = sketch
        edit(&k)
        guard k != before else { return }
        sketch = k
        history.record(before: before, after: k)
        scheduleSolve()
    }

    var canUndo: Bool { history.canUndo }
    var canRedo: Bool { history.canRedo }

    func undo() {
        guard let s = history.undo(current: sketch) else { return }
        sketch = s; selection = []; selectedRule = nil; cancelPending(); scheduleSolve()
    }

    func redo() {
        guard let s = history.redo(current: sketch) else { return }
        sketch = s; selection = []; selectedRule = nil; cancelPending(); scheduleSolve()
    }

    // MARK: Where a point may go

    /// A side sketch is half a cross-section: nothing may cross the middle line it spins round. And nothing goes further out
    /// than the hub's limit.
    func allowed(_ p: SIMD2<Double>, snapToGrid: Bool) -> SIMD2<Double> {
        var q = p
        if snapToGrid && snap { q = (q).rounded(.toNearestOrAwayFromZero) }
        if spec.isHalfSection { q.x = max(0, q.x) }
        let e = spec.extent
        q = simd_clamp(q, SIMD2(-e, -e), SIMD2(e, e))
        return q
    }

    // MARK: Dragging

    func beginDrag(_ id: String) {
        dragBefore = sketch
        // Anything on its way from the hub is for the drawing before this drag.
        generation += 1; solveTask?.cancel(); solving = false
    }

    func drag(_ id: String, to p: SIMD2<Double>) {
        guard sketch.points[id] != nil else { return }
        sketch.points[id] = allowed(p, snapToGrid: true)
    }

    func dragRadius(_ circle: String, to p: SIMD2<Double>) {
        guard let i = sketch.entities.firstIndex(where: { $0.id == circle }), let c = sketch.point(sketch.entities[i].centre) else { return }
        var r = simd_length(p - c)
        if snap { r = max(0.5, (r * 2).rounded() / 2) }
        sketch.entities[i].r = max(0.1, r)
    }

    func endDrag() {
        guard let before = dragBefore else { return }
        dragBefore = nil
        if before != sketch { history.record(before: before, after: sketch) }
        scheduleSolve()
    }

    var isDragging: Bool { dragBefore != nil }

    // MARK: Selecting

    func toggle(_ id: String) {
        selectedRule = nil
        if let i = selection.firstIndex(of: id) { selection.remove(at: i) } else { selection.append(id) }
    }

    func clearSelection() { selection = []; selectedRule = nil }

    func selectRule(_ id: String) { selectedRule = id; selection = [] }

    /// The rules that fit what is selected, from the hub's table, without one that is already there.
    var offered: [(rule: CadSketchSpec.RuleSpec, operands: [String: String])] {
        CadSketchRules.offered(spec, selection: selection, in: sketch).filter { o in
            !sketch.rules.contains { r in
                r.type == o.rule.type && Set(r.operands) == Set(o.operands.values) && !o.rule.hasValue
            }
        }
    }

    /// Adds a rule from the palette. A measurement starts at what the drawing measures now and is opened to type the number.
    /// -> the new rule's id.
    @discardableResult
    func apply(_ offer: (rule: CadSketchSpec.RuleSpec, operands: [String: String])) -> String? {
        guard sketch.rules.count < spec.maxRules else { note = "A sketch can hold up to \(spec.maxRules) rules."; return nil }
        var id: String?
        change { k in id = CadSketchRules.apply(offer.rule, operands: offer.operands, to: &k, limit: spec.maxRules) }
        if offer.rule.hasValue { selectedRule = id; selection = [] } else { selection = [] }
        return id
    }

    /// A measurement's number, typed. Kept inside the hub's range for that rule.
    func setValue(_ ruleID: String, _ v: Double) {
        guard let i = sketch.rules.firstIndex(where: { $0.id == ruleID }), v.isFinite else { return }
        let s = spec.rule(sketch.rules[i].type)
        var x = v
        if let lo = s?.min { x = max(x, lo) }
        if let hi = s?.max { x = min(x, hi) }
        change { $0.rules[i].value = x }
    }

    /// The selected points, entities and rule taken away, with every rule that named them and their links.
    func deleteSelection() {
        var ids = Set(selection)
        if let r = selectedRule { ids.insert(r) }
        guard !ids.isEmpty else { return }
        var gone = Set<String>()
        change { gone = $0.remove(ids) }
        for r in gone { links[r] = nil }
        selection = []; selectedRule = nil
    }

    var canDelete: Bool { !selection.isEmpty || selectedRule != nil }

    // MARK: Links to variables

    func formula(for ruleID: String) -> String? { links[ruleID] }

    /// Follow a formula (a variable's name is the simplest one), or nil to stop following. When the variable's value is known
    /// the measurement takes it straight away, so the drawing moves now rather than on the next build.
    func link(_ ruleID: String, to formula: String?) {
        let f = formula?.trimmingCharacters(in: .whitespaces)
        links[ruleID] = (f?.isEmpty ?? true) ? nil : f
        if let f, let v = variables.first(where: { $0.name == f })?.value { setValue(ruleID, v) }
        else { objectWillChange.send() }
    }

    /// "Make this number a variable": a new variable holding the measurement's number, which the measurement then follows.
    func makeVariable(_ name: String, from ruleID: String) {
        guard let v = sketch.rule(ruleID)?.value else { return }
        let made = CadVariable(name: name, value: v)
        variables.append(made); madeVariables.append(made)
        link(ruleID, to: name)
    }

    // MARK: Drawing tools

    func cancelPending() { lineStart = nil; pendingCentre = nil; pendingArc = []; rubberBand = nil }

    /// A tap with the line tool: the first places the start, each next one draws a line to it and carries on from there, and a
    /// tap on a point that already has a line joins to it and finishes. `reuse` is an existing point the tap landed on. The start
    /// is only added with the first line, so undo never leaves a lone point behind.
    func lineTap(_ p: SIMD2<Double>, reuse: String?) {
        guard let start = lineStart else {
            lineStart = reuse.map { .point($0) } ?? .pending(allowed(p, snapToGrid: true))
            return
        }
        var newPoints = reuse == nil ? 1 : 0
        if case .pending = start { newPoints += 1 }
        guard limitsAllow(points: newPoints, entities: 1) else { return }
        var end = ""
        change { k in
            let a: String
            switch start {
            case .point(let id): a = id
            case .pending(let q): a = k.addPoint(q)
            }
            end = k.addPoint(allowed(p, snapToGrid: true), reuse: reuse)
            if let l = k.addLine(from: a, to: end) { self.inferLevel(&k, line: l) }
        }
        if let reuse, sketch.entities.filter({ $0.pointIDs.contains(reuse) }).count > 1 {
            lineStart = nil
        } else if !end.isEmpty {
            lineStart = .point(end)
        }
    }

    enum LineStart: Equatable { case point(String), pending(SIMD2<Double>) }

    /// Where the line being drawn starts, for the canvas.
    var lineStartPosition: SIMD2<Double>? {
        switch lineStart {
        case .point(let id)?: return sketch.points[id]
        case .pending(let q)?: return q
        case nil: return nil
        }
    }

    /// A line drawn with a drag: start to end in one go.
    func lineDrag(from a: SIMD2<Double>, reuseA: String?, to b: SIMD2<Double>, reuseB: String?) {
        guard limitsAllow(points: (reuseA == nil ? 1 : 0) + (reuseB == nil ? 1 : 0), entities: 1) else { return }
        change { k in
            let pa = k.addPoint(allowed(a, snapToGrid: true), reuse: reuseA)
            let pb = k.addPoint(allowed(b, snapToGrid: true), reuse: reuseB)
            if let l = k.addLine(from: pa, to: pb) { self.inferLevel(&k, line: l) }
        }
        lineStart = nil; rubberBand = nil
    }

    /// A line within 4 degrees of level or upright is made exactly so, with the rule that keeps it so, as CAD tools do.
    private func inferLevel(_ k: inout CadSketch, line: String) {
        guard snap, let e = k.entity(line), let a = e.a, let b = e.b, let pa = k.point(a), let pb = k.point(b) else { return }
        let d = pb - pa
        guard simd_length(d) > 0.5 else { return }
        let deg = abs(atan2(d.y, d.x) * 180 / .pi)
        let level = deg < 4 || deg > 176, upright = abs(deg - 90) < 4
        let has = { (t: String) in self.spec.rule(t) != nil }
        if level, has("horizontal") {
            k.points[b]?.y = pa.y
            k.addRule("horizontal", on: line)
        } else if upright, has("vertical") {
            k.points[b]?.x = pa.x
            k.addRule("vertical", on: line)
        }
    }

    /// Circle: a tap for the centre, a tap on the edge. (A drag from the centre outwards does both.)
    func circleTap(_ p: SIMD2<Double>, reuse: String?) {
        guard let c = pendingCentre else {
            pendingCentre = reuse.flatMap { sketch.points[$0] } ?? allowed(p, snapToGrid: true)
            pendingCentreReuse = reuse
            return
        }
        circleDrag(centre: c, reuse: pendingCentreReuse, edge: p)
    }
    private var pendingCentreReuse: String?

    func circleDrag(centre c: SIMD2<Double>, reuse: String?, edge: SIMD2<Double>) {
        defer { pendingCentre = nil; pendingCentreReuse = nil; rubberBand = nil }
        var r = simd_length(edge - c)
        if snap { r = (r * 2).rounded() / 2 }
        guard r >= 0.5, limitsAllow(points: reuse == nil ? 1 : 0, entities: 1) else { return }
        if spec.isHalfSection, c.x - r < 0 { note = "On a half cross-section nothing may cross the middle line." }
        change { k in
            let id = k.addPoint(allowed(c, snapToGrid: true), reuse: reuse)
            k.addCircle(centre: id, r: r)
        }
    }

    /// Arc: the centre, where it starts, where it ends; it runs anticlockwise from start to end.
    func arcTap(_ p: SIMD2<Double>, reuse: String?) {
        let q = reuse.flatMap { sketch.points[$0] } ?? allowed(p, snapToGrid: true)
        pendingArc.append(q)
        arcReuse.append(reuse)
        guard pendingArc.count == 3 else { return }
        defer { pendingArc = []; arcReuse = [] }
        guard limitsAllow(points: arcReuse.filter { $0 == nil }.count, entities: 1) else { return }
        let pts = pendingArc, re = arcReuse
        change { k in
            let c = k.addPoint(pts[0], reuse: re[0]), a = k.addPoint(pts[1], reuse: re[1]), b = k.addPoint(pts[2], reuse: re[2])
            k.addArc(centre: c, from: a, to: b)
        }
    }
    private var arcReuse: [String?] = []

    /// What the drawing has that the hub's `draws` will not take, in words: a path that closes or has a circle, or more than one
    /// outline where the hub wants exactly one. An outline still being drawn (open) is NOT reported: that is drawing, not a
    /// mistake, and the hub says so in its own words if it is built that way. (The Mac's first editor warned "join the ends" on
    /// a sweep's path, which must never be joined.)
    var shapeNote: String? {
        if spec.isPath {
            if sketch.entities.contains(where: { $0.type == "circle" }) { return "A path cannot have a circle in it. \(spec.shapeWords.capitalizedFirst)." }
            if !CadSketchOutlines.loops(sketch).isEmpty { return "A path has two free ends; this one closes on itself. \(spec.shapeWords.capitalizedFirst)." }
            return nil
        }
        if spec.draws == "outline", CadSketchOutlines.loops(sketch).count > 1 {
            return "This needs exactly one closed outline: no holes and no separate pieces."
        }
        return nil
    }

    /// What the current tool wants next, in words.
    var hint: String {
        switch tool {
        case .select:
            if selection.isEmpty && selectedRule == nil { return "Tap points or lines to choose them; drag a point to move it. Tap a number to change it." }
            return offered.isEmpty ? "No rule fits what is chosen. Choose something else, or tap empty space to start again." : "Choose a rule for what is chosen."
        case .line: return lineStart == nil ? "Tap where the line starts, or drag it out." : "Tap where it goes. Tap an existing point to join it and finish."
        case .circle: return pendingCentre == nil ? "Tap the centre, then a point on the edge, or drag outwards from the centre." : "Tap a point on the edge."
        case .arc:
            switch pendingArc.count {
            case 0: return "Tap the centre of the arc."
            case 1: return "Tap where the arc starts."
            default: return "Tap where it ends. Arcs run anticlockwise."
            }
        }
    }

    func setRubberBand(_ from: SIMD2<Double>?, _ to: SIMD2<Double>?) {
        if let from, let to { rubberBand = (from, to) } else { rubberBand = nil }
    }

    private func limitsAllow(points: Int, entities: Int) -> Bool {
        if sketch.points.count + points > spec.maxPoints { note = "A sketch can hold up to \(spec.maxPoints) points."; return false }
        if sketch.entities.count + entities > spec.maxEntities { note = "A sketch can hold up to \(spec.maxEntities) lines, arcs and circles."; return false }
        note = nil
        return true
    }

    // MARK: Hit testing

    /// What is under a finger at `s` (screen points). Numbers first, then rule marks, then points, then lines and curves.
    func hit(_ s: CGPoint, frame f: SketchFrame, dimensions: [CadSketchLayout.Dimension], glyphs: [CadSketchLayout.Glyph]) -> Hit {
        if let d = dimensions.first(where: { $0.rect.insetBy(dx: -4, dy: -4).contains(s) }) { return .dimension(d.id) }
        if let g = glyphs.first(where: { $0.rect.insetBy(dx: -3, dy: -3).contains(s) }) { return .glyph(g.id) }
        if let p = nearestPoint(s, frame: f, within: 22) { return .point(p) }
        var best: (String, CGFloat)?
        for e in sketch.entities {
            guard let d = distance(s, to: e, frame: f), d < 16 else { continue }
            if best == nil || d < best!.1 { best = (e.id, d) }
        }
        return best.map { .entity($0.0) } ?? .none
    }

    func nearestPoint(_ s: CGPoint, frame f: SketchFrame, within tol: CGFloat, except: String? = nil) -> String? {
        var best: (String, CGFloat)?
        for (id, p) in sketch.points where id != except {
            let q = f.screen(p), d = hypot(q.x - s.x, q.y - s.y)
            if d <= tol, best == nil || d < best!.1 { best = (id, d) }
        }
        return best?.0
    }

    /// How far the screen point `s` is from an entity, in screen points.
    func distance(_ s: CGPoint, to e: CadSketch.Entity, frame f: SketchFrame) -> CGFloat? {
        switch e.type {
        case "line":
            guard let (a, b) = sketch.ends(e.id) else { return nil }
            let p = f.screen(a), q = f.screen(b)
            let dx = q.x - p.x, dy = q.y - p.y, l2 = dx * dx + dy * dy
            guard l2 > 0 else { return hypot(s.x - p.x, s.y - p.y) }
            let t = max(0, min(1, ((s.x - p.x) * dx + (s.y - p.y) * dy) / l2))
            return hypot(s.x - (p.x + t * dx), s.y - (p.y + t * dy))
        case "circle", "arc":
            guard let c = sketch.point(e.centre), let r = sketch.radius(of: e) else { return nil }
            let cs = f.screen(c), d = hypot(s.x - cs.x, s.y - cs.y)
            if e.type == "arc", let pa = sketch.point(e.a), let pb = sketch.point(e.b) {
                let m = f.mm(s)
                let t = atan2(m.y - c.y, m.x - c.x), t0 = atan2(pa.y - c.y, pa.x - c.x)
                var t1 = atan2(pb.y - c.y, pb.x - c.x)
                while t1 <= t0 { t1 += 2 * .pi }
                var tt = t
                while tt < t0 { tt += 2 * .pi }
                if tt > t1 { return nil }
            }
            return abs(d - CGFloat(r) * f.scale)
        default:
            return nil
        }
    }
}
