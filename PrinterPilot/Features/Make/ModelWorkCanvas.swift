import ClaudeTabUI
import SceneKit
import SwiftUI

/// TAP ON THE MODEL (plan E4): where a tap lands, in the frame the hub's model routes use, and what each kind of tap fills in.
///
/// THE FRAME. The hub's `/v1/cad/model/edit`, `/measure` and `/mesh` all speak PLATE MILLIMETRES: X to the right, Y toward the
/// back, Z up, as the model sits on the build plate. `POST /v1/preview/model`, which the 3D view draws, sends its vertices in
/// that same frame ("build-plate millimetres, Z up", HUB-API-CONTRACT "Model preview"). The viewer stands that geometry up for
/// SceneKit (Y up) and moves it so its footprint is centred and its lowest point rests on y = 0 (`ViewerScene.build`), all on
/// ONE holder node above the parts. So a point in the holder's own space IS a plate point, and `plateHit` converts a world hit
/// into holder space and nothing else: no offsets are re-derived here, so the two cannot drift. A simplified preview (a very
/// detailed model) is a little off the true surface; the hub's lay-flat looks within 1 mm and says so when nothing is there.
enum ModelPick {
    struct Hit: Equatable {
        /// Plate millimetres.
        var point: SIMD3<Double>
        /// The surface's outward direction there, plate frame, unit length.
        var normal: SIMD3<Double>
    }

    enum Mode: String, CaseIterable, Identifiable {
        case look, hole, place, emboss, layFlat, measure
        var id: String { rawValue }
        var title: String {
            switch self {
            case .look: return "Look"
            case .hole: return "Hole"
            case .place: return "Shape"          // "Cut or add" no longer fitted once Letters made six segments
            case .emboss: return "Letters"
            case .layFlat: return "Lay flat"
            case .measure: return "Measure"
            }
        }
        /// What a tap does, said under the picker.
        var help: String {
            switch self {
            case .look: return "Drag to turn the model, pinch to zoom. Tap it to see where you touched."
            case .hole: return "Tap where the hole goes. Its place and direction are filled in below; nothing is cut until you tap Make the change."
            case .place: return "Tap where the shape goes. Its place is filled in below; nothing is cut or added until you tap Make it."
            case .emboss: return "Tap where the lettering goes. Type it below; nothing is changed until you tap Put it on."
            case .layFlat: return "Tap the face that should sit on the bed."
            case .measure: return "Tap two points to measure between them."
            }
        }
    }

    /// A world-space hit on a part, as a plate point. `holder` is the node every part hangs from (`ViewerScene.build`).
    static func plateHit(worldPoint: SCNVector3, worldNormal: SCNVector3, holder: SCNNode) -> Hit {
        let p = holder.convertPosition(worldPoint, from: nil)
        let n = holder.convertVector(worldNormal, from: nil)
        let nv = SIMD3<Double>(Double(n.x), Double(n.y), Double(n.z))
        let len = simd_length(nv)
        return Hit(point: SIMD3(Double(p.x), Double(p.y), Double(p.z)), normal: len > 0 ? nv / len : SIMD3(0, 0, 1))
    }

    static func rounded(_ v: SIMD3<Double>, places: Double = 1000) -> [Double] { [v.x, v.y, v.z].map { ($0 * places).rounded() / places } }
    static func text(_ v: Double) -> String { String(format: "%.1f", v) }

    /// Which way a surface faces, in the hub's words for the sides of a part.
    static func facing(_ n: SIMD3<Double>) -> String {
        let a = [abs(n.x), abs(n.y), abs(n.z)]
        switch a.firstIndex(of: a.max()!)! {
        case 0: return n.x >= 0 ? "right" : "left"
        case 1: return n.y >= 0 ? "back" : "front"
        default: return n.z >= 0 ? "up" : "down"
        }
    }

    static func whereWords(_ h: Hit) -> String {
        "You tapped x \(text(h.point.x)), y \(text(h.point.y)), z \(text(h.point.z)) mm on the plate, on a surface facing \(facing(h.normal))."
    }

    // MARK: Hole

    struct HolePlace: Equatable {
        /// Along which axis the hole is cut: the one the tapped surface faces along.
        var axis: String
        /// The centre along the two sideways axes, in ascending axis order (the hub's `at = [u, v]`), as the form's text.
        var across: String
        var up: String
        /// "+" when the surface faces the high side of that axis (the hole starts there), "-" for the low side.
        var direction: String
    }

    static func hole(at h: Hit) -> HolePlace {
        let a = [abs(h.normal.x), abs(h.normal.y), abs(h.normal.z)]
        let i = a.firstIndex(of: a.max()!)!
        let p = [h.point.x, h.point.y, h.point.z]
        let others = [0, 1, 2].filter { $0 != i }
        return HolePlace(axis: ["x", "y", "z"][i], across: text(p[others[0]]), up: text(p[others[1]]),
                         direction: [h.normal.x, h.normal.y, h.normal.z][i] >= 0 ? "+" : "-")
    }

