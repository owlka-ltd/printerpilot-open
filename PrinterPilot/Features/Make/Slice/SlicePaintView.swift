import ClaudeTabUI
import SceneKit
import SwiftUI

// PAINT ON THE MODEL (PLAN C3, C3b): OrcaSlicer's support, seam, colour and fuzzy-skin painting, on the phone. Choose what
// to paint, then "here", "never here" or Erase (for Colour: which filament), set the brush size, and drag one finger over the
// model; two fingers turn it, pinch zooms. The paint is
// drawn on the model in colour (said in words in the legend). Nothing is sliced here: the strokes go with the next slice,
// and the hub paints them onto a temporary copy of the file (hub/printerpilot_hub/slicer/paint.py). The file is not changed.

/// The brush and the paint while the paint screen is open. The strokes themselves live on the slice model, so they survive
/// the screen closing and go with the slice.
@MainActor
final class PaintSession: ObservableObject {
    @Published var kind: PaintKind = .supports {
        didSet { if !kind.modes.contains(mode) { mode = .enforce } }
    }
    @Published var mode: PaintMode = .enforce
    @Published var radiusMm: Double = 3
    /// The colour brush's filament, 1 = the first of the slice's.
    @Published var filament: Int = 1
    /// The slice's filaments, numbered and named by the hub (C3b). Fewer than two: no colour painting.
    @Published var filaments: [PaintFilament] = [] {
        didSet {
            palette = PaintColours.palette(filaments)
            if !filaments.contains(where: { $0.number == filament }) { filament = filaments.first?.number ?? 1 }
            if kind == .colour, !kinds.contains(.colour) { kind = kinds.first ?? .supports }
        }
    }
    private(set) var palette: PaintColours.Palette = [:]
    /// What the hub can paint (its objects reply), less colour when there is only one filament to paint with.
    @Published var hubKinds: [PaintKind] = [.supports, .seam]
    var kinds: [PaintKind] { hubKinds.filter { $0 != .colour || filaments.count > 1 } }
    @Published private(set) var canvas: PaintCanvas?
    private var stroking = false
    weak var flow: SliceFlowModel?

    static let radiusRange: ClosedRange<Double> = 0.5...20

    func start(preview: ModelPreview3MF, strokes: [PaintStroke]) {
        var c = PaintCanvas(preview: preview)
        c.replace(with: strokes)
        canvas = c
    }

    /// `start(preview:strokes:)` with the canvas built OFF the main thread: indexing every triangle of the model into the
    /// brush's grid took 1.4 s of the paint screen's opening for a 400,000-triangle model (audit).
    func startOffMain(preview: ModelPreview3MF, strokes: [PaintStroke]) async {
        nonisolated(unsafe) let c = await Task.detached(priority: .userInitiated) { () -> PaintCanvas in
            var c = PaintCanvas(preview: preview)
            c.replace(with: strokes)
            return c
        }.value
        if canvas == nil { canvas = c }
    }

    /// Start a canvas from triangles directly (the tests' and the hosted view's way in).
    func start(canvas c: PaintCanvas) { canvas = c }

    func touch(_ t: ViewerSceneView.PaintTouch) {
        guard var c = canvas else { return }
        switch t {
        case .began(let h):
            c.begin(kind: kind, mode: mode, radius: radiusMm, at: h.point, filament: filament); stroking = true
        case .moved(let h):
            // A drag that started off the model begins where it first touches it.
            if stroking { c.extend(to: h.point) } else {
                c.begin(kind: kind, mode: mode, radius: radiusMm, at: h.point, filament: filament); stroking = true
            }
        case .ended:
            guard stroking else { return }
            stroking = false
            canvas = c
            flow?.setPaint(c.strokes)
            return
        }
        canvas = c
    }

    /// One tap paints one dab.
    func dab(_ h: ModelPick.Hit) {
        touch(.began(h)); touch(.ended)
    }

    func undo() {
        guard var c = canvas, c.undo() else { return }
        canvas = c
        flow?.setPaint(c.strokes)
    }

