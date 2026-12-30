import ClaudeTabUI
import SwiftUI
import simd

/// THE CONSTRAINED SKETCH EDITOR, opened from a sketch field of a step (an extrude's outline, a revolve's half cross-section).
///
/// It is drawn the way a CAD sketch is: the millimetre grid the sketch pad uses (`SketchGrid`), lines, arcs and circles, each
/// measurement as a real dimension ON the drawing with its number in a label you tap to type a new one, and a mark by every
/// rule. What the hub's solver says is shown on the drawing itself: points that can still move are orange, rules that cannot
/// all be true are red with their sentence, and the badge at the top is the hub's own words ("2 more measurements or rules
/// would fix this sketch completely").
///
/// Tools: choose (tap to choose points and lines, drag a point to move it, drag a circle's edge to size it, drag empty space to
/// pan, pinch to zoom), line, arc and circle. The rules palette offers only the rules that fit what is chosen, from the hub's own
/// rule table. Nothing is sent while a finger moves; the solver is asked when it lifts.
struct CadSketchEditorView: View {
    let title: String
    @StateObject private var model: CadSketchEditorModel
    /// The sketch, its measurement links (rule id -> formula) and any variables made here, when Done is pressed.
    let onDone: (CadSketch, [String: String], [CadVariable]) -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var zoom: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1
    @State private var pan: CGSize = .zero
    @State private var panStart: CGSize?
    @State private var gesture: Gesture?
    @State private var editingRule: EditedRule?
    @State private var linkingRule: EditedRule?
    @State private var showRules = false
    @State private var home: (min: SIMD2<Double>, max: SIMD2<Double>)?

    enum Gesture: Equatable {
        case point(String), radius(String), pan, draw(SIMD2<Double>, String?), tap
    }

    struct EditedRule: Identifiable { let id: String }