    static func holeWords(_ h: HolePlace) -> String {
        "The hole goes in along \(h.axis) from the \(h.direction == "+" ? "high" : "low") side, centred where you tapped. Set its size and depth, then tap Make the change."
    }

    // MARK: Cut or add

    /// `/v1/cad/mesh` places the tool from the MIDDLE of the base model's bounding box. -> x, y, z as the form's text.
    static func fromMiddle(_ h: Hit, bounds: ModelPreview3MF.Bounds?) -> [String] {
        let mid: [Double] = bounds.map { b in (0..<3).map { (b.min[$0] + b.max[$0]) / 2 } } ?? [0, 0, 0]
        return [h.point.x - mid[0], h.point.y - mid[1], h.point.z - mid[2]].map(text)
    }

    static func placeWords(_ at: [String]) -> String {
        "The shape goes where you tapped: \(at[0]), \(at[1]), \(at[2]) mm from the middle of the model. Choose it below, then tap Make it."
    }

    // MARK: Lettering

    /// What is typed for lettering, as TEXT; read by `embossStep` when "Put it on" is tapped.
    struct EmbossDraft: Equatable {
        var text = ""
        /// Letter height and how far it stands out or cuts in, millimetres.
        var size = "8"
        var depth = "0.8"
        var engraved = false
    }

    static func embossWords(_ h: Hit) -> String {
        "The lettering goes on the surface facing \(facing(h.normal)) where you tapped, reading left to right as you look at it. Type it below, then tap Put it on."
    }

    /// The step for the hub, or the first thing wrong with what was typed. Ranges are the hub's to judge (it says them).
    static func embossStep(_ h: Hit, _ d: EmbossDraft) throws -> ModelStep {
        let text = d.text.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { throw ModelWork.Refusal(message: "Type what the lettering should say.") }
        func number(_ s: String, _ what: String) throws -> Double {
            let t = s.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: ",", with: ".")
            guard let v = Double(t), v.isFinite, v > 0 else {
                throw ModelWork.Refusal(message: "“\(s)” is not a number. Say \(what) in millimetres.")
            }
            return v
        }
        let size = try number(d.size, "how tall the letters are")
        let depth = try number(d.depth, "how far it stands out or cuts in")
        return .emboss(point: rounded(h.point), normal: rounded(h.normal, places: 10_000), text: text, sizeMm: size,
                       depthMm: depth, engraved: d.engraved)
    }

    // MARK: Lay flat

    static let layFlatReady = "Tap Lay this face flat to turn the model so that face sits on the bed. It is saved as a new model; your original is not changed."

    static func layFlatStep(_ h: Hit) -> ModelStep {
        .layFlat(point: rounded(h.point), normal: rounded(h.normal, places: 10_000))
    }

    // MARK: Measure

    static let measureFirst = "Now tap the second point."
    static let lookInsideFirst = "Tap Look inside first, so the hole can be put in one of the model's parts."

    static func measureWords(_ m: ModelMeasurement) -> (distance: String, axes: String) {
        func signed(_ v: Double) -> String { (v >= 0 ? "+" : "−") + text(abs(v)) }
        return ("\(text(m.distanceMm)) mm", "x \(signed(m.dxMm)) · y \(signed(m.dyMm)) · z \(signed(m.dzMm)) mm")
    }

    // MARK: Marks on the model

    /// Small balls where the customer tapped, in the holder's (plate) space so they turn with the model.
    static func mark(_ built: ViewerScene.Built, points: [SIMD3<Double>], colour: UIColor) {
        guard let holder = built.partNodes.compactMap({ $0 }).first?.parent else { return }
        holder.childNodes.filter { $0.name == "pick" }.forEach { $0.removeFromParentNode() }
        let r = CGFloat(max(1.0, Double(built.radius) / 30))
        for p in points {
            let s = SCNSphere(radius: r)
            let m = SCNMaterial(); m.diffuse.contents = colour; m.emission.contents = colour; m.lightingModel = .constant
            m.readsFromDepthBuffer = false
            s.materials = [m]
            let n = SCNNode(geometry: s)
            n.name = "pick"
            n.renderingOrder = 200
            n.position = SCNVector3(Float(p.x), Float(p.y), Float(p.z))
            holder.addChildNode(n)
        }
    }
}

