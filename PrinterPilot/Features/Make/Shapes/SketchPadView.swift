import ClaudeTabUI
import SwiftUI

/// DRAW WITH A FINGER. Tap to place a point, drag a point to move it, tap a line to put a point into it, double-tap a point
/// (or press Delete) to remove it. The grid is in millimetres, the sizes of what is drawn are shown as it is drawn, and a
/// drawing that cannot be built says why in the same words the Mac would use, with the two lines at fault in red.
///
/// There is a Numbers view too, for exact positions and for VoiceOver, which cannot draw: every point as two numbers.
struct SketchPadView: View {
    let title: String
    let param: ShapeParam
    /// The thickness to draw an open line at, in millimetres, when the shape has a line width.
    var lineWidthMm: Double?
    let onDone: ([[Double]]) -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var doc: SketchDocument
    @State private var undo: [[[Double]]] = []
    @State private var redo: [[[Double]]] = []
    @State private var selected: Int?
    @State private var dragging: Int?
    @State private var dragMoved = false
    @State private var zoom: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1
    @State private var showNumbers = false
    @State private var snapOn = true
    private let original: [[Double]]

    init(title: String, param: ShapeParam, points: [[Double]], lineWidthMm: Double? = nil, onDone: @escaping ([[Double]]) -> Void) {
        self.title = title; self.param = param; self.lineWidthMm = lineWidthMm; self.onDone = onDone
        original = points
        var d = SketchDocument(param: param, points: points)
        d.snap = 5
        _doc = State(initialValue: d)
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                AppSegmentedPicker("View", selection: $showNumbers) {
                    Text("Draw").tag(false)
                    Text("Numbers").tag(true)
                }
                .padding(.horizontal, Theme.pad).padding(.top, 8)
                .accessibilityIdentifier("sketchMode")

                if showNumbers { numbers } else { canvas }
                statusBar
                toolbarRow
            }
            .ppScreen()
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("Cancel") { dismiss() }.accessibilityIdentifier("sketchCancel")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Done") { onDone(doc.points); dismiss() }
                        .disabled(!doc.isBuildable)
                        .accessibilityIdentifier("sketchDone")
                }
            }
        }
        .interactiveDismissDisabled()
    }

    // MARK: Canvas

    private var effectiveZoom: CGFloat { min(max(zoom * pinch, 0.4), 6) }

    /// Millimetres to points, and where the middle is. A profile has its middle line near the left edge, since only the
    /// right-hand side is drawn; everything else is centred.
    private func frame(in size: CGSize) -> (scale: CGFloat, origin: CGPoint) {
        let span: CGFloat = param.rightHalf ? 140 : 160
        let scale = min(size.width, size.height) / span * effectiveZoom
        let origin = param.rightHalf ? CGPoint(x: size.width * 0.16, y: size.height * 0.86) : CGPoint(x: size.width / 2, y: size.height / 2)
        return (scale, origin)
    }

    private func toScreen(_ p: CGPoint, _ f: (scale: CGFloat, origin: CGPoint)) -> CGPoint {
        CGPoint(x: f.origin.x + p.x * f.scale, y: f.origin.y - p.y * f.scale)
    }
    private func toMm(_ s: CGPoint, _ f: (scale: CGFloat, origin: CGPoint)) -> CGPoint {
        CGPoint(x: (s.x - f.origin.x) / f.scale, y: (f.origin.y - s.y) / f.scale)
    }

    private var canvas: some View {
        GeometryReader { geo in
            let f = frame(in: geo.size)
            Canvas { ctx, size in draw(ctx, size, f) }
                .contentShape(Rectangle())
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { v in dragChanged(v, f) }
                        .onEnded { v in dragEnded(v, f) }
                )
                .simultaneousGesture(
                    MagnifyGesture()
                        .updating($pinch) { value, state, _ in state = value.magnification }
                        .onEnded { value in zoom = min(max(zoom * value.magnification, 0.4), 6) }
                )
                .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(Theme.surface))
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.border, lineWidth: 1))
                .accessibilityElement(children: .ignore)
                .accessibilityIdentifier("sketchCanvas")
                .accessibilityLabel("Drawing area. Use the Numbers view to edit points without drawing.")
        }
        .padding(Theme.pad)
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize, _ f: (scale: CGFloat, origin: CGPoint)) {
        // The grid: a line every 10 mm, a firmer one every 50 (shared with the constrained sketch editor).
        SketchGrid.draw(ctx, size, SketchFrame(scale: f.scale, origin: f.origin))
        // The middle line. For a profile it is the line the shape is spun round, so it says so.
        var axis = Path(); axis.move(to: CGPoint(x: f.origin.x, y: 0)); axis.addLine(to: CGPoint(x: f.origin.x, y: size.height))
        ctx.stroke(axis, with: .color(param.rightHalf ? Theme.mark : Theme.muted.opacity(0.7)),
                   style: StrokeStyle(lineWidth: param.rightHalf ? 2 : 1, dash: param.rightHalf ? [6, 4] : []))
        if param.rightHalf {
            ctx.draw(Text("middle: the shape spins round this line").font(.ppMicro).foregroundColor(Theme.markStrong),
                     at: CGPoint(x: f.origin.x + 8, y: 14), anchor: .leading)
        }

        let pts = doc.points.map { toScreen(CGPoint(x: $0[0], y: $0[1]), f) }
        guard !pts.isEmpty else {
            ctx.draw(Text("Tap to place the first point").font(.ppBodyMedium).foregroundColor(Theme.muted),
                     at: CGPoint(x: size.width / 2, y: size.height / 2))
            return
        }
        let bad = Set(doc.problem?.segments ?? [])

        // The mirror image of a profile, faint, so the whole silhouette can be seen.
        if param.rightHalf, pts.count >= 3 {
            var mirror = Path()
            let m = pts.map { CGPoint(x: 2 * f.origin.x - $0.x, y: $0.y) }
            mirror.addLines(m); mirror.closeSubpath()
            ctx.fill(mirror, with: .color(Theme.mark.opacity(0.08)))
            ctx.stroke(mirror, with: .color(Theme.mark.opacity(0.35)), style: StrokeStyle(lineWidth: 1, dash: [3, 3]))
        }

        // The shape itself.
        var outline = Path()
        switch doc.mode {
        case .smooth where pts.count >= 3:
            let c = doc.smoothCurve().map { toScreen($0, f) }
            outline.addLines(c); outline.closeSubpath()
        case .open:
            outline.addLines(pts)
        default:
            outline.addLines(pts)
            if pts.count >= 3 { outline.closeSubpath() }
        }
        if doc.mode == .open {
            if let mm = lineWidthMm, pts.count >= 2 {                 // the real width of the line, as it will be printed
                ctx.stroke(outline, with: .color(Theme.mark.opacity(0.22)),
                           style: StrokeStyle(lineWidth: max(2, CGFloat(mm) * f.scale), lineCap: .round, lineJoin: .round))
            }
            ctx.stroke(outline, with: .color(Theme.mark), style: StrokeStyle(lineWidth: 2.2, lineCap: .round, lineJoin: .round))
        } else {
            if bad.isEmpty { ctx.fill(outline, with: .color(Theme.mark.opacity(0.16))) }
            ctx.stroke(outline, with: .color(Theme.mark), style: StrokeStyle(lineWidth: 2.2, lineJoin: .round))
        }
        for i in bad {                                                // the two lines that cross, in red
            let j = (i + 1) % pts.count
            var seg = Path(); seg.move(to: pts[i]); seg.addLine(to: pts[j])
            ctx.stroke(seg, with: .color(Theme.danger), style: StrokeStyle(lineWidth: 3.4, lineCap: .round))
        }

        // The points.
        for (i, p) in pts.enumerated() {
            let r: CGFloat = i == selected ? 10 : 7
            let dot = Path(ellipseIn: CGRect(x: p.x - r, y: p.y - r, width: 2 * r, height: 2 * r))
            ctx.fill(dot, with: .color(i == selected ? Theme.mark : Theme.surface))
            ctx.stroke(dot, with: .color(Theme.mark), lineWidth: 2.2)
            ctx.draw(Text("\(i + 1)").font(.ppMicro).foregroundColor(i == selected ? Theme.onMark : Theme.muted),
                     at: CGPoint(x: p.x, y: p.y - r - 8))
        }
    }

    // MARK: Gestures

    private func dragChanged(_ v: DragGesture.Value, _ f: (scale: CGFloat, origin: CGPoint)) {
        let here = toMm(v.location, f)
        if dragging == nil, !dragMoved {
            let start = toMm(v.startLocation, f)
            if let hit = doc.hit(start, radius: Double(22 / f.scale)) {
                dragging = hit; selected = hit
                pushUndo()
            }
        }
        if let i = dragging {
            if hypot(v.translation.width, v.translation.height) > 3 { dragMoved = true }
            doc.move(i, to: here)
        }
    }

    private func dragEnded(_ v: DragGesture.Value, _ f: (scale: CGFloat, origin: CGPoint)) {
        defer { dragging = nil; dragMoved = false }
        if dragging != nil {
            if !dragMoved { _ = undo.popLast() }                       // a tap on a point, not a drag: nothing to undo
            return
        }
        if hypot(v.translation.width, v.translation.height) > 8 { return }
        // a tap on empty canvas: put a point there, into a nearby line if there is one
        pushUndo()
        let tol = Double(14 / f.scale)
        if let i = doc.add(at: toMm(v.location, f), nearEdgeWithin: tol) { selected = i } else { _ = undo.popLast() }
    }

    private func pushUndo() { undo.append(doc.points); redo = []; if undo.count > 80 { undo.removeFirst() } }

    // MARK: Bars

    private var statusBar: some View {
        VStack(alignment: .leading, spacing: 3) {
            if let p = doc.problem {
                Text(p.message).font(.ppCaptionSemi).foregroundStyle(p.segments.isEmpty ? Theme.muted : Theme.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("sketchProblem")
            } else if let s = doc.size {
                Text("\(ShapeFormat.number(s.width.rounded())) × \(ShapeFormat.number(s.height.rounded())) mm   ·   \(doc.count) points")
                    .font(.ppCaptionSemi).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("sketchSize")
            }
            Text("\(doc.count) of \(doc.maxPoints) points").font(.ppMicro).foregroundStyle(Theme.muted)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Theme.pad)
        .padding(.bottom, 6)
    }

    private var toolbarRow: some View {
        HStack(spacing: 10) {
            tool("arrow.uturn.backward", "Undo", enabled: !undo.isEmpty) {
                if let last = undo.popLast() { redo.append(doc.points); doc.replace(last); selected = nil }
            }
            tool("arrow.uturn.forward", "Redo", enabled: !redo.isEmpty) {
                if let next = redo.popLast() { undo.append(doc.points); doc.replace(next); selected = nil }
            }
            tool("minus.circle", "Delete point", enabled: selected != nil && doc.canRemove) {
                if let i = selected { pushUndo(); doc.remove(i); selected = nil }
            }
            tool(snapOn ? "squareshape.dotted.squareshape" : "squareshape", snapOn ? "Snap on" : "Snap off", enabled: true) {
                snapOn.toggle(); doc.snap = snapOn ? 5 : 0
            }
            tool("arrow.counterclockwise", "Start again", enabled: doc.points != original) {
                pushUndo(); doc.replace(original); selected = nil
            }
            tool("trash", "Clear all", enabled: !doc.points.isEmpty) { pushUndo(); doc.clear(); selected = nil }
            tool("arrow.up.left.and.down.right.magnifyingglass", "Fit", enabled: zoom != 1) { withAnimation { zoom = 1 } }
        }
        .padding(.horizontal, Theme.pad).padding(.bottom, 10)
    }

    private func tool(_ symbol: String, _ label: String, enabled: Bool, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 17, weight: .semibold))
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(Capsule().fill(Theme.chartSurface))
                .foregroundStyle(enabled ? Theme.text : Theme.muted.opacity(0.5))
        }
        .disabled(!enabled)
        .accessibilityLabel(label)
        .accessibilityIdentifier("sketchTool-\(label)")
    }

    // MARK: Numbers

    private var numbers: some View {
        List {
            ForEach(Array(doc.points.enumerated()), id: \.offset) { i, p in
                HStack(spacing: 10) {
                    Text("Point \(i + 1)").font(.ppBodyMedium).foregroundStyle(Theme.text)
                    Spacer(minLength: 4)
                    field(label: "across", value: p[0]) { x in setPoint(i, x: x, y: nil) }
                    field(label: "back", value: p[1]) { y in setPoint(i, x: nil, y: y) }
                }
                .swipeActions {
                    // Offered only when a point can go: a destructive button takes the row away at once, whether or not the point went.
                    if doc.canRemove { Button("Delete", role: .destructive) { pushUndo(); doc.remove(i) } }
                }
            }
            Button {
                if doc.canAdd {
                    pushUndo()
                    let last = doc.points.last ?? [0, 0]
                    doc.add(at: CGPoint(x: last[0] + 10, y: last[1]), nearEdgeWithin: 0)
                }
            } label: { Label("Add a point", systemImage: "plus.circle") }
                .disabled(!doc.canAdd)
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .accessibilityIdentifier("sketchNumbers")
    }

    private func field(label: String, value: Double, set: @escaping (Double) -> Void) -> some View {
        VStack(alignment: .trailing, spacing: 0) {
            TextField(label, value: Binding(get: { value }, set: { set($0) }), format: .number.precision(.fractionLength(0...2)))
                .keyboardType(.numbersAndPunctuation)
                .multilineTextAlignment(.trailing)
                .frame(width: 64)
                .font(.ppBodyMedium).foregroundStyle(Theme.markStrong)
            Text("\(label) (mm)").font(.ppMicro).foregroundStyle(Theme.muted)
        }
    }

    private func setPoint(_ i: Int, x: Double?, y: Double?) {
        guard doc.points.indices.contains(i) else { return }
        let old = doc.points[i]
        var d = doc; d.snap = 0                                     // typed numbers are exact; they are never snapped
        d.move(i, to: CGPoint(x: x ?? old[0], y: y ?? old[1]))
        if d.points != doc.points { pushUndo(); doc = d; doc.snap = snapOn ? 5 : 0 }
    }
}