    func clear() {
        guard var c = canvas else { return }
        c.clear(kind)
        canvas = c
        flow?.setPaint(c.strokes)
    }

    var strokesOfKind: Int { canvas?.count(kind) ?? 0 }
}

/// The link on the Objects screen.
struct SlicePaintRow: View {
    @ObservedObject var model: SliceFlowModel

    var body: some View {
        NavigationLink { SlicePaintView(model: model) } label: {
            Card(padding: 12, fill: model.paintStrokes.isEmpty ? Theme.surface : Theme.tintMark) {
                HStack(spacing: 10) {
                    Image(systemName: "paintbrush.pointed").foregroundStyle(Theme.markStrong)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Paint on the model").font(.ppBodyMedium).foregroundStyle(Theme.text)
                        Text(model.paintSummary ?? "Say where support and the seam go, which filament prints which part, and where the skin is fuzzy, as in OrcaSlicer.")
                            .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    LineIcon(name: .chevron, size: 16, stroke: 2, color: Theme.muted)
                }
            }
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("slicePaintRow")
    }
}

struct SlicePaintView: View {
    @ObservedObject var model: SliceFlowModel
    @StateObject private var session = PaintSession()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                PaintCanvasCard(session: session, preview: model.paintPreview, problem: model.paintPreviewProblem)
                PaintControls(session: session)
                Text(PaintWords.note(session.kind)).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                Text("Nothing is sliced until you tap Slice. The hub paints a copy of your file; your file is not changed.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            .padding(Theme.pad)
        }
        .scrollDisabled(true)
        .ppScreen()
        .navigationTitle("Paint")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            session.flow = model
            if let k = model.paintCapabilities?.kinds { session.hubKinds = k }
            await model.loadPaintPreview()
            if let p = model.paintPreview, session.canvas == nil { await session.startOffMain(preview: p, strokes: model.paintStrokes) }
            await model.loadPaintFilaments()
            session.filaments = model.paintFilaments?.filaments ?? []
        }
    }
}

/// The words the screen says, kept together so a test can hold them to what the hub does.
enum PaintWords {
    static let support = "Support painting works with support switched on. If support is off, painting green switches it on for the places you painted only."
    static let seam = "The seam goes where you paint blue and never where you paint orange."
    static let colour = "Painting with filament 3 makes the slice use three filaments, each printed from the head with that number. Erase gives a part back to the model's own filament."
    static let fuzzy = "Fuzzy skin roughens the outside wall only where you paint. If fuzzy skin is switched off, it is set to painted places only."
    static let gesture = "One finger paints. Two fingers turn the model; pinch to zoom."

    static func note(_ kind: PaintKind) -> String {
        switch kind {
        case .supports: return support
        case .seam: return seam
        case .colour: return colour
        case .fuzzySkin: return fuzzy
        }
    }

    /// "1 support stroke", "3 seam strokes", "2 colour strokes", "1 fuzzy skin stroke".
    static func strokes(_ n: Int, _ kind: PaintKind) -> String {
        n == 1 ? "1 \(kind.word) stroke" : "\(n) \(kind.word) strokes"
    }
}

/// The model with the paint on it.
struct PaintCanvasCard: View {
    @ObservedObject var session: PaintSession
    let preview: ModelPreview3MF?
    let problem: String?
    var height: CGFloat = 300

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface)
            if let p = preview, let canvas = session.canvas {
                let kind = session.kind, palette = session.palette
                ViewerSceneView(makeBuilt: { ViewerScene.build(model: p, plate: nil, fit: .fits, colours: p.parts.map(\.colour)) },
                                update: { built in PaintColours.apply(canvas, kind: kind, palette: palette, to: built) },
                                onTap: { session.dab($0) },
                                painting: true,
                                onPaint: { session.touch($0) },
                                buildsOffMain: true)
                    .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                    .accessibilityElement()
                    .accessibilityLabel("The model in 3D. Drag one finger to paint, two fingers to turn it.")
                    .accessibilityIdentifier("paintCanvas")
            } else if let problem {
                Text(problem).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(20)
                    .accessibilityIdentifier("paintCanvasProblem")
            } else {
                ProgressView().tint(Theme.mark)
            }
        }
        .frame(height: height)
        .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).stroke(Theme.border, lineWidth: 1))
    }
}