    init(title: String, model: @autoclosure @escaping () -> CadSketchEditorModel,
         onDone: @escaping (CadSketch, [String: String], [CadVariable]) -> Void) {
        self.title = title
        let m = model()
        _model = StateObject(wrappedValue: m)
        _home = State(initialValue: m.sketch.bounds)
        self.onDone = onDone
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                badge
                AppSegmentedPicker("View", selection: $showRules) {
                    Text("Draw").tag(false)
                    Text("Rules").tag(true)
                }
                .padding(.horizontal, Theme.pad).padding(.top, 6)
                .accessibilityIdentifier("cadSketchMode")
                if showRules { rulesList } else { canvas }
                conflicts
                palette
                toolbarRow
            }
            .ppScreen()
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Cancel") { dismiss() }.accessibilityIdentifier("cadSketchCancel")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { onDone(model.sketch, model.links, model.madeVariables); dismiss() }
                        .accessibilityIdentifier("cadSketchDone")
                }
            }
        }
        .interactiveDismissDisabled()
        .onAppear { if model.solution == nil { model.scheduleSolve() } }
        .sheet(item: $editingRule) { r in valueSheet(r.id) }
        .sheet(item: $linkingRule) { r in linkSheet(r.id) }
    }

    // MARK: The badge

    private var badgeColour: Color {
        switch model.state {
        case "exact": return Theme.success
        case "under": return Theme.external
        case "over", "failed": return Theme.danger
        default: return Theme.muted
        }
    }

    private var badge: some View {
        HStack(alignment: .top, spacing: 8) {
            if model.solving { ProgressView().controlSize(.mini).tint(Theme.mark) }
            else {
                Image(systemName: model.state == "exact" ? "checkmark.seal.fill" : (model.state == "under" ? "circle.dashed" : "exclamationmark.triangle.fill"))
                    .foregroundStyle(badgeColour)
            }
            Text(model.badge).font(.ppCaptionSemi).foregroundStyle(model.state == nil ? Theme.muted : Theme.text)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityIdentifier("cadSketchBadgeText")
            if let dof = model.solution?.dof, model.state == "under" {
                Text("\(dof)").font(.ppCaptionSemi.monospacedDigit()).foregroundStyle(Theme.onMark)
                    .frame(minWidth: 22, minHeight: 22).background(Circle().fill(Theme.external))
                    .accessibilityLabel("\(dof) more needed")
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(badgeColour.opacity(0.12)))
        .padding(.horizontal, Theme.pad).padding(.top, 8)
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("cadSketchBadge")
        .uiProbe("cadSketchBadge")
    }

    // MARK: The canvas

    /// THE DRAWING IS FITTED FROM THE FIRST FRAME, not adjusted after it appears: the view the customer sees first is the one
    /// laid out, so nothing jumps on opening. `home` is the box the view is fitted to (the sketch as opened, or as it was when
    /// Fit was pressed); pinch and pan are applied on top of it.
    private func frame(in size: CGSize) -> SketchFrame {
        var lo = home?.min ?? SIMD2(-40, -40), hi = home?.max ?? SIMD2(40, 40)
        if model.spec.isHalfSection { lo.x = min(lo.x, 0) }              // the middle line stays in view
        let w = max(hi.x - lo.x, 20), h = max(hi.y - lo.y, 20)
        let fitScale = max(0.05, min(size.width * 0.62 / CGFloat(w), size.height * 0.62 / CGFloat(h)))
        let scale = fitScale * min(max(zoom * pinch, 0.1), 20)
        let mid = (lo + hi) / 2
        return SketchFrame(scale: scale, origin: CGPoint(x: size.width / 2 - CGFloat(mid.x) * scale + pan.width,
                                                         y: size.height / 2 + CGFloat(mid.y) * scale + pan.height))
    }

    /// Back to the whole drawing as it is now.
    private func fit() { home = model.sketch.bounds; zoom = 1; pan = .zero }

    private var formulas: [String: String] { model.links }

    private var canvas: some View {
        GeometryReader { geo in
            let f = frame(in: geo.size)
            let dims = CadSketchLayout.dimensions(model.sketch, frame: f, formulas: formulas)
            let glyphs = CadSketchLayout.glyphs(model.sketch, frame: f)
            ZStack(alignment: .topLeading) {
                Canvas { ctx, size in draw(ctx, size, f, dims, glyphs) }
                    .contentShape(Rectangle())
                    .gesture(
                        DragGesture(minimumDistance: 0)
                            .onChanged { v in dragChanged(v, f, dims, glyphs) }
                            .onEnded { v in dragEnded(v, f, dims, glyphs) }
                    )
                    .simultaneousGesture(
                        MagnifyGesture()
                            .updating($pinch) { value, state, _ in state = value.magnification }
                            .onEnded { value in zoom = min(max(zoom * value.magnification, 0.1), 20) }
                    )
                    .accessibilityElement(children: .ignore)
                    .accessibilityIdentifier("cadSketchCanvas")
                    .accessibilityLabel("Sketch. Use the Rules view to read and change every rule and measurement.")
                // ONE ELEMENT PER DIMENSION, on its label: VoiceOver reads and changes each number, and a hosted test can find it.
                ForEach(dims) { d in
                    // Measured and described at its own size, THEN placed: a probe after `.position` would report the canvas.
                    Color.clear.frame(width: d.rect.width, height: d.rect.height)
                        .accessibilityElement()
                        .accessibilityLabel("Measurement \(d.id), \(d.text). Double tap to change it.")
                        .accessibilityAction { editingRule = EditedRule(id: d.id) }
                        .uiProbe("cadSketchDim-\(d.id)")
                        .position(x: d.rect.midX, y: d.rect.midY)
                        .allowsHitTesting(false)
                }
                // And one per point, which VoiceOver reads with whether it can still move.
                ForEach(model.sketch.pointIDs, id: \.self) { id in
                    if let p = model.sketch.points[id] {
                        Color.clear.frame(width: 14, height: 14)
                            .accessibilityElement()
                            .accessibilityLabel("Point \(id)\(model.isFree(id) ? ", can still move" : "")")
                            .uiProbe("cadSketchPoint-\(id)")
                            .position(f.screen(p))
                            .allowsHitTesting(false)
                    }
                }
            }
            .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(Theme.surface))
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.border, lineWidth: 1))
            .overlay(alignment: .bottomLeading) {
                let warning = model.note ?? model.shapeNote
                Text(warning ?? model.hint).font(.ppMicro).foregroundStyle(warning == nil ? Theme.muted : Theme.danger)
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(Capsule().fill(Theme.surface.opacity(0.92)))
                    .padding(8)
                    .allowsHitTesting(false)
                    .accessibilityIdentifier("cadSketchHint")
            }
        }
        .padding(.horizontal, Theme.pad).padding(.vertical, 8)
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize, _ f: SketchFrame,
                      _ dims: [CadSketchLayout.Dimension], _ glyphs: [CadSketchLayout.Glyph]) {
        SketchGrid.draw(ctx, size, f)
        let k = model.sketch
        // The axes through (0, 0). On a half cross-section the upright one is the line the shape spins round, and says so.
        var xAxis = Path(); xAxis.move(to: CGPoint(x: 0, y: f.origin.y)); xAxis.addLine(to: CGPoint(x: size.width, y: f.origin.y))
        ctx.stroke(xAxis, with: .color(Theme.muted.opacity(0.5)), lineWidth: 1)
        var yAxis = Path(); yAxis.move(to: CGPoint(x: f.origin.x, y: 0)); yAxis.addLine(to: CGPoint(x: f.origin.x, y: size.height))
        let half = model.spec.isHalfSection
        ctx.stroke(yAxis, with: .color(half ? Theme.mark : Theme.muted.opacity(0.5)),
                   style: StrokeStyle(lineWidth: half ? 2 : 1, dash: half ? [6, 4] : []))
        if half {
            ctx.draw(Text("middle line: the shape spins round this").font(.ppMicro).foregroundColor(Theme.markStrong),
                     at: CGPoint(x: f.origin.x + 8, y: 14), anchor: .leading)
            ctx.fill(Path(CGRect(x: 0, y: 0, width: max(0, f.origin.x), height: size.height)), with: .color(Theme.muted.opacity(0.06)))
        }

        // The inside, shaded, so what will be solid can be seen (and, on a side sketch, the mirror image, faint).
        // A path is a line, never an inside: nothing is shaded.
        let loops = model.spec.isPath ? [] : CadSketchOutlines.loops(k)
        var fill = Path()
        for l in loops { fill.addLines(l.map(f.screen)); fill.closeSubpath() }
        ctx.fill(fill, with: .color(Theme.mark.opacity(0.13)), style: FillStyle(eoFill: true))
        if half {
            var mirror = Path()
            for l in loops { mirror.addLines(l.map { f.screen(SIMD2(-$0.x, $0.y)) }); mirror.closeSubpath() }
            ctx.stroke(mirror, with: .color(Theme.mark.opacity(0.3)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
        }

        // Lines, arcs, circles.
        let chosen = Set(model.selection)
        let conflictOperands = Set(model.conflictSentences.flatMap { k.rule($0.id)?.operands ?? [] })
        for e in k.entities {
            var p = Path()
            switch e.type {
            case "line":
                guard let (a, b) = k.ends(e.id) else { continue }
                p.move(to: f.screen(a)); p.addLine(to: f.screen(b))
            case "arc":
                guard let pts = CadSketchOutlines.arcPath(k, e) else { continue }
                p.addLines(pts.map(f.screen))
            case "circle":
                guard let c = k.point(e.centre), let r = e.r else { continue }
                let cs = f.screen(c), rs = CGFloat(r) * f.scale
                p.addEllipse(in: CGRect(x: cs.x - rs, y: cs.y - rs, width: 2 * rs, height: 2 * rs))
            default: continue
            }
            let free = model.isFree(e.id)
            let colour = conflictOperands.contains(e.id) ? Theme.danger : (chosen.contains(e.id) ? Theme.mark : (free ? Theme.external : Theme.text))
            if chosen.contains(e.id) { ctx.stroke(p, with: .color(Theme.mark.opacity(0.3)), style: StrokeStyle(lineWidth: 9, lineCap: .round)) }
            ctx.stroke(p, with: .color(colour), style: StrokeStyle(lineWidth: 2.2, lineCap: .round, lineJoin: .round))
        }

        // What is being drawn.
        if let rb = model.rubberBand {
            var p = Path()
            if model.tool == .circle {
                let c = f.screen(rb.from), r = CGFloat(simd_length(rb.to - rb.from)) * f.scale
                p.addEllipse(in: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r))
            } else { p.move(to: f.screen(rb.from)); p.addLine(to: f.screen(rb.to)) }
            ctx.stroke(p, with: .color(Theme.mark), style: StrokeStyle(lineWidth: 2, dash: [5, 4]))
            let len = simd_length(rb.to - rb.from)
            ctx.draw(Text(ShapeFormat.number((len * 10).rounded() / 10) + " mm").font(.ppMicro).foregroundColor(Theme.markStrong),
                     at: CGPoint(x: f.screen(rb.to).x + 10, y: f.screen(rb.to).y - 14), anchor: .leading)
        }
        for q in [model.lineStartPosition, model.pendingCentre].compactMap({ $0 }) + model.pendingArc {
            let s = f.screen(q)
            ctx.stroke(Path(ellipseIn: CGRect(x: s.x - 9, y: s.y - 9, width: 18, height: 18)), with: .color(Theme.mark),
                       style: StrokeStyle(lineWidth: 2, dash: [3, 2]))
        }

        // Rule marks.
        for g in glyphs {
            let conflict = model.isConflict(g.id), selected = model.selectedRule == g.id
            let box = Path(roundedRect: g.rect, cornerRadius: 5)
            ctx.fill(box, with: .color(conflict ? Theme.danger : (selected ? Theme.mark : Theme.chartSurface)))
            ctx.draw(Text(g.text).font(.system(size: 11, weight: .bold)).foregroundColor(conflict || selected ? Theme.onMark : Theme.darkGrey),
                     at: g.at)
        }

        // Dimensions: extension lines, the dimension line with arrows, the number in a label.
        for d in dims {
            let conflict = model.isConflict(d.id), selected = model.selectedRule == d.id
            let linked = formulas[d.id] != nil
            let ink = conflict ? Theme.danger : (selected ? Theme.mark : Theme.darkGrey)
            for line in d.lines {
                var p = Path(); p.addLines(line)
                ctx.stroke(p, with: .color(ink.opacity(0.85)), lineWidth: 1)
            }
            if let a = d.arc {
                var p = Path()
                p.addArc(center: a.centre, radius: a.radius, startAngle: .radians(-a.from), endAngle: .radians(-a.to), clockwise: true)
                ctx.stroke(p, with: .color(ink.opacity(0.85)), lineWidth: 1)
            }
            for arrow in d.arrows { ctx.fill(Self.arrowHead(arrow.tip, arrow.dir), with: .color(ink)) }
            let box = Path(roundedRect: d.rect, cornerRadius: 7)
            ctx.fill(box, with: .color(conflict ? Theme.danger.opacity(0.14) : (selected ? Theme.tintMark : Theme.surface)))
            ctx.stroke(box, with: .color(conflict ? Theme.danger : (linked ? Theme.purple : (selected ? Theme.mark : Theme.border))),
                       lineWidth: conflict || selected || linked ? 1.5 : 1)
            ctx.draw(Text(d.text).font(.ppCaptionSemi.monospacedDigit()).foregroundColor(conflict ? Theme.danger : (linked ? Theme.purple : Theme.text)),
                     at: d.label)
        }

        // Points: held ones dark, ones that can still move orange, chosen ones blue.
        for (id, p) in k.points {
            let s = f.screen(p)
            let sel = chosen.contains(id), free = model.isFree(id)
            let r: CGFloat = sel ? 7 : 5
            let dot = Path(ellipseIn: CGRect(x: s.x - r, y: s.y - r, width: 2 * r, height: 2 * r))
            ctx.fill(dot, with: .color(sel ? Theme.mark : (free ? Theme.external : Theme.text)))
            ctx.stroke(dot, with: .color(Theme.surface), lineWidth: 1.5)
        }
    }

    static func arrowHead(_ tip: CGPoint, _ dir: CGVector) -> Path {
        let l = max(hypot(dir.dx, dir.dy), 0.001), ux = dir.dx / l, uy = dir.dy / l
        var p = Path()
        p.move(to: tip)
        p.addLine(to: CGPoint(x: tip.x - ux * 8 - uy * 3.5, y: tip.y - uy * 8 + ux * 3.5))
        p.addLine(to: CGPoint(x: tip.x - ux * 8 + uy * 3.5, y: tip.y - uy * 8 - ux * 3.5))
        p.closeSubpath()
        return p
    }

    // MARK: Gestures

    private func dragChanged(_ v: DragGesture.Value, _ f: SketchFrame, _ dims: [CadSketchLayout.Dimension], _ glyphs: [CadSketchLayout.Glyph]) {
        let moved = hypot(v.translation.width, v.translation.height)
        if gesture == nil {
            let start = v.startLocation
            switch model.tool {
            case .select:
                switch model.hit(start, frame: f, dimensions: dims, glyphs: glyphs) {
                case .point(let id): gesture = .point(id); model.beginDrag(id)
                case .entity(let id) where model.sketch.entity(id)?.type == "circle": gesture = .radius(id); model.beginDrag(id)
                case .dimension, .glyph: gesture = .tap
                default: gesture = .pan; panStart = pan
                }
            case .line, .circle:
                let reuse = model.nearestPoint(start, frame: f, within: 20)
                let p = reuse.flatMap { model.sketch.points[$0] } ?? model.allowed(f.mm(start), snapToGrid: true)
                gesture = .draw(p, reuse)
            case .arc:
                gesture = .tap
            }
        }
        guard moved > 4 else { return }
        switch gesture {
        case .point(let id): model.drag(id, to: f.mm(v.location))
        case .radius(let id): model.dragRadius(id, to: f.mm(v.location))
        case .pan:
            if let s = panStart { pan = CGSize(width: s.width + v.translation.width, height: s.height + v.translation.height) }
        case .draw(let from, _):
            let reuse = model.nearestPoint(v.location, frame: f, within: 20)
            model.setRubberBand(from, reuse.flatMap { model.sketch.points[$0] } ?? model.allowed(f.mm(v.location), snapToGrid: true))
        default: break
        }
    }

    private func dragEnded(_ v: DragGesture.Value, _ f: SketchFrame, _ dims: [CadSketchLayout.Dimension], _ glyphs: [CadSketchLayout.Glyph]) {
        defer { gesture = nil; panStart = nil }
        let isTap = hypot(v.translation.width, v.translation.height) <= 8
        let reuse = model.nearestPoint(v.location, frame: f, within: 20)
        let here = model.allowed(f.mm(v.location), snapToGrid: true)
        switch gesture {
        case .point(let id):
            if isTap { model.endDrag(); model.toggle(id) } else { model.endDrag() }
        case .radius(let id):
            if isTap { model.endDrag(); model.toggle(id) } else { model.endDrag() }
        case .pan, .tap:
            guard isTap, model.tool == .select || model.tool == .arc else { return }
            if model.tool == .arc { model.arcTap(here, reuse: reuse); return }
            switch model.hit(v.location, frame: f, dimensions: dims, glyphs: glyphs) {
            case .dimension(let id): model.selectRule(id); editingRule = EditedRule(id: id)
            case .glyph(let id): model.selectRule(id)
            case .point(let id), .entity(let id): model.toggle(id)
            case .none: model.clearSelection()
            }
        case .draw(let from, let fromReuse):
            model.setRubberBand(nil, nil)
            if model.tool == .line {
                if isTap { model.lineTap(here, reuse: reuse) }
                else { model.lineDrag(from: from, reuseA: fromReuse, to: reuse.flatMap { model.sketch.points[$0] } ?? here, reuseB: reuse) }
            } else {
                if isTap { model.circleTap(here, reuse: reuse) }
                else { model.circleDrag(centre: from, reuse: fromReuse, edge: here) }
            }
        case nil: break
        }
    }

    // MARK: Conflicts

    @ViewBuilder private var conflicts: some View {
        let list = model.conflictSentences
        if !list.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(list, id: \.id) { c in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.danger).font(.caption)
                        Text(c.text).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        Button("Remove") { model.selectRule(c.id); model.deleteSelection() }
                            .font(.ppCaptionSemi).tint(Theme.danger).buttonStyle(.borderless)
                            .accessibilityIdentifier("cadSketchRemoveConflict-\(c.id)")
                    }
                    .uiProbe("cadSketchConflict-\(c.id)")
                }
            }
            .padding(10)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.danger.opacity(0.08)))
            .padding(.horizontal, Theme.pad).padding(.bottom, 6)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("cadSketchConflicts")
        }
    }

    // MARK: The rules palette

    /// A short name for a rule's chip. The hub's own sentence is the chip's hint and the Rules view's text.
    static func chipName(_ type: String) -> String {
        switch type {
        case "distance_x": return "Across"
        case "distance_y": return "Back"
        case "point_on": return "On"
        case "coincident": return "Join"
        default: return type.replacingOccurrences(of: "_", with: " ").capitalizedFirst
        }
    }

    @ViewBuilder private var palette: some View {
        if let id = model.selectedRule, let r = model.sketch.rule(id) {
            HStack(spacing: 8) {
                Text(model.describe(r)).font(.ppCaption).foregroundStyle(Theme.text).lineLimit(2)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if r.value != nil {
                    Button { editingRule = EditedRule(id: id) } label: { Image(systemName: "number") }
                        .buttonStyle(.bordered).accessibilityLabel("Change the number").accessibilityIdentifier("cadSketchEditValue")
                    if model.variablesSpec != nil {
                        CadLinkChip(formula: model.formula(for: id), action: { linkingRule = EditedRule(id: id) }, identifier: "cadSketchLink")
                    }
                }
                Button(role: .destructive) { model.deleteSelection() } label: { Image(systemName: "trash") }
                    .buttonStyle(.bordered).accessibilityLabel("Remove this rule").accessibilityIdentifier("cadSketchDeleteRule")
            }
            .padding(.horizontal, Theme.pad).padding(.bottom, 6)
        } else if !model.selection.isEmpty {
            let offers = model.offered
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    if offers.isEmpty {
                        Text("No rule fits what is chosen.").font(.ppCaption).foregroundStyle(Theme.muted)
                    }
                    ForEach(offers, id: \.rule.type) { o in
                        Button {
                            if let id = model.apply(o), o.rule.hasValue { editingRule = EditedRule(id: id) }
                        } label: {
                            HStack(spacing: 5) {
                                Text(o.rule.hasValue ? "↔" : CadSketchLayout.symbol(o.rule.type)).font(.system(size: 12, weight: .bold))
                                Text(Self.chipName(o.rule.type)).font(.ppCaptionSemi)
                            }
                            .padding(.horizontal, 12).padding(.vertical, 8)
                            .background(Capsule().fill(o.rule.hasValue ? Theme.tintMark : Theme.chartSurface))
                            .foregroundStyle(Theme.text)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(Self.chipName(o.rule.type))
                        .accessibilityHint(o.rule.what)
                        .accessibilityIdentifier("cadSketchRule-\(o.rule.type)")
                        .uiProbe("cadSketchRule-\(o.rule.type)")
                    }
                }
                .padding(.horizontal, Theme.pad)
            }
            .padding(.bottom, 6)
            .accessibilityIdentifier("cadSketchPalette")
        }
    }

    // MARK: Tools

    private var toolbarRow: some View {
        VStack(spacing: 8) {
            AppSegmentedPicker("Tool", selection: $model.tool) {
                Label("Choose", systemImage: "hand.point.up.left").tag(CadSketchEditorModel.Tool.select)
                Label("Line", systemImage: "line.diagonal").tag(CadSketchEditorModel.Tool.line)
                Label("Arc", systemImage: "arrow.counterclockwise").tag(CadSketchEditorModel.Tool.arc)
                Label("Circle", systemImage: "circle").tag(CadSketchEditorModel.Tool.circle)
            }
            .accessibilityIdentifier("cadSketchTool")
            HStack(spacing: 10) {
                tool("arrow.uturn.backward", "Undo", enabled: model.canUndo) { model.undo() }
                tool("arrow.uturn.forward", "Redo", enabled: model.canRedo) { model.redo() }
                tool("trash", "Delete", enabled: model.canDelete) { model.deleteSelection() }
                tool(model.snap ? "squareshape.dotted.squareshape" : "squareshape", model.snap ? "Snap on" : "Snap off", enabled: true) { model.snap.toggle() }
                tool("arrow.up.left.and.down.right.magnifyingglass", "Fit", enabled: true) { withAnimation { fit() } }
            }
        }
        .padding(.horizontal, Theme.pad).padding(.bottom, 10)
    }

    private func tool(_ symbol: String, _ label: String, enabled: Bool, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 17, weight: .semibold))
                .frame(maxWidth: .infinity, minHeight: 40)
                .background(Capsule().fill(Theme.chartSurface))
                .foregroundStyle(enabled ? Theme.text : Theme.muted.opacity(0.5))
        }
        .disabled(!enabled)
        .accessibilityLabel(label)
        .accessibilityIdentifier("cadSketchTool-\(label)")
    }

    // MARK: Rules view

    private var rulesList: some View {
        List {
            Section("Rules and measurements") {
                if model.sketch.rules.isEmpty { Text("No rules yet. Choose points or lines in the drawing, then a rule.").font(.ppCaption).foregroundStyle(Theme.muted) }
                ForEach(model.sketch.rules) { r in
                    HStack(alignment: .top) {
                        Text(model.describe(r)).font(.ppCaption).foregroundStyle(model.isConflict(r.id) ? Theme.danger : Theme.text)
                        Spacer(minLength: 6)
                        if r.value != nil {
                            Button(ShapeFormat.number(((r.value ?? 0) * 100).rounded() / 100)) { editingRule = EditedRule(id: r.id) }
                                .font(.ppCaptionSemi.monospacedDigit()).buttonStyle(.bordered)
                        }
                    }
                    .swipeActions { Button(role: .destructive) { model.selectRule(r.id); model.deleteSelection() } label: { Label("Remove", systemImage: "trash") } }
                }
            }
            Section("Drawn") {
                ForEach(model.sketch.entities) { e in
                    Text("\(e.id): \(model.spec.entity(e.type)?.what ?? e.type) (\(e.pointIDs.joined(separator: ", "))\(e.r.map { ", radius \(ShapeFormat.number(($0 * 100).rounded() / 100)) mm" } ?? ""))")
                        .font(.ppCaption).foregroundStyle(model.isFree(e.id) ? Theme.external : Theme.text)
                }
                ForEach(model.sketch.pointIDs, id: \.self) { id in
                    if let p = model.sketch.points[id] {
                        Text("\(id): across \(ShapeFormat.number((p.x * 100).rounded() / 100)), back \(ShapeFormat.number((p.y * 100).rounded() / 100)) mm\(model.isFree(id) ? " (can still move)" : "")")
                            .font(.ppCaption).foregroundStyle(model.isFree(id) ? Theme.external : Theme.muted)
                    }
                }
            }
            Section {
                if !model.spec.shapeWords.isEmpty { Text(model.spec.shapeWords.capitalizedFirst + ".").font(.ppCaption).foregroundStyle(Theme.muted) }
                if !model.spec.axes.isEmpty { Text(model.spec.axes.capitalizedFirst + ".").font(.ppCaption).foregroundStyle(Theme.muted) }
            }
        }
        .listStyle(.insetGrouped)
        .scrollContentBackground(.hidden)
        .accessibilityIdentifier("cadSketchRules")
    }

    // MARK: Sheets

    private func valueSheet(_ id: String) -> some View {
        let r = model.sketch.rule(id)
        let spec = r.flatMap { model.spec.rule($0.type) }
        return CadSketchValueSheet(title: r.map { Self.chipName($0.type) } ?? "Measurement", current: r?.value ?? 0,
                                   unit: spec?.unit ?? "mm", min: spec?.min, max: spec?.max,
                                   formula: model.formula(for: id), canLink: model.variablesSpec != nil,
                                   onSet: { model.setValue(id, $0) },
                                   onLink: { editingRule = nil; DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { linkingRule = EditedRule(id: id) } })
    }

    @ViewBuilder private func linkSheet(_ id: String) -> some View {
        if let spec = model.variablesSpec {
            CadLinkSheet(title: "Measurement \(id)", current: model.sketch.rule(id)?.value,
                         unit: model.sketch.rule(id).flatMap { model.spec.rule($0.type)?.unit } ?? "mm",
                         formula: model.formula(for: id), variables: model.variables, spec: spec,
                         onLink: { model.link(id, to: $0) },
                         onMakeVariable: { model.makeVariable($0, from: id) })
        }
    }
}