/// THE MILLIMETRE GRID both drawing canvases use: a line every 10 mm, a firmer one every 50, thinned out when zoomed far out.
/// One function, so the sketch pad and the constrained sketch editor look and read the same.
enum SketchGrid {
    static func draw(_ ctx: GraphicsContext, _ size: CGSize, _ f: SketchFrame) {
        guard f.scale > 0 else { return }
        let tl = f.mm(.zero), br = f.mm(CGPoint(x: size.width, y: size.height))
        let mmLeft = Int(floor(tl.x / 10)) - 1, mmRight = Int(ceil(br.x / 10)) + 1
        let mmTop = Int(ceil(tl.y / 10)) + 1, mmBottom = Int(floor(br.y / 10)) - 1
        guard mmRight >= mmLeft, mmTop >= mmBottom, mmRight - mmLeft < 4000, mmTop - mmBottom < 4000 else { return }
        for i in mmLeft...mmRight where f.scale * 10 > 7 || i % 5 == 0 {
            let x = f.origin.x + CGFloat(i * 10) * f.scale
            var p = Path(); p.move(to: CGPoint(x: x, y: 0)); p.addLine(to: CGPoint(x: x, y: size.height))
            ctx.stroke(p, with: .color(Theme.border.opacity(i % 5 == 0 ? 0.95 : 0.45)), lineWidth: i % 5 == 0 ? 1 : 0.5)
        }
        for j in mmBottom...mmTop where f.scale * 10 > 7 || j % 5 == 0 {
            let y = f.origin.y - CGFloat(j * 10) * f.scale
            var p = Path(); p.move(to: CGPoint(x: 0, y: y)); p.addLine(to: CGPoint(x: size.width, y: y))
            ctx.stroke(p, with: .color(Theme.border.opacity(j % 5 == 0 ? 0.95 : 0.45)), lineWidth: j % 5 == 0 ? 1 : 0.5)
        }
    }
}