/// THE MODEL, IN 3D, ON THE MODEL TOOLS SCREEN (plan E4/E5), drawn from the hub's preview of the chosen Library file. Tap it to place
/// a hole or a cut, to choose the face to lay flat, or to measure. Turn, mirror and split are buttons. Every verb that changes the
/// model saves a NEW Library model, which then replaces this one on screen; nothing here addresses a printer.
struct ModelWorkCanvas: View {
    @ObservedObject var model: ModelWorkModel
    let hub: () -> HubAPI?
    @State private var preview: ModelPreview3MF?
    @State private var problem: String?
    @State private var turnAxis = "z"
    @State private var turnDegrees = 90.0
    @State private var mirrorAxis = "x"

    private var marks: [SIMD3<Double>] {
        switch model.tapMode {
        case .measure: return [model.measureA, model.measureB].compactMap { $0?.point }
        case .look: return []
        default: return model.lastHit.map { [$0.point] } ?? []
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ZStack {
                RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.surface)
                if let p = preview {
                    let points = marks
                    ViewerSceneView(makeBuilt: { ViewerScene.build(model: p, plate: nil, fit: .fits, colours: p.parts.map(\.colour)) },
                                    update: { built in ModelPick.mark(built, points: points, colour: UIColor(Theme.mark)) },
                                    onTap: { model.tapped($0) })
                        .id(model.chosen?.id ?? "")
                        .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                        .accessibilityElement()
                        .accessibilityLabel("The model in 3D. Drag to turn it, pinch to zoom, tap it to choose a point.")
                        .accessibilityIdentifier("modelWorkCanvas")
                } else if let problem {
                    Text(problem).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(20)
                        .accessibilityIdentifier("modelWorkCanvasProblem")
                } else {
                    ProgressView().tint(Theme.mark)
                }
                if model.transforming {
                    HStack(spacing: 8) {
                        ProgressView().tint(Theme.mark)
                        Text("Your Mac is making the change…").font(.ppCaption).foregroundStyle(Theme.text)
                    }
                    .padding(10).background(Capsule().fill(Theme.surface.opacity(0.95)))
                    .accessibilityIdentifier("modelWorkTransforming")
                }
            }
            .frame(height: 300)
            .overlay(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).stroke(Theme.border, lineWidth: 1))

