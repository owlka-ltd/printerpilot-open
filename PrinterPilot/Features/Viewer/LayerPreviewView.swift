import ClaudeTabUI
import SwiftUI
import SceneKit

// THE PREVIEW TAB, ON A PHONE. Orca's Preview adapted mobile-first:
// the plate and the print built up to a chosen layer, a vertical layer slider on the right edge carrying Orca's own
// two-line readout (layer over Z), and the Line Type legend (colour, name, length, share) below. Tapping a legend row
// shows that feature alone. The numbers a slicer shows that the G-code does not carry (time and weight per feature) are
// not shown rather than made up.
//
// LIKE `PrepareFileSheet`, the 3D view is PINNED ABOVE the scroll area. Inside a ScrollView a one-finger drag to turn the
// print competes with the page's own scrolling; pinned, the view owns every touch on it and only what is below scrolls.
// The layer slider sits inside the pinned area, so a thumb on it never scrolls the page either.

/// A full-screen layer preview of one slice (by its job) or one G-code file on the Mac (by its path).
struct LayerPreviewSheet: View {
    /// The sheet's title is the model's name. DEBUG only: a screenshot of a REPLAYED real slice (`PP_DEMO_TOOLPATHS_DIR`)
    /// can name what it really shows, so a picture in the docs is never labelled with a model it is not.
    static func title(_ name: String) -> String {
        #if DEBUG
        if let t = ProcessInfo.processInfo.environment["PP_DEMO_LAYER_TITLE"], !t.isEmpty { return t }
        #endif
        return name
    }

    var job: String?
    var path: String?
    let name: String
    /// Follow this printer while it prints the file (Mainsail's live view). nil for an ordinary preview.
    var live: LayerRequest.Live? = nil
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            LayerPreview(job: job, path: path, live: live)
                .navigationTitle(Self.title(name))
                .navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Done") { LayerPreviewModel.forget(job: job, path: path); dismiss() }.accessibilityIdentifier("layersDone") } }
        }
    }
}

struct LayerPreview: View {
    var job: String?
    var path: String?
    var live: LayerRequest.Live?
    /// The pinned viewer's height. The rest of the screen is the scrolling controls.
    var viewerHeight: CGFloat = 400

    init(job: String? = nil, path: String? = nil, live: LayerRequest.Live? = nil, viewerHeight: CGFloat = 400) {
        self.job = job; self.path = path; self.live = live; self.viewerHeight = viewerHeight
        _vm = StateObject(wrappedValue: LayerPreviewModel.shared(job: job, path: path))
    }

    @EnvironmentObject private var app: AppModel
    @StateObject private var vm: LayerPreviewModel
    @State private var jumping = false