/// Type a measurement's number. Kept in the hub's range for that rule; a number that follows a variable says so and offers the link.
struct CadSketchValueSheet: View {
    let title: String
    let current: Double
    let unit: String
    let min: Double?
    let max: Double?
    let formula: String?
    let canLink: Bool
    let onSet: (Double) -> Void
    let onLink: () -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @FocusState private var focused: Bool

    private var parsed: Double? { Double(text.replacingOccurrences(of: ",", with: ".")) }
    private var problem: String? {
        guard let v = parsed else { return text.isEmpty ? nil : "Type a number." }
        if let lo = min, v < lo { return "At least \(ShapeFormat.number(lo))." }
        if let hi = max, v > hi { return "At most \(ShapeFormat.number(hi))." }
        return nil
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack {
                        TextField("number", text: $text)
                            .keyboardType(.numbersAndPunctuation)
                            .font(.title2.monospacedDigit())
                            .focused($focused)
                            .disabled(formula != nil)
                            .accessibilityIdentifier("cadSketchValueField")
                        Text(unit == "degrees" ? "°" : unit).foregroundStyle(Theme.muted)
                    }
                    if let problem { Text(problem).font(.ppCaption).foregroundStyle(Theme.danger) }
                    if let formula { Text("This follows \(formula). Stop following it to type a number.").font(.ppCaption).foregroundStyle(Theme.purple) }
                }
                if canLink {
                    Section {
                        Button { onLink() } label: { Label(formula == nil ? "Follow a variable" : "Change what it follows", systemImage: "function") }
                            .accessibilityIdentifier("cadSketchValueLink")
                    }
                }
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Set") { if let v = parsed { onSet(v) }; dismiss() }
                        .disabled(parsed == nil || problem != nil || formula != nil)
                        .accessibilityIdentifier("cadSketchValueSet")
                }
            }
            .onAppear { text = ShapeFormat.number((current * 100).rounded() / 100); focused = formula == nil }
        }
        .presentationDetents([.medium])
    }
}