/// What to paint, the brush, the legend, undo and clear.
struct PaintControls: View {
    @ObservedObject var session: PaintSession

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            AppSegmentedPicker("Paint", selection: $session.kind) {
                ForEach(session.kinds) { Text($0.title).tag($0) }
            }
            .accessibilityIdentifier("paintKind")
            AppSegmentedPicker("Brush", selection: $session.mode) {
                ForEach(session.kind.modes) { Text($0.title(session.kind)).tag($0) }
            }
            .accessibilityIdentifier("paintMode")
            if session.kind == .colour, session.mode == .enforce { PaintFilamentPicker(session: session) }
            HStack(spacing: 10) {
                Text("Brush").font(.ppCaption).foregroundStyle(Theme.muted)
                Slider(value: $session.radiusMm, in: PaintSession.radiusRange, step: 0.5).tint(Theme.mark)
                    .accessibilityIdentifier("paintBrushSize")
                Text("\(ObjectSettingRules.mm(session.radiusMm * 2)) mm").font(.ppCaption).foregroundStyle(Theme.text)
                    .monospacedDigit().frame(minWidth: 48, alignment: .trailing)
                    .accessibilityIdentifier("paintBrushSizeText")
            }
            Text(PaintWords.gesture).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            // One line per colour: the seam's words are long, and a colour whose meaning is cut off means nothing.
            VStack(alignment: .leading, spacing: 4) {
                ForEach(PaintColours.legend(session.kind, filaments: session.filaments), id: \.words) { item in
                    HStack(spacing: 6) {
                        // ringed, so a white filament's dot shows on a white screen
                        Circle().fill(Color(item.colour)).frame(width: 12, height: 12)
                            .overlay(Circle().stroke(Theme.border, lineWidth: 1))
                        Text(item.words).font(.ppCaption).foregroundStyle(Theme.text)
                    }
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("paintLegend")
            HStack(spacing: 10) {
                Button { session.undo() } label: { Label("Undo", systemImage: "arrow.uturn.backward") }
                    .ppSecondary().disabled((session.canvas?.strokes.isEmpty) ?? true)
                    .accessibilityIdentifier("paintUndo")
                Button(role: .destructive) { session.clear() } label: { Label("Clear", systemImage: "trash") }
                    .ppSecondary().disabled(session.strokesOfKind == 0)
                    .accessibilityIdentifier("paintClear")
                Spacer(minLength: 0)
                Text(PaintWords.strokes(session.strokesOfKind, session.kind))
                    .font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.trailing)
                    .accessibilityIdentifier("paintStrokeCount")
            }
        }
    }
}

/// WHICH FILAMENT THE COLOUR BRUSH PAINTS WITH (C3b): one button per filament of the slice, its dot in the filament's own colour
/// and its colour in words ("2 white"), the chosen one ringed.
struct PaintFilamentPicker: View {
    @ObservedObject var session: PaintSession

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(session.filaments) { f in
                    let chosen = f.number == session.filament
                    Button { session.filament = f.number } label: {
                        HStack(spacing: 6) {
                            Circle().fill(Color(uiColor: PaintColours.colour(.colour, state: UInt8(clamping: f.number), palette: session.palette)))
                                .frame(width: 18, height: 18)
                                .overlay(Circle().stroke(Theme.border, lineWidth: 1))
                            Text("\(f.number) \(f.name)").font(.ppCaption).foregroundStyle(Theme.text)
                        }
                        .padding(.horizontal, 10).padding(.vertical, 6)
                        .background(Capsule().fill(chosen ? Theme.tintMark : Theme.surface))
                        .overlay(Capsule().stroke(chosen ? Theme.mark : Theme.border, lineWidth: chosen ? 2 : 1))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(f.words + (chosen ? ", chosen" : ""))
                    .accessibilityIdentifier("paintFilament-\(f.number)")
                }
            }
        }
        .accessibilityIdentifier("paintFilamentPicker")
    }
}