    var body: some View {
        VStack(spacing: 12) {
            viewer
                .frame(height: viewerHeight)
                .clipShape(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous))
                .padding(.horizontal, Theme.pad).padding(.top, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if vm.load == .ready {
                        if live != nil { liveCard }
                        controls; legend; caveats
                    }
                }
                .padding(.horizontal, Theme.pad).padding(.bottom, Theme.pad)
            }
        }
        .ppScreen()
        .onDisappear { vm.pauseLive() }
        .task(id: (job ?? "") + "|" + (path ?? "")) {
            vm.start(job: job, path: path, hub: app.hub)
            if let live { vm.startLive(printerId: live.printerId, file: live.file, hub: app.hub) }
        }
        .sheet(isPresented: $jumping) {
            LayerJumpSheet(count: vm.layerCount) { n in vm.userMoved(); vm.layer = n }
                .presentationDetents([.height(250)])
        }
    }

    // MARK: The pinned viewer

    @ViewBuilder private var viewer: some View {
        ZStack {
            Theme.surface
            switch vm.load {
            case .loading:
                if let p = vm.parsing {
                    // A big file: the hub is reading it in the background and says how far it has got.
                    VStack(spacing: 10) {
                        Text(LayerPreviewNote.reading(p.progress)).font(.ppBodyMedium).foregroundStyle(Theme.text)
                            .accessibilityIdentifier("layersReading")
                        if let f = p.progress { ProgressView(value: min(max(f, 0), 1)).tint(Theme.mark).frame(width: 200) }
                        else { ProgressView().tint(Theme.mark) }
                        if let r = p.reason, !r.isEmpty {
                            Text(r).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(.horizontal, 24)
                        }
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityIdentifier("layersLoading")
                } else {
                    ProgressView().tint(Theme.mark).accessibilityIdentifier("layersLoading")
                }
            case .unavailable(let why):
                VStack(spacing: 8) {
                    LineIcon(name: .workbench, size: 28, stroke: 1.6, color: Theme.muted)
                    Text(why).font(.ppCaption).foregroundStyle(Theme.muted).multilineTextAlignment(.center).padding(.horizontal, 24)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier("layersUnavailable")
            case .ready:
                ViewerSceneView(makeBuilt: { vm.makeScene() }, update: { _ in })
                    .accessibilityElement()
                    .accessibilityLabel("A 3D view of the sliced print on the build plate, up to the chosen layer. Drag to turn it, pinch to zoom, two fingers to move it, double tap to reset.")
                    .accessibilityValue(vm.sceneDescription)
                    .accessibilityIdentifier("layerViewer")
                overlay
            }
        }
    }

    private var overlay: some View {
        HStack(alignment: .top, spacing: 0) {
            VStack(alignment: .leading, spacing: 8) {
                if vm.framing?.plate != nil {
                    Toggle("Show the plate", isOn: $vm.showPlate)
                        .font(.ppCaptionSemi).toggleStyle(.switch).tint(Theme.mark).fixedSize()
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .glassEffect(.regular, in: .capsule)
                        .accessibilityIdentifier("layersPlateToggle")
                }
                // Only when the hub says the file has non-printing moves; off by default, as in Orca.
                if vm.offersTravel {
                    Toggle("Show the travel moves", isOn: Binding(get: { vm.showTravel }, set: { vm.setShowTravel($0) }))
                        .font(.ppCaptionSemi).toggleStyle(.switch).tint(Theme.mark).fixedSize()
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .glassEffect(.regular, in: .capsule)
                        .accessibilityIdentifier("layersTravelToggle")
                }
                if vm.hasRetracts {
                    Toggle("Show retractions", isOn: $vm.showRetracts)
                        .font(.ppCaptionSemi).toggleStyle(.switch).tint(Theme.mark).fixedSize()
                        .padding(.horizontal, 12).padding(.vertical, 6)
                        .glassEffect(.regular, in: .capsule)
                        .accessibilityIdentifier("layersRetractToggle")
                }
                if vm.isLoading {
                    Text(vm.parsing.map { LayerPreviewNote.reading($0.progress) } ?? LayerPreviewNote.loading(loaded: vm.loadedThrough, of: vm.layerCount))
                        .font(.ppCaption).foregroundStyle(Theme.text)
                        .padding(.horizontal, 10).padding(.vertical, 5)
                        .glassEffect(.regular, in: .capsule)
                        .accessibilityIdentifier("layersProgress")
                }
                Spacer()
            }
            .padding(10)
            Spacer(minLength: 0)
            LayerRail(layer: userLayer, low: Binding(get: { vm.lowLayer }, set: { vm.userMoved(); vm.lowLayer = $0 }),
                      single: vm.singleLayer, count: vm.layerCount, z: vm.z) { jumping = true }
                .frame(width: 92)
        }
    }

    /// The top handle, as the customer moves it: a move of his own stops following the print.
    private var userLayer: Binding<Int> { Binding(get: { vm.layer }, set: { vm.userMoved(); vm.layer = $0 }) }

    // MARK: Under the viewer

    /// Mainsail's live view: which layer is printing and how far into it, following the print until he moves a slider.
    private var liveCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Circle().fill(vm.livePosition != nil ? Theme.mark : Theme.muted).frame(width: 9, height: 9)
                Text(vm.livePosition != nil ? "LIVE" : "NOT PRINTING").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                Spacer()
                if vm.livePosition != nil && !vm.following {
                    Button("Follow the print") { vm.following = true }
                        .font(.ppCaptionSemi).buttonStyle(.glass).tint(Theme.mark)
                        .accessibilityIdentifier("layersFollow")
                }
            }
            if let p = vm.livePosition {
                Text(LiveLayers.sentence(p, of: vm.layerCount, progress: vm.liveProgress, moves: vm.layer == p.layer ? vm.moveCount : nil))
                    .font(.ppBodyMedium).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("layersLiveSentence")
                Text(p.exact && vm.liveProgress != nil
                     ? "Printed layers are solid, the rest faint. The cone is the nozzle, drawn where the printer has read to in the file."
                     : "Printed layers are solid, the rest faint.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                if vm.following {
                    Toggle("Show what is still to print", isOn: $vm.showUnprinted)
                        .font(.ppCaptionSemi).tint(Theme.mark)
                        .accessibilityIdentifier("layersShowUnprinted")
                }
            } else if vm.liveNote == nil {
                Text("Asking the printer where it is…").font(.ppCaption).foregroundStyle(Theme.muted)
            }
            if let n = vm.liveNote {
                Text(n).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("layersLiveNote")
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: Theme.cardRadius, style: .continuous).fill(Theme.chartSurface))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("layersLive")
    }

    /// Orca's horizontal slider: scrub through the moves of the chosen layer, the nozzle drawn where it is.
    @ViewBuilder private var moveScrubber: some View {
        let total = vm.moveCount
        if total > 0 {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text("INSIDE THIS LAYER").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                    Spacer()
                    if vm.move != nil {
                        Button("Whole layer") { vm.userMoved(); vm.move = nil }
                            .font(.ppCaptionSemi).accessibilityIdentifier("layerMoveReset")
                    }
                }
                Slider(value: Binding(get: { vm.move ?? Double(total) },
                                      set: { vm.userMoved(); vm.move = min(max($0, 0), Double(total)) }),
                       in: 0...Double(total), step: 1)
                    .tint(Theme.mark)
                    .accessibilityLabel("Moves in this layer")
                    .accessibilityValue(vm.moveSentence ?? "")
                    .accessibilityIdentifier("layerMoveSlider")
                if let t = vm.moveSentence {
                    Text(t).font(.ppCaption).foregroundStyle(Theme.text).accessibilityIdentifier("layerMoveSentence")
                }
            }
        } else if vm.layerDetail == nil && vm.load == .ready {
            Text("Getting this layer's moves…").font(.ppCaption).foregroundStyle(Theme.muted)
                .accessibilityIdentifier("layerMoveLoading")
        }
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                Button { vm.userMoved(); vm.layer = LayerReadout.clamp(vm.layer - 1, count: vm.layerCount) } label: { Image(systemName: "minus").frame(maxWidth: .infinity, maxHeight: .infinity) }
                    .buttonStyle(.glass).buttonBorderShape(.circle).tint(Theme.mark).disabled(vm.layer <= 1)
                    .accessibilityLabel("One layer down").accessibilityIdentifier("layerStepDown")
                    .frame(width: 44, height: 44)      // see `GlassIconButton`: left to the style's own padding these are under 44
                Text(LayerReadout.sentence(layer: vm.layer, of: vm.layerCount, z: vm.z, height: vm.thickness))
                    .font(.ppCaptionSemi).foregroundStyle(Theme.text).multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .accessibilityIdentifier("layerSentence")
                Button { vm.userMoved(); vm.layer = LayerReadout.clamp(vm.layer + 1, count: vm.layerCount) } label: { Image(systemName: "plus").frame(maxWidth: .infinity, maxHeight: .infinity) }
                    .buttonStyle(.glass).buttonBorderShape(.circle).tint(Theme.mark).disabled(vm.layer >= vm.layerCount)
                    .accessibilityLabel("One layer up").accessibilityIdentifier("layerStepUp")
                    .frame(width: 44, height: 44)      // see `GlassIconButton`: left to the style's own padding these are under 44
            }
            moveScrubber
            if vm.lowLayer > 1 && vm.lowLayer < vm.layer {
                Text("Showing layers \(vm.lowLayer) to \(vm.layer). Drag the lower handle down to see the layers below.")
                    .font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("layerBand")
            }
            if let t = vm.timeSentence {
                Text(t).font(.ppCaption).foregroundStyle(Theme.text).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("layerTime")
            }
            Toggle("This layer only", isOn: Binding(get: { vm.singleLayer }, set: { vm.userMoved(); vm.singleLayer = $0 }))
                .font(.ppCaptionSemi).tint(Theme.mark)
                .accessibilityIdentifier("layerOnlyToggle")
            if let note = vm.layerNote {
                Text(note).font(.ppCaption).foregroundStyle(Theme.muted).accessibilityIdentifier("layerNote")
            }
            schemePicker
        }
    }

    /// Only the schemes the hub's reply has the data for; with just one there is nothing to choose. Two fit a segmented
    /// control (as before the number schemes); more scroll sideways as chips, as Orca's own list is long.
    @ViewBuilder private var schemePicker: some View {
        let schemes = vm.availableSchemes
        if schemes.count == 2 {
            AppSegmentedPicker("Colour by", selection: Binding(get: { vm.scheme }, set: { vm.choose($0) })) {
                ForEach(schemes) { Text($0.title).tag($0) }
            }
            .accessibilityLabel("Colour by")
            .accessibilityIdentifier("layersSchemePicker")
        } else if schemes.count > 2 {
            VStack(alignment: .leading, spacing: 6) {
                Text("COLOUR BY").font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(schemes) { c in
                            let on = vm.scheme == c
                            Button { vm.choose(c) } label: {
                                // A control, so squared-off; on = the chip tier with dark ink (never white on the vivid blue).
                                Text(c.title).font(.ppCaptionSemi)
                                    .foregroundStyle(on ? Theme.onMark : Theme.text)
                                    .padding(.horizontal, 12).padding(.vertical, 7)
                                    .background(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).fill(on ? Theme.chip : Theme.chartSurface))
                                    .overlay(RoundedRectangle(cornerRadius: AppRadius.control, style: .continuous).strokeBorder(Theme.border, lineWidth: on ? 0 : 1))
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(c.title)
                            .accessibilityAddTraits(on ? .isSelected : [])
                            .accessibilityIdentifier("layersScheme-\(c.rawValue)")
                        }
                    }
                    .padding(.vertical, 1)
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("layersSchemePicker")
        }
    }

    private var legendHeading: String {
        switch vm.scheme {
        case .lineType: return "LINE TYPE \u{00B7} WHOLE PRINT"
        case .filament: return "FILAMENT \u{00B7} WHOLE PRINT"
        default: return vm.scheme.title.uppercased() + " \u{00B7} " + vm.scheme.unit.uppercased()
        }
    }

    /// Orca's number legend: the colour scale with the lowest and highest numbers at its ends, then one row per step that
    /// has something drawn, highest first. Tapping a step shows only that step.
    @ViewBuilder private func gradientLegend(_ r: ClosedRange<Double>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            LinearGradient(colors: LayerGradient.stops.compactMap { ColouredModelScene.colour(hex: $0).map(Color.init) },
                           startPoint: .leading, endPoint: .trailing)
                .frame(height: 12)
                .clipShape(Capsule())
                .overlay(Capsule().strokeBorder(Theme.border, lineWidth: 1))
                .accessibilityHidden(true)
            HStack {
                Text(vm.scheme.text(r.lowerBound)).accessibilityIdentifier("layerLegendLow")
                Spacer()
                Text(vm.scheme.text(r.upperBound)).accessibilityIdentifier("layerLegendHigh")
            }
            .font(.ppCaptionSemi).foregroundStyle(Theme.text)
            .accessibilityElement(children: .combine)
            .accessibilityLabel("From \(vm.scheme.text(r.lowerBound)) in dark blue to \(vm.scheme.text(r.upperBound)) in red")
        }
        .padding(.vertical, 4)
        ForEach(vm.drawnBands, id: \.self) { b in
            bandRow(key: LayerGradient.key(band: b), title: LayerGradient.label(band: b, in: r, scheme: vm.scheme), hex: LayerGradient.hex(band: b))
        }
        if vm.drawsNoValue {
            bandRow(key: LayerGradient.noValue, title: "Not given in the file", hex: LayerFeatureStyle.unrecognisedHex)
        }
    }

    private func bandRow(key: Int, title: String, hex: String) -> some View {
        let dim = vm.only != nil && vm.only != key
        return Button { vm.only = vm.only == key ? nil : key } label: {
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 4, style: .continuous).fill(Color(ColouredModelScene.colour(hex: hex) ?? .gray))
                    .frame(width: 22, height: 14)
                    .overlay(RoundedRectangle(cornerRadius: 4, style: .continuous).strokeBorder(Theme.border, lineWidth: 1))
                Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
            }
            .opacity(dim ? 0.35 : 1)
            .padding(.vertical, 5)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(vm.only == key ? .isSelected : [])
        .accessibilityIdentifier("layerLegend-\(title)")
    }

    /// Orca's Line Type legend: a swatch, the slicer's own name, how long it is, and its share of the print.
    private var legend: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(legendHeading)
                .font(.ppMicro).tracking(0.8).foregroundStyle(Theme.muted)
                .accessibilityIdentifier("layerLegendHeading")
            if let s = vm.summary {
                switch vm.scheme {
                case .lineType:
                    ForEach(vm.legendOrder, id: \.self) { i in
                        legendRow(i, s.types[i])
                    }
                case .filament:
                    ForEach(LayerGroup.filamentRows(s), id: \.key) { row in
                        // Grams, never metres. An old hub's length was the nozzle's path, so with no grams the row shows only its
                        // share.
                        swatchRow(key: row.key, title: row.title, hex: row.hex,
                                  amount: row.grams.map(LayerFeatureStyle.gramsText), share: row.share, amountFirst: true)
                    }
                    if let total = LayerGroup.filamentTotalText(s) {
                        Text(total).font(.ppBodyMedium).foregroundStyle(Theme.text).padding(.top, 2)
                            .accessibilityIdentifier("layerLegendTotal")
                            .uiProbe("layerLegendTotal")
                    }
                default:
                    if let r = vm.range { gradientLegend(r) }
                }
                Text(legendFooter)
                    .font(.ppCaption).foregroundStyle(Theme.muted).padding(.top, 4)
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("layerLegend")
    }

    private var legendFooter: String {
        switch vm.scheme {
        case .lineType:
            return "Lengths and shares are for the whole print, not the layer you are on. Tap a line type to see only that; tap it again to see everything."
        case .filament:
            return "Weights and shares are for the whole print, not the layer you are on. Tap a filament to see only that; tap it again to see everything."
        case .layerTime:
            return "The scale runs over the whole print. Each layer is coloured by how long it takes. Tap a step to see only the layers in it; tap it again to see everything."
        default:
            return "The scale runs from the lowest to the highest \(vm.scheme.title.lowercased()) in the whole print. Tap a step to see only the lines in it; tap it again to see everything."
        }
    }

    private func legendRow(_ index: Int, _ row: ToolpathSummary.TypeRow) -> some View {
        let style = LayerFeatureStyle.style(for: row.name)
        return swatchRow(key: index, title: style.title, hex: style.hex, amount: LayerFeatureStyle.lengthText(row.lengthMm), share: row.share)
    }

    /// One legend row, the same for either scheme: a swatch, a name, an amount (a length, or grams for a filament) and a share.
    /// Tapping it shows only that group.
    /// `amountFirst`: the amount is the number to read (grams), so it is drawn strong and the share muted.
    private func swatchRow(key: Int, title: String, hex: String, amount: String?, share: Double, amountFirst: Bool = false) -> some View {
        let dim = vm.only != nil && vm.only != key
        return Button { vm.only = vm.only == key ? nil : key } label: {
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 4, style: .continuous).fill(Color(ColouredModelScene.colour(hex: hex) ?? .gray))
                    .frame(width: 22, height: 14)
                    .overlay(RoundedRectangle(cornerRadius: 4, style: .continuous).strokeBorder(Theme.border, lineWidth: 1))
                Text(title).font(.ppBodyMedium).foregroundStyle(Theme.text)
                Spacer(minLength: 8)
                if let amount {
                    Text(amount).font(amountFirst ? .ppBodyMedium : .ppCaption).foregroundStyle(amountFirst ? Theme.text : Theme.muted)
                }
                Text(LayerFeatureStyle.shareText(share)).font(amountFirst ? .ppCaption : .ppCaptionSemi)
                    .foregroundStyle(amountFirst ? Theme.muted : Theme.text)
                    .frame(width: 52, alignment: .trailing)
            }
            .opacity(dim ? 0.35 : 1)
            .padding(.vertical, 6)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(vm.only == key ? .isSelected : [])
        .accessibilityIdentifier("layerLegend-\(title)")
    }

    @ViewBuilder private var caveats: some View {
        VStack(alignment: .leading, spacing: 6) {
            ForEach(vm.caveats, id: \.self) { c in
                Text(c).font(.ppCaption).foregroundStyle(Theme.muted).fixedSize(horizontal: false, vertical: true)
            }
            if let why = vm.stopped {
                Text(why).font(.ppCaption).foregroundStyle(Theme.danger).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("layersStopped")
                Button("Try again") { vm.retry(hub: app.hub) }.ppSecondary().accessibilityIdentifier("layersRetry")
            }
            Text("This only shows the slice. The G-code and the print are not changed.")
                .font(.ppCaption).foregroundStyle(Theme.muted)
        }
        .accessibilityIdentifier("layerCaveats")
    }
}