            AppSegmentedPicker("A tap on the model", selection: $model.tapMode) {
                ForEach(ModelPick.Mode.allCases) { Text($0.title).tag($0) }
            }
            .accessibilityIdentifier("modelWorkTapMode")
            Text(model.tapMode.help).font(.ppCaption).foregroundStyle(Theme.muted)
            if let n = model.tapNote {
                Text(n).font(.ppBody).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("modelWorkTapNote")
            }
            if model.tapMode == .layFlat, model.lastHit != nil {
                Button { Task { await model.layFlat() } } label: { Label("Lay this face flat", systemImage: "square.bottomhalf.filled") }
                    .ppPrimary().disabled(model.busy)
                    .accessibilityIdentifier("modelWorkLayFlat")
            }
            if model.tapMode == .measure { measureCard }
            if model.tapMode == .emboss { letteringCard }
            verbs
            if let e = model.transformError {
                Text(e).font(.ppBody).foregroundStyle(Theme.danger).textSelection(.enabled)
                    .accessibilityIdentifier("modelWorkTransformError")
            }
        }
        .task(id: model.chosen?.path ?? "") { await load() }
    }

    @ViewBuilder private var measureCard: some View {
        Toggle("Snap to the nearest corner", isOn: $model.measureSnap)
            .tint(Theme.mark).font(.ppCaption)
            .onChange(of: model.measureSnap) { _, _ in model.remeasure() }
            .accessibilityIdentifier("modelWorkMeasureSnap")
        if model.measuring {
            HStack { ProgressView().tint(Theme.mark); Text("Measuring…").font(.ppCaption).foregroundStyle(Theme.muted) }
        } else if let m = model.measurement {
            let w = ModelPick.measureWords(m)
            Card(padding: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(w.distance).font(.ppTitle).foregroundStyle(Theme.text)
                    Text(w.axes).font(.ppBody).foregroundStyle(Theme.muted)
                    if m.snapped { Text("Both points moved to the nearest corner.").font(.ppCaption).foregroundStyle(Theme.muted) }
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("modelWorkMeasurement")
        } else if let e = model.measureError {
            Text(e).font(.ppBody).foregroundStyle(Theme.danger).accessibilityIdentifier("modelWorkMeasureError")
        }
    }

    /// Lettering at the tapped point: what it says, how tall, how deep, raised or engraved. "Put it on" sends it.
    private var letteringCard: some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                TextField("What it says", text: $model.emboss.text)
                    .font(.ppBody).textInputAutocapitalization(.characters)
                    .padding(.horizontal, 12).padding(.vertical, 10)
                    .background(Capsule().fill(Theme.chartSurface))
                    .accessibilityIdentifier("modelWorkEmbossText").uiProbe("modelWorkEmbossText")
                HStack(spacing: 10) {
                    numberField("Letter height", text: $model.emboss.size, id: "modelWorkEmbossSize")
                    numberField("Depth", text: $model.emboss.depth, id: "modelWorkEmbossDepth")
                }
                AppSegmentedPicker("Raised or engraved", selection: $model.emboss.engraved) {
                    Text("Raised").tag(false); Text("Engraved").tag(true)
                }
                .accessibilityIdentifier("modelWorkEmbossMode")
                Button { Task { await model.putLettering() } } label: { Label("Put it on", systemImage: "textformat") }
                    .ppPrimary().disabled(model.busy || model.lastHit == nil)
                    .accessibilityIdentifier("modelWorkEmbossApply").uiProbe("modelWorkEmbossApply")
                if let e = model.embossError {
                    Text(e).font(.ppBody).foregroundStyle(Theme.danger).accessibilityIdentifier("modelWorkEmbossError")
                }
                Text(model.lastHit == nil ? "Tap the model first, where the lettering should go."
                     : "Saved as a new model in your Library and shown here; your original is not changed. Its colours are kept.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
    }

    private func numberField(_ label: String, text: Binding<String>, id: String) -> some View {
        HStack(spacing: 6) {
            Text(label).font(.ppCaption).foregroundStyle(Theme.muted)
            TextField("", text: text).keyboardType(.decimalPad).multilineTextAlignment(.trailing)
                .font(.ppBodyMedium).foregroundStyle(Theme.markStrong).frame(width: 52)
                .padding(.horizontal, 8).padding(.vertical, 6).background(Capsule().fill(Theme.tintMark))
                .accessibilityIdentifier(id)
            Text("mm").font(.ppCaption).foregroundStyle(Theme.muted)
        }
    }

    /// Turn, mirror and split: buttons, because none of them needs a place on the model.
    private var verbs: some View {
        Card(padding: 12) {
            VStack(alignment: .leading, spacing: 10) {
                Text("Turn, mirror or split the whole model").font(.ppBodyMedium).foregroundStyle(Theme.text)
                HStack(spacing: 8) {
                    AppSegmentedPicker("About", selection: $turnAxis) { Text("x").tag("x"); Text("y").tag("y"); Text("z").tag("z") }.frame(maxWidth: 140)
                        .accessibilityIdentifier("modelWorkTurnAxis")
                    Picker("By", selection: $turnDegrees) {
                        Text("90°").tag(90.0); Text("180°").tag(180.0); Text("−90°").tag(-90.0); Text("45°").tag(45.0)
                    }
                    .accessibilityIdentifier("modelWorkTurnDegrees")
                    Spacer(minLength: 0)
                    Button("Turn") { Task { await model.transform([.rotate(axis: turnAxis, degrees: turnDegrees)]) } }
                        .ppSecondary().disabled(model.busy || model.chosen == nil)
                        .accessibilityIdentifier("modelWorkRotate")
                }
                HStack(spacing: 8) {
                    Picker("Across", selection: $mirrorAxis) {
                        Text("Left–right").tag("x"); Text("Front–back").tag("y"); Text("Top–bottom").tag("z")
                    }
                    .accessibilityIdentifier("modelWorkMirrorAxis")
                    Spacer(minLength: 0)
                    Button("Mirror") { Task { await model.transform([.mirror(axis: mirrorAxis)]) } }
                        .ppSecondary().disabled(model.busy || model.chosen == nil)
                        .accessibilityIdentifier("modelWorkMirror")
                }
                HStack(spacing: 8) {
                    Text("Every separate piece becomes its own object in one new 3MF.").font(.ppCaption).foregroundStyle(Theme.muted)
                    Spacer(minLength: 0)
                    Button("Split") { Task { await model.transform([.split]) } }
                        .ppSecondary().disabled(model.busy || model.chosen == nil)
                        .accessibilityIdentifier("modelWorkSplit")
                }
                Text("Each is saved as a new model in your Library and shown here; your original is not changed.")
                    .font(.ppCaption).foregroundStyle(Theme.muted)
            }
        }
    }

    private func load() async {
        preview = nil; problem = nil
        guard let c = model.chosen else { return }
        guard let path = c.path else { problem = "This model has no file on your Mac to draw."; return }
        guard let h = hub() else { problem = "Connect your Mac to see the model."; return }
        do {
            let p = try await h.previewModel(path: path, adaptJob: nil)
            preview = p
            model.drawnBounds = ModelExtent.of(p).map {
                ModelPreview3MF.Bounds(min: [$0.minX, $0.minY, $0.minZ], max: [$0.minX + $0.width, $0.minY + $0.depth, $0.minZ + $0.height])
            }
        } catch {
            if HubError.isCancellation(error) { return }
            problem = HubStore.describe(error)
        }
    }
}