/// Orca's layer slider, vertical on the right edge, with TWO handles. The top one carries the two-line readout (layer over
/// Z) and is the layer the picture is cut at; the bottom one cuts away the layers below it, so a single layer or a band of
/// layers can be looked at on its own. A touch on the bottom handle moves it; anywhere else moves the top one, as before. With "This layer only" on, the
/// bottom handle follows the top one. The whole 92-point strip takes the touch, so a thumb finds it without aiming. TAPPING
/// THE READOUT opens a typed jump (Orca's Shift+G), because a rail is a coarse control across hundreds of layers.
struct LayerRail: View {
    @Binding var layer: Int
    @Binding var low: Int
    var single = false
    let count: Int
    let z: Double?
    let onJump: () -> Void
    private let trackInset: CGFloat = 34
    @State private var dragging: Handle?

    enum Handle { case top, bottom }

    /// How close (points) a touch must land to the bottom handle to take it. Anywhere else on the rail moves the top
    /// handle, as the one-handled rail always did, so the bottom one is never moved by a touch meant for the layer.
    static let bottomGrab: CGFloat = 28

    /// Which handle a touch at `touchY` takes: the bottom one only when the touch is on it and nearer it than the top one,
    /// and never when "This layer only" locks it to the top.
    static func handle(touchY: CGFloat, topY: CGFloat, lowY: CGFloat, single: Bool) -> Handle {
        if single { return .top }
        let dLow = abs(touchY - lowY), dTop = abs(touchY - topY)
        if dLow <= bottomGrab && (dLow < dTop || (dLow == dTop && touchY > lowY)) { return .bottom }
        return .top
    }

    var body: some View {
        GeometryReader { geo in
            let top = trackInset, bottom = geo.size.height - trackInset
            let y = bottom - (bottom - top) * CGFloat(LayerReadout.fraction(forLayer: layer, count: count))
            let yLow = bottom - (bottom - top) * CGFloat(LayerReadout.fraction(forLayer: low, count: count))
            let x = geo.size.width - 22
            ZStack(alignment: .topLeading) {
                Capsule().fill(Theme.border).frame(width: 6, height: bottom - top)
                    .position(x: x, y: (top + bottom) / 2)
                Capsule().fill(Theme.mark).frame(width: 6, height: max(yLow - y, 6))
                    .position(x: x, y: (y + yLow) / 2)
                // The touch strip: the whole height and 56 points wide, UNDER the readout so the readout still gets its tap.
                Color.clear.frame(width: 56).frame(maxHeight: .infinity).contentShape(Rectangle())
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .gesture(DragGesture(minimumDistance: 0)
                        .onChanged { g in
                            let f = 1 - Double((g.location.y - top) / max(bottom - top, 1))
                            let which = dragging ?? Self.handle(touchY: g.startLocation.y, topY: y, lowY: yLow, single: single)
                            dragging = which
                            let n = LayerReadout.layer(forFraction: f, count: count)
                            switch which {
                            case .top:
                                let t = max(n, single ? 1 : low)
                                if t != layer { layer = t }
                            case .bottom:
                                let b = min(n, layer)
                                if b != low { low = b }
                            }
                        }
                        .onEnded { _ in dragging = nil })
                if !single {
                    // The bottom handle: smaller, hollow, and carrying its layer number on the left.
                    Circle().fill(Color.white).frame(width: 22, height: 22)
                        .overlay(Circle().strokeBorder(Theme.mark, lineWidth: 3))
                        .shadow(radius: 1.5)
                        .allowsHitTesting(false)
                        .position(x: x, y: yLow)
                    Text(String(low)).font(.ppMicro).foregroundStyle(Color.black)
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(Capsule().fill(Color.white.opacity(0.9)))
                        .allowsHitTesting(false)
                        .position(x: geo.size.width - 60, y: min(max(yLow, 14), geo.size.height - 14))
                        .opacity(low > 1 ? 1 : 0)
                        .accessibilityElement()
                        .accessibilityLabel("Lowest layer shown: \(low)")
                        .accessibilityIdentifier("layerRailLow")
                        .accessibilityAdjustableAction { dir in
                            switch dir {
                            case .increment: low = min(low + 1, layer)
                            case .decrement: low = max(low - 1, 1)
                            @unknown default: break
                            }
                        }
                }
                Circle().fill(Theme.mark).frame(width: 30, height: 30)
                    .overlay(Circle().strokeBorder(.white, lineWidth: 3))
                    .shadow(radius: 2)
                    .allowsHitTesting(false)
                    .position(x: x, y: y)
                let r = LayerReadout.lines(layer: layer, z: z)
                Button(action: onJump) {
                    VStack(spacing: 0) {
                        Text(r.0).font(.ppCaptionSemi)
                        Text(r.1).font(.ppMicro)
                    }
                    .foregroundStyle(Color.black)
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .background(Capsule().fill(Color.white))
                    .shadow(radius: 2)
                }
                .buttonStyle(.plain)
                .position(x: geo.size.width - 66, y: min(max(y, 26), geo.size.height - 26))
                .accessibilityLabel("Layer \(layer), height \(r.1) millimetres. Double tap to type a layer.")
                .accessibilityIdentifier("layerReadout")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("layerRail")
        .accessibilityAdjustableAction { dir in
            switch dir {
            case .increment: layer = LayerReadout.clamp(layer + 1, count: count)
            case .decrement: layer = LayerReadout.clamp(max(layer - 1, low), count: count)
            @unknown default: break
            }
        }
    }
}

/// The typed jump (Orca's Shift+G): a small sheet with a number field. Not an alert: an alert with a text field proved
/// unreliable here (the typed number did not reach its button), and a sheet keeps the text in its own state.
struct LayerJumpSheet: View {
    let count: Int
    let onGo: (Int) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var refused = false
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Go to layer").font(.ppHeadline).foregroundStyle(Theme.text)
            Text("Type a layer from 1 to \(count).").font(.ppCaption).foregroundStyle(refused ? Theme.danger : Theme.muted)
                .accessibilityIdentifier("layerJumpHint")
            TextField("1 to \(count)", text: $text)
                .keyboardType(.numberPad).focused($focused)
                .font(.ppBody).padding(12)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Theme.chartSurface))
                .accessibilityIdentifier("layerJumpField")
            HStack(spacing: 10) {
                Button("Cancel") { dismiss() }.ppSecondary().accessibilityIdentifier("layerJumpCancel")
                Button("Go") {
                    if let n = LayerReadout.jump(text, count: count) { onGo(n); dismiss() } else { refused = true }
                }
                .ppPrimary().accessibilityIdentifier("layerJumpGo")
            }
        }
        .padding(Theme.pad)
        .onAppear { focused = true }
    }
}

/// The button that opens the layers of a G-code file the hub already holds. Same look as the 3D button beside it.
struct SeeLayersButton: View {
    var title = "Layers"
    let identifier: String
    let action: () -> Void
    var body: some View {
        Button(action: action) { Label(title, systemImage: "square.3.layers.3d") }
            .ppSmall()
            .accessibilityIdentifier(identifier)
    }
}

extension View {
    /// Opens the layer preview on a G-code file the hub holds. Done AND a swipe down both end in `onDismiss`, so the loaded
    /// layers are always dropped, as on the slice result.
    func layersSheet(_ item: Binding<LayerRequest?>) -> some View { modifier(LayersSheetModifier(item: item)) }
}

private struct LayersSheetModifier: ViewModifier {
    @Binding var item: LayerRequest?
    @State private var last: LayerRequest?

    func body(content: Content) -> some View {
        content.sheet(item: $item, onDismiss: {
            if let l = last { LayerPreviewModel.forget(job: nil, path: l.path) }
        }) { r in
            LayerPreviewSheet(path: r.path, name: r.name, live: r.live).onAppear { last = r }
        }
    }
}
